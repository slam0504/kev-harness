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


def _resolve_base_and_config(
    filename: str,
    repo_root: Path | str | None = None,
    path: Path | str | None = None,
) -> tuple[Path | None, Path]:
    """Resolve (repo_root_for_overlays, base_config_file) from flexible arguments."""
    if path is not None:
        candidate = Path(path).expanduser().resolve()
        if repo_root is not None:
            return Path(repo_root).expanduser().resolve(), candidate
        if candidate.is_dir():
            return candidate, candidate / "config" / filename
        base = candidate.parent.parent if candidate.parent.name == "config" else None
        return base, candidate

    if repo_root is not None:
        candidate = Path(repo_root).expanduser().resolve()
        if candidate.is_file() or (not candidate.is_dir() and candidate.suffix == ".json"):
            base = candidate.parent.parent if candidate.parent.name == "config" else None
            return base, candidate
        return candidate, candidate / "config" / filename

    base = find_repo_root()
    return base, base / "config" / filename


def _resolve_config_path(filename: str, path: Path | str | None) -> Path:
    if path is not None:
        return Path(path).expanduser().resolve()
    return find_repo_root() / "config" / filename


def _read_json(file_path: Path) -> Any:
    return json.loads(file_path.read_text(encoding="utf-8"))


def _local_config_paths(filename: str, base: Path | None) -> list[Path]:
    if base is None:
        return []
    # Lazy import breaks circular dependency with kevh.overlay (which imports find_repo_root).
    from kevh.overlay import local_config_path

    return local_config_path(filename, repo_root=base)


def _validate_node_entries(
    raw_nodes: Any,
    source_label: str,
    seen_ids: set[str],
    *,
    require_dict_wrapper: bool = False,
) -> list[dict[str, Any]]:
    if isinstance(raw_nodes, dict) and "nodes" in raw_nodes:
        nodes = raw_nodes["nodes"]
    elif not require_dict_wrapper and not isinstance(raw_nodes, dict):
        nodes = raw_nodes
    else:
        raise ValueError(f"{source_label} must contain a 'nodes' list.")

    if not isinstance(nodes, list):
        raise ValueError(f"{source_label} must contain a 'nodes' list.")

    validated: list[dict[str, Any]] = []
    for index, node in enumerate(nodes):
        if not isinstance(node, dict):
            raise ValueError(f"{source_label} node at index {index} must be a JSON object.")
        node_id = node.get("id")
        if not isinstance(node_id, str) or not node_id.strip():
            raise ValueError(f"{source_label} node at index {index} must have a non-empty string 'id'.")
        if node_id in seen_ids:
            raise ValueError(f"Duplicate node id {node_id!r} in {source_label}.")
        tier = node.get("tier")
        if tier is not None and tier not in _VALID_TIERS:
            raise ValueError(f"Invalid tier {tier!r} for node {node_id!r} in {source_label}.")
        seen_ids.add(node_id)
        validated.append(dict(node))
    return validated


def load_nodes(
    repo_root: Path | str | None = None,
    *,
    path: Path | str | None = None,
) -> list[dict[str, Any]]:
    """Load registered routing nodes from config/nodes.json plus active local overlays."""
    base, config_path = _resolve_base_and_config("nodes.json", repo_root=repo_root, path=path)
    seen_ids: set[str] = set()
    merged = _validate_node_entries(
        _read_json(config_path),
        str(config_path),
        seen_ids,
        require_dict_wrapper=False,
    )

    for overlay_file in _local_config_paths("nodes.json", base):
        overlay_nodes = _validate_node_entries(
            _read_json(overlay_file),
            str(overlay_file),
            seen_ids,
            require_dict_wrapper=True,
        )
        merged.extend(overlay_nodes)

    return merged


def _nodes_for_tier(
    tier: str,
    nodes: Sequence[dict[str, Any]] | None = None,
    *,
    repo_root: Path | str | None = None,
) -> list[dict[str, Any]]:
    if tier not in _VALID_TIERS:
        raise ValueError(f"Unsupported tier: {tier!r}")
    items = load_nodes(repo_root=repo_root) if nodes is None else nodes
    return [dict(node) for node in items if node.get("tier") == tier]


def l0_nodes(
    nodes: Sequence[dict[str, Any]] | None = None,
    *,
    repo_root: Path | str | None = None,
) -> list[dict[str, Any]]:
    """Return all L0 deterministic nodes."""
    return _nodes_for_tier("L0", nodes, repo_root=repo_root)


def l1_nodes(
    nodes: Sequence[dict[str, Any]] | None = None,
    *,
    repo_root: Path | str | None = None,
) -> list[dict[str, Any]]:
    """Return all L1 System 1 candidate nodes."""
    return _nodes_for_tier("L1", nodes, repo_root=repo_root)


def l2_nodes(
    nodes: Sequence[dict[str, Any]] | None = None,
    *,
    repo_root: Path | str | None = None,
) -> list[dict[str, Any]]:
    """Return all L2 deep-reasoning nodes."""
    return _nodes_for_tier("L2", nodes, repo_root=repo_root)


def node_by_id(
    node_id: str,
    path: Path | str | None = None,
    *,
    repo_root: Path | str | None = None,
) -> dict[str, Any] | None:
    """Return the node dictionary for node_id, or None if not registered."""
    for node in load_nodes(repo_root=repo_root, path=path):
        if node.get("id") == node_id:
            return node
    return None


def tier_of(
    node_id: str,
    path: Path | str | None = None,
    *,
    repo_root: Path | str | None = None,
) -> str | None:
    """Return the tier ('L0', 'L1', or 'L2') for node_id, or None if unknown."""
    node = node_by_id(node_id, path=path, repo_root=repo_root)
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


def _validate_roots_mapping(data: Any, source_label: str) -> dict[str, str]:
    if not isinstance(data, dict):
        raise ValueError(f"{source_label} must be a JSON object.")
    roots: dict[str, str] = {}
    for alias, rel_path in data.items():
        if (
            not isinstance(alias, str)
            or not alias.strip()
            or not isinstance(rel_path, str)
            or not rel_path.strip()
        ):
            raise ValueError(f"Invalid root entry for {alias!r} in {source_label}: {rel_path!r}")
        stripped = rel_path.strip()
        if (
            os.path.isabs(stripped)
            or stripped.startswith(("/", "~", "\\"))
            or ("/" + "Users/") in rel_path
        ):
            raise ValueError(
                f"Root alias {alias!r} must be a relative path in {source_label}: {rel_path!r}"
            )
        roots[alias] = rel_path
    return roots


def load_roots(
    repo_root: Path | str | None = None,
    *,
    path: Path | str | None = None,
) -> dict[str, str]:
    """Load relative root aliases from config/roots.json plus active local overlays."""
    base, config_path = _resolve_base_and_config("roots.json", repo_root=repo_root, path=path)
    roots = _validate_roots_mapping(_read_json(config_path), str(config_path))

    for overlay_file in _local_config_paths("roots.json", base):
        overlay_roots = _validate_roots_mapping(_read_json(overlay_file), str(overlay_file))
        roots.update(overlay_roots)

    return roots


def resolve_root(alias: str, repo_root: Path | str | None = None) -> Path:
    """Resolve a project root alias via KEVH_ROOT_<ALIAS> override or config/roots.json."""
    env_key = f"KEVH_ROOT_{alias.upper().replace('-', '_')}"
    override = os.environ.get(env_key)
    if override and override.strip():
        return Path(override.strip()).expanduser().resolve()

    base = Path(repo_root).expanduser().resolve() if repo_root is not None else find_repo_root()
    roots = load_roots(repo_root=base)
    if alias in roots:
        return (base / roots[alias]).resolve()
    for alt in (alias.replace("_", "-"), alias.replace("-", "_")):
        if alt in roots:
            return (base / roots[alt]).resolve()
    raise KeyError(f"Unknown root alias: {alias!r}")
