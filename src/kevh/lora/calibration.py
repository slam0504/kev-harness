"""Val-only early stopping selection and temperature scaling calibration."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from kevh.bench.temperature import (
    DEFAULT_T_MAX,
    DEFAULT_T_MIN,
    apply_temperature_to_records,
    compute_nll,
    fit_temperature,
)
from kevh.lora.adapter import LeakageError


def assert_val_records_only(records: Sequence[Mapping[str, Any]]) -> None:
    """Assert that every prediction record belongs strictly to the `val` split."""
    if not records:
        raise ValueError("Validation records cannot be empty.")
    for idx, rec in enumerate(records):
        split = rec.get("split")
        if split != "val":
            raise LeakageError(
                f"Data leakage prevented: record {idx} (sample_id={rec.get('sample_id')!r}) "
                f"has split={split!r}; early stopping and calibration require split='val' only."
            )


def _assert_val_records_only(records: Sequence[Mapping[str, Any]]) -> None:
    assert_val_records_only(records)


def _val_nll_from_records(val_records: Sequence[Mapping[str, Any]]) -> float:
    assert_val_records_only(val_records)
    distributions: list[list[float]] = []
    targets: list[int] = []
    for rec in val_records:
        probs_map = rec.get("probabilities")
        if not isinstance(probs_map, Mapping) or not probs_map:
            raise ValueError(f"Record {rec.get('sample_id')!r} missing 'probabilities' mapping")
        label = str(rec.get("label"))
        keys = list(probs_map.keys())
        if label not in probs_map:
            raise ValueError(f"Record {rec.get('sample_id')!r} label {label!r} not in probabilities")
        distributions.append([float(probs_map[k]) for k in keys])
        targets.append(keys.index(label))
    return compute_nll(distributions, targets, temperature=1.0)


def select_best_checkpoint_early_stopping(
    epoch_evaluations: Sequence[Mapping[str, Any]],
    *,
    patience: int = 2,
    min_delta: float = 0.0,
) -> dict[str, Any]:
    """Select the best epoch checkpoint strictly from val-split NLL/loss with early stopping."""
    if not epoch_evaluations:
        raise ValueError("epoch_evaluations cannot be empty.")
    if patience < 1:
        raise ValueError(f"patience must be >= 1, got {patience}")
    if min_delta < 0.0:
        raise ValueError(f"min_delta must be >= 0.0, got {min_delta}")

    best_loss: float | None = None
    best_epoch: int | None = None
    best_checkpoint: str | None = None
    no_improve_epochs = 0
    stopped_early = False
    stop_epoch: int | None = None
    history: list[dict[str, Any]] = []

    for entry in epoch_evaluations:
        split = entry.get("split")
        if split != "val":
            raise LeakageError(
                f"Data leakage prevented: early stopping entry has split={split!r}, expected 'val'."
            )
        epoch = int(entry["epoch"])
        checkpoint = str(entry["checkpoint"])

        if "val_records" in entry:
            val_loss = _val_nll_from_records(entry["val_records"])
        elif "val_nll" in entry:
            val_loss = float(entry["val_nll"])
        elif "val_loss" in entry:
            val_loss = float(entry["val_loss"])
        else:
            raise ValueError(
                f"Epoch {epoch} evaluation missing 'val_nll', 'val_loss', or 'val_records'."
            )

        history.append({"epoch": epoch, "checkpoint": checkpoint, "val_loss": round(val_loss, 6)})

        if best_loss is None or val_loss < (best_loss - min_delta):
            best_loss = val_loss
            best_epoch = epoch
            best_checkpoint = checkpoint
            no_improve_epochs = 0
        else:
            no_improve_epochs += 1
            if no_improve_epochs >= patience:
                stopped_early = True
                stop_epoch = epoch
                break

    return {
        "best_epoch": best_epoch,
        "best_checkpoint": best_checkpoint,
        "best_val_loss": round(float(best_loss), 6) if best_loss is not None else None,
        "stopped_early": stopped_early,
        "stop_epoch": stop_epoch,
        "patience": patience,
        "min_delta": min_delta,
        "history": history,
    }


select_best_checkpoint = select_best_checkpoint_early_stopping


def calibrate_val_predictions(
    val_records: Sequence[Mapping[str, Any]],
    *,
    t_min: float = DEFAULT_T_MIN,
    t_max: float = DEFAULT_T_MAX,
) -> dict[str, Any]:
    """Fit post-hoc temperature scaling strictly on `val` records via kevh.bench.temperature."""
    assert_val_records_only(val_records)
    fit = fit_temperature(val_records, allowed_split="val", t_min=t_min, t_max=t_max)
    calibrated_val = apply_temperature_to_records(val_records, fit["temperature"])
    return {
        "temperature": fit["temperature"],
        "nll_before": fit["nll_before"],
        "nll_after": fit["nll_after"],
        "sample_count": fit["sample_count"],
        "fitted_split": fit["fitted_split"],
        "calibrated_val_records": calibrated_val,
    }


calibrate_checkpoint_val_only = calibrate_val_predictions
