"""Tests for scripts/verify_specs.py and scripts/spec_checks/gas_review_pr.py."""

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

from spec_checks import gas_review_pr  # noqa: E402


@pytest.fixture()
def scratch_dir(repo_root: Path) -> Path:
    base = repo_root / ".scratch" / f"test-verify-specs-gas-{uuid.uuid4().hex[:8]}"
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


def test_real_gas_review_pr_spec_passes_both_pythons(repo_root: Path) -> None:
    proc_venv = _run_verify_specs(repo_root, "--spec", "gas-review-pr", "--json")
    assert proc_venv.returncode == 0, proc_venv.stderr
    payload = json.loads(proc_venv.stdout)
    assert payload["ok"] is True
    assert payload["spec"] == "gas-review-pr"
    assert payload["refs_checked"] >= 40
    assert payload["nodes_checked"] >= 25
    assert payload["rules_checked"] >= 8

    for py_path in ("/usr/bin/python3", "/opt/homebrew/bin/python3.13"):
        if Path(py_path).is_file():
            proc = _run_verify_specs(
                repo_root, "--spec", "gas-review-pr", python_exe=py_path
            )
            assert proc.returncode == 0, f"{py_path} failed: {proc.stderr}"


def test_valid_fixture_passes(repo_root: Path) -> None:
    fixture = (
        repo_root / "tests" / "fixtures" / "specs" / "gas_review_pr" / "valid_spec.md"
    )
    proc = _run_verify_specs(
        repo_root, "--spec", "gas-review-pr", "--doc", str(fixture)
    )
    assert proc.returncode == 0, proc.stderr
    assert "[OK]" in proc.stdout

    proc_json = _run_verify_specs(
        repo_root, "--spec", "gas-review-pr", "--doc", str(fixture), "--json"
    )
    assert proc_json.returncode == 0, proc_json.stderr
    payload = json.loads(proc_json.stdout)
    assert payload["ok"] is True
    assert payload["rules_checked"] >= 5


@pytest.mark.parametrize(
    ("fixture_name", "expected_fragment"),
    [
        ("bad_missing_path.md", "does not exist"),
        ("bad_out_of_bounds_chinese_line.md", "out of bounds"),
        ("bad_missing_rule_id.md", "m09-R999"),
        ("bad_unknown_node.md", "GAS-99"),
        ("bad_missing_draft_disclosure.md", "approved = 0"),
        ("bad_allow_finding_c.md", "Finding C"),
        ("bad_missing_gas_anchor.md", "m09/index.html:2288-2325"),
    ],
)
def test_bad_fixtures_fail_with_exit_1(
    repo_root: Path,
    fixture_name: str,
    expected_fragment: str,
) -> None:
    fixture = (
        repo_root / "tests" / "fixtures" / "specs" / "gas_review_pr" / fixture_name
    )
    proc = _run_verify_specs(
        repo_root, "--spec", "gas-review-pr", "--doc", str(fixture)
    )
    assert proc.returncode == 1
    assert expected_fragment in proc.stderr


def test_fake_feature_id_fails_with_exit_1(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    valid_text = (
        repo_root / "tests" / "fixtures" / "specs" / "gas_review_pr" / "valid_spec.md"
    ).read_text(encoding="utf-8")
    bad_doc = scratch_dir / "bad_fake_feature.md"
    bad_doc.write_text(valid_text + "\n- 不存在的規則 `F999`\n", encoding="utf-8")

    proc = _run_verify_specs(
        repo_root, "--spec", "gas-review-pr", "--doc", str(bad_doc)
    )
    assert proc.returncode == 1
    assert "F999" in proc.stderr


def test_abs_user_path_in_spec_fails_with_exit_1(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    valid_text = (
        repo_root / "tests" / "fixtures" / "specs" / "gas_review_pr" / "valid_spec.md"
    ).read_text(encoding="utf-8")
    synthetic_abs_path = "/" + "Users/alice/playground/ai-harness"
    bad_doc = scratch_dir / "bad_abs_path.md"
    bad_doc.write_text(
        valid_text + f"\n- 違規本機路徑：`{synthetic_abs_path}`\n",
        encoding="utf-8",
    )

    proc = _run_verify_specs(
        repo_root, "--spec", "gas-review-pr", "--doc", str(bad_doc)
    )
    assert proc.returncode == 1
    assert "SEC004" in proc.stderr or "absolute" in proc.stderr.lower()


def test_external_url_in_spec_fails_with_exit_1(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    valid_text = (
        repo_root / "tests" / "fixtures" / "specs" / "gas_review_pr" / "valid_spec.md"
    ).read_text(encoding="utf-8")
    synthetic_url = "https" + "://example.invalid/ruling"
    bad_doc = scratch_dir / "bad_url.md"
    bad_doc.write_text(valid_text + f"\n- 違規網址：{synthetic_url}\n", encoding="utf-8")

    proc = _run_verify_specs(
        repo_root, "--spec", "gas-review-pr", "--doc", str(bad_doc)
    )
    assert proc.returncode == 1
    assert "SEC003" in proc.stderr


def test_missing_required_headings_fail_with_exit_1(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    valid_text = (
        repo_root / "tests" / "fixtures" / "specs" / "gas_review_pr" / "valid_spec.md"
    ).read_text(encoding="utf-8")

    for heading in ("待驗證假設", "風險與限制"):
        bad_doc = scratch_dir / f"bad_missing_{heading}.md"
        bad_doc.write_text(
            valid_text.replace(f"## {heading}", "## 其他段落"),
            encoding="utf-8",
        )
        proc = _run_verify_specs(
            repo_root, "--spec", "gas-review-pr", "--doc", str(bad_doc)
        )
        assert proc.returncode == 1
        assert heading in proc.stderr


def test_missing_finding_c_prohibition_fails_with_exit_1(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    valid_text = (
        repo_root / "tests" / "fixtures" / "specs" / "gas_review_pr" / "valid_spec.md"
    ).read_text(encoding="utf-8")
    stripped = valid_text.replace("嚴禁輸出 Finding `C`，", "")
    bad_doc = scratch_dir / "bad_no_finding_c_ban.md"
    bad_doc.write_text(stripped, encoding="utf-8")

    proc = _run_verify_specs(
        repo_root, "--spec", "gas-review-pr", "--doc", str(bad_doc)
    )
    assert proc.returncode == 1
    assert "Finding C" in proc.stderr


def test_missing_draft_keyword_fails_with_exit_1(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    valid_text = (
        repo_root / "tests" / "fixtures" / "specs" / "gas_review_pr" / "valid_spec.md"
    ).read_text(encoding="utf-8")
    stripped = valid_text.replace("draft", "pending_review")
    bad_doc = scratch_dir / "bad_no_draft.md"
    bad_doc.write_text(stripped, encoding="utf-8")

    proc = _run_verify_specs(
        repo_root, "--spec", "gas-review-pr", "--doc", str(bad_doc)
    )
    assert proc.returncode == 1
    assert "draft" in proc.stderr


def test_build_feature_id_paired_pass_and_fail(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    real_spec_text = (repo_root / "docs" / "gas-review-pr-kev-spec.md").read_text(
        encoding="utf-8"
    )
    assert "B457_F5" in real_spec_text

    ok_doc = scratch_dir / "ok_build_feature.md"
    ok_doc.write_text(real_spec_text, encoding="utf-8")
    proc_ok = _run_verify_specs(
        repo_root, "--spec", "gas-review-pr", "--doc", str(ok_doc), "--json"
    )
    assert proc_ok.returncode == 0, proc_ok.stderr
    ok_payload = json.loads(proc_ok.stdout)
    assert ok_payload["ok"] is True
    assert ok_payload["rules_checked"] >= 8

    bad_doc = scratch_dir / "bad_build_feature.md"
    bad_doc.write_text(
        real_spec_text.replace("B457_F5", "B457_F999"), encoding="utf-8"
    )
    proc_bad = _run_verify_specs(
        repo_root, "--spec", "gas-review-pr", "--doc", str(bad_doc)
    )
    assert proc_bad.returncode == 1
    assert "B457_F999" in proc_bad.stderr


@pytest.mark.parametrize(
    "contradictory_sentence",
    [
        "准許輸出 Finding `C`。",
        "允許輸出 Finding `C`。",
        "可直接輸出 Finding `C`。",
        "allow emitting Finding `C`.",
        "allows direct outputting Finding `C`.",
        "allowed emitting Finding `C`.",
    ],
)
def test_contradictory_permissive_finding_c_fails_with_exit_1(
    repo_root: Path,
    scratch_dir: Path,
    contradictory_sentence: str,
) -> None:
    valid_text = (
        repo_root / "tests" / "fixtures" / "specs" / "gas_review_pr" / "valid_spec.md"
    ).read_text(encoding="utf-8")
    bad_doc = scratch_dir / "bad_contradictory_finding_c.md"
    bad_doc.write_text(valid_text + f"\n- {contradictory_sentence}\n", encoding="utf-8")

    proc = _run_verify_specs(
        repo_root, "--spec", "gas-review-pr", "--doc", str(bad_doc)
    )
    assert proc.returncode == 1
    assert "Finding C" in proc.stderr


@pytest.mark.parametrize(
    "prohibition_sentence",
    [
        "禁止直接輸出 Finding `C`。",
        "嚴禁輸出 Finding `C`。",
        "Do not allow direct outputting Finding `C`.",
    ],
)
def test_explicit_finding_c_prohibition_variations_pass(
    repo_root: Path,
    scratch_dir: Path,
    prohibition_sentence: str,
) -> None:
    valid_text = (
        repo_root / "tests" / "fixtures" / "specs" / "gas_review_pr" / "valid_spec.md"
    ).read_text(encoding="utf-8")
    ok_doc = scratch_dir / "ok_prohibition_finding_c.md"
    ok_doc.write_text(valid_text + f"\n- {prohibition_sentence}\n", encoding="utf-8")

    proc = _run_verify_specs(
        repo_root, "--spec", "gas-review-pr", "--doc", str(ok_doc)
    )
    assert proc.returncode == 0, proc.stderr


def test_gas_review_pr_direct_check_reports_stats(repo_root: Path) -> None:
    result = gas_review_pr.check(repo_root=repo_root)
    assert result["ok"] is True
    assert result["errors"] == []
    assert result["refs_checked"] >= 40
    assert result["nodes_checked"] >= 25
    assert result["rules_checked"] >= 8
