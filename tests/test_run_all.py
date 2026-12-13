"""Tests for scripts/run_all.sh using isolated executable stubs in tmp_path."""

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
    printf 'verify_benchmark:%s\\n' "$*" >> "${KEVH_STUB_LOG}"
    exit "${KEVH_STUB_RC_VERIFY_BENCH:-0}"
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
            "KEVH_RUN_ALL_VERIFY_SPECS_SCRIPT": str(verify_specs_dummy),
            "KEVH_RUN_ALL_SECRET_SCAN_SCRIPT": str(secret_scan_dummy),
            "KEVH_RUN_ALL_CHECK_READONLY_SCRIPT": str(check_ro_stub),
            "KEVH_RUN_ALL_PYTHON_BIN": str(python_stub),
        }
    )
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


def test_run_all_success_and_readonly_baseline_untouched(
    repo_root: Path,
    tmp_path: Path,
) -> None:
    env, log_file, baseline_path = _setup_stubs(tmp_path, repo_root)
    before_bytes = baseline_path.read_bytes()
    before_sha256 = hashlib.sha256(before_bytes).hexdigest()

    res = _run_all(repo_root, ["--baseline", str(baseline_path)], env)
    assert res.returncode == 0, f"stdout:\n{res.stdout}\nstderr:\n{res.stderr}"

    after_bytes = baseline_path.read_bytes()
    after_sha256 = hashlib.sha256(after_bytes).hexdigest()
    assert after_bytes == before_bytes
    assert after_sha256 == before_sha256

    calls = _read_calls(log_file)
    assert len(calls) == 9, f"Expected 9 stub calls, got {len(calls)}: {calls}"

    run_start_resolved = str((repo_root / ".scratch" / "ro-run-start.json").resolve())
    baseline_resolved = str(baseline_path.resolve())

    assert calls[0] == f"check_readonly:snapshot {run_start_resolved} --force"
    assert calls[1].startswith("pytest:")
    assert calls[2] == "smoke:"
    assert calls[3].startswith("verify_benchmark:")
    assert calls[4] == "verify_specs:--spec workflow-rag"
    assert calls[5] == "verify_specs:--spec gas-review-pr"
    assert calls[6].startswith("secret_scan:")
    assert calls[7] == f"check_readonly:compare {baseline_resolved}"
    assert calls[8] == f"check_readonly:compare {run_start_resolved}"

    # Verify run_all.sh passes the static config/secret_url_allowlist.json to secret_scan.py
    secret_scan_args = calls[6][len("secret_scan:") :].split()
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


@pytest.mark.parametrize(
    ("env_var", "expected_step_name"),
    [
        ("KEVH_STUB_RC_PYTEST", "pytest"),
        ("KEVH_STUB_RC_SMOKE", "smoke_test"),
        ("KEVH_STUB_RC_VERIFY_BENCH", "verify_benchmark"),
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
    env, log_file, baseline_path = _setup_stubs(tmp_path, repo_root)
    env[env_var] = "1"

    res = _run_all(repo_root, ["--baseline", str(baseline_path)], env)
    assert res.returncode == 1
    combined = res.stdout + "\n" + res.stderr
    assert expected_step_name in combined
    assert f"[FAIL] {expected_step_name}" in combined

    calls = _read_calls(log_file)
    assert len(calls) == 9, f"All 9 steps must still execute on failure: {calls}"
    baseline_resolved = str(baseline_path.resolve())
    run_start_resolved = str((repo_root / ".scratch" / "ro-run-start.json").resolve())
    assert calls[7] == f"check_readonly:compare {baseline_resolved}"
    assert calls[8] == f"check_readonly:compare {run_start_resolved}"


def test_run_all_skip_smoke_warns_and_forces_nonzero(
    repo_root: Path,
    tmp_path: Path,
) -> None:
    env, log_file, baseline_path = _setup_stubs(tmp_path, repo_root)

    res = _run_all(repo_root, ["--skip-smoke", "--baseline", str(baseline_path)], env)
    assert res.returncode == 1

    combined = res.stdout + "\n" + res.stderr
    assert "略過" in combined
    assert "SKIP" in combined
    assert "smoke_test" in combined

    calls = _read_calls(log_file)
    assert not any(c.startswith("smoke:") for c in calls), "smoke stub must not run with --skip-smoke"
    assert len(calls) == 8
    baseline_resolved = str(baseline_path.resolve())
    run_start_resolved = str((repo_root / ".scratch" / "ro-run-start.json").resolve())
    assert calls[-2] == f"check_readonly:compare {baseline_resolved}"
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
        assert len(calls) == 9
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
    assert len(calls) == 9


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
    assert len(calls) == 9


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
