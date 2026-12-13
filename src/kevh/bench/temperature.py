"""Post-hoc temperature scaling fitted strictly on the val split (stdlib only)."""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

DEFAULT_EPS = 1e-12
DEFAULT_T_MIN = 0.05
DEFAULT_T_MAX = 10.0


def _softmax(logits: Sequence[float]) -> list[float]:
    if not logits:
        raise ValueError("Logits sequence cannot be empty.")
    max_z = max(logits)
    exps = [math.exp(z - max_z) for z in logits]
    denom = sum(exps)
    if denom <= 0.0 or not math.isfinite(denom):
        return [1.0 / len(logits)] * len(logits)
    return [v / denom for v in exps]


def _normalize_probs(probs: Sequence[float]) -> list[float]:
    if not probs:
        raise ValueError("Probability sequence cannot be empty.")
    cleaned = [max(0.0, float(p)) for p in probs]
    total = sum(cleaned)
    if total <= 0.0 or not math.isfinite(total):
        return [1.0 / len(cleaned)] * len(cleaned)
    return [p / total for p in cleaned]


def _entropy_confidence(probs: Sequence[float]) -> float:
    norm = _normalize_probs(probs)
    k = len(norm)
    if k <= 1:
        return 1.0
    entropy = -sum(p * math.log(p) for p in norm if p > 0.0)
    return round(max(0.0, min(1.0, 1.0 - entropy / math.log(k))), 6)


def _scale_probs_seq(
    probs: Sequence[float],
    temperature: float,
    *,
    eps: float = DEFAULT_EPS,
) -> list[float]:
    if not math.isfinite(temperature) or temperature <= 0.0:
        raise ValueError(f"temperature must be finite and > 0, got {temperature!r}.")
    norm = _normalize_probs(probs)
    log_p = [math.log(max(p, eps)) / temperature for p in norm]
    return _softmax(log_p)


def apply_temperature_to_probs(
    probs: Mapping[str, float] | Sequence[float],
    temperature: float,
    *,
    eps: float = DEFAULT_EPS,
) -> dict[str, float] | list[float]:
    """Scale a probability distribution via softmax(log(p + eps) / T)."""
    if isinstance(probs, Mapping):
        keys = list(probs.keys())
        scaled = _scale_probs_seq([float(probs[k]) for k in keys], temperature, eps=eps)
        return {k: round(v, 6) for k, v in zip(keys, scaled)}
    scaled = _scale_probs_seq(probs, temperature, eps=eps)
    return [round(v, 6) for v in scaled]


def compute_nll(
    distributions: Sequence[Sequence[float]],
    target_indices: Sequence[int],
    temperature: float = 1.0,
    *,
    eps: float = DEFAULT_EPS,
) -> float:
    """Compute mean negative log-likelihood on distributions after scaling by temperature."""
    if len(distributions) != len(target_indices):
        raise ValueError("distributions and target_indices must have equal length.")
    if not distributions:
        raise ValueError("Cannot compute NLL on empty distributions.")

    total_nll = 0.0
    for probs, y_idx in zip(distributions, target_indices):
        if y_idx < 0 or y_idx >= len(probs):
            raise ValueError(f"Target index {y_idx} out of range for {len(probs)} classes.")
        scaled = _scale_probs_seq(probs, temperature, eps=eps)
        total_nll += -math.log(max(scaled[y_idx], eps))
    return total_nll / len(distributions)


def fit_temperature_from_distributions(
    distributions: Sequence[Sequence[float]],
    target_indices: Sequence[int],
    *,
    t_min: float = DEFAULT_T_MIN,
    t_max: float = DEFAULT_T_MAX,
    grid_points: int = 80,
    tol: float = 1e-5,
    eps: float = DEFAULT_EPS,
) -> dict[str, Any]:
    """Find scalar T > 0 minimizing mean NLL via log-grid search + golden-section refinement."""
    if t_min <= 0.0 or t_max <= t_min:
        raise ValueError(f"Invalid search bounds: t_min={t_min}, t_max={t_max}.")
    if grid_points < 4:
        raise ValueError(f"grid_points must be >= 4, got {grid_points}.")

    nll_before = compute_nll(distributions, target_indices, temperature=1.0, eps=eps)

    log_lo = math.log(t_min)
    log_hi = math.log(t_max)
    step = (log_hi - log_lo) / (grid_points - 1)
    grid_ts = [math.exp(log_lo + i * step) for i in range(grid_points)]
    grid_losses = [
        compute_nll(distributions, target_indices, temperature=t, eps=eps) for t in grid_ts
    ]

    best_idx = min(range(len(grid_ts)), key=lambda i: grid_losses[i])
    bracket_lo = log_lo if best_idx == 0 else log_lo + (best_idx - 1) * step
    bracket_hi = log_hi if best_idx == grid_points - 1 else log_lo + (best_idx + 1) * step

    # Golden-section search in log(T) space for smooth scale invariance
    inv_phi = (math.sqrt(5.0) - 1.0) / 2.0
    a = bracket_lo
    b = bracket_hi
    c = b - inv_phi * (b - a)
    d = a + inv_phi * (b - a)
    fc = compute_nll(distributions, target_indices, temperature=math.exp(c), eps=eps)
    fd = compute_nll(distributions, target_indices, temperature=math.exp(d), eps=eps)

    for _ in range(80):
        if abs(b - a) < tol:
            break
        if fc < fd:
            b = d
            d = c
            fd = fc
            c = b - inv_phi * (b - a)
            fc = compute_nll(distributions, target_indices, temperature=math.exp(c), eps=eps)
        else:
            a = c
            c = d
            fc = fd
            d = a + inv_phi * (b - a)
            fd = compute_nll(distributions, target_indices, temperature=math.exp(d), eps=eps)

    best_log_t = 0.5 * (a + b)
    best_t = math.exp(best_log_t)
    best_nll = compute_nll(distributions, target_indices, temperature=best_t, eps=eps)

    # Also check unscaled T=1.0 in case T=1.0 is strictly better due to rounding
    if nll_before < best_nll:
        best_t = 1.0
        best_nll = nll_before

    return {
        "temperature": round(best_t, 6),
        "nll_before": round(nll_before, 6),
        "nll_after": round(best_nll, 6),
        "sample_count": len(distributions),
    }


def _extract_distribution_and_target(record: Mapping[str, Any]) -> tuple[list[str], list[float], int]:
    probs_map = record.get("probabilities")
    if not isinstance(probs_map, Mapping) or not probs_map:
        raise ValueError("Record missing non-empty 'probabilities' mapping.")
    label = str(record.get("label"))
    keys = list(probs_map.keys())
    if label not in probs_map:
        raise ValueError(
            f"Record label {label!r} not found in probability keys {keys!r} "
            f"(sample_id={record.get('sample_id')!r})."
        )
    probs_seq = [float(probs_map[k]) for k in keys]
    return keys, probs_seq, keys.index(label)


def fit_temperature(
    val_records: Sequence[Mapping[str, Any]],
    *,
    allowed_split: str = "val",
    t_min: float = DEFAULT_T_MIN,
    t_max: float = DEFAULT_T_MAX,
    eps: float = DEFAULT_EPS,
) -> dict[str, Any]:
    """Fit scalar temperature strictly on `val` records; blocks golden/train leakage."""
    if not val_records:
        raise ValueError("Cannot fit temperature on empty val_records.")
    if allowed_split != "val":
        raise ValueError(
            f"Data leakage prevented: temperature fitting is only allowed on 'val', got {allowed_split!r}."
        )

    distributions: list[list[float]] = []
    target_indices: list[int] = []
    for idx, rec in enumerate(val_records):
        split = rec.get("split")
        if split is not None and str(split) != "val":
            raise ValueError(
                f"Data leakage prevented: record {idx} (sample_id={rec.get('sample_id')!r}) "
                f"belongs to split {split!r}; temperature scaling may ONLY be fitted on 'val'."
            )
        _, probs_seq, y_idx = _extract_distribution_and_target(rec)
        distributions.append(probs_seq)
        target_indices.append(y_idx)

    result = fit_temperature_from_distributions(
        distributions,
        target_indices,
        t_min=t_min,
        t_max=t_max,
        eps=eps,
    )
    result["fitted_split"] = "val"
    return result


def apply_temperature_to_records(
    records: Sequence[Mapping[str, Any]],
    temperature: float,
    *,
    eps: float = DEFAULT_EPS,
) -> list[dict[str, Any]]:
    """Return new records with calibrated probabilities and updated answer_confidence.

    Preserves `score` as a distinct field (never merged with `answer_confidence`).
    """
    calibrated_records: list[dict[str, Any]] = []
    for rec in records:
        probs_map = rec.get("probabilities")
        if not isinstance(probs_map, Mapping) or not probs_map:
            raise ValueError(
                f"Record missing non-empty 'probabilities' (sample_id={rec.get('sample_id')!r})."
            )
        keys = list(probs_map.keys())
        scaled_seq = _scale_probs_seq([float(probs_map[k]) for k in keys], temperature, eps=eps)
        scaled_map = {k: round(v, 6) for k, v in zip(keys, scaled_seq)}
        best_idx = max(range(len(scaled_seq)), key=lambda i: scaled_seq[i])
        pred_label = keys[best_idx]
        ans_conf = round(scaled_seq[best_idx], 6)
        ent_conf = _entropy_confidence(scaled_seq)

        updated = dict(rec)
        if "raw_answer_confidence" not in updated and "answer_confidence" in rec:
            updated["raw_answer_confidence"] = float(rec["answer_confidence"])
        updated["probabilities"] = scaled_map
        updated["pred_label"] = pred_label
        updated["answer_confidence"] = ans_conf
        updated["entropy_confidence"] = ent_conf
        updated["temperature_applied"] = round(float(temperature), 6)
        if "label" in updated:
            updated["correct"] = str(pred_label) == str(updated["label"])
        if updated.get("primitive") == "score":
            # Keep raw `score` intact and record calibrated expected score separately
            try:
                expected_cal = sum(int(k) * v for k, v in zip(keys, scaled_seq))
                updated["score_calibrated"] = round(expected_cal, 6)
            except ValueError:
                pass
        calibrated_records.append(updated)
    return calibrated_records
