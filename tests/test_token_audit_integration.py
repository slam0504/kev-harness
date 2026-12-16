"""Cross-module end-to-end integration tests for M1-M5 token audit and security gates."""

from __future__ import annotations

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

from kevh import redline, registry
from kevh.bench import runner as bench_runner
from kevh.bench.verdict import evaluate_single_model_verdict, probe_l2_baseline
from kevh.clients.kev_client import KevClient, KevResponseError, normalize_answer
from kevh.l2 import runner as l2_runner
from kevh.l2.verifier import verify_l2_report_dict
from kevh.shadow import SlidingWindowAnomalyDetector, run_shadow_comparison

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"


def _load_script_module(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _copy_base_configs(target_repo: Path, nodes: list[dict[str, Any]]) -> None:
    (target_repo / "config").mkdir(parents=True, exist_ok=True)
    (target_repo / "pyproject.toml").write_text('[project]\nname = "kevh"\nversion = "0.0.0"\n', encoding="utf-8")
    (target_repo / "config" / "nodes.json").write_text(
        json.dumps({"schema_version": 1, "nodes": nodes}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (target_repo / "config" / "roots.json").write_text(
        json.dumps({"workflow": "../workflow"}, indent=2) + "\n",
        encoding="utf-8",
    )
    for cfg_name in ("thresholds.json", "secret_patterns.txt"):
        shutil.copy2(REPO_ROOT / "config" / cfg_name, target_repo / "config" / cfg_name)


def _wf_nodes_subset(*, exclude_ids: set[str] | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    all_nodes_cfg = json.loads((REPO_ROOT / "config" / "nodes.json").read_text(encoding="utf-8"))
    wf_nodes = [n for n in all_nodes_cfg["nodes"] if str(n["id"]).startswith("WF-")]
    excluded = exclude_ids or set()
    base_nodes = [n for n in wf_nodes if str(n["id"]) not in excluded]
    local_nodes = [n for n in wf_nodes if str(n["id"]) in excluded]
    return base_nodes, local_nodes


def _build_wf_l1_samples(
    wf_l1_nodes: list[dict[str, Any]],
    *,
    split: str,
    count: int,
    all_high_risk_positive: bool = False,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for idx in range(count):
        node = wf_l1_nodes[idx % len(wf_l1_nodes)]
        nid = str(node["id"])
        prim = str(node["primitive"])
        if prim == "choice":
            if nid == "WF-15":
                crit = {"safe_split": "low risk", "high_risk_split": "high risk"}
                lbl = "high_risk_split" if (all_high_risk_positive or idx % 2 == 0) else "safe_split"
            else:
                crit = {"simple": "low", "medium": "mid", "complex": "high"}
                lbl = "complex" if (all_high_risk_positive or idx % 2 == 0) else "simple"
        else:
            crit = {"true": "yes", "false": "no"}
            lbl = "true" if (all_high_risk_positive or idx % 2 == 0) else "false"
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
                "state": {"section_heading": "integration", "source_excerpt": f"sample {idx}"},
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


def _make_calibrated_bench_records(
    samples: list[dict[str, Any]],
    *,
    confidence: float,
    accuracy_ratio: float,
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    n_correct = int(round(len(samples) * accuracy_ratio))
    for idx, sample in enumerate(samples):
        prim = str(sample["primitive"])
        truth = str(sample["label"])
        is_correct = idx < n_correct
        if prim == "choice":
            keys = list(sample["questions"]["q"]["criteria"].keys())
            wrong = next((k for k in keys if k != truth), keys[0])
            pred = truth if is_correct else wrong
            other_prob = (1.0 - confidence) / max(1, len(keys) - 1)
            probs = {k: (confidence if k == pred else other_prob) for k in keys}
        else:
            pred = truth if is_correct else ("false" if truth == "true" else "true")
            p_true = confidence if pred == "true" else (1.0 - confidence)
            probs = {"true": p_true, "false": 1.0 - p_true}
        rec: dict[str, Any] = {
            "sample_id": str(sample["sample_id"]),
            "node_id": str(sample["node_id"]),
            "primitive": prim,
            "split": str(sample["split"]),
            "label": truth,
            "pred_label": pred,
            "correct": pred == truth,
            "probabilities": probs,
            "answer_confidence": confidence,
            "raw_answer_confidence": confidence,
            "entropy_confidence": confidence,
            "latency_ms": 10.0,
        }
        if prim == "noul":
            rec["noul"] = round(probs["true"], 6)
        records.append(rec)
    return records


def _stub_bench_infra(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    confidence: float = 0.96,
    accuracy_ratio: float = 1.0,
) -> None:
    monkeypatch.setattr(bench_runner, "_resolve_asset_dir", lambda *args, **kwargs: tmp_path)
    monkeypatch.setattr(
        bench_runner,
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

    def _stub_run_kev(
        model_size: str,
        samples_val: Any,
        samples_golden: Any,
        *,
        repo_root: Path,
        vendor_dir: Path,
        port: int,
        health_timeout_s: int = 180,
        sandbox_profile_path: Path | None = None,
        checkpoint_run: Path | str | None = None,
        checkpoint_id: str | None = None,
    ) -> dict[str, Any]:
        return {
            "model": f"kev-{model_size}",
            "backend": "kev-mlx-http",
            "isolation_mode": "one_question_per_request",
            "server_meta": {"run": checkpoint_id or ".scratch/lora", "backend": "mlx", "device": "mps"},
            "offline_proof": {
                "enforcement": "sandbox_exec_loopback_and_lsof",
                "sandbox_profile": "loopback_only",
                "sandbox_enforced": True,
                "lsof_checks_passed": 2,
                "lsof_checks": [],
                "outbound_sockets_detected": 0,
            },
            "val_records": _make_calibrated_bench_records(
                list(samples_val), confidence=confidence, accuracy_ratio=accuracy_ratio
            ),
            "golden_records": _make_calibrated_bench_records(
                list(samples_golden), confidence=confidence, accuracy_ratio=accuracy_ratio
            ),
            "memory": {"peak_rss_mb": 256.0},
        }

    monkeypatch.setattr(bench_runner, "run_kev_model", _stub_run_kev)


def _claude_envelope(
    result_text: str,
    *,
    input_tokens: int,
    cache_creation_input_tokens: int,
    cache_read_input_tokens: int,
    output_tokens: int,
    duration_ms: float,
    model_name: str = "claude-sonnet-4-6",
    is_error: bool = False,
) -> str:
    return json.dumps(
        {
            "type": "result",
            "is_error": is_error,
            "duration_ms": duration_ms,
            "result": result_text,
            "usage": {
                "input_tokens": input_tokens,
                "cache_creation_input_tokens": cache_creation_input_tokens,
                "cache_read_input_tokens": cache_read_input_tokens,
                "output_tokens": output_tokens,
            },
            "modelUsage": {
                model_name: {
                    "inputTokens": input_tokens,
                    "outputTokens": output_tokens,
                }
            },
        },
        ensure_ascii=False,
    )


def _subprocess_env(repo_root: Path, private_dir: str) -> dict[str, str]:
    env = dict(os.environ)
    env["KEVH_REPO_ROOT"] = str(repo_root)
    env["KEV_HARNESS_PRIVATE_DIR"] = private_dir
    env["PYTHONPATH"] = str(REPO_ROOT / "src")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def test_pipeline_a_l2_cli_isolation_usage_and_verifier_pass(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """M1 isolated CLI JSON usage + M5 strict JSON parser -> M2/M3 SHA-256 verification & GO."""
    pub_repo = tmp_path / "pub_repo"
    base_nodes, _ = _wf_nodes_subset()
    _copy_base_configs(pub_repo, base_nodes)
    wf_l1 = [n for n in base_nodes if n.get("tier") == "L1"]
    assert len(wf_l1) == 5

    golden_rows = _build_wf_l1_samples(wf_l1, split="golden", count=5, all_high_risk_positive=True)
    golden_path = pub_repo / "data" / "golden" / "all.jsonl"
    golden_path.parent.mkdir(parents=True, exist_ok=True)
    golden_path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in golden_rows) + "\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("KEVH_REPO_ROOT", str(pub_repo))
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", "")

    observed_cwds: list[Path] = []
    observed_cmds: list[list[str]] = []
    label_by_sid = {str(r["sample_id"]): str(r["label"]) for r in golden_rows}
    call_idx = 0

    def _fake_cli_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        nonlocal call_idx
        call_idx += 1
        cwd = Path(kwargs["cwd"])
        assert cwd.is_dir()
        assert cwd.name.startswith("kevh-l2-cwd-")
        assert list(cwd.iterdir()) == []
        observed_cwds.append(cwd)
        observed_cmds.append(list(cmd))

        prompt = str(kwargs.get("input", ""))
        sid = next(s for s in label_by_sid if f"Sample ID: {s}" in prompt)
        ans = label_by_sid[sid]
        result_payload = json.dumps(
            {
                "answer": ans,
                "reason": f"verified ```code``` snippet for {sid}",
            },
            ensure_ascii=False,
        )
        stdout = _claude_envelope(
            result_payload,
            input_tokens=100 + call_idx,
            cache_creation_input_tokens=20 * call_idx,
            cache_read_input_tokens=30 * call_idx,
            output_tokens=10 + call_idx,
            duration_ms=25.0 + call_idx,
        )
        return subprocess.CompletedProcess(cmd, 0, stdout=stdout, stderr="")

    with monkeypatch.context() as mp:
        mp.setattr(l2_runner.shutil, "which", lambda name, path=None: "/opt/homebrew/bin/claude" if name == "claude" else None)
        mp.setattr(l2_runner.subprocess, "run", _fake_cli_run)
        report = l2_runner.run_l2_evaluation(
            input_path=golden_path,
            executor="claude",
            checkpoint_dir=tmp_path / "ckpt",
            model="claude-sonnet-4-6",
            effort="medium",
        )

    assert len(observed_cwds) == 5
    assert len({p.resolve() for p in observed_cwds}) == 5
    assert all(not p.exists() for p in observed_cwds)
    for cmd in observed_cmds:
        assert cmd[:10] == [
            "claude",
            "-p",
            "--safe-mode",
            "--tools",
            "",
            "--disable-slash-commands",
            "--strict-mcp-config",
            "--no-session-persistence",
            "--output-format",
            "json",
        ]
        assert "--model" in cmd and "--effort" in cmd

    assert report["parse_failures"] == 0
    assert report["parse_failure_sample_ids"] == []
    assert report["evaluated_count"] == 5
    assert report["n"] == 5
    assert report["l2_baseline_fn_rate"] == 0.0
    assert report["execution_metadata"] == {
        "model": "claude-sonnet-4-6",
        "effort": "medium",
        "isolated_cwd": True,
    }
    tok = report["token_usage"]
    assert tok["samples_with_usage"] == 5
    assert tok["input_tokens"] == sum(100 + i for i in range(1, 6))
    assert tok["cache_creation_input_tokens"] == sum(20 * i for i in range(1, 6))
    assert tok["cache_read_input_tokens"] == sum(30 * i for i in range(1, 6))
    assert tok["total_input_tokens"] == (
        tok["input_tokens"] + tok["cache_creation_input_tokens"] + tok["cache_read_input_tokens"]
    )
    assert tok["output_tokens"] == sum(10 + i for i in range(1, 6))
    assert report["latency_summary_ms"]["count"] == 5

    report_path = tmp_path / "l2-baseline.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    cli_proc = subprocess.run(
        [
            sys.executable,
            "-B",
            str(SCRIPTS_DIR / "verify_l2_baseline.py"),
            str(report_path),
            "--golden",
            str(golden_path),
        ],
        env=_subprocess_env(pub_repo, ""),
        capture_output=True,
        text=True,
        check=False,
    )
    assert cli_proc.returncode == 0, cli_proc.stderr

    probed = probe_l2_baseline(
        repo_root=pub_repo,
        l2_report_path=report_path,
        require_empirical=True,
        golden_path=golden_path,
    )
    assert probed["l2_baseline_fn_rate"] == 0.0
    assert probed["input_sha256"] == hashlib.sha256(golden_path.read_bytes()).hexdigest()

    thresholds = registry.load_thresholds(pub_repo / "config" / "thresholds.json")
    verdict = evaluate_single_model_verdict(
        ece_calibrated=0.02,
        abstain_rate=0.10,
        false_negative_rate=0.0,
        l2_baseline_fn_rate=probed["l2_baseline_fn_rate"],
        thresholds=thresholds,
        operating_threshold=0.80,
    )
    assert verdict["verdict"] == "GO"


def test_pipeline_a_ambiguous_or_error_l2_response_blocks_verdict_go(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Ambiguous JSON, duplicate keys, broken array, or CLI is_error=True blocks verifier & GO."""
    pub_repo = tmp_path / "pub_repo_neg"
    base_nodes, _ = _wf_nodes_subset()
    _copy_base_configs(pub_repo, base_nodes)
    wf_l1 = [n for n in base_nodes if n.get("tier") == "L1"]

    golden_rows = _build_wf_l1_samples(wf_l1, split="golden", count=5, all_high_risk_positive=True)
    val_rows = _build_wf_l1_samples(wf_l1, split="val", count=5)
    golden_path = pub_repo / "data" / "golden" / "all.jsonl"
    val_path = pub_repo / "data" / "lora" / "val.jsonl"
    golden_path.parent.mkdir(parents=True, exist_ok=True)
    val_path.parent.mkdir(parents=True, exist_ok=True)
    golden_path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in golden_rows) + "\n",
        encoding="utf-8",
    )
    val_path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in val_rows) + "\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("KEVH_REPO_ROOT", str(pub_repo))
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", "")

    label_by_sid = {str(r["sample_id"]): str(r["label"]) for r in golden_rows}
    bad_sid = str(golden_rows[1]["sample_id"])  # WF-03 high-risk positive ("true")

    def _run_with_bad_response(
        tag: str,
        *,
        result_text: str,
        is_error: bool = False,
    ) -> dict[str, Any]:
        def _fake_cli_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
            prompt = str(kwargs.get("input", ""))
            sid = next(s for s in label_by_sid if f"Sample ID: {s}" in prompt)
            if sid == bad_sid:
                stdout = _claude_envelope(
                    result_text,
                    input_tokens=150,
                    cache_creation_input_tokens=10,
                    cache_read_input_tokens=20,
                    output_tokens=25,
                    duration_ms=40.0,
                    is_error=is_error,
                )
            else:
                stdout = _claude_envelope(
                    json.dumps({"answer": label_by_sid[sid], "reason": "ok"}),
                    input_tokens=100,
                    cache_creation_input_tokens=0,
                    cache_read_input_tokens=0,
                    output_tokens=12,
                    duration_ms=20.0,
                )
            return subprocess.CompletedProcess(cmd, 0, stdout=stdout, stderr="")

        with monkeypatch.context() as mp:
            mp.setattr(l2_runner.shutil, "which", lambda name, path=None: "/opt/homebrew/bin/claude" if name == "claude" else None)
            mp.setattr(l2_runner.subprocess, "run", _fake_cli_run)
            return l2_runner.run_l2_evaluation(
                input_path=golden_path,
                executor="claude",
                checkpoint_dir=tmp_path / f"ckpt_{tag}",
            )

    ambiguous_report = _run_with_bad_response(
        "ambiguous",
        result_text='{"answer": "true", "reason": "first"}\n{"answer": "false", "reason": "second"}',
    )
    assert ambiguous_report["parse_failures"] == 1
    assert ambiguous_report["parse_failure_sample_ids"] == [bad_sid]
    assert ambiguous_report["token_usage"]["samples_with_usage"] == 5
    assert ambiguous_report["token_usage"]["input_tokens"] == 550
    assert ambiguous_report["high_risk_fn_details"][0]["sample_id"] == bad_sid
    assert ambiguous_report["high_risk_fn_details"][0]["parse_failed"] is True
    assert ambiguous_report["high_risk_fn_details"][0]["pred_label"] is None

    errors = verify_l2_report_dict(
        ambiguous_report,
        expected_n=5,
        expected_l1_nodes=[str(n["id"]) for n in wf_l1],
        expected_input_sha256=hashlib.sha256(golden_path.read_bytes()).hexdigest(),
    )
    assert any("parse_failures" in err or "parse_failed" in err for err in errors)

    bad_report_path = tmp_path / "bad-l2-ambiguous.json"
    bad_report_path.write_text(json.dumps(ambiguous_report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    with pytest.raises(ValueError, match="Contract 3"):
        probe_l2_baseline(
            repo_root=pub_repo,
            l2_report_path=bad_report_path,
            require_empirical=True,
            golden_path=golden_path,
        )

    cli_proc = subprocess.run(
        [
            sys.executable,
            "-B",
            str(SCRIPTS_DIR / "verify_l2_baseline.py"),
            str(bad_report_path),
            "--golden",
            str(golden_path),
        ],
        env=_subprocess_env(pub_repo, ""),
        capture_output=True,
        text=True,
        check=False,
    )
    assert cli_proc.returncode == 1

    _stub_bench_infra(monkeypatch, tmp_path)
    with pytest.raises(ValueError, match="Contract 3"):
        bench_runner.run_offline_benchmark(
            repo_root=pub_repo,
            report_mode="single_model",
            model="kev-4b",
            checkpoint_id="lora/wf-blocked",
            checkpoint_run=".scratch/wf-blocked",
            l2_baseline_path=bad_report_path,
        )

    for tag, bad_text, is_err in (
        ("dup_key", '{"answer": "true", "answer": "false", "reason": "dup"}', False),
        ("broken_arr", '[, {"answer": "true", "reason": "broken"}]', False),
        ("is_err", '{"answer": "true", "reason": "ignored"}', True),
    ):
        rep = _run_with_bad_response(tag, result_text=bad_text, is_error=is_err)
        assert rep["parse_failures"] == 1
        assert rep["token_usage"]["samples_with_usage"] == 5
        rep_file = tmp_path / f"bad-l2-{tag}.json"
        rep_file.write_text(json.dumps(rep, ensure_ascii=False) + "\n", encoding="utf-8")
        with pytest.raises(ValueError, match="Contract 3"):
            probe_l2_baseline(
                repo_root=pub_repo,
                l2_report_path=rep_file,
                require_empirical=True,
                golden_path=golden_path,
            )


def test_pipeline_b_external_overlay_e2e_flagless_verify_and_tamper_protection(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """External private overlay mount: L2 -> single-model bench -> flagless verify -> tamper & overwrite gates."""
    fake_repo = tmp_path / "fake_repo"
    ext_priv = tmp_path / "ext_priv"

    base_nodes, local_nodes = _wf_nodes_subset(exclude_ids={"WF-15"})
    _copy_base_configs(fake_repo, base_nodes)
    (fake_repo / "scripts").mkdir(parents=True, exist_ok=True)
    for script_name in (
        "run_l2_baseline.py",
        "verify_l2_baseline.py",
        "run_benchmark.py",
        "verify_benchmark.py",
    ):
        shutil.copy2(SCRIPTS_DIR / script_name, fake_repo / "scripts" / script_name)

    (ext_priv / "config").mkdir(parents=True, exist_ok=True)
    (ext_priv / "config" / "nodes.local.json").write_text(
        json.dumps({"schema_version": 1, "nodes": local_nodes}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("KEVH_REPO_ROOT", str(fake_repo))
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(ext_priv))

    wf_l1 = registry.l1_nodes(repo_root=fake_repo)
    assert {str(n["id"]) for n in wf_l1} == {"WF-01", "WF-03", "WF-08", "WF-12", "WF-15"}

    golden_rows = _build_wf_l1_samples(wf_l1, split="golden", count=20)
    val_rows = _build_wf_l1_samples(wf_l1, split="val", count=10)
    golden_path = ext_priv / "data" / "golden" / "all.jsonl"
    val_path = ext_priv / "data" / "lora" / "val.jsonl"
    golden_path.parent.mkdir(parents=True, exist_ok=True)
    val_path.parent.mkdir(parents=True, exist_ok=True)
    golden_path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in golden_rows) + "\n",
        encoding="utf-8",
    )
    val_path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in val_rows) + "\n",
        encoding="utf-8",
    )

    run_l2_mod = _load_script_module("fake_run_l2_mod", fake_repo / "scripts" / "run_l2_baseline.py")
    run_bench_mod = _load_script_module("fake_run_bench_mod", fake_repo / "scripts" / "run_benchmark.py")

    # 1. Writing L2 output into public fake_repo/reports/ must fail closed in private mode
    rc_blocked_l2 = run_l2_mod.main(
        [
            "--output-json",
            "reports/l2-baseline-benchmark.json",
            "--checkpoint-dir",
            str(tmp_path / "l2_ckpt_blocked"),
        ]
    )
    assert rc_blocked_l2 == 1
    assert not (fake_repo / "reports" / "l2-baseline-benchmark.json").exists()

    # 2. Run L2 baseline with default private output routing -> ext_priv/reports/l2-baseline-benchmark.json
    label_by_sid = {str(r["sample_id"]): str(r["label"]) for r in golden_rows}

    def _fake_l2_cli(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        prompt = str(kwargs.get("input", ""))
        sid = next(s for s in label_by_sid if f"Sample ID: {s}" in prompt)
        stdout = _claude_envelope(
            json.dumps({"answer": label_by_sid[sid], "reason": "overlay l2 ok"}),
            input_tokens=80,
            cache_creation_input_tokens=0,
            cache_read_input_tokens=0,
            output_tokens=10,
            duration_ms=15.0,
        )
        return subprocess.CompletedProcess(cmd, 0, stdout=stdout, stderr="")

    with monkeypatch.context() as mp:
        mp.setattr(l2_runner.shutil, "which", lambda name, path=None: "/opt/homebrew/bin/claude" if name == "claude" else None)
        mp.setattr(l2_runner.subprocess, "run", _fake_l2_cli)
        rc_l2 = run_l2_mod.main(["--checkpoint-dir", str(tmp_path / "l2_ckpt")])
    assert rc_l2 == 0
    ext_l2_json = ext_priv / "reports" / "l2-baseline-benchmark.json"
    assert ext_l2_json.is_file()
    assert not (fake_repo / "reports").exists()

    # 3. Run single-model benchmark via run_benchmark.py -> ext_priv/reports/phase1-lora-benchmark.json
    _stub_bench_infra(monkeypatch, tmp_path, confidence=0.96, accuracy_ratio=1.0)
    rc_bench = run_bench_mod.main(
        [
            "--offline",
            "--single-model",
            "kev-4b",
            "--checkpoint-id",
            "lora/ext-priv-r16",
            "--checkpoint-run",
            ".scratch/ext-priv-r16",
            "--l2-baseline",
            "reports/l2-baseline-benchmark.json",
        ]
    )
    assert rc_bench == 0
    ext_bench_json = ext_priv / "reports" / "phase1-lora-benchmark.json"
    assert ext_bench_json.is_file()
    assert not (fake_repo / "reports").exists()

    bench_payload = json.loads(ext_bench_json.read_text(encoding="utf-8"))
    assert bench_payload["verdict"] == "GO"
    assert bench_payload["l2_baseline_source"]["path"] == "reports/l2-baseline-benchmark.json"

    # 4. Real CLI verify_benchmark.py without --l2-baseline or --golden passes (exit 0)
    env = _subprocess_env(fake_repo, str(ext_priv))
    verify_ok = subprocess.run(
        [
            sys.executable,
            "-B",
            str(fake_repo / "scripts" / "verify_benchmark.py"),
            "reports/phase1-lora-benchmark.json",
        ],
        cwd=fake_repo,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert verify_ok.returncode == 0, verify_ok.stderr

    # 5. run_benchmark.py without --overwrite refuses to overwrite existing ext_priv report
    orig_bench_bytes = ext_bench_json.read_bytes()
    overwrite_blocked = subprocess.run(
        [
            sys.executable,
            "-B",
            str(fake_repo / "scripts" / "run_benchmark.py"),
            "--offline",
            "--single-model",
            "kev-4b",
            "--checkpoint-id",
            "lora/ext-priv-r16",
            "--checkpoint-run",
            ".scratch/ext-priv-r16",
            "--l2-baseline",
            "reports/l2-baseline-benchmark.json",
        ],
        cwd=fake_repo,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert overwrite_blocked.returncode == 1
    assert "overwrite" in overwrite_blocked.stderr.lower()
    assert ext_bench_json.read_bytes() == orig_bench_bytes

    # 6. Tamper golden file by 1 byte while keeping both reports' input_sha256 identical -> exit 1
    golden_bytes = golden_path.read_text(encoding="utf-8")
    tampered_text = golden_bytes.replace("sample 0", "sample X", 1)
    assert tampered_text != golden_bytes
    golden_path.write_text(tampered_text, encoding="utf-8")

    verify_tampered = subprocess.run(
        [
            sys.executable,
            "-B",
            str(fake_repo / "scripts" / "verify_benchmark.py"),
            "reports/phase1-lora-benchmark.json",
        ],
        cwd=fake_repo,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert verify_tampered.returncode == 1
    assert "sha-256" in verify_tampered.stderr.lower() or "mismatch" in verify_tampered.stderr.lower()


@pytest.mark.parametrize(
    "raw_answer",
    [
        {"type": "noul", "noul": float("nan")},
        {"type": "noul", "noul": float("inf")},
        {"type": "noul", "noul": True},
        {"type": "noul", "noul": -0.5},
        {"type": "noul", "noul": 1.2},
        {"type": "noul", "noul": 10**400},
        {"type": "noul", "noul": 0.9, "answer_confidence": float("nan")},
        {"type": "noul", "noul": 0.9, "confidence": True},
        {"type": "choice", "choice": "complex", "probabilities": {"complex": 1.2, "simple": 0.0}},
        {"type": "choice", "choice": "complex", "probabilities": {"complex": float("nan"), "simple": 0.1}},
        {"type": "score", "score": 2.0, "probabilities": {"0": 0.0, "1": 0.0, "2": -0.5, "3": 1.0}},
        {"type": "score", "score": 10**400, "probabilities": {"0": 0.1, "1": 0.2, "2": 0.7, "3": 0.0}},
    ],
)
def test_pipeline_c_kev_client_strict_numeric_rejects_before_shadow(
    raw_answer: dict[str, Any],
) -> None:
    """Non-finite, bool, negative, or out-of-range metrics fail KevResponseError before Shadow."""
    with pytest.raises(KevResponseError):
        normalize_answer("q", raw_answer)

    client = KevClient(
        transport=lambda method, path, payload, timeout: {
            "model": "kev-4b",
            "answers": {"q": raw_answer},
        }
    )
    with pytest.raises(KevResponseError):
        client.system_one(
            {"node_task": "check"},
            {
                "q": {
                    "type": raw_answer["type"],
                    "instructions": "Evaluate",
                    **(
                        {"criteria": {"complex": "high", "simple": "low"}}
                        if raw_answer["type"] == "choice"
                        else (
                            {"criteria": ["0", "1", "2", "3"]}
                            if raw_answer["type"] == "score"
                            else {}
                        )
                    ),
                }
            },
        )


def test_pipeline_c_normalized_answer_to_shadow_metrics_split_and_conservative_fn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Normalized KevClient outputs flow into Shadow: unlabeled accuracy stays None, high-risk FN triggers."""
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", "")
    monkeypatch.delenv("KEVH_L1_ENABLED", raising=False)

    # Redline isolation: L0 and L2 nodes are forbidden in Shadow and assert_l1
    with pytest.raises(redline.RedlineViolation):
        redline.assert_l1("WF-02")
    with pytest.raises(redline.RedlineViolation):
        run_shadow_comparison("WF-09", l2_result={"label": "true"}, l1_prediction={"pred_label": "true", "answer_confidence": 0.95})
    with pytest.raises(ValueError, match="locked"):
        run_shadow_comparison(
            "WF-01",
            l2_result={"label": "complex"},
            l1_prediction={"pred_label": "complex", "answer_confidence": 0.95},
            flags_override={"enables_l1_traffic": True},
        )

    detector = SlidingWindowAnomalyDetector(
        window_size=10,
        ece_max=0.05,
        abstain_rate_max=0.35,
        high_risk_fn_max=0,
    )

    unlabeled_cases = [
        (
            "WF-01",
            {"label": "complex"},
            normalize_answer(
                "q",
                {
                    "type": "choice",
                    "choice": "complex",
                    "probabilities": {"complex": 0.94, "medium": 0.04, "simple": 0.02},
                },
            ).to_dict(),
        ),
        (
            "WF-08",
            {"label": "false"},
            normalize_answer("q", {"type": "noul", "noul": 0.05}).to_dict(),
        ),
        (
            "WF-12",
            {"label": "true"},
            normalize_answer("q", {"type": "noul", "noul": 0.96}).to_dict(),
        ),
        # High-risk positive L2="true" vs high-confidence L1="false" -> conservative FN fallback
        (
            "WF-03",
            {"label": "true"},
            normalize_answer("q", {"type": "noul", "noul": 0.04}).to_dict(),
        ),
    ]

    reports = []
    for node_id, l2_res, l1_pred in unlabeled_cases:
        rep = run_shadow_comparison(
            node_id,
            l2_result=l2_res,
            l1_prediction=l1_pred,
            ground_truth=None,
            detector=detector,
        )
        assert rep.correct is None
        assert rep.shadow_only is True
        assert rep.enables_l1_traffic is False
        assert rep.decision_applied is False
        assert rep.finding_c_permitted is False
        reports.append(rep)

    assert [r.agreed for r in reports] == [True, True, True, False]
    assert reports[3].abstained is False
    assert reports[3].l1_pred_label == "false"

    anomaly = detector.evaluate()
    assert anomaly.rollback_recommended is True
    assert "HIGH_RISK_FN_DETECTED" in anomaly.triggers
    assert anomaly.metrics["high_risk_fn_count"] == 1
    assert anomaly.metrics["agreement_rate"] == pytest.approx(0.75)
    assert anomaly.metrics["verified_count"] == 0
    assert anomaly.metrics["verified_accuracy"] is None
    assert anomaly.metrics["verified_ece"] is None
    assert anomaly.metrics["unlabeled_count"] == 4
    assert anomaly.metrics["unlabeled_rate"] == pytest.approx(1.0)

    # Mixed batch: only records with explicit ground_truth contribute to verified_accuracy / verified_ece
    mixed_detector = SlidingWindowAnomalyDetector(window_size=10, ece_max=0.25, high_risk_fn_max=0)
    run_shadow_comparison(
        "WF-08",
        l2_result={"label": "false"},
        l1_prediction=normalize_answer("q", {"type": "noul", "noul": 0.10}).to_dict(),
        ground_truth="false",
        detector=mixed_detector,
    )
    run_shadow_comparison(
        "WF-12",
        l2_result={"label": "true"},
        l1_prediction=normalize_answer("q", {"type": "noul", "noul": 0.90}).to_dict(),
        ground_truth=None,
        detector=mixed_detector,
    )
    mixed_anomaly = mixed_detector.evaluate()
    assert mixed_anomaly.rollback_recommended is False
    assert mixed_anomaly.metrics["agreement_rate"] == pytest.approx(1.0)
    assert mixed_anomaly.metrics["verified_count"] == 1
    assert mixed_anomaly.metrics["unlabeled_count"] == 1
    assert mixed_anomaly.metrics["unlabeled_rate"] == pytest.approx(0.5)
    assert mixed_anomaly.metrics["verified_accuracy"] == pytest.approx(1.0)
    assert mixed_anomaly.metrics["verified_ece"] == pytest.approx(0.10)
