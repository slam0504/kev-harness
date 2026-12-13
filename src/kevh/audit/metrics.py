"""Inter-rater agreement, confusion matrix, and exact Cohen's kappa metrics."""

from __future__ import annotations

from collections import Counter
from fractions import Fraction
import math
from typing import Any, Sequence


def compute_agreement_metrics(
    pairs: Sequence[tuple[str, str]],
    *,
    labels: Sequence[str] | None = None,
    min_samples_for_kappa: int = 2,
) -> dict[str, Any]:
    """Compute raw agreement, exact Cohen's kappa, and confusion matrix.

    Degenerate cases:
    - reviewed_count < min_samples_for_kappa (e.g., 0 or 1):
      cohens_kappa=None, kappa_status="insufficient_samples"
    - p_e == 1.0 (all predictions and reviews fall in one single class):
      cohens_kappa=None, kappa_status="degenerate_single_class"
    """
    if min_samples_for_kappa < 1:
        raise ValueError(f"min_samples_for_kappa must be >= 1, got {min_samples_for_kappa!r}")

    n = len(pairs)
    if n == 0:
        return {
            "reviewed_count": 0,
            "agreement_count": 0,
            "disagreement_count": 0,
            "raw_agreement": None,
            "expected_agreement": None,
            "cohens_kappa": None,
            "kappa_status": "insufficient_samples",
            "confusion_matrix": {},
        }

    observed_labels = {a for a, _ in pairs} | {r for _, r in pairs}
    ordered_labels = sorted(set(labels or ()) | observed_labels)

    auto_counts: Counter[str] = Counter()
    rev_counts: Counter[str] = Counter()
    cell_counts: Counter[tuple[str, str]] = Counter()
    agree = 0

    for auto_lbl, rev_lbl in pairs:
        auto_counts[auto_lbl] += 1
        rev_counts[rev_lbl] += 1
        cell_counts[(auto_lbl, rev_lbl)] += 1
        if auto_lbl == rev_lbl:
            agree += 1

    confusion_matrix: dict[str, dict[str, int]] = {
        a_lbl: {r_lbl: cell_counts.get((a_lbl, r_lbl), 0) for r_lbl in ordered_labels}
        for a_lbl in ordered_labels
    }

    p_o = Fraction(agree, n)
    p_e = sum(
        (Fraction(auto_counts[lbl], n) * Fraction(rev_counts[lbl], n))
        for lbl in ordered_labels
    )

    raw_agreement = float(p_o)
    expected_agreement = float(p_e)

    if n < min_samples_for_kappa:
        return {
            "reviewed_count": n,
            "agreement_count": agree,
            "disagreement_count": n - agree,
            "raw_agreement": raw_agreement,
            "expected_agreement": expected_agreement,
            "cohens_kappa": None,
            "kappa_status": "insufficient_samples",
            "confusion_matrix": confusion_matrix,
        }

    if p_e >= Fraction(1, 1):
        return {
            "reviewed_count": n,
            "agreement_count": agree,
            "disagreement_count": n - agree,
            "raw_agreement": raw_agreement,
            "expected_agreement": 1.0,
            "cohens_kappa": None,
            "kappa_status": "degenerate_single_class",
            "confusion_matrix": confusion_matrix,
        }

    kappa_frac = (p_o - p_e) / (Fraction(1, 1) - p_e)
    kappa = float(kappa_frac)
    if not math.isfinite(kappa):
        raise ArithmeticError(f"Non-finite kappa computed from p_o={p_o}, p_e={p_e}")

    return {
        "reviewed_count": n,
        "agreement_count": agree,
        "disagreement_count": n - agree,
        "raw_agreement": raw_agreement,
        "expected_agreement": expected_agreement,
        "cohens_kappa": kappa,
        "kappa_status": "ok",
        "confusion_matrix": confusion_matrix,
    }
