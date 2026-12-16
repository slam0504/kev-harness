#!/usr/bin/env python3
"""Run empirical L2 baseline evaluation (or --dry-run preflight) and emit JSON + Markdown reports."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Sequence

_REPO_ROOT = Path(__file__).resolve().parents[1]
_SRC_DIR = _REPO_ROOT / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from kevh import overlay, secrets  # noqa: E402
from kevh.l2.runner import (  # noqa: E402
    DEFAULT_CHECKPOINT_DIR,
    DEFAULT_TIMEOUT_SECONDS,
    dry_run_l2_evaluation,
    render_l2_markdown_report,
    run_l2_evaluation,
)

_DEFAULT_INPUT = "data/golden/all.jsonl"
_PUBLIC_FALLBACK_INPUT = "data/public/all.jsonl"
_DEFAULT_OUTPUT_JSON = "reports/l2-baseline-benchmark.json"
_DEFAULT_OUTPUT_MD = "reports/l2-baseline-benchmark.md"
_EFFORT_CHOICES = ("low", "medium", "high", "xhigh", "max")


def _resolve_path(raw: str) -> Path:
    candidate = Path(raw)
    return candidate if candidate.is_absolute() else (_REPO_ROOT / candidate)


def _resolve_input_path(raw: str | None) -> Path:
    if raw is None:
        resolved = overlay.resolve_data_path(_DEFAULT_INPUT, repo_root=_REPO_ROOT)
        if not resolved.is_file() and not overlay.is_private_mode(_REPO_ROOT):
            public_fallback = (_REPO_ROOT / _PUBLIC_FALLBACK_INPUT).resolve()
            if public_fallback.is_file():
                return public_fallback
        return resolved
    candidate = Path(raw)
    if candidate.is_absolute():
        return candidate.resolve()
    return overlay.resolve_data_path(raw, repo_root=_REPO_ROOT)


def _resolve_output_paths(
    *,
    input_path: Path,
    raw_output_json: str | None,
    raw_output_md: str | None,
) -> tuple[Path, Path]:
    pdir = overlay.private_dir(_REPO_ROOT)
    default_priv = (_REPO_ROOT / overlay.DEFAULT_PRIVATE_DIR_NAME).resolve()
    input_resolved = input_path.resolve()
    input_in_private = (
        (pdir is not None and input_resolved.is_relative_to(pdir))
        or (default_priv.is_dir() and input_resolved.is_relative_to(default_priv))
    )
    in_private_scope = (pdir is not None) or input_in_private
    private_root = pdir if pdir is not None else (default_priv if input_in_private else None)
    public_reports_dir = (_REPO_ROOT / "reports").resolve()

    resolved_outputs: list[Path] = []
    for raw_arg, default_rel in (
        (raw_output_json, _DEFAULT_OUTPUT_JSON),
        (raw_output_md, _DEFAULT_OUTPUT_MD),
    ):
        if raw_arg is None:
            base = private_root if (in_private_scope and private_root is not None) else _REPO_ROOT
            out_path = (base / default_rel).resolve()
        else:
            out_path = _resolve_path(raw_arg).resolve()

        if in_private_scope:
            in_pub_reports = out_path.is_relative_to(public_reports_dir)
            in_priv_dir = private_root is not None and out_path.is_relative_to(private_root)
            if in_pub_reports and not in_priv_dir:
                raise ValueError(
                    "Refusing to write private L2 baseline output into public reports/ directory: "
                    f"{out_path.name}"
                )
        resolved_outputs.append(out_path)

    return resolved_outputs[0], resolved_outputs[1]


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_l2_baseline.py",
        description="Run L2 baseline benchmark via non-interactive claude/codex CLI or --dry-run.",
    )
    parser.add_argument(
        "--input",
        default=None,
        help="Input JSONL dataset path (default: data/golden/all.jsonl).",
    )
    parser.add_argument(
        "--executor",
        choices=("claude", "codex"),
        default="claude",
        help="L2 CLI executor (default: claude).",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="Optional model override passed to the L2 CLI executor.",
    )
    parser.add_argument(
        "--effort",
        choices=_EFFORT_CHOICES,
        default=None,
        help="Optional reasoning effort passed to the L2 CLI executor.",
    )
    parser.add_argument(
        "--output-json",
        default=None,
        help=(
            f"Output path for JSON report (default: {_DEFAULT_OUTPUT_JSON}, "
            f"or <private_dir>/{_DEFAULT_OUTPUT_JSON} in private mode)."
        ),
    )
    parser.add_argument(
        "--output-md",
        default=None,
        help=(
            f"Output path for Markdown report (default: {_DEFAULT_OUTPUT_MD}, "
            f"or <private_dir>/{_DEFAULT_OUTPUT_MD} in private mode)."
        ),
    )
    parser.add_argument(
        "--checkpoint-dir",
        default=DEFAULT_CHECKPOINT_DIR,
        help=f"Checkpoint directory for JSONL resume logs (default: {DEFAULT_CHECKPOINT_DIR}).",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=1,
        help="Batch flush chunk size for pending samples (default: 1).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help=f"Per-sample CLI timeout in seconds (default: {DEFAULT_TIMEOUT_SECONDS}).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Verify input secret_scan, sha256, 11 L1 nodes, and statistics pipeline without calling external CLI.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.dry_run:
        try:
            input_path = _resolve_input_path(args.input)
            summary = dry_run_l2_evaluation(
                input_path=input_path,
                executor=args.executor,
                model=args.model,
                effort=args.effort,
            )
        except Exception as exc:
            print(f"[ERROR] L2 dry-run failed: {exc}", file=sys.stderr)
            return 1

        print(
            f"[DRY-RUN OK] executor={summary['executor']} n={summary['n']} "
            f"nodes={len(summary['nodes_covered'])} secret_scan_passed={summary['secret_scan_passed']} "
            f"sha256={summary['input_sha256']} stats_pipeline_verified={summary['stats_pipeline_verified']}"
        )
        return 0

    ckpt_dir = _resolve_path(args.checkpoint_dir)

    try:
        input_path = _resolve_input_path(args.input)
        out_json, out_md = _resolve_output_paths(
            input_path=input_path,
            raw_output_json=args.output_json,
            raw_output_md=args.output_md,
        )
        report = run_l2_evaluation(
            input_path=input_path,
            executor=args.executor,
            checkpoint_dir=ckpt_dir,
            batch_size=args.batch_size,
            timeout_s=args.timeout,
            model=args.model,
            effort=args.effort,
        )
        json_text = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        md_text = render_l2_markdown_report(report)

        patterns = secrets.load_patterns()
        json_findings = secrets.scan_text(json_text, patterns=patterns, file_path=out_json.name)
        md_findings = secrets.scan_text(md_text, patterns=patterns, file_path=out_md.name)
        if json_findings or md_findings:
            raise ValueError(
                f"Generated report failed output secret scan "
                f"(json={len(json_findings)}, md={len(md_findings)})."
            )

        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_md.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(json_text, encoding="utf-8")
        out_md.write_text(md_text, encoding="utf-8")
    except Exception as exc:
        print(f"[ERROR] L2 baseline run failed: {exc}", file=sys.stderr)
        return 1

    print(
        f"[OK] L2 baseline complete: executor={report['executor']} n={report['n']} "
        f"accuracy={report['overall_accuracy']:.4f} fn_rate={report['l2_baseline_fn_rate']:.6f} "
        f"parse_failures={report['parse_failures']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
