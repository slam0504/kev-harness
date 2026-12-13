#!/usr/bin/env python3
"""Build stratified human audit CSV sheet from data/golden/all.jsonl (A3)."""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys
from typing import Sequence

_REPO_ROOT = Path(__file__).resolve().parents[1]
_SRC_DIR = _REPO_ROOT / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from kevh import redline  # noqa: E402
from kevh.audit import (  # noqa: E402
    DEFAULT_AUDIT_SEED,
    DEFAULT_PER_NODE,
    AuditSecurityError,
    load_golden_records,
    stratified_sample,
    write_audit_sheet_csv,
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="build_human_audit_sheet.py",
        description="Generate stratified human audit CSV from frozen golden dataset.",
    )
    parser.add_argument(
        "--input",
        default=None,
        help="Optional golden JSONL path (defaults to data/golden/all.jsonl).",
    )
    parser.add_argument(
        "--output",
        default="reports/human-audit-sheet.csv",
        help="Output CSV path (defaults to reports/human-audit-sheet.csv).",
    )
    parser.add_argument(
        "--per-node",
        type=int,
        default=DEFAULT_PER_NODE,
        help=f"Minimum samples per L1 node (default: {DEFAULT_PER_NODE}).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_AUDIT_SEED,
        help=f"Random seed for reproducible weighted sampling (default: {DEFAULT_AUDIT_SEED}).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Output machine-readable JSON summary.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    input_path = Path(args.input) if args.input is not None else (_REPO_ROOT / "data" / "golden" / "all.jsonl")
    output_path = Path(args.output)
    if not output_path.is_absolute():
        output_path = _REPO_ROOT / output_path

    try:
        records = load_golden_records(input_path)
        sampled = stratified_sample(records, per_node=args.per_node, seed=args.seed)
        write_audit_sheet_csv(sampled, output_path)
    except (
        FileNotFoundError,
        ValueError,
        OSError,
        json.JSONDecodeError,
        redline.RedlineViolation,
        AuditSecurityError,
    ) as exc:
        print(f"[ERROR] Failed to build human audit sheet: {exc}", file=sys.stderr)
        return 2

    per_node_counts = dict(sorted(Counter(r["node_id"] for r in sampled).items()))
    stratum_counts = dict(sorted(Counter(r["stratum"] for r in sampled).items()))
    display_out = args.output
    summary = {
        "total_population": len(records),
        "total_sampled": len(sampled),
        "per_node_target": args.per_node,
        "seed": args.seed,
        "nodes_covered": list(per_node_counts.keys()),
        "per_node_counts": per_node_counts,
        "stratum_counts": stratum_counts,
        "output_csv": output_path.name if Path(display_out).is_absolute() else display_out,
    }

    if args.as_json:
        print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(
            f"[OK] Built human audit sheet: {summary['total_sampled']} samples across "
            f"{len(summary['nodes_covered'])} L1 nodes (seed={args.seed}) -> {summary['output_csv']}"
        )
        print(f"Strata: {summary['stratum_counts']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
