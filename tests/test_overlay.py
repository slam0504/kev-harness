"""Tests for kevh.overlay public/private overlay resolution contract."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from kevh import overlay


def test_default_conftest_forces_public_mode(tmp_path: Path) -> None:
    """conftest.py defaults KEV_HARNESS_PRIVATE_DIR to empty string (forced public mode)."""
    assert os.environ.get("KEV_HARNESS_PRIVATE_DIR") == ""
    (tmp_path / ".private" / "config").mkdir(parents=True)
    (tmp_path / ".private" / "data.txt").write_text("secret", encoding="utf-8")
    (tmp_path / "config").mkdir(parents=True)
    (tmp_path / "config" / "roots.local.json").write_text("{}", encoding="utf-8")
    (tmp_path / ".private" / "config" / "roots.local.json").write_text("{}", encoding="utf-8")

    assert overlay.is_forced_public_mode() is True
    assert overlay.private_dir(tmp_path) is None
    assert overlay.private_dir(tmp_path, strict=True) is None
    assert overlay.is_private_mode(tmp_path) is False
    assert overlay.overlay_path("data.txt", tmp_path) is None
    assert overlay.local_config_path("roots.json", tmp_path) == []


def test_whitespace_env_forces_public_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".private").mkdir()
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", "   \t ")

    assert overlay.is_forced_public_mode() is True
    assert overlay.private_dir(tmp_path) is None
    assert overlay.private_dir(tmp_path, strict=True) is None
    assert overlay.is_private_mode(tmp_path) is False
    assert overlay.local_config_path("roots.json", tmp_path) == []


def test_unset_env_uses_default_dot_private_when_present(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("KEV_HARNESS_PRIVATE_DIR", raising=False)
    assert overlay.private_dir(tmp_path) is None
    assert overlay.is_private_mode(tmp_path) is False

    dot_priv = tmp_path / ".private"
    dot_priv.mkdir()
    (dot_priv / "data" / "golden").mkdir(parents=True)
    golden_file = dot_priv / "data" / "golden" / "all.jsonl"
    golden_file.write_text('{"id": "1"}\n', encoding="utf-8")

    assert overlay.private_dir(tmp_path) == dot_priv.resolve()
    assert overlay.is_private_mode(tmp_path) is True
    assert overlay.overlay_path("data/golden/all.jsonl", tmp_path) == golden_file.resolve()
    assert overlay.overlay_path("data/golden/missing.jsonl", tmp_path) is None


def test_env_relative_and_absolute_private_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    rel_priv = repo / "custom_private"
    rel_priv.mkdir()
    (rel_priv / "marker.txt").write_text("ok", encoding="utf-8")

    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", "custom_private")
    assert overlay.private_dir(repo) == rel_priv.resolve()
    assert overlay.is_private_mode(repo) is True
    assert overlay.overlay_path("marker.txt", repo) == (rel_priv / "marker.txt").resolve()

    abs_priv = tmp_path / "external_private"
    abs_priv.mkdir()
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(abs_priv))
    assert overlay.private_dir(repo) == abs_priv.resolve()
    assert overlay.overlay_path("marker.txt", repo) is None


def test_env_missing_directory_non_strict_vs_strict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(tmp_path / "does_not_exist"))
    assert overlay.private_dir(tmp_path) is None
    assert overlay.is_private_mode(tmp_path) is False
    with pytest.raises(FileNotFoundError):
        overlay.private_dir(tmp_path, strict=True)

    file_not_dir = tmp_path / "regular_file"
    file_not_dir.write_text("not a dir", encoding="utf-8")
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(file_not_dir))
    assert overlay.private_dir(tmp_path) is None
    with pytest.raises(FileNotFoundError):
        overlay.private_dir(tmp_path, strict=True)


@pytest.mark.parametrize(
    "bad_rel",
    [
        "",
        "   ",
        "/etc/passwd",
        "\\Windows\\System32",
        "~/secret.json",
        "../outside.json",
        "data/../../outside.json",
        "data\\..\\outside.json",
    ],
)
def test_overlay_path_rejects_traversal_and_absolute_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad_rel: str
) -> None:
    # Must raise ValueError even in public mode.
    with pytest.raises(ValueError):
        overlay.overlay_path(bad_rel, tmp_path)

    # Also raise ValueError in private mode.
    priv = tmp_path / ".private"
    priv.mkdir()
    monkeypatch.delenv("KEV_HARNESS_PRIVATE_DIR", raising=False)
    with pytest.raises(ValueError):
        overlay.overlay_path(bad_rel, tmp_path)


def test_local_config_path_resolution_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("KEV_HARNESS_PRIVATE_DIR", raising=False)
    (tmp_path / "config").mkdir()
    (tmp_path / ".private" / "config").mkdir(parents=True)

    assert overlay.local_config_path("roots.json", tmp_path) == []

    repo_local = tmp_path / "config" / "roots.local.json"
    priv_local = tmp_path / ".private" / "config" / "roots.local.json"
    repo_local.write_text('{"a": "../a"}', encoding="utf-8")
    priv_local.write_text('{"b": "../b"}', encoding="utf-8")

    expected = [repo_local.resolve(), priv_local.resolve()]
    assert overlay.local_config_path("roots.json", tmp_path) == expected
    assert overlay.local_config_path("roots", tmp_path) == expected
    assert overlay.local_config_path("roots.local.json", tmp_path) == expected

    # Only repo-level local config when private overlay is absent.
    priv_local.unlink()
    assert overlay.local_config_path("roots.json", tmp_path) == [repo_local.resolve()]

    # Forced public mode returns empty list even if config/*.local.json exists.
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", "")
    assert overlay.local_config_path("roots.json", tmp_path) == []


@pytest.mark.parametrize("bad_name", ["", "../roots.json", "sub/roots.json", "a\\b.json"])
def test_local_config_path_rejects_invalid_filename(tmp_path: Path, bad_name: str) -> None:
    with pytest.raises(ValueError):
        overlay.local_config_path(bad_name, tmp_path)


def test_overlay_path_blocks_symlink_escape_and_allows_internal_symlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("KEV_HARNESS_PRIVATE_DIR", raising=False)
    repo = tmp_path / "repo"
    priv = repo / ".private"
    priv.mkdir(parents=True)

    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    outside_file = outside_dir / "secret.txt"
    outside_file.write_text("outside secret\n", encoding="utf-8")

    # 1. File symlink pointing outside overlay -> ValueError.
    file_escape = priv / "escape_file.txt"
    file_escape.symlink_to(outside_file)
    with pytest.raises(ValueError):
        overlay.overlay_path("escape_file.txt", repo)

    # 2. Directory symlink pointing outside overlay -> ValueError.
    dir_escape = priv / "escape_dir"
    dir_escape.symlink_to(outside_dir, target_is_directory=True)
    with pytest.raises(ValueError):
        overlay.overlay_path("escape_dir/secret.txt", repo)

    # 3. Dangling symlink pointing outside overlay -> ValueError.
    dangling_escape = priv / "dangling_escape.txt"
    dangling_escape.symlink_to(outside_dir / "missing.txt")
    with pytest.raises(ValueError):
        overlay.overlay_path("dangling_escape.txt", repo)

    # 4. Internal symlink staying within overlay -> allowed and resolved.
    real_target = priv / "real.txt"
    real_target.write_text("inside\n", encoding="utf-8")
    internal_link = priv / "alias.txt"
    internal_link.symlink_to(real_target)
    assert overlay.overlay_path("alias.txt", repo) == real_target.resolve()
