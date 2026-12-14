"""Tests for scripts/check_readonly.sh using fake git and non-git repos in .scratch/."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import uuid

import pytest

from kevh import registry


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


def _run_readonly(
    repo_root: Path,
    *args: str,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    script = repo_root / "scripts" / "check_readonly.sh"
    run_env = os.environ.copy()
    if env is not None:
        if "KEVH_REPO_ROOT" in env:
            # Isolate synthetic KEVH_REPO_ROOT workspaces from ambient KEVH_ROOT_* overrides.
            for key in list(run_env.keys()):
                if key.startswith("KEVH_ROOT_"):
                    del run_env[key]
        run_env.update(env)
    return subprocess.run(
        ["/bin/bash", str(script), *args],
        cwd=str(repo_root),
        env=run_env,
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


ALLOWLIST_ARG = "ai-harness/skills/review-pr.md"


def _check_wiring_gate_and_review_pr_diff(repo_root: Path) -> tuple[bool, bool]:
    """Return (gate_allowed, review_pr_differs_from_head)."""
    scripts_dir = str(repo_root / "scripts")
    added = scripts_dir not in sys.path
    if added:
        sys.path.insert(0, scripts_dir)
    try:
        from spec_checks.gas_review_pr import verify_wiring_gate
    finally:
        if added and scripts_dir in sys.path:
            sys.path.remove(scripts_dir)

    gate = verify_wiring_gate(repo_root=repo_root)
    gate_allowed = gate.get("allowed") is True

    ai_harness_root = registry.resolve_root("ai-harness", repo_root=repo_root)
    review_pr_path = ai_harness_root / "skills" / "review-pr.md"
    head_proc = subprocess.run(
        ["git", "-C", str(ai_harness_root), "show", "HEAD:skills/review-pr.md"],
        capture_output=True,
        check=False,
    )
    review_pr_modified = (
        head_proc.returncode == 0
        and review_pr_path.is_file()
        and review_pr_path.read_bytes() != head_proc.stdout
    )
    return gate_allowed, review_pr_modified


def test_compare_against_real_pre_m1_immutable_baseline(repo_root: Path) -> None:
    from kevh import overlay

    if not overlay.is_private_mode(repo_root):
        pytest.skip("private-only: requires external workflow-records baseline")

    baseline = repo_root.parent / "workflow-records" / "kev-harness-p1" / "ro-baseline-pre-m1-v3.json"
    assert baseline.is_file(), f"Immutable baseline missing: {baseline}"

    gate_allowed, review_pr_modified = _check_wiring_gate_and_review_pr_diff(repo_root)
    if gate_allowed and review_pr_modified:
        res_allowed = _run_readonly(
            repo_root, "compare", str(baseline), "--allow", ALLOWLIST_ARG
        )
        assert res_allowed.returncode == 0, res_allowed.stderr or res_allowed.stdout

        res_strict = _run_readonly(repo_root, "compare", str(baseline))
        assert res_strict.returncode == 1, res_strict.stderr or res_strict.stdout
        diff_lines = [
            line for line in res_strict.stderr.splitlines() if line.startswith("[DIFF]")
        ]
        assert diff_lines, res_strict.stderr
        assert all(line.startswith("[DIFF] ai-harness:") for line in diff_lines), diff_lines
        assert "skills/review-pr.md" in res_strict.stderr
        other_aliases = sorted(
            a
            for a in registry.load_roots(repo_root=repo_root)
            if a not in ("ai-harness", "spike06", "workflow-l0-integ", "workflow-l0-p3")
        )
        for other_alias in other_aliases:
            assert not any(other_alias in line for line in diff_lines), diff_lines
    else:
        res = _run_readonly(repo_root, "compare", str(baseline))
        assert res.returncode == 0, res.stderr or res.stdout


def _init_four_repo_fixture(
    repo_root: Path,
    scratch_dir: Path,
    *,
    include_review_pr_in_head: bool = True,
) -> tuple[dict[str, Path], Path, Path]:
    repos: dict[str, Path] = {}
    for alias in ("ai-harness", "private-modules", "rag-harness", "workflow"):
        rdir = scratch_dir / alias
        _init_fake_git_repo(rdir)
        repos[alias] = rdir

    ai_repo = repos["ai-harness"]
    (ai_repo / "other.txt").write_text("other tracked content\n", encoding="utf-8")
    _git(ai_repo, "add", "other.txt")
    if include_review_pr_in_head:
        (ai_repo / "skills").mkdir(parents=True, exist_ok=True)
        (ai_repo / "skills" / "review-pr.md").write_text("# review-pr v1\n", encoding="utf-8")
        _git(ai_repo, "add", "skills/review-pr.md")
    _git(ai_repo, "commit", "-m", "add fixture files")

    # Mirror real baseline where ai-harness has pre-existing untracked .agent/ files.
    agent_dir = ai_repo / ".agent"
    agent_dir.mkdir(parents=True, exist_ok=True)
    (agent_dir / "checkpoint.log").write_text("checkpoint baseline\n", encoding="utf-8")

    repos_json = _write_repos_json(scratch_dir, repos)
    baseline = scratch_dir / "four-repos-baseline.json"
    snap = _run_readonly(
        repo_root, "snapshot", str(baseline), "--repos-json", str(repos_json)
    )
    assert snap.returncode == 0, snap.stderr
    return repos, repos_json, baseline


def test_allowlist_cli_validation_and_rejection(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    repos, repos_json, baseline = _init_four_repo_fixture(repo_root, scratch_dir)

    # snapshot must reject --allow in both space and '=' forms.
    snap_out = scratch_dir / "snap-reject.json"
    for allow_flags in (["--allow", ALLOWLIST_ARG], [f"--allow={ALLOWLIST_ARG}"]):
        res = _run_readonly(
            repo_root,
            "snapshot",
            str(snap_out),
            "--repos-json",
            str(repos_json),
            *allow_flags,
        )
        assert res.returncode == 2
        assert "[ERROR]" in res.stderr
        assert not snap_out.exists()

    # Missing or empty --allow value -> exit 2.
    res_missing = _run_readonly(
        repo_root, "compare", str(baseline), "--repos-json", str(repos_json), "--allow"
    )
    assert res_missing.returncode == 2
    assert "[ERROR]" in res_missing.stderr

    res_empty = _run_readonly(
        repo_root, "compare", str(baseline), "--repos-json", str(repos_json), "--allow="
    )
    assert res_empty.returncode == 2
    assert "[ERROR]" in res_empty.stderr

    # Disallowed paths: other files, other repos, traversal, absolute paths, wildcards.
    disallowed_paths = [
        "ai-harness/skills/other.md",
        "ai-harness/README.md",
        "private-modules/README.md",
        "workflow/README.md",
        "rag-harness/README.md",
        "ai-harness/skills/../skills/review-pr.md",
        "../ai-harness/skills/review-pr.md",
        "./ai-harness/skills/review-pr.md",
        "skills/review-pr.md",
        "/tmp/ai-harness/skills/review-pr.md",
        "ai-harness/skills/*.md",
        "ai-harness/*",
    ]
    for bad_path in disallowed_paths:
        res_space = _run_readonly(
            repo_root,
            "compare",
            str(baseline),
            "--repos-json",
            str(repos_json),
            "--allow",
            bad_path,
        )
        assert res_space.returncode == 2, f"expected exit 2 for {bad_path!r}"
        assert "[ERROR]" in res_space.stderr

        res_eq = _run_readonly(
            repo_root,
            "compare",
            str(baseline),
            "--repos-json",
            str(repos_json),
            f"--allow={bad_path}",
        )
        assert res_eq.returncode == 2, f"expected exit 2 for --allow={bad_path!r}"
        assert "[ERROR]" in res_eq.stderr

    # Duplicate --allow must be rejected even when both specify the exact allowed path.
    for dup_flags in (
        ["--allow", ALLOWLIST_ARG, "--allow", ALLOWLIST_ARG],
        [f"--allow={ALLOWLIST_ARG}", "--allow", ALLOWLIST_ARG],
        ["--allow", ALLOWLIST_ARG, "--allow", "ai-harness/README.md"],
    ):
        res_dup = _run_readonly(
            repo_root,
            "compare",
            str(baseline),
            "--repos-json",
            str(repos_json),
            *dup_flags,
        )
        assert res_dup.returncode == 2
        assert "[ERROR]" in res_dup.stderr

    # Missing ai-harness repo in comparison target must return exit 2.
    no_ai_dir = scratch_dir / "no-ai-only"
    no_ai_dir.mkdir(parents=True, exist_ok=True)
    no_ai_repos_json = _write_repos_json(
        no_ai_dir,
        {"private-modules": repos["private-modules"]},
    )
    no_ai_baseline = scratch_dir / "no-ai-baseline.json"
    assert (
        _run_readonly(
            repo_root, "snapshot", str(no_ai_baseline), "--repos-json", str(no_ai_repos_json)
        ).returncode
        == 0
    )
    res_no_ai = _run_readonly(
        repo_root,
        "compare",
        str(no_ai_baseline),
        "--repos-json",
        str(no_ai_repos_json),
        "--allow",
        ALLOWLIST_ARG,
    )
    assert res_no_ai.returncode == 2
    assert "[ERROR]" in res_no_ai.stderr

    # Also exit 2 when baseline has ai-harness but target repos-json omits it.
    res_missing_in_target = _run_readonly(
        repo_root,
        "compare",
        str(baseline),
        "--repos-json",
        str(no_ai_repos_json),
        "--allow",
        ALLOWLIST_ARG,
    )
    assert res_missing_in_target.returncode == 2
    assert "[ERROR]" in res_missing_in_target.stderr


def test_default_mode_rejects_review_pr_modification(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    repos, repos_json, baseline = _init_four_repo_fixture(repo_root, scratch_dir)
    review_pr = repos["ai-harness"] / "skills" / "review-pr.md"
    review_pr.write_text("# review-pr v2 shadow bypass\n", encoding="utf-8")

    # Without --allow, strict readonly mode must fail (exit 1).
    res = _run_readonly(
        repo_root, "compare", str(baseline), "--repos-json", str(repos_json)
    )
    assert res.returncode == 1
    assert "ai-harness" in res.stderr


def test_allowlist_git_permits_unmodified_unstaged_and_staged_review_pr(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    repos, repos_json, baseline = _init_four_repo_fixture(repo_root, scratch_dir)
    ai_repo = repos["ai-harness"]
    review_pr = ai_repo / "skills" / "review-pr.md"

    # 1. Unmodified passes with both --allow <path> and --allow=<path>.
    res_clean = _run_readonly(
        repo_root,
        "compare",
        str(baseline),
        "--repos-json",
        str(repos_json),
        "--allow",
        ALLOWLIST_ARG,
    )
    assert res_clean.returncode == 0, res_clean.stderr
    assert f"allowlist: {ALLOWLIST_ARG}" in res_clean.stdout

    res_clean_eq = _run_readonly(
        repo_root,
        "compare",
        str(baseline),
        "--repos-json",
        str(repos_json),
        f"--allow={ALLOWLIST_ARG}",
    )
    assert res_clean_eq.returncode == 0, res_clean_eq.stderr
    assert f"allowlist: {ALLOWLIST_ARG}" in res_clean_eq.stdout

    # 2. Unstaged modification (' M') passes in allowlist mode.
    review_pr.write_text("# review-pr v2 unstaged\n", encoding="utf-8")
    res_unstaged = _run_readonly(
        repo_root,
        "compare",
        str(baseline),
        "--repos-json",
        str(repos_json),
        "--allow",
        ALLOWLIST_ARG,
    )
    assert res_unstaged.returncode == 0, res_unstaged.stderr
    assert f"allowlist: {ALLOWLIST_ARG}" in res_unstaged.stdout

    # 3. Staged modification ('M ') passes in allowlist mode.
    _git(ai_repo, "add", "skills/review-pr.md")
    res_staged = _run_readonly(
        repo_root,
        "compare",
        str(baseline),
        "--repos-json",
        str(repos_json),
        "--allow",
        ALLOWLIST_ARG,
    )
    assert res_staged.returncode == 0, res_staged.stderr

    # 4. Staged + further unstaged modification ('MM') passes in allowlist mode.
    review_pr.write_text("# review-pr v3 staged and modified\n", encoding="utf-8")
    res_mm = _run_readonly(
        repo_root,
        "compare",
        str(baseline),
        "--repos-json",
        str(repos_json),
        "--allow",
        ALLOWLIST_ARG,
    )
    assert res_mm.returncode == 0, res_mm.stderr

    # 5. Staged modification + worktree reverted to HEAD ('MM' with empty diff HEAD) passes.
    review_pr.write_text("# review-pr v1\n", encoding="utf-8")
    res_mm_reverted = _run_readonly(
        repo_root,
        "compare",
        str(baseline),
        "--repos-json",
        str(repos_json),
        "--allow",
        ALLOWLIST_ARG,
    )
    assert res_mm_reverted.returncode == 0, res_mm_reverted.stderr


def test_allowlist_git_rejects_other_file_changes_and_additions_in_ai_harness(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    repos, repos_json, baseline = _init_four_repo_fixture(repo_root, scratch_dir)
    ai_repo = repos["ai-harness"]
    review_pr = ai_repo / "skills" / "review-pr.md"
    review_pr.write_text("# review-pr allowed edit\n", encoding="utf-8")

    # Sanity: valid allowed edit passes first.
    assert (
        _run_readonly(
            repo_root,
            "compare",
            str(baseline),
            "--repos-json",
            str(repos_json),
            "--allow",
            ALLOWLIST_ARG,
        ).returncode
        == 0
    )

    # Modify another tracked file -> must fail (exit 1).
    other = ai_repo / "other.txt"
    other.write_text("tampered other file\n", encoding="utf-8")
    res_other = _run_readonly(
        repo_root,
        "compare",
        str(baseline),
        "--repos-json",
        str(repos_json),
        "--allow",
        ALLOWLIST_ARG,
    )
    assert res_other.returncode == 1
    assert "ai-harness" in res_other.stderr
    other.write_text("other tracked content\n", encoding="utf-8")

    # Modify existing baseline untracked file (.agent/checkpoint.log) -> must fail (exit 1).
    checkpoint = ai_repo / ".agent" / "checkpoint.log"
    checkpoint.write_text("tampered checkpoint\n", encoding="utf-8")
    res_untracked_mod = _run_readonly(
        repo_root,
        "compare",
        str(baseline),
        "--repos-json",
        str(repos_json),
        "--allow",
        ALLOWLIST_ARG,
    )
    assert res_untracked_mod.returncode == 1
    assert ".agent/checkpoint.log" in res_untracked_mod.stderr
    checkpoint.write_text("checkpoint baseline\n", encoding="utf-8")

    # Add a brand new untracked file -> must fail (exit 1).
    extra = ai_repo / "skills" / "extra.md"
    extra.write_text("unexpected new file\n", encoding="utf-8")
    res_new = _run_readonly(
        repo_root,
        "compare",
        str(baseline),
        "--repos-json",
        str(repos_json),
        "--allow",
        ALLOWLIST_ARG,
    )
    assert res_new.returncode == 1
    assert "ai-harness" in res_new.stderr
    extra.unlink()


def test_allowlist_git_rejects_delete_symlink_dir_rename_and_head_advance(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    repos, repos_json, baseline = _init_four_repo_fixture(repo_root, scratch_dir)
    ai_repo = repos["ai-harness"]
    review_pr = ai_repo / "skills" / "review-pr.md"

    # 1. Deleting review-pr.md must fail (exit 1).
    review_pr.unlink()
    res_del = _run_readonly(
        repo_root,
        "compare",
        str(baseline),
        "--repos-json",
        str(repos_json),
        "--allow",
        ALLOWLIST_ARG,
    )
    assert res_del.returncode == 1
    assert "ai-harness" in res_del.stderr

    # 2. Replacing review-pr.md with a symlink must fail (exit 1).
    target = ai_repo / "other.txt"
    review_pr.symlink_to(target)
    res_symlink = _run_readonly(
        repo_root,
        "compare",
        str(baseline),
        "--repos-json",
        str(repos_json),
        "--allow",
        ALLOWLIST_ARG,
    )
    assert res_symlink.returncode == 1
    assert "ai-harness" in res_symlink.stderr
    review_pr.unlink()

    # 3. Replacing review-pr.md with a directory must fail (exit 1).
    review_pr.mkdir()
    (review_pr / "nested.md").write_text("sneaky\n", encoding="utf-8")
    res_dir = _run_readonly(
        repo_root,
        "compare",
        str(baseline),
        "--repos-json",
        str(repos_json),
        "--allow",
        ALLOWLIST_ARG,
    )
    assert res_dir.returncode == 1
    assert "ai-harness" in res_dir.stderr
    shutil.rmtree(review_pr)

    # Restore regular file from HEAD.
    _git(ai_repo, "checkout", "--", "skills/review-pr.md")

    # 4. Staged deletion + recreated file ('D ' + '??') must fail (exit 1).
    _git(ai_repo, "rm", "--cached", "skills/review-pr.md")
    res_rm_cached = _run_readonly(
        repo_root,
        "compare",
        str(baseline),
        "--repos-json",
        str(repos_json),
        "--allow",
        ALLOWLIST_ARG,
    )
    assert res_rm_cached.returncode == 1
    assert "ai-harness" in res_rm_cached.stderr
    _git(ai_repo, "reset", "HEAD", "--", "skills/review-pr.md")

    # 5. Renaming review-pr.md to another path must fail (exit 1).
    _git(ai_repo, "mv", "skills/review-pr.md", "skills/renamed.md")
    res_rename = _run_readonly(
        repo_root,
        "compare",
        str(baseline),
        "--repos-json",
        str(repos_json),
        "--allow",
        ALLOWLIST_ARG,
    )
    assert res_rename.returncode == 1
    assert "ai-harness" in res_rename.stderr
    _git(ai_repo, "reset", "--hard", "HEAD")

    # 5b. Renaming another file onto review-pr.md must fail (exit 1).
    _git(ai_repo, "mv", "-f", "other.txt", "skills/review-pr.md")
    res_rename_onto = _run_readonly(
        repo_root,
        "compare",
        str(baseline),
        "--repos-json",
        str(repos_json),
        "--allow",
        ALLOWLIST_ARG,
    )
    assert res_rename_onto.returncode == 1
    assert "ai-harness" in res_rename_onto.stderr
    _git(ai_repo, "reset", "--hard", "HEAD")

    # 6. Advancing HEAD with a commit on review-pr.md must fail (exit 1).
    review_pr.write_text("# review-pr committed\n", encoding="utf-8")
    _git(ai_repo, "add", "skills/review-pr.md")
    _git(ai_repo, "commit", "-m", "advance ai-harness head")
    res_head = _run_readonly(
        repo_root,
        "compare",
        str(baseline),
        "--repos-json",
        str(repos_json),
        "--allow",
        ALLOWLIST_ARG,
    )
    assert res_head.returncode == 1
    assert "head changed" in res_head.stderr


def test_allowlist_git_rejects_newly_added_untracked_review_pr(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    repos, repos_json, baseline = _init_four_repo_fixture(
        repo_root, scratch_dir, include_review_pr_in_head=False
    )
    ai_repo = repos["ai-harness"]
    review_pr = ai_repo / "skills" / "review-pr.md"
    review_pr.parent.mkdir(parents=True, exist_ok=True)
    review_pr.write_text("# brand new untracked review-pr\n", encoding="utf-8")

    # Untracked ('??') must fail (exit 1).
    res_untracked = _run_readonly(
        repo_root,
        "compare",
        str(baseline),
        "--repos-json",
        str(repos_json),
        "--allow",
        ALLOWLIST_ARG,
    )
    assert res_untracked.returncode == 1
    assert "ai-harness" in res_untracked.stderr

    # Newly staged ('A ') must also fail (exit 1).
    _git(ai_repo, "add", "skills/review-pr.md")
    res_added = _run_readonly(
        repo_root,
        "compare",
        str(baseline),
        "--repos-json",
        str(repos_json),
        "--allow",
        ALLOWLIST_ARG,
    )
    assert res_added.returncode == 1
    assert "ai-harness" in res_added.stderr


def test_allowlist_enforces_strict_readonly_on_other_three_repos(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    repos, repos_json, baseline = _init_four_repo_fixture(repo_root, scratch_dir)
    # Validly modify ai-harness/skills/review-pr.md first.
    (repos["ai-harness"] / "skills" / "review-pr.md").write_text(
        "# review-pr allowed change\n", encoding="utf-8"
    )

    for alias in ("private-modules", "rag-harness", "workflow"):
        rdir = repos[alias]
        tracked = rdir / "tracked.txt"
        original = tracked.read_text(encoding="utf-8")

        # Modification fails.
        tracked.write_text("tampered\n", encoding="utf-8")
        res_mod = _run_readonly(
            repo_root,
            "compare",
            str(baseline),
            "--repos-json",
            str(repos_json),
            "--allow",
            ALLOWLIST_ARG,
        )
        assert res_mod.returncode == 1
        assert alias in res_mod.stderr
        tracked.write_text(original, encoding="utf-8")

        # Addition fails.
        added = rdir / "intruder.txt"
        added.write_text("new\n", encoding="utf-8")
        res_add = _run_readonly(
            repo_root,
            "compare",
            str(baseline),
            "--repos-json",
            str(repos_json),
            "--allow",
            ALLOWLIST_ARG,
        )
        assert res_add.returncode == 1
        assert alias in res_add.stderr
        added.unlink()

        # Deletion fails.
        tracked.unlink()
        res_del = _run_readonly(
            repo_root,
            "compare",
            str(baseline),
            "--repos-json",
            str(repos_json),
            "--allow",
            ALLOWLIST_ARG,
        )
        assert res_del.returncode == 1
        assert alias in res_del.stderr
        tracked.write_text(original, encoding="utf-8")


def test_allowlist_nongit_ai_harness_directory(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    ai_dir = scratch_dir / "ai-harness-nongit"
    (ai_dir / "skills").mkdir(parents=True)
    review_pr = ai_dir / "skills" / "review-pr.md"
    other = ai_dir / "other.txt"
    review_pr.write_text("# nongit v1\n", encoding="utf-8")
    other.write_text("keep untouched\n", encoding="utf-8")

    wf_dir = scratch_dir / "workflow-nongit"
    wf_dir.mkdir(parents=True)
    (wf_dir / "wf.txt").write_text("wf v1\n", encoding="utf-8")

    repos_json = _write_repos_json(
        scratch_dir, {"ai-harness": ai_dir, "workflow": wf_dir}
    )
    baseline = scratch_dir / "nongit-baseline.json"
    assert (
        _run_readonly(
            repo_root, "snapshot", str(baseline), "--repos-json", str(repos_json)
        ).returncode
        == 0
    )

    # Modifying existing skills/review-pr.md passes in allowlist mode, fails in default mode.
    review_pr.write_text("# nongit v2\n", encoding="utf-8")
    res_default = _run_readonly(
        repo_root, "compare", str(baseline), "--repos-json", str(repos_json)
    )
    assert res_default.returncode == 1

    res_allow = _run_readonly(
        repo_root,
        "compare",
        str(baseline),
        "--repos-json",
        str(repos_json),
        "--allow",
        ALLOWLIST_ARG,
    )
    assert res_allow.returncode == 0, res_allow.stderr
    assert f"allowlist: {ALLOWLIST_ARG}" in res_allow.stdout

    # Modifying another file fails.
    other.write_text("tampered\n", encoding="utf-8")
    assert (
        _run_readonly(
            repo_root,
            "compare",
            str(baseline),
            "--repos-json",
            str(repos_json),
            "--allow",
            ALLOWLIST_ARG,
        ).returncode
        == 1
    )
    other.write_text("keep untouched\n", encoding="utf-8")

    # Adding another file in non-git ai-harness fails.
    extra_nongit = ai_dir / "extra.txt"
    extra_nongit.write_text("unexpected\n", encoding="utf-8")
    assert (
        _run_readonly(
            repo_root,
            "compare",
            str(baseline),
            "--repos-json",
            str(repos_json),
            "--allow",
            ALLOWLIST_ARG,
        ).returncode
        == 1
    )
    extra_nongit.unlink()

    # Deleting skills/review-pr.md fails.
    review_pr.unlink()
    assert (
        _run_readonly(
            repo_root,
            "compare",
            str(baseline),
            "--repos-json",
            str(repos_json),
            "--allow",
            ALLOWLIST_ARG,
        ).returncode
        == 1
    )

    # Replacing skills/review-pr.md with symlink fails.
    review_pr.symlink_to(other)
    assert (
        _run_readonly(
            repo_root,
            "compare",
            str(baseline),
            "--repos-json",
            str(repos_json),
            "--allow",
            ALLOWLIST_ARG,
        ).returncode
        == 1
    )
    review_pr.unlink()

    # Baseline without skills/review-pr.md -> newly adding it must fail (exit 1).
    baseline_no_file = scratch_dir / "nongit-no-file-baseline.json"
    assert (
        _run_readonly(
            repo_root, "snapshot", str(baseline_no_file), "--repos-json", str(repos_json)
        ).returncode
        == 0
    )
    review_pr.write_text("# newly created\n", encoding="utf-8")
    assert (
        _run_readonly(
            repo_root,
            "compare",
            str(baseline_no_file),
            "--repos-json",
            str(repos_json),
            "--allow",
            ALLOWLIST_ARG,
        ).returncode
        == 1
    )


def _create_synthetic_kevh_repo(base: Path) -> Path:
    syn_repo = base / "kev-harness"
    (syn_repo / "config").mkdir(parents=True, exist_ok=True)
    (syn_repo / "pyproject.toml").write_text('[project]\nname = "kevh"\n', encoding="utf-8")
    return syn_repo


def test_dynamic_roots_derivation_dedup_overlay_and_nongit_exclusion(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    syn_repo = _create_synthetic_kevh_repo(scratch_dir / "ws")
    wf_dir = scratch_dir / "ws" / "workflow"
    rag_dir = scratch_dir / "ws" / "rag-harness"
    priv_ext = scratch_dir / "ws" / "private-ext"
    nongit_dir = scratch_dir / "ws" / "nongit-subdir"
    _init_fake_git_repo(wf_dir)
    _init_fake_git_repo(rag_dir)
    _init_fake_git_repo(priv_ext)
    nongit_dir.mkdir(parents=True, exist_ok=True)
    (nongit_dir / "note.txt").write_text("not a git root\n", encoding="utf-8")

    (syn_repo / "config" / "roots.json").write_text(
        json.dumps(
            {
                "workflow": "../workflow",
                "workflow-l0-integ": "../workflow",
                "rag-harness": "../rag-harness",
                "spike06": "../nongit-subdir",
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    priv_dir = scratch_dir / "priv_overlay"
    (priv_dir / "config").mkdir(parents=True, exist_ok=True)
    (priv_dir / "config" / "roots.local.json").write_text(
        json.dumps({"private-ext": "../private-ext"}, indent=2),
        encoding="utf-8",
    )

    priv_env = {"KEVH_REPO_ROOT": str(syn_repo), "KEV_HARNESS_PRIVATE_DIR": str(priv_dir)}
    snap_priv = scratch_dir / "snap-priv.json"
    res_snap = _run_readonly(repo_root, "snapshot", str(snap_priv), env=priv_env)
    assert res_snap.returncode == 0, res_snap.stderr

    data = json.loads(snap_priv.read_text(encoding="utf-8"))
    # Deduplicates workflow-l0-integ -> workflow, excludes non-git spike06, includes private overlay alias.
    assert sorted(data["repos"].keys()) == ["private-ext", "rag-harness", "workflow"]

    res_cmp = _run_readonly(repo_root, "compare", str(snap_priv), env=priv_env)
    assert res_cmp.returncode == 0, res_cmp.stderr


def test_public_mode_skips_private_and_missing_optional_repos_cleanly(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    syn_repo = _create_synthetic_kevh_repo(scratch_dir / "pub_ws")
    wf_dir = scratch_dir / "pub_ws" / "workflow"
    _init_fake_git_repo(wf_dir)

    (syn_repo / "config" / "roots.json").write_text(
        json.dumps(
            {
                "workflow": "../workflow",
                "rag-harness": "../missing-rag-harness",
                "ai-harness": "../missing-ai-harness",
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    # Even if a local overlay exists, --public must ignore it.
    (syn_repo / "config" / "roots.local.json").write_text(
        json.dumps({"ai-agent-loop": "../missing-loop"}, indent=2),
        encoding="utf-8",
    )

    pub_env = {"KEVH_REPO_ROOT": str(syn_repo), "KEV_HARNESS_PRIVATE_DIR": ""}
    snap_pub = scratch_dir / "snap-pub.json"
    res_snap = _run_readonly(repo_root, "snapshot", str(snap_pub), "--public", env=pub_env)
    assert res_snap.returncode == 0, res_snap.stderr
    assert "[SKIP] private-only:" in res_snap.stdout
    assert "[SKIP] optional external public repo 'rag-harness'" in res_snap.stdout

    data = json.loads(snap_pub.read_text(encoding="utf-8"))
    assert data["public_mode"] is True
    assert list(data["repos"].keys()) == ["workflow"]

    res_cmp_ok = _run_readonly(repo_root, "compare", str(snap_pub), "--public", env=pub_env)
    assert res_cmp_ok.returncode == 0, res_cmp_ok.stderr

    # Mutating an existing public external repo must still fail compare --public.
    (wf_dir / "tracked.txt").write_text("tampered in public mode\n", encoding="utf-8")
    res_cmp_fail = _run_readonly(repo_root, "compare", str(snap_pub), "--public", env=pub_env)
    assert res_cmp_fail.returncode == 1
    assert "workflow" in res_cmp_fail.stderr

    # Clean public environment with zero external repos present must succeed with 0 repos.
    empty_ws = _create_synthetic_kevh_repo(scratch_dir / "empty_pub_ws")
    (empty_ws / "config" / "roots.json").write_text(
        json.dumps({"workflow": "../missing-workflow", "rag-harness": "../missing-rag"}),
        encoding="utf-8",
    )
    empty_env = {"KEVH_REPO_ROOT": str(empty_ws), "KEV_HARNESS_PRIVATE_DIR": ""}
    empty_snap = scratch_dir / "empty-pub.json"
    res_empty_snap = _run_readonly(
        repo_root, "snapshot", str(empty_snap), "--public", env=empty_env
    )
    assert res_empty_snap.returncode == 0, res_empty_snap.stderr
    assert "[SKIP] No optional external public git repos present" in res_empty_snap.stdout
    assert json.loads(empty_snap.read_text(encoding="utf-8"))["repos"] == {}

    res_empty_cmp = _run_readonly(
        repo_root, "compare", str(empty_snap), "--public", env=empty_env
    )
    assert res_empty_cmp.returncode == 0, res_empty_cmp.stderr
    assert "0 external repo(s) verified" in res_empty_cmp.stdout

    # --public + --allow must fail closed (exit 2).
    res_allow_pub = _run_readonly(
        repo_root,
        "compare",
        str(snap_pub),
        "--public",
        "--allow",
        ALLOWLIST_ARG,
        env=pub_env,
    )
    assert res_allow_pub.returncode == 2
    assert "[ERROR]" in res_allow_pub.stderr

    # Non-public mode must remain fail-closed when configured repos are missing.
    res_nonpub_fail = _run_readonly(
        repo_root,
        "snapshot",
        str(scratch_dir / "nonpub-fail.json"),
        env=empty_env,
    )
    assert res_nonpub_fail.returncode == 1
    assert "[ERROR]" in res_nonpub_fail.stderr
