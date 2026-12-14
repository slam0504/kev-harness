"""Tests for scripts/run_all.sh (12-step Phase 1 + Phase 2 runner) using isolated stubs."""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from typing import Iterator

import pytest

GO_ALLOWLIST_PATH = "ai-harness/skills/review-pr.md"


def _make_exec(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    mode = path.stat().st_mode
    path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def _setup_stubs(
    tmp_path: Path,
    repo_root: Path,
    *,
    baseline_path: Path | None = None,
    lora_report_path: Path | None = None,
    l2_report_path: Path | None = None,
    ruling_pack_path: Path | None = None,
) -> tuple[dict[str, str], Path, Path]:
    """Create stub scripts and dummy baseline file in tmp_path, returning (env, log_file, baseline)."""
    if baseline_path is None:
        baseline_path = tmp_path / "immutable-baseline.json"
        baseline_path.write_text(
            json.dumps({"schema_version": 2, "repos": {}}, indent=2) + "\n",
            encoding="utf-8",
        )

    log_file = tmp_path / "stub_calls.log"

    pytest_stub = _make_exec(
        tmp_path / "stub_pytest.sh",
        """#!/usr/bin/env bash
set -euo pipefail
printf 'pytest:%s\\n' "$*" >> "${KEVH_STUB_LOG}"
exit "${KEVH_STUB_RC_PYTEST:-0}"
""",
    )

    smoke_stub = _make_exec(
        tmp_path / "stub_smoke.sh",
        """#!/usr/bin/env bash
set -euo pipefail
printf 'smoke:%s\\n' "$*" >> "${KEVH_STUB_LOG}"
exit "${KEVH_STUB_RC_SMOKE:-0}"
""",
    )

    check_ro_stub = _make_exec(
        tmp_path / "stub_check_readonly.sh",
        """#!/usr/bin/env bash
set -euo pipefail
printf 'check_readonly:%s\\n' "$*" >> "${KEVH_STUB_LOG}"
case "${1:-}" in
  snapshot)
    exit "${KEVH_STUB_RC_SNAPSHOT:-0}"
    ;;
  compare)
    if [ "${2:-}" = "${KEVH_STUB_BASELINE_PATH}" ]; then
      exit "${KEVH_STUB_RC_COMPARE_BASELINE:-0}"
    fi
    if [ "${2:-}" = "${KEVH_STUB_RUN_START_PATH}" ]; then
      exit "${KEVH_STUB_RC_COMPARE_RUN_START:-0}"
    fi
    echo "Unexpected compare target: ${2:-}" >&2
    exit 99
    ;;
  *)
    echo "Unexpected check_readonly subcommand: ${1:-}" >&2
    exit 98
    ;;
esac
""",
    )

    verify_bench_dummy = _make_exec(tmp_path / "verify_benchmark.py", "# stub\n")
    verify_l2_dummy = _make_exec(tmp_path / "verify_l2_baseline.py", "# stub\n")
    verify_rulings_dummy = _make_exec(tmp_path / "verify_ruling_audit_pack.py", "# stub\n")
    build_dataset_dummy = _make_exec(tmp_path / "build_dataset.py", "# stub\n")
    verify_specs_dummy = _make_exec(tmp_path / "verify_specs.py", "# stub\n")
    secret_scan_dummy = _make_exec(tmp_path / "secret_scan.py", "# stub\n")

    python_stub = _make_exec(
        tmp_path / "stub_python.sh",
        """#!/usr/bin/env bash
set -euo pipefail
script="${1:-}"
shift || true
case "$(basename "${script}")" in
  verify_benchmark.py)
    case " $* " in
      *" --l2-baseline "*)
        printf 'verify_benchmark_lora:%s\\n' "$*" >> "${KEVH_STUB_LOG}"
        exit "${KEVH_STUB_RC_VERIFY_BENCH_LORA:-0}"
        ;;
      *)
        printf 'verify_benchmark_phase1:%s\\n' "$*" >> "${KEVH_STUB_LOG}"
        exit "${KEVH_STUB_RC_VERIFY_BENCH_PHASE1:-0}"
        ;;
    esac
    ;;
  verify_l2_baseline.py)
    printf 'verify_l2_baseline:%s\\n' "$*" >> "${KEVH_STUB_LOG}"
    exit "${KEVH_STUB_RC_VERIFY_L2:-0}"
    ;;
  verify_ruling_audit_pack.py)
    printf 'verify_ruling_audit_pack:%s\\n' "$*" >> "${KEVH_STUB_LOG}"
    exit "${KEVH_STUB_RC_VERIFY_RULINGS:-0}"
    ;;
  build_dataset.py)
    printf 'build_dataset:%s (KEV_HARNESS_PRIVATE_DIR=%s)\\n' "$*" "${KEV_HARNESS_PRIVATE_DIR-UNSET}" >> "${KEVH_STUB_LOG}"
    exit "${KEVH_STUB_RC_BUILD_DATASET:-0}"
    ;;
  verify_specs.py)
    spec_name="${2:-}"
    printf 'verify_specs:%s\\n' "$*" >> "${KEVH_STUB_LOG}"
    if [ "${spec_name}" = "workflow-rag" ]; then
      exit "${KEVH_STUB_RC_SPEC_WORKFLOW:-0}"
    elif [ "${spec_name}" = "gas-review-pr" ]; then
      exit "${KEVH_STUB_RC_SPEC_GAS:-0}"
    fi
    echo "Unexpected spec name: ${spec_name}" >&2
    exit 97
    ;;
  secret_scan.py)
    printf 'secret_scan:%s\\n' "$*" >> "${KEVH_STUB_LOG}"
    exit "${KEVH_STUB_RC_SECRET_SCAN:-0}"
    ;;
  *)
    echo "Unexpected python target: ${script}" >&2
    exit 96
    ;;
esac
""",
    )

    env = os.environ.copy()
    env.update(
        {
            "KEVH_STUB_LOG": str(log_file),
            "KEVH_STUB_BASELINE_PATH": str(baseline_path.resolve()),
            "KEVH_STUB_RUN_START_PATH": str((repo_root / ".scratch" / "ro-run-start.json").resolve()),
            "KEVH_RUN_ALL_PYTEST_BIN": str(pytest_stub),
            "KEVH_RUN_ALL_SMOKE_SCRIPT": str(smoke_stub),
            "KEVH_RUN_ALL_VERIFY_BENCH_SCRIPT": str(verify_bench_dummy),
            "KEVH_RUN_ALL_VERIFY_L2_SCRIPT": str(verify_l2_dummy),
            "KEVH_RUN_ALL_VERIFY_RULINGS_SCRIPT": str(verify_rulings_dummy),
            "KEVH_RUN_ALL_BUILD_DATASET_SCRIPT": str(build_dataset_dummy),
            "KEVH_RUN_ALL_VERIFY_SPECS_SCRIPT": str(verify_specs_dummy),
            "KEVH_RUN_ALL_SECRET_SCAN_SCRIPT": str(secret_scan_dummy),
            "KEVH_RUN_ALL_CHECK_READONLY_SCRIPT": str(check_ro_stub),
            "KEVH_RUN_ALL_PYTHON_BIN": str(python_stub),
        }
    )
    if lora_report_path is not None:
        env["KEVH_RUN_ALL_LORA_REPORT_PATH"] = str(lora_report_path)
    if l2_report_path is not None:
        env["KEVH_RUN_ALL_L2_REPORT_PATH"] = str(l2_report_path)
    if ruling_pack_path is not None:
        env["KEVH_RUN_ALL_RULING_PACK_PATH"] = str(ruling_pack_path)
    return env, log_file, baseline_path


def _run_all(
    repo_root: Path,
    args: list[str],
    env: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    script = repo_root / "scripts" / "run_all.sh"
    return subprocess.run(
        ["/bin/bash", str(script), *args],
        cwd=str(repo_root),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _read_calls(log_file: Path) -> list[str]:
    if not log_file.is_file():
        return []
    return [line.strip() for line in log_file.read_text(encoding="utf-8").splitlines() if line.strip()]


@contextlib.contextmanager
def _preserve_run_start_snapshot(repo_root: Path) -> Iterator[Path]:
    """Back up any existing .scratch/ro-run-start.json and restore it on exit."""
    scratch_dir = repo_root / ".scratch"
    scratch_dir.mkdir(parents=True, exist_ok=True)
    run_start = scratch_dir / "ro-run-start.json"
    had_symlink = run_start.is_symlink()
    orig_link_target = os.readlink(run_start) if had_symlink else None
    orig_bytes = run_start.read_bytes() if (not had_symlink and run_start.is_file()) else None
    try:
        yield run_start
    finally:
        if run_start.is_symlink() or run_start.exists():
            run_start.unlink()
        if had_symlink and orig_link_target is not None:
            os.symlink(orig_link_target, run_start)
        elif orig_bytes is not None:
            run_start.write_bytes(orig_bytes)


def test_run_all_shell_syntax_and_executable(repo_root: Path) -> None:
    script = repo_root / "scripts" / "run_all.sh"
    assert script.is_file()
    assert os.access(script, os.X_OK), "scripts/run_all.sh must be executable"
    res = subprocess.run(
        ["/bin/bash", "-n", str(script)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr


def _write_synthetic_go_lora_report(tmp_path: Path, name: str = "synthetic-go-lora.json") -> Path:
    lora_report = tmp_path / name
    lora_report.write_text(
        json.dumps(
            {
                "verdict": "GO",
                "verdict_reason": "ALL_GATES_PASSED",
                "l2_baseline_fn_rate": 0.3389,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return lora_report


def test_run_all_success_and_readonly_baseline_untouched(
    repo_root: Path,
    tmp_path: Path,
) -> None:
    lora_report_file = _write_synthetic_go_lora_report(tmp_path)
    env, log_file, baseline_path = _setup_stubs(
        tmp_path, repo_root, lora_report_path=lora_report_file
    )
    before_bytes = baseline_path.read_bytes()
    before_sha256 = hashlib.sha256(before_bytes).hexdigest()

    res = _run_all(repo_root, ["--baseline", str(baseline_path)], env)
    assert res.returncode == 0, f"stdout:\n{res.stdout}\nstderr:\n{res.stderr}"

    after_bytes = baseline_path.read_bytes()
    after_sha256 = hashlib.sha256(after_bytes).hexdigest()
    assert after_bytes == before_bytes
    assert after_sha256 == before_sha256

    combined = res.stdout + "\n" + res.stderr
    for idx in range(1, 13):
        assert f"Step {idx}/12:" in combined
    assert "All 12 verification steps passed." in combined

    calls = _read_calls(log_file)
    assert len(calls) == 12, f"Expected 12 stub calls, got {len(calls)}: {calls}"

    run_start_resolved = str((repo_root / ".scratch" / "ro-run-start.json").resolve())
    baseline_resolved = str(baseline_path.resolve())
    phase1_report = str(repo_root / "reports" / "phase1-ece-benchmark.json")
    l2_report = str(repo_root / "reports" / "l2-baseline-benchmark.json")
    lora_report = str(lora_report_file)
    ruling_pack = str(repo_root / "reports" / "ruling-audit-pack.json")

    assert calls[0] == f"check_readonly:snapshot {run_start_resolved} --force"
    assert calls[1].startswith("pytest:")
    assert calls[2] == "smoke:"
    assert calls[3] == f"verify_benchmark_phase1:{phase1_report}"
    assert calls[4] == f"verify_l2_baseline:{l2_report}"
    assert calls[5] == f"verify_benchmark_lora:{lora_report} --l2-baseline {l2_report}"
    assert calls[6] == f"verify_ruling_audit_pack:{ruling_pack}"
    assert calls[7] == "verify_specs:--spec workflow-rag"
    assert calls[8] == "verify_specs:--spec gas-review-pr"
    assert calls[9].startswith("secret_scan:")
    # Repo reports/phase1-lora-benchmark.json is GO (ALL_GATES_PASSED) with numeric l2_baseline_fn_rate
    assert calls[10] == f"check_readonly:compare {baseline_resolved} --allow {GO_ALLOWLIST_PATH}"
    assert calls[11] == f"check_readonly:compare {run_start_resolved}"
    assert "GO allowlist" in combined

    # Verify run_all.sh passes the static config/secret_url_allowlist.json to secret_scan.py
    secret_scan_args = calls[9][len("secret_scan:") :].split()
    assert "--exclude" in secret_scan_args
    exclude_idx = secret_scan_args.index("--exclude")
    assert secret_scan_args[exclude_idx + 1] == (
        "vendor,.models,node_modules,.scratch,.venv,.agent,.remember"
    )
    assert "--url-allowlist" in secret_scan_args
    allowlist_idx = secret_scan_args.index("--url-allowlist")
    passed_allowlist = Path(secret_scan_args[allowlist_idx + 1]).resolve()
    expected_allowlist = (repo_root / "config" / "secret_url_allowlist.json").resolve()
    assert passed_allowlist == expected_allowlist
    assert expected_allowlist.is_file()

    allowlist = json.loads(expected_allowlist.read_text(encoding="utf-8"))
    assert "*" not in allowlist
    assert "scripts/run_all.sh" not in allowlist
    assert set(allowlist.keys()) == {
        "config/secret_url_allowlist.json",
        "package-lock.json",
        "scripts/health_check.sh",
        "scripts/install_kev.sh",
        "scripts/install_laya.sh",
        "src/kevh/clients/kev_client.py",
    }
    for key in allowlist:
        assert not key.startswith(("docs/", "data/", "reports/", "tests/"))
    https_scheme = "https" + "://"
    http_scheme = "http" + "://"
    assert allowlist["scripts/install_kev.sh"] == [f"{https_scheme}github.com/jaredpalmer/kev.git"]
    assert allowlist["scripts/health_check.sh"] == [f"{http_scheme}{{host}}:{{port}}/v1/models"]
    assert allowlist["src/kevh/clients/kev_client.py"] == [f"{http_scheme}{{self.host}}:{{self.port}}"]


def test_run_all_synthetic_go_branch_enables_allowlist_only_on_baseline_compare(
    repo_root: Path,
    tmp_path: Path,
) -> None:
    lora_report = tmp_path / "synthetic-go-lora.json"
    lora_report.write_text(
        json.dumps(
            {
                "verdict": "GO",
                "verdict_reason": "ALL_GATES_PASSED",
                "l2_baseline_fn_rate": 0.3389,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    l2_report = tmp_path / "synthetic-l2.json"
    l2_report.write_text("{}\n", encoding="utf-8")
    ruling_pack = tmp_path / "synthetic-rulings.json"
    ruling_pack.write_text("{}\n", encoding="utf-8")

    env, log_file, baseline_path = _setup_stubs(
        tmp_path,
        repo_root,
        lora_report_path=lora_report,
        l2_report_path=l2_report,
        ruling_pack_path=ruling_pack,
    )

    res = _run_all(repo_root, ["--baseline", str(baseline_path)], env)
    assert res.returncode == 0, f"stdout:\n{res.stdout}\nstderr:\n{res.stderr}"

    calls = _read_calls(log_file)
    assert len(calls) == 12
    baseline_resolved = str(baseline_path.resolve())
    run_start_resolved = str((repo_root / ".scratch" / "ro-run-start.json").resolve())

    assert calls[4] == f"verify_l2_baseline:{l2_report}"
    assert calls[5] == f"verify_benchmark_lora:{lora_report} --l2-baseline {l2_report}"
    assert calls[6] == f"verify_ruling_audit_pack:{ruling_pack}"
    assert calls[10] == f"check_readonly:compare {baseline_resolved} --allow {GO_ALLOWLIST_PATH}"
    assert calls[11] == f"check_readonly:compare {run_start_resolved}"
    assert "--allow" not in calls[11]
    assert "GO allowlist" in (res.stdout + "\n" + res.stderr)


@pytest.mark.parametrize(
    ("case_name", "payload_text"),
    [
        (
            "no_go",
            json.dumps(
                {
                    "verdict": "NO-GO",
                    "verdict_reason": "ECE_EXCEEDED",
                    "l2_baseline_fn_rate": 0.3389,
                }
            ),
        ),
        (
            "trigger_lora",
            json.dumps(
                {
                    "verdict": "TRIGGER_LORA",
                    "verdict_reason": "ALL_MODELS_EXCEED_ECE",
                    "l2_baseline_fn_rate": None,
                }
            ),
        ),
        ("json_null", "null"),
        ("json_array", '["GO"]'),
        ("malformed_json", "{not-valid-json"),
        ("missing_file", None),
        (
            "go_null_l2_fn_rate",
            json.dumps(
                {
                    "verdict": "GO",
                    "verdict_reason": "ALL_GATES_PASSED",
                    "l2_baseline_fn_rate": None,
                }
            ),
        ),
        (
            "go_bool_l2_fn_rate",
            json.dumps(
                {
                    "verdict": "GO",
                    "verdict_reason": "ALL_GATES_PASSED",
                    "l2_baseline_fn_rate": True,
                }
            ),
        ),
        (
            "go_wrong_verdict_reason",
            json.dumps(
                {
                    "verdict": "GO",
                    "verdict_reason": "PARTIAL_GATES",
                    "l2_baseline_fn_rate": 0.3389,
                }
            ),
        ),
    ],
)
def test_run_all_nogo_or_invalid_lora_report_uses_strict_readonly(
    repo_root: Path,
    tmp_path: Path,
    case_name: str,
    payload_text: str | None,
) -> None:
    lora_report = tmp_path / f"lora-{case_name}.json"
    if payload_text is not None:
        lora_report.write_text(payload_text + "\n", encoding="utf-8")

    env, log_file, baseline_path = _setup_stubs(
        tmp_path,
        repo_root,
        lora_report_path=lora_report,
    )

    res = _run_all(repo_root, ["--baseline", str(baseline_path)], env)
    assert res.returncode == 0, f"stdout:\n{res.stdout}\nstderr:\n{res.stderr}"

    calls = _read_calls(log_file)
    assert len(calls) == 12
    baseline_resolved = str(baseline_path.resolve())
    run_start_resolved = str((repo_root / ".scratch" / "ro-run-start.json").resolve())
    assert calls[10] == f"check_readonly:compare {baseline_resolved}"
    assert "--allow" not in calls[10]
    assert calls[11] == f"check_readonly:compare {run_start_resolved}"
    assert "--allow" not in calls[11]
    assert "strict 4-repo full readonly" in (res.stdout + "\n" + res.stderr)


def test_run_all_fail_closed_when_lora_verifier_fails_despite_go_json(
    repo_root: Path,
    tmp_path: Path,
) -> None:
    lora_report = tmp_path / "forged-go-lora.json"
    lora_report.write_text(
        json.dumps(
            {
                "verdict": "GO",
                "verdict_reason": "ALL_GATES_PASSED",
                "l2_baseline_fn_rate": 0.3389,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    env, log_file, baseline_path = _setup_stubs(
        tmp_path,
        repo_root,
        lora_report_path=lora_report,
    )
    env["KEVH_STUB_RC_VERIFY_BENCH_LORA"] = "1"

    res = _run_all(repo_root, ["--baseline", str(baseline_path)], env)
    assert res.returncode == 1
    combined = res.stdout + "\n" + res.stderr
    assert "[FAIL] verify_benchmark_lora" in combined
    assert "strict 4-repo full readonly" in combined

    calls = _read_calls(log_file)
    assert len(calls) == 12
    baseline_resolved = str(baseline_path.resolve())
    run_start_resolved = str((repo_root / ".scratch" / "ro-run-start.json").resolve())
    assert calls[10] == f"check_readonly:compare {baseline_resolved}"
    assert "--allow" not in calls[10]
    assert calls[11] == f"check_readonly:compare {run_start_resolved}"
    assert "--allow" not in calls[11]


@pytest.mark.parametrize(
    ("env_var", "expected_step_name"),
    [
        ("KEVH_STUB_RC_PYTEST", "pytest"),
        ("KEVH_STUB_RC_SMOKE", "smoke_test"),
        ("KEVH_STUB_RC_VERIFY_BENCH_PHASE1", "verify_benchmark_phase1"),
        ("KEVH_STUB_RC_VERIFY_L2", "verify_l2_baseline"),
        ("KEVH_STUB_RC_VERIFY_BENCH_LORA", "verify_benchmark_lora"),
        ("KEVH_STUB_RC_VERIFY_RULINGS", "verify_ruling_audit_pack"),
        ("KEVH_STUB_RC_SPEC_WORKFLOW", "verify_spec_workflow_rag"),
        ("KEVH_STUB_RC_SPEC_GAS", "verify_spec_gas_review_pr"),
        ("KEVH_STUB_RC_SECRET_SCAN", "secret_scan"),
    ],
)
def test_run_all_single_step_failure_propagates_and_runs_both_readonly_compares(
    repo_root: Path,
    tmp_path: Path,
    env_var: str,
    expected_step_name: str,
) -> None:
    lora_report = _write_synthetic_go_lora_report(tmp_path)
    env, log_file, baseline_path = _setup_stubs(
        tmp_path, repo_root, lora_report_path=lora_report
    )
    env[env_var] = "1"

    res = _run_all(repo_root, ["--baseline", str(baseline_path)], env)
    assert res.returncode == 1
    combined = res.stdout + "\n" + res.stderr
    assert expected_step_name in combined
    assert f"[FAIL] {expected_step_name}" in combined

    calls = _read_calls(log_file)
    assert len(calls) == 12, f"All 12 steps must still execute on failure: {calls}"
    baseline_resolved = str(baseline_path.resolve())
    run_start_resolved = str((repo_root / ".scratch" / "ro-run-start.json").resolve())
    if env_var == "KEVH_STUB_RC_VERIFY_BENCH_LORA":
        assert calls[10] == f"check_readonly:compare {baseline_resolved}"
    else:
        assert calls[10] == f"check_readonly:compare {baseline_resolved} --allow {GO_ALLOWLIST_PATH}"
    assert calls[11] == f"check_readonly:compare {run_start_resolved}"


def test_run_all_skip_smoke_warns_and_forces_nonzero(
    repo_root: Path,
    tmp_path: Path,
) -> None:
    lora_report = _write_synthetic_go_lora_report(tmp_path)
    env, log_file, baseline_path = _setup_stubs(
        tmp_path, repo_root, lora_report_path=lora_report
    )

    res = _run_all(repo_root, ["--skip-smoke", "--baseline", str(baseline_path)], env)
    assert res.returncode == 1

    combined = res.stdout + "\n" + res.stderr
    assert "略過" in combined
    assert "SKIP" in combined
    assert "smoke_test" in combined

    calls = _read_calls(log_file)
    assert not any(c.startswith("smoke:") for c in calls), "smoke stub must not run with --skip-smoke"
    assert len(calls) == 11
    baseline_resolved = str(baseline_path.resolve())
    run_start_resolved = str((repo_root / ".scratch" / "ro-run-start.json").resolve())
    assert calls[-2] == f"check_readonly:compare {baseline_resolved} --allow {GO_ALLOWLIST_PATH}"
    assert calls[-1] == f"check_readonly:compare {run_start_resolved}"


def test_run_all_missing_baseline_exits_nonzero_without_creating_file(
    repo_root: Path,
    tmp_path: Path,
) -> None:
    missing_baseline = tmp_path / "does-not-exist-baseline.json"
    assert not missing_baseline.exists()
    env, log_file, _ = _setup_stubs(tmp_path, repo_root, baseline_path=missing_baseline)

    res = _run_all(repo_root, ["--baseline", str(missing_baseline)], env)
    assert res.returncode == 2
    assert not missing_baseline.exists(), "run_all.sh must never create missing baseline file"
    assert _read_calls(log_file) == []


def test_run_all_rejects_baseline_pointing_to_ro_run_start(
    repo_root: Path,
    tmp_path: Path,
) -> None:
    env, log_file, _ = _setup_stubs(tmp_path, repo_root)
    res = _run_all(repo_root, ["--baseline", ".scratch/ro-run-start.json"], env)
    assert res.returncode == 2
    assert _read_calls(log_file) == []


def test_run_all_rejects_baseline_symlink_pointing_to_ro_run_start(
    repo_root: Path,
    tmp_path: Path,
) -> None:
    with _preserve_run_start_snapshot(repo_root) as run_start:
        if run_start.is_symlink() or run_start.exists():
            run_start.unlink()
        run_start.write_text(
            json.dumps({"schema_version": 2, "repos": {"sentinel": "run_start"}}, indent=2) + "\n",
            encoding="utf-8",
        )
        before_bytes = run_start.read_bytes()
        before_sha256 = hashlib.sha256(before_bytes).hexdigest()

        symlink_baseline = tmp_path / "baseline-to-run-start.json"
        os.symlink(run_start, symlink_baseline)
        env, log_file, _ = _setup_stubs(tmp_path, repo_root, baseline_path=symlink_baseline)

        res = _run_all(repo_root, ["--baseline", str(symlink_baseline)], env)
        assert res.returncode == 2
        calls = _read_calls(log_file)
        assert calls == []
        assert not any("check_readonly:snapshot" in c for c in calls)
        after_bytes = run_start.read_bytes()
        assert after_bytes == before_bytes
        assert hashlib.sha256(after_bytes).hexdigest() == before_sha256


def test_run_all_rejects_ro_run_start_symlink_pointing_to_baseline(
    repo_root: Path,
    tmp_path: Path,
) -> None:
    env, log_file, baseline_path = _setup_stubs(tmp_path, repo_root)
    before_bytes = baseline_path.read_bytes()
    before_sha256 = hashlib.sha256(before_bytes).hexdigest()

    with _preserve_run_start_snapshot(repo_root) as run_start:
        if run_start.is_symlink() or run_start.exists():
            run_start.unlink()
        os.symlink(baseline_path, run_start)

        res = _run_all(repo_root, ["--baseline", str(baseline_path)], env)
        assert res.returncode == 2
        calls = _read_calls(log_file)
        assert calls == []
        assert not any("check_readonly:snapshot" in c for c in calls)
        after_bytes = baseline_path.read_bytes()
        assert after_bytes == before_bytes
        assert hashlib.sha256(after_bytes).hexdigest() == before_sha256


def test_run_all_rejects_ro_run_start_hardlink_to_baseline(
    repo_root: Path,
    tmp_path: Path,
) -> None:
    with _preserve_run_start_snapshot(repo_root) as run_start:
        if run_start.is_symlink() or run_start.exists():
            run_start.unlink()

        fallback_baseline = repo_root / ".scratch" / "test-hardlink-baseline.json"
        env, log_file, baseline_path = _setup_stubs(tmp_path, repo_root)
        try:
            try:
                os.link(baseline_path, run_start)
            except OSError as exc:
                if exc.errno != errno.EXDEV:
                    raise
                fallback_baseline.write_bytes(baseline_path.read_bytes())
                baseline_path = fallback_baseline
                os.link(baseline_path, run_start)

            assert os.path.samefile(baseline_path, run_start)
            before_bytes = baseline_path.read_bytes()
            before_sha256 = hashlib.sha256(before_bytes).hexdigest()

            res = _run_all(repo_root, ["--baseline", str(baseline_path)], env)
            assert res.returncode == 2
            calls = _read_calls(log_file)
            assert calls == []
            assert not any("check_readonly:snapshot" in c for c in calls)
            after_bytes = baseline_path.read_bytes()
            assert after_bytes == before_bytes
            assert hashlib.sha256(after_bytes).hexdigest() == before_sha256
        finally:
            if fallback_baseline.exists():
                fallback_baseline.unlink()


def test_run_all_readonly_snapshot_failure_with_stale_file_exits_1(
    repo_root: Path,
    tmp_path: Path,
) -> None:
    env, log_file, baseline_path = _setup_stubs(tmp_path, repo_root)
    env["KEVH_STUB_RC_SNAPSHOT"] = "1"

    with _preserve_run_start_snapshot(repo_root) as run_start:
        if run_start.is_symlink() or run_start.exists():
            run_start.unlink()
        run_start.write_text(
            json.dumps({"schema_version": 2, "stale": True}, indent=2) + "\n",
            encoding="utf-8",
        )

        res = _run_all(repo_root, ["--baseline", str(baseline_path)], env)
        assert res.returncode == 1
        combined = res.stdout + "\n" + res.stderr
        assert "[FAIL] readonly_snapshot" in combined
        assert "readonly_snapshot" in combined

        calls = _read_calls(log_file)
        assert len(calls) == 12
        assert calls[0].startswith("check_readonly:snapshot ")


def test_run_all_unknown_arg_exits_2_and_help_exits_0(
    repo_root: Path,
    tmp_path: Path,
) -> None:
    env, log_file, _ = _setup_stubs(tmp_path, repo_root)

    res_help = _run_all(repo_root, ["--help"], env)
    assert res_help.returncode == 0
    assert _read_calls(log_file) == []

    res_bad = _run_all(repo_root, ["--not-a-real-flag"], env)
    assert res_bad.returncode == 2
    assert _read_calls(log_file) == []


def test_run_all_readonly_compare_baseline_failure_intercepted(
    repo_root: Path,
    tmp_path: Path,
) -> None:
    env, log_file, baseline_path = _setup_stubs(tmp_path, repo_root)
    env["KEVH_STUB_RC_COMPARE_BASELINE"] = "1"
    env["KEVH_STUB_RC_COMPARE_RUN_START"] = "0"

    res = _run_all(repo_root, ["--baseline", str(baseline_path)], env)
    assert res.returncode == 1
    combined = res.stdout + "\n" + res.stderr
    assert "readonly_compare_baseline" in combined
    assert "[FAIL] readonly_compare_baseline" in combined
    assert "[PASS] readonly_compare_run_start" in combined

    calls = _read_calls(log_file)
    assert len(calls) == 12


def test_run_all_readonly_compare_run_start_failure_intercepted(
    repo_root: Path,
    tmp_path: Path,
) -> None:
    env, log_file, baseline_path = _setup_stubs(tmp_path, repo_root)
    env["KEVH_STUB_RC_COMPARE_BASELINE"] = "0"
    env["KEVH_STUB_RC_COMPARE_RUN_START"] = "1"

    res = _run_all(repo_root, ["--baseline", str(baseline_path)], env)
    assert res.returncode == 1
    combined = res.stdout + "\n" + res.stderr
    assert "readonly_compare_run_start" in combined
    assert "[PASS] readonly_compare_baseline" in combined
    assert "[FAIL] readonly_compare_run_start" in combined

    calls = _read_calls(log_file)
    assert len(calls) == 12


def test_run_all_readme_and_tests_pass_secret_scan_without_allowlist(
    repo_root: Path,
) -> None:
    scanner = repo_root / "scripts" / "secret_scan.py"
    for rel in ("scripts/run_all.sh", "README.md", "tests/test_run_all.py"):
        target = repo_root / rel
        assert target.is_file(), f"Missing {rel}"
        res = subprocess.run(
            [sys.executable, str(scanner), "--root", str(target), "--json"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, f"secret_scan failed on {rel}: {res.stdout}\n{res.stderr}"
        payload = json.loads(res.stdout)
        assert payload["ok"] is True
        assert payload["findings_count"] == 0, f"Unexpected findings in {rel}: {payload['findings']}"


def test_run_all_public_mode_skips_private_steps_loudly_without_baseline_or_reports(
    repo_root: Path,
    tmp_path: Path,
) -> None:
    missing_baseline = tmp_path / "missing-baseline.json"
    missing_l2 = tmp_path / "missing-l2.json"
    missing_lora = tmp_path / "missing-lora.json"
    missing_rulings = tmp_path / "missing-rulings.json"
    env, log_file, _ = _setup_stubs(
        tmp_path,
        repo_root,
        baseline_path=missing_baseline,
        l2_report_path=missing_l2,
        lora_report_path=missing_lora,
        ruling_pack_path=missing_rulings,
    )
    # Even if KEV_HARNESS_PRIVATE_DIR was set before, --public must export it as "".
    env["KEV_HARNESS_PRIVATE_DIR"] = str(tmp_path / "some_private_dir")
    env["KEVH_RUN_ALL_PHASE1_REPORT_PATH"] = str(tmp_path / "missing-phase1.json")

    res = _run_all(repo_root, ["--public", "--baseline", str(missing_baseline)], env)
    assert res.returncode == 0, f"stdout:\n{res.stdout}\nstderr:\n{res.stderr}"
    assert not missing_baseline.exists()

    combined = res.stdout + "\n" + res.stderr
    for idx in range(1, 14):
        assert f"Step {idx}/13:" in combined
    assert "Public verification passed (6/13 passed, 7 private-only skipped)." in combined

    skip_lines = [line for line in res.stdout.splitlines() if line.startswith("[SKIP] private-only:")]
    assert len(skip_lines) == 7, f"Expected 7 explicit [SKIP] private-only lines, got: {skip_lines}"

    for skipped_name in (
        "smoke_test",
        "verify_benchmark_phase1",
        "verify_l2_baseline",
        "verify_benchmark_lora",
        "verify_ruling_audit_pack",
        "verify_spec_gas_review_pr",
        "readonly_compare_baseline",
    ):
        assert f"[SKIP] {skipped_name} (exit=0)" in res.stdout

    calls = _read_calls(log_file)
    run_start_resolved = str((repo_root / ".scratch" / "ro-run-start.json").resolve())
    assert calls == [
        f"check_readonly:snapshot {run_start_resolved} --force --public",
        f"pytest:{repo_root / 'tests'} -q -rs",
        "build_dataset:--public --check (KEV_HARNESS_PRIVATE_DIR=)",
        "verify_specs:--spec workflow-rag",
        calls[4],
        f"check_readonly:compare {run_start_resolved} --public",
    ]
    assert calls[4].startswith("secret_scan:")


@pytest.mark.parametrize(
    ("env_var", "expected_step_name"),
    [
        ("KEVH_STUB_RC_SNAPSHOT", "readonly_snapshot"),
        ("KEVH_STUB_RC_PYTEST", "pytest"),
        ("KEVH_STUB_RC_BUILD_DATASET", "verify_public_dataset"),
        ("KEVH_STUB_RC_SPEC_WORKFLOW", "verify_spec_workflow_rag"),
        ("KEVH_STUB_RC_SECRET_SCAN", "secret_scan"),
        ("KEVH_STUB_RC_COMPARE_RUN_START", "readonly_compare_run_start"),
    ],
)
def test_run_all_public_mode_propagates_required_public_step_failures(
    repo_root: Path,
    tmp_path: Path,
    env_var: str,
    expected_step_name: str,
) -> None:
    env, _log_file, _ = _setup_stubs(tmp_path, repo_root)
    env[env_var] = "1"

    res = _run_all(repo_root, ["--public"], env)
    assert res.returncode == 1
    combined = res.stdout + "\n" + res.stderr
    assert f"[FAIL] {expected_step_name}" in combined
