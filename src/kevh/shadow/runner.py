"""Shadow Mode observation runner coordinating gate, rollback, comparison, and logging."""

from __future__ import annotations

import copy
import math
from pathlib import Path
import time
from typing import Any, Callable, Mapping

from kevh.shadow.detector import SlidingWindowAnomalyDetector
from kevh.shadow.gate import (
    AH05_CHUNK_KEYS,
    AH05_FLAG_KEYS,
    AH05_REF_KEYS,
    AH05_TAG_LIST_KEYS,
    ShadowComparisonReport,
    assert_shadow_node,
    compact_secret_findings,
    decide_abstention,
    extract_prediction_value,
    project_chunks_with_count,
    project_l2_snapshot,
    sanitize_annotations_with_count,
    sanitize_chunk_ref_with_count,
    sanitize_conflict_note,
    sanitize_label,
    scan_raw_strings,
    validate_shadow_flags,
)
from kevh.shadow.logger import ShadowLogger
from kevh.shadow.rollback import resolve_shadow_mode

_AH05_EVIDENCE_KEYS: tuple[str, ...] = (
    "supersedes_annotated",
    "draft_annotated",
    "missing_supersedes",
    "missing_draft",
    "missing_annotations",
    "requires_supersedes",
    "has_supersedes",
    "has_draft",
    "supersedes",
    "superseded_by",
    "annotations",
    "input_chunks",
    "source_chunks",
    "retained_chunks",
    "selected_chunks",
)


def _collect_ah05_metadata(prediction: Any, state: Any) -> dict[str, Any]:
    """Collect strictly whitelisted AH-05 structured evidence without retaining source code."""
    extra_meta: dict[str, Any] = {"status": "draft"}

    def _store_evidence(key_str: str, val: Any, *, overwrite: bool) -> None:
        if val is None or key_str == "status":
            return
        if not overwrite and key_str in extra_meta:
            return
        if key_str in AH05_CHUNK_KEYS:
            chunks, _ = project_chunks_with_count(val, derive_flags=True)
            extra_meta[key_str] = chunks
        elif key_str in AH05_FLAG_KEYS:
            extra_meta[key_str] = bool(val)
        elif key_str in AH05_TAG_LIST_KEYS:
            cleaned_tags, _ = sanitize_annotations_with_count(val)
            if cleaned_tags is not None:
                extra_meta[key_str] = cleaned_tags
        elif key_str in AH05_REF_KEYS:
            cleaned_ref, _ = sanitize_chunk_ref_with_count(val)
            if cleaned_ref is not None:
                extra_meta[key_str] = cleaned_ref

    def _copy_if_evidence(source: Any, *, overwrite: bool) -> None:
        if isinstance(source, Mapping):
            for key, val in source.items():
                key_str = str(key)
                if key_str in _AH05_EVIDENCE_KEYS:
                    _store_evidence(key_str, val, overwrite=overwrite)
            return
        for key in _AH05_EVIDENCE_KEYS:
            val = extract_prediction_value(source, key, None)
            if val is not None:
                _store_evidence(key, val, overwrite=overwrite)

    pred_meta = extract_prediction_value(prediction, "metadata", None)
    if isinstance(pred_meta, Mapping):
        _copy_if_evidence(pred_meta, overwrite=True)
    _copy_if_evidence(prediction, overwrite=True)

    if isinstance(state, Mapping):
        for chunk_key in ("input_chunks", "source_chunks"):
            if chunk_key not in extra_meta and state.get(chunk_key) is not None:
                chunks, _ = project_chunks_with_count(state[chunk_key], derive_flags=True)
                extra_meta[chunk_key] = chunks

    return extra_meta


def _argmax_from_probabilities(prediction: Any) -> str | None:
    for prob_key in ("probabilities", "distribution"):
        raw_probs = extract_prediction_value(prediction, prob_key, None)
        if not isinstance(raw_probs, Mapping) or not raw_probs:
            continue
        numeric_probs: dict[str, float] = {}
        for k, v in raw_probs.items():
            if not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(float(v)):
                numeric_probs[str(k)] = float(v)
        if numeric_probs:
            best_key = max(numeric_probs.keys(), key=lambda k: numeric_probs[k])
            sanitized = sanitize_label(best_key)
            if sanitized is not None:
                return sanitized
    return None


def _extract_pred_label(prediction: Any, primitive: str) -> str | None:
    if primitive == "score":
        argmax_label = _argmax_from_probabilities(prediction)
        if argmax_label is not None:
            return argmax_label
    for key in ("pred_label", "label"):
        val = extract_prediction_value(prediction, key, None)
        if val is not None:
            return sanitize_label(val)
    if primitive == "choice":
        val = extract_prediction_value(prediction, "choice", None)
        return sanitize_label(val)
    if primitive == "noul":
        val = extract_prediction_value(prediction, "noul", None)
        if isinstance(val, bool):
            return "true" if val else "false"
        if isinstance(val, (int, float)) and math.isfinite(float(val)):
            return "true" if float(val) >= 0.5 else "false"
    if primitive == "score":
        val = extract_prediction_value(prediction, "score", None)
        if isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val)):
            return str(int(round(float(val))))
    return None


def run_shadow_comparison(
    node_id: str,
    l2_result: Any,
    *,
    predictor: Callable[..., Any] | None = None,
    l1_prediction: Any = None,
    state: Any = None,
    questions: Mapping[str, Any] | None = None,
    ground_truth: str | None = None,
    abstain_threshold: float | None = None,
    env: Mapping[str, str] | None = None,
    logger: ShadowLogger | None = None,
    detector: SlidingWindowAnomalyDetector | None = None,
    now_fn: Callable[[], float] = time.monotonic,
    nodes_path: Path | str | None = None,
    flags_override: Mapping[str, Any] | None = None,
) -> ShadowComparisonReport:
    """Execute Shadow Mode observation without modifying or overriding the L2 main result.

    Raises:
        RedlineViolation: If `node_id` is L0, L2, unknown, or non-shadow L1.
        ValueError: If caller attempts to unlock `shadow_only`, `enables_l1_traffic`,
            `decision_applied`, or `finding_c_permitted`, or violates `[C-SCORE-CONFIDENCE]`.
    """
    validate_shadow_flags(flags_override)
    node = assert_shadow_node(node_id, path=nodes_path)
    primitive = str(node["primitive"])

    # Scan raw inputs before strict whitelist projection so secrets are never silently swallowed.
    scan_patterns = logger._patterns if logger is not None else None
    raw_secret_findings = scan_raw_strings(
        {
            "l2_result": l2_result,
            "ground_truth": ground_truth,
            "state": state,
        },
        patterns=scan_patterns,
        file_path="<shadow-input>",
    )

    # Project L2 output onto strict 4-field whitelist without mutating caller's L2 result.
    l2_snapshot = project_l2_snapshot(l2_result)
    l2_label = l2_snapshot["label"]
    gt_label = sanitize_label(ground_truth)
    reference_label = gt_label if gt_label is not None else l2_label

    mode_info = resolve_shadow_mode(node_id, env=env, nodes_path=nodes_path)
    ts = float(now_fn())

    if mode_info["mode"] == "l2_only":
        report = ShadowComparisonReport(
            node_id=node_id,
            primitive=primitive,
            mode="l2_only",
            l1_invoked=False,
            rollback_active=True,
            l2_label=l2_label,
            ground_truth=gt_label,
            label=reference_label,
            l2_snapshot=l2_snapshot,
            metadata={"rollback_reason": mode_info["reason"], "status": "draft"},
            timestamp=ts,
            input_secret_findings=compact_secret_findings(raw_secret_findings),
        )
    else:
        prediction = (
            predictor(node_id=node_id, state=copy.deepcopy(state), questions=copy.deepcopy(questions))
            if predictor is not None
            else l1_prediction
        )
        if prediction is None:
            raise ValueError(
                f"Shadow comparison for {node_id!r} requires either 'predictor' or 'l1_prediction'."
            )

        raw_secret_findings.extend(
            scan_raw_strings(
                prediction,
                patterns=scan_patterns,
                file_path="<shadow-prediction>",
            )
        )

        abstention = decide_abstention(
            node_id,
            prediction,
            threshold=abstain_threshold,
            nodes_path=nodes_path,
        )
        l1_label = _extract_pred_label(prediction, primitive)
        agreed = (l1_label == l2_label) if (l1_label is not None and l2_label is not None) else None
        raw_correct = extract_prediction_value(prediction, "correct", None)
        if gt_label is not None:
            correct: bool | None = (
                (l1_label == gt_label)
                if l1_label is not None
                else (bool(raw_correct) if raw_correct is not None else None)
            )
        elif raw_correct is not None:
            correct = bool(raw_correct)
        elif l1_label is not None and l2_label is not None:
            correct = agreed
        else:
            correct = None

        conflict_note = sanitize_conflict_note(
            extract_prediction_value(prediction, "conflict_note", None)
        )
        if node_id == "AH-06" and l1_label is not None and l1_label.strip().lower() in ("c", "finding c", "finding_c"):
            conflict_note = "可能衝突，待核准"

        extra_meta = _collect_ah05_metadata(prediction, state)

        report = ShadowComparisonReport(
            node_id=node_id,
            primitive=primitive,
            mode="shadow",
            l1_invoked=True,
            rollback_active=False,
            abstained=bool(abstention["abstained"]),
            abstain_threshold=float(abstention["threshold"]),
            answer_confidence=float(abstention["answer_confidence"]),
            score=abstention["score"],
            l1_pred_label=l1_label,
            pred_label=l1_label,
            l2_label=l2_label,
            ground_truth=gt_label,
            label=reference_label,
            agreed=agreed,
            correct=correct,
            conflict_note=conflict_note,
            l2_snapshot=l2_snapshot,
            metadata=extra_meta,
            timestamp=ts,
            input_secret_findings=compact_secret_findings(raw_secret_findings),
        )

    if logger is not None:
        logger.write_record(report)
    if detector is not None:
        detector.add_record(report)
    return report
