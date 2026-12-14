"""Instant environment-driven 5-minute rollback controls for Shadow Mode."""

from __future__ import annotations

import os
from pathlib import Path
import time
from typing import Any, Callable, Mapping, MutableMapping

from kevh.shadow.gate import FIXED_SHADOW_FLAGS, assert_shadow_node

ROLLBACK_SLA_SECONDS: float = 300.0

_DISABLE_TOKENS: frozenset[str] = frozenset(
    {"0", "false", "off", "no", "disabled", "l2_only"}
)


def normalize_node_env_keys(node_id: str) -> tuple[str, ...]:
    """Return supported node-level rollback env variable names (underscore & hyphenated)."""
    upper = node_id.upper()
    normalized = upper.replace("-", "_")
    candidates = [
        f"KEVH_NODE_{normalized}_MODE",
        f"KEVH_NODE_{upper}_MODE",
        f"KEVH_NODE_{node_id}_MODE",
    ]
    deduped: list[str] = []
    for key in candidates:
        if key not in deduped:
            deduped.append(key)
    return tuple(deduped)


def _is_disabled_value(raw: Any) -> bool:
    if raw is None:
        return False
    return str(raw).strip().lower() in _DISABLE_TOKENS


def resolve_shadow_mode(
    node_id: str,
    *,
    env: Mapping[str, str] | None = None,
    nodes_path: Path | str | None = None,
) -> dict[str, Any]:
    """Resolve current mode ('shadow' or 'l2_only') live from environment switches.

    Always enforces `assert_shadow_node(node_id)` first so L0/L2 redlines still fail closed.
    """
    node = assert_shadow_node(node_id, path=nodes_path)
    active_env = os.environ if env is None else env

    global_raw = active_env.get("KEVH_L1_ENABLED")
    if _is_disabled_value(global_raw):
        return {
            "node_id": node_id,
            "primitive": str(node["primitive"]),
            "mode": "l2_only",
            "l1_enabled": False,
            "rollback_active": True,
            "reason": "global_kill_switch:KEVH_L1_ENABLED",
            **FIXED_SHADOW_FLAGS,
        }

    for key in normalize_node_env_keys(node_id):
        if _is_disabled_value(active_env.get(key)):
            return {
                "node_id": node_id,
                "primitive": str(node["primitive"]),
                "mode": "l2_only",
                "l1_enabled": False,
                "rollback_active": True,
                "reason": f"node_kill_switch:{key}",
                **FIXED_SHADOW_FLAGS,
            }

    return {
        "node_id": node_id,
        "primitive": str(node["primitive"]),
        "mode": "shadow",
        "l1_enabled": True,
        "rollback_active": False,
        "reason": "shadow_observation_active",
        **FIXED_SHADOW_FLAGS,
    }


class RollbackController:
    """Instant rollback switch controller with injectable env and clock for SLA checks."""

    def __init__(
        self,
        *,
        env: MutableMapping[str, str] | None = None,
        now_fn: Callable[[], float] = time.monotonic,
        sla_seconds: float = ROLLBACK_SLA_SECONDS,
        nodes_path: Path | str | None = None,
    ) -> None:
        if sla_seconds <= 0:
            raise ValueError(f"sla_seconds must be positive, got {sla_seconds!r}.")
        self._env: MutableMapping[str, str] = os.environ if env is None else env
        self._now_fn = now_fn
        self.sla_seconds = float(sla_seconds)
        self._nodes_path = nodes_path

    def mode_for(self, node_id: str) -> dict[str, Any]:
        """Return live resolved mode for a shadow-allowed node."""
        return resolve_shadow_mode(node_id, env=self._env, nodes_path=self._nodes_path)

    def is_l1_shadow_active(self, node_id: str) -> bool:
        """Return True only when shadow L1 observation is enabled for node_id."""
        return self.mode_for(node_id)["mode"] == "shadow"

    def trigger_global_rollback(self) -> dict[str, Any]:
        """Flip KEVH_L1_ENABLED=0 and record rollback completion timing."""
        t0 = float(self._now_fn())
        self._env["KEVH_L1_ENABLED"] = "0"
        t1 = float(self._now_fn())
        elapsed = max(0.0, t1 - t0)
        return {
            "scope": "global",
            "env_key": "KEVH_L1_ENABLED",
            "env_value": "0",
            "mode": "l2_only",
            "triggered_at": t0,
            "completed_at": t1,
            "elapsed_seconds": elapsed,
            "sla_seconds": self.sla_seconds,
            "within_sla": elapsed <= self.sla_seconds,
            "within_5min_sla": elapsed <= ROLLBACK_SLA_SECONDS,
            **FIXED_SHADOW_FLAGS,
        }

    def trigger_node_rollback(self, node_id: str) -> dict[str, Any]:
        """Flip KEVH_NODE_<NORMALIZED_ID>_MODE=l2_only and record timing."""
        assert_shadow_node(node_id, path=self._nodes_path)
        env_key = normalize_node_env_keys(node_id)[0]
        t0 = float(self._now_fn())
        self._env[env_key] = "l2_only"
        t1 = float(self._now_fn())
        elapsed = max(0.0, t1 - t0)
        return {
            "scope": "node",
            "node_id": node_id,
            "env_key": env_key,
            "env_value": "l2_only",
            "mode": "l2_only",
            "triggered_at": t0,
            "completed_at": t1,
            "elapsed_seconds": elapsed,
            "sla_seconds": self.sla_seconds,
            "within_sla": elapsed <= self.sla_seconds,
            "within_5min_sla": elapsed <= ROLLBACK_SLA_SECONDS,
            **FIXED_SHADOW_FLAGS,
        }

    def verify_rollback(
        self,
        node_id: str,
        *,
        triggered_at: float | None = None,
        predictor: Callable[..., Any] | None = None,
        l2_result: Any = None,
    ) -> dict[str, Any]:
        """Verify node_id is in l2_only mode and optionally confirm predictor is not invoked."""
        from kevh.shadow.runner import run_shadow_comparison

        status = resolve_shadow_mode(node_id, env=self._env, nodes_path=self._nodes_path)
        report = run_shadow_comparison(
            node_id,
            l2_result={} if l2_result is None else l2_result,
            predictor=predictor,
            env=self._env,
            now_fn=self._now_fn,
            nodes_path=self._nodes_path,
        )
        completed_at = float(self._now_fn())
        start = completed_at if triggered_at is None else float(triggered_at)
        elapsed = max(0.0, completed_at - start)
        return {
            "node_id": node_id,
            "mode": status["mode"],
            "rollback_active": status["rollback_active"] and report.mode == "l2_only",
            "l1_invoked": report.l1_invoked,
            "reason": status["reason"],
            "triggered_at": start,
            "completed_at": completed_at,
            "elapsed_seconds": elapsed,
            "sla_seconds": self.sla_seconds,
            "within_sla": elapsed <= self.sla_seconds and status["mode"] == "l2_only" and not report.l1_invoked,
            "within_5min_sla": (
                elapsed <= ROLLBACK_SLA_SECONDS
                and status["mode"] == "l2_only"
                and not report.l1_invoked
            ),
            **FIXED_SHADOW_FLAGS,
        }
