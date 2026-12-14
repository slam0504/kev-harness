#!/usr/bin/env bash
# Readonly snapshot & comparison guard for kevh (Bash 3.2 + Python 3.9+ stdlib).
#
# Usage:
#   scripts/check_readonly.sh snapshot <out.json> [--force] [--repos-json <json>] [--public]
#   scripts/check_readonly.sh compare  <baseline.json> [--repos-json <json>] [--allow <path>] [--public]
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
  scripts/check_readonly.sh snapshot <out.json> [--force] [--repos-json <json>] [--public]
  scripts/check_readonly.sh compare <baseline.json> [--repos-json <json>] [--allow <path>] [--public]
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
ALLOW_PATH=""
ALLOW_SEEN="0"
PUBLIC_MODE="0"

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
    --public)
      PUBLIC_MODE="1"
      shift
      ;;
    --allow)
      if [ "$SUBCMD" != "compare" ]; then
        usage
        kevh_die 2 "--allow is only valid with the 'compare' subcommand."
      fi
      if [ "$ALLOW_SEEN" = "1" ]; then
        usage
        kevh_die 2 "Duplicate --allow option is forbidden; only a single allowlisted file may be specified."
      fi
      if [ "$#" -lt 2 ] || [ -z "${2:-}" ]; then
        usage
        kevh_die 2 "--allow requires a non-empty path argument."
      fi
      ALLOW_PATH="$2"
      ALLOW_SEEN="1"
      shift 2
      ;;
    --allow=*)
      if [ "$SUBCMD" != "compare" ]; then
        usage
        kevh_die 2 "--allow is only valid with the 'compare' subcommand."
      fi
      if [ "$ALLOW_SEEN" = "1" ]; then
        usage
        kevh_die 2 "Duplicate --allow option is forbidden; only a single allowlisted file may be specified."
      fi
      ALLOW_PATH="${1#--allow=}"
      if [ -z "$ALLOW_PATH" ]; then
        usage
        kevh_die 2 "--allow requires a non-empty path argument."
      fi
      ALLOW_SEEN="1"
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

EFFECTIVE_ALLOW_PATH="${KEVH_READONLY_ALLOW_PATH:-ai-harness/skills/review-pr.md}"
if [ "$ALLOW_SEEN" = "1" ] && [ "$ALLOW_PATH" != "$EFFECTIVE_ALLOW_PATH" ]; then
  kevh_die 2 "Disallowed --allow path '${ALLOW_PATH}'; only exact '${EFFECTIVE_ALLOW_PATH}' is permitted."
fi

if [ "$PUBLIC_MODE" = "1" ] && [ "$ALLOW_SEEN" = "1" ]; then
  kevh_die 2 "--allow is private-only and cannot be used with --public."
fi

REPO_ROOT="$(kevh_repo_root)"
PY_BIN="$(_kevh_python)"

"$PY_BIN" - "$SUBCMD" "$TARGET_FILE" "$FORCE_FLAG" "$REPOS_JSON" "$REPO_ROOT" "$ALLOW_PATH" "$PUBLIC_MODE" <<'PY'
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from typing import Any, Sequence

_BASE_PRIVATE_ONLY_ALIASES = frozenset({"ai-harness", "spike06"})
_EXTRA_PRIVATE_ALIASES = frozenset(
    a.strip() for a in os.environ.get("KEVH_READONLY_PRIVATE_ALIASES", "").split(",") if a.strip()
)
SCHEMA_VERSION = 2
ALLOWED_SINGLE_FILE_ARG = (
    os.environ.get("KEVH_READONLY_ALLOW_PATH", "").strip()
    or "ai-harness/skills/review-pr.md"
)
_ALLOW_TRIMMED = (
    ALLOWED_SINGLE_FILE_ARG[len("external/"):]
    if ALLOWED_SINGLE_FILE_ARG.startswith("external/")
    else ALLOWED_SINGLE_FILE_ARG
)
_ALLOW_PARTS = _ALLOW_TRIMMED.split("/", 1)
ALLOWED_REPO_ALIAS = _ALLOW_PARTS[0]
ALLOWED_REPO_REL_PATH = _ALLOW_PARTS[1] if len(_ALLOW_PARTS) > 1 else ""
ALLOWED_GIT_STATUSES = frozenset({" M", "M ", "MM"})
REGULAR_FILE_MODES = frozenset({"100644", "100755"})
_GIT_ESCAPES: dict[str, int] = {
    "a": 0x07,
    "b": 0x08,
    "f": 0x0C,
    "n": 0x0A,
    "r": 0x0D,
    "t": 0x09,
    "v": 0x0B,
    "\\": ord("\\"),
    '"': ord('"'),
}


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


def parse_porcelain_z_entries(raw_z: bytes) -> list[tuple[str, str, str | None]]:
    """Parse `git status --porcelain=v1 -uall -z` into (status, path, orig_path) tuples."""
    tokens = raw_z.split(b"\x00")
    entries: list[tuple[str, str, str | None]] = []
    idx = 0
    while idx < len(tokens):
        entry = tokens[idx]
        idx += 1
        if not entry or len(entry) < 4:
            continue
        status = entry[:2].decode("utf-8", errors="replace")
        rel_path = entry[3:].decode("utf-8", errors="surrogateescape")
        orig_path: str | None = None
        if (
            status[0] in ("R", "C") or status[1] in ("R", "C")
        ) and idx < len(tokens) and tokens[idx]:
            orig_path = tokens[idx].decode("utf-8", errors="surrogateescape")
            idx += 1
        entries.append((status, rel_path, orig_path))
    return entries


def parse_porcelain_z(raw_z: bytes) -> list[str]:
    """Parse `git status --porcelain=v1 -uall -z` into a deduplicated list of repo-relative paths."""
    paths: list[str] = []
    seen: set[str] = set()
    for _status, rel_path, orig_path in parse_porcelain_z_entries(raw_z):
        if rel_path not in seen:
            seen.add(rel_path)
            paths.append(rel_path)
        if orig_path is not None and orig_path not in seen:
            seen.add(orig_path)
            paths.append(orig_path)
    return paths


def unquote_git_path(raw: str) -> str:
    """Decode git C-quoted path if wrapped in double quotes; otherwise return as-is."""
    if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"':
        inner = raw[1:-1]
        out = bytearray()
        i = 0
        n = len(inner)
        while i < n:
            ch = inner[i]
            if ch != "\\":
                out.extend(ch.encode("utf-8", errors="surrogateescape"))
                i += 1
                continue
            i += 1
            if i >= n:
                out.append(ord("\\"))
                break
            esc = inner[i]
            if esc in _GIT_ESCAPES:
                out.append(_GIT_ESCAPES[esc])
                i += 1
            elif esc in "01234567" and i + 2 < n and all(c in "01234567" for c in inner[i : i + 3]):
                out.append(int(inner[i : i + 3], 8))
                i += 3
            else:
                out.extend(esc.encode("utf-8", errors="surrogateescape"))
                i += 1
        return out.decode("utf-8", errors="surrogateescape")
    return raw


def _split_git_rename_pair(rest: str) -> tuple[str, str]:
    """Split porcelain v1 rename/copy '<orig> -> <new>' respecting C-quoted paths."""
    in_quote = False
    escaped = False
    i = 0
    n = len(rest)
    while i < n:
        ch = rest[i]
        if in_quote:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_quote = False
            i += 1
            continue
        if ch == '"':
            in_quote = True
            i += 1
            continue
        if rest[i : i + 4] == " -> ":
            return unquote_git_path(rest[:i]), unquote_git_path(rest[i + 4 :])
        i += 1
    return "", unquote_git_path(rest)


def parse_porcelain_text_entries(porcelain_text: str) -> list[tuple[str, str, str | None]]:
    """Parse `git status --porcelain=v1 -uall` text into (status, path, orig_path) tuples."""
    entries: list[tuple[str, str, str | None]] = []
    for line in porcelain_text.splitlines():
        if not line:
            continue
        if len(line) < 4 or line[2] != " ":
            entries.append((line[:2], line[3:], None))
            continue
        status = line[:2]
        rest = line[3:]
        if status[0] in ("R", "C") or status[1] in ("R", "C"):
            orig_path, new_path = _split_git_rename_pair(rest)
            entries.append((status, new_path, orig_path))
        else:
            entries.append((status, unquote_git_path(rest), None))
    return entries


def _is_forbidden_hash_marker(val: Any) -> bool:
    return (
        not isinstance(val, str)
        or not val
        or val in ("DELETED", "EMPTY_DIR", "DIR")
        or val.startswith("SYMLINK:")
    )


def verify_regular_file_no_symlinks(repo_path: Path, rel_path: str) -> list[str]:
    """Ensure rel_path and all its relative parent directories are non-symlinks and rel_path is a regular file."""
    reasons: list[str] = []
    cur = repo_path
    parts = Path(rel_path).parts
    for idx, part in enumerate(parts):
        cur = cur / part
        is_last = idx == len(parts) - 1
        rel_cur = cur.relative_to(repo_path).as_posix()
        try:
            st = cur.lstat()
        except FileNotFoundError:
            if is_last:
                reasons.append(f"allowed file {rel_path!r} does not exist on disk (deleted or missing)")
            else:
                reasons.append(f"parent directory for allowed file {rel_path!r} is missing: {rel_cur!r}")
            return reasons
        except OSError as exc:
            reasons.append(f"unable to stat allowed path component {rel_cur!r}: {exc}")
            return reasons

        if stat.S_ISLNK(st.st_mode):
            reasons.append(f"allowed path component {rel_cur!r} must not be a symlink")
            return reasons
        if is_last:
            if not stat.S_ISREG(st.st_mode):
                reasons.append(f"allowed file {rel_path!r} must be a regular file")
                return reasons
        else:
            if not stat.S_ISDIR(st.st_mode):
                reasons.append(f"parent component {rel_cur!r} for allowed file {rel_path!r} is not a directory")
                return reasons
    return reasons


def verify_tracked_regular_file_in_head(repo_path: Path, rel_path: str) -> list[str]:
    """Verify rel_path is tracked in HEAD as a regular file blob (mode 100644 or 100755)."""
    proc = subprocess.run(
        ["git", "-C", str(repo_path), "ls-tree", "-z", "HEAD", "--", rel_path],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        return [f"allowed file {rel_path!r} cannot be verified in HEAD (git ls-tree failed)"]
    entries = [tok for tok in proc.stdout.split(b"\x00") if tok]
    if len(entries) != 1:
        return [
            f"allowed file {rel_path!r} is not tracked in HEAD "
            "(newly added or untracked files are forbidden)"
        ]
    entry_text = entries[0].decode("utf-8", errors="surrogateescape")
    if "\t" not in entry_text:
        return [f"unexpected git ls-tree output for {rel_path!r}: {entry_text!r}"]
    meta, tree_path = entry_text.split("\t", 1)
    parts = meta.split()
    if len(parts) < 3:
        return [f"malformed git ls-tree metadata for {rel_path!r}: {meta!r}"]
    mode, obj_type = parts[0], parts[1]
    if tree_path != rel_path or obj_type != "blob" or mode not in REGULAR_FILE_MODES:
        return [
            f"allowed file {rel_path!r} in HEAD is not a regular file blob "
            f"(mode={mode!r}, type={obj_type!r}, path={tree_path!r})"
        ]
    return []


def verify_git_diff_raw_for_allowed(
    repo_path: Path,
    rel_path: str,
    *,
    cached: bool = False,
    expect_nonempty: bool = False,
) -> list[str]:
    """Verify git diff --raw for rel_path reports only an in-place regular-file modification 'M'."""
    cmd = ["git", "-C", str(repo_path), "diff", "--raw", "-z"]
    label = "git diff --raw HEAD"
    if cached:
        cmd.append("--cached")
        label = "git diff --raw --cached HEAD"
    cmd.extend(["HEAD", "--", rel_path])
    proc = subprocess.run(cmd, capture_output=True, check=False)
    if proc.returncode != 0:
        return [f"{label} failed for allowed file {rel_path!r}"]
    raw = proc.stdout
    if not raw:
        if expect_nonempty:
            return [f"{label} unexpectedly empty for modified allowed file {rel_path!r}"]
        return []
    if not raw.endswith(b"\x00"):
        return [f"{label} produced malformed output for {rel_path!r}"]
    tokens = raw[:-1].split(b"\x00")
    if len(tokens) != 2:
        return [
            f"{label} for {rel_path!r} must describe a single in-place modification "
            f"(got {len(tokens)} tokens)"
        ]
    meta_str = tokens[0].decode("utf-8", errors="replace")
    diff_path = tokens[1].decode("utf-8", errors="surrogateescape")
    fields = meta_str.split()
    if len(fields) != 5 or not fields[0].startswith(":"):
        return [f"{label} produced unexpected metadata for {rel_path!r}: {meta_str!r}"]
    old_mode = fields[0][1:]
    new_mode = fields[1]
    diff_status = fields[4]
    reasons: list[str] = []
    if diff_status != "M":
        reasons.append(f"{label} for {rel_path!r} must have status 'M', got {diff_status!r}")
    if old_mode not in REGULAR_FILE_MODES or new_mode not in REGULAR_FILE_MODES:
        reasons.append(
            f"{label} for {rel_path!r} has non-regular file mode ({old_mode!r} -> {new_mode!r})"
        )
    if diff_path != rel_path:
        reasons.append(f"{label} path mismatch: expected {rel_path!r}, got {diff_path!r}")
    return reasons


def compare_git_repo_with_allowlist(
    repo_path: Path,
    expected: dict[str, Any],
    actual: dict[str, Any],
) -> list[str]:
    """Compare git repo allowing only in-place content modification of ALLOWED_REPO_REL_PATH."""
    reasons: list[str] = []
    if expected.get("head") != actual.get("head"):
        reasons.append(
            f"head changed ({expected.get('head')!r} -> {actual.get('head')!r})"
        )

    reasons.extend(verify_regular_file_no_symlinks(repo_path, ALLOWED_REPO_REL_PATH))
    reasons.extend(verify_tracked_regular_file_in_head(repo_path, ALLOWED_REPO_REL_PATH))

    actual_dirty = actual.get("dirty_file_hashes", {})
    if isinstance(actual_dirty, dict) and ALLOWED_REPO_REL_PATH in actual_dirty:
        actual_allowed_hash = actual_dirty[ALLOWED_REPO_REL_PATH]
        if _is_forbidden_hash_marker(actual_allowed_hash):
            reasons.append(
                f"dirty_file_hashes[{ALLOWED_REPO_REL_PATH!r}] has forbidden state {actual_allowed_hash!r}"
            )

    porcelain_z = subprocess.run(
        ["git", "-C", str(repo_path), "status", "--porcelain=v1", "-uall", "-z"],
        capture_output=True,
        check=True,
    ).stdout
    actual_entries = parse_porcelain_z_entries(porcelain_z)

    allowed_actual_entries: list[tuple[str, str, str | None]] = []
    actual_other_entries: list[tuple[str, str, str | None]] = []
    for status, rel_path, orig_path in actual_entries:
        if rel_path == ALLOWED_REPO_REL_PATH or orig_path == ALLOWED_REPO_REL_PATH:
            if orig_path is not None:
                reasons.append(
                    f"porcelain entry for {ALLOWED_REPO_REL_PATH!r} involves rename/copy "
                    f"({status!r}: {orig_path!r} -> {rel_path!r})"
                )
                actual_other_entries.append((status, rel_path, orig_path))
            elif status not in ALLOWED_GIT_STATUSES:
                reasons.append(
                    f"allowed file {ALLOWED_REPO_REL_PATH!r} has disallowed git status {status!r} "
                    f"(only unmodified or {sorted(ALLOWED_GIT_STATUSES)} permitted)"
                )
                actual_other_entries.append((status, rel_path, orig_path))
            else:
                allowed_actual_entries.append((status, rel_path, orig_path))
        else:
            actual_other_entries.append((status, rel_path, orig_path))

    if len(allowed_actual_entries) > 1:
        reasons.append(
            f"multiple porcelain entries found for allowed file {ALLOWED_REPO_REL_PATH!r}: "
            f"{allowed_actual_entries!r}"
        )

    expected_entries = parse_porcelain_text_entries(expected.get("porcelain", ""))
    expected_other_entries: list[tuple[str, str, str | None]] = []
    for status, rel_path, orig_path in expected_entries:
        if (
            orig_path is None
            and rel_path == ALLOWED_REPO_REL_PATH
            and status in ALLOWED_GIT_STATUSES
        ):
            continue
        expected_other_entries.append((status, rel_path, orig_path))

    if expected_other_entries != actual_other_entries:
        reasons.append(
            "porcelain (excluding allowed file) changed "
            f"({expected_other_entries!r} -> {actual_other_entries!r})"
        )

    if actual.get("head"):
        allowed_status = allowed_actual_entries[0][0] if len(allowed_actual_entries) == 1 else None
        reasons.extend(
            verify_git_diff_raw_for_allowed(
                repo_path,
                ALLOWED_REPO_REL_PATH,
                cached=False,
                expect_nonempty=allowed_status in (" M", "M "),
            )
        )
        reasons.extend(
            verify_git_diff_raw_for_allowed(
                repo_path,
                ALLOWED_REPO_REL_PATH,
                cached=True,
                expect_nonempty=allowed_status in ("M ", "MM"),
            )
        )

    expected_dirty = expected.get("dirty_file_hashes", {})
    if isinstance(expected_dirty, dict) and isinstance(actual_dirty, dict):
        expected_dirty_other = {
            k: v for k, v in expected_dirty.items() if k != ALLOWED_REPO_REL_PATH
        }
        actual_dirty_other = {
            k: v for k, v in actual_dirty.items() if k != ALLOWED_REPO_REL_PATH
        }
        reasons.extend(
            diff_hash_maps(
                expected_dirty_other,
                actual_dirty_other,
                "dirty_file_hashes (excluding allowed file)",
            )
        )
    else:
        reasons.append("dirty_file_hashes has invalid type")

    if isinstance(expected_dirty, dict) and ALLOWED_REPO_REL_PATH not in expected_dirty:
        if actual.get("head"):
            diff_other_proc = subprocess.run(
                [
                    "git",
                    "-C",
                    str(repo_path),
                    "diff",
                    "HEAD",
                    "--",
                    ".",
                    f":(exclude){ALLOWED_REPO_REL_PATH}",
                ],
                capture_output=True,
                check=True,
            )
            actual_other_diff_sha256 = sha256_bytes(diff_other_proc.stdout)
        else:
            actual_other_diff_sha256 = sha256_bytes(b"")
        if expected.get("diff_head_sha256") != actual_other_diff_sha256:
            reasons.append(
                "diff_head_sha256 (excluding allowed file) changed "
                f"({expected.get('diff_head_sha256')!r} -> {actual_other_diff_sha256!r})"
            )

    return reasons


def compare_nongit_repo_with_allowlist(
    repo_path: Path,
    expected: dict[str, Any],
    actual: dict[str, Any],
) -> list[str]:
    """Compare non-git repo allowing only in-place content modification of ALLOWED_REPO_REL_PATH."""
    reasons: list[str] = []
    expected_hashes = expected.get("file_hashes", {})
    actual_hashes = actual.get("file_hashes", {})

    if not isinstance(expected_hashes, dict) or not isinstance(actual_hashes, dict):
        return ["file_hashes has invalid type"]

    reasons.extend(verify_regular_file_no_symlinks(repo_path, ALLOWED_REPO_REL_PATH))

    if ALLOWED_REPO_REL_PATH not in expected_hashes:
        reasons.append(
            f"allowed file {ALLOWED_REPO_REL_PATH!r} did not exist in baseline "
            "(newly added files are forbidden)"
        )
    elif _is_forbidden_hash_marker(expected_hashes[ALLOWED_REPO_REL_PATH]):
        reasons.append(
            f"allowed file {ALLOWED_REPO_REL_PATH!r} had non-regular state in baseline: "
            f"{expected_hashes[ALLOWED_REPO_REL_PATH]!r}"
        )

    if ALLOWED_REPO_REL_PATH not in actual_hashes:
        reasons.append(
            f"allowed file {ALLOWED_REPO_REL_PATH!r} missing from current directory "
            "(deletion is forbidden)"
        )
    elif _is_forbidden_hash_marker(actual_hashes[ALLOWED_REPO_REL_PATH]):
        reasons.append(
            f"allowed file {ALLOWED_REPO_REL_PATH!r} has forbidden state in current directory: "
            f"{actual_hashes[ALLOWED_REPO_REL_PATH]!r}"
        )

    expected_other = {
        k: v for k, v in expected_hashes.items() if k != ALLOWED_REPO_REL_PATH
    }
    actual_other = {
        k: v for k, v in actual_hashes.items() if k != ALLOWED_REPO_REL_PATH
    }
    reasons.extend(
        diff_hash_maps(
            expected_other,
            actual_other,
            "file_hashes (excluding allowed file)",
        )
    )
    return reasons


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


def _ensure_src_on_path(script_repo_root: Path) -> None:
    src_dir = str((script_repo_root / "src").resolve())
    if src_dir not in sys.path:
        sys.path.insert(0, src_dir)


def _resolve_effective_repo_root(script_repo_root: Path) -> Path:
    env_root = os.environ.get("KEVH_REPO_ROOT")
    if env_root and env_root.strip():
        candidate = Path(env_root.strip()).expanduser().resolve()
        if (candidate / "config").is_dir():
            return candidate
    return script_repo_root


def _is_private_alias(alias: str) -> bool:
    return (
        alias in _BASE_PRIVATE_ONLY_ALIASES
        or alias in _EXTRA_PRIVATE_ALIASES
        or alias.startswith("private-")
        or alias.endswith(("-private", "_private"))
    )


def _is_private_root_entry(alias: str, raw_rel: str) -> bool:
    norm = raw_rel.replace("\\", "/").strip()
    while norm.startswith("./"):
        norm = norm[2:]
    return (
        _is_private_alias(alias)
        or norm.startswith("../external/")
        or "spikes" in norm
    )


def resolve_default_repos(
    repo_root: Path,
    *,
    public_only: bool = False,
    preferred_aliases: Sequence[str] = (),
) -> tuple[dict[str, Path], list[str]]:
    from kevh import registry

    if public_only:
        os.environ["KEV_HARNESS_PRIVATE_DIR"] = ""

    roots_data = registry.load_roots(repo_root=repo_root)
    preferred_set = set(preferred_aliases)
    ordered_aliases = sorted(
        roots_data.keys(),
        key=lambda a: (0 if a in preferred_set else 1, len(a), a),
    )

    resolved: dict[str, Path] = {}
    seen_paths: dict[Path, str] = {}
    skipped_notices: list[str] = []

    for alias in ordered_aliases:
        raw_rel = roots_data[alias]
        if public_only and _is_private_root_entry(alias, raw_rel):
            skipped_notices.append(f"[SKIP] private-only: root alias {alias!r} ({raw_rel})")
            continue

        target = registry.resolve_root(alias, repo_root=repo_root)
        if target in seen_paths:
            continue

        if public_only:
            if not target.is_dir():
                skipped_notices.append(
                    f"[SKIP] optional external public repo {alias!r} not found at {target}"
                )
                continue
            if not is_git_repo_root(target):
                skipped_notices.append(
                    f"[SKIP] non-git root alias {alias!r} at {target}"
                )
                continue
        else:
            if target.is_dir() and not is_git_repo_root(target):
                continue

        seen_paths[target] = alias
        resolved[alias] = target

    return resolved, skipped_notices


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


def run_snapshot(
    out_arg: str,
    force: bool,
    repos_json_arg: str,
    repo_root: Path,
    *,
    public_only: bool = False,
) -> int:
    out_path = Path(out_arg)
    if out_path.exists() and not force:
        print(
            f"[ERROR] Refusing to overwrite existing snapshot file without --force: {out_arg}",
            file=sys.stderr,
        )
        return 1

    skipped_notices: list[str] = []
    try:
        if repos_json_arg:
            repos_map = load_repos_json(repos_json_arg)
            if public_only:
                filtered: dict[str, Path] = {}
                for alias in sorted(repos_map.keys()):
                    target = repos_map[alias]
                    if _is_private_alias(alias):
                        skipped_notices.append(f"[SKIP] private-only: root alias {alias!r}")
                    elif not target.is_dir():
                        skipped_notices.append(
                            f"[SKIP] optional external public repo {alias!r} not found at {target}"
                        )
                    elif not is_git_repo_root(target):
                        skipped_notices.append(
                            f"[SKIP] non-git root alias {alias!r} at {target}"
                        )
                    else:
                        filtered[alias] = target
                repos_map = filtered
        else:
            repos_map, skipped_notices = resolve_default_repos(repo_root, public_only=public_only)
    except (FileNotFoundError, KeyError, ValueError, json.JSONDecodeError, OSError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2

    for notice in skipped_notices:
        print(notice)

    if not repos_map and not public_only:
        print("[ERROR] No readonly repositories resolved from config/roots.json.", file=sys.stderr)
        return 2

    repos_snapshot: dict[str, Any] = {}
    for alias in sorted(repos_map.keys()):
        try:
            repos_snapshot[alias] = snapshot_repo(repos_map[alias])
        except (FileNotFoundError, subprocess.CalledProcessError, OSError) as exc:
            print(f"[ERROR] Failed to snapshot repo {alias!r}: {exc}", file=sys.stderr)
            return 1

    payload: dict[str, Any] = {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "repos": repos_snapshot,
        "schema_version": SCHEMA_VERSION,
    }
    if public_only:
        payload["public_mode"] = True
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    if public_only and not repos_snapshot:
        print(
            f"[SKIP] No optional external public git repos present; "
            f"wrote empty public snapshot (0 repos) to {out_arg}"
        )
    else:
        print(f"[OK] Wrote readonly snapshot ({len(repos_snapshot)} repos) to {out_arg}")
    return 0


def run_compare(
    baseline_arg: str,
    repos_json_arg: str,
    repo_root: Path,
    allow_arg: str = "",
    *,
    public_only: bool = False,
) -> int:
    allowlist_active = bool(allow_arg)
    if public_only and allowlist_active:
        print(
            "[ERROR] --allow is private-only and cannot be used with --public.",
            file=sys.stderr,
        )
        return 2
    if allowlist_active and allow_arg != ALLOWED_SINGLE_FILE_ARG:
        print(
            f"[ERROR] Disallowed --allow path {allow_arg!r}; "
            f"only exact {ALLOWED_SINGLE_FILE_ARG!r} is permitted.",
            file=sys.stderr,
        )
        return 2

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
    if not isinstance(baseline_repos, dict) or (not baseline_repos and not public_only):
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

    skipped_notices: list[str] = []
    try:
        if repos_json_arg:
            repos_map = load_repos_json(repos_json_arg)
            if public_only:
                filtered: dict[str, Path] = {}
                for alias in sorted(repos_map.keys()):
                    target = repos_map[alias]
                    if _is_private_alias(alias):
                        skipped_notices.append(f"[SKIP] private-only: root alias {alias!r}")
                    elif not target.is_dir():
                        skipped_notices.append(
                            f"[SKIP] optional external public repo {alias!r} not found at {target}"
                        )
                    elif not is_git_repo_root(target):
                        skipped_notices.append(
                            f"[SKIP] non-git root alias {alias!r} at {target}"
                        )
                    else:
                        filtered[alias] = target
                repos_map = filtered
        else:
            repos_map, skipped_notices = resolve_default_repos(
                repo_root,
                public_only=public_only,
                preferred_aliases=sorted(baseline_repos.keys()),
            )
            if not public_only:
                from kevh import registry

                for alias in sorted(baseline_repos.keys()):
                    if alias not in repos_map:
                        repos_map[alias] = registry.resolve_root(alias, repo_root=repo_root)
    except (FileNotFoundError, KeyError, ValueError, json.JSONDecodeError, OSError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2

    for notice in skipped_notices:
        print(notice)

    if allowlist_active:
        if ALLOWED_REPO_ALIAS not in baseline_repos or ALLOWED_REPO_ALIAS not in repos_map:
            print(
                f"[ERROR] --allow {allow_arg!r} requires {ALLOWED_REPO_ALIAS!r} "
                "to be present in both the baseline and comparison target repos.",
                file=sys.stderr,
            )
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

        use_allowlist_for_repo = allowlist_active and alias == ALLOWED_REPO_ALIAS
        try:
            if expected.get("is_git") != actual.get("is_git"):
                reasons.append(
                    f"is_git changed ({expected.get('is_git')!r} -> {actual.get('is_git')!r})"
                )
            elif actual["is_git"]:
                if use_allowlist_for_repo:
                    reasons.extend(
                        compare_git_repo_with_allowlist(repos_map[alias], expected, actual)
                    )
                else:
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
                if use_allowlist_for_repo:
                    reasons.extend(
                        compare_nongit_repo_with_allowlist(repos_map[alias], expected, actual)
                    )
                else:
                    reasons.extend(
                        diff_hash_maps(
                            expected.get("file_hashes", {}),
                            actual.get("file_hashes", {}),
                            "file_hashes",
                        )
                    )
        except (FileNotFoundError, subprocess.CalledProcessError, OSError) as exc:
            reasons.append(f"unable to compare repo: {exc}")

        if reasons:
            diffs.append((alias, reasons))

    if diffs:
        for alias, reasons in diffs:
            for reason in reasons:
                print(f"[DIFF] {alias}: {reason}", file=sys.stderr)
        if allowlist_active:
            print(
                f"[ERROR] Readonly check failed (allowlist: {allow_arg}): "
                f"{len(diffs)} repo(s) differ from baseline.",
                file=sys.stderr,
            )
        else:
            print(
                f"[ERROR] Readonly check failed: {len(diffs)} repo(s) differ from baseline.",
                file=sys.stderr,
            )
        return 1

    if allowlist_active:
        print(
            f"[OK] Readonly check passed (allowlist: {allow_arg}): "
            f"{len(all_aliases)} repo(s) verified."
        )
    elif public_only:
        print(
            f"[OK] Public readonly check passed: {len(all_aliases)} external repo(s) verified."
        )
    else:
        print(
            f"[OK] Readonly check passed: {len(all_aliases)} repo(s) match baseline."
        )
    return 0


def main() -> int:
    (
        subcmd,
        target_file,
        force_flag,
        repos_json_arg,
        repo_root_arg,
        allow_arg,
        public_flag,
    ) = sys.argv[1:8]
    script_repo_root = Path(repo_root_arg).resolve()
    _ensure_src_on_path(script_repo_root)
    repo_root = _resolve_effective_repo_root(script_repo_root)
    public_only = public_flag == "1"
    if subcmd == "snapshot":
        if allow_arg:
            print("[ERROR] --allow is only valid with the 'compare' subcommand.", file=sys.stderr)
            return 2
        return run_snapshot(
            target_file,
            force_flag == "1",
            repos_json_arg,
            repo_root,
            public_only=public_only,
        )
    if subcmd == "compare":
        return run_compare(
            target_file,
            repos_json_arg,
            repo_root,
            allow_arg=allow_arg,
            public_only=public_only,
        )
    print(f"[ERROR] Unknown subcommand: {subcmd}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
PY
