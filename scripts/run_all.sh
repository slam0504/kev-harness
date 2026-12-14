#!/usr/bin/env bash
# End-to-end verification runner for kev-harness (Bash 3.2 compatible).
#
# Exit codes:
#   0  All required verification steps passed (no --skip-smoke)
#   1  One or more verification steps failed, or --skip-smoke was used
#   2  Usage error or missing/invalid --baseline path

set -euo pipefail

case ":${PATH}:" in
  *:/opt/homebrew/bin:*) ;;
  *)
    if [ -d "/opt/homebrew/bin" ]; then
      PATH="/opt/homebrew/bin:${PATH}"
    fi
    ;;
esac
case ":${PATH}:" in
  *:/usr/sbin:*) ;;
  *)
    if [ -d "/usr/sbin" ]; then
      PATH="${PATH}:/usr/sbin"
    fi
    ;;
esac
case ":${PATH}:" in
  *:/sbin:*) ;;
  *)
    if [ -d "/sbin" ]; then
      PATH="${PATH}:/sbin"
    fi
    ;;
esac
export PATH

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/_lib.sh
source "${SCRIPT_DIR}/_lib.sh"

REPO_ROOT="$(kevh_repo_root)"
SCRATCH_DIR="${REPO_ROOT}/.scratch"
RUN_START_SNAPSHOT="${SCRATCH_DIR}/ro-run-start.json"
URL_ALLOWLIST_PATH="${REPO_ROOT}/config/secret_url_allowlist.json"
DEFAULT_BASELINE="../workflow-records/kev-harness-p1/ro-baseline-pre-m1-v3.json"

usage() {
  cat >&2 <<'EOF'
Usage: scripts/run_all.sh [--public] [--baseline <path>] [--skip-smoke] [-h|--help]

Options:
  --public           Public-only mode: export KEV_HARNESS_PRIVATE_DIR="", skip
                     external baseline requirement, run public dataset check,
                     and emit explicit [SKIP] private-only notices for private steps.
  --baseline <path>  Immutable pre-M1 readonly baseline JSON
                     (default: ../workflow-records/kev-harness-p1/ro-baseline-pre-m1-v3.json;
                     relative paths are resolved relative to repo root).
  --skip-smoke       Development-only: skip smoke_test.sh, emit explicit SKIP
                     warning, and force final exit code 1.
  -h, --help         Show this help message and exit 0.

Exit codes:
  0  All required steps passed
  1  Any step failed or --skip-smoke was supplied
  2  CLI usage error or invalid/missing baseline file
EOF
}

BASELINE_RAW="${DEFAULT_BASELINE}"
SKIP_SMOKE=0
PUBLIC_MODE=0

while [ "$#" -gt 0 ]; do
  case "$1" in
    --public)
      PUBLIC_MODE=1
      shift
      ;;
    --baseline)
      if [ "$#" -lt 2 ] || [ -z "${2:-}" ]; then
        usage
        kevh_die 2 "--baseline requires a non-empty file path."
      fi
      BASELINE_RAW="$2"
      shift 2
      ;;
    --baseline=*)
      BASELINE_RAW="${1#--baseline=}"
      if [ -z "${BASELINE_RAW}" ]; then
        usage
        kevh_die 2 "--baseline requires a non-empty file path."
      fi
      shift
      ;;
    --skip-smoke)
      SKIP_SMOKE=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      usage
      kevh_die 2 "Unknown or unexpected argument: $1"
      ;;
  esac
done

if [ "${PUBLIC_MODE}" -eq 1 ]; then
  export KEV_HARNESS_PRIVATE_DIR=""
fi

if [ -L "${SCRATCH_DIR}" ]; then
  kevh_die 2 "Scratch directory must not be a symlink: ${SCRATCH_DIR}"
fi
if [ -e "${SCRATCH_DIR}" ] && [ ! -d "${SCRATCH_DIR}" ]; then
  kevh_die 2 "Scratch path exists and is not a directory: ${SCRATCH_DIR}"
fi
mkdir -p "${SCRATCH_DIR}"

if [ -L "${RUN_START_SNAPSHOT}" ]; then
  kevh_die 2 "Run-start snapshot path must not be a symlink: ${RUN_START_SNAPSHOT}"
fi
if [ -e "${RUN_START_SNAPSHOT}" ] && [ ! -f "${RUN_START_SNAPSHOT}" ]; then
  kevh_die 2 "Run-start snapshot path exists and is not a regular file: ${RUN_START_SNAPSHOT}"
fi

BASELINE_CANDIDATE=""
if [ "${PUBLIC_MODE}" -eq 0 ]; then
  case "${BASELINE_RAW}" in
    /*) BASELINE_CANDIDATE="${BASELINE_RAW}" ;;
    *)  BASELINE_CANDIDATE="${REPO_ROOT}/${BASELINE_RAW}" ;;
  esac

  if [ ! -f "${BASELINE_CANDIDATE}" ]; then
    kevh_die 2 "Baseline file does not exist or is not a regular file: ${BASELINE_CANDIDATE}"
  fi
fi

PYTEST_BIN="${KEVH_RUN_ALL_PYTEST_BIN:-${REPO_ROOT}/.venv/bin/pytest}"
SMOKE_SCRIPT="${KEVH_RUN_ALL_SMOKE_SCRIPT:-${REPO_ROOT}/scripts/smoke_test.sh}"
VERIFY_BENCH_SCRIPT="${KEVH_RUN_ALL_VERIFY_BENCH_SCRIPT:-${REPO_ROOT}/scripts/verify_benchmark.py}"
VERIFY_L2_SCRIPT="${KEVH_RUN_ALL_VERIFY_L2_SCRIPT:-${REPO_ROOT}/scripts/verify_l2_baseline.py}"
VERIFY_RULINGS_SCRIPT="${KEVH_RUN_ALL_VERIFY_RULINGS_SCRIPT:-${REPO_ROOT}/scripts/verify_ruling_audit_pack.py}"
BUILD_DATASET_SCRIPT="${KEVH_RUN_ALL_BUILD_DATASET_SCRIPT:-${REPO_ROOT}/scripts/build_dataset.py}"
VERIFY_SPECS_SCRIPT="${KEVH_RUN_ALL_VERIFY_SPECS_SCRIPT:-${REPO_ROOT}/scripts/verify_specs.py}"
SECRET_SCAN_SCRIPT="${KEVH_RUN_ALL_SECRET_SCAN_SCRIPT:-${REPO_ROOT}/scripts/secret_scan.py}"
CHECK_READONLY_SCRIPT="${KEVH_RUN_ALL_CHECK_READONLY_SCRIPT:-${REPO_ROOT}/scripts/check_readonly.sh}"

if [ -x "${REPO_ROOT}/.venv/bin/python" ]; then
  PYTHON_BIN="${REPO_ROOT}/.venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
  PYTHON_BIN="$(command -v python3)"
else
  kevh_die 1 "python3 interpreter not found."
fi
VERIFY_PYTHON_BIN="${KEVH_RUN_ALL_PYTHON_BIN:-${PYTHON_BIN}}"

resolve_repo_path() {
  local raw="$1"
  case "${raw}" in
    /*) printf '%s\n' "${raw}" ;;
    *)  printf '%s\n' "${REPO_ROOT}/${raw}" ;;
  esac
}

resolve_overlay_data_path() {
  local rel="$1"
  if [ "${PUBLIC_MODE}" -eq 1 ]; then
    resolve_repo_path "${rel}"
    return 0
  fi
  "${PYTHON_BIN}" - "${REPO_ROOT}" "${rel}" <<'PY'
from pathlib import Path
import sys
repo_root = Path(sys.argv[1]).resolve()
rel = sys.argv[2]
src_dir = str(repo_root / "src")
if src_dir not in sys.path:
    sys.path.insert(0, src_dir)
from kevh import overlay
print(overlay.resolve_data_path(rel, repo_root=repo_root))
PY
}

if [ -n "${KEVH_RUN_ALL_PHASE1_REPORT_PATH:-}" ]; then
  PHASE1_REPORT_PATH="$(resolve_repo_path "${KEVH_RUN_ALL_PHASE1_REPORT_PATH}")"
else
  PHASE1_REPORT_PATH="$(resolve_overlay_data_path "reports/phase1-ece-benchmark.json")"
fi
if [ -n "${KEVH_RUN_ALL_L2_REPORT_PATH:-}" ]; then
  L2_REPORT_PATH="$(resolve_repo_path "${KEVH_RUN_ALL_L2_REPORT_PATH}")"
else
  L2_REPORT_PATH="$(resolve_overlay_data_path "reports/l2-baseline-benchmark.json")"
fi
if [ -n "${KEVH_RUN_ALL_LORA_REPORT_PATH:-}" ]; then
  LORA_REPORT_PATH="$(resolve_repo_path "${KEVH_RUN_ALL_LORA_REPORT_PATH}")"
else
  LORA_REPORT_PATH="$(resolve_overlay_data_path "reports/phase1-lora-benchmark.json")"
fi
if [ -n "${KEVH_RUN_ALL_RULING_PACK_PATH:-}" ]; then
  RULING_PACK_PATH="$(resolve_repo_path "${KEVH_RUN_ALL_RULING_PACK_PATH}")"
else
  RULING_PACK_PATH="$(resolve_overlay_data_path "reports/ruling-audit-pack.json")"
fi
READONLY_GO_ALLOW_PATH="${KEVH_RUN_ALL_READONLY_ALLOW_PATH:-ai-harness/skills/review-pr.md}"

BASELINE_PATH=""
if [ "${PUBLIC_MODE}" -eq 0 ]; then
  guard_rc=0
  BASELINE_PATH="$("${PYTHON_BIN}" - "${BASELINE_CANDIDATE}" "${RUN_START_SNAPSHOT}" "${SCRATCH_DIR}" <<'PY'
import os
import sys

baseline_path = sys.argv[1]
run_start_path = sys.argv[2]
scratch_dir = sys.argv[3]

if os.path.islink(scratch_dir):
    print(f"[ERROR] Scratch directory must not be a symlink: {scratch_dir}", file=sys.stderr)
    sys.exit(2)

if os.path.islink(run_start_path):
    print(f"[ERROR] Run-start snapshot path must not be a symlink: {run_start_path}", file=sys.stderr)
    sys.exit(2)

baseline_real = os.path.realpath(baseline_path)
run_start_real = os.path.realpath(run_start_path)

if baseline_real == run_start_real:
    print(
        f"[ERROR] --baseline must not resolve to .scratch/ro-run-start.json ({run_start_real}): {baseline_path}",
        file=sys.stderr,
    )
    sys.exit(2)

if os.path.exists(run_start_path) and os.path.samefile(baseline_path, run_start_path):
    print(
        f"[ERROR] --baseline and .scratch/ro-run-start.json refer to the same file: {baseline_path}",
        file=sys.stderr,
    )
    sys.exit(2)

if not os.path.isfile(baseline_real):
    print(f"[ERROR] Baseline file does not exist or is not a regular file: {baseline_real}", file=sys.stderr)
    sys.exit(2)

print(baseline_real)
PY
)" || guard_rc=$?

  if [ "${guard_rc}" -ne 0 ]; then
    if [ "${guard_rc}" -eq 2 ]; then
      exit 2
    fi
    kevh_die 2 "Baseline/snapshot path validation failed (exit=${guard_rc})."
  fi
fi

STEP_NAMES=()
STEP_STATUSES=()
STEP_CODES=()
PASSED_STEPS=()
FAILED_STEPS=()
SKIPPED_STEPS=()

record_step() {
  local name="$1"
  local status="$2"
  local code="$3"
  STEP_NAMES+=("${name}")
  STEP_STATUSES+=("${status}")
  STEP_CODES+=("${code}")
  case "${status}" in
    PASS) PASSED_STEPS+=("${name}") ;;
    FAIL) FAILED_STEPS+=("${name}") ;;
    SKIP) SKIPPED_STEPS+=("${name}") ;;
  esac
}

if [ "${PUBLIC_MODE}" -eq 1 ]; then
  PLANNED_STEPS=(
    "readonly_snapshot"
    "pytest"
    "smoke_test"
    "verify_benchmark_phase1"
    "verify_l2_baseline"
    "verify_benchmark_lora"
    "verify_ruling_audit_pack"
    "verify_public_dataset"
    "verify_spec_workflow_rag"
    "verify_spec_gas_review_pr"
    "secret_scan"
    "readonly_compare_baseline"
    "readonly_compare_run_start"
  )
else
  PLANNED_STEPS=(
    "readonly_snapshot"
    "pytest"
    "smoke_test"
    "verify_benchmark_phase1"
    "verify_l2_baseline"
    "verify_benchmark_lora"
    "verify_ruling_audit_pack"
    "verify_spec_workflow_rag"
    "verify_spec_gas_review_pr"
    "secret_scan"
    "readonly_compare_baseline"
    "readonly_compare_run_start"
  )
fi
TOTAL_STEPS="${#PLANNED_STEPS[@]}"
CURRENT_STEP=0

run_step_banner() {
  local name="$1"
  CURRENT_STEP=$((CURRENT_STEP + 1))
  kevh_log_info "=== Step ${CURRENT_STEP}/${TOTAL_STEPS}: ${name} ==="
}

skip_private_step() {
  local name="$1"
  local reason="$2"
  echo "[SKIP] private-only: ${reason}"
  record_step "${name}" "SKIP" "0"
}

# readonly_snapshot (never overwrites --baseline)
run_step_banner "readonly_snapshot"
step_rc=0
if [ "${PUBLIC_MODE}" -eq 1 ]; then
  bash "${CHECK_READONLY_SCRIPT}" snapshot "${RUN_START_SNAPSHOT}" --force --public || step_rc=$?
else
  bash "${CHECK_READONLY_SCRIPT}" snapshot "${RUN_START_SNAPSHOT}" --force || step_rc=$?
fi
if [ "${step_rc}" -eq 0 ]; then
  record_step "readonly_snapshot" "PASS" "${step_rc}"
else
  kevh_log_error "Step 'readonly_snapshot' failed (exit=${step_rc})."
  record_step "readonly_snapshot" "FAIL" "${step_rc}"
fi

# pytest
run_step_banner "pytest"
step_rc=0
if [ "${PUBLIC_MODE}" -eq 1 ]; then
  "${PYTEST_BIN}" "${REPO_ROOT}/tests" -q -rs || step_rc=$?
else
  "${PYTEST_BIN}" "${REPO_ROOT}/tests" -q || step_rc=$?
fi
if [ "${step_rc}" -eq 0 ]; then
  record_step "pytest" "PASS" "${step_rc}"
else
  kevh_log_error "Step 'pytest' failed (exit=${step_rc})."
  record_step "pytest" "FAIL" "${step_rc}"
fi

# smoke_test
run_step_banner "smoke_test"
if [ "${SKIP_SMOKE}" -eq 1 ]; then
  kevh_log_error "[WARN] --skip-smoke 指定：略過 (SKIP) smoke_test.sh；此執行僅供開發用途，最終將強制回傳退出碼 1。"
  record_step "smoke_test" "SKIP" "1"
elif [ "${PUBLIC_MODE}" -eq 1 ]; then
  skip_private_step "smoke_test" "requires local vendor/kev, .models/laya-multilingual, and private m09 smoke payload"
else
  step_rc=0
  (
    if [ -z "${KEVH_VENDOR_DIR:-}" ] && [ ! -e "${REPO_ROOT}/vendor/kev" ] && [ -e "${REPO_ROOT}/../kev-harness/vendor/kev" ]; then
      export KEVH_VENDOR_DIR="${REPO_ROOT}/../kev-harness/vendor"
    fi
    if [ -z "${KEVH_MODELS_DIR:-}" ] && [ ! -e "${REPO_ROOT}/.models/laya-multilingual" ] && [ -e "${REPO_ROOT}/../kev-harness/.models/laya-multilingual" ]; then
      export KEVH_MODELS_DIR="${REPO_ROOT}/../kev-harness/.models"
    fi
    if [ -z "${NODE_PATH:-}" ] && [ ! -e "${REPO_ROOT}/node_modules" ] && [ -e "${REPO_ROOT}/../kev-harness/node_modules" ]; then
      export NODE_PATH="${REPO_ROOT}/../kev-harness/node_modules"
    fi
    bash "${SMOKE_SCRIPT}"
  ) || step_rc=$?
  if [ "${step_rc}" -eq 0 ]; then
    record_step "smoke_test" "PASS" "${step_rc}"
  else
    kevh_log_error "Step 'smoke_test' failed (exit=${step_rc})."
    record_step "smoke_test" "FAIL" "${step_rc}"
  fi
fi

# verify_benchmark_phase1
run_step_banner "verify_benchmark_phase1"
if [ "${PUBLIC_MODE}" -eq 1 ]; then
  skip_private_step "verify_benchmark_phase1" "depends on private reports/phase1-ece-benchmark.json"
else
  step_rc=0
  "${VERIFY_PYTHON_BIN}" "${VERIFY_BENCH_SCRIPT}" "${PHASE1_REPORT_PATH}" || step_rc=$?
  if [ "${step_rc}" -eq 0 ]; then
    record_step "verify_benchmark_phase1" "PASS" "${step_rc}"
  else
    kevh_log_error "Step 'verify_benchmark_phase1' failed (exit=${step_rc})."
    record_step "verify_benchmark_phase1" "FAIL" "${step_rc}"
  fi
fi

# verify_l2_baseline
run_step_banner "verify_l2_baseline"
if [ "${PUBLIC_MODE}" -eq 1 ]; then
  skip_private_step "verify_l2_baseline" "depends on private reports/l2-baseline-benchmark.json and data/golden/all.jsonl"
else
  step_rc=0
  "${VERIFY_PYTHON_BIN}" "${VERIFY_L2_SCRIPT}" "${L2_REPORT_PATH}" || step_rc=$?
  if [ "${step_rc}" -eq 0 ]; then
    record_step "verify_l2_baseline" "PASS" "${step_rc}"
  else
    kevh_log_error "Step 'verify_l2_baseline' failed (exit=${step_rc})."
    record_step "verify_l2_baseline" "FAIL" "${step_rc}"
  fi
fi

# verify_benchmark_lora
run_step_banner "verify_benchmark_lora"
VERIFY_BENCH_LORA_RC=0
if [ "${PUBLIC_MODE}" -eq 1 ]; then
  skip_private_step "verify_benchmark_lora" "depends on private reports/phase1-lora-benchmark.json and reports/l2-baseline-benchmark.json"
else
  step_rc=0
  "${VERIFY_PYTHON_BIN}" "${VERIFY_BENCH_SCRIPT}" "${LORA_REPORT_PATH}" --l2-baseline "${L2_REPORT_PATH}" || step_rc=$?
  VERIFY_BENCH_LORA_RC="${step_rc}"
  if [ "${step_rc}" -eq 0 ]; then
    record_step "verify_benchmark_lora" "PASS" "${step_rc}"
  else
    kevh_log_error "Step 'verify_benchmark_lora' failed (exit=${step_rc})."
    record_step "verify_benchmark_lora" "FAIL" "${step_rc}"
  fi
fi

# verify_ruling_audit_pack
run_step_banner "verify_ruling_audit_pack"
if [ "${PUBLIC_MODE}" -eq 1 ]; then
  skip_private_step "verify_ruling_audit_pack" "depends on private reports/ruling-audit-pack.json and ai-harness"
else
  step_rc=0
  "${VERIFY_PYTHON_BIN}" "${VERIFY_RULINGS_SCRIPT}" "${RULING_PACK_PATH}" || step_rc=$?
  if [ "${step_rc}" -eq 0 ]; then
    record_step "verify_ruling_audit_pack" "PASS" "${step_rc}"
  else
    kevh_log_error "Step 'verify_ruling_audit_pack' failed (exit=${step_rc})."
    record_step "verify_ruling_audit_pack" "FAIL" "${step_rc}"
  fi
fi

# verify_public_dataset (public mode only; preserves exact 12-step full mode contract)
if [ "${PUBLIC_MODE}" -eq 1 ]; then
  run_step_banner "verify_public_dataset"
  step_rc=0
  "${VERIFY_PYTHON_BIN}" "${BUILD_DATASET_SCRIPT}" --public --check || step_rc=$?
  if [ "${step_rc}" -eq 0 ]; then
    record_step "verify_public_dataset" "PASS" "${step_rc}"
  else
    kevh_log_error "Step 'verify_public_dataset' failed (exit=${step_rc})."
    record_step "verify_public_dataset" "FAIL" "${step_rc}"
  fi
fi

# verify_spec_workflow_rag
run_step_banner "verify_spec_workflow_rag"
step_rc=0
"${VERIFY_PYTHON_BIN}" "${VERIFY_SPECS_SCRIPT}" --spec workflow-rag || step_rc=$?
if [ "${step_rc}" -eq 0 ]; then
  record_step "verify_spec_workflow_rag" "PASS" "${step_rc}"
else
  kevh_log_error "Step 'verify_spec_workflow_rag' failed (exit=${step_rc})."
  record_step "verify_spec_workflow_rag" "FAIL" "${step_rc}"
fi

# verify_spec_gas_review_pr
run_step_banner "verify_spec_gas_review_pr"
if [ "${PUBLIC_MODE}" -eq 1 ]; then
  skip_private_step "verify_spec_gas_review_pr" "requires private gas-review-pr spec and private modules overlay"
else
  step_rc=0
  "${VERIFY_PYTHON_BIN}" "${VERIFY_SPECS_SCRIPT}" --spec gas-review-pr || step_rc=$?
  if [ "${step_rc}" -eq 0 ]; then
    record_step "verify_spec_gas_review_pr" "PASS" "${step_rc}"
  else
    kevh_log_error "Step 'verify_spec_gas_review_pr' failed (exit=${step_rc})."
    record_step "verify_spec_gas_review_pr" "FAIL" "${step_rc}"
  fi
fi

# secret_scan (static URL allowlist at config/secret_url_allowlist.json; no '*' and no docs/data/reports/tests)
run_step_banner "secret_scan"
step_rc=0
if [ ! -f "${URL_ALLOWLIST_PATH}" ]; then
  kevh_log_error "URL allowlist file does not exist or is not a regular file: ${URL_ALLOWLIST_PATH}"
  step_rc=2
else
  "${VERIFY_PYTHON_BIN}" "${SECRET_SCAN_SCRIPT}" \
    --root "${REPO_ROOT}" \
    --exclude "vendor,.models,node_modules,.scratch,.venv,.agent,.remember" \
    --url-allowlist "${URL_ALLOWLIST_PATH}" || step_rc=$?
fi
if [ "${step_rc}" -eq 0 ]; then
  record_step "secret_scan" "PASS" "${step_rc}"
else
  kevh_log_error "Step 'secret_scan' failed (exit=${step_rc})."
  record_step "secret_scan" "FAIL" "${step_rc}"
fi

# readonly_compare_baseline (strict fail-closed GO/NO-GO branching; private-only)
run_step_banner "readonly_compare_baseline"
if [ "${PUBLIC_MODE}" -eq 1 ]; then
  skip_private_step "readonly_compare_baseline" "requires external workflow-records baseline and private repo allowlist"
else
  USE_GO_ALLOWLIST=0
  GO_DECISION_NOTE=""
  if [ "${VERIFY_BENCH_LORA_RC}" -ne 0 ]; then
    GO_DECISION_NOTE="verify_benchmark_lora failed (exit=${VERIFY_BENCH_LORA_RC}); fail-closed to strict 4-repo readonly"
  else
    go_check_rc=0
    GO_DECISION_NOTE="$("${PYTHON_BIN}" - "${LORA_REPORT_PATH}" <<'PY'
import json
import math
import os
import sys

path = sys.argv[1]
name = os.path.basename(path)
if not os.path.isfile(path):
    print(f"LoRA report missing ({name}); fail-closed to strict 4-repo readonly")
    sys.exit(1)

try:
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
except Exception as exc:
    print(f"LoRA report parse error ({name}: {type(exc).__name__}); fail-closed to strict 4-repo readonly")
    sys.exit(1)

if not isinstance(data, dict):
    print(f"LoRA report root is {type(data).__name__}, expected object; fail-closed to strict 4-repo readonly")
    sys.exit(1)

verdict = data.get("verdict")
verdict_reason = data.get("verdict_reason")
l2_fn = data.get("l2_baseline_fn_rate")

if verdict != "GO":
    print(f"verdict={verdict!r} (expected 'GO'); using strict 4-repo readonly")
    sys.exit(1)

if verdict_reason != "ALL_GATES_PASSED":
    print(f"verdict_reason={verdict_reason!r} (expected 'ALL_GATES_PASSED'); fail-closed to strict 4-repo readonly")
    sys.exit(1)

if isinstance(l2_fn, bool) or not isinstance(l2_fn, (int, float)) or not math.isfinite(l2_fn) or not (0.0 <= float(l2_fn) <= 1.0):
    print(f"l2_baseline_fn_rate={l2_fn!r} is not a valid numeric rate; fail-closed to strict 4-repo readonly")
    sys.exit(1)

print(f"verdict=GO, verdict_reason=ALL_GATES_PASSED, l2_baseline_fn_rate={float(l2_fn):.4f}")
sys.exit(0)
PY
)" || go_check_rc=$?
    if [ "${go_check_rc}" -eq 0 ]; then
      USE_GO_ALLOWLIST=1
    fi
  fi

  step_rc=0
  if [ "${USE_GO_ALLOWLIST}" -eq 1 ]; then
    kevh_log_info "Readonly baseline mode: GO allowlist (--allow ${READONLY_GO_ALLOW_PATH}) [${GO_DECISION_NOTE}]"
    KEVH_READONLY_ALLOW_PATH="${READONLY_GO_ALLOW_PATH}" bash "${CHECK_READONLY_SCRIPT}" compare "${BASELINE_PATH}" --allow "${READONLY_GO_ALLOW_PATH}" || step_rc=$?
  else
    kevh_log_info "Readonly baseline mode: strict 4-repo full readonly (no --allow) [${GO_DECISION_NOTE}]"
    bash "${CHECK_READONLY_SCRIPT}" compare "${BASELINE_PATH}" || step_rc=$?
  fi
  if [ "${step_rc}" -eq 0 ]; then
    record_step "readonly_compare_baseline" "PASS" "${step_rc}"
  else
    kevh_log_error "Step 'readonly_compare_baseline' failed (exit=${step_rc})."
    record_step "readonly_compare_baseline" "FAIL" "${step_rc}"
  fi
fi

# readonly_compare_run_start (always strict; never --allow)
run_step_banner "readonly_compare_run_start"
step_rc=0
if [ "${PUBLIC_MODE}" -eq 1 ]; then
  bash "${CHECK_READONLY_SCRIPT}" compare "${RUN_START_SNAPSHOT}" --public || step_rc=$?
else
  bash "${CHECK_READONLY_SCRIPT}" compare "${RUN_START_SNAPSHOT}" || step_rc=$?
fi
if [ "${step_rc}" -eq 0 ]; then
  record_step "readonly_compare_run_start" "PASS" "${step_rc}"
else
  kevh_log_error "Step 'readonly_compare_run_start' failed (exit=${step_rc})."
  record_step "readonly_compare_run_start" "FAIL" "${step_rc}"
fi

echo ""
echo "=== kev-harness run_all.sh Summary ==="
i=0
total="${#STEP_NAMES[@]}"
while [ "${i}" -lt "${total}" ]; do
  printf '  [%s] %s (exit=%s)\n' "${STEP_STATUSES[$i]}" "${STEP_NAMES[$i]}" "${STEP_CODES[$i]}"
  i=$((i + 1))
done

if [ "${#PASSED_STEPS[@]}" -gt 0 ]; then
  echo "Passed (${#PASSED_STEPS[@]}): ${PASSED_STEPS[*]}"
else
  echo "Passed (0): none"
fi

if [ "${#SKIPPED_STEPS[@]}" -gt 0 ]; then
  echo "Skipped (${#SKIPPED_STEPS[@]}): ${SKIPPED_STEPS[*]}"
else
  echo "Skipped (0): none"
fi

if [ "${#FAILED_STEPS[@]}" -gt 0 ]; then
  echo "Failed (${#FAILED_STEPS[@]}): ${FAILED_STEPS[*]}" >&2
else
  echo "Failed (0): none"
fi

if [ "${#FAILED_STEPS[@]}" -gt 0 ] || [ "${SKIP_SMOKE}" -eq 1 ]; then
  if [ "${SKIP_SMOKE}" -eq 1 ]; then
    echo "[ERROR] Verification incomplete: --skip-smoke was used (略過 smoke_test); forcing exit 1." >&2
  fi
  if [ "${#FAILED_STEPS[@]}" -gt 0 ]; then
    echo "[ERROR] Verification failed in step(s): ${FAILED_STEPS[*]}" >&2
  fi
  exit 1
fi

if [ "${PUBLIC_MODE}" -eq 1 ]; then
  echo "[OK] Public verification passed (${#PASSED_STEPS[@]}/${TOTAL_STEPS} passed, ${#SKIPPED_STEPS[@]} private-only skipped)."
else
  echo "[OK] All ${TOTAL_STEPS} verification steps passed."
fi
exit 0
