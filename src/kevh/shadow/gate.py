"""Strict node gating, immutable safety flags, structured whitelists, and score/confidence separation for Shadow Mode."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from functools import lru_cache
import hashlib
import math
from pathlib import Path
import re
from types import MappingProxyType
from typing import Any, Mapping, Sequence

from kevh import redline, registry, secrets
from kevh.redline import RedlineViolation
from kevh.secrets import SecretPattern


def resolve_shadow_allowed_nodes(
    repo_root: Path | str | None = None,
    *,
    path: Path | str | None = None,
) -> frozenset[str]:
    """Derive Shadow Mode allowed node IDs dynamically from effective L1 nodes.

    Nodes explicitly marked ``"shadow_allowed": False`` are excluded.
    Delegates to ``registry.load_nodes()`` / ``registry.l1_nodes()`` so forced
    public mode (``KEV_HARNESS_PRIVATE_DIR=""``) excludes ``*.local.json``
    overlays while unset or active overlay modes include valid local/overlay
    nodes consistently with ``redline.assert_l1()``.
    """
    nodes = (
        registry.l1_nodes(registry.load_nodes(repo_root=repo_root, path=path))
        if path is not None
        else registry.l1_nodes(repo_root=repo_root)
    )

    return frozenset(
        str(node["id"])
        for node in nodes
        if isinstance(node.get("id"), str)
        and node["id"].strip()
        and node.get("shadow_allowed") is not False
    )


def _default_shadow_allowed_nodes() -> frozenset[str]:
    try:
        return resolve_shadow_allowed_nodes()
    except FileNotFoundError:
        return frozenset()


SHADOW_ALLOWED_NODES: frozenset[str] = _default_shadow_allowed_nodes()

FIXED_SHADOW_FLAGS: Mapping[str, bool] = MappingProxyType(
    {
        "shadow_only": True,
        "enables_l1_traffic": False,
        "decision_applied": False,
        "finding_c_permitted": False,
    }
)

ALLOWED_PRIMITIVES: frozenset[str] = frozenset({"choice", "noul", "score"})
ALLOWED_MODES: frozenset[str] = frozenset({"shadow", "l2_only"})
ALLOWED_L2_STATUSES: frozenset[str] = frozenset({"draft", "approved"})
ALLOWED_CHUNK_STATUSES: frozenset[str] = frozenset(
    {"draft", "approved", "deprecated", "superseded"}
)
ALLOWED_CHUNK_ANNOTATIONS: frozenset[str] = frozenset(
    {"draft", "approved", "supersedes", "superseded_by", "conflict_pending"}
)
ALLOWED_CONFLICT_NOTES: frozenset[str] = frozenset(
    {"可能衝突，待核准", "conflict_pending"}
)

AH05_FLAG_KEYS: frozenset[str] = frozenset(
    {
        "supersedes_annotated",
        "draft_annotated",
        "missing_supersedes",
        "missing_draft",
        "requires_supersedes",
        "has_supersedes",
        "has_draft",
    }
)
AH05_TAG_LIST_KEYS: frozenset[str] = frozenset({"annotations", "missing_annotations"})
AH05_REF_KEYS: frozenset[str] = frozenset({"supersedes", "superseded_by"})
AH05_CHUNK_KEYS: frozenset[str] = frozenset(
    {
        "input_chunks",
        "source_chunks",
        "retained_chunks",
        "selected_chunks",
    }
)

_CHUNK_STRUCTURED_KEYS: frozenset[str] = frozenset(
    {
        "id",
        "chunk_id",
        "status",
        "supersedes",
        "superseded_by",
        "annotations",
        "has_supersedes",
        "has_draft",
        "draft_omitted",
        "supersedes_omitted",
    }
)
_L2_SNAPSHOT_ALLOWED_KEYS: frozenset[str] = frozenset(
    {"label", "status", "conflict_note", "finding_c_permitted"}
)
_REPORT_TOP_LEVEL_KEYS: frozenset[str] = frozenset(
    {
        "node_id",
        "primitive",
        "mode",
        "l1_invoked",
        "rollback_active",
        "shadow_only",
        "enables_l1_traffic",
        "decision_applied",
        "finding_c_permitted",
        "abstained",
        "abstain_threshold",
        "answer_confidence",
        "score",
        "l1_pred_label",
        "pred_label",
        "l2_label",
        "ground_truth",
        "label",
        "agreed",
        "correct",
        "conflict_note",
        "l2_snapshot",
        "metadata",
        "timestamp",
    }
)

LABEL_RE = re.compile(r"^[A-Za-z0-9_.:/-]{1,64}$")
CHUNK_ID_RE = re.compile(r"^[A-Za-z0-9_.:/-]{1,64}$")
CHUNK_REF_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
ROLLBACK_REASON_RE = re.compile(
    r"^(?:shadow_observation_active|global_kill_switch:KEVH_L1_ENABLED|node_kill_switch:KEVH_NODE_[A-Za-z0-9_-]{1,32}_MODE)$"
)
_SUPERS_MARKER_RE = re.compile(r"\bsupersedes\b", re.IGNORECASE)
_DRAFT_MARKER_RE = re.compile(r"\bdraft\b", re.IGNORECASE)


@lru_cache(maxsize=4)
def _load_cached_patterns(patterns_path_str: str | None = None) -> tuple[SecretPattern, ...]:
    return tuple(secrets.load_patterns(patterns_path_str))


def scan_raw_strings(
    value: Any,
    *,
    patterns: Sequence[SecretPattern] | None = None,
    file_path: str = "<shadow>",
) -> list[dict[str, Any]]:
    """Recursively scan every raw string key and value with secrets.scan_text."""
    active_patterns = _load_cached_patterns(None) if patterns is None else patterns
    findings: list[dict[str, Any]] = []
    visited: set[int] = set()

    def _scan_str(text: str) -> None:
        if text:
            findings.extend(
                secrets.scan_text(
                    text,
                    patterns=active_patterns,
                    file_path=file_path,
                    allowed_url_prefixes=(),
                )
            )

    def _walk(node: Any) -> None:
        if node is None or isinstance(node, (bool, int, float)):
            return
        if isinstance(node, str):
            _scan_str(node)
            return
        if isinstance(node, (bytes, bytearray)):
            _scan_str(bytes(node).decode("utf-8", errors="replace"))
            return
        if isinstance(node, Path):
            _scan_str(str(node))
            return

        node_id = id(node)
        if node_id in visited:
            return
        visited.add(node_id)

        if isinstance(node, Mapping):
            for key, val in node.items():
                if isinstance(key, str):
                    _scan_str(key)
                elif isinstance(key, (bytes, bytearray)):
                    _scan_str(bytes(key).decode("utf-8", errors="replace"))
                elif key is not None and not isinstance(key, (bool, int, float)):
                    _scan_str(str(key))
                _walk(val)
            return
        if isinstance(node, (list, tuple, set, frozenset)):
            for item in node:
                _walk(item)
            return
        if hasattr(node, "__dict__"):
            _walk(vars(node))

    _walk(value)
    return findings


def compact_secret_findings(
    findings: Sequence[Mapping[str, Any]],
) -> tuple[Mapping[str, str], ...]:
    """Keep only deduplicated `(rule_id, redacted)` pairs; never store raw secret text."""
    seen: set[tuple[str, str]] = set()
    compacted: list[Mapping[str, str]] = []
    for item in findings:
        rule_id = str(item.get("rule_id", "")).strip()
        redacted = str(item.get("redacted", "***"))
        if not rule_id:
            continue
        sig = (rule_id, redacted)
        if sig in seen:
            continue
        seen.add(sig)
        compacted.append(MappingProxyType({"rule_id": rule_id, "redacted": redacted}))
    return tuple(compacted)


def _text_has_marker(text: str, marker: str) -> bool:
    if not text:
        return False
    if marker == "supersedes":
        return _SUPERS_MARKER_RE.search(text) is not None
    if marker == "draft":
        return _DRAFT_MARKER_RE.search(text) is not None
    return False


def sanitize_label(value: Any) -> str | None:
    """Validate and normalize a canonical label identifier; reject free text / source code."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        text = str(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            return None
        text = str(int(value)) if value.is_integer() else str(value)
    elif isinstance(value, str):
        text = value.strip()
    else:
        return None
    if text.lower() == "finding c":
        text = "finding_c"
    if not text or LABEL_RE.fullmatch(text) is None:
        return None
    return text


def sanitize_l2_status(value: Any) -> str | None:
    """Keep only canonical L2 status ('draft' or 'approved')."""
    if not isinstance(value, str):
        return None
    norm = value.strip().lower()
    return norm if norm in ALLOWED_L2_STATUSES else None


def sanitize_chunk_status(value: Any) -> str | None:
    """Keep only canonical chunk status ('draft'|'approved'|'deprecated'|'superseded')."""
    if not isinstance(value, str):
        return None
    norm = value.strip().lower()
    return norm if norm in ALLOWED_CHUNK_STATUSES else None


def sanitize_conflict_note(value: Any) -> str | None:
    """Keep only canonical conflict notes; reject arbitrary free text."""
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned if cleaned in ALLOWED_CONFLICT_NOTES else None


def sanitize_rollback_reason(value: Any) -> str | None:
    """Keep only structured rollback reason tokens."""
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned if ROLLBACK_REASON_RE.fullmatch(cleaned) is not None else None


def sanitize_chunk_id_with_count(value: Any) -> tuple[str | None, int]:
    """Validate a chunk identifier against CHUNK_ID_RE, hashing non-conforming strings."""
    if value is None:
        return None, 0
    if isinstance(value, bool):
        return None, 1
    if isinstance(value, int):
        text = str(value)
    elif isinstance(value, str):
        text = value.strip()
    else:
        return None, 1
    if not text:
        return None, 1
    if CHUNK_ID_RE.fullmatch(text) is not None:
        return text, 0
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]
    return f"chunk_{digest}", 1


def sanitize_chunk_ref_with_count(value: Any) -> tuple[str | list[str] | None, int]:
    """Validate supersedes / superseded_by identifiers against CHUNK_REF_RE."""
    if value is None:
        return None, 0
    if isinstance(value, bool):
        return None, 1
    if isinstance(value, (str, int)):
        text = str(value).strip()
        if CHUNK_REF_RE.fullmatch(text) is not None:
            return text, 0
        return None, 1
    if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        kept: list[str] = []
        dropped = 0
        for item in value:
            if isinstance(item, bool) or not isinstance(item, (str, int)):
                dropped += 1
                continue
            text = str(item).strip()
            if CHUNK_REF_RE.fullmatch(text) is not None:
                if text not in kept:
                    kept.append(text)
            else:
                dropped += 1
        return (kept if kept else None), dropped
    return None, 1


def sanitize_annotations_with_count(value: Any) -> tuple[list[str] | None, int]:
    """Keep only canonical annotation tags in ALLOWED_CHUNK_ANNOTATIONS."""
    if value is None:
        return None, 0
    kept: list[str] = []
    dropped = 0

    def _add_tag(raw_tag: str) -> None:
        nonlocal dropped
        norm = raw_tag.strip().lower()
        if norm in ALLOWED_CHUNK_ANNOTATIONS:
            if norm not in kept:
                kept.append(norm)
        else:
            dropped += 1

    if isinstance(value, str):
        _add_tag(value)
    elif isinstance(value, Mapping):
        for key, flag in value.items():
            if not isinstance(key, str):
                dropped += 1
                continue
            k_norm = key.strip().lower()
            mapped = (
                "draft"
                if k_norm == "has_draft"
                else ("supersedes" if k_norm == "has_supersedes" else k_norm)
            )
            if mapped not in ALLOWED_CHUNK_ANNOTATIONS:
                dropped += 1
                continue
            if flag is True and mapped not in kept:
                kept.append(mapped)
    elif isinstance(value, (Sequence, set, frozenset)) and not isinstance(
        value, (bytes, bytearray)
    ):
        for item in value:
            if isinstance(item, str):
                _add_tag(item)
            else:
                dropped += 1
    else:
        return None, 1

    return (kept if kept else None), dropped


def project_l2_snapshot_with_count(value: Any) -> tuple[dict[str, Any], int]:
    """Project L2 output onto the strict 4-field whitelist without mutating the input."""
    dropped = 0
    label: str | None = None
    status: str | None = None
    conflict_note: str | None = None

    if isinstance(value, Mapping):
        for label_key in ("label", "finding", "decision", "pred_label"):
            raw_lbl = value.get(label_key)
            if raw_lbl is not None:
                label = sanitize_label(raw_lbl)
                if label is None:
                    dropped += 1
                break

        raw_status = value.get("status")
        if raw_status is not None:
            status = sanitize_l2_status(raw_status)
            if status is None:
                dropped += 1

        raw_note = value.get("conflict_note")
        if raw_note is not None:
            conflict_note = sanitize_conflict_note(raw_note)
            if conflict_note is None:
                dropped += 1

        raw_fc = value.get("finding_c_permitted")
        if raw_fc is not None and raw_fc is not False:
            dropped += 1

        for key in value.keys():
            if str(key) not in _L2_SNAPSHOT_ALLOWED_KEYS:
                dropped += 1
    elif value is not None:
        label = sanitize_label(value)
        if label is None:
            dropped += 1

    return (
        {
            "label": label,
            "status": status,
            "conflict_note": conflict_note,
            "finding_c_permitted": False,
        },
        dropped,
    )


def project_l2_snapshot(value: Any) -> dict[str, Any]:
    """Return strictly whitelisted L2 snapshot dictionary."""
    projected, _ = project_l2_snapshot_with_count(value)
    return projected


def project_chunk_metadata_with_count(
    chunk: Any,
    *,
    derive_flags: bool = False,
) -> tuple[dict[str, Any], int]:
    """Project one chunk onto strictly whitelisted structured metadata fields."""
    if isinstance(chunk, (bytes, bytearray)):
        if not derive_flags:
            return {}, 1
        raw_text = bytes(chunk).decode("utf-8", errors="replace")
        return (
            {
                "has_supersedes": _text_has_marker(raw_text, "supersedes"),
                "has_draft": _text_has_marker(raw_text, "draft"),
            },
            1,
        )
    if isinstance(chunk, str):
        if not derive_flags:
            return {}, 1
        return (
            {
                "has_supersedes": _text_has_marker(chunk, "supersedes"),
                "has_draft": _text_has_marker(chunk, "draft"),
            },
            1,
        )

    dropped = 0
    body_texts: list[str] = []

    if isinstance(chunk, Mapping):
        for key, val in chunk.items():
            key_str = str(key)
            if key_str not in _CHUNK_STRUCTURED_KEYS:
                dropped += 1
                if derive_flags:
                    if isinstance(val, str):
                        body_texts.append(val)
                    elif isinstance(val, (bytes, bytearray)):
                        body_texts.append(bytes(val).decode("utf-8", errors="replace"))
    elif hasattr(chunk, "__dict__"):
        for key, val in vars(chunk).items():
            if key not in _CHUNK_STRUCTURED_KEYS:
                dropped += 1
                if derive_flags:
                    if isinstance(val, str):
                        body_texts.append(val)
                    elif isinstance(val, (bytes, bytearray)):
                        body_texts.append(bytes(val).decode("utf-8", errors="replace"))

    projected: dict[str, Any] = {}

    raw_id = extract_prediction_value(chunk, "id", None)
    if raw_id is None:
        raw_id = extract_prediction_value(chunk, "chunk_id", None)
    if raw_id is not None:
        clean_id, id_dropped = sanitize_chunk_id_with_count(raw_id)
        dropped += id_dropped
        if clean_id is not None:
            projected["id"] = clean_id

    raw_status = extract_prediction_value(chunk, "status", None)
    if raw_status is not None:
        clean_status = sanitize_chunk_status(raw_status)
        if clean_status is not None:
            projected["status"] = clean_status
        else:
            dropped += 1

    for rel_key in ("supersedes", "superseded_by"):
        raw_rel = extract_prediction_value(chunk, rel_key, None)
        if raw_rel is not None:
            clean_rel, rel_dropped = sanitize_chunk_ref_with_count(raw_rel)
            dropped += rel_dropped
            if clean_rel is not None:
                projected[rel_key] = clean_rel

    raw_ann = extract_prediction_value(chunk, "annotations", None)
    if raw_ann is not None:
        clean_ann, ann_dropped = sanitize_annotations_with_count(raw_ann)
        dropped += ann_dropped
        if clean_ann is not None:
            projected["annotations"] = clean_ann

    for omit_key in ("draft_omitted", "supersedes_omitted"):
        raw_omit = extract_prediction_value(chunk, omit_key, None)
        if raw_omit is not None:
            if isinstance(raw_omit, bool):
                projected[omit_key] = raw_omit
            else:
                dropped += 1

    explicit_has_supersedes = extract_prediction_value(chunk, "has_supersedes", None)
    explicit_has_draft = extract_prediction_value(chunk, "has_draft", None)

    if derive_flags:
        if explicit_has_supersedes is not None and not isinstance(explicit_has_supersedes, bool):
            dropped += 1
        if explicit_has_draft is not None and not isinstance(explicit_has_draft, bool):
            dropped += 1

        ann_list = projected.get("annotations", ())
        text_has_supersedes = any(_text_has_marker(t, "supersedes") for t in body_texts)
        text_has_draft = any(_text_has_marker(t, "draft") for t in body_texts)

        projected["has_supersedes"] = bool(
            (explicit_has_supersedes is True)
            or bool(projected.get("supersedes"))
            or bool(projected.get("superseded_by"))
            or ("supersedes" in ann_list)
            or text_has_supersedes
        )
        projected["has_draft"] = bool(
            (explicit_has_draft is True)
            or projected.get("status") == "draft"
            or ("draft" in ann_list)
            or text_has_draft
        )
    else:
        for flag_key, flag_val in (
            ("has_supersedes", explicit_has_supersedes),
            ("has_draft", explicit_has_draft),
        ):
            if flag_val is not None:
                if isinstance(flag_val, bool):
                    projected[flag_key] = flag_val
                else:
                    dropped += 1

    return projected, dropped


def project_chunks_with_count(
    chunks: Any,
    *,
    derive_flags: bool = False,
) -> tuple[list[dict[str, Any]], int]:
    """Project a sequence of chunks onto strictly whitelisted metadata dictionaries."""
    if not isinstance(chunks, Sequence) or isinstance(chunks, (str, bytes, bytearray)):
        return [], 1
    out: list[dict[str, Any]] = []
    dropped = 0
    for chunk in chunks:
        clean_chunk, chunk_dropped = project_chunk_metadata_with_count(
            chunk,
            derive_flags=derive_flags,
        )
        out.append(clean_chunk)
        dropped += chunk_dropped
    return out, dropped


def project_metadata_with_count(
    metadata: Any,
    *,
    derive_chunk_flags: bool = False,
) -> tuple[dict[str, Any], int]:
    """Project report metadata onto strictly whitelisted structured fields."""
    if not isinstance(metadata, Mapping):
        return {}, (0 if metadata is None else 1)

    projected: dict[str, Any] = {}
    dropped = 0

    for raw_key, val in metadata.items():
        key = str(raw_key)
        if key == "status":
            clean_status = sanitize_chunk_status(val)
            if clean_status is not None:
                projected["status"] = clean_status
            elif val is not None:
                dropped += 1
        elif key == "rollback_reason":
            clean_reason = sanitize_rollback_reason(val)
            if clean_reason is not None:
                projected["rollback_reason"] = clean_reason
            elif val is not None:
                dropped += 1
        elif key in AH05_FLAG_KEYS:
            if isinstance(val, bool):
                projected[key] = val
            elif val is not None:
                dropped += 1
        elif key in AH05_TAG_LIST_KEYS:
            clean_ann, ann_dropped = sanitize_annotations_with_count(val)
            dropped += ann_dropped
            if clean_ann is not None:
                projected[key] = clean_ann
        elif key in AH05_REF_KEYS:
            clean_ref, ref_dropped = sanitize_chunk_ref_with_count(val)
            dropped += ref_dropped
            if clean_ref is not None:
                projected[key] = clean_ref
        elif key in AH05_CHUNK_KEYS:
            if val is None:
                continue
            clean_chunks, chunk_dropped = project_chunks_with_count(
                val,
                derive_flags=derive_chunk_flags,
            )
            dropped += chunk_dropped
            if isinstance(val, Sequence) and not isinstance(val, (str, bytes, bytearray)):
                projected[key] = clean_chunks
        else:
            dropped += 1

    return projected, dropped


def project_log_record(raw_payload: Mapping[str, Any]) -> tuple[dict[str, Any], int]:
    """Project an arbitrary record mapping onto the strict ShadowComparisonReport log schema."""
    if not isinstance(raw_payload, Mapping):
        raise ValueError(f"Record must be a mapping, got {type(raw_payload).__name__}.")

    projected: dict[str, Any] = {}
    dropped = 0

    for raw_key, val in raw_payload.items():
        key = str(raw_key)
        if key not in _REPORT_TOP_LEVEL_KEYS:
            dropped += 1
            continue

        if key == "node_id":
            projected["node_id"] = str(val)
        elif key in FIXED_SHADOW_FLAGS:
            projected[key] = FIXED_SHADOW_FLAGS[key]
        elif key == "primitive":
            if isinstance(val, str) and val in ALLOWED_PRIMITIVES:
                projected["primitive"] = val
            elif val is not None:
                dropped += 1
        elif key == "mode":
            if isinstance(val, str) and val in ALLOWED_MODES:
                projected["mode"] = val
            elif val is not None:
                dropped += 1
        elif key in ("l1_invoked", "rollback_active"):
            if isinstance(val, bool):
                projected[key] = val
            elif val is not None:
                dropped += 1
        elif key in ("abstained", "agreed", "correct"):
            if val is None or isinstance(val, bool):
                projected[key] = val
            else:
                dropped += 1
        elif key in ("abstain_threshold", "answer_confidence", "score", "timestamp"):
            if val is None:
                projected[key] = None
            elif not isinstance(val, bool) and isinstance(val, (int, float)) and math.isfinite(float(val)):
                projected[key] = float(val)
            else:
                dropped += 1
        elif key in ("l1_pred_label", "pred_label", "l2_label", "ground_truth", "label"):
            if val is None:
                projected[key] = None
            else:
                clean_lbl = sanitize_label(val)
                if clean_lbl is None:
                    dropped += 1
                projected[key] = clean_lbl
        elif key == "conflict_note":
            if val is None:
                projected[key] = None
            else:
                clean_note = sanitize_conflict_note(val)
                if clean_note is None:
                    dropped += 1
                projected[key] = clean_note
        elif key == "l2_snapshot":
            clean_snap, snap_dropped = project_l2_snapshot_with_count(val)
            projected["l2_snapshot"] = clean_snap
            dropped += snap_dropped
        elif key == "metadata":
            clean_meta, meta_dropped = project_metadata_with_count(val, derive_chunk_flags=False)
            projected["metadata"] = clean_meta
            dropped += meta_dropped

    projected.update(FIXED_SHADOW_FLAGS)
    return projected, dropped


def freeze_value(value: Any) -> Any:
    """Recursively convert mutable containers into read-only structures."""
    if isinstance(value, Mapping):
        return MappingProxyType({str(k): freeze_value(v) for k, v in value.items()})
    if isinstance(value, list):
        return tuple(freeze_value(item) for item in value)
    if isinstance(value, tuple):
        return tuple(freeze_value(item) for item in value)
    if isinstance(value, set):
        return frozenset(freeze_value(item) for item in value)
    return copy.deepcopy(value)


def unfreeze_value(value: Any) -> Any:
    """Recursively convert read-only structures into plain JSON-serializable objects."""
    if isinstance(value, Mapping):
        return {str(k): unfreeze_value(v) for k, v in value.items()}
    if isinstance(value, (tuple, list, frozenset)):
        return [unfreeze_value(item) for item in value]
    return copy.deepcopy(value)


def assert_shadow_node(
    node_id: str,
    path: Path | str | None = None,
    *,
    repo_root: Path | str | None = None,
) -> dict[str, Any]:
    """Enforce L1 redline check and restrict Shadow Mode to resolved shadow-allowed L1 nodes."""
    node = redline.assert_l1(node_id, path=path, repo_root=repo_root)
    allowed_nodes = resolve_shadow_allowed_nodes(repo_root=repo_root, path=path)
    if node_id not in allowed_nodes:
        allowed = ", ".join(sorted(allowed_nodes))
        raise RedlineViolation(
            f"Node {node_id!r} is not permitted in Shadow Mode (allowed: {allowed})."
        )
    return node


def validate_shadow_flags(
    flags: Mapping[str, Any] | None = None,
    *,
    shadow_only: bool = True,
    enables_l1_traffic: bool = False,
    decision_applied: bool = False,
    finding_c_permitted: bool = False,
) -> dict[str, bool]:
    """Validate that Shadow Mode safety flags remain strictly locked."""
    merged: dict[str, Any] = {
        "shadow_only": shadow_only,
        "enables_l1_traffic": enables_l1_traffic,
        "decision_applied": decision_applied,
        "finding_c_permitted": finding_c_permitted,
    }
    if flags is not None:
        if not isinstance(flags, Mapping):
            raise ValueError(f"flags must be a mapping, got {type(flags).__name__}.")
        for key, expected in FIXED_SHADOW_FLAGS.items():
            if key in flags:
                merged[key] = flags[key]

    for key, expected in FIXED_SHADOW_FLAGS.items():
        actual = merged[key]
        if actual is not expected:
            raise ValueError(
                f"Shadow safety flag {key!r} is locked to {expected!r}; "
                f"cannot set to {actual!r}."
            )
    return dict(FIXED_SHADOW_FLAGS)


def extract_prediction_value(prediction: Any, key: str, default: Any = None) -> Any:
    """Read a field from either a Mapping or an attribute-bearing prediction object."""
    if isinstance(prediction, Mapping):
        return prediction.get(key, default)
    return getattr(prediction, key, default)


def _extract_valid_confidence(prediction: Any) -> float:
    raw = extract_prediction_value(prediction, "answer_confidence", None)
    if raw is None or isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ValueError(
            "Score/confidence separation violation: prediction must include numeric "
            "'answer_confidence' (never derived from 'score')."
        )
    conf = float(raw)
    if not math.isfinite(conf) or conf < -1e-9 or conf > 1.0 + 1e-9:
        raise ValueError(f"answer_confidence must be in [0.0, 1.0], got {conf!r}.")
    return max(0.0, min(1.0, conf))


def decide_abstention(
    node_id: str,
    prediction: Any,
    *,
    threshold: float | None = None,
    confidence_key: str = "answer_confidence",
    nodes_path: Path | str | None = None,
) -> dict[str, Any]:
    """Determine abstention strictly from `answer_confidence` (never `score`)."""
    node = assert_shadow_node(node_id, path=nodes_path)
    if confidence_key != "answer_confidence":
        raise ValueError(
            "Score/confidence separation violation [C-SCORE-CONFIDENCE]: "
            f"abstention must use 'answer_confidence', got {confidence_key!r}."
        )

    ans_conf = _extract_valid_confidence(prediction)
    raw_threshold = node.get("threshold") if threshold is None else threshold
    if raw_threshold is None or isinstance(raw_threshold, bool) or not isinstance(raw_threshold, (int, float)):
        raise ValueError(f"Missing numeric abstain threshold for shadow node {node_id!r}.")
    tau = float(raw_threshold)
    if not math.isfinite(tau) or tau < 0.0 or tau > 1.0:
        raise ValueError(f"Abstain threshold must be in [0.0, 1.0], got {tau!r}.")

    raw_score = extract_prediction_value(prediction, "score", None)
    score_val = (
        float(raw_score)
        if raw_score is not None and not isinstance(raw_score, bool) and isinstance(raw_score, (int, float))
        else None
    )

    return {
        "node_id": node_id,
        "primitive": str(node["primitive"]),
        "threshold": tau,
        "confidence_field": "answer_confidence",
        "answer_confidence": ans_conf,
        "abstained": ans_conf < tau,
        "score": score_val,
    }


@dataclass(frozen=True)
class ShadowComparisonReport:
    """Immutable observation report from a Shadow Mode evaluation."""

    node_id: str
    primitive: str
    mode: str
    l1_invoked: bool
    rollback_active: bool
    shadow_only: bool = True
    enables_l1_traffic: bool = False
    decision_applied: bool = False
    finding_c_permitted: bool = False
    abstained: bool | None = None
    abstain_threshold: float | None = None
    answer_confidence: float | None = None
    score: float | None = None
    l1_pred_label: str | None = None
    l2_label: str | None = None
    ground_truth: str | None = None
    label: str | None = None
    pred_label: str | None = None
    agreed: bool | None = None
    correct: bool | None = None
    conflict_note: str | None = None
    l2_snapshot: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))
    metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))
    timestamp: float = 0.0
    input_secret_findings: tuple[Mapping[str, str], ...] = field(
        default=(),
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        assert_shadow_node(self.node_id)
        validate_shadow_flags(
            shadow_only=self.shadow_only,
            enables_l1_traffic=self.enables_l1_traffic,
            decision_applied=self.decision_applied,
            finding_c_permitted=self.finding_c_permitted,
        )
        if self.mode not in ALLOWED_MODES:
            raise ValueError(f"mode must be 'shadow' or 'l2_only', got {self.mode!r}.")
        if self.primitive not in ALLOWED_PRIMITIVES:
            raise ValueError(
                f"primitive must be one of {sorted(ALLOWED_PRIMITIVES)}, got {self.primitive!r}."
            )

        # Scan direct raw fields before strict whitelist projection so secrets are never silently dropped.
        combined_findings: list[Mapping[str, Any]] = list(self.input_secret_findings)
        direct_scan = scan_raw_strings(
            {
                "l1_pred_label": self.l1_pred_label,
                "pred_label": self.pred_label,
                "l2_label": self.l2_label,
                "ground_truth": self.ground_truth,
                "label": self.label,
                "conflict_note": self.conflict_note,
                "l2_snapshot": self.l2_snapshot,
                "metadata": self.metadata,
            },
            file_path="<shadow-report>",
        )
        if direct_scan:
            combined_findings.extend(direct_scan)

        clean_l1_pred = sanitize_label(
            self.l1_pred_label if self.l1_pred_label is not None else self.pred_label
        )
        clean_pred = sanitize_label(
            self.pred_label if self.pred_label is not None else self.l1_pred_label
        )
        clean_l2_label = sanitize_label(self.l2_label)
        clean_gt = sanitize_label(self.ground_truth)
        clean_label = sanitize_label(
            self.label
            if self.label is not None
            else (clean_gt if clean_gt is not None else clean_l2_label)
        )
        clean_conflict = sanitize_conflict_note(self.conflict_note)
        clean_l2_snapshot = project_l2_snapshot(self.l2_snapshot)
        clean_metadata, _ = project_metadata_with_count(self.metadata, derive_chunk_flags=False)

        object.__setattr__(self, "pred_label", clean_pred)
        object.__setattr__(self, "l1_pred_label", clean_l1_pred)
        object.__setattr__(self, "l2_label", clean_l2_label)
        object.__setattr__(self, "ground_truth", clean_gt)
        object.__setattr__(self, "label", clean_label)
        object.__setattr__(self, "conflict_note", clean_conflict)
        object.__setattr__(self, "l2_snapshot", freeze_value(clean_l2_snapshot))
        object.__setattr__(self, "metadata", freeze_value(clean_metadata))
        object.__setattr__(
            self,
            "input_secret_findings",
            compact_secret_findings(combined_findings),
        )

    def to_log_record(self) -> dict[str, Any]:
        """Convert to a plain strictly whitelisted dictionary suitable for JSONL logging."""
        return {
            "node_id": self.node_id,
            "primitive": self.primitive,
            "mode": self.mode,
            "l1_invoked": self.l1_invoked,
            "rollback_active": self.rollback_active,
            "shadow_only": self.shadow_only,
            "enables_l1_traffic": self.enables_l1_traffic,
            "decision_applied": self.decision_applied,
            "finding_c_permitted": self.finding_c_permitted,
            "abstained": self.abstained,
            "abstain_threshold": self.abstain_threshold,
            "answer_confidence": self.answer_confidence,
            "score": self.score,
            "l1_pred_label": self.l1_pred_label,
            "pred_label": self.pred_label,
            "l2_label": self.l2_label,
            "ground_truth": self.ground_truth,
            "label": self.label,
            "agreed": self.agreed,
            "correct": self.correct,
            "conflict_note": self.conflict_note,
            "l2_snapshot": unfreeze_value(self.l2_snapshot),
            "metadata": unfreeze_value(self.metadata),
            "timestamp": self.timestamp,
        }
