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
  local env_suffix
  env_suffix="$(printf '%s' "$alias" | tr '[:lower:]-' '[:upper:]_')"
  local env_key="KEVH_ROOT_${env_suffix}"
  local override
  override="$(printenv "$env_key" 2>/dev/null || true)"
  local py
  py="$(_kevh_python)"

  if [ -n "$override" ]; then
    "$py" -c 'import os, sys; print(os.path.abspath(os.path.expanduser(sys.argv[1])))' "$override"
    return 0
  fi

  local root
  root="$(kevh_repo_root)"
  local resolved status=0
  resolved="$("$py" - "$root" "$alias" <<'PY'
import json
import os
import sys

repo_root = os.path.abspath(sys.argv[1])
alias = sys.argv[2]
roots_path = os.path.join(repo_root, "config", "roots.json")
with open(roots_path, "r", encoding="utf-8") as fh:
    roots = json.load(fh)
if alias not in roots:
    sys.exit(2)
rel = roots[alias]
if not isinstance(rel, str) or not rel or os.path.isabs(rel) or rel.startswith("/"):
    sys.exit(1)
print(os.path.abspath(os.path.join(repo_root, rel)))
PY
)" || status=$?

  if [ "$status" -eq 2 ]; then
    kevh_die 2 "Unknown root alias: ${alias}"
  elif [ "$status" -ne 0 ]; then
    kevh_die 1 "Invalid root configuration for alias: ${alias}"
  fi

  printf '%s\n' "$resolved"
}
