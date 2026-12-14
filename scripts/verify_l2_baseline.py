#!/usr/bin/env python3
"""Verify L2 baseline benchmark JSON report against Contract 3 and 11 L1 nodes.

Exit codes: 0 = pass, 1 = verification failure, 2 = usage/input error.
"""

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

from kevh import registry  # noqa: E402
from kevh.l2.verifier import verify_l2_report_dict  # noqa: E402


def _count_jsonl_lines(path: Path) -> int:
    return sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.strip())


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="verify_l2_baseline.py",
        description="Verify L2 baseline benchmark JSON report schema and recompute l2_baseline_fn_rate.",
    )
    parser.add_argument(
        "report_json",
        help="Path to l2-baseline-benchmark.json report.",
    )
    parser.add_argument(
        "--golden",
        default=None,
        help="Optional golden JSONL path used to determine expected sample count (defaults to data/golden/all.jsonl).",
    )
    parser.add_argument(
        "--expected-sha256",
        default=None,
        help="Optional expected input_sha256 hex digest to enforce.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable verification JSON.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    report_path = Path(args.report_json)
    if not report_path.is_file():
        print(f"[ERROR] Report file not found: {report_path}", file=sys.stderr)
        return 2

    try:
        raw_text = report_path.read_text(encoding="utf-8")
        report_data = json.loads(raw_text)
        if not isinstance(report_data, dict):
            raise ValueError("Report JSON root must be an object.")

        if args.golden is not None:
            golden_path = Path(args.golden)
            if not golden_path.is_file():
                raise FileNotFoundError(f"Golden JSONL not found: {golden_path}")
            expected_n = _count_jsonl_lines(golden_path)
        else:
            default_golden = _REPO_ROOT / "data" / "golden" / "all.jsonl"
            expected_n = _count_jsonl_lines(default_golden) if default_golden.is_file() else 497

        expected_l1_nodes = [str(node["id"]) for node in registry.l1_nodes()]
    except (FileNotFoundError, ValueError, OSError, json.JSONDecodeError) as exc:
        print(f"[ERROR] Cannot load inputs: {exc}", file=sys.stderr)
        return 2

    errors = verify_l2_report_dict(
        report_data,
        expected_n=expected_n,
        expected_l1_nodes=expected_l1_nodes,
        expected_input_sha256=args.expected_sha256,
        raw_text=raw_text,
    )

    if args.as_json:
        print(
            json.dumps(
                {
                    "ok": len(errors) == 0,
                    "report": str(report_path.name),
                    "executor": report_data.get("executor"),
                    "l2_baseline_fn_rate": report_data.get("l2_baseline_fn_rate"),
                    "error_count": len(errors),
                    "errors": errors,
                },
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
        )
    else:
        if errors:
            for err in errors:
                print(f"[FAIL] {err}", file=sys.stderr)
            print(
                f"[ERROR] L2 baseline verification failed with {len(errors)} error(s).",
                file=sys.stderr,
            )
        else:
            print(
                f"[OK] L2 baseline verification passed: executor={report_data.get('executor')}, "
                f"n={report_data.get('n')}, nodes={len(expected_l1_nodes)}, "
                f"l2_baseline_fn_rate={report_data.get('l2_baseline_fn_rate')}."
            )

    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
