#!/usr/bin/env python3
"""Plugin-style specification verification CLI (Python 3.9+ stdlib)."""

from __future__ import annotations

import argparse
import inspect
import json
from pathlib import Path
import sys
from typing import Any, Sequence

_REPO_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS_DIR = _REPO_ROOT / "scripts"
_SRC_DIR = _REPO_ROOT / "src"

for _extra_dir in (str(_SCRIPTS_DIR), str(_SRC_DIR)):
    if _extra_dir not in sys.path:
        sys.path.insert(0, _extra_dir)

from kevh import overlay, registry  # noqa: E402
from spec_checks import _common  # noqa: E402


def _resolve_repo_root() -> Path:
    try:
        return registry.find_repo_root()
    except FileNotFoundError:
        return _REPO_ROOT


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="verify_specs.py",
        description="Verify specification documents against repo aliases, node registry, and security gates.",
    )
    parser.add_argument(
        "--spec",
        default="all",
        help=(
            "Specification checker name (e.g. workflow-rag), or 'all' (default) "
            "to run all active checkers."
        ),
    )
    parser.add_argument(
        "--doc",
        default=None,
        help="Optional Markdown spec path override (useful for fixture tests; single --spec only).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON output.",
    )
    return parser


def _load_checker(spec_name: str, *, repo_root: Path | None = None) -> Any:
    return _common.load_spec_checker(spec_name, repo_root=repo_root)


def _invoke_check(
    check_fn: Any,
    *,
    doc_path: Path | None,
    repo_root: Path,
) -> dict[str, Any]:
    sig = inspect.signature(check_fn)
    params = sig.parameters
    accepts_kwargs = any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
    )
    effective_doc_path = doc_path
    if effective_doc_path is None:
        mod = sys.modules.get(getattr(check_fn, "__module__", ""))
        default_doc_rel = getattr(mod, "DEFAULT_DOC_REL", None) if mod is not None else None
        if isinstance(default_doc_rel, (str, Path)):
            rel_obj = Path(default_doc_rel)
            if rel_obj.is_absolute():
                effective_doc_path = rel_obj
            else:
                resolved_doc = overlay.resolve_data_path(rel_obj, repo_root=repo_root)
                if resolved_doc.is_file():
                    effective_doc_path = resolved_doc

    kwargs: dict[str, Any] = {"doc_path": effective_doc_path}
    if "repo_root" in params or accepts_kwargs:
        kwargs["repo_root"] = repo_root
    result = check_fn(**kwargs)
    if not isinstance(result, dict):
        raise ValueError(f"Spec checker must return dict, got {type(result).__name__}")
    return result


def _print_single_human_result(spec_name: str, result: dict[str, Any]) -> None:
    ok = bool(result.get("ok"))
    errors = list(result.get("errors") or ())
    if ok:
        print(
            f"[OK] Spec '{spec_name}' passed "
            f"({result.get('refs_checked', 0)} ref(s), "
            f"{result.get('nodes_checked', 0)} node(s))."
        )
    else:
        for err in errors:
            print(f"[FAIL] {err}", file=sys.stderr)
        print(
            f"[ERROR] Spec '{spec_name}' failed with {len(errors)} error(s).",
            file=sys.stderr,
        )


def _run_all_specs(*, repo_root: Path, as_json: bool) -> int:
    private_active = overlay.is_private_mode(repo_root)
    descriptors = _common.discover_spec_checkers(repo_root=repo_root)
    results: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    all_ok = True

    for desc in descriptors:
        if not desc.available:
            reason = "private-only" if (desc.private_only and not private_active) else "unavailable"
            skipped.append({"spec": desc.name, "reason": reason})
            if not as_json:
                print(f"[SKIP] {desc.name} ({reason})")
            continue

        try:
            check_fn = _load_checker(desc.name, repo_root=repo_root)
            result = _invoke_check(check_fn, doc_path=None, repo_root=repo_root)
        except (ValueError, LookupError, ImportError, FileNotFoundError, OSError) as exc:
            print(f"[ERROR] Spec '{desc.name}': {exc}", file=sys.stderr)
            return 2

        results.append(result)
        if not bool(result.get("ok")):
            all_ok = False
        if not as_json:
            _print_single_human_result(desc.name, result)

    if as_json:
        print(
            json.dumps(
                {
                    "ok": all_ok,
                    "spec": "all",
                    "private_mode": private_active,
                    "results": results,
                    "skipped": skipped,
                },
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
        )

    return 0 if all_ok else 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    repo_root = _resolve_repo_root()

    if args.spec == "all":
        if args.doc is not None:
            print("[ERROR] --doc cannot be used with --spec all.", file=sys.stderr)
            return 2
        return _run_all_specs(repo_root=repo_root, as_json=args.as_json)

    try:
        check_fn = _load_checker(args.spec, repo_root=repo_root)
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
        result = _invoke_check(check_fn, doc_path=doc_override, repo_root=repo_root)
    except (FileNotFoundError, ValueError, OSError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2

    ok = bool(result.get("ok"))
    if args.as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        _print_single_human_result(args.spec, result)

    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
