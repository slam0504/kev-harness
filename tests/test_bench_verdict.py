"""Unit tests for Phase 1 verdict logic, lora_trigger CLI, and verify_benchmark anti-tampering."""

from __future__ import annotations

import copy
from decimal import Decimal
from fractions import Fraction
import importlib.util
import json
from pathlib import Path
import socket
import subprocess
import sys

import pytest

from kevh import registry
from kevh.bench.ece import compute_ece, exact_ece_fraction_from_bins
from kevh.bench.runner import (
    ModelIdentityError,
    PortOccupiedError,
    WorkerTimeoutError,
    assert_port_available,
    parse_lsof_ip_sockets,
    render_markdown_report,
    run_laya_model,
    verify_kev_model_identity,
)
from kevh.bench.verdict import (
    REQUIRED_MODELS,
    evaluate_lora_trigger,
    evaluate_model_verdict,
    evaluate_overall_verdict,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
VERIFY_SCRIPT = REPO_ROOT / "scripts" / "verify_benchmark.py"
LORA_TRIGGER_SCRIPT = REPO_ROOT / "scripts" / "lora_trigger.py"


def _load_verify_module():
    spec = importlib.util.spec_from_file_location("verify_benchmark_mod", VERIFY_SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_VERIFY_MOD = _load_verify_module()
verify_report_dict = _VERIFY_MOD.verify_report_dict


def _build_synthetic_ece_bins(total_count: int, target_ece: float, n_bins: int = 10) -> list[dict]:
    """Build 10-bin ECE breakdown whose confidence_sum, correct_count, gaps, and weighted ECE match target_ece exactly."""
    ece_dec = Decimal(str(target_ece))
    correct_count = total_count
    acc_dec = Decimal(1)
    avg_conf_dec = max(Decimal(0), min(Decimal(1), acc_dec - ece_dec))
    conf_sum_dec = avg_conf_dec * Decimal(total_count)
    conf_sum_frac = Fraction(conf_sum_dec)
    corr_frac = Fraction(correct_count)
    cnt_frac = Fraction(total_count)
    gap_frac = abs(conf_sum_frac - corr_frac) / cnt_frac
    target_bin = min(n_bins - 1, max(0, int(avg_conf_dec * Decimal(n_bins))))

    bins_out: list[dict] = []
    for i in range(n_bins):
        lower = round(i / n_bins, 6)
        upper = round((i + 1) / n_bins, 6)
        if i == target_bin:
            bins_out.append(
                {
                    "index": i,
                    "lower": lower,
                    "upper": upper,
                    "count": total_count,
                    "correct_count": correct_count,
                    "confidence_sum": format(conf_sum_dec, "f"),
                    "avg_confidence": float(conf_sum_frac / cnt_frac),
                    "accuracy": float(corr_frac / cnt_frac),
                    "gap": float(gap_frac),
                }
            )
        else:
            bins_out.append(
                {
                    "index": i,
                    "lower": lower,
                    "upper": upper,
                    "count": 0,
                    "correct_count": 0,
                    "confidence_sum": "0",
                    "avg_confidence": None,
                    "accuracy": None,
                    "gap": 0.0,
                }
            )
    return bins_out


def _build_synthetic_report(
    *,
    ece_cal: float = 0.04,
    abstain_rate: float = 0.20,
    fn_rate: float = 0.03,
    l2_baseline_fn_rate: float | None = None,
    model_verdict: str = "NO-GO",
    top_verdict: str = "NO-GO",
    thresholds_override: dict | None = None,
    golden_count: int = 497,
    high_risk_positive_count: int = 200,
) -> dict:
    thresholds = copy.deepcopy(registry.load_thresholds())
    if thresholds_override:
        thresholds.update(thresholds_override)
    l1_nodes = registry.l1_nodes()
    # Distribute golden_count samples across the 11 L1 nodes
    base_node_cnt = golden_count // len(l1_nodes)
    counts = [base_node_cnt] * len(l1_nodes)
    counts[0] += golden_count - sum(counts)

    hrp_cnt = min(golden_count, max(0, int(high_risk_positive_count)))
    ece_raw_val = 0.09

    models = []
    for mname in REQUIRED_MODELS:
        curve = []
        for tau, target_rate in (
            (0.75, max(0.0, round(abstain_rate - 0.04, 6))),
            (0.775, max(0.0, round(abstain_rate - 0.02, 6))),
            (0.80, abstain_rate),
            (0.825, min(1.0, round(abstain_rate + 0.02, 6))),
            (0.85, min(1.0, round(abstain_rate + 0.04, 6))),
        ):
            abstained_cnt = max(0, min(golden_count, int(round(golden_count * target_rate))))
            covered_cnt = golden_count - abstained_cnt
            exact_rate = abstained_cnt / golden_count
            exact_cov = covered_cnt / golden_count
            fn_cnt = max(0, min(hrp_cnt, covered_cnt, int(round(hrp_cnt * fn_rate))))
            exact_fn_rate = (fn_cnt / hrp_cnt) if hrp_cnt > 0 else 0.0
            curve.append(
                {
                    "threshold": tau,
                    "confidence_field": "answer_confidence",
                    "total_count": golden_count,
                    "covered_count": covered_cnt,
                    "abstained_count": abstained_cnt,
                    "abstain_rate": exact_rate,
                    "coverage": exact_cov,
                    "covered_accuracy": 0.90 if covered_cnt > 0 else None,
                    "high_risk_positive_count": hrp_cnt,
                    "fn_count": fn_cnt,
                    "false_negative_rate": exact_fn_rate,
                }
            )
        op_abstain_rate = curve[2]["abstain_rate"]
        op_fn_rate = curve[2]["false_negative_rate"]

        per_node = {}
        for node, cnt in zip(l1_nodes, counts):
            nid = str(node["id"])
            prim = str(node["primitive"])
            nd = {
                "count": cnt,
                "primitive": prim,
                "node_threshold": float(node["threshold"]),
                "accuracy": 0.85,
                "ece_raw": 0.08,
                "ece_calibrated": ece_cal,
                "abstain_rate_at_node_threshold": op_abstain_rate,
                "covered_accuracy_at_node_threshold": 0.90,
                "false_negative_rate_at_node_threshold": op_fn_rate,
                "latency_p50_ms": 20.0,
                "latency_p95_ms": 40.0,
            }
            if prim == "score":
                nd["score_semantics_check"] = {
                    "score_field": "score",
                    "abstention_field": "answer_confidence",
                    "mean_score": 1.5,
                    "mean_answer_confidence": 0.82,
                    "score_mae": 0.45,
                    "separation_verified": True,
                }
            per_node[nid] = nd

        models.append(
            {
                "model": mname,
                "backend": "synthetic",
                "isolation_mode": "one_question_per_request",
                "sample_count": golden_count,
                "val_sample_count": 135,
                "confidence_field": "answer_confidence",
                "accuracy_raw": 0.85,
                "accuracy_calibrated": 0.85,
                "ece_raw": ece_raw_val,
                "ece_raw_bins": _build_synthetic_ece_bins(golden_count, ece_raw_val),
                "ece_calibrated": ece_cal,
                "ece_calibrated_bins": _build_synthetic_ece_bins(golden_count, ece_cal),
                "temperature": 1.4,
                "temperature_fit": {"fitted_split": "val", "sample_count": 135},
                "latency_ms": {"p50": 25.0, "p95": 55.0, "mean": 30.0, "min": 10.0, "max": 80.0},
                "peak_unified_memory_mb": 512.0,
                "operating_threshold": 0.80,
                "abstain_curve": curve,
                "abstain_rate": op_abstain_rate,
                "false_negative_rate": op_fn_rate,
                "l2_baseline_fn_rate": l2_baseline_fn_rate,
                "verdict": model_verdict,
                "verdict_reason": "INCOMPLETE_L2_BASELINE",
                "per_node": per_node,
            }
        )

    return {
        "schema_version": 1,
        "generated_at_utc": "2026-12-13T00:00:00Z",
        "offline_mode": True,
        "offline_proof": {
            "mode": "sandbox_exec_and_lsof_audit",
            "hf_hub_offline": True,
            "transformers_offline": True,
            "sandbox_strict_laya": True,
            "sandbox_loopback_kev": True,
            "lsof_checks_passed": 6,
            "outbound_sockets_detected": 0,
            "per_model_proof": {
                "kev-0.8b": {
                    "enforcement": "sandbox_exec_loopback_and_lsof",
                    "sandbox_profile": "loopback_only",
                    "sandbox_enforced": True,
                    "lsof_checks_passed": 2,
                    "outbound_sockets_detected": 0,
                },
                "kev-4b": {
                    "enforcement": "sandbox_exec_loopback_and_lsof",
                    "sandbox_profile": "loopback_only",
                    "sandbox_enforced": True,
                    "lsof_checks_passed": 2,
                    "outbound_sockets_detected": 0,
                },
                "laya-multilingual": {
                    "enforcement": "sandbox_exec_strict_deny_network_and_lsof",
                    "sandbox_profile": "strict_deny_network",
                    "sandbox_enforced": True,
                    "lsof_checks_passed": 2,
                    "outbound_sockets_detected": 0,
                },
            },
        },
        "enables_l1_traffic": False,
        "dataset": {
            "val_path": "data/lora/val.jsonl",
            "golden_path": "data/golden/all.jsonl",
            "val_count": 135,
            "golden_count": golden_count,
            "l1_node_count": 11,
            "l1_nodes": sorted(str(n["id"]) for n in l1_nodes),
        },
        "thresholds_used": thresholds,
        "verdict": top_verdict,
        "verdict_reason": "INCOMPLETE_L2_BASELINE",
        "env": {
            "machine_model": "MacBookPro18,2",
            "cpu_brand": "Apple M1 Max",
            "total_memory_gb": 64.0,
            "os_version": "macOS 15",
            "python_version": "3.13.0",
        },
        "disclosures": {
            "a3_rule_derived_labels": "A3 disclosure: rule-derived labels, not human annotated.",
            "a4_l2_baseline": {
                "assumption_id": "A4",
                "source_ref": "@spike06/data/baseline.json",
                "assumptions_status": "UNVERIFIED_PARAMETRIC_MODEL",
                "l2_baseline_fn_rate": l2_baseline_fn_rate,
                "note": "A4 disclosure: missing empirical golden L2 FN baseline.",
            },
            "memory_measurement_limitation": "RSS polling lower bound limitation.",
            "score_confidence_contract": "score and answer_confidence strictly separated.",
        },
        "models": models,
    }


def _run_verify(tmp_path: Path, report: dict) -> subprocess.CompletedProcess[str]:
    report_file = tmp_path / "report.json"
    report_file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return subprocess.run(
        [sys.executable, str(VERIFY_SCRIPT), str(report_file)],
        capture_output=True,
        text=True,
        check=False,
    )


def test_per_model_verdict_all_branches() -> None:
    th = registry.load_thresholds()

    # GO only when all 4 gates pass
    go = evaluate_model_verdict(
        ece_calibrated=0.04,
        abstain_rate=0.20,
        false_negative_rate=0.03,
        l2_baseline_fn_rate=0.05,
        thresholds=th,
    )
    assert go["verdict"] == "GO"
    assert go["reason"] == "ALL_GATES_PASSED"

    # Missing L2 baseline -> NO-GO(INCOMPLETE_L2_BASELINE)
    no_l2 = evaluate_model_verdict(
        ece_calibrated=0.04,
        abstain_rate=0.20,
        false_negative_rate=0.03,
        l2_baseline_fn_rate=None,
        thresholds=th,
    )
    assert no_l2["verdict"] == "NO-GO"
    assert no_l2["reason"] == "INCOMPLETE_L2_BASELINE"

    # Abstain rate exceeded -> NO-GO(ABSTAIN_RATE_EXCEEDED)
    hi_abs = evaluate_model_verdict(
        ece_calibrated=0.04,
        abstain_rate=0.40,
        false_negative_rate=0.02,
        l2_baseline_fn_rate=0.05,
        thresholds=th,
    )
    assert hi_abs["verdict"] == "NO-GO"
    assert hi_abs["reason"] == "ABSTAIN_RATE_EXCEEDED"

    # FN rate worse than L2 baseline -> NO-GO(FN_RATE_EXCEEDED)
    hi_fn = evaluate_model_verdict(
        ece_calibrated=0.04,
        abstain_rate=0.20,
        false_negative_rate=0.08,
        l2_baseline_fn_rate=0.05,
        thresholds=th,
    )
    assert hi_fn["verdict"] == "NO-GO"
    assert hi_fn["reason"] == "FN_RATE_EXCEEDED"

    # ECE exceeded -> TRIGGER_LORA
    lora = evaluate_model_verdict(
        ece_calibrated=0.06,
        abstain_rate=0.10,
        false_negative_rate=0.01,
        l2_baseline_fn_rate=0.05,
        thresholds=th,
    )
    assert lora["verdict"] == "TRIGGER_LORA"
    assert lora["reason"] == "ECE_EXCEEDED"


def test_overall_verdict_aggregation() -> None:
    th = registry.load_thresholds()

    # All TRIGGER_LORA -> TRIGGER_LORA
    all_lora = evaluate_overall_verdict(
        [
            {"model": "kev-0.8b", "ece_calibrated": 0.12, "abstain_rate": 0.2, "false_negative_rate": 0.1, "l2_baseline_fn_rate": None},
            {"model": "kev-4b", "ece_calibrated": 0.08, "abstain_rate": 0.2, "false_negative_rate": 0.1, "l2_baseline_fn_rate": None},
            {"model": "laya-multilingual", "ece_calibrated": 0.09, "abstain_rate": 0.2, "false_negative_rate": 0.1, "l2_baseline_fn_rate": None},
        ],
        th,
    )
    assert all_lora["verdict"] == "TRIGGER_LORA"

    # One meets ECE but lacks L2 baseline -> NO-GO(INCOMPLETE_L2_BASELINE)
    mixed_no_l2 = evaluate_overall_verdict(
        [
            {"model": "kev-0.8b", "ece_calibrated": 0.12, "abstain_rate": 0.2, "false_negative_rate": 0.1, "l2_baseline_fn_rate": None},
            {"model": "kev-4b", "ece_calibrated": 0.04, "abstain_rate": 0.2, "false_negative_rate": 0.05, "l2_baseline_fn_rate": None},
            {"model": "laya-multilingual", "ece_calibrated": 0.09, "abstain_rate": 0.2, "false_negative_rate": 0.1, "l2_baseline_fn_rate": None},
        ],
        th,
    )
    assert mixed_no_l2["verdict"] == "NO-GO"
    assert mixed_no_l2["reason"] == "INCOMPLETE_L2_BASELINE"

    # One meets all gates including verified L2 baseline -> GO
    one_go = evaluate_overall_verdict(
        [
            {"model": "kev-0.8b", "ece_calibrated": 0.12, "abstain_rate": 0.2, "false_negative_rate": 0.1, "l2_baseline_fn_rate": 0.08},
            {"model": "kev-4b", "ece_calibrated": 0.04, "abstain_rate": 0.2, "false_negative_rate": 0.05, "l2_baseline_fn_rate": 0.08},
            {"model": "laya-multilingual", "ece_calibrated": 0.09, "abstain_rate": 0.2, "false_negative_rate": 0.1, "l2_baseline_fn_rate": 0.08},
        ],
        th,
    )
    assert one_go["verdict"] == "GO"


def test_verify_benchmark_passes_valid_report(tmp_path: Path) -> None:
    report = _build_synthetic_report(
        ece_cal=0.04,
        abstain_rate=0.20,
        fn_rate=0.03,
        l2_baseline_fn_rate=None,
        model_verdict="NO-GO",
        top_verdict="NO-GO",
    )
    proc = _run_verify(tmp_path, report)
    assert proc.returncode == 0, proc.stderr


def test_verify_benchmark_blocks_relaxed_ece_threshold(tmp_path: Path) -> None:
    report = _build_synthetic_report(
        ece_cal=0.09,
        abstain_rate=0.20,
        fn_rate=0.03,
        l2_baseline_fn_rate=0.05,
        model_verdict="GO",
        top_verdict="GO",
        thresholds_override={"ece_max": 0.15},
    )
    proc = _run_verify(tmp_path, report)
    assert proc.returncode == 1
    assert "thresholds_used" in proc.stderr


def test_verify_benchmark_blocks_false_go_when_ece_exceeded(tmp_path: Path) -> None:
    report = _build_synthetic_report(
        ece_cal=0.08,
        abstain_rate=0.20,
        fn_rate=0.02,
        l2_baseline_fn_rate=0.05,
        model_verdict="GO",
        top_verdict="GO",
    )
    proc = _run_verify(tmp_path, report)
    assert proc.returncode == 1
    assert "verdict mismatch" in proc.stderr


def test_verify_benchmark_blocks_false_go_without_l2_baseline(tmp_path: Path) -> None:
    report = _build_synthetic_report(
        ece_cal=0.03,
        abstain_rate=0.15,
        fn_rate=0.02,
        l2_baseline_fn_rate=None,
        model_verdict="GO",
        top_verdict="GO",
    )
    proc = _run_verify(tmp_path, report)
    assert proc.returncode == 1
    assert "verdict mismatch" in proc.stderr


def test_verify_benchmark_blocks_incomplete_abstain_curve_and_l2_node_leak(tmp_path: Path) -> None:
    report = _build_synthetic_report()
    # Truncate curve so it does not reach 0.85
    report["models"][0]["abstain_curve"] = report["models"][0]["abstain_curve"][:2]
    proc = _run_verify(tmp_path, report)
    assert proc.returncode == 1
    assert "does not cover" in proc.stderr

    # Inject forbidden L2 node WF-09
    report2 = _build_synthetic_report()
    report2["models"][0]["per_node"]["WF-09"] = copy.deepcopy(report2["models"][0]["per_node"]["WF-01"])
    proc2 = _run_verify(tmp_path, report2)
    assert proc2.returncode == 1
    assert "redline violation" in proc2.stderr


def test_verify_benchmark_missing_file_returns_exit_2(tmp_path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, str(VERIFY_SCRIPT), str(tmp_path / "does-not-exist.json")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 2


def test_lora_trigger_cli_readonly(tmp_path: Path) -> None:
    report = _build_synthetic_report(
        ece_cal=0.11,
        abstain_rate=0.20,
        fn_rate=0.05,
        l2_baseline_fn_rate=None,
        model_verdict="TRIGGER_LORA",
        top_verdict="TRIGGER_LORA",
    )
    report_file = tmp_path / "lora_report.json"
    report_file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    proc = subprocess.run(
        [sys.executable, str(LORA_TRIGGER_SCRIPT), str(report_file), "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["should_trigger_lora"] is True
    assert payload["training_executed"] is False
    assert payload["overall_verdict"] == "TRIGGER_LORA"
    assert len(payload["triggered_models"]) == 3


def _verify_in_memory(report: dict) -> list[str]:
    return verify_report_dict(
        report,
        expected_thresholds=registry.load_thresholds(),
        expected_golden_count=497,
        expected_l1_nodes=[str(n["id"]) for n in registry.l1_nodes()],
    )


def test_b1_blocks_out_of_range_operating_threshold_on_go_report(tmp_path: Path) -> None:
    report = _build_synthetic_report(
        ece_cal=0.04,
        abstain_rate=0.20,
        fn_rate=0.03,
        l2_baseline_fn_rate=0.05,
        model_verdict="GO",
        top_verdict="GO",
    )
    assert _verify_in_memory(report) == []

    # B1 regression: only change operating_threshold to 0.10 -> MUST fail
    tampered = copy.deepcopy(report)
    tampered["models"][0]["operating_threshold"] = 0.10
    errs = _verify_in_memory(tampered)
    assert errs, "Expected errors when operating_threshold=0.10 is outside [0.75, 0.85]"
    assert any("operating_threshold" in e for e in errs)
    proc = _run_verify(tmp_path, tampered)
    assert proc.returncode == 1

    # Also block in-range operating_threshold that has no matching point in abstain_curve
    missing_pt = copy.deepcopy(report)
    missing_pt["models"][0]["operating_threshold"] = 0.78
    errs_missing = _verify_in_memory(missing_pt)
    assert errs_missing
    assert any("no point matching operating_threshold" in e for e in errs_missing)


def test_b1_blocks_missing_covered_accuracy_and_counts(tmp_path: Path) -> None:
    report = _build_synthetic_report(
        ece_cal=0.04,
        abstain_rate=0.20,
        fn_rate=0.03,
        l2_baseline_fn_rate=0.05,
        model_verdict="GO",
        top_verdict="GO",
    )
    del report["models"][0]["abstain_curve"][2]["covered_accuracy"]
    errs = _verify_in_memory(report)
    assert errs
    assert any("covered_accuracy" in e for e in errs)
    proc = _run_verify(tmp_path, report)
    assert proc.returncode == 1

    # Removing abstained_count / covered_count must also fail
    report2 = _build_synthetic_report(
        ece_cal=0.04,
        abstain_rate=0.20,
        fn_rate=0.03,
        l2_baseline_fn_rate=0.05,
        model_verdict="GO",
        top_verdict="GO",
    )
    del report2["models"][0]["abstain_curve"][0]["abstained_count"]
    del report2["models"][0]["abstain_curve"][0]["covered_count"]
    errs2 = _verify_in_memory(report2)
    assert errs2
    assert any("abstained_count" in e for e in errs2)
    assert any("covered_count" in e for e in errs2)


def test_b1_blocks_contradictory_all_abstain_curve_vs_summary(tmp_path: Path) -> None:
    report = _build_synthetic_report(
        ece_cal=0.04,
        abstain_rate=0.10,
        fn_rate=0.02,
        l2_baseline_fn_rate=0.05,
        model_verdict="GO",
        top_verdict="GO",
    )
    # Curve at operating_threshold (and whole range) shows 100% abstention,
    # while summary falsely claims abstain_rate = 0.10
    for pt in report["models"][0]["abstain_curve"]:
        pt["abstain_rate"] = 1.0
        pt["coverage"] = 0.0
        pt["abstained_count"] = 497
        pt["covered_count"] = 0
        pt["covered_accuracy"] = None
        pt["fn_count"] = 0
        pt["false_negative_rate"] = 0.0
    errs = _verify_in_memory(report)
    assert errs
    assert any("abstain_rate" in e and "disagrees" in e for e in errs)
    assert any("false_negative_rate" in e and "disagrees" in e for e in errs)
    proc = _run_verify(tmp_path, report)
    assert proc.returncode == 1


def test_b2_blocks_missing_offline_proof_and_nonzero_outbound_sockets(tmp_path: Path) -> None:
    # Missing offline_proof -> must fail
    report_missing = _build_synthetic_report()
    del report_missing["offline_proof"]
    errs_missing = _verify_in_memory(report_missing)
    assert errs_missing
    assert any("offline_proof" in e for e in errs_missing)
    proc_missing = _run_verify(tmp_path, report_missing)
    assert proc_missing.returncode == 1

    # Non-zero outbound_sockets_detected -> must fail
    report_outbound = _build_synthetic_report()
    report_outbound["offline_proof"]["outbound_sockets_detected"] = 1
    report_outbound["offline_proof"]["per_model_proof"]["kev-0.8b"]["outbound_sockets_detected"] = 1
    errs_outbound = _verify_in_memory(report_outbound)
    assert errs_outbound
    assert any("outbound_sockets_detected" in e for e in errs_outbound)
    proc_outbound = _run_verify(tmp_path, report_outbound)
    assert proc_outbound.returncode == 1


def test_b2_lsof_parser_and_degraded_markdown_disclosure() -> None:
    good_lsof = (
        "COMMAND   PID USER   FD   TYPE DEVICE SIZE/OFF NODE NAME\n"
        "python3 12345 user   10u  IPv4 0x1234      0t0  TCP 127.0.0.1:18108 (LISTEN)\n"
        "python3 12345 user   11u  IPv4 0x1235      0t0  TCP 127.0.0.1:52001->127.0.0.1:18108 (ESTABLISHED)\n"
        "python3 12345 user   12u  IPv6 0x1236      0t0  TCP [::1]:18108 (LISTEN)\n"
    )
    count, bad = parse_lsof_ip_sockets(good_lsof)
    assert count == 3
    assert bad == []

    bad_lsof = (
        "COMMAND   PID USER   FD   TYPE DEVICE SIZE/OFF NODE NAME\n"
        "python3 12345 user   10u  IPv4 0x1234      0t0  TCP *:18108 (LISTEN)\n"
        "python3 12345 user   11u  IPv4 0x1235      0t0  TCP 127.0.0.1:52001->93.184.216.34:443 (ESTABLISHED)\n"
    )
    count_bad, bad_lines = parse_lsof_ip_sockets(bad_lsof)
    assert count_bad == 2
    assert len(bad_lines) == 2

    # Degraded offline mode must honestly disclose lack of full sandbox-exec
    degraded = _build_synthetic_report()
    degraded["lora_trigger"] = {
        "should_trigger_lora": False,
        "any_model_exceeds_ece": False,
        "ece_max": 0.05,
        "triggered_models": [],
        "passing_models": [{"model": m} for m in REQUIRED_MODELS],
        "training_executed": False,
    }
    degraded["env"].update(
        {
            "arch": "arm64",
            "node_version": "v22.0.0",
            "mlx_version": "0.32.2",
            "onnxruntime_node_version": "1.31.1",
            "laya_package_version": "0.2.0",
        }
    )
    degraded["disclosures"]["laya_execution_note"] = "synthetic note"
    for m in degraded["models"]:
        m["temperature_fit"].update(
            {
                "val_nll_before": 1.0,
                "val_nll_after": 0.9,
                "val_ece_raw": 0.08,
                "val_ece_calibrated": 0.04,
            }
        )
    degraded["offline_proof"]["mode"] = "env_offline_plus_lsof_audit"
    degraded["offline_proof"]["sandbox_strict_laya"] = False
    degraded["offline_proof"]["sandbox_loopback_kev"] = False
    md = render_markdown_report(degraded)
    assert "降級揭露" in md
    assert "不宣稱 kernel 級零外送證明" in md


def test_s2_kev_model_identity_and_port_occupied_checks() -> None:
    # Matching identities pass
    verify_kev_model_identity("0.8b", {"run": "jaredpalmer/kev-0.8b@bf75a6a8848ea696"})
    verify_kev_model_identity("4b", {"run": "jaredpalmer/kev-4b@6cfce5c2fa4b4bd6"})

    # Mismatched model raises ModelIdentityError
    with pytest.raises(ModelIdentityError):
        verify_kev_model_identity("0.8b", {"run": "jaredpalmer/kev-4b@6cfce5c2fa4b4bd6"})

    # Empty run raises ModelIdentityError
    with pytest.raises(ModelIdentityError):
        verify_kev_model_identity("4b", {"run": ""})

    # Occupied port raises PortOccupiedError
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        occupied_port = sock.getsockname()[1]
        with pytest.raises(PortOccupiedError):
            assert_port_available("127.0.0.1", occupied_port)
    finally:
        sock.close()


def test_s2_laya_worker_readline_timeouts_and_terminates(tmp_path: Path) -> None:
    # 1. Worker hangs before emitting ready handshake
    hang_ready = tmp_path / "hang_ready.mjs"
    hang_ready.write_text("setInterval(() => {}, 10000);\n", encoding="utf-8")
    with pytest.raises(WorkerTimeoutError, match="ready handshake"):
        run_laya_model(
            [],
            [],
            repo_root=REPO_ROOT,
            models_dir=tmp_path,
            node_modules_dir=tmp_path,
            ready_timeout_s=0.25,
            request_timeout_s=0.25,
            worker_script=hang_ready,
        )

    # 2. Worker emits ready handshake, then hangs on first inference sample
    hang_req = tmp_path / "hang_req.mjs"
    hang_req.write_text(
        'process.stdout.write(JSON.stringify({type: "ready", api_method: "mock", load_latency_ms: 1}) + "\\n");\n'
        "setInterval(() => {}, 10000);\n",
        encoding="utf-8",
    )
    sample = {
        "sample_id": "S-TIMEOUT-01",
        "node_id": "WF-01",
        "primitive": "choice",
        "split": "val",
        "label": "simple",
        "state": {"text": "dummy"},
        "questions": {
            "q": {
                "type": "choice",
                "instructions": "classify",
                "criteria": {"simple": "s", "complex": "c"},
            }
        },
    }
    with pytest.raises(WorkerTimeoutError, match="S-TIMEOUT-01"):
        run_laya_model(
            [sample],
            [],
            repo_root=REPO_ROOT,
            models_dir=tmp_path,
            node_modules_dir=tmp_path,
            ready_timeout_s=5.0,
            request_timeout_s=0.25,
            worker_script=hang_req,
        )


def test_b3_blocks_abstain_count_exceeding_hard_gate_with_declared_035_go(tmp_path: Path) -> None:
    # B3 regression: abstained_count=174 / 497 = 0.350101 > 0.35, while declared abstain_rate=0.35 and verdict=GO.
    # Verifier MUST reject both count-vs-rate drift and the hard-threshold GO verdict.
    report = _build_synthetic_report(
        ece_cal=0.04,
        abstain_rate=0.35,
        fn_rate=0.03,
        l2_baseline_fn_rate=0.05,
        model_verdict="GO",
        top_verdict="GO",
    )
    for m in report["models"]:
        op_pt = m["abstain_curve"][2]
        assert op_pt["threshold"] == 0.80
        assert op_pt["abstained_count"] == 174
        assert op_pt["covered_count"] == 323
        # Tamper declared abstain_rate/coverage down to 0.35/0.65 to try to sneak past the 0.35 gate
        op_pt["abstain_rate"] = 0.35
        op_pt["coverage"] = 0.65
        m["abstain_rate"] = 0.35

    errs = _verify_in_memory(report)
    assert errs, "Expected verify_report_dict to reject GO when 174/497 > 0.35 despite declared abstain_rate=0.35"
    assert any("abstained_count/497" in e and "disagrees" in e for e in errs)
    assert any("ABSTAIN_RATE_EXCEEDED" in e and "verdict mismatch" in e for e in errs)
    assert any("Top-level verdict mismatch" in e and "ABSTAIN_RATE_EXCEEDED" in e for e in errs)
    proc = _run_verify(tmp_path, report)
    assert proc.returncode == 1

    # Sub-1e-6 rounding boundary: even if round(abstained_count / N, 6) == 0.350000 passes
    # the 1e-6 precision check, exact abstained_count / N = 700001 / 2000001 > 0.35 MUST reject GO.
    big_n = 2_000_001
    big_abs = 700_001  # 700001 / 2000001 = 0.350000325... -> rounds to 0.350000 at 6 decimals
    big_report = _build_synthetic_report(
        ece_cal=0.04,
        abstain_rate=0.20,
        fn_rate=0.03,
        l2_baseline_fn_rate=0.05,
        model_verdict="GO",
        top_verdict="GO",
        golden_count=big_n,
    )
    for m in big_report["models"]:
        for pt_idx, delta in enumerate((-20000, -10000, 0, 10000, 20000)):
            pt = m["abstain_curve"][pt_idx]
            a_cnt = big_abs + delta
            c_cnt = big_n - a_cnt
            pt["total_count"] = big_n
            pt["abstained_count"] = a_cnt
            pt["covered_count"] = c_cnt
            pt["abstain_rate"] = round(a_cnt / big_n, 6)
            pt["coverage"] = round(c_cnt / big_n, 6)
        assert m["abstain_curve"][2]["abstain_rate"] == 0.35
        m["abstain_rate"] = 0.35

    errs_big = verify_report_dict(
        big_report,
        expected_thresholds=registry.load_thresholds(),
        expected_golden_count=big_n,
        expected_l1_nodes=[str(n["id"]) for n in registry.l1_nodes()],
    )
    assert errs_big, "Expected exact count-ratio > 0.35 to reject GO even when 6-decimal rounded rate is 0.35"
    assert any("ABSTAIN_RATE_EXCEEDED" in e and "verdict mismatch" in e for e in errs_big)
    assert any("Top-level verdict mismatch" in e and "ABSTAIN_RATE_EXCEEDED" in e for e in errs_big)
    assert not any("disagrees" in e for e in errs_big)

    # Valid boundary GO just below 0.35: 173 / 497 = 0.348089 <= 0.35 passes cleanly.
    valid_go = _build_synthetic_report(
        ece_cal=0.04,
        abstain_rate=173 / 497,
        fn_rate=0.03,
        l2_baseline_fn_rate=0.05,
        model_verdict="GO",
        top_verdict="GO",
    )
    assert valid_go["models"][0]["abstain_curve"][2]["abstained_count"] == 173
    assert _verify_in_memory(valid_go) == []
    proc_valid = _run_verify(tmp_path, valid_go)
    assert proc_valid.returncode == 0, proc_valid.stderr


def test_b4_blocks_fn_count_exceeding_l2_baseline_with_declared_go(tmp_path: Path) -> None:
    thresholds = registry.load_thresholds()
    l1_node_ids = [str(n["id"]) for n in registry.l1_nodes()]

    # 1. Exact B4 reproduction: fn_count=11, high_risk_positive_count=200 (0.055 > 0.05),
    # while declared false_negative_rate=0.03 and verdict=GO -> MUST be rejected.
    report_11 = _build_synthetic_report(
        ece_cal=0.04,
        abstain_rate=0.20,
        fn_rate=0.03,
        l2_baseline_fn_rate=0.05,
        model_verdict="GO",
        top_verdict="GO",
    )
    assert _verify_in_memory(report_11) == []
    for m in report_11["models"]:
        for pt in m["abstain_curve"]:
            pt["fn_count"] = 11
            pt["high_risk_positive_count"] = 200
            # Keep declared false_negative_rate=0.03 to simulate tampered rate

    errs_11 = _verify_in_memory(report_11)
    assert errs_11, "Expected 11/200=0.055 > 0.05 with declared 0.03 + GO to fail"
    assert any("fn_count/high_risk_positive_count" in e and "disagrees" in e for e in errs_11)
    assert any("FN_RATE_EXCEEDED" in e and "verdict mismatch" in e for e in errs_11)
    assert any("Top-level verdict mismatch" in e and "FN_RATE_EXCEEDED" in e for e in errs_11)
    proc_11 = _run_verify(tmp_path, report_11)
    assert proc_11.returncode == 1

    # 2a. Rounding-exceeded boundary: 51 / 1000 = 0.051 > 0.05 with declared 0.05 + GO -> MUST fail.
    rep_51 = _build_synthetic_report(
        ece_cal=0.04,
        abstain_rate=0.20,
        fn_rate=0.05,
        l2_baseline_fn_rate=0.05,
        model_verdict="GO",
        top_verdict="GO",
        golden_count=1000,
        high_risk_positive_count=1000,
    )
    for m in rep_51["models"]:
        for pt in m["abstain_curve"]:
            pt["fn_count"] = 51
            pt["false_negative_rate"] = 0.05
        m["false_negative_rate"] = 0.05
    errs_51 = verify_report_dict(
        rep_51,
        expected_thresholds=thresholds,
        expected_golden_count=1000,
        expected_l1_nodes=l1_node_ids,
    )
    assert errs_51
    assert any("fn_count/high_risk_positive_count" in e and "disagrees" in e for e in errs_51)
    assert any("FN_RATE_EXCEEDED" in e and "verdict mismatch" in e for e in errs_51)
    assert any("Top-level verdict mismatch" in e and "FN_RATE_EXCEEDED" in e for e in errs_51)

    # 2b. Rounding-exceeded boundary: 101 / 2000 = 0.0505 > 0.05 with declared 0.05 + GO -> MUST fail.
    rep_101 = _build_synthetic_report(
        ece_cal=0.04,
        abstain_rate=0.20,
        fn_rate=0.05,
        l2_baseline_fn_rate=0.05,
        model_verdict="GO",
        top_verdict="GO",
        golden_count=2000,
        high_risk_positive_count=2000,
    )
    for m in rep_101["models"]:
        for pt in m["abstain_curve"]:
            pt["fn_count"] = 101
            pt["false_negative_rate"] = 0.05
        m["false_negative_rate"] = 0.05
    errs_101 = verify_report_dict(
        rep_101,
        expected_thresholds=thresholds,
        expected_golden_count=2000,
        expected_l1_nodes=l1_node_ids,
    )
    assert errs_101
    assert any("fn_count/high_risk_positive_count" in e and "disagrees" in e for e in errs_101)
    assert any("FN_RATE_EXCEEDED" in e and "verdict mismatch" in e for e in errs_101)
    assert any("Top-level verdict mismatch" in e and "FN_RATE_EXCEEDED" in e for e in errs_101)

    # 2c. Sub-1e-6 rounding boundary: 100001 / 2000001 = 0.050000475... -> rounds to 0.050000 at 6 decimals.
    # Even though declared false_negative_rate=0.05 passes the 1e-6 check, exact count ratio > 0.05 MUST reject GO.
    big_hrp = 2_000_001
    big_fn = 100_001
    assert round(big_fn / big_hrp, 6) == 0.05
    rep_sub = _build_synthetic_report(
        ece_cal=0.04,
        abstain_rate=0.20,
        fn_rate=0.05,
        l2_baseline_fn_rate=0.05,
        model_verdict="GO",
        top_verdict="GO",
        golden_count=big_hrp,
        high_risk_positive_count=big_hrp,
    )
    for m in rep_sub["models"]:
        for pt in m["abstain_curve"]:
            pt["fn_count"] = big_fn
            pt["false_negative_rate"] = 0.05
        m["false_negative_rate"] = 0.05
    errs_sub = verify_report_dict(
        rep_sub,
        expected_thresholds=thresholds,
        expected_golden_count=big_hrp,
        expected_l1_nodes=l1_node_ids,
    )
    assert errs_sub, "Expected exact FN count ratio > 0.05 to reject GO even when 6-decimal rounded rate is 0.05"
    assert any("FN_RATE_EXCEEDED" in e and "verdict mismatch" in e for e in errs_sub)
    assert any("Top-level verdict mismatch" in e and "FN_RATE_EXCEEDED" in e for e in errs_sub)
    assert not any("disagrees" in e for e in errs_sub)

    # 3. Valid boundary: fn_count=10, high_risk_positive_count=200 (0.05 <= 0.05) + GO -> MUST pass.
    valid_fn_go = _build_synthetic_report(
        ece_cal=0.04,
        abstain_rate=0.20,
        fn_rate=0.05,
        l2_baseline_fn_rate=0.05,
        model_verdict="GO",
        top_verdict="GO",
    )
    assert valid_fn_go["models"][0]["abstain_curve"][2]["fn_count"] == 10
    assert valid_fn_go["models"][0]["abstain_curve"][2]["high_risk_positive_count"] == 200
    assert valid_fn_go["models"][0]["false_negative_rate"] == 0.05
    assert _verify_in_memory(valid_fn_go) == []
    proc_valid_fn = _run_verify(tmp_path, valid_fn_go)
    assert proc_valid_fn.returncode == 0, proc_valid_fn.stderr

    # 4. Zero high_risk_positive_count boundary & invalid/missing FN counts
    zero_hrp_ok = _build_synthetic_report(
        ece_cal=0.04,
        abstain_rate=0.20,
        fn_rate=0.0,
        l2_baseline_fn_rate=0.05,
        model_verdict="GO",
        top_verdict="GO",
        high_risk_positive_count=0,
    )
    assert _verify_in_memory(zero_hrp_ok) == []

    zero_hrp_bad_rate = copy.deepcopy(zero_hrp_ok)
    zero_hrp_bad_rate["models"][0]["abstain_curve"][2]["false_negative_rate"] = 0.01
    zero_hrp_bad_rate["models"][0]["false_negative_rate"] = 0.01
    errs_zero_rate = _verify_in_memory(zero_hrp_bad_rate)
    assert errs_zero_rate and any("high_risk_positive_count == 0" in e for e in errs_zero_rate)

    missing_fn_cnt = copy.deepcopy(valid_fn_go)
    del missing_fn_cnt["models"][0]["abstain_curve"][2]["fn_count"]
    errs_missing_fn = _verify_in_memory(missing_fn_cnt)
    assert errs_missing_fn and any("fn_count" in e for e in errs_missing_fn)

    # 5. ECE bins count / gap / weighted-ECE anti-tampering checks
    tampered_bin_cnt = copy.deepcopy(valid_fn_go)
    for b in tampered_bin_cnt["models"][0]["ece_calibrated_bins"]:
        if b["count"] > 0:
            b["count"] -= 1
            break
    errs_bin_cnt = _verify_in_memory(tampered_bin_cnt)
    assert errs_bin_cnt and any("ece_calibrated_bins" in e and "count sum" in e for e in errs_bin_cnt)
    assert _run_verify(tmp_path, tampered_bin_cnt).returncode == 1

    tampered_bin_gap = copy.deepcopy(valid_fn_go)
    for b in tampered_bin_gap["models"][0]["ece_calibrated_bins"]:
        if b["count"] > 0:
            b["gap"] = 0.09
            break
    errs_bin_gap = _verify_in_memory(tampered_bin_gap)
    assert errs_bin_gap and any("ece_calibrated_bins" in e and "gap" in e for e in errs_bin_gap)
    assert _run_verify(tmp_path, tampered_bin_gap).returncode == 1

    tampered_declared_ece = copy.deepcopy(valid_fn_go)
    # Keep bins internally consistent at ECE=0.08 while falsely claiming ece_calibrated=0.04
    tampered_declared_ece["models"][0]["ece_calibrated_bins"] = _build_synthetic_ece_bins(497, 0.08)
    errs_decl_ece = _verify_in_memory(tampered_declared_ece)
    assert errs_decl_ece and any("ece_calibrated=0.04" in e and "disagrees" in e for e in errs_decl_ece)
    assert _run_verify(tmp_path, tampered_declared_ece).returncode == 1


def test_b5_blocks_ece_exceeding_hard_gate_within_bin_tolerance_with_declared_005_go() -> None:
    thresholds = registry.load_thresholds()
    l1_node_ids = [str(n["id"]) for n in registry.l1_nodes()]

    def _make_1000_report(ece_res: dict, declared_ece: float) -> dict:
        rep = _build_synthetic_report(
            ece_cal=declared_ece,
            abstain_rate=0.0,
            fn_rate=0.0,
            l2_baseline_fn_rate=0.05,
            model_verdict="GO",
            top_verdict="GO",
            golden_count=1000,
        )
        for m in rep["models"]:
            m["ece_calibrated"] = declared_ece
            m["ece_calibrated_bins"] = copy.deepcopy(ece_res["bins"])
            m["accuracy_calibrated"] = ece_res["accuracy"]
            for pt in m["abstain_curve"]:
                pt.update(
                    abstained_count=0,
                    covered_count=1000,
                    abstain_rate=0.0,
                    coverage=1.0,
                    covered_accuracy=ece_res["accuracy"],
                    fn_count=0,
                    false_negative_rate=0.0,
                )
        return rep

    # 1. Exact B5 reproduction: real ECE = 0.050005 (> 0.05) falls within 1e-5 bin consistency
    # tolerance of declared ece_calibrated = 0.05, yet hard-gate verdict recomputation MUST reject GO.
    ece_over = compute_ece([0.950005] * 1000, [True] * 900 + [False] * 100)
    assert ece_over["ece"] == 0.050005
    rep_over = _make_1000_report(ece_over, declared_ece=0.05)
    errs_over = verify_report_dict(
        rep_over,
        expected_thresholds=thresholds,
        expected_golden_count=1000,
        expected_l1_nodes=l1_node_ids,
    )
    assert errs_over, "Expected verify_report_dict to reject GO when bins ECE=0.050005 > 0.05 despite declared 0.05"
    assert any("ECE_EXCEEDED" in e and "verdict mismatch" in e for e in errs_over)
    assert any("Top-level verdict mismatch" in e and "ALL_MODELS_EXCEED_ECE" in e for e in errs_over)

    # Also block when bin gap itself is understated to 0.05 within tolerance while |avg_confidence - accuracy| = 0.050005
    rep_understated_gap = copy.deepcopy(rep_over)
    for m in rep_understated_gap["models"]:
        for b in m["ece_calibrated_bins"]:
            if b["count"] > 0:
                b["gap"] = 0.05
    errs_understated_gap = verify_report_dict(
        rep_understated_gap,
        expected_thresholds=thresholds,
        expected_golden_count=1000,
        expected_l1_nodes=l1_node_ids,
    )
    assert errs_understated_gap
    assert any("ECE_EXCEEDED" in e and "verdict mismatch" in e for e in errs_understated_gap)
    assert any("Top-level verdict mismatch" in e and "ALL_MODELS_EXCEED_ECE" in e for e in errs_understated_gap)

    # 2. Valid legal boundary: real ECE = 0.05 (<= 0.05) with declared ece_calibrated = 0.05 and GO -> MUST pass.
    ece_exact = compute_ece([0.95] * 1000, [True] * 900 + [False] * 100)
    assert ece_exact["ece"] == 0.05
    rep_exact = _make_1000_report(ece_exact, declared_ece=0.05)
    errs_exact = verify_report_dict(
        rep_exact,
        expected_thresholds=thresholds,
        expected_golden_count=1000,
        expected_l1_nodes=l1_node_ids,
    )
    assert errs_exact == [], f"Expected exact 0.05 boundary GO to pass, got: {errs_exact}"

    # 3. Valid legal boundary immune to IEEE-754 float subtraction noise (0.90 - 0.85 = 0.050000000000000044 in float64)
    ece_ieee = compute_ece([0.90] * 1000, [True] * 850 + [False] * 150)
    assert ece_ieee["ece"] == 0.05
    rep_ieee = _make_1000_report(ece_ieee, declared_ece=0.05)
    errs_ieee = verify_report_dict(
        rep_ieee,
        expected_thresholds=thresholds,
        expected_golden_count=1000,
        expected_l1_nodes=l1_node_ids,
    )
    assert errs_ieee == [], f"Expected exact 0.05 (0.90 - 0.85) boundary GO to pass, got: {errs_ieee}"


def test_b6_blocks_pre_gate_ece_rounding_and_enforces_correct_count(tmp_path: Path) -> None:
    thresholds = registry.load_thresholds()
    l1_node_ids = [str(n["id"]) for n in registry.l1_nodes()]

    def _make_n_report(ece_res: dict, *, golden_count: int, declared_ece: float, verdict: str) -> dict:
        rep = _build_synthetic_report(
            ece_cal=declared_ece,
            abstain_rate=0.0,
            fn_rate=0.0,
            l2_baseline_fn_rate=0.05,
            model_verdict=verdict,
            top_verdict=verdict,
            golden_count=golden_count,
        )
        for m in rep["models"]:
            m["ece_calibrated"] = declared_ece
            m["ece_calibrated_bins"] = copy.deepcopy(ece_res["bins"])
            m["accuracy_calibrated"] = ece_res["accuracy"]
            for pt in m["abstain_curve"]:
                pt.update(
                    abstained_count=0,
                    covered_count=golden_count,
                    abstain_rate=0.0,
                    coverage=1.0,
                    covered_accuracy=ece_res["accuracy"],
                    fn_count=0,
                    false_negative_rate=0.0,
                )
        return rep

    # 1. Codex B6 counterexample: 497 samples at 0.955433 with 450 correct
    # Actual ECE = 0.955433 - 450/497 = 0.050000404426559356... > 0.05
    ece_over = compute_ece([0.955433] * 497, [True] * 450 + [False] * 47)
    assert ece_over["ece"] > 0.05
    v_over = evaluate_model_verdict(
        ece_calibrated=ece_over["ece"],
        abstain_rate=0.0,
        false_negative_rate=0.0,
        l2_baseline_fn_rate=0.05,
        thresholds=thresholds,
    )
    assert v_over["verdict"] == "TRIGGER_LORA"
    assert v_over["reason"] == "ECE_EXCEEDED"

    # 1a. Unmodified report claiming GO must be rejected by verifier and trigger LoRA
    rep_over_go = _make_n_report(ece_over, golden_count=497, declared_ece=ece_over["ece"], verdict="GO")
    errs_over_go = _verify_in_memory(rep_over_go)
    assert errs_over_go
    assert any("ECE_EXCEEDED" in e and "verdict mismatch" in e for e in errs_over_go)
    assert any("Top-level verdict mismatch" in e and "ALL_MODELS_EXCEED_ECE" in e for e in errs_over_go)
    assert _run_verify(tmp_path, rep_over_go).returncode == 1

    lora_dec = evaluate_lora_trigger(rep_over_go, thresholds=thresholds)
    assert lora_dec["should_trigger_lora"] is True
    assert lora_dec["overall_verdict"] == "TRIGGER_LORA"
    assert all(m["ece_calibrated"] > 0.05 for m in lora_dec["triggered_models"])

    # Honest TRIGGER_LORA report on the same data passes cleanly
    rep_over_lora = _make_n_report(
        ece_over, golden_count=497, declared_ece=ece_over["ece"], verdict="TRIGGER_LORA"
    )
    assert _verify_in_memory(rep_over_lora) == []
    assert _run_verify(tmp_path, rep_over_lora).returncode == 0

    # 1b. Tampered 6-decimal rounding attack: report rounds ece/accuracy/gap to 0.05/0.905433/0.05
    # while keeping count=497, correct_count=450, avg_confidence=0.955433 -> verifier MUST still reject GO
    rep_rounded_attack = copy.deepcopy(rep_over_go)
    for m in rep_rounded_attack["models"]:
        m["ece_calibrated"] = 0.05
        for b in m["ece_calibrated_bins"]:
            if b["count"] > 0:
                b["accuracy"] = 0.905433
                b["gap"] = 0.05
    errs_rounded_attack = _verify_in_memory(rep_rounded_attack)
    assert errs_rounded_attack, "Expected verifier to recompute 0.0500004044... from correct_count/count and reject GO"
    assert any("ECE_EXCEEDED" in e and "verdict mismatch" in e for e in errs_rounded_attack)
    assert any("Top-level verdict mismatch" in e and "ALL_MODELS_EXCEED_ECE" in e for e in errs_rounded_attack)
    assert _run_verify(tmp_path, rep_rounded_attack).returncode == 1

    # 2. Control group just below 0.05: [0.955432]*497 with 450 correct -> ECE < 0.05 -> GO accepted
    ece_under = compute_ece([0.955432] * 497, [True] * 450 + [False] * 47)
    assert ece_under["ece"] < 0.05
    v_under = evaluate_model_verdict(
        ece_calibrated=ece_under["ece"],
        abstain_rate=0.0,
        false_negative_rate=0.0,
        l2_baseline_fn_rate=0.05,
        thresholds=thresholds,
    )
    assert v_under["verdict"] == "GO"
    rep_under = _make_n_report(ece_under, golden_count=497, declared_ece=ece_under["ece"], verdict="GO")
    assert _verify_in_memory(rep_under) == []
    assert _run_verify(tmp_path, rep_under).returncode == 0

    # 3. Exact 0.05 boundary: [0.95]*100 with 90 correct -> ECE == 0.05 -> GO accepted
    ece_exact = compute_ece([0.95] * 100, [True] * 90 + [False] * 10)
    assert ece_exact["ece"] == 0.05
    v_exact = evaluate_model_verdict(
        ece_calibrated=ece_exact["ece"],
        abstain_rate=0.0,
        false_negative_rate=0.0,
        l2_baseline_fn_rate=0.05,
        thresholds=thresholds,
    )
    assert v_exact["verdict"] == "GO"
    rep_exact = _make_n_report(ece_exact, golden_count=100, declared_ece=ece_exact["ece"], verdict="GO")
    errs_exact = verify_report_dict(
        rep_exact,
        expected_thresholds=thresholds,
        expected_golden_count=100,
        expected_l1_nodes=l1_node_ids,
    )
    assert errs_exact == [], f"Expected exact 0.05 boundary GO to pass, got: {errs_exact}"

    # 4. Missing or inconsistent correct_count MUST be rejected by verify_benchmark.py
    rep_missing_cc = copy.deepcopy(rep_under)
    del rep_missing_cc["models"][0]["ece_calibrated_bins"][9]["correct_count"]
    errs_missing_cc = _verify_in_memory(rep_missing_cc)
    assert errs_missing_cc and any("correct_count" in e for e in errs_missing_cc)
    assert _run_verify(tmp_path, rep_missing_cc).returncode == 1

    rep_empty_nonzero_cc = copy.deepcopy(rep_under)
    rep_empty_nonzero_cc["models"][0]["ece_calibrated_bins"][0]["correct_count"] = 1
    errs_empty_cc = _verify_in_memory(rep_empty_nonzero_cc)
    assert errs_empty_cc and any("count=0" in e and "correct_count" in e for e in errs_empty_cc)

    rep_gt_cc = copy.deepcopy(rep_under)
    rep_gt_cc["models"][0]["ece_calibrated_bins"][9]["correct_count"] = 498
    errs_gt_cc = _verify_in_memory(rep_gt_cc)
    assert errs_gt_cc and any("correct_count (498) > count (497)" in e for e in errs_gt_cc)

    rep_mismatch_cc = copy.deepcopy(rep_under)
    rep_mismatch_cc["models"][0]["ece_calibrated_bins"][9]["correct_count"] = 440
    errs_mismatch_cc = _verify_in_memory(rep_mismatch_cc)
    assert errs_mismatch_cc and any("correct_count/count" in e and "disagrees" in e for e in errs_mismatch_cc)
    assert _run_verify(tmp_path, rep_mismatch_cc).returncode == 1


def test_b7_exact_497_boundary_go_and_confidence_sum_validation(tmp_path: Path) -> None:
    thresholds = registry.load_thresholds()
    verify_ece_bins = _VERIFY_MOD._verify_ece_bins

    def _make_497_report(ece_res: dict, *, declared_ece: float, verdict: str) -> dict:
        rep = _build_synthetic_report(
            ece_cal=declared_ece,
            abstain_rate=0.0,
            fn_rate=0.0,
            l2_baseline_fn_rate=0.05,
            model_verdict=verdict,
            top_verdict=verdict,
            golden_count=497,
        )
        for m in rep["models"]:
            m["ece_calibrated"] = declared_ece
            m["ece_calibrated_bins"] = copy.deepcopy(ece_res["bins"])
            m["accuracy_calibrated"] = ece_res["accuracy"]
            for pt in m["abstain_curve"]:
                pt.update(
                    abstained_count=0,
                    covered_count=497,
                    abstain_rate=0.0,
                    coverage=1.0,
                    covered_accuracy=ece_res["accuracy"],
                    fn_count=0,
                    false_negative_rate=0.0,
                )
        return rep

    # 1. Exact Codex B7 reproduction: 496*0.9051 + 0.9204 = 449.85, 425/497 -> exact ECE == 0.05 (Fraction(1, 20))
    ece_exact_497 = compute_ece([0.9051] * 496 + [0.9204], [True] * 425 + [False] * 72)
    assert ece_exact_497["ece"] == 0.05
    model_roundtrip = json.loads(
        json.dumps(
            {
                "ece_calibrated": ece_exact_497["ece"],
                "ece_calibrated_bins": ece_exact_497["bins"],
            }
        )
    )
    bin_errors, exact_ece = verify_ece_bins(
        "test", "ece_calibrated_bins", "ece_calibrated", model_roundtrip, 497
    )
    assert bin_errors == []
    assert exact_ece == Fraction(1, 20)

    v_producer = evaluate_model_verdict(
        ece_calibrated=ece_exact_497["ece"],
        abstain_rate=0,
        false_negative_rate=0,
        l2_baseline_fn_rate=0.05,
        thresholds=thresholds,
    )
    v_verifier = evaluate_model_verdict(
        ece_calibrated=exact_ece,
        abstain_rate=0,
        false_negative_rate=0,
        l2_baseline_fn_rate=0.05,
        thresholds=thresholds,
    )
    assert v_producer["verdict"] == "GO"
    assert v_verifier["verdict"] == "GO"

    rep_exact_497 = json.loads(
        json.dumps(_make_497_report(ece_exact_497, declared_ece=ece_exact_497["ece"], verdict="GO"))
    )
    assert _verify_in_memory(rep_exact_497) == []
    assert _run_verify(tmp_path, rep_exact_497).returncode == 0
    lora_exact = evaluate_lora_trigger(rep_exact_497, thresholds=thresholds)
    assert lora_exact["should_trigger_lora"] is False
    assert lora_exact["overall_verdict"] == "GO"
    assert len(lora_exact["passing_models"]) == 3

    # 2. Control groups around 0.05 on 497 samples
    # 2a. Slightly below 0.05 -> GO accepted
    ece_slightly_under = compute_ece([0.9051] * 496 + [0.9203], [True] * 425 + [False] * 72)
    assert exact_ece_fraction_from_bins(ece_slightly_under["bins"], 497) < Fraction(1, 20)
    rep_slightly_under = json.loads(
        json.dumps(_make_497_report(ece_slightly_under, declared_ece=ece_slightly_under["ece"], verdict="GO"))
    )
    assert _verify_in_memory(rep_slightly_under) == []
    assert _run_verify(tmp_path, rep_slightly_under).returncode == 0

    # 2b. Slightly above 0.05 -> GO rejected, honest TRIGGER_LORA accepted
    ece_slightly_over = compute_ece([0.9051] * 496 + [0.9205], [True] * 425 + [False] * 72)
    assert exact_ece_fraction_from_bins(ece_slightly_over["bins"], 497) > Fraction(1, 20)
    rep_slightly_over_go = json.loads(
        json.dumps(_make_497_report(ece_slightly_over, declared_ece=ece_slightly_over["ece"], verdict="GO"))
    )
    errs_over_go = _verify_in_memory(rep_slightly_over_go)
    assert errs_over_go
    assert any("ECE_EXCEEDED" in e and "verdict mismatch" in e for e in errs_over_go)
    assert any("Top-level verdict mismatch" in e and "ALL_MODELS_EXCEED_ECE" in e for e in errs_over_go)
    assert _run_verify(tmp_path, rep_slightly_over_go).returncode == 1

    rep_slightly_over_lora = json.loads(
        json.dumps(
            _make_497_report(ece_slightly_over, declared_ece=ece_slightly_over["ece"], verdict="TRIGGER_LORA")
        )
    )
    assert _verify_in_memory(rep_slightly_over_lora) == []
    assert _run_verify(tmp_path, rep_slightly_over_lora).returncode == 0

    # 2c. B6 counterexample ([0.955433]*497, 450 correct) still rejected for GO (unmodified & 6-decimal tampered)
    ece_b6 = compute_ece([0.955433] * 497, [True] * 450 + [False] * 47)
    rep_b6_go = json.loads(
        json.dumps(_make_497_report(ece_b6, declared_ece=ece_b6["ece"], verdict="GO"))
    )
    errs_b6_go = _verify_in_memory(rep_b6_go)
    assert errs_b6_go and any("ECE_EXCEEDED" in e and "verdict mismatch" in e for e in errs_b6_go)

    rep_b6_tampered = copy.deepcopy(rep_b6_go)
    for m in rep_b6_tampered["models"]:
        m["ece_calibrated"] = 0.05
        m["ece_calibrated_bins"][9]["accuracy"] = 0.905433
        m["ece_calibrated_bins"][9]["gap"] = 0.05
    errs_b6_tampered = _verify_in_memory(rep_b6_tampered)
    assert errs_b6_tampered and any("ECE_EXCEEDED" in e and "verdict mismatch" in e for e in errs_b6_tampered)
    assert evaluate_lora_trigger(rep_b6_tampered, thresholds=thresholds)["overall_verdict"] == "TRIGGER_LORA"

    # 3. Missing, non-numeric, non-zero-empty, or out-of-interval confidence_sum MUST be rejected
    # 3a. Missing confidence_sum
    rep_missing_cs = copy.deepcopy(rep_exact_497)
    del rep_missing_cs["models"][0]["ece_calibrated_bins"][9]["confidence_sum"]
    errs_missing_cs = _verify_in_memory(rep_missing_cs)
    assert errs_missing_cs and any("confidence_sum" in e for e in errs_missing_cs)
    assert _run_verify(tmp_path, rep_missing_cs).returncode == 1

    # 3b. Non-numeric / non-finite confidence_sum
    for bad_val in ("not-a-number", "NaN", "Infinity", True, None):
        rep_bad_cs = copy.deepcopy(rep_exact_497)
        rep_bad_cs["models"][0]["ece_calibrated_bins"][9]["confidence_sum"] = bad_val
        errs_bad_cs, exact_bad = verify_ece_bins(
            "kev-0.8b", "ece_calibrated_bins", "ece_calibrated", rep_bad_cs["models"][0], 497
        )
        assert errs_bad_cs and any("confidence_sum" in e for e in errs_bad_cs)
        assert exact_bad is None

    # 3c. Non-zero confidence_sum on empty bin
    rep_empty_cs = copy.deepcopy(rep_exact_497)
    rep_empty_cs["models"][0]["ece_calibrated_bins"][0]["confidence_sum"] = "0.1"
    errs_empty_cs = _verify_in_memory(rep_empty_cs)
    assert errs_empty_cs and any("count=0" in e and "confidence_sum" in e for e in errs_empty_cs)

    # 3d. confidence_sum outside [lower*count, upper*count] (bin 9 is [0.9, 1.0], count=497 -> [447.3, 497.0])
    rep_below_interval = copy.deepcopy(rep_exact_497)
    rep_below_interval["models"][0]["ece_calibrated_bins"][9]["confidence_sum"] = "440.0"
    errs_below_iv = _verify_in_memory(rep_below_interval)
    assert errs_below_iv and any("outside bin interval" in e for e in errs_below_iv)
    assert _run_verify(tmp_path, rep_below_interval).returncode == 1

    rep_above_count = copy.deepcopy(rep_exact_497)
    rep_above_count["models"][0]["ece_calibrated_bins"][9]["confidence_sum"] = "498.0"
    errs_above_cnt = _verify_in_memory(rep_above_count)
    assert errs_above_cnt and any("out of valid range" in e for e in errs_above_cnt)
    assert _run_verify(tmp_path, rep_above_count).returncode == 1
