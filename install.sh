#!/usr/bin/env bash
# Top-level installer for kev-harness (macOS /bin/bash 3.2 compatible).
# Wraps scripts/install_kev.sh and scripts/install_laya.sh and manages
# optional cross-repo linking in config/roots.local.json.

set -euo pipefail

_kevh_resolve_repo_root() {
  local source_path="${BASH_SOURCE[0]}"
  local dir_path link_target
  while [ -L "$source_path" ]; do
    dir_path="$(cd -P "$(dirname "$source_path")" && pwd -P)" || return 1
    link_target="$(readlink "$source_path")" || return 1
    case "$link_target" in
      /*) source_path="$link_target" ;;
      *) source_path="${dir_path}/${link_target}" ;;
    esac
  done
  cd -P "$(dirname "$source_path")" && pwd -P
}

REPO_ROOT="$(_kevh_resolve_repo_root)"

log_info() {
  printf '[INFO] %s\n' "$*" >&2
}

log_error() {
  printf '[ERROR] %s\n' "$*" >&2
}

find_python() {
  if [ -x "${REPO_ROOT}/.venv/bin/python" ]; then
    printf '%s\n' "${REPO_ROOT}/.venv/bin/python"
    return 0
  fi
  if command -v python3 >/dev/null 2>&1; then
    command -v python3
    return 0
  fi
  if [ -x "/usr/bin/python3" ]; then
    printf '%s\n' "/usr/bin/python3"
    return 0
  fi
  log_error "python3 interpreter not found."
  return 1
}

trim_ws() {
  local s="${1-}"
  s="${s#"${s%%[![:space:]]*}"}"
  s="${s%"${s##*[![:space:]]}"}"
  printf '%s' "$s"
}

usage() {
  cat <<'EOF'
Usage: ./install.sh [OPTIONS]

Cross-tool link options:
  --link                  Enable cross-repo linking (writes config/roots.local.json)
  --no-link               Disable cross-repo linking (standalone mode; leaves roots.local.json untouched)
  --non-interactive       Never prompt on stdin (defaults to standalone unless --link or --*-root is given)
  --status                Read-only check of installation and config/roots.local.json state
  --workflow-root <dir>   Explicit workflow repository root directory (implies --link)
  --rag-root <dir>        Explicit rag-harness repository root directory (implies --link)
  --ac-root <dir>         Explicit agent-context-mcp-server repository root directory (implies --link)

Dependency installer options:
  --skip-deps             Skip scripts/install_kev.sh and scripts/install_laya.sh
  --skip-warm             Pass --skip-warm to scripts/install_kev.sh
  --force-sync            Pass --force-sync to scripts/install_kev.sh
  --force                 Pass --force to scripts/install_laya.sh

Other:
  -h, --help              Show this help message and exit
EOF
}

OPT_LINK=0
OPT_NO_LINK=0
OPT_NON_INTERACTIVE=0
OPT_STATUS=0
OPT_SKIP_DEPS=0
OPT_SKIP_WARM=0
OPT_FORCE_SYNC=0
OPT_FORCE_LAYA=0
OPT_WORKFLOW_ROOT=""
OPT_RAG_ROOT=""
OPT_AC_ROOT=""
HAS_WORKFLOW_ROOT=0
HAS_RAG_ROOT=0
HAS_AC_ROOT=0

while [ "$#" -gt 0 ]; do
  case "$1" in
    --link)
      OPT_LINK=1
      shift
      ;;
    --no-link)
      OPT_NO_LINK=1
      shift
      ;;
    --non-interactive)
      OPT_NON_INTERACTIVE=1
      shift
      ;;
    --status|--check)
      OPT_STATUS=1
      shift
      ;;
    --skip-deps)
      OPT_SKIP_DEPS=1
      shift
      ;;
    --skip-warm)
      OPT_SKIP_WARM=1
      shift
      ;;
    --force-sync)
      OPT_FORCE_SYNC=1
      shift
      ;;
    --force)
      OPT_FORCE_LAYA=1
      shift
      ;;
    --workflow-root)
      if [ "$#" -lt 2 ] || [ -z "${2-}" ]; then
        log_error "--workflow-root requires a non-empty directory path."
        exit 2
      fi
      OPT_WORKFLOW_ROOT="$2"
      HAS_WORKFLOW_ROOT=1
      shift 2
      ;;
    --rag-root)
      if [ "$#" -lt 2 ] || [ -z "${2-}" ]; then
        log_error "--rag-root requires a non-empty directory path."
        exit 2
      fi
      OPT_RAG_ROOT="$2"
      HAS_RAG_ROOT=1
      shift 2
      ;;
    --ac-root)
      if [ "$#" -lt 2 ] || [ -z "${2-}" ]; then
        log_error "--ac-root requires a non-empty directory path."
        exit 2
      fi
      OPT_AC_ROOT="$2"
      HAS_AC_ROOT=1
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      log_error "Unknown option: $1"
      usage >&2
      exit 2
      ;;
  esac
done

if [ "$OPT_LINK" -eq 1 ] && [ "$OPT_NO_LINK" -eq 1 ]; then
  log_error "--link and --no-link are mutually exclusive."
  exit 2
fi

if [ "$OPT_NO_LINK" -eq 1 ] && [ $((HAS_WORKFLOW_ROOT + HAS_RAG_ROOT + HAS_AC_ROOT)) -gt 0 ]; then
  log_error "--no-link cannot be combined with --workflow-root, --rag-root, or --ac-root."
  exit 2
fi

PY_BIN="$(find_python)" || exit 1

run_status() {
  "$PY_BIN" - "$REPO_ROOT" "${HOME:-}" "${WORKFLOW_CONFIG:-}" <<'PY'
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

repo_root = Path(sys.argv[1]).resolve()
home_raw = sys.argv[2]
workflow_cfg_env = sys.argv[3]

roots_path = repo_root / "config" / "roots.json"
local_roots_path = repo_root / "config" / "roots.local.json"
forbidden_user_seg = "/" + "Users/"


def validate_mapping(data: object, label: str) -> dict[str, str]:
    if not isinstance(data, dict):
        raise ValueError(f"{label} must be a JSON object.")
    out: dict[str, str] = {}
    for alias, rel in data.items():
        if not isinstance(alias, str) or not alias.strip() or not isinstance(rel, str) or not rel.strip():
            raise ValueError(f"Invalid root entry {alias!r} in {label}: {rel!r}")
        stripped = rel.strip()
        if os.path.isabs(stripped) or stripped.startswith(("/", "~", "\\")) or forbidden_user_seg in rel:
            raise ValueError(f"Root alias {alias!r} must be a relative path in {label}: {rel!r}")
        out[alias] = rel
    return out


exit_code = 0
base_roots: dict[str, str] = {}
local_roots: dict[str, str] = {}

print(f"repo_root: {repo_root}")

if roots_path.is_file():
    try:
        base_roots = validate_mapping(json.loads(roots_path.read_text(encoding="utf-8")), "config/roots.json")
        print(f"roots.json: present ({len(base_roots)} entries)")
    except Exception as exc:
        print(f"roots.json: invalid ({exc})", file=sys.stderr)
        exit_code = 2
else:
    print("roots.json: missing", file=sys.stderr)
    exit_code = 2

if local_roots_path.is_file():
    try:
        local_roots = validate_mapping(
            json.loads(local_roots_path.read_text(encoding="utf-8")),
            "config/roots.local.json",
        )
        print(f"mode: linked")
        print(f"roots.local.json: present ({local_roots_path})")
    except Exception as exc:
        print(f"mode: invalid")
        print(f"roots.local.json: invalid ({exc})", file=sys.stderr)
        exit_code = 2
else:
    print("mode: standalone")
    print(f"roots.local.json: absent ({local_roots_path})")

merged = dict(base_roots)
merged.update(local_roots)
if merged:
    print("resolved_roots:")
    for alias in sorted(merged.keys()):
        rel = merged[alias]
        target = (repo_root / rel).resolve()
        state = "exists" if target.is_dir() else "missing"
        source = "roots.local.json" if alias in local_roots else "roots.json"
        print(f"  {alias}: {rel} -> {target} [{state}; {source}]")

roles_candidates: list[Path] = []
if workflow_cfg_env:
    roles_candidates.append(Path(workflow_cfg_env).expanduser())
roles_candidates.append(repo_root / ".workflow" / "roles.conf")
if home_raw:
    roles_candidates.append(Path(home_raw) / ".config" / "workflow" / "roles.conf")
roles_found = next((p for p in roles_candidates if p.is_file()), None)
print(f"roles.conf: {roles_found if roles_found else 'absent'}")

kev_py = repo_root / "vendor" / "kev" / ".venv" / "bin" / "python"
laya_pkg = repo_root / "node_modules" / "@receptron" / "laya"
laya_model = repo_root / ".models" / "laya-multilingual"
manifest = repo_root / "reports" / "install-manifest.json"
print("deps:")
print(f"  kev_venv: {'present' if kev_py.is_file() else 'missing'}")
print(f"  laya_pkg: {'present' if laya_pkg.is_dir() else 'missing'}")
print(f"  laya_model: {'present' if laya_model.is_dir() else 'missing'}")
print(f"  install_manifest: {'present' if manifest.is_file() else 'missing'}")

raise SystemExit(exit_code)
PY
}

if [ "$OPT_STATUS" -eq 1 ]; then
  run_status
  exit $?
fi

resolve_input_dir() {
  local raw="${1-}"
  local expanded="$raw"
  case "$expanded" in
    "~")
      expanded="${HOME:-}"
      ;;
    "~/"*)
      expanded="${HOME:-}/${expanded#~/}"
      ;;
  esac
  if [ -z "$expanded" ]; then
    return 1
  fi
  case "$expanded" in
    /*)
      if [ -d "$expanded" ]; then
        (CDPATH="" cd -P "$expanded" 2>/dev/null && pwd -P)
        return $?
      fi
      ;;
    *)
      if [ -d "$expanded" ]; then
        (CDPATH="" cd -P "$expanded" 2>/dev/null && pwd -P)
        return $?
      elif [ -d "${REPO_ROOT}/${expanded}" ]; then
        (CDPATH="" cd -P "${REPO_ROOT}/${expanded}" 2>/dev/null && pwd -P)
        return $?
      fi
      ;;
  esac
  return 1
}

PROMPT_RESULT=""
prompt_repo_path() {
  local alias="$1"
  local default_val="$2"
  local reply=""
  local resolved=""
  PROMPT_RESULT=""
  while :; do
    if [ -n "$default_val" ]; then
      printf '請輸入 %s 路徑 [%s]: ' "$alias" "$default_val"
    else
      printf '請輸入 %s 路徑（無自動偵測預設，留空略過）: ' "$alias"
    fi
    if ! IFS= read -r reply; then
      printf '\n'
      PROMPT_RESULT="$default_val"
      return 0
    fi
    reply="$(trim_ws "$reply")"
    if [ -z "$reply" ]; then
      PROMPT_RESULT="$default_val"
      return 0
    fi
    if resolved="$(resolve_input_dir "$reply")"; then
      PROMPT_RESULT="$resolved"
      return 0
    fi
    printf '目錄不存在：%s，請重新輸入。\n' "$reply" >&2
  done
}

DO_LINK=0
INTERACTIVE_LINK=0
if [ "$OPT_NO_LINK" -eq 1 ]; then
  DO_LINK=0
elif [ "$OPT_LINK" -eq 1 ] || [ $((HAS_WORKFLOW_ROOT + HAS_RAG_ROOT + HAS_AC_ROOT)) -gt 0 ]; then
  DO_LINK=1
elif [ "$OPT_NON_INTERACTIVE" -eq 1 ] || [ ! -t 0 ]; then
  DO_LINK=0
else
  while :; do
    printf '是否串接其他工具（是／否）[否]: '
    if ! IFS= read -r reply; then
      printf '\n'
      DO_LINK=0
      break
    fi
    reply="$(trim_ws "$reply")"
    case "$reply" in
      ""|否|n|N|no|NO)
        DO_LINK=0
        break
        ;;
      是|y|Y|yes|YES)
        DO_LINK=1
        INTERACTIVE_LINK=1
        break
        ;;
      *)
        printf '請輸入「是」或「否」（預設：否）。\n'
        ;;
    esac
  done
fi

detect_link_defaults() {
  "$PY_BIN" - \
    "$REPO_ROOT" \
    "${HOME:-}" \
    "${WORKFLOW_CONFIG:-}" \
    "$HAS_WORKFLOW_ROOT" "$OPT_WORKFLOW_ROOT" \
    "$HAS_RAG_ROOT" "$OPT_RAG_ROOT" \
    "$HAS_AC_ROOT" "$OPT_AC_ROOT" <<'PY'
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

(
    repo_root_raw,
    home_raw,
    workflow_cfg_env,
    has_wf_raw,
    opt_wf_raw,
    has_rag_raw,
    opt_rag_raw,
    has_ac_raw,
    opt_ac_raw,
) = sys.argv[1:10]

repo_root = Path(repo_root_raw).resolve()
repo_real = os.path.realpath(str(repo_root))
home_path = Path(home_raw).expanduser() if home_raw else None


def _expand_dir(raw: str) -> str | None:
    if not raw or not raw.strip():
        return None
    p = os.path.expanduser(raw.strip())
    if not os.path.isabs(p):
        p = os.path.abspath(os.path.join(repo_real, p))
    if os.path.isdir(p):
        return os.path.realpath(p)
    return None


def _parse_roles_conf(cfg_path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        lines = cfg_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return values
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        k, v = stripped.split("=", 1)
        k = k.strip()
        v = v.strip()
        if len(v) >= 2 and ((v[0] == v[-1] == '"') or (v[0] == v[-1] == "'")):
            v = v[1:-1]
        values[k] = v
    return values


def _find_roles_conf() -> dict[str, str]:
    candidates: list[Path] = []
    if workflow_cfg_env:
        candidates.append(Path(workflow_cfg_env).expanduser())
    candidates.append(repo_root / ".workflow" / "roles.conf")
    if home_path is not None:
        candidates.append(home_path / ".config" / "workflow" / "roles.conf")
    for cand in candidates:
        if cand.is_file():
            return _parse_roles_conf(cand)
    return {}


def _infer_ac_root_from_entry(entry: dict) -> str | None:
    env = entry.get("env")
    if isinstance(env, dict):
        py_path = env.get("PYTHONPATH")
        if isinstance(py_path, str) and py_path.strip():
            first = py_path.split(os.pathsep)[0].strip()
            d = _expand_dir(first)
            if d:
                return os.path.dirname(d) if os.path.basename(d) == "src" else d
    args = entry.get("args")
    if isinstance(args, list):
        for idx, item in enumerate(args):
            if item == "--config-dir" and idx + 1 < len(args) and isinstance(args[idx + 1], str):
                d = _expand_dir(args[idx + 1])
                if d:
                    return os.path.dirname(d) if os.path.basename(d) == "config" else d
    cmd = entry.get("command")
    if isinstance(cmd, str) and cmd.strip():
        p = os.path.expanduser(cmd.strip())
        parts = Path(p).parts
        if ".venv" in parts:
            idx = parts.index(".venv")
            cand = str(Path(*parts[:idx]))
            if os.path.isdir(cand):
                return os.path.realpath(cand)
    return None


def _normalize_rag_dir(d: str) -> str:
    base = os.path.basename(d)
    parent = os.path.dirname(d)
    if base == "rag-lib" and os.path.basename(parent) == "setup":
        return os.path.dirname(parent)
    if base in ("src", "scripts", "mcp", "setup"):
        return parent
    return d


def _infer_rag_root_from_entry(entry: dict) -> str | None:
    env = entry.get("env")
    if isinstance(env, dict):
        py_path = env.get("PYTHONPATH")
        if isinstance(py_path, str) and py_path.strip():
            first = py_path.split(os.pathsep)[0].strip()
            d = _expand_dir(first)
            if d:
                return _normalize_rag_dir(d)
    args = entry.get("args")
    if isinstance(args, list):
        for item in args:
            if not isinstance(item, str):
                continue
            p = os.path.expanduser(item.strip())
            if p.endswith(".py") and os.path.isfile(p):
                parent = os.path.dirname(os.path.realpath(p))
                return _normalize_rag_dir(parent)
    cmd = entry.get("command")
    if isinstance(cmd, str) and cmd.strip():
        p = os.path.expanduser(cmd.strip())
        parts = Path(p).parts
        if ".venv" in parts:
            idx = parts.index(".venv")
            cand = str(Path(*parts[:idx]))
            if os.path.isdir(cand):
                return _normalize_rag_dir(os.path.realpath(cand))
    return None


def _parse_codex_toml_servers(toml_path: Path) -> dict[str, dict]:
    servers: dict[str, dict] = {}
    try:
        raw_text = toml_path.read_text(encoding="utf-8")
    except OSError:
        return servers
    try:
        import tomllib  # type: ignore[attr-defined]
    except Exception:
        tomllib = None
    if tomllib is not None:
        try:
            data = tomllib.loads(raw_text)
            mcp = data.get("mcp_servers")
            if isinstance(mcp, dict):
                for name, val in mcp.items():
                    if isinstance(val, dict):
                        servers[str(name)] = val
            return servers
        except Exception:
            pass

    current_section: str | None = None
    current_sub: str | None = None
    for line in raw_text.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        m = re.match(r"^\[mcp_servers\.([A-Za-z0-9_.-]+)(?:\.(env))?\]$", s)
        if m:
            current_section = m.group(1)
            current_sub = m.group(2)
            servers.setdefault(current_section, {})
            if current_sub == "env":
                servers[current_section].setdefault("env", {})
            continue
        if s.startswith("["):
            current_section = None
            current_sub = None
            continue
        if current_section and "=" in s:
            k, v = s.split("=", 1)
            k = k.strip()
            v = v.strip()
            if current_sub == "env":
                if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
                    v = v[1:-1]
                servers[current_section]["env"][k] = v
            elif k == "command":
                if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
                    v = v[1:-1]
                servers[current_section]["command"] = v
            elif k == "args" and v.startswith("["):
                try:
                    parsed = json.loads(v)
                    if isinstance(parsed, list):
                        servers[current_section]["args"] = parsed
                except Exception:
                    pass
    return servers


def _read_mcp_hints() -> tuple[str | None, str | None]:
    rag_root: str | None = None
    ac_root: str | None = None
    if home_path is None:
        return None, None

    json_configs = [
        home_path / ".claude.json",
        home_path / ".gemini" / "antigravity" / "mcp_config.json",
    ]
    all_servers: dict[str, list[dict]] = {}

    def _collect_map(mapping: object) -> None:
        if not isinstance(mapping, dict):
            return
        for name, entry in mapping.items():
            if isinstance(entry, dict):
                all_servers.setdefault(str(name), []).append(entry)

    for cfg in json_configs:
        if not cfg.is_file():
            continue
        try:
            obj = json.loads(cfg.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(obj, dict):
            _collect_map(obj.get("mcpServers"))
            projects = obj.get("projects")
            if isinstance(projects, dict):
                for pval in projects.values():
                    if isinstance(pval, dict):
                        _collect_map(pval.get("mcpServers"))

    codex_cfg = home_path / ".codex" / "config.toml"
    if codex_cfg.is_file():
        _collect_map(_parse_codex_toml_servers(codex_cfg))

    for name in ("ai-harness-rag", "rag-harness", "rag_harness"):
        for entry in all_servers.get(name, []):
            rag_root = _infer_rag_root_from_entry(entry)
            if rag_root:
                break
        if rag_root:
            break

    for name in ("agent-context", "agent-context-mcp-server", "agent_context"):
        for entry in all_servers.get(name, []):
            ac_root = _infer_ac_root_from_entry(entry)
            if ac_root:
                break
        if ac_root:
            break

    return rag_root, ac_root


def _probe_candidates(candidates: list[Path]) -> str | None:
    for cand in candidates:
        resolved = _expand_dir(str(cand))
        if resolved:
            return resolved
    return None


roles_kv = _find_roles_conf()
mcp_rag, mcp_ac = _read_mcp_hints()
parent_dir = repo_root.parent

resolved_abs: dict[str, str] = {}

# 1. Explicit CLI flags (strictly validated if provided)
explicit_specs = [
    ("workflow", has_wf_raw == "1", opt_wf_raw, "--workflow-root"),
    ("rag-harness", has_rag_raw == "1", opt_rag_raw, "--rag-root"),
    ("agent-context-mcp-server", has_ac_raw == "1", opt_ac_raw, "--ac-root"),
]
for alias, is_set, raw_val, flag_name in explicit_specs:
    if is_set:
        d = _expand_dir(raw_val)
        if not d:
            print(f"[ERROR] {flag_name} directory does not exist: {raw_val}", file=sys.stderr)
            raise SystemExit(2)
        resolved_abs[alias] = d

# 2. roles.conf
if "workflow" not in resolved_abs and roles_kv.get("repo_root"):
    d = _expand_dir(roles_kv["repo_root"])
    if d:
        resolved_abs["workflow"] = d

if "rag-harness" not in resolved_abs and roles_kv.get("rag_harness_root"):
    d = _expand_dir(roles_kv["rag_harness_root"])
    if d:
        resolved_abs["rag-harness"] = d

if "agent-context-mcp-server" not in resolved_abs:
    if roles_kv.get("ac_root"):
        d = _expand_dir(roles_kv["ac_root"])
        if d:
            resolved_abs["agent-context-mcp-server"] = d
    if "agent-context-mcp-server" not in resolved_abs and roles_kv.get("ac_config_dir"):
        d = _expand_dir(roles_kv["ac_config_dir"])
        if d:
            resolved_abs["agent-context-mcp-server"] = (
                os.path.dirname(d) if os.path.basename(d) == "config" else d
            )

# 3. Existing MCP configs
if "rag-harness" not in resolved_abs and mcp_rag:
    resolved_abs["rag-harness"] = mcp_rag
if "agent-context-mcp-server" not in resolved_abs and mcp_ac:
    resolved_abs["agent-context-mcp-server"] = mcp_ac

# 4. Candidate directory probing
wf_cands = [parent_dir / "workflow", parent_dir / "project" / "workflow"]
rag_cands = [parent_dir / "rag-harness", parent_dir / "project" / "rag-harness"]
ac_cands = [
    parent_dir / "agent-context-mcp-server",
    parent_dir / "project" / "agent-context-mcp-server",
]
if home_path is not None:
    wf_cands.extend([home_path / "playground" / "workflow", home_path / "workflow"])
    rag_cands.extend([home_path / "playground" / "rag-harness", home_path / "rag-harness"])
    ac_cands.extend(
        [
            home_path / "playground" / "project" / "agent-context-mcp-server",
            home_path / "playground" / "agent-context-mcp-server",
            home_path / "project" / "agent-context-mcp-server",
            home_path / "agent-context-mcp-server",
        ]
    )

if "workflow" not in resolved_abs:
    d = _probe_candidates(wf_cands)
    if d:
        resolved_abs["workflow"] = d
if "rag-harness" not in resolved_abs:
    d = _probe_candidates(rag_cands)
    if d:
        resolved_abs["rag-harness"] = d
if "agent-context-mcp-server" not in resolved_abs:
    d = _probe_candidates(ac_cands)
    if d:
        resolved_abs["agent-context-mcp-server"] = d

print(f"workflow={resolved_abs.get('workflow', '')}")
print(f"rag-harness={resolved_abs.get('rag-harness', '')}")
print(f"agent-context-mcp-server={resolved_abs.get('agent-context-mcp-server', '')}")
PY
}

write_link_config() {
  local wf_abs="$1"
  local rag_abs="$2"
  local ac_abs="$3"

  "$PY_BIN" - "$REPO_ROOT" "$wf_abs" "$rag_abs" "$ac_abs" <<'PY'
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

repo_root_raw, wf_raw, rag_raw, ac_raw = sys.argv[1:5]
repo_root = Path(repo_root_raw).resolve()
repo_real = os.path.realpath(str(repo_root))
forbidden_user_seg = "/" + "Users/"


def _to_relative_root(alias: str, target_abs: str) -> str:
    rel = os.path.relpath(target_abs, repo_real).replace("\\", "/")
    if (
        not rel
        or os.path.isabs(rel)
        or rel.startswith(("/", "~", "\\"))
        or forbidden_user_seg in rel
    ):
        raise ValueError(
            f"Resolved path for {alias!r} cannot be represented as a safe relative path from {repo_real}: {rel!r}"
        )
    return rel


resolved_abs: dict[str, str] = {}
for alias, raw_val in (
    ("workflow", wf_raw),
    ("rag-harness", rag_raw),
    ("agent-context-mcp-server", ac_raw),
):
    if raw_val and raw_val.strip():
        p = os.path.realpath(os.path.expanduser(raw_val.strip()))
        if not os.path.isdir(p):
            print(f"[ERROR] Resolved directory for {alias} does not exist: {raw_val}", file=sys.stderr)
            raise SystemExit(2)
        resolved_abs[alias] = p

if not resolved_abs:
    print(
        "[ERROR] Link mode enabled, but no candidate repositories were found for workflow, rag-harness, or agent-context-mcp-server.",
        file=sys.stderr,
    )
    raise SystemExit(2)

local_roots_path = repo_root / "config" / "roots.local.json"
existing_data: dict[str, str] = {}
if local_roots_path.is_file():
    try:
        loaded = json.loads(local_roots_path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            print("[ERROR] Existing config/roots.local.json must be a JSON object.", file=sys.stderr)
            raise SystemExit(2)
        for k, v in loaded.items():
            if isinstance(k, str) and isinstance(v, str):
                existing_data[k] = v
    except SystemExit:
        raise
    except Exception as exc:
        print(f"[ERROR] Failed to parse existing config/roots.local.json: {exc}", file=sys.stderr)
        raise SystemExit(2)

for alias, abs_dir in resolved_abs.items():
    existing_data[alias] = _to_relative_root(alias, abs_dir)

serialized = json.dumps(existing_data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
local_roots_path.parent.mkdir(parents=True, exist_ok=True)
if local_roots_path.is_file():
    try:
        current_text = local_roots_path.read_text(encoding="utf-8")
        if current_text == serialized:
            print(f"[INFO] config/roots.local.json unchanged ({len(existing_data)} entries).", file=sys.stderr)
            for alias in sorted(resolved_abs.keys()):
                print(f"[INFO]   {alias}: {existing_data[alias]}", file=sys.stderr)
            raise SystemExit(0)
    except OSError:
        pass

tmp_path = local_roots_path.parent / f".roots.local.json.tmp.{os.getpid()}"
tmp_path.write_text(serialized, encoding="utf-8")
os.replace(tmp_path, local_roots_path)

print(f"[INFO] Wrote {local_roots_path} ({len(existing_data)} entries).", file=sys.stderr)
for alias in sorted(resolved_abs.keys()):
    print(f"[INFO]   {alias}: {existing_data[alias]}", file=sys.stderr)
PY
}

apply_link_config() {
  local defaults_out def_wf def_rag def_ac final_wf final_rag final_ac
  defaults_out="$(detect_link_defaults)" || return $?
  def_wf="$(printf '%s\n' "$defaults_out" | sed -n 's/^workflow=//p' | head -n 1)"
  def_rag="$(printf '%s\n' "$defaults_out" | sed -n 's/^rag-harness=//p' | head -n 1)"
  def_ac="$(printf '%s\n' "$defaults_out" | sed -n 's/^agent-context-mcp-server=//p' | head -n 1)"

  if [ "$INTERACTIVE_LINK" -eq 1 ]; then
    prompt_repo_path "workflow" "$def_wf"
    final_wf="$PROMPT_RESULT"
    prompt_repo_path "rag-harness" "$def_rag"
    final_rag="$PROMPT_RESULT"
    prompt_repo_path "agent-context-mcp-server" "$def_ac"
    final_ac="$PROMPT_RESULT"
  else
    final_wf="$def_wf"
    final_rag="$def_rag"
    final_ac="$def_ac"
  fi

  write_link_config "$final_wf" "$final_rag" "$final_ac"
}

if [ "$DO_LINK" -eq 1 ]; then
  apply_link_config
else
  log_info "Standalone mode: config/roots.local.json untouched."
fi

if [ "$OPT_SKIP_DEPS" -eq 0 ]; then
  kev_script="${REPO_ROOT}/scripts/install_kev.sh"
  laya_script="${REPO_ROOT}/scripts/install_laya.sh"
  if [ ! -f "$kev_script" ]; then
    log_error "Missing dependency installer: ${kev_script}"
    exit 1
  fi
  if [ ! -f "$laya_script" ]; then
    log_error "Missing dependency installer: ${laya_script}"
    exit 1
  fi

  set --
  if [ "$OPT_SKIP_WARM" -eq 1 ]; then
    set -- "$@" --skip-warm
  fi
  if [ "$OPT_FORCE_SYNC" -eq 1 ]; then
    set -- "$@" --force-sync
  fi
  log_info "Running scripts/install_kev.sh..."
  bash "$kev_script" "$@"

  set --
  if [ "$OPT_FORCE_LAYA" -eq 1 ]; then
    set -- "$@" --force
  fi
  log_info "Running scripts/install_laya.sh..."
  bash "$laya_script" "$@"
else
  log_info "Skipping dependency installers (--skip-deps)."
fi

log_info "kev-harness install completed."
