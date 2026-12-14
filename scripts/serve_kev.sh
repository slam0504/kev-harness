#!/usr/bin/env bash
# Start local jaredpalmer/kev FastAPI + MLX server for kev-0.8b or kev-4b.
# Usage: scripts/serve_kev.sh <0.8b|4b> [port] [--run <path_or_ref>]

set -euo pipefail

if [ -d "/opt/homebrew/bin" ]; then
  case ":${PATH}:" in
    *":/opt/homebrew/bin:"*) ;;
    *) export PATH="${PATH}:/opt/homebrew/bin" ;;
  esac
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

_kevh_is_hf_hub_ref() {
  local ref="${1:-}"
  case "${ref}" in
    ""|/*|./*|../*|.*|*/*/*)
      return 1
      ;;
  esac
  printf '%s\n' "${ref}" | grep -Eq '^[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*(@[A-Za-z0-9._-]+)?$'
}

kevh_resolve_kev_run() {
  local model_size="${1:-}"
  local run_override="${2:-}"
  local repo_root="${3:-}"
  local candidate="${run_override}"

  if [ -z "${candidate}" ]; then
    candidate="${KEVH_KEV_RUN:-}"
  fi

  if [ -z "${candidate}" ]; then
    kevh_kev_run_for_size "${model_size}"
    return $?
  fi

  if [ -d "${candidate}" ]; then
    (cd "${candidate}" && pwd)
    return 0
  fi

  if [ -n "${repo_root}" ] && [ -d "${repo_root}/${candidate}" ]; then
    (cd "${repo_root}/${candidate}" && pwd)
    return 0
  fi

  if _kevh_is_hf_hub_ref "${candidate}"; then
    printf '%s\n' "${candidate}"
    return 0
  fi

  kevh_die 2 "Checkpoint directory not found: ${candidate}"
}

_serve_kev_usage() {
  cat >&2 <<'EOF'
Usage: scripts/serve_kev.sh <0.8b|4b> [port] [--run <path_or_ref>]

Arguments:
  size                  Model size: 0.8b or 4b (serves pinned jaredpalmer/kev-<size>@<revision>)
  port                  TCP port to bind on 127.0.0.1 (default: 8008)

Options:
  --run <path_or_ref>   Override checkpoint directory or HF repo ref passed to kev.serve --run
  -h, --help            Show this usage text

Environment overrides:
  KEVH_VENDOR_DIR         Base vendor directory (default: <repo>/vendor)
  KEVH_KEV_HOST           Bind address (default: 127.0.0.1)
  KEVH_KEV_RUN            Optional checkpoint directory or HF repo ref override (--run takes precedence)
  KEVH_KEV_08B_REVISION   Pinned HF revision for jaredpalmer/kev-0.8b
  KEVH_KEV_4B_REVISION    Pinned HF revision for jaredpalmer/kev-4b
  KEVH_HF_HOME            Optional Hugging Face cache directory override
  HF_HUB_OFFLINE          Offline mode flag (default: 1)
  TRANSFORMERS_OFFLINE    Transformers offline flag (default: 1)
EOF
}

_serve_kev_main() {
  local run_override=""
  local pos1=""
  local pos2=""
  local pos_count=0

  while [ "$#" -gt 0 ]; do
    case "$1" in
      -h|--help)
        _serve_kev_usage
        exit 0
        ;;
      --run)
        if [ "$#" -lt 2 ] || [ -z "$2" ]; then
          _serve_kev_usage
          kevh_die 2 "Option --run requires a non-empty checkpoint path or model reference."
        fi
        run_override="$2"
        shift 2
        ;;
      --run=*)
        run_override="${1#--run=}"
        if [ -z "${run_override}" ]; then
          _serve_kev_usage
          kevh_die 2 "Option --run requires a non-empty checkpoint path or model reference."
        fi
        shift
        ;;
      --*)
        _serve_kev_usage
        kevh_die 2 "Unknown option: $1"
        ;;
      *)
        pos_count=$((pos_count + 1))
        if [ "${pos_count}" -eq 1 ]; then
          pos1="$1"
        elif [ "${pos_count}" -eq 2 ]; then
          pos2="$1"
        else
          _serve_kev_usage
          kevh_die 2 "Unexpected extra argument: $1"
        fi
        shift
        ;;
    esac
  done

  if [ "${pos_count}" -lt 1 ]; then
    _serve_kev_usage
    kevh_die 2 "Expected 1 or 2 positional arguments: <0.8b|4b> [port]"
  fi

  local model_size=""
  case "${pos1}" in
    0.8b|4b)
      model_size="${pos1}"
      ;;
    *)
      _serve_kev_usage
      kevh_die 2 "Unsupported model size '${pos1}'; expected '0.8b' or '4b'."
      ;;
  esac

  local port="${pos2:-8008}"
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
  model_run="$(kevh_resolve_kev_run "${model_size}" "${run_override}" "${repo_root}")"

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
