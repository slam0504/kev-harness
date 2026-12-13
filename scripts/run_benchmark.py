#!/usr/bin/env python3
"""Run full offline 3-model Phase 1 ECE benchmark and emit JSON + Markdown reports."""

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

from kevh.bench.runner import render_markdown_report, run_offline_benchmark  # noqa: E402


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_benchmark.py",
        description="Execute full offline 3-model Phase 1 ECE benchmark (kev-0.8b, kev-4b, laya-multilingual).",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Confirm strict offline local inference mode (required).",
    )
    parser.add_argument(
        "--out-json",
        default="reports/phase1-ece-benchmark.json",
        help="Output path for JSON benchmark report (default: reports/phase1-ece-benchmark.json).",
    )
    parser.add_argument(
        "--out-md",
        default="reports/phase1-ece-benchmark.md",
        help="Output path for Markdown benchmark report (default: reports/phase1-ece-benchmark.md).",
    )
    parser.add_argument(
        "--port-08b",
        type=int,
        default=18108,
        help="Loopback TCP port for kev-0.8b server (default: 18108).",
    )
    parser.add_argument(
        "--port-4b",
        type=int,
        default=18109,
        help="Loopback TCP port for kev-4b server (default: 18109).",
    )
    parser.add_argument(
        "--health-timeout",
        type=int,
        default=180,
        help="Health check timeout seconds per kev server (default: 180).",
    )
    parser.add_argument(
        "--require-sandbox",
        action="store_true",
        help="Fail closed if macOS sandbox-exec strict/loopback enforcement is unavailable.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if not args.offline:
        print(
            "[ERROR] Phase 1 benchmark requires explicit --offline flag to guarantee local-only inference.",
            file=sys.stderr,
        )
        return 2

    out_json = Path(args.out_json)
    if not out_json.is_absolute():
        out_json = _REPO_ROOT / out_json
    out_md = Path(args.out_md)
    if not out_md.is_absolute():
        out_md = _REPO_ROOT / out_md

    try:
        report = run_offline_benchmark(
            repo_root=_REPO_ROOT,
            port_08b=args.port_08b,
            port_4b=args.port_4b,
            health_timeout_s=args.health_timeout,
            require_sandbox=args.require_sandbox,
        )
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_md.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        out_md.write_text(render_markdown_report(report), encoding="utf-8")
    except Exception as exc:
        print(f"[ERROR] Benchmark failed: {exc}", file=sys.stderr)
        return 1

    proof = report.get("offline_proof", {})
    print(
        f"[OK] Phase 1 benchmark complete: verdict={report['verdict']} ({report['verdict_reason']}) "
        f"offline_mode={proof.get('mode')} sandbox_kev={proof.get('sandbox_loopback_kev')} "
        f"sandbox_laya={proof.get('sandbox_strict_laya')} lsof_passed={proof.get('lsof_checks_passed')} "
        f"outbound_sockets={proof.get('outbound_sockets_detected')} "
        f"-> {out_json.relative_to(_REPO_ROOT) if out_json.is_relative_to(_REPO_ROOT) else out_json}"
    )
    for m in report["models"]:
        print(
            f"  - {m['model']}: ece_raw={m['ece_raw']:.4f}, ece_cal={m['ece_calibrated']:.4f}, "
            f"T={m['temperature']:.4f}, p50={m['latency_ms']['p50']:.1f}ms, "
            f"p95={m['latency_ms']['p95']:.1f}ms, rss={m['peak_unified_memory_mb']:.1f}MB, "
            f"abstain={m['abstain_rate']:.4f}, verdict={m['verdict']}({m['verdict_reason']})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
