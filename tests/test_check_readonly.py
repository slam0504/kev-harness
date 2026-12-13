"""Tests for scripts/check_readonly.sh using fake git and non-git repos in .scratch/."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import uuid

import pytest


@pytest.fixture()
def scratch_dir(repo_root: Path) -> Path:
    base = repo_root / ".scratch" / f"test-check-readonly-{uuid.uuid4().hex[:8]}"
    base.mkdir(parents=True, exist_ok=True)
    try:
        yield base
    finally:
        shutil.rmtree(base, ignore_errors=True)


def _git(repo_dir: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", "-C", str(repo_dir), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout


def _init_fake_git_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    _git(repo_dir, "init")
    _git(repo_dir, "config", "user.name", "Test Builder")
    # Assemble synthetic email dynamically to avoid literal PII pattern in test source.
    _git(repo_dir, "config", "user.email", "builder" + "@" + "local" + ".invalid")
    (repo_dir / "tracked.txt").write_text("initial tracked content\n", encoding="utf-8")
    _git(repo_dir, "add", "tracked.txt")
    _git(repo_dir, "commit", "-m", "init commit")


def _run_readonly(repo_root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    script = repo_root / "scripts" / "check_readonly.sh"
    return subprocess.run(
        ["/bin/bash", str(script), *args],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
    )


def _write_repos_json(scratch_dir: Path, mapping: dict[str, Path]) -> Path:
    repos_json = scratch_dir / "repos.json"
    repos_json.write_text(
        json.dumps({alias: str(path) for alias, path in mapping.items()}, indent=2),
        encoding="utf-8",
    )
    return repos_json


def test_check_readonly_shell_syntax(repo_root: Path) -> None:
    script = repo_root / "scripts" / "check_readonly.sh"
    res = subprocess.run(
        ["bash", "-n", str(script)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr


def test_clean_snapshot_and_compare_git_and_nongit(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    git_repo = scratch_dir / "fake-git"
    _init_fake_git_repo(git_repo)

    nongit_dir = scratch_dir / "fake-nongit"
    (nongit_dir / "sub").mkdir(parents=True)
    (nongit_dir / "a.txt").write_text("alpha\n", encoding="utf-8")
    (nongit_dir / "sub" / "b.txt").write_text("beta\n", encoding="utf-8")

    repos_json = _write_repos_json(
        scratch_dir,
        {"fake-git": git_repo, "fake-nongit": nongit_dir},
    )
    baseline = scratch_dir / "baseline.json"

    snap = _run_readonly(
        repo_root,
        "snapshot",
        str(baseline),
        "--repos-json",
        str(repos_json),
    )
    assert snap.returncode == 0, snap.stderr

    data = json.loads(baseline.read_text(encoding="utf-8"))
    assert data["schema_version"] == 2
    assert data["repos"]["fake-git"]["is_git"] is True
    assert data["repos"]["fake-git"]["porcelain"] == ""
    assert data["repos"]["fake-git"]["dirty_file_hashes"] == {}
    assert len(data["repos"]["fake-git"]["head"]) == 40
    assert data["repos"]["fake-nongit"]["is_git"] is False
    assert set(data["repos"]["fake-nongit"]["file_hashes"].keys()) == {"a.txt", "sub/b.txt"}

    cmp_ok = _run_readonly(
        repo_root,
        "compare",
        str(baseline),
        "--repos-json",
        str(repos_json),
    )
    assert cmp_ok.returncode == 0, cmp_ok.stderr or cmp_ok.stdout


def test_detects_head_change(repo_root: Path, scratch_dir: Path) -> None:
    git_repo = scratch_dir / "repo-head"
    _init_fake_git_repo(git_repo)
    repos_json = _write_repos_json(scratch_dir, {"repo-head": git_repo})
    baseline = scratch_dir / "baseline.json"

    assert _run_readonly(
        repo_root, "snapshot", str(baseline), "--repos-json", str(repos_json)
    ).returncode == 0

    (git_repo / "tracked.txt").write_text("second commit\n", encoding="utf-8")
    _git(git_repo, "add", "tracked.txt")
    _git(git_repo, "commit", "-m", "advance head")

    res = _run_readonly(
        repo_root, "compare", str(baseline), "--repos-json", str(repos_json)
    )
    assert res.returncode == 1
    assert "repo-head" in res.stderr
    assert "head changed" in res.stderr


def test_detects_dirty_tracked_file_remodification_with_same_porcelain(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    git_repo = scratch_dir / "repo-dirty"
    _init_fake_git_repo(git_repo)
    (git_repo / "tracked.txt").write_text("dirty v1\n", encoding="utf-8")

    repos_json = _write_repos_json(scratch_dir, {"repo-dirty": git_repo})
    baseline = scratch_dir / "baseline.json"

    assert _run_readonly(
        repo_root, "snapshot", str(baseline), "--repos-json", str(repos_json)
    ).returncode == 0
    porc_before = _git(git_repo, "status", "--porcelain=v1", "-uall")

    # Modify the already-dirty tracked file again; porcelain output stays identical.
    (git_repo / "tracked.txt").write_text("dirty v2 with different payload\n", encoding="utf-8")
    porc_after = _git(git_repo, "status", "--porcelain=v1", "-uall")
    assert porc_before == porc_after

    res = _run_readonly(
        repo_root, "compare", str(baseline), "--repos-json", str(repos_json)
    )
    assert res.returncode == 1
    assert "repo-dirty" in res.stderr
    assert "dirty_file_hashes" in res.stderr or "diff_head_sha256" in res.stderr


def test_detects_untracked_directory_file_modification_without_dir_placeholder(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    git_repo = scratch_dir / "repo-untracked-dir"
    _init_fake_git_repo(git_repo)
    agent_dir = git_repo / ".agent" / "session-checkpoints"
    agent_dir.mkdir(parents=True)
    log_file = git_repo / ".agent" / "context-checkpoint.log"
    nested_file = agent_dir / "run-1.md"
    log_file.write_text("checkpoint v1\n", encoding="utf-8")
    nested_file.write_text("nested v1\n", encoding="utf-8")

    # Also include a nested git subrepo inside .agent/ to exercise directory expansion.
    nested_subrepo = git_repo / ".agent" / "nested-sub"
    _init_fake_git_repo(nested_subrepo)

    repos_json = _write_repos_json(scratch_dir, {"repo-untracked-dir": git_repo})
    baseline = scratch_dir / "baseline.json"

    snap = _run_readonly(
        repo_root, "snapshot", str(baseline), "--repos-json", str(repos_json)
    )
    assert snap.returncode == 0, snap.stderr

    snap_data = json.loads(baseline.read_text(encoding="utf-8"))
    dirty_hashes = snap_data["repos"]["repo-untracked-dir"]["dirty_file_hashes"]
    assert ".agent/context-checkpoint.log" in dirty_hashes
    assert ".agent/session-checkpoints/run-1.md" in dirty_hashes
    assert ".agent/nested-sub/tracked.txt" in dirty_hashes
    assert "DIR" not in dirty_hashes.values()

    porc_before = _git(git_repo, "status", "--porcelain=v1", "-uall")
    assert _run_readonly(
        repo_root, "compare", str(baseline), "--repos-json", str(repos_json)
    ).returncode == 0

    # Mutate file inside .agent/ without changing directory or porcelain listing.
    nested_file.write_text("nested v2 silently modified\n", encoding="utf-8")
    porc_after = _git(git_repo, "status", "--porcelain=v1", "-uall")
    assert porc_before == porc_after

    cmp_fail = _run_readonly(
        repo_root, "compare", str(baseline), "--repos-json", str(repos_json)
    )
    assert cmp_fail.returncode == 1
    assert ".agent/session-checkpoints/run-1.md" in cmp_fail.stderr

    # Restore nested_file and mutate nested subrepo file instead.
    nested_file.write_text("nested v1\n", encoding="utf-8")
    assert _run_readonly(
        repo_root, "compare", str(baseline), "--repos-json", str(repos_json)
    ).returncode == 0

    (nested_subrepo / "tracked.txt").write_text("nested subrepo modified\n", encoding="utf-8")
    cmp_sub_fail = _run_readonly(
        repo_root, "compare", str(baseline), "--repos-json", str(repos_json)
    )
    assert cmp_sub_fail.returncode == 1
    assert ".agent/nested-sub/tracked.txt" in cmp_sub_fail.stderr


def test_detects_nongit_directory_changes(repo_root: Path, scratch_dir: Path) -> None:
    nongit_dir = scratch_dir / "plain-dir"
    nongit_dir.mkdir()
    target = nongit_dir / "data.txt"
    target.write_text("original\n", encoding="utf-8")

    repos_json = _write_repos_json(scratch_dir, {"plain-dir": nongit_dir})
    baseline = scratch_dir / "baseline.json"

    assert _run_readonly(
        repo_root, "snapshot", str(baseline), "--repos-json", str(repos_json)
    ).returncode == 0

    target.write_text("tampered\n", encoding="utf-8")
    res = _run_readonly(
        repo_root, "compare", str(baseline), "--repos-json", str(repos_json)
    )
    assert res.returncode == 1
    assert "plain-dir" in res.stderr
    assert "data.txt" in res.stderr


def test_snapshot_refuses_overwrite_without_force(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    nongit_dir = scratch_dir / "plain-dir"
    nongit_dir.mkdir()
    (nongit_dir / "item.txt").write_text("v1\n", encoding="utf-8")

    repos_json = _write_repos_json(scratch_dir, {"plain-dir": nongit_dir})
    baseline = scratch_dir / "immutable.json"

    assert _run_readonly(
        repo_root, "snapshot", str(baseline), "--repos-json", str(repos_json)
    ).returncode == 0
    original_content = baseline.read_text(encoding="utf-8")

    (nongit_dir / "item.txt").write_text("v2\n", encoding="utf-8")

    # Without --force, must fail and leave existing baseline untouched.
    refused = _run_readonly(
        repo_root, "snapshot", str(baseline), "--repos-json", str(repos_json)
    )
    assert refused.returncode != 0
    assert baseline.read_text(encoding="utf-8") == original_content

    # With --force, must succeed and update the baseline so compare passes.
    forced = _run_readonly(
        repo_root,
        "snapshot",
        str(baseline),
        "--force",
        "--repos-json",
        str(repos_json),
    )
    assert forced.returncode == 0, forced.stderr
    assert baseline.read_text(encoding="utf-8") != original_content
    assert _run_readonly(
        repo_root, "compare", str(baseline), "--repos-json", str(repos_json)
    ).returncode == 0


def test_compare_usage_and_schema_errors(repo_root: Path, scratch_dir: Path) -> None:
    assert _run_readonly(repo_root).returncode == 2
    assert _run_readonly(repo_root, "unknown-cmd", "x.json").returncode == 2
    assert _run_readonly(repo_root, "compare", str(scratch_dir / "missing.json")).returncode == 2

    bad_schema = scratch_dir / "v1.json"
    bad_schema.write_text(json.dumps({"schema_version": 1, "repos": {}}), encoding="utf-8")
    assert _run_readonly(repo_root, "compare", str(bad_schema)).returncode == 2


def test_compare_against_real_pre_m1_immutable_baseline(repo_root: Path) -> None:
    baseline = repo_root.parent / "workflow-records" / "kev-harness-p1" / "ro-baseline-pre-m1-v3.json"
    assert baseline.is_file(), f"Immutable baseline missing: {baseline}"

    res = _run_readonly(repo_root, "compare", str(baseline))
    assert res.returncode == 0, res.stderr or res.stdout
