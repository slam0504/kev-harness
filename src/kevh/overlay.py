"""Private overlay discovery and path resolution for kevh.

Single source of truth for switching between public-only mode and local
private-overlay mode via ``KEV_HARNESS_PRIVATE_DIR`` and ``.private/``.
"""

from __future__ import annotations

import os
from pathlib import Path

from kevh.registry import find_repo_root

PRIVATE_DIR_ENV = "KEV_HARNESS_PRIVATE_DIR"
DEFAULT_PRIVATE_DIR_NAME = ".private"


def _resolve_repo_root(repo_root: Path | str | None = None) -> Path:
    if repo_root is not None:
        return Path(repo_root).expanduser().resolve()
    return find_repo_root()


def is_forced_public_mode() -> bool:
    """Return True when KEV_HARNESS_PRIVATE_DIR is explicitly set to empty/whitespace."""
    raw_env = os.environ.get(PRIVATE_DIR_ENV)
    return raw_env is not None and not raw_env.strip()


def private_dir(
    repo_root: Path | str | None = None,
    *,
    strict: bool = False,
) -> Path | None:
    """Return the resolved private overlay directory, or None in public mode.

    Resolution rules:
    1. If ``KEV_HARNESS_PRIVATE_DIR`` is set to empty or whitespace-only, return
       ``None`` (forced public mode, even if ``<repo_root>/.private/`` exists).
    2. If ``KEV_HARNESS_PRIVATE_DIR`` is set to a non-empty path, resolve it
       (relative paths are resolved against ``repo_root``). If it exists as a
       directory, return its resolved ``Path``. Otherwise return ``None`` when
       ``strict=False`` (default, so CI/tests do not crash on a missing directory),
       or raise ``FileNotFoundError`` when ``strict=True``.
    3. If ``KEV_HARNESS_PRIVATE_DIR`` is unset, check ``<repo_root>/.private``;
       return its resolved ``Path`` if it is an existing directory, else ``None``.
    """
    raw_env = os.environ.get(PRIVATE_DIR_ENV)
    if raw_env is not None:
        stripped = raw_env.strip()
        if not stripped:
            return None

        candidate = Path(stripped).expanduser()
        if not candidate.is_absolute():
            candidate = _resolve_repo_root(repo_root) / candidate
        resolved = candidate.resolve()
        if resolved.is_dir():
            return resolved
        if strict:
            raise FileNotFoundError(
                f"Private overlay directory configured by {PRIVATE_DIR_ENV} does not exist: {resolved}"
            )
        return None

    default_dir = _resolve_repo_root(repo_root) / DEFAULT_PRIVATE_DIR_NAME
    if default_dir.is_dir():
        return default_dir.resolve()
    return None


def is_private_mode(
    repo_root: Path | str | None = None,
    *,
    strict: bool = False,
) -> bool:
    """Return True when a private overlay directory is active."""
    return private_dir(repo_root, strict=strict) is not None


def _validate_relative_path(rel: str | Path) -> Path:
    raw = rel.as_posix() if isinstance(rel, Path) else str(rel)
    if not raw.strip():
        raise ValueError("Overlay relative path must not be empty.")

    normalized_slashes = raw.replace("\\", "/")
    if raw.startswith(("~", "/", "\\")) or os.path.isabs(raw):
        raise ValueError(f"Overlay path must be relative: {rel!r}")

    rel_path = Path(normalized_slashes)
    if rel_path.is_absolute():
        raise ValueError(f"Overlay path must be relative: {rel!r}")

    if ".." in rel_path.parts or ".." in normalized_slashes.split("/"):
        raise ValueError(f"Path traversal ('..') is not allowed in overlay path: {rel!r}")

    return rel_path


def overlay_path(
    rel: str | Path,
    repo_root: Path | str | None = None,
) -> Path | None:
    """Resolve a relative path inside the active private overlay directory.

    Rejects absolute paths, ``~`` home prefixes, ``..`` traversal, and
    symlinks escaping the overlay directory with ``ValueError``.

    Returns the existing overlay ``Path`` when in private mode and
    ``<private_dir>/<rel>`` exists, otherwise ``None``.
    """
    rel_path = _validate_relative_path(rel)
    pdir = private_dir(repo_root)
    if pdir is None:
        return None

    pdir_resolved = pdir.resolve()
    candidate = (pdir_resolved / rel_path).resolve()
    if not candidate.is_relative_to(pdir_resolved):
        raise ValueError(
            f"Overlay path resolves outside private overlay directory ({pdir_resolved}): {rel!r}"
        )
    if not candidate.exists():
        return None
    return candidate


def resolve_data_path(
    rel: str | Path,
    repo_root: Path | str | None = None,
) -> Path:
    """Resolve a relative data/doc/report path against repo_root, falling back to private overlay.

    Resolution order:
    1. If ``<repo_root>/<rel>`` exists, return its resolved path.
    2. Otherwise, if private mode is active and ``overlay_path(rel, repo_root)`` exists,
       return that overlay path.
    3. Otherwise, return ``<repo_root>/<rel>`` (preserving existing missing-file semantics).
    """
    rel_path = _validate_relative_path(rel)
    base = _resolve_repo_root(repo_root)
    repo_candidate = (base / rel_path).resolve()
    if not repo_candidate.is_relative_to(base):
        raise ValueError(f"Data path resolves outside repository root ({base}): {rel!r}")
    if repo_candidate.exists():
        return repo_candidate
    ov = overlay_path(rel_path, repo_root=base)
    if ov is not None:
        return ov
    return repo_candidate


def _local_config_filename(filename: str) -> str:
    if not isinstance(filename, str) or not filename.strip():
        raise ValueError("Config filename must be a non-empty string.")
    if "/" in filename or "\\" in filename or ".." in filename:
        raise ValueError(f"Config filename must be a plain file name without path separators: {filename!r}")

    if filename.endswith(".local.json"):
        return filename
    if filename.endswith(".json"):
        stem = filename[: -len(".json")]
        return f"{stem}.local.json"
    return f"{filename}.local.json"


def local_config_path(
    filename: str,
    repo_root: Path | str | None = None,
) -> list[Path]:
    """Return existing local override config files in load order.

    Checks:
    1. ``<repo_root>/config/<stem>.local.json``
    2. ``<private_dir>/config/<stem>.local.json`` (when private mode is active)

    In forced public mode (``KEV_HARNESS_PRIVATE_DIR=""``), always returns ``[]``.
    """
    local_name = _local_config_filename(filename)
    if is_forced_public_mode():
        return []

    base = _resolve_repo_root(repo_root)
    found: list[Path] = []
    seen: set[Path] = set()

    repo_local = (base / "config" / local_name).resolve()
    if repo_local.is_file():
        found.append(repo_local)
        seen.add(repo_local)

    pdir = private_dir(base)
    if pdir is not None:
        priv_local = (pdir / "config" / local_name).resolve()
        if priv_local.is_file() and priv_local not in seen:
            found.append(priv_local)
            seen.add(priv_local)

    return found
