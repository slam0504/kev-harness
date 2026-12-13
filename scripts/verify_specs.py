#!/usr/bin/env python3
"""Plugin-style specification verification CLI (Python 3.9+ stdlib)."""

from __future__ import annotations

import argparse
import importlib
import json
from pathlib import Path
import re
import sys
from typing import Any, Sequence

_REPO_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS_DIR = _REPO_ROOT / "scripts"
_SRC_DIR = _REPO_ROOT / "src"

for _extra_dir in (str(_SCRIPTS_DIR), str(_SRC_DIR)):
    if _extra_dir not in sys.path:
        sys.path.insert(0, _extra_dir)

_SPEC_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="verify_specs.py",
        description="Verify specification documents against repo aliases, node registry, and security gates.",
    )
    parser.add_argument(
        "--spec",
        required=True,
        help="Specification checker name (e.g. workflow-rag -> spec_checks/workflow_rag.py).",
    )
    parser.add_argument(
        "--doc",
        default=None,
        help="Optional Markdown spec path override (useful for fixture tests).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON output.",
    )
    return parser


def _load_checker(spec_name: str) -> Any:
    if not _SPEC_NAME_RE.match(spec_name):
        raise ValueError(f"Invalid --spec name: {spec_name!r}")
    module_short = spec_name.replace("-", "_")
    if module_short.startswith("_"):
        raise ValueError(f"Invalid --spec name: {spec_name!r}")
    module_path = _SCRIPTS_DIR / "spec_checks" / f"{module_short}.py"
    if not module_path.is_file():
        raise LookupError(
            f"Unknown spec checker {spec_name!r} (expected {module_path.relative_to(_REPO_ROOT)})"
        )
    mod = importlib.import_module(f"spec_checks.{module_short}")
    check_fn = getattr(mod, "check", None)
    if not callable(check_fn):
        raise LookupError(f"Spec checker module 'spec_checks.{module_short}' lacks callable check()")
    return check_fn


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        check_fn = _load_checker(args.spec)
    except (ValueError, LookupError, ImportError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2

    doc_override: Path | None = None
    if args.doc is not None:
        doc_override = Path(args.doc)
        if not doc_override.is_file():
            print(f"[ERROR] Spec document not found: {args.doc}", file=sys.stderr)
            return 2

    try:
        result = check_fn(doc_path=doc_override)
    except (FileNotFoundError, ValueError, OSError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2

    ok = bool(result.get("ok"))
    errors = list(result.get("errors") or ())

    if args.as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        if ok:
            print(
                f"[OK] Spec '{args.spec}' passed "
                f"({result.get('refs_checked', 0)} ref(s), "
                f"{result.get('nodes_checked', 0)} node(s))."
            )
        else:
            for err in errors:
                print(f"[FAIL] {err}", file=sys.stderr)
            print(
                f"[ERROR] Spec '{args.spec}' failed with {len(errors)} error(s).",
                file=sys.stderr,
            )

    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
