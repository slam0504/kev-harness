"""Phase 1 ECE calibration, temperature scaling, abstention, memory, and verdict engine."""

from __future__ import annotations

from kevh.bench.abstain import (
    DEFAULT_ABSTAIN_THRESHOLDS,
    DEFAULT_OPERATING_THRESHOLD,
    HIGH_RISK_CLASSES_BY_NODE,
    compute_abstain_curve,
    evaluate_abstain_point,
    is_false_negative,
    is_high_risk_positive,
)
from kevh.bench.ece import (
    compute_ece,
    compute_ece_from_records,
    exact_ece_fraction_from_bins,
)
from kevh.bench.memory import (
    UNIFIED_MEMORY_LIMITATION_NOTE,
    ProcessRSSMonitor,
    get_children_maxrss_mb,
    measure_process_tree_rss_mb,
)
from kevh.bench.temperature import (
    apply_temperature_to_probs,
    apply_temperature_to_records,
    compute_nll,
    fit_temperature,
    fit_temperature_from_distributions,
)
from kevh.bench.verdict import (
    REQUIRED_MODELS,
    evaluate_lora_trigger,
    evaluate_model_verdict,
    evaluate_overall_verdict,
    probe_l2_baseline,
)

__all__ = [
    "DEFAULT_ABSTAIN_THRESHOLDS",
    "DEFAULT_OPERATING_THRESHOLD",
    "HIGH_RISK_CLASSES_BY_NODE",
    "ProcessRSSMonitor",
    "REQUIRED_MODELS",
    "UNIFIED_MEMORY_LIMITATION_NOTE",
    "apply_temperature_to_probs",
    "apply_temperature_to_records",
    "compute_abstain_curve",
    "compute_ece",
    "compute_ece_from_records",
    "compute_nll",
    "evaluate_abstain_point",
    "evaluate_lora_trigger",
    "evaluate_model_verdict",
    "evaluate_overall_verdict",
    "exact_ece_fraction_from_bins",
    "fit_temperature",
    "fit_temperature_from_distributions",
    "get_children_maxrss_mb",
    "is_false_negative",
    "is_high_risk_positive",
    "measure_process_tree_rss_mb",
    "probe_l2_baseline",
]
