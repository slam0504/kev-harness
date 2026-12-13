#!/usr/bin/env python3
"""Import human-reviewed audit CSV, validate labels, and compute Cohen's kappa (A3)."""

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

from kevh import redline, secrets  # noqa: E402
from kevh.audit import AuditSecurityError, AuditValidationError, import_audit_csv  # noqa: E402


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="import_human_audit.py",
        description="Validate reviewed audit CSV and report agreement & Cohen's kappa.",
    )
    parser.add_argument("audit_csv", help="Path to filled human audit CSV file.")
    parser.add_argument(
        "--dataset",
        default=None,
        help="Optional golden JSONL reference dataset (defaults to data/golden/all.jsonl).",
    )
    parser.add_argument(
        "--output-json",
        default=None,
        help="Optional path to write JSON summary report.",
    )
    parser.add_argument(
        "--require-complete",
        action="store_true",
        help="Fail if any row has an empty reviewer_label.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Output machine-readable JSON to stdout.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    dataset_path = Path(args.dataset) if args.dataset is not None else (_REPO_ROOT / "data" / "golden" / "all.jsonl")

    try:
        report = import_audit_csv(
            args.audit_csv,
            dataset_path=dataset_path,
            require_complete=args.require_complete,
        )
        rendered_json = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
        findings = secrets.scan_text(
            rendered_json,
            patterns=secrets.load_patterns(),
            file_path="import_human_audit.json",
            allowed_url_prefixes=(),
        )
        if findings:
            raise AuditSecurityError(
                f"Secret/policy violation in audit summary output: {findings[0]['rule_id']}"
            )
        if args.output_json is not None:
            out_path = Path(args.output_json)
            if not out_path.is_absolute():
                out_path = _REPO_ROOT / out_path
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(rendered_json + "\n", encoding="utf-8")
    except (
        FileNotFoundError,
        ValueError,
        OSError,
        json.JSONDecodeError,
        redline.RedlineViolation,
        AuditValidationError,
        AuditSecurityError,
    ) as exc:
        print(f"[ERROR] Failed to import human audit CSV: {exc}", file=sys.stderr)
        return 2

    if args.as_json:
        print(rendered_json)
    else:
        overall = report["overall"]
        raw_str = (
            f"{overall['raw_agreement']:.4f}"
            if overall["raw_agreement"] is not None
            else "null"
        )
        kappa_str = (
            f"{overall['cohens_kappa']:.4f}"
            if overall["cohens_kappa"] is not None
            else "null"
        )
        print(
            f"[OK] Imported audit CSV: total={report['total_rows']}, "
            f"reviewed={report['reviewed_count']}, unreviewed={report['unreviewed_count']}, "
            f"raw_agreement={raw_str}, cohens_kappa={kappa_str} ({overall['kappa_status']})"
        )
        for nid, stats in report["per_node"].items():
            n_raw = f"{stats['raw_agreement']:.4f}" if stats["raw_agreement"] is not None else "null"
            n_kap = f"{stats['cohens_kappa']:.4f}" if stats["cohens_kappa"] is not None else "null"
            print(
                f"  - {nid}: reviewed={stats['reviewed_count']}/{stats['total_rows']}, "
                f"raw={n_raw}, kappa={n_kap} ({stats['kappa_status']})"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
