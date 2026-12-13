"""10-bin Expected Calibration Error (ECE) computation using Python stdlib only."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction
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


def exact_ece_fraction_from_bins(
    bins: Sequence[Mapping[str, Any]],
    total_count: int,
) -> Fraction:
    """Compute exact rational ECE from bin `confidence_sum` and `correct_count` with zero division error."""
    if not isinstance(total_count, int) or isinstance(total_count, bool) or total_count <= 0:
        raise ValueError(f"total_count must be a positive integer, got {total_count!r}.")
    if not bins:
        raise ValueError("Cannot compute exact ECE from empty bins.")

    weighted_gap_sum = Fraction(0)
    for idx, b in enumerate(bins):
        if not isinstance(b, Mapping):
            raise ValueError(f"Bin {idx} must be a mapping, got {type(b).__name__}.")
        if "confidence_sum" not in b:
            raise KeyError(f"Bin {idx} missing required key 'confidence_sum'.")
        if "correct_count" not in b:
            raise KeyError(f"Bin {idx} missing required key 'correct_count'.")

        raw_conf_sum = b["confidence_sum"]
        if isinstance(raw_conf_sum, bool) or not isinstance(raw_conf_sum, (str, int, float, Decimal)):
            raise ValueError(f"Bin {idx} invalid confidence_sum: {raw_conf_sum!r}.")
        if isinstance(raw_conf_sum, float) and not math.isfinite(raw_conf_sum):
            raise ValueError(f"Bin {idx} non-finite confidence_sum: {raw_conf_sum!r}.")
        try:
            conf_sum_dec = (
                raw_conf_sum
                if isinstance(raw_conf_sum, Decimal)
                else Decimal(str(raw_conf_sum).strip())
            )
        except InvalidOperation as exc:
            raise ValueError(f"Bin {idx} unparseable confidence_sum: {raw_conf_sum!r}.") from exc
        if not conf_sum_dec.is_finite():
            raise ValueError(f"Bin {idx} non-finite confidence_sum: {raw_conf_sum!r}.")

        raw_corr = b["correct_count"]
        if not isinstance(raw_corr, int) or isinstance(raw_corr, bool) or raw_corr < 0:
            raise ValueError(f"Bin {idx} invalid correct_count: {raw_corr!r}.")

        conf_sum_frac = Fraction(conf_sum_dec)
        corr_frac = Fraction(raw_corr)
        weighted_gap_sum += abs(conf_sum_frac - corr_frac)

    return weighted_gap_sum / Fraction(total_count)


def compute_ece(
    confidences: Sequence[float | Decimal],
    corrects: Sequence[bool | int | float],
    *,
    n_bins: int = 10,
) -> dict[str, Any]:
    """Compute equal-width Expected Calibration Error (default 10 bins) using exact rational arithmetic.

    Bins cover [0.0, 0.1), [0.1, 0.2), ..., [0.9, 1.0] (1.0 inclusive in the last bin).
    Empty bins are handled safely with count=0, correct_count=0, confidence_sum="0",
    avg_confidence=None, accuracy=None, gap=0.0. Each bin retains lossless `confidence_sum`
    (fixed-point decimal string) and integer `correct_count` so downstream producers and
    verifiers can recompute the exact rational ECE via `exact_ece_fraction_from_bins()`.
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
    with localcontext() as ctx:
        if ctx.prec < 50:
            ctx.prec = 50
        for raw_conf, raw_corr in zip(confidences, corrects):
            conf_dec = _validate_confidence(raw_conf)
            corr_i = 1 if bool(raw_corr) else 0
            idx = _bin_index(conf_dec, n_bins)
            bin_counts[idx] += 1
            bin_correct_counts[idx] += corr_i
            bin_conf_sums[idx] += conf_dec
            total_conf_dec += conf_dec
            total_corr_cnt += corr_i

    weighted_gap_sum_frac = Fraction(0)
    mce_frac = Fraction(0)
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
                    "confidence_sum": "0",
                    "avg_confidence": None,
                    "accuracy": None,
                    "gap": 0.0,
                }
            )
            continue

        conf_sum_dec = bin_conf_sums[i]
        conf_sum_frac = Fraction(conf_sum_dec)
        corr_frac = Fraction(correct_count)
        cnt_frac = Fraction(count)
        avg_conf_frac = conf_sum_frac / cnt_frac
        acc_frac = corr_frac / cnt_frac
        gap_frac = abs(conf_sum_frac - corr_frac) / cnt_frac
        weighted_gap_sum_frac += abs(conf_sum_frac - corr_frac)
        if gap_frac > mce_frac:
            mce_frac = gap_frac
        bins_out.append(
            {
                "index": i,
                "lower": lower,
                "upper": upper,
                "count": count,
                "correct_count": correct_count,
                "confidence_sum": format(conf_sum_dec, "f"),
                "avg_confidence": float(avg_conf_frac),
                "accuracy": float(acc_frac),
                "gap": float(gap_frac),
            }
        )

    total_frac = Fraction(total)
    ece_frac = weighted_gap_sum_frac / total_frac
    accuracy_frac = Fraction(total_corr_cnt, total)
    avg_confidence_frac = Fraction(total_conf_dec) / total_frac

    return {
        "ece": float(ece_frac),
        "mce": float(mce_frac),
        "n_bins": n_bins,
        "total_count": total,
        "accuracy": float(accuracy_frac),
        "avg_confidence": float(avg_confidence_frac),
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
