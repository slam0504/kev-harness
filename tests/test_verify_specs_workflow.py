"""Tests for scripts/verify_specs.py and scripts/spec_checks/workflow_rag.py."""

from __future__ import annotations

import hashlib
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


def test_real_workflow_rag_spec_passes_both_pythons(repo_root: Path) -> None:
    proc_venv = _run_verify_specs(repo_root, "--spec", "workflow-rag", "--json")
    assert proc_venv.returncode == 0, proc_venv.stderr
    payload = json.loads(proc_venv.stdout)
    assert payload["ok"] is True
    assert payload["refs_checked"] > 0
    assert payload["nodes_checked"] == 15
    assert payload["private_mode"] is False
    assert payload["raw_rag_json_evidence"] == "SKIPPED_PUBLIC_MODE"
    assert payload["raw_rag_json_lines"] is None
    assert payload["raw_rag_json_path"] is None
    assert payload["raw_rag_json_sha256"] is None
    assert payload["raw_rag_json_index_fingerprint"] is None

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
    assert payload["private_mode"] is False
    assert payload["raw_rag_json_evidence"] == "SKIPPED_PUBLIC_MODE"
    assert payload["raw_rag_json_lines"] is None


@pytest.mark.parametrize(
    ("fixture_name", "expected_fragment"),
    [
        ("bad_missing_path.md", "does not exist"),
        ("bad_missing_chinese_path.md", "不存在.sh"),
        ("bad_unknown_node.md", "WF-99"),
        ("bad_missing_rollback.md", "Shadow Mode"),
        ("bad_out_of_bounds_line.md", "out of bounds"),
        ("bad_out_of_bounds_chinese_line.md", "out of bounds"),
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


@pytest.mark.parametrize(
    ("fixture_name", "expected_fragment"),
    [
        ("bad_missing_raw_evidence_disclosure.md", "Missing required AH-05 raw RAG JSON"),
        ("bad_raw_evidence_unavailable_rejected.md", "RAW_EVIDENCE_UNAVAILABLE"),
        ("bad_ah05_wrong_lines.md", "expected 5427"),
        ("bad_ah05_forged_5427_wrong_query.md", "query.text"),
        ("bad_ah05_forged_zero_fingerprint.md", "non-zero 64-hex"),
        ("bad_ah05_mismatched_sha256.md", "SHA-256"),
        ("bad_ah05_mismatched_fingerprint.md", "index.fingerprint"),
    ],
)
def test_bad_ah05_fixtures_fail_with_exit_1_under_private_overlay(
    repo_root: Path,
    scratch_dir: Path,
    fixture_name: str,
    expected_fragment: str,
) -> None:
    fake_root = _setup_synthetic_private_workflow_rag_repo(repo_root, scratch_dir)
    fixture = (
        repo_root / "tests" / "fixtures" / "specs" / "workflow_rag" / fixture_name
    )
    proc = _run_verify_specs(
        repo_root,
        "--spec",
        "workflow-rag",
        "--doc",
        str(fixture),
        env={
            "KEVH_REPO_ROOT": str(fake_root),
            "KEV_HARNESS_PRIVATE_DIR": str(fake_root / ".private"),
        },
    )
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
        "`@rag-harness/setup/rag-lib/teamwork/tw_adapter.py:1-20` 及節點 WF-01、WF-02、WF-09。\n"
    )
    refs = _common.extract_alias_refs(sample)
    assert len(refs) == 2
    assert refs[0].alias == "workflow"
    assert refs[0].rel_path == "lib/wf-dispatch.sh"
    assert refs[0].start_line == 108
    assert refs[0].end_line == 229
    assert refs[1].alias == "rag-harness"
    assert _common.validate_alias_refs(refs, repo_root=repo_root) == []

    nodes = _common.extract_node_ids(sample)
    assert nodes == ["WF-01", "WF-02", "WF-09"]
    assert _common.validate_node_ids(nodes, nodes_path=repo_root / "config" / "nodes.json") == []
    assert _common.extract_node_ids("WF-01、AH-05、GAS-09") == ["AH-05", "GAS-09", "WF-01"]


def test_common_unicode_chinese_alias_refs(tmp_path: Path) -> None:
    fake_repo = tmp_path / "repo"
    (fake_repo / "config").mkdir(parents=True)
    (fake_repo / "pyproject.toml").write_text('[project]\nname = "kevh"\n', encoding="utf-8")
    ext_unicode = tmp_path / "unicode-repo"
    (ext_unicode / "m09").mkdir(parents=True)
    (ext_unicode / "m09" / "程式碼.js").write_text(
        "\n".join(f"// line {i}" for i in range(1, 21)) + "\n",
        encoding="utf-8",
    )
    ext_wf = tmp_path / "wf-repo"
    (ext_wf / "lib").mkdir(parents=True)
    (fake_repo / "config" / "roots.json").write_text(
        json.dumps(
            {
                "unicode-repo": os.path.relpath(ext_unicode, fake_repo),
                "workflow": os.path.relpath(ext_wf, fake_repo),
            }
        ),
        encoding="utf-8",
    )

    sample = (
        "（`@unicode-repo/m09/程式碼.js:5-12`）、"
        "「@workflow/lib/不存在.sh」，以及"
        "<@unicode-repo/m09/程式碼.js:999999>。\n"
    )
    refs = _common.extract_alias_refs(sample)
    assert len(refs) == 3

    assert refs[0].alias == "unicode-repo"
    assert refs[0].rel_path == "m09/程式碼.js"
    assert refs[0].start_line == 5
    assert refs[0].end_line == 12
    assert _common.validate_alias_refs([refs[0]], repo_root=fake_repo) == []

    assert refs[1].alias == "workflow"
    assert refs[1].rel_path == "lib/不存在.sh"
    missing_errors = _common.validate_alias_refs([refs[1]], repo_root=fake_repo)
    assert len(missing_errors) == 1
    assert "不存在.sh" in missing_errors[0]
    assert "does not exist" in missing_errors[0]

    assert refs[2].alias == "unicode-repo"
    assert refs[2].rel_path == "m09/程式碼.js"
    assert refs[2].start_line == 999999
    oob_errors = _common.validate_alias_refs([refs[2]], repo_root=fake_repo)
    assert len(oob_errors) == 1
    assert "out of bounds" in oob_errors[0]


def test_verify_specs_public_mode_default_all_skips_private_and_rejects_explicit_private(
    repo_root: Path,
) -> None:
    pub_env = {"KEV_HARNESS_PRIVATE_DIR": ""}

    # 1. Default (no --spec) and explicit --spec all both run workflow-rag and explicitly skip gas-review-pr
    for extra_args in ((), ("--spec", "all")):
        proc = _run_verify_specs(repo_root, *extra_args, env=pub_env)
        assert proc.returncode == 0, proc.stderr
        assert "[OK] Spec 'workflow-rag' passed" in proc.stdout
        assert "[SKIP] gas-review-pr (private-only)" in proc.stdout

    proc_json = _run_verify_specs(repo_root, "--spec", "all", "--json", env=pub_env)
    assert proc_json.returncode == 0, proc_json.stderr
    payload = json.loads(proc_json.stdout)
    assert payload["ok"] is True
    assert payload["spec"] == "all"
    assert payload["private_mode"] is False
    assert [r["spec"] for r in payload["results"]] == ["workflow-rag"]
    assert payload["skipped"] == [{"spec": "gas-review-pr", "reason": "private-only"}]

    # 2. Explicit --spec gas-review-pr in public mode MUST fail loudly (non-zero exit)
    proc_priv = _run_verify_specs(repo_root, "--spec", "gas-review-pr", env=pub_env)
    assert proc_priv.returncode != 0
    assert "private-only" in proc_priv.stderr


def test_verify_specs_private_overlay_discovery_precedence_and_fallback(
    repo_root: Path,
    tmp_path: Path,
) -> None:
    syn_repo = tmp_path / "repo"
    (syn_repo / "config").mkdir(parents=True)
    (syn_repo / "pyproject.toml").write_text('[project]\nname = "kevh"\n', encoding="utf-8")
    (syn_repo / "scripts" / "spec_checks").mkdir(parents=True)
    (syn_repo / "scripts" / "spec_checks" / "__init__.py").write_text("", encoding="utf-8")
    (syn_repo / "scripts" / "spec_checks" / "workflow_rag.py").write_text(
        "def check(doc_path=None, *, repo_root=None):\n"
        "    return {'ok': True, 'spec': 'workflow-rag', 'refs_checked': 1, 'nodes_checked': 1, 'errors': []}\n",
        encoding="utf-8",
    )
    (syn_repo / "scripts" / "spec_checks" / "gas_review_pr.py").write_text(
        "def check(doc_path=None, *, repo_root=None):\n"
        "    return {'ok': True, 'spec': 'gas-review-pr', 'source': 'repo-fallback', 'refs_checked': 2, 'nodes_checked': 3, 'errors': []}\n",
        encoding="utf-8",
    )

    priv_dir = tmp_path / "priv_overlay"
    ov_checks = priv_dir / "scripts" / "spec_checks"
    ov_checks.mkdir(parents=True)
    ov_gas = ov_checks / "gas_review_pr.py"
    ov_gas.write_text(
        "def check(doc_path=None, *, repo_root=None):\n"
        "    return {'ok': True, 'spec': 'gas-review-pr', 'source': 'overlay', 'refs_checked': 4, 'nodes_checked': 5, 'errors': []}\n",
        encoding="utf-8",
    )

    # Public mode on synthetic repo skips gas-review-pr and rejects explicit --spec gas-review-pr
    pub_env = {"KEVH_REPO_ROOT": str(syn_repo), "KEV_HARNESS_PRIVATE_DIR": ""}
    proc_pub = _run_verify_specs(repo_root, "--spec", "all", env=pub_env)
    assert proc_pub.returncode == 0, proc_pub.stderr
    assert "[SKIP] gas-review-pr (private-only)" in proc_pub.stdout
    assert _run_verify_specs(repo_root, "--spec", "gas-review-pr", env=pub_env).returncode != 0

    # Private mode prefers overlay_path('scripts/spec_checks/gas_review_pr.py') via importlib.util
    priv_env = {"KEVH_REPO_ROOT": str(syn_repo), "KEV_HARNESS_PRIVATE_DIR": str(priv_dir)}
    proc_ov = _run_verify_specs(repo_root, "--spec", "all", "--json", env=priv_env)
    assert proc_ov.returncode == 0, proc_ov.stderr
    ov_payload = json.loads(proc_ov.stdout)
    assert ov_payload["ok"] is True
    assert ov_payload["private_mode"] is True
    assert ov_payload["skipped"] == []
    by_spec = {r["spec"]: r for r in ov_payload["results"]}
    assert set(by_spec.keys()) == {"workflow-rag", "gas-review-pr"}
    assert by_spec["gas-review-pr"]["source"] == "overlay"

    # Without overlay gas_review_pr.py, private mode falls back to repo scripts/spec_checks/gas_review_pr.py
    ov_gas.unlink()
    proc_fb = _run_verify_specs(repo_root, "--spec", "gas-review-pr", "--json", env=priv_env)
    assert proc_fb.returncode == 0, proc_fb.stderr
    fb_payload = json.loads(proc_fb.stdout)
    assert fb_payload["ok"] is True
    assert fb_payload["source"] == "repo-fallback"


def test_workflow_rag_direct_check_reports_stats(repo_root: Path) -> None:
    result = workflow_rag.check(repo_root=repo_root)
    assert result["ok"] is True
    assert result["errors"] == []
    assert result["refs_checked"] > 10
    assert result["nodes_checked"] == 15
    assert result["private_mode"] is False
    assert result["raw_rag_json_evidence"] == "SKIPPED_PUBLIC_MODE"
    assert result["raw_rag_json_lines"] is None


def _setup_synthetic_private_workflow_rag_repo(
    repo_root: Path,
    scratch_dir: Path,
) -> Path:
    """Create a self-contained synthetic repo with private overlay for AH-05 evidence tests."""
    fake_root = scratch_dir / "fake-repo"
    (fake_root / "config").mkdir(parents=True, exist_ok=True)
    shutil.copy2(repo_root / "config" / "nodes.json", fake_root / "config" / "nodes.json")
    shutil.copy2(
        repo_root / "config" / "thresholds.json", fake_root / "config" / "thresholds.json"
    )
    shutil.copy2(
        repo_root / "config" / "secret_patterns.txt", fake_root / "config" / "secret_patterns.txt"
    )
    if not (fake_root / "scripts").exists():
        (fake_root / "scripts").symlink_to(repo_root / "scripts")

    real_roots = json.loads((repo_root / "config" / "roots.json").read_text(encoding="utf-8"))
    resolved_roots = {
        alias: os.path.relpath((repo_root / rel).resolve(), fake_root)
        for alias, rel in real_roots.items()
    }
    ext_dir = scratch_dir / "ext-spoof"
    ext_dir.mkdir(parents=True, exist_ok=True)
    resolved_roots["ext-spoof"] = os.path.relpath(ext_dir, fake_root)
    (fake_root / "config" / "roots.json").write_text(
        json.dumps(resolved_roots, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    spike_dir = scratch_dir / "syn-spike06"
    (spike_dir / "docs").mkdir(parents=True, exist_ok=True)
    lines_65 = "\n".join(
        f"line {i}: 5,427 line AH-05 RAG JSON evidence" for i in range(1, 90)
    ) + "\n"
    (spike_dir / "REPORT.md").write_text(lines_65, encoding="utf-8")
    (spike_dir / "docs" / "05-routing.md").write_text(lines_65, encoding="utf-8")

    priv_cfg = fake_root / ".private" / "config"
    priv_cfg.mkdir(parents=True, exist_ok=True)
    (priv_cfg / "roots.local.json").write_text(
        json.dumps(
            {"spike06": os.path.relpath(spike_dir, fake_root)},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    (priv_cfg / "nodes.local.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "nodes": [
                    {"id": "AH-01", "project": "ai_harness", "tier": "L0", "primitive": "deterministic_code"},
                    {"id": "AH-05", "project": "ai_harness", "tier": "L1", "primitive": "score", "threshold": 0.75},
                    {"id": "AH-10", "project": "ai_harness", "tier": "L2", "primitive": "cot_llm"},
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    src_ev_dir = repo_root / "tests" / "fixtures" / "specs" / "workflow_rag"
    ev_dir = fake_root / "tests" / "fixtures" / "specs" / "workflow_rag"
    ev_dir.mkdir(parents=True, exist_ok=True)
    for json_file in src_ev_dir.glob("*.json"):
        shutil.copy2(json_file, ev_dir / json_file.name)
    (ev_dir / "ah05_rag_query_live_5427.json").write_text(
        _make_padded_rag_json(target_lines=5427), encoding="utf-8"
    )
    return fake_root


def _make_padded_rag_json(
    *,
    target_lines: int,
    query_text: str = "M09 鎖 fence 裁示",
    limit: int = 5,
    hits_count: int = 5,
    schema_version: int = 1,
    fingerprint: str = "894a206f798d71066e8bce4935ecc8ddef801725db264923c8a6469b2bd9712c",
    result: str = "HITS",
) -> str:
    hits: list[dict[str, object]] = [{"rank": 1, "padding": []}] + [
        {"rank": i} for i in range(2, hits_count + 1)
    ]
    obj: dict[str, object] = {
        "hits": hits,
        "index": {
            "fingerprint": fingerprint,
            "projects": ["gas"],
            "schema_version": schema_version,
        },
        "query": {
            "limit": limit,
            "text": query_text,
        },
        "result": result,
        "warnings": [],
    }
    base_lines = len((json.dumps(obj, ensure_ascii=False, indent=2) + "\n").splitlines())
    needed = target_lines - base_lines - 1
    assert needed >= 1
    hits[0]["padding"] = [0] * needed
    rendered = json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
    assert len(rendered.splitlines()) == target_lines
    return rendered


def test_workflow_rag_ah05_evidence_edge_cases(
    repo_root: Path,
    scratch_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_root = _setup_synthetic_private_workflow_rag_repo(repo_root, scratch_dir)
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(fake_root / ".private"))
    ext_dir = scratch_dir / "ext-spoof"
    ev_rel = "tests/fixtures/specs/workflow_rag/ah05_rag_query_live_5427.json"

    base_no_ev = (
        repo_root
        / "tests"
        / "fixtures"
        / "specs"
        / "workflow_rag"
        / "bad_missing_raw_evidence_disclosure.md"
    ).read_text(encoding="utf-8")

    # 1. Valid 5,427-line JSON with exact provenance, SHA-256, and fingerprint passes
    raw_ok = _make_padded_rag_json(target_lines=5427)
    (fake_root / ev_rel).write_text(raw_ok, encoding="utf-8")
    ok_sha = hashlib.sha256(raw_ok.encode("utf-8")).hexdigest()
    ok_fp = "894a206f798d71066e8bce4935ecc8ddef801725db264923c8a6469b2bd9712c"
    doc_ok = fake_root / "spec_ok.md"
    doc_ok.write_text(
        base_no_ev
        + f"\n- 原始 JSON：`{ev_rel}`（SHA-256 `{ok_sha}`、`index.fingerprint` `{ok_fp}`）\n",
        encoding="utf-8",
    )
    res_ok = workflow_rag.check(doc_path=doc_ok, repo_root=fake_root)
    assert res_ok["ok"] is True, res_ok["errors"]
    assert res_ok["raw_rag_json_evidence"] == "VERIFIED_RAW_FILE"
    assert res_ok["raw_rag_json_sha256"] == ok_sha
    assert res_ok["raw_rag_json_index_fingerprint"] == ok_fp

    # 2. Off-by-one 5,426-line JSON fails even with valid provenance
    (fake_root / ev_rel).write_text(_make_padded_rag_json(target_lines=5426), encoding="utf-8")
    res_5426 = workflow_rag.check(doc_path=doc_ok, repo_root=fake_root)
    assert res_5426["ok"] is False
    assert res_5426["raw_rag_json_evidence"] == "INVALID_RAW_FILE"
    assert any("5426" in err and "5427" in err for err in res_5426["errors"])

    # 3. 5,427-line JSON with wrong query.limit fails (anti-S1)
    (fake_root / ev_rel).write_text(
        _make_padded_rag_json(target_lines=5427, limit=10), encoding="utf-8"
    )
    res_limit = workflow_rag.check(doc_path=doc_ok, repo_root=fake_root)
    assert res_limit["ok"] is False
    assert any("query.limit" in err for err in res_limit["errors"])

    # 4. 5,427-line JSON with wrong hits count fails (anti-S1)
    (fake_root / ev_rel).write_text(
        _make_padded_rag_json(target_lines=5427, hits_count=4), encoding="utf-8"
    )
    res_hits = workflow_rag.check(doc_path=doc_ok, repo_root=fake_root)
    assert res_hits["ok"] is False
    assert any("hits length" in err for err in res_hits["errors"])

    # 5. 5,427-line JSON with wrong index.schema_version fails (anti-S1)
    (fake_root / ev_rel).write_text(
        _make_padded_rag_json(target_lines=5427, schema_version=2), encoding="utf-8"
    )
    res_schema = workflow_rag.check(doc_path=doc_ok, repo_root=fake_root)
    assert res_schema["ok"] is False
    assert any("schema_version" in err for err in res_schema["errors"])

    # 6. Forged all-zero index.fingerprint fails (anti-S1)
    (fake_root / ev_rel).write_text(
        _make_padded_rag_json(target_lines=5427, fingerprint="0" * 64), encoding="utf-8"
    )
    res_zero_fp = workflow_rag.check(doc_path=doc_ok, repo_root=fake_root)
    assert res_zero_fp["ok"] is False
    assert any("non-zero 64-hex" in err for err in res_zero_fp["errors"])

    # 7. Valid JSON whose SHA-256 or fingerprint does not match spec declaration fails (anti-S1)
    other_fp = "a" * 64
    raw_other_fp = _make_padded_rag_json(target_lines=5427, fingerprint=other_fp)
    (fake_root / ev_rel).write_text(raw_other_fp, encoding="utf-8")
    res_mismatch = workflow_rag.check(doc_path=doc_ok, repo_root=fake_root)
    assert res_mismatch["ok"] is False
    assert any("SHA-256" in err for err in res_mismatch["errors"])
    assert any("index.fingerprint" in err for err in res_mismatch["errors"])

    # 8. External @alias/*.json (even 5,427 lines with valid payload) cannot spoof repo-local evidence
    (ext_dir / "spoof_5427.json").write_text(
        _make_padded_rag_json(target_lines=5427), encoding="utf-8"
    )
    doc_spoof = fake_root / "spec_spoof.md"
    doc_spoof.write_text(
        base_no_ev + "\n- 外部 JSON：`@ext-spoof/spoof_5427.json:1-5427`\n",
        encoding="utf-8",
    )
    res_spoof = workflow_rag.check(doc_path=doc_spoof, repo_root=fake_root)
    assert res_spoof["ok"] is False
    assert res_spoof["raw_rag_json_evidence"] == "MISSING_RAW_EVIDENCE"


def _replace_adapter_schema_in_valid_spec(
    repo_root: Path,
    mutate_fn: Any,
) -> str:
    valid_text = (
        repo_root / "tests" / "fixtures" / "specs" / "workflow_rag" / "valid_spec.md"
    ).read_text(encoding="utf-8")
    schemas, parse_errors = workflow_rag._extract_adapter_output_schemas(valid_text)
    assert not parse_errors
    assert len(schemas) == 1
    schema = json.loads(json.dumps(schemas[0][1]))
    mutate_fn(schema)
    start_marker = "```json\n"
    end_marker = "\n```"
    start_idx = valid_text.index(start_marker)
    end_idx = valid_text.index(end_marker, start_idx + len(start_marker)) + len(end_marker)
    return (
        valid_text[:start_idx]
        + "```json\n"
        + json.dumps(schema, ensure_ascii=False, indent=2)
        + "\n```"
        + valid_text[end_idx:]
    )


def test_real_spec_adapter_payload_schema_matches_tw_adapter_ast(
    repo_root: Path,
) -> None:
    tw_adapter = _common.resolve_alias_file(
        "rag-harness",
        "setup/rag-lib/teamwork/tw_adapter.py",
        repo_root=repo_root,
    )
    assert tw_adapter is not None and tw_adapter.is_file()

    extracted = workflow_rag._extract_tw_adapter_role_payloads(tw_adapter)
    assert set(extracted.keys()) == {"explorer", "planner", "builder", "auditor", "sentinel"}
    assert set(extracted["explorer"]) == {"query", "result", "index", "hits", "warnings"}
    assert set(extracted["planner"]) == {"query", "index", "constraints", "excluded", "warnings"}
    assert set(extracted["builder"]) == {"checked", "failures"}
    assert set(extracted["auditor"]) == {"citations", "checked", "failures"}
    assert set(extracted["sentinel"]) == {"profile", "violations", "violation_codes"}

    real_spec_text = (repo_root / "docs" / "workflow-rag-integration-spec.md").read_text(
        encoding="utf-8"
    )
    schemas, parse_errors = workflow_rag._extract_adapter_output_schemas(real_spec_text)
    assert not parse_errors
    assert len(schemas) == 1
    schema = schemas[0][1]
    assert schema["additionalProperties"] is False
    assert schema["properties"]["payload"]["additionalProperties"] is False

    all_of = schema.get("allOf")
    assert isinstance(all_of, list) and len(all_of) == 5
    branch_roles = {
        b["if"]["properties"]["role"]["const"]
        for b in all_of
    }
    assert branch_roles == {"explorer", "planner", "builder", "auditor", "sentinel"}

    result = workflow_rag.check(repo_root=repo_root)
    assert result["ok"] is True, result["errors"]
    assert set(result["adapter_roles_checked"].keys()) == {
        "explorer",
        "planner",
        "builder",
        "auditor",
        "sentinel",
    }


def test_adapter_payload_schema_rejects_missing_builder_fields(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    def _drop_builder(schema: dict[str, Any]) -> None:
        schema.pop("allOf", None)
        for key in ("checked", "failures"):
            schema["properties"]["payload"]["properties"].pop(key, None)

    bad_doc = scratch_dir / "bad_missing_builder.md"
    bad_doc.write_text(
        _replace_adapter_schema_in_valid_spec(repo_root, _drop_builder),
        encoding="utf-8",
    )
    res = workflow_rag.check(doc_path=bad_doc, repo_root=repo_root)
    assert res["ok"] is False
    joined = "\n".join(res["errors"])
    assert "builder" in joined
    assert "checked" in joined
    assert "failures" in joined


def test_adapter_payload_schema_rejects_missing_auditor_citations(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    def _drop_auditor_citations(schema: dict[str, Any]) -> None:
        schema.pop("allOf", None)
        schema["properties"]["payload"]["properties"].pop("citations", None)

    bad_doc = scratch_dir / "bad_missing_auditor_citations.md"
    bad_doc.write_text(
        _replace_adapter_schema_in_valid_spec(repo_root, _drop_auditor_citations),
        encoding="utf-8",
    )
    res = workflow_rag.check(doc_path=bad_doc, repo_root=repo_root)
    assert res["ok"] is False
    joined = "\n".join(res["errors"])
    assert "auditor" in joined
    assert "citations" in joined


def test_adapter_payload_schema_rejects_missing_sentinel_fields(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    def _drop_sentinel(schema: dict[str, Any]) -> None:
        schema.pop("allOf", None)
        for key in ("profile", "violations", "violation_codes"):
            schema["properties"]["payload"]["properties"].pop(key, None)

    bad_doc = scratch_dir / "bad_missing_sentinel.md"
    bad_doc.write_text(
        _replace_adapter_schema_in_valid_spec(repo_root, _drop_sentinel),
        encoding="utf-8",
    )
    res = workflow_rag.check(doc_path=bad_doc, repo_root=repo_root)
    assert res["ok"] is False
    joined = "\n".join(res["errors"])
    assert "sentinel" in joined
    assert "profile" in joined
    assert "violations" in joined
    assert "violation_codes" in joined


def test_adapter_payload_schema_rejects_allof_branch_omission_and_wrong_type(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    def _omit_branch_key(schema: dict[str, Any]) -> None:
        for branch in schema["allOf"]:
            if branch["if"]["properties"]["role"]["const"] == "sentinel":
                branch["then"]["properties"]["payload"]["properties"].pop("violations", None)

    bad_omit_doc = scratch_dir / "bad_branch_omit.md"
    bad_omit_doc.write_text(
        _replace_adapter_schema_in_valid_spec(repo_root, _omit_branch_key),
        encoding="utf-8",
    )
    res_omit = workflow_rag.check(doc_path=bad_omit_doc, repo_root=repo_root)
    assert res_omit["ok"] is False
    assert any("sentinel" in err and "violations" in err for err in res_omit["errors"])

    def _wrong_citations_type(schema: dict[str, Any]) -> None:
        for branch in schema["allOf"]:
            if branch["if"]["properties"]["role"]["const"] == "auditor":
                branch["then"]["properties"]["payload"]["properties"]["citations"] = {
                    "type": "object"
                }

    bad_type_doc = scratch_dir / "bad_wrong_type.md"
    bad_type_doc.write_text(
        _replace_adapter_schema_in_valid_spec(repo_root, _wrong_citations_type),
        encoding="utf-8",
    )
    res_type = workflow_rag.check(doc_path=bad_type_doc, repo_root=repo_root)
    assert res_type["ok"] is False
    assert any("citations" in err and "array" in err for err in res_type["errors"])


def test_adapter_payload_schema_rejects_fabricated_required_key_and_missing_block(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    def _add_fabricated_required(schema: dict[str, Any]) -> None:
        for branch in schema["allOf"]:
            if branch["if"]["properties"]["role"]["const"] == "builder":
                branch["then"]["properties"]["payload"]["required"].append("staged_path")

    bad_req_doc = scratch_dir / "bad_fabricated_required.md"
    bad_req_doc.write_text(
        _replace_adapter_schema_in_valid_spec(repo_root, _add_fabricated_required),
        encoding="utf-8",
    )
    res_req = workflow_rag.check(doc_path=bad_req_doc, repo_root=repo_root)
    assert res_req["ok"] is False
    assert any("builder" in err and "staged_path" in err for err in res_req["errors"])

    valid_text = (
        repo_root / "tests" / "fixtures" / "specs" / "workflow_rag" / "valid_spec.md"
    ).read_text(encoding="utf-8")
    start_idx = valid_text.index("```json\n")
    end_idx = valid_text.index("\n```", start_idx) + len("\n```")
    no_schema_doc = scratch_dir / "bad_no_schema.md"
    no_schema_doc.write_text(valid_text[:start_idx] + valid_text[end_idx:], encoding="utf-8")
    res_no_schema = workflow_rag.check(doc_path=no_schema_doc, repo_root=repo_root)
    assert res_no_schema["ok"] is False
    assert any("Missing Adapter Output JSON Schema" in err for err in res_no_schema["errors"])


def _assert_payload_instance_accepted(
    payload_obj: dict[str, Any],
    payload_schema: dict[str, Any],
) -> None:
    type_map: dict[str, type[Any]] = {
        "object": dict,
        "array": list,
        "string": str,
    }
    assert payload_schema.get("type") == "object"
    props = payload_schema["properties"]
    if payload_schema.get("additionalProperties") is False:
        assert set(payload_obj.keys()).issubset(set(props.keys()))
    for req_key in payload_schema.get("required", []):
        assert req_key in payload_obj
    for key, val in payload_obj.items():
        prop_def = props[key]
        expected_type = prop_def["type"]
        assert isinstance(val, type_map[expected_type])
        if "enum" in prop_def:
            assert val in prop_def["enum"]
        if expected_type == "array":
            item_type = prop_def["items"]["type"]
            for item in val:
                assert isinstance(item, type_map[item_type])


def test_real_spec_warnings_accepts_upstream_warning_objects(repo_root: Path) -> None:
    real_spec_text = (repo_root / "docs" / "workflow-rag-integration-spec.md").read_text(
        encoding="utf-8"
    )
    schemas, parse_errors = workflow_rag._extract_adapter_output_schemas(real_spec_text)
    assert not parse_errors
    assert len(schemas) == 1
    schema = schemas[0][1]

    shared_payload = schema["properties"]["payload"]
    shared_warnings = shared_payload["properties"]["warnings"]
    assert shared_warnings == {"type": "array", "items": {"type": "object"}}

    branches = {
        b["if"]["properties"]["role"]["const"]: b["then"]["properties"]["payload"]
        for b in schema["allOf"]
    }
    for role_name in ("explorer", "planner"):
        branch_warnings = branches[role_name]["properties"]["warnings"]
        assert branch_warnings == {"type": "array", "items": {"type": "object"}}

    sample_warning = [{"code": "SOURCE_UNAVAILABLE", "doc_id": "M09", "source_id": "gas_docs"}]
    explorer_payload: dict[str, Any] = {
        "query": {"text": "M09 鎖 fence 裁示", "limit": 5},
        "result": "HITS",
        "index": {"schema_version": 1, "fingerprint": "894a" + "0" * 60},
        "hits": [{"doc_id": "M09"}],
        "warnings": sample_warning,
    }
    planner_payload: dict[str, Any] = {
        "query": {"text": "M09 鎖 fence 裁示", "limit": 5},
        "index": {"schema_version": 1, "fingerprint": "894a" + "0" * 60},
        "constraints": [],
        "excluded": [{"doc_id": "M09", "reason": "not_approved"}],
        "warnings": sample_warning,
    }

    _assert_payload_instance_accepted(explorer_payload, shared_payload)
    _assert_payload_instance_accepted(explorer_payload, branches["explorer"])
    _assert_payload_instance_accepted(planner_payload, shared_payload)
    _assert_payload_instance_accepted(planner_payload, branches["planner"])


@pytest.mark.parametrize(
    ("target_scope", "bad_item_type"),
    [
        ("shared", "string"),
        ("shared", "integer"),
        ("shared", None),
        ("explorer", "string"),
        ("explorer", "integer"),
        ("planner", "string"),
        ("planner", "integer"),
    ],
)
def test_adapter_payload_schema_rejects_invalid_warnings_item_types(
    repo_root: Path,
    scratch_dir: Path,
    target_scope: str,
    bad_item_type: str | None,
) -> None:
    def _mutate_warnings(schema: dict[str, Any]) -> None:
        new_def: dict[str, Any] = (
            {"type": "array"}
            if bad_item_type is None
            else {"type": "array", "items": {"type": bad_item_type}}
        )
        if target_scope == "shared":
            schema["properties"]["payload"]["properties"]["warnings"] = new_def
        else:
            for branch in schema["allOf"]:
                if branch["if"]["properties"]["role"]["const"] == target_scope:
                    branch["then"]["properties"]["payload"]["properties"]["warnings"] = new_def

    bad_doc = scratch_dir / f"bad_warnings_{target_scope}_{bad_item_type or 'noitems'}.md"
    bad_doc.write_text(
        _replace_adapter_schema_in_valid_spec(repo_root, _mutate_warnings),
        encoding="utf-8",
    )
    res = workflow_rag.check(doc_path=bad_doc, repo_root=repo_root)
    assert res["ok"] is False
    assert any("warnings" in err and "object" in err for err in res["errors"])


def test_adapter_payload_schema_rejects_missing_allof_or_branch_required(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    def _drop_allof(schema: dict[str, Any]) -> None:
        schema.pop("allOf", None)

    bad_no_allof = scratch_dir / "bad_no_allof.md"
    bad_no_allof.write_text(
        _replace_adapter_schema_in_valid_spec(repo_root, _drop_allof),
        encoding="utf-8",
    )
    res_no_allof = workflow_rag.check(doc_path=bad_no_allof, repo_root=repo_root)
    assert res_no_allof["ok"] is False
    assert any("allOf" in err for err in res_no_allof["errors"])

    def _empty_allof(schema: dict[str, Any]) -> None:
        schema["allOf"] = []

    bad_empty_allof = scratch_dir / "bad_empty_allof.md"
    bad_empty_allof.write_text(
        _replace_adapter_schema_in_valid_spec(repo_root, _empty_allof),
        encoding="utf-8",
    )
    res_empty_allof = workflow_rag.check(doc_path=bad_empty_allof, repo_root=repo_root)
    assert res_empty_allof["ok"] is False
    assert any("allOf" in err for err in res_empty_allof["errors"])

    for role_name in ("explorer", "planner", "builder", "auditor", "sentinel"):
        def _drop_branch_required(schema: dict[str, Any], role: str = role_name) -> None:
            for branch in schema["allOf"]:
                if branch["if"]["properties"]["role"]["const"] == role:
                    branch["then"]["properties"]["payload"].pop("required", None)

        bad_req = scratch_dir / f"bad_missing_required_{role_name}.md"
        bad_req.write_text(
            _replace_adapter_schema_in_valid_spec(repo_root, _drop_branch_required),
            encoding="utf-8",
        )
        res_req = workflow_rag.check(doc_path=bad_req, repo_root=repo_root)
        assert res_req["ok"] is False
        assert any(role_name in err and "required" in err for err in res_req["errors"])
