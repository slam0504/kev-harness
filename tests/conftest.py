"""Shared pytest fixtures for kevh tests."""

from __future__ import annotations

import os
from pathlib import Path
import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--private-overlay",
        action="store_true",
        default=False,
        help="Enable active private overlay tests instead of forcing public-only mode.",
    )


@pytest.fixture(scope="session")
def repo_root() -> Path:
    """Return the repository root directory."""
    return Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _default_public_mode(
    request: pytest.FixtureRequest,
    repo_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Run tests in forced public mode by default unless --private-overlay or KEVH_ENABLE_PRIVATE_TESTS=1."""
    enable_private = (
        bool(request.config.getoption("--private-overlay"))
        or os.environ.get("KEVH_ENABLE_PRIVATE_TESTS", "").strip() == "1"
    )
    if not enable_private:
        monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", "")
        return

    current = os.environ.get("KEV_HARNESS_PRIVATE_DIR", "").strip()
    if not current:
        default_priv = repo_root / ".private"
        if default_priv.is_dir():
            monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(default_priv))
