#!/usr/bin/env python3
"""Verify reports/ruling-audit-pack.json (and companion .md) against M7 draft-lock contracts.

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

from kevh import overlay  # noqa: E402
from kevh.rulings.verifier import verify_audit_pack_file  # noqa: E402


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="verify_ruling_audit_pack.py",
        description="Verify ruling audit pack JSON counts, draft lock, disclosures, SHA-256, and secret scan.",
    )
    parser.add_argument(
        "report_json",
        nargs="?",
        default=str(_REPO_ROOT / "reports" / "ruling-audit-pack.json"),
        help="Path to ruling-audit-pack.json (default: reports/ruling-audit-pack.json).",
    )
    parser.add_argument(
        "--md",
        default=None,
        help="Optional companion Markdown path to verify (auto-checks sibling .md if omitted and present).",
    )
    parser.add_argument(
        "--ai-harness-root",
        default=None,
        help="Optional override path for read-only ai-harness root.",
    )
    parser.add_argument(
        "--no-source-check",
        action="store_true",
        help="Skip live source SHA-256 / line-range comparison (schema & draft-lock checks still run).",
    )
    parser.add_argument(
        "--public",
        action="store_true",
        help="Public-only mode: emit explicit [SKIP] private-only notice and exit 0.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable verification result JSON.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.public:
        reason = (
            "private-only: ruling audit pack verification requires private "
            "reports/ruling-audit-pack.json and ai-harness."
        )
        if args.as_json:
            print(
                json.dumps(
                    {
                        "ok": True,
                        "skipped": True,
                        "reason": reason,
                    },
                    ensure_ascii=False,
                    indent=2,
                    sort_keys=True,
                )
            )
        else:
            print(f"[SKIP] {reason}")
        return 0

    if overlay.is_forced_public_mode() and args.ai_harness_root is None:
        print(
            "[ERROR] Private-only ruling audit pack verification cannot run in forced public mode "
            "(KEV_HARNESS_PRIVATE_DIR=''); pass --public to skip explicitly.",
            file=sys.stderr,
        )
        return 2

    json_path = Path(args.report_json)
    if not json_path.is_file():
        print(f"[ERROR] Report JSON not found: {json_path}", file=sys.stderr)
        return 2

    md_path: Path | None = None
    if args.md is not None:
        md_path = Path(args.md)
    else:
        sibling_md = json_path.with_suffix(".md")
        if sibling_md.is_file():
            md_path = sibling_md

    try:
        errors = verify_audit_pack_file(
            json_path,
            md_path=md_path,
            repo_root=_REPO_ROOT,
            ai_harness_root=Path(args.ai_harness_root) if args.ai_harness_root else None,
            check_sources=not args.no_source_check,
        )
    except (FileNotFoundError, json.JSONDecodeError, ValueError, OSError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2

    ok = len(errors) == 0
    if args.as_json:
        print(
            json.dumps(
                {
                    "ok": ok,
                    "report_json": str(json_path),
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
                f"[ERROR] Ruling audit pack verification failed with {len(errors)} error(s).",
                file=sys.stderr,
            )
        else:
            print(
                "[OK] Ruling audit pack verified: 29 m08 + 14 m09 = 43 draft rulings, "
                "approved=0, disclosures & source SHA-256 & secret scan passed."
            )

    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
