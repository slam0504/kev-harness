#!/usr/bin/env python3
"""Run offline Phase 1 ECE benchmark (3-model default or single-model LoRA retest) and emit JSON + Markdown reports."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Mapping, Sequence

_REPO_ROOT = Path(__file__).resolve().parents[1]
_SRC_DIR = _REPO_ROOT / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from kevh import secrets  # noqa: E402
from kevh.bench.runner import render_markdown_report, run_offline_benchmark  # noqa: E402


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_benchmark.py",
        description=(
            "Execute offline Phase 1 ECE benchmark "
            "(default: 3-model kev-0.8b, kev-4b, laya-multilingual; or --single-model kev-4b LoRA retest)."
        ),
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Confirm strict offline local inference mode (required).",
    )
    parser.add_argument(
        "--single-model",
        default=None,
        help="Run single-model post-LoRA benchmark mode (supported value: kev-4b).",
    )
    parser.add_argument(
        "--checkpoint-run",
        default=None,
        help="Local checkpoint directory or HF repo ref passed to serve_kev.sh --run (single-model mode).",
    )
    parser.add_argument(
        "--checkpoint-id",
        default=None,
        help="Relative checkpoint identifier recorded in report (never a local absolute path).",
    )
    parser.add_argument(
        "--l2-baseline",
        default=None,
        help="Path to empirical L2 baseline JSON report (required in --single-model mode).",
    )
    parser.add_argument(
        "--rollback-record",
        default=None,
        help="Optional output path to write checkpoint deprecation rollback JSON when verdict is NO-GO.",
    )
    parser.add_argument(
        "--out-json",
        default=None,
        help=(
            "Output path for JSON benchmark report "
            "(default: reports/phase1-ece-benchmark.json, or reports/phase1-lora-benchmark.json in single-model mode)."
        ),
    )
    parser.add_argument(
        "--out-md",
        default=None,
        help=(
            "Output path for Markdown benchmark report "
            "(default: reports/phase1-ece-benchmark.md, or reports/phase1-lora-benchmark.md in single-model mode)."
        ),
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
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    if not args.offline:
        print(
            "[ERROR] Phase 1 benchmark requires explicit --offline flag to guarantee local-only inference.",
            file=sys.stderr,
        )
        return 2

    is_single = args.single_model is not None
    if is_single:
        if args.single_model not in ("kev-4b", "4b"):
            print(
                f"[ERROR] Unsupported --single-model {args.single_model!r}; expected 'kev-4b'.",
                file=sys.stderr,
            )
            return 2
        if not args.l2_baseline:
            print(
                "[ERROR] --single-model mode requires --l2-baseline <path> pointing to empirical L2 baseline JSON.",
                file=sys.stderr,
            )
            return 2
        if not args.checkpoint_run and not args.checkpoint_id:
            print(
                "[ERROR] --single-model mode requires --checkpoint-run <path> and/or --checkpoint-id <id>.",
                file=sys.stderr,
            )
            return 2

    default_json = (
        "reports/phase1-lora-benchmark.json" if is_single else "reports/phase1-ece-benchmark.json"
    )
    default_md = (
        "reports/phase1-lora-benchmark.md" if is_single else "reports/phase1-ece-benchmark.md"
    )

    out_json = Path(args.out_json if args.out_json is not None else default_json)
    if not out_json.is_absolute():
        out_json = _REPO_ROOT / out_json
    out_md = Path(args.out_md if args.out_md is not None else default_md)
    if not out_md.is_absolute():
        out_md = _REPO_ROOT / out_md

    rollback_out: Path | None = None
    if args.rollback_record:
        rollback_out = Path(args.rollback_record)
        if not rollback_out.is_absolute():
            rollback_out = _REPO_ROOT / rollback_out

    try:
        run_kwargs: dict[str, object] = {
            "repo_root": _REPO_ROOT,
            "port_08b": args.port_08b,
            "port_4b": args.port_4b,
            "health_timeout_s": args.health_timeout,
            "require_sandbox": True if is_single else args.require_sandbox,
        }
        if is_single:
            run_kwargs.update(
                {
                    "report_mode": "single_model",
                    "model": "kev-4b",
                    "checkpoint_run": args.checkpoint_run,
                    "checkpoint_id": args.checkpoint_id,
                    "l2_baseline_path": args.l2_baseline,
                    "rollback_record_path": args.rollback_record,
                }
            )
        elif args.l2_baseline:
            run_kwargs["l2_baseline_path"] = args.l2_baseline

        report = run_offline_benchmark(**run_kwargs)  # type: ignore[arg-type]
        json_text = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        md_text = render_markdown_report(report)
        rollback_text: str | None = None
        if (
            rollback_out is not None
            and report.get("verdict") == "NO-GO"
            and isinstance(report.get("rollback"), Mapping)
        ):
            rollback_text = (
                json.dumps(report["rollback"], ensure_ascii=False, indent=2, sort_keys=True) + "\n"
            )

        patterns = secrets.load_patterns()
        outputs_to_scan: list[tuple[Path, str]] = [
            (out_json, json_text),
            (out_md, md_text),
        ]
        if rollback_out is not None and rollback_text is not None:
            outputs_to_scan.append((rollback_out, rollback_text))

        all_findings: list[dict[str, object]] = []
        for target_path, content in outputs_to_scan:
            display_label = (
                target_path.relative_to(_REPO_ROOT).as_posix()
                if target_path.is_relative_to(_REPO_ROOT)
                else target_path.name
            )
            all_findings.extend(
                secrets.scan_text(
                    content,
                    patterns=patterns,
                    file_path=display_label,
                )
            )
        if all_findings:
            summary = "; ".join(
                f"{item['rule_id']} {item['file']}:{item['line']} ({item['redacted']})"
                for item in all_findings[:5]
            )
            print(
                f"[ERROR] Pre-write secret/PII scan failed with {len(all_findings)} finding(s); "
                f"no files written: {summary}",
                file=sys.stderr,
            )
            return 1

        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_md.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(json_text, encoding="utf-8")
        out_md.write_text(md_text, encoding="utf-8")

        if rollback_out is not None and rollback_text is not None:
            rollback_out.parent.mkdir(parents=True, exist_ok=True)
            rollback_out.write_text(rollback_text, encoding="utf-8")
    except Exception as exc:
        print(f"[ERROR] Benchmark failed: {exc}", file=sys.stderr)
        return 1

    proof = report.get("offline_proof", {})
    out_display = out_json.relative_to(_REPO_ROOT) if out_json.is_relative_to(_REPO_ROOT) else out_json.name
    print(
        f"[OK] Phase 1 benchmark complete: mode={report.get('report_mode', 'three_model')} "
        f"verdict={report['verdict']} ({report['verdict_reason']}) "
        f"offline_mode={proof.get('mode')} sandbox_kev={proof.get('sandbox_loopback_kev')} "
        f"sandbox_laya={proof.get('sandbox_strict_laya')} lsof_passed={proof.get('lsof_checks_passed')} "
        f"outbound_sockets={proof.get('outbound_sockets_detected')} "
        f"-> {out_display}"
    )
    raw_models = report.get("models", [])
    model_entries = (
        [v for _, v in sorted(raw_models.items())]
        if isinstance(raw_models, Mapping)
        else list(raw_models)
    )
    for m in model_entries:
        print(
            f"  - {m['model']}: ece_raw={m['ece_raw']:.4f}, ece_cal={m['ece_calibrated']:.4f}, "
            f"T={m['temperature']:.4f}, p50={m['latency_ms']['p50']:.1f}ms, "
            f"p95={m['latency_ms']['p95']:.1f}ms, rss={m['peak_unified_memory_mb']:.1f}MB, "
            f"abstain={m['abstain_rate']:.4f}, verdict={m['verdict']}({m['verdict_reason']})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
