#!/usr/bin/env bash
# Start local jaredpalmer/kev FastAPI + MLX server for kev-0.8b or kev-4b.
# Usage: scripts/serve_kev.sh <0.8b|4b> [port]

set -euo pipefail

if [ -d "/opt/homebrew/bin" ]; then
  export PATH="/opt/homebrew/bin:${PATH}"
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/_lib.sh
source "${SCRIPT_DIR}/_lib.sh"

KEV_08B_REPO="jaredpalmer/kev-0.8b"
KEV_08B_REVISION="${KEVH_KEV_08B_REVISION:-bf75a6a8848ea6960ff2ed108d9ed44c2941174f}"
KEV_08B_RUN="${KEV_08B_REPO}@${KEV_08B_REVISION}"

KEV_4B_REPO="jaredpalmer/kev-4b"
KEV_4B_REVISION="${KEVH_KEV_4B_REVISION:-6cfce5c2fa4b4bd64026336ab649c5ca78857d52}"
KEV_4B_RUN="${KEV_4B_REPO}@${KEV_4B_REVISION}"

kevh_kev_run_for_size() {
  case "${1:-}" in
    0.8b)
      printf '%s\n' "${KEV_08B_RUN}"
      ;;
    4b)
      printf '%s\n' "${KEV_4B_RUN}"
      ;;
    *)
      return 2
      ;;
  esac
}

_serve_kev_usage() {
  cat >&2 <<'EOF'
Usage: scripts/serve_kev.sh <0.8b|4b> [port]

Arguments:
  size    Model size: 0.8b or 4b (serves pinned jaredpalmer/kev-<size>@<revision>)
  port    TCP port to bind on 127.0.0.1 (default: 8008)

Environment overrides:
  KEVH_VENDOR_DIR         Base vendor directory (default: <repo>/vendor)
  KEVH_KEV_HOST           Bind address (default: 127.0.0.1)
  KEVH_KEV_08B_REVISION   Pinned HF revision for jaredpalmer/kev-0.8b
  KEVH_KEV_4B_REVISION    Pinned HF revision for jaredpalmer/kev-4b
  KEVH_HF_HOME            Optional Hugging Face cache directory override
  HF_HUB_OFFLINE          Offline mode flag (default: 1)
  TRANSFORMERS_OFFLINE    Transformers offline flag (default: 1)
EOF
}

_serve_kev_main() {
  if [ "$#" -lt 1 ] || [ "$#" -gt 2 ]; then
    _serve_kev_usage
    kevh_die 2 "Expected 1 or 2 arguments: <0.8b|4b> [port]"
  fi

  local model_size=""
  case "$1" in
    -h|--help)
      _serve_kev_usage
      exit 0
      ;;
    0.8b|4b)
      model_size="$1"
      ;;
    *)
      _serve_kev_usage
      kevh_die 2 "Unsupported model size '$1'; expected '0.8b' or '4b'."
      ;;
  esac

  local port="${2:-8008}"
  case "${port}" in
    ''|*[!0-9]*)
      kevh_die 2 "Invalid port '${port}'; expected integer 1-65535."
      ;;
  esac
  if [ "${port}" -lt 1 ] || [ "${port}" -gt 65535 ]; then
    kevh_die 2 "Port out of range: ${port}"
  fi

  local repo_root vendor_dir kev_dir host model_run
  repo_root="$(kevh_repo_root)"
  vendor_dir="${KEVH_VENDOR_DIR:-${repo_root}/vendor}"
  kev_dir="${vendor_dir}/kev"
  host="${KEVH_KEV_HOST:-127.0.0.1}"
  model_run="$(kevh_kev_run_for_size "${model_size}")"

  if [ ! -d "${kev_dir}" ] || [ ! -x "${kev_dir}/.venv/bin/python" ]; then
    kevh_die 1 "vendor/kev is not installed; run scripts/install_kev.sh first."
  fi

  if [ -n "${KEVH_HF_HOME:-}" ]; then
    export HF_HOME="${KEVH_HF_HOME}"
  fi

  export HF_HUB_OFFLINE="${HF_HUB_OFFLINE:-1}"
  export TRANSFORMERS_OFFLINE="${TRANSFORMERS_OFFLINE:-1}"

  kevh_log_info "Starting kev.serve for ${model_run} on ${host}:${port} (HF_HUB_OFFLINE=${HF_HUB_OFFLINE})..."

  cd "${kev_dir}"
  exec uv run --offline --no-sync --extra serve python -m kev.serve \
    --run "${model_run}" \
    --host "${host}" \
    --port "${port}"
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  _serve_kev_main "$@"
fi
