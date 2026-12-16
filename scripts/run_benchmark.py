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

from kevh import overlay, secrets  # noqa: E402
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
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Allow overwriting existing report files (by default, refuses to overwrite historical reports).",
    )
    return parser


def _find_private_root_from_input(raw_path: str | None, repo_root: Path) -> Path | None:
    if not raw_path or not raw_path.strip():
        return None
    cand = Path(raw_path.strip()).expanduser()
    repo_resolved = repo_root.resolve()
    repo_private = (repo_resolved / ".private").resolve()
    resolved = (cand if cand.is_absolute() else (repo_resolved / cand)).resolve()
    if resolved == repo_private or resolved.is_relative_to(repo_private):
        return repo_private
    if cand.exists():
        cwd_resolved = cand.resolve()
        if cwd_resolved == repo_private or cwd_resolved.is_relative_to(repo_private):
            return repo_private
        if ".private" in cwd_resolved.parts:
            idx = cwd_resolved.parts.index(".private")
            return Path(*cwd_resolved.parts[: idx + 1]).resolve()
    for check_path in (cand, resolved):
        if ".private" in check_path.parts:
            idx = check_path.parts.index(".private")
            priv_cand = Path(*check_path.parts[: idx + 1])
            if not priv_cand.is_absolute():
                priv_cand = repo_resolved / priv_cand
            return priv_cand.resolve()
    return None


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

    pdir = overlay.private_dir(_REPO_ROOT)
    input_priv_root = _find_private_root_from_input(
        args.l2_baseline, _REPO_ROOT
    ) or _find_private_root_from_input(args.checkpoint_run, _REPO_ROOT)
    detected_priv_root = pdir if pdir is not None else input_priv_root
    private_scope_active = detected_priv_root is not None
    default_base = detected_priv_root if detected_priv_root is not None else _REPO_ROOT

    out_json = (
        Path(args.out_json).expanduser()
        if args.out_json is not None
        else (default_base / default_json)
    )
    if not out_json.is_absolute():
        out_json = _REPO_ROOT / out_json
    out_md = (
        Path(args.out_md).expanduser()
        if args.out_md is not None
        else (default_base / default_md)
    )
    if not out_md.is_absolute():
        out_md = _REPO_ROOT / out_md

    rollback_out: Path | None = None
    if args.rollback_record:
        rollback_out = Path(args.rollback_record).expanduser()
        if not rollback_out.is_absolute():
            rollback_out = _REPO_ROOT / rollback_out

    if private_scope_active:
        assert detected_priv_root is not None
        public_reports_dir = (_REPO_ROOT / "reports").resolve()
        priv_root_resolved = detected_priv_root.resolve()
        for label, target_path in (
            ("--out-json", out_json),
            ("--out-md", out_md),
            ("--rollback-record", rollback_out),
        ):
            if target_path is None:
                continue
            resolved_target = target_path.resolve()
            if resolved_target.is_relative_to(public_reports_dir) and not resolved_target.is_relative_to(
                priv_root_resolved
            ):
                print(
                    f"[ERROR] Private mode forbids writing {label} to public reports/: {target_path}",
                    file=sys.stderr,
                )
                return 1

    if not args.overwrite:
        for label, target_path in (
            ("--out-json", out_json),
            ("--out-md", out_md),
            ("--rollback-record", rollback_out),
        ):
            if target_path is not None and (target_path.exists() or target_path.is_symlink()):
                print(
                    f"[ERROR] Refusing to overwrite existing report file ({label}={target_path}); "
                    "specify a new output path (e.g. under .scratch/) or pass --overwrite.",
                    file=sys.stderr,
                )
                return 1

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
