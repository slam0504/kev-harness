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

from kevh import secrets  # noqa: E402
from kevh.l2.runner import (  # noqa: E402
    DEFAULT_CHECKPOINT_DIR,
    DEFAULT_TIMEOUT_SECONDS,
    dry_run_l2_evaluation,
    render_l2_markdown_report,
    run_l2_evaluation,
)


def _resolve_path(raw: str) -> Path:
    candidate = Path(raw)
    return candidate if candidate.is_absolute() else (_REPO_ROOT / candidate)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_l2_baseline.py",
        description="Run L2 baseline benchmark via non-interactive claude/codex CLI or --dry-run.",
    )
    parser.add_argument(
        "--input",
        default="data/golden/all.jsonl",
        help="Input JSONL dataset path (default: data/golden/all.jsonl).",
    )
    parser.add_argument(
        "--executor",
        choices=("claude", "codex"),
        default="claude",
        help="L2 CLI executor (default: claude).",
    )
    parser.add_argument(
        "--output-json",
        default="reports/l2-baseline-benchmark.json",
        help="Output path for JSON report (default: reports/l2-baseline-benchmark.json).",
    )
    parser.add_argument(
        "--output-md",
        default="reports/l2-baseline-benchmark.md",
        help="Output path for Markdown report (default: reports/l2-baseline-benchmark.md).",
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

    input_path = _resolve_path(args.input)
    if args.dry_run:
        try:
            summary = dry_run_l2_evaluation(
                input_path=input_path,
                executor=args.executor,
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

    out_json = _resolve_path(args.output_json)
    out_md = _resolve_path(args.output_md)
    ckpt_dir = _resolve_path(args.checkpoint_dir)

    try:
        report = run_l2_evaluation(
            input_path=input_path,
            executor=args.executor,
            checkpoint_dir=ckpt_dir,
            batch_size=args.batch_size,
            timeout_s=args.timeout,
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
