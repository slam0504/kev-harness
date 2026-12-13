"""10-bin Expected Calibration Error (ECE) computation using Python stdlib only."""

from __future__ import annotations

from decimal import Decimal
import math
from typing import Any, Mapping, Sequence


def _validate_confidence(value: float | Decimal) -> Decimal:
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError(f"Confidence must be finite, got {value!r}.")
        conf_f = float(value)
        if conf_f < -1e-9 or conf_f > 1.0 + 1e-9:
            raise ValueError(f"Confidence must be in [0.0, 1.0], got {value!r}.")
        if value < Decimal(0):
            return Decimal(0)
        if value > Decimal(1):
            return Decimal(1)
        return value

    conf = float(value)
    if not math.isfinite(conf):
        raise ValueError(f"Confidence must be finite, got {value!r}.")
    if conf < -1e-9 or conf > 1.0 + 1e-9:
        raise ValueError(f"Confidence must be in [0.0, 1.0], got {conf!r}.")
    clamped = max(0.0, min(1.0, conf))
    return Decimal(str(clamped))


def _bin_index(confidence: Decimal, n_bins: int) -> int:
    """Assign confidence in [0.0, 1.0] to half-open bins [i/n, (i+1)/n), with 1.0 in last bin."""
    if confidence >= Decimal(1):
        return n_bins - 1
    idx = int(confidence * Decimal(n_bins))
    if idx < 0:
        return 0
    if idx >= n_bins:
        return n_bins - 1
    return idx


def compute_ece(
    confidences: Sequence[float | Decimal],
    corrects: Sequence[bool | int | float],
    *,
    n_bins: int = 10,
) -> dict[str, Any]:
    """Compute equal-width Expected Calibration Error (default 10 bins) using Decimal precision.

    Bins cover [0.0, 0.1), [0.1, 0.2), ..., [0.9, 1.0] (1.0 inclusive in the last bin).
    Empty bins are handled safely with count=0, correct_count=0, avg_confidence=None,
    accuracy=None, gap=0.0. Metrics are returned at full unrounded float precision so
    downstream hard-gate comparisons never lose tail digits.
    """
    if n_bins < 1:
        raise ValueError(f"n_bins must be >= 1, got {n_bins!r}.")
    if len(confidences) != len(corrects):
        raise ValueError(
            f"confidences ({len(confidences)}) and corrects ({len(corrects)}) must have equal length."
        )
    total = len(confidences)
    if total == 0:
        raise ValueError("Cannot compute ECE on empty inputs.")

    bin_counts: list[int] = [0] * n_bins
    bin_correct_counts: list[int] = [0] * n_bins
    bin_conf_sums: list[Decimal] = [Decimal(0) for _ in range(n_bins)]

    total_conf_dec = Decimal(0)
    total_corr_cnt = 0
    for raw_conf, raw_corr in zip(confidences, corrects):
        conf_dec = _validate_confidence(raw_conf)
        corr_i = 1 if bool(raw_corr) else 0
        idx = _bin_index(conf_dec, n_bins)
        bin_counts[idx] += 1
        bin_correct_counts[idx] += corr_i
        bin_conf_sums[idx] += conf_dec
        total_conf_dec += conf_dec
        total_corr_cnt += corr_i

    total_dec = Decimal(total)
    weighted_gap_sum = Decimal(0)
    mce_dec = Decimal(0)
    bins_out: list[dict[str, Any]] = []
    for i in range(n_bins):
        lower = round(i / n_bins, 6)
        upper = round((i + 1) / n_bins, 6)
        count = bin_counts[i]
        correct_count = bin_correct_counts[i]
        if count == 0:
            bins_out.append(
                {
                    "index": i,
                    "lower": lower,
                    "upper": upper,
                    "count": 0,
                    "correct_count": 0,
                    "avg_confidence": None,
                    "accuracy": None,
                    "gap": 0.0,
                }
            )
            continue

        cnt_dec = Decimal(count)
        avg_conf_dec = bin_conf_sums[i] / cnt_dec
        acc_dec = Decimal(correct_count) / cnt_dec
        gap_dec = abs(acc_dec - avg_conf_dec)
        weighted_gap_sum += cnt_dec * gap_dec
        if gap_dec > mce_dec:
            mce_dec = gap_dec
        bins_out.append(
            {
                "index": i,
                "lower": lower,
                "upper": upper,
                "count": count,
                "correct_count": correct_count,
                "avg_confidence": float(avg_conf_dec),
                "accuracy": float(acc_dec),
                "gap": float(gap_dec),
            }
        )

    ece_dec = weighted_gap_sum / total_dec
    accuracy_dec = Decimal(total_corr_cnt) / total_dec
    avg_confidence_dec = total_conf_dec / total_dec

    return {
        "ece": float(ece_dec),
        "mce": float(mce_dec),
        "n_bins": n_bins,
        "total_count": total,
        "accuracy": float(accuracy_dec),
        "avg_confidence": float(avg_confidence_dec),
        "bins": bins_out,
    }


def compute_ece_from_records(
    records: Sequence[Mapping[str, Any]],
    *,
    confidence_key: str = "answer_confidence",
    n_bins: int = 10,
) -> dict[str, Any]:
    """Compute ECE from structured prediction records.

    Explicitly enforces using `answer_confidence` (never `score`) by default.
    """
    if confidence_key == "score":
        raise ValueError(
            "Score/confidence separation violation: ECE must use 'answer_confidence', not 'score'."
        )
    if not records:
        raise ValueError("Cannot compute ECE on empty records.")

    confidences: list[float] = []
    corrects: list[bool] = []
    for idx, rec in enumerate(records):
        if confidence_key not in rec:
            raise KeyError(f"Record {idx} missing required key {confidence_key!r}.")
        confidences.append(float(rec[confidence_key]))
        if "correct" in rec:
            corrects.append(bool(rec["correct"]))
        elif "pred_label" in rec and "label" in rec:
            corrects.append(str(rec["pred_label"]) == str(rec["label"]))
        else:
            raise KeyError(
                f"Record {idx} must include 'correct' or both 'pred_label' and 'label'."
            )
    return compute_ece(confidences, corrects, n_bins=n_bins)
