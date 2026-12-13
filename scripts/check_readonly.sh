#!/usr/bin/env bash
# Readonly snapshot & comparison guard for kevh (Bash 3.2 + Python 3.9+ stdlib).
#
# Usage:
#   scripts/check_readonly.sh snapshot <out.json> [--force] [--repos-json <json>]
#   scripts/check_readonly.sh compare  <baseline.json> [--repos-json <json>]
#
# Exit codes:
#   0  Success / no differences
#   1  Differences detected, overwrite refused, or readonly check failed
#   2  Usage error, missing baseline, or invalid configuration

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/_lib.sh
source "${SCRIPT_DIR}/_lib.sh"

usage() {
  cat >&2 <<'EOF'
Usage:
  scripts/check_readonly.sh snapshot <out.json> [--force] [--repos-json <json>]
  scripts/check_readonly.sh compare <baseline.json> [--repos-json <json>]
EOF
}

if [ "$#" -lt 1 ]; then
  usage
  kevh_die 2 "Missing subcommand: expected 'snapshot' or 'compare'."
fi

SUBCMD="$1"
shift

case "$SUBCMD" in
  snapshot|compare) ;;
  -h|--help)
    usage
    exit 0
    ;;
  *)
    usage
    kevh_die 2 "Unknown subcommand: ${SUBCMD}"
    ;;
esac

TARGET_FILE=""
FORCE_FLAG="0"
REPOS_JSON=""

while [ "$#" -gt 0 ]; do
  case "$1" in
    --force)
      if [ "$SUBCMD" != "snapshot" ]; then
        usage
        kevh_die 2 "--force is only valid with the 'snapshot' subcommand."
      fi
      FORCE_FLAG="1"
      shift
      ;;
    --repos-json)
      if [ "$#" -lt 2 ] || [ -z "${2:-}" ]; then
        usage
        kevh_die 2 "--repos-json requires a file path argument."
      fi
      REPOS_JSON="$2"
      shift 2
      ;;
    --repos-json=*)
      REPOS_JSON="${1#--repos-json=}"
      if [ -z "$REPOS_JSON" ]; then
        usage
        kevh_die 2 "--repos-json requires a non-empty file path argument."
      fi
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    -*)
      usage
      kevh_die 2 "Unknown option: $1"
      ;;
    *)
      if [ -n "$TARGET_FILE" ]; then
        usage
        kevh_die 2 "Unexpected extra positional argument: $1"
      fi
      TARGET_FILE="$1"
      shift
      ;;
  esac
done

if [ -z "$TARGET_FILE" ]; then
  usage
  kevh_die 2 "Missing required path argument for '${SUBCMD}'."
fi

REPO_ROOT="$(kevh_repo_root)"
PY_BIN="$(_kevh_python)"

"$PY_BIN" - "$SUBCMD" "$TARGET_FILE" "$FORCE_FLAG" "$REPOS_JSON" "$REPO_ROOT" <<'PY'
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any

DEFAULT_READONLY_ALIASES = (
    "ai-harness",
    "gas-modules-private",
    "rag-harness",
    "workflow",
)
SCHEMA_VERSION = 2


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def hash_entry(path: Path) -> str:
    if path.is_symlink():
        target = os.readlink(path)
        return "SYMLINK:" + sha256_bytes(target.encode("utf-8", errors="surrogateescape"))
    if not path.exists():
        return "DELETED"
    return sha256_file(path)


def collect_dir_file_hashes(repo_root: Path, start_dir: Path) -> dict[str, str]:
    """Recursively hash all files under start_dir (excluding .git); never emits 'DIR'."""
    hashes: dict[str, str] = {}
    found_any = False
    for dirpath, dirnames, filenames in os.walk(start_dir, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d != ".git")
        current = Path(dirpath)
        for name in sorted(filenames):
            if name == ".git":
                continue
            full = current / name
            rel = full.relative_to(repo_root).as_posix()
            hashes[rel] = hash_entry(full)
            found_any = True
    if not found_any and start_dir != repo_root:
        rel_dir = start_dir.relative_to(repo_root).as_posix().rstrip("/") + "/"
        hashes[rel_dir] = "EMPTY_DIR"
    return hashes


def is_git_repo_root(repo_path: Path) -> bool:
    """Return True only when repo_path itself is the root of a Git work tree."""
    if not (repo_path / ".git").exists():
        return False
    res_inside = subprocess.run(
        ["git", "-C", str(repo_path), "rev-parse", "--is-inside-work-tree"],
        capture_output=True,
        text=True,
        check=False,
    )
    if res_inside.returncode != 0 or res_inside.stdout.strip() != "true":
        return False
    res_top = subprocess.run(
        ["git", "-C", str(repo_path), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        check=False,
    )
    if res_top.returncode != 0:
        return False
    return Path(res_top.stdout.strip()).resolve() == repo_path.resolve()


def parse_porcelain_z(raw_z: bytes) -> list[str]:
    """Parse `git status --porcelain=v1 -uall -z` into a deduplicated list of repo-relative paths."""
    tokens = raw_z.split(b"\x00")
    paths: list[str] = []
    seen: set[str] = set()
    idx = 0
    while idx < len(tokens):
        entry = tokens[idx]
        idx += 1
        if not entry:
            continue
        if len(entry) < 4:
            continue
        status = entry[:2].decode("utf-8", errors="replace")
        rel_path = entry[3:].decode("utf-8", errors="surrogateescape")
        if rel_path not in seen:
            seen.add(rel_path)
            paths.append(rel_path)
        if status[0] in ("R", "C") and idx < len(tokens) and tokens[idx]:
            orig_path = tokens[idx].decode("utf-8", errors="surrogateescape")
            idx += 1
            if orig_path not in seen:
                seen.add(orig_path)
                paths.append(orig_path)
    return paths


def snapshot_repo(repo_path: Path) -> dict[str, Any]:
    if not repo_path.is_dir():
        raise FileNotFoundError(f"Repository directory not found: {repo_path}")

    if not is_git_repo_root(repo_path):
        return {
            "file_hashes": dict(sorted(collect_dir_file_hashes(repo_path, repo_path).items())),
            "is_git": False,
        }

    head_proc = subprocess.run(
        ["git", "-C", str(repo_path), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    if head_proc.returncode == 0:
        head = head_proc.stdout.strip()
        diff_proc = subprocess.run(
            ["git", "-C", str(repo_path), "diff", "HEAD"],
            capture_output=True,
            check=True,
        )
        diff_head_sha256 = sha256_bytes(diff_proc.stdout)
    else:
        head = ""
        diff_head_sha256 = sha256_bytes(b"")

    porcelain_text = subprocess.run(
        ["git", "-C", str(repo_path), "status", "--porcelain=v1", "-uall"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout

    porcelain_z = subprocess.run(
        ["git", "-C", str(repo_path), "status", "--porcelain=v1", "-uall", "-z"],
        capture_output=True,
        check=True,
    ).stdout

    dirty_hashes: dict[str, str] = {}
    for raw_rel in parse_porcelain_z(porcelain_z):
        cleaned = raw_rel.rstrip("/")
        full = repo_path / cleaned
        if full.is_symlink():
            dirty_hashes[cleaned] = hash_entry(full)
        elif full.is_dir():
            expanded = collect_dir_file_hashes(repo_path, full)
            dirty_hashes.update(expanded)
        elif full.exists():
            dirty_hashes[cleaned] = hash_entry(full)
        else:
            dirty_hashes[cleaned] = "DELETED"

    return {
        "diff_head_sha256": diff_head_sha256,
        "dirty_file_hashes": dict(sorted(dirty_hashes.items())),
        "head": head,
        "is_git": True,
        "porcelain": porcelain_text,
    }


def resolve_default_repos(repo_root: Path, aliases: tuple[str, ...]) -> dict[str, Path]:
    roots_file = repo_root / "config" / "roots.json"
    if not roots_file.is_file():
        raise FileNotFoundError(f"config/roots.json not found at {roots_file}")
    roots_data = json.loads(roots_file.read_text(encoding="utf-8"))
    if not isinstance(roots_data, dict):
        raise ValueError("config/roots.json must be a JSON object.")

    resolved: dict[str, Path] = {}
    for alias in aliases:
        env_key = f"KEVH_ROOT_{alias.upper().replace('-', '_')}"
        override = os.environ.get(env_key)
        if override:
            resolved[alias] = Path(override).expanduser().resolve()
            continue
        if alias not in roots_data:
            raise ValueError(f"Alias {alias!r} missing from config/roots.json.")
        rel = roots_data[alias]
        if not isinstance(rel, str) or not rel:
            raise ValueError(f"Invalid path for alias {alias!r} in config/roots.json.")
        resolved[alias] = (repo_root / rel).resolve()
    return resolved


def load_repos_json(repos_json_arg: str) -> dict[str, Path]:
    repos_file = Path(repos_json_arg).expanduser()
    if not repos_file.is_file():
        raise FileNotFoundError(f"--repos-json file not found: {repos_json_arg}")
    data = json.loads(repos_file.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not data:
        raise ValueError("--repos-json must be a non-empty JSON object mapping alias to path.")
    resolved: dict[str, Path] = {}
    cwd = Path.cwd()
    json_dir = repos_file.resolve().parent
    for alias, raw_path in data.items():
        if not isinstance(alias, str) or not alias or not isinstance(raw_path, str) or not raw_path:
            raise ValueError(f"Invalid repo entry in --repos-json: {alias!r}: {raw_path!r}")
        p = Path(raw_path).expanduser()
        if p.is_absolute():
            resolved[alias] = p.resolve()
        elif (cwd / p).exists():
            resolved[alias] = (cwd / p).resolve()
        elif (json_dir / p).exists():
            resolved[alias] = (json_dir / p).resolve()
        else:
            resolved[alias] = (cwd / p).resolve()
    return resolved


def diff_hash_maps(expected: dict[str, Any], actual: dict[str, Any], field_name: str) -> list[str]:
    reasons: list[str] = []
    if not isinstance(expected, dict) or not isinstance(actual, dict):
        return [f"{field_name} has invalid type"]
    for key, val in expected.items():
        if val == "DIR":
            reasons.append(f"{field_name}[{key!r}] uses forbidden 'DIR' placeholder in baseline")
    for key, val in actual.items():
        if val == "DIR":
            reasons.append(f"{field_name}[{key!r}] uses forbidden 'DIR' placeholder in current state")
    exp_keys = set(expected.keys())
    act_keys = set(actual.keys())
    for added in sorted(act_keys - exp_keys):
        reasons.append(f"{field_name}: unexpected entry {added!r}")
    for removed in sorted(exp_keys - act_keys):
        reasons.append(f"{field_name}: missing entry {removed!r}")
    for common in sorted(exp_keys & act_keys):
        if expected[common] != actual[common]:
            reasons.append(
                f"{field_name}[{common!r}]: hash changed ({expected[common]} -> {actual[common]})"
            )
    return reasons


def run_snapshot(out_arg: str, force: bool, repos_json_arg: str, repo_root: Path) -> int:
    out_path = Path(out_arg)
    if out_path.exists() and not force:
        print(
            f"[ERROR] Refusing to overwrite existing snapshot file without --force: {out_arg}",
            file=sys.stderr,
        )
        return 1

    try:
        repos_map = (
            load_repos_json(repos_json_arg)
            if repos_json_arg
            else resolve_default_repos(repo_root, DEFAULT_READONLY_ALIASES)
        )
    except (FileNotFoundError, ValueError, json.JSONDecodeError, OSError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2

    repos_snapshot: dict[str, Any] = {}
    for alias in sorted(repos_map.keys()):
        try:
            repos_snapshot[alias] = snapshot_repo(repos_map[alias])
        except (FileNotFoundError, subprocess.CalledProcessError, OSError) as exc:
            print(f"[ERROR] Failed to snapshot repo {alias!r}: {exc}", file=sys.stderr)
            return 1

    payload = {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "repos": repos_snapshot,
        "schema_version": SCHEMA_VERSION,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"[OK] Wrote readonly snapshot ({len(repos_snapshot)} repos) to {out_arg}")
    return 0


def run_compare(baseline_arg: str, repos_json_arg: str, repo_root: Path) -> int:
    baseline_path = Path(baseline_arg)
    if not baseline_path.is_file():
        print(f"[ERROR] Baseline file not found: {baseline_arg}", file=sys.stderr)
        return 2

    try:
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[ERROR] Failed to read baseline JSON {baseline_arg}: {exc}", file=sys.stderr)
        return 2

    if not isinstance(baseline, dict) or baseline.get("schema_version") != SCHEMA_VERSION:
        print(
            f"[ERROR] Baseline {baseline_arg} must be a JSON object with schema_version == {SCHEMA_VERSION}.",
            file=sys.stderr,
        )
        return 2

    baseline_repos = baseline.get("repos")
    if not isinstance(baseline_repos, dict) or not baseline_repos:
        print(
            f"[ERROR] Baseline {baseline_arg} missing non-empty 'repos' mapping.",
            file=sys.stderr,
        )
        return 2

    for alias, entry in baseline_repos.items():
        if not isinstance(entry, dict) or not isinstance(entry.get("is_git"), bool):
            print(
                f"[ERROR] Baseline {baseline_arg} has malformed entry for {alias!r}.",
                file=sys.stderr,
            )
            return 2
        if entry["is_git"]:
            if not isinstance(entry.get("dirty_file_hashes"), dict) or not all(
                k in entry for k in ("head", "porcelain", "diff_head_sha256")
            ):
                print(
                    f"[ERROR] Baseline {baseline_arg} git entry for {alias!r} missing required fields.",
                    file=sys.stderr,
                )
                return 2
        else:
            if not isinstance(entry.get("file_hashes"), dict):
                print(
                    f"[ERROR] Baseline {baseline_arg} non-git entry for {alias!r} missing 'file_hashes'.",
                    file=sys.stderr,
                )
                return 2

    try:
        if repos_json_arg:
            repos_map = load_repos_json(repos_json_arg)
        else:
            aliases = tuple(sorted(set(DEFAULT_READONLY_ALIASES) | set(baseline_repos.keys())))
            repos_map = resolve_default_repos(repo_root, aliases)
    except (FileNotFoundError, ValueError, json.JSONDecodeError, OSError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2

    diffs: list[tuple[str, list[str]]] = []
    all_aliases = sorted(set(baseline_repos.keys()) | set(repos_map.keys()))

    for alias in all_aliases:
        reasons: list[str] = []
        if alias not in baseline_repos:
            reasons.append("repo present in target set but missing from baseline")
            diffs.append((alias, reasons))
            continue
        if alias not in repos_map:
            reasons.append("repo present in baseline but missing from target set")
            diffs.append((alias, reasons))
            continue

        expected = baseline_repos[alias]
        if not isinstance(expected, dict):
            reasons.append("baseline entry is not an object")
            diffs.append((alias, reasons))
            continue

        try:
            actual = snapshot_repo(repos_map[alias])
        except (FileNotFoundError, subprocess.CalledProcessError, OSError) as exc:
            reasons.append(f"unable to inspect repo: {exc}")
            diffs.append((alias, reasons))
            continue

        if expected.get("is_git") != actual.get("is_git"):
            reasons.append(
                f"is_git changed ({expected.get('is_git')!r} -> {actual.get('is_git')!r})"
            )
        elif actual["is_git"]:
            if expected.get("head") != actual.get("head"):
                reasons.append(
                    f"head changed ({expected.get('head')!r} -> {actual.get('head')!r})"
                )
            if expected.get("porcelain") != actual.get("porcelain"):
                reasons.append(
                    f"porcelain changed ({expected.get('porcelain')!r} -> {actual.get('porcelain')!r})"
                )
            if expected.get("diff_head_sha256") != actual.get("diff_head_sha256"):
                reasons.append(
                    "diff_head_sha256 changed "
                    f"({expected.get('diff_head_sha256')!r} -> {actual.get('diff_head_sha256')!r})"
                )
            reasons.extend(
                diff_hash_maps(
                    expected.get("dirty_file_hashes", {}),
                    actual.get("dirty_file_hashes", {}),
                    "dirty_file_hashes",
                )
            )
        else:
            reasons.extend(
                diff_hash_maps(
                    expected.get("file_hashes", {}),
                    actual.get("file_hashes", {}),
                    "file_hashes",
                )
            )

        if reasons:
            diffs.append((alias, reasons))

    if diffs:
        for alias, reasons in diffs:
            for reason in reasons:
                print(f"[DIFF] {alias}: {reason}", file=sys.stderr)
        print(
            f"[ERROR] Readonly check failed: {len(diffs)} repo(s) differ from baseline.",
            file=sys.stderr,
        )
        return 1

    print(
        f"[OK] Readonly check passed: {len(all_aliases)} repo(s) match baseline."
    )
    return 0


def main() -> int:
    subcmd, target_file, force_flag, repos_json_arg, repo_root_arg = sys.argv[1:6]
    repo_root = Path(repo_root_arg).resolve()
    if subcmd == "snapshot":
        return run_snapshot(target_file, force_flag == "1", repos_json_arg, repo_root)
    if subcmd == "compare":
        return run_compare(target_file, repos_json_arg, repo_root)
    print(f"[ERROR] Unknown subcommand: {subcmd}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
PY
