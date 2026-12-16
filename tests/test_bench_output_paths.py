"""Tests for M3 overlay dataset resolution, real-file SHA-256 checks, and private output isolation."""

from __future__ import annotations

from fractions import Fraction
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

import pytest

from kevh import registry
from kevh.bench import runner as runner_mod

REPO_ROOT = Path(__file__).resolve().parents[1]
VERIFY_L2_SCRIPT = REPO_ROOT / "scripts" / "verify_l2_baseline.py"
VERIFY_BENCH_SCRIPT = REPO_ROOT / "scripts" / "verify_benchmark.py"
RUN_BENCH_SCRIPT = REPO_ROOT / "scripts" / "run_benchmark.py"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_VERIFY_L2_MOD = _load_module("verify_l2_output_paths_mod", VERIFY_L2_SCRIPT)
_VERIFY_BENCH_MOD = _load_module("verify_bench_output_paths_mod", VERIFY_BENCH_SCRIPT)
_RUN_BENCH_MOD = _load_module("run_bench_output_paths_mod", RUN_BENCH_SCRIPT)


def _setup_repo_with_mode(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    *,
    golden_rows: int = 20,
    include_public_golden: bool = True,
) -> tuple[Path, Path | None, Path]:
    """Create an isolated repo layout and return (repo_root, private_dir_or_none, golden_path)."""
    repo = tmp_path / f"repo_{mode}"
    (repo / "config").mkdir(parents=True, exist_ok=True)
    all_nodes = json.loads((REPO_ROOT / "config" / "nodes.json").read_text(encoding="utf-8"))
    wf_nodes = [n for n in all_nodes["nodes"] if str(n["id"]).startswith("WF-")]
    (repo / "config" / "nodes.json").write_text(
        json.dumps({"schema_version": 1, "nodes": wf_nodes}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (repo / "config" / "roots.json").write_text(
        json.dumps({"workflow": "../workflow"}, indent=2),
        encoding="utf-8",
    )
    for cfg_name in ("thresholds.json", "secret_patterns.txt"):
        shutil.copy2(REPO_ROOT / "config" / cfg_name, repo / "config" / cfg_name)

    golden_lines = "\n".join(
        json.dumps({"sample_id": f"WF-01-g-{idx:03d}", "node_id": "WF-01", "split": "golden"})
        for idx in range(golden_rows)
    )
    golden_content = (golden_lines + "\n") if golden_rows > 0 else ""

    pdir: Path | None = None
    if mode == "forced_public":
        monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", "")
        # Even if .private exists, forced public mode must ignore it
        ignored_priv = repo / ".private" / "data" / "golden"
        ignored_priv.mkdir(parents=True, exist_ok=True)
        (ignored_priv / "all.jsonl").write_text(golden_content + '{"extra": 1}\n', encoding="utf-8")
        golden_path = repo / "data" / "public" / "all.jsonl"
        if include_public_golden:
            golden_path.parent.mkdir(parents=True, exist_ok=True)
            golden_path.write_text(golden_content, encoding="utf-8")
    elif mode == "default_private":
        monkeypatch.delenv("KEV_HARNESS_PRIVATE_DIR", raising=False)
        pdir = repo / ".private"
        golden_path = pdir / "data" / "golden" / "all.jsonl"
        golden_path.parent.mkdir(parents=True, exist_ok=True)
        golden_path.write_text(golden_content, encoding="utf-8")
    elif mode == "custom_mount":
        pdir = tmp_path / "custom_mount_priv"
        golden_path = pdir / "data" / "golden" / "all.jsonl"
        golden_path.parent.mkdir(parents=True, exist_ok=True)
        golden_path.write_text(golden_content, encoding="utf-8")
        monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(pdir))
    else:
        raise ValueError(f"Unknown mode: {mode}")

    monkeypatch.setenv("KEVH_REPO_ROOT", str(repo))
    monkeypatch.setattr(_VERIFY_L2_MOD, "_REPO_ROOT", repo)
    monkeypatch.setattr(_VERIFY_BENCH_MOD, "_REPO_ROOT", repo)
    monkeypatch.setattr(_RUN_BENCH_MOD, "_REPO_ROOT", repo)
    return repo, pdir, golden_path


def _make_wf_l2_report(
    *,
    n: int,
    input_sha256: str,
    fn_count: int = 2,
    hrp: int = 10,
) -> dict[str, Any]:
    l1_nodes = registry.l1_nodes()
    base_cnt = n // len(l1_nodes)
    counts = [base_cnt] * len(l1_nodes)
    counts[0] += n - sum(counts)

    hrp_rem = hrp
    fn_rem = fn_count
    per_node: dict[str, Any] = {}
    details: list[dict[str, Any]] = []
    idx_counter = 0
    for i, (node, cnt) in enumerate(zip(l1_nodes, counts)):
        nid = str(node["id"])
        prim = str(node["primitive"])
        is_last = i == len(l1_nodes) - 1
        npos = hrp_rem if is_last else min(cnt, hrp_rem // max(1, len(l1_nodes) - i))
        hrp_rem -= npos
        nfn = fn_rem if is_last else min(npos, fn_rem // max(1, len(l1_nodes) - i))
        fn_rem -= nfn
        corr = cnt - nfn
        per_node[nid] = {
            "count": cnt,
            "primitive": prim,
            "correct_count": corr,
            "accuracy": float(Fraction(corr, cnt)),
            "high_risk_positive_count": npos,
            "fn_count": nfn,
            "fn_rate": float(Fraction(nfn, npos)) if npos > 0 else 0.0,
            "parse_failures": 0,
        }
        for _ in range(nfn):
            idx_counter += 1
            details.append(
                {
                    "sample_id": f"L2-FN-{idx_counter:03d}",
                    "node_id": nid,
                    "primitive": prim,
                    "label": "true",
                    "pred_label": "false",
                    "parse_failed": False,
                    "reason": "synthetic",
                    "source_ref": "synthetic",
                }
            )
    return {
        "schema_version": 1,
        "report_type": "l2_baseline",
        "executor": "claude",
        "executor_command": ["claude", "-p", "--output-format", "json"],
        "input_path": "data/golden/all.jsonl",
        "input_sha256": input_sha256,
        "secret_scan_passed": True,
        "secret_scan_findings_count": 0,
        "n": n,
        "evaluated_count": n,
        "parse_failures": 0,
        "parse_failure_sample_ids": [],
        "correct_count": sum(v["correct_count"] for v in per_node.values()),
        "overall_accuracy": float(Fraction(sum(v["correct_count"] for v in per_node.values()), n)),
        "high_risk_positive_count": hrp,
        "fn_count": fn_count,
        "l2_baseline_fn_rate": float(Fraction(fn_count, hrp)),
        "per_node": per_node,
        "high_risk_fn_details": details,
    }


def _make_wf_single_model_report(
    *,
    repo_root: Path,
    n: int,
    l2_sha256: str,
    l2_fn_rate: float,
    l2_source_path: str = "reports/l2-baseline-benchmark.json",
) -> dict[str, Any]:
    l1_nodes = registry.l1_nodes()
    thresholds = registry.load_thresholds(repo_root / "config" / "thresholds.json")
    abstain_ths = [0.75, 0.80, 0.85]
    curve = []
    for th_val in abstain_ths:
        curve.append(
            {
                "threshold": th_val,
                "confidence_field": "answer_confidence",
                "total_count": n,
                "covered_count": n,
                "abstained_count": 0,
                "abstain_rate": 0.0,
                "coverage": 1.0,
                "covered_accuracy": 1.0,
                "high_risk_positive_count": 10,
                "fn_count": 0,
                "false_negative_rate": 0.0,
            }
        )

    base_cnt = n // len(l1_nodes)
    counts = [base_cnt] * len(l1_nodes)
    counts[0] += n - sum(counts)
    per_node = {}
    for node, cnt in zip(l1_nodes, counts):
        per_node[str(node["id"])] = {
            "count": cnt,
            "primitive": str(node["primitive"]),
            "accuracy": 1.0,
            "ece_raw": 0.02,
            "ece_calibrated": 0.02,
            "abstain_rate_at_node_threshold": 0.0,
            "false_negative_rate_at_node_threshold": 0.0,
        }

    bins = [
        {
            "bin_index": i,
            "lower": i / 10.0,
            "upper": (i + 1) / 10.0,
            "count": n if i == 9 else 0,
            "avg_confidence": 0.96 if i == 9 else 0.0,
            "accuracy": 0.98 if i == 9 else 0.0,
            "abs_gap": 0.02 if i == 9 else 0.0,
        }
        for i in range(10)
    ]

    model_entry = {
        "model": "kev-4b",
        "sample_count": n,
        "accuracy": 1.0,
        "ece_raw": 0.02,
        "ece_calibrated": 0.02,
        "temperature": 1.0,
        "latency_ms": {"p50": 15.0, "p95": 30.0},
        "peak_unified_memory_mb": 350.0,
        "confidence_field": "answer_confidence",
        "operating_threshold": 0.80,
        "abstain_curve": curve,
        "abstain_rate": 0.0,
        "false_negative_rate": 0.0,
        "l2_baseline_fn_rate": l2_fn_rate,
        "verdict": "GO",
        "verdict_reason": "ALL_GATES_PASSED",
        "per_node": per_node,
        "bins_calibrated": bins,
    }
    return {
        "schema_version": 1,
        "report_mode": "single_model",
        "model": "kev-4b",
        "checkpoint_id": "checkpoints/kev-4b-lora-r16",
        "generated_at_utc": "2026-12-16T00:00:00Z",
        "offline_mode": True,
        "offline_proof": {
            "mode": "sandbox_exec_and_lsof_audit",
            "hf_hub_offline": True,
            "transformers_offline": True,
            "sandbox_strict_laya": False,
            "sandbox_loopback_kev": True,
            "lsof_checks_passed": 2,
            "outbound_sockets_detected": 0,
            "per_model_proof": {
                "kev-4b": {
                    "enforcement": "sandbox_exec_loopback_and_lsof",
                    "sandbox_profile": "loopback_only",
                    "sandbox_enforced": True,
                    "lsof_checks_passed": 2,
                    "outbound_sockets_detected": 0,
                }
            },
        },
        "enables_l1_traffic": False,
        "dataset": {
            "val_path": "data/lora/val.jsonl",
            "golden_path": "data/golden/all.jsonl",
            "val_count": 10,
            "golden_count": n,
            "l1_node_count": len(l1_nodes),
            "l1_nodes": sorted(str(node["id"]) for node in l1_nodes),
        },
        "thresholds_used": dict(thresholds),
        "verdict": "GO",
        "verdict_reason": "ALL_GATES_PASSED",
        "ece_calibrated": 0.02,
        "abstain_rate": 0.0,
        "fn_rate": 0.0,
        "l2_baseline_fn_rate": l2_fn_rate,
        "l2_baseline_source": {
            "path": l2_source_path,
            "input_sha256": l2_sha256,
            "executor": "claude",
            "n": n,
        },
        "env": {
            "machine_model": "MacBookPro18,2",
            "cpu_brand": "Apple M1 Max",
            "total_memory_gb": 64.0,
            "os_version": "macOS 15",
            "python_version": "3.13.0",
        },
        "disclosures": {
            "a3_rule_derived_labels": "Synthetic test",
            "a4_l2_baseline": {
                "assumption_id": "A4",
                "source_ref": l2_source_path,
                "assumptions_status": "VERIFIED_EMPIRICAL_GOLDEN_L2",
                "empirical_golden_l2_available": True,
                "l2_baseline_fn_rate": l2_fn_rate,
                "note": "Synthetic L2 baseline.",
            },
            "memory_measurement_limitation": "Synthetic",
            "score_confidence_contract": "Synthetic",
        },
        "models": {"kev-4b": model_entry},
    }


@pytest.mark.parametrize("mode", ["forced_public", "default_private", "custom_mount"])
def test_verify_l2_baseline_overlay_and_real_sha256_enforcement(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    repo, _pdir, golden_path = _setup_repo_with_mode(tmp_path, monkeypatch, mode, golden_rows=20)
    real_sha = hashlib.sha256(golden_path.read_bytes()).hexdigest()

    # 1. Valid report matching real golden file SHA-256 -> exit 0
    l2_rep = _make_wf_l2_report(n=20, input_sha256=real_sha)
    rep_file = tmp_path / f"l2_{mode}.json"
    rep_file.write_text(json.dumps(l2_rep, ensure_ascii=False, indent=2), encoding="utf-8")
    assert _VERIFY_L2_MOD.main([str(rep_file)]) == 0
    assert _VERIFY_L2_MOD.main([str(rep_file), "--expected-sha256", real_sha]) == 0

    # 2. Fake SHA-256 even when --expected-sha256 passes the SAME fake digest -> MUST exit 1
    fake_sha = "0" * 64
    fake_rep = _make_wf_l2_report(n=20, input_sha256=fake_sha)
    fake_file = tmp_path / f"l2_fake_{mode}.json"
    fake_file.write_text(json.dumps(fake_rep, ensure_ascii=False, indent=2), encoding="utf-8")
    assert _VERIFY_L2_MOD.main([str(fake_file), "--expected-sha256", fake_sha]) == 1

    # 3. Missing explicit --golden -> exit 2
    assert _VERIFY_L2_MOD.main([str(rep_file), "--golden", str(tmp_path / "missing.jsonl")]) == 2

    # 4. Missing default golden (no 497 fallback!) -> exit 2
    golden_path.unlink()
    assert _VERIFY_L2_MOD.main([str(rep_file)]) == 2
    # Even if a 497-row report is supplied, missing golden MUST fail closed with exit 2
    rep_497 = _make_wf_l2_report(n=497, input_sha256=real_sha)
    rep_497_file = tmp_path / f"l2_497_{mode}.json"
    rep_497_file.write_text(json.dumps(rep_497, ensure_ascii=False, indent=2), encoding="utf-8")
    assert _VERIFY_L2_MOD.main([str(rep_497_file)]) == 2

    # 5. Empty golden file (0 non-empty rows) -> exit 2
    golden_path.write_text("\n\n", encoding="utf-8")
    assert _VERIFY_L2_MOD.main([str(rep_file)]) == 2


@pytest.mark.parametrize("mode", ["forced_public", "default_private", "custom_mount"])
def test_verify_benchmark_overlay_l2_resolution_and_forged_sha_rejection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mode: str,
) -> None:
    repo, pdir, golden_path = _setup_repo_with_mode(tmp_path, monkeypatch, mode, golden_rows=20)
    real_sha = hashlib.sha256(golden_path.read_bytes()).hexdigest()

    # Put l2-baseline-benchmark.json in the mode-appropriate reports directory
    reports_dir = (pdir / "reports") if pdir is not None else (repo / "reports")
    reports_dir.mkdir(parents=True, exist_ok=True)
    l2_file = reports_dir / "l2-baseline-benchmark.json"
    l2_rep = _make_wf_l2_report(n=20, input_sha256=real_sha, fn_count=2, hrp=10)
    l2_file.write_text(json.dumps(l2_rep, ensure_ascii=False, indent=2), encoding="utf-8")

    # 1. Omitting --l2-baseline and --golden resolves both via overlay and passes exit 0
    single_rep = _make_wf_single_model_report(
        repo_root=repo,
        n=20,
        l2_sha256=real_sha,
        l2_fn_rate=l2_rep["l2_baseline_fn_rate"],
        l2_source_path="reports/l2-baseline-benchmark.json",
    )
    single_file = reports_dir / "phase1-lora-benchmark.json"
    single_file.write_text(json.dumps(single_rep, ensure_ascii=False, indent=2), encoding="utf-8")
    assert _VERIFY_BENCH_MOD.main([str(single_file)]) == 0

    # 2. Both reports forging "0"*64 (mutually consistent!) MUST fail with exit 1 against real golden SHA-256
    forged_sha = "0" * 64
    forged_l2 = _make_wf_l2_report(n=20, input_sha256=forged_sha, fn_count=2, hrp=10)
    l2_file.write_text(json.dumps(forged_l2, ensure_ascii=False, indent=2), encoding="utf-8")
    forged_single = _make_wf_single_model_report(
        repo_root=repo,
        n=20,
        l2_sha256=forged_sha,
        l2_fn_rate=forged_l2["l2_baseline_fn_rate"],
        l2_source_path="reports/l2-baseline-benchmark.json",
    )
    single_file.write_text(json.dumps(forged_single, ensure_ascii=False, indent=2), encoding="utf-8")
    capsys.readouterr()
    assert _VERIFY_BENCH_MOD.main([str(single_file)]) == 1
    assert "SHA-256" in capsys.readouterr().err


@pytest.mark.parametrize("mode", ["forced_public", "default_private", "custom_mount"])
def test_run_benchmark_output_path_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mode: str,
) -> None:
    repo, pdir, _golden = _setup_repo_with_mode(tmp_path, monkeypatch, mode, golden_rows=20)

    call_count = 0

    def _stub_run_offline(**kwargs: Any) -> dict[str, Any]:
        nonlocal call_count
        call_count += 1
        return {
            "report_mode": kwargs.get("report_mode", "three_model"),
            "verdict": "GO",
            "verdict_reason": "ALL_GATES_PASSED",
            "offline_proof": {
                "mode": "sandbox_exec_and_lsof_audit",
                "sandbox_loopback_kev": True,
                "sandbox_strict_laya": True,
                "lsof_checks_passed": 4,
                "outbound_sockets_detected": 0,
            },
            "models": [],
        }

    monkeypatch.setattr(_RUN_BENCH_MOD, "run_offline_benchmark", _stub_run_offline)
    monkeypatch.setattr(_RUN_BENCH_MOD, "render_markdown_report", lambda rep: "# OK\n")

    # 1. Default output paths route to <private_dir>/reports/ in private modes, <repo>/reports/ in public mode
    assert _RUN_BENCH_MOD.main(["--offline"]) == 0
    assert call_count == 1
    expected_root = pdir if pdir is not None else repo
    assert (expected_root / "reports" / "phase1-ece-benchmark.json").is_file()
    assert (expected_root / "reports" / "phase1-ece-benchmark.md").is_file()
    if pdir is not None:
        assert not (repo / "reports" / "phase1-ece-benchmark.json").exists()
        assert not (repo / "reports" / "phase1-ece-benchmark.md").exists()

    # 2. Single-model default paths also isolate to <private_dir>/reports/ when private mode is active
    assert (
        _RUN_BENCH_MOD.main(
            [
                "--offline",
                "--single-model",
                "kev-4b",
                "--checkpoint-id",
                "lora-v1",
                "--l2-baseline",
                "reports/l2-baseline-benchmark.json",
            ]
        )
        == 0
    )
    assert call_count == 2
    assert (expected_root / "reports" / "phase1-lora-benchmark.json").is_file()
    assert (expected_root / "reports" / "phase1-lora-benchmark.md").is_file()
    if pdir is not None:
        assert not (repo / "reports" / "phase1-lora-benchmark.json").exists()
        assert not (repo / "reports" / "phase1-lora-benchmark.md").exists()

        # 3. Private mode MUST fail closed (exit 1) BEFORE running benchmark when explicit output targets public reports/
        calls_before = call_count
        for bad_flag, bad_val in (
            ("--out-json", "reports/phase1-lora-benchmark.json"),
            ("--out-md", "reports/phase1-lora-benchmark.md"),
            ("--rollback-record", "reports/rollback.json"),
        ):
            capsys.readouterr()
            rc = _RUN_BENCH_MOD.main(
                [
                    "--offline",
                    "--single-model",
                    "kev-4b",
                    "--checkpoint-id",
                    "lora-v1",
                    "--l2-baseline",
                    "reports/l2-baseline-benchmark.json",
                    bad_flag,
                    bad_val,
                ]
            )
            err = capsys.readouterr().err
            assert rc == 1, f"Expected exit 1 for {bad_flag}={bad_val}"
            assert "ERROR" in err
            assert call_count == calls_before
            assert not (repo / bad_val).exists()


@pytest.mark.parametrize("mode", ["default_private", "custom_mount"])
def test_verify_cli_explicit_relative_paths_use_overlay(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    repo, pdir, golden_path = _setup_repo_with_mode(tmp_path, monkeypatch, mode, golden_rows=20)
    assert pdir is not None
    real_sha = hashlib.sha256(golden_path.read_bytes()).hexdigest()

    reports_dir = pdir / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    l2_file = reports_dir / "l2-baseline-benchmark.json"
    l2_rep = _make_wf_l2_report(n=20, input_sha256=real_sha, fn_count=2, hrp=10)
    l2_file.write_text(json.dumps(l2_rep, ensure_ascii=False, indent=2), encoding="utf-8")

    single_rep = _make_wf_single_model_report(
        repo_root=repo,
        n=20,
        l2_sha256=real_sha,
        l2_fn_rate=l2_rep["l2_baseline_fn_rate"],
        l2_source_path="reports/l2-baseline-benchmark.json",
    )
    single_file = reports_dir / "phase1-lora-benchmark.json"
    single_file.write_text(json.dumps(single_rep, ensure_ascii=False, indent=2), encoding="utf-8")

    # Explicit relative paths must resolve through overlay in both verifiers
    assert (
        _VERIFY_L2_MOD.main(
            ["reports/l2-baseline-benchmark.json", "--golden", "data/golden/all.jsonl"]
        )
        == 0
    )
    assert (
        _VERIFY_BENCH_MOD.main(
            [
                "reports/phase1-lora-benchmark.json",
                "--golden",
                "data/golden/all.jsonl",
                "--l2-baseline",
                "reports/l2-baseline-benchmark.json",
            ]
        )
        == 0
    )

    # Missing explicit relative paths still fail closed with exit 2
    assert (
        _VERIFY_BENCH_MOD.main(
            [
                "reports/phase1-lora-benchmark.json",
                "--golden",
                "data/golden/missing.jsonl",
            ]
        )
        == 2
    )
    assert (
        _VERIFY_BENCH_MOD.main(
            [
                "reports/phase1-lora-benchmark.json",
                "--golden",
                "data/golden/all.jsonl",
                "--l2-baseline",
                "reports/missing-l2.json",
            ]
        )
        == 2
    )


def test_run_benchmark_forced_public_with_private_input_enforces_private_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo, _pdir, _golden = _setup_repo_with_mode(tmp_path, monkeypatch, "forced_public", golden_rows=20)
    priv_l2 = repo / ".private" / "reports" / "l2-baseline-benchmark.json"
    priv_l2.parent.mkdir(parents=True, exist_ok=True)
    priv_l2.write_text(json.dumps({"stub": True}), encoding="utf-8")

    call_count = 0

    def _stub_run_offline(**kwargs: Any) -> dict[str, Any]:
        nonlocal call_count
        call_count += 1
        return {
            "report_mode": kwargs.get("report_mode", "single_model"),
            "verdict": "GO",
            "verdict_reason": "ALL_GATES_PASSED",
            "offline_proof": {
                "mode": "sandbox_exec_and_lsof_audit",
                "sandbox_loopback_kev": True,
                "sandbox_strict_laya": False,
                "lsof_checks_passed": 2,
                "outbound_sockets_detected": 0,
            },
            "models": [],
        }

    monkeypatch.setattr(_RUN_BENCH_MOD, "run_offline_benchmark", _stub_run_offline)
    monkeypatch.setattr(_RUN_BENCH_MOD, "render_markdown_report", lambda rep: "# OK\n")

    # 1. Explicit public --out-json MUST be rejected before inference when --l2-baseline is in .private
    capsys.readouterr()
    rc_bad = _RUN_BENCH_MOD.main(
        [
            "--offline",
            "--single-model",
            "kev-4b",
            "--checkpoint-id",
            "lora-v1",
            "--l2-baseline",
            str(priv_l2),
            "--out-json",
            "reports/phase1-lora-benchmark.json",
        ]
    )
    assert rc_bad == 1
    assert "ERROR" in capsys.readouterr().err
    assert call_count == 0
    assert not (repo / "reports" / "phase1-lora-benchmark.json").exists()

    # 2. Default output with private --l2-baseline routes into .private/reports/, never public reports/
    rc_ok = _RUN_BENCH_MOD.main(
        [
            "--offline",
            "--single-model",
            "kev-4b",
            "--checkpoint-id",
            "lora-v1",
            "--l2-baseline",
            ".private/reports/l2-baseline-benchmark.json",
        ]
    )
    assert rc_ok == 0
    assert call_count == 1
    assert (repo / ".private" / "reports" / "phase1-lora-benchmark.json").is_file()
    assert (repo / ".private" / "reports" / "phase1-lora-benchmark.md").is_file()
    assert not (repo / "reports" / "phase1-lora-benchmark.json").exists()
    assert not (repo / "reports" / "phase1-lora-benchmark.md").exists()

    # 3. Private --checkpoint-run also triggers public reports/ guard in forced public mode
    public_l2 = tmp_path / "public_l2.json"
    public_l2.write_text(json.dumps({"stub": True}), encoding="utf-8")
    capsys.readouterr()
    rc_ckpt_bad = _RUN_BENCH_MOD.main(
        [
            "--offline",
            "--single-model",
            "kev-4b",
            "--checkpoint-run",
            ".private/checkpoints/lora-r16",
            "--checkpoint-id",
            "lora-r16",
            "--l2-baseline",
            str(public_l2),
            "--out-md",
            "reports/phase1-lora-benchmark.md",
        ]
    )
    assert rc_ckpt_bad == 1
    assert "ERROR" in capsys.readouterr().err
    assert call_count == 1
    assert not (repo / "reports" / "phase1-lora-benchmark.md").exists()


def test_run_benchmark_refuses_overwrite_without_flag(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo, pdir, _golden = _setup_repo_with_mode(tmp_path, monkeypatch, "default_private", golden_rows=20)
    assert pdir is not None
    hist_json = pdir / "reports" / "phase1-lora-benchmark.json"
    hist_json.parent.mkdir(parents=True, exist_ok=True)
    sentinel_bytes = b'{"historical_evidence": true, "verdict": "GO"}\n'
    hist_json.write_bytes(sentinel_bytes)

    call_count = 0

    def _stub_run_offline(**kwargs: Any) -> dict[str, Any]:
        nonlocal call_count
        call_count += 1
        return {
            "report_mode": kwargs.get("report_mode", "single_model"),
            "verdict": "GO",
            "verdict_reason": "ALL_GATES_PASSED",
            "offline_proof": {
                "mode": "sandbox_exec_and_lsof_audit",
                "sandbox_loopback_kev": True,
                "sandbox_strict_laya": False,
                "lsof_checks_passed": 2,
                "outbound_sockets_detected": 0,
            },
            "models": [],
        }

    monkeypatch.setattr(_RUN_BENCH_MOD, "run_offline_benchmark", _stub_run_offline)
    monkeypatch.setattr(_RUN_BENCH_MOD, "render_markdown_report", lambda rep: "# New\n")

    # 1. Default output targeting existing historical report MUST refuse before inference
    capsys.readouterr()
    rc_refuse = _RUN_BENCH_MOD.main(
        [
            "--offline",
            "--single-model",
            "kev-4b",
            "--checkpoint-id",
            "lora-v2",
            "--l2-baseline",
            "reports/l2-baseline-benchmark.json",
        ]
    )
    err = capsys.readouterr().err
    assert rc_refuse == 1
    assert "ERROR" in err
    assert "--overwrite" in err
    assert call_count == 0
    assert hist_json.read_bytes() == sentinel_bytes

    # 2. Writing to fresh .scratch/ path succeeds without touching historical file
    rc_scratch = _RUN_BENCH_MOD.main(
        [
            "--offline",
            "--single-model",
            "kev-4b",
            "--checkpoint-id",
            "lora-v2",
            "--l2-baseline",
            "reports/l2-baseline-benchmark.json",
            "--out-json",
            ".scratch/new-run/lora.json",
            "--out-md",
            ".scratch/new-run/lora.md",
        ]
    )
    assert rc_scratch == 0
    assert call_count == 1
    assert (repo / ".scratch" / "new-run" / "lora.json").is_file()
    assert (repo / ".scratch" / "new-run" / "lora.md").is_file()
    assert hist_json.read_bytes() == sentinel_bytes

    # 3. Existing explicit tmp_path target refuses without --overwrite and succeeds with --overwrite
    tmp_out = tmp_path / "existing.json"
    tmp_md = tmp_path / "existing.md"
    tmp_out.write_bytes(sentinel_bytes)
    rc_tmp_refuse = _RUN_BENCH_MOD.main(
        [
            "--offline",
            "--out-json",
            str(tmp_out),
            "--out-md",
            str(tmp_md),
        ]
    )
    assert rc_tmp_refuse == 1
    assert call_count == 1
    assert tmp_out.read_bytes() == sentinel_bytes
    assert not tmp_md.exists()

    rc_tmp_overwrite = _RUN_BENCH_MOD.main(
        [
            "--offline",
            "--overwrite",
            "--out-json",
            str(tmp_out),
            "--out-md",
            str(tmp_md),
        ]
    )
    assert rc_tmp_overwrite == 0
    assert call_count == 2
    assert tmp_out.read_bytes() != sentinel_bytes
    assert tmp_md.is_file()


def _make_runner_wf_samples(split: str, count: int, wf_l1: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for idx in range(count):
        node = wf_l1[idx % len(wf_l1)]
        nid = str(node["id"])
        prim = str(node["primitive"])
        if prim == "choice":
            crit: dict[str, str] = {"complex": "hard", "medium": "mid", "simple": "easy"}
            lbl = "complex" if idx % 2 == 0 else "simple"
        else:
            crit = {"true": "yes", "false": "no"}
            lbl = "true" if idx % 2 == 0 else "false"
        rows.append(
            {
                "sample_id": f"{nid}-{split}-{idx:03d}",
                "node_id": nid,
                "primitive": prim,
                "split": split,
                "label": lbl,
                "status": "draft",
                "conflict_note": "可能衝突，待核准",
                "source_ref": "@workflow/README.md",
                "source_sha256": "c" * 64,
                "state": {"section_heading": "test", "source_excerpt": f"sample {idx}"},
                "questions": {
                    "q": {
                        "type": prim,
                        "instructions": f"Evaluate {nid}",
                        "criteria": crit,
                    }
                },
            }
        )
    return rows


def _make_runner_records(
    samples: list[dict[str, Any]],
    *,
    confidence: float = 0.95,
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for sample in samples:
        prim = str(sample["primitive"])
        truth = str(sample["label"])
        if prim == "choice":
            keys = list(sample["questions"]["q"]["criteria"].keys())
            other_prob = (1.0 - confidence) / max(1, len(keys) - 1)
            probs = {k: (confidence if k == truth else other_prob) for k in keys}
        else:
            p_true = confidence if truth == "true" else (1.0 - confidence)
            probs = {"true": p_true, "false": 1.0 - p_true}
        rec: dict[str, Any] = {
            "sample_id": str(sample["sample_id"]),
            "node_id": str(sample["node_id"]),
            "primitive": prim,
            "split": str(sample["split"]),
            "label": truth,
            "pred_label": truth,
            "correct": True,
            "probabilities": probs,
            "answer_confidence": confidence,
            "raw_answer_confidence": confidence,
            "entropy_confidence": confidence,
            "latency_ms": 11.0,
        }
        if prim == "noul":
            rec["noul"] = round(probs["true"], 6)
        records.append(rec)
    return records


def test_external_private_mount_runner_l2_source_roundtrips_into_verify_benchmark(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """End-to-end regression for audit-m3-r2: external private mount L2 source_path roundtrips without --l2-baseline."""
    fake_repo = tmp_path / "repo"
    ext_priv = tmp_path / "external_private_mount"
    (fake_repo / "config").mkdir(parents=True, exist_ok=True)
    for cfg_name in ("nodes.json", "roots.json", "thresholds.json", "secret_patterns.txt"):
        shutil.copy2(REPO_ROOT / "config" / cfg_name, fake_repo / "config" / cfg_name)

    # Non-executable placeholder so _resolve_asset_dir succeeds without monkeypatching it
    dummy_kev_py = fake_repo / "vendor" / "kev" / ".venv" / "bin" / "python"
    dummy_kev_py.parent.mkdir(parents=True, exist_ok=True)
    dummy_kev_py.write_text("", encoding="utf-8")

    monkeypatch.setenv("KEVH_REPO_ROOT", str(fake_repo))
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(ext_priv))
    monkeypatch.setattr(_VERIFY_BENCH_MOD, "_REPO_ROOT", fake_repo)

    wf_l1 = registry.l1_nodes(repo_root=fake_repo)
    val_rows = _make_runner_wf_samples("val", 10, wf_l1)
    golden_rows = _make_runner_wf_samples("golden", 20, wf_l1)

    val_file = ext_priv / "data" / "lora" / "val.jsonl"
    golden_file = ext_priv / "data" / "golden" / "all.jsonl"
    val_file.parent.mkdir(parents=True, exist_ok=True)
    golden_file.parent.mkdir(parents=True, exist_ok=True)
    val_file.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in val_rows) + "\n",
        encoding="utf-8",
    )
    golden_file.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in golden_rows) + "\n",
        encoding="utf-8",
    )

    real_sha = hashlib.sha256(golden_file.read_bytes()).hexdigest()
    l2_file = ext_priv / "reports" / "l2-baseline-benchmark.json"
    l2_file.parent.mkdir(parents=True, exist_ok=True)
    l2_rep = _make_wf_l2_report(n=20, input_sha256=real_sha, fn_count=2, hrp=10)
    l2_file.write_text(json.dumps(l2_rep, ensure_ascii=False, indent=2), encoding="utf-8")

    # Only monkeypatch probe_offline_enforcement and run_kev_model (preserve real probe_l2_baseline & report assembly)
    monkeypatch.setattr(
        runner_mod,
        "probe_offline_enforcement",
        lambda *args, **kwargs: {
            "mode": "sandbox_exec_and_lsof_audit",
            "sandbox_exec_bin": "/usr/bin/sandbox-exec",
            "lsof_bin": "/usr/sbin/lsof",
            "strict_sb_path": tmp_path / "strict.sb",
            "loopback_sb_path": tmp_path / "loopback.sb",
            "sandbox_strict_laya": True,
            "sandbox_loopback_kev": True,
        },
    )
    monkeypatch.setattr(
        runner_mod,
        "run_kev_model",
        lambda model_size, sv, sg, **kw: {
            "model": f"kev-{model_size}",
            "backend": "kev-mlx-http",
            "isolation_mode": "one_question_per_request",
            "server_meta": {"run": "lora/ext-mount-r16", "backend": "mlx", "device": "mps"},
            "offline_proof": {
                "enforcement": "sandbox_exec_loopback_and_lsof",
                "sandbox_profile": "loopback_only",
                "sandbox_enforced": True,
                "lsof_checks_passed": 2,
                "lsof_checks": [],
                "outbound_sockets_detected": 0,
            },
            "val_records": _make_runner_records(list(sv)),
            "golden_records": _make_runner_records(list(sg)),
            "memory": {"peak_rss_mb": 320.0},
        },
    )

    for l2_arg in (None, l2_file, "reports/l2-baseline-benchmark.json"):
        report = runner_mod.run_offline_benchmark(
            repo_root=fake_repo,
            report_mode="single_model",
            model="kev-4b",
            checkpoint_id="lora/ext-mount-r16",
            checkpoint_run=".scratch/ext-mount-r16",
            l2_baseline_path=l2_arg,
        )
        assert report["l2_baseline_source"]["path"] == "reports/l2-baseline-benchmark.json"
        assert report["disclosures"]["a4_l2_baseline"]["source_path"] == "reports/l2-baseline-benchmark.json"
        assert report["disclosures"]["a4_l2_baseline"]["source_ref"] == "reports/l2-baseline-benchmark.json"
        assert "reports/l2-baseline-benchmark.json" in report["disclosures"]["a4_l2_baseline"]["note"]
        assert str(ext_priv) not in json.dumps(report, ensure_ascii=False)

        out_report_file = ext_priv / "reports" / "phase1-lora-benchmark.json"
        out_report_file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

        sub_env = dict(os.environ)
        sub_env["PYTHONDONTWRITEBYTECODE"] = "1"
        sub_env["PYTHONPATH"] = str(REPO_ROOT / "src")
        sub_env["KEVH_REPO_ROOT"] = str(fake_repo)
        sub_env["KEV_HARNESS_PRIVATE_DIR"] = str(ext_priv)

        for cli_target in (str(out_report_file), "reports/phase1-lora-benchmark.json"):
            assert _VERIFY_BENCH_MOD.main([cli_target]) == 0
            proc = subprocess.run(
                [sys.executable, "-B", str(VERIFY_BENCH_SCRIPT), cli_target],
                env=sub_env,
                capture_output=True,
                text=True,
                check=False,
            )
            assert proc.returncode == 0, f"verify_benchmark.py failed for {cli_target}: {proc.stderr}"

    # Double-insurance fallback in verify_benchmark.py: legacy bare filename resolves under reports/ via overlay,
    # while a genuinely missing bare filename still fails closed with exit 1.
    legacy_report = dict(report)
    legacy_report["l2_baseline_source"] = {
        **dict(report["l2_baseline_source"]),
        "path": "l2-baseline-benchmark.json",
    }
    legacy_file = ext_priv / "reports" / "phase1-lora-legacy.json"
    legacy_file.write_text(json.dumps(legacy_report, ensure_ascii=False, indent=2), encoding="utf-8")
    assert _VERIFY_BENCH_MOD.main([str(legacy_file)]) == 0

    missing_report = dict(report)
    missing_report["l2_baseline_source"] = {
        **dict(report["l2_baseline_source"]),
        "path": "missing-l2-baseline.json",
    }
    missing_file = ext_priv / "reports" / "phase1-lora-missing.json"
    missing_file.write_text(json.dumps(missing_report, ensure_ascii=False, indent=2), encoding="utf-8")
    assert _VERIFY_BENCH_MOD.main([str(missing_file)]) == 1

    # Also verify default in-repo .private strips ".private/" prefix to logical "reports/l2-baseline-benchmark.json"
    inrepo_priv = fake_repo / ".private"
    shutil.copytree(ext_priv / "data", inrepo_priv / "data")
    (inrepo_priv / "reports").mkdir(parents=True, exist_ok=True)
    shutil.copy2(l2_file, inrepo_priv / "reports" / "l2-baseline-benchmark.json")
    monkeypatch.delenv("KEV_HARNESS_PRIVATE_DIR", raising=False)

    inrepo_report = runner_mod.run_offline_benchmark(
        repo_root=fake_repo,
        report_mode="single_model",
        model="kev-4b",
        checkpoint_id="lora/default-priv-r16",
        checkpoint_run=".scratch/default-priv-r16",
        l2_baseline_path=None,
    )
    assert inrepo_report["l2_baseline_source"]["path"] == "reports/l2-baseline-benchmark.json"
    assert inrepo_report["disclosures"]["a4_l2_baseline"]["source_path"] == "reports/l2-baseline-benchmark.json"
    inrepo_out = inrepo_priv / "reports" / "phase1-lora-benchmark.json"
    inrepo_out.write_text(json.dumps(inrepo_report, ensure_ascii=False, indent=2), encoding="utf-8")
    assert _VERIFY_BENCH_MOD.main(["reports/phase1-lora-benchmark.json"]) == 0
