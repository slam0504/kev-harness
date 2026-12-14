#!/usr/bin/env bash
# Offline 3-model smoke test for kev-0.8b, kev-4b, and laya-multilingual.
# Verifies Choice / Score / Noul primitives, strict separation of score vs
# answer_confidence, one-question-per-row isolation for Kev, and zero outbound
# network connections.

set -euo pipefail

if [ -d "/opt/homebrew/bin" ]; then
  export PATH="/opt/homebrew/bin:${PATH}"
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/_lib.sh
source "${SCRIPT_DIR}/_lib.sh"

REPO_ROOT="$(kevh_repo_root)"
SCRATCH_DIR="${REPO_ROOT}/.scratch"
PORT_08B="${KEVH_SMOKE_PORT_08B:-18008}"
PORT_4B="${KEVH_SMOKE_PORT_4B:-18009}"
HEALTH_TIMEOUT="${KEVH_SMOKE_HEALTH_TIMEOUT:-120}"
PY="$(_kevh_python)"
KEV_PID=""
STRICT_SB="${SCRATCH_DIR}/smoke-strict-offline.sb"
LOOPBACK_SB="${SCRATCH_DIR}/smoke-loopback-offline.sb"
PAYLOAD_FILE="${SCRATCH_DIR}/smoke-payload.json"
SANDBOX_STRICT_OK=0
SANDBOX_LOOPBACK_OK=0
OFFLINE_PROOF_MODE=""

stop_kev() {
  if [ -n "${KEV_PID}" ]; then
    if kill -0 "${KEV_PID}" 2>/dev/null; then
      kevh_log_info "Stopping kev.serve (pid ${KEV_PID})..."
      # Kill child processes first (uv run -> python -m kev.serve)
      pkill -TERM -P "${KEV_PID}" 2>/dev/null || true
      kill -TERM "${KEV_PID}" 2>/dev/null || true
      local i=0
      while [ "$i" -lt 20 ] && kill -0 "${KEV_PID}" 2>/dev/null; do
        sleep 0.25
        i=$((i + 1))
      done
      if kill -0 "${KEV_PID}" 2>/dev/null; then
        pkill -KILL -P "${KEV_PID}" 2>/dev/null || true
        kill -KILL "${KEV_PID}" 2>/dev/null || true
      fi
      wait "${KEV_PID}" 2>/dev/null || true
    fi
    KEV_PID=""
  fi
}

cleanup() {
  stop_kev
}

_collect_descendant_pids() {
  local queue="$1"
  local seen="$1"
  local next=""
  local p children c
  while [ -n "${queue}" ]; do
    next=""
    for p in ${queue}; do
      children="$(pgrep -P "${p}" 2>/dev/null || true)"
      for c in ${children}; do
        case ",${seen}," in
          *,"${c}",*) ;;
          *)
            seen="${seen},${c}"
            next="${next} ${c}"
            ;;
        esac
      done
    done
    queue="${next# }"
  done
  printf '%s\n' "${seen}"
}

_parse_lsof_loopback() {
  local lsof_stdout_file="$1"
  "${PY}" - "${lsof_stdout_file}" <<'PY'
import sys

path = sys.argv[1]
with open(path, "r", encoding="utf-8") as fh:
    lines = [ln.strip() for ln in fh if ln.strip()]

if not lines:
    sys.exit(0)

if lines[0].startswith("COMMAND"):
    lines = lines[1:]

LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}

def is_loopback_hostport(hp: str) -> bool:
    if not hp:
        return False
    if hp.startswith("["):
        idx = hp.find("]:")
        if idx == -1:
            return False
        host = hp[1:idx]
        port = hp[idx + 2 :]
    else:
        if ":" not in hp:
            return False
        host, port = hp.rsplit(":", 1)
    if host not in LOOPBACK_HOSTS:
        return False
    if not port or (port != "*" and not port.isdigit()):
        return False
    return True

def is_loopback_endpoint(ep: str) -> bool:
    if "->" in ep:
        parts = ep.split("->")
        if len(parts) != 2:
            return False
        return is_loopback_hostport(parts[0]) and is_loopback_hostport(parts[1])
    return is_loopback_hostport(ep)

bad_lines = []
for ln in lines:
    tokens = ln.split()
    if len(tokens) < 1:
        continue
    if tokens[-1].startswith("(") and tokens[-1].endswith(")"):
        if len(tokens) < 2:
            bad_lines.append(ln)
            continue
        endpoint = tokens[-2]
    else:
        endpoint = tokens[-1]
    if not is_loopback_endpoint(endpoint):
        bad_lines.append(ln)

if bad_lines:
    for bad in bad_lines:
        print(bad, file=sys.stderr)
    sys.exit(1)
PY
}

# Exit codes for audit_loopback_only:
#   0: target process is alive and all IP sockets (local & remote) are loopback (or 0 IP sockets, no lsof errors)
#   3: ONLY when ! kill -0 "$root_pid" is confirmed BEFORE running lsof (process already exited naturally)
#   1: any security violation (non-loopback/wildcard/unparseable socket) or tool/audit error (never returns 3 after lsof)
audit_loopback_only() {
  local root_pid="${1:-}"
  local label="${2:-audit}"
  local quiet="${3:-0}"

  if ! command -v lsof >/dev/null 2>&1; then
    kevh_log_error "[${label}] lsof unavailable; cannot audit network sockets (fail-closed)."
    return 1
  fi
  if [ -z "${root_pid}" ]; then
    kevh_log_error "[${label}] Target process PID is unset; cannot audit sockets (fail-closed)."
    return 1
  fi
  if ! kill -0 "${root_pid}" 2>/dev/null; then
    if [ "${quiet}" -eq 0 ]; then
      kevh_log_error "[${label}] Target process (pid=${root_pid}) is not running; cannot audit sockets."
    fi
    return 3
  fi

  local pids
  pids="$(_collect_descendant_pids "${root_pid}")"

  local tmp_base="${TMPDIR:-/tmp}"
  if [ -d "${SCRATCH_DIR}" ]; then
    tmp_base="${SCRATCH_DIR}"
  fi
  local stdout_file stderr_file lsof_rc=0
  stdout_file="$(mktemp "${tmp_base}/kevh_lsof_out.XXXXXX")"
  stderr_file="$(mktemp "${tmp_base}/kevh_lsof_err.XXXXXX")"

  lsof -w -nP -a -p "${pids}" -i >"${stdout_file}" 2>"${stderr_file}" || lsof_rc=$?

  if [ -s "${stderr_file}" ]; then
    kevh_log_error "[${label}] lsof emitted stderr (fail-closed):"
    cat "${stderr_file}" >&2
    rm -f "${stdout_file}" "${stderr_file}"
    return 1
  fi
  if [ "${lsof_rc}" -ne 0 ] && [ "${lsof_rc}" -ne 1 ]; then
    kevh_log_error "[${label}] lsof failed with exit code ${lsof_rc} (fail-closed)."
    rm -f "${stdout_file}" "${stderr_file}"
    return 1
  fi
  if [ "${lsof_rc}" -eq 1 ]; then
    if [ ! -s "${stdout_file}" ]; then
      rm -f "${stdout_file}" "${stderr_file}"
      if ! kill -0 "${root_pid}" 2>/dev/null; then
        kevh_log_error "[${label}] Target process (pid=${root_pid}) exited before/during socket audit (fail-closed)."
        return 1
      fi
      if [ "${quiet}" -eq 0 ]; then
        kevh_log_info "[${label}] Network audit: 0 open IP sockets."
      fi
      return 0
    fi
    kevh_log_error "[${label}] lsof exited 1 with non-empty stdout (fail-closed)."
    rm -f "${stdout_file}" "${stderr_file}"
    return 1
  fi

  if ! _parse_lsof_loopback "${stdout_file}"; then
    kevh_log_error "[${label}] Detected non-loopback or unparseable network socket (fail-closed)."
    rm -f "${stdout_file}" "${stderr_file}"
    return 1
  fi
  rm -f "${stdout_file}" "${stderr_file}"

  if ! kill -0 "${root_pid}" 2>/dev/null; then
    kevh_log_error "[${label}] Target process (pid=${root_pid}) exited during socket audit (fail-closed)."
    return 1
  fi
  if [ "${quiet}" -eq 0 ]; then
    kevh_log_info "[${label}] Network audit passed: all sockets strictly loopback (127.0.0.1/::1/localhost)."
  fi
  return 0
}

validate_smoke_response() {
  local model_label="$1"
  local expected_isolation="$2"
  local response_file="$3"

  "${PY}" - "${model_label}" "${expected_isolation}" "${response_file}" <<'PY'
import json
import sys

model_label, expected_isolation, path = sys.argv[1:4]
with open(path, "r", encoding="utf-8") as fh:
    data = json.load(fh)

answers = data.get("answers")
assert isinstance(answers, dict), f"{model_label}: missing answers dict"
for qid in ("q_choice", "q_score", "q_noul"):
    assert qid in answers, f"{model_label}: missing answer {qid}"

if expected_isolation == "one_question_per_request":
    assert data.get("isolation_mode") == "one_question_per_request", f"{model_label}: wrong isolation_mode"
    assert data.get("request_count") == 3, f"{model_label}: expected 3 isolated requests"

# Choice check
c = answers["q_choice"]
assert c["type"] == "choice", f"{model_label}: q_choice wrong type"
assert c["choice"] in ("simple", "medium", "complex"), f"{model_label}: invalid choice {c['choice']}"
assert 0.0 <= float(c["answer_confidence"]) <= 1.0
assert 0.0 <= float(c["entropy_confidence"]) <= 1.0
assert abs(sum(c["probabilities"].values()) - 1.0) < 0.05

# Score check — strictly separate score and answer_confidence
s = answers["q_score"]
assert s["type"] == "score", f"{model_label}: q_score wrong type"
assert isinstance(s["score"], (int, float)) and 0.0 <= float(s["score"]) <= 3.0
assert isinstance(s["answer_confidence"], (int, float)) and 0.0 <= float(s["answer_confidence"]) <= 1.0
assert isinstance(s["entropy_confidence"], (int, float)) and 0.0 <= float(s["entropy_confidence"]) <= 1.0
assert "score" in s and "answer_confidence" in s
assert abs(sum(s["probabilities"].values()) - 1.0) < 0.05

# Noul check
n = answers["q_noul"]
assert n["type"] == "noul", f"{model_label}: q_noul wrong type"
assert isinstance(n["noul"], (int, float)) and 0.0 <= float(n["noul"]) <= 1.0
assert isinstance(n["answer_confidence"], (int, float)) and 0.0 <= float(n["answer_confidence"]) <= 1.0
assert "true" in n["probabilities"] and "false" in n["probabilities"]

summary = {
    "model": model_label,
    "status": "PASS",
    "choice": {"choice": c["choice"], "answer_confidence": c["answer_confidence"]},
    "score": {
        "score": s["score"],
        "answer_confidence": s["answer_confidence"],
        "entropy_confidence": s["entropy_confidence"],
    },
    "noul": {"noul": n["noul"], "answer_confidence": n["answer_confidence"]},
}
print(json.dumps(summary, ensure_ascii=False))
PY
}

run_kev_smoke() {
  local size="$1"
  local port="$2"
  local label="kev-${size}"
  local log_file="${SCRATCH_DIR}/smoke-${label}.log"
  local out_file="${SCRATCH_DIR}/smoke-${label}-out.json"

  kevh_log_info "=== Smoke testing ${label} on 127.0.0.1:${port} ==="
  if [ "${SANDBOX_LOOPBACK_OK}" -eq 1 ]; then
    sandbox-exec -f "${LOOPBACK_SB}" bash "${SCRIPT_DIR}/serve_kev.sh" "${size}" "${port}" >"${log_file}" 2>&1 &
  else
    bash "${SCRIPT_DIR}/serve_kev.sh" "${size}" "${port}" >"${log_file}" 2>&1 &
  fi
  KEV_PID="$!"

  if ! bash "${SCRIPT_DIR}/health_check.sh" "${port}" "${HEALTH_TIMEOUT}"; then
    kevh_log_error "${label} failed health check; last 30 lines of server log:"
    tail -n 30 "${log_file}" >&2 || true
    stop_kev
    return 1
  fi

  audit_loopback_only "${KEV_PID}" "${label}"

  if [ "${SANDBOX_LOOPBACK_OK}" -eq 1 ]; then
    sandbox-exec -f "${LOOPBACK_SB}" "${PY}" -m kevh.clients.kev_client \
      --port "${port}" --input "${PAYLOAD_FILE}" >"${out_file}"
  else
    "${PY}" -m kevh.clients.kev_client \
      --port "${port}" --input "${PAYLOAD_FILE}" >"${out_file}"
  fi

  audit_loopback_only "${KEV_PID}" "${label}-post-infer"
  validate_smoke_response "${label}" "one_question_per_request" "${out_file}"
  stop_kev
}

run_laya_smoke() {
  local label="laya-multilingual"
  local out_file="${SCRATCH_DIR}/smoke-${label}-out.json"
  local runner="${REPO_ROOT}/src/kevh/clients/laya_runner.mjs"

  kevh_log_info "=== Smoke testing ${label} (offline ONNX) ==="
  if [ "${SANDBOX_STRICT_OK:-0}" -eq 1 ]; then
    sandbox-exec -f "${STRICT_SB}" node "${runner}" --input "${PAYLOAD_FILE}" >"${out_file}"
  else
    if ! command -v lsof >/dev/null 2>&1; then
      kevh_log_error "[${label}] sandbox-exec unavailable and lsof unavailable; cannot verify offline execution (fail-closed)."
      return 1
    fi
    node "${runner}" --input "${PAYLOAD_FILE}" >"${out_file}" &
    local laya_pid="$!"
    local audit_checks=0
    local audit_failed=0
    local rc=0
    local laya_rc=0
    while kill -0 "${laya_pid}" 2>/dev/null; do
      rc=0
      audit_loopback_only "${laya_pid}" "${label}" 1 || rc=$?
      if [ "${rc}" -eq 0 ]; then
        audit_checks=$((audit_checks + 1))
      elif [ "${rc}" -eq 3 ]; then
        break
      else
        audit_failed=1
        kevh_log_error "[${label}] Live network audit failed during Laya fallback execution (rc=${rc}, fail-closed)."
        kill -TERM "${laya_pid}" 2>/dev/null || true
        break
      fi
      sleep 0.05
    done
    wait "${laya_pid}" || laya_rc=$?
    if [ "${audit_failed}" -ne 0 ]; then
      return 1
    fi
    if [ "${laya_rc}" -ne 0 ]; then
      return "${laya_rc}"
    fi
    if [ "${audit_checks}" -lt 1 ]; then
      kevh_log_error "[${label}] No live network audit completed while Laya was running without sandbox-exec (fail-closed)."
      return 1
    fi
    kevh_log_info "[${label}] Fallback live network audit passed (${audit_checks} checks)."
  fi

  validate_smoke_response "${label}" "laya_onnx_batch" "${out_file}"
}

smoke_test_main() {
  mkdir -p "${SCRATCH_DIR}"

  export HF_HUB_OFFLINE=1
  export TRANSFORMERS_OFFLINE=1
  if [ -n "${KEVH_HF_HOME:-}" ]; then
    export HF_HOME="${KEVH_HF_HOME}"
  fi

  trap cleanup EXIT INT TERM

  cat > "${STRICT_SB}" <<'SB'
(version 1)
(allow default)
(deny network*)
SB

  cat > "${LOOPBACK_SB}" <<'SB'
(version 1)
(allow default)
(deny network*)
(allow network-bind (local ip "localhost:*"))
(allow network-inbound (local ip "localhost:*"))
(allow network-outbound (remote ip "localhost:*"))
SB

  cat > "${PAYLOAD_FILE}" <<'JSON'
{
  "state": {
    "node_context": "PR modifies ui/tooltip.html tooltip text only; no backend write fence, no permission map, no payment formula changed.",
    "summary_zh": "本次變更僅調整前端提示文字，未涉及後端寫入鎖、權限表或金額計算邏輯。",
    "changed_files": ["ui/tooltip.html"]
  },
  "questions": {
    "q_choice": {
      "type": "choice",
      "instructions": "Classify the engineering complexity of this change.",
      "criteria": {
        "simple": "Single-file cosmetic or wording adjustment",
        "medium": "Multi-file functional change within one module",
        "complex": "Cross-module architectural or high-risk logic change"
      }
    },
    "q_score": {
      "type": "score",
      "instructions": "Rate how relevant this snippet is to backend write-lock concurrency rules.",
      "criteria": [
        "irrelevant: unrelated UI wording",
        "weak: mentions module indirectly",
        "relevant: discusses write lock behavior",
        "highly_relevant: defines write fence contract"
      ]
    },
    "q_noul": {
      "type": "noul",
      "instructions": "Does this change modify backend write-lock or payment logic?"
    }
  }
}
JSON

  # Probe sandbox-exec feasibility on this host/environment.
  SANDBOX_STRICT_OK=0
  SANDBOX_LOOPBACK_OK=0
  if command -v sandbox-exec >/dev/null 2>&1; then
    if sandbox-exec -f "${STRICT_SB}" /usr/bin/true >/dev/null 2>&1; then
      SANDBOX_STRICT_OK=1
    fi
    if sandbox-exec -f "${LOOPBACK_SB}" /usr/bin/true >/dev/null 2>&1; then
      SANDBOX_LOOPBACK_OK=1
    fi
  fi

  if [ "${SANDBOX_STRICT_OK}" -eq 1 ] && [ "${SANDBOX_LOOPBACK_OK}" -eq 1 ]; then
    OFFLINE_PROOF_MODE="sandbox_exec_and_lsof_audit"
  else
    OFFLINE_PROOF_MODE="env_offline_plus_lsof_audit"
  fi
  kevh_log_info "Offline proof mode: ${OFFLINE_PROOF_MODE} (sandbox_strict=${SANDBOX_STRICT_OK}, sandbox_loopback=${SANDBOX_LOOPBACK_OK})"

  run_kev_smoke "0.8b" "${PORT_08B}"
  run_kev_smoke "4b" "${PORT_4B}"
  run_laya_smoke

  kevh_log_info "ALL 3 MODELS PASSED OFFLINE SMOKE TEST (mode=${OFFLINE_PROOF_MODE})."
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  smoke_test_main "$@"
fi
