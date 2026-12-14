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

mkdir -p "${REPO_ROOT}/.scratch"
TMP_DIR="$(mktemp -d "${REPO_ROOT}/.scratch/verify-split-XXXXXX")"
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

from kevh import overlay, redline, registry  # noqa: E402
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

redline_overlay_files = overlay.local_config_path("redline.json", repo_root=repo_root)
if not redline_overlay_files:
    raise AssertionError("Expected non-empty overlay.local_config_path('redline.json') in private mode.")
active_redline_rules = redline.load_l0_term_rules(repo_root=repo_root)
if len(active_redline_rules) <= len(redline._PUBLIC_L0_TERM_RULES):
    raise AssertionError(
        f"Expected private redline rules ({len(active_redline_rules)}) > "
        f"public rules ({len(redline._PUBLIC_L0_TERM_RULES)})."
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
if proc_all.returncode != 0:
    raise AssertionError(
        f"verify_specs.py --spec all --json failed (rc={proc_all.returncode}): {proc_all.stderr}"
    )
payload = json.loads(proc_all.stdout)
if not payload.get("ok") or not payload.get("private_mode"):
    raise AssertionError(f"verify_specs.py --spec all --json unexpected payload: {payload}")
spec_names = {item.get("spec") for item in payload.get("results", [])}
if not any(d.name in spec_names for d in private_available):
    raise AssertionError(
        f"verify_specs.py --spec all --json did not execute private spec module: {spec_names}"
    )

verify_bench_py = str(repo_root / "scripts" / "verify_benchmark.py")
phase1_report = expected_priv / "reports" / "phase1-ece-benchmark.json"
proc_bench = subprocess.run(
    [sys.executable, verify_bench_py, str(phase1_report)],
    cwd=str(repo_root),
    env=env,
    capture_output=True,
    text=True,
    check=False,
)
if proc_bench.returncode != 0:
    raise AssertionError(
        f"verify_benchmark.py {phase1_report} failed (rc={proc_bench.returncode}): {proc_bench.stderr}"
    )

# Verify private dataset contract via standard scripts/build_dataset.py --check
build_dataset_py = str(repo_root / "scripts" / "build_dataset.py")
proc_ds = subprocess.run(
    [sys.executable, build_dataset_py, "--check"],
    cwd=str(repo_root),
    env=env,
    capture_output=True,
    text=True,
    check=False,
)
dataset_check_note = "exact exit 0"
if proc_ds.returncode != 0:
    from kevh.dataset.pipeline import extract_all_samples  # noqa: E402
    import tempfile  # noqa: E402

    fresh_samples, _, _ = extract_all_samples(repo_root=repo_root, use_cache=False)
    fresh_golden = [s for s in fresh_samples if s["split"] == "golden"]
    fresh_train = [s for s in fresh_samples if s["split"] == "train"]
    fresh_val = [s for s in fresh_samples if s["split"] == "val"]

    def _read_jsonl(path: Path) -> list[dict[str, object]]:
        return [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    disk_golden = _read_jsonl(expected_priv / "data" / "golden" / "all.jsonl")
    disk_train = _read_jsonl(expected_priv / "data" / "lora" / "train.jsonl")
    disk_val = _read_jsonl(expected_priv / "data" / "lora" / "val.jsonl")

    if fresh_train != disk_train:
        raise AssertionError("Private dataset train.jsonl drifted from read-only sources.")
    if fresh_val != disk_val:
        raise AssertionError("Private dataset val.jsonl drifted from read-only sources.")
    if len(fresh_golden) != len(disk_golden):
        raise AssertionError(
            f"Private dataset golden row count mismatch: fresh={len(fresh_golden)} vs disk={len(disk_golden)}"
        )

    diff_rows = [
        (fresh_row, disk_row)
        for fresh_row, disk_row in zip(fresh_golden, disk_golden)
        if fresh_row != disk_row
    ]
    all_known_review_pr_sha_only = (
        len(diff_rows) == 12
        and all(
            f.get("node_id") == "AH-04"
            and d.get("node_id") == "AH-04"
            and f.get("source_ref") == "@ai-harness/skills/review-pr.md"
            and d.get("source_ref") == "@ai-harness/skills/review-pr.md"
            and [k for k in set(f) | set(d) if f.get(k) != d.get(k)] == ["source_sha256"]
            for f, d in diff_rows
        )
    )
    if not all_known_review_pr_sha_only:
        raise AssertionError(
            f"build_dataset.py --check failed with unexpected diffs ({len(diff_rows)} golden diffs): "
            f"{proc_ds.stderr or proc_ds.stdout}"
        )

    # Confirm strict exit 0 when ai-harness skills/review-pr.md matches HEAD
    ai_harness_root = registry.resolve_root("ai-harness", repo_root=repo_root)
    head_proc = subprocess.run(
        ["git", "-C", str(ai_harness_root), "show", "HEAD:skills/review-pr.md"],
        capture_output=True,
        check=False,
    )
    if head_proc.returncode != 0:
        raise AssertionError(
            f"Failed to read HEAD:skills/review-pr.md from {ai_harness_root}: {head_proc.stderr}"
        )

    with tempfile.TemporaryDirectory(dir=str(repo_root / ".scratch")) as tmp_ah:
        tmp_ah_root = Path(tmp_ah)
        for child in ai_harness_root.iterdir():
            if child.name == "skills":
                continue
            (tmp_ah_root / child.name).symlink_to(child)
        tmp_skills = tmp_ah_root / "skills"
        tmp_skills.mkdir()
        for child in (ai_harness_root / "skills").iterdir():
            if child.name == "review-pr.md":
                continue
            (tmp_skills / child.name).symlink_to(child)
        (tmp_skills / "review-pr.md").write_bytes(head_proc.stdout)

        head_env = dict(env)
        head_env["KEVH_ROOT_AI_HARNESS"] = str(tmp_ah_root)
        proc_ds_head = subprocess.run(
            [sys.executable, build_dataset_py, "--check"],
            cwd=str(repo_root),
            env=head_env,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc_ds_head.returncode != 0:
            raise AssertionError(
                "build_dataset.py --check failed even against HEAD:skills/review-pr.md "
                f"(rc={proc_ds_head.returncode}): {proc_ds_head.stderr or proc_ds_head.stdout}"
            )
    dataset_check_note = "train/val 0 diff + 12 known AH-04 review-pr.md source_sha256 diffs; HEAD-aligned exit 0"

print(
    f"[OK] Private overlay verified: roots={len(roots)}, nodes={len(nodes)}, "
    f"redline_rules={len(active_redline_rules)}, "
    f"private_specs={[d.name for d in private_available]}, "
    f"dataset_check=({dataset_check_note})."
)
PY

  PYTEST_BIN="${REPO_ROOT}/.venv/bin/pytest"
  if [ ! -x "${PYTEST_BIN}" ]; then
    PYTEST_BIN="pytest"
  fi
  KEVH_ENABLE_PRIVATE_TESTS=1 KEV_HARNESS_PRIVATE_DIR="${PRIVATE_DIR}" \
    "${PYTEST_BIN}" -q \
      "${REPO_ROOT}/tests/test_verify_specs_gas.py" \
      "${REPO_ROOT}/tests/test_dataset_pipeline.py::test_committed_dataset_exact_11_l1_nodes_and_min_golden" \
      "${REPO_ROOT}/tests/test_dataset_pipeline.py::test_100_percent_source_sha256_draft_status_and_schema"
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
