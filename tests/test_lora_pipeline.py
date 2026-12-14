"""BDD/TDD tests for the M4 LoRA data adapter, leakage checks, training config, and calibration."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import pickle
import shutil
import struct
import subprocess
import sys
import time
from types import SimpleNamespace
from typing import Any
import zipfile

import pytest

from kevh import secrets as kevh_secrets
from kevh.bench.runner import audit_loopback_only
from kevh.lora.adapter import (
    LeakageError,
    LoraAdapterError,
    assert_not_golden_path,
    assert_scratch_output_path,
    check_four_layer_leakage,
    convert_jsonl_for_kev,
    convert_sample_for_kev,
    load_jsonl,
    verify_split_isolation,
)
from kevh.lora.calibration import (
    calibrate_checkpoint_val_only,
    calibrate_val_predictions,
    select_best_checkpoint,
    select_best_checkpoint_early_stopping,
)
from kevh.lora.config import (
    CheckpointArtifactError,
    ContextDropError,
    LoraTrainConfig,
    PINNED_BASE_MODEL,
    PINNED_BASE_REVISION,
    PINNED_INIT_FROM,
    PINNED_LORA_RANK,
    ThresholdViolation,
    assert_no_dropped_samples,
    build_kev_train_command,
    build_offline_env,
    check_zero_drops_preflight,
    verify_checkpoint_artifacts,
    verify_thresholds_unchanged,
)
from kevh.lora.pipeline import (
    OfflineAuditError,
    STRICT_DENY_NETWORK_PROFILE,
    _scan_all_checkpoint_artifacts,
    default_subprocess_trainer,
    default_val_evaluator,
    run_epoch_training_and_calibration,
    to_safe_relative_path,
)
from kevh.lora.train_wrapper import (
    install_vendor_serialization_guards,
    sanitize_init_source_metadata,
    sanitize_training_config_payload,
    wrap_kev_train_command,
)
from kevh.redline import RedlineViolation


_PUBLIC_DATA_ARGS = (
    "--train-data",
    "data/public/train.jsonl",
    "--val-data",
    "data/public/val.jsonl",
    "--golden-data",
    "data/public/all.jsonl",
)


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load_cli_module(repo_root: Path):
    spec = importlib.util.spec_from_file_location("run_lora_train", repo_root / "scripts" / "run_lora_train.py")
    assert spec is not None and spec.loader is not None
    cli_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli_mod)
    return cli_mod


def _write_fake_checkpoint_artifacts(
    epoch_dir: Path,
    *,
    omit: str | None = None,
    empty_file: str | None = None,
) -> None:
    epoch_dir.mkdir(parents=True, exist_ok=True)
    artifacts: dict[str, str] = {
        "adapter_config.json": json.dumps({"r": 16, "lora_alpha": 16}),
        "adapter_model.safetensors": "fake-safetensors-weights",
        "head.pt": "fake-pointer-head-pt",
        "training_metrics.json": json.dumps(
            {"truncated_records": 0, "rejected_records": 0, "records_seen": 265}
        ),
    }
    for name, content in artifacts.items():
        if name == omit:
            continue
        target = epoch_dir / name
        target.write_text("" if name == empty_file else content, encoding="utf-8")


def _make_sample(
    *,
    sample_id: str = "WF-01-train-901",
    node_id: str = "WF-01",
    primitive: str = "choice",
    label: Any = "complex",
    criteria: Any = None,
    split: str = "train",
    status: str = "draft",
    source_sha256: str = "a" * 64,
    scenario_group_id: str = "WF-01:grp:000000000001",
    decision_core: str = "Unique workflow scenario text alpha.",
    state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if criteria is None:
        if primitive == "choice":
            criteria = {
                "complex": "High risk multi-file change",
                "medium": "Medium 2-4 file change",
                "simple": "Single file tweak",
            }
        elif primitive == "noul":
            criteria = {"false": "Clean boundary", "true": "Mixed boundary"}
        elif primitive == "score":
            criteria = ["0: irrelevant", "1: weak", "2: medium", "3: high"]
    return {
        "sample_id": sample_id,
        "node_id": node_id,
        "primitive": primitive,
        "split": split,
        "status": status,
        "conflict_note": "可能衝突，待核准",
        "source_ref": "@workflow/docs/sample.md",
        "source_sha256": source_sha256,
        "scenario_group_id": scenario_group_id,
        "decision_core": decision_core,
        "case_kind": "positive",
        "source_role": "direct_decision_excerpt",
        "rule_id": "TEST_RULE",
        "label": label,
        "state": state if state is not None else {"source_excerpt": decision_core},
        "questions": {
            "q": {
                "type": primitive,
                "instructions": "Evaluate the scenario.",
                "criteria": criteria,
            }
        },
    }


def _make_val_prob_records(split: str = "val", n: int = 30, *, correct_prob: float = 0.96) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    other_prob = round(1.0 - correct_prob, 6)
    for i in range(n):
        correct = (i % 10) < 7
        label = "true" if i % 2 == 0 else "false"
        if correct:
            pred = label
            probs = {"true": correct_prob, "false": other_prob} if label == "true" else {"true": other_prob, "false": correct_prob}
        else:
            pred = "false" if label == "true" else "true"
            probs = {"true": correct_prob, "false": other_prob} if pred == "true" else {"true": other_prob, "false": correct_prob}
        records.append(
            {
                "sample_id": f"CAL-{split}-{i:03d}",
                "node_id": "WF-03",
                "primitive": "noul",
                "split": split,
                "label": label,
                "pred_label": pred,
                "correct": correct,
                "probabilities": probs,
                "answer_confidence": max(probs.values()),
            }
        )
    return records


def _build_val_preds_from_sources(
    val_sources: list[dict[str, Any]],
    *,
    accuracy_mod: int = 10,
    correct_cutoff: int = 7,
    high_conf: float = 0.96,
) -> list[dict[str, Any]]:
    """Build realistic val prediction records matching data/lora/val.jsonl labels for all primitives."""
    preds: list[dict[str, Any]] = []
    for idx, src in enumerate(val_sources):
        q = src["questions"]["q"]
        qtype = src["primitive"]
        label = str(src["label"])
        if qtype == "choice":
            keys = list(q["criteria"].keys())
        elif qtype == "noul":
            keys = ["false", "true"]
        elif qtype == "score":
            keys = [str(i) for i in range(len(q["criteria"]))]
        else:
            raise AssertionError(f"Unexpected primitive {qtype}")

        is_correct = (idx % accuracy_mod) < correct_cutoff
        chosen = label if is_correct else next(k for k in keys if k != label)
        rem = round((1.0 - high_conf) / max(len(keys) - 1, 1), 6)
        probs = {k: (high_conf if k == chosen else rem) for k in keys}
        rec: dict[str, Any] = {
            "sample_id": src["sample_id"],
            "node_id": src["node_id"],
            "primitive": qtype,
            "split": src["split"],
            "label": label,
            "pred_label": chosen,
            "correct": chosen == label,
            "probabilities": probs,
            "answer_confidence": max(probs.values()),
            "raw_answer_confidence": max(probs.values()),
        }
        if qtype == "score":
            rec["score"] = round(sum(int(k) * v for k, v in probs.items()), 6)
        elif qtype == "noul":
            rec["noul"] = round(float(probs["true"]), 6)
        preds.append(rec)
    return preds


def test_adapter_converts_all_primitives_and_preserves_original_files(
    repo_root: Path, tmp_path: Path
) -> None:
    choice_out = convert_sample_for_kev(_make_sample(primitive="choice", label="complex"), expected_split="train")
    assert set(choice_out.keys()) == {"state", "questions"}
    assert choice_out["questions"]["q"]["label"] == "complex"
    assert isinstance(choice_out["questions"]["q"]["label"], str)

    noul_true = convert_sample_for_kev(_make_sample(primitive="noul", label="true"), expected_split="train")
    assert noul_true["questions"]["q"]["label"] is True
    noul_false = convert_sample_for_kev(_make_sample(primitive="noul", label="false"), expected_split="train")
    assert noul_false["questions"]["q"]["label"] is False

    score_out = convert_sample_for_kev(_make_sample(primitive="score", label="2"), expected_split="train")
    assert score_out["questions"]["q"]["label"] == 2
    assert type(score_out["questions"]["q"]["label"]) is int

    train_src = repo_root / "data" / "public" / "train.jsonl"
    val_src = repo_root / "data" / "public" / "val.jsonl"
    train_sha_before = _sha256_file(train_src)
    val_sha_before = _sha256_file(val_src)

    scratch_root = tmp_path / ".scratch"
    train_dest = scratch_root / "lora" / "train_kev.jsonl"
    val_dest = scratch_root / "lora" / "val_kev.jsonl"
    train_summary = convert_jsonl_for_kev(
        train_src, train_dest, expected_split="train", allowed_scratch_root=scratch_root
    )
    val_summary = convert_jsonl_for_kev(
        val_src, val_dest, expected_split="val", allowed_scratch_root=scratch_root
    )

    assert train_summary["count"] == 120
    assert val_summary["count"] == 60
    assert _sha256_file(train_src) == train_sha_before
    assert _sha256_file(val_src) == val_sha_before

    converted_train = load_jsonl(train_dest)
    assert len(converted_train) == 120
    for rec in converted_train:
        assert set(rec.keys()) == {"state", "questions"}
        q = rec["questions"]["q"]
        assert "label" in q
        if q["type"] == "choice":
            assert isinstance(q["label"], str)
            assert q["label"] in q["criteria"]
        elif q["type"] == "noul":
            assert isinstance(q["label"], bool)
        elif q["type"] == "score":
            assert type(q["label"]) is int
            assert 0 <= q["label"] < len(q["criteria"])


def test_adapter_rejects_redlines_draft_violation_finding_c_and_bad_types(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scratch_root = tmp_path / ".scratch"
    with pytest.raises(RedlineViolation):
        convert_sample_for_kev(_make_sample(node_id="WF-09"))
    with pytest.raises(RedlineViolation):
        convert_sample_for_kev(_make_sample(node_id="WF-02"))
    with pytest.raises(RedlineViolation):
        convert_sample_for_kev(_make_sample(node_id="AH-10"))
    with pytest.raises(RedlineViolation):
        convert_sample_for_kev(_make_sample(node_id="L0-01"))

    with pytest.raises(LoraAdapterError, match="draft"):
        convert_sample_for_kev(_make_sample(status="approved"))

    priv_dir = tmp_path / "priv_finding_c"
    (priv_dir / "config").mkdir(parents=True)
    (priv_dir / "config" / "nodes.local.json").write_text(
        json.dumps({"nodes": [{"id": "AH-06", "tier": "L1", "primitive": "choice", "threshold": 0.8}]}),
        encoding="utf-8",
    )
    with monkeypatch.context() as mp:
        mp.setenv("KEV_HARNESS_PRIVATE_DIR", str(priv_dir))
        with pytest.raises(LoraAdapterError, match="Finding C"):
            convert_sample_for_kev(
                _make_sample(
                    node_id="AH-06",
                    primitive="choice",
                    label="C",
                    criteria={"A": "defect", "B": "ux", "C": "forbidden"},
                )
            )

    with pytest.raises(LoraAdapterError):
        convert_sample_for_kev(_make_sample(primitive="noul", label="yes"))

    with pytest.raises(LoraAdapterError):
        convert_sample_for_kev(_make_sample(primitive="score", label="4"))

    with pytest.raises(LoraAdapterError):
        convert_sample_for_kev(_make_sample(primitive="score", label=True))

    with pytest.raises(LoraAdapterError):
        convert_sample_for_kev(_make_sample(primitive="choice", label="unknown_option"))

    with pytest.raises(LeakageError):
        convert_sample_for_kev(_make_sample(split="golden"), expected_split="train")

    with pytest.raises(LeakageError):
        assert_not_golden_path(Path("data/golden/all.jsonl"))

    with pytest.raises(LeakageError):
        convert_jsonl_for_kev(
            Path("data/golden/all.jsonl"),
            scratch_root / "out.jsonl",
            expected_split="train",
            allowed_scratch_root=scratch_root,
        )


def test_adapter_and_cli_enforce_scratch_boundary_and_protect_sources(
    repo_root: Path, tmp_path: Path
) -> None:
    train_src = repo_root / "data" / "public" / "train.jsonl"
    val_src = repo_root / "data" / "public" / "val.jsonl"
    golden_src = repo_root / "data" / "public" / "all.jsonl"

    train_sha_before = _sha256_file(train_src)
    val_sha_before = _sha256_file(val_src)
    golden_sha_before = _sha256_file(golden_src)

    # Attempting to overwrite data/public/train.jsonl or data/public/val.jsonl or data/public/all.jsonl fails with ValueError
    with pytest.raises(ValueError):
        convert_jsonl_for_kev(train_src, train_src, expected_split="train")
    with pytest.raises(ValueError):
        convert_jsonl_for_kev(val_src, val_src, expected_split="val")
    with pytest.raises(ValueError):
        convert_jsonl_for_kev(train_src, repo_root / "data" / "public" / "new_file.jsonl", expected_split="train")
    with pytest.raises(ValueError):
        convert_jsonl_for_kev(train_src, golden_src, expected_split="train")

    # Attempting to write outside .scratch/ (without allowed_scratch_root override or outside allowed_scratch_root) fails
    with pytest.raises(ValueError):
        convert_jsonl_for_kev(train_src, tmp_path / "outside.jsonl", expected_split="train")

    scratch_root = tmp_path / ".scratch"
    with pytest.raises(ValueError):
        convert_jsonl_for_kev(
            train_src,
            tmp_path / "outside.jsonl",
            expected_split="train",
            allowed_scratch_root=scratch_root,
        )
    with pytest.raises(ValueError):
        assert_scratch_output_path(scratch_root, allowed_scratch_root=scratch_root)

    # CLI also rejects data/ and non-.scratch/ --work-dir / --out-dir
    cli_mod = _load_cli_module(repo_root)
    rc_data = cli_mod.main(
        ["--dry-run", *_PUBLIC_DATA_ARGS, "--work-dir", "data/public", "--out-dir", ".scratch/lora/ckpt"]
    )
    assert rc_data != 0
    rc_outside = cli_mod.main(
        [
            "--dry-run",
            *_PUBLIC_DATA_ARGS,
            "--work-dir",
            str(tmp_path / "outside_work"),
            "--out-dir",
            str(scratch_root / "ckpt"),
        ],
        allowed_scratch_root=scratch_root,
    )
    assert rc_outside != 0
    rc_outside_out = cli_mod.main(
        [
            "--dry-run",
            *_PUBLIC_DATA_ARGS,
            "--work-dir",
            str(scratch_root / "work"),
            "--out-dir",
            str(tmp_path / "outside_ckpt"),
        ],
        allowed_scratch_root=scratch_root,
    )
    assert rc_outside_out != 0

    # Original source files are completely untouched
    assert _sha256_file(train_src) == train_sha_before
    assert _sha256_file(val_src) == val_sha_before
    assert _sha256_file(golden_src) == golden_sha_before


def test_four_layer_leakage_passes_real_splits_and_rejects_overlap(repo_root: Path) -> None:
    report = verify_split_isolation(
        repo_root / "data" / "public" / "train.jsonl",
        repo_root / "data" / "public" / "val.jsonl",
        repo_root / "data" / "public" / "all.jsonl",
    )
    assert report["ok"] is True
    assert report["source_sha256"]["global_overlap_count"] == 0
    assert report["scenario_group_id"]["global_overlap_count"] == 0
    assert report["near_duplicate"]["near_duplicate_count"] == 0
    assert report["decision_core"]["near_duplicate_count"] == 0

    train_rec = _make_sample(
        sample_id="WF-01-train-1",
        split="train",
        source_sha256="1" * 64,
        scenario_group_id="WF-01:grp:111111111111",
        decision_core="Distinct train decision core one.",
    )
    val_rec_hash_leak = _make_sample(
        sample_id="WF-01-val-1",
        split="val",
        source_sha256="1" * 64,
        scenario_group_id="WF-01:grp:222222222222",
        decision_core="Distinct val decision core two.",
    )
    golden_rec = _make_sample(
        sample_id="WF-01-golden-1",
        split="golden",
        source_sha256="3" * 64,
        scenario_group_id="WF-01:grp:333333333333",
        decision_core="Distinct golden decision core three.",
    )
    leak_hash = check_four_layer_leakage([train_rec], [val_rec_hash_leak], [golden_rec])
    assert leak_hash["ok"] is False
    assert leak_hash["source_sha256"]["global_overlap_count"] == 1

    golden_group_leak = copy.deepcopy(golden_rec)
    golden_group_leak["scenario_group_id"] = "WF-01:grp:111111111111"
    val_clean = _make_sample(
        sample_id="WF-01-val-2",
        split="val",
        source_sha256="2" * 64,
        scenario_group_id="WF-01:grp:222222222222",
        decision_core="Distinct val decision core two.",
    )
    leak_group = check_four_layer_leakage([train_rec], [val_clean], [golden_group_leak])
    assert leak_group["ok"] is False
    assert leak_group["scenario_group_id"]["global_overlap_count"] == 1


def test_training_config_command_flags_offline_env_and_bf16_guard(tmp_path: Path) -> None:
    cfg = LoraTrainConfig(
        data_path=tmp_path / "train_kev.jsonl",
        out_dir=tmp_path / "ckpt",
        device="mps",
    )
    cmd = build_kev_train_command(cfg, python_executable="python")
    joined = " ".join(cmd)

    assert f"--init_from {PINNED_INIT_FROM}" in joined
    assert f"--base {PINNED_BASE_MODEL}" in joined
    assert f"--base_revision {PINNED_BASE_REVISION}" in joined
    assert f"--lora {PINNED_LORA_RANK}" in joined
    assert "--dtype fp32" in joined
    assert "--weights_dtype fp32" in joined
    assert "--max_state 8192" in joined

    warm_cfg = LoraTrainConfig(
        data_path=tmp_path / "train_kev.jsonl",
        out_dir=tmp_path / "ckpt_ep2",
        device="mps",
        warm_start_checkpoint=tmp_path / "ckpt_ep1",
    )
    warm_cmd = build_kev_train_command(warm_cfg, python_executable="python")
    assert f"--init_from {tmp_path / 'ckpt_ep1'}" in " ".join(warm_cmd)

    for bad_device in ("mps", "cpu", "auto"):
        bad_cfg = LoraTrainConfig(
            data_path=tmp_path / "train_kev.jsonl",
            out_dir=tmp_path / "ckpt",
            device=bad_device,
            dtype="bf16",
        )
        with pytest.raises(ValueError, match="bf16"):
            build_kev_train_command(bad_cfg)

        bad_w_cfg = LoraTrainConfig(
            data_path=tmp_path / "train_kev.jsonl",
            out_dir=tmp_path / "ckpt",
            device=bad_device,
            weights_dtype="bf16",
        )
        with pytest.raises(ValueError, match="bf16"):
            build_kev_train_command(bad_w_cfg)

    golden_cfg = LoraTrainConfig(
        data_path=Path("data/golden/all.jsonl"),
        out_dir=tmp_path / "ckpt",
    )
    with pytest.raises(LeakageError):
        build_kev_train_command(golden_cfg)

    env = build_offline_env({"HF_HUB_OFFLINE": "0", "TRANSFORMERS_OFFLINE": "0"})
    assert env["HF_HUB_OFFLINE"] == "1"
    assert env["TRANSFORMERS_OFFLINE"] == "1"


def test_zero_drops_preflight_and_log_assertions(repo_root: Path, tmp_path: Path) -> None:
    scratch_root = tmp_path / ".scratch"
    train_dest = scratch_root / "train_kev.jsonl"
    convert_jsonl_for_kev(
        repo_root / "data" / "public" / "train.jsonl",
        train_dest,
        expected_split="train",
        allowed_scratch_root=scratch_root,
    )
    records = load_jsonl(train_dest)

    summary = check_zero_drops_preflight(records, max_state=8192)
    assert summary["ok"] is True
    assert summary["checked"] == 120
    assert summary["max_observed_tokens"] <= 8192
    assert summary["max_observed_row_tokens"] <= summary["max_branch"]
    assert summary["max_observed_packed_tokens"] <= summary["max_packed"]

    oversized_state = [{"state": {"source_excerpt": "x" * 9000}, "questions": {"q": {"type": "noul", "label": True}}}]
    with pytest.raises(ContextDropError):
        check_zero_drops_preflight(oversized_state, max_state=8192)

    # State fits within max_state=8192, but question branch pushes row past max_branch=8832
    oversized_branch = [
        {
            "state": {"source_excerpt": "x" * 7000},
            "questions": {"q": {"type": "noul", "instructions": "y" * 2000, "label": True}},
        }
    ]
    with pytest.raises(ContextDropError, match="row="):
        check_zero_drops_preflight(oversized_branch, max_state=8192)

    with pytest.raises(ContextDropError):
        assert_no_dropped_samples("dropped 3 of 265 records that exceed the training context")

    with pytest.raises(ContextDropError):
        assert_no_dropped_samples("dropped sample due to context")

    with pytest.raises(ContextDropError):
        assert_no_dropped_samples("", metrics={"truncated_records": 1, "rejected_records": 0})

    assert_no_dropped_samples("saved .scratch/lora/ckpt\n", metrics={"truncated_records": 0, "rejected_records": 0})


def test_thresholds_guard_rejects_relaxed_values(repo_root: Path, tmp_path: Path) -> None:
    thresholds = verify_thresholds_unchanged(repo_root / "config" / "thresholds.json")
    assert thresholds == {
        "ece_max": 0.05,
        "abstain_rate_max": 0.35,
        "abstain_threshold_range": [0.75, 0.85],
    }

    relaxed = tmp_path / "thresholds.json"
    relaxed.write_text(
        json.dumps({"ece_max": 0.08, "abstain_rate_max": 0.35, "abstain_threshold_range": [0.75, 0.85]}),
        encoding="utf-8",
    )
    with pytest.raises(ThresholdViolation):
        verify_thresholds_unchanged(relaxed)


def test_early_stopping_and_val_only_temperature_scaling_stubs() -> None:
    epoch_evals = [
        {"epoch": 1, "checkpoint": "ep-1", "split": "val", "val_nll": 0.42},
        {"epoch": 2, "checkpoint": "ep-2", "split": "val", "val_nll": 0.31},
        {"epoch": 3, "checkpoint": "ep-3", "split": "val", "val_nll": 0.33},
        {"epoch": 4, "checkpoint": "ep-4", "split": "val", "val_nll": 0.34},
        {"epoch": 5, "checkpoint": "ep-5", "split": "val", "val_nll": 0.25},
    ]
    es = select_best_checkpoint_early_stopping(epoch_evals, patience=2, min_delta=0.001)
    assert es["best_epoch"] == 2
    assert es["best_checkpoint"] == "ep-2"
    assert es["stopped_early"] is True
    assert es["stop_epoch"] == 4
    assert select_best_checkpoint(epoch_evals, patience=2, min_delta=0.001) == es

    with pytest.raises(LeakageError):
        select_best_checkpoint_early_stopping(
            [{"epoch": 1, "checkpoint": "ep-1", "split": "golden", "val_nll": 0.2}]
        )

    # Also verify val_records NLL calculation & golden rejection inside val_records
    val_good = _make_val_prob_records("val", n=10)
    val_better = [
        {**r, "probabilities": {"true": 0.85, "false": 0.15} if r["pred_label"] == "true" else {"true": 0.15, "false": 0.85}}
        for r in val_good
    ]
    es_records = select_best_checkpoint_early_stopping(
        [
            {"epoch": 1, "checkpoint": "ep-1", "split": "val", "val_records": val_good},
            {"epoch": 2, "checkpoint": "ep-2", "split": "val", "val_records": val_better},
        ],
        patience=2,
    )
    assert es_records["best_epoch"] == 2
    assert es_records["best_checkpoint"] == "ep-2"

    val_records = _make_val_prob_records("val", n=30)
    cal = calibrate_val_predictions(val_records)
    assert cal["fitted_split"] == "val"
    assert cal["temperature"] > 1.0
    assert cal["nll_after"] < cal["nll_before"]
    assert cal["sample_count"] == 30
    assert calibrate_checkpoint_val_only(val_records)["temperature"] == cal["temperature"]

    # Score vs answer_confidence separation ([C-SCORE-CONFIDENCE])
    score_val = [
        {
            "sample_id": f"SCORE-val-{i:03d}",
            "node_id": "AH-05",
            "primitive": "score",
            "split": "val",
            "label": "3",
            "pred_label": "3",
            "score": 2.91,
            "probabilities": {"0": 0.01, "1": 0.02, "2": 0.07, "3": 0.90},
            "answer_confidence": 0.90,
        }
        for i in range(12)
    ]
    score_cal = calibrate_val_predictions(score_val)
    assert score_cal["calibrated_val_records"][0]["score"] == 2.91
    assert "score_calibrated" in score_cal["calibrated_val_records"][0]
    assert score_cal["calibrated_val_records"][0]["answer_confidence"] != 2.91

    with pytest.raises(LeakageError):
        calibrate_val_predictions(_make_val_prob_records("golden", n=10))
    with pytest.raises(LeakageError):
        calibrate_val_predictions(_make_val_prob_records("train", n=10))


def test_cli_end_to_end_epoch_early_stopping_and_val_calibration_stubs(
    repo_root: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cli_mod = _load_cli_module(repo_root)
    scratch_root = tmp_path / ".scratch"
    work_dir = scratch_root / "lora"
    out_dir = scratch_root / "lora" / "checkpoints" / "kev-4b-r16"
    golden_sha_before = _sha256_file(repo_root / "data" / "public" / "all.jsonl")

    trainer_calls: list[dict[str, Any]] = []
    eval_calls: list[dict[str, Any]] = []

    def _stub_trainer(
        *,
        epoch: int,
        epoch_dir: Path,
        init_from: Any,
        train_config: LoraTrainConfig,
        cmd: list[str],
        env: dict[str, str],
        kev_dir: Any,
        **_: Any,
    ) -> dict[str, Any]:
        assert env["HF_HUB_OFFLINE"] == "1"
        assert env["TRANSFORMERS_OFFLINE"] == "1"
        assert "golden" not in str(train_config.data_path).lower()
        trainer_calls.append({"epoch": epoch, "epoch_dir": epoch_dir, "init_from": str(init_from), "cmd": cmd})
        _write_fake_checkpoint_artifacts(epoch_dir)
        return {"returncode": 0, "stdout": f"saved {epoch_dir}\n", "stderr": ""}

    # Epoch 1: moderate NLL; Epoch 2: lowest val NLL (best!); Epochs 3 & 4: worse -> patience=2 stops at epoch 4
    epoch_profiles = {
        1: {"correct_cutoff": 6, "high_conf": 0.90},
        2: {"correct_cutoff": 9, "high_conf": 0.95},
        3: {"correct_cutoff": 5, "high_conf": 0.96},
        4: {"correct_cutoff": 4, "high_conf": 0.97},
        5: {"correct_cutoff": 10, "high_conf": 0.99},
    }

    def _stub_val_evaluator(
        *,
        epoch: int,
        checkpoint_dir: Path,
        val_records: list[dict[str, Any]],
        val_kev_path: Path,
        **_: Any,
    ) -> list[dict[str, Any]]:
        assert len(val_records) == 60
        assert all(r.get("split") == "val" for r in val_records)
        assert "golden" not in str(val_kev_path).lower()
        eval_calls.append({"epoch": epoch, "checkpoint_dir": checkpoint_dir, "count": len(val_records)})
        prof = epoch_profiles[epoch]
        return _build_val_preds_from_sources(
            val_records,
            accuracy_mod=10,
            correct_cutoff=prof["correct_cutoff"],
            high_conf=prof["high_conf"],
        )

    capsys.readouterr()
    rc = cli_mod.main(
        [
            *_PUBLIC_DATA_ARGS,
            "--work-dir",
            str(work_dir),
            "--out-dir",
            str(out_dir),
            "--epochs",
            "5",
            "--patience",
            "2",
            "--json",
        ],
        trainer=_stub_trainer,
        val_evaluator=_stub_val_evaluator,
        allowed_scratch_root=scratch_root,
    )
    assert rc == 0
    captured = capsys.readouterr()
    payload = json.loads(captured.out)

    # Stopped early at epoch 4 (did NOT train epoch 5), picked epoch 2 as best
    assert len(trainer_calls) == 4
    assert len(eval_calls) == 4
    assert trainer_calls[0]["init_from"] == PINNED_INIT_FROM
    assert Path(trainer_calls[1]["init_from"]) == trainer_calls[0]["epoch_dir"]
    assert Path(trainer_calls[2]["init_from"]) == trainer_calls[1]["epoch_dir"]
    assert payload["best_epoch"] == 2
    assert Path(payload["best_checkpoint_dir"]).name == "epoch_2"
    assert payload["early_stopped"] is True
    assert payload["stop_epoch"] == 4
    assert payload["epochs_completed"] == 4
    assert payload["golden_touched"] is False

    # Val-only temperature calibration produced and written to lora_calibration.json with safe relative paths
    assert payload["temperature"] > 1.0
    assert payload["val_nll_after"] < payload["val_nll_before"]
    assert not Path(payload["best_checkpoint_dir"]).is_absolute()
    assert not Path(payload["calibration_path"]).is_absolute()
    assert not Path(payload["summary_path"]).is_absolute()
    assert payload["calibration_path"].endswith("lora_calibration.json")
    assert payload["summary_path"].endswith("lora_train_summary.json")

    cal_path = out_dir / "lora_calibration.json"
    summary_path = out_dir / "lora_train_summary.json"
    assert cal_path.is_file()
    assert summary_path.is_file()

    home_prefix = "/" + "Users/"
    patterns = kevh_secrets.load_patterns()
    for artifact_path in (cal_path, summary_path):
        raw_text = artifact_path.read_text(encoding="utf-8")
        assert home_prefix not in raw_text
        assert kevh_secrets.scan_text(raw_text, patterns=patterns, file_path=artifact_path.name) == []

    cal_disk = json.loads(cal_path.read_text(encoding="utf-8"))
    assert cal_disk["best_epoch"] == 2
    assert cal_disk["fitted_split"] == "val"
    assert cal_disk["sample_count"] == 60
    assert cal_disk["temperature"] == payload["temperature"]
    assert cal_disk["val_nll_before"] == payload["val_nll_before"]
    assert cal_disk["val_nll_after"] == payload["val_nll_after"]
    assert all(not Path(h["checkpoint"]).is_absolute() for h in cal_disk["history"])

    summary_disk = json.loads(summary_path.read_text(encoding="utf-8"))
    assert all(not Path(h["checkpoint_dir"]).is_absolute() for h in summary_disk["epoch_history"])

    # Both best_checkpoint_dir and promoted out_dir pass artifact verification
    verify_checkpoint_artifacts(out_dir / "epochs" / "epoch_2")
    verify_checkpoint_artifacts(out_dir)

    assert _sha256_file(repo_root / "data" / "public" / "all.jsonl") == golden_sha_before


def test_cli_non_dry_run_fails_when_checkpoint_artifacts_or_metrics_missing(
    repo_root: Path, tmp_path: Path
) -> None:
    cli_mod = _load_cli_module(repo_root)
    scratch_root = tmp_path / ".scratch"

    def _ok_val_eval(*, val_records: list[dict[str, Any]], **_: Any) -> list[dict[str, Any]]:
        return _build_val_preds_from_sources(val_records)

    # 1. Missing training_metrics.json must fail (exit != 0)
    def _missing_metrics_trainer(*, epoch_dir: Path, **_: Any) -> dict[str, Any]:
        _write_fake_checkpoint_artifacts(epoch_dir, omit="training_metrics.json")
        return {"returncode": 0, "stdout": "saved\n", "stderr": ""}

    rc_no_metrics = cli_mod.main(
        [
            *_PUBLIC_DATA_ARGS,
            "--work-dir",
            str(scratch_root / "work_no_metrics"),
            "--out-dir",
            str(scratch_root / "ckpt_no_metrics"),
            "--epochs",
            "1",
        ],
        trainer=_missing_metrics_trainer,
        val_evaluator=_ok_val_eval,
        allowed_scratch_root=scratch_root,
    )
    assert rc_no_metrics != 0

    # 2. Missing adapter_model.safetensors must fail (exit != 0)
    def _missing_adapter_trainer(*, epoch_dir: Path, **_: Any) -> dict[str, Any]:
        _write_fake_checkpoint_artifacts(epoch_dir, omit="adapter_model.safetensors")
        return {"returncode": 0, "stdout": "saved\n", "stderr": ""}

    rc_no_adapter = cli_mod.main(
        [
            *_PUBLIC_DATA_ARGS,
            "--work-dir",
            str(scratch_root / "work_no_adapter"),
            "--out-dir",
            str(scratch_root / "ckpt_no_adapter"),
            "--epochs",
            "1",
        ],
        trainer=_missing_adapter_trainer,
        val_evaluator=_ok_val_eval,
        allowed_scratch_root=scratch_root,
    )
    assert rc_no_adapter != 0

    # 3. Empty (0-byte) head.pt must fail (exit != 0)
    def _empty_head_trainer(*, epoch_dir: Path, **_: Any) -> dict[str, Any]:
        _write_fake_checkpoint_artifacts(epoch_dir, empty_file="head.pt")
        return {"returncode": 0, "stdout": "saved\n", "stderr": ""}

    rc_empty_head = cli_mod.main(
        [
            *_PUBLIC_DATA_ARGS,
            "--work-dir",
            str(scratch_root / "work_empty_head"),
            "--out-dir",
            str(scratch_root / "ckpt_empty_head"),
            "--epochs",
            "1",
        ],
        trainer=_empty_head_trainer,
        val_evaluator=_ok_val_eval,
        allowed_scratch_root=scratch_root,
    )
    assert rc_empty_head != 0

    with pytest.raises(CheckpointArtifactError):
        verify_checkpoint_artifacts(scratch_root / "ckpt_empty_head" / "epochs" / "epoch_1")

    # 4. val_evaluator returning golden split must fail (exit != 0)
    def _ok_trainer(*, epoch_dir: Path, **_: Any) -> dict[str, Any]:
        _write_fake_checkpoint_artifacts(epoch_dir)
        return {"returncode": 0, "stdout": "saved\n", "stderr": ""}

    def _golden_leaking_eval(*, val_records: list[dict[str, Any]], **_: Any) -> list[dict[str, Any]]:
        preds = _build_val_preds_from_sources(val_records)
        preds[0]["split"] = "golden"
        return preds

    rc_golden = cli_mod.main(
        [
            *_PUBLIC_DATA_ARGS,
            "--work-dir",
            str(scratch_root / "work_golden_leak"),
            "--out-dir",
            str(scratch_root / "ckpt_golden_leak"),
            "--epochs",
            "1",
        ],
        trainer=_ok_trainer,
        val_evaluator=_golden_leaking_eval,
        allowed_scratch_root=scratch_root,
    )
    assert rc_golden != 0


def test_cli_dry_run_and_stubbed_training_mode(
    repo_root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Real subprocess dry-run inside repo's .scratch/ (cleaned up afterwards)
    sub_tag = f"pytest_m4_{os.getpid()}"
    repo_scratch_sub = repo_root / ".scratch" / sub_tag
    work_dir = repo_scratch_sub / "work"
    out_dir = repo_scratch_sub / "ckpt"
    try:
        proc = subprocess.run(
            [
                sys.executable,
                str(repo_root / "scripts" / "run_lora_train.py"),
                "--dry-run",
                *_PUBLIC_DATA_ARGS,
                "--work-dir",
                str(work_dir),
                "--out-dir",
                str(out_dir),
                "--json",
            ],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        payload = json.loads(proc.stdout)
        assert payload["mode"] == "dry_run"
        assert payload["leakage_ok"] is True
        assert payload["zero_drops_ok"] is True
        assert payload["env"]["HF_HUB_OFFLINE"] == "1"
        assert payload["env"]["TRANSFORMERS_OFFLINE"] == "1"
        assert payload["config"]["base"] == PINNED_BASE_MODEL
        assert payload["config"]["base_revision"] == PINNED_BASE_REVISION
        assert payload["config"]["lora"] == PINNED_LORA_RANK
        assert payload["config"]["dtype"] == "fp32"
        assert payload["config"]["max_state"] == 8192
        assert (work_dir / "train_kev.jsonl").is_file()
        assert (work_dir / "val_kev.jsonl").is_file()
    finally:
        shutil.rmtree(repo_scratch_sub, ignore_errors=True)

    # Stubbed subprocess.run execution verifies offline env + zero-drop log assertion
    cli_mod = _load_cli_module(repo_root)
    scratch_root = tmp_path / ".scratch"
    stub_out = scratch_root / "ckpt_stub"
    seen_calls: list[dict[str, Any]] = []

    def _fake_run(cmd: list[str], *, env: dict[str, str], cwd: str, capture_output: bool, text: bool, check: bool):
        seen_calls.append({"cmd": cmd, "env": env, "cwd": cwd})
        out_idx = cmd.index("--out") + 1
        ep_dir = (Path(cwd) / cmd[out_idx]).resolve()
        _write_fake_checkpoint_artifacts(ep_dir)
        return subprocess.CompletedProcess(cmd, 0, stdout="saved ckpt\n", stderr="")

    def _stub_eval(*, val_records: list[dict[str, Any]], **_: Any) -> list[dict[str, Any]]:
        return _build_val_preds_from_sources(val_records)

    fake_kev_pkg = tmp_path / "fake_vendor" / "kev" / "kev"
    fake_kev_pkg.mkdir(parents=True, exist_ok=True)
    (fake_kev_pkg / "train.py").write_text("# stub\n", encoding="utf-8")

    monkeypatch.setattr(cli_mod.subprocess, "run", _fake_run)
    rc = cli_mod.main(
        [
            *_PUBLIC_DATA_ARGS,
            "--work-dir",
            str(scratch_root / "work_stub"),
            "--out-dir",
            str(stub_out),
            "--vendor-dir",
            str(tmp_path / "fake_vendor"),
            "--epochs",
            "1",
            "--json",
        ],
        val_evaluator=_stub_eval,
        allowed_scratch_root=scratch_root,
    )
    assert rc == 0
    assert len(seen_calls) == 1
    assert seen_calls[0]["env"]["HF_HUB_OFFLINE"] == "1"
    assert seen_calls[0]["env"]["TRANSFORMERS_OFFLINE"] == "1"

    def _fake_run_dropped(cmd: list[str], *, env: dict[str, str], cwd: str, capture_output: bool, text: bool, check: bool):
        out_idx = cmd.index("--out") + 1
        _write_fake_checkpoint_artifacts((Path(cwd) / cmd[out_idx]).resolve())
        return subprocess.CompletedProcess(
            cmd, 0, stdout="dropped 2 of 120 records that exceed the training context\n", stderr=""
        )

    monkeypatch.setattr(cli_mod.subprocess, "run", _fake_run_dropped)
    rc_drop = cli_mod.main(
        [
            *_PUBLIC_DATA_ARGS,
            "--work-dir",
            str(scratch_root / "work_stub_drop"),
            "--out-dir",
            str(scratch_root / "ckpt_drop"),
            "--vendor-dir",
            str(tmp_path / "fake_vendor"),
            "--epochs",
            "1",
        ],
        val_evaluator=_stub_eval,
        allowed_scratch_root=scratch_root,
    )
    assert rc_drop == 1


class _FakeValEvalProcess:
    """In-memory subprocess.Popen stand-in implementing the ready -> GO -> done -> EXIT protocol."""

    def __init__(
        self,
        cmd: list[str],
        val_sources: list[dict[str, Any]],
        *,
        pid: int = 424242,
        returncode: int = 0,
        stderr_text: str = "",
        write_preds: bool = True,
    ) -> None:
        self.cmd = list(cmd)
        self.pid = pid
        self._final_rc = returncode
        self.returncode: int | None = None
        self.terminated = False
        self._val_sources = val_sources
        self._write_preds = write_preds
        self._out_path = Path(cmd[cmd.index("--output") + 1])
        self._meta_path = Path(cmd[cmd.index("--meta-val") + 1])
        self._kev_val_path = Path(cmd[cmd.index("--kev-val") + 1])
        self._stage = 0
        self.stdin = _FakeStdin(self)
        self.stdout = _FakeStdout(self)
        self.stderr = io.StringIO(stderr_text)

    def _on_stdin_line(self, line: str) -> None:
        cmd_word = line.strip()
        if cmd_word == "GO" and self._stage == 1:
            assert "golden" not in str(self._kev_val_path).lower()
            metas = json.loads(self._meta_path.read_text(encoding="utf-8"))
            assert len(metas) == len(self._val_sources)
            assert all(m["split"] == "val" for m in metas)
            if self._write_preds:
                preds = _build_val_preds_from_sources(
                    self._val_sources,
                    accuracy_mod=10,
                    correct_cutoff=8,
                    high_conf=0.95,
                )
                self._out_path.write_text(json.dumps(preds), encoding="utf-8")
            self._stage = 2
        elif cmd_word == "EXIT":
            self._stage = 3
            self.returncode = self._final_rc

    def _next_stdout_line(self) -> str:
        if self._stage == 0:
            self._stage = 1
            return '__KEVH_VAL_EVAL__ {"event": "ready"}\n'
        if self._stage == 2:
            self._stage = 25
            return f'__KEVH_VAL_EVAL__ {{"event": "done", "count": {len(self._val_sources)}}}\n'
        return ""

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        if self.returncode is None:
            self.returncode = self._final_rc
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True
        if self.returncode is None:
            self.returncode = -15

    def kill(self) -> None:
        self.terminated = True
        if self.returncode is None:
            self.returncode = -9


class _FakeStdin:
    def __init__(self, proc: _FakeValEvalProcess) -> None:
        self._proc = proc
        self._buf = ""

    def write(self, data: str) -> int:
        self._buf += data
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            self._proc._on_stdin_line(line + "\n")
        return len(data)

    def flush(self) -> None:
        return None

    def close(self) -> None:
        return None


class _FakeStdout:
    def __init__(self, proc: _FakeValEvalProcess) -> None:
        self._proc = proc

    def readline(self) -> str:
        return self._proc._next_stdout_line()

    def close(self) -> None:
        return None


def test_cli_default_val_evaluator_wiring_with_fake_subprocess(
    repo_root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cli_mod = _load_cli_module(repo_root)
    scratch_root = tmp_path / ".scratch"
    fake_kev_pkg = tmp_path / "fake_vendor" / "kev" / "kev"
    fake_kev_pkg.mkdir(parents=True, exist_ok=True)
    (fake_kev_pkg / "train.py").write_text("# stub\n", encoding="utf-8")

    val_sources = load_jsonl(repo_root / "data" / "public" / "val.jsonl")
    train_cmds: list[list[str]] = []
    probe_cmds: list[list[str]] = []
    eval_cmds: list[list[str]] = []
    lsof_calls: list[dict[str, Any]] = []

    def _fake_subprocess_run(cmd: list[str], **kwargs: Any):
        if "-m" in cmd and "kevh.lora.train_wrapper" in cmd:
            assert kwargs["env"]["HF_HUB_OFFLINE"] == "1"
            assert kwargs["env"]["TRANSFORMERS_OFFLINE"] == "1"
            pythonpath_entries = kwargs["env"].get("PYTHONPATH", "").split(os.pathsep)
            assert str((repo_root / "src").resolve()) in pythonpath_entries
            train_cmds.append(cmd)
            ep_dir = (Path(kwargs["cwd"]) / cmd[cmd.index("--out") + 1]).resolve()
            _write_fake_checkpoint_artifacts(ep_dir)
            return subprocess.CompletedProcess(cmd, 0, stdout=f"saved {ep_dir}\n", stderr="")
        probe_cmds.append(cmd)
        assert cmd[0].endswith("sandbox-exec")
        assert cmd[1] == "-p"
        assert cmd[2] == STRICT_DENY_NETWORK_PROFILE
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    def _fake_popen(cmd: list[str], **kwargs: Any):
        assert kwargs["env"]["HF_HUB_OFFLINE"] == "1"
        assert kwargs["env"]["TRANSFORMERS_OFFLINE"] == "1"
        assert cmd[0].endswith("sandbox-exec")
        assert cmd[1] == "-p"
        assert cmd[2] == STRICT_DENY_NETWORK_PROFILE
        eval_cmds.append(cmd)
        return _FakeValEvalProcess(cmd, val_sources, pid=91001)

    def _fake_lsof_auditor(pid: int, label: str, *, strict_zero_sockets: bool = False) -> dict[str, Any]:
        lsof_calls.append({"pid": pid, "label": label, "strict_zero_sockets": strict_zero_sockets})
        return {
            "label": label,
            "passed": True,
            "ip_socket_count": 0,
            "outbound_sockets_detected": 0,
        }

    def _fake_which(name: str) -> str | None:
        if name == "sandbox-exec":
            return "/usr/bin/sandbox-exec"
        if name == "lsof":
            return "/usr/sbin/lsof"
        return shutil.which(name)

    monkeypatch.setattr(cli_mod.subprocess, "run", _fake_subprocess_run)
    capsys.readouterr()
    out_dir = scratch_root / "ckpt_real_wire"
    rc = cli_mod.main(
        [
            *_PUBLIC_DATA_ARGS,
            "--work-dir",
            str(scratch_root / "work_real_wire"),
            "--out-dir",
            str(out_dir),
            "--vendor-dir",
            str(tmp_path / "fake_vendor"),
            "--epochs",
            "1",
            "--json",
        ],
        allowed_scratch_root=scratch_root,
        popen_factory=_fake_popen,
        lsof_auditor=_fake_lsof_auditor,
        which_fn=_fake_which,
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert len(train_cmds) == 1
    assert len(probe_cmds) == 1
    assert len(eval_cmds) == 1
    assert len(lsof_calls) == 2
    assert [c["label"] for c in lsof_calls] == ["lora-val-eval-pre-infer", "lora-val-eval-post-infer"]
    assert all(c["pid"] == 91001 and c["strict_zero_sockets"] is True for c in lsof_calls)
    assert payload["best_epoch"] == 1
    assert payload["sample_count"] == 60
    assert payload["fitted_split"] == "val"
    assert (out_dir / "lora_calibration.json").is_file()
    assert (out_dir / "lora_train_summary.json").is_file()


def test_default_val_evaluator_enforces_sandbox_exec_and_lsof_fail_closed(
    repo_root: Path, tmp_path: Path
) -> None:
    scratch_root = tmp_path / ".scratch"
    ckpt_dir = scratch_root / "ckpt_eval"
    _write_fake_checkpoint_artifacts(ckpt_dir)
    val_sources = load_jsonl(repo_root / "data" / "public" / "val.jsonl")[:5]
    val_kev = scratch_root / "val_kev.jsonl"
    val_kev.write_text('{"state": {"x": 1}, "questions": {"q": {"type": "noul", "label": true}}}\n', encoding="utf-8")
    env = build_offline_env({})

    def _ok_probe(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    def _ok_which(name: str) -> str | None:
        return {"sandbox-exec": "/usr/bin/sandbox-exec", "lsof": "/usr/sbin/lsof"}.get(name)

    def _ok_popen(cmd: list[str], **_: Any) -> _FakeValEvalProcess:
        return _FakeValEvalProcess(cmd, val_sources, pid=77007)

    # 1. Missing sandbox-exec must fail closed (no downgrade)
    with pytest.raises(OfflineAuditError, match="sandbox-exec"):
        default_val_evaluator(
            checkpoint_dir=ckpt_dir,
            val_records=val_sources,
            val_kev_path=val_kev,
            kev_dir=tmp_path,
            python_executable=sys.executable,
            env=env,
            max_state=8192,
            device="cpu",
            allowed_scratch_root=scratch_root,
            subprocess_runner=_ok_probe,
            popen_factory=_ok_popen,
            which_fn=lambda name: None if name == "sandbox-exec" else "/usr/sbin/lsof",
        )

    # 2. Missing lsof must fail closed
    with pytest.raises(OfflineAuditError, match="lsof"):
        default_val_evaluator(
            checkpoint_dir=ckpt_dir,
            val_records=val_sources,
            val_kev_path=val_kev,
            kev_dir=tmp_path,
            python_executable=sys.executable,
            env=env,
            max_state=8192,
            device="cpu",
            allowed_scratch_root=scratch_root,
            subprocess_runner=_ok_probe,
            popen_factory=_ok_popen,
            which_fn=lambda name: None if name == "lsof" else "/usr/bin/sandbox-exec",
        )

    # 3. Failing sandbox-exec probe must fail closed (no downgrade)
    with pytest.raises(OfflineAuditError, match="probe failed"):
        default_val_evaluator(
            checkpoint_dir=ckpt_dir,
            val_records=val_sources,
            val_kev_path=val_kev,
            kev_dir=tmp_path,
            python_executable=sys.executable,
            env=env,
            max_state=8192,
            device="cpu",
            allowed_scratch_root=scratch_root,
            subprocess_runner=lambda cmd, **_: subprocess.CompletedProcess(
                cmd, 71, stdout="", stderr="sandbox_apply: Operation not permitted"
            ),
            popen_factory=_ok_popen,
            which_fn=_ok_which,
        )

    # 4. Pre-infer lsof detecting outbound connection (raising OfflineAuditError) must abort & terminate child
    spawned: list[_FakeValEvalProcess] = []

    def _tracking_popen(cmd: list[str], **_: Any) -> _FakeValEvalProcess:
        proc = _FakeValEvalProcess(cmd, val_sources, pid=77008)
        spawned.append(proc)
        return proc

    def _failing_pre_lsof(pid: int, label: str, *, strict_zero_sockets: bool = False) -> dict[str, Any]:
        raise OfflineAuditError(f"[{label}] Detected non-loopback network socket: 1.2.3.4:443")

    with pytest.raises(OfflineAuditError, match="1.2.3.4:443"):
        default_val_evaluator(
            checkpoint_dir=ckpt_dir,
            val_records=val_sources,
            val_kev_path=val_kev,
            kev_dir=tmp_path,
            python_executable=sys.executable,
            env=env,
            max_state=8192,
            device="cpu",
            allowed_scratch_root=scratch_root,
            subprocess_runner=_ok_probe,
            popen_factory=_tracking_popen,
            lsof_auditor=_failing_pre_lsof,
            which_fn=_ok_which,
        )
    assert len(spawned) == 1 and spawned[0].terminated is True

    # 5. Post-infer lsof reporting outbound socket > 0 must abort even if auditor did not raise
    call_idx = 0

    def _post_outbound_lsof(pid: int, label: str, *, strict_zero_sockets: bool = False) -> dict[str, Any]:
        nonlocal call_idx
        call_idx += 1
        if call_idx == 1:
            return {"label": label, "passed": True, "ip_socket_count": 0, "outbound_sockets_detected": 0}
        return {"label": label, "passed": True, "ip_socket_count": 1, "outbound_sockets_detected": 1}

    with pytest.raises(OfflineAuditError, match="outbound"):
        default_val_evaluator(
            checkpoint_dir=ckpt_dir,
            val_records=val_sources,
            val_kev_path=val_kev,
            kev_dir=tmp_path,
            python_executable=sys.executable,
            env=env,
            max_state=8192,
            device="cpu",
            allowed_scratch_root=scratch_root,
            subprocess_runner=_ok_probe,
            popen_factory=_ok_popen,
            lsof_auditor=_post_outbound_lsof,
            which_fn=_ok_which,
        )


def test_default_val_evaluator_executes_inline_script_with_real_lsof(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Execute the actual _VAL_EVAL_INLINE_SCRIPT subprocess against a stub kev package with real lsof audits."""
    priv_dir = tmp_path / "priv_score"
    (priv_dir / "config").mkdir(parents=True)
    (priv_dir / "config" / "nodes.local.json").write_text(
        json.dumps({"nodes": [{"id": "AH-05", "tier": "L1", "primitive": "score", "threshold": 0.8}]}),
        encoding="utf-8",
    )
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(priv_dir))

    scratch_root = tmp_path / ".scratch"
    ckpt_dir = scratch_root / "ckpt_inline"
    _write_fake_checkpoint_artifacts(ckpt_dir)

    # Create a minimal fake `kev` package to exercise _VAL_EVAL_INLINE_SCRIPT end-to-end
    fake_kev_root = tmp_path / "fake_kev_pkg"
    fake_kev = fake_kev_root / "kev"
    fake_kev.mkdir(parents=True, exist_ok=True)
    (fake_kev / "__init__.py").write_text("", encoding="utf-8")
    (fake_kev / "checkpoint.py").write_text(
        "class LoadOptions:\n"
        "    def __init__(self, backend='auto', temperature=1.0):\n"
        "        self.backend = backend\n"
        "        self.temperature = temperature\n",
        encoding="utf-8",
    )
    (fake_kev / "device.py").write_text("def select(dev='auto'): return dev\n", encoding="utf-8")
    (fake_kev / "model.py").write_text("def training_context(max_state): return {'max_state': max_state}\n", encoding="utf-8")
    (fake_kev / "data.py").write_text(
        "import json\n"
        "from pathlib import Path\n"
        "def load_records(path, source='val'):\n"
        "    return [json.loads(line) for line in Path(path).read_text(encoding='utf-8').splitlines() if line.strip()]\n",
        encoding="utf-8",
    )
    (fake_kev / "predictors.py").write_text(
        "class LocalPredictor:\n"
        "    def __init__(self, ckpt, dev, opts=None, context=None):\n"
        "        self.ckpt = ckpt\n"
        "    def __call__(self, req):\n"
        "        q = req['questions']['q']\n"
        "        qtype = q['type']\n"
        "        if qtype == 'choice':\n"
        "            probs = {'complex': 0.85, 'medium': 0.10, 'simple': 0.05}\n"
        "        elif qtype == 'noul':\n"
        "            probs = {'true': 0.80, 'false': 0.20}\n"
        "        else:\n"
        "            probs = {'0': 0.05, '1': 0.10, '2': 0.15, '3': 0.70}\n"
        "        return {'probabilities': {'q': probs}, 'inference_temperature': 1.0, 'latency_ms': 1.5}\n",
        encoding="utf-8",
    )

    val_samples = [
        _make_sample(sample_id="INL-val-1", node_id="WF-01", primitive="choice", label="complex", split="val"),
        _make_sample(sample_id="INL-val-2", node_id="WF-03", primitive="noul", label="true", split="val"),
        _make_sample(sample_id="INL-val-3", node_id="AH-05", primitive="score", label="3", split="val"),
    ]
    val_kev = scratch_root / "val_inline_kev.jsonl"
    val_kev.parent.mkdir(parents=True, exist_ok=True)
    with val_kev.open("w", encoding="utf-8") as fh:
        for s in val_samples:
            fh.write(json.dumps(convert_sample_for_kev(s, expected_split="val")) + "\n")

    env = build_offline_env({"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(fake_kev_root)})
    seen_sandbox_cmds: list[list[str]] = []
    real_lsof_results: list[dict[str, Any]] = []

    def _probe_ok(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        assert cmd[:3] == ["/usr/bin/sandbox-exec", "-p", STRICT_DENY_NETWORK_PROFILE]
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    def _unwrap_sandbox_popen(cmd: list[str], **kwargs: Any) -> subprocess.Popen[str]:
        seen_sandbox_cmds.append(list(cmd))
        assert cmd[:3] == ["/usr/bin/sandbox-exec", "-p", STRICT_DENY_NETWORK_PROFILE]
        # Strip sandbox-exec prefix only so nested-sandbox test runners can still execute _VAL_EVAL_INLINE_SCRIPT
        return subprocess.Popen(cmd[3:], **kwargs)

    def _recording_real_lsof(pid: int, label: str, *, strict_zero_sockets: bool = False) -> dict[str, Any]:
        res = audit_loopback_only(pid, label, strict_zero_sockets=strict_zero_sockets)
        real_lsof_results.append(res)
        return res

    preds = default_val_evaluator(
        checkpoint_dir=ckpt_dir,
        val_records=val_samples,
        val_kev_path=val_kev,
        kev_dir=fake_kev_root,
        python_executable=sys.executable,
        env=env,
        max_state=8192,
        device="cpu",
        allowed_scratch_root=scratch_root,
        subprocess_runner=_probe_ok,
        popen_factory=_unwrap_sandbox_popen,
        lsof_auditor=_recording_real_lsof,
        which_fn=lambda name: {"sandbox-exec": "/usr/bin/sandbox-exec", "lsof": shutil.which("lsof")}.get(name),
    )

    assert len(seen_sandbox_cmds) == 1
    assert len(real_lsof_results) == 2
    assert all(r["passed"] is True and r["ip_socket_count"] == 0 and r["outbound_sockets_detected"] == 0 for r in real_lsof_results)
    assert len(preds) == 3
    assert preds[0]["pred_label"] == "complex"
    assert preds[1]["noul"] == 0.8
    # Score vs answer_confidence strictly separated ([C-SCORE-CONFIDENCE])
    assert preds[2]["answer_confidence"] == 0.7
    assert preds[2]["score"] == round(0 * 0.05 + 1 * 0.10 + 2 * 0.15 + 3 * 0.70, 6)
    assert preds[2]["score"] != preds[2]["answer_confidence"]


def test_output_json_secret_scan_blocks_local_paths_and_secrets(
    repo_root: Path, tmp_path: Path
) -> None:
    scratch_root = tmp_path / ".scratch"
    work_dir = scratch_root / "work_sec"
    out_dir = scratch_root / "ckpt_sec"
    val_sources = load_jsonl(repo_root / "data" / "public" / "val.jsonl")
    train_kev = work_dir / "train_kev.jsonl"
    val_kev = work_dir / "val_kev.jsonl"
    convert_jsonl_for_kev(
        repo_root / "data" / "public" / "train.jsonl",
        train_kev,
        expected_split="train",
        allowed_scratch_root=scratch_root,
    )
    convert_jsonl_for_kev(
        repo_root / "data" / "public" / "val.jsonl",
        val_kev,
        expected_split="val",
        allowed_scratch_root=scratch_root,
    )

    # 1. Clean orchestration output must pass real secrets.scan_text() with 0 findings and no home-dir prefix
    cfg = LoraTrainConfig(data_path=train_kev, out_dir=out_dir, epochs=1)
    result = run_epoch_training_and_calibration(
        base_config=cfg,
        val_source_records=val_sources,
        val_kev_path=val_kev,
        kev_dir=tmp_path,
        python_executable=sys.executable,
        offline_env=build_offline_env({}),
        allowed_scratch_root=scratch_root,
        trainer=lambda *, epoch_dir, **_: (_write_fake_checkpoint_artifacts(epoch_dir) or {"returncode": 0}),
        val_evaluator=lambda *, val_records, **_: _build_val_preds_from_sources(val_records),
    )

    patterns = kevh_secrets.load_patterns()
    home_prefix = "/" + "Users/"
    cal_text = (out_dir / "lora_calibration.json").read_text(encoding="utf-8")
    summary_text = (out_dir / "lora_train_summary.json").read_text(encoding="utf-8")
    assert kevh_secrets.scan_text(cal_text, patterns=patterns, file_path="lora_calibration.json") == []
    assert kevh_secrets.scan_text(summary_text, patterns=patterns, file_path="lora_train_summary.json") == []
    assert home_prefix not in cal_text
    assert home_prefix not in summary_text
    assert not Path(result["best_checkpoint_dir"]).is_absolute()
    assert not Path(result["work_dir"]).is_absolute()
    assert not Path(result["train_jsonl"]).is_absolute()
    assert not Path(result["val_jsonl"]).is_absolute()
    assert not Path(result["calibration_path"]).is_absolute()
    assert not Path(result["summary_path"]).is_absolute()

    # 2. Tainted training_metrics.json containing SEC004 local path must raise ValueError and refuse to write summary
    tainted_out = scratch_root / "ckpt_sec_tainted"
    leaked_path = home_prefix + "alice/private_model"

    def _tainted_trainer(*, epoch_dir: Path, **_: Any) -> dict[str, Any]:
        _write_fake_checkpoint_artifacts(epoch_dir)
        (epoch_dir / "training_metrics.json").write_text(
            json.dumps({"truncated_records": 0, "rejected_records": 0, "debug_path": leaked_path}),
            encoding="utf-8",
        )
        return {"returncode": 0, "stdout": "saved\n", "stderr": ""}

    with pytest.raises(ValueError, match="SEC004"):
        run_epoch_training_and_calibration(
            base_config=LoraTrainConfig(data_path=train_kev, out_dir=tainted_out, epochs=1),
            val_source_records=val_sources,
            val_kev_path=val_kev,
            kev_dir=tmp_path,
            python_executable=sys.executable,
            offline_env=build_offline_env({}),
            allowed_scratch_root=scratch_root,
            trainer=_tainted_trainer,
            val_evaluator=lambda *, val_records, **_: _build_val_preds_from_sources(val_records),
        )
    assert not (tainted_out / "lora_train_summary.json").exists()

    # 3. to_safe_relative_path rejects paths outside both repo_root and allowed_scratch_root
    with pytest.raises(ValueError):
        to_safe_relative_path(tmp_path / "outside_file.json", allowed_scratch_root=scratch_root)


def test_epoch_dir_cleaned_before_training_rejects_stale_artifacts(
    repo_root: Path, tmp_path: Path
) -> None:
    scratch_root = tmp_path / ".scratch"
    work_dir = scratch_root / "work_stale"
    out_dir = scratch_root / "ckpt_stale"
    val_sources = load_jsonl(repo_root / "data" / "public" / "val.jsonl")
    train_kev = work_dir / "train_kev.jsonl"
    val_kev = work_dir / "val_kev.jsonl"
    convert_jsonl_for_kev(
        repo_root / "data" / "public" / "train.jsonl",
        train_kev,
        expected_split="train",
        allowed_scratch_root=scratch_root,
    )
    convert_jsonl_for_kev(
        repo_root / "data" / "public" / "val.jsonl",
        val_kev,
        expected_split="val",
        allowed_scratch_root=scratch_root,
    )

    # Pre-populate epochs/epoch_1 with stale artifacts from a previous run
    stale_epoch1 = out_dir / "epochs" / "epoch_1"
    _write_fake_checkpoint_artifacts(stale_epoch1)

    # A no-op trainer returning rc=0 without writing new artifacts MUST fail because epoch_1 was cleaned
    with pytest.raises(CheckpointArtifactError):
        run_epoch_training_and_calibration(
            base_config=LoraTrainConfig(data_path=train_kev, out_dir=out_dir, epochs=1),
            val_source_records=val_sources,
            val_kev_path=val_kev,
            kev_dir=tmp_path,
            python_executable=sys.executable,
            offline_env=build_offline_env({}),
            allowed_scratch_root=scratch_root,
            trainer=lambda **_: {"returncode": 0, "stdout": "", "stderr": ""},
            val_evaluator=lambda *, val_records, **_: _build_val_preds_from_sources(val_records),
        )

    # Direct freshness check rejects artifacts older than min_mtime_ns
    fresh_dir = scratch_root / "ckpt_mtime"
    _write_fake_checkpoint_artifacts(fresh_dir)
    future_ns = time.time_ns() + 60_000_000_000
    with pytest.raises(CheckpointArtifactError, match="stale"):
        verify_checkpoint_artifacts(fresh_dir, min_mtime_ns=future_ns)


def test_build_kev_train_command_relativizes_paths_with_cwd(tmp_path: Path) -> None:
    kev_cwd = tmp_path / "vendor" / "kev"
    kev_cwd.mkdir(parents=True, exist_ok=True)
    data_file = tmp_path / ".scratch" / "lora" / "train_kev.jsonl"
    out_ep1 = tmp_path / ".scratch" / "lora" / "ckpt" / "epochs" / "epoch_1"
    out_ep2 = tmp_path / ".scratch" / "lora" / "ckpt" / "epochs" / "epoch_2"
    data_file.parent.mkdir(parents=True, exist_ok=True)
    data_file.write_text("{}\n", encoding="utf-8")

    cfg_ep1 = LoraTrainConfig(data_path=data_file, out_dir=out_ep1, device="mps", epochs=1)
    cmd_ep1 = build_kev_train_command(cfg_ep1, python_executable="python", cwd=kev_cwd)
    data_arg = cmd_ep1[cmd_ep1.index("--data") + 1]
    out_arg = cmd_ep1[cmd_ep1.index("--out") + 1]
    init_arg = cmd_ep1[cmd_ep1.index("--init_from") + 1]

    home_prefix = "/" + "Users/"
    assert not Path(data_arg).is_absolute()
    assert not Path(out_arg).is_absolute()
    assert home_prefix not in data_arg
    assert home_prefix not in out_arg
    assert (kev_cwd / data_arg).resolve() == data_file.resolve()
    assert (kev_cwd / out_arg).resolve() == out_ep1.resolve()
    assert init_arg == PINNED_INIT_FROM

    cfg_ep2 = LoraTrainConfig(
        data_path=data_file,
        out_dir=out_ep2,
        device="mps",
        epochs=1,
        warm_start_checkpoint=out_ep1,
    )
    cmd_ep2 = build_kev_train_command(cfg_ep2, python_executable="python", cwd=kev_cwd)
    init_ep2_arg = cmd_ep2[cmd_ep2.index("--init_from") + 1]
    assert not Path(init_ep2_arg).is_absolute()
    assert home_prefix not in init_ep2_arg
    assert (kev_cwd / init_ep2_arg).resolve() == out_ep1.resolve()


def test_training_config_sidecar_sanitized_and_scanned_end_to_end(
    repo_root: Path, tmp_path: Path
) -> None:
    scratch_root = tmp_path / ".scratch"
    work_dir = scratch_root / "work_tcfg"
    out_dir = scratch_root / "ckpt_tcfg"
    kev_dir = tmp_path / "vendor" / "kev"
    kev_dir.mkdir(parents=True, exist_ok=True)
    val_sources = load_jsonl(repo_root / "data" / "public" / "val.jsonl")
    train_kev = work_dir / "train_kev.jsonl"
    val_kev = work_dir / "val_kev.jsonl"
    convert_jsonl_for_kev(
        repo_root / "data" / "public" / "train.jsonl",
        train_kev,
        expected_split="train",
        allowed_scratch_root=scratch_root,
    )
    convert_jsonl_for_kev(
        repo_root / "data" / "public" / "val.jsonl",
        val_kev,
        expected_split="val",
        allowed_scratch_root=scratch_root,
    )

    home_prefix = "/" + "Users/"
    fake_hf_cache_resolved = (
        home_prefix
        + "localdev/.cache/huggingface/hub/models--jaredpalmer--kev-4b/snapshots/6cfce5c2fa4b4bd6"
    )
    seen_cmds: list[list[str]] = []

    def _vendor_like_trainer(
        *,
        epoch: int,
        epoch_dir: Path,
        init_from: Any,
        train_config: LoraTrainConfig,
        cmd: list[str],
        **_: Any,
    ) -> dict[str, Any]:
        seen_cmds.append(list(cmd))
        _write_fake_checkpoint_artifacts(epoch_dir)
        # Simulate vendor/kev/kev/train.py:578-579 writing vars(a) + init_source into training_config.json,
        # including raw absolute paths for data/out/init_from (worst-case even if absolute paths were passed)
        # and an HF cache absolute path in init_source.resolved.
        raw_init_arg = str(train_config.warm_start_checkpoint) if train_config.warm_start_checkpoint else train_config.init_from
        training_config_payload = {
            "args": {
                "data": str(train_config.data_path.resolve()) if epoch == 1 else cmd[cmd.index("--data") + 1],
                "out": str(epoch_dir.resolve()) if epoch == 1 else cmd[cmd.index("--out") + 1],
                "init_from": raw_init_arg if epoch == 1 else str(epoch_dir.parent / "epoch_1"),
                "base": train_config.base,
                "base_revision": train_config.base_revision,
                "lora": train_config.lora,
                "dtype": train_config.dtype,
                "weights_dtype": train_config.weights_dtype,
                "max_state": train_config.max_state,
                "epochs": train_config.epochs,
                "seed": train_config.seed,
            },
            "suite_sha256": None,
            "base_revision": train_config.base_revision,
            "init_source": {
                "init_from": raw_init_arg,
                "resolved": fake_hf_cache_resolved if epoch == 1 else str((epoch_dir.parent / "epoch_1").resolve()),
                "weights_sha256": "a" * 64,
                "head_sha256": "b" * 64,
                "tensors": 128,
            },
            "ordinal_objective": "ranked_probability_score",
            "holdout": [],
        }
        (epoch_dir / "training_config.json").write_text(
            json.dumps(training_config_payload, indent=2),
            encoding="utf-8",
        )
        return {"returncode": 0, "stdout": "saved\n", "stderr": ""}

    # Epoch 2 better than Epoch 1 so epoch_2 is promoted (tests warm-start init_from too)
    def _val_eval(*, epoch: int, val_records: list[dict[str, Any]], **_: Any) -> list[dict[str, Any]]:
        return _build_val_preds_from_sources(
            val_records,
            accuracy_mod=10,
            correct_cutoff=6 if epoch == 1 else 9,
            high_conf=0.92 if epoch == 1 else 0.95,
        )

    cfg = LoraTrainConfig(data_path=train_kev, out_dir=out_dir, epochs=2)
    result = run_epoch_training_and_calibration(
        base_config=cfg,
        val_source_records=val_sources,
        val_kev_path=val_kev,
        kev_dir=kev_dir,
        python_executable=sys.executable,
        offline_env=build_offline_env({}),
        allowed_scratch_root=scratch_root,
        trainer=_vendor_like_trainer,
        val_evaluator=_val_eval,
    )
    assert result["best_epoch"] == 2
    assert len(seen_cmds) == 2
    # Layer 2 check: commands themselves passed relative paths from kev_dir
    for c in seen_cmds:
        assert not Path(c[c.index("--data") + 1]).is_absolute()
        assert not Path(c[c.index("--out") + 1]).is_absolute()
    assert not Path(seen_cmds[1][seen_cmds[1].index("--init_from") + 1]).is_absolute()

    patterns = kevh_secrets.load_patterns()
    checked_files = [
        out_dir / "epochs" / "epoch_1" / "training_config.json",
        out_dir / "epochs" / "epoch_2" / "training_config.json",
        out_dir / "training_config.json",
        out_dir / "lora_calibration.json",
        out_dir / "lora_train_summary.json",
    ]
    for artifact in checked_files:
        assert artifact.is_file(), f"Missing expected artifact: {artifact}"
        raw_text = artifact.read_text(encoding="utf-8")
        assert home_prefix not in raw_text, f"Home path leaked in {artifact}"
        assert kevh_secrets.scan_text(raw_text, patterns=patterns, file_path=artifact.name) == []

    # Model-loading & provenance fields preserved while path fields converted to safe relative paths
    ep1_cfg = json.loads((out_dir / "epochs" / "epoch_1" / "training_config.json").read_text(encoding="utf-8"))
    assert ep1_cfg["args"]["base"] == PINNED_BASE_MODEL
    assert ep1_cfg["args"]["base_revision"] == PINNED_BASE_REVISION
    assert ep1_cfg["args"]["lora"] == PINNED_LORA_RANK
    assert ep1_cfg["args"]["init_from"] == PINNED_INIT_FROM
    assert not Path(ep1_cfg["args"]["data"]).is_absolute()
    assert not Path(ep1_cfg["args"]["out"]).is_absolute()
    assert ep1_cfg["init_source"]["resolved"] == "hf-cache:jaredpalmer/kev-4b@6cfce5c2fa4b4bd6"
    assert ep1_cfg["ordinal_objective"] == "ranked_probability_score"

    promoted_cfg = json.loads((out_dir / "training_config.json").read_text(encoding="utf-8"))
    assert promoted_cfg["args"]["base"] == PINNED_BASE_MODEL
    assert promoted_cfg["args"]["base_revision"] == PINNED_BASE_REVISION
    assert promoted_cfg["args"]["lora"] == PINNED_LORA_RANK
    assert not Path(promoted_cfg["args"]["data"]).is_absolute()
    assert not Path(promoted_cfg["args"]["out"]).is_absolute()
    assert not Path(promoted_cfg["args"]["init_from"]).is_absolute()
    assert promoted_cfg["args"]["init_from"].endswith("epochs/epoch_1")
    assert not Path(promoted_cfg["init_source"]["resolved"]).is_absolute()

    # Tainted training_config.json with secret token (SEC002) must raise ValueError and block promotion
    tainted_secret_out = scratch_root / "ckpt_tcfg_secret"
    fake_token = "ghp_" + "a" * 36

    def _secret_tcfg_trainer(*, epoch_dir: Path, **_: Any) -> dict[str, Any]:
        _write_fake_checkpoint_artifacts(epoch_dir)
        (epoch_dir / "training_config.json").write_text(
            json.dumps({"args": {"base": PINNED_BASE_MODEL, "note": fake_token}}),
            encoding="utf-8",
        )
        return {"returncode": 0, "stdout": "saved\n", "stderr": ""}

    with pytest.raises(ValueError, match="SEC002"):
        run_epoch_training_and_calibration(
            base_config=LoraTrainConfig(data_path=train_kev, out_dir=tainted_secret_out, epochs=1),
            val_source_records=val_sources,
            val_kev_path=val_kev,
            kev_dir=kev_dir,
            python_executable=sys.executable,
            offline_env=build_offline_env({}),
            allowed_scratch_root=scratch_root,
            trainer=_secret_tcfg_trainer,
            val_evaluator=lambda *, val_records, **_: _build_val_preds_from_sources(val_records),
        )
    assert not (tainted_secret_out / "training_config.json").exists()
    assert not (tainted_secret_out / "lora_train_summary.json").exists()

    # Tainted .txt sidecar in checkpoint containing SEC004 must raise ValueError and block promotion
    tainted_txt_out = scratch_root / "ckpt_txt_leak"

    def _tainted_txt_trainer(*, epoch_dir: Path, **_: Any) -> dict[str, Any]:
        _write_fake_checkpoint_artifacts(epoch_dir)
        (epoch_dir / "notes.txt").write_text(f"leaked={home_prefix}alice/secret\n", encoding="utf-8")
        return {"returncode": 0, "stdout": "saved\n", "stderr": ""}

    with pytest.raises(ValueError, match="SEC004"):
        run_epoch_training_and_calibration(
            base_config=LoraTrainConfig(data_path=train_kev, out_dir=tainted_txt_out, epochs=1),
            val_source_records=val_sources,
            val_kev_path=val_kev,
            kev_dir=kev_dir,
            python_executable=sys.executable,
            offline_env=build_offline_env({}),
            allowed_scratch_root=scratch_root,
            trainer=_tainted_txt_trainer,
            val_evaluator=lambda *, val_records, **_: _build_val_preds_from_sources(val_records),
        )
    assert not (tainted_txt_out / "notes.txt").exists()


def test_default_val_evaluator_handshake_timeout_terminates_hung_child(
    repo_root: Path, tmp_path: Path
) -> None:
    scratch_root = tmp_path / ".scratch"
    ckpt_dir = scratch_root / "ckpt_timeout"
    _write_fake_checkpoint_artifacts(ckpt_dir)
    val_sources = load_jsonl(repo_root / "data" / "public" / "val.jsonl")[:2]
    val_kev = scratch_root / "val_timeout.jsonl"
    val_kev.write_text('{"state": {"x": 1}, "questions": {"q": {"type": "noul", "label": true}}}\n', encoding="utf-8")
    env = build_offline_env({"PATH": os.environ.get("PATH", "")})
    spawned: list[subprocess.Popen[str]] = []

    def _ok_probe(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    def _hanging_popen(cmd: list[str], **kwargs: Any) -> subprocess.Popen[str]:
        proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            stdin=kwargs["stdin"],
            stdout=kwargs["stdout"],
            stderr=kwargs["stderr"],
            text=True,
            bufsize=1,
            start_new_session=True,
        )
        spawned.append(proc)
        return proc

    start = time.monotonic()
    with pytest.raises(RuntimeError, match="Timed out"):
        default_val_evaluator(
            checkpoint_dir=ckpt_dir,
            val_records=val_sources,
            val_kev_path=val_kev,
            kev_dir=tmp_path,
            python_executable=sys.executable,
            env=env,
            max_state=8192,
            device="cpu",
            allowed_scratch_root=scratch_root,
            subprocess_runner=_ok_probe,
            popen_factory=_hanging_popen,
            which_fn=lambda name: {"sandbox-exec": "/usr/bin/sandbox-exec", "lsof": "/usr/sbin/lsof"}.get(name),
            ready_timeout_seconds=0.25,
        )
    elapsed = time.monotonic() - start
    assert elapsed < 5.0
    assert len(spawned) == 1
    assert spawned[0].poll() is not None


class _FakeTensor:
    """Minimal duck-typed tensor (no torch import required) to verify head tensors survive sanitization."""

    def __init__(self, shape: tuple[int, ...], values: list[float]) -> None:
        self.shape = shape
        self.dtype = "float32"
        self._values = list(values)

    def numel(self) -> int:
        total = 1
        for dim in self.shape:
            total *= dim
        return total


def _write_zip_pickle_head_pt(path: Path, payload: dict[str, Any], *, compress: bool = False) -> None:
    """Write a torch.save-like ZIP archive containing `archive/data.pkl`."""
    compression = zipfile.ZIP_DEFLATED if compress else zipfile.ZIP_STORED
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=compression) as zf:
        zf.writestr("archive/data.pkl", pickle.dumps(payload, protocol=4))
        zf.writestr("archive/version", "3\n")


def test_install_vendor_serialization_guards_first_write_zero_findings(
    repo_root: Path, tmp_path: Path
) -> None:
    scratch_root = tmp_path / ".scratch"
    ep1_dir = scratch_root / "lora" / "ckpt" / "epochs" / "epoch_1"
    ep2_dir = scratch_root / "lora" / "ckpt" / "epochs" / "epoch_2"
    train_kev = scratch_root / "lora" / "train_kev.jsonl"
    train_kev.parent.mkdir(parents=True, exist_ok=True)
    train_kev.write_text("{}\n", encoding="utf-8")

    home_prefix = "/" + "Users/"
    hf_cache_path = (
        home_prefix
        + "alice/.cache/huggingface/hub/models--jaredpalmer--kev-4b/snapshots/"
        + "6cfce5c2fa4b4bd64026336ab649c5ca78857d52"
    )

    # Unit check on sanitize_init_source_metadata for both `ref` and `init_from` keys
    clean_ref = sanitize_init_source_metadata(
        {"ref": PINNED_INIT_FROM, "resolved": hf_cache_path},
        repo_root=repo_root,
        allowed_scratch_root=scratch_root,
    )
    assert clean_ref is not None
    assert clean_ref["resolved"] == f"hf-cache:{PINNED_INIT_FROM}"
    assert home_prefix not in json.dumps(clean_ref)

    clean_local = sanitize_init_source_metadata(
        {"init_from": str(ep1_dir), "resolved": str(ep1_dir), "tensors": 64},
        repo_root=repo_root,
        allowed_scratch_root=scratch_root,
    )
    assert clean_local is not None
    assert clean_local["init_from"] == ".scratch/lora/ckpt/epochs/epoch_1"
    assert clean_local["resolved"] == ".scratch/lora/ckpt/epochs/epoch_1"

    # Build a mock vendor/kev pair mirroring vendor/kev/kev/checkpoint.py and vendor/kev/kev/train.py
    @dataclass
    class _FakeMeta:
        base: str
        head: dict[str, Any] | None = None
        base_revision: str | None = None
        lora: int = 16
        weights: str = "lora"
        extra: dict[str, Any] = field(default_factory=dict)

        def to_dict(self) -> dict[str, Any]:
            return {
                **self.extra,
                "base": self.base,
                "head": self.head,
                "base_revision": self.base_revision,
                "lora": self.lora,
                "weights": self.weights,
            }

    first_json_writes: list[tuple[Path, str]] = []
    first_head_writes: list[tuple[Path, dict[str, Any]]] = []

    def _raw_write_json(path: Path | str, obj: Any) -> None:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        serialized = json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        first_json_writes.append((target, serialized))
        target.write_text(serialized, encoding="utf-8")

    def _raw_write_meta(run: Path | str, meta: _FakeMeta) -> None:
        head_path = Path(run) / "head.pt"
        payload = meta.to_dict()
        first_head_writes.append((head_path, payload))
        _write_zip_pickle_head_pt(head_path, payload, compress=False)

    class _FakeCheckpoint:
        def __init__(self, requested: str, resolved_path: str) -> None:
            self.requested = requested
            self.path = resolved_path

        def warm_start(self, model: Any, ours: _FakeMeta) -> dict[str, Any]:
            return {
                "init_from": self.requested,
                "resolved": self.path,
                "weights_sha256": "a" * 64,
                "head_sha256": "b" * 64,
                "tensors": 128,
            }

    fake_ckpt_mod = SimpleNamespace(Checkpoint=_FakeCheckpoint, Meta=_FakeMeta, write_meta=_raw_write_meta)
    fake_train_mod = SimpleNamespace(
        Checkpoint=_FakeCheckpoint,
        Meta=_FakeMeta,
        write_json=_raw_write_json,
        write_meta=_raw_write_meta,
    )

    restore = install_vendor_serialization_guards(
        fake_train_mod,
        fake_ckpt_mod,
        repo_root=repo_root,
        allowed_scratch_root=scratch_root,
        base_cwd=tmp_path,
    )
    try:
        # Epoch 1: HF cache warm start + raw absolute paths in vars(a)
        meta1 = _FakeMeta(
            base=PINNED_BASE_MODEL,
            head={"proj.weight": _FakeTensor((4, 4), [0.1] * 16)},
            base_revision=PINNED_BASE_REVISION,
            lora=PINNED_LORA_RANK,
        )
        init_src1 = fake_ckpt_mod.Checkpoint(PINNED_INIT_FROM, hf_cache_path).warm_start(None, meta1)
        assert init_src1["resolved"] == f"hf-cache:{PINNED_INIT_FROM}"
        assert home_prefix not in json.dumps(init_src1)

        args1 = {
            "data": str(train_kev.resolve()),
            "out": str(ep1_dir.resolve()),
            "init_from": PINNED_INIT_FROM,
            "base": PINNED_BASE_MODEL,
            "base_revision": PINNED_BASE_REVISION,
            "lora": PINNED_LORA_RANK,
        }
        fake_train_mod.write_json(
            ep1_dir / "training_config.json",
            {"args": args1, "init_source": init_src1, "base_revision": PINNED_BASE_REVISION},
        )
        meta1.extra = {"args": args1, "init_source": init_src1, "suite_sha256": None}
        fake_train_mod.write_meta(ep1_dir, meta1)

        # Epoch 2: local scratch epoch_1 warm start with raw absolute paths everywhere
        meta2 = _FakeMeta(
            base=PINNED_BASE_MODEL,
            head={"proj.weight": _FakeTensor((4, 4), [0.2] * 16)},
            base_revision=PINNED_BASE_REVISION,
            lora=PINNED_LORA_RANK,
        )
        init_src2 = fake_ckpt_mod.Checkpoint(str(ep1_dir.resolve()), str(ep1_dir.resolve())).warm_start(None, meta2)
        assert init_src2["init_from"] == ".scratch/lora/ckpt/epochs/epoch_1"
        assert init_src2["resolved"] == ".scratch/lora/ckpt/epochs/epoch_1"

        args2 = {
            "data": str(train_kev.resolve()),
            "out": str(ep2_dir.resolve()),
            "init_from": str(ep1_dir.resolve()),
            "base": PINNED_BASE_MODEL,
        }
        fake_train_mod.write_json(ep2_dir / "training_config.json", args2)
        meta2.extra = {"args": args2, "init_source": init_src2}
        fake_ckpt_mod.write_meta(ep2_dir, meta2)

        # Verify FIRST-WRITE payloads & on-disk files have 0 findings under real secrets.scan_text()
        patterns = kevh_secrets.load_patterns()
        assert len(first_json_writes) == 2
        for path, raw_text in first_json_writes:
            assert home_prefix not in raw_text, f"First-write JSON leaked home path in {path}"
            assert kevh_secrets.scan_text(raw_text, patterns=patterns, file_path=path.name) == []

        assert len(first_head_writes) == 2
        for head_path, payload in first_head_writes:
            assert isinstance(payload["head"]["proj.weight"], _FakeTensor)
            assert payload["head"]["proj.weight"].shape == (4, 4)
            raw_bytes = head_path.read_bytes()
            assert home_prefix.encode("ascii") not in raw_bytes
            assert _scan_all_checkpoint_artifacts(
                head_path.parent,
                allowed_scratch_root=scratch_root,
                repo_root=repo_root,
            )

        # Guard must refuse writing a secret token BEFORE touching disk
        blocked_json = ep2_dir / "blocked_secret.json"
        with pytest.raises(ValueError, match="SEC002"):
            fake_train_mod.write_json(blocked_json, {"token": "ghp_" + "b" * 36})
        assert not blocked_json.exists()

        blocked_head_dir = scratch_root / "lora" / "ckpt" / "epochs" / "blocked_head"
        bad_meta = _FakeMeta(
            base=PINNED_BASE_MODEL,
            extra={"note": f"leaked={home_prefix}alice/private"},
        )
        with pytest.raises(ValueError, match="SEC004"):
            fake_ckpt_mod.write_meta(blocked_head_dir, bad_meta)
        assert not (blocked_head_dir / "head.pt").exists()
    finally:
        restore()

    assert fake_train_mod.write_json is _raw_write_json
    assert fake_ckpt_mod.write_meta is _raw_write_meta


def test_train_wrapper_real_subprocess_executes_guarded_vendor_kev(
    repo_root: Path, tmp_path: Path
) -> None:
    scratch_root = tmp_path / ".scratch"
    train_kev = scratch_root / "lora" / "train_kev.jsonl"
    ep1_dir = scratch_root / "lora" / "ckpt" / "epochs" / "epoch_1"
    train_kev.parent.mkdir(parents=True, exist_ok=True)
    train_kev.write_text('{"state": {"x": 1}, "questions": {"q": {"type": "noul", "label": true}}}\n', encoding="utf-8")

    home_prefix = "/" + "Users/"
    fake_hf_cache = (
        home_prefix
        + "localdev/.cache/huggingface/hub/models--jaredpalmer--kev-4b/snapshots/"
        + "6cfce5c2fa4b4bd64026336ab649c5ca78857d52"
    )

    # Minimal fake vendor/kev package mirroring vendor/kev's real write_json + warm_start + write_meta
    fake_kev_dir = tmp_path / "fake_vendor_kev"
    fake_kev_pkg = fake_kev_dir / "kev"
    fake_kev_pkg.mkdir(parents=True, exist_ok=True)
    (fake_kev_pkg / "__init__.py").write_text("", encoding="utf-8")
    (fake_kev_pkg / "suite.py").write_text(
        "import json\n"
        "from pathlib import Path\n"
        "def write_json(path, obj):\n"
        "    p = Path(path)\n"
        "    p.parent.mkdir(parents=True, exist_ok=True)\n"
        "    p.write_text(json.dumps(obj, indent=2) + '\\n', encoding='utf-8')\n",
        encoding="utf-8",
    )
    (fake_kev_pkg / "checkpoint.py").write_text(
        "from dataclasses import dataclass, field\n"
        "from pathlib import Path\n"
        "import pickle, zipfile\n"
        f"FAKE_HF_CACHE = {fake_hf_cache!r}\n"
        "@dataclass\n"
        "class Meta:\n"
        "    base: str\n"
        "    head: dict | None = None\n"
        "    base_revision: str | None = None\n"
        "    lora: int = 16\n"
        "    extra: dict = field(default_factory=dict)\n"
        "    def to_dict(self):\n"
        "        return {**self.extra, 'base': self.base, 'head': self.head, 'base_revision': self.base_revision, 'lora': self.lora}\n"
        "def write_meta(run, meta):\n"
        "    out = Path(run) / 'head.pt'\n"
        "    out.parent.mkdir(parents=True, exist_ok=True)\n"
        "    with zipfile.ZipFile(out, 'w', compression=zipfile.ZIP_STORED) as zf:\n"
        "        zf.writestr('archive/data.pkl', pickle.dumps(meta.to_dict(), protocol=4))\n"
        "class Checkpoint:\n"
        "    def __init__(self, run):\n"
        "        self.requested = str(run)\n"
        "        self.path = FAKE_HF_CACHE\n"
        "    def warm_start(self, model, ours):\n"
        "        return {'init_from': self.requested, 'resolved': self.path, 'weights_sha256': 'a'*64, 'head_sha256': 'b'*64, 'tensors': 16}\n",
        encoding="utf-8",
    )
    (fake_kev_pkg / "train.py").write_text(
        "import argparse\n"
        "from pathlib import Path\n"
        "from .checkpoint import Checkpoint, Meta, write_meta\n"
        "from .suite import write_json\n"
        "def main():\n"
        "    ap = argparse.ArgumentParser()\n"
        "    ap.add_argument('--data', required=True)\n"
        "    ap.add_argument('--out', required=True)\n"
        "    ap.add_argument('--init_from', default='')\n"
        "    ap.add_argument('--base', default='Qwen/Qwen3.5-4B-Base')\n"
        "    ap.add_argument('--base_revision', default='')\n"
        "    ap.add_argument('--lora', type=int, default=16)\n"
        "    a, _ = ap.parse_known_args()\n"
        "    out_dir = Path(a.out)\n"
        "    out_dir.mkdir(parents=True, exist_ok=True)\n"
        "    meta = Meta(base=a.base, base_revision=a.base_revision, lora=a.lora)\n"
        "    init_source = Checkpoint(a.init_from).warm_start(None, meta)\n"
        "    write_json(out_dir / 'training_config.json', {'args': vars(a), 'init_source': init_source})\n"
        "    meta.head = {'w': [1.0, 2.0]}\n"
        "    meta.extra = {'args': vars(a), 'init_source': init_source}\n"
        "    write_meta(out_dir, meta)\n"
        "    write_json(out_dir / 'training_metrics.json', {'truncated_records': 0, 'rejected_records': 0, 'records_seen': 1})\n"
        "    (out_dir / 'adapter_config.json').write_text('{\"r\": 16}', encoding='utf-8')\n"
        "    (out_dir / 'adapter_model.safetensors').write_text('stub', encoding='utf-8')\n",
        encoding="utf-8",
    )

    # Also verify wrap_kev_train_command prevents raw `-m kev.train` bypass
    raw_bypass_cmd = [
        sys.executable,
        "-m",
        "kev.train",
        "--data",
        str(train_kev.resolve()),
        "--out",
        str(ep1_dir.resolve()),
        "--init_from",
        PINNED_INIT_FROM,
        "--base",
        PINNED_BASE_MODEL,
        "--base_revision",
        PINNED_BASE_REVISION,
        "--lora",
        str(PINNED_LORA_RANK),
    ]
    assert wrap_kev_train_command(raw_bypass_cmd)[1:4] == ["-m", "kevh.lora.train_wrapper", "--"]

    proc = default_subprocess_trainer(
        cmd=raw_bypass_cmd,
        env=build_offline_env({"PATH": os.environ.get("PATH", "")}),
        kev_dir=fake_kev_dir,
        allowed_scratch_root=scratch_root,
    )
    assert proc.returncode == 0, proc.stderr

    patterns = kevh_secrets.load_patterns()
    tcfg_raw = (ep1_dir / "training_config.json").read_text(encoding="utf-8")
    assert home_prefix not in tcfg_raw
    assert kevh_secrets.scan_text(tcfg_raw, patterns=patterns, file_path="training_config.json") == []
    tcfg = json.loads(tcfg_raw)
    assert tcfg["args"]["data"] == ".scratch/lora/train_kev.jsonl"
    assert tcfg["args"]["out"] == ".scratch/lora/ckpt/epochs/epoch_1"
    assert tcfg["init_source"]["resolved"] == f"hf-cache:{PINNED_INIT_FROM}"

    head_raw = (ep1_dir / "head.pt").read_bytes()
    assert home_prefix.encode("ascii") not in head_raw
    scanned = _scan_all_checkpoint_artifacts(ep1_dir, allowed_scratch_root=scratch_root, repo_root=repo_root)
    assert any(p.endswith("head.pt") for p in scanned)


def test_scan_all_checkpoint_artifacts_blocks_tainted_head_pt_and_promotion(
    repo_root: Path, tmp_path: Path
) -> None:
    scratch_root = tmp_path / ".scratch"
    home_prefix = "/" + "Users/"
    leaked_resolved = home_prefix + "alice/.cache/huggingface/hub/models--jaredpalmer--kev-4b/snapshots/abc123"

    # 1. Raw binary pickle head.pt containing local home path must raise ValueError (SEC004)
    raw_dir = scratch_root / "ckpt_head_raw"
    _write_fake_checkpoint_artifacts(raw_dir)
    (raw_dir / "head.pt").write_bytes(
        pickle.dumps({"base": PINNED_BASE_MODEL, "init_source": {"resolved": leaked_resolved}}, protocol=4)
    )
    with pytest.raises(ValueError, match="SEC004"):
        _scan_all_checkpoint_artifacts(raw_dir, allowed_scratch_root=scratch_root, repo_root=repo_root)

    # 2. Compressed ZIP head.pt (torch.save format with ZIP_DEFLATED) containing local home path must raise ValueError
    zip_dir = scratch_root / "ckpt_head_zip"
    _write_fake_checkpoint_artifacts(zip_dir)
    _write_zip_pickle_head_pt(
        zip_dir / "head.pt",
        {"base": PINNED_BASE_MODEL, "init_source": {"resolved": leaked_resolved}},
        compress=True,
    )
    with pytest.raises(ValueError, match="SEC004"):
        _scan_all_checkpoint_artifacts(zip_dir, allowed_scratch_root=scratch_root, repo_root=repo_root)

    # 3. End-to-end orchestration refuses to promote/copy a checkpoint with tainted head.pt
    work_dir = scratch_root / "work_head_taint"
    out_dir = scratch_root / "ckpt_head_taint"
    val_sources = load_jsonl(repo_root / "data" / "public" / "val.jsonl")
    train_kev = work_dir / "train_kev.jsonl"
    val_kev = work_dir / "val_kev.jsonl"
    convert_jsonl_for_kev(
        repo_root / "data" / "public" / "train.jsonl",
        train_kev,
        expected_split="train",
        allowed_scratch_root=scratch_root,
    )
    convert_jsonl_for_kev(
        repo_root / "data" / "public" / "val.jsonl",
        val_kev,
        expected_split="val",
        allowed_scratch_root=scratch_root,
    )

    def _tainted_head_trainer(*, epoch_dir: Path, **_: Any) -> dict[str, Any]:
        _write_fake_checkpoint_artifacts(epoch_dir)
        _write_zip_pickle_head_pt(
            epoch_dir / "head.pt",
            {"base": PINNED_BASE_MODEL, "init_source": {"resolved": leaked_resolved}},
            compress=False,
        )
        return {"returncode": 0, "stdout": "saved\n", "stderr": ""}

    with pytest.raises(ValueError, match="SEC004"):
        run_epoch_training_and_calibration(
            base_config=LoraTrainConfig(data_path=train_kev, out_dir=out_dir, epochs=1),
            val_source_records=val_sources,
            val_kev_path=val_kev,
            kev_dir=tmp_path,
            python_executable=sys.executable,
            offline_env=build_offline_env({}),
            allowed_scratch_root=scratch_root,
            trainer=_tainted_head_trainer,
            val_evaluator=lambda *, val_records, **_: _build_val_preds_from_sources(val_records),
        )
    assert not (out_dir / "head.pt").exists()
    assert not (out_dir / "lora_train_summary.json").exists()
    assert not (out_dir / "epochs" / "epoch_1").exists()


def test_trainer_nonzero_exit_cleans_epoch_dir_leaving_no_sec004_files(
    repo_root: Path, tmp_path: Path
) -> None:
    scratch_root = tmp_path / ".scratch"
    work_dir = scratch_root / "work_fail_cleanup"
    out_dir = scratch_root / "ckpt_fail_cleanup"
    val_sources = load_jsonl(repo_root / "data" / "public" / "val.jsonl")
    train_kev = work_dir / "train_kev.jsonl"
    val_kev = work_dir / "val_kev.jsonl"
    convert_jsonl_for_kev(
        repo_root / "data" / "public" / "train.jsonl",
        train_kev,
        expected_split="train",
        allowed_scratch_root=scratch_root,
    )
    convert_jsonl_for_kev(
        repo_root / "data" / "public" / "val.jsonl",
        val_kev,
        expected_split="val",
        allowed_scratch_root=scratch_root,
    )

    home_prefix = "/" + "Users/"
    leaked_path = home_prefix + "alice/private/worktree/train_kev.jsonl"

    def _failing_trainer_leaves_dirty_config(*, epoch_dir: Path, **_: Any) -> dict[str, Any]:
        epoch_dir.mkdir(parents=True, exist_ok=True)
        (epoch_dir / "training_config.json").write_text(
            json.dumps({"args": {"data": leaked_path, "out": str(epoch_dir)}}),
            encoding="utf-8",
        )
        _write_zip_pickle_head_pt(
            epoch_dir / "head.pt",
            {"init_source": {"resolved": leaked_path}},
        )
        return {"returncode": 1, "stdout": "", "stderr": "simulated OOM crash"}

    with pytest.raises(RuntimeError, match="LoRA training failed at epoch 1"):
        run_epoch_training_and_calibration(
            base_config=LoraTrainConfig(data_path=train_kev, out_dir=out_dir, epochs=1),
            val_source_records=val_sources,
            val_kev_path=val_kev,
            kev_dir=tmp_path,
            python_executable=sys.executable,
            offline_env=build_offline_env({}),
            allowed_scratch_root=scratch_root,
            trainer=_failing_trainer_leaves_dirty_config,
            val_evaluator=lambda *, val_records, **_: _build_val_preds_from_sources(val_records),
        )

    assert not (out_dir / "epochs" / "epoch_1").exists()
    assert not (out_dir / "training_config.json").exists()
    assert not (out_dir / "head.pt").exists()
    scan_report = kevh_secrets.scan_directory_report(out_dir)
    assert scan_report["ok"] is True
    assert scan_report["findings"] == []


def test_peft_model_card_guard_blocks_template_readme_while_scanner_still_rejects_sec003(
    repo_root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scratch_root = tmp_path / ".scratch"
    epoch_dir = scratch_root / "lora" / "ckpt" / "epochs" / "epoch_1"
    _write_fake_checkpoint_artifacts(epoch_dir)

    external_url = "https" + "://huggingface.co/peft-template/model-card"
    card_calls: list[Path] = []

    class _FakePeftModel:
        def create_or_update_model_card(self, output_dir: str | Path) -> None:
            target = Path(output_dir)
            card_calls.append(target)
            (target / "README.md").write_text(
                f"---\nlibrary_name: peft\n---\nSee {external_url}\n",
                encoding="utf-8",
            )

        def save_pretrained(self, save_directory: str | Path) -> None:
            out = Path(save_directory)
            out.mkdir(parents=True, exist_ok=True)
            self.create_or_update_model_card(out)

    orig_create_card = _FakePeftModel.create_or_update_model_card
    fake_peft = SimpleNamespace(
        PeftModel=_FakePeftModel,
        peft_model=SimpleNamespace(PeftModel=_FakePeftModel),
    )
    fake_train_mod = SimpleNamespace()
    fake_ckpt_mod = SimpleNamespace()

    restore = install_vendor_serialization_guards(
        fake_train_mod,
        fake_ckpt_mod,
        repo_root=repo_root,
        allowed_scratch_root=scratch_root,
        peft_mod=fake_peft,
    )
    try:
        model = _FakePeftModel()
        assert model.create_or_update_model_card(epoch_dir) is None
        model.save_pretrained(epoch_dir)
        assert card_calls == []
        assert not (epoch_dir / "README.md").exists()
        scanned = _scan_all_checkpoint_artifacts(
            epoch_dir,
            allowed_scratch_root=scratch_root,
            repo_root=repo_root,
        )
        assert scanned
    finally:
        restore()

    assert _FakePeftModel.create_or_update_model_card is orig_create_card

    # Also verify fallback import discovery when peft_mod=None and peft is importable via sys.modules
    monkeypatch.setitem(sys.modules, "peft", fake_peft)
    monkeypatch.setitem(sys.modules, "peft.peft_model", fake_peft.peft_model)
    restore_auto = install_vendor_serialization_guards(
        fake_train_mod,
        fake_ckpt_mod,
        repo_root=repo_root,
        allowed_scratch_root=scratch_root,
    )
    try:
        _FakePeftModel().save_pretrained(epoch_dir)
        assert card_calls == []
        assert not (epoch_dir / "README.md").exists()
    finally:
        restore_auto()

    # If a real README.md with an external URL is written (e.g., unguarded), scanner MUST still reject SEC003
    _FakePeftModel().save_pretrained(epoch_dir)
    assert len(card_calls) == 1
    assert (epoch_dir / "README.md").is_file()
    with pytest.raises(ValueError, match="SEC003"):
        _scan_all_checkpoint_artifacts(
            epoch_dir,
            allowed_scratch_root=scratch_root,
            repo_root=repo_root,
        )


def test_scan_pytorch_zip_head_pt_ignores_tensor_blobs_and_blocks_tainted_metadata(
    repo_root: Path, tmp_path: Path
) -> None:
    scratch_root = tmp_path / ".scratch"
    home_prefix = "/" + "Users/"
    tainted_path = home_prefix + "alice/secret"
    tainted_email = "analyst" + "@" + "example.com"
    accidental_float_email = ("fp32" + "@" + "w.bin").encode("ascii")

    # 1. Clean PyTorch ZIP with archive/data.pkl + archive/version + archive/byteorder + archive/data/0
    #    where archive/data/0 contains raw bytes that accidentally match SEC003 email format -> 0 findings.
    clean_dir = scratch_root / "ckpt_pytorch_zip_clean"
    _write_fake_checkpoint_artifacts(clean_dir)
    with zipfile.ZipFile(clean_dir / "head.pt", "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("archive/data.pkl", pickle.dumps({"base": PINNED_BASE_MODEL, "r": 16}, protocol=4))
        zf.writestr("archive/version", "3\n")
        zf.writestr("archive/byteorder", "little")
        zf.writestr("archive/constants.pkl", pickle.dumps({"ok": True}, protocol=4))
        zf.writestr("archive/data/0", b"\x00\x00\x80\x3f" + accidental_float_email + b"\x00\x00\x00\x40")
        zf.writestr("archive/data/12", b"\x01\x02\x03\x04" + accidental_float_email + b"\x05\x06\x07\x08")

    scanned = _scan_all_checkpoint_artifacts(
        clean_dir, allowed_scratch_root=scratch_root, repo_root=repo_root
    )
    assert any(p.endswith("head.pt") for p in scanned)

    # 2. Tainted archive/data.pkl (both ZIP_STORED and ZIP_DEFLATED) containing SEC004 local path or SEC003 email
    #    must always raise ValueError.
    for compress_mode, compression in (("stored", zipfile.ZIP_STORED), ("deflated", zipfile.ZIP_DEFLATED)):
        for rule_id, secret_val in (("SEC004", tainted_path), ("SEC003", tainted_email)):
            tainted_dir = scratch_root / f"ckpt_pytorch_zip_{compress_mode}_{rule_id.lower()}"
            _write_fake_checkpoint_artifacts(tainted_dir)
            with zipfile.ZipFile(tainted_dir / "head.pt", "w", compression=compression) as zf:
                zf.writestr(
                    "archive/data.pkl",
                    pickle.dumps({"base": PINNED_BASE_MODEL, "leaked": secret_val}, protocol=4),
                )
                zf.writestr("archive/version", "3\n")
                zf.writestr("archive/data/0", b"\x00\x00\x80\x3f\x00\x00\x00\x40")
            with pytest.raises(ValueError, match=rule_id):
                _scan_all_checkpoint_artifacts(
                    tainted_dir, allowed_scratch_root=scratch_root, repo_root=repo_root
                )

    # 3. Non-data/<digits> member (e.g. archive/version or archive/constants.pkl) is still scanned
    meta_dir = scratch_root / "ckpt_pytorch_zip_tainted_constants"
    _write_fake_checkpoint_artifacts(meta_dir)
    with zipfile.ZipFile(meta_dir / "head.pt", "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("archive/data.pkl", pickle.dumps({"base": PINNED_BASE_MODEL}, protocol=4))
        zf.writestr("archive/constants.pkl", pickle.dumps({"owner": tainted_email}, protocol=4))
        zf.writestr("archive/data/0", b"\x00\x00\x80\x3f")
    with pytest.raises(ValueError, match="SEC003"):
        _scan_all_checkpoint_artifacts(
            meta_dir, allowed_scratch_root=scratch_root, repo_root=repo_root
        )

    # 4. Duplicate ZIP member names (first tainted with SEC004, second clean) must not mask earlier payload
    for compress_mode, compression in (("stored", zipfile.ZIP_STORED), ("deflated", zipfile.ZIP_DEFLATED)):
        dup_dir = scratch_root / f"ckpt_pytorch_zip_dup_{compress_mode}"
        _write_fake_checkpoint_artifacts(dup_dir)
        with zipfile.ZipFile(dup_dir / "head.pt", "w", compression=compression) as zf:
            zf.writestr(
                "archive/data.pkl",
                pickle.dumps({"base": PINNED_BASE_MODEL, "leaked": tainted_path}, protocol=4),
            )
            zf.writestr(
                "archive/data.pkl",
                pickle.dumps({"base": PINNED_BASE_MODEL, "ok": True}, protocol=4),
            )
            zf.writestr("archive/data/0", b"\x00\x00\x80\x3f")
        with pytest.raises(ValueError, match="SEC004"):
            _scan_all_checkpoint_artifacts(
                dup_dir, allowed_scratch_root=scratch_root, repo_root=repo_root
            )


def test_scan_pytorch_zip_blocks_zip_container_metadata_and_allows_clean_tensors(
    repo_root: Path, tmp_path: Path
) -> None:
    scratch_root = tmp_path / ".scratch"
    home_prefix = "/" + "Users/"
    tainted_path = home_prefix + "alice/secret"
    tainted_bytes = tainted_path.encode("utf-8")
    tainted_extra = struct.pack("<HH", 0x9999, len(tainted_bytes)) + tainted_bytes
    accidental_tensor_email = ("a" + "@" + "b.cd").encode("ascii")
    clean_pkl = pickle.dumps({"base": PINNED_BASE_MODEL, "r": 16}, protocol=4)

    def _assert_valid_zip(zip_path: Path) -> None:
        with zipfile.ZipFile(zip_path, "r") as check_zf:
            assert check_zf.testzip() is None

    for compress_mode, compression in (("stored", zipfile.ZIP_STORED), ("deflated", zipfile.ZIP_DEFLATED)):
        # 1. Clean PyTorch ZIP (only archive/data/0 tensor bytes contain accidental email-shaped bytes) passes with 0 findings.
        clean_dir = scratch_root / f"ckpt_meta_clean_{compress_mode}"
        _write_fake_checkpoint_artifacts(clean_dir)
        clean_pt = clean_dir / "head.pt"
        with zipfile.ZipFile(clean_pt, "w", compression=compression) as zf:
            zf.writestr(zipfile.ZipInfo("archive/"), b"")
            zf.writestr("archive/data.pkl", clean_pkl)
            zf.writestr("archive/version", "3\n")
            zf.writestr("archive/data/0", b"\x00\x00\x80\x3f" + accidental_tensor_email + b"\x00\x00\x00\x40")
        _assert_valid_zip(clean_pt)
        scanned = _scan_all_checkpoint_artifacts(
            clean_dir, allowed_scratch_root=scratch_root, repo_root=repo_root
        )
        assert any(p.endswith("head.pt") for p in scanned)

        # 2. Archive comment (`zf.comment`) containing SEC004 is blocked.
        arch_comment_dir = scratch_root / f"ckpt_meta_arch_comment_{compress_mode}"
        _write_fake_checkpoint_artifacts(arch_comment_dir)
        arch_comment_pt = arch_comment_dir / "head.pt"
        with zipfile.ZipFile(arch_comment_pt, "w", compression=compression) as zf:
            zf.writestr("archive/data.pkl", clean_pkl)
            zf.writestr("archive/version", "3\n")
            zf.writestr("archive/data/0", b"\x00\x00\x80\x3f")
            zf.comment = tainted_bytes
        _assert_valid_zip(arch_comment_pt)
        with pytest.raises(ValueError, match="SEC004"):
            _scan_all_checkpoint_artifacts(
                arch_comment_dir, allowed_scratch_root=scratch_root, repo_root=repo_root
            )

        # 3. Entry comment (`info.comment`) on tensor member `archive/data/0` is blocked.
        tensor_comment_dir = scratch_root / f"ckpt_meta_tensor_comment_{compress_mode}"
        _write_fake_checkpoint_artifacts(tensor_comment_dir)
        tensor_comment_pt = tensor_comment_dir / "head.pt"
        with zipfile.ZipFile(tensor_comment_pt, "w", compression=compression) as zf:
            zf.writestr("archive/data.pkl", clean_pkl)
            zf.writestr("archive/version", "3\n")
            tensor_info = zipfile.ZipInfo("archive/data/0")
            tensor_info.compress_type = compression
            tensor_info.comment = tainted_bytes
            zf.writestr(tensor_info, b"\x00\x00\x80\x3f")
        _assert_valid_zip(tensor_comment_pt)
        with pytest.raises(ValueError, match="SEC004"):
            _scan_all_checkpoint_artifacts(
                tensor_comment_dir, allowed_scratch_root=scratch_root, repo_root=repo_root
            )

        # 4. Entry comment (`info.comment`) on directory entry `archive/` is blocked.
        dir_comment_dir = scratch_root / f"ckpt_meta_dir_comment_{compress_mode}"
        _write_fake_checkpoint_artifacts(dir_comment_dir)
        dir_comment_pt = dir_comment_dir / "head.pt"
        with zipfile.ZipFile(dir_comment_pt, "w", compression=compression) as zf:
            dir_info = zipfile.ZipInfo("archive/")
            dir_info.comment = tainted_bytes
            zf.writestr(dir_info, b"")
            zf.writestr("archive/data.pkl", clean_pkl)
            zf.writestr("archive/data/0", b"\x00\x00\x80\x3f")
        _assert_valid_zip(dir_comment_pt)
        with pytest.raises(ValueError, match="SEC004"):
            _scan_all_checkpoint_artifacts(
                dir_comment_dir, allowed_scratch_root=scratch_root, repo_root=repo_root
            )

        # 5. Entry extra (`info.extra`) containing SEC004 on tensor member `archive/data/0` is blocked.
        tensor_extra_dir = scratch_root / f"ckpt_meta_tensor_extra_{compress_mode}"
        _write_fake_checkpoint_artifacts(tensor_extra_dir)
        tensor_extra_pt = tensor_extra_dir / "head.pt"
        with zipfile.ZipFile(tensor_extra_pt, "w", compression=compression) as zf:
            zf.writestr("archive/data.pkl", clean_pkl)
            zf.writestr("archive/version", "3\n")
            tensor_info = zipfile.ZipInfo("archive/data/0")
            tensor_info.compress_type = compression
            tensor_info.extra = tainted_extra
            zf.writestr(tensor_info, b"\x00\x00\x80\x3f")
        _assert_valid_zip(tensor_extra_pt)
        with pytest.raises(ValueError, match="SEC004"):
            _scan_all_checkpoint_artifacts(
                tensor_extra_dir, allowed_scratch_root=scratch_root, repo_root=repo_root
            )

        # 6. Entry extra (`info.extra`) containing SEC004 on metadata member `archive/version` is blocked.
        meta_extra_dir = scratch_root / f"ckpt_meta_version_extra_{compress_mode}"
        _write_fake_checkpoint_artifacts(meta_extra_dir)
        meta_extra_pt = meta_extra_dir / "head.pt"
        with zipfile.ZipFile(meta_extra_pt, "w", compression=compression) as zf:
            zf.writestr("archive/data.pkl", clean_pkl)
            ver_info = zipfile.ZipInfo("archive/version")
            ver_info.compress_type = compression
            ver_info.extra = tainted_extra
            zf.writestr(ver_info, b"3\n")
            zf.writestr("archive/data/0", b"\x00\x00\x80\x3f")
        _assert_valid_zip(meta_extra_pt)
        with pytest.raises(ValueError, match="SEC004"):
            _scan_all_checkpoint_artifacts(
                meta_extra_dir, allowed_scratch_root=scratch_root, repo_root=repo_root
            )

        # 7. Directory entry filename (`info.filename`) containing SEC004 is blocked.
        dir_name_dir = scratch_root / f"ckpt_meta_dir_name_{compress_mode}"
        _write_fake_checkpoint_artifacts(dir_name_dir)
        dir_name_pt = dir_name_dir / "head.pt"
        with zipfile.ZipFile(dir_name_pt, "w", compression=compression) as zf:
            zf.writestr(zipfile.ZipInfo("archive" + tainted_path + "/"), b"")
            zf.writestr("archive/data.pkl", clean_pkl)
            zf.writestr("archive/data/0", b"\x00\x00\x80\x3f")
        _assert_valid_zip(dir_name_pt)
        with pytest.raises(ValueError, match="SEC004"):
            _scan_all_checkpoint_artifacts(
                dir_name_dir, allowed_scratch_root=scratch_root, repo_root=repo_root
            )

        # 8. Non-PyTorch ZIP archive/entry metadata (`zf.comment`, `info.comment`, `info.extra`) is also blocked.
        for field_name in ("archive_comment", "entry_comment", "entry_extra"):
            non_pt_dir = scratch_root / f"ckpt_non_pt_{field_name}_{compress_mode}"
            _write_fake_checkpoint_artifacts(non_pt_dir)
            non_pt_path = non_pt_dir / "head.pt"
            with zipfile.ZipFile(non_pt_path, "w", compression=compression) as zf:
                entry = zipfile.ZipInfo("payload.bin")
                entry.compress_type = compression
                if field_name == "entry_comment":
                    entry.comment = tainted_bytes
                elif field_name == "entry_extra":
                    entry.extra = tainted_extra
                zf.writestr(entry, b"clean-payload")
                if field_name == "archive_comment":
                    zf.comment = tainted_bytes
            _assert_valid_zip(non_pt_path)
            with pytest.raises(ValueError, match="SEC004"):
                _scan_all_checkpoint_artifacts(
                    non_pt_dir, allowed_scratch_root=scratch_root, repo_root=repo_root
                )


def test_scan_pytorch_zip_blocks_local_header_extra_preamble_and_trailing_bytes(
    repo_root: Path, tmp_path: Path
) -> None:
    scratch_root = tmp_path / ".scratch"
    home_prefix = "/" + "Users/"
    tainted_path = home_prefix + "alice/secret"
    tainted_bytes = tainted_path.encode("utf-8")
    tainted_extra = struct.pack("<HH", 0x9999, len(tainted_bytes)) + tainted_bytes
    clean_extra = struct.pack("<HH", 0x9999, len(tainted_bytes)) + (b"x" * len(tainted_bytes))
    accidental_tensor_email = ("a" + "@" + "b.cd").encode("ascii")
    tensor_payload = b"\x00\x00\x80\x3f" + accidental_tensor_email + b"\x00\x00\x00\x40"
    clean_pkl = pickle.dumps({"base": PINNED_BASE_MODEL, "r": 16}, protocol=4)

    def _build_pytorch_zip_bytes(
        compression: int,
        *,
        extra_member: str | None = None,
        extra_bytes: bytes = b"",
    ) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=compression) as zf:
            pkl_info = zipfile.ZipInfo("archive/data.pkl")
            pkl_info.compress_type = compression
            if extra_member == "archive/data.pkl":
                pkl_info.extra = extra_bytes
            zf.writestr(pkl_info, clean_pkl)

            ver_info = zipfile.ZipInfo("archive/version")
            ver_info.compress_type = compression
            zf.writestr(ver_info, b"3\n")

            tensor_info = zipfile.ZipInfo("archive/data/0")
            tensor_info.compress_type = compression
            if extra_member == "archive/data/0":
                tensor_info.extra = extra_bytes
            zf.writestr(tensor_info, tensor_payload)
        return buf.getvalue()

    def _patch_only_local_header_extra(
        zip_bytes: bytes,
        member_name: str,
        replacement_extra: bytes,
    ) -> bytes:
        with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
            info = zf.getinfo(member_name)
            offset = info.header_offset
        assert zip_bytes[offset : offset + 4] == b"PK\x03\x04"
        local_fname_len, local_extra_len = struct.unpack_from("<HH", zip_bytes, offset + 26)
        assert local_extra_len == len(replacement_extra)
        extra_start = offset + 30 + local_fname_len
        patched = bytearray(zip_bytes)
        patched[extra_start : extra_start + local_extra_len] = replacement_extra
        return bytes(patched)

    for compress_mode, compression in (("stored", zipfile.ZIP_STORED), ("deflated", zipfile.ZIP_DEFLATED)):
        # 1. Control: clean PyTorch ZIP with clean local extra + accidental email-shaped bytes inside tensor payload -> 0 findings.
        clean_dir = scratch_root / f"ckpt_local_hdr_clean_{compress_mode}"
        _write_fake_checkpoint_artifacts(clean_dir)
        clean_pt = clean_dir / "head.pt"
        clean_zip_bytes = _build_pytorch_zip_bytes(
            compression,
            extra_member="archive/data/0",
            extra_bytes=clean_extra,
        )
        clean_pt.write_bytes(clean_zip_bytes)
        with zipfile.ZipFile(clean_pt, "r") as check_zf:
            assert check_zf.testzip() is None
            assert check_zf.read("archive/data.pkl") == clean_pkl
        scanned = _scan_all_checkpoint_artifacts(
            clean_dir, allowed_scratch_root=scratch_root, repo_root=repo_root
        )
        assert any(p.endswith("head.pt") for p in scanned)

        # 2. Adversarial B1 cases (4 total: archive/data.pkl & archive/data/0 x STORED & DEFLATED):
        #    ONLY local header `extra` carries SEC004 while central directory `extra` stays clean.
        for member_label, member_name in (("data_pkl", "archive/data.pkl"), ("tensor_0", "archive/data/0")):
            base_bytes = _build_pytorch_zip_bytes(
                compression,
                extra_member=member_name,
                extra_bytes=clean_extra,
            )
            patched_bytes = _patch_only_local_header_extra(base_bytes, member_name, tainted_extra)
            case_dir = scratch_root / f"ckpt_local_extra_{member_label}_{compress_mode}"
            _write_fake_checkpoint_artifacts(case_dir)
            case_pt = case_dir / "head.pt"
            case_pt.write_bytes(patched_bytes)
            with zipfile.ZipFile(case_pt, "r") as check_zf:
                assert check_zf.testzip() is None
                assert check_zf.getinfo(member_name).extra == clean_extra
                assert check_zf.read("archive/data.pkl") == clean_pkl
            with pytest.raises(ValueError, match="SEC004"):
                _scan_all_checkpoint_artifacts(
                    case_dir, allowed_scratch_root=scratch_root, repo_root=repo_root
                )

        # 3. ZIP preamble bytes containing SEC004 before first local header must be blocked.
        preamble_dir = scratch_root / f"ckpt_zip_preamble_{compress_mode}"
        _write_fake_checkpoint_artifacts(preamble_dir)
        preamble_pt = preamble_dir / "head.pt"
        preamble_pt.write_bytes(tainted_bytes + b"\n" + clean_zip_bytes)
        with zipfile.ZipFile(preamble_pt, "r") as check_zf:
            assert check_zf.testzip() is None
        with pytest.raises(ValueError, match="SEC004"):
            _scan_all_checkpoint_artifacts(
                preamble_dir, allowed_scratch_root=scratch_root, repo_root=repo_root
            )

        # 4. ZIP trailing bytes containing SEC004 after EOCD must be blocked.
        trailing_dir = scratch_root / f"ckpt_zip_trailing_{compress_mode}"
        _write_fake_checkpoint_artifacts(trailing_dir)
        trailing_pt = trailing_dir / "head.pt"
        trailing_pt.write_bytes(clean_zip_bytes + b"\n" + tainted_bytes)
        with zipfile.ZipFile(trailing_pt, "r") as check_zf:
            assert check_zf.testzip() is None
        with pytest.raises(ValueError, match="SEC004"):
            _scan_all_checkpoint_artifacts(
                trailing_dir, allowed_scratch_root=scratch_root, repo_root=repo_root
            )
