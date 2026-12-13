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
mkdir -p "${SCRATCH_DIR}"

export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1
if [ -n "${KEVH_HF_HOME:-}" ]; then
  export HF_HOME="${KEVH_HF_HOME}"
fi

PORT_08B="${KEVH_SMOKE_PORT_08B:-18008}"
PORT_4B="${KEVH_SMOKE_PORT_4B:-18009}"
HEALTH_TIMEOUT="${KEVH_SMOKE_HEALTH_TIMEOUT:-120}"
PY="$(_kevh_python)"

KEV_PID=""
STRICT_SB="${SCRATCH_DIR}/smoke-strict-offline.sb"
LOOPBACK_SB="${SCRATCH_DIR}/smoke-loopback-offline.sb"
PAYLOAD_FILE="${SCRATCH_DIR}/smoke-payload.json"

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
    "node_context": "PR modifies m09/index.html tooltip text only; no backend write fence, no permission map, no payment formula changed.",
    "summary_zh": "本次變更僅調整前端提示文字，未涉及請款寫入鎖、權限表或金額計算邏輯。",
    "changed_files": ["m09/index.html"]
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

audit_loopback_only() {
  local root_pid="$1"
  local label="$2"
  if ! command -v lsof >/dev/null 2>&1; then
    kevh_log_info "[${label}] lsof unavailable; skipping socket audit."
    return 0
  fi
  local pids="${root_pid}"
  local child_pids
  child_pids="$(pgrep -P "${root_pid}" 2>/dev/null || true)"
  if [ -n "${child_pids}" ]; then
    pids="${pids},$(printf '%s' "${child_pids}" | tr '\n' ',' | sed 's/,$//')"
  fi
  local sockets
  sockets="$(lsof -nP -a -p "${pids}" -i 2>/dev/null | tail -n +2 || true)"
  if [ -z "${sockets}" ]; then
    kevh_log_info "[${label}] Network audit: 0 open IP sockets."
    return 0
  fi
  local non_loopback
  non_loopback="$(printf '%s\n' "${sockets}" | grep -Ev '127\.0\.0\.1|\[::1\]|localhost' || true)"
  if [ -n "${non_loopback}" ]; then
    kevh_log_error "[${label}] Detected non-loopback network socket:"
    printf '%s\n' "${non_loopback}" >&2
    return 1
  fi
  kevh_log_info "[${label}] Network audit passed: all sockets strictly loopback (127.0.0.1/::1)."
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
  if [ "${SANDBOX_STRICT_OK}" -eq 1 ]; then
    sandbox-exec -f "${STRICT_SB}" node "${runner}" --input "${PAYLOAD_FILE}" >"${out_file}"
  else
    node "${runner}" --input "${PAYLOAD_FILE}" >"${out_file}"
  fi

  validate_smoke_response "${label}" "laya_onnx_batch" "${out_file}"
}

run_kev_smoke "0.8b" "${PORT_08B}"
run_kev_smoke "4b" "${PORT_4B}"
run_laya_smoke

kevh_log_info "ALL 3 MODELS PASSED OFFLINE SMOKE TEST (mode=${OFFLINE_PROOF_MODE})."
