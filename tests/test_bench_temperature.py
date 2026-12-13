"""Unit tests for val-only temperature scaling and golden leakage prevention."""

from __future__ import annotations

import copy
import math
import pytest

from kevh.bench.ece import compute_ece_from_records
from kevh.bench.temperature import (
    apply_temperature_to_probs,
    apply_temperature_to_records,
    fit_temperature,
)


def _make_overconfident_records(split: str, n: int = 40) -> list[dict]:
    """Synthetic overconfident binary records (~70% accuracy but ~0.97 raw confidence)."""
    records: list[dict] = []
    for i in range(n):
        correct = (i % 10) < 7
        label = "true" if (i % 2 == 0) else "false"
        if correct:
            probs = {"true": 0.97, "false": 0.03} if label == "true" else {"true": 0.03, "false": 0.97}
            pred = label
        else:
            pred = "false" if label == "true" else "true"
            probs = {"true": 0.97, "false": 0.03} if pred == "true" else {"true": 0.03, "false": 0.97}
        records.append(
            {
                "sample_id": f"SYN-{split}-{i:03d}",
                "node_id": "WF-03",
                "primitive": "noul",
                "split": split,
                "label": label,
                "pred_label": pred,
                "correct": correct,
                "probabilities": probs,
                "answer_confidence": max(probs.values()),
                "entropy_confidence": 0.80,
            }
        )
    return records


def test_temperature_scaling_reduces_nll_and_ece_on_overconfident_data() -> None:
    val_records = _make_overconfident_records("val", n=40)
    golden_records = _make_overconfident_records("golden", n=60)

    fit = fit_temperature(val_records, allowed_split="val")
    t_opt = fit["temperature"]

    assert fit["fitted_split"] == "val"
    assert t_opt > 1.5
    assert fit["nll_after"] < fit["nll_before"]

    raw_ece = compute_ece_from_records(golden_records)["ece"]
    cal_golden = apply_temperature_to_records(golden_records, t_opt)
    cal_ece = compute_ece_from_records(cal_golden)["ece"]

    assert cal_ece < raw_ece
    assert cal_ece < 0.05
    # Temperature scaling preserves argmax predictions and accuracy
    assert [r["pred_label"] for r in cal_golden] == [r["pred_label"] for r in golden_records]


def test_leakage_prevention_blocks_golden_and_train_splits() -> None:
    golden_records = _make_overconfident_records("golden", n=20)
    train_records = _make_overconfident_records("train", n=20)

    with pytest.raises(ValueError, match="Data leakage prevented"):
        fit_temperature(golden_records)

    with pytest.raises(ValueError, match="Data leakage prevented"):
        fit_temperature(train_records)

    mixed = _make_overconfident_records("val", n=10) + golden_records[:1]
    with pytest.raises(ValueError, match="Data leakage prevented"):
        fit_temperature(mixed)


def test_golden_perturbation_cannot_affect_fitted_temperature() -> None:
    val_records = _make_overconfident_records("val", n=30)
    t_first = fit_temperature(val_records)["temperature"]

    # Mutating golden data independently has zero effect on val-fitted T
    golden_a = _make_overconfident_records("golden", n=30)
    golden_b = copy.deepcopy(golden_a)
    for rec in golden_b:
        rec["probabilities"] = {"true": 0.51, "false": 0.49}
    t_second = fit_temperature(val_records)["temperature"]

    assert math.isclose(t_first, t_second, abs_tol=1e-9)
    cal_a = apply_temperature_to_records(golden_a, t_first)
    cal_b = apply_temperature_to_records(golden_b, t_second)
    assert cal_a[0]["answer_confidence"] != cal_b[0]["answer_confidence"]


def test_apply_temperature_preserves_score_and_confidence_separation() -> None:
    score_record = {
        "sample_id": "AH-05-golden-001",
        "node_id": "AH-05",
        "primitive": "score",
        "split": "golden",
        "label": "3",
        "pred_label": "3",
        "score": 2.85,
        "probabilities": {"0": 0.01, "1": 0.02, "2": 0.07, "3": 0.90},
        "answer_confidence": 0.90,
        "entropy_confidence": 0.72,
    }
    calibrated = apply_temperature_to_records([score_record], temperature=2.0)[0]
    assert calibrated["score"] == 2.85
    assert "score_calibrated" in calibrated
    assert calibrated["answer_confidence"] < 0.90
    assert calibrated["answer_confidence"] != calibrated["score"]
    assert calibrated["raw_answer_confidence"] == 0.90

    scaled = apply_temperature_to_probs([0.9, 0.1], temperature=2.0)
    assert len(scaled) == 2
    assert math.isclose(sum(scaled), 1.0, abs_tol=1e-5)
    assert scaled[0] < 0.9
