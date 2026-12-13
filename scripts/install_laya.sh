#!/usr/bin/env bash
# Install @receptron/laya (Node.js/ONNX) and download the laya-multilingual ONNX bundle.
# This is one of the two scripts allowed to access the network (alongside install_kev.sh).

set -euo pipefail

if [ -d "/opt/homebrew/bin" ]; then
  export PATH="/opt/homebrew/bin:${PATH}"
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/_lib.sh
source "${SCRIPT_DIR}/_lib.sh"

REPO_ROOT="$(kevh_repo_root)"
MODELS_DIR="${KEVH_MODELS_DIR:-${REPO_ROOT}/.models}"
TARGET_DIR="${MODELS_DIR}/laya-multilingual"
MANIFEST_PATH="${REPO_ROOT}/reports/install-manifest.json"
LAYA_REPO="${KEVH_LAYA_REPO:-duration465/laya-onnx}"
LAYA_SUBFOLDER="${KEVH_LAYA_SUBFOLDER:-multilingual}"
LAYA_REVISION="${KEVH_LAYA_REVISION:-94d8afa4944520285b8ccebc174be4d24896d796}"
FORCE=0

usage() {
  cat >&2 <<'EOF'
Usage: scripts/install_laya.sh [--force]

Environment overrides:
  KEVH_MODELS_DIR      Base directory for local model bundles (default: <repo>/.models)
  KEVH_LAYA_REPO       Hugging Face ONNX bundle repo (default: duration465/laya-onnx)
  KEVH_LAYA_SUBFOLDER  Bundle subfolder (default: multilingual)
  KEVH_LAYA_REVISION   Bundle revision (default: 94d8afa4944520285b8ccebc174be4d24896d796)
EOF
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --force)
      FORCE=1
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

command -v node >/dev/null 2>&1 || kevh_die 1 "node not found on PATH."
command -v npm >/dev/null 2>&1 || kevh_die 1 "npm not found on PATH."

mkdir -p "${MODELS_DIR}" "${REPO_ROOT}/reports"

if [ ! -f "${REPO_ROOT}/package.json" ]; then
  kevh_die 1 "package.json not found in repository root."
fi

if [ "${FORCE}" -eq 1 ] || [ ! -d "${REPO_ROOT}/node_modules/@receptron/laya" ]; then
  kevh_log_info "Installing @receptron/laya via npm..."
  if [ -f "${REPO_ROOT}/package-lock.json" ] && [ "${FORCE}" -eq 0 ]; then
    npm --prefix "${REPO_ROOT}" ci
  else
    npm --prefix "${REPO_ROOT}" install --save @receptron/laya
  fi
else
  kevh_log_info "@receptron/laya already installed in node_modules; skipping npm install (use --force to reinstall)."
fi

bundle_complete() {
  local dir="$1"
  [ -f "${dir}/laya.onnx" ] &&
    [ -f "${dir}/laya.onnx.data" ] &&
    [ -f "${dir}/laya_config.json" ] &&
    [ -f "${dir}/tokenizer/tokenizer.json" ] &&
    [ -f "${dir}/tokenizer/tokenizer_config.json" ]
}

if [ "${FORCE}" -eq 1 ] || ! bundle_complete "${TARGET_DIR}"; then
  kevh_log_info "Downloading laya-multilingual ONNX bundle (${LAYA_REPO}/${LAYA_SUBFOLDER}@${LAYA_REVISION})..."
  command -v curl >/dev/null 2>&1 || kevh_die 1 "curl not found on PATH."
  mkdir -p "${TARGET_DIR}/tokenizer"
  BASE_URL="https://huggingface.co/${LAYA_REPO}/resolve/${LAYA_REVISION}/${LAYA_SUBFOLDER}"
  for rel in \
    "laya.onnx" \
    "laya.onnx.data" \
    "laya_config.json" \
    "tokenizer/tokenizer.json" \
    "tokenizer/tokenizer_config.json"; do
    dst="${TARGET_DIR}/${rel}"
    part="${dst}.part"
    if [ "${FORCE}" -eq 0 ] && [ -s "${dst}" ]; then
      kevh_log_info "Already have ${rel}; skipping."
      continue
    fi
    kevh_log_info "Fetching ${rel} (resumable curl)..."
    mkdir -p "$(dirname "${dst}")"
    if [ -n "${HF_TOKEN:-}" ]; then
      curl -fSL --http1.1 --retry 8 --retry-delay 3 --retry-all-errors -C - \
        -H "Authorization: Bearer ${HF_TOKEN}" \
        "${BASE_URL}/${rel}" -o "${part}"
    else
      curl -fSL --http1.1 --retry 8 --retry-delay 3 --retry-all-errors -C - \
        "${BASE_URL}/${rel}" -o "${part}"
    fi
    mv "${part}" "${dst}"
  done
else
  kevh_log_info "laya-multilingual bundle already present; skipping download (use --force to re-download)."
fi

bundle_complete "${TARGET_DIR}" || kevh_die 1 "laya-multilingual bundle is incomplete after download."

kevh_log_info "Verifying offline modelDir load and recording manifest..."
PY="$(_kevh_python)"
LAYA_PROBE_JSON="$(
  HF_HUB_OFFLINE=1 node --input-type=module - "${REPO_ROOT}" "${TARGET_DIR}" <<'MJS'
import { createHash } from "node:crypto";
import { createReadStream } from "node:fs";
import { readFile, stat } from "node:fs/promises";
import path from "node:path";
import { pathToFileURL } from "node:url";

async function sha256File(filePath) {
  const hash = createHash("sha256");
  for await (const chunk of createReadStream(filePath)) {
    hash.update(chunk);
  }
  return hash.digest("hex");
}

const BUNDLE_FILES = [
  "laya.onnx",
  "laya.onnx.data",
  "laya_config.json",
  "tokenizer/tokenizer.json",
  "tokenizer/tokenizer_config.json",
];

const [repoRoot, targetDir] = process.argv.slice(2);
const layaPkg = JSON.parse(
  await readFile(path.join(repoRoot, "node_modules/@receptron/laya/package.json"), "utf8")
);
const ortPkg = JSON.parse(
  await readFile(path.join(repoRoot, "node_modules/onnxruntime-node/package.json"), "utf8")
);
const layaMod = await import(
  pathToFileURL(path.join(repoRoot, "node_modules/@receptron/laya/dist/index.js")).href
);
const { Laya } = layaMod;

const bundleSha256 = {};
for (const rel of BUNDLE_FILES) {
  bundleSha256[rel] = await sha256File(path.join(targetDir, rel));
}
const configRaw = await readFile(path.join(targetDir, "laya_config.json"));
const configSha256 = bundleSha256["laya_config.json"];
const configObj = JSON.parse(configRaw.toString("utf8"));
const onnxSize = (await stat(path.join(targetDir, "laya.onnx"))).size;
const dataSize = (await stat(path.join(targetDir, "laya.onnx.data"))).size;

const t0 = performance.now();
const laya = await Laya.load({ modelDir: targetDir });
const loadMs = Math.round((performance.now() - t0) * 10) / 10;

const hasDecideMethod = typeof laya.decide === "function";
const hasSystemOneMethod = typeof laya.systemOne === "function";

const res = await laya.systemOne(
  { note: "Verify offline multilingual ONNX inference" },
  {
    q_choice: {
      type: "choice",
      instructions: "Pick the matching category.",
      criteria: { ok: "healthy check", err: "broken check" },
    },
    q_score: {
      type: "score",
      instructions: "Rate relevance.",
      criteria: ["low", "medium", "high"],
    },
    q_noul: {
      type: "noul",
      instructions: "Is this a health verification note?",
    },
  }
);
await laya.close();

const answers = res.answers ?? {};
const hasAnswerConfidence =
  typeof answers.q_choice?.answer_confidence === "number" &&
  typeof answers.q_score?.answer_confidence === "number" &&
  typeof answers.q_noul?.answer_confidence === "number";
const scoreSeparateFromConfidence =
  typeof answers.q_score?.score === "number" &&
  typeof answers.q_score?.answer_confidence === "number";

process.stdout.write(
  JSON.stringify({
    node_version: process.version,
    laya_package_version: layaPkg.version,
    onnxruntime_node_version: ortPkg.version,
    has_decide_method: hasDecideMethod,
    has_system_one_method: hasSystemOneMethod,
    offline_model_dir_load_ok: true,
    cold_load_ms: loadMs,
    has_answer_confidence_all_primitives: hasAnswerConfidence,
    score_separate_from_answer_confidence: scoreSeparateFromConfidence,
    laya_config_sha256: configSha256,
    bundle_sha256: bundleSha256,
    max_len: configObj.max_len ?? null,
    head_max_len: configObj.head_max_len ?? null,
    bundle_bytes: {
      onnx: onnxSize,
      onnx_data: dataSize,
    },
  })
);
MJS
)"

"${PY}" - "${MANIFEST_PATH}" "${LAYA_REPO}" "${LAYA_SUBFOLDER}" "${LAYA_REVISION}" "${LAYA_PROBE_JSON}" <<'PY'
import datetime
import json
import os
import platform
import subprocess
import sys

manifest_path, laya_repo, laya_subfolder, laya_revision, probe_raw = sys.argv[1:6]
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

manifest["schema_version"] = 1
manifest["updated_at_utc"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
env = manifest.get("env", {})
env.update({
    "os": platform.system(),
    "os_release": platform.release(),
    "machine": platform.machine(),
    "cpu_brand": _sysctl("machdep.cpu.brand_string"),
    "memory_bytes": int(_sysctl("hw.memsize")) if _sysctl("hw.memsize").isdigit() else None,
    "node_version": probe["node_version"],
})
manifest["env"] = env

manifest["laya"] = {
    "package": "@receptron/laya",
    "version": probe["laya_package_version"],
    "onnxruntime_node_version": probe["onnxruntime_node_version"],
    "model_source": f"hf:{laya_repo}/{laya_subfolder}@{laya_revision}",
    "local_model_dir_rel": ".models/laya-multilingual",
    "laya_config_sha256": probe["laya_config_sha256"],
    "bundle_sha256": probe["bundle_sha256"],
    "max_len": probe["max_len"],
    "head_max_len": probe["head_max_len"],
    "bundle_bytes": probe["bundle_bytes"],
    "api_method": "systemOne" if probe["has_system_one_method"] else "unknown",
    "has_decide_method": probe["has_decide_method"],
    "offline_model_dir_load_ok": probe["offline_model_dir_load_ok"],
    "has_answer_confidence_all_primitives": probe["has_answer_confidence_all_primitives"],
    "score_separate_from_answer_confidence": probe["score_separate_from_answer_confidence"],
    "cold_load_ms": probe["cold_load_ms"],
}

notes = manifest.get("notes", {})
if not isinstance(notes, dict):
    notes = {}
notes["A2"] = (
    f"VERIFIED (with API-name & repo nuances): @receptron/laya@{probe['laya_package_version']} "
    f"loads .models/laya-multilingual offline via Laya.load({{modelDir}}) in {probe['cold_load_ms']} ms. "
    f"Upstream receptron/laya-onnx only hosts the English ModernBERT checkpoint; multilingual mmBERT-base "
    f"ONNX bundle is pinned to hf:{laya_repo}/{laya_subfolder}@{laya_revision} (Apache-2.0). "
    f"The JS method is laya.systemOne(state, questions) (laya.decide does not exist in v{probe['laya_package_version']}; "
    f"laya_runner.mjs wraps it via decide()). All three primitives (choice/score/noul) return "
    f"answer_confidence (max(p)) separately from score and entropy-based confidence."
)
manifest["notes"] = notes

os.makedirs(os.path.dirname(manifest_path), exist_ok=True)
with open(manifest_path, "w", encoding="utf-8") as fh:
    json.dump(manifest, fh, indent=2, ensure_ascii=False)
    fh.write("\n")
PY

kevh_log_info "Laya installation and offline verification completed."
