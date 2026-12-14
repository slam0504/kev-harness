#!/usr/bin/env bash
# Shared Bash 3.2-compatible helpers for kevh scripts.

set -euo pipefail

kevh_repo_root() {
  local script_dir
  script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  (cd "${script_dir}/.." && pwd)
}

kevh_log_info() {
  printf '[INFO] %s\n' "$*" >&2
}

kevh_log_error() {
  printf '[ERROR] %s\n' "$*" >&2
}

kevh_die() {
  if [ "$#" -lt 1 ]; then
    kevh_log_error "Usage: kevh_die <exit_code> [message...]"
    exit 2
  fi
  local code="$1"
  shift
  case "$code" in
    0|1|2) ;;
    *)
      kevh_log_error "Invalid exit code '${code}'; expected 0, 1, or 2."
      exit 2
      ;;
  esac
  if [ "$#" -gt 0 ] && [ -n "$*" ]; then
    if [ "$code" -eq 0 ]; then
      kevh_log_info "$*"
    else
      kevh_log_error "$*"
    fi
  fi
  exit "$code"
}

_kevh_python() {
  local root
  root="$(kevh_repo_root)"
  if [ -x "${root}/.venv/bin/python" ]; then
    printf '%s\n' "${root}/.venv/bin/python"
    return 0
  fi
  if command -v python3 >/dev/null 2>&1; then
    command -v python3
    return 0
  fi
  kevh_die 1 "python3 interpreter not found."
}

kevh_resolve_root() {
  if [ "$#" -ne 1 ] || [ -z "${1:-}" ]; then
    kevh_die 2 "Usage: kevh_resolve_root <alias>"
  fi
  local alias="$1"
  local py
  py="$(_kevh_python)"
  local root
  root="$(kevh_repo_root)"
  local resolved status=0
  resolved="$("$py" - "$root" "$alias" <<'PY'
import os
import sys

repo_root = os.path.abspath(sys.argv[1])
alias = sys.argv[2]
src_dir = os.path.join(repo_root, "src")
if src_dir not in sys.path:
    sys.path.insert(0, src_dir)

try:
    from kevh.registry import resolve_root

    print(resolve_root(alias, repo_root=repo_root))
except KeyError:
    sys.exit(2)
except Exception as exc:
    print(str(exc), file=sys.stderr)
    sys.exit(1)
PY
)" || status=$?

  if [ "$status" -eq 2 ]; then
    kevh_die 2 "Unknown root alias: ${alias}"
  elif [ "$status" -ne 0 ]; then
    kevh_die 1 "Invalid root configuration for alias: ${alias}"
  fi

  printf '%s\n' "$resolved"
}
