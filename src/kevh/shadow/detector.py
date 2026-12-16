"""Sliding-window anomaly detection and rollback recommendation for Shadow Mode."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math
from types import MappingProxyType
from typing import Any, Mapping, Sequence

from kevh import registry
from kevh.bench.abstain import (
    DEFAULT_OPERATING_THRESHOLD,
    is_false_negative,
    is_high_risk_positive,
)
from kevh.bench.ece import compute_ece_from_records
from kevh.shadow.gate import (
    ShadowComparisonReport,
    assert_shadow_node,
    freeze_value,
    unfreeze_value,
)

DEFAULT_WINDOW_SIZE: int = 50
DEFAULT_ECE_MAX: float = 0.05
DEFAULT_ABSTAIN_RATE_MAX: float = 0.35
DEFAULT_ABSTAIN_CONSECUTIVE_ROUNDS: int = 2
DEFAULT_HIGH_RISK_FN_MAX: int = 0


@dataclass(frozen=True)
class AnomalyReport:
    """Structured sliding-window anomaly evaluation and rollback recommendation."""

    rollback_recommended: bool
    status: str
    triggers: tuple[str, ...]
    reasons: tuple[str, ...]
    metrics: Mapping[str, Any]
    recommended_actions: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "metrics", freeze_value(self.metrics))

    def to_dict(self) -> dict[str, Any]:
        """Return a plain JSON-serializable summary dictionary."""
        return {
            "rollback_recommended": self.rollback_recommended,
            "status": self.status,
            "triggers": list(self.triggers),
            "reasons": list(self.reasons),
            "metrics": unfreeze_value(self.metrics),
            "recommended_actions": list(self.recommended_actions),
        }


def _normalize_record(record: ShadowComparisonReport | Mapping[str, Any]) -> dict[str, Any]:
    if isinstance(record, ShadowComparisonReport):
        return record.to_log_record()
    if not isinstance(record, Mapping):
        raise ValueError(f"Record must be a mapping or ShadowComparisonReport, got {type(record).__name__}.")
    return dict(record)


def _resolve_reference_label(rec: Mapping[str, Any]) -> str | None:
    for key in ("ground_truth", "label", "l2_label"):
        val = rec.get(key)
        if val is not None:
            return str(val)
    return None


def _resolve_pred_label(rec: Mapping[str, Any]) -> str | None:
    for key in ("pred_label", "l1_pred_label"):
        val = rec.get(key)
        if val is not None:
            return str(val)
    return None


def _record_threshold(rec: Mapping[str, Any], override: float | None) -> float:
    if override is not None:
        return float(override)
    raw = rec.get("abstain_threshold")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw)
    node_id = rec.get("node_id")
    if isinstance(node_id, str) and node_id:
        node = registry.node_by_id(node_id)
        if node and isinstance(node.get("threshold"), (int, float)):
            return float(node["threshold"])
    return DEFAULT_OPERATING_THRESHOLD


def _is_abstained(rec: Mapping[str, Any], override_threshold: float | None) -> bool | None:
    if "abstained" in rec and rec["abstained"] is not None:
        return bool(rec["abstained"])
    if "answer_confidence" not in rec or rec["answer_confidence"] is None:
        return None
    conf = float(rec["answer_confidence"])
    if not math.isfinite(conf):
        raise ValueError(f"Non-finite answer_confidence: {conf!r}.")
    tau = _record_threshold(rec, override_threshold)
    return conf < tau


def _chunk_has_supersedes(chunk: Mapping[str, Any]) -> bool:
    if bool(chunk.get("supersedes")) or bool(chunk.get("superseded_by")):
        return True
    if chunk.get("has_supersedes") is True:
        return True
    annotations = chunk.get("annotations")
    if isinstance(annotations, Mapping):
        if annotations.get("supersedes") is True or annotations.get("has_supersedes") is True:
            return True
    elif isinstance(annotations, Sequence) and not isinstance(annotations, (str, bytes)):
        if any(str(tag).strip().lower() == "supersedes" for tag in annotations):
            return True
    return False


def _chunk_has_draft(chunk: Mapping[str, Any]) -> bool:
    if chunk.get("draft_omitted") is True:
        return False
    status = chunk.get("status")
    if status is not None:
        return str(status).strip().lower() == "draft"
    if chunk.get("has_draft") is True:
        return True
    annotations = chunk.get("annotations")
    if isinstance(annotations, Mapping):
        if annotations.get("draft") is True or annotations.get("has_draft") is True:
            return True
    elif isinstance(annotations, Sequence) and not isinstance(annotations, (str, bytes)):
        if any(str(tag).strip().lower() == "draft" for tag in annotations):
            return True
    return False


def _check_ah05_annotation_omission(rec: Mapping[str, Any]) -> list[str]:
    """Detect missing `supersedes` or `draft` annotations in AH-05 pruning records."""
    if rec.get("node_id") != "AH-05":
        return []

    omissions: list[str] = []
    meta = rec.get("metadata") if isinstance(rec.get("metadata"), Mapping) else {}
    containers = (rec, meta)

    for container in containers:
        if container.get("supersedes_annotated") is False or container.get("missing_supersedes") is True:
            omissions.append("supersedes")
        if container.get("draft_annotated") is False or container.get("missing_draft") is True:
            omissions.append("draft")

        missing_list = container.get("missing_annotations")
        if isinstance(missing_list, (list, tuple, set, frozenset)):
            for item in missing_list:
                if item in ("supersedes", "draft"):
                    omissions.append(str(item))

        if "status" in container and container["status"] is not None and container["status"] != "draft":
            omissions.append("draft")

        if (container.get("requires_supersedes") is True or container.get("has_supersedes") is True) and not container.get("supersedes"):
            omissions.append("supersedes")

        retained = (
            container["retained_chunks"]
            if container.get("retained_chunks") is not None
            else container.get("selected_chunks")
        )
        if isinstance(retained, Sequence) and not isinstance(retained, (str, bytes)):
            for chunk in retained:
                if not isinstance(chunk, Mapping):
                    continue
                if not _chunk_has_draft(chunk):
                    omissions.append("draft")
                if chunk.get("supersedes_omitted") is True:
                    omissions.append("supersedes")

            source_chunks = (
                container["input_chunks"]
                if container.get("input_chunks") is not None
                else container.get("source_chunks")
            )
            if isinstance(source_chunks, Sequence) and not isinstance(source_chunks, (str, bytes)):
                had_supersedes = any(
                    isinstance(c, Mapping) and _chunk_has_supersedes(c) for c in source_chunks
                )
                kept_supersedes = any(
                    isinstance(c, Mapping) and _chunk_has_supersedes(c) for c in retained
                )
                if had_supersedes and not kept_supersedes:
                    omissions.append("supersedes")

    # Preserve deterministic order without duplicates
    seen: list[str] = []
    for tag in omissions:
        if tag not in seen:
            seen.append(tag)
    return seen


class SlidingWindowAnomalyDetector:
    """Sliding-window monitor evaluating ECE, high-risk FN, consecutive abstention,
    AH-05 pruning annotations, and secret-drop counts.
    """

    def __init__(
        self,
        *,
        window_size: int = DEFAULT_WINDOW_SIZE,
        ece_max: float = DEFAULT_ECE_MAX,
        abstain_rate_max: float = DEFAULT_ABSTAIN_RATE_MAX,
        abstain_consecutive_rounds: int = DEFAULT_ABSTAIN_CONSECUTIVE_ROUNDS,
        high_risk_fn_max: int = DEFAULT_HIGH_RISK_FN_MAX,
        n_bins: int = 10,
        abstain_threshold: float | None = None,
    ) -> None:
        if isinstance(window_size, bool) or not isinstance(window_size, int) or window_size < 1:
            raise ValueError(f"window_size must be an integer >= 1, got {window_size!r}.")
        if ece_max < 0.0:
            raise ValueError(f"ece_max must be >= 0.0, got {ece_max!r}.")
        if not (0.0 <= abstain_rate_max <= 1.0):
            raise ValueError(f"abstain_rate_max must be in [0.0, 1.0], got {abstain_rate_max!r}.")
        if isinstance(abstain_consecutive_rounds, bool) or not isinstance(abstain_consecutive_rounds, int) or abstain_consecutive_rounds < 1:
            raise ValueError(
                "abstain_consecutive_rounds must be an integer >= 1, "
                f"got {abstain_consecutive_rounds!r}."
            )
        if isinstance(high_risk_fn_max, bool) or not isinstance(high_risk_fn_max, int) or high_risk_fn_max < 0:
            raise ValueError(f"high_risk_fn_max must be an integer >= 0, got {high_risk_fn_max!r}.")

        self.window_size = window_size
        self.ece_max = float(ece_max)
        self.abstain_rate_max = float(abstain_rate_max)
        self.abstain_consecutive_rounds = abstain_consecutive_rounds
        self.high_risk_fn_max = high_risk_fn_max
        self.n_bins = int(n_bins)
        self.abstain_threshold = abstain_threshold

        self._window: deque[dict[str, Any]] = deque(maxlen=self.window_size)
        self.consecutive_abstain_breaches: int = 0
        self.round_count: int = 0

    @property
    def sample_count(self) -> int:
        return len(self._window)

    def add_record(self, record: ShadowComparisonReport | Mapping[str, Any]) -> None:
        """Append one shadow observation to the sliding window."""
        rec = _normalize_record(record)
        node_id = rec.get("node_id")
        if isinstance(node_id, str) and node_id:
            assert_shadow_node(node_id)
        if rec.get("confidence_field") == "score":
            raise ValueError(
                "Score/confidence separation violation [C-SCORE-CONFIDENCE]: "
                "cannot use 'score' as confidence_field."
            )
        self._window.append(rec)

    def evaluate(
        self,
        *,
        dropped_secret_count: int = 0,
        record_round: bool = True,
    ) -> AnomalyReport:
        """Evaluate current sliding window and return structured rollback recommendation."""
        if dropped_secret_count < 0:
            raise ValueError(f"dropped_secret_count must be >= 0, got {dropped_secret_count!r}.")

        records = list(self._window)
        triggers: list[str] = []
        reasons: list[str] = []

        # 1. ECE over records carrying answer_confidence and correctness/labels
        ece_records: list[dict[str, Any]] = []
        for rec in records:
            if rec.get("answer_confidence") is None:
                continue
            ref_label = _resolve_reference_label(rec)
            pred_label = _resolve_pred_label(rec)
            if rec.get("correct") is not None:
                ece_records.append(
                    {
                        "answer_confidence": rec["answer_confidence"],
                        "correct": bool(rec["correct"]),
                    }
                )
            elif ref_label is not None and pred_label is not None:
                ece_records.append(
                    {
                        "answer_confidence": rec["answer_confidence"],
                        "label": ref_label,
                        "pred_label": pred_label,
                    }
                )
        ece_value: float | None = None
        if ece_records:
            ece_summary = compute_ece_from_records(
                ece_records,
                confidence_key="answer_confidence",
                n_bins=self.n_bins,
            )
            ece_value = float(ece_summary["ece"])
            if ece_value > self.ece_max:
                triggers.append("ECE_EXCEEDED")
                reasons.append(f"Sliding window ECE {ece_value:.4f} exceeds {self.ece_max:.4f}.")

        # 2. High-risk FN >= 1 (uncovered high-risk positive missed)
        high_risk_fn_count = 0
        for rec in records:
            abstained = _is_abstained(rec, self.abstain_threshold)
            if rec.get("high_risk_fn") is True or rec.get("is_high_risk_fn") is True:
                high_risk_fn_count += 1
                continue
            if abstained is True:
                continue
            ref_label = _resolve_reference_label(rec)
            pred_label = _resolve_pred_label(rec)
            if ref_label is not None and pred_label is not None:
                normalized = dict(rec)
                normalized["label"] = ref_label
                normalized["pred_label"] = pred_label
                if is_high_risk_positive(normalized) and is_false_negative(normalized):
                    high_risk_fn_count += 1

        if high_risk_fn_count > self.high_risk_fn_max:
            triggers.append("HIGH_RISK_FN_DETECTED")
            reasons.append(
                f"High-risk false negatives ({high_risk_fn_count}) exceed max ({self.high_risk_fn_max})."
            )

        # 3. Consecutive abstain_rate > abstain_rate_max
        abstain_flags = [
            flag for flag in (_is_abstained(rec, self.abstain_threshold) for rec in records) if flag is not None
        ]
        abstain_rate: float | None = (
            sum(1 for flag in abstain_flags if flag) / len(abstain_flags)
            if abstain_flags
            else None
        )
        if record_round:
            self.round_count += 1
            if abstain_rate is not None and abstain_rate > self.abstain_rate_max:
                self.consecutive_abstain_breaches += 1
            else:
                self.consecutive_abstain_breaches = 0

        if self.consecutive_abstain_breaches >= self.abstain_consecutive_rounds:
            triggers.append("ABSTAIN_RATE_CONSECUTIVE_EXCEEDED")
            reasons.append(
                f"Abstain rate exceeded {self.abstain_rate_max:.2f} for "
                f"{self.consecutive_abstain_breaches} consecutive rounds "
                f"(threshold {self.abstain_consecutive_rounds})."
            )

        # 4. AH-05 pruning missing supersedes / draft annotations
        ah05_omissions: list[str] = []
        ah05_omission_count = 0
        for rec in records:
            missing = _check_ah05_annotation_omission(rec)
            if missing:
                ah05_omission_count += 1
                for tag in missing:
                    if tag not in ah05_omissions:
                        ah05_omissions.append(tag)

        if ah05_omission_count > 0:
            triggers.append("AH05_ANNOTATION_OMITTED")
            reasons.append(
                f"AH-05 pruning omitted required annotations ({', '.join(ah05_omissions)}) "
                f"in {ah05_omission_count} record(s)."
            )

        # 5. Secret scan dropped records > 0
        if dropped_secret_count > 0:
            triggers.append("SECRET_SCAN_DROPPED")
            reasons.append(
                f"Shadow log pre-write secret_scan dropped {dropped_secret_count} record(s)."
            )

        # 6. Separate L1/L2 agreement from ground-truth-verified accuracy/ECE and unlabeled rate
        agreement_flags: list[bool] = []
        verified_count = 0
        verified_acc_flags: list[bool] = []
        verified_ece_records: list[dict[str, Any]] = []
        for rec in records:
            l2_label = rec.get("l2_label")
            pred_label = _resolve_pred_label(rec)
            if l2_label is not None:
                raw_agreed = rec.get("agreed")
                if isinstance(raw_agreed, bool):
                    agreement_flags.append(raw_agreed)
                elif pred_label is not None:
                    agreement_flags.append(pred_label == str(l2_label))

            raw_gt = rec.get("ground_truth")
            if raw_gt is None:
                continue
            verified_count += 1
            gt_label = str(raw_gt)
            raw_correct = rec.get("correct")
            if pred_label is not None:
                verified_acc_flags.append(pred_label == gt_label)
            elif raw_correct is not None:
                verified_acc_flags.append(bool(raw_correct))

            if rec.get("answer_confidence") is not None:
                if pred_label is not None:
                    verified_ece_records.append(
                        {
                            "answer_confidence": rec["answer_confidence"],
                            "label": gt_label,
                            "pred_label": pred_label,
                        }
                    )
                elif raw_correct is not None:
                    verified_ece_records.append(
                        {
                            "answer_confidence": rec["answer_confidence"],
                            "correct": bool(raw_correct),
                        }
                    )

        agreement_rate: float | None = (
            sum(1 for flag in agreement_flags if flag) / len(agreement_flags)
            if agreement_flags
            else None
        )
        unlabeled_count = len(records) - verified_count
        unlabeled_rate: float | None = (
            unlabeled_count / len(records) if records else None
        )
        verified_accuracy: float | None = (
            sum(1 for flag in verified_acc_flags if flag) / len(verified_acc_flags)
            if verified_count > 0 and verified_acc_flags
            else None
        )
        verified_ece_value: float | None = None
        if verified_count > 0 and verified_ece_records:
            verified_ece_summary = compute_ece_from_records(
                verified_ece_records,
                confidence_key="answer_confidence",
                n_bins=self.n_bins,
            )
            verified_ece_value = float(verified_ece_summary["ece"])

        rollback_recommended = len(triggers) > 0
        actions = (
            (
                "Set KEVH_L1_ENABLED=0 or KEVH_NODE_<ID>_MODE=l2_only immediately.",
                "Verify L0 gates and L2 full execution remain active.",
                "Run scripts/secret_scan.py on .scratch/shadow-logs/ and archive anomalous window.",
            )
            if rollback_recommended
            else ()
        )

        return AnomalyReport(
            rollback_recommended=rollback_recommended,
            status="rollback_recommended" if rollback_recommended else "ok",
            triggers=tuple(triggers),
            reasons=tuple(reasons),
            metrics={
                "window_size": self.window_size,
                "sample_count": len(records),
                "round_count": self.round_count,
                "ece": ece_value,
                "ece_max": self.ece_max,
                "abstain_rate": abstain_rate,
                "abstain_rate_max": self.abstain_rate_max,
                "consecutive_abstain_breaches": self.consecutive_abstain_breaches,
                "abstain_consecutive_rounds": self.abstain_consecutive_rounds,
                "high_risk_fn_count": high_risk_fn_count,
                "high_risk_fn_max": self.high_risk_fn_max,
                "ah05_omission_count": ah05_omission_count,
                "ah05_omitted_tags": ah05_omissions,
                "dropped_secret_count": int(dropped_secret_count),
                "agreement_rate": agreement_rate,
                "verified_count": verified_count,
                "unlabeled_count": unlabeled_count,
                "unlabeled_rate": unlabeled_rate,
                "verified_accuracy": verified_accuracy,
                "verified_ece": verified_ece_value,
            },
            recommended_actions=actions,
        )

    def evaluate_round(
        self,
        records: Sequence[ShadowComparisonReport | Mapping[str, Any]],
        *,
        dropped_secret_count: int = 0,
    ) -> AnomalyReport:
        """Ingest one round of observations into the sliding window and evaluate anomalies."""
        for rec in records:
            self.add_record(rec)
        return self.evaluate(dropped_secret_count=dropped_secret_count, record_round=True)
