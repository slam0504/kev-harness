"""Unit tests for 10-bin Expected Calibration Error (ECE) with analytic ground truth."""

from __future__ import annotations

from fractions import Fraction
import json
import math
import pytest

from kevh.bench.ece import compute_ece, compute_ece_from_records, exact_ece_fraction_from_bins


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


def test_b6_unrounded_decimal_precision_and_correct_count() -> None:
    # Codex B6 counterexample: 497 samples at 0.955433 with 450 correct
    # Exact ECE = 0.955433 - 450/497 = 0.050000404426559356... > 0.05
    over = compute_ece([0.955433] * 497, [True] * 450 + [False] * 47)
    assert over["ece"] > 0.05
    assert math.isclose(over["ece"], 0.955433 - 450 / 497, abs_tol=1e-12)
    assert over["bins"][9]["count"] == 497
    assert over["bins"][9]["correct_count"] == 450
    assert math.isclose(over["bins"][9]["accuracy"], 450 / 497, abs_tol=1e-12)
    assert over["bins"][9]["gap"] > 0.05
    for idx in range(9):
        assert over["bins"][idx]["count"] == 0
        assert over["bins"][idx]["correct_count"] == 0

    # Control group just below 0.05: 0.955432 - 450/497 = 0.049999404426559356... < 0.05
    under = compute_ece([0.955432] * 497, [True] * 450 + [False] * 47)
    assert under["ece"] < 0.05
    assert math.isclose(under["ece"], 0.955432 - 450 / 497, abs_tol=1e-12)
    assert under["bins"][9]["correct_count"] == 450

    # Exact 0.05 boundary must remain == 0.05 (no float drift above 0.05)
    exact = compute_ece([0.95] * 100, [True] * 90 + [False] * 10)
    assert exact["ece"] == 0.05
    assert exact["bins"][9]["count"] == 100
    assert exact["bins"][9]["correct_count"] == 90

    # IEEE-754 subtraction trap (0.90 - 0.85 = 0.050000000000000044 in float64) must remain == 0.05
    exact_ieee = compute_ece([0.90] * 1000, [True] * 850 + [False] * 150)
    assert exact_ieee["ece"] == 0.05
    assert exact_ieee["bins"][9]["correct_count"] == 850


def test_b7_exact_confidence_sum_and_fraction_roundtrip_on_497_boundary() -> None:
    # Codex B7 exact legal boundary: 496 * 0.9051 + 0.9204 = 449.85, 425 correct -> (449.85 - 425)/497 == 0.05
    confs = [0.9051] * 496 + [0.9204]
    corrs = [True] * 425 + [False] * 72
    res = compute_ece(confs, corrs, n_bins=10)

    assert res["ece"] == 0.05
    assert res["bins"][9]["count"] == 497
    assert res["bins"][9]["correct_count"] == 425
    assert res["bins"][9]["confidence_sum"] == "449.8500"
    for idx in range(9):
        assert res["bins"][idx]["count"] == 0
        assert res["bins"][idx]["correct_count"] == 0
        assert res["bins"][idx]["confidence_sum"] == "0"

    # Exact Fraction must survive JSON serialization roundtrip without any division drift
    rt = json.loads(json.dumps(res))
    exact_frac = exact_ece_fraction_from_bins(rt["bins"], rt["total_count"])
    assert exact_frac == Fraction(1, 20)
    assert float(exact_frac) == 0.05

    # Slightly below 0.05 (496 * 0.9051 + 0.9203 = 449.8499 -> 24.8499/497 < 0.05)
    under = compute_ece([0.9051] * 496 + [0.9203], corrs, n_bins=10)
    assert exact_ece_fraction_from_bins(under["bins"], 497) < Fraction(1, 20)
    assert under["ece"] < 0.05

    # Slightly above 0.05 (496 * 0.9051 + 0.9205 = 449.8501 -> 24.8501/497 > 0.05)
    over = compute_ece([0.9051] * 496 + [0.9205], corrs, n_bins=10)
    assert exact_ece_fraction_from_bins(over["bins"], 497) > Fraction(1, 20)
    assert over["ece"] > 0.05

    # B6 counterexample remains strictly > Fraction(1, 20)
    b6 = compute_ece([0.955433] * 497, [True] * 450 + [False] * 47, n_bins=10)
    assert exact_ece_fraction_from_bins(b6["bins"], 497) == Fraction(24850201, 497000000)
    assert exact_ece_fraction_from_bins(b6["bins"], 497) > Fraction(1, 20)


def test_dynamic_sample_sizes_20_and_220_exact_ece_threshold_boundary() -> None:
    """ECE calculation and exact Fraction roundtrip work cleanly on smaller public-mode sample counts."""
    # n = 20: 19/20 = 0.95 accuracy at 0.90 confidence -> exact ECE = 0.05 == Fraction(1, 20)
    res_20 = compute_ece([0.90] * 20, [True] * 19 + [False], n_bins=10)
    assert res_20["total_count"] == 20
    assert exact_ece_fraction_from_bins(res_20["bins"], 20) == Fraction(1, 20)

    # n = 220: 209/220 = 0.95 accuracy at 0.90 confidence -> exact ECE = 0.05 == Fraction(1, 20)
    res_220 = compute_ece([0.90] * 220, [True] * 209 + [False] * 11, n_bins=10)
    assert res_220["total_count"] == 220
    assert exact_ece_fraction_from_bins(res_220["bins"], 220) == Fraction(1, 20)

    # n = 220 slightly over 0.05 (|0.8999 - 0.95| = 0.0501 > 0.05) -> > Fraction(1, 20)
    over_220 = compute_ece([0.8999] * 220, [True] * 209 + [False] * 11, n_bins=10)
    assert exact_ece_fraction_from_bins(over_220["bins"], 220) > Fraction(1, 20)
