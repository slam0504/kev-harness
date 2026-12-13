#!/usr/bin/env python3
"""Read-only conditional LoRA trigger evaluator (never executes model training).

Python 3.9+ stdlib compatible. Exit codes: 0 = evaluated, 2 = usage/input error.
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
from kevh.bench.verdict import evaluate_lora_trigger  # noqa: E402


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lora_trigger.py",
        description="Read-only evaluation of whether conditional LoRA fine-tuning is triggered (never trains).",
    )
    parser.add_argument("report_json", help="Path to phase1-ece-benchmark.json report.")
    parser.add_argument(
        "--thresholds",
        default=None,
        help="Optional path to thresholds.json (defaults to config/thresholds.json).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Output machine-readable JSON.",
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

    thresholds_path = (
        Path(args.thresholds)
        if args.thresholds is not None
        else (_REPO_ROOT / "config" / "thresholds.json")
    )

    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
        if not isinstance(report, dict):
            raise ValueError("Report JSON must be an object.")
        thresholds = registry.load_thresholds(thresholds_path)
        decision = evaluate_lora_trigger(report, thresholds=thresholds)
    except (FileNotFoundError, ValueError, OSError, json.JSONDecodeError) as exc:
        print(f"[ERROR] Failed to evaluate LoRA trigger: {exc}", file=sys.stderr)
        return 2

    if args.as_json:
        print(json.dumps(decision, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        status = "TRIGGER_LORA" if decision["should_trigger_lora"] else "NO_GLOBAL_LORA_TRIGGER"
        print(f"LoRA Trigger Status: {status} (overall_verdict={decision['overall_verdict']}, reason={decision['overall_reason']})")
        print(f"ECE Gate (config/thresholds.json): <= {decision['ece_max']}")
        print(f"Triggered Models: {[m['model'] for m in decision['triggered_models']]}")
        print(f"Passing Models: {[m['model'] for m in decision['passing_models']]}")
        print("Training Executed: False (read-only gate)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
