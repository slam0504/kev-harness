"""Shared pytest fixtures for kevh tests."""

from __future__ import annotations

from pathlib import Path
import pytest


@pytest.fixture(scope="session")
def repo_root() -> Path:
    """Return the repository root directory."""
    return Path(__file__).resolve().parents[1]
