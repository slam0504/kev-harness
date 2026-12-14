"""Shared pytest fixtures for kevh tests."""

from __future__ import annotations

from pathlib import Path
import pytest


@pytest.fixture(scope="session")
def repo_root() -> Path:
    """Return the repository root directory."""
    return Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _default_public_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run tests in forced public mode by default unless overridden."""
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", "")
