"""Tests for scripts/check_public_boundary.py and config/public_boundary.json."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest


def _run_checker(
    repo_root: Path,
    *args: str,
) -> subprocess.CompletedProcess[str]:
    script = repo_root / "scripts" / "check_public_boundary.py"
    return subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def test_public_boundary_config_contract(repo_root: Path) -> None:
    cfg_path = repo_root / "config" / "public_boundary.json"
    assert cfg_path.is_file()
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))

    assert cfg["schema_version"] == 1
    assert isinstance(cfg["forbidden_path_globs"], list)
    assert isinstance(cfg["forbidden_terms"], list)
    assert isinstance(cfg["term_scan_exclude_paths"], list)

    expected_globs = {
        "data/golden/GAS-*.jsonl",
        "data/golden/AH-*.jsonl",
        "data/golden/all.jsonl",
        "data/lora/*",
        "docs/gas-review-pr-kev-spec.md",
        "scripts/spec_checks/gas_review_pr.py",
        "reports/ruling-audit-pack.*",
        "reports/human-audit-sheet.csv",
        "reports/phase1-*.json",
        "reports/phase1-*.md",
        "reports/l2-baseline-benchmark.*",
        "reports/dataset-validation.json",
        "config/*.local.json",
        ".private/**",
    }
    assert expected_globs.issubset(set(cfg["forbidden_path_globs"]))

    expected_terms = {
        "gas-modules-private",
        "請款鎖",
        "請款核准",
        "請款寫入鎖",
        "enforceActionPermission_",
        "M8_ACTION_PERM_MAP",
        "M09_CWR2_",
        "_m09AcquireClaimWriteFence_",
        "ai-spikes-2026q4",
        "external/ai-harness",
        "external/gas-modules-private",
    }
    assert expected_terms.issubset(set(cfg["forbidden_terms"]))

    # Narrow whitelist only; never exclude README.md, docs/, data/, reports/.
    excludes = set(cfg["term_scan_exclude_paths"])
    assert excludes == {
        "config/public_boundary.json",
        "scripts/check_public_boundary.py",
        "tests/test_public_boundary.py",
    }
    for forbidden_excl in ("README.md", "docs", "docs/", "data", "data/", "reports", "reports/"):
        assert forbidden_excl not in excludes


def test_self_test_cli_passes(repo_root: Path) -> None:
    res = _run_checker(repo_root, "--self-test")
    assert res.returncode == 0, res.stderr
    assert "OK" in res.stdout

    res_json = _run_checker(repo_root, "--self-test", "--json")
    assert res_json.returncode == 0, res_json.stderr
    payload = json.loads(res_json.stdout)
    assert payload["ok"] is True
    assert payload["self_test"] is True
    assert payload["checks_passed"] >= 3


def test_clean_synthetic_paths_pass(repo_root: Path, tmp_path: Path) -> None:
    (tmp_path / "src" / "kevh").mkdir(parents=True)
    (tmp_path / "data" / "golden").mkdir(parents=True)
    (tmp_path / "README.md").write_text("# Public Repo\n", encoding="utf-8")
    (tmp_path / "src" / "kevh" / "mod.py").write_text("VALUE = 42\n", encoding="utf-8")
    (tmp_path / "data" / "golden" / "WF-01.jsonl").write_text('{"id": "WF-01"}\n', encoding="utf-8")
    # Binary file containing NUL bytes must not break term scanning.
    (tmp_path / "logo.bin").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")

    res = _run_checker(
        repo_root,
        "--repo-root",
        str(tmp_path),
        "--config",
        str(repo_root / "config" / "public_boundary.json"),
        "--paths",
        ".",
    )
    assert res.returncode == 0, res.stderr
    assert "OK" in res.stdout

    res_json = _run_checker(
        repo_root,
        "--repo-root",
        str(tmp_path),
        "--config",
        str(repo_root / "config" / "public_boundary.json"),
        "--paths",
        "README.md",
        "src",
        "--json",
    )
    assert res_json.returncode == 0, res_json.stderr
    payload = json.loads(res_json.stdout)
    assert payload["ok"] is True
    assert payload["files_scanned"] == 2
    assert payload["violations_count"] == 0


@pytest.mark.parametrize(
    "rel_path",
    [
        "data/golden/GAS-08.jsonl",
        "data/golden/AH-04.jsonl",
        "data/golden/all.jsonl",
        "data/lora/train.jsonl",
        "docs/gas-review-pr-kev-spec.md",
        "scripts/spec_checks/gas_review_pr.py",
        "reports/ruling-audit-pack.json",
        "reports/human-audit-sheet.csv",
        "reports/phase1-ece-benchmark.json",
        "reports/phase1-lora-benchmark.md",
        "reports/l2-baseline-benchmark.md",
        "reports/dataset-validation.json",
        "config/roots.local.json",
        ".private/overlay/secret.txt",
    ],
)
def test_forbidden_paths_are_blocked(
    repo_root: Path, tmp_path: Path, rel_path: str
) -> None:
    target = tmp_path / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("clean content\n", encoding="utf-8")

    res = _run_checker(
        repo_root,
        "--repo-root",
        str(tmp_path),
        "--config",
        str(repo_root / "config" / "public_boundary.json"),
        "--paths",
        rel_path,
        "--json",
    )
    assert res.returncode == 1
    payload = json.loads(res.stdout)
    assert payload["ok"] is False
    assert any(
        v["kind"] == "forbidden_path" and v["path"] == rel_path
        for v in payload["violations"]
    )


def test_forbidden_terms_in_readme_docs_reports_are_blocked_with_line_number(
    repo_root: Path, tmp_path: Path
) -> None:
    cfg = json.loads((repo_root / "config" / "public_boundary.json").read_text(encoding="utf-8"))
    terms = cfg["forbidden_terms"]

    (tmp_path / "docs").mkdir()
    (tmp_path / "reports").mkdir()
    (tmp_path / "README.md").write_text(f"ok\n{terms[0]}\n", encoding="utf-8")
    (tmp_path / "docs" / "notes.md").write_text(f"a\nb\n{terms[1]}\n", encoding="utf-8")
    (tmp_path / "reports" / "public.md").write_text(f"{terms[2]}\n", encoding="utf-8")

    res = _run_checker(
        repo_root,
        "--repo-root",
        str(tmp_path),
        "--config",
        str(repo_root / "config" / "public_boundary.json"),
        "--paths",
        ".",
    )
    assert res.returncode == 1
    assert "README.md:2" in res.stderr
    assert "docs/notes.md:3" in res.stderr
    assert "reports/public.md:1" in res.stderr


def test_git_ls_files_mode_ignores_untracked_private_and_catches_tracked_violation(
    repo_root: Path, tmp_path: Path
) -> None:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "test@localhost"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp_path, check=True)

    (tmp_path / "README.md").write_text("# Clean\n", encoding="utf-8")
    (tmp_path / ".private").mkdir()
    (tmp_path / ".private" / "secret.txt").write_text("gas-modules-private\n", encoding="utf-8")
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "roots.local.json").write_text("{}\n", encoding="utf-8")
    (tmp_path / ".gitignore").write_text(".private/\nconfig/*.local.json\n", encoding="utf-8")

    subprocess.run(["git", "add", "README.md", ".gitignore"], cwd=tmp_path, check=True)

    # Untracked .private/ and config/*.local.json must not fail git ls-files scan.
    res_clean = _run_checker(
        repo_root,
        "--repo-root",
        str(tmp_path),
        "--config",
        str(repo_root / "config" / "public_boundary.json"),
    )
    assert res_clean.returncode == 0, res_clean.stderr
    assert "OK" in res_clean.stdout

    # Now force-track a forbidden file -> must fail.
    (tmp_path / "data" / "golden").mkdir(parents=True)
    (tmp_path / "data" / "golden" / "GAS-08.jsonl").write_text("{}\n", encoding="utf-8")
    subprocess.run(["git", "add", "data/golden/GAS-08.jsonl"], cwd=tmp_path, check=True)

    res_dirty = _run_checker(
        repo_root,
        "--repo-root",
        str(tmp_path),
        "--config",
        str(repo_root / "config" / "public_boundary.json"),
        "--json",
    )
    assert res_dirty.returncode == 1
    payload = json.loads(res_dirty.stdout)
    assert any(v["path"] == "data/golden/GAS-08.jsonl" for v in payload["violations"])


def test_missing_target_returns_exit_2(repo_root: Path, tmp_path: Path) -> None:
    res = _run_checker(
        repo_root,
        "--repo-root",
        str(tmp_path),
        "--config",
        str(repo_root / "config" / "public_boundary.json"),
        "--paths",
        "nonexistent.txt",
    )
    assert res.returncode == 2


def test_weird_filenames_do_not_bypass_term_scan_exclude_paths(
    repo_root: Path, tmp_path: Path
) -> None:
    """Trailing whitespace and literal backslashes must not hit exclude rules or misread files."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "test@localhost"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp_path, check=True)

    cfg = json.loads((repo_root / "config" / "public_boundary.json").read_text(encoding="utf-8"))
    term = cfg["forbidden_terms"][0]

    (tmp_path / "config").mkdir()
    (tmp_path / "docs").mkdir()

    # Exact excluded path -> must still be excluded.
    (tmp_path / "config" / "public_boundary.json").write_text(f"{term}\n", encoding="utf-8")
    # Lookalike with trailing space -> must NOT match exclude rule and must be scanned.
    trailing_space_name = "config/public_boundary.json "
    (tmp_path / trailing_space_name).write_text(f"{term}\n", encoding="utf-8")
    # Lookalike with literal backslash -> must NOT match exclude rule and must be scanned.
    backslash_name = "config\\public_boundary.json"
    (tmp_path / backslash_name).write_text(f"{term}\n", encoding="utf-8")
    # Non-excluded file with trailing space (when stripped path does not exist) -> must be scanned.
    docs_trailing = "docs/leak.md "
    (tmp_path / docs_trailing).write_text(f"clean\n{term}\n", encoding="utf-8")

    subprocess.run(
        [
            "git",
            "add",
            "config/public_boundary.json",
            trailing_space_name,
            backslash_name,
            docs_trailing,
        ],
        cwd=tmp_path,
        check=True,
    )

    res = _run_checker(
        repo_root,
        "--repo-root",
        str(tmp_path),
        "--config",
        str(repo_root / "config" / "public_boundary.json"),
        "--json",
    )
    assert res.returncode == 1
    payload = json.loads(res.stdout)
    term_violations = [v for v in payload["violations"] if v["kind"] == "forbidden_term"]
    flagged = {(v["path"], v["line"]) for v in term_violations}
    assert (trailing_space_name, 1) in flagged
    assert (backslash_name, 1) in flagged
    assert (docs_trailing, 2) in flagged
    assert all(v["path"] != "config/public_boundary.json" for v in term_violations)

    # Also verify explicit --paths mode does not normalize away lookalike filenames.
    res_explicit = _run_checker(
        repo_root,
        "--repo-root",
        str(tmp_path),
        "--config",
        str(repo_root / "config" / "public_boundary.json"),
        "--paths",
        ".",
        "--json",
    )
    assert res_explicit.returncode == 1
    explicit_payload = json.loads(res_explicit.stdout)
    explicit_flagged = {
        v["path"] for v in explicit_payload["violations"] if v["kind"] == "forbidden_term"
    }
    assert {trailing_space_name, backslash_name, docs_trailing}.issubset(explicit_flagged)
    assert "config/public_boundary.json" not in explicit_flagged
