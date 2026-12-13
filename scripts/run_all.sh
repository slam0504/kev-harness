#!/usr/bin/env bash
# End-to-end verification runner for kev-harness (Bash 3.2 compatible).
#
# Exit codes:
#   0  All 9 verification steps passed (no --skip-smoke)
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
Usage: scripts/run_all.sh [--baseline <path>] [--skip-smoke] [-h|--help]

Options:
  --baseline <path>  Immutable pre-M1 readonly baseline JSON
                     (default: ../workflow-records/kev-harness-p1/ro-baseline-pre-m1-v3.json;
                     relative paths are resolved relative to repo root).
  --skip-smoke       Development-only: skip smoke_test.sh, emit explicit SKIP
                     warning, and force final exit code 1.
  -h, --help         Show this help message and exit 0.

Exit codes:
  0  All steps passed
  1  Any step failed or --skip-smoke was supplied
  2  CLI usage error or invalid/missing baseline file
EOF
}

BASELINE_RAW="${DEFAULT_BASELINE}"
SKIP_SMOKE=0

while [ "$#" -gt 0 ]; do
  case "$1" in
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

case "${BASELINE_RAW}" in
  /*) BASELINE_CANDIDATE="${BASELINE_RAW}" ;;
  *)  BASELINE_CANDIDATE="${REPO_ROOT}/${BASELINE_RAW}" ;;
esac

if [ ! -f "${BASELINE_CANDIDATE}" ]; then
  kevh_die 2 "Baseline file does not exist or is not a regular file: ${BASELINE_CANDIDATE}"
fi

PYTEST_BIN="${KEVH_RUN_ALL_PYTEST_BIN:-${REPO_ROOT}/.venv/bin/pytest}"
SMOKE_SCRIPT="${KEVH_RUN_ALL_SMOKE_SCRIPT:-${REPO_ROOT}/scripts/smoke_test.sh}"
VERIFY_BENCH_SCRIPT="${KEVH_RUN_ALL_VERIFY_BENCH_SCRIPT:-${REPO_ROOT}/scripts/verify_benchmark.py}"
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

run_step_banner() {
  local idx="$1"
  local name="$2"
  kevh_log_info "=== Step ${idx}/9: ${name} ==="
}

# 1. readonly_snapshot (never overwrites --baseline)
run_step_banner 1 "readonly_snapshot"
step_rc=0
bash "${CHECK_READONLY_SCRIPT}" snapshot "${RUN_START_SNAPSHOT}" --force || step_rc=$?
if [ "${step_rc}" -eq 0 ]; then
  record_step "readonly_snapshot" "PASS" "${step_rc}"
else
  kevh_log_error "Step 'readonly_snapshot' failed (exit=${step_rc})."
  record_step "readonly_snapshot" "FAIL" "${step_rc}"
fi

# 2. pytest
run_step_banner 2 "pytest"
step_rc=0
"${PYTEST_BIN}" "${REPO_ROOT}/tests" -q || step_rc=$?
if [ "${step_rc}" -eq 0 ]; then
  record_step "pytest" "PASS" "${step_rc}"
else
  kevh_log_error "Step 'pytest' failed (exit=${step_rc})."
  record_step "pytest" "FAIL" "${step_rc}"
fi

# 3. smoke_test
run_step_banner 3 "smoke_test"
if [ "${SKIP_SMOKE}" -eq 1 ]; then
  kevh_log_error "[WARN] --skip-smoke 指定：略過 (SKIP) smoke_test.sh；此執行僅供開發用途，最終將強制回傳退出碼 1。"
  record_step "smoke_test" "SKIP" "1"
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

# 4. verify_benchmark
run_step_banner 4 "verify_benchmark"
step_rc=0
"${VERIFY_PYTHON_BIN}" "${VERIFY_BENCH_SCRIPT}" "${REPO_ROOT}/reports/phase1-ece-benchmark.json" || step_rc=$?
if [ "${step_rc}" -eq 0 ]; then
  record_step "verify_benchmark" "PASS" "${step_rc}"
else
  kevh_log_error "Step 'verify_benchmark' failed (exit=${step_rc})."
  record_step "verify_benchmark" "FAIL" "${step_rc}"
fi

# 5. verify_spec_workflow_rag
run_step_banner 5 "verify_spec_workflow_rag"
step_rc=0
"${VERIFY_PYTHON_BIN}" "${VERIFY_SPECS_SCRIPT}" --spec workflow-rag || step_rc=$?
if [ "${step_rc}" -eq 0 ]; then
  record_step "verify_spec_workflow_rag" "PASS" "${step_rc}"
else
  kevh_log_error "Step 'verify_spec_workflow_rag' failed (exit=${step_rc})."
  record_step "verify_spec_workflow_rag" "FAIL" "${step_rc}"
fi

# 6. verify_spec_gas_review_pr
run_step_banner 6 "verify_spec_gas_review_pr"
step_rc=0
"${VERIFY_PYTHON_BIN}" "${VERIFY_SPECS_SCRIPT}" --spec gas-review-pr || step_rc=$?
if [ "${step_rc}" -eq 0 ]; then
  record_step "verify_spec_gas_review_pr" "PASS" "${step_rc}"
else
  kevh_log_error "Step 'verify_spec_gas_review_pr' failed (exit=${step_rc})."
  record_step "verify_spec_gas_review_pr" "FAIL" "${step_rc}"
fi

# 7. secret_scan (static URL allowlist at config/secret_url_allowlist.json; no '*' and no docs/data/reports/tests)
run_step_banner 7 "secret_scan"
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

# 8. readonly_compare_baseline
run_step_banner 8 "readonly_compare_baseline"
step_rc=0
bash "${CHECK_READONLY_SCRIPT}" compare "${BASELINE_PATH}" || step_rc=$?
if [ "${step_rc}" -eq 0 ]; then
  record_step "readonly_compare_baseline" "PASS" "${step_rc}"
else
  kevh_log_error "Step 'readonly_compare_baseline' failed (exit=${step_rc})."
  record_step "readonly_compare_baseline" "FAIL" "${step_rc}"
fi

# 9. readonly_compare_run_start
run_step_banner 9 "readonly_compare_run_start"
step_rc=0
bash "${CHECK_READONLY_SCRIPT}" compare "${RUN_START_SNAPSHOT}" || step_rc=$?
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

echo "[OK] All 9 verification steps passed."
exit 0
