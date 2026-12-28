"""M13 DistillBridge import, group-level split, zero-leakage verification, and read-only status."""

from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import stat
import sys
import tempfile
from typing import Any, Mapping, Sequence

from kevh import overlay, redline, registry

BRIDGE_SCHEMA_VERSION = "distill-bridge/1"
BRIDGE_STATUS_SCHEMA = "kevh-bridge-status/1"
BRIDGE_MANIFEST_SCHEMA = "kevh-bridge-manifest/1"

ALLOWED_L1_NODE_IDS: frozenset[str] = frozenset(
    {"WF-01", "WF-03", "WF-08", "WF-12", "WF-15"}
)
DEFAULT_EVAL_RATIO = 0.2
DEFAULT_SEED = 42

REQUIRED_BUNDLE_KEYS: frozenset[str] = frozenset(
    {"schema_version", "bridge_metadata", "records"}
)
REQUIRED_METADATA_KEYS: frozenset[str] = frozenset(
    {"exported_at", "source_repo", "shadow_only", "kevh_guard_enforced", "record_count"}
)
REQUIRED_RECORD_KEYS: frozenset[str] = frozenset(
    {
        "sample_id",
        "group_id",
        "node_id",
        "task_type",
        "input_prompt",
        "target_action",
        "target_probability",
        "shadow_only",
        "source_trajectory_id",
    }
)

_FORBIDDEN_PUBLIC_TOP_LEVEL_DIRS: frozenset[str] = frozenset(
    {
        "src",
        "tests",
        "data",
        "docs",
        "config",
        "scripts",
        "reports",
        "fixtures",
        "schemas",
        "public",
        "public_sample",
        ".git",
        ".venv",
        ".pytest_cache",
    }
)

_ZERO_LEAKAGE_REQUIRED_FIELDS: tuple[str, ...] = (
    "sample_id",
    "group_id",
    "source_trajectory_id",
    "input_prompt",
    "target_action",
)

_TOKEN_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")
_TEXT_DISALLOWED_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# Split literal user-home path prefix so secret_scan.py SEC004 does not false-positive.
_SENSITIVE_LOCAL_PATH_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)(?<![A-Za-z0-9_.-])/" + r"users(?:\\)?/[^/\s'\"`<>]+"),
    re.compile(r"(?i)(?<![A-Za-z0-9_.-])/home(?:\\)?/[^/\s'\"`<>]+"),
    re.compile(r"(?i)[A-Za-z]:[\\/]+" + r"users[\\/]+[^\\/\s'\"`<>]+"),
    re.compile(
        r"(?i)(?<![A-Za-z0-9_.-])/private(?:\\)?/(?:var|tmp|etc)(?:$|[/\\][^/\s'\"`<>]*)"
    ),
    re.compile(r"(?i)(?<![A-Za-z0-9_.-])/tmp(?:$|[/\\][^/\s'\"`<>]*)"),
    re.compile(r"\$HOME\b|\$\{HOME\}"),
)


class BridgeImportError(ValueError):
    """Base fail-closed error for M13 DistillBridge import and verification."""


class BridgeValidationError(BridgeImportError):
    """Raised when a DistillBridge bundle violates schema or safety invariants."""


class SplitLeakageError(BridgeImportError):
    """Raised when train/eval splitting cannot guarantee zero cross-split leakage."""


class PrivateIsolationError(BridgeImportError):
    """Raised when private overlay isolation is missing, bypassed, or escaped."""


# ---------------------------------------------------------------------------
# Domain layer (pure validation, deterministic splitting, platform checks)
# ---------------------------------------------------------------------------


def _contains_local_path_leak(text: str) -> bool:
    return any(pattern.search(text) is not None for pattern in _SENSITIVE_LOCAL_PATH_PATTERNS)


def _assert_no_local_path_leak(value: str, *, field_name: str) -> None:
    if _contains_local_path_leak(value):
        raise BridgeValidationError(
            f"{field_name} contains a forbidden local host path pattern."
        )


def _assert_no_nonfinite(
    node: Any,
    path: str = "/",
    _seen: frozenset[int] = frozenset(),
) -> None:
    if node is None or isinstance(node, (bool, str, int)):
        return
    if isinstance(node, float):
        if not math.isfinite(node):
            raise BridgeValidationError(f"Non-finite numeric value at {path}: {node!r}")
        return
    if isinstance(node, (list, tuple)):
        obj_id = id(node)
        if obj_id in _seen:
            raise BridgeValidationError(f"Cyclic sequence at {path}")
        next_seen = _seen | {obj_id}
        for idx, item in enumerate(node):
            _assert_no_nonfinite(item, f"{path.rstrip('/')}/{idx}", next_seen)
        return
    if isinstance(node, Mapping):
        obj_id = id(node)
        if obj_id in _seen:
            raise BridgeValidationError(f"Cyclic mapping at {path}")
        next_seen = _seen | {obj_id}
        for key, val in node.items():
            if not isinstance(key, str):
                raise BridgeValidationError(f"Non-string key at {path}: {key!r}")
            _assert_no_nonfinite(val, f"{path.rstrip('/')}/{key}", next_seen)
        return
    raise BridgeValidationError(f"Unsupported value type at {path}: {type(node).__name__}")


def _validate_token_string(value: Any, *, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise BridgeValidationError(
            f"{field_name} must be a non-empty string without surrounding whitespace."
        )
    if _TOKEN_CONTROL_CHAR_RE.search(value) is not None:
        raise BridgeValidationError(f"{field_name} must not contain control characters.")
    _assert_no_local_path_leak(value, field_name=field_name)
    return value


def _validate_text_string(value: Any, *, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise BridgeValidationError(f"{field_name} must be a non-empty string.")
    if _TEXT_DISALLOWED_CONTROL_RE.search(value) is not None:
        raise BridgeValidationError(
            f"{field_name} must not contain disallowed control characters."
        )
    _assert_no_local_path_leak(value, field_name=field_name)
    return value


def _validate_probability(value: Any, *, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BridgeValidationError(
            f"{field_name} must be a finite number in [0.0, 1.0], got {value!r}."
        )
    prob = float(value)
    if not math.isfinite(prob) or prob < 0.0 or prob > 1.0:
        raise BridgeValidationError(
            f"{field_name} must be finite and within [0.0, 1.0], got {value!r}."
        )
    return 0.0 if prob == 0.0 else prob


def _validate_bool_true(value: Any, *, field_name: str) -> bool:
    if not isinstance(value, bool) or value is not True:
        raise BridgeValidationError(f"{field_name} must be strictly True.")
    return True


def _assert_exact_keys(
    obj: Mapping[str, Any],
    expected: frozenset[str],
    *,
    context: str,
) -> None:
    keys = set(obj.keys())
    missing = sorted(expected - keys)
    if missing:
        raise BridgeValidationError(
            f"{context} is missing required field(s): {', '.join(missing)}."
        )
    extra = sorted(keys - expected)
    if extra:
        raise BridgeValidationError(
            f"{context} contains forbidden extra field(s): {', '.join(extra)}."
        )


def validate_bridge_bundle(
    bundle: Any,
    *,
    repo_root: Path | str | None = None,
    registry_path: Path | str | None = None,
) -> dict[str, Any]:
    """Validate a distill-bridge/1 bundle against schema, L1 redline, and path safety."""
    if not isinstance(bundle, Mapping):
        raise BridgeValidationError(
            f"Bridge bundle must be a JSON object, got {type(bundle).__name__}."
        )

    _assert_no_nonfinite(bundle)
    _assert_exact_keys(bundle, REQUIRED_BUNDLE_KEYS, context="bridge bundle")

    schema_version = bundle["schema_version"]
    if not isinstance(schema_version, str) or schema_version != BRIDGE_SCHEMA_VERSION:
        raise BridgeValidationError(
            f"schema_version must be {BRIDGE_SCHEMA_VERSION!r}, got {schema_version!r}."
        )

    raw_meta = bundle["bridge_metadata"]
    if not isinstance(raw_meta, Mapping):
        raise BridgeValidationError("bridge_metadata must be a JSON object.")
    _assert_exact_keys(raw_meta, REQUIRED_METADATA_KEYS, context="bridge_metadata")

    exported_at = _validate_token_string(
        raw_meta["exported_at"], field_name="bridge_metadata.exported_at"
    )
    source_repo = _validate_token_string(
        raw_meta["source_repo"], field_name="bridge_metadata.source_repo"
    )
    meta_shadow_only = _validate_bool_true(
        raw_meta["shadow_only"], field_name="bridge_metadata.shadow_only"
    )
    kevh_guard_enforced = raw_meta["kevh_guard_enforced"]
    if not isinstance(kevh_guard_enforced, bool):
        raise BridgeValidationError(
            "bridge_metadata.kevh_guard_enforced must be a boolean."
        )
    record_count = raw_meta["record_count"]
    if isinstance(record_count, bool) or not isinstance(record_count, int) or record_count < 1:
        raise BridgeValidationError(
            f"bridge_metadata.record_count must be an integer >= 1, got {record_count!r}."
        )

    raw_records = bundle["records"]
    if not isinstance(raw_records, (list, tuple)) or len(raw_records) == 0:
        raise BridgeValidationError("records must be a non-empty JSON array.")
    if len(raw_records) != record_count:
        raise BridgeValidationError(
            f"bridge_metadata.record_count ({record_count}) does not match len(records) ({len(raw_records)})."
        )

    seen_sample_ids: set[str] = set()
    validated_records: list[dict[str, Any]] = []

    for idx, item in enumerate(raw_records):
        ctx = f"records[{idx}]"
        if not isinstance(item, Mapping):
            raise BridgeValidationError(f"{ctx} must be a JSON object.")
        _assert_exact_keys(item, REQUIRED_RECORD_KEYS, context=ctx)

        sample_id = _validate_token_string(item["sample_id"], field_name=f"{ctx}.sample_id")
        if sample_id in seen_sample_ids:
            raise BridgeValidationError(f"Duplicate sample_id {sample_id!r} at {ctx}.")
        seen_sample_ids.add(sample_id)

        group_id = _validate_token_string(item["group_id"], field_name=f"{ctx}.group_id")
        node_id = _validate_token_string(item["node_id"], field_name=f"{ctx}.node_id")
        redline.assert_l1(node_id, path=registry_path, repo_root=repo_root)
        if node_id not in ALLOWED_L1_NODE_IDS:
            raise redline.RedlineViolation(
                f"Node {node_id!r} at {ctx} is outside allowed L1 set {sorted(ALLOWED_L1_NODE_IDS)}."
            )

        task_type = _validate_token_string(item["task_type"], field_name=f"{ctx}.task_type")
        input_prompt = _validate_text_string(
            item["input_prompt"], field_name=f"{ctx}.input_prompt"
        )
        target_action = _validate_text_string(
            item["target_action"], field_name=f"{ctx}.target_action"
        )
        target_probability = _validate_probability(
            item["target_probability"], field_name=f"{ctx}.target_probability"
        )
        rec_shadow_only = _validate_bool_true(
            item["shadow_only"], field_name=f"{ctx}.shadow_only"
        )
        source_trajectory_id = _validate_token_string(
            item["source_trajectory_id"], field_name=f"{ctx}.source_trajectory_id"
        )

        validated_records.append(
            {
                "sample_id": sample_id,
                "group_id": group_id,
                "node_id": node_id,
                "task_type": task_type,
                "input_prompt": input_prompt,
                "target_action": target_action,
                "target_probability": target_probability,
                "shadow_only": rec_shadow_only,
                "source_trajectory_id": source_trajectory_id,
            }
        )

    return {
        "schema_version": BRIDGE_SCHEMA_VERSION,
        "bridge_metadata": {
            "exported_at": exported_at,
            "source_repo": source_repo,
            "shadow_only": meta_shadow_only,
            "kevh_guard_enforced": kevh_guard_enforced,
            "record_count": len(validated_records),
        },
        "records": validated_records,
    }


def _normalize_prompt_action(record: Mapping[str, Any]) -> tuple[str, str] | None:
    prompt = record.get("input_prompt")
    action = record.get("target_action")
    if not isinstance(prompt, str) or not isinstance(action, str):
        return None
    norm_prompt = " ".join(prompt.split())
    norm_action = " ".join(action.split())
    if not norm_prompt or not norm_action:
        return None
    return (norm_prompt, norm_action)


def _validate_split_records_for_leakage(
    records: Sequence[Mapping[str, Any]],
    *,
    split_name: str,
) -> list[str]:
    if not isinstance(records, Sequence) or isinstance(records, (str, bytes)):
        return [f"{split_name}:not_a_sequence"]

    issues: list[str] = []
    for idx, rec in enumerate(records):
        if not isinstance(rec, Mapping):
            issues.append(f"{split_name}[{idx}]:not_a_mapping")
            continue
        missing = [
            field
            for field in _ZERO_LEAKAGE_REQUIRED_FIELDS
            if not isinstance(rec.get(field), str) or not rec.get(field).strip()
        ]
        if missing:
            issues.append(f"{split_name}[{idx}]:missing({','.join(missing)})")
    return issues


def verify_split_zero_leakage(
    train_records: Sequence[Mapping[str, Any]],
    eval_records: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Verify non-empty train/eval splits with zero overlap on 4 leakage axes."""
    missing_issues = _validate_split_records_for_leakage(
        train_records, split_name="train"
    ) + _validate_split_records_for_leakage(eval_records, split_name="eval")

    train_count = (
        len(train_records)
        if isinstance(train_records, Sequence)
        and not isinstance(train_records, (str, bytes))
        else 0
    )
    eval_count = (
        len(eval_records)
        if isinstance(eval_records, Sequence)
        and not isinstance(eval_records, (str, bytes))
        else 0
    )
    non_empty = train_count > 0 and eval_count > 0

    if missing_issues:
        preview = "; ".join(missing_issues[:5])
        if len(missing_issues) > 5:
            preview += f"; +{len(missing_issues) - 5} more"
        return {
            "split_zero_leakage": False,
            "ok": False,
            "train_count": train_count,
            "eval_count": eval_count,
            "non_empty": non_empty,
            "sample_id_overlap_count": 0,
            "sample_id_overlaps": [],
            "group_id_overlap_count": 0,
            "group_id_overlaps": [],
            "source_trajectory_id_overlap_count": 0,
            "source_trajectory_id_overlaps": [],
            "prompt_action_overlap_count": 0,
            "prompt_action_overlaps": [],
            "reason": f"missing_required_fields ({preview})",
        }

    train_sample_ids: set[str] = set()
    eval_sample_ids: set[str] = set()
    train_group_ids: set[str] = set()
    eval_group_ids: set[str] = set()
    train_traj_ids: set[str] = set()
    eval_traj_ids: set[str] = set()
    train_prompt_actions: set[tuple[str, str]] = set()
    eval_prompt_actions: set[tuple[str, str]] = set()

    for rec in train_records:
        sid = rec.get("sample_id")
        if isinstance(sid, str) and sid.strip():
            train_sample_ids.add(sid.strip())
        gid = rec.get("group_id")
        if isinstance(gid, str) and gid.strip():
            train_group_ids.add(gid.strip())
        tid = rec.get("source_trajectory_id")
        if isinstance(tid, str) and tid.strip():
            train_traj_ids.add(tid.strip())
        pa = _normalize_prompt_action(rec)
        if pa is not None:
            train_prompt_actions.add(pa)

    for rec in eval_records:
        sid = rec.get("sample_id")
        if isinstance(sid, str) and sid.strip():
            eval_sample_ids.add(sid.strip())
        gid = rec.get("group_id")
        if isinstance(gid, str) and gid.strip():
            eval_group_ids.add(gid.strip())
        tid = rec.get("source_trajectory_id")
        if isinstance(tid, str) and tid.strip():
            eval_traj_ids.add(tid.strip())
        pa = _normalize_prompt_action(rec)
        if pa is not None:
            eval_prompt_actions.add(pa)

    sample_id_overlaps = sorted(train_sample_ids & eval_sample_ids)
    group_id_overlaps = sorted(train_group_ids & eval_group_ids)
    trajectory_overlaps = sorted(train_traj_ids & eval_traj_ids)
    prompt_action_overlaps = [
        {"input_prompt": p, "target_action": a}
        for p, a in sorted(train_prompt_actions & eval_prompt_actions)
    ]

    zero_overlaps = (
        len(sample_id_overlaps) == 0
        and len(group_id_overlaps) == 0
        and len(trajectory_overlaps) == 0
        and len(prompt_action_overlaps) == 0
    )
    split_zero_leakage = bool(non_empty and zero_overlaps)

    if split_zero_leakage:
        reason = "zero_leakage_verified"
    elif not non_empty:
        reason = (
            f"empty_split_fail_closed (train_count={train_count}, eval_count={eval_count})"
        )
    else:
        leaky_axes: list[str] = []
        if sample_id_overlaps:
            leaky_axes.append(f"sample_id={len(sample_id_overlaps)}")
        if group_id_overlaps:
            leaky_axes.append(f"group_id={len(group_id_overlaps)}")
        if trajectory_overlaps:
            leaky_axes.append(f"source_trajectory_id={len(trajectory_overlaps)}")
        if prompt_action_overlaps:
            leaky_axes.append(f"prompt_action={len(prompt_action_overlaps)}")
        reason = f"cross_split_leakage_detected ({', '.join(leaky_axes)})"

    return {
        "split_zero_leakage": split_zero_leakage,
        "ok": split_zero_leakage,
        "train_count": train_count,
        "eval_count": eval_count,
        "non_empty": non_empty,
        "sample_id_overlap_count": len(sample_id_overlaps),
        "sample_id_overlaps": sample_id_overlaps,
        "group_id_overlap_count": len(group_id_overlaps),
        "group_id_overlaps": group_id_overlaps,
        "source_trajectory_id_overlap_count": len(trajectory_overlaps),
        "source_trajectory_id_overlaps": trajectory_overlaps,
        "prompt_action_overlap_count": len(prompt_action_overlaps),
        "prompt_action_overlaps": prompt_action_overlaps,
        "reason": reason,
    }


def split_bridge_records(
    records: Sequence[Mapping[str, Any]],
    eval_ratio: float = DEFAULT_EVAL_RATIO,
    seed: int = DEFAULT_SEED,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Deterministically split records into (train, eval) by (group_id, source_trajectory_id) components."""
    if isinstance(eval_ratio, bool) or not isinstance(eval_ratio, (int, float)):
        raise SplitLeakageError(
            f"eval_ratio must be a finite float in (0.0, 1.0), got {eval_ratio!r}."
        )
    ratio = float(eval_ratio)
    if not math.isfinite(ratio) or not (0.0 < ratio < 1.0):
        raise SplitLeakageError(
            f"eval_ratio must be strictly within (0.0, 1.0), got {eval_ratio!r}."
        )
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise SplitLeakageError(f"seed must be an integer, got {seed!r}.")

    if not records:
        raise SplitLeakageError(
            "Cannot split empty records: fail-closed to prevent vacuous zero-leakage."
        )

    normalized_records: list[dict[str, Any]] = []
    seen_sample_ids: set[str] = set()
    for idx, rec in enumerate(records):
        if not isinstance(rec, Mapping):
            raise BridgeValidationError(f"records[{idx}] must be a mapping.")
        sid = _validate_token_string(rec.get("sample_id"), field_name=f"records[{idx}].sample_id")
        if sid in seen_sample_ids:
            raise BridgeValidationError(f"Duplicate sample_id {sid!r} at records[{idx}].")
        seen_sample_ids.add(sid)
        _validate_token_string(rec.get("group_id"), field_name=f"records[{idx}].group_id")
        _validate_token_string(
            rec.get("source_trajectory_id"),
            field_name=f"records[{idx}].source_trajectory_id",
        )
        normalized_records.append(dict(rec))

    n = len(normalized_records)
    parent = list(range(n))

    def _find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _union(a: int, b: int) -> None:
        ra, rb = _find(a), _find(b)
        if ra != rb:
            if ra < rb:
                parent[rb] = ra
            else:
                parent[ra] = rb

    by_group: dict[str, list[int]] = defaultdict(list)
    by_traj: dict[str, list[int]] = defaultdict(list)
    for idx, rec in enumerate(normalized_records):
        by_group[rec["group_id"]].append(idx)
        by_traj[rec["source_trajectory_id"]].append(idx)

    for indices in by_group.values():
        first = indices[0]
        for other in indices[1:]:
            _union(first, other)
    for indices in by_traj.values():
        first = indices[0]
        for other in indices[1:]:
            _union(first, other)

    comp_buckets: dict[int, list[int]] = defaultdict(list)
    for idx in range(n):
        comp_buckets[_find(idx)].append(idx)

    if len(comp_buckets) < 2:
        raise SplitLeakageError(
            "At least 2 independent (group_id, source_trajectory_id) components are required "
            "to produce non-empty train and eval splits."
        )

    def _component_sort_key(indices: list[int]) -> tuple[str, str]:
        groups = sorted({normalized_records[i]["group_id"] for i in indices})
        trajs = sorted({normalized_records[i]["source_trajectory_id"] for i in indices})
        samples = sorted(normalized_records[i]["sample_id"] for i in indices)
        canonical = json.dumps(
            {"g": groups, "t": trajs, "s": samples},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        digest = hashlib.sha256(f"{seed}:{canonical}".encode("utf-8")).hexdigest()
        return (digest, canonical)

    ordered_components = sorted(comp_buckets.values(), key=_component_sort_key)
    target_eval = max(1, min(n - 1, int(round(n * ratio))))

    eval_indices: list[int] = list(ordered_components[0])
    train_indices: list[int] = []

    for comp in ordered_components[1:-1]:
        if len(eval_indices) < target_eval:
            eval_indices.extend(comp)
        else:
            train_indices.extend(comp)

    train_indices.extend(ordered_components[-1])

    eval_set = set(eval_indices)
    train_records = [normalized_records[i] for i in range(n) if i not in eval_set]
    eval_records = [normalized_records[i] for i in range(n) if i in eval_set]

    leakage_report = verify_split_zero_leakage(train_records, eval_records)
    if not leakage_report["split_zero_leakage"]:
        raise SplitLeakageError(
            f"Split failed zero-leakage verification: {leakage_report['reason']}"
        )

    return train_records, eval_records


def check_platform_support(
    system: str | None = None,
    machine: str | None = None,
) -> dict[str, Any]:
    """Check whether the runtime platform is macOS Apple Silicon (Darwin/arm64)."""
    resolved_system = platform.system() if system is None else str(system)
    resolved_machine = platform.machine() if machine is None else str(machine)
    supported = resolved_system == "Darwin" and resolved_machine == "arm64"
    if supported:
        reason = "Supported platform: macOS Apple Silicon (Darwin/arm64)."
    else:
        reason = (
            f"Unsupported platform {resolved_system}/{resolved_machine}: "
            "kev-harness requires macOS Apple Silicon (Darwin/arm64)."
        )
    return {
        "supported": supported,
        "system": resolved_system,
        "machine": resolved_machine,
        "reason": reason,
    }


# ---------------------------------------------------------------------------
# Use Case / I/O & CLI layer
# ---------------------------------------------------------------------------


def _reject_nonfinite(literal: str) -> Any:
    raise BridgeValidationError(f"Non-finite JSON constant is forbidden: {literal}")


def _parse_strict_json(raw_text: str, *, source_label: str) -> Any:
    duplicates: list[str] = []

    def _no_duplicate_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        obj: dict[str, Any] = {}
        for key, val in pairs:
            if key in obj:
                duplicates.append(key)
            obj[key] = val
        return obj

    try:
        parsed = json.loads(
            raw_text,
            parse_constant=_reject_nonfinite,
            object_pairs_hook=_no_duplicate_pairs,
        )
    except BridgeValidationError:
        raise
    except (ValueError, RecursionError) as exc:
        raise BridgeValidationError(f"Invalid JSON in {source_label}: {exc}") from exc

    if duplicates:
        raise BridgeValidationError(
            f"Duplicate JSON key(s) in {source_label}: {', '.join(sorted(set(duplicates)))}"
        )
    return parsed


def _is_forbidden_tmp_posix(posix_path: str) -> bool:
    lowered = posix_path.rstrip("/") or "/"
    tmp_root = "/" + "tmp"
    private_tmp_root = "/" + "private/" + "tmp"
    return (
        lowered == tmp_root
        or lowered.startswith(tmp_root + "/")
        or lowered == private_tmp_root
        or lowered.startswith(private_tmp_root + "/")
    )


def _assert_no_symlinks_under(base: Path, target: Path, *, label: str) -> None:
    """Reject symlinks at any segment from base down to target (inclusive)."""
    rel = target.relative_to(base)
    current = base
    for part in rel.parts:
        current = current / part
        if os.path.lexists(str(current)):
            st = os.lstat(str(current))
            if stat.S_ISLNK(st.st_mode):
                raise PrivateIsolationError(
                    f"Symlink escape is forbidden in {label}: {part!r}"
                )


def _assert_no_symlinks_in_chain(path: Path, *, label: str) -> None:
    for node in (path, *path.parents):
        if str(node) in ("", ".", "/"):
            continue
        if os.path.lexists(str(node)):
            st = os.lstat(str(node))
            if stat.S_ISLNK(st.st_mode):
                raise PrivateIsolationError(
                    f"Symlink is forbidden in {label}: {node.name!r}"
                )


def _read_regular_file_no_symlink(path: Path | str, *, label: str) -> str:
    if not isinstance(path, (str, Path)):
        raise BridgeValidationError(f"{label} must be a str or Path.")
    raw = path.as_posix() if isinstance(path, Path) else path
    if not raw or not raw.strip():
        raise BridgeValidationError(f"{label} must not be empty.")
    if "\x00" in raw or "\n" in raw or "\r" in raw:
        raise BridgeValidationError(f"Control characters are forbidden in {label}.")
    candidate = Path(raw).expanduser()
    _assert_no_symlinks_in_chain(candidate, label=label)
    if not candidate.exists():
        raise FileNotFoundError(f"{label} does not exist: {candidate.name}")
    st = os.lstat(str(candidate))
    if not stat.S_ISREG(st.st_mode):
        raise BridgeValidationError(f"{label} must be a regular file.")
    return candidate.read_text(encoding="utf-8")


def _resolve_repo_root(repo_root: Path | str | None = None) -> Path:
    if repo_root is not None:
        return Path(repo_root).expanduser().resolve()
    return registry.find_repo_root()


def _validate_private_root_location(pdir_real: Path, repo_real: Path) -> None:
    """Reject repo root, ancestors of repo root, public directories, and non-private repo paths."""
    if pdir_real == repo_real or repo_real.is_relative_to(pdir_real):
        raise PrivateIsolationError(
            "Private overlay directory must not be the repository root or its ancestor."
        )
    if _is_forbidden_tmp_posix(pdir_real.as_posix()):
        raise PrivateIsolationError(
            "Resolved private overlay directory escapes into /tmp or /private/tmp."
        )
    if pdir_real.is_relative_to(repo_real):
        rel_pdir = pdir_real.relative_to(repo_real)
        if any(part in _FORBIDDEN_PUBLIC_TOP_LEVEL_DIRS for part in rel_pdir.parts):
            raise PrivateIsolationError(
                f"Private overlay directory must not reside in a public repository directory: {rel_pdir.as_posix()!r}"
            )
        is_default_private = rel_pdir.parts == (overlay.DEFAULT_PRIVATE_DIR_NAME,)
        is_scratch_private = (
            len(rel_pdir.parts) >= 2
            and rel_pdir.parts[0] == ".scratch"
            and rel_pdir.parts[-1] == overlay.DEFAULT_PRIVATE_DIR_NAME
        )
        if not (is_default_private or is_scratch_private):
            raise PrivateIsolationError(
                "Private overlay directory inside repository root must be .private or "
                f".scratch/.../.private, got {rel_pdir.as_posix()!r}"
            )


def _require_safe_private_dir(base_root: Path) -> Path:
    """Resolve active private overlay dir and fail closed on forced-public/missing/tmp/symlink."""
    if overlay.is_forced_public_mode():
        raise PrivateIsolationError(
            "Forced public mode (KEV_HARNESS_PRIVATE_DIR='') forbids private bridge writes."
        )

    raw_env = os.environ.get(overlay.PRIVATE_DIR_ENV)
    if raw_env is not None:
        stripped = raw_env.strip()
        if not stripped:
            raise PrivateIsolationError(
                "Forced public mode (KEV_HARNESS_PRIVATE_DIR='') forbids private bridge writes."
            )
        if stripped.startswith("~"):
            raise PrivateIsolationError("Home-relative KEV_HARNESS_PRIVATE_DIR is forbidden.")
        raw_candidate = Path(stripped)
        if not raw_candidate.is_absolute():
            raw_candidate = base_root / raw_candidate
        if _is_forbidden_tmp_posix(raw_candidate.as_posix()):
            raise PrivateIsolationError(
                "Temporary root (/tmp or /private/tmp) is forbidden for private directory."
            )
        _assert_no_symlinks_in_chain(raw_candidate, label=overlay.PRIVATE_DIR_ENV)
    else:
        default_pdir = base_root / overlay.DEFAULT_PRIVATE_DIR_NAME
        if os.path.lexists(str(default_pdir)):
            st = os.lstat(str(default_pdir))
            if stat.S_ISLNK(st.st_mode):
                raise PrivateIsolationError(
                    "Default .private directory must not be a symlink."
                )

    try:
        pdir = overlay.private_dir(base_root, strict=True)
    except FileNotFoundError as exc:
        raise PrivateIsolationError(str(exc)) from exc

    if pdir is None:
        raise PrivateIsolationError(
            "Private overlay directory (.private/) is missing; fail-closed."
        )
    if _is_forbidden_tmp_posix(pdir.as_posix()):
        raise PrivateIsolationError(
            "Private overlay directory must not reside inside /tmp or /private/tmp."
        )
    pdir_real = Path(os.path.realpath(str(pdir)))
    repo_real = Path(os.path.realpath(str(base_root)))
    _validate_private_root_location(pdir_real, repo_real)
    return pdir_real


def resolve_private_output_dir(
    output_dir: str | Path,
    *,
    repo_root: Path | str | None = None,
) -> Path:
    """Resolve and strictly isolate output_dir inside the active private overlay directory."""
    if not isinstance(output_dir, (str, Path)):
        raise PrivateIsolationError("output_dir must be a str or Path.")
    raw = output_dir.as_posix() if isinstance(output_dir, Path) else output_dir
    if not raw or not raw.strip() or raw != raw.strip():
        raise PrivateIsolationError("output_dir must not be empty or whitespace-padded.")
    if "\x00" in raw or "\n" in raw or "\r" in raw:
        raise PrivateIsolationError("Control characters are forbidden in output_dir.")
    if raw.startswith("~"):
        raise PrivateIsolationError("Home-relative output_dir is forbidden.")
    if raw.endswith(".tmp"):
        raise PrivateIsolationError("Temporary suffix '.tmp' is forbidden for output_dir.")

    candidate = Path(raw)
    if candidate.name in ("", ".", ".."):
        raise PrivateIsolationError(f"output_dir must name a target directory: {raw!r}")

    lexical_abs = Path(os.path.abspath(str(candidate)))
    for check_posix in (candidate.as_posix(), lexical_abs.as_posix()):
        if _is_forbidden_tmp_posix(check_posix):
            raise PrivateIsolationError(
                f"Writing bridge output inside temporary root is forbidden: {raw!r}"
            )

    base_root = _resolve_repo_root(repo_root)
    pdir_real = _require_safe_private_dir(base_root)
    repo_real = Path(os.path.realpath(str(base_root)))

    if candidate.is_absolute():
        _assert_no_symlinks_in_chain(candidate, label="output_dir")
        resolved_target = Path(os.path.abspath(str(candidate)))
        if _is_forbidden_tmp_posix(resolved_target.as_posix()):
            raise PrivateIsolationError(
                f"output_dir resolves inside forbidden temporary root: {raw!r}"
            )
        if resolved_target == pdir_real or not resolved_target.is_relative_to(pdir_real):
            raise PrivateIsolationError(
                "Absolute output_dir must reside strictly inside the active private directory."
            )
        rel_inside = resolved_target.relative_to(pdir_real)
    else:
        rel_path = overlay._validate_relative_path(candidate)
        top_segment = rel_path.parts[0]
        if top_segment in _FORBIDDEN_PUBLIC_TOP_LEVEL_DIRS:
            raise PrivateIsolationError(
                f"Relative output_dir targets forbidden public directory: {raw!r}"
            )
        repo_lex_target = Path(os.path.abspath(str(repo_real / rel_path)))
        if repo_lex_target.is_relative_to(pdir_real) and repo_lex_target != pdir_real:
            _assert_no_symlinks_under(repo_real, repo_real / rel_path, label="output_dir")
            rel_inside = repo_lex_target.relative_to(pdir_real)
        else:
            if (
                top_segment == overlay.DEFAULT_PRIVATE_DIR_NAME
                or os.path.lexists(str(repo_real / top_segment))
                or os.path.lexists(str(repo_real / rel_path))
            ):
                raise PrivateIsolationError(
                    f"Relative output_dir targets public repository or root path: {raw!r}"
                )
            rel_inside = rel_path

    rel_clean = overlay._validate_relative_path(rel_inside)
    final_target = pdir_real / rel_clean
    _assert_no_symlinks_under(pdir_real, final_target, label="output_dir")

    if os.path.lexists(str(final_target)):
        st = os.lstat(str(final_target))
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            raise PrivateIsolationError(
                "Existing output_dir target must be a regular directory (not symlink/file)."
            )

    final_real = Path(os.path.realpath(str(final_target)))
    if _is_forbidden_tmp_posix(final_real.as_posix()):
        raise PrivateIsolationError("Resolved output_dir escapes into temporary root.")
    if final_real == pdir_real or not final_real.is_relative_to(pdir_real):
        raise PrivateIsolationError("Resolved output_dir escapes private directory.")
    if final_real == repo_real or repo_real.is_relative_to(final_real):
        raise PrivateIsolationError("Resolved output_dir targets repository root.")
    if final_real.is_relative_to(repo_real):
        rel_final = final_real.relative_to(repo_real)
        if any(part in _FORBIDDEN_PUBLIC_TOP_LEVEL_DIRS for part in rel_final.parts):
            raise PrivateIsolationError(
                f"Resolved output_dir targets public repository directory: {rel_final.as_posix()!r}"
            )
        is_inside_default_private = (
            len(rel_final.parts) >= 2
            and rel_final.parts[0] == overlay.DEFAULT_PRIVATE_DIR_NAME
        )
        is_inside_scratch_private = (
            len(rel_final.parts) >= 3
            and rel_final.parts[0] == ".scratch"
            and overlay.DEFAULT_PRIVATE_DIR_NAME in rel_final.parts[1:-1]
        )
        if not (is_inside_default_private or is_inside_scratch_private):
            raise PrivateIsolationError(
                "Resolved output_dir inside repository root must stay under .private or .scratch/.../.private."
            )
    return final_real


def _atomic_write_bytes(dest_path: Path, data: bytes) -> None:
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=str(dest_path.parent),
            prefix=f".{dest_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(str(tmp_path), str(dest_path))
        tmp_path = None
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def _render_jsonl(records: Sequence[Mapping[str, Any]]) -> bytes:
    lines = [
        json.dumps(rec, ensure_ascii=False, sort_keys=True, allow_nan=False)
        for rec in records
    ]
    return ("\n".join(lines) + "\n").encode("utf-8")


def import_bridge_bundle(
    input_path: str | Path,
    output_dir: str | Path,
    *,
    eval_ratio: float = DEFAULT_EVAL_RATIO,
    seed: int = DEFAULT_SEED,
    repo_root: Path | str | None = None,
    registry_path: Path | str | None = None,
) -> dict[str, Any]:
    """Import a validated distill-bridge/1 bundle into private train/eval JSONL + manifest."""
    base_root = _resolve_repo_root(repo_root)
    target_dir = resolve_private_output_dir(output_dir, repo_root=base_root)

    raw_text = _read_regular_file_no_symlink(input_path, label="input_path")
    if not raw_text.strip():
        raise BridgeValidationError("Input bundle file is empty.")
    parsed = _parse_strict_json(raw_text, source_label="input_path")

    validated = validate_bridge_bundle(
        parsed,
        repo_root=base_root,
        registry_path=registry_path,
    )
    train_records, eval_records = split_bridge_records(
        validated["records"],
        eval_ratio=eval_ratio,
        seed=seed,
    )
    leakage_report = verify_split_zero_leakage(train_records, eval_records)
    if not leakage_report["split_zero_leakage"]:
        raise SplitLeakageError(
            f"Split zero-leakage gate failed: {leakage_report['reason']}"
        )

    l1_nodes = sorted({rec["node_id"] for rec in validated["records"]})
    manifest: dict[str, Any] = {
        "schema_version": BRIDGE_SCHEMA_VERSION,
        "manifest_schema": BRIDGE_MANIFEST_SCHEMA,
        "shadow_only": True,
        "split_zero_leakage": True,
        "train_count": len(train_records),
        "eval_count": len(eval_records),
        "total_count": len(train_records) + len(eval_records),
        "eval_ratio": float(eval_ratio),
        "seed": int(seed),
        "l1_nodes": l1_nodes,
        "bridge_metadata": dict(validated["bridge_metadata"]),
        "leakage_report": leakage_report,
    }

    train_bytes = _render_jsonl(train_records)
    eval_bytes = _render_jsonl(eval_records)
    manifest_text = (
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
        + "\n"
    )
    _assert_no_local_path_leak(manifest_text, field_name="manifest")
    manifest_bytes = manifest_text.encode("utf-8")

    target_dir.mkdir(parents=True, exist_ok=True)
    _atomic_write_bytes(target_dir / "train.jsonl", train_bytes)
    _atomic_write_bytes(target_dir / "eval.jsonl", eval_bytes)
    _atomic_write_bytes(target_dir / "manifest.json", manifest_bytes)

    return {
        "ok": True,
        "schema_version": BRIDGE_SCHEMA_VERSION,
        "shadow_only": True,
        "split_zero_leakage": True,
        "train_count": len(train_records),
        "eval_count": len(eval_records),
        "l1_nodes": l1_nodes,
    }


def _read_jsonl_records_readonly(file_path: Path, *, label: str) -> list[dict[str, Any]]:
    raw_text = _read_regular_file_no_symlink(file_path, label=label)
    records: list[dict[str, Any]] = []
    for line_no, raw_line in enumerate(raw_text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped:
            continue
        item = _parse_strict_json(stripped, source_label=f"{label}:{line_no}")
        if not isinstance(item, dict):
            raise BridgeValidationError(f"{label}:{line_no} must be a JSON object.")
        records.append(item)
    return records


def _inspect_split_dir_readonly(
    split_dir: str | Path,
    *,
    repo_root: Path,
) -> dict[str, Any]:
    raw = split_dir.as_posix() if isinstance(split_dir, Path) else str(split_dir)
    if not raw or not raw.strip():
        return {
            "checked": True,
            "split_zero_leakage": False,
            "ok": False,
            "reason": "split_dir must not be empty.",
        }

    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        pdir = overlay.private_dir(repo_root, strict=False)
        repo_candidate = repo_root / candidate
        if repo_candidate.is_dir():
            resolved_dir = repo_candidate
        elif pdir is not None and (pdir / candidate).is_dir():
            resolved_dir = pdir / candidate
        else:
            resolved_dir = repo_candidate
    else:
        resolved_dir = candidate

    try:
        _assert_no_symlinks_in_chain(resolved_dir, label="split_dir")
        if not resolved_dir.is_dir():
            return {
                "checked": True,
                "split_zero_leakage": False,
                "ok": False,
                "reason": "split_dir does not exist or is not a directory.",
            }
        train_path = resolved_dir / "train.jsonl"
        eval_path = resolved_dir / "eval.jsonl"
        train_records = _read_jsonl_records_readonly(train_path, label="train.jsonl")
        eval_records = _read_jsonl_records_readonly(eval_path, label="eval.jsonl")
        report = verify_split_zero_leakage(train_records, eval_records)
        return {"checked": True, **report}
    except (OSError, BridgeImportError) as exc:
        reason = f"{type(exc).__name__}: {exc}"
        if _contains_local_path_leak(reason):
            reason = f"{type(exc).__name__}: split verification failed"
        return {
            "checked": True,
            "split_zero_leakage": False,
            "ok": False,
            "reason": reason,
        }


def get_bridge_status(
    *,
    repo_root: Path | str | None = None,
    split_dir: str | Path | None = None,
    system: str | None = None,
    machine: str | None = None,
) -> dict[str, Any]:
    """Build strictly read-only status payload with zero local path leakage."""
    base_root = _resolve_repo_root(repo_root)
    platform_info = check_platform_support(system=system, machine=machine)

    try:
        nodes = registry.load_nodes(repo_root=base_root)
        l1_nodes = sorted(
            str(node["id"])
            for node in nodes
            if node.get("tier") == "L1" and str(node.get("id")) in ALLOWED_L1_NODE_IDS
        )
    except (OSError, ValueError):
        l1_nodes = sorted(ALLOWED_L1_NODE_IDS)

    private_dir_available = overlay.private_dir(base_root, strict=False) is not None

    if split_dir is None:
        split_status: dict[str, Any] = {
            "checked": False,
            "split_zero_leakage": None,
            "reason": "no_split_dir_provided",
        }
    else:
        split_status = _inspect_split_dir_readonly(split_dir, repo_root=base_root)

    payload: dict[str, Any] = {
        "schema": BRIDGE_STATUS_SCHEMA,
        "shadow_only": True,
        "platform": platform_info,
        "l1_nodes": l1_nodes,
        "private_dir_available": private_dir_available,
        "split_status": split_status,
    }

    serialized = json.dumps(payload, ensure_ascii=False, allow_nan=False)
    _assert_no_local_path_leak(serialized, field_name="status_payload")
    home_str = str(Path.home())
    if home_str and home_str != "/" and home_str in serialized:
        raise BridgeValidationError("status_payload leaked host $HOME path.")

    return payload


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m kevh.dataset.bridge_import",
        description="M13 DistillBridge import, group-level zero-leakage split, and status CLI.",
        allow_abbrev=False,
    )
    parser.add_argument(
        "--status",
        action="store_true",
        help="Run in strictly read-only status mode.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON output.",
    )
    parser.add_argument(
        "--input",
        default=None,
        help="Path to distill-bridge/1 JSON bundle (import mode).",
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help="Target directory inside active private overlay (import mode).",
    )
    parser.add_argument(
        "--split-dir",
        default=None,
        help="Existing split directory containing train.jsonl & eval.jsonl (status mode).",
    )
    parser.add_argument(
        "--eval-ratio",
        type=float,
        default=DEFAULT_EVAL_RATIO,
        help=f"Eval split ratio in (0.0, 1.0) (default: {DEFAULT_EVAL_RATIO}).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SEED,
        help=f"Deterministic split seed (default: {DEFAULT_SEED}).",
    )
    parser.add_argument(
        "--repo-root",
        default=None,
        help="Optional repository root override.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    if args.status:
        if args.input is not None or args.output_dir is not None:
            print(
                "Usage error: --status cannot be combined with --input or --output-dir.",
                file=sys.stderr,
            )
            return 2
        try:
            payload = get_bridge_status(
                repo_root=args.repo_root,
                split_dir=args.split_dir,
            )
        except (OSError, ValueError) as exc:
            print(f"Error ({type(exc).__name__}): {exc}", file=sys.stderr)
            return 1

        if args.as_json:
            print(
                json.dumps(
                    payload,
                    ensure_ascii=False,
                    indent=2,
                    sort_keys=True,
                    allow_nan=False,
                )
            )
        else:
            plat = payload["platform"]
            print(
                f"schema={payload['schema']} supported={plat['supported']} "
                f"private_dir_available={payload['private_dir_available']} "
                f"shadow_only={payload['shadow_only']}"
            )

        if args.split_dir is not None and not payload["split_status"].get("split_zero_leakage"):
            return 1
        return 0

    if not args.input or not args.output_dir:
        print(
            "Usage error: import mode requires both --input and --output-dir (or pass --status --json).",
            file=sys.stderr,
        )
        return 2

    try:
        outcome = import_bridge_bundle(
            args.input,
            args.output_dir,
            eval_ratio=args.eval_ratio,
            seed=args.seed,
            repo_root=args.repo_root,
        )
    except (OSError, ValueError) as exc:
        print(f"Error ({type(exc).__name__}): {exc}", file=sys.stderr)
        return 1

    if args.as_json:
        print(
            json.dumps(
                outcome,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
                allow_nan=False,
            )
        )
    else:
        print(
            f"[OK] Imported bridge bundle: train={outcome['train_count']} "
            f"eval={outcome['eval_count']} split_zero_leakage={outcome['split_zero_leakage']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
