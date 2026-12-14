#!/usr/bin/env python3
"""Public boundary checker for kevh (forbidden paths and forbidden terms)."""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import Any, Pattern, Sequence

_REPO_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_CONFIG_REL = Path("config") / "public_boundary.json"
_BINARY_SNIFF_BYTES = 8192


@dataclass(frozen=True)
class BoundaryConfig:
    """Loaded public boundary configuration."""

    config_path: Path
    forbidden_path_globs: tuple[str, ...]
    forbidden_terms: tuple[str, ...]
    term_scan_exclude_paths: frozenset[str]


@dataclass(frozen=True)
class BoundaryViolation:
    """Single public boundary violation."""

    kind: str
    path: str
    line: int | None
    rule: str
    reason: str


def _normalize_config_rel_posix(raw_path: str) -> str:
    """Normalize a config pattern or exclude entry into POSIX relative form."""
    cleaned = raw_path.replace("\\", "/").strip()
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned


def _glob_to_regex(pattern: str) -> Pattern[str]:
    """Compile a POSIX glob pattern supporting '*', '**', and '?' into a regex."""
    norm = _normalize_config_rel_posix(pattern)
    parts: list[str] = ["^"]
    idx = 0
    length = len(norm)
    while idx < length:
        ch = norm[idx]
        if ch == "*":
            if idx + 1 < length and norm[idx + 1] == "*":
                if idx + 2 < length and norm[idx + 2] == "/":
                    parts.append("(?:.*/)?")
                    idx += 3
                else:
                    parts.append(".*")
                    idx += 2
            else:
                parts.append("[^/]*")
                idx += 1
        elif ch == "?":
            parts.append("[^/]")
            idx += 1
        else:
            parts.append(re.escape(ch))
            idx += 1
    parts.append("$")
    return re.compile("".join(parts))


def resolve_config_path(repo_root: Path, config_arg: str | None) -> Path:
    """Resolve the public_boundary.json path."""
    if config_arg is not None:
        return Path(config_arg).expanduser().resolve()
    repo_cfg = (repo_root / _DEFAULT_CONFIG_REL).resolve()
    if repo_cfg.is_file():
        return repo_cfg
    fallback_cfg = (_REPO_ROOT / _DEFAULT_CONFIG_REL).resolve()
    if fallback_cfg.is_file():
        return fallback_cfg
    return repo_cfg


def load_boundary_config(config_path: Path) -> BoundaryConfig:
    """Load and validate public_boundary.json."""
    resolved = config_path.expanduser().resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"Public boundary config not found: {resolved}")

    data = json.loads(resolved.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Public boundary config must be a JSON object: {resolved}")

    def _read_str_list(key: str) -> list[str]:
        val = data.get(key)
        if not isinstance(val, list) or not all(isinstance(item, str) and item for item in val):
            raise ValueError(f"Config key {key!r} must be a list of non-empty strings.")
        return list(val)

    globs = tuple(_read_str_list("forbidden_path_globs"))
    terms = tuple(_read_str_list("forbidden_terms"))
    excludes_raw = data.get("term_scan_exclude_paths", [])
    if not isinstance(excludes_raw, list) or not all(
        isinstance(item, str) and item for item in excludes_raw
    ):
        raise ValueError("Config key 'term_scan_exclude_paths' must be a list of non-empty strings.")

    excludes = frozenset(_normalize_config_rel_posix(item) for item in excludes_raw)
    return BoundaryConfig(
        config_path=resolved,
        forbidden_path_globs=globs,
        forbidden_terms=terms,
        term_scan_exclude_paths=excludes,
    )


def _collect_git_tracked_paths(repo_root: Path) -> list[str]:
    proc = subprocess.run(
        ["git", "-C", str(repo_root), "ls-files", "-z"],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        stderr = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"git ls-files failed for {repo_root}: {stderr or f'exit {proc.returncode}'}")

    # Preserve exact raw filenames from git ls-files -z (never strip whitespace or rewrite '\').
    entries = [
        chunk.decode("utf-8", errors="surrogateescape")
        for chunk in proc.stdout.split(b"\x00")
        if chunk
    ]
    return sorted(set(entries))


def _collect_explicit_paths(repo_root: Path, raw_paths: Sequence[str]) -> list[str]:
    collected: set[str] = set()
    for raw in raw_paths:
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            candidate = repo_root / candidate
        resolved = candidate.resolve()
        if not resolved.exists():
            raise FileNotFoundError(f"Target path does not exist: {raw}")

        if resolved.is_file():
            try:
                rel = resolved.relative_to(repo_root).as_posix()
            except ValueError as exc:
                raise ValueError(
                    f"Target path {raw!r} resolves outside --repo-root ({repo_root}): {resolved}"
                ) from exc
            collected.add(rel)
            continue

        if resolved.is_dir():
            for dirpath, dirnames, filenames in os.walk(resolved):
                dirnames[:] = sorted(d for d in dirnames if d != ".git")
                for filename in sorted(filenames):
                    file_path = (Path(dirpath) / filename).resolve()
                    try:
                        rel = file_path.relative_to(repo_root).as_posix()
                    except ValueError as exc:
                        raise ValueError(
                            f"Target file {file_path} resolves outside --repo-root ({repo_root})"
                        ) from exc
                    collected.add(rel)
            continue

        raise ValueError(f"Target path is neither file nor directory: {raw}")

    return sorted(collected)


def _is_binary_bytes(raw: bytes) -> bool:
    return b"\x00" in raw[:_BINARY_SNIFF_BYTES]


def scan_boundary(
    repo_root: Path,
    config: BoundaryConfig,
    *,
    paths: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Scan either git-tracked files or explicit paths against public boundary rules."""
    resolved_root = repo_root.expanduser().resolve()
    if not resolved_root.is_dir():
        raise FileNotFoundError(f"Repository root directory does not exist: {resolved_root}")

    rel_paths = (
        _collect_explicit_paths(resolved_root, paths)
        if paths is not None
        else _collect_git_tracked_paths(resolved_root)
    )

    compiled_globs = [(glob_pat, _glob_to_regex(glob_pat)) for glob_pat in config.forbidden_path_globs]
    violations: list[BoundaryViolation] = []

    for rel in rel_paths:
        for glob_pat, regex in compiled_globs:
            if regex.match(rel):
                violations.append(
                    BoundaryViolation(
                        kind="forbidden_path",
                        path=rel,
                        line=None,
                        rule=glob_pat,
                        reason=f"matched forbidden path glob '{glob_pat}'",
                    )
                )

        if rel in config.term_scan_exclude_paths:
            continue

        abs_file = resolved_root / rel
        if not abs_file.is_file():
            continue

        raw_bytes = abs_file.read_bytes()
        if _is_binary_bytes(raw_bytes):
            continue

        text = raw_bytes.decode("utf-8", errors="replace")
        for line_no, line_text in enumerate(text.splitlines(), start=1):
            for term in config.forbidden_terms:
                if term in line_text:
                    violations.append(
                        BoundaryViolation(
                            kind="forbidden_term",
                            path=rel,
                            line=line_no,
                            rule=term,
                            reason=f"matched forbidden term '{term}'",
                        )
                    )

    return {
        "ok": len(violations) == 0,
        "repo_root": str(resolved_root),
        "config": str(config.config_path),
        "files_scanned": len(rel_paths),
        "violations_count": len(violations),
        "violations": [asdict(item) for item in violations],
    }


def run_self_test(config: BoundaryConfig) -> dict[str, Any]:
    """Verify pass on clean public files and block on forbidden path/term fixtures."""
    sample_term = config.forbidden_terms[0] if config.forbidden_terms else "gas-modules-private"
    sample_exclude = (
        next(iter(sorted(config.term_scan_exclude_paths)))
        if config.term_scan_exclude_paths
        else "config/public_boundary.json"
    )

    checks: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_root = Path(tmpdir).resolve()

        # 1. Clean public synthetic files -> must pass.
        clean_dir = tmp_root / "clean"
        (clean_dir / "src" / "kevh").mkdir(parents=True)
        (clean_dir / "README.md").write_text("# Public Harness\n", encoding="utf-8")
        (clean_dir / "src" / "kevh" / "sample.py").write_text(
            "def ping() -> str:\n    return 'ok'\n", encoding="utf-8"
        )
        clean_report = scan_boundary(clean_dir, config, paths=["."])
        if not clean_report["ok"] or clean_report["violations_count"] != 0:
            raise AssertionError(f"Self-test clean case failed: {clean_report}")
        checks.append({"name": "clean_public_files", "ok": True, "files_scanned": clean_report["files_scanned"]})

        # 2. Forbidden paths -> must be blocked.
        bad_path_dir = tmp_root / "bad_path"
        (bad_path_dir / "data" / "golden").mkdir(parents=True)
        (bad_path_dir / "config").mkdir(parents=True)
        (bad_path_dir / "data" / "golden" / "GAS-08.jsonl").write_text('{"id": "1"}\n', encoding="utf-8")
        (bad_path_dir / "config" / "roots.local.json").write_text("{}\n", encoding="utf-8")
        bad_path_report = scan_boundary(bad_path_dir, config, paths=["."])
        if bad_path_report["ok"]:
            raise AssertionError("Self-test forbidden_path case unexpectedly passed.")
        flagged_paths = {v["path"] for v in bad_path_report["violations"] if v["kind"] == "forbidden_path"}
        expected_paths = {"data/golden/GAS-08.jsonl", "config/roots.local.json"}
        if not expected_paths.issubset(flagged_paths):
            raise AssertionError(
                f"Self-test forbidden_path missing expected paths {expected_paths}: {bad_path_report}"
            )
        checks.append({"name": "forbidden_paths_blocked", "ok": True, "violations": bad_path_report["violations_count"]})

        # 3. Forbidden term -> must be blocked with exact line number.
        bad_term_dir = tmp_root / "bad_term"
        (bad_term_dir / "docs").mkdir(parents=True)
        (bad_term_dir / "docs" / "leak.md").write_text(
            f"line 1 ok\nline 2 leaks {sample_term} here\n", encoding="utf-8"
        )
        bad_term_report = scan_boundary(bad_term_dir, config, paths=["."])
        if bad_term_report["ok"]:
            raise AssertionError("Self-test forbidden_term case unexpectedly passed.")
        term_hits = [
            v
            for v in bad_term_report["violations"]
            if v["kind"] == "forbidden_term" and v["path"] == "docs/leak.md" and v["line"] == 2
        ]
        if not term_hits:
            raise AssertionError(f"Self-test forbidden_term missing line 2 hit: {bad_term_report}")
        checks.append({"name": "forbidden_terms_blocked", "ok": True, "violations": bad_term_report["violations_count"]})

        # 4. Excluded path -> term inside excluded file must not raise forbidden_term.
        excl_dir = tmp_root / "excluded"
        excl_file = excl_dir / sample_exclude
        excl_file.parent.mkdir(parents=True, exist_ok=True)
        excl_file.write_text(f'{{"term": "{sample_term}"}}\n', encoding="utf-8")
        excl_report = scan_boundary(excl_dir, config, paths=["."])
        if not excl_report["ok"]:
            raise AssertionError(f"Self-test term_scan_exclude_paths failed: {excl_report}")
        checks.append({"name": "term_scan_exclude_paths", "ok": True})

    return {
        "ok": True,
        "self_test": True,
        "checks_passed": len(checks),
        "checks": checks,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="check_public_boundary.py",
        description="Check repository files for forbidden private paths and forbidden terms.",
    )
    parser.add_argument(
        "--repo-root",
        default=None,
        help="Repository root directory (defaults to script parent's parent).",
    )
    parser.add_argument(
        "--config",
        default=None,
        help="Path to public_boundary.json (defaults to <repo-root>/config/public_boundary.json).",
    )
    parser.add_argument(
        "--paths",
        nargs="+",
        default=None,
        help="Explicit files or directories to scan instead of git ls-files.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON output.",
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Run built-in synthetic pass/fail verification in a temporary directory.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    repo_root = (
        Path(args.repo_root).expanduser().resolve()
        if args.repo_root is not None
        else _REPO_ROOT
    )

    try:
        config_path = resolve_config_path(repo_root, args.config)
        config = load_boundary_config(config_path)
    except (FileNotFoundError, ValueError, json.JSONDecodeError, OSError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2

    if args.self_test:
        try:
            report = run_self_test(config)
        except (AssertionError, OSError, ValueError) as exc:
            if args.as_json:
                print(json.dumps({"ok": False, "self_test": True, "error": str(exc)}, ensure_ascii=False, indent=2))
            else:
                print(f"[FAIL] Self-test failed: {exc}", file=sys.stderr)
            return 1

        if args.as_json:
            print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
        else:
            print(f"OK: self-test passed ({report['checks_passed']} checks).")
        return 0

    try:
        report = scan_boundary(repo_root, config, paths=args.paths)
    except (FileNotFoundError, ValueError, RuntimeError, OSError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2

    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        violations = report["violations"]
        if violations:
            for item in violations:
                loc = f"{item['path']}:{item['line']}" if item["line"] is not None else item["path"]
                print(f"[FAIL] {item['kind']} {loc} - {item['reason']}", file=sys.stderr)
            print(
                f"[ERROR] Public boundary check failed: {len(violations)} violation(s) "
                f"across {report['files_scanned']} file(s).",
                file=sys.stderr,
            )
        else:
            print(
                f"OK: public boundary check passed "
                f"(0 violations across {report['files_scanned']} file(s))."
            )

    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
