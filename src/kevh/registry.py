"""Node registry, thresholds, and root alias resolution for kevh."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Sequence

_VALID_TIERS = ("L0", "L1", "L2")


def find_repo_root(start: Path | str | None = None) -> Path:
    """Locate the kevh repository root containing pyproject.toml and config/."""
    env_root = os.environ.get("KEVH_REPO_ROOT")
    if env_root:
        candidate = Path(env_root).expanduser().resolve()
        if (candidate / "config").is_dir():
            return candidate

    origins = (
        [Path(start).expanduser().resolve()]
        if start is not None
        else [Path.cwd().resolve(), Path(__file__).resolve()]
    )
    for origin in origins:
        current = origin if origin.is_dir() else origin.parent
        for candidate in (current, *current.parents):
            if (candidate / "pyproject.toml").is_file() and (candidate / "config").is_dir():
                return candidate
    raise FileNotFoundError("Could not locate kevh repository root (pyproject.toml + config/).")


def _resolve_config_path(filename: str, path: Path | str | None) -> Path:
    if path is not None:
        return Path(path).expanduser().resolve()
    return find_repo_root() / "config" / filename


def _read_json(file_path: Path) -> Any:
    return json.loads(file_path.read_text(encoding="utf-8"))


def load_nodes(path: Path | str | None = None) -> list[dict[str, Any]]:
    """Load all registered routing nodes from config/nodes.json."""
    data = _read_json(_resolve_config_path("nodes.json", path))
    nodes = data["nodes"] if isinstance(data, dict) and "nodes" in data else data
    if not isinstance(nodes, list):
        raise ValueError("config/nodes.json must contain a 'nodes' list.")
    return [dict(node) for node in nodes]


def _nodes_for_tier(
    tier: str,
    nodes: Sequence[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    if tier not in _VALID_TIERS:
        raise ValueError(f"Unsupported tier: {tier!r}")
    items = load_nodes() if nodes is None else nodes
    return [dict(node) for node in items if node.get("tier") == tier]


def l0_nodes(nodes: Sequence[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Return all L0 deterministic nodes."""
    return _nodes_for_tier("L0", nodes)


def l1_nodes(nodes: Sequence[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Return all L1 System 1 candidate nodes."""
    return _nodes_for_tier("L1", nodes)


def l2_nodes(nodes: Sequence[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Return all L2 deep-reasoning nodes."""
    return _nodes_for_tier("L2", nodes)


def node_by_id(node_id: str, path: Path | str | None = None) -> dict[str, Any] | None:
    """Return the node dictionary for node_id, or None if not registered."""
    for node in load_nodes(path):
        if node.get("id") == node_id:
            return node
    return None


def tier_of(node_id: str, path: Path | str | None = None) -> str | None:
    """Return the tier ('L0', 'L1', or 'L2') for node_id, or None if unknown."""
    node = node_by_id(node_id, path=path)
    if node is None:
        return None
    tier = node.get("tier")
    return str(tier) if tier is not None else None


def load_thresholds(path: Path | str | None = None) -> dict[str, Any]:
    """Load calibration and abstention thresholds from config/thresholds.json."""
    data = _read_json(_resolve_config_path("thresholds.json", path))
    if not isinstance(data, dict):
        raise ValueError("config/thresholds.json must be a JSON object.")
    return dict(data)


def load_roots(path: Path | str | None = None) -> dict[str, str]:
    """Load relative root aliases from config/roots.json."""
    data = _read_json(_resolve_config_path("roots.json", path))
    if not isinstance(data, dict):
        raise ValueError("config/roots.json must be a JSON object.")
    roots: dict[str, str] = {}
    for alias, rel_path in data.items():
        if not isinstance(alias, str) or not isinstance(rel_path, str) or not rel_path:
            raise ValueError(f"Invalid root entry for {alias!r}: {rel_path!r}")
        if os.path.isabs(rel_path) or rel_path.startswith(("/", "~")) or ("/" + "Users/") in rel_path:
            raise ValueError(
                f"Root alias {alias!r} must be a relative path: {rel_path!r}"
            )
        roots[alias] = rel_path
    return roots


def resolve_root(alias: str, repo_root: Path | str | None = None) -> Path:
    """Resolve a project root alias via KEVH_ROOT_<ALIAS> override or config/roots.json."""
    env_key = f"KEVH_ROOT_{alias.upper().replace('-', '_')}"
    override = os.environ.get(env_key)
    if override:
        return Path(override).expanduser().resolve()

    base = Path(repo_root).expanduser().resolve() if repo_root is not None else find_repo_root()
    roots = load_roots(base / "config" / "roots.json")
    if alias not in roots:
        raise KeyError(f"Unknown root alias: {alias!r}")
    return (base / roots[alias]).resolve()
