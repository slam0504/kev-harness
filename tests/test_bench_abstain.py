"""Unit tests for 0.75-0.85 selective abstention curve and score/confidence separation."""

from __future__ import annotations

import math
import pytest

from kevh.bench.abstain import (
    DEFAULT_ABSTAIN_THRESHOLDS,
    compute_abstain_curve,
    evaluate_abstain_point,
    is_false_negative,
    is_high_risk_positive,
)


def _synthetic_mixed_records() -> list[dict]:
    return [
        # noul high-risk positive missed at conf 0.78 -> FN when tau <= 0.78, abstained when tau > 0.78
        {
            "sample_id": "S1",
            "node_id": "WF-03",
            "primitive": "noul",
            "label": "true",
            "pred_label": "false",
            "correct": False,
            "answer_confidence": 0.78,
        },
        # noul high-risk positive correctly caught at conf 0.92
        {
            "sample_id": "S2",
            "node_id": "WF-03",
            "primitive": "noul",
            "label": "true",
            "pred_label": "true",
            "correct": True,
            "answer_confidence": 0.92,
        },
        # choice high-risk (AH-06 draft_conflict) correctly caught at conf 0.83
        {
            "sample_id": "S3",
            "node_id": "AH-06",
            "primitive": "choice",
            "label": "draft_conflict",
            "pred_label": "draft_conflict",
            "correct": True,
            "answer_confidence": 0.83,
        },
        # choice high-risk (WF-15 high_risk_split) missed at conf 0.70 -> abstained across all [0.75, 0.85]
        {
            "sample_id": "S4",
            "node_id": "WF-15",
            "primitive": "choice",
            "label": "high_risk_split",
            "pred_label": "full_branch_workflow",
            "correct": False,
            "answer_confidence": 0.70,
        },
        # score high-risk (AH-05 label='3') dropped as '1' at conf 0.86 -> FN across all [0.75, 0.85]
        {
            "sample_id": "S5",
            "node_id": "AH-05",
            "primitive": "score",
            "label": "3",
            "pred_label": "1",
            "correct": False,
            "score": 1.15,
            "answer_confidence": 0.86,
        },
        # score negative (GAS-09 label='0') correctly predicted at conf 0.81
        {
            "sample_id": "S6",
            "node_id": "GAS-09",
            "primitive": "score",
            "label": "0",
            "pred_label": "0",
            "correct": True,
            "score": 0.20,
            "answer_confidence": 0.81,
        },
    ]


def test_abstain_curve_monotonicity_and_range() -> None:
    records = _synthetic_mixed_records()
    curve = compute_abstain_curve(records)

    assert len(curve) == len(DEFAULT_ABSTAIN_THRESHOLDS)
    assert curve[0]["threshold"] == 0.75
    assert curve[-1]["threshold"] == 0.85

    for i in range(len(curve)):
        pt = curve[i]
        assert pt["confidence_field"] == "answer_confidence"
        assert math.isclose(pt["abstain_rate"] + pt["coverage"], 1.0, abs_tol=1e-6)
        if i > 0:
            assert curve[i]["threshold"] > curve[i - 1]["threshold"]
            assert curve[i]["abstain_rate"] >= curve[i - 1]["abstain_rate"]
            assert curve[i]["coverage"] <= curve[i - 1]["coverage"]
            # Higher threshold routes more uncertain positives to L2 -> FN rate is non-increasing
            assert curve[i]["false_negative_rate"] <= curve[i - 1]["false_negative_rate"]

    # At tau=0.75: only S4 (0.70) abstains -> 1/6; S1 (0.78) and S5 (0.86) are FNs out of 5 high-risk positives (S1-S5)
    assert curve[0]["abstained_count"] == 1
    assert curve[0]["high_risk_positive_count"] == 5
    assert curve[0]["fn_count"] == 2
    assert math.isclose(curve[0]["false_negative_rate"], 0.4, abs_tol=1e-6)

    # At tau=0.80: S4 (0.70) and S1 (0.78) abstain -> 2/6; only S5 (0.86) remains FN -> 1/5 = 0.20
    pt_80 = next(pt for pt in curve if abs(pt["threshold"] - 0.80) < 1e-6)
    assert pt_80["abstained_count"] == 2
    assert pt_80["fn_count"] == 1
    assert math.isclose(pt_80["false_negative_rate"], 0.2, abs_tol=1e-6)


def test_score_vs_answer_confidence_strict_separation() -> None:
    # High expected score (2.90) but low answer_confidence (0.60) MUST abstain at tau=0.75
    records = [
        {
            "sample_id": "AH-05-01",
            "node_id": "AH-05",
            "primitive": "score",
            "label": "3",
            "pred_label": "3",
            "correct": True,
            "score": 2.90,
            "answer_confidence": 0.60,
        },
        {
            "sample_id": "GAS-09-01",
            "node_id": "GAS-09",
            "primitive": "score",
            "label": "0",
            "pred_label": "0",
            "correct": True,
            "score": 0.10,
            "answer_confidence": 0.90,
        },
    ]
    pt = evaluate_abstain_point(records, threshold=0.75)
    assert pt["abstained_count"] == 1
    assert pt["covered_count"] == 1
    assert pt["abstain_rate"] == 0.5

    with pytest.raises(ValueError, match="answer_confidence"):
        evaluate_abstain_point(records, threshold=0.75, confidence_key="score")


def test_high_risk_positive_and_fn_definitions() -> None:
    assert is_high_risk_positive({"node_id": "WF-01", "primitive": "choice", "label": "complex"}) is True
    assert is_high_risk_positive({"node_id": "WF-01", "primitive": "choice", "label": "simple"}) is False
    assert is_false_negative(
        {"node_id": "WF-01", "primitive": "choice", "label": "complex", "pred_label": "medium"}
    ) is True
    assert is_false_negative(
        {"node_id": "AH-05", "primitive": "score", "label": "3", "pred_label": "2"}
    ) is False
    assert is_false_negative(
        {"node_id": "AH-05", "primitive": "score", "label": "3", "pred_label": "1"}
    ) is True


def test_abstain_point_preserves_unrounded_rate_precision() -> None:
    # 174 / 497 = 0.3501006036217304... must not be rounded prematurely
    records = [
        {
            "sample_id": f"S-{i}",
            "node_id": "WF-03",
            "primitive": "noul",
            "label": "true",
            "pred_label": "true",
            "correct": True,
            "answer_confidence": 0.50 if i < 174 else 0.90,
        }
        for i in range(497)
    ]
    pt = evaluate_abstain_point(records, threshold=0.80)
    assert pt["abstained_count"] == 174
    assert pt["covered_count"] == 323
    assert pt["abstain_rate"] == 174 / 497
    assert pt["abstain_rate"] > 0.35
    assert pt["coverage"] == 323 / 497
