"""Tests for scripts/verify_specs.py and scripts/spec_checks/gas_review_pr.py."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any
import uuid

import pytest

_SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
_SRC_DIR = Path(__file__).resolve().parents[1] / "src"
for _extra_dir in (str(_SCRIPTS_DIR), str(_SRC_DIR)):
    if _extra_dir not in sys.path:
        sys.path.insert(0, _extra_dir)

from spec_checks import _common  # noqa: E402

gas_review_pr: Any = None


@pytest.fixture(autouse=True)
def _private_overlay_for_gas_specs(
    request: pytest.FixtureRequest,
    repo_root: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Activate private overlay mode for private gas-review-pr tests unless marked public."""
    global gas_review_pr
    if "public_mode" in request.node.name:
        monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", "")
        gas_review_pr = None
        return

    priv_dir = tmp_path / "priv_overlay"
    priv_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(priv_dir))
    try:
        gas_review_pr = _common.load_spec_module("gas-review-pr", repo_root=repo_root)
    except LookupError:
        pytest.skip("Private gas-review-pr spec checker is not present in overlay or repo.")
    if not (repo_root / "docs" / "gas-review-pr-kev-spec.md").is_file():
        pytest.skip("Private gas-review-pr spec document is not present.")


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
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    script = repo_root / "scripts" / "verify_specs.py"
    exe = python_exe or sys.executable
    run_env = os.environ.copy()
    if env is not None:
        run_env.update(env)
    return subprocess.run(
        [exe, str(script), *args],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        env=run_env,
        check=False,
    )


def test_gas_review_pr_fails_loud_in_public_mode(repo_root: Path) -> None:
    with pytest.raises(LookupError, match="private-only"):
        _common.load_spec_module("gas-review-pr", repo_root=repo_root)

    proc_explicit = _run_verify_specs(repo_root, "--spec", "gas-review-pr")
    assert proc_explicit.returncode != 0
    assert "private-only" in proc_explicit.stderr

    proc_all = _run_verify_specs(repo_root, "--spec", "all")
    assert proc_all.returncode == 0, proc_all.stderr
    assert "[SKIP] gas-review-pr (private-only)" in proc_all.stdout


@pytest.mark.parametrize(
    "spec_alias",
    ["gas-review-pr", "gas_review_pr", "gas-review_pr", "GAS_REVIEW_PR"],
)
def test_gas_review_pr_aliases_fail_with_exit_2_in_public_mode(
    repo_root: Path,
    spec_alias: str,
) -> None:
    with pytest.raises(LookupError, match="private-only"):
        _common.load_spec_module(spec_alias, repo_root=repo_root)

    proc = _run_verify_specs(repo_root, "--spec", spec_alias, "--json")
    assert proc.returncode == 2
    assert "private-only" in proc.stderr


def test_gas_review_pr_overlay_path_precedence(
    repo_root: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    priv_dir = tmp_path / "custom_priv"
    ov_dir = priv_dir / "scripts" / "spec_checks"
    ov_dir.mkdir(parents=True)
    ov_mod = ov_dir / "gas_review_pr.py"
    ov_mod.write_text(
        "def check(doc_path=None, *, repo_root=None):\n"
        "    return {'ok': True, 'spec': 'gas-review-pr', 'from_overlay': True, 'refs_checked': 1, 'nodes_checked': 1, 'errors': []}\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(priv_dir))

    resolved = _common.resolve_spec_checker_path("gas-review-pr", repo_root=repo_root)
    assert resolved == ov_mod.resolve()

    proc = _run_verify_specs(repo_root, "--spec", "gas-review-pr", "--json")
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["ok"] is True
    assert payload["from_overlay"] is True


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
    assert result["shadow_section_checked"] is True
    assert result["wiring_gate_checked"] is True
    assert result["wiring_gate_ok"] is True


def test_official_spec_verifies_shadow_mode_anchor_and_review_pr_section(
    repo_root: Path,
    scratch_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Valid fixture does not trigger official-only shadow anchor check
    fixture = (
        repo_root / "tests" / "fixtures" / "specs" / "gas_review_pr" / "valid_spec.md"
    )
    fixture_result = gas_review_pr.check(doc_path=fixture, repo_root=repo_root)
    assert fixture_result["ok"] is True, fixture_result["errors"]
    assert fixture_result["shadow_section_checked"] is False

    # 2. Official spec contains exact review-pr Shadow Mode anchor and passes check
    shadow_res = gas_review_pr.verify_review_pr_shadow_section(repo_root=repo_root)
    assert shadow_res["ok"] is True, shadow_res["errors"]
    expected_anchor = (
        f"@ai-harness/skills/review-pr.md:"
        f"{shadow_res['section_start_line']}-{shadow_res['section_end_line']}"
    )
    official_text = (repo_root / "docs" / "gas-review-pr-kev-spec.md").read_text(
        encoding="utf-8"
    )
    assert expected_anchor in official_text
    assert "@ai-harness/skills/review-pr.md:29-194" in official_text

    # 3. Official-doc check rejects spec missing the exact Shadow Mode line-range anchor
    bad_official = scratch_dir / "official_missing_shadow_anchor.md"
    bad_official.write_text(
        official_text.replace(expected_anchor, "@ai-harness/skills/review-pr.md:29-194"),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        gas_review_pr,
        "DEFAULT_DOC_REL",
        bad_official.relative_to(repo_root),
    )
    bad_result = gas_review_pr.check(doc_path=bad_official, repo_root=repo_root)
    assert bad_result["ok"] is False
    assert bad_result["shadow_section_checked"] is True
    assert any(expected_anchor in err for err in bad_result["errors"]), bad_result["errors"]


@pytest.mark.parametrize(
    ("case_name", "raw_json", "expected_fragment"),
    [
        (
            "no_go_verdict",
            json.dumps(
                {
                    "report_mode": "single_model",
                    "model": "kev-4b",
                    "verdict": "NO-GO",
                    "verdict_reason": "ECE_EXCEEDED",
                    "ece_calibrated": 0.08,
                    "abstain_rate": 0.30,
                    "fn_rate": 0.03,
                    "l2_baseline_fn_rate": 0.3389,
                }
            ),
            "NO-GO",
        ),
        ("null_json", "null", "object"),
        ("array_json", "[]", "object"),
        ("scalar_json", '"GO"', "object"),
    ],
)
def test_official_check_fails_when_wiring_gate_benchmark_is_no_go_or_null(
    repo_root: Path,
    scratch_dir: Path,
    case_name: str,
    raw_json: str,
    expected_fragment: str,
) -> None:
    bad_benchmark = scratch_dir / f"bench_{case_name}.json"
    bad_benchmark.write_text(raw_json, encoding="utf-8")

    result = gas_review_pr.check(
        repo_root=repo_root,
        benchmark_path=bad_benchmark,
    )
    assert result["ok"] is False
    assert result["shadow_section_checked"] is True
    assert result["wiring_gate_checked"] is True
    assert result["wiring_gate_ok"] is False
    assert any(expected_fragment in err for err in result["errors"]), result["errors"]


def test_official_check_enforces_kev_adapter_and_async_timeout_contract_tokens(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    shadow_info = gas_review_pr.verify_review_pr_shadow_section(repo_root=repo_root)
    assert shadow_info["ok"] is True, shadow_info["errors"]
    real_review_pr = Path(shadow_info["review_pr_path"])
    real_text = real_review_pr.read_text(encoding="utf-8")
    for token in (
        "build_kev_shadow_predictor",
        "dispatch_review_pr_shadow",
        "one_question_per_request=True",
        "background=True",
        "timeout_seconds",
    ):
        tampered = scratch_dir / f"review-pr-missing-{token.replace('=', '_')}.md"
        tampered.write_text(real_text.replace(token, "REDACTED_TOKEN"), encoding="utf-8")
        res = gas_review_pr.check(repo_root=repo_root, review_pr_path=tampered)
        assert res["ok"] is False
        assert res["wiring_gate_ok"] is False
        assert any(token in err for err in res["errors"]), res["errors"]
