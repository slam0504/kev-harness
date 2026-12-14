#!/usr/bin/env bash
# End-to-end split verification for kev-harness (public mode + private overlay mode + external repo readonly check).
# Bash 3.2 compatible.
#
# Usage:
#   scripts/verify_split.sh [--public-only] [--private-dir <dir>] [-h|--help]
#
# Exit codes:
#   0  All executed verification steps passed and external git repos are untouched
#   1  Verification failed or an external git repo changed during execution
#   2  CLI usage error or invalid --private-dir

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/_lib.sh
source "${SCRIPT_DIR}/_lib.sh"

REPO_ROOT="$(kevh_repo_root)"
cd "${REPO_ROOT}"

PYTHON_BIN="${KEVH_VERIFY_SPLIT_PYTHON_BIN:-${REPO_ROOT}/.venv/bin/python}"
if [ ! -x "${PYTHON_BIN}" ]; then
  PYTHON_BIN="$(_kevh_python)"
fi

usage() {
  cat >&2 <<'EOF'
Usage: scripts/verify_split.sh [--public-only] [--private-dir <dir>] [-h|--help]

Options:
  --public-only        Skip Step 3 (private overlay verification) with explicit [SKIP]
  --private-dir <dir>  Private overlay directory for Step 3 (defaults to .private/ when present)
  -h, --help           Show this help message and exit 0

Exit codes:
  0  All executed checks passed and external git repos remained unmodified
  1  Any check failed or an external git repo was modified
  2  CLI usage error or missing/invalid --private-dir
EOF
}

PUBLIC_ONLY=0
PRIVATE_DIR_ARG=""

while [ "$#" -gt 0 ]; do
  case "$1" in
    --public-only)
      PUBLIC_ONLY=1
      shift
      ;;
    --private-dir)
      if [ "$#" -lt 2 ] || [ -z "${2:-}" ]; then
        usage
        kevh_die 2 "--private-dir requires a non-empty directory path."
      fi
      PRIVATE_DIR_ARG="$2"
      shift 2
      ;;
    --private-dir=*)
      PRIVATE_DIR_ARG="${1#--private-dir=}"
      if [ -z "${PRIVATE_DIR_ARG}" ]; then
        usage
        kevh_die 2 "--private-dir requires a non-empty directory path."
      fi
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

if [ "${PUBLIC_ONLY}" -eq 1 ] && [ -n "${PRIVATE_DIR_ARG}" ]; then
  usage
  kevh_die 2 "--public-only and --private-dir cannot be combined."
fi

PRIVATE_DIR=""
if [ "${PUBLIC_ONLY}" -eq 0 ]; then
  if [ -n "${PRIVATE_DIR_ARG}" ]; then
    case "${PRIVATE_DIR_ARG}" in
      /*) PRIVATE_DIR="${PRIVATE_DIR_ARG}" ;;
      *)  PRIVATE_DIR="${REPO_ROOT}/${PRIVATE_DIR_ARG}" ;;
    esac
    if [ ! -d "${PRIVATE_DIR}" ]; then
      kevh_die 2 "Private overlay directory does not exist: ${PRIVATE_DIR}"
    fi
    PRIVATE_DIR="$(cd "${PRIVATE_DIR}" && pwd)"
  elif [ -n "${KEV_HARNESS_PRIVATE_DIR:-}" ]; then
    case "${KEV_HARNESS_PRIVATE_DIR}" in
      /*) PRIVATE_DIR="${KEV_HARNESS_PRIVATE_DIR}" ;;
      *)  PRIVATE_DIR="${REPO_ROOT}/${KEV_HARNESS_PRIVATE_DIR}" ;;
    esac
    if [ -d "${PRIVATE_DIR}" ]; then
      PRIVATE_DIR="$(cd "${PRIVATE_DIR}" && pwd)"
    else
      PRIVATE_DIR=""
    fi
  elif [ -d "${REPO_ROOT}/.private" ]; then
    PRIVATE_DIR="$(cd "${REPO_ROOT}/.private" && pwd)"
  fi
fi

TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/kevh-verify-split.XXXXXX")"
SNAPSHOT_FILE="${TMP_DIR}/ext_snapshot_before.json"

cleanup() {
  rm -rf "${TMP_DIR}"
}
trap cleanup EXIT INT TERM

# ---------------------------------------------------------------------------
# Step 1: External git repository pre-run snapshot
# ---------------------------------------------------------------------------
kevh_log_info "=== Step 1/4: External git repo pre-run snapshot ==="
SNAPSHOT_PRIVATE_CANDIDATE="${PRIVATE_DIR}"
if [ -z "${SNAPSHOT_PRIVATE_CANDIDATE}" ] && [ -d "${REPO_ROOT}/.private" ]; then
  SNAPSHOT_PRIVATE_CANDIDATE="$(cd "${REPO_ROOT}/.private" && pwd)"
fi

"${PYTHON_BIN}" - "${REPO_ROOT}" "${SNAPSHOT_FILE}" "${SNAPSHOT_PRIVATE_CANDIDATE}" <<'PY'
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

repo_root = Path(sys.argv[1]).resolve()
out_file = Path(sys.argv[2])
priv_candidate = sys.argv[3].strip()

src_dir = repo_root / "src"
if str(src_dir) not in sys.path:
    sys.path.insert(0, str(src_dir))

from kevh import registry  # noqa: E402

combined_roots: dict[str, str] = {}

# Always inspect public roots first, then overlay roots when available.
os.environ["KEV_HARNESS_PRIVATE_DIR"] = ""
combined_roots.update(registry.load_roots(repo_root=repo_root))

if priv_candidate and Path(priv_candidate).is_dir():
    os.environ["KEV_HARNESS_PRIVATE_DIR"] = priv_candidate
    combined_roots.update(registry.load_roots(repo_root=repo_root))

git_repos: dict[str, list[str]] = {}
for alias, rel in sorted(combined_roots.items()):
    target = (repo_root / rel).resolve()
    if not target.is_dir() or target == repo_root:
        continue
    proc = subprocess.run(
        ["git", "-C", str(target), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        continue
    git_top = str(Path(proc.stdout.strip()).resolve())
    if git_top == str(repo_root):
        continue
    git_repos.setdefault(git_top, []).append(alias)

entries: list[dict[str, object]] = []
for git_top, aliases in sorted(git_repos.items()):
    head_proc = subprocess.run(
        ["git", "-C", git_top, "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    if head_proc.returncode != 0:
        raise RuntimeError(
            f"Failed to read HEAD for external repo {git_top}: {head_proc.stderr.strip()}"
        )
    status_proc = subprocess.run(
        ["git", "-C", git_top, "status", "--porcelain"],
        capture_output=True,
        text=True,
        check=False,
    )
    if status_proc.returncode != 0:
        raise RuntimeError(
            f"Failed to read git status for external repo {git_top}: {status_proc.stderr.strip()}"
        )
    entries.append(
        {
            "repo_root": git_top,
            "aliases": sorted(set(aliases)),
            "head": head_proc.stdout.strip(),
            "status_porcelain": status_proc.stdout,
        }
    )

out_file.write_text(
    json.dumps({"repos": entries}, ensure_ascii=False, indent=2) + "\n",
    encoding="utf-8",
)
print(f"[OK] External repo pre-run snapshot captured ({len(entries)} git repo(s)).")
PY

# ---------------------------------------------------------------------------
# Step 2: Public mode full verification (KEV_HARNESS_PRIVATE_DIR="")
# ---------------------------------------------------------------------------
kevh_log_info "=== Step 2/4: Public mode verification (KEV_HARNESS_PRIVATE_DIR=\"\") ==="

KEV_HARNESS_PRIVATE_DIR="" "${PYTHON_BIN}" "${REPO_ROOT}/scripts/check_public_boundary.py"

KEV_HARNESS_PRIVATE_DIR="" "${PYTHON_BIN}" "${REPO_ROOT}/scripts/secret_scan.py" \
  --root . \
  --exclude vendor,.models,node_modules,.scratch,.venv,.agent,.remember,.private \
  --url-allowlist config/secret_url_allowlist.json

KEV_HARNESS_PRIVATE_DIR="" "${PYTHON_BIN}" "${REPO_ROOT}/scripts/build_dataset.py" --public --check

KEV_HARNESS_PRIVATE_DIR="" bash "${REPO_ROOT}/scripts/run_all.sh" --public

# ---------------------------------------------------------------------------
# Step 3: Private overlay mode verification
# ---------------------------------------------------------------------------
kevh_log_info "=== Step 3/4: Private overlay mode verification ==="

if [ "${PUBLIC_ONLY}" -eq 1 ]; then
  echo "[SKIP] private-only: --public-only specified; skipped private overlay verification."
elif [ -z "${PRIVATE_DIR}" ] || [ ! -d "${PRIVATE_DIR}" ]; then
  echo "[SKIP] private-only: no private overlay directory found (.private/ absent)."
else
  "${PYTHON_BIN}" "${REPO_ROOT}/scripts/overlay_migrate.py" --verify --dest "${PRIVATE_DIR}"

  KEV_HARNESS_PRIVATE_DIR="${PRIVATE_DIR}" "${PYTHON_BIN}" - "${REPO_ROOT}" "${PRIVATE_DIR}" <<'PY'
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

repo_root = Path(sys.argv[1]).resolve()
expected_priv = Path(sys.argv[2]).resolve()

for extra in (str(repo_root / "src"), str(repo_root / "scripts")):
    if extra not in sys.path:
        sys.path.insert(0, extra)

from kevh import overlay, registry  # noqa: E402
from spec_checks import _common  # noqa: E402

actual_priv = overlay.private_dir(repo_root)
if actual_priv != expected_priv or not overlay.is_private_mode(repo_root):
    raise AssertionError(
        f"Expected active private_dir={expected_priv}, got {actual_priv}"
    )

roots = registry.load_roots(repo_root=repo_root)
if len(roots) <= 4:
    raise AssertionError(
        f"Expected merged overlay roots > 4, got {len(roots)}: {sorted(roots)}"
    )

nodes = registry.load_nodes(repo_root=repo_root)
if len(nodes) != 34:
    raise AssertionError(f"Expected 34 merged nodes (L0/L1/L2), got {len(nodes)}")
tiers = {node.get("tier") for node in nodes}
if not {"L0", "L1", "L2"}.issubset(tiers):
    raise AssertionError(f"Merged nodes missing expected L0/L1/L2 tiers: {sorted(tiers)}")

golden_path = overlay.overlay_path("data/golden/all.jsonl", repo_root=repo_root)
if golden_path is None or not golden_path.is_file():
    raise AssertionError("overlay_path('data/golden/all.jsonl') failed to resolve.")

priv_spec_mod = overlay.overlay_path("scripts/spec_checks/gas_review_pr.py", repo_root=repo_root)
if priv_spec_mod is None or not priv_spec_mod.is_file():
    raise AssertionError(
        "overlay_path('scripts/spec_checks/gas_review_pr.py') failed to resolve."
    )

descriptors = _common.discover_spec_checkers(repo_root=repo_root)
private_available = [d for d in descriptors if d.private_only and d.available]
if not private_available:
    raise AssertionError(
        f"No private spec checker discovered in overlay mode: {descriptors}"
    )

verify_specs_py = str(repo_root / "scripts" / "verify_specs.py")
env = dict(os.environ)
env["KEV_HARNESS_PRIVATE_DIR"] = str(expected_priv)

proc_all = subprocess.run(
    [sys.executable, verify_specs_py, "--spec", "all", "--json"],
    cwd=str(repo_root),
    env=env,
    capture_output=True,
    text=True,
    check=False,
)

if proc_all.returncode == 0:
    payload = json.loads(proc_all.stdout)
    if not payload.get("ok") or not payload.get("private_mode"):
        raise AssertionError(f"verify_specs.py --spec all --json unexpected payload: {payload}")
    spec_names = {item.get("spec") for item in payload.get("results", [])}
    if not any(d.name in spec_names for d in private_available):
        raise AssertionError(
            f"verify_specs.py --spec all --json did not execute private spec module: {spec_names}"
        )
else:
    # M7 backup of gas_review_pr.py defaults to repo-relative docs/gas-review-pr-kev-spec.md
    # before M8 moved that doc into .private/docs/. Verify via explicit --doc overlay path.
    overlay_doc = overlay.overlay_path("docs/gas-review-pr-kev-spec.md", repo_root=repo_root)
    if (
        overlay_doc is not None
        and overlay_doc.is_file()
        and "Spec file not found" in proc_all.stderr
        and "gas-review-pr" in proc_all.stderr
    ):
        proc_wf = subprocess.run(
            [sys.executable, verify_specs_py, "--spec", "workflow-rag", "--json"],
            cwd=str(repo_root),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc_wf.returncode != 0:
            raise AssertionError(
                f"verify_specs.py --spec workflow-rag --json failed: {proc_wf.stderr}"
            )
        wf_payload = json.loads(proc_wf.stdout)
        if not wf_payload.get("ok") or not wf_payload.get("private_mode"):
            raise AssertionError(f"Unexpected workflow-rag payload in private mode: {wf_payload}")

        proc_gas = subprocess.run(
            [
                sys.executable,
                verify_specs_py,
                "--spec",
                "gas-review-pr",
                "--doc",
                str(overlay_doc),
                "--json",
            ],
            cwd=str(repo_root),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc_gas.returncode != 0:
            raise AssertionError(
                f"verify_specs.py --spec gas-review-pr --doc {overlay_doc} failed: {proc_gas.stderr}"
            )
        gas_payload = json.loads(proc_gas.stdout)
        if not gas_payload.get("ok") or gas_payload.get("spec") != "gas-review-pr":
            raise AssertionError(f"Unexpected gas-review-pr payload: {gas_payload}")
    else:
        raise AssertionError(
            f"verify_specs.py --spec all --json failed (rc={proc_all.returncode}): {proc_all.stderr}"
        )

print(
    f"[OK] Private overlay verified: roots={len(roots)}, nodes={len(nodes)}, "
    f"private_specs={[d.name for d in private_available]}."
)
PY
fi

# ---------------------------------------------------------------------------
# Step 4: External git repository zero-modification check
# ---------------------------------------------------------------------------
kevh_log_info "=== Step 4/4: External git repo zero-modification check ==="

"${PYTHON_BIN}" - "${SNAPSHOT_FILE}" <<'PY'
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

snapshot_file = Path(sys.argv[1])
data = json.loads(snapshot_file.read_text(encoding="utf-8"))
repos = data.get("repos", [])

mismatches: list[str] = []
for item in repos:
    git_top = str(item["repo_root"])
    expected_head = str(item["head"])
    expected_status = str(item["status_porcelain"])

    if not Path(git_top).is_dir():
        mismatches.append(f"{git_top}: directory disappeared during verification")
        continue

    head_proc = subprocess.run(
        ["git", "-C", git_top, "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    if head_proc.returncode != 0:
        mismatches.append(f"{git_top}: failed to read HEAD ({head_proc.stderr.strip()})")
        continue
    actual_head = head_proc.stdout.strip()
    if actual_head != expected_head:
        mismatches.append(f"{git_top}: HEAD changed {expected_head} -> {actual_head}")

    status_proc = subprocess.run(
        ["git", "-C", git_top, "status", "--porcelain"],
        capture_output=True,
        text=True,
        check=False,
    )
    if status_proc.returncode != 0:
        mismatches.append(
            f"{git_top}: failed to read git status ({status_proc.stderr.strip()})"
        )
        continue
    actual_status = status_proc.stdout
    if actual_status != expected_status:
        mismatches.append(
            f"{git_top}: git status --porcelain changed\n"
            f"--- before ---\n{expected_status}--- after ---\n{actual_status}"
        )

if mismatches:
    for msg in mismatches:
        print(f"[FAIL] {msg}", file=sys.stderr)
    print(
        f"[ERROR] External repo zero-modification check failed ({len(mismatches)} mismatch(es)).",
        file=sys.stderr,
    )
    sys.exit(1)

print(f"[OK] Verified {len(repos)} external git repo(s) unmodified (HEAD & status identical).")
PY

echo "[OK] verify_split.sh completed successfully."
exit 0
