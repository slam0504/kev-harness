#!/usr/bin/env bash
# Automated tests for top-level install.sh (Bash 3.2 compatible, isolated .scratch sandbox).

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
INSTALL_SH="${REPO_ROOT}/install.sh"

# Locate pty-run.sh before mutating HOME (never hardcode machine-specific home paths).
PTY_HELPER=""
for _cand in \
  "${REPO_ROOT}/../wt-workflow/tests/helpers/pty-run.sh" \
  "${REPO_ROOT}/../workflow/tests/helpers/pty-run.sh" \
  "${REPO_ROOT}/.scratch/wt-workflow/tests/helpers/pty-run.sh" \
  "${HOME}/playground/.scratch/wt-workflow/tests/helpers/pty-run.sh" \
  "${HOME}/playground/workflow/tests/helpers/pty-run.sh"; do
  if [ -f "$_cand" ]; then
    PTY_HELPER="$_cand"
    break
  fi
done

if [ -n "$PTY_HELPER" ]; then
  # shellcheck disable=SC1090
  source "$PTY_HELPER"
else
  printf '[ERROR] Could not locate tests/helpers/pty-run.sh\n' >&2
  exit 1
fi

SANDBOX_BASE="${REPO_ROOT}/.scratch/test-kev-install"
mkdir -p "$SANDBOX_BASE"
RUN_DIR="$(mktemp -d "${SANDBOX_BASE}/run.XXXXXX")"

cleanup() {
  if [ -n "${RUN_DIR:-}" ] && [ -d "${RUN_DIR}" ]; then
    chmod -R u+w "${RUN_DIR}" 2>/dev/null || true
    rm -rf "${RUN_DIR}"
  fi
  rmdir "${SANDBOX_BASE}" 2>/dev/null || true
}
trap cleanup EXIT

PASS_COUNT=0
FAIL_COUNT=0

pass() {
  PASS_COUNT=$((PASS_COUNT + 1))
  printf '[PASS] %s\n' "$1"
}

fail() {
  FAIL_COUNT=$((FAIL_COUNT + 1))
  printf '[FAIL] %s\n' "$1" >&2
}

assert_eq() {
  local expected="$1"
  local actual="$2"
  local msg="$3"
  if [ "$expected" = "$actual" ]; then
    pass "$msg"
  else
    fail "$msg (expected='${expected}', actual='${actual}')"
  fi
}

assert_file_contains() {
  local file="$1"
  local pattern="$2"
  local msg="$3"
  if grep -qE "$pattern" "$file" 2>/dev/null; then
    pass "$msg"
  else
    fail "$msg (pattern '${pattern}' not found in ${file})"
  fi
}

setup_case() {
  local name="$1"
  local case_dir="${RUN_DIR}/${name}"
  local repo="${case_dir}/repo"
  local home_dir="${case_dir}/home"

  mkdir -p "${repo}/config" "${repo}/scripts" "${home_dir}"
  cp "${INSTALL_SH}" "${repo}/install.sh"
  chmod +x "${repo}/install.sh"
  cp "${REPO_ROOT}/config/roots.json" "${repo}/config/roots.json"
  cp "${REPO_ROOT}/config/roots.local.json.example" "${repo}/config/roots.local.json.example"

  cat > "${repo}/scripts/install_kev.sh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
log_file="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/deps.log"
printf 'kev:%s\n' "$*" >> "$log_file"
EOF
  cat > "${repo}/scripts/install_laya.sh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
log_file="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/deps.log"
printf 'laya:%s\n' "$*" >> "$log_file"
EOF
  chmod +x "${repo}/scripts/install_kev.sh" "${repo}/scripts/install_laya.sh"
}

run_in_case() {
  local case_dir="$1"
  shift
  local repo="${case_dir}/repo"
  local home_dir="${case_dir}/home"
  (
    cd "$repo"
    HOME="$home_dir" \
    WORKFLOW_CONFIG="" \
    "$@"
  )
}

# Preserve worktree cleanliness check before & after.
WORKTREE_ROOTS_SHA="$(pty_sha256 "${REPO_ROOT}/config/roots.json")"
WORKTREE_LOCAL_EXISTS=0
if [ -e "${REPO_ROOT}/config/roots.local.json" ]; then
  WORKTREE_LOCAL_EXISTS=1
fi

# 1. Bash 3.2 syntax and forbidden construct checks
if /bin/bash -n "${INSTALL_SH}"; then
  pass "Bash 3.2 syntax check passed on install.sh"
else
  fail "Bash 3.2 syntax check failed on install.sh"
fi

if /bin/bash -n "${BASH_SOURCE[0]}"; then
  pass "Bash 3.2 syntax check passed on test_install_link.sh"
else
  fail "Bash 3.2 syntax check failed on test_install_link.sh"
fi

if grep -nE 'declare[[:space:]]+-A|mapfile|readarray|\$\{[A-Za-z0-9_]+,,|\$\{[A-Za-z0-9_]+\^\^|read[[:space:]]+-i' "${INSTALL_SH}" >/dev/null 2>&1; then
  fail "install.sh contains Bash 4+ only construct"
else
  pass "install.sh contains no Bash 4+ constructs"
fi

# Help & flag error checks
setup_case "flags"
cdir="${RUN_DIR}/flags"
rc=0
run_in_case "$cdir" ./install.sh --help >/dev/null || rc=$?
assert_eq "0" "$rc" "--help exits 0"

rc=0
run_in_case "$cdir" ./install.sh --link --no-link --skip-deps >/dev/null 2>&1 || rc=$?
assert_eq "2" "$rc" "--link + --no-link exits 2"

rc=0
run_in_case "$cdir" ./install.sh --no-link --workflow-root "${cdir}" --skip-deps >/dev/null 2>&1 || rc=$?
assert_eq "2" "$rc" "--no-link + --workflow-root exits 2"

rc=0
run_in_case "$cdir" ./install.sh --unknown-flag >/dev/null 2>&1 || rc=$?
assert_eq "2" "$rc" "unknown flag exits 2"

# 2. Interactive PTY: answer "是" -> confirm detected defaults with Enter -> writes config/roots.local.json
setup_case "pty_yes"
cdir="${RUN_DIR}/pty_yes"
mkdir -p "${cdir}/ext/workflow" "${cdir}/ext/rag-harness" "${cdir}/ext/agent-context-mcp-server"
mkdir -p "${cdir}/home/.config/workflow"
cat > "${cdir}/home/.config/workflow/roles.conf" <<EOF
repo_root=${cdir}/ext/workflow
rag_harness_root=${cdir}/ext/rag-harness
ac_root=${cdir}/ext/agent-context-mcp-server
EOF
base_roots_sha="$(pty_sha256 "${cdir}/repo/config/roots.json")"
rc=0
pty_run \
  --home "${cdir}/home" \
  --cwd "${cdir}/repo" \
  --timeout 15 \
  --expect '是否串接其他工具（是／否）' \
  --expect '請輸入 workflow 路徑' \
  --expect '請輸入 rag-harness 路徑' \
  --expect '請輸入 agent-context-mcp-server 路徑' \
  --answers $'是\n\n\n\n' \
  --out-file "${cdir}/pty_yes.out" \
  --quiet \
  -- /bin/bash "${cdir}/repo/install.sh" --skip-deps || rc=$?
assert_eq "0" "$rc" "Interactive PTY '是' + Enter defaults exits 0"
assert_file_contains "${cdir}/pty_yes.out" "是否串接其他工具（是／否）" "Interactive PTY displays required prompt"
assert_file_contains "${cdir}/pty_yes.out" "請輸入 workflow 路徑 \[.*/ext/workflow\]" "Interactive PTY shows detected workflow default"
assert_file_contains "${cdir}/pty_yes.out" "請輸入 rag-harness 路徑 \[.*/ext/rag-harness\]" "Interactive PTY shows detected rag-harness default"
assert_file_contains "${cdir}/pty_yes.out" "請輸入 agent-context-mcp-server 路徑 \[.*/ext/agent-context-mcp-server\]" "Interactive PTY shows detected agent-context default"
if [ -f "${cdir}/repo/config/roots.local.json" ]; then
  pass "Interactive PTY '是' creates config/roots.local.json"
else
  fail "Interactive PTY '是' did not create config/roots.local.json"
fi
assert_eq "$base_roots_sha" "$(pty_sha256 "${cdir}/repo/config/roots.json")" "config/roots.json untouched on link"

# Verify generated roots.local.json passes kevh.registry validation
if PYTHONPATH="${REPO_ROOT}/src" KEV_HARNESS_PRIVATE_DIR="${cdir}/repo" python3 - "${cdir}/repo" <<'PY'; then
import json, sys
from pathlib import Path
repo = Path(sys.argv[1])
from kevh.registry import load_roots, resolve_root
data = json.loads((repo / "config" / "roots.local.json").read_text(encoding="utf-8"))
assert list(data.keys()) == sorted(data.keys()), f"Keys not sorted: {list(data.keys())}"
assert set(data.keys()) == {"agent-context-mcp-server", "rag-harness", "workflow"}
for k, v in data.items():
    assert not v.startswith("/"), f"Expected relative path for {k}, got {v}"
    assert ("/" + "Users/") not in v
roots = load_roots(repo_root=repo)
assert resolve_root("workflow", repo_root=repo).is_dir()
assert resolve_root("rag-harness", repo_root=repo).is_dir()
assert resolve_root("agent-context-mcp-server", repo_root=repo).is_dir()
PY
  pass "Generated config/roots.local.json is valid, sorted, relative, and resolves via kevh.registry"
else
  fail "Generated config/roots.local.json failed kevh.registry validation"
fi

# 2b. Interactive PTY: answer "是" -> override some defaults with custom paths and keep others with Enter
setup_case "pty_yes_override"
cdir="${RUN_DIR}/pty_yes_override"
mkdir -p "${cdir}/ext/workflow" "${cdir}/ext/rag-harness" "${cdir}/ext/agent-context-mcp-server"
mkdir -p "${cdir}/custom_override/workflow" "${cdir}/custom_override/agent-context-mcp-server"
mkdir -p "${cdir}/home/.config/workflow"
cat > "${cdir}/home/.config/workflow/roles.conf" <<EOF
repo_root=${cdir}/ext/workflow
rag_harness_root=${cdir}/ext/rag-harness
ac_root=${cdir}/ext/agent-context-mcp-server
EOF
rc=0
pty_run \
  --home "${cdir}/home" \
  --cwd "${cdir}/repo" \
  --timeout 15 \
  --expect '是否串接其他工具（是／否）' \
  --expect '請輸入 workflow 路徑' \
  --expect '請輸入 rag-harness 路徑' \
  --expect '請輸入 agent-context-mcp-server 路徑' \
  --answers "是"$'\n'"${cdir}/custom_override/workflow"$'\n\n'"../custom_override/agent-context-mcp-server"$'\n' \
  --out-file "${cdir}/pty_yes_override.out" \
  --quiet \
  -- /bin/bash "${cdir}/repo/install.sh" --skip-deps || rc=$?
assert_eq "0" "$rc" "Interactive PTY '是' with custom overrides exits 0"
assert_file_contains "${cdir}/repo/config/roots.local.json" '"workflow": "\.\./custom_override/workflow"' "Interactive PTY override updates workflow in roots.local.json"
assert_file_contains "${cdir}/repo/config/roots.local.json" '"rag-harness": "\.\./ext/rag-harness"' "Interactive PTY Enter keeps detected rag-harness default"
assert_file_contains "${cdir}/repo/config/roots.local.json" '"agent-context-mcp-server": "\.\./custom_override/agent-context-mcp-server"' "Interactive PTY relative override updates agent-context-mcp-server"

# 2c. Interactive PTY: answer "是" when NO defaults are detected -> allows manual input without failing
setup_case "pty_yes_no_defaults"
cdir="${RUN_DIR}/pty_yes_no_defaults"
mkdir -p "${cdir}/manual/wf" "${cdir}/manual/rag"
rc=0
pty_run \
  --home "${cdir}/home" \
  --cwd "${cdir}/repo" \
  --timeout 15 \
  --expect '是否串接其他工具（是／否）' \
  --expect '請輸入 workflow 路徑' \
  --expect '請輸入 rag-harness 路徑' \
  --expect '請輸入 agent-context-mcp-server 路徑' \
  --answers "是"$'\n'"${cdir}/manual/wf"$'\n'"${cdir}/manual/rag"$'\n\n' \
  --out-file "${cdir}/pty_yes_no_defaults.out" \
  --quiet \
  -- /bin/bash "${cdir}/repo/install.sh" --skip-deps || rc=$?
assert_eq "0" "$rc" "Interactive PTY '是' without auto-detected defaults exits 0 after manual input"
assert_file_contains "${cdir}/pty_yes_no_defaults.out" "請輸入 workflow 路徑（無自動偵測預設，留空略過）" "Interactive PTY prompts manual input when no default exists"
assert_file_contains "${cdir}/repo/config/roots.local.json" '"workflow": "\.\./manual/wf"' "Manual workflow path written to roots.local.json"
assert_file_contains "${cdir}/repo/config/roots.local.json" '"rag-harness": "\.\./manual/rag"' "Manual rag-harness path written to roots.local.json"
if grep -q '"agent-context-mcp-server"' "${cdir}/repo/config/roots.local.json"; then
  fail "Skipped empty agent-context-mcp-server should not be written to roots.local.json"
else
  pass "Skipped empty agent-context-mcp-server omitted from roots.local.json"
fi

# 3. Interactive PTY: answer "否" and default Enter -> does NOT create or modify roots.local.json
setup_case "pty_no"
cdir="${RUN_DIR}/pty_no"
mkdir -p "${cdir}/workflow" "${cdir}/rag-harness" "${cdir}/agent-context-mcp-server"
rc=0
pty_run \
  --home "${cdir}/home" \
  --cwd "${cdir}/repo" \
  --timeout 15 \
  --expect '是否串接其他工具（是／否）' \
  --answers $'否\n' \
  --out-file "${cdir}/pty_no.out" \
  --quiet \
  -- /bin/bash "${cdir}/repo/install.sh" --skip-deps || rc=$?
assert_eq "0" "$rc" "Interactive PTY '否' exits 0"
assert_file_contains "${cdir}/pty_no.out" "是否串接其他工具（是／否）" "Interactive PTY '否' displays required prompt"
if [ ! -e "${cdir}/repo/config/roots.local.json" ]; then
  pass "Interactive PTY '否' does not create config/roots.local.json"
else
  fail "Interactive PTY '否' unexpectedly created config/roots.local.json"
fi

# Default Enter (empty reply -> default '否') with pre-existing roots.local.json
printf '{\n  "custom-keep": "../custom-keep"\n}\n' > "${cdir}/repo/config/roots.local.json"
pre_sha="$(pty_sha256 "${cdir}/repo/config/roots.local.json")"
rc=0
pty_run \
  --home "${cdir}/home" \
  --cwd "${cdir}/repo" \
  --timeout 15 \
  --expect '是否串接其他工具（是／否）' \
  --answers $'\n' \
  --out-file "${cdir}/pty_default.out" \
  --quiet \
  -- /bin/bash "${cdir}/repo/install.sh" --skip-deps || rc=$?
assert_eq "0" "$rc" "Interactive PTY Enter default exits 0"
assert_eq "$pre_sha" "$(pty_sha256 "${cdir}/repo/config/roots.local.json")" "Interactive PTY default '否' does not modify existing roots.local.json"

# 4. --non-interactive defaults to standalone
setup_case "non_int_default"
cdir="${RUN_DIR}/non_int_default"
mkdir -p "${cdir}/workflow" "${cdir}/rag-harness" "${cdir}/agent-context-mcp-server"
rc=0
pty_run \
  --no-tty \
  --home "${cdir}/home" \
  --cwd "${cdir}/repo" \
  --timeout 10 \
  --quiet \
  -- /bin/bash "${cdir}/repo/install.sh" --non-interactive --skip-deps || rc=$?
assert_eq "0" "$rc" "--non-interactive default exits 0"
if [ ! -e "${cdir}/repo/config/roots.local.json" ]; then
  pass "--non-interactive default does not create config/roots.local.json"
else
  fail "--non-interactive default unexpectedly created config/roots.local.json"
fi

# 5. --non-interactive --link (sibling/project probing + explicit flag override + missing error)
setup_case "non_int_link"
cdir="${RUN_DIR}/non_int_link"
mkdir -p "${cdir}/workflow" "${cdir}/rag-harness" "${cdir}/project/agent-context-mcp-server"
rc=0
pty_run \
  --no-tty \
  --home "${cdir}/home" \
  --cwd "${cdir}/repo" \
  --timeout 10 \
  --quiet \
  -- /bin/bash "${cdir}/repo/install.sh" --non-interactive --link --skip-deps || rc=$?
assert_eq "0" "$rc" "--non-interactive --link exits 0"
assert_file_contains "${cdir}/repo/config/roots.local.json" '"agent-context-mcp-server": "\.\./project/agent-context-mcp-server"' "Sibling project/ agent-context-mcp-server detected"
assert_file_contains "${cdir}/repo/config/roots.local.json" '"workflow": "\.\./workflow"' "Sibling workflow detected"

# Explicit --workflow-root overrides roles.conf & sibling
mkdir -p "${cdir}/override-wf"
rc=0
run_in_case "$cdir" ./install.sh --non-interactive --link --workflow-root "${cdir}/override-wf" --skip-deps >/dev/null 2>&1 || rc=$?
assert_eq "0" "$rc" "Explicit --workflow-root override exits 0"
assert_file_contains "${cdir}/repo/config/roots.local.json" '"workflow": "\.\./override-wf"' "Explicit --workflow-root wins over sibling"

# MCP config fallback when roles.conf and sibling dirs are absent
setup_case "mcp_fallback"
cdir="${RUN_DIR}/mcp_fallback"
mkdir -p "${cdir}/custom/rag_repo" "${cdir}/custom/ac_repo/config" "${cdir}/home/.gemini/antigravity"
cat > "${cdir}/home/.gemini/antigravity/mcp_config.json" <<EOF
{
  "mcpServers": {
    "rag-harness": {
      "command": "python3",
      "env": {"PYTHONPATH": "${cdir}/custom/rag_repo"}
    },
    "agent-context": {
      "command": "python3",
      "args": ["--config-dir", "${cdir}/custom/ac_repo/config"]
    }
  }
}
EOF
rc=0
run_in_case "$cdir" ./install.sh --non-interactive --link --skip-deps >/dev/null 2>&1 || rc=$?
assert_eq "0" "$rc" "MCP config fallback exits 0"
assert_file_contains "${cdir}/repo/config/roots.local.json" '"rag-harness": "\.\./custom/rag_repo"' "MCP fallback resolves rag-harness"
assert_file_contains "${cdir}/repo/config/roots.local.json" '"agent-context-mcp-server": "\.\./custom/ac_repo"' "MCP fallback resolves agent-context-mcp-server"

# Official ai-harness-rag MCP server name + setup/rag-lib/rag_mcp.py resolves 2 levels up and beats sibling candidate probing
setup_case "mcp_ai_harness_rag"
cdir="${RUN_DIR}/mcp_ai_harness_rag"
mkdir -p "${cdir}/mcp_rag_repo/setup/rag-lib" "${cdir}/rag-harness" "${cdir}/home/.gemini/antigravity"
: > "${cdir}/mcp_rag_repo/setup/rag-lib/rag_mcp.py"
cat > "${cdir}/home/.gemini/antigravity/mcp_config.json" <<EOF
{
  "mcpServers": {
    "ai-harness-rag": {
      "command": "python3",
      "args": ["${cdir}/mcp_rag_repo/setup/rag-lib/rag_mcp.py"]
    }
  }
}
EOF
rc=0
run_in_case "$cdir" ./install.sh --non-interactive --link --skip-deps >/dev/null 2>&1 || rc=$?
assert_eq "0" "$rc" "Official ai-harness-rag MCP detection exits 0"
assert_file_contains "${cdir}/repo/config/roots.local.json" '"rag-harness": "\.\./mcp_rag_repo"' "ai-harness-rag + setup/rag-lib/rag_mcp.py resolves to repo root and wins over sibling candidate"

# --non-interactive --link with NO candidates anywhere fails with exit 2
setup_case "link_missing"
cdir="${RUN_DIR}/link_missing"
rc=0
pty_run \
  --no-tty \
  --home "${cdir}/home" \
  --cwd "${cdir}/repo" \
  --timeout 10 \
  --quiet \
  -- /bin/bash "${cdir}/repo/install.sh" --non-interactive --link --skip-deps || rc=$?
assert_eq "2" "$rc" "--non-interactive --link without any candidates exits 2"

# 6. No TTY (</dev/null) without --non-interactive must NOT block
setup_case "no_tty"
cdir="${RUN_DIR}/no_tty"
mkdir -p "${cdir}/workflow"
rc=0
pty_run \
  --no-tty \
  --home "${cdir}/home" \
  --cwd "${cdir}/repo" \
  --timeout 5 \
  --quiet \
  -- /bin/bash "${cdir}/repo/install.sh" --skip-deps || rc=$?
assert_eq "0" "$rc" "No-TTY execution does not block and exits 0"
if [ ! -e "${cdir}/repo/config/roots.local.json" ]; then
  pass "No-TTY default does not create config/roots.local.json"
else
  fail "No-TTY default unexpectedly created config/roots.local.json"
fi

# 7. Idempotency: re-running yields identical sha256
setup_case "idempotent"
cdir="${RUN_DIR}/idempotent"
mkdir -p "${cdir}/workflow" "${cdir}/rag-harness" "${cdir}/agent-context-mcp-server"
printf '{\n  "ai-agent-loop": "../ai-agent-loop"\n}\n' > "${cdir}/repo/config/roots.local.json"
rc=0
run_in_case "$cdir" ./install.sh --non-interactive --link --skip-deps >/dev/null 2>&1 || rc=$?
assert_eq "0" "$rc" "Idempotency first run exits 0"
sha_1="$(pty_sha256 "${cdir}/repo/config/roots.local.json")"
rc=0
run_in_case "$cdir" ./install.sh --non-interactive --link --skip-deps >/dev/null 2>&1 || rc=$?
assert_eq "0" "$rc" "Idempotency second run exits 0"
sha_2="$(pty_sha256 "${cdir}/repo/config/roots.local.json")"
assert_eq "$sha_1" "$sha_2" "Re-running --link yields identical sha256"
assert_file_contains "${cdir}/repo/config/roots.local.json" '"ai-agent-loop": "\.\./ai-agent-loop"' "Existing custom key in roots.local.json preserved"

# 8. --status read-only check (before & after link, never mutates files or invokes deps)
setup_case "status_ro"
cdir="${RUN_DIR}/status_ro"
rc=0
run_in_case "$cdir" ./install.sh --status > "${cdir}/status_standalone.out" || rc=$?
assert_eq "0" "$rc" "--status in standalone mode exits 0"
assert_file_contains "${cdir}/status_standalone.out" "mode: standalone" "--status reports standalone mode"
if [ ! -e "${cdir}/repo/config/roots.local.json" ] && [ ! -e "${cdir}/repo/deps.log" ]; then
  pass "--status standalone is strictly read-only"
else
  fail "--status standalone created unexpected files"
fi

mkdir -p "${cdir}/workflow" "${cdir}/rag-harness" "${cdir}/agent-context-mcp-server"
run_in_case "$cdir" ./install.sh --non-interactive --link --skip-deps >/dev/null 2>&1
sha_before="$(pty_sha256 "${cdir}/repo/config/roots.local.json")"
rc=0
run_in_case "$cdir" ./install.sh --status > "${cdir}/status_linked.out" || rc=$?
assert_eq "0" "$rc" "--status in linked mode exits 0"
assert_file_contains "${cdir}/status_linked.out" "mode: linked" "--status reports linked mode"
sha_after="$(pty_sha256 "${cdir}/repo/config/roots.local.json")"
assert_eq "$sha_before" "$sha_after" "--status does not modify roots.local.json"
if [ ! -e "${cdir}/repo/deps.log" ]; then
  pass "--status does not invoke dependency scripts"
else
  fail "--status invoked dependency scripts"
fi

# 9. Dependency installer delegation & flag passthrough (using mock scripts/)
setup_case "deps_pass"
cdir="${RUN_DIR}/deps_pass"
rc=0
run_in_case "$cdir" ./install.sh --non-interactive --no-link --skip-warm --force-sync --force >/dev/null 2>&1 || rc=$?
assert_eq "0" "$rc" "Dep wrapper passthrough exits 0"
assert_file_contains "${cdir}/repo/deps.log" "^kev:--skip-warm --force-sync$" "install_kev.sh receives --skip-warm --force-sync"
assert_file_contains "${cdir}/repo/deps.log" "^laya:--force$" "install_laya.sh receives --force"

# Verify worktree config/ was never polluted
assert_eq "$WORKTREE_ROOTS_SHA" "$(pty_sha256 "${REPO_ROOT}/config/roots.json")" "Worktree config/roots.json unchanged"
if [ "$WORKTREE_LOCAL_EXISTS" -eq 0 ] && [ -e "${REPO_ROOT}/config/roots.local.json" ]; then
  fail "Worktree config/roots.local.json was polluted"
else
  pass "Worktree config/roots.local.json not polluted"
fi

printf '\nSummary: %d passed, %d failed\n' "$PASS_COUNT" "$FAIL_COUNT"
[ "$FAIL_COUNT" -eq 0 ]
