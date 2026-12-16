"""M2 verifier gate tests: reject invalid L2 baselines and enforce golden SHA-256."""

from __future__ import annotations

from fractions import Fraction
import hashlib
import json
from pathlib import Path
import sys
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from kevh import registry  # noqa: E402
from kevh.bench.verdict import evaluate_single_model_verdict, probe_l2_baseline  # noqa: E402
from kevh.l2.runner import compute_l2_report  # noqa: E402
from kevh.l2.verifier import verify_l2_report_dict  # noqa: E402


def _make_wf_records(n: int = 497) -> list[dict[str, Any]]:
    l1_nodes = registry.l1_nodes()
    records: list[dict[str, Any]] = []
    for idx in range(n):
        node = l1_nodes[idx % len(l1_nodes)]
        nid = str(node["id"])
        prim = str(node["primitive"])
        if prim == "noul":
            label = "true"
        elif prim == "score":
            label = "2"
        else:
            label = "complex"
        records.append(
            {
                "sample_id": f"M2-{nid}-{idx:03d}",
                "node_id": nid,
                "primitive": prim,
                "label": label,
                "source_ref": "synthetic-m2",
            }
        )
    return records


def _write_golden_jsonl(path: Path, records: list[dict[str, Any]]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(json.dumps(rec, ensure_ascii=False) for rec in records) + "\n"
    path.write_text(text, encoding="utf-8")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _build_clean_report_from_records(
    records: list[dict[str, Any]],
    *,
    input_sha256: str,
    executor: str = "claude",
    fn_first_sample: bool = True,
) -> dict[str, Any]:
    outcomes: dict[str, dict[str, Any]] = {}
    for idx, rec in enumerate(records):
        sid = str(rec["sample_id"])
        if fn_first_sample and idx == 0:
            prim = str(rec["primitive"])
            wrong = "false" if prim == "noul" else ("0" if prim == "score" else "simple")
            outcomes[sid] = {"parse_ok": True, "pred_label": wrong, "reason": "synthetic fn"}
        else:
            outcomes[sid] = {"parse_ok": True, "pred_label": str(rec["label"]), "reason": "ok"}
    return compute_l2_report(
        records,
        outcomes,
        executor=executor,
        input_display_path="data/golden/all.jsonl",
        input_sha256=input_sha256,
        secret_scan_passed=True,
    )


def test_m2_all_timeout_pseudo_baseline_rejected_and_blocks_go(tmp_path: Path) -> None:
    records = _make_wf_records(497)
    golden_file = tmp_path / "data" / "golden" / "all.jsonl"
    golden_sha = _write_golden_jsonl(golden_file, records)

    timeout_outcomes = {
        str(rec["sample_id"]): {
            "parse_ok": False,
            "pred_label": None,
            "error": "timeout",
            "reason": "timeout",
        }
        for rec in records
    }
    pseudo_report = compute_l2_report(
        records,
        timeout_outcomes,
        executor="claude",
        input_display_path="data/golden/all.jsonl",
        input_sha256=golden_sha,
        secret_scan_passed=True,
    )
    assert pseudo_report["l2_baseline_fn_rate"] == 1.0
    assert pseudo_report["parse_failures"] == 497

    errs = verify_l2_report_dict(
        pseudo_report,
        expected_n=497,
        expected_input_sha256=golden_sha,
    )
    assert errs
    assert any("parse_failures" in e for e in errs)
    assert any("parse_failure_sample_ids" in e for e in errs)
    assert any("parse_failed" in e or "pred_label" in e for e in errs)

    report_file = tmp_path / "reports" / "l2-baseline-benchmark.json"
    report_file.parent.mkdir(parents=True, exist_ok=True)
    report_file.write_text(json.dumps(pseudo_report, indent=2), encoding="utf-8")

    with pytest.raises(ValueError, match="parse_failures"):
        probe_l2_baseline(repo_root=tmp_path, require_empirical=True)

    # Without an accepted empirical L2 baseline, single-model verdict cannot reach GO.
    blocked = evaluate_single_model_verdict(
        ece_calibrated=Fraction(1, 50),
        abstain_rate=Fraction(1, 10),
        false_negative_rate=Fraction(1, 100),
        l2_baseline_fn_rate=None,
    )
    assert blocked["verdict"] == "NO-GO"
    assert blocked["reason"] == "INCOMPLETE_L2_BASELINE"


def test_m2_single_parse_failure_and_evaluated_count_mismatch_rejected(tmp_path: Path) -> None:
    records = _make_wf_records(25)
    golden_file = tmp_path / "data" / "golden" / "all.jsonl"
    golden_sha = _write_golden_jsonl(golden_file, records)
    clean_report = _build_clean_report_from_records(records, input_sha256=golden_sha)
    assert verify_l2_report_dict(clean_report, expected_n=25, expected_input_sha256=golden_sha) == []

    # 1. Top-level parse_failures == 1 (or bool/negative)
    for bad_pf in (1, True, -1):
        rep = json.loads(json.dumps(clean_report))
        rep["parse_failures"] = bad_pf
        errs = verify_l2_report_dict(rep, expected_n=25, expected_input_sha256=golden_sha)
        assert any("parse_failures" in e for e in errs), bad_pf

    # 2. Non-empty parse_failure_sample_ids
    rep_ids = json.loads(json.dumps(clean_report))
    rep_ids["parse_failure_sample_ids"] = [records[0]["sample_id"]]
    errs_ids = verify_l2_report_dict(rep_ids, expected_n=25, expected_input_sha256=golden_sha)
    assert any("parse_failure_sample_ids" in e for e in errs_ids)

    # 3. per_node[*].parse_failures == 1
    first_nid = str(records[0]["node_id"])
    rep_node_pf = json.loads(json.dumps(clean_report))
    rep_node_pf["per_node"][first_nid]["parse_failures"] = 1
    errs_node_pf = verify_l2_report_dict(rep_node_pf, expected_n=25, expected_input_sha256=golden_sha)
    assert any("parse_failures" in e and first_nid in e for e in errs_node_pf)

    # 4. high_risk_fn_details parse_failed=True or pred_label=None or pred_label=""
    rep_detail_pf = json.loads(json.dumps(clean_report))
    rep_detail_pf["high_risk_fn_details"][0]["parse_failed"] = True
    errs_dpf = verify_l2_report_dict(rep_detail_pf, expected_n=25, expected_input_sha256=golden_sha)
    assert any("parse_failed" in e for e in errs_dpf)

    for bad_pred in (None, "", 123):
        rep_detail_pred = json.loads(json.dumps(clean_report))
        rep_detail_pred["high_risk_fn_details"][0]["pred_label"] = bad_pred
        errs_pred = verify_l2_report_dict(
            rep_detail_pred, expected_n=25, expected_input_sha256=golden_sha
        )
        assert any("pred_label" in e for e in errs_pred), bad_pred

    # 5. evaluated_count != n (or <= 0 or bool)
    for bad_eval in (24, 0, True):
        rep_eval = json.loads(json.dumps(clean_report))
        rep_eval["evaluated_count"] = bad_eval
        errs_eval = verify_l2_report_dict(rep_eval, expected_n=25, expected_input_sha256=golden_sha)
        assert any("evaluated_count" in e for e in errs_eval), bad_eval

    # probe_l2_baseline also rejects single parse_failed item on disk
    report_file = tmp_path / "reports" / "l2-baseline-benchmark.json"
    report_file.parent.mkdir(parents=True, exist_ok=True)
    report_file.write_text(json.dumps(rep_detail_pf, indent=2), encoding="utf-8")
    with pytest.raises(ValueError, match="parse_failed"):
        probe_l2_baseline(repo_root=tmp_path, require_empirical=True)


def test_m2_sha256_mismatch_and_golden_sha256_alias_rejected(tmp_path: Path) -> None:
    records = _make_wf_records(20)
    golden_file = tmp_path / "custom-golden.jsonl"
    golden_sha = _write_golden_jsonl(golden_file, records)

    bad_sha = "0" * 64
    tampered_report = _build_clean_report_from_records(records, input_sha256=bad_sha)

    errs_expected = verify_l2_report_dict(
        tampered_report,
        expected_n=20,
        expected_input_sha256=golden_sha,
    )
    assert any("input_sha256" in e for e in errs_expected)

    errs_alias = verify_l2_report_dict(
        tampered_report,
        expected_n=20,
        golden_sha256=golden_sha,
    )
    assert any("input_sha256" in e for e in errs_alias)

    # Matching golden_sha256 passes
    valid_report = _build_clean_report_from_records(records, input_sha256=golden_sha)
    assert verify_l2_report_dict(valid_report, expected_n=20, golden_sha256=golden_sha) == []

    # Conflicting expected_input_sha256 vs golden_sha256 fails
    errs_conflict = verify_l2_report_dict(
        valid_report,
        expected_n=20,
        expected_input_sha256=golden_sha,
        golden_sha256=bad_sha,
    )
    assert errs_conflict

    # Malformed expected hash fails
    errs_malformed = verify_l2_report_dict(
        valid_report,
        expected_n=20,
        golden_sha256="not-a-sha256",
    )
    assert errs_malformed

    # probe_l2_baseline with golden_path rejects tampered input_sha256 and accepts real sha256
    tampered_file = tmp_path / "tampered-l2.json"
    tampered_file.write_text(json.dumps(tampered_report, indent=2), encoding="utf-8")
    with pytest.raises(ValueError, match="input_sha256"):
        probe_l2_baseline(
            repo_root=tmp_path,
            l2_report_path=tampered_file,
            golden_path=golden_file,
        )

    valid_file = tmp_path / "valid-l2.json"
    valid_file.write_text(json.dumps(valid_report, indent=2), encoding="utf-8")
    ok_res = probe_l2_baseline(
        repo_root=tmp_path,
        l2_report_path=valid_file,
        golden_path=golden_file,
    )
    assert ok_res["empirical_golden_l2_available"] is True
    assert ok_res["input_sha256"] == golden_sha
    assert ok_res["n"] == 20


def test_m2_private_overlay_probe_resolves_report_and_golden_sha256(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pub_repo = tmp_path / "pub_repo"
    (pub_repo / "config").mkdir(parents=True)
    all_nodes = json.loads((REPO_ROOT / "config" / "nodes.json").read_text(encoding="utf-8"))
    wf_nodes = [n for n in all_nodes["nodes"] if str(n["id"]).startswith("WF-")]
    (pub_repo / "config" / "nodes.json").write_text(
        json.dumps({"schema_version": 1, "nodes": wf_nodes}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (pub_repo / "config" / "secret_patterns.txt").write_text(
        (REPO_ROOT / "config" / "secret_patterns.txt").read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    priv_dir = tmp_path / "priv_overlay"
    (priv_dir / "config").mkdir(parents=True)
    private_nodes = [
        {"id": "AH-04", "project": "ai_harness", "tier": "L1", "primitive": "choice", "threshold": 0.75},
        {"id": "AH-05", "project": "ai_harness", "tier": "L1", "primitive": "score", "threshold": 0.75},
        {"id": "AH-06", "project": "ai_harness", "tier": "L1", "primitive": "choice", "threshold": 0.85},
        {"id": "AH-07", "project": "ai_harness", "tier": "L1", "primitive": "noul", "threshold": 0.8},
        {"id": "GAS-08", "project": "priv", "tier": "L1", "primitive": "noul", "threshold": 0.85},
        {"id": "GAS-09", "project": "priv", "tier": "L1", "primitive": "score", "threshold": 0.85},
    ]
    (priv_dir / "config" / "nodes.local.json").write_text(
        json.dumps({"nodes": private_nodes}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    monkeypatch.setenv("KEVH_REPO_ROOT", str(pub_repo))
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(priv_dir))

    records = _make_wf_records(33)
    priv_golden = priv_dir / "data" / "golden" / "all.jsonl"
    priv_sha = _write_golden_jsonl(priv_golden, records)

    valid_priv_rep = _build_clean_report_from_records(records, input_sha256=priv_sha)
    priv_report_path = priv_dir / "reports" / "l2-baseline-benchmark.json"
    priv_report_path.parent.mkdir(parents=True, exist_ok=True)
    priv_report_path.write_text(json.dumps(valid_priv_rep, indent=2), encoding="utf-8")

    res = probe_l2_baseline(repo_root=pub_repo, require_empirical=True)
    assert res["empirical_golden_l2_available"] is True
    assert res["n"] == 33
    assert res["input_sha256"] == priv_sha

    # Tampered SHA-256 in private overlay report must still be rejected
    bad_priv_rep = _build_clean_report_from_records(records, input_sha256="0" * 64)
    priv_report_path.write_text(json.dumps(bad_priv_rep, indent=2), encoding="utf-8")
    with pytest.raises(ValueError, match="input_sha256"):
        probe_l2_baseline(repo_root=pub_repo, require_empirical=True)
