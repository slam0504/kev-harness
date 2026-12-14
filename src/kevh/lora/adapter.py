"""Data adapter and four-layer cross-split leakage guard for kev LoRA fine-tuning."""

from __future__ import annotations

from collections import Counter
import copy
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from kevh import redline, registry
from kevh.dataset.leakage import (
    DEFAULT_NEAR_DUP_THRESHOLD,
    DEFAULT_SHINGLE_K,
    check_all_leakage,
)


class LoraAdapterError(ValueError):
    """Raised when a LoRA training/validation sample fails schema or policy checks."""


class LeakageError(ValueError):
    """Raised when golden data or cross-split leakage is detected."""


def load_jsonl(path: Path | str) -> list[dict[str, Any]]:
    """Read a non-empty UTF-8 JSONL file into a list of JSON objects."""
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"JSONL file not found: {file_path}")
    records: list[dict[str, Any]] = []
    with file_path.open("r", encoding="utf-8") as handle:
        for line_no, raw_line in enumerate(handle, start=1):
            stripped = raw_line.strip()
            if not stripped:
                continue
            try:
                obj = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise LoraAdapterError(
                    f"{file_path}:{line_no}: invalid JSON ({exc})"
                ) from exc
            if not isinstance(obj, dict):
                raise LoraAdapterError(
                    f"{file_path}:{line_no}: expected JSON object, got {type(obj).__name__}"
                )
            records.append(obj)
    if not records:
        raise LoraAdapterError(f"{file_path}: JSONL file contains no records")
    return records


def assert_not_golden_path(path: Path | str) -> None:
    """Block any path pointing to the frozen golden dataset."""
    candidate = Path(path)
    if "golden" in candidate.name.lower() or candidate.parent.name.lower() == "golden":
        raise LeakageError(
            f"Data leakage prevented: golden path {candidate} cannot be used for training or calibration."
        )
    try:
        golden_dir = (registry.find_repo_root() / "data" / "golden").resolve()
        resolved = candidate.expanduser().resolve()
        if resolved == golden_dir or golden_dir in resolved.parents:
            raise LeakageError(
                f"Data leakage prevented: path {candidate} resolves inside frozen golden directory."
            )
    except FileNotFoundError:
        pass


def _is_finding_c(node_id: str, raw_label: Any, criteria: Any) -> bool:
    if node_id != "AH-06":
        return False
    label_norm = str(raw_label).strip().lower()
    if label_norm in {"c", "finding c", "finding_c"}:
        return True
    if isinstance(criteria, Mapping) and "C" in criteria:
        return True
    return False


def _coerce_label(primitive: str, raw_label: Any, criteria: Any) -> str | bool | int:
    if primitive == "choice":
        if not isinstance(raw_label, str) or not raw_label:
            raise LoraAdapterError(
                f"Choice label must be a non-empty string, got {raw_label!r}"
            )
        if not isinstance(criteria, Mapping) or not criteria:
            raise LoraAdapterError("Choice question missing non-empty 'criteria' mapping")
        if raw_label not in criteria:
            raise LoraAdapterError(
                f"Choice label {raw_label!r} not in criteria keys {list(criteria.keys())!r}"
            )
        return raw_label

    if primitive == "noul":
        if isinstance(raw_label, bool):
            return raw_label
        if raw_label == "true":
            return True
        if raw_label == "false":
            return False
        raise LoraAdapterError(
            f"Noul label must be bool or 'true'/'false', got {raw_label!r}"
        )

    if primitive == "score":
        if isinstance(raw_label, bool):
            raise LoraAdapterError(f"Score label cannot be bool: {raw_label!r}")
        if isinstance(raw_label, int):
            level = raw_label
        elif isinstance(raw_label, str) and raw_label.isdigit():
            level = int(raw_label)
        else:
            raise LoraAdapterError(
                f"Score label must be an integer or digit string, got {raw_label!r}"
            )
        if not isinstance(criteria, list) or not criteria:
            raise LoraAdapterError("Score question missing non-empty 'criteria' list")
        if not 0 <= level < len(criteria):
            raise LoraAdapterError(
                f"Score label {level} out of range 0..{len(criteria) - 1}"
            )
        return level

    raise LoraAdapterError(f"Unsupported primitive {primitive!r}")


def convert_sample_for_kev(
    sample: Mapping[str, Any],
    *,
    expected_split: str | None = None,
) -> dict[str, Any]:
    """Convert one kevh dataset sample into kev.train JSONL format without mutating input.

    Enforces L1 redline guard, draft-status lock, Finding C prohibition, split isolation,
    and strict label type conversion while retaining only `state` and `questions`.
    """
    node_id = sample.get("node_id")
    redline.assert_l1(node_id if isinstance(node_id, str) else "")

    status = sample.get("status")
    if status != "draft":
        raise LoraAdapterError(
            f"Draft lock violation for {sample.get('sample_id')!r}: expected status='draft', got {status!r}"
        )

    split = sample.get("split")
    if split == "golden":
        raise LeakageError(
            f"Data leakage prevented: sample {sample.get('sample_id')!r} belongs to frozen split 'golden'."
        )
    if expected_split is not None and split != expected_split:
        raise LeakageError(
            f"Split mismatch for {sample.get('sample_id')!r}: expected {expected_split!r}, got {split!r}."
        )

    if "state" not in sample or sample["state"] is None:
        raise LoraAdapterError(f"Sample {sample.get('sample_id')!r} missing 'state'")
    if "label" not in sample:
        raise LoraAdapterError(f"Sample {sample.get('sample_id')!r} missing top-level 'label'")

    questions = sample.get("questions")
    if not isinstance(questions, Mapping) or "q" not in questions or len(questions) != 1:
        raise LoraAdapterError(
            f"Sample {sample.get('sample_id')!r} must have questions={{'q': ...}}"
        )
    q_raw = questions["q"]
    if not isinstance(q_raw, Mapping):
        raise LoraAdapterError(f"Sample {sample.get('sample_id')!r} questions['q'] must be a mapping")

    q_type = q_raw.get("type")
    primitive = sample.get("primitive", q_type)
    if primitive != q_type:
        raise LoraAdapterError(
            f"Primitive mismatch for {sample.get('sample_id')!r}: {primitive!r} vs {q_type!r}"
        )

    criteria = q_raw.get("criteria")
    raw_label = sample["label"]
    if _is_finding_c(str(node_id), raw_label, criteria):
        raise LoraAdapterError(
            f"Finding C is strictly prohibited (sample_id={sample.get('sample_id')!r})."
        )

    converted_label = _coerce_label(str(primitive), raw_label, criteria)
    q_out = copy.deepcopy(dict(q_raw))
    q_out["label"] = converted_label

    return {
        "state": copy.deepcopy(sample["state"]),
        "questions": {"q": q_out},
    }


def resolve_allowed_scratch_root(
    allowed_scratch_root: Path | str | None = None,
) -> Path:
    """Resolve the allowed scratch root directory (defaults to `<repo_root>/.scratch`)."""
    if allowed_scratch_root is not None:
        return Path(allowed_scratch_root).expanduser().resolve()
    return (registry.find_repo_root() / ".scratch").resolve()


def assert_scratch_output_path(
    output_path: Path | str,
    *,
    allowed_scratch_root: Path | str | None = None,
    source_paths: Sequence[Path | str] = (),
) -> Path:
    """Verify output_path resolves strictly inside the allowed `.scratch/` directory.

    Rejects golden paths, protected `data/` paths, paths outside `.scratch/`,
    the `.scratch/` root directory itself, and any collision with source files.
    """
    assert_not_golden_path(output_path)
    scratch_root = resolve_allowed_scratch_root(allowed_scratch_root)
    dest = Path(output_path).expanduser().resolve()

    if dest == scratch_root or scratch_root not in dest.parents:
        raise ValueError(
            f"Output path {dest} must resolve strictly inside scratch root {scratch_root}; "
            "writing to data/ or non-.scratch/ paths is forbidden."
        )

    try:
        repo_root = registry.find_repo_root()
    except FileNotFoundError:
        repo_root = None

    if repo_root is not None:
        data_dir = (repo_root / "data").resolve()
        if dest == data_dir or data_dir in dest.parents:
            raise ValueError(
                f"Output path {dest} cannot reside inside protected data directory {data_dir}."
            )
        default_sources: tuple[Path, ...] = (
            repo_root / "data" / "lora" / "train.jsonl",
            repo_root / "data" / "lora" / "val.jsonl",
            repo_root / "data" / "golden" / "all.jsonl",
        )
    else:
        default_sources = ()

    for src in (*source_paths, *default_sources):
        src_resolved = Path(src).expanduser().resolve()
        if dest == src_resolved:
            raise ValueError(
                f"Output path {dest} cannot match source dataset path {src_resolved}."
            )
    return dest


def convert_jsonl_for_kev(
    input_path: Path | str,
    output_path: Path | str,
    *,
    expected_split: str | None = None,
    allowed_scratch_root: Path | str | None = None,
    source_paths: Sequence[Path | str] = (),
) -> dict[str, Any]:
    """Convert a train or val JSONL file into kev.train format strictly inside `.scratch/`."""
    src = Path(input_path)
    assert_not_golden_path(src)
    if expected_split == "golden":
        raise LeakageError("Data leakage prevented: cannot convert golden split for training.")

    dest = assert_scratch_output_path(
        output_path,
        allowed_scratch_root=allowed_scratch_root,
        source_paths=(src, *source_paths),
    )

    records = load_jsonl(src)
    primitives: Counter[str] = Counter()
    converted: list[dict[str, Any]] = []
    for rec in records:
        out_rec = convert_sample_for_kev(rec, expected_split=expected_split)
        converted.append(out_rec)
        primitives[str(out_rec["questions"]["q"]["type"])] += 1

    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("w", encoding="utf-8") as handle:
        for item in converted:
            handle.write(json.dumps(item, ensure_ascii=False, sort_keys=True) + "\n")

    return {
        "input_path": str(src),
        "output_path": str(dest),
        "count": len(converted),
        "expected_split": expected_split,
        "primitives": dict(sorted(primitives.items())),
    }


def _pairwise_field_overlap(
    split_records: Mapping[str, Sequence[Mapping[str, Any]]],
    field: str,
) -> list[dict[str, Any]]:
    split_values: dict[str, set[str]] = {}
    for split_name, records in split_records.items():
        vals = {str(r.get(field, "")).strip() for r in records if str(r.get(field, "")).strip()}
        split_values[split_name] = vals

    overlaps: list[dict[str, Any]] = []
    names = sorted(split_values.keys())
    for idx in range(len(names)):
        for jdx in range(idx + 1, len(names)):
            a_name, b_name = names[idx], names[jdx]
            shared = sorted(split_values[a_name] & split_values[b_name])
            if shared:
                overlaps.append(
                    {
                        "field": field,
                        "splits": [a_name, b_name],
                        "count": len(shared),
                        "samples": shared[:10],
                    }
                )
    return overlaps


def check_four_layer_leakage(
    train_records: Sequence[Mapping[str, Any]],
    val_records: Sequence[Mapping[str, Any]],
    golden_records: Sequence[Mapping[str, Any]],
    *,
    near_dup_threshold: float = DEFAULT_NEAR_DUP_THRESHOLD,
    shingle_k: int = DEFAULT_SHINGLE_K,
) -> dict[str, Any]:
    """Run four-layer cross-split leakage checks across train, val, and golden."""
    tagged: list[dict[str, Any]] = []
    for expected_split, recs in (
        ("train", train_records),
        ("val", val_records),
        ("golden", golden_records),
    ):
        for rec in recs:
            copy_rec = dict(rec)
            actual_split = copy_rec.get("split")
            if actual_split is not None and actual_split != expected_split:
                raise LeakageError(
                    f"Record {copy_rec.get('sample_id')!r} has split={actual_split!r} inside {expected_split!r} set."
                )
            copy_rec["split"] = expected_split
            tagged.append(copy_rec)

    report = check_all_leakage(
        tagged,
        near_dup_threshold=near_dup_threshold,
        shingle_k=shingle_k,
    )
    split_map = {"train": train_records, "val": val_records, "golden": golden_records}
    pairwise_hash = _pairwise_field_overlap(split_map, "source_sha256")
    pairwise_group = _pairwise_field_overlap(split_map, "scenario_group_id")
    report["pairwise_source_sha256_overlaps"] = pairwise_hash
    report["pairwise_scenario_group_overlaps"] = pairwise_group
    report["ok"] = bool(report["ok"] and not pairwise_hash and not pairwise_group)
    return report


def verify_split_isolation(
    train_path: Path | str,
    val_path: Path | str,
    golden_path: Path | str,
) -> dict[str, Any]:
    """Load train, val, and golden JSONL files and assert zero four-layer cross-split leakage."""
    train_records = load_jsonl(train_path)
    val_records = load_jsonl(val_path)
    golden_records = load_jsonl(golden_path)
    report = check_four_layer_leakage(train_records, val_records, golden_records)
    if not report["ok"]:
        raise LeakageError(
            "Cross-split leakage detected across train/val/golden: "
            f"source_sha256={report['source_sha256']['global_overlap_count']}, "
            f"scenario_group_id={report['scenario_group_id']['global_overlap_count']}, "
            f"near_duplicate={report['near_duplicate']['near_duplicate_count']}, "
            f"decision_core={report['decision_core']['near_duplicate_count']}"
        )
    return report
