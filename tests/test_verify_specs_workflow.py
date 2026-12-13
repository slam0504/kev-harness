"""Tests for scripts/verify_specs.py and scripts/spec_checks/workflow_rag.py."""

from __future__ import annotations

import json
import os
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
    assert payload["raw_rag_json_evidence"] == "UNAVAILABLE_DISCLOSED"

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

    proc_json = _run_verify_specs(
        repo_root, "--spec", "workflow-rag", "--doc", str(fixture), "--json"
    )
    assert proc_json.returncode == 0, proc_json.stderr
    payload = json.loads(proc_json.stdout)
    assert payload["raw_rag_json_evidence"] == "UNAVAILABLE_DISCLOSED"


@pytest.mark.parametrize(
    ("fixture_name", "expected_fragment"),
    [
        ("bad_missing_path.md", "does not exist"),
        ("bad_missing_chinese_path.md", "不存在.sh"),
        ("bad_unknown_node.md", "WF-99"),
        ("bad_missing_rollback.md", "Shadow Mode"),
        ("bad_out_of_bounds_line.md", "out of bounds"),
        ("bad_out_of_bounds_chinese_line.md", "out of bounds"),
        ("bad_missing_raw_evidence_disclosure.md", "RAW_EVIDENCE_UNAVAILABLE"),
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


def test_common_unicode_chinese_alias_refs(repo_root: Path) -> None:
    sample = (
        "（`@gas-modules-private/m09/程式碼.js:23816-23857`）、"
        "「@workflow/lib/不存在.sh」，以及"
        "<@gas-modules-private/m09/程式碼.js:999999>。\n"
    )
    refs = _common.extract_alias_refs(sample)
    assert len(refs) == 3

    assert refs[0].alias == "gas-modules-private"
    assert refs[0].rel_path == "m09/程式碼.js"
    assert refs[0].start_line == 23816
    assert refs[0].end_line == 23857
    assert _common.validate_alias_refs([refs[0]], repo_root=repo_root) == []

    assert refs[1].alias == "workflow"
    assert refs[1].rel_path == "lib/不存在.sh"
    missing_errors = _common.validate_alias_refs([refs[1]], repo_root=repo_root)
    assert len(missing_errors) == 1
    assert "不存在.sh" in missing_errors[0]
    assert "does not exist" in missing_errors[0]

    assert refs[2].alias == "gas-modules-private"
    assert refs[2].rel_path == "m09/程式碼.js"
    assert refs[2].start_line == 999999
    oob_errors = _common.validate_alias_refs([refs[2]], repo_root=repo_root)
    assert len(oob_errors) == 1
    assert "out of bounds" in oob_errors[0]


def test_workflow_rag_direct_check_reports_stats(repo_root: Path) -> None:
    result = workflow_rag.check(repo_root=repo_root)
    assert result["ok"] is True
    assert result["errors"] == []
    assert result["refs_checked"] > 10
    assert result["raw_rag_json_evidence"] == "UNAVAILABLE_DISCLOSED"


def test_workflow_rag_counts_actual_raw_json_lines_when_present(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    fake_root = scratch_dir / "fake-repo"
    (fake_root / "config").mkdir(parents=True)
    shutil.copy2(repo_root / "config" / "nodes.json", fake_root / "config" / "nodes.json")
    shutil.copy2(
        repo_root / "config" / "thresholds.json", fake_root / "config" / "thresholds.json"
    )

    real_roots = json.loads((repo_root / "config" / "roots.json").read_text(encoding="utf-8"))
    resolved_roots = {
        alias: os.path.relpath((repo_root / rel).resolve(), fake_root)
        for alias, rel in real_roots.items()
    }
    raw_dir = scratch_dir / "raw-rag"
    raw_dir.mkdir(parents=True)
    resolved_roots["raw-rag"] = os.path.relpath(raw_dir, fake_root)
    (fake_root / "config" / "roots.json").write_text(
        json.dumps(resolved_roots, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    raw_json_5427 = raw_dir / "ah05_5427.json"
    lines_5427 = ["{", '  "hits": ['] + ['    "row",'] * 5422 + ['    "last"', "  ]", "}"]
    assert len(lines_5427) == 5427
    raw_json_5427.write_text("\n".join(lines_5427) + "\n", encoding="utf-8")

    raw_json_5426 = raw_dir / "ah05_5426.json"
    lines_5426 = ["{", '  "hits": ['] + ['    "row",'] * 5421 + ['    "last"', "  ]", "}"]
    assert len(lines_5426) == 5426
    raw_json_5426.write_text("\n".join(lines_5426) + "\n", encoding="utf-8")

    base_bad_text = (
        repo_root
        / "tests"
        / "fixtures"
        / "specs"
        / "workflow_rag"
        / "bad_missing_raw_evidence_disclosure.md"
    ).read_text(encoding="utf-8")

    doc_verified = fake_root / "spec_verified.md"
    doc_verified.write_text(
        base_bad_text + "\n- 原始 JSON：`@raw-rag/ah05_5427.json:1-5427`\n",
        encoding="utf-8",
    )
    res_verified = workflow_rag.check(doc_path=doc_verified, repo_root=fake_root)
    assert res_verified["ok"] is True, res_verified["errors"]
    assert res_verified["raw_rag_json_evidence"] == "VERIFIED_RAW_FILE"

    doc_wrong_lines = fake_root / "spec_wrong_lines.md"
    doc_wrong_lines.write_text(
        base_bad_text + "\n- 原始 JSON：`@raw-rag/ah05_5426.json:1-5426`\n",
        encoding="utf-8",
    )
    res_wrong = workflow_rag.check(doc_path=doc_wrong_lines, repo_root=fake_root)
    assert res_wrong["ok"] is False
    assert res_wrong["raw_rag_json_evidence"] == "UNAVAILABLE_UNDISCLOSED"
    assert any("RAW_EVIDENCE_UNAVAILABLE" in err for err in res_wrong["errors"])
