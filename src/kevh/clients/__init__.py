"""Local inference clients for Kev (MLX HTTP /v1/systemone) and Laya (ONNX Node runner)."""

from __future__ import annotations

import importlib
from typing import Any

__all__ = [
    "HYBRID_ISOLATION_NOTE",
    "KevClient",
    "KevClientError",
    "KevConnectionError",
    "KevHTTPError",
    "KevResponseError",
    "NormalizedAnswer",
    "compute_answer_confidence",
    "compute_entropy_confidence",
    "normalize_answer",
    "requires_row_isolation",
]


def __getattr__(name: str) -> Any:
    if name in __all__:
        mod = importlib.import_module("kevh.clients.kev_client")
        return getattr(mod, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
