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

kevh_resolve_kev_temperature() {
  local model_run="${1:-}"
  local repo_root="${2:-}"
  local py
  py="$(_kevh_python)"

  if [ -n "${KEV_TEMPERATURE:-}" ]; then
    local validated=""
    local status=0
    validated="$("$py" - "${KEV_TEMPERATURE}" <<'PY'
import math
import sys

raw = sys.argv[1].strip()
try:
    val = float(raw)
except ValueError:
    sys.exit(2)
if not math.isfinite(val) or val <= 0.0:
    sys.exit(2)
print(raw)
PY
)" || status=$?
    if [ "${status}" -ne 0 ] || [ -z "${validated}" ]; then
      kevh_die 2 "Invalid KEV_TEMPERATURE '${KEV_TEMPERATURE}'; expected finite positive number."
    fi
    printf '%s\n' "${validated}"
    return 0
  fi

  if [ -z "${model_run}" ] || [ ! -d "${model_run}" ]; then
    return 0
  fi

  "$py" - "${model_run}" "${repo_root}" <<'PY'
import json
import math
import os
import sys

model_run = sys.argv[1]
repo_root = sys.argv[2]


def _valid_temp(val):
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    fval = float(val)
    if not math.isfinite(fval) or not (0.05 <= fval <= 20.0):
        return None
    return fval


def _unit_float(val):
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    f = float(val)
    if not math.isfinite(f) or f < 0.0 or f > 1.0:
        return None
    return f


def _benchmark_passes_go_gates(payload, model_entry, base_root, raw_text):
    if payload.get("report_mode") != "single_model":
        return False
    if payload.get("verdict") != "GO" or payload.get("verdict_reason") != "ALL_GATES_PASSED":
        return False

    thresholds_path = os.path.join(base_root, "config", "thresholds.json")
    if not os.path.isfile(thresholds_path):
        return False
    try:
        with open(thresholds_path, "r", encoding="utf-8") as fh:
            thresholds = json.load(fh)
    except (OSError, ValueError):
        return False
    if not isinstance(thresholds, dict):
        return False
    ece_max = _unit_float(thresholds.get("ece_max"))
    abstain_max = _unit_float(thresholds.get("abstain_rate_max"))
    cfg_range = thresholds.get("abstain_threshold_range")
    if (
        ece_max is None
        or abstain_max is None
        or not isinstance(cfg_range, list)
        or len(cfg_range) != 2
        or any(isinstance(x, bool) or not isinstance(x, (int, float)) for x in cfg_range)
    ):
        return False
    cfg_range_f = [float(cfg_range[0]), float(cfg_range[1])]

    t_used = payload.get("thresholds_used")
    if t_used is not None:
        if not isinstance(t_used, dict):
            return False
        used_ece = _unit_float(t_used.get("ece_max"))
        used_abstain = _unit_float(t_used.get("abstain_rate_max"))
        used_range = t_used.get("abstain_threshold_range")
        if used_ece is None or abs(used_ece - ece_max) > 1e-12:
            return False
        if used_abstain is None or abs(used_abstain - abstain_max) > 1e-12:
            return False
        if (
            not isinstance(used_range, list)
            or len(used_range) != 2
            or any(isinstance(x, bool) or not isinstance(x, (int, float)) for x in used_range)
            or [float(used_range[0]), float(used_range[1])] != cfg_range_f
        ):
            return False

    l2_fn = _unit_float(payload.get("l2_baseline_fn_rate"))
    ece = _unit_float(payload.get("ece_calibrated"))
    abstain = _unit_float(payload.get("abstain_rate"))
    fn_rate = _unit_float(payload.get("fn_rate"))
    if l2_fn is None or ece is None or abstain is None or fn_rate is None:
        return False
    if ece > ece_max + 1e-12:
        return False
    if abstain > abstain_max + 1e-12:
        return False
    if fn_rate > l2_fn + 1e-12:
        return False

    if "ece_calibrated" in model_entry:
        m_ece = _unit_float(model_entry.get("ece_calibrated"))
        if m_ece is None or m_ece > ece_max + 1e-12:
            return False
    if "abstain_rate" in model_entry:
        m_abstain = _unit_float(model_entry.get("abstain_rate"))
        if m_abstain is None or m_abstain > abstain_max + 1e-12:
            return False
    for fn_key in ("fn_rate", "false_negative_rate"):
        if fn_key in model_entry:
            m_fn = _unit_float(model_entry.get(fn_key))
            if m_fn is None or m_fn > l2_fn + 1e-12:
                return False

    verify_script = os.path.join(base_root, "scripts", "verify_benchmark.py")
    nodes_path = os.path.join(base_root, "config", "nodes.json")
    golden_path = os.path.join(base_root, "data", "golden", "all.jsonl")
    if not (os.path.isfile(verify_script) and os.path.isfile(nodes_path) and os.path.isfile(golden_path)):
        return False
    try:
        import importlib.util
        from pathlib import Path
        src_dir = os.path.join(base_root, "src")
        if os.path.isdir(src_dir) and src_dir not in sys.path:
            sys.path.insert(0, src_dir)
        spec = importlib.util.spec_from_file_location("_kevh_verify_benchmark", verify_script)
        if spec is None or spec.loader is None:
            return False
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with open(nodes_path, "r", encoding="utf-8") as nfh:
            nodes_data = json.load(nfh)
        nodes_list = nodes_data.get("nodes", nodes_data) if isinstance(nodes_data, dict) else nodes_data
        l1_nodes = sorted(
            str(n["id"]) for n in nodes_list
            if isinstance(n, dict) and n.get("tier") == "L1" and n.get("id")
        )
        with open(golden_path, "r", encoding="utf-8") as gfh:
            golden_count = sum(1 for line in gfh if line.strip())
        l2_src = payload.get("l2_baseline_source")
        l2_arg = None
        if isinstance(l2_src, dict) and isinstance(l2_src.get("path"), str) and l2_src["path"].strip():
            cand = os.path.join(base_root, l2_src["path"].strip())
            if os.path.isfile(cand):
                l2_arg = Path(cand)
        verr = mod.verify_report_dict(
            payload,
            expected_thresholds=thresholds,
            expected_golden_count=golden_count,
            expected_l1_nodes=l1_nodes,
            raw_text=raw_text,
            l2_baseline_path=l2_arg,
            repo_root=Path(base_root),
        )
        if verr:
            return False
    except Exception:
        return False
    return True


def _extract_benchmark_temp(payload, base_root, raw_text):
    models = payload.get("models")
    if not isinstance(models, dict) or not models:
        return None
    model_entry = None
    model_name = payload.get("model")
    if isinstance(model_name, str) and isinstance(models.get(model_name), dict):
        model_entry = models[model_name]
    elif isinstance(models.get("kev-4b"), dict):
        model_entry = models["kev-4b"]
    elif len(models) == 1:
        only_val = next(iter(models.values()))
        if isinstance(only_val, dict):
            model_entry = only_val
    if model_entry is None:
        return None
    if "verdict" in model_entry and model_entry.get("verdict") != "GO":
        return None
    if "verdict_reason" in model_entry and model_entry.get("verdict_reason") != "ALL_GATES_PASSED":
        return None
    if not _benchmark_passes_go_gates(payload, model_entry, base_root, raw_text):
        return None
    ts = model_entry.get("temperature_scaling")
    if isinstance(ts, dict) and "temperature" in ts:
        t = _valid_temp(ts.get("temperature"))
        if t is not None:
            return t
    return _valid_temp(model_entry.get("temperature"))


def _matches_checkpoint(model_run_path, checkpoint_id, base_root):
    if not isinstance(checkpoint_id, str) or not checkpoint_id.strip():
        return False
    ckpt = checkpoint_id.strip()
    run_real = os.path.realpath(model_run_path)
    if os.path.isabs(ckpt):
        if os.path.realpath(ckpt) == run_real:
            return True
    elif base_root:
        candidate = os.path.join(base_root, ckpt)
        if os.path.realpath(candidate) == run_real:
            return True
        root_real = os.path.realpath(base_root)
        try:
            rel_run = os.path.relpath(run_real, root_real)
            if os.path.normpath(rel_run) == os.path.normpath(ckpt):
                return True
        except ValueError:
            pass
    return False


if repo_root:
    bench_path = os.path.join(repo_root, "reports", "phase1-lora-benchmark.json")
    if os.path.isfile(bench_path):
        raw_bench_text = None
        try:
            with open(bench_path, "r", encoding="utf-8") as fh:
                raw_bench_text = fh.read()
                payload = json.loads(raw_bench_text)
        except (OSError, ValueError):
            payload = None
        if (
            isinstance(payload, dict)
            and _matches_checkpoint(model_run, payload.get("checkpoint_id"), repo_root)
        ):
            t_bench = _extract_benchmark_temp(payload, repo_root, raw_bench_text)
            if t_bench is not None:
                print(repr(t_bench))
                sys.exit(0)

cal_path = os.path.join(model_run, "lora_calibration.json")
if os.path.isfile(cal_path):
    try:
        with open(cal_path, "r", encoding="utf-8") as fh:
            cal_payload = json.load(fh)
    except (OSError, ValueError):
        cal_payload = None
    if isinstance(cal_payload, dict):
        t_cal = _valid_temp(cal_payload.get("temperature"))
        if t_cal is not None:
            print(repr(t_cal))
            sys.exit(0)
PY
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
  KEV_TEMPERATURE         Optional explicit calibration temperature override (auto-loaded for local LoRA runs if unset)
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

  local resolved_temp=""
  resolved_temp="$(kevh_resolve_kev_temperature "${model_run}" "${repo_root}")"
  if [ -n "${resolved_temp}" ]; then
    export KEV_TEMPERATURE="${resolved_temp}"
    kevh_log_info "Using calibrated temperature KEV_TEMPERATURE=${KEV_TEMPERATURE}"
  fi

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
