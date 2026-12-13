"""Selective abstention curve computation strictly based on answer_confidence."""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

DEFAULT_ABSTAIN_THRESHOLDS: tuple[float, ...] = (0.75, 0.775, 0.80, 0.825, 0.85)
DEFAULT_OPERATING_THRESHOLD: float = 0.80

# Explicit high-risk positive class definitions for false-negative (FN) auditing:
# - noul nodes (WF-03, WF-08, WF-12, AH-07, GAS-08): positive = "true"
# - score nodes (AH-05, GAS-09): positive = level in {"2", "3"} (retain/escalate to L2);
#   predicting {"0", "1"} drops a relevant chunk/finding (FN)
# - choice nodes: explicit high-severity escalation labels
HIGH_RISK_CLASSES_BY_NODE: dict[str, frozenset[str]] = {
    "WF-01": frozenset({"complex"}),
    "WF-03": frozenset({"true"}),
    "WF-08": frozenset({"true"}),
    "WF-12": frozenset({"true"}),
    "WF-15": frozenset({"high_risk_split"}),
    "AH-04": frozenset({"review-pr", "investigate-bug"}),
    "AH-05": frozenset({"2", "3"}),
    "AH-06": frozenset({"draft_conflict"}),
    "AH-07": frozenset({"true"}),
    "GAS-08": frozenset({"true"}),
    "GAS-09": frozenset({"2", "3"}),
}

_GENERIC_HIGH_RISK_CHOICE_LABELS: frozenset[str] = frozenset(
    {"complex", "high_risk_split", "draft_conflict", "review-pr", "investigate-bug", "positive", "true"}
)

FN_DEFINITION_NOTE = (
    "高風險漏判（FN）僅統計未棄權（covered, answer_confidence >= threshold）且將高風險正例誤判放行之樣本："
    "noul 原語為 label=='true' 卻判 'false'；"
    "score 原語（AH-05/GAS-09）為高相關度 label in {'2','3'} 卻判低相關 {'0','1'} 導致裁剪漏放；"
    "choice 原語為高嚴重度類別（WF-01:complex、WF-15:high_risk_split、AH-06:draft_conflict、"
    "AH-04:review-pr/investigate-bug）卻誤判為其他類別。棄權樣本退回 L2 不計為 L1 漏判。"
)


def is_high_risk_positive(record: Mapping[str, Any]) -> bool:
    """Return True if the ground-truth label represents a high-risk positive case."""
    if "is_high_risk_positive" in record:
        return bool(record["is_high_risk_positive"])

    primitive = str(record.get("primitive", ""))
    node_id = str(record.get("node_id", ""))
    label = str(record.get("label", ""))

    if node_id in HIGH_RISK_CLASSES_BY_NODE:
        return label in HIGH_RISK_CLASSES_BY_NODE[node_id]

    if primitive == "noul":
        return label.lower() == "true"
    if primitive == "score":
        try:
            return int(label) >= 2
        except ValueError:
            return False
    return label in _GENERIC_HIGH_RISK_CHOICE_LABELS


def is_false_negative(record: Mapping[str, Any], pred_label: str | None = None) -> bool:
    """Return True if a covered prediction misses a high-risk positive ground-truth label."""
    if not is_high_risk_positive(record):
        return False

    pred = str(record.get("pred_label", "") if pred_label is None else pred_label)
    primitive = str(record.get("primitive", ""))
    label = str(record.get("label", ""))

    if primitive == "noul":
        return pred.lower() != "true"
    if primitive == "score":
        try:
            return int(pred) < 2
        except ValueError:
            return pred != label
    return pred != label


def _extract_answer_confidence(record: Mapping[str, Any], idx: int, confidence_key: str) -> float:
    if confidence_key != "answer_confidence":
        raise ValueError(
            "Score/confidence separation violation: abstention MUST use 'answer_confidence', "
            f"got {confidence_key!r}."
        )
    if "answer_confidence" not in record:
        raise KeyError(f"Record {idx} missing required 'answer_confidence' field.")
    conf = float(record["answer_confidence"])
    if not math.isfinite(conf) or conf < -1e-9 or conf > 1.0 + 1e-9:
        raise ValueError(f"Record {idx} has invalid answer_confidence: {conf!r}.")
    return max(0.0, min(1.0, conf))


def evaluate_abstain_point(
    records: Sequence[Mapping[str, Any]],
    threshold: float,
    *,
    confidence_key: str = "answer_confidence",
) -> dict[str, Any]:
    """Evaluate selective abstention metrics at one threshold using `answer_confidence`."""
    if not records:
        raise ValueError("Cannot evaluate abstention on empty records.")
    tau = float(threshold)
    if not math.isfinite(tau) or tau < 0.0 or tau > 1.0:
        raise ValueError(f"threshold must be in [0.0, 1.0], got {threshold!r}.")

    total = len(records)
    covered_count = 0
    covered_correct = 0
    abstained_count = 0
    high_risk_positives = 0
    fn_count = 0

    for idx, rec in enumerate(records):
        conf = _extract_answer_confidence(rec, idx, confidence_key)
        is_pos = is_high_risk_positive(rec)
        if is_pos:
            high_risk_positives += 1

        if conf < tau:
            abstained_count += 1
            continue

        covered_count += 1
        correct = (
            bool(rec["correct"])
            if "correct" in rec
            else str(rec.get("pred_label")) == str(rec.get("label"))
        )
        if correct:
            covered_correct += 1
        if is_pos and is_false_negative(rec):
            fn_count += 1

    abstain_rate = abstained_count / total
    coverage = covered_count / total
    covered_accuracy = (covered_correct / covered_count) if covered_count > 0 else None
    fn_rate = (fn_count / high_risk_positives) if high_risk_positives > 0 else 0.0

    return {
        "threshold": round(tau, 6),
        "confidence_field": "answer_confidence",
        "total_count": total,
        "covered_count": covered_count,
        "abstained_count": abstained_count,
        "abstain_rate": round(abstain_rate, 6),
        "coverage": round(coverage, 6),
        "covered_accuracy": round(covered_accuracy, 6) if covered_accuracy is not None else None,
        "high_risk_positive_count": high_risk_positives,
        "fn_count": fn_count,
        "false_negative_rate": round(fn_rate, 6),
    }


def compute_abstain_curve(
    records: Sequence[Mapping[str, Any]],
    thresholds: Sequence[float] = DEFAULT_ABSTAIN_THRESHOLDS,
    *,
    confidence_key: str = "answer_confidence",
) -> list[dict[str, Any]]:
    """Compute selective abstention curve across sorted thresholds (default 0.75-0.85)."""
    if not thresholds:
        raise ValueError("thresholds must be non-empty.")
    sorted_thresholds = sorted(float(t) for t in thresholds)
    return [
        evaluate_abstain_point(records, tau, confidence_key=confidence_key)
        for tau in sorted_thresholds
    ]
