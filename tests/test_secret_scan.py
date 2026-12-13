"""Tests for kevh.secrets and scripts/secret_scan.py (using .scratch/ fixtures)."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
import uuid

import pytest

from kevh import secrets as kevh_secrets


@pytest.fixture()
def scratch_dir(repo_root: Path) -> Path:
    base = repo_root / ".scratch" / f"test-secret-scan-{uuid.uuid4().hex[:8]}"
    base.mkdir(parents=True, exist_ok=True)
    try:
        yield base
    finally:
        shutil.rmtree(base, ignore_errors=True)


def _run_scanner(
    repo_root: Path,
    *args: str,
    python_exe: str | None = None,
) -> subprocess.CompletedProcess[str]:
    script = repo_root / "scripts" / "secret_scan.py"
    exe = python_exe or sys.executable
    return subprocess.run(
        [exe, str(script), *args],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
    )


def _dynamic_samples() -> list[tuple[str, str, str]]:
    """Build synthetic secret samples dynamically so this test file stays clean."""
    return [
        ("apps_script_id", "SEC001", "AKfyc" + "AbCdEf0123456789_-XyZ98765"),
        ("sheet_path", "SEC001", "prefix " + "/spread" + "sheets/d/" + "fake123"),
        ("drive_host", "SEC001", "host=" + "drive." + "google." + "com"),
        (
            "bare_sheet_id",
            "SEC001",
            "sheet = " + "1" + "BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgvE2upms",
        ),
        (
            "keyed_drive_id",
            "SEC001",
            "drive" + "_id = 'abcDEF1234567890_xyz987654'",
        ),
        ("bearer_token", "SEC002", "Authorization: " + "Bear" + "er " + "tok_" + "X" * 24),
        ("github_token", "SEC002", "token=" + "ghp" + "_" + "A1b2C3d4E5f6" * 3),
        ("google_api_key", "SEC002", "key=" + "AIza" + "SyB" + "0123456789abcdef" * 2),
        ("hf_token", "SEC002", "hf=" + "hf" + "_" + "AbCdEfGhIjKlMnOpQrStUvWx"),
        (
            "private_key",
            "SEC002",
            "-----BEGIN " + "RSA PRIVATE" + " KEY-----",
        ),
        (
            "jwt_token",
            "SEC002",
            "jwt=" + "eyJ" + "hbGciOiJIUzI1NiJ9" + "." + "eyJ" + "zdWIiOiIxMjM0NTY3ODkwIn0",
        ),
        ("email_addr", "SEC003", "contact=" + "alice" + "@" + "example" + ".org"),
        ("http_url", "SEC003", "ref=" + "https" + "://" + "internal.invalid/doc"),
        ("tw_mobile_dashed", "SEC003", "tel=" + "0912" + "-" + "345" + "-" + "678"),
        ("tw_mobile_short_dash", "SEC003", "tel=" + "0912" + "-" + "345678"),
        ("tw_mobile_plain", "SEC003", "tel=" + "0912" + "345678"),
        ("tw_landline", "SEC003", "tel=" + "(02)" + "23456789"),
        ("users_abs_path", "SEC004", "path=" + "/" + "Users/" + "alice/workspace"),
        ("forbidden_identity", "SEC005", "備註：" + "身分" + "已核對"),
        ("forbidden_supersede_1", "SEC005", "備註：" + "取代關係" + "已核對"),
        ("forbidden_supersede_2", "SEC005", "備註：" + "取代關係" + "已確認"),
    ]


@pytest.mark.parametrize(
    ("case_name", "expected_rule_id", "content"),
    _dynamic_samples(),
    ids=[item[0] for item in _dynamic_samples()],
)
def test_secret_scan_detects_synthetic_violations(
    repo_root: Path,
    scratch_dir: Path,
    case_name: str,
    expected_rule_id: str,
    content: str,
) -> None:
    target = scratch_dir / f"{case_name}.txt"
    target.write_text(f"line 1 clean\n{content}\n", encoding="utf-8")

    res = _run_scanner(repo_root, "--root", str(scratch_dir), "--json")
    assert res.returncode == 1, f"Expected exit 1 for {case_name}: stdout={res.stdout}"
    payload = json.loads(res.stdout)
    assert payload["ok"] is False
    assert payload["findings_count"] >= 1
    rule_ids = {f["rule_id"] for f in payload["findings"]}
    assert expected_rule_id in rule_ids, f"Expected {expected_rule_id} in {payload['findings']}"
    assert all(f["line"] == 2 for f in payload["findings"])


def test_secret_scan_passes_clean_files_and_sha256(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    (scratch_dir / "clean.json").write_text(
        json.dumps(
            {
                "source_ref": "@spike06/data/routing_matrix.json",
                "source_sha256": "de14d2b15589afe0e79710b0d97432751838ee4ce3baecc89ff1f7f46c3e0c83",
                "root": "../workflow",
                "status": "draft",
                "note": "可能衝突，待核准",
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    (scratch_dir / "binary.bin").write_bytes(b"\x00\x01\x02" + b"ghp_" + b"A" * 36)

    res = _run_scanner(repo_root, "--root", str(scratch_dir), "--json")
    assert res.returncode == 0, res.stderr or res.stdout
    payload = json.loads(res.stdout)
    assert payload["ok"] is True
    assert payload["findings_count"] == 0
    assert payload["files_scanned"] == 2


def test_secret_scan_url_allowlist_is_strict_by_default(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    allowed_url = "https" + "://" + "docs.example.invalid/spec"
    blocked_url = "https" + "://" + "evil.example.invalid/leak"

    (scratch_dir / "doc.md").write_text(f"Reference: {allowed_url}\n", encoding="utf-8")
    (scratch_dir / "other.md").write_text(f"Reference: {allowed_url}\n", encoding="utf-8")

    # Default mode strictly blocks all URLs.
    res_default = _run_scanner(repo_root, "--root", str(scratch_dir), "--json")
    assert res_default.returncode == 1
    assert json.loads(res_default.stdout)["findings_count"] == 2

    # File-scoped allowlist permits doc.md only; other.md still fails.
    allowlist_file = scratch_dir / "allowlist.json"
    allowlist_file.write_text(
        json.dumps({"doc.md": ["https" + "://" + "docs.example.invalid/"]}),
        encoding="utf-8",
    )
    res_partial = _run_scanner(
        repo_root,
        "--root",
        str(scratch_dir),
        "--exclude",
        "allowlist.json",
        "--url-allowlist",
        str(allowlist_file),
        "--json",
    )
    assert res_partial.returncode == 1
    findings = json.loads(res_partial.stdout)["findings"]
    assert len(findings) == 1
    assert findings[0]["file"] == "other.md"

    # Removing other.md makes doc.md pass, unless a non-allowlisted URL is added.
    (scratch_dir / "other.md").unlink()
    res_ok = _run_scanner(
        repo_root,
        "--root",
        str(scratch_dir),
        "--exclude",
        "allowlist.json",
        "--url-allowlist",
        str(allowlist_file),
        "--json",
    )
    assert res_ok.returncode == 0

    (scratch_dir / "doc.md").write_text(
        f"Reference: {allowed_url}\nLeak: {blocked_url}\n",
        encoding="utf-8",
    )
    res_blocked = _run_scanner(
        repo_root,
        "--root",
        str(scratch_dir),
        "--exclude",
        "allowlist.json",
        "--url-allowlist",
        str(allowlist_file),
        "--json",
    )
    assert res_blocked.returncode == 1


def test_secret_scan_exclude_and_usage_errors(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    ignored_dir = scratch_dir / "ignored_dir"
    ignored_dir.mkdir()
    (ignored_dir / "leak.txt").write_text("ghp" + "_" + "Z" * 36 + "\n", encoding="utf-8")

    res_excluded = _run_scanner(
        repo_root,
        "--root",
        str(scratch_dir),
        "--exclude",
        "ignored_dir",
    )
    assert res_excluded.returncode == 0

    res_missing = _run_scanner(
        repo_root,
        "--root",
        str(scratch_dir / "does-not-exist"),
    )
    assert res_missing.returncode == 2

    res_no_args = _run_scanner(repo_root)
    assert res_no_args.returncode == 2


def test_secret_scan_repository_self_check(repo_root: Path) -> None:
    patterns = kevh_secrets.load_patterns(repo_root / "config" / "secret_patterns.txt")
    assert len(patterns) >= 20

    allowlist_rel = "config/secret_url_allowlist.json"
    allowlist_path = repo_root / allowlist_rel
    assert allowlist_path.is_file(), f"Missing allowlist: {allowlist_path}"

    raw_allowlist = json.loads(allowlist_path.read_text(encoding="utf-8"))
    assert isinstance(raw_allowlist, dict) and raw_allowlist
    assert "*" not in raw_allowlist

    allowlist = kevh_secrets.load_url_allowlist(allowlist_path)
    assert "*" not in allowlist
    forbidden_prefixes = ("docs/", "data/", "reports/", "tests/")
    for rel_key, prefixes in allowlist.items():
        assert rel_key != "*"
        assert not rel_key.startswith(forbidden_prefixes), (
            f"Allowlist must not cover {rel_key}"
        )
        assert (repo_root / rel_key).is_file(), (
            f"Allowlist key does not correspond to an existing repo file: {rel_key}"
        )
        assert prefixes and all(prefix and "*" not in prefix for prefix in prefixes)

    exclude_arg = "vendor,.models,node_modules,.scratch,.venv,.agent,.remember"
    res = _run_scanner(
        repo_root,
        "--root",
        ".",
        "--exclude",
        exclude_arg,
        "--url-allowlist",
        allowlist_rel,
    )
    assert res.returncode == 0, res.stderr or res.stdout

    sys_py3 = Path("/usr/bin/python3")
    if sys_py3.is_file():
        res_py39 = _run_scanner(
            repo_root,
            "--root",
            ".",
            "--exclude",
            exclude_arg,
            "--url-allowlist",
            allowlist_rel,
            python_exe=str(sys_py3),
        )
        assert res_py39.returncode == 0, res_py39.stderr or res_py39.stdout
