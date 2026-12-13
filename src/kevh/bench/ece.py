"""10-bin Expected Calibration Error (ECE) computation using Python stdlib only."""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence


def _validate_confidence(value: float) -> float:
    conf = float(value)
    if not math.isfinite(conf):
        raise ValueError(f"Confidence must be finite, got {value!r}.")
    if conf < -1e-9 or conf > 1.0 + 1e-9:
        raise ValueError(f"Confidence must be in [0.0, 1.0], got {conf!r}.")
    return max(0.0, min(1.0, conf))


def _bin_index(confidence: float, n_bins: int) -> int:
    """Assign confidence in [0.0, 1.0] to half-open bins [i/n, (i+1)/n), with 1.0 in last bin."""
    if confidence >= 1.0:
        return n_bins - 1
    idx = int(math.floor(confidence * n_bins))
    if idx < 0:
        return 0
    if idx >= n_bins:
        return n_bins - 1
    return idx


def compute_ece(
    confidences: Sequence[float],
    corrects: Sequence[bool | int | float],
    *,
    n_bins: int = 10,
) -> dict[str, Any]:
    """Compute equal-width Expected Calibration Error (default 10 bins).

    Bins cover [0.0, 0.1), [0.1, 0.2), ..., [0.9, 1.0] (1.0 inclusive in the last bin).
    Empty bins are handled safely with count=0, avg_confidence=None, accuracy=None, gap=0.0.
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

    bin_confs: list[list[float]] = [[] for _ in range(n_bins)]
    bin_corrs: list[list[float]] = [[] for _ in range(n_bins)]

    total_conf = 0.0
    total_corr = 0.0
    for raw_conf, raw_corr in zip(confidences, corrects):
        conf = _validate_confidence(raw_conf)
        corr = 1.0 if bool(raw_corr) else 0.0
        idx = _bin_index(conf, n_bins)
        bin_confs[idx].append(conf)
        bin_corrs[idx].append(corr)
        total_conf += conf
        total_corr += corr

    ece = 0.0
    mce = 0.0
    bins_out: list[dict[str, Any]] = []
    for i in range(n_bins):
        lower = round(i / n_bins, 6)
        upper = round((i + 1) / n_bins, 6)
        count = len(bin_confs[i])
        if count == 0:
            bins_out.append(
                {
                    "index": i,
                    "lower": lower,
                    "upper": upper,
                    "count": 0,
                    "avg_confidence": None,
                    "accuracy": None,
                    "gap": 0.0,
                }
            )
            continue

        avg_conf = sum(bin_confs[i]) / count
        acc = sum(bin_corrs[i]) / count
        gap = abs(acc - avg_conf)
        ece += (count / total) * gap
        if gap > mce:
            mce = gap
        bins_out.append(
            {
                "index": i,
                "lower": lower,
                "upper": upper,
                "count": count,
                "avg_confidence": round(avg_conf, 6),
                "accuracy": round(acc, 6),
                "gap": round(gap, 6),
            }
        )

    return {
        "ece": round(ece, 6),
        "mce": round(mce, 6),
        "n_bins": n_bins,
        "total_count": total,
        "accuracy": round(total_corr / total, 6),
        "avg_confidence": round(total_conf / total, 6),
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
