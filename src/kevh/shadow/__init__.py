"""Phase 2 Shadow Mode bypass core for kevh."""

from __future__ import annotations

from kevh.shadow.detector import (
    DEFAULT_ABSTAIN_CONSECUTIVE_ROUNDS,
    DEFAULT_ABSTAIN_RATE_MAX,
    DEFAULT_ECE_MAX,
    DEFAULT_HIGH_RISK_FN_MAX,
    DEFAULT_WINDOW_SIZE,
    AnomalyReport,
    SlidingWindowAnomalyDetector,
)
from kevh.shadow.gate import (
    FIXED_SHADOW_FLAGS,
    SHADOW_ALLOWED_NODES,
    ShadowComparisonReport,
    assert_shadow_node,
    decide_abstention,
    validate_shadow_flags,
)
from kevh.shadow.logger import ShadowLogWriteResult, ShadowLogger
from kevh.shadow.rollback import (
    ROLLBACK_SLA_SECONDS,
    RollbackController,
    normalize_node_env_keys,
    resolve_shadow_mode,
)
from kevh.shadow.runner import run_shadow_comparison

__all__ = [
    "AnomalyReport",
    "DEFAULT_ABSTAIN_CONSECUTIVE_ROUNDS",
    "DEFAULT_ABSTAIN_RATE_MAX",
    "DEFAULT_ECE_MAX",
    "DEFAULT_HIGH_RISK_FN_MAX",
    "DEFAULT_WINDOW_SIZE",
    "FIXED_SHADOW_FLAGS",
    "ROLLBACK_SLA_SECONDS",
    "RollbackController",
    "SHADOW_ALLOWED_NODES",
    "ShadowComparisonReport",
    "ShadowLogWriteResult",
    "ShadowLogger",
    "SlidingWindowAnomalyDetector",
    "assert_shadow_node",
    "decide_abstention",
    "normalize_node_env_keys",
    "resolve_shadow_mode",
    "run_shadow_comparison",
    "validate_shadow_flags",
]
