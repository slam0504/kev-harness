"""Tests for M7 43 draft ruling audit pack builder, verifier, and read-only safety."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from kevh import secrets
from kevh.dataset.schema import sha256_file

REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_synthetic_ai_harness(
    base: Path,
    *,
    m08_count: int = 29,
    m09_count: int = 14,
    approve_id: str | None = None,
    inject_secret_in_statement: bool = False,
    last_pull: str = "2026-12-10",
) -> Path:
    """Create a synthetic ai-harness tree for isolated unit tests."""
    root = base / "ai-harness"
    (root / "knowledge" / "modules" / "m08").mkdir(parents=True, exist_ok=True)
    (root / "knowledge" / "modules" / "m09").mkdir(parents=True, exist_ok=True)
    (root / ".harness-last-pull").write_text(last_pull, encoding="utf-8")

    def _build_md(module: str, count: int) -> str:
        lines = [
            "---",
            "harness_type: rule",
            f"title: {module} 有效裁示總表",
            f"doc_id: {module}-rulings",
            "document_type: ruling",
            "status: draft",
            "owner: both",
            "sources:",
            "  - id: S01",
            "    kind: local_owner_doc",
            f"    ref: {module.upper()}_plan.md",
            '    lines: "L1-L10"',
            '    sha256: "' + ("a" * 64) + '"',
            "    role: confirmed-decision",
            "---",
            "",
            f"# {module} 有效裁示總表",
            "",
        ]
        for idx in range(1, count + 1):
            rid = f"{module}-R{idx:03d}"
            status = "approved" if rid == approve_id else "draft"
            stmt = f"{module} 規則 {idx} 摘要"
            if inject_secret_in_statement and idx == 1 and module == "m08":
                bad_url = "https" + "://evil.example.com/leak"
                bad_path = "/" + "Users/eason/secret.txt"
                bad_email = "dev" + "@" + "example.com"
                bad_sec005 = "身分" + "已核對"
                stmt = f"請參考 {bad_url} 與 {bad_path} 或 {bad_email} 並避免輸出 {bad_sec005}"
            lines.extend(
                [
                    "```ruling",
                    f"id: {rid}",
                    f"statement: {stmt}",
                    "scope:",
                    f"  module: {module}",
                    f"  area: {'claim-write' if module == 'm09' else 'tax-exempt'}",
                    'effective_date: "2026-09-01"',
                    "sources: [S01]",
                    f"status: {status}",
                    "superseded_by: null",
                    "review_impact: C",
                    "```",
                    "",
                ]
            )
        return "\n".join(lines)

    (root / "knowledge" / "modules" / "m08" / "rulings.md").write_text(
        _build_md("m08", m08_count), encoding="utf-8"
    )
    (root / "knowledge" / "modules" / "m09" / "rulings.md").write_text(
        _build_md("m09", m09_count), encoding="utf-8"
    )
    return root


def test_parse_real_43_rulings_and_readonly_hashes() -> None:
    """Private ai-harness overlay parses 29 m08 + 14 m09 = 43 draft rulings without modifying sources."""
    from kevh import overlay, registry
    from kevh.rulings.audit_pack import build_ruling_audit_pack, render_audit_pack_markdown
    from kevh.rulings.verifier import verify_audit_pack_dict

    if not overlay.is_private_mode(REPO_ROOT):
        pytest.skip("private-only: requires ai-harness private overlay")

    ai_root = registry.resolve_root("ai-harness", repo_root=REPO_ROOT)
    m08_path = ai_root / "knowledge" / "modules" / "m08" / "rulings.md"
    m09_path = ai_root / "knowledge" / "modules" / "m09" / "rulings.md"
    pull_path = ai_root / ".harness-last-pull"

    before_hashes = {
        "m08": sha256_file(m08_path),
        "m09": sha256_file(m09_path),
        "pull": sha256_file(pull_path),
    }

    report = build_ruling_audit_pack(repo_root=REPO_ROOT)
    md_text = render_audit_pack_markdown(report)

    after_hashes = {
        "m08": sha256_file(m08_path),
        "m09": sha256_file(m09_path),
        "pull": sha256_file(pull_path),
    }
    assert after_hashes == before_hashes

    disclosures = report["disclosures"]
    assert disclosures["approved_count"] == 0
    assert disclosures["draft_count"] == 43
    assert disclosures["m08_count"] == 29
    assert disclosures["m09_count"] == 14
    assert disclosures["harness_last_pull"] == "2026-12-10"
    assert disclosures["freshness_status"] == "possibly_stale"
    assert disclosures["gas_docs_path_status"] == "SOURCE_UNAVAILABLE"
    assert disclosures["finding_c_permitted"] is False
    assert "Uria" in disclosures["governance_notice"]

    rulings = report["rulings"]
    assert len(rulings) == 43
    m08_ids = [r["id"] for r in rulings if r["module"] == "m08"]
    m09_ids = [r["id"] for r in rulings if r["module"] == "m09"]
    assert m08_ids == [f"m08-R{i:03d}" for i in range(1, 30)]
    assert m09_ids == [f"m09-R{i:03d}" for i in range(1, 15)]

    for entry in rulings:
        assert entry["status"] == "draft"
        assert entry["conflict_note"] == "可能衝突，待核准"
        assert entry["source_ref"].startswith("@ai-harness/")
        assert entry["source_line_start"] < entry["source_line_end"]
        assert len(entry["source_sha256"]) == 64
        assert entry["impacted_l1_nodes"]
        assert set(entry["impacted_l1_nodes"]).issubset(
            {"AH-04", "AH-05", "AH-06", "AH-07", "GAS-08", "GAS-09"}
        )
        assert entry["l0_l2_retention_note"]
        assert isinstance(entry["approval_checklist"], list) and len(entry["approval_checklist"]) >= 2

    errors = verify_audit_pack_dict(report, repo_root=REPO_ROOT)
    assert errors == []

    # Secret scan both JSON and Markdown
    json_text = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
    assert secrets.scan_text(json_text, file_path="ruling-audit-pack.json") == []
    assert secrets.scan_text(md_text, file_path="ruling-audit-pack.md") == []
    local_users = "/" + "Users/"
    assert local_users not in json_text
    assert local_users not in md_text


def test_verifier_rejects_forged_approved_ruling(tmp_path: Path) -> None:
    """Forcing any ruling status to 'approved' or approved_count != 0 must fail verification."""
    from kevh.rulings.audit_pack import build_ruling_audit_pack
    from kevh.rulings.verifier import verify_audit_pack_dict

    synth_ai = _make_synthetic_ai_harness(tmp_path)
    report = build_ruling_audit_pack(repo_root=REPO_ROOT, ai_harness_root=synth_ai)

    forged_entry = copy.deepcopy(report)
    forged_entry["rulings"][0]["status"] = "approved"
    errors = verify_audit_pack_dict(forged_entry, repo_root=REPO_ROOT, ai_harness_root=synth_ai)
    assert errors, "Verifier must fail when a ruling status is forged to 'approved'."

    forged_count = copy.deepcopy(report)
    forged_count["disclosures"]["approved_count"] = 1
    errors_count = verify_audit_pack_dict(forged_count, repo_root=REPO_ROOT, ai_harness_root=synth_ai)
    assert errors_count, "Verifier must fail when approved_count != 0."


@pytest.mark.parametrize(
    ("field_name", "bad_value"),
    [
        ("harness_last_pull", "2026-12-14"),
        ("freshness_status", "fresh"),
        ("gas_docs_path_status", "AVAILABLE"),
        ("finding_c_permitted", True),
        ("governance_notice", ""),
    ],
)
def test_verifier_rejects_missing_or_invalid_disclosures(
    tmp_path: Path, field_name: str, bad_value: object
) -> None:
    """Missing or altered required disclosures must fail verification."""
    from kevh.rulings.audit_pack import build_ruling_audit_pack
    from kevh.rulings.verifier import verify_audit_pack_dict

    synth_ai = _make_synthetic_ai_harness(tmp_path)
    report = build_ruling_audit_pack(repo_root=REPO_ROOT, ai_harness_root=synth_ai)

    tampered = copy.deepcopy(report)
    tampered["disclosures"][field_name] = bad_value
    assert verify_audit_pack_dict(tampered, repo_root=REPO_ROOT, ai_harness_root=synth_ai)

    removed = copy.deepcopy(report)
    del removed["disclosures"][field_name]
    assert verify_audit_pack_dict(removed, repo_root=REPO_ROOT, ai_harness_root=synth_ai)


def test_sanitization_strips_urls_local_paths_emails_and_sec005(tmp_path: Path) -> None:
    """Builder sanitizes unsafe strings in source rulings so outputs pass secret_scan with 0 findings."""
    from kevh.rulings.audit_pack import build_ruling_audit_pack, render_audit_pack_markdown

    synth_ai = _make_synthetic_ai_harness(tmp_path, inject_secret_in_statement=True)
    report = build_ruling_audit_pack(repo_root=REPO_ROOT, ai_harness_root=synth_ai)
    md_text = render_audit_pack_markdown(report)
    json_text = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)

    assert secrets.scan_text(json_text, file_path="synthetic.json") == []
    assert secrets.scan_text(md_text, file_path="synthetic.md") == []
    assert "evil.example.com" not in json_text
    assert ("/" + "Users/") not in json_text
    assert ("dev" + "@" + "example.com") not in json_text
    assert ("身分" + "已核對") not in json_text


def test_builder_detects_non_draft_or_wrong_counts_in_synthetic_source(tmp_path: Path) -> None:
    """Strict builder fails on non-draft or wrong count; non-strict records anomaly for verifier."""
    from kevh.rulings.audit_pack import build_ruling_audit_pack
    from kevh.rulings.verifier import verify_audit_pack_dict

    synth_approved = _make_synthetic_ai_harness(tmp_path / "case1", approve_id="m09-R001")
    with pytest.raises(ValueError, match="draft"):
        build_ruling_audit_pack(repo_root=REPO_ROOT, ai_harness_root=synth_approved, strict=True)

    non_strict = build_ruling_audit_pack(
        repo_root=REPO_ROOT, ai_harness_root=synth_approved, strict=False
    )
    assert non_strict["disclosures"]["approved_count"] == 1
    assert verify_audit_pack_dict(non_strict, repo_root=REPO_ROOT, ai_harness_root=synth_approved)

    synth_bad_count = _make_synthetic_ai_harness(tmp_path / "case2", m08_count=28, m09_count=14)
    with pytest.raises(ValueError, match="29"):
        build_ruling_audit_pack(repo_root=REPO_ROOT, ai_harness_root=synth_bad_count, strict=True)


def test_cli_verify_fails_on_forged_approved_json(tmp_path: Path) -> None:
    """CLI scripts/verify_ruling_audit_pack.py must exit 1 if any ruling is forged to approved."""
    from kevh.rulings.audit_pack import build_ruling_audit_pack

    synth_ai = _make_synthetic_ai_harness(tmp_path)
    report = build_ruling_audit_pack(repo_root=REPO_ROOT, ai_harness_root=synth_ai)
    forged = copy.deepcopy(report)
    forged["rulings"][5]["status"] = "approved"
    forged_path = tmp_path / "forged-audit-pack.json"
    forged_path.write_text(
        json.dumps(forged, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )

    priv_dir = tmp_path / "priv_overlay"
    priv_dir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, KEV_HARNESS_PRIVATE_DIR=str(priv_dir))
    proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "verify_ruling_audit_pack.py"),
            str(forged_path),
            "--ai-harness-root",
            str(synth_ai),
        ],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 1


def test_m08_r007_preserves_hash_number_and_full_statement() -> None:
    """m08-R007 must preserve 'Build #23' and full statement without inline-comment truncation."""
    from kevh import overlay
    from kevh.rulings.audit_pack import build_ruling_audit_pack, render_audit_pack_markdown

    if not overlay.is_private_mode(REPO_ROOT):
        pytest.skip("private-only: requires ai-harness private overlay")

    report = build_ruling_audit_pack(repo_root=REPO_ROOT)
    md_text = render_audit_pack_markdown(report)

    by_id = {entry["id"]: entry for entry in report["rulings"]}
    r007 = by_id["m08-R007"]
    expected_summary = (
        "Build #23 的週報施工範圍：Uria 的命令只涉及「案場累計」這一列的邏輯，沒被要求改的先不能改"
    )
    assert r007["summary"] == expected_summary
    assert "Build #23" in r007["summary"]
    assert "案場累計" in r007["summary"]
    assert "Build #23" in r007["title"]
    assert expected_summary in md_text


def test_parse_yaml_subset_preserves_hash_number_and_inline_comments() -> None:
    """Parser preserves #<number> and unquoted text # while stripping real YAML comments."""
    from kevh.rulings.parser import parse_yaml_subset

    parsed = parse_yaml_subset(
        "\n".join(
            [
                "  # full-line comment",
                "id: m08-R999 # trailing comment",
                "statement: Build #23 與 #335 規則 # 非註解說明",
                "title: 項目 #335 標題",
                "builds: B23 #335",
                "status: draft # inline note",
            ]
        )
    )
    assert parsed["id"] == "m08-R999"
    assert parsed["statement"] == "Build #23 與 #335 規則 # 非註解說明"
    assert parsed["title"] == "項目 #335 標題"
    assert parsed["builds"] == "B23 #335"
    assert parsed["status"] == "draft"


@pytest.mark.parametrize(
    ("field_name", "tampered_value"),
    [
        ("summary", "Build"),
        ("builds", "B999"),
        ("sources", ["S99"]),
        ("area", "tampered-area"),
        ("effective_date", "2020-01-01"),
    ],
)
def test_verifier_rejects_tampered_ruling_content_fields(
    tmp_path: Path, field_name: str, tampered_value: object
) -> None:
    """Tampering summary, builds, sources, or metadata in memory must fail source verification."""
    from kevh.rulings.audit_pack import build_ruling_audit_pack
    from kevh.rulings.verifier import verify_audit_pack_dict

    synth_ai = _make_synthetic_ai_harness(tmp_path)
    report = build_ruling_audit_pack(repo_root=REPO_ROOT, ai_harness_root=synth_ai)
    tampered = copy.deepcopy(report)
    idx = next(i for i, r in enumerate(tampered["rulings"]) if r["id"] == "m08-R007")
    tampered["rulings"][idx][field_name] = tampered_value

    errors = verify_audit_pack_dict(tampered, repo_root=REPO_ROOT, ai_harness_root=synth_ai)
    assert errors, f"Verifier must reject tampered {field_name!r}."
    assert any(field_name in err for err in errors)


def test_cli_verify_fails_on_tampered_summary_json(tmp_path: Path) -> None:
    """CLI scripts/verify_ruling_audit_pack.py must exit 1 if a ruling summary is tampered/truncated."""
    from kevh.rulings.audit_pack import build_ruling_audit_pack

    synth_ai = _make_synthetic_ai_harness(tmp_path)
    report = build_ruling_audit_pack(repo_root=REPO_ROOT, ai_harness_root=synth_ai)
    tampered = copy.deepcopy(report)
    idx = next(i for i, r in enumerate(tampered["rulings"]) if r["id"] == "m08-R007")
    tampered["rulings"][idx]["summary"] = "Build"
    tampered_path = tmp_path / "tampered-summary-audit-pack.json"
    tampered_path.write_text(
        json.dumps(tampered, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )

    priv_dir = tmp_path / "priv_overlay"
    priv_dir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, KEV_HARNESS_PRIVATE_DIR=str(priv_dir))
    proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "verify_ruling_audit_pack.py"),
            str(tampered_path),
            "--ai-harness-root",
            str(synth_ai),
        ],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 1


def test_cli_ruling_audit_pack_public_flag_skips_explicitly(tmp_path: Path) -> None:
    """Both build and verify CLIs print [SKIP] private-only and exit 0 when --public is passed."""
    env = dict(os.environ, KEV_HARNESS_PRIVATE_DIR="")
    json_out = tmp_path / "should-not-exist.json"
    md_out = tmp_path / "should-not-exist.md"

    build_proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "build_ruling_audit_pack.py"),
            "--public",
            "--json-out",
            str(json_out),
            "--md-out",
            str(md_out),
        ],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert build_proc.returncode == 0, build_proc.stderr
    assert "[SKIP] private-only:" in build_proc.stdout
    assert not json_out.exists()
    assert not md_out.exists()

    build_json_proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "build_ruling_audit_pack.py"),
            "--public",
            "--json",
        ],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert build_json_proc.returncode == 0, build_json_proc.stderr
    build_payload = json.loads(build_json_proc.stdout)
    assert build_payload["ok"] is True
    assert build_payload["skipped"] is True
    assert "private-only" in build_payload["reason"]

    verify_proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "verify_ruling_audit_pack.py"),
            str(json_out),
            "--public",
        ],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert verify_proc.returncode == 0, verify_proc.stderr
    assert "[SKIP] private-only:" in verify_proc.stdout

    verify_json_proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "verify_ruling_audit_pack.py"),
            str(json_out),
            "--public",
            "--json",
        ],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert verify_json_proc.returncode == 0, verify_json_proc.stderr
    verify_payload = json.loads(verify_json_proc.stdout)
    assert verify_payload["ok"] is True
    assert verify_payload["skipped"] is True
    assert "private-only" in verify_payload["reason"]


def test_cli_ruling_audit_pack_fail_closed_without_public_flag(tmp_path: Path) -> None:
    """Without --public, forced public mode or missing ai-harness must fail-closed (exit != 0)."""
    forced_pub_env = dict(os.environ, KEV_HARNESS_PRIVATE_DIR="")
    json_out = tmp_path / "fail-build.json"
    md_out = tmp_path / "fail-build.md"

    build_forced = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "build_ruling_audit_pack.py"),
            "--json-out",
            str(json_out),
            "--md-out",
            str(md_out),
        ],
        cwd=str(REPO_ROOT),
        env=forced_pub_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert build_forced.returncode != 0
    assert "[ERROR]" in build_forced.stderr

    verify_forced = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "verify_ruling_audit_pack.py"),
        ],
        cwd=str(REPO_ROOT),
        env=forced_pub_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert verify_forced.returncode != 0
    assert "[ERROR]" in verify_forced.stderr

    # Also verify non-forced-public environment without ai-harness root fails closed.
    priv_dir = tmp_path / "priv_no_ai"
    priv_dir.mkdir(parents=True, exist_ok=True)
    missing_ai = tmp_path / "does-not-exist-ai-harness"
    no_ai_env = dict(os.environ, KEV_HARNESS_PRIVATE_DIR=str(priv_dir))

    build_missing = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "build_ruling_audit_pack.py"),
            "--ai-harness-root",
            str(missing_ai),
            "--json-out",
            str(json_out),
            "--md-out",
            str(md_out),
        ],
        cwd=str(REPO_ROOT),
        env=no_ai_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert build_missing.returncode != 0
    assert "[ERROR]" in build_missing.stderr

    dummy_pack = tmp_path / "dummy-pack.json"
    dummy_pack.write_text("{}\n", encoding="utf-8")
    verify_missing = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "verify_ruling_audit_pack.py"),
            str(dummy_pack),
            "--ai-harness-root",
            str(missing_ai),
        ],
        cwd=str(REPO_ROOT),
        env=no_ai_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert verify_missing.returncode != 0
    assert "[ERROR]" in verify_missing.stderr
