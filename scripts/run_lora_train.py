#!/usr/bin/env python3
"""Offline LoRA data adaptation, leakage verification, epoch training, early stopping, and val calibration CLI."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any, Sequence

_REPO_ROOT = Path(__file__).resolve().parents[1]
_SRC_DIR = _REPO_ROOT / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from kevh.lora.adapter import (  # noqa: E402
    LeakageError,
    LoraAdapterError,
    assert_not_golden_path,
    assert_scratch_output_path,
    convert_jsonl_for_kev,
    load_jsonl,
    verify_split_isolation,
)
from kevh.lora.calibration import assert_val_records_only  # noqa: E402
from kevh.lora.config import (  # noqa: E402
    CheckpointArtifactError,
    ContextDropError,
    DEFAULT_MAX_STATE,
    LoraTrainConfig,
    ThresholdViolation,
    build_kev_train_command,
    build_offline_env,
    check_zero_drops_preflight,
    resolve_kev_vendor_dir,
    verify_thresholds_unchanged,
)
from kevh.lora.pipeline import (  # noqa: E402
    LsofAuditorFn,
    OfflineAuditError,
    PopenFactoryFn,
    TrainerFn,
    ValEvaluatorFn,
    WhichFn,
    run_epoch_training_and_calibration,
)
from kevh.redline import RedlineViolation  # noqa: E402


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_lora_train.py",
        description="Prepare, verify, and run offline kev-4b rank-16 LoRA epoch training, early stopping, and val calibration.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Verify adapter, leakage, thresholds, and print command without loading model weights.")
    parser.add_argument("--train-data", default="data/lora/train.jsonl", help="Path to source train JSONL.")
    parser.add_argument("--val-data", default="data/lora/val.jsonl", help="Path to source val JSONL.")
    parser.add_argument("--golden-data", default="data/golden/all.jsonl", help="Path to frozen golden JSONL (checked for zero leakage only).")
    parser.add_argument("--work-dir", default=".scratch/lora", help="Scratch directory for converted kev.train JSONL files (must reside in .scratch/).")
    parser.add_argument("--out-dir", default=".scratch/lora/checkpoints/kev-4b-r16", help="Output checkpoint directory (must reside in .scratch/).")
    parser.add_argument("--vendor-dir", default=None, help="Optional vendor root override (falls back to KEVH_VENDOR_DIR or sibling kev-harness/vendor).")
    parser.add_argument("--epochs", type=int, default=3, help="Maximum number of training epochs.")
    parser.add_argument("--lr", type=float, default=2e-5, help="Learning rate.")
    parser.add_argument("--head-lr", type=float, default=0.0, help="Optional pointer head learning rate.")
    parser.add_argument("--max-state", type=int, default=DEFAULT_MAX_STATE, help="Maximum state tokens (must keep zero dropped samples).")
    parser.add_argument("--max-steps", type=int, default=0, help="Optional optimizer step cap per epoch (0 = full epoch).")
    parser.add_argument("--accum", type=int, default=8, help="Gradient accumulation micro-batches.")
    parser.add_argument("--batch", type=int, default=1, help="Micro-batch size.")
    parser.add_argument("--seed", type=int, default=42, help="Random seed.")
    parser.add_argument("--device", choices=("auto", "mps", "cpu", "cuda"), default="auto", help="Target training device.")
    parser.add_argument("--dtype", choices=("fp32", "bf16"), default="fp32", help="Compute dtype (non-CUDA must use fp32).")
    parser.add_argument("--weights-dtype", choices=("fp32", "bf16"), default="fp32", help="Backbone weights dtype (non-CUDA must use fp32).")
    parser.add_argument("--patience", type=int, default=2, help="Early stopping patience on val NLL.")
    parser.add_argument("--min-delta", type=float, default=0.0, help="Minimum val NLL improvement to reset early stopping patience.")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit machine-readable JSON output.")
    return parser


def _resolve_repo_path(raw: str) -> Path:
    path = Path(raw)
    return path if path.is_absolute() else (_REPO_ROOT / path)


def _select_python_executable(kev_dir: Path | None) -> str:
    if kev_dir is not None:
        venv_py = kev_dir / ".venv" / "bin" / "python"
        if venv_py.is_file():
            return str(venv_py)
    return "python3"


def main(
    argv: Sequence[str] | None = None,
    *,
    trainer: TrainerFn | None = None,
    val_evaluator: ValEvaluatorFn | None = None,
    allowed_scratch_root: Path | str | None = None,
    popen_factory: PopenFactoryFn | None = None,
    lsof_auditor: LsofAuditorFn | None = None,
    which_fn: WhichFn | None = None,
) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    train_src = _resolve_repo_path(args.train_data)
    val_src = _resolve_repo_path(args.val_data)
    golden_src = _resolve_repo_path(args.golden_data)
    work_dir = _resolve_repo_path(args.work_dir)
    out_dir = _resolve_repo_path(args.out_dir)

    protected_sources = (train_src, val_src, golden_src)

    try:
        assert_not_golden_path(train_src)
        assert_not_golden_path(val_src)
        if args.patience < 1:
            raise ValueError(f"patience must be >= 1, got {args.patience}")
        if args.min_delta < 0.0:
            raise ValueError(f"min_delta must be >= 0.0, got {args.min_delta}")

        work_dir = assert_scratch_output_path(
            work_dir,
            allowed_scratch_root=allowed_scratch_root,
            source_paths=protected_sources,
        )
        out_dir = assert_scratch_output_path(
            out_dir,
            allowed_scratch_root=allowed_scratch_root,
            source_paths=protected_sources,
        )

        thresholds = verify_thresholds_unchanged(_REPO_ROOT / "config" / "thresholds.json")
        leakage_report = verify_split_isolation(train_src, val_src, golden_src)

        train_kev = work_dir / "train_kev.jsonl"
        val_kev = work_dir / "val_kev.jsonl"
        train_summary = convert_jsonl_for_kev(
            train_src,
            train_kev,
            expected_split="train",
            allowed_scratch_root=allowed_scratch_root,
            source_paths=protected_sources,
        )
        val_summary = convert_jsonl_for_kev(
            val_src,
            val_kev,
            expected_split="val",
            allowed_scratch_root=allowed_scratch_root,
            source_paths=protected_sources,
        )

        train_converted = load_jsonl(train_kev)
        val_converted = load_jsonl(val_kev)
        zero_drop_train = check_zero_drops_preflight(train_converted, max_state=args.max_state)
        zero_drop_val = check_zero_drops_preflight(val_converted, max_state=args.max_state)

        val_source_records = load_jsonl(val_src)
        assert_val_records_only(val_source_records)

        config = LoraTrainConfig(
            data_path=train_kev,
            out_dir=out_dir,
            dtype=args.dtype,
            weights_dtype=args.weights_dtype,
            device=args.device,
            max_state=args.max_state,
            epochs=args.epochs,
            lr=args.lr,
            head_lr=args.head_lr,
            accum=args.accum,
            batch=args.batch,
            max_steps=args.max_steps,
            seed=args.seed,
        )
        kev_dir = resolve_kev_vendor_dir(_REPO_ROOT, vendor_dir_override=args.vendor_dir)
        py_exec = _select_python_executable(kev_dir)
        epoch1_preview_cfg = LoraTrainConfig(
            data_path=train_kev,
            out_dir=out_dir / "epochs" / "epoch_1",
            dtype=args.dtype,
            weights_dtype=args.weights_dtype,
            device=args.device,
            max_state=args.max_state,
            epochs=1,
            lr=args.lr,
            head_lr=args.head_lr,
            accum=args.accum,
            batch=args.batch,
            max_steps=args.max_steps,
            seed=args.seed,
        )
        cmd = build_kev_train_command(
            epoch1_preview_cfg,
            python_executable=py_exec,
            cwd=kev_dir,
        )
        offline_env = build_offline_env()
    except (
        FileNotFoundError,
        ValueError,
        LeakageError,
        LoraAdapterError,
        ThresholdViolation,
        ContextDropError,
        RedlineViolation,
    ) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2

    payload: dict[str, Any] = {
        "mode": "dry_run" if args.dry_run else "train",
        "thresholds": thresholds,
        "leakage_ok": leakage_report["ok"],
        "zero_drops_ok": bool(zero_drop_train["ok"] and zero_drop_val["ok"]),
        "zero_drops": {"train": zero_drop_train, "val": zero_drop_val},
        "converted": {"train": train_summary, "val": val_summary},
        "vendor_kev_dir": str(kev_dir) if kev_dir is not None else None,
        "command": cmd,
        "config": config.to_dict(),
        "patience": args.patience,
        "min_delta": args.min_delta,
        "env": {
            "HF_HUB_OFFLINE": offline_env["HF_HUB_OFFLINE"],
            "TRANSFORMERS_OFFLINE": offline_env["TRANSFORMERS_OFFLINE"],
        },
    }

    if args.dry_run:
        if args.as_json:
            print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
        else:
            print(
                "[DRY-RUN] LoRA preflight passed: "
                f"train={train_summary['count']}, val={val_summary['count']}, "
                f"max_state={config.max_state}, leakage_ok=True, zero_drops_ok=True"
            )
            print(
                f"[DRY-RUN] Offline env: HF_HUB_OFFLINE={offline_env['HF_HUB_OFFLINE']} "
                f"TRANSFORMERS_OFFLINE={offline_env['TRANSFORMERS_OFFLINE']}"
            )
            print(f"[DRY-RUN] Epoch-1 command: {' '.join(cmd)}")
        return 0

    try:
        run_result = run_epoch_training_and_calibration(
            base_config=config,
            val_source_records=val_source_records,
            val_kev_path=val_kev,
            kev_dir=kev_dir,
            python_executable=py_exec,
            offline_env=offline_env,
            patience=args.patience,
            min_delta=args.min_delta,
            allowed_scratch_root=allowed_scratch_root,
            trainer=trainer,
            val_evaluator=val_evaluator,
            subprocess_runner=subprocess.run,
            popen_factory=popen_factory or subprocess.Popen,
            lsof_auditor=lsof_auditor,
            which_fn=which_fn or shutil.which,
        )
    except (
        OfflineAuditError,
        RuntimeError,
        FileNotFoundError,
        ValueError,
        LeakageError,
        ContextDropError,
        CheckpointArtifactError,
        RedlineViolation,
    ) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    payload.update(run_result)
    if args.as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(
            "[OK] LoRA training & val calibration completed: "
            f"best_epoch={payload['best_epoch']}, early_stopped={payload['early_stopped']}, "
            f"T={payload['temperature']}, val_nll={payload['val_nll_before']}->{payload['val_nll_after']} "
            f"-> {payload['best_checkpoint_dir']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
