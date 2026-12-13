"""Validation and aggregation of human-reviewed audit CSV sheets."""

from __future__ import annotations

from collections import defaultdict
import csv
from pathlib import Path
from typing import Any, Sequence

from kevh import redline
from kevh.audit.metrics import compute_agreement_metrics
from kevh.audit.sampler import load_golden_records
from kevh.dataset import schema

REQUIRED_IMPORT_COLUMNS: tuple[str, ...] = (
    "sample_id",
    "node_id",
    "primitive",
    "auto_label",
    "reviewer_label",
)

_DEFAULT_DATASET = object()


class AuditValidationError(ValueError):
    """Raised when an imported human audit CSV fails schema or label validation."""


def _build_reference_index(
    dataset_path: Path | str | None,
    *,
    nodes_path: Path | str | None = None,
) -> dict[str, dict[str, Any]]:
    records = load_golden_records(dataset_path, nodes_path=nodes_path)
    return {str(rec["sample_id"]): rec for rec in records}


def _valid_labels_for_record(ref_record: dict[str, Any]) -> list[str]:
    questions = ref_record.get("questions")
    if not isinstance(questions, dict) or not isinstance(questions.get("q"), dict):
        raise AuditValidationError(
            f"Reference record {ref_record.get('sample_id')!r} missing questions['q']."
        )
    valid = schema.question_valid_labels(questions["q"])
    if not valid:
        raise AuditValidationError(
            f"Reference record {ref_record.get('sample_id')!r} has no valid question labels."
        )
    return valid


def import_audit_csv(
    csv_path: Path | str,
    *,
    dataset_path: Any = _DEFAULT_DATASET,
    nodes_path: Path | str | None = None,
    require_complete: bool = False,
    min_samples_for_kappa: int = 2,
) -> dict[str, Any]:
    """Validate a human audit CSV and compute overall and per-node agreement + kappa."""
    target = Path(csv_path).expanduser().resolve()
    if not target.is_file():
        raise FileNotFoundError(f"Audit CSV not found: {target}")

    ref_by_id: dict[str, dict[str, Any]] | None = None
    if dataset_path is _DEFAULT_DATASET:
        ref_by_id = _build_reference_index(None, nodes_path=nodes_path)
    elif dataset_path is not None:
        ref_by_id = _build_reference_index(dataset_path, nodes_path=nodes_path)

    with target.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise AuditValidationError(f"Audit CSV is empty or missing header: {target.name}")

        seen_cols: set[str] = set()
        duplicate_cols: list[str] = []
        for col in reader.fieldnames:
            if col in seen_cols and col not in duplicate_cols:
                duplicate_cols.append(col)
            seen_cols.add(col)
        if duplicate_cols:
            raise AuditValidationError(
                f"Duplicate CSV columns in {target.name}: {', '.join(duplicate_cols)}"
            )

        missing_cols = [col for col in REQUIRED_IMPORT_COLUMNS if col not in reader.fieldnames]
        if missing_cols:
            raise AuditValidationError(
                f"Missing required CSV columns: {', '.join(missing_cols)}"
            )

        seen_sample_ids: set[str] = set()
        total_rows = 0
        unreviewed_count = 0
        all_pairs: list[tuple[str, str]] = []
        all_valid_labels: set[str] = set()
        node_pairs: dict[str, list[tuple[str, str]]] = defaultdict(list)
        node_total: dict[str, int] = defaultdict(int)
        node_unreviewed: dict[str, int] = defaultdict(int)
        node_valid_labels: dict[str, set[str]] = defaultdict(set)
        disagreements: list[dict[str, str]] = []

        for row_num, row in enumerate(reader, start=2):
            if None in row or any(val is None for val in row.values()):
                raise AuditValidationError(
                    f"Malformed CSV row {row_num} in {target.name}: column count mismatch."
                )

            total_rows += 1
            sample_id = str(row["sample_id"]).strip()
            node_id = str(row["node_id"]).strip()
            primitive = str(row["primitive"]).strip()
            auto_label = str(row["auto_label"]).strip()
            reviewer_label = str(row["reviewer_label"]).strip()
            reviewer_notes = str(row.get("reviewer_notes", "")).strip()

            if not sample_id:
                raise AuditValidationError(f"Row {row_num}: missing sample_id.")
            if sample_id in seen_sample_ids:
                raise AuditValidationError(f"Row {row_num}: Duplicate sample_id {sample_id!r}.")
            seen_sample_ids.add(sample_id)

            redline.assert_l1(node_id, path=nodes_path)

            if not primitive:
                raise AuditValidationError(f"Row {row_num} ({sample_id}): missing primitive.")
            if not auto_label:
                raise AuditValidationError(f"Row {row_num} ({sample_id}): missing auto_label.")

            valid_labels: Sequence[str]
            if ref_by_id is not None:
                if sample_id not in ref_by_id:
                    raise AuditValidationError(
                        f"Row {row_num}: Unknown sample_id {sample_id!r} not in reference dataset."
                    )
                ref = ref_by_id[sample_id]
                if node_id != str(ref["node_id"]):
                    raise AuditValidationError(
                        f"Row {row_num} ({sample_id}): node_id {node_id!r} != reference {ref['node_id']!r}."
                    )
                if primitive != str(ref["primitive"]):
                    raise AuditValidationError(
                        f"Row {row_num} ({sample_id}): primitive {primitive!r} != reference {ref['primitive']!r}."
                    )
                if auto_label != str(ref["label"]):
                    raise AuditValidationError(
                        f"Row {row_num} ({sample_id}): auto_label {auto_label!r} != reference {ref['label']!r}."
                    )
                valid_labels = _valid_labels_for_record(ref)
            else:
                if primitive == "noul":
                    valid_labels = ("false", "true")
                elif primitive == "score":
                    valid_labels = ("0", "1", "2", "3")
                else:
                    valid_labels = (auto_label,)

            if auto_label not in valid_labels:
                raise AuditValidationError(
                    f"Row {row_num} ({sample_id}): Invalid auto_label {auto_label!r} for {node_id}; "
                    f"expected one of {sorted(valid_labels)}."
                )

            node_total[node_id] += 1
            node_valid_labels[node_id].update(valid_labels)
            all_valid_labels.update(valid_labels)

            if not reviewer_label:
                if require_complete:
                    raise AuditValidationError(
                        f"Row {row_num} ({sample_id}): Missing reviewer_label while require_complete=True."
                    )
                unreviewed_count += 1
                node_unreviewed[node_id] += 1
                continue

            if reviewer_label not in valid_labels:
                raise AuditValidationError(
                    f"Row {row_num} ({sample_id}): Invalid reviewer_label {reviewer_label!r} for {node_id}; "
                    f"expected one of {sorted(valid_labels)}."
                )

            pair = (auto_label, reviewer_label)
            all_pairs.append(pair)
            node_pairs[node_id].append(pair)
            if auto_label != reviewer_label:
                disagreements.append(
                    {
                        "sample_id": sample_id,
                        "node_id": node_id,
                        "primitive": primitive,
                        "auto_label": auto_label,
                        "reviewer_label": reviewer_label,
                        "reviewer_notes": reviewer_notes,
                    }
                )

    if total_rows == 0:
        raise AuditValidationError(f"Audit CSV contains 0 data rows: {target.name}")

    overall = compute_agreement_metrics(
        all_pairs,
        labels=sorted(all_valid_labels),
        min_samples_for_kappa=min_samples_for_kappa,
    )

    per_node: dict[str, dict[str, Any]] = {}
    for nid in sorted(node_total.keys()):
        node_metrics = compute_agreement_metrics(
            node_pairs.get(nid, ()),
            labels=sorted(node_valid_labels[nid]),
            min_samples_for_kappa=min_samples_for_kappa,
        )
        per_node[nid] = {
            "total_rows": node_total[nid],
            "unreviewed_count": node_unreviewed.get(nid, 0),
            **node_metrics,
        }

    return {
        "total_rows": total_rows,
        "reviewed_count": len(all_pairs),
        "unreviewed_count": unreviewed_count,
        "nodes_covered": sorted(node_total.keys()),
        "overall": overall,
        "per_node": per_node,
        "disagreements": disagreements,
    }
