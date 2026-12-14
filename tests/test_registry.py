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


def _create_synthetic_repo(root: Path) -> Path:
    """Create a minimal synthetic kevh repo layout for isolated overlay tests."""
    cfg = root / "config"
    cfg.mkdir(parents=True, exist_ok=True)
    (root / "pyproject.toml").write_text('[project]\nname = "kevh"\n', encoding="utf-8")
    (cfg / "roots.json").write_text(
        json.dumps(
            {
                "workflow": "../workflow",
                "spike06": "../spike06",
            }
        ),
        encoding="utf-8",
    )
    (cfg / "nodes.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "nodes": [
                    {"id": "WF-01", "project": "workflow", "tier": "L1", "primitive": "choice"},
                    {"id": "WF-02", "project": "workflow", "tier": "L0", "primitive": "deterministic_code"},
                    {"id": "WF-09", "project": "workflow", "tier": "L2", "primitive": "cot_llm"},
                ],
            }
        ),
        encoding="utf-8",
    )
    return root


def test_public_mode_ignores_local_roots_and_nodes_overlays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _create_synthetic_repo(tmp_path / "repo")
    (repo / "config" / "roots.local.json").write_text(
        json.dumps({"ai-agent-loop": "../ai-agent-loop"}),
        encoding="utf-8",
    )
    (repo / "config" / "nodes.local.json").write_text(
        json.dumps({"nodes": [{"id": "PRIV-L0", "tier": "L0"}]}),
        encoding="utf-8",
    )

    dot_priv_cfg = repo / ".private" / "config"
    dot_priv_cfg.mkdir(parents=True)
    (dot_priv_cfg / "roots.local.json").write_text(
        json.dumps({"agent-context-mcp-server": "../agent-context-mcp-server"}),
        encoding="utf-8",
    )
    (dot_priv_cfg / "nodes.local.json").write_text(
        json.dumps({"nodes": [{"id": "PRIV-L1", "tier": "L1"}]}),
        encoding="utf-8",
    )

    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", "")
    monkeypatch.setenv("KEVH_REPO_ROOT", str(repo))

    assert load_roots(repo) == {"workflow": "../workflow", "spike06": "../spike06"}
    assert load_roots(repo / "config" / "roots.json") == {
        "workflow": "../workflow",
        "spike06": "../spike06",
    }
    assert [n["id"] for n in load_nodes(repo)] == ["WF-01", "WF-02", "WF-09"]
    assert [n["id"] for n in l0_nodes()] == ["WF-02"]
    assert [n["id"] for n in l1_nodes()] == ["WF-01"]
    assert [n["id"] for n in l2_nodes()] == ["WF-09"]
    assert node_by_id("PRIV-L1") is None
    assert tier_of("PRIV-L1") is None

    with pytest.raises(KeyError):
        resolve_root("ai-agent-loop", repo_root=repo)
    assert resolve_root("workflow", repo_root=repo) == (repo / "../workflow").resolve()

    # Switching env dynamically must not serve stale cached data.
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(repo / ".private"))
    assert "ai-agent-loop" in load_roots(repo)
    assert "agent-context-mcp-server" in load_roots(repo)
    assert node_by_id("PRIV-L1") is not None

    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", "")
    assert "ai-agent-loop" not in load_roots(repo)
    assert node_by_id("PRIV-L1") is None


def test_private_overlay_merges_roots_and_nodes_and_derived_queries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _create_synthetic_repo(tmp_path / "repo")
    priv_dir = tmp_path / "ext_private"
    priv_cfg = priv_dir / "config"
    priv_cfg.mkdir(parents=True)

    (priv_cfg / "roots.local.json").write_text(
        json.dumps(
            {
                "ai-agent-loop": "../ai-agent-loop",
                "agent-context-mcp-server": "../agent-context-mcp-server",
            }
        ),
        encoding="utf-8",
    )
    (priv_cfg / "nodes.local.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "nodes": [
                    {"id": "PRIV-01", "project": "priv", "tier": "L0", "primitive": "deterministic_code"},
                    {"id": "PRIV-02", "project": "priv", "tier": "L1", "primitive": "score", "threshold": 0.8},
                    {"id": "PRIV-03", "project": "priv", "tier": "L2", "primitive": "cot_llm"},
                ],
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(priv_dir))
    monkeypatch.setenv("KEVH_REPO_ROOT", str(repo))

    roots = load_roots(repo_root=repo)
    assert roots == {
        "workflow": "../workflow",
        "spike06": "../spike06",
        "ai-agent-loop": "../ai-agent-loop",
        "agent-context-mcp-server": "../agent-context-mcp-server",
    }

    all_nodes = load_nodes()
    assert [n["id"] for n in all_nodes] == [
        "WF-01",
        "WF-02",
        "WF-09",
        "PRIV-01",
        "PRIV-02",
        "PRIV-03",
    ]
    assert {n["id"] for n in l0_nodes()} == {"WF-02", "PRIV-01"}
    assert {n["id"] for n in l1_nodes()} == {"WF-01", "PRIV-02"}
    assert {n["id"] for n in l2_nodes()} == {"WF-09", "PRIV-03"}

    assert {n["id"] for n in l1_nodes(repo_root=repo)} == {"WF-01", "PRIV-02"}
    priv_l1 = node_by_id("PRIV-02", repo_root=repo)
    assert priv_l1 is not None
    assert priv_l1["threshold"] == 0.8
    assert tier_of("PRIV-01") == "L0"
    assert tier_of("PRIV-02") == "L1"
    assert tier_of("PRIV-03") == "L2"


@pytest.mark.parametrize(
    "bad_payload",
    [
        {"bad": "/abs/path"},
        {"bad": "~/secret"},
        {"bad": f"sub{'/' + 'Users/'}dev/repo"},
        {"bad": ""},
        {"bad": "   "},
        {"bad": 123},
        ["not-a-dict"],
    ],
)
def test_overlay_roots_rejects_unsafe_and_invalid_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad_payload: object
) -> None:
    repo = _create_synthetic_repo(tmp_path / "repo")
    priv_dir = tmp_path / "priv"
    (priv_dir / "config").mkdir(parents=True)
    (priv_dir / "config" / "roots.local.json").write_text(
        json.dumps(bad_payload),
        encoding="utf-8",
    )

    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(priv_dir))
    with pytest.raises(ValueError):
        load_roots(repo)
    with pytest.raises(ValueError):
        resolve_root("workflow", repo_root=repo)


def test_overlay_nodes_rejects_duplicate_ids_and_invalid_schema(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _create_synthetic_repo(tmp_path / "repo")
    priv_dir = tmp_path / "priv"
    (priv_dir / "config").mkdir(parents=True)
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(priv_dir))

    # 1. Duplicate with base config/nodes.json.
    (priv_dir / "config" / "nodes.local.json").write_text(
        json.dumps({"nodes": [{"id": "WF-01", "tier": "L1"}]}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Duplicate node id 'WF-01'"):
        load_nodes(repo)

    # 2. Duplicate across repo config/nodes.local.json and private overlay nodes.local.json.
    (repo / "config" / "nodes.local.json").write_text(
        json.dumps({"nodes": [{"id": "PRIV-DUP", "tier": "L1"}]}),
        encoding="utf-8",
    )
    (priv_dir / "config" / "nodes.local.json").write_text(
        json.dumps({"nodes": [{"id": "PRIV-DUP", "tier": "L1"}]}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Duplicate node id 'PRIV-DUP'"):
        load_nodes(repo)

    # 3. Missing 'nodes' list wrapper in overlay file.
    (repo / "config" / "nodes.local.json").unlink()
    (priv_dir / "config" / "nodes.local.json").write_text(
        json.dumps([{"id": "PRIV-01", "tier": "L1"}]),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="nodes"):
        load_nodes(repo)


def test_optional_root_aliases_and_workflow_preserved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _create_synthetic_repo(tmp_path / "repo")
    priv_dir = tmp_path / "priv"
    (priv_dir / "config").mkdir(parents=True)
    (priv_dir / "config" / "roots.local.json").write_text(
        json.dumps(
            {
                "ai-agent-loop": "../ai-agent-loop",
                "agent-context-mcp-server": "external/agent-context-mcp-server",
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(priv_dir))
    assert resolve_root("workflow", repo_root=repo) == (repo / "../workflow").resolve()
    assert resolve_root("ai-agent-loop", repo_root=repo) == (repo / "../ai-agent-loop").resolve()
    assert (
        resolve_root("agent-context-mcp-server", repo_root=repo)
        == (repo / "external/agent-context-mcp-server").resolve()
    )

    # Env overrides work even in forced public_mode when overlays are disabled.
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", "")
    loop_override = tmp_path / "env-loop"
    mcp_override = tmp_path / "env-mcp"
    loop_override.mkdir()
    mcp_override.mkdir()
    monkeypatch.setenv("KEVH_ROOT_AI_AGENT_LOOP", str(loop_override))
    monkeypatch.setenv("KEVH_ROOT_AGENT_CONTEXT_MCP_SERVER", str(mcp_override))

    assert resolve_root("ai-agent-loop", repo_root=repo) == loop_override.resolve()
    assert resolve_root("agent-context-mcp-server", repo_root=repo) == mcp_override.resolve()
    assert resolve_root("workflow", repo_root=repo) == (repo / "../workflow").resolve()
