"""Unit tests for Phase 1 verdict logic, lora_trigger CLI, and verify_benchmark anti-tampering."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import subprocess
import sys

from kevh import registry
from kevh.bench.verdict import (
    REQUIRED_MODELS,
    evaluate_model_verdict,
    evaluate_overall_verdict,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
VERIFY_SCRIPT = REPO_ROOT / "scripts" / "verify_benchmark.py"
LORA_TRIGGER_SCRIPT = REPO_ROOT / "scripts" / "lora_trigger.py"


def _build_synthetic_report(
    *,
    ece_cal: float = 0.04,
    abstain_rate: float = 0.20,
    fn_rate: float = 0.03,
    l2_baseline_fn_rate: float | None = None,
    model_verdict: str = "NO-GO",
    top_verdict: str = "NO-GO",
    thresholds_override: dict | None = None,
) -> dict:
    thresholds = copy.deepcopy(registry.load_thresholds())
    if thresholds_override:
        thresholds.update(thresholds_override)
    l1_nodes = registry.l1_nodes()
    # Distribute 497 golden samples across the 11 L1 nodes
    counts = [45] * len(l1_nodes)
    counts[0] += 497 - sum(counts)

    models = []
    for mname in REQUIRED_MODELS:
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
                "abstain_rate_at_node_threshold": abstain_rate,
                "covered_accuracy_at_node_threshold": 0.90,
                "false_negative_rate_at_node_threshold": fn_rate,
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

        curve = [
            {
                "threshold": tau,
                "confidence_field": "answer_confidence",
                "total_count": 497,
                "covered_count": int(round(497 * (1.0 - rate))),
                "abstained_count": int(round(497 * rate)),
                "abstain_rate": rate,
                "coverage": round(1.0 - rate, 6),
                "covered_accuracy": 0.90,
                "high_risk_positive_count": 200,
                "fn_count": int(round(200 * fn_rate)),
                "false_negative_rate": fn_rate,
            }
            for tau, rate in (
                (0.75, max(0.0, round(abstain_rate - 0.04, 6))),
                (0.775, max(0.0, round(abstain_rate - 0.02, 6))),
                (0.80, abstain_rate),
                (0.825, min(1.0, round(abstain_rate + 0.02, 6))),
                (0.85, min(1.0, round(abstain_rate + 0.04, 6))),
            )
        ]

        models.append(
            {
                "model": mname,
                "backend": "synthetic",
                "isolation_mode": "one_question_per_request",
                "sample_count": 497,
                "val_sample_count": 135,
                "confidence_field": "answer_confidence",
                "accuracy_raw": 0.85,
                "accuracy_calibrated": 0.85,
                "ece_raw": 0.09,
                "ece_calibrated": ece_cal,
                "temperature": 1.4,
                "temperature_fit": {"fitted_split": "val", "sample_count": 135},
                "latency_ms": {"p50": 25.0, "p95": 55.0, "mean": 30.0, "min": 10.0, "max": 80.0},
                "peak_unified_memory_mb": 512.0,
                "operating_threshold": 0.80,
                "abstain_curve": curve,
                "abstain_rate": abstain_rate,
                "false_negative_rate": fn_rate,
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
        "enables_l1_traffic": False,
        "dataset": {
            "val_path": "data/lora/val.jsonl",
            "golden_path": "data/golden/all.jsonl",
            "val_count": 135,
            "golden_count": 497,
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
