#!/usr/bin/env python3
"""Build reports/ruling-audit-pack.json and reports/ruling-audit-pack.md from read-only rulings."""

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
from kevh.rulings.audit_pack import write_ruling_audit_pack  # noqa: E402


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="build_ruling_audit_pack.py",
        description="Parse read-only m08/m09 draft rulings and generate Uria audit pack.",
    )
    parser.add_argument(
        "--json-out",
        default=str(_REPO_ROOT / "reports" / "ruling-audit-pack.json"),
        help="Output JSON path (default: reports/ruling-audit-pack.json).",
    )
    parser.add_argument(
        "--md-out",
        default=str(_REPO_ROOT / "reports" / "ruling-audit-pack.md"),
        help="Output Markdown path (default: reports/ruling-audit-pack.md).",
    )
    parser.add_argument(
        "--ai-harness-root",
        default=None,
        help="Optional override path for read-only ai-harness root.",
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
        help="Emit summary JSON to stdout.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.public:
        reason = "private-only: ruling audit pack build requires private ai-harness m08/m09 draft rulings."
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
            "[ERROR] Private-only ruling audit pack build cannot run in forced public mode "
            "(KEV_HARNESS_PRIVATE_DIR=''); pass --public to skip explicitly.",
            file=sys.stderr,
        )
        return 2

    try:
        json_path, md_path, report = write_ruling_audit_pack(
            repo_root=_REPO_ROOT,
            ai_harness_root=Path(args.ai_harness_root) if args.ai_harness_root else None,
            json_out=Path(args.json_out),
            md_out=Path(args.md_out),
            strict=True,
        )
    except (FileNotFoundError, KeyError, ValueError, OSError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    disclosures = report["disclosures"]
    if args.as_json:
        print(
            json.dumps(
                {
                    "ok": True,
                    "json_out": str(json_path),
                    "md_out": str(md_path),
                    "disclosures": disclosures,
                },
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
        )
    else:
        print(
            f"[OK] Built ruling audit pack: m08={disclosures['m08_count']}, "
            f"m09={disclosures['m09_count']}, draft={disclosures['draft_count']}, "
            f"approved={disclosures['approved_count']}, "
            f"last_pull={disclosures['harness_last_pull']} ({disclosures['freshness_status']}), "
            f"gas_docs_path={disclosures['gas_docs_path_status']} -> "
            f"{json_path.name}, {md_path.name}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
