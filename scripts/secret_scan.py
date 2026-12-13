#!/usr/bin/env python3
"""CLI secret, PII, URL, local-path, and forbidden-term scanner (Python 3.9+ stdlib)."""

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

from kevh import secrets as kevh_secrets  # noqa: E402


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="secret_scan.py",
        description="Scan files for secrets, tokens, PII, URLs, local paths, and forbidden terms.",
    )
    parser.add_argument(
        "--root",
        required=True,
        help="Directory or file to scan.",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        help="Comma-separated directory/file names or relative paths to exclude (repeatable).",
    )
    parser.add_argument(
        "--patterns",
        default=None,
        help="Optional path to patterns file (defaults to config/secret_patterns.txt).",
    )
    parser.add_argument(
        "--url-allowlist",
        default=None,
        help="Optional JSON file mapping relative file paths (or '*') to allowed URL prefixes.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON output.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    root_arg = Path(args.root)
    if not root_arg.exists():
        print(f"[ERROR] Scan root does not exist: {args.root}", file=sys.stderr)
        return 2

    patterns_path = (
        Path(args.patterns)
        if args.patterns is not None
        else (_REPO_ROOT / "config" / "secret_patterns.txt")
    )

    try:
        allowlist = (
            kevh_secrets.load_url_allowlist(args.url_allowlist)
            if args.url_allowlist is not None
            else None
        )
        report = kevh_secrets.scan_directory_report(
            root_arg,
            patterns_path=patterns_path,
            exclude=args.exclude,
            url_allowlist=allowlist,
        )
    except (FileNotFoundError, ValueError, json.JSONDecodeError, OSError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2

    findings = report["findings"]
    if args.as_json:
        payload = {
            "root": args.root,
            "ok": report["ok"],
            "files_scanned": report["files_scanned"],
            "findings_count": len(findings),
            "findings": findings,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        if findings:
            for item in findings:
                print(
                    f"[FAIL] {item['rule_id']} {item['file']}:{item['line']} "
                    f"({item['redacted']})",
                    file=sys.stderr,
                )
            print(
                f"[ERROR] Secret scan failed: {len(findings)} finding(s) across "
                f"{report['files_scanned']} file(s).",
                file=sys.stderr,
            )
        else:
            print(
                f"[OK] Secret scan passed: 0 findings across "
                f"{report['files_scanned']} file(s)."
            )

    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
