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

usage() {
  cat >&2 <<'EOF'
Usage: scripts/serve_kev.sh <0.8b|4b> [port]

Arguments:
  size    Model size: 0.8b or 4b (serves jaredpalmer/kev-<size>)
  port    TCP port to bind on 127.0.0.1 (default: 8008)

Environment overrides:
  KEVH_VENDOR_DIR       Base vendor directory (default: <repo>/vendor)
  KEVH_KEV_HOST         Bind address (default: 127.0.0.1)
  KEVH_HF_HOME          Optional Hugging Face cache directory override
  HF_HUB_OFFLINE        Offline mode flag (default: 1)
  TRANSFORMERS_OFFLINE  Transformers offline flag (default: 1)
EOF
}

if [ "$#" -lt 1 ] || [ "$#" -gt 2 ]; then
  usage
  kevh_die 2 "Expected 1 or 2 arguments: <0.8b|4b> [port]"
fi

case "$1" in
  -h|--help)
    usage
    exit 0
    ;;
  0.8b|4b)
    MODEL_SIZE="$1"
    ;;
  *)
    usage
    kevh_die 2 "Unsupported model size '$1'; expected '0.8b' or '4b'."
    ;;
esac

PORT="${2:-8008}"
case "${PORT}" in
  ''|*[!0-9]*)
    kevh_die 2 "Invalid port '${PORT}'; expected integer 1-65535."
    ;;
esac
if [ "${PORT}" -lt 1 ] || [ "${PORT}" -gt 65535 ]; then
  kevh_die 2 "Port out of range: ${PORT}"
fi

REPO_ROOT="$(kevh_repo_root)"
VENDOR_DIR="${KEVH_VENDOR_DIR:-${REPO_ROOT}/vendor}"
KEV_DIR="${VENDOR_DIR}/kev"
HOST="${KEVH_KEV_HOST:-127.0.0.1}"

if [ ! -d "${KEV_DIR}" ] || [ ! -x "${KEV_DIR}/.venv/bin/python" ]; then
  kevh_die 1 "vendor/kev is not installed; run scripts/install_kev.sh first."
fi

if [ -n "${KEVH_HF_HOME:-}" ]; then
  export HF_HOME="${KEVH_HF_HOME}"
fi

export HF_HUB_OFFLINE="${HF_HUB_OFFLINE:-1}"
export TRANSFORMERS_OFFLINE="${TRANSFORMERS_OFFLINE:-1}"

kevh_log_info "Starting kev.serve for jaredpalmer/kev-${MODEL_SIZE} on ${HOST}:${PORT} (HF_HUB_OFFLINE=${HF_HUB_OFFLINE})..."

cd "${KEV_DIR}"
exec uv run --offline --no-sync --extra serve python -m kev.serve \
  --run "jaredpalmer/kev-${MODEL_SIZE}" \
  --host "${HOST}" \
  --port "${PORT}"
