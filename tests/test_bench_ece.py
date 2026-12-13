"""Unit tests for 10-bin Expected Calibration Error (ECE) with analytic ground truth."""

from __future__ import annotations

import math
import pytest

from kevh.bench.ece import compute_ece, compute_ece_from_records


def test_perfect_calibration_zero_ece() -> None:
    # Bin 0.7-0.8: 4 samples at 0.75, 3 correct (acc=0.75, gap=0)
    # Bin 0.9-1.0: 5 samples at 1.0, 5 correct (acc=1.0, gap=0)
    confs = [0.75, 0.75, 0.75, 0.75, 1.0, 1.0, 1.0, 1.0, 1.0]
    corrs = [True, True, True, False, True, True, True, True, True]
    res = compute_ece(confs, corrs, n_bins=10)

    assert res["ece"] == 0.0
    assert res["mce"] == 0.0
    assert res["total_count"] == 9
    assert len(res["bins"]) == 10
    assert res["bins"][7]["count"] == 4
    assert res["bins"][7]["gap"] == 0.0
    assert res["bins"][9]["count"] == 5
    assert res["bins"][9]["gap"] == 0.0
    # Empty bin handling
    assert res["bins"][0]["count"] == 0
    assert res["bins"][0]["avg_confidence"] is None
    assert res["bins"][0]["accuracy"] is None
    assert res["bins"][0]["gap"] == 0.0


def test_analytic_known_ece_value() -> None:
    # Bin 8 ([0.8, 0.9)): 2 samples at 0.85, 1 correct -> acc=0.50, gap=0.35
    # Bin 9 ([0.9, 1.0]): 2 samples at 0.95, 2 correct -> acc=1.00, gap=0.05
    # Weighted ECE = (2/4)*0.35 + (2/4)*0.05 = 0.20, MCE = 0.35
    confs = [0.85, 0.85, 0.95, 0.95]
    corrs = [True, False, True, True]
    res = compute_ece(confs, corrs, n_bins=10)

    assert math.isclose(res["ece"], 0.20, abs_tol=1e-6)
    assert math.isclose(res["mce"], 0.35, abs_tol=1e-6)
    assert math.isclose(res["accuracy"], 0.75, abs_tol=1e-6)
    assert math.isclose(res["avg_confidence"], 0.90, abs_tol=1e-6)


def test_boundary_confidences_zero_and_one() -> None:
    # 0.0 goes to bin 0; 0.1 goes to bin 1; 0.9 goes to bin 9; 1.0 goes to bin 9
    confs = [0.0, 0.1, 0.9, 1.0]
    corrs = [False, False, True, True]
    res = compute_ece(confs, corrs, n_bins=10)

    assert res["bins"][0]["count"] == 1
    assert res["bins"][1]["count"] == 1
    assert res["bins"][9]["count"] == 2
    # bin0: avg=0.0, acc=0.0 -> gap=0.0
    # bin1: avg=0.1, acc=0.0 -> gap=0.1
    # bin9: avg=0.95, acc=1.0 -> gap=0.05
    # ECE = (1/4)*0.0 + (1/4)*0.1 + (2/4)*0.05 = 0.05
    assert math.isclose(res["ece"], 0.05, abs_tol=1e-6)


def test_compute_ece_from_records_rejects_score_key() -> None:
    records = [
        {"answer_confidence": 0.9, "score": 2.5, "label": "3", "pred_label": "3"},
        {"answer_confidence": 0.8, "score": 1.2, "label": "1", "pred_label": "1"},
    ]
    res = compute_ece_from_records(records)
    assert math.isclose(res["ece"], 0.15, abs_tol=1e-6)

    with pytest.raises(ValueError, match="answer_confidence"):
        compute_ece_from_records(records, confidence_key="score")


def test_invalid_inputs_raise() -> None:
    with pytest.raises(ValueError):
        compute_ece([], [])
    with pytest.raises(ValueError):
        compute_ece([0.5], [True, False])
    with pytest.raises(ValueError):
        compute_ece([1.2], [True])
    with pytest.raises(ValueError):
        compute_ece([float("nan")], [True])
