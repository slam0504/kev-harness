"""Phase 1 Go / No-Go / Trigger-LoRA verdict engine backed by config/thresholds.json."""

from __future__ import annotations

from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from kevh import registry
from kevh.bench.ece import exact_ece_fraction_from_bins

REQUIRED_MODELS: tuple[str, ...] = ("kev-0.8b", "kev-4b", "laya-multilingual")
VALID_VERDICTS: frozenset[str] = frozenset({"GO", "NO-GO", "TRIGGER_LORA"})


def _to_fraction(value: int | float | Decimal | Fraction) -> Fraction:
    if isinstance(value, Fraction):
        return value
    if isinstance(value, Decimal):
        return Fraction(value)
    if isinstance(value, int) and not isinstance(value, bool):
        return Fraction(value)
    return Fraction(Decimal(str(value)))


def _coerce_metric(value: Any) -> float | Decimal | Fraction:
    if isinstance(value, (Fraction, Decimal)):
        return value
    return float(value)


def _resolve_model_ece_fraction(entry: Mapping[str, Any]) -> Fraction:
    raw_ece = entry["ece_calibrated"]
    if isinstance(raw_ece, Fraction):
        return raw_ece
    bins = entry.get("ece_calibrated_bins")
    sample_count = entry.get("sample_count")
    if (
        isinstance(bins, Sequence)
        and not isinstance(bins, (str, bytes))
        and bins
        and isinstance(sample_count, int)
        and not isinstance(sample_count, bool)
        and sample_count > 0
        and all(
            isinstance(b, Mapping) and "confidence_sum" in b and "correct_count" in b
            for b in bins
        )
    ):
        try:
            return exact_ece_fraction_from_bins(bins, sample_count)
        except (KeyError, ValueError, TypeError):
            pass
    return _to_fraction(_coerce_metric(raw_ece))


def probe_l2_baseline(repo_root: Path | str | None = None) -> dict[str, Any]:
    """Audit `@spike06/data/baseline.json` honestly for Assumption A4 (L2 FN baseline).

    Returns `l2_baseline_fn_rate = None` whenever the baseline file is marked
    `UNVERIFIED_PARAMETRIC_MODEL` or lacks an empirical golden-set L2 FN measurement.
    """
    source_ref = "@spike06/data/baseline.json"
    assumptions_status = "SOURCE_UNAVAILABLE"
    verified_empirical = False
    l2_baseline_fn_rate: float | None = None

    try:
        spike06_dir = registry.resolve_root("spike06", repo_root=repo_root)
        baseline_file = spike06_dir / "data" / "baseline.json"
        if baseline_file.is_file():
            payload = json.loads(baseline_file.read_text(encoding="utf-8"))
            assumptions_status = str(payload.get("assumptions_status", "UNKNOWN"))
            if assumptions_status == "VERIFIED_EMPIRICAL_GOLDEN_L2":
                raw_fn = payload.get("l2_empirical_golden_fn_rate")
                if isinstance(raw_fn, (int, float)):
                    l2_baseline_fn_rate = float(raw_fn)
                    verified_empirical = True
    except (KeyError, OSError, ValueError, json.JSONDecodeError):
        assumptions_status = "SOURCE_UNAVAILABLE"

    return {
        "assumption_id": "A4",
        "source_ref": source_ref,
        "assumptions_status": assumptions_status,
        "empirical_golden_l2_available": verified_empirical,
        "l2_baseline_fn_rate": l2_baseline_fn_rate,
        "note": (
            "假設 A4 揭露：經查證 @spike06/data/baseline.json 之 assumptions_status 為 "
            f"{assumptions_status}（參數化假設模型，非本 497 筆黃金集實測 L2 偽陰性基準），"
            "故 l2_baseline_fn_rate 誠實記錄為 null；依硬門檻誠實原則，缺乏實測 L2 FN 基準時"
            "不得裁決 GO，最高僅能裁決 NO-GO（INCOMPLETE_L2_BASELINE）或 TRIGGER_LORA。"
        ),
    }


def evaluate_model_verdict(
    *,
    ece_calibrated: float | Decimal | Fraction,
    abstain_rate: float | Decimal | Fraction,
    false_negative_rate: float | Decimal | Fraction,
    l2_baseline_fn_rate: float | Decimal | Fraction | None,
    thresholds: Mapping[str, Any],
) -> dict[str, Any]:
    """Evaluate a single model against config/thresholds.json gates using exact Fraction comparisons.

    Strict decision rules:
      1. ece_calibrated > ece_max (0.05) -> TRIGGER_LORA (ECE_EXCEEDED)
      2. abstain_rate > abstain_rate_max (0.35) -> NO-GO (ABSTAIN_RATE_EXCEEDED)
      3. l2_baseline_fn_rate is None -> NO-GO (INCOMPLETE_L2_BASELINE)
      4. false_negative_rate > l2_baseline_fn_rate -> NO-GO (FN_RATE_EXCEEDED)
      5. All passed -> GO (ALL_GATES_PASSED)
    """
    ece_max_frac = _to_fraction(thresholds["ece_max"])
    abstain_max_frac = _to_fraction(thresholds["abstain_rate_max"])

    reasons: list[str] = []
    ece_ok = _to_fraction(ece_calibrated) <= ece_max_frac
    abstain_ok = _to_fraction(abstain_rate) <= abstain_max_frac
    l2_present = l2_baseline_fn_rate is not None
    fn_ok = l2_present and _to_fraction(false_negative_rate) <= _to_fraction(l2_baseline_fn_rate)

    if not ece_ok:
        reasons.append("ECE_EXCEEDED")
    if not abstain_ok:
        reasons.append("ABSTAIN_RATE_EXCEEDED")
    if not l2_present:
        reasons.append("INCOMPLETE_L2_BASELINE")
    elif not fn_ok:
        reasons.append("FN_RATE_EXCEEDED")

    if not ece_ok:
        verdict = "TRIGGER_LORA"
        primary_reason = "ECE_EXCEEDED"
    elif not abstain_ok:
        verdict = "NO-GO"
        primary_reason = "ABSTAIN_RATE_EXCEEDED"
    elif not l2_present:
        verdict = "NO-GO"
        primary_reason = "INCOMPLETE_L2_BASELINE"
    elif not fn_ok:
        verdict = "NO-GO"
        primary_reason = "FN_RATE_EXCEEDED"
    else:
        verdict = "GO"
        primary_reason = "ALL_GATES_PASSED"

    return {
        "verdict": verdict,
        "reason": primary_reason,
        "reasons": reasons,
        "gates": {
            "ece_ok": ece_ok,
            "abstain_ok": abstain_ok,
            "l2_baseline_present": l2_present,
            "fn_ok": fn_ok,
        },
    }


def evaluate_overall_verdict(
    model_entries: Sequence[Mapping[str, Any]],
    thresholds: Mapping[str, Any],
) -> dict[str, Any]:
    """Compute top-level Phase 1 verdict across all evaluated models.

    Rules:
      - Any model GO -> overall GO (QUALIFYING_MODEL_FOUND)
      - All models TRIGGER_LORA (no model meets ECE <= ece_max) -> TRIGGER_LORA (ALL_MODELS_EXCEED_ECE)
      - Otherwise (>=1 model meets ECE <= ece_max, but none GO) -> NO-GO with explicit primary reason
    """
    if not model_entries:
        raise ValueError("Cannot evaluate overall verdict with zero models.")

    per_model: dict[str, dict[str, Any]] = {}
    for entry in model_entries:
        name = str(entry.get("model") or entry.get("name"))
        l2_raw = entry.get("l2_baseline_fn_rate")
        res = evaluate_model_verdict(
            ece_calibrated=_resolve_model_ece_fraction(entry),
            abstain_rate=_coerce_metric(entry["abstain_rate"]),
            false_negative_rate=_coerce_metric(entry["false_negative_rate"]),
            l2_baseline_fn_rate=None if l2_raw is None else _coerce_metric(l2_raw),
            thresholds=thresholds,
        )
        per_model[name] = res

    verdicts = [item["verdict"] for item in per_model.values()]
    qualifying = [name for name, item in per_model.items() if item["verdict"] == "GO"]
    if qualifying:
        return {
            "verdict": "GO",
            "reason": "QUALIFYING_MODEL_FOUND",
            "qualifying_models": qualifying,
            "per_model": per_model,
        }

    if all(v == "TRIGGER_LORA" for v in verdicts):
        return {
            "verdict": "TRIGGER_LORA",
            "reason": "ALL_MODELS_EXCEED_ECE",
            "qualifying_models": [],
            "per_model": per_model,
        }

    # At least one model passed ECE, but failed abstain_rate, missing L2 baseline, or FN rate.
    non_lora_reasons = [
        item["reason"] for item in per_model.values() if item["verdict"] == "NO-GO"
    ]
    if "INCOMPLETE_L2_BASELINE" in non_lora_reasons and all(
        r == "INCOMPLETE_L2_BASELINE" for r in non_lora_reasons
    ):
        top_reason = "INCOMPLETE_L2_BASELINE"
    elif "ABSTAIN_RATE_EXCEEDED" in non_lora_reasons:
        top_reason = "ABSTAIN_RATE_EXCEEDED"
    elif "FN_RATE_EXCEEDED" in non_lora_reasons:
        top_reason = "FN_RATE_EXCEEDED"
    else:
        top_reason = non_lora_reasons[0] if non_lora_reasons else "INCOMPLETE_L2_BASELINE"

    return {
        "verdict": "NO-GO",
        "reason": top_reason,
        "qualifying_models": [],
        "per_model": per_model,
    }


def evaluate_lora_trigger(
    report: Mapping[str, Any],
    thresholds: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Read-only LoRA trigger decision from a benchmark report (never trains)."""
    active_thresholds = (
        dict(thresholds) if thresholds is not None else registry.load_thresholds()
    )
    models = report.get("models")
    if not isinstance(models, Sequence) or not models:
        raise ValueError("Benchmark report missing non-empty 'models' list.")

    overall = evaluate_overall_verdict(models, active_thresholds)
    ece_max = float(active_thresholds["ece_max"])
    ece_max_frac = _to_fraction(active_thresholds["ece_max"])

    triggered_models: list[dict[str, Any]] = []
    passing_models: list[dict[str, Any]] = []
    for entry in models:
        name = str(entry.get("model") or entry.get("name"))
        ece_cal_frac = _resolve_model_ece_fraction(entry)
        item = {
            "model": name,
            "ece_calibrated": float(ece_cal_frac),
            "ece_max": ece_max,
            "verdict": overall["per_model"][name]["verdict"],
            "reason": overall["per_model"][name]["reason"],
        }
        if ece_cal_frac > ece_max_frac:
            triggered_models.append(item)
        else:
            passing_models.append(item)

    should_trigger_overall = overall["verdict"] == "TRIGGER_LORA"
    return {
        "should_trigger_lora": should_trigger_overall,
        "any_model_exceeds_ece": len(triggered_models) > 0,
        "overall_verdict": overall["verdict"],
        "overall_reason": overall["reason"],
        "ece_max": ece_max,
        "triggered_models": triggered_models,
        "passing_models": passing_models,
        "training_executed": False,
        "policy_note": (
            "條件式 LoRA 觸發判定工具僅作唯讀檢核，不執行任何模型微調。"
            "當所有候選模型皆無法達成 ece_calibrated <= 0.05 時，頂層裁決為 TRIGGER_LORA；"
            "個別超標模型亦列出於 triggered_models 供後續條件式微調評估。"
        ),
    }
