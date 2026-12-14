"""Tests for A3 human audit stratified sampler, CSV sheet builder, and kappa importer."""

from __future__ import annotations

import csv
import json
from pathlib import Path
import random
import subprocess
import sys

import pytest

from kevh import overlay, redline, registry, secrets
from kevh.audit import (
    AUDIT_SHEET_COLUMNS,
    DEFAULT_AUDIT_SEED,
    DEFAULT_PER_NODE,
    AuditSecurityError,
    AuditValidationError,
    build_audit_rows,
    classify_stratum,
    compute_agreement_metrics,
    import_audit_csv,
    load_golden_records,
    sample_weight,
    stratified_sample,
    write_audit_sheet_csv,
)
from kevh.bench import abstain


def _load_golden_by_id(repo_root: Path) -> dict[str, dict]:
    path = repo_root / "data" / "public" / "all.jsonl"
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return {rec["sample_id"]: rec for rec in records}


def _write_csv(path: Path, fieldnames: list[str] | tuple[str, ...], rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def test_sampler_covers_all_11_l1_nodes_and_is_reproducible(repo_root: Path) -> None:
    records = load_golden_records(repo_root / "data" / "public" / "all.jsonl")
    assert len(records) == 220

    expected_l1_ids = {node["id"] for node in registry.l1_nodes()}
    assert len(expected_l1_ids) == 5

    sampled_a = stratified_sample(records, per_node=DEFAULT_PER_NODE, seed=DEFAULT_AUDIT_SEED)
    # Shuffle input order to verify sampling is independent of input line ordering.
    shuffled = list(records)
    random.Random(99).shuffle(shuffled)
    sampled_b = stratified_sample(shuffled, per_node=DEFAULT_PER_NODE, seed=DEFAULT_AUDIT_SEED)

    assert len(sampled_a) == 5 * DEFAULT_PER_NODE
    assert 20 <= len(sampled_a) <= 40
    assert [r["sample_id"] for r in sampled_a] == [r["sample_id"] for r in sampled_b]

    sampled_diff_seed = stratified_sample(records, per_node=DEFAULT_PER_NODE, seed=DEFAULT_AUDIT_SEED + 1)
    assert [r["sample_id"] for r in sampled_a] != [r["sample_id"] for r in sampled_diff_seed]

    per_node_counts: dict[str, int] = {}
    for rec in sampled_a:
        nid = rec["node_id"]
        per_node_counts[nid] = per_node_counts.get(nid, 0) + 1
    assert set(per_node_counts.keys()) == expected_l1_ids
    assert all(count >= DEFAULT_PER_NODE for count in per_node_counts.values())

    sampled_8 = stratified_sample(records, per_node=8, seed=DEFAULT_AUDIT_SEED)
    assert len(sampled_8) == 40


def test_sampler_enforces_redline_l1_only(repo_root: Path) -> None:
    records = load_golden_records(repo_root / "data" / "public" / "all.jsonl")
    bad_l0 = dict(records[0], sample_id="WF-02-bad-001", node_id="WF-02")
    bad_l2 = dict(records[0], sample_id="WF-09-bad-001", node_id="WF-09")

    with pytest.raises(redline.RedlineViolation):
        stratified_sample([*records, bad_l0], per_node=6, seed=DEFAULT_AUDIT_SEED)

    with pytest.raises(redline.RedlineViolation):
        stratified_sample([*records, bad_l2], per_node=6, seed=DEFAULT_AUDIT_SEED)


def test_sampler_weights_high_risk_and_boundary_cases_higher(repo_root: Path) -> None:
    records = load_golden_records(repo_root / "data" / "public" / "all.jsonl")

    # Verify individual weight ordering on concrete public golden records.
    wf01_records = [r for r in records if r["node_id"] == "WF-01"]
    wf01_simple_neg = next(r for r in wf01_records if r["label"] == "simple" and r["case_kind"] == "negative")
    wf01_complex_boundary = next(
        r for r in wf01_records if r["label"] == "complex" and r["case_kind"] == "boundary"
    )
    assert abstain.is_high_risk_positive(wf01_complex_boundary) is True
    assert abstain.is_high_risk_positive(wf01_simple_neg) is False
    assert sample_weight(wf01_complex_boundary) > sample_weight(wf01_simple_neg)
    assert classify_stratum(wf01_complex_boundary) == "high_risk_boundary"
    assert classify_stratum(wf01_simple_neg) == "standard"

    # Also verify synthetic score & draft_conflict strata weighting.
    ah06_draft_boundary = {"node_id": "AH-06", "primitive": "classify", "label": "draft_conflict", "case_kind": "boundary"}
    ah06_a_neg = {"node_id": "AH-06", "primitive": "classify", "label": "A", "case_kind": "negative"}
    assert abstain.is_high_risk_positive(ah06_draft_boundary) is True
    assert sample_weight(ah06_draft_boundary) > sample_weight(ah06_a_neg)
    assert classify_stratum(ah06_draft_boundary) == "high_risk_boundary"

    ah05_score0 = {"node_id": "AH-05", "primitive": "score", "label": "0", "case_kind": "negative"}
    ah05_score1_boundary = {"node_id": "AH-05", "primitive": "score", "label": "1", "case_kind": "boundary"}
    ah05_score2_pos = {"node_id": "AH-05", "primitive": "score", "label": "2", "case_kind": "positive"}
    assert sample_weight(ah05_score1_boundary) > sample_weight(ah05_score0)
    assert sample_weight(ah05_score2_pos) > sample_weight(ah05_score0)

    # Across the full stratified sample, priority (high-risk or boundary) share exceeds population share.
    pop_priority = sum(
        1 for r in records if abstain.is_high_risk_positive(r) or r.get("case_kind") == "boundary"
    ) / len(records)
    sampled = stratified_sample(records, per_node=6, seed=DEFAULT_AUDIT_SEED)
    sampled_priority = sum(
        1 for r in sampled if abstain.is_high_risk_positive(r) or r.get("case_kind") == "boundary"
    ) / len(sampled)
    assert sampled_priority > pop_priority


def test_sheet_builder_blocks_secrets_local_paths_urls_and_sec005(
    repo_root: Path,
    tmp_path: Path,
) -> None:
    records = load_golden_records(repo_root / "data" / "public" / "all.jsonl")
    clean_sample = dict(records[0])

    rows = build_audit_rows([clean_sample])
    assert len(rows) == 1
    assert tuple(rows[0].keys()) == AUDIT_SHEET_COLUMNS
    assert rows[0]["reviewer_label"] == ""
    assert rows[0]["reviewer_agreement"] == ""
    assert rows[0]["reviewer_notes"] == ""
    assert rows[0]["status"] == "draft"

    forbidden_payloads = [
        "/" + "Users/" + "alice/private/file.txt",
        "C:\\" + "Users\\" + "alice\\private\\file.txt",
        "https" + "://" + "unallowed.example.invalid/doc",
        "備註：" + "身分" + "已核對",
    ]
    for bad_text in forbidden_payloads:
        tainted = json.loads(json.dumps(clean_sample))
        tainted["state"]["source_excerpt"] = bad_text
        out_csv = tmp_path / "should_not_exist.csv"
        with pytest.raises(AuditSecurityError):
            write_audit_sheet_csv([tainted], out_csv)
        assert not out_csv.exists()


def _mutate_state_value(val: object) -> object:
    if isinstance(val, bool):
        return not val
    if isinstance(val, int):
        return val + 1
    if isinstance(val, float):
        return val + 1.0
    if isinstance(val, str):
        return f"{val} [mutated]"
    if isinstance(val, list):
        return [*val, "__mutated_item__"]
    if isinstance(val, dict):
        return {**val, "__mutated_nested__": True}
    return "__mutated__"


def test_sheet_builder_preserves_all_state_keys_and_reflects_any_mutation(
    repo_root: Path,
) -> None:
    by_id = _load_golden_by_id(repo_root)

    # Explicit regression checks for B1 adversarial cases: rag_query & search/escalation notes
    rag_sample = json.loads(
        json.dumps(next(r for r in by_id.values() if r["node_id"] == "WF-03"))
    )
    rag_sample["state"]["rag_query"] = "如何撰寫 BDD feature spec"
    rag_base = build_audit_rows([rag_sample])[0]
    rag_parsed = json.loads(rag_base["state_summary"])
    assert rag_parsed["rag_query"] == rag_sample["state"]["rag_query"]
    rag_mod = json.loads(json.dumps(rag_sample))
    rag_mod["state"]["rag_query"] = "完全不同的查詢條件"
    rag_changed = build_audit_rows([rag_mod])[0]
    assert rag_changed != rag_base
    assert rag_changed["state_summary"] != rag_base["state_summary"]

    esc_sample = json.loads(
        json.dumps(next(r for r in by_id.values() if r["node_id"] == "WF-08"))
    )
    esc_sample["state"]["l0_search_audit"] = "已搜尋本地檔案與文件"
    esc_sample["state"]["escalation_scope_note"] = "需確認外部規格"
    esc_base = build_audit_rows([esc_sample])[0]
    esc_parsed = json.loads(esc_base["state_summary"])
    assert esc_parsed["l0_search_audit"] == esc_sample["state"]["l0_search_audit"]
    assert esc_parsed["escalation_scope_note"] == esc_sample["state"]["escalation_scope_note"]

    for field, new_val in (
        ("l0_search_audit", "尚未執行任何搜尋"),
        ("escalation_scope_note", "AI 可自行驗證，不需要外部資訊"),
    ):
        esc_mod = json.loads(json.dumps(esc_sample))
        esc_mod["state"][field] = new_val
        esc_changed = build_audit_rows([esc_mod])[0]
        assert esc_changed != esc_base
        assert esc_changed["state_summary"] != esc_base["state_summary"]

    # Exhaustive check across all 5 public L1 nodes: every state key is serialized and any change alters output
    first_by_node: dict[str, dict] = {}
    for rec in by_id.values():
        first_by_node.setdefault(rec["node_id"], rec)
    assert len(first_by_node) == 5

    for nid, sample in sorted(first_by_node.items()):
        base_row = build_audit_rows([sample])[0]
        assert json.loads(base_row["state_summary"]) == sample["state"], f"{nid} state mismatch"
        for key, orig_val in sample["state"].items():
            mutated = json.loads(json.dumps(sample))
            mutated["state"][key] = _mutate_state_value(orig_val)
            mutated_row = build_audit_rows([mutated])[0]
            assert mutated_row != base_row, f"{nid}.{key} mutation did not change exported row"
        added = json.loads(json.dumps(sample))
        added["state"]["node_extra_context"] = "extra"
        assert build_audit_rows([added])[0] != base_row


def test_cohens_kappa_hand_calculated_and_degenerate_cases() -> None:
    # Hand-calculated binary example:
    # n = 10; auto={"true": 6, "false": 4}; rev={"true": 5, "false": 5}
    # pairs: 4 ("true","true"), 3 ("false","false"), 2 ("true","false"), 1 ("false","true")
    # p_o = 7/10 = 0.7
    # p_e = (6/10)*(5/10) + (4/10)*(5/10) = 0.3 + 0.2 = 0.5
    # kappa = (0.7 - 0.5) / (1.0 - 0.5) = 0.4
    pairs = (
        [("true", "true")] * 4
        + [("false", "false")] * 3
        + [("true", "false")] * 2
        + [("false", "true")] * 1
    )
    res = compute_agreement_metrics(pairs, labels=("false", "true"))
    assert res["reviewed_count"] == 10
    assert res["agreement_count"] == 7
    assert res["disagreement_count"] == 3
    assert res["raw_agreement"] == pytest.approx(0.7, abs=1e-12)
    assert res["expected_agreement"] == pytest.approx(0.5, abs=1e-12)
    assert res["cohens_kappa"] == pytest.approx(0.4, abs=1e-12)
    assert res["kappa_status"] == "ok"
    assert res["confusion_matrix"] == {
        "false": {"false": 3, "true": 1},
        "true": {"false": 2, "true": 4},
    }

    # Degenerate single class: p_e == 1.0 -> kappa=None, status="degenerate_single_class"
    single_class = compute_agreement_metrics([("true", "true")] * 6, labels=("false", "true"))
    assert single_class["raw_agreement"] == pytest.approx(1.0)
    assert single_class["expected_agreement"] == pytest.approx(1.0)
    assert single_class["cohens_kappa"] is None
    assert single_class["kappa_status"] == "degenerate_single_class"

    # Insufficient samples: 0 and 1 sample -> kappa=None, status="insufficient_samples"
    empty_res = compute_agreement_metrics([], labels=("false", "true"))
    assert empty_res["raw_agreement"] is None
    assert empty_res["cohens_kappa"] is None
    assert empty_res["kappa_status"] == "insufficient_samples"

    one_res = compute_agreement_metrics([("true", "false")], labels=("false", "true"))
    assert one_res["raw_agreement"] == pytest.approx(0.0)
    assert one_res["cohens_kappa"] is None
    assert one_res["kappa_status"] == "insufficient_samples"


def test_importer_validates_columns_sample_ids_and_labels(
    repo_root: Path,
    tmp_path: Path,
) -> None:
    dataset_path = repo_root / "data" / "public" / "all.jsonl"
    by_id = _load_golden_by_id(repo_root)
    wf01 = [r for r in by_id.values() if r["node_id"] == "WF-01"][:4]
    wf03 = [r for r in by_id.values() if r["node_id"] == "WF-03"][:4]
    selected = wf01 + wf03

    base_csv = tmp_path / "audit.csv"
    write_audit_sheet_csv(selected, base_csv)

    rows = list(csv.DictReader(base_csv.open(encoding="utf-8")))

    # 1. Missing required column
    missing_col_csv = tmp_path / "missing_col.csv"
    _write_csv(
        missing_col_csv,
        [c for c in AUDIT_SHEET_COLUMNS if c != "reviewer_label"],
        [{k: v for k, v in r.items() if k != "reviewer_label"} for r in rows],
    )
    with pytest.raises(AuditValidationError, match="reviewer_label"):
        import_audit_csv(missing_col_csv, dataset_path=dataset_path)

    # 2. Unknown sample_id
    unknown_id_rows = [dict(r) for r in rows]
    unknown_id_rows[0]["sample_id"] = "WF-01-golden-999999"
    unknown_id_rows[0]["reviewer_label"] = unknown_id_rows[0]["auto_label"]
    unknown_id_csv = tmp_path / "unknown_id.csv"
    _write_csv(unknown_id_csv, AUDIT_SHEET_COLUMNS, unknown_id_rows)
    with pytest.raises(AuditValidationError, match="Unknown sample_id"):
        import_audit_csv(unknown_id_csv, dataset_path=dataset_path)

    # 3. Duplicate sample_id
    dup_rows = [dict(r) for r in rows] + [dict(rows[0])]
    dup_csv = tmp_path / "dup.csv"
    _write_csv(dup_csv, AUDIT_SHEET_COLUMNS, dup_rows)
    with pytest.raises(AuditValidationError, match="Duplicate sample_id"):
        import_audit_csv(dup_csv, dataset_path=dataset_path)

    # 4. Illegal reviewer_label (e.g. "invalid_tier" for WF-01)
    bad_label_rows = [dict(r) for r in rows]
    bad_label_rows[0]["reviewer_label"] = "invalid_tier"
    bad_label_csv = tmp_path / "bad_label.csv"
    _write_csv(bad_label_csv, AUDIT_SHEET_COLUMNS, bad_label_rows)
    with pytest.raises(AuditValidationError, match="Invalid reviewer_label"):
        import_audit_csv(bad_label_csv, dataset_path=dataset_path)

    # 5. Partial review vs require_complete=True
    partial_rows = [dict(r) for r in rows]
    for r in partial_rows[:-1]:
        r["reviewer_label"] = r["auto_label"]
    partial_csv = tmp_path / "partial.csv"
    _write_csv(partial_csv, AUDIT_SHEET_COLUMNS, partial_rows)

    with pytest.raises(AuditValidationError, match="Missing reviewer_label"):
        import_audit_csv(partial_csv, require_complete=True, dataset_path=dataset_path)

    partial_report = import_audit_csv(partial_csv, require_complete=False, dataset_path=dataset_path)
    assert partial_report["total_rows"] == 8
    assert partial_report["reviewed_count"] == 7
    assert partial_report["unreviewed_count"] == 1
    assert partial_report["overall"]["raw_agreement"] == pytest.approx(1.0)


def test_importer_rejects_duplicate_header_columns(repo_root: Path, tmp_path: Path) -> None:
    dataset_path = repo_root / "data" / "public" / "all.jsonl"
    by_id = _load_golden_by_id(repo_root)
    wf01 = [r for r in by_id.values() if r["node_id"] == "WF-01"][:2]

    base_csv = tmp_path / "base.csv"
    write_audit_sheet_csv(wf01, base_csv)
    rows = list(csv.DictReader(base_csv.open(encoding="utf-8")))

    # Duplicate required column: two reviewer_label columns with conflicting values
    dup_req_csv = tmp_path / "dup_reviewer_label.csv"
    with dup_req_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["sample_id", "node_id", "primitive", "auto_label", "reviewer_label", "reviewer_label"])
        for row in rows:
            writer.writerow([
                row["sample_id"],
                row["node_id"],
                row["primitive"],
                row["auto_label"],
                "simple" if row["auto_label"] != "simple" else "complex",
                row["auto_label"],
            ])
    with pytest.raises(AuditValidationError, match="Duplicate CSV columns.*reviewer_label"):
        import_audit_csv(dup_req_csv, dataset_path=dataset_path)

    # Duplicate optional column: two reviewer_notes columns
    dup_opt_csv = tmp_path / "dup_notes.csv"
    with dup_opt_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(
            ["sample_id", "node_id", "primitive", "auto_label", "reviewer_label", "reviewer_notes", "reviewer_notes"]
        )
        for row in rows:
            writer.writerow([
                row["sample_id"],
                row["node_id"],
                row["primitive"],
                row["auto_label"],
                row["auto_label"],
                "first",
                "second",
            ])
    with pytest.raises(AuditValidationError, match="Duplicate CSV columns.*reviewer_notes"):
        import_audit_csv(dup_opt_csv, dataset_path=dataset_path)


def test_importer_synthetic_multi_node_report(repo_root: Path, tmp_path: Path) -> None:
    dataset_path = repo_root / "data" / "public" / "all.jsonl"
    by_id = _load_golden_by_id(repo_root)
    wf01 = [r for r in by_id.values() if r["node_id"] == "WF-01"][:4]
    # Make WF-03 degenerate_single_class explicitly using all-"true" WF-03 samples
    wf03_true = [r for r in by_id.values() if r["node_id"] == "WF-03" and r["label"] == "true"][:4]

    csv_path = tmp_path / "reviewed.csv"
    write_audit_sheet_csv(wf01 + wf03_true, csv_path)
    rows = list(csv.DictReader(csv_path.open(encoding="utf-8")))
    for idx, row in enumerate(rows):
        if row["node_id"] == "WF-01":
            row["reviewer_label"] = (
                row["auto_label"] if idx < 3 else ("simple" if row["auto_label"] != "simple" else "complex")
            )
        else:
            row["reviewer_label"] = "true"
    _write_csv(csv_path, AUDIT_SHEET_COLUMNS, rows)

    report = import_audit_csv(csv_path, dataset_path=dataset_path)
    assert report["total_rows"] == 8
    assert report["reviewed_count"] == 8
    assert report["unreviewed_count"] == 0
    assert report["overall"]["raw_agreement"] == pytest.approx(7 / 8)
    assert report["overall"]["kappa_status"] == "ok"
    assert report["per_node"]["WF-03"]["kappa_status"] == "degenerate_single_class"
    assert report["per_node"]["WF-03"]["cohens_kappa"] is None
    assert report["per_node"]["WF-01"]["raw_agreement"] == pytest.approx(0.75)
    assert len(report["disagreements"]) == 1


def test_cli_scripts_end_to_end(repo_root: Path, tmp_path: Path) -> None:
    out_csv = tmp_path / "sheet.csv"
    build_cmd = [
        sys.executable,
        str(repo_root / "scripts" / "build_human_audit_sheet.py"),
        "--input",
        "data/public/all.jsonl",
        "--per-node",
        "7",
        "--seed",
        str(DEFAULT_AUDIT_SEED),
        "--output",
        str(out_csv),
        "--json",
    ]
    res_build = subprocess.run(build_cmd, cwd=str(repo_root), capture_output=True, text=True, check=False)
    assert res_build.returncode == 0, res_build.stderr
    build_payload = json.loads(res_build.stdout)
    assert build_payload["total_sampled"] == 35
    assert len(build_payload["nodes_covered"]) == 5

    # Fill synthetic reviewer labels and run import_human_audit.py
    rows = list(csv.DictReader(out_csv.open(encoding="utf-8")))
    for row in rows:
        row["reviewer_label"] = row["auto_label"]
    reviewed_csv = tmp_path / "reviewed.csv"
    _write_csv(reviewed_csv, AUDIT_SHEET_COLUMNS, rows)

    out_json = tmp_path / "audit-summary.json"
    import_cmd = [
        sys.executable,
        str(repo_root / "scripts" / "import_human_audit.py"),
        str(reviewed_csv),
        "--dataset",
        "data/public/all.jsonl",
        "--output-json",
        str(out_json),
        "--json",
    ]
    res_import = subprocess.run(import_cmd, cwd=str(repo_root), capture_output=True, text=True, check=False)
    assert res_import.returncode == 0, res_import.stderr
    imported = json.loads(res_import.stdout)
    assert imported["total_rows"] == 35
    assert imported["reviewed_count"] == 35
    assert imported["overall"]["raw_agreement"] == pytest.approx(1.0)
    assert imported["overall"]["kappa_status"] == "ok"
    assert out_json.is_file()


def test_committed_human_audit_sheet_exists_and_passes_secret_scan(repo_root: Path) -> None:
    if not overlay.is_private_mode(repo_root):
        pytest.skip("private-only: reports/human-audit-sheet.csv moved to .private/")
    sheet_path = overlay.overlay_path("reports/human-audit-sheet.csv", repo_root=repo_root)
    assert sheet_path.is_file(), f"Missing generated audit sheet: {sheet_path}"

    with sheet_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        assert tuple(reader.fieldnames or ()) == AUDIT_SHEET_COLUMNS
        rows = list(reader)

    expected_l1_ids = {node["id"] for node in registry.l1_nodes()}
    assert len(expected_l1_ids) >= 5
    assert len(rows) >= len(expected_l1_ids) * 6

    per_node: dict[str, int] = {}
    for row in rows:
        nid = row["node_id"]
        redline.assert_l1(nid)
        per_node[nid] = per_node.get(nid, 0) + 1
        assert row["status"] == "draft"
        assert row["reviewer_label"] == ""
        assert row["reviewer_agreement"] == ""
        assert row["reviewer_notes"] == ""

    assert set(per_node.keys()) == expected_l1_ids
    assert all(count >= 6 for count in per_node.values())

    findings = secrets.scan_file(
        sheet_path,
        patterns=secrets.load_patterns(),
        display_path="reports/human-audit-sheet.csv",
        allowed_url_prefixes=(),
    )
    assert findings == [], f"Secret scan findings in human-audit-sheet.csv: {findings}"


def test_sampler_and_audit_sheet_public_5_wf_nodes_20_samples(
    repo_root: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Human audit sampler works dynamically on 5 WF-* public nodes with 20 golden samples."""
    all_nodes_cfg = json.loads((repo_root / "config" / "nodes.json").read_text(encoding="utf-8"))
    wf_nodes = [n for n in all_nodes_cfg["nodes"] if str(n["id"]).startswith("WF-")]
    wf_l1_ids = [str(n["id"]) for n in wf_nodes if n.get("tier") == "L1"]
    assert wf_l1_ids == ["WF-01", "WF-03", "WF-08", "WF-12", "WF-15"]

    records = [
        rec
        for rec in load_golden_records(repo_root / "data" / "public" / "all.jsonl")
        if rec["node_id"] in wf_l1_ids
    ]

    pub_repo = tmp_path / "pub_repo"
    (pub_repo / "config").mkdir(parents=True)
    (pub_repo / "config" / "nodes.json").write_text(
        json.dumps({"schema_version": 1, "nodes": wf_nodes}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (pub_repo / "config" / "secret_patterns.txt").write_text(
        (repo_root / "config" / "secret_patterns.txt").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    monkeypatch.setenv("KEVH_REPO_ROOT", str(pub_repo))
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", "")
    assert [str(n["id"]) for n in registry.l1_nodes()] == wf_l1_ids
    subset_20: list[dict] = []
    for nid in wf_l1_ids:
        subset_20.extend([r for r in records if r["node_id"] == nid][:4])
    assert len(subset_20) == 20
    (pub_repo / "data" / "golden").mkdir(parents=True)
    (pub_repo / "data" / "golden" / "all.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in subset_20) + "\n",
        encoding="utf-8",
    )

    sampled = stratified_sample(subset_20, per_node=2, seed=DEFAULT_AUDIT_SEED)
    assert len(sampled) == 10
    assert {r["node_id"] for r in sampled} == set(wf_l1_ids)

    csv_path = tmp_path / "public_audit.csv"
    write_audit_sheet_csv(sampled, csv_path)
    rows = list(csv.DictReader(csv_path.open(encoding="utf-8")))
    assert len(rows) == 10
    for row in rows:
        row["reviewer_label"] = row["auto_label"]
    _write_csv(csv_path, AUDIT_SHEET_COLUMNS, rows)
    report = import_audit_csv(csv_path)
    assert report["total_rows"] == 10
    assert report["reviewed_count"] == 10
    assert report["overall"]["raw_agreement"] == pytest.approx(1.0)
