#!/usr/bin/env bash
# Install jaredpalmer/kev from GitHub source into vendor/kev using uv (serve extra)
# and warm-download jaredpalmer/kev-0.8b and jaredpalmer/kev-4b (+ base backbones)
# into the local Hugging Face cache for offline HF_HUB_OFFLINE=1 serving.
#
# IMPORTANT: NEVER use `pip install kev` (PyPI `kev` is an unrelated legacy package).
# This is one of the two scripts allowed to access the network (alongside install_laya.sh).

set -euo pipefail

if [ -d "/opt/homebrew/bin" ]; then
  export PATH="/opt/homebrew/bin:${PATH}"
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/_lib.sh
source "${SCRIPT_DIR}/_lib.sh"
# shellcheck source=scripts/serve_kev.sh
source "${SCRIPT_DIR}/serve_kev.sh"

REPO_ROOT="$(kevh_repo_root)"
VENDOR_DIR="${KEVH_VENDOR_DIR:-${REPO_ROOT}/vendor}"
KEV_DIR="${VENDOR_DIR}/kev"
KEV_REPO_URL="${KEVH_KEV_REPO_URL:-https://github.com/jaredpalmer/kev.git}"
KEV_PINNED_COMMIT="${KEVH_KEV_COMMIT:-63cb7e57b5dfb017908c10b32267e6c01f8bba97}"
MANIFEST_PATH="${REPO_ROOT}/reports/install-manifest.json"
SKIP_WARM=0
FORCE_SYNC=0

usage() {
  cat >&2 <<'EOF'
Usage: scripts/install_kev.sh [--skip-warm] [--force-sync]

Environment overrides:
  KEVH_VENDOR_DIR    Base vendor directory (default: <repo>/vendor)
  KEVH_KEV_COMMIT    Pinned commit SHA of jaredpalmer/kev
  KEVH_HF_HOME       Optional override for HF_HOME cache directory
EOF
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --skip-warm)
      SKIP_WARM=1
      shift
      ;;
    --force-sync)
      FORCE_SYNC=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      usage
      kevh_die 2 "Unknown argument: $1"
      ;;
  esac
done

if [ -n "${KEVH_HF_HOME:-}" ]; then
  export HF_HOME="${KEVH_HF_HOME}"
fi

command -v git >/dev/null 2>&1 || kevh_die 1 "git not found on PATH."
command -v uv >/dev/null 2>&1 || kevh_die 1 "uv not found on PATH."

PY313=""
if [ -x "/opt/homebrew/bin/python3.13" ]; then
  PY313="/opt/homebrew/bin/python3.13"
elif command -v python3.13 >/dev/null 2>&1; then
  PY313="$(command -v python3.13)"
else
  kevh_die 1 "python3.13 not found (required by jaredpalmer/kev >=3.12,<3.14)."
fi

mkdir -p "${VENDOR_DIR}" "${REPO_ROOT}/reports"

if [ ! -d "${KEV_DIR}/.git" ]; then
  kevh_log_info "Cloning jaredpalmer/kev from GitHub source..."
  git clone "${KEV_REPO_URL}" "${KEV_DIR}"
fi

CURRENT_SHA="$(git -C "${KEV_DIR}" rev-parse HEAD)"
if [ -n "${KEV_PINNED_COMMIT}" ] && [ "${CURRENT_SHA}" != "${KEV_PINNED_COMMIT}" ]; then
  kevh_log_info "Checking out pinned jaredpalmer/kev commit ${KEV_PINNED_COMMIT}..."
  if ! git -C "${KEV_DIR}" cat-file -e "${KEV_PINNED_COMMIT}^{commit}" 2>/dev/null; then
    git -C "${KEV_DIR}" fetch --all --tags
  fi
  git -C "${KEV_DIR}" checkout --detach "${KEV_PINNED_COMMIT}"
  CURRENT_SHA="$(git -C "${KEV_DIR}" rev-parse HEAD)"
fi

if [ "${FORCE_SYNC}" -eq 1 ] || [ ! -x "${KEV_DIR}/.venv/bin/python" ]; then
  kevh_log_info "Running uv sync --extra serve in vendor/kev..."
  (cd "${KEV_DIR}" && uv sync --extra serve --python "${PY313}")
else
  kevh_log_info "vendor/kev/.venv already present; verifying serve extra..."
  if ! "${KEV_DIR}/.venv/bin/python" -c "import kev.serve, fastapi, uvicorn, mlx_lm" >/dev/null 2>&1; then
    (cd "${KEV_DIR}" && uv sync --extra serve --python "${PY313}")
  fi
fi

if [ "${SKIP_WARM}" -eq 0 ]; then
  kevh_log_info "Warming Hugging Face cache for ${KEV_08B_RUN} and ${KEV_4B_RUN} (+ base backbones)..."
  (
    cd "${KEV_DIR}"
    uv run --no-sync --extra serve python - "${KEV_08B_RUN}" "${KEV_4B_RUN}" <<'PY'
import sys
from transformers import AutoConfig
from kev.checkpoint import Checkpoint, resolve_run
from kev.model import load_tokenizer

for run_ref in sys.argv[1:]:
    print(f"[INFO] Warming checkpoint {run_ref}...", file=sys.stderr, flush=True)
    ck = Checkpoint(run_ref)
    meta = ck.meta
    if not ck.full:
        base_ref = f"{meta.base}@{meta.base_revision}" if meta.base_revision else meta.base
        print(f"[INFO] Warming base backbone {base_ref}...", file=sys.stderr, flush=True)
        AutoConfig.from_pretrained(meta.base, revision=meta.base_revision)
        load_tokenizer(meta.base, revision=meta.base_revision)
        resolve_run(base_ref)
    else:
        AutoConfig.from_pretrained(ck.path)
        load_tokenizer(meta.base, revision=meta.base_revision)
    print(f"[INFO] Warmed {run_ref} (hybrid={ck.hybrid_base()}, full={ck.full})", file=sys.stderr, flush=True)
PY
  )
fi

kevh_log_info "Collecting installed kev runtime metadata (offline check)..."
KEV_PROBE_JSON="$(
  cd "${KEV_DIR}"
  HF_HUB_OFFLINE=1 uv run --offline --no-sync --extra serve python - "${KEV_08B_RUN}" "${KEV_4B_RUN}" <<'PY'
import importlib.metadata
import json
import sys

def ver(pkg):
    try:
        return importlib.metadata.version(pkg)
    except importlib.metadata.PackageNotFoundError:
        return None

models_info = {}
offline_ok = True
offline_errors = {}

from kev.checkpoint import Checkpoint, mlx_available

for run_ref in sys.argv[1:]:
    repo, _, revision = run_ref.partition("@")
    try:
        ck = Checkpoint(run_ref)
        models_info[repo] = {
            "run": run_ref,
            "checkpoint_revision": revision or None,
            "base": ck.meta.base,
            "base_revision": ck.meta.base_revision,
            "weights_mode": ck.meta.weights,
            "lora_rank": ck.meta.lora,
            "temperature": round(float(ck.meta.temperature), 6),
            "is_hybrid": bool(ck.hybrid_base()),
            "offline_cache_ready": True,
        }
    except Exception as exc:
        offline_ok = False
        offline_errors[repo] = type(exc).__name__
        models_info[repo] = {
            "run": run_ref,
            "checkpoint_revision": revision or None,
            "offline_cache_ready": False,
            "error_type": type(exc).__name__,
        }

print(json.dumps({
    "python_version": sys.version.split()[0],
    "kev_version": ver("kev"),
    "mlx_available": bool(mlx_available()),
    "mlx_version": ver("mlx"),
    "mlx_lm_version": ver("mlx-lm"),
    "mlx_metal_version": ver("mlx-metal"),
    "torch_version": ver("torch"),
    "transformers_version": ver("transformers"),
    "fastapi_version": ver("fastapi"),
    "uvicorn_version": ver("uvicorn"),
    "offline_cache_ready_all": offline_ok,
    "offline_errors": offline_errors,
    "models": models_info,
}))
PY
)"

PY="$(_kevh_python)"
"${PY}" - "${MANIFEST_PATH}" "${CURRENT_SHA}" "${KEV_PROBE_JSON}" <<'PY'
import datetime
import json
import os
import platform
import subprocess
import sys

manifest_path, commit_sha, probe_raw = sys.argv[1:4]
probe = json.loads(probe_raw)

if os.path.exists(manifest_path):
    with open(manifest_path, "r", encoding="utf-8") as fh:
        manifest = json.load(fh)
else:
    manifest = {"schema_version": 1}

def _sysctl(key: str) -> str:
    try:
        return subprocess.check_output(["sysctl", "-n", key], text=True).strip()
    except Exception:
        return "unknown"

def _sw_vers(flag: str) -> str:
    try:
        return subprocess.check_output(["sw_vers", flag], text=True).strip()
    except Exception:
        return "unknown"

manifest["schema_version"] = 1
manifest["updated_at_utc"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
env = manifest.get("env", {})
env.update({
    "os": platform.system(),
    "macos_product_version": _sw_vers("-productVersion"),
    "macos_build_version": _sw_vers("-buildVersion"),
    "machine": platform.machine(),
    "cpu_brand": _sysctl("machdep.cpu.brand_string"),
    "memory_bytes": int(_sysctl("hw.memsize")) if _sysctl("hw.memsize").isdigit() else None,
    "python_version": probe["python_version"],
})
manifest["env"] = env

manifest["kev"] = {
    "source": "github:jaredpalmer/kev",
    "install_method": "git-clone + uv sync --extra serve (never pip install kev)",
    "vendor_dir_rel": "vendor/kev",
    "commit_sha": commit_sha,
    "package_version": probe["kev_version"],
    "mlx_available": probe["mlx_available"],
    "versions": {
        "python": probe["python_version"],
        "mlx": probe["mlx_version"],
        "mlx_lm": probe["mlx_lm_version"],
        "mlx_metal": probe["mlx_metal_version"],
        "torch": probe["torch_version"],
        "transformers": probe["transformers_version"],
        "fastapi": probe["fastapi_version"],
        "uvicorn": probe["uvicorn_version"],
    },
    "offline_cache_ready_all": probe["offline_cache_ready_all"],
    "models": probe["models"],
}

notes = manifest.get("notes", {})
if not isinstance(notes, dict):
    notes = {}
notes["A1"] = (
    f"VERIFIED: jaredpalmer/kev@{commit_sha[:12]} installed via `uv sync --extra serve` on "
    f"Python {probe['python_version']} / macOS {env['macos_product_version']} ({env['machine']}). "
    f"mlx=={probe['mlx_version']}, mlx-lm=={probe['mlx_lm_version']}, torch=={probe['torch_version']}. "
    f"Offline cache ready for kev-0.8b and kev-4b: {probe['offline_cache_ready_all']}."
)
manifest["notes"] = notes

os.makedirs(os.path.dirname(manifest_path), exist_ok=True)
with open(manifest_path, "w", encoding="utf-8") as fh:
    json.dump(manifest, fh, indent=2, ensure_ascii=False)
    fh.write("\n")
PY

kevh_log_info "Kev installation and cache warm-up completed (commit ${CURRENT_SHA})."
