"""Incremental dataset builder, validator, and --check verifier for M4."""

from __future__ import annotations

from collections import Counter, defaultdict
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType
from typing import Any, Mapping, Sequence

from kevh import overlay, redline, registry, secrets
from kevh.dataset.extractors import EXTRACTORS_BY_NODE_ID, L1_EXTRACTOR_MODULES
from kevh.dataset.leakage import DEFAULT_NEAR_DUP_THRESHOLD, DEFAULT_SHINGLE_K, check_all_leakage
from kevh.dataset.schema import (
    ASSUMPTION_A3_DISCLOSURE,
    DRAFT_CONFLICT_NOTE,
    DRAFT_STATUS,
    SourceDoc,
    check_answer_leakage,
    load_l1_nodes_by_id,
    sha256_file,
    validate_sample,
)
from kevh.dataset.sources import load_source_docs

MIN_GOLDEN_PER_NODE = 40
# Retained for backward-compatible imports; runtime validation derives expected L1 nodes from config.
EXPECTED_L1_NODE_COUNT = 11

# Verified corpus facts from spike-06 / ai-harness (read-only baseline)
RULING_CORPUS_DISCLOSURE: dict[str, Any] = {
    "approved_rulings": 0,
    "draft_rulings": 43,
    "m08_draft_rulings": 29,
    "m09_draft_rulings": 14,
    "harness_last_pull": "2026-12-10",
    "harness_freshness": "possibly stale",
    "gas_docs_path": "SOURCE_UNAVAILABLE",
    "finding_c_permitted": False,
}

SOURCE_ROLE_DISCLOSURE: dict[str, str] = {
    "direct_decision_excerpt": (
        "真實唯讀來源摘錄本身即為核心待判斷內容（decision_core），不含跨 split 重複之假設模板。"
    ),
    "paired_target_and_excerpt": (
        "真實唯讀來源摘錄與各 split 互斥之配對情境組合：AH-05／GAS-09 配對查詢與 BDD 目標情境"
        "（相關度分數由純確定性規則計算）；AH-06 配對各 split 互斥之 PR 審查發現提案"
        "（finding_proposal，golden 針對具 review_impact C/B 之真實裁示條文與真實 Build 異動條目，"
        "train／val 採互斥 PR 發現提案，並由子句級雙條件合取與 UX 規則確定性分類）；AH-07 配對合成之"
        " L0 查核／阻塞／升級分流情境（SPLIT_TRIAGE_CONTEXTS，各 split 互斥）。所有 source_sha256"
        " 僅對應真實唯讀來源摘錄檔，合成配對之查詢、BDD 目標、PR 審查發現提案與查核／升級敘述屬規則"
        "配對構造而非歷史事件記錄，且全程零序號依賴。"
    ),
}

PROVENANCE_DISCLOSURE: dict[str, Any] = {
    "source_sha256_scope": (
        "100% 樣本之 source_sha256 皆對應外部唯讀來源檔案的實算 SHA-256 雜湊值（涵蓋 source_excerpt），"
        "不代表合成配對之查詢、BDD 目標、AH-06 PR 審查發現提案或 AH-07 查核／升級敘述曾為實際發生之歷史事件記錄。"
    ),
    "paired_synthetic_contexts": {
        "AH-05": {
            "source_role": "paired_target_and_excerpt",
            "synthetic_fields": ["rag_query", "query_module"],
            "assumption": (
                "以各 split 互斥之查詢庫（SPLIT_QUERY_BANKS）與真實規格摘錄配對，"
                "相關度分數（0–3）由純確定性模組與詞彙規則計算。"
            ),
        },
        "AH-06": {
            "source_role": "paired_target_and_excerpt",
            "synthetic_fields": ["finding_proposal"],
            "assumption": (
                "以各 split 互斥之 PR 審查發現提案（GOLDEN_RULING_FINDING_PROPOSALS／SPLIT_FINDING_PROPOSALS，"
                "並含 build-changelog-127-triage 真實 Build 異動條目）與真實唯讀裁示／規格／變更紀錄摘錄配對"
                "（排除 review_impact: none 純說明與術語表，並剝除 review_impact 字面避免洩漏）；"
                "source_sha256 對應真實摘錄檔，配對之 finding_proposal 屬規則配對構造而非歷史 PR 事件記錄。"
            ),
        },
        "AH-07": {
            "source_role": "paired_target_and_excerpt",
            "synthetic_fields": [
                "issue_summary",
                "l0_search_audit",
                "blocking_assessment",
                "escalation_scope_note",
            ],
            "assumption": (
                "以各 split 互斥之合成 L0 查核／阻塞／升級配對情境（SPLIT_TRIAGE_CONTEXTS）與真實唯讀摘錄配對，"
                "藉以構造問 Uria 四條件全滿與缺任一條件之邊界例；source_sha256 對應真實摘錄檔，"
                "合成查核與升級敘述屬規則配對構造而非歷史事件記錄。"
            ),
        },
        "GAS-09": {
            "source_role": "paired_target_and_excerpt",
            "synthetic_fields": ["target_bdd_scenario", "target_module"],
            "assumption": (
                "以各 split 互斥之 BDD 目標情境庫（SPLIT_BDD_TARGETS）與真實 GAS 程式碼區塊配對，"
                "相關度分數（0–3）由純確定性模組與符號規則計算。"
            ),
        },
    },
}


def _shared_code_fingerprint(repo_root: Path | None = None) -> str:
    """Hash shared dataset code files so code edits automatically invalidate cache."""
    dataset_dir = Path(__file__).resolve().parent
    hasher = hashlib.sha256()
    overlay_common = (
        overlay.overlay_path("extractors/_common.py", repo_root=repo_root)
        if repo_root is not None and overlay.is_private_mode(repo_root)
        else None
    )
    for rel in ("schema.py", "sources.py", "leakage.py", "extractors/_common.py"):
        if rel == "extractors/_common.py" and overlay_common is not None and overlay_common.is_file():
            target = overlay_common
        else:
            target = dataset_dir / rel
        hasher.update(rel.encode("utf-8"))
        hasher.update(b":")
        hasher.update(sha256_file(target).encode("utf-8"))
        hasher.update(b"\n")
    return hasher.hexdigest()


def _node_cache_signature(
    node_id: str,
    docs: Sequence[SourceDoc],
    shared_fp: str,
    *,
    module: Any | None = None,
) -> dict[str, Any]:
    active_mod = EXTRACTORS_BY_NODE_ID[node_id] if module is None else module
    mod_file = Path(active_mod.__file__).resolve()
    return {
        "extractor_sha256": sha256_file(mod_file),
        "shared_code_sha256": shared_fp,
        "sources": {doc.source_ref: doc.source_sha256 for doc in docs},
        "splits": {doc.source_ref: doc.split for doc in docs},
    }


def _load_cache(cache_path: Path | None) -> dict[str, Any]:
    if cache_path is None or not cache_path.is_file():
        return {}
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_cache(cache_path: Path, cache_data: Mapping[str, Any]) -> None:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(
        json.dumps(cache_data, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _render_jsonl(samples: Sequence[Mapping[str, Any]]) -> str:
    lines = [json.dumps(sample, ensure_ascii=False, sort_keys=True) for sample in samples]
    return "\n".join(lines) + ("\n" if lines else "")


def _load_overlay_module(module_name: str, file_path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(module_name, file_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Failed to load overlay extractor module spec: {file_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = mod
    try:
        spec.loader.exec_module(mod)
    except Exception:
        sys.modules.pop(module_name, None)
        raise
    return mod


def _resolve_output_root(base_root: Path, output_root: Path | None) -> Path:
    """Resolve dataset output/check root: explicit override > active private overlay > repo root."""
    if output_root is not None:
        return Path(output_root).resolve()
    pdir = overlay.private_dir(base_root)
    if pdir is not None:
        return pdir
    return base_root


def _resolve_active_extractor_modules(
    l1_nodes_by_id: Mapping[str, Mapping[str, Any]],
    *,
    repo_root: Path | None = None,
) -> list[Any]:
    """Resolve active L1 extractor modules for registered L1 nodes in canonical order.

    In private overlay mode, prefer overlay extractors in ``<private_dir>/extractors/``
    when present so historical private datasets stay contract-aligned while public mode
    always uses the sanitized public extractors in ``src/kevh/dataset/extractors/``.
    """
    if not l1_nodes_by_id:
        raise ValueError("No L1 nodes registered in config/nodes.json (active L1 node set is empty).")

    missing_extractors = sorted(
        node_id for node_id in l1_nodes_by_id if node_id not in EXTRACTORS_BY_NODE_ID
    )
    if missing_extractors:
        raise RuntimeError(
            "Registered L1 nodes in config/nodes.json missing extractor module(s): "
            + ", ".join(missing_extractors)
        )

    active_modules = [m for m in L1_EXTRACTOR_MODULES if m.NODE_ID in l1_nodes_by_id]
    seen_ids = {m.NODE_ID for m in active_modules}
    for node_id in sorted(l1_nodes_by_id):
        if node_id not in seen_ids:
            active_modules.append(EXTRACTORS_BY_NODE_ID[node_id])

    if repo_root is None or not overlay.is_private_mode(repo_root):
        return active_modules

    overlay_common_path = overlay.overlay_path("extractors/_common.py", repo_root=repo_root)
    overlay_common_mod = (
        _load_overlay_module("kevh.dataset.extractors._overlay_common", overlay_common_path)
        if overlay_common_path is not None and overlay_common_path.is_file()
        else None
    )

    resolved: list[Any] = []
    common_key = "kevh.dataset.extractors._common"
    orig_common = sys.modules.get(common_key)
    try:
        if overlay_common_mod is not None:
            sys.modules[common_key] = overlay_common_mod
        for pub_mod in active_modules:
            mod_file = getattr(pub_mod, "__file__", None)
            ov_path = (
                overlay.overlay_path(f"extractors/{Path(mod_file).name}", repo_root=repo_root)
                if mod_file
                else None
            )
            if ov_path is not None and ov_path.is_file():
                resolved.append(
                    _load_overlay_module(f"kevh.dataset.extractors._overlay_{ov_path.stem}", ov_path)
                )
            else:
                resolved.append(pub_mod)
    finally:
        if orig_common is None:
            sys.modules.pop(common_key, None)
        else:
            sys.modules[common_key] = orig_common

    return resolved


def _parse_jsonl(path: Path) -> list[dict[str, Any]]:
    raw = path.read_text(encoding="utf-8")
    items: list[dict[str, Any]] = []
    for line_no, line in enumerate(raw.splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        obj = json.loads(stripped)
        if not isinstance(obj, dict):
            raise ValueError(f"{path}:{line_no} is not a JSON object")
        items.append(obj)
    return items


def build_validation_report(
    all_samples: Sequence[Mapping[str, Any]],
    *,
    l1_nodes_by_id: Mapping[str, Mapping[str, Any]],
    secret_patterns: Sequence[secrets.SecretPattern] | None = None,
    near_dup_threshold: float = DEFAULT_NEAR_DUP_THRESHOLD,
    shingle_k: int = DEFAULT_SHINGLE_K,
) -> dict[str, Any]:
    """Compute the deterministic reports/dataset-validation.json structure."""
    patterns = secrets.load_patterns() if secret_patterns is None else list(secret_patterns)

    validation_errors: list[str] = []
    per_node_samples: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    split_totals: Counter[str] = Counter()
    source_role_totals: Counter[str] = Counter()
    valid_sha_count = 0
    draft_status_count = 0
    conflict_note_count = 0
    finding_c_count = 0
    answer_leak_count = 0
    secret_findings_count = 0

    serialized_lines: list[str] = []
    for sample in all_samples:
        errs = validate_sample(
            sample,
            l1_nodes_by_id=l1_nodes_by_id,
            secret_patterns=patterns,
            check_secrets=False,
        )
        validation_errors.extend(errs)
        node_id = str(sample.get("node_id", ""))
        split = str(sample.get("split", ""))
        per_node_samples[node_id].append(sample)
        split_totals[split] += 1
        source_role_totals[str(sample.get("source_role", "unspecified"))] += 1

        sha_val = str(sample.get("source_sha256", ""))
        if len(sha_val) == 64 and all(c in "0123456789abcdef" for c in sha_val):
            valid_sha_count += 1
        if sample.get("status") == DRAFT_STATUS:
            draft_status_count += 1
        if sample.get("conflict_note") == DRAFT_CONFLICT_NOTE:
            conflict_note_count += 1
        if node_id == "AH-06" and str(sample.get("label", "")).strip().upper() == "C":
            finding_c_count += 1
        answer_leak_count += len(check_answer_leakage(node_id, sample.get("state")))

        serialized_lines.append(json.dumps(sample, ensure_ascii=False, sort_keys=True))

    batch_secret_findings = secrets.scan_text(
        "\n".join(serialized_lines),
        patterns=patterns,
        file_path="<dataset-batch>",
    )
    secret_findings_count = len(batch_secret_findings)
    if secret_findings_count > 0:
        rules = ", ".join(sorted({f["rule_id"] for f in batch_secret_findings}))
        validation_errors.append(f"dataset-batch: {secret_findings_count} secret finding(s) ({rules})")

    leakage = check_all_leakage(
        all_samples,
        near_dup_threshold=near_dup_threshold,
        shingle_k=shingle_k,
    )

    if not l1_nodes_by_id:
        raise ValueError("Registered L1 node set (l1_nodes_by_id) must not be empty.")

    present_nodes = sorted(per_node_samples.keys())
    expected_nodes = sorted(l1_nodes_by_id.keys())
    l1_exact_match = present_nodes == expected_nodes

    per_node_report: dict[str, Any] = {}
    golden_threshold_ok = True
    canonical_order = [m.NODE_ID for m in L1_EXTRACTOR_MODULES if m.NODE_ID in l1_nodes_by_id]
    canonical_set = set(canonical_order)
    ordered_node_ids = canonical_order + sorted(
        nid for nid in l1_nodes_by_id if nid not in canonical_set
    )
    for node_id in ordered_node_ids:
        node_samples = per_node_samples.get(node_id, [])
        node_splits = Counter(str(s["split"]) for s in node_samples)
        node_labels = Counter(str(s["label"]) for s in node_samples)
        node_kinds = Counter(str(s.get("case_kind", "unknown")) for s in node_samples)
        node_roles = Counter(str(s.get("source_role", "unspecified")) for s in node_samples)
        unique_hashes = sorted({str(s["source_sha256"]) for s in node_samples})
        unique_refs = sorted({str(s["source_ref"]) for s in node_samples})
        unique_groups = len({str(s.get("scenario_group_id", "")) for s in node_samples if s.get("scenario_group_id")})
        golden_n = node_splits.get("golden", 0)
        if golden_n < MIN_GOLDEN_PER_NODE:
            golden_threshold_ok = False
        per_node_report[node_id] = {
            "primitive": l1_nodes_by_id[node_id]["primitive"],
            "threshold": l1_nodes_by_id[node_id]["threshold"],
            "total": len(node_samples),
            "splits": {
                "golden": golden_n,
                "train": node_splits.get("train", 0),
                "val": node_splits.get("val", 0),
            },
            "golden_min_met": golden_n >= MIN_GOLDEN_PER_NODE,
            "label_distribution": dict(sorted(node_labels.items())),
            "case_kind_distribution": dict(sorted(node_kinds.items())),
            "source_role_distribution": dict(sorted(node_roles.items())),
            "distinct_scenario_groups": unique_groups,
            "distinct_source_files": len(unique_refs),
            "distinct_source_sha256": len(unique_hashes),
            "source_refs": unique_refs,
        }

    total_samples = len(all_samples)
    sha_coverage = round(valid_sha_count / float(total_samples), 6) if total_samples else 0.0
    draft_coverage = round(draft_status_count / float(total_samples), 6) if total_samples else 0.0
    conflict_note_coverage = (
        round(conflict_note_count / float(total_samples), 6) if total_samples else 0.0
    )

    overall_ok = (
        total_samples > 0
        and l1_exact_match
        and golden_threshold_ok
        and len(validation_errors) == 0
        and sha_coverage == 1.0
        and draft_coverage == 1.0
        and conflict_note_coverage == 1.0
        and finding_c_count == 0
        and answer_leak_count == 0
        and secret_findings_count == 0
        and bool(leakage["ok"])
    )

    return {
        "schema_version": 2,
        "ok": overall_ok,
        "assumption_a3": ASSUMPTION_A3_DISCLOSURE,
        "provenance_disclosure": dict(PROVENANCE_DISCLOSURE),
        "ruling_corpus_disclosure": dict(RULING_CORPUS_DISCLOSURE),
        "source_role_disclosure": dict(SOURCE_ROLE_DISCLOSURE),
        "source_role_distribution": dict(sorted(source_role_totals.items())),
        "node_guard": {
            "expected_l1_nodes": expected_nodes,
            "present_nodes": present_nodes,
            "l1_node_count": len(present_nodes),
            "l1_exact_match": l1_exact_match,
            "l0_or_l2_leaked_nodes": sorted(set(present_nodes) - set(expected_nodes)),
            "min_golden_per_node": MIN_GOLDEN_PER_NODE,
            "all_nodes_meet_golden_min": golden_threshold_ok,
        },
        "totals": {
            "all": total_samples,
            "golden": split_totals.get("golden", 0),
            "train": split_totals.get("train", 0),
            "val": split_totals.get("val", 0),
        },
        "coverage": {
            "source_sha256_coverage": sha_coverage,
            "draft_status_coverage": draft_coverage,
            "conflict_note_coverage": conflict_note_coverage,
            "finding_c_count": finding_c_count,
            "answer_leak_count": answer_leak_count,
            "secret_scan_findings": secret_findings_count,
            "validation_error_count": len(validation_errors),
        },
        "leakage": leakage,
        "per_node": per_node_report,
    }


def extract_all_samples(
    *,
    repo_root: Path | None = None,
    root_overrides: Mapping[str, Path] | None = None,
    cache_path: Path | None = None,
    use_cache: bool = True,
) -> tuple[list[dict[str, Any]], dict[str, str], dict[str, Any]]:
    """Run active L1 extractors with optional source_sha256 incremental caching."""
    base_root = registry.find_repo_root() if repo_root is None else Path(repo_root).resolve()
    l1_nodes_by_id = load_l1_nodes_by_id(base_root)
    active_modules = _resolve_active_extractor_modules(l1_nodes_by_id, repo_root=base_root)

    patterns = secrets.load_patterns(base_root / "config" / "secret_patterns.txt")
    shared_fp = _shared_code_fingerprint(base_root)
    prior_cache = _load_cache(cache_path) if use_cache else {}
    new_cache: dict[str, Any] = {"schema_version": 1, "nodes": {}}
    prior_nodes = prior_cache.get("nodes", {}) if isinstance(prior_cache.get("nodes"), dict) else {}

    all_samples: list[dict[str, Any]] = []
    cache_status: dict[str, str] = {}

    for module in active_modules:
        node_id = module.NODE_ID
        redline.assert_l1(node_id, path=base_root / "config" / "nodes.json")
        docs = load_source_docs(
            module.SOURCE_SPECS,
            repo_root=base_root,
            root_overrides=root_overrides,
        )
        sig = _node_cache_signature(node_id, docs, shared_fp, module=module)
        cached_entry = prior_nodes.get(node_id)

        if (
            use_cache
            and isinstance(cached_entry, dict)
            and cached_entry.get("signature") == sig
            and isinstance(cached_entry.get("samples"), list)
        ):
            node_samples = list(cached_entry["samples"])
            cache_status[node_id] = "cached"
        else:
            node_samples = module.extract(
                docs,
                node_meta=l1_nodes_by_id[node_id],
                secret_patterns=patterns,
            )
            cache_status[node_id] = "recomputed"

        all_samples.extend(node_samples)
        new_cache["nodes"][node_id] = {
            "signature": sig,
            "samples": node_samples,
        }

    return all_samples, cache_status, new_cache


def build_dataset(
    *,
    repo_root: Path | None = None,
    output_root: Path | None = None,
    root_overrides: Mapping[str, Path] | None = None,
    cache_path: Path | None = None,
    use_cache: bool = True,
) -> dict[str, Any]:
    """Build golden/train/val JSONL files and validation report atomically & idempotently."""
    base_root = registry.find_repo_root() if repo_root is None else Path(repo_root).resolve()
    out_root = _resolve_output_root(base_root, output_root)
    resolved_cache = (
        cache_path
        if cache_path is not None
        else (out_root / ".scratch" / "dataset_cache.json")
    )

    l1_nodes_by_id = load_l1_nodes_by_id(base_root)
    active_modules = _resolve_active_extractor_modules(l1_nodes_by_id, repo_root=base_root)
    patterns = secrets.load_patterns(base_root / "config" / "secret_patterns.txt")

    all_samples, cache_status, new_cache = extract_all_samples(
        repo_root=base_root,
        root_overrides=root_overrides,
        cache_path=resolved_cache,
        use_cache=use_cache,
    )

    report = build_validation_report(
        all_samples,
        l1_nodes_by_id=l1_nodes_by_id,
        secret_patterns=patterns,
    )
    if not report["ok"]:
        raise RuntimeError(
            "Dataset build failed validation gates: "
            + json.dumps(
                {
                    "node_guard": report["node_guard"],
                    "coverage": report["coverage"],
                    "leakage_ok": report["leakage"]["ok"],
                },
                ensure_ascii=False,
            )
        )

    golden_dir = out_root / "data" / "golden"
    lora_dir = out_root / "data" / "lora"
    reports_dir = out_root / "reports"
    golden_dir.mkdir(parents=True, exist_ok=True)
    lora_dir.mkdir(parents=True, exist_ok=True)
    reports_dir.mkdir(parents=True, exist_ok=True)

    golden_all: list[dict[str, Any]] = []
    train_all: list[dict[str, Any]] = []
    val_all: list[dict[str, Any]] = []
    golden_by_node: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for sample in all_samples:
        split = sample["split"]
        if split == "golden":
            golden_all.append(sample)
            golden_by_node[sample["node_id"]].append(sample)
        elif split == "train":
            train_all.append(sample)
        elif split == "val":
            val_all.append(sample)

    for module in active_modules:
        node_id = module.NODE_ID
        node_golden = golden_by_node[node_id]
        (golden_dir / f"{node_id}.jsonl").write_text(
            _render_jsonl(node_golden),
            encoding="utf-8",
        )

    (golden_dir / "all.jsonl").write_text(_render_jsonl(golden_all), encoding="utf-8")
    (lora_dir / "train.jsonl").write_text(_render_jsonl(train_all), encoding="utf-8")
    (lora_dir / "val.jsonl").write_text(_render_jsonl(val_all), encoding="utf-8")

    report_text = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    report_findings = secrets.scan_text(report_text, patterns=patterns, file_path="reports/dataset-validation.json")
    if report_findings:
        raise RuntimeError(
            f"Secret scan rejected reports/dataset-validation.json ({len(report_findings)} findings)."
        )
    (reports_dir / "dataset-validation.json").write_text(report_text, encoding="utf-8")

    if use_cache:
        _save_cache(resolved_cache, new_cache)

    return {
        "ok": True,
        "cache_status": cache_status,
        "report": report,
    }


def check_dataset(
    *,
    repo_root: Path | None = None,
    output_root: Path | None = None,
    root_overrides: Mapping[str, Path] | None = None,
) -> dict[str, Any]:
    """Verify existing on-disk JSONL datasets and report without modifying any files."""
    base_root = registry.find_repo_root() if repo_root is None else Path(repo_root).resolve()
    out_root = _resolve_output_root(base_root, output_root)

    l1_nodes_by_id = load_l1_nodes_by_id(base_root)
    active_modules = _resolve_active_extractor_modules(l1_nodes_by_id, repo_root=base_root)

    errors: list[str] = []
    golden_dir = out_root / "data" / "golden"
    lora_dir = out_root / "data" / "lora"
    report_path = out_root / "reports" / "dataset-validation.json"

    expected_files: list[Path] = [
        golden_dir / f"{m.NODE_ID}.jsonl" for m in active_modules
    ] + [
        golden_dir / "all.jsonl",
        lora_dir / "train.jsonl",
        lora_dir / "val.jsonl",
        report_path,
    ]
    for path in expected_files:
        if not path.is_file():
            errors.append(f"Missing required artifact: {path.relative_to(out_root).as_posix()}")

    if errors:
        return {"ok": False, "errors": errors}

    patterns = secrets.load_patterns(base_root / "config" / "secret_patterns.txt")

    # 1. Validate on-disk files directly
    disk_golden_all = _parse_jsonl(golden_dir / "all.jsonl")
    disk_train_all = _parse_jsonl(lora_dir / "train.jsonl")
    disk_val_all = _parse_jsonl(lora_dir / "val.jsonl")

    disk_per_node_golden: list[dict[str, Any]] = []
    for module in active_modules:
        node_path = golden_dir / f"{module.NODE_ID}.jsonl"
        node_rows = _parse_jsonl(node_path)
        for row in node_rows:
            if row.get("node_id") != module.NODE_ID or row.get("split") != "golden":
                errors.append(f"{node_path.name}: unexpected node_id/split in {row.get('sample_id')}")
        disk_per_node_golden.extend(node_rows)

    if disk_per_node_golden != disk_golden_all:
        errors.append("data/golden/all.jsonl does not match concatenation of per-node golden JSONL files.")

    disk_combined = disk_golden_all + disk_train_all + disk_val_all
    disk_report_recomputed = build_validation_report(
        disk_combined,
        l1_nodes_by_id=l1_nodes_by_id,
        secret_patterns=patterns,
    )
    if not disk_report_recomputed["ok"]:
        errors.append("On-disk dataset failed validation gates.")

    try:
        disk_report_saved = json.loads(report_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        errors.append(f"Invalid JSON in reports/dataset-validation.json: {exc}")
        disk_report_saved = None

    if disk_report_saved != disk_report_recomputed:
        errors.append("reports/dataset-validation.json does not match on-disk dataset content.")

    # 2. Re-extract from current read-only sources in memory (zero disk writes) to verify freshness
    fresh_samples, _, _ = extract_all_samples(
        repo_root=base_root,
        root_overrides=root_overrides,
        use_cache=False,
    )
    fresh_golden = [s for s in fresh_samples if s["split"] == "golden"]
    fresh_train = [s for s in fresh_samples if s["split"] == "train"]
    fresh_val = [s for s in fresh_samples if s["split"] == "val"]

    if disk_golden_all != fresh_golden:
        errors.append("data/golden/all.jsonl is out of date with read-only sources.")
    if disk_train_all != fresh_train:
        errors.append("data/lora/train.jsonl is out of date with read-only sources.")
    if disk_val_all != fresh_val:
        errors.append("data/lora/val.jsonl is out of date with read-only sources.")

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "report": disk_report_recomputed,
    }
