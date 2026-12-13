"""Tests for kevh node registry, thresholds, roots, and shell helper library."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from kevh import (
    find_repo_root,
    l0_nodes,
    l1_nodes,
    l2_nodes,
    load_nodes,
    load_roots,
    load_thresholds,
    node_by_id,
    resolve_root,
    tier_of,
)

EXPECTED_L1_IDS = {
    "WF-01",
    "WF-03",
    "WF-08",
    "WF-12",
    "WF-15",
    "AH-04",
    "AH-05",
    "AH-06",
    "AH-07",
    "GAS-08",
    "GAS-09",
}
EXPECTED_L2_IDS = {"WF-09", "AH-10"}
EXPECTED_ROOT_ALIASES = {
    "spike06",
    "workflow",
    "workflow-l0-integ",
    "workflow-l0-p3",
    "rag-harness",
    "ai-harness",
    "gas-modules-private",
}
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")


def test_node_tier_counts_and_exact_sets() -> None:
    all_nodes = load_nodes()
    l0 = l0_nodes(all_nodes)
    l1 = l1_nodes(all_nodes)
    l2 = l2_nodes(all_nodes)

    assert len(all_nodes) == 34
    assert len(l0) == 21
    assert len(l1) == 11
    assert len(l2) == 2

    l1_ids = {n["id"] for n in l1}
    l2_ids = {n["id"] for n in l2}
    l0_ids = {n["id"] for n in l0}

    assert l1_ids == EXPECTED_L1_IDS
    assert l2_ids == EXPECTED_L2_IDS
    assert l0_ids.isdisjoint(l1_ids)
    assert l0_ids.isdisjoint(l2_ids)
    assert l1_ids.isdisjoint(l2_ids)


def test_tier_of_and_node_by_id() -> None:
    assert tier_of("WF-01") == "L1"
    assert tier_of("WF-02") == "L0"
    assert tier_of("WF-09") == "L2"
    assert tier_of("AH-10") == "L2"
    assert tier_of("UNKNOWN-99") is None

    ah05 = node_by_id("AH-05")
    assert ah05 is not None
    assert ah05["primitive"] == "score"
    assert ah05["threshold"] == 0.75
    assert node_by_id("UNKNOWN-99") is None


def test_nodes_have_valid_source_sha256_matching_routing_matrix(repo_root: Path) -> None:
    raw = json.loads((repo_root / "config" / "nodes.json").read_text(encoding="utf-8"))
    assert raw["schema_version"] == 1
    assert raw["source_ref"] == "@spike06/data/routing_matrix.json"
    assert HEX64_RE.match(raw["source_sha256"])

    spike06_root = resolve_root("spike06", repo_root=repo_root)
    matrix_path = spike06_root / "data" / "routing_matrix.json"
    assert matrix_path.is_file()
    expected_sha = hashlib.sha256(matrix_path.read_bytes()).hexdigest()
    assert raw["source_sha256"] == expected_sha

    for node in raw["nodes"]:
        assert HEX64_RE.match(node["source_sha256"])
        assert node["source_sha256"] == expected_sha
        assert node["tier"] in {"L0", "L1", "L2"}
        assert node["primitive"] in {
            "choice",
            "noul",
            "score",
            "deterministic_code",
            "cot_llm",
        }


def test_thresholds_match_contract() -> None:
    thresholds = load_thresholds()
    assert thresholds["ece_max"] == 0.05
    assert thresholds["abstain_rate_max"] == 0.35
    assert thresholds["abstain_threshold_range"] == [0.75, 0.85]


def test_roots_have_no_users_prefix_and_resolve(
    repo_root: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    roots_file = repo_root / "config" / "roots.json"
    raw_text = roots_file.read_text(encoding="utf-8")
    users_prefix = "/" + "Users/"
    assert users_prefix not in raw_text

    roots = load_roots(roots_file)
    assert len(roots) == 7
    assert set(roots.keys()) == EXPECTED_ROOT_ALIASES
    for alias, rel_path in roots.items():
        assert not os.path.isabs(rel_path)
        assert not rel_path.startswith("/")
        resolved = resolve_root(alias, repo_root=repo_root)
        assert resolved.is_dir(), f"Expected directory for {alias}: {resolved}"

    # Merged into workflow/main (c32019f); legacy aliases resolve to ../workflow.
    workflow_dir = resolve_root("workflow", repo_root=repo_root)
    assert roots["workflow-l0-integ"] == "../workflow"
    assert roots["workflow-l0-p3"] == "../workflow"
    assert resolve_root("workflow-l0-integ", repo_root=repo_root) == workflow_dir
    assert resolve_root("workflow-l0-p3", repo_root=repo_root) == workflow_dir

    assert find_repo_root(repo_root) == repo_root.resolve()

    override_dir = tmp_path / "custom-workflow"
    override_dir.mkdir()
    monkeypatch.setenv("KEVH_ROOT_WORKFLOW", str(override_dir))
    assert resolve_root("workflow", repo_root=repo_root) == override_dir.resolve()

    with pytest.raises(KeyError):
        resolve_root("nonexistent-alias", repo_root=repo_root)


def test_shell_lib_syntax_and_helpers(repo_root: Path, tmp_path: Path) -> None:
    lib_sh = repo_root / "scripts" / "_lib.sh"
    users_prefix = "/" + "Users/"
    assert users_prefix not in lib_sh.read_text(encoding="utf-8")

    syntax = subprocess.run(
        ["bash", "-n", str(lib_sh)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert syntax.returncode == 0, syntax.stderr

    cmd = (
        f'source "{lib_sh}" && '
        'r="$(kevh_repo_root)" && '
        'w="$(kevh_resolve_root workflow)" && '
        'printf "%s\\n%s\\n" "$r" "$w"'
    )
    res = subprocess.run(
        ["/bin/bash", "-c", cmd],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    lines = res.stdout.strip().splitlines()
    assert Path(lines[0]).resolve() == repo_root.resolve()
    assert Path(lines[1]).resolve() == resolve_root("workflow", repo_root=repo_root)

    override_dir = tmp_path / "env-spike06"
    override_dir.mkdir()
    env = dict(os.environ, KEVH_ROOT_SPIKE06=str(override_dir))
    res_override = subprocess.run(
        ["/bin/bash", "-c", f'source "{lib_sh}" && kevh_resolve_root spike06'],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert res_override.returncode == 0, res_override.stderr
    assert Path(res_override.stdout.strip()).resolve() == override_dir.resolve()

    res_bad = subprocess.run(
        ["/bin/bash", "-c", f'source "{lib_sh}" && kevh_resolve_root unknown-alias'],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_bad.returncode == 2
