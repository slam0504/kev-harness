#!/usr/bin/env python3
"""Verify L2 baseline benchmark JSON report against Contract 3 and 11 L1 nodes.

Exit codes: 0 = pass, 1 = verification failure, 2 = usage/input error.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Sequence

_REPO_ROOT = Path(__file__).resolve().parents[1]
_SRC_DIR = _REPO_ROOT / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from kevh import overlay, registry  # noqa: E402
from kevh.l2.verifier import verify_l2_report_dict  # noqa: E402

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _count_jsonl_lines(path: Path) -> int:
    return sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.strip())


def _resolve_read_cli_path(raw: str) -> Path:
    cand = Path(raw).expanduser()
    if cand.is_file():
        return cand.resolve()
    if not cand.is_absolute() and ".." not in cand.parts:
        try:
            ov = overlay.resolve_data_path(cand.as_posix(), repo_root=_REPO_ROOT)
        except ValueError:
            ov = None
        if ov is not None and ov.is_file():
            return ov
    return cand if cand.is_absolute() else (_REPO_ROOT / cand)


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

    report_path = _resolve_read_cli_path(args.report_json)
    if not report_path.is_file():
        print(f"[ERROR] Report file not found: {report_path}", file=sys.stderr)
        return 2

    try:
        raw_text = report_path.read_text(encoding="utf-8")
        report_data = json.loads(raw_text)
        if not isinstance(report_data, dict):
            raise ValueError("Report JSON root must be an object.")

        if args.golden is not None:
            golden_path = _resolve_read_cli_path(args.golden)
            if not golden_path.is_file():
                raise FileNotFoundError(f"Golden JSONL not found: {golden_path}")
        else:
            golden_path = overlay.resolve_data_path("data/golden/all.jsonl", repo_root=_REPO_ROOT)
            if not golden_path.is_file() and not overlay.is_private_mode(_REPO_ROOT):
                public_golden = _REPO_ROOT / "data" / "public" / "all.jsonl"
                if public_golden.is_file():
                    golden_path = public_golden
            if not golden_path.is_file():
                raise FileNotFoundError(
                    "Golden JSONL not found at data/golden/all.jsonl or data/public/all.jsonl."
                )

        expected_n = _count_jsonl_lines(golden_path)
        if expected_n <= 0:
            raise ValueError(f"Golden JSONL contains no non-empty rows: {golden_path}")
        actual_sha256 = hashlib.sha256(golden_path.read_bytes()).hexdigest()

        expected_l1_nodes = [str(node["id"]) for node in registry.l1_nodes()]
    except (FileNotFoundError, ValueError, OSError, json.JSONDecodeError) as exc:
        print(f"[ERROR] Cannot load inputs: {exc}", file=sys.stderr)
        return 2

    pre_errors: list[str] = []
    if args.expected_sha256 is not None:
        if not _SHA256_RE.fullmatch(args.expected_sha256):
            pre_errors.append(
                f"--expected-sha256 must be a 64-char lowercase hex SHA-256, got {args.expected_sha256!r}."
            )
        elif args.expected_sha256 != actual_sha256:
            pre_errors.append(
                f"--expected-sha256 ({args.expected_sha256}) != actual golden file SHA-256 ({actual_sha256})."
            )

    errors = pre_errors + verify_l2_report_dict(
        report_data,
        expected_n=expected_n,
        expected_l1_nodes=expected_l1_nodes,
        expected_input_sha256=actual_sha256,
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
