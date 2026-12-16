"""Unit tests for M3 single-model benchmark runner, checkpoint identity, and run_benchmark CLI."""

from __future__ import annotations

from fractions import Fraction
import hashlib
import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

from kevh import registry
from kevh.bench import runner as runner_mod
from kevh.bench.runner import (
    ModelIdentityError,
    OfflineAuditError,
    render_markdown_report,
    run_offline_benchmark,
    verify_kev_model_identity,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
VERIFY_SCRIPT = REPO_ROOT / "scripts" / "verify_benchmark.py"
RUN_BENCH_SCRIPT = REPO_ROOT / "scripts" / "run_benchmark.py"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_VERIFY_MOD = _load_module("verify_benchmark_runner_test_mod", VERIFY_SCRIPT)
_RUN_BENCH_MOD = _load_module("run_benchmark_runner_test_mod", RUN_BENCH_SCRIPT)


def _make_sample_records(samples: list[dict[str, Any]], *, confidence: float, accuracy_ratio: float) -> list[dict[str, Any]]:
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
        elif prim == "noul":
            pred = truth if is_correct else ("false" if truth == "true" else "true")
            p_true = confidence if pred == "true" else (1.0 - confidence)
            probs = {"true": p_true, "false": 1.0 - p_true}
        elif prim == "score":
            n_levels = len(sample["questions"]["q"]["criteria"])
            keys = [str(i) for i in range(n_levels)]
            wrong = "0" if truth != "0" else "1"
            pred = truth if is_correct else wrong
            other_prob = (1.0 - confidence) / max(1, len(keys) - 1)
            probs = {k: (confidence if k == pred else other_prob) for k in keys}
        else:
            raise ValueError(f"Unsupported primitive {prim!r}")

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
            "latency_ms": 12.5,
        }
        if prim == "score":
            rec["score"] = round(sum(int(k) * v for k, v in probs.items()), 6)
        elif prim == "noul":
            rec["noul"] = round(probs["true"], 6)
        records.append(rec)
    return records


def _write_valid_l2_file(
    path: Path,
    *,
    fn_count: int = 20,
    hrp: int = 200,
    n: int = 497,
    l1_nodes: list[dict[str, Any]] | None = None,
    golden_path: Path | None = None,
    input_sha256: str | None = None,
) -> dict[str, Any]:
    l1_nodes = registry.l1_nodes() if l1_nodes is None else l1_nodes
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
    resolved_sha = (
        input_sha256
        if input_sha256 is not None
        else (
            hashlib.sha256(golden_path.read_bytes()).hexdigest()
            if golden_path is not None
            else "b" * 64
        )
    )
    rep = {
        "schema_version": 1,
        "report_type": "l2_baseline",
        "executor": "claude",
        "executor_command": ["claude", "-p", "--output-format", "text"],
        "input_path": "data/golden/all.jsonl",
        "input_sha256": resolved_sha,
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
    path.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    return rep


def test_verify_kev_model_identity_custom_checkpoint_and_fallback_rejection() -> None:
    # Default behavior unchanged
    verify_kev_model_identity("4b", {"run": "jaredpalmer/kev-4b@6cfce5c2"})
    with pytest.raises(ModelIdentityError):
        verify_kev_model_identity("4b", {"run": "jaredpalmer/kev-0.8b@bf75a6a8"})

    # Custom checkpoint_id matching directory basename or relative suffix
    verify_kev_model_identity(
        "4b",
        {"run": "/tmp/work/.scratch/kev-4b-lora-r16"},
        checkpoint_id="kev-4b-lora-r16",
    )
    verify_kev_model_identity(
        "4b",
        {"run": "/tmp/work/.scratch/lora/kev-4b-r16"},
        checkpoint_id=".scratch/lora/kev-4b-r16",
    )

    # Custom expected_run matching local path suffix
    verify_kev_model_identity(
        "4b",
        {"run": "/tmp/work/.scratch/lora-r16-out"},
        expected_run=".scratch/lora-r16-out",
        checkpoint_id="kev-4b-lora-r16",
    )

    # Fallback to runs/smoke or wrong checkpoint MUST raise ModelIdentityError
    with pytest.raises(ModelIdentityError):
        verify_kev_model_identity(
            "4b",
            {"run": "runs/smoke"},
            checkpoint_id="kev-4b-lora-r16",
        )
    with pytest.raises(ModelIdentityError):
        verify_kev_model_identity(
            "4b",
            {"run": "/tmp/work/.scratch/other-checkpoint"},
            expected_run=".scratch/lora-r16-out",
            checkpoint_id="kev-4b-lora-r16",
        )


def _setup_synthetic_bench_repo(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    val_samples: list[dict[str, Any]] | None = None,
    golden_samples: list[dict[str, Any]] | None = None,
) -> Path:
    """Create a self-contained public repo layout with data/lora/val.jsonl and data/golden/all.jsonl."""
    import shutil

    pub_repo = tmp_path / "syn_bench_repo"
    (pub_repo / "config").mkdir(parents=True, exist_ok=True)
    (pub_repo / "data" / "lora").mkdir(parents=True, exist_ok=True)
    (pub_repo / "data" / "golden").mkdir(parents=True, exist_ok=True)

    for cfg_name in ("nodes.json", "roots.json", "thresholds.json", "secret_patterns.txt"):
        shutil.copy2(REPO_ROOT / "config" / cfg_name, pub_repo / "config" / cfg_name)

    if val_samples is None:
        (pub_repo / "data" / "lora" / "val.jsonl").write_text(
            (REPO_ROOT / "data" / "public" / "val.jsonl").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
    else:
        (pub_repo / "data" / "lora" / "val.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in val_samples) + "\n",
            encoding="utf-8",
        )

    if golden_samples is None:
        (pub_repo / "data" / "golden" / "all.jsonl").write_text(
            (REPO_ROOT / "data" / "public" / "all.jsonl").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
    else:
        (pub_repo / "data" / "golden" / "all.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in golden_samples) + "\n",
            encoding="utf-8",
        )

    monkeypatch.setenv("KEVH_REPO_ROOT", str(pub_repo))
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", "")
    return pub_repo


def _make_wf_samples(split: str, count: int, *, target_hrp: int | None = None) -> list[dict[str, Any]]:
    wf_l1 = registry.l1_nodes()
    rows: list[dict[str, Any]] = []
    if target_hrp is not None and count >= 10:
        # Ensure exact target_hrp high-risk positives, with 2 of them in the last 5 samples
        # (for accuracy_ratio=0.99 on 497 -> 5 errors at indices 492..496, yielding fn_count=2).
        hrp_indices = set(range(target_hrp - 2)) | {count - 5, count - 4}
        non_hrp_nodes = [n for n in wf_l1 if n["id"] != "WF-03"]
        for idx in range(count):
            if idx in hrp_indices:
                nid = "WF-03"
                prim = "noul"
                crit: Any = {"true": "yes", "false": "no"}
                lbl = "true"
            else:
                node = non_hrp_nodes[idx % len(non_hrp_nodes)]
                nid = str(node["id"])
                prim = str(node["primitive"])
                if prim == "choice":
                    crit = {"complex": "hard", "medium": "mid", "simple": "easy"}
                    lbl = "simple"
                else:
                    crit = {"true": "yes", "false": "no"}
                    lbl = "false"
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

    for idx in range(count):
        node = wf_l1[idx % len(wf_l1)]
        nid = str(node["id"])
        prim = str(node["primitive"])
        if prim == "choice":
            crit = {"complex": "hard", "medium": "mid", "simple": "easy"}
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


def test_run_offline_benchmark_single_model_go_and_nogo(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    pub_repo = _setup_synthetic_bench_repo(tmp_path, monkeypatch)
    l2_file = tmp_path / "l2-baseline-benchmark.json"
    l2_rep = _write_valid_l2_file(
        l2_file,
        fn_count=20,
        hrp=100,
        n=220,
        golden_path=pub_repo / "data" / "golden" / "all.jsonl",
    )  # 0.20

    captured_calls: list[dict[str, Any]] = []

    def _make_stub_run_kev(conf: float, acc: float):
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
            captured_calls.append(
                {
                    "model_size": model_size,
                    "checkpoint_run": checkpoint_run,
                    "checkpoint_id": checkpoint_id,
                    "port": port,
                }
            )
            return {
                "model": f"kev-{model_size}",
                "backend": "kev-mlx-http",
                "isolation_mode": "one_question_per_request",
                "server_meta": {
                    "run": checkpoint_id or ".scratch/lora-r16",
                    "backend": "mlx",
                    "device": "mps",
                },
                "offline_proof": {
                    "enforcement": "sandbox_exec_loopback_and_lsof",
                    "sandbox_profile": "loopback_only",
                    "sandbox_enforced": True,
                    "lsof_checks_passed": 2,
                    "lsof_checks": [],
                    "outbound_sockets_detected": 0,
                },
                "val_records": _make_sample_records(list(samples_val), confidence=conf, accuracy_ratio=acc),
                "golden_records": _make_sample_records(list(samples_golden), confidence=conf, accuracy_ratio=acc),
                "memory": {"peak_rss_mb": 420.0},
            }
        return _stub_run_kev

    monkeypatch.setattr(
        runner_mod,
        "_resolve_asset_dir",
        lambda *args, **kwargs: tmp_path,
    )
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

    # 1. GO scenario (well-calibrated high accuracy, low abstain, low FN)
    monkeypatch.setattr(runner_mod, "run_kev_model", _make_stub_run_kev(conf=0.95, acc=0.95))
    report_go = run_offline_benchmark(
        repo_root=pub_repo,
        report_mode="single_model",
        model="kev-4b",
        checkpoint_id="lora/kev-4b-r16-v1",
        checkpoint_run=".scratch/lora-r16-v1",
        l2_baseline_path=l2_file,
    )
    assert report_go["report_mode"] == "single_model"
    assert report_go["model"] == "kev-4b"
    assert report_go["checkpoint_id"] == "lora/kev-4b-r16-v1"
    assert report_go["l2_baseline_fn_rate"] == l2_rep["l2_baseline_fn_rate"]
    assert report_go["l2_baseline_source"]["input_sha256"] == l2_rep["input_sha256"]
    assert isinstance(report_go["models"], dict) and list(report_go["models"].keys()) == ["kev-4b"]
    assert report_go["verdict"] == "GO"
    assert captured_calls[-1]["checkpoint_run"] == ".scratch/lora-r16-v1"

    raw_go = json.dumps(report_go, ensure_ascii=False)
    assert ("/" + "Users/") not in raw_go
    errs_go = _VERIFY_MOD.verify_report_dict(
        report_go,
        expected_thresholds=registry.load_thresholds(),
        expected_golden_count=220,
        expected_l1_nodes=[str(n["id"]) for n in registry.l1_nodes()],
        raw_text=raw_go,
        l2_baseline_path=l2_file,
    )
    assert errs_go == [], errs_go
    md_go = render_markdown_report(report_go)
    assert "single_model" in md_go or "kev-4b" in md_go
    assert ("/" + "Users/") not in md_go

    # 2. NO-GO scenario (miscalibrated / high error -> must include rollback + 5-node error_analysis)
    monkeypatch.setattr(runner_mod, "run_kev_model", _make_stub_run_kev(conf=0.95, acc=0.55))
    report_nogo = run_offline_benchmark(
        repo_root=pub_repo,
        report_mode="single_model",
        model="kev-4b",
        checkpoint_id="lora/kev-4b-r16-bad",
        checkpoint_run=".scratch/lora-r16-bad",
        l2_baseline_path=l2_file,
    )
    assert report_nogo["verdict"] == "NO-GO"
    assert "rollback" in report_nogo and report_nogo["rollback"]["deprecated"] is True
    assert report_nogo["rollback"]["checkpoint_id"] == "lora/kev-4b-r16-bad"
    assert "error_analysis" in report_nogo
    assert len(report_nogo["error_analysis"]["per_node"]) == 5

    raw_nogo = json.dumps(report_nogo, ensure_ascii=False)
    assert ("/" + "Users/") not in raw_nogo
    errs_nogo = _VERIFY_MOD.verify_report_dict(
        report_nogo,
        expected_thresholds=registry.load_thresholds(),
        expected_golden_count=220,
        expected_l1_nodes=[str(n["id"]) for n in registry.l1_nodes()],
        raw_text=raw_nogo,
        l2_baseline_path=l2_file,
    )
    assert errs_nogo == [], errs_nogo
    md_nogo = render_markdown_report(report_nogo)
    assert "NO-GO" in md_nogo
    assert ("/" + "Users/") not in md_nogo

    # 3. Absolute path in checkpoint_id MUST fail loud
    with pytest.raises(ValueError):
        run_offline_benchmark(
            repo_root=pub_repo,
            report_mode="single_model",
            model="kev-4b",
            checkpoint_id="/" + "Users/example/lora-ckpt",
            checkpoint_run=".scratch/lora-r16-v1",
            l2_baseline_path=l2_file,
        )

    # 4. Missing L2 baseline in single_model mode MUST fail loud
    with pytest.raises(FileNotFoundError):
        run_offline_benchmark(
            repo_root=pub_repo,
            report_mode="single_model",
            model="kev-4b",
            checkpoint_id="lora/kev-4b-r16-v1",
            checkpoint_run=".scratch/lora-r16-v1",
            l2_baseline_path=tmp_path / "missing-l2.json",
        )


def test_run_benchmark_cli_single_model_args_and_rollback_record(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    # Missing --offline -> exit 2
    assert _RUN_BENCH_MOD.main(["--single-model", "kev-4b"]) == 2

    # Missing --l2-baseline in single-model mode -> exit 2
    assert _RUN_BENCH_MOD.main(["--offline", "--single-model", "kev-4b", "--checkpoint-id", "lora-v1"]) == 2

    captured_kwargs: dict[str, Any] = {}

    def _fake_run_offline(**kwargs: Any) -> dict[str, Any]:
        captured_kwargs.update(kwargs)
        return {
            "report_mode": "single_model",
            "model": "kev-4b",
            "checkpoint_id": "lora-v1",
            "verdict": "NO-GO",
            "verdict_reason": "ECE_EXCEEDED",
            "offline_proof": {
                "mode": "sandbox_exec_and_lsof_audit",
                "sandbox_loopback_kev": True,
                "sandbox_strict_laya": False,
                "lsof_checks_passed": 2,
                "outbound_sockets_detected": 0,
            },
            "rollback": {
                "action": "deprecate_checkpoint_and_maintain_l0_l2",
                "checkpoint_id": "lora-v1",
                "deprecated": True,
                "enables_l1_traffic": False,
                "review_pr_modified": False,
                "note": "Deprecated.",
            },
            "models": {
                "kev-4b": {
                    "model": "kev-4b",
                    "ece_raw": 0.09,
                    "ece_calibrated": 0.07,
                    "temperature": 1.2,
                    "latency_ms": {"p50": 20.0, "p95": 40.0},
                    "peak_unified_memory_mb": 400.0,
                    "abstain_rate": 0.2,
                    "verdict": "NO-GO",
                    "verdict_reason": "ECE_EXCEEDED",
                }
            },
        }

    monkeypatch.setattr(_RUN_BENCH_MOD, "run_offline_benchmark", _fake_run_offline)
    monkeypatch.setattr(_RUN_BENCH_MOD, "render_markdown_report", lambda rep: "# Synthetic\n")

    out_json = tmp_path / "lora.json"
    out_md = tmp_path / "lora.md"
    rb_file = tmp_path / "rollback.json"
    rc = _RUN_BENCH_MOD.main(
        [
            "--offline",
            "--single-model",
            "kev-4b",
            "--checkpoint-run",
            ".scratch/lora-ckpt",
            "--checkpoint-id",
            "lora-v1",
            "--l2-baseline",
            "reports/l2-baseline-benchmark.json",
            "--rollback-record",
            str(rb_file),
            "--out-json",
            str(out_json),
            "--out-md",
            str(out_md),
        ]
    )
    assert rc == 0
    assert captured_kwargs["report_mode"] == "single_model"
    assert captured_kwargs["require_sandbox"] is True
    assert captured_kwargs["model"] == "kev-4b"
    assert captured_kwargs["checkpoint_run"] == ".scratch/lora-ckpt"
    assert captured_kwargs["checkpoint_id"] == "lora-v1"
    assert captured_kwargs["l2_baseline_path"] == "reports/l2-baseline-benchmark.json"
    assert out_json.is_file()
    assert out_md.is_file()
    assert rb_file.is_file()
    rb_payload = json.loads(rb_file.read_text(encoding="utf-8"))
    assert rb_payload["deprecated"] is True
    assert rb_payload["checkpoint_id"] == "lora-v1"


def test_single_model_runner_rejects_degraded_or_unavailable_sandbox(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    pub_repo = _setup_synthetic_bench_repo(tmp_path, monkeypatch)
    l2_file = tmp_path / "l2-baseline-benchmark.json"
    _write_valid_l2_file(
        l2_file,
        fn_count=20,
        hrp=100,
        n=220,
        golden_path=pub_repo / "data" / "golden" / "all.jsonl",
    )

    kev_called = False

    def _forbidden_run_kev(*args: Any, **kwargs: Any) -> dict[str, Any]:
        nonlocal kev_called
        kev_called = True
        raise AssertionError("run_kev_model must not be called when sandbox-exec is unavailable or disabled")

    monkeypatch.setattr(runner_mod, "_resolve_asset_dir", lambda *args, **kwargs: tmp_path)
    monkeypatch.setattr(runner_mod, "run_kev_model", _forbidden_run_kev)

    # 1. Explicit require_sandbox=False in single_model mode MUST raise OfflineAuditError immediately
    with pytest.raises(OfflineAuditError, match="require_sandbox=True"):
        run_offline_benchmark(
            repo_root=pub_repo,
            report_mode="single_model",
            model="kev-4b",
            checkpoint_id="lora/kev-4b-r16-v1",
            checkpoint_run=".scratch/lora-r16-v1",
            l2_baseline_path=l2_file,
            require_sandbox=False,
        )
    assert kev_called is False

    # 2. Real probe_offline_enforcement when sandbox-exec binary is missing MUST raise OfflineAuditError
    orig_which = runner_mod.shutil.which
    monkeypatch.setattr(
        runner_mod.shutil,
        "which",
        lambda name: None if name == "sandbox-exec" else orig_which(name),
    )
    with pytest.raises(OfflineAuditError, match="sandbox-exec"):
        run_offline_benchmark(
            repo_root=pub_repo,
            report_mode="single_model",
            model="kev-4b",
            checkpoint_id="lora/kev-4b-r16-v1",
            checkpoint_run=".scratch/lora-r16-v1",
            l2_baseline_path=l2_file,
        )
    assert kev_called is False

    # 3. Even if probe_offline_enforcement returns degraded loopback=False, runner MUST refuse startup
    monkeypatch.setattr(
        runner_mod,
        "probe_offline_enforcement",
        lambda *args, **kwargs: {
            "mode": "env_offline_plus_lsof_audit",
            "sandbox_exec_bin": None,
            "lsof_bin": "/usr/sbin/lsof",
            "strict_sb_path": None,
            "loopback_sb_path": None,
            "sandbox_strict_laya": False,
            "sandbox_loopback_kev": False,
        },
    )
    with pytest.raises(OfflineAuditError, match="sandbox-exec"):
        run_offline_benchmark(
            repo_root=pub_repo,
            report_mode="single_model",
            model="kev-4b",
            checkpoint_id="lora/kev-4b-r16-v1",
            checkpoint_run=".scratch/lora-r16-v1",
            l2_baseline_path=l2_file,
        )
    assert kev_called is False


def test_m3_b3_non_terminating_fn_boundary_2_over_239_consistency_and_guard(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    # Exact audit-m3-r2.md B3 reproduction on 5 WF-* nodes:
    # 135 val + 497 golden samples (239 high-risk positives), confidence=0.95, accuracy_ratio=0.99
    # produces fn_count=2, high_risk_positive_count=239 (exact 2/239 = 0.00836820083682008368...).
    # L2 baseline report stores float(2/239) = 0.008368200836820083 < Fraction(2, 239).
    # Model verdict, top-level verdict, and verify_report_dict MUST all agree on NO-GO
    # and produce full rollback + error_analysis.
    pub_repo = _setup_synthetic_bench_repo(
        tmp_path,
        monkeypatch,
        val_samples=_make_wf_samples("val", 135),
        golden_samples=_make_wf_samples("golden", 497, target_hrp=239),
    )
    l2_file = tmp_path / "l2-baseline-2-239.json"
    l2_rep = _write_valid_l2_file(
        l2_file,
        fn_count=2,
        hrp=239,
        golden_path=pub_repo / "data" / "golden" / "all.jsonl",
    )
    assert l2_rep["l2_baseline_fn_rate"] == 0.008368200836820083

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
            "server_meta": {
                "run": checkpoint_id or ".scratch/lora-r16-b3",
                "backend": "mlx",
                "device": "mps",
            },
            "offline_proof": {
                "enforcement": "sandbox_exec_loopback_and_lsof",
                "sandbox_profile": "loopback_only",
                "sandbox_enforced": True,
                "lsof_checks_passed": 2,
                "lsof_checks": [],
                "outbound_sockets_detected": 0,
            },
            "val_records": _make_sample_records(list(samples_val), confidence=0.95, accuracy_ratio=0.99),
            "golden_records": _make_sample_records(list(samples_golden), confidence=0.95, accuracy_ratio=0.99),
            "memory": {"peak_rss_mb": 420.0},
        }

    monkeypatch.setattr(runner_mod, "_resolve_asset_dir", lambda *args, **kwargs: tmp_path)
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
    monkeypatch.setattr(runner_mod, "run_kev_model", _stub_run_kev)

    report = run_offline_benchmark(
        repo_root=pub_repo,
        report_mode="single_model",
        model="kev-4b",
        checkpoint_id="lora/kev-4b-r16-b3",
        checkpoint_run=".scratch/lora-r16-b3",
        l2_baseline_path=l2_file,
    )

    model_entry = report["models"]["kev-4b"]
    op_pt = next(pt for pt in model_entry["abstain_curve"] if abs(pt["threshold"] - 0.80) <= 1e-9)
    assert op_pt["fn_count"] == 2
    assert op_pt["high_risk_positive_count"] == 239
    assert report["l2_baseline_fn_rate"] == 0.008368200836820083
    assert model_entry["verdict"] == "NO-GO"
    assert model_entry["verdict_reason"] == "FN_RATE_EXCEEDED"
    assert report["verdict"] == "NO-GO"
    assert report["verdict_reason"] == "FN_RATE_EXCEEDED"
    assert model_entry["verdict"] == report["verdict"] == "NO-GO"

    assert isinstance(report.get("rollback"), dict) and report["rollback"]
    assert report["rollback"]["deprecated"] is True
    assert report["rollback"]["checkpoint_id"] == "lora/kev-4b-r16-b3"
    assert "FN_RATE_EXCEEDED" in report["rollback"]["failed_gates"]

    expected_nodes = sorted(str(n["id"]) for n in registry.l1_nodes())
    assert len(expected_nodes) == 5
    assert isinstance(report.get("error_analysis"), dict) and report["error_analysis"]
    assert sorted(report["error_analysis"]["per_node"].keys()) == expected_nodes

    raw_json = json.dumps(report, ensure_ascii=False)
    roundtripped = json.loads(raw_json)
    errs = _VERIFY_MOD.verify_report_dict(
        roundtripped,
        expected_thresholds=registry.load_thresholds(),
        expected_golden_count=497,
        expected_l1_nodes=expected_nodes,
        raw_text=raw_json,
        l2_baseline_path=l2_file,
    )
    assert errs == [], errs

    # Fail-loud consistency guard: if top-level verdict ever disagrees with model verdict,
    # run_offline_benchmark MUST raise RuntimeError instead of emitting a contradictory report.
    monkeypatch.setattr(
        runner_mod,
        "evaluate_overall_verdict",
        lambda *args, **kwargs: {
            "verdict": "GO",
            "reason": "ALL_GATES_PASSED",
            "reasons": [],
            "qualifying_models": ["kev-4b"],
            "per_model": {},
        },
    )
    with pytest.raises(RuntimeError, match="consistency violation"):
        run_offline_benchmark(
            repo_root=pub_repo,
            report_mode="single_model",
            model="kev-4b",
            checkpoint_id="lora/kev-4b-r16-b3",
            checkpoint_run=".scratch/lora-r16-b3",
            l2_baseline_path=l2_file,
        )


def test_m3_b4_rejects_pii_and_secrets_before_any_report_write(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    pub_repo = _setup_synthetic_bench_repo(tmp_path, monkeypatch)
    l2_file = tmp_path / "l2-baseline-benchmark.json"
    _write_valid_l2_file(
        l2_file,
        fn_count=20,
        hrp=100,
        n=220,
        golden_path=pub_repo / "data" / "golden" / "all.jsonl",
    )

    bad_email = "checkpoints/analyst" + "@example.com"
    bad_url = "https" + "://example.com/checkpoints/lora"
    bad_sec005 = "checkpoints/" + "身分" + "已核對"
    leak_url = "https" + "://leak.example.invalid/trace"

    # 1. Runner checkpoint_id validation rejects email (SEC003), URL (SEC003), and SEC005 before model startup
    kev_called = False

    def _forbidden_run_kev(*args: Any, **kwargs: Any) -> dict[str, Any]:
        nonlocal kev_called
        kev_called = True
        raise AssertionError("run_kev_model must not run on unsafe checkpoint_id")

    monkeypatch.setattr(runner_mod, "_resolve_asset_dir", lambda *args, **kwargs: tmp_path)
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
    monkeypatch.setattr(runner_mod, "run_kev_model", _forbidden_run_kev)

    for bad_ckpt in (bad_email, bad_url, bad_sec005):
        with pytest.raises(ValueError, match="secret/PII scan"):
            run_offline_benchmark(
                repo_root=pub_repo,
                report_mode="single_model",
                model="kev-4b",
                checkpoint_id=bad_ckpt,
                checkpoint_run=".scratch/lora-r16",
                l2_baseline_path=l2_file,
            )
    assert kev_called is False

    # 2. Full CLI single-model mode with checkpoints/analyst + @example.com -> non-zero, zero files written
    out_json = tmp_path / "sub1" / "lora.json"
    out_md = tmp_path / "sub1" / "lora.md"
    rb_file = tmp_path / "sub1" / "rollback.json"
    rc_real = _RUN_BENCH_MOD.main(
        [
            "--offline",
            "--single-model",
            "kev-4b",
            "--checkpoint-run",
            ".scratch/lora-r16",
            "--checkpoint-id",
            bad_email,
            "--l2-baseline",
            str(l2_file),
            "--rollback-record",
            str(rb_file),
            "--out-json",
            str(out_json),
            "--out-md",
            str(out_md),
        ]
    )
    assert rc_real != 0
    assert not out_json.exists()
    assert not out_md.exists()
    assert not rb_file.exists()

    # 3. Even if run_offline_benchmark emits a report containing the synthetic email,
    #    run_benchmark.py pre-write scan MUST reject before writing any of out_json/out_md/rollback_record
    def _leaky_report(**kwargs: Any) -> dict[str, Any]:
        return {
            "report_mode": "single_model",
            "model": "kev-4b",
            "checkpoint_id": bad_email,
            "verdict": "NO-GO",
            "verdict_reason": "ECE_EXCEEDED",
            "offline_proof": {
                "mode": "sandbox_exec_and_lsof_audit",
                "sandbox_loopback_kev": True,
                "sandbox_strict_laya": False,
                "lsof_checks_passed": 2,
                "outbound_sockets_detected": 0,
            },
            "rollback": {
                "action": "deprecate_checkpoint_and_maintain_l0_l2",
                "checkpoint_id": bad_email,
                "deprecated": True,
                "enables_l1_traffic": False,
                "review_pr_modified": False,
                "note": f"Deprecated {bad_email}.",
            },
            "models": {
                "kev-4b": {
                    "model": "kev-4b",
                    "ece_raw": 0.09,
                    "ece_calibrated": 0.07,
                    "temperature": 1.2,
                    "latency_ms": {"p50": 20.0, "p95": 40.0},
                    "peak_unified_memory_mb": 400.0,
                    "abstain_rate": 0.2,
                    "verdict": "NO-GO",
                    "verdict_reason": "ECE_EXCEEDED",
                }
            },
        }

    monkeypatch.setattr(_RUN_BENCH_MOD, "run_offline_benchmark", _leaky_report)
    monkeypatch.setattr(
        _RUN_BENCH_MOD,
        "render_markdown_report",
        lambda rep: f"# Report for {rep['checkpoint_id']}\n",
    )

    out_json2 = tmp_path / "sub2" / "lora.json"
    out_md2 = tmp_path / "sub2" / "lora.md"
    rb_file2 = tmp_path / "sub2" / "rollback.json"
    rc_prewrite = _RUN_BENCH_MOD.main(
        [
            "--offline",
            "--single-model",
            "kev-4b",
            "--checkpoint-run",
            ".scratch/lora-r16",
            "--checkpoint-id",
            bad_email,
            "--l2-baseline",
            str(l2_file),
            "--rollback-record",
            str(rb_file2),
            "--out-json",
            str(out_json2),
            "--out-md",
            str(out_md2),
        ]
    )
    captured = capsys.readouterr()
    assert rc_prewrite != 0
    assert "SEC003" in captured.err
    assert not out_json2.exists()
    assert not out_md2.exists()
    assert not rb_file2.exists()

    # 4. If ONLY Markdown contains a secret/URL finding, NONE of the three files may be written
    clean_rep = _leaky_report()
    clean_rep["checkpoint_id"] = "checkpoints/safe-lora"
    clean_rep["rollback"]["checkpoint_id"] = "checkpoints/safe-lora"
    clean_rep["rollback"]["note"] = "Deprecated checkpoints/safe-lora."
    monkeypatch.setattr(_RUN_BENCH_MOD, "run_offline_benchmark", lambda **kw: clean_rep)
    monkeypatch.setattr(
        _RUN_BENCH_MOD,
        "render_markdown_report",
        lambda rep: f"# Report {leak_url}\n",
    )

    out_json3 = tmp_path / "sub3" / "lora.json"
    out_md3 = tmp_path / "sub3" / "lora.md"
    rb_file3 = tmp_path / "sub3" / "rollback.json"
    rc_md_leak = _RUN_BENCH_MOD.main(
        [
            "--offline",
            "--single-model",
            "kev-4b",
            "--checkpoint-run",
            ".scratch/lora-r16",
            "--checkpoint-id",
            "checkpoints/safe-lora",
            "--l2-baseline",
            str(l2_file),
            "--rollback-record",
            str(rb_file3),
            "--out-json",
            str(out_json3),
            "--out-md",
            str(out_md3),
        ]
    )
    assert rc_md_leak != 0
    assert not out_json3.exists()
    assert not out_md3.exists()
    assert not rb_file3.exists()


def test_run_offline_benchmark_public_5_wf_nodes_20_samples(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Single-model runner and verifier succeed in public mode (5 WF-* nodes, n=20, no spike06)."""
    import shutil

    pub_repo = tmp_path / "pub_repo"
    (pub_repo / "config").mkdir(parents=True)
    (pub_repo / "data" / "lora").mkdir(parents=True)
    (pub_repo / "data" / "golden").mkdir(parents=True)

    all_nodes_cfg = json.loads((REPO_ROOT / "config" / "nodes.json").read_text(encoding="utf-8"))
    wf_nodes = [n for n in all_nodes_cfg["nodes"] if str(n["id"]).startswith("WF-")]
    (pub_repo / "config" / "nodes.json").write_text(
        json.dumps({"schema_version": 1, "nodes": wf_nodes}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (pub_repo / "config" / "roots.json").write_text(
        json.dumps({"workflow": "../workflow"}, indent=2),
        encoding="utf-8",
    )
    for cfg_name in ("thresholds.json", "secret_patterns.txt"):
        shutil.copy2(REPO_ROOT / "config" / cfg_name, pub_repo / "config" / cfg_name)

    wf_l1 = [n for n in wf_nodes if n.get("tier") == "L1"]
    assert len(wf_l1) == 5

    def _make_wf_samples(split: str, count: int) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for idx in range(count):
            node = wf_l1[idx % len(wf_l1)]
            nid = str(node["id"])
            prim = str(node["primitive"])
            if prim == "choice":
                crit = {"complex": "hard", "medium": "mid", "simple": "easy"}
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

    val_rows = _make_wf_samples("val", 10)
    golden_rows = _make_wf_samples("golden", 20)
    (pub_repo / "data" / "lora" / "val.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in val_rows) + "\n",
        encoding="utf-8",
    )
    (pub_repo / "data" / "golden" / "all.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in golden_rows) + "\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("KEVH_REPO_ROOT", str(pub_repo))
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", "")

    l2_file = tmp_path / "l2-pub-20.json"
    _write_valid_l2_file(
        l2_file,
        fn_count=2,
        hrp=10,
        n=20,
        l1_nodes=wf_l1,
        golden_path=pub_repo / "data" / "golden" / "all.jsonl",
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
            "server_meta": {"run": checkpoint_id or ".scratch/pub-lora", "backend": "mlx", "device": "mps"},
            "offline_proof": {
                "enforcement": "sandbox_exec_loopback_and_lsof",
                "sandbox_profile": "loopback_only",
                "sandbox_enforced": True,
                "lsof_checks_passed": 2,
                "lsof_checks": [],
                "outbound_sockets_detected": 0,
            },
            "val_records": _make_sample_records(list(samples_val), confidence=0.95, accuracy_ratio=0.95),
            "golden_records": _make_sample_records(list(samples_golden), confidence=0.95, accuracy_ratio=0.95),
            "memory": {"peak_rss_mb": 300.0},
        }

    monkeypatch.setattr(runner_mod, "_resolve_asset_dir", lambda *args, **kwargs: tmp_path)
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
    monkeypatch.setattr(runner_mod, "run_kev_model", _stub_run_kev)

    report = run_offline_benchmark(
        repo_root=pub_repo,
        report_mode="single_model",
        model="kev-4b",
        checkpoint_id="lora/pub-wf-r16",
        checkpoint_run=".scratch/pub-wf-r16",
        l2_baseline_path=l2_file,
    )
    assert report["dataset"]["golden_count"] == 20
    assert report["dataset"]["l1_node_count"] == 5
    assert report["verdict"] == "GO"
    raw_json = json.dumps(report, ensure_ascii=False)
    errs = _VERIFY_MOD.verify_report_dict(
        json.loads(raw_json),
        expected_thresholds=registry.load_thresholds(pub_repo / "config" / "thresholds.json"),
        expected_golden_count=20,
        expected_l1_nodes=[str(n["id"]) for n in wf_l1],
        raw_text=raw_json,
        l2_baseline_path=l2_file,
    )
    assert errs == [], errs


def test_run_offline_benchmark_rejects_mismatched_l2_golden_sha256_and_uses_overlay(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    import shutil

    # 1. Negative test: forged L2 input_sha256 rejected before model startup
    pub_repo = _setup_synthetic_bench_repo(tmp_path, monkeypatch)
    bad_l2 = tmp_path / "bad-sha-l2.json"
    _write_valid_l2_file(bad_l2, fn_count=20, hrp=100, n=220, input_sha256="b" * 64)

    monkeypatch.setattr(runner_mod, "_resolve_asset_dir", lambda *args, **kwargs: tmp_path)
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
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("run_kev_model must not run when L2 SHA-256 mismatches golden")
        ),
    )

    with pytest.raises(ValueError, match="SHA-256"):
        run_offline_benchmark(
            repo_root=pub_repo,
            report_mode="single_model",
            model="kev-4b",
            checkpoint_id="lora/kev-4b-r16-v1",
            checkpoint_run=".scratch/lora-r16-v1",
            l2_baseline_path=bad_l2,
        )

    # 2. Public fallback (data/public/val.jsonl + data/public/all.jsonl) and overlay resolution
    fb_repo = tmp_path / "fallback_repo"
    (fb_repo / "config").mkdir(parents=True)
    (fb_repo / "data" / "public").mkdir(parents=True)
    for cfg_name in ("nodes.json", "roots.json", "thresholds.json", "secret_patterns.txt"):
        shutil.copy2(REPO_ROOT / "config" / cfg_name, fb_repo / "config" / cfg_name)
    val_rows = _make_wf_samples("val", 10)
    golden_rows = _make_wf_samples("golden", 20)
    (fb_repo / "data" / "public" / "val.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in val_rows) + "\n",
        encoding="utf-8",
    )
    pub_golden = fb_repo / "data" / "public" / "all.jsonl"
    pub_golden.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in golden_rows) + "\n",
        encoding="utf-8",
    )
    pub_l2 = tmp_path / "pub-l2.json"
    _write_valid_l2_file(
        pub_l2,
        fn_count=2,
        hrp=10,
        n=20,
        golden_path=pub_golden,
    )
    monkeypatch.setenv("KEVH_REPO_ROOT", str(fb_repo))
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", "")
    monkeypatch.setattr(
        runner_mod,
        "run_kev_model",
        lambda model_size, sv, sg, **kw: {
            "model": f"kev-{model_size}",
            "backend": "kev-mlx-http",
            "isolation_mode": "one_question_per_request",
            "server_meta": {"run": ".scratch/pub-lora", "backend": "mlx", "device": "mps"},
            "offline_proof": {
                "enforcement": "sandbox_exec_loopback_and_lsof",
                "sandbox_profile": "loopback_only",
                "sandbox_enforced": True,
                "lsof_checks_passed": 2,
                "lsof_checks": [],
                "outbound_sockets_detected": 0,
            },
            "val_records": _make_sample_records(list(sv), confidence=0.95, accuracy_ratio=0.95),
            "golden_records": _make_sample_records(list(sg), confidence=0.95, accuracy_ratio=0.95),
            "memory": {"peak_rss_mb": 300.0},
        },
    )
    fb_report = run_offline_benchmark(
        repo_root=fb_repo,
        report_mode="single_model",
        model="kev-4b",
        checkpoint_id="lora/pub-fallback-v1",
        checkpoint_run=".scratch/pub-lora",
        l2_baseline_path=pub_l2,
    )
    assert fb_report["dataset"]["val_count"] == 10
    assert fb_report["dataset"]["golden_count"] == 20
    assert fb_report["l2_baseline_source"]["input_sha256"] == hashlib.sha256(pub_golden.read_bytes()).hexdigest()
