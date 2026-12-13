"""Tests for scripts/verify_specs.py and scripts/spec_checks/workflow_rag.py."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
import uuid

import pytest

_SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from spec_checks import _common, workflow_rag  # noqa: E402


@pytest.fixture()
def scratch_dir(repo_root: Path) -> Path:
    base = repo_root / ".scratch" / f"test-verify-specs-{uuid.uuid4().hex[:8]}"
    base.mkdir(parents=True, exist_ok=True)
    try:
        yield base
    finally:
        shutil.rmtree(base, ignore_errors=True)


def _run_verify_specs(
    repo_root: Path,
    *args: str,
    python_exe: str | None = None,
) -> subprocess.CompletedProcess[str]:
    script = repo_root / "scripts" / "verify_specs.py"
    exe = python_exe or sys.executable
    return subprocess.run(
        [exe, str(script), *args],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
    )


def test_real_workflow_rag_spec_passes_both_pythons(repo_root: Path) -> None:
    proc_venv = _run_verify_specs(repo_root, "--spec", "workflow-rag", "--json")
    assert proc_venv.returncode == 0, proc_venv.stderr
    payload = json.loads(proc_venv.stdout)
    assert payload["ok"] is True
    assert payload["refs_checked"] > 0
    assert payload["nodes_checked"] >= 18

    py3 = shutil.which("python3")
    if py3:
        proc_sys = _run_verify_specs(
            repo_root, "--spec", "workflow-rag", python_exe=py3
        )
        assert proc_sys.returncode == 0, proc_sys.stderr


def test_valid_fixture_passes(repo_root: Path) -> None:
    fixture = (
        repo_root / "tests" / "fixtures" / "specs" / "workflow_rag" / "valid_spec.md"
    )
    proc = _run_verify_specs(repo_root, "--spec", "workflow-rag", "--doc", str(fixture))
    assert proc.returncode == 0, proc.stderr
    assert "[OK]" in proc.stdout


@pytest.mark.parametrize(
    ("fixture_name", "expected_fragment"),
    [
        ("bad_missing_path.md", "does not exist"),
        ("bad_unknown_node.md", "WF-99"),
        ("bad_missing_rollback.md", "Shadow Mode"),
        ("bad_out_of_bounds_line.md", "out of bounds"),
    ],
)
def test_bad_fixtures_fail_with_exit_1(
    repo_root: Path,
    fixture_name: str,
    expected_fragment: str,
) -> None:
    fixture = (
        repo_root / "tests" / "fixtures" / "specs" / "workflow_rag" / fixture_name
    )
    proc = _run_verify_specs(repo_root, "--spec", "workflow-rag", "--doc", str(fixture))
    assert proc.returncode == 1
    assert expected_fragment in proc.stderr


def test_abs_user_path_in_spec_fails_with_exit_1(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    valid_text = (
        repo_root / "tests" / "fixtures" / "specs" / "workflow_rag" / "valid_spec.md"
    ).read_text(encoding="utf-8")
    synthetic_abs_path = "/" + "Users/alice/playground/workflow"
    bad_doc = scratch_dir / "bad_abs_path.md"
    bad_doc.write_text(
        valid_text + f"\n- 違規本機路徑：`{synthetic_abs_path}`\n",
        encoding="utf-8",
    )

    proc = _run_verify_specs(repo_root, "--spec", "workflow-rag", "--doc", str(bad_doc))
    assert proc.returncode == 1
    assert "SEC004" in proc.stderr or "absolute" in proc.stderr.lower()


def test_missing_required_heading_fails_with_exit_1(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    valid_text = (
        repo_root / "tests" / "fixtures" / "specs" / "workflow_rag" / "valid_spec.md"
    ).read_text(encoding="utf-8")
    stripped_text = valid_text.replace("## 待驗證假設", "待驗證項目")
    bad_doc = scratch_dir / "bad_missing_heading.md"
    bad_doc.write_text(stripped_text, encoding="utf-8")

    proc = _run_verify_specs(repo_root, "--spec", "workflow-rag", "--doc", str(bad_doc))
    assert proc.returncode == 1
    assert "待驗證假設" in proc.stderr


@pytest.mark.parametrize("bad_spec", ["nope", "../escape", "_common"])
def test_unknown_or_invalid_spec_returns_exit_2(
    repo_root: Path,
    bad_spec: str,
) -> None:
    proc = _run_verify_specs(repo_root, "--spec", bad_spec)
    assert proc.returncode == 2


def test_missing_doc_override_returns_exit_2(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    missing_doc = scratch_dir / "missing.md"
    proc = _run_verify_specs(
        repo_root, "--spec", "workflow-rag", "--doc", str(missing_doc)
    )
    assert proc.returncode == 2


def test_common_extract_and_validate_helpers(repo_root: Path) -> None:
    sample = (
        "引用 `@workflow/lib/wf-dispatch.sh:108-229` 與 "
        "`@spike06/docs/05-routing.md:62` 及節點 WF-01、AH-05、GAS-09。\n"
    )
    refs = _common.extract_alias_refs(sample)
    assert len(refs) == 2
    assert refs[0].alias == "workflow"
    assert refs[0].rel_path == "lib/wf-dispatch.sh"
    assert refs[0].start_line == 108
    assert refs[0].end_line == 229
    assert _common.validate_alias_refs(refs, repo_root=repo_root) == []

    nodes = _common.extract_node_ids(sample)
    assert nodes == ["AH-05", "GAS-09", "WF-01"]
    assert _common.validate_node_ids(nodes, nodes_path=repo_root / "config" / "nodes.json") == []


def test_workflow_rag_direct_check_reports_stats(repo_root: Path) -> None:
    result = workflow_rag.check(repo_root=repo_root)
    assert result["ok"] is True
    assert result["errors"] == []
    assert result["refs_checked"] > 10
