#!/usr/bin/env python3
"""Verify Phase 1 ECE benchmark JSON report schema, thresholds, curves, and verdict consistency.

Python 3.9+ stdlib compatible. Exit codes: 0 = pass, 1 = verification failure, 2 = usage/input error.
"""

from __future__ import annotations

import argparse
from decimal import Decimal, InvalidOperation
from fractions import Fraction
import hashlib
import json
import math
from pathlib import Path
import sys
from typing import Any, Mapping, Sequence

_REPO_ROOT = Path(__file__).resolve().parents[1]
_SRC_DIR = _REPO_ROOT / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from kevh import overlay, redline, registry, secrets  # noqa: E402
from kevh.bench.ece import exact_ece_fraction_from_bins  # noqa: E402
from kevh.bench.verdict import (  # noqa: E402
    REQUIRED_MODELS,
    SINGLE_MODEL_ALLOWED,
    SINGLE_MODEL_VERDICTS,
    VALID_VERDICTS,
    assert_thresholds_locked,
    evaluate_model_verdict,
    evaluate_overall_verdict,
    evaluate_single_model_verdict,
)
from kevh.l2.verifier import verify_l2_report_dict  # noqa: E402

_LOCAL_USERS_PREFIX = "/" + "Users/"
_SHA256_HEX_CHARS = frozenset("0123456789abcdef")
_REQUIRED_MODEL_FIELDS = (
    "model",
    "sample_count",
    "ece_raw",
    "ece_calibrated",
    "temperature",
    "latency_ms",
    "peak_unified_memory_mb",
    "operating_threshold",
    "abstain_curve",
    "abstain_rate",
    "false_negative_rate",
    "l2_baseline_fn_rate",
    "verdict",
    "per_node",
)
_SCORE_NODES = ("AH-05", "GAS-09")
_VALID_OFFLINE_PROOF_MODES = frozenset(
    {
        "sandbox_exec_and_lsof_audit",
        "partial_sandbox_and_lsof_audit",
        "env_offline_plus_lsof_audit",
    }
)
_RATE_PRECISION_TOL = 1e-6
_RATE_PRECISION_TOL_FRAC = Fraction(1, 10**6)
_ECE_BIN_PRECISION_TOL = 1e-9
_ECE_BIN_PRECISION_TOL_FRAC = Fraction(1, 10**9)
_BIN_RANGE_TOL_DEC = Decimal("1e-9")


def _parse_finite_decimal(val: Any) -> Decimal | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, Decimal):
        return val if val.is_finite() else None
    if isinstance(val, str):
        stripped = val.strip()
        if not stripped:
            return None
        try:
            dec = Decimal(stripped)
        except InvalidOperation:
            return None
        return dec if dec.is_finite() else None
    if isinstance(val, (int, float)):
        if isinstance(val, float) and not math.isfinite(val):
            return None
        try:
            dec = Decimal(str(val))
        except InvalidOperation:
            return None
        return dec if dec.is_finite() else None
    return None


def _verify_ece_bins(
    mname: str,
    bins_field: str,
    ece_field: str,
    model_entry: Mapping[str, Any],
    expected_golden_count: int,
) -> tuple[list[str], Fraction | None]:
    """Verify ECE bin counts, exact `confidence_sum`, integer `correct_count`, display metrics, and exact rational ECE.

    Returns (errors, exact_ece) where exact_ece is a `fractions.Fraction` computed directly
    from lossless bin `confidence_sum` and `correct_count` with zero floating-point division drift.
    """
    errors: list[str] = []
    if bins_field not in model_entry:
        return errors, None

    bins = model_entry.get(bins_field)
    if not isinstance(bins, list) or not bins:
        errors.append(f"Model {mname!r} {bins_field} must be a non-empty list.")
        return errors, None

    count_sum = 0
    all_counts_valid = True
    all_exact_inputs_valid = True

    for b_idx, bin_entry in enumerate(bins):
        if not isinstance(bin_entry, Mapping):
            errors.append(f"Model {mname!r} {bins_field}[{b_idx}] must be an object.")
            all_counts_valid = False
            all_exact_inputs_valid = False
            continue

        cnt = bin_entry.get("count")
        if not _is_non_negative_int(cnt):
            errors.append(
                f"Model {mname!r} {bins_field}[{b_idx}] missing non-negative integer 'count'."
            )
            all_counts_valid = False
            all_exact_inputs_valid = False
            continue

        cnt_i = int(cnt)
        count_sum += cnt_i

        corr_cnt = bin_entry.get("correct_count")
        if not _is_non_negative_int(corr_cnt):
            errors.append(
                f"Model {mname!r} {bins_field}[{b_idx}] missing non-negative integer 'correct_count'."
            )
            all_exact_inputs_valid = False
            continue
        corr_i = int(corr_cnt)

        if "confidence_sum" not in bin_entry:
            errors.append(
                f"Model {mname!r} {bins_field}[{b_idx}] missing required 'confidence_sum'."
            )
            all_exact_inputs_valid = False
            continue
        raw_conf_sum = bin_entry.get("confidence_sum")
        conf_sum_dec = _parse_finite_decimal(raw_conf_sum)
        if conf_sum_dec is None:
            errors.append(
                f"Model {mname!r} {bins_field}[{b_idx}] invalid 'confidence_sum'={raw_conf_sum!r} "
                "(expected finite decimal string or number)."
            )
            all_exact_inputs_valid = False
            continue

        avg_conf = bin_entry.get("avg_confidence")
        acc = bin_entry.get("accuracy")
        gap = bin_entry.get("gap")

        if cnt_i == 0:
            if corr_i != 0:
                errors.append(
                    f"Model {mname!r} {bins_field}[{b_idx}] has count=0 but correct_count={corr_i} != 0."
                )
                all_exact_inputs_valid = False
            if conf_sum_dec != Decimal(0):
                errors.append(
                    f"Model {mname!r} {bins_field}[{b_idx}] has count=0 but confidence_sum={raw_conf_sum!r} != 0."
                )
                all_exact_inputs_valid = False
            if avg_conf is not None or acc is not None:
                errors.append(
                    f"Model {mname!r} {bins_field}[{b_idx}] has count=0 but non-null "
                    f"avg_confidence={avg_conf!r} or accuracy={acc!r}."
                )
            if not _is_finite_number(gap) or abs(float(gap)) > 1e-9:
                errors.append(
                    f"Model {mname!r} {bins_field}[{b_idx}] has count=0 but gap={gap!r} != 0.0."
                )
            continue

        if corr_i > cnt_i:
            errors.append(
                f"Model {mname!r} {bins_field}[{b_idx}] correct_count ({corr_i}) > count ({cnt_i})."
            )
            all_exact_inputs_valid = False
            continue

        cnt_dec = Decimal(cnt_i)
        if conf_sum_dec < Decimal(0) or conf_sum_dec > cnt_dec:
            errors.append(
                f"Model {mname!r} {bins_field}[{b_idx}] confidence_sum={raw_conf_sum!r} "
                f"out of valid range [0, {cnt_i}]."
            )
            all_exact_inputs_valid = False
            continue

        lower = bin_entry.get("lower")
        upper = bin_entry.get("upper")
        if (
            not _is_finite_number(lower)
            or not _is_finite_number(upper)
            or not (0.0 <= float(lower) <= float(upper) <= 1.0)
        ):
            errors.append(
                f"Model {mname!r} {bins_field}[{b_idx}] invalid bin bounds lower={lower!r}, upper={upper!r}."
            )
            all_exact_inputs_valid = False
            continue

        bin_lo_dec = Decimal(str(lower)) * cnt_dec - _BIN_RANGE_TOL_DEC
        bin_hi_dec = Decimal(str(upper)) * cnt_dec + _BIN_RANGE_TOL_DEC
        if conf_sum_dec < bin_lo_dec or conf_sum_dec > bin_hi_dec:
            errors.append(
                f"Model {mname!r} {bins_field}[{b_idx}] confidence_sum={raw_conf_sum!r} "
                f"outside bin interval [{lower}*{cnt_i}, {upper}*{cnt_i}] "
                f"([{float(Decimal(str(lower)) * cnt_dec):.6f}, {float(Decimal(str(upper)) * cnt_dec):.6f}])."
            )
            all_exact_inputs_valid = False
            continue

        conf_sum_frac = Fraction(conf_sum_dec)
        corr_frac = Fraction(corr_i)
        cnt_frac = Fraction(cnt_i)
        exact_avg_conf_frac = conf_sum_frac / cnt_frac
        exact_acc_frac = corr_frac / cnt_frac
        exact_gap_frac = abs(conf_sum_frac - corr_frac) / cnt_frac

        if not _is_finite_number(avg_conf) or not (0.0 <= float(avg_conf) <= 1.0):
            errors.append(
                f"Model {mname!r} {bins_field}[{b_idx}] invalid avg_confidence={avg_conf!r}."
            )
        else:
            avg_conf_frac = Fraction(Decimal(str(avg_conf)))
            if abs(avg_conf_frac - exact_avg_conf_frac) > _ECE_BIN_PRECISION_TOL_FRAC:
                errors.append(
                    f"Model {mname!r} {bins_field}[{b_idx}] avg_confidence={avg_conf} disagrees with "
                    f"confidence_sum/count={float(exact_avg_conf_frac):.12g} "
                    f"(tolerance {_ECE_BIN_PRECISION_TOL:g})."
                )

        if not _is_finite_number(acc) or not (0.0 <= float(acc) <= 1.0):
            errors.append(
                f"Model {mname!r} {bins_field}[{b_idx}] invalid accuracy={acc!r}."
            )
        else:
            acc_frac = Fraction(Decimal(str(acc)))
            if abs(acc_frac - exact_acc_frac) > _ECE_BIN_PRECISION_TOL_FRAC:
                errors.append(
                    f"Model {mname!r} {bins_field}[{b_idx}] accuracy={acc} disagrees with "
                    f"correct_count/count={corr_i}/{cnt_i}={float(exact_acc_frac):.12g} "
                    f"(tolerance {_ECE_BIN_PRECISION_TOL:g})."
                )

        if not _is_finite_number(gap) or not (0.0 <= float(gap) <= 1.0):
            errors.append(
                f"Model {mname!r} {bins_field}[{b_idx}] invalid gap={gap!r}."
            )
        else:
            gap_frac = Fraction(Decimal(str(gap)))
            if abs(gap_frac - exact_gap_frac) > _ECE_BIN_PRECISION_TOL_FRAC:
                errors.append(
                    f"Model {mname!r} {bins_field}[{b_idx}] gap={gap} disagrees with "
                    f"|confidence_sum - correct_count|/count={float(exact_gap_frac):.12g} "
                    f"(tolerance {_ECE_BIN_PRECISION_TOL:g})."
                )

    if all_counts_valid and count_sum != expected_golden_count:
        errors.append(
            f"Model {mname!r} {bins_field} count sum ({count_sum}) != "
            f"expected golden count ({expected_golden_count})."
        )

    exact_ece: Fraction | None = None
    if all_exact_inputs_valid and count_sum == expected_golden_count and expected_golden_count > 0:
        exact_ece = exact_ece_fraction_from_bins(bins, expected_golden_count)
        if _is_finite_number(model_entry.get(ece_field)):
            declared_ece = model_entry[ece_field]
            declared_ece_frac = Fraction(Decimal(str(declared_ece)))
            if (
                abs(float(declared_ece) - float(exact_ece)) > _ECE_BIN_PRECISION_TOL
                or abs(declared_ece_frac - exact_ece) > _ECE_BIN_PRECISION_TOL_FRAC
            ):
                errors.append(
                    f"Model {mname!r} {ece_field}={declared_ece} disagrees with {bins_field} "
                    f"exact weighted ECE={float(exact_ece):.12g} "
                    f"(tolerance {_ECE_BIN_PRECISION_TOL:g})."
                )

    return errors, exact_ece


def _verify_curve_point_counts(
    mname: str,
    curve_name: str,
    pt_idx: int,
    pt: Mapping[str, Any],
    expected_golden_count: int,
) -> tuple[list[str], Fraction | None, Fraction | None]:
    """Validate counts and derived rates on one abstain curve point using exact Fraction ratios.

    Returns (errors, actual_abstain_frac, actual_fn_frac).
    """
    errors: list[str] = []
    actual_abstain_frac: Fraction | None = None
    actual_fn_frac: Fraction | None = None

    abstained_cnt = pt.get("abstained_count")
    covered_cnt = pt.get("covered_count")
    if not _is_non_negative_int(abstained_cnt):
        errors.append(
            f"Model {mname!r} {curve_name}[{pt_idx}] missing non-negative integer 'abstained_count'."
        )
    if not _is_non_negative_int(covered_cnt):
        errors.append(
            f"Model {mname!r} {curve_name}[{pt_idx}] missing non-negative integer 'covered_count'."
        )
    if _is_non_negative_int(abstained_cnt) and _is_non_negative_int(covered_cnt):
        if int(abstained_cnt) + int(covered_cnt) != expected_golden_count:
            errors.append(
                f"Model {mname!r} {curve_name}[{pt_idx}] abstained_count ({abstained_cnt}) + "
                f"covered_count ({covered_cnt}) != {expected_golden_count}."
            )
        if "total_count" in pt and (
            not _is_non_negative_int(pt.get("total_count"))
            or int(pt["total_count"]) != expected_golden_count
        ):
            errors.append(
                f"Model {mname!r} {curve_name}[{pt_idx}] total_count={pt.get('total_count')!r} "
                f"!= {expected_golden_count}."
            )
        if expected_golden_count > 0:
            actual_abstain_frac = Fraction(int(abstained_cnt), expected_golden_count)
            if _is_finite_number(pt.get("abstain_rate")):
                if (
                    abs(actual_abstain_frac - Fraction(Decimal(str(pt["abstain_rate"]))))
                    > _RATE_PRECISION_TOL_FRAC
                ):
                    errors.append(
                        f"Model {mname!r} {curve_name}[{pt_idx}] abstained_count/{expected_golden_count} "
                        f"({float(actual_abstain_frac):.6f}) disagrees with abstain_rate={pt['abstain_rate']} "
                        f"(tolerance {_RATE_PRECISION_TOL:g})."
                    )
            if _is_finite_number(pt.get("coverage")):
                actual_pt_coverage_frac = Fraction(int(covered_cnt), expected_golden_count)
                if (
                    abs(actual_pt_coverage_frac - Fraction(Decimal(str(pt["coverage"]))))
                    > _RATE_PRECISION_TOL_FRAC
                ):
                    errors.append(
                        f"Model {mname!r} {curve_name}[{pt_idx}] covered_count/{expected_golden_count} "
                        f"({float(actual_pt_coverage_frac):.6f}) disagrees with coverage={pt['coverage']} "
                        f"(tolerance {_RATE_PRECISION_TOL:g})."
                    )

    # Mandatory false-negative counts (fn_count & high_risk_positive_count)
    fn_cnt = pt.get("fn_count")
    hrp_cnt = pt.get("high_risk_positive_count")
    if not _is_non_negative_int(fn_cnt):
        errors.append(
            f"Model {mname!r} {curve_name}[{pt_idx}] missing non-negative integer 'fn_count'."
        )
    if not _is_non_negative_int(hrp_cnt):
        errors.append(
            f"Model {mname!r} {curve_name}[{pt_idx}] missing non-negative integer 'high_risk_positive_count'."
        )
    if _is_non_negative_int(fn_cnt) and _is_non_negative_int(hrp_cnt):
        fn_i = int(fn_cnt)
        hrp_i = int(hrp_cnt)
        if fn_i > hrp_i:
            errors.append(
                f"Model {mname!r} {curve_name}[{pt_idx}] fn_count ({fn_i}) > "
                f"high_risk_positive_count ({hrp_i})."
            )
        if hrp_i > expected_golden_count:
            errors.append(
                f"Model {mname!r} {curve_name}[{pt_idx}] high_risk_positive_count ({hrp_i}) > "
                f"expected golden count ({expected_golden_count})."
            )
        if _is_non_negative_int(covered_cnt) and fn_i > int(covered_cnt):
            errors.append(
                f"Model {mname!r} {curve_name}[{pt_idx}] fn_count ({fn_i}) > "
                f"covered_count ({covered_cnt})."
            )
        if hrp_i > 0:
            if fn_i <= hrp_i:
                actual_fn_frac = Fraction(fn_i, hrp_i)
                if _is_finite_number(pt.get("false_negative_rate")):
                    if (
                        abs(Fraction(Decimal(str(pt["false_negative_rate"]))) - actual_fn_frac)
                        > _RATE_PRECISION_TOL_FRAC
                    ):
                        errors.append(
                            f"Model {mname!r} {curve_name}[{pt_idx}] fn_count/high_risk_positive_count "
                            f"({fn_i}/{hrp_i}={float(actual_fn_frac):.6f}) disagrees with "
                            f"false_negative_rate={pt['false_negative_rate']} "
                            f"(tolerance {_RATE_PRECISION_TOL:g})."
                        )
        else:
            if fn_i == 0:
                actual_fn_frac = Fraction(0)
            if _is_finite_number(pt.get("false_negative_rate")) and float(pt["false_negative_rate"]) != 0.0:
                errors.append(
                    f"Model {mname!r} {curve_name}[{pt_idx}] high_risk_positive_count == 0 "
                    f"requires false_negative_rate == 0.0, got {pt['false_negative_rate']!r}."
                )

    return errors, actual_abstain_frac, actual_fn_frac


def _is_non_negative_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool) and val >= 0


def _count_jsonl_lines(path: Path) -> int:
    count = 0
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                count += 1
    return count


def _is_finite_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def _thresholds_equal(actual: Mapping[str, Any], expected: Mapping[str, Any]) -> bool:
    if set(actual.keys()) != set(expected.keys()):
        return False
    for key, exp_val in expected.items():
        act_val = actual.get(key)
        if isinstance(exp_val, list):
            if not isinstance(act_val, list) or len(act_val) != len(exp_val):
                return False
            for a, e in zip(act_val, exp_val):
                if not _is_finite_number(a) or abs(float(a) - float(e)) > 1e-9:
                    return False
        elif _is_finite_number(exp_val):
            if not _is_finite_number(act_val) or abs(float(act_val) - float(exp_val)) > 1e-9:
                return False
        else:
            if act_val != exp_val:
                return False
    return True


def _is_safe_relative_identifier(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    cleaned = value.strip()
    if not cleaned:
        return False
    if _LOCAL_USERS_PREFIX in cleaned:
        return False
    if cleaned.startswith("/") or cleaned.startswith("~") or "\\" in cleaned:
        return False
    if len(cleaned) >= 2 and cleaned[1] == ":" and cleaned[0].isalpha():
        return False
    if any(part == ".." for part in cleaned.split("/")):
        return False
    return True


def _is_sha256_hex(value: Any) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(ch in _SHA256_HEX_CHARS for ch in value)


def _contains_local_users_prefix(obj: Any) -> bool:
    if isinstance(obj, str):
        return _LOCAL_USERS_PREFIX in obj
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            if _contains_local_users_prefix(k) or _contains_local_users_prefix(v):
                return True
    elif isinstance(obj, Sequence) and not isinstance(obj, (bytes, bytearray)):
        for item in obj:
            if _contains_local_users_prefix(item):
                return True
    return False


def _rates_bit_for_bit_equal(a: Any, b: Any) -> bool:
    if not _is_finite_number(a) or not _is_finite_number(b):
        return False
    dec_a = _parse_finite_decimal(a)
    dec_b = _parse_finite_decimal(b)
    if dec_a is None or dec_b is None:
        return False
    return float(a) == float(b) and dec_a == dec_b


def verify_report_dict(
    report: Mapping[str, Any],
    *,
    expected_thresholds: Mapping[str, Any],
    expected_golden_count: int,
    expected_l1_nodes: Sequence[str],
    raw_text: str | None = None,
    l2_baseline_path: Path | str | None = None,
    repo_root: Path | str | None = None,
    expected_golden_sha256: str | None = None,
) -> list[str]:
    """Validate report integrity (3-model default or single_model LoRA mode) and return violation messages."""
    errors: list[str] = []

    if (raw_text is not None and _LOCAL_USERS_PREFIX in raw_text) or _contains_local_users_prefix(report):
        errors.append("Report contains forbidden local absolute user path prefix.")

    # 0. Determine report_mode and branch strictly
    raw_mode = report.get("report_mode")
    if raw_mode is None or raw_mode == "three_model":
        is_single_model = False
    elif raw_mode == "single_model":
        is_single_model = True
    else:
        errors.append(
            f"Invalid 'report_mode': {raw_mode!r} (expected 'three_model' or 'single_model')."
        )
        is_single_model = False

    required_models: tuple[str, ...] = SINGLE_MODEL_ALLOWED if is_single_model else REQUIRED_MODELS
    min_lsof_checks = 2 if is_single_model else 4
    allowed_verdicts = SINGLE_MODEL_VERDICTS if is_single_model else VALID_VERDICTS

    # 1. Top-level required keys
    top_required = [
        "verdict",
        "thresholds_used",
        "env",
        "models",
        "dataset",
        "disclosures",
        "enables_l1_traffic",
        "offline_mode",
        "offline_proof",
    ]
    if is_single_model:
        top_required.extend(
            [
                "report_mode",
                "model",
                "checkpoint_id",
                "ece_calibrated",
                "abstain_rate",
                "fn_rate",
                "l2_baseline_fn_rate",
                "l2_baseline_source",
            ]
        )
    for key in top_required:
        if key not in report:
            errors.append(f"Missing top-level field: {key!r}")

    if report.get("enables_l1_traffic") is not False:
        errors.append("Phase 1 report must enforce enables_l1_traffic == false.")

    if report.get("offline_mode") is not True:
        errors.append("Phase 1 report must enforce offline_mode == true.")

    if is_single_model:
        top_model = report.get("model")
        if top_model not in SINGLE_MODEL_ALLOWED:
            errors.append(
                f"Single-model report 'model' must be one of {list(SINGLE_MODEL_ALLOWED)!r}, got {top_model!r}."
            )
        ckpt_id = report.get("checkpoint_id")
        if not _is_safe_relative_identifier(ckpt_id):
            errors.append(
                f"Single-model report 'checkpoint_id' must be a non-empty relative path or identifier "
                f"without local absolute paths, got {ckpt_id!r}."
            )
        patterns = secrets.load_patterns()
        serialized_report = json.dumps(
            report,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
            default=str,
        )
        secret_findings = secrets.scan_text(
            serialized_report,
            patterns=patterns,
            file_path="single_model_report",
        )
        if raw_text is not None and raw_text != serialized_report:
            secret_findings.extend(
                secrets.scan_text(
                    raw_text,
                    patterns=patterns,
                    file_path="single_model_report_raw",
                )
            )
        if secret_findings:
            rules = ", ".join(sorted({str(f["rule_id"]) for f in secret_findings}))
            errors.append(
                f"Single-model report failed secret/PII scan ({rules}, "
                f"{len(secret_findings)} finding(s), e.g. {secret_findings[0]['redacted']})."
            )

    # 1b. Offline proof structure and zero outbound socket enforcement
    offline_proof = report.get("offline_proof")
    if not isinstance(offline_proof, Mapping):
        errors.append("'offline_proof' must be a JSON object.")
    else:
        proof_mode = offline_proof.get("mode")
        if not isinstance(proof_mode, str) or proof_mode not in _VALID_OFFLINE_PROOF_MODES:
            errors.append(
                f"'offline_proof.mode' must be one of {sorted(_VALID_OFFLINE_PROOF_MODES)!r}, "
                f"got {proof_mode!r}."
            )
        sb_laya = offline_proof.get("sandbox_strict_laya")
        sb_kev = offline_proof.get("sandbox_loopback_kev")
        if not isinstance(sb_kev, bool):
            errors.append("'offline_proof.sandbox_loopback_kev' must be a boolean.")
        if not is_single_model and not isinstance(sb_laya, bool):
            errors.append("'offline_proof.sandbox_strict_laya' must be a boolean.")
        if is_single_model:
            if proof_mode != "sandbox_exec_and_lsof_audit":
                errors.append(
                    "Single-model report requires 'offline_proof.mode' == 'sandbox_exec_and_lsof_audit', "
                    f"got {proof_mode!r}."
                )
            if sb_kev is not True:
                errors.append(
                    "Single-model report requires 'offline_proof.sandbox_loopback_kev' == True, "
                    f"got {sb_kev!r}."
                )
        elif proof_mode == "sandbox_exec_and_lsof_audit" and (sb_laya is not True or sb_kev is not True):
            errors.append(
                "'offline_proof.mode' claims 'sandbox_exec_and_lsof_audit' but "
                f"sandbox_strict_laya={sb_laya!r}, sandbox_loopback_kev={sb_kev!r}."
            )

        lsof_passed = offline_proof.get("lsof_checks_passed")
        if not _is_non_negative_int(lsof_passed) or int(lsof_passed) < min_lsof_checks:
            errors.append(
                f"'offline_proof.lsof_checks_passed' must be an integer >= {min_lsof_checks}, "
                f"got {lsof_passed!r}."
            )

        outbound_detected = offline_proof.get("outbound_sockets_detected")
        if not _is_non_negative_int(outbound_detected) or int(outbound_detected) != 0:
            errors.append(
                f"'offline_proof.outbound_sockets_detected' must be 0, got {outbound_detected!r}."
            )

        per_model_proof = offline_proof.get("per_model_proof")
        if not isinstance(per_model_proof, Mapping):
            errors.append("'offline_proof.per_model_proof' must be a JSON object.")
        else:
            if is_single_model and set(per_model_proof.keys()) != set(required_models):
                errors.append(
                    f"Single-model 'offline_proof.per_model_proof' keys {sorted(per_model_proof.keys())} "
                    f"!= {list(required_models)!r}."
                )
            per_model_lsof_sum = 0
            all_per_model_lsof_valid = True
            for req_model in required_models:
                mp = per_model_proof.get(req_model)
                if not isinstance(mp, Mapping):
                    errors.append(f"'offline_proof.per_model_proof' missing object for {req_model!r}.")
                    all_per_model_lsof_valid = False
                    continue
                mp_outbound = mp.get("outbound_sockets_detected")
                if not _is_non_negative_int(mp_outbound) or int(mp_outbound) != 0:
                    errors.append(
                        f"'offline_proof.per_model_proof[{req_model!r}].outbound_sockets_detected' "
                        f"must be 0, got {mp_outbound!r}."
                    )
                mp_sb = mp.get("sandbox_enforced")
                if not isinstance(mp_sb, bool):
                    errors.append(
                        f"'offline_proof.per_model_proof[{req_model!r}].sandbox_enforced' must be a boolean."
                    )
                elif req_model == "laya-multilingual" and isinstance(sb_laya, bool) and mp_sb != sb_laya:
                    errors.append(
                        f"'offline_proof.per_model_proof[{req_model!r}].sandbox_enforced' ({mp_sb}) "
                        f"disagrees with sandbox_strict_laya ({sb_laya})."
                    )
                elif req_model.startswith("kev-") and isinstance(sb_kev, bool) and mp_sb != sb_kev:
                    errors.append(
                        f"'offline_proof.per_model_proof[{req_model!r}].sandbox_enforced' ({mp_sb}) "
                        f"disagrees with sandbox_loopback_kev ({sb_kev})."
                    )
                if is_single_model:
                    if mp_sb is not True:
                        errors.append(
                            f"Single-model 'offline_proof.per_model_proof[{req_model!r}].sandbox_enforced' "
                            f"must be True, got {mp_sb!r}."
                        )
                    mp_profile = mp.get("sandbox_profile")
                    if mp_profile != "loopback_only":
                        errors.append(
                            f"Single-model 'offline_proof.per_model_proof[{req_model!r}].sandbox_profile' "
                            f"must be 'loopback_only', got {mp_profile!r}."
                        )
                mp_lsof = mp.get("lsof_checks_passed")
                if not _is_non_negative_int(mp_lsof):
                    errors.append(
                        f"'offline_proof.per_model_proof[{req_model!r}].lsof_checks_passed' must be a non-negative integer."
                    )
                    all_per_model_lsof_valid = False
                else:
                    per_model_lsof_sum += int(mp_lsof)
                    if req_model.startswith("kev-") and int(mp_lsof) < 2:
                        errors.append(
                            f"'offline_proof.per_model_proof[{req_model!r}].lsof_checks_passed' "
                            f"must be >= 2 (pre and post inference), got {mp_lsof!r}."
                        )
                    if mp_sb is False and int(mp_lsof) < 1:
                        errors.append(
                            f"'offline_proof.per_model_proof[{req_model!r}]' has sandbox_enforced=false "
                            "and lsof_checks_passed < 1 (no offline enforcement evidence)."
                        )
            if (
                all_per_model_lsof_valid
                and _is_non_negative_int(lsof_passed)
                and per_model_lsof_sum != int(lsof_passed)
            ):
                errors.append(
                    f"'offline_proof.lsof_checks_passed' ({lsof_passed}) != sum of "
                    f"per_model_proof lsof_checks_passed ({per_model_lsof_sum})."
                )

    # 2. Thresholds must strictly equal config/thresholds.json AND canonical Contract 1 lock
    thresholds_used = report.get("thresholds_used")
    if not isinstance(thresholds_used, Mapping):
        errors.append("'thresholds_used' must be a JSON object.")
    else:
        if not _thresholds_equal(thresholds_used, expected_thresholds):
            errors.append(
                f"'thresholds_used' mismatch against config/thresholds.json: "
                f"got {dict(thresholds_used)!r}, expected {dict(expected_thresholds)!r}"
            )
        try:
            assert_thresholds_locked(thresholds_used)
        except ValueError as exc:
            errors.append(f"'thresholds_used' failed canonical threshold lock: {exc}")

    # 3. Environment metadata
    env = report.get("env")
    if not isinstance(env, Mapping):
        errors.append("'env' must be a JSON object.")
    else:
        for env_key in ("machine_model", "total_memory_gb", "os_version", "python_version"):
            if not env.get(env_key):
                errors.append(f"'env' missing non-empty field {env_key!r}.")

    # 4. Disclosures (A3, A4, memory limitation, score/confidence contract)
    disclosures = report.get("disclosures")
    if not isinstance(disclosures, Mapping):
        errors.append("'disclosures' must be a JSON object.")
    else:
        if not isinstance(disclosures.get("a3_rule_derived_labels"), str) or not disclosures["a3_rule_derived_labels"].strip():
            errors.append("Missing A3 disclosure ('disclosures.a3_rule_derived_labels').")
        a4 = disclosures.get("a4_l2_baseline")
        if not isinstance(a4, Mapping) or not str(a4.get("note", "")).strip():
            errors.append("Missing A4 disclosure ('disclosures.a4_l2_baseline').")
        if not isinstance(disclosures.get("memory_measurement_limitation"), str) or not disclosures["memory_measurement_limitation"].strip():
            errors.append("Missing memory limitation note ('disclosures.memory_measurement_limitation').")
        if not isinstance(disclosures.get("score_confidence_contract"), str) or not disclosures["score_confidence_contract"].strip():
            errors.append("Missing score/confidence separation contract disclosure.")

    # 5. Dataset count check
    dataset = report.get("dataset")
    if not isinstance(dataset, Mapping):
        errors.append("'dataset' must be a JSON object.")
    else:
        if dataset.get("golden_count") != expected_golden_count:
            errors.append(
                f"dataset.golden_count={dataset.get('golden_count')!r} != actual golden JSONL lines ({expected_golden_count})."
            )

    # 6. Models presence and schema checks
    raw_models = report.get("models")
    if is_single_model:
        if isinstance(raw_models, Mapping):
            if set(raw_models.keys()) != set(required_models):
                errors.append(
                    f"Single-model 'models' keys {sorted(raw_models.keys())} != {list(required_models)!r}."
                )
            models = list(raw_models.values())
        elif isinstance(raw_models, list) and len(raw_models) == 1:
            models = list(raw_models)
        else:
            errors.append(
                "Single-model 'models' must be a mapping {'kev-4b': ...} or a 1-element list."
            )
            return errors
    else:
        if not isinstance(raw_models, list) or not raw_models:
            errors.append("'models' must be a non-empty list.")
            return errors
        models = raw_models

    # 6a. Single-model top-level empirical L2 baseline check & cross-verification
    top_l2_fn = report.get("l2_baseline_fn_rate") if is_single_model else None
    if is_single_model:
        if top_l2_fn is None or not _is_finite_number(top_l2_fn) or not (0.0 <= float(top_l2_fn) <= 1.0):
            errors.append(
                f"Single-model 'l2_baseline_fn_rate' must be a non-null number in [0, 1], got {top_l2_fn!r}."
            )
        l2_source = report.get("l2_baseline_source")
        l2_src_path_str: str | None = None
        l2_src_sha: str | None = None
        if not isinstance(l2_source, Mapping):
            errors.append("Single-model 'l2_baseline_source' must be a JSON object.")
        else:
            raw_src_path = l2_source.get("path")
            if not _is_safe_relative_identifier(raw_src_path):
                errors.append(
                    f"Single-model 'l2_baseline_source.path' must be a safe relative path, got {raw_src_path!r}."
                )
            else:
                l2_src_path_str = str(raw_src_path).strip()
            raw_src_sha = l2_source.get("input_sha256")
            if not _is_sha256_hex(raw_src_sha):
                errors.append(
                    f"Single-model 'l2_baseline_source.input_sha256' must be a 64-char hex SHA-256, got {raw_src_sha!r}."
                )
            else:
                l2_src_sha = str(raw_src_sha)

        resolved_l2_file: Path | None = None
        if l2_baseline_path is not None:
            resolved_l2_file = Path(l2_baseline_path)
            if not resolved_l2_file.is_file():
                errors.append(f"Specified L2 baseline report not found: {resolved_l2_file.name}")
                resolved_l2_file = None
        elif l2_src_path_str is not None:
            base_root = Path(repo_root).resolve() if repo_root is not None else _REPO_ROOT
            candidate_l2 = (base_root / l2_src_path_str).resolve()
            if not candidate_l2.is_relative_to(base_root):
                errors.append(
                    f"Single-model 'l2_baseline_source.path' escapes repository root: {l2_src_path_str!r}."
                )
            elif candidate_l2.is_file():
                resolved_l2_file = candidate_l2
            else:
                try:
                    overlay_l2 = overlay.resolve_data_path(l2_src_path_str, repo_root=base_root)
                except ValueError:
                    overlay_l2 = None
                if overlay_l2 is not None and overlay_l2.is_file():
                    resolved_l2_file = overlay_l2
                else:
                    if "/" not in l2_src_path_str:
                        try:
                            fallback_l2 = overlay.resolve_data_path(
                                f"reports/{l2_src_path_str}", repo_root=base_root
                            )
                        except ValueError:
                            fallback_l2 = None
                        if fallback_l2 is not None and fallback_l2.is_file():
                            resolved_l2_file = fallback_l2
                    if resolved_l2_file is None:
                        errors.append(
                            f"Single-model 'l2_baseline_source.path' file not found for L2 cross-verification: {l2_src_path_str!r}."
                        )
        else:
            errors.append(
                "Single-model verification requires an existing empirical L2 baseline report "
                "(--l2-baseline or valid l2_baseline_source.path)."
            )

        if resolved_l2_file is not None:
            try:
                l2_raw_text = resolved_l2_file.read_text(encoding="utf-8")
                l2_payload = json.loads(l2_raw_text)
                if not isinstance(l2_payload, Mapping):
                    raise ValueError("L2 report root must be a JSON object.")
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                errors.append(f"Failed to read L2 baseline report {resolved_l2_file.name}: {exc}")
            else:
                l2_errs = verify_l2_report_dict(
                    l2_payload,
                    expected_n=expected_golden_count,
                    expected_l1_nodes=expected_l1_nodes,
                    expected_input_sha256=expected_golden_sha256,
                    raw_text=l2_raw_text,
                )
                if (
                    expected_golden_sha256 is not None
                    and l2_src_sha is not None
                    and l2_src_sha != expected_golden_sha256
                ):
                    errors.append(
                        f"Single-model 'l2_baseline_source.input_sha256' ({l2_src_sha}) != "
                        f"actual golden dataset SHA-256 ({expected_golden_sha256})."
                    )
                if l2_errs:
                    errors.append(
                        f"Empirical L2 baseline report failed Contract 3 verification: {'; '.join(l2_errs)}"
                    )
                else:
                    emp_l2_fn = l2_payload.get("l2_baseline_fn_rate")
                    if _is_finite_number(top_l2_fn) and not _rates_bit_for_bit_equal(top_l2_fn, emp_l2_fn):
                        errors.append(
                            f"Single-model 'l2_baseline_fn_rate' ({top_l2_fn!r}) is not bit-for-bit equal "
                            f"to empirical L2 report ({emp_l2_fn!r})."
                        )
                    if l2_src_sha is not None and l2_payload.get("input_sha256") != l2_src_sha:
                        errors.append(
                            f"Single-model 'l2_baseline_source.input_sha256' ({l2_src_sha}) != "
                            f"empirical L2 report input_sha256 ({l2_payload.get('input_sha256')!r})."
                        )

    seen_names: list[str] = []
    expected_l1_set = set(expected_l1_nodes)
    tau_lo, tau_hi = (
        float(expected_thresholds["abstain_threshold_range"][0]),
        float(expected_thresholds["abstain_threshold_range"][1]),
    )

    valid_for_overall = True
    effective_models: list[dict[str, Any]] = []
    for idx, model_entry in enumerate(models):
        if not isinstance(model_entry, Mapping):
            errors.append(f"models[{idx}] must be a JSON object.")
            valid_for_overall = False
            continue
        mname = str(model_entry.get("model", f"models[{idx}]"))
        seen_names.append(mname)

        missing = [f for f in _REQUIRED_MODEL_FIELDS if f not in model_entry]
        if missing:
            errors.append(f"Model {mname!r} missing required fields: {missing}")
            valid_for_overall = False
            continue

        if model_entry.get("sample_count") != expected_golden_count:
            errors.append(
                f"Model {mname!r} sample_count={model_entry.get('sample_count')!r} != {expected_golden_count}."
            )

        if model_entry.get("confidence_field") != "answer_confidence":
            errors.append(
                f"Model {mname!r} must set confidence_field='answer_confidence', got {model_entry.get('confidence_field')!r}."
            )

        for num_field in ("ece_raw", "ece_calibrated", "abstain_rate", "false_negative_rate"):
            val = model_entry.get(num_field)
            if not _is_finite_number(val) or not (0.0 <= float(val) <= 1.0):
                errors.append(f"Model {mname!r} invalid {num_field}={val!r} (expected float in [0, 1]).")
                valid_for_overall = False

        # ECE bins count/gap/weighted-ECE consistency check (when bins are present)
        raw_bin_errors, _ = _verify_ece_bins(
            mname, "ece_raw_bins", "ece_raw", model_entry, expected_golden_count
        )
        errors.extend(raw_bin_errors)
        cal_bin_errors, recomputed_ece_cal = _verify_ece_bins(
            mname, "ece_calibrated_bins", "ece_calibrated", model_entry, expected_golden_count
        )
        errors.extend(cal_bin_errors)

        # Optional model-level covered_count + abstained_count consistency
        if "covered_count" in model_entry and "abstained_count" in model_entry:
            m_cov = model_entry.get("covered_count")
            m_abs = model_entry.get("abstained_count")
            if not _is_non_negative_int(m_cov) or not _is_non_negative_int(m_abs):
                errors.append(
                    f"Model {mname!r} covered_count ({m_cov!r}) and abstained_count ({m_abs!r}) "
                    "must be non-negative integers."
                )
            elif int(m_cov) + int(m_abs) != expected_golden_count:
                errors.append(
                    f"Model {mname!r} covered_count ({m_cov}) + abstained_count ({m_abs}) != "
                    f"{expected_golden_count}."
                )

        if not _is_finite_number(model_entry.get("temperature")) or float(model_entry["temperature"]) <= 0.0:
            errors.append(f"Model {mname!r} temperature must be > 0.")

        if not _is_finite_number(model_entry.get("peak_unified_memory_mb")) or float(model_entry["peak_unified_memory_mb"]) < 0.0:
            errors.append(f"Model {mname!r} peak_unified_memory_mb must be >= 0.")

        l2_fn = model_entry.get("l2_baseline_fn_rate")
        if l2_fn is not None and (not _is_finite_number(l2_fn) or not (0.0 <= float(l2_fn) <= 1.0)):
            errors.append(f"Model {mname!r} l2_baseline_fn_rate must be null or in [0, 1], got {l2_fn!r}.")
            valid_for_overall = False

        # Latency check
        lat = model_entry.get("latency_ms")
        if not isinstance(lat, Mapping) or not _is_finite_number(lat.get("p50")) or not _is_finite_number(lat.get("p95")):
            errors.append(f"Model {mname!r} latency_ms must include numeric p50 and p95.")
        elif float(lat["p95"]) < float(lat["p50"]):
            errors.append(f"Model {mname!r} latency_ms.p95 ({lat['p95']}) < p50 ({lat['p50']}).")

        # Temperature fit leakage check
        tfit = model_entry.get("temperature_fit")
        if isinstance(tfit, Mapping) and tfit.get("fitted_split") != "val":
            errors.append(
                f"Model {mname!r} temperature_fit.fitted_split must be 'val', got {tfit.get('fitted_split')!r}."
            )

        # Operating threshold range check: MUST lie within thresholds_used["abstain_threshold_range"]
        raw_op_tau = model_entry.get("operating_threshold")
        op_tau: float | None = None
        if not _is_finite_number(raw_op_tau):
            errors.append(f"Model {mname!r} operating_threshold must be a finite number, got {raw_op_tau!r}.")
        else:
            op_tau = float(raw_op_tau)
            if op_tau < tau_lo - 1e-9 or op_tau > tau_hi + 1e-9:
                errors.append(
                    f"Model {mname!r} operating_threshold={op_tau} is outside allowed "
                    f"abstain_threshold_range [{tau_lo}, {tau_hi}]."
                )

        # Abstain curve check: cover [0.75, 0.85], monotonic thresholds & abstain_rate,
        # required fields per point, exact operating_threshold match & summary consistency
        actual_op_abstain_rate: Fraction | None = None
        actual_op_fn_rate: Fraction | None = None
        curve = model_entry.get("abstain_curve")
        if not isinstance(curve, list) or len(curve) < 2:
            errors.append(f"Model {mname!r} abstain_curve must contain at least 2 points.")
        else:
            taus: list[float] = []
            rates: list[float] = []
            matched_op: Mapping[str, Any] | None = None
            matched_op_actual_abstain: Fraction | None = None
            matched_op_actual_fn: Fraction | None = None
            for pt_idx, pt in enumerate(curve):
                if not isinstance(pt, Mapping):
                    errors.append(f"Model {mname!r} abstain_curve[{pt_idx}] must be an object.")
                    continue
                if pt.get("confidence_field") != "answer_confidence":
                    errors.append(
                        f"Model {mname!r} abstain_curve[{pt_idx}] must use confidence_field='answer_confidence'."
                    )
                for req_k in ("threshold", "abstain_rate", "coverage", "false_negative_rate"):
                    val = pt.get(req_k)
                    if not _is_finite_number(val) or not (0.0 <= float(val) <= 1.0):
                        errors.append(
                            f"Model {mname!r} abstain_curve[{pt_idx}] missing or out-of-range numeric {req_k!r}."
                        )

                # Mandatory counts (abstained_count, covered_count, fn_count, high_risk_positive_count)
                pt_errors, pt_actual_abstain, pt_actual_fn = _verify_curve_point_counts(
                    mname,
                    "abstain_curve",
                    pt_idx,
                    pt,
                    expected_golden_count,
                )
                errors.extend(pt_errors)
                covered_cnt = pt.get("covered_count")

                # Mandatory covered_accuracy field (null permitted ONLY when covered_count == 0 & coverage == 0)
                if "covered_accuracy" not in pt:
                    errors.append(f"Model {mname!r} abstain_curve[{pt_idx}] missing required 'covered_accuracy'.")
                else:
                    cov_acc = pt["covered_accuracy"]
                    if cov_acc is None:
                        cov_zero = _is_finite_number(pt.get("coverage")) and abs(float(pt["coverage"])) <= 1e-9
                        cnt_zero = _is_non_negative_int(covered_cnt) and int(covered_cnt) == 0
                        if not (cov_zero and cnt_zero):
                            errors.append(
                                f"Model {mname!r} abstain_curve[{pt_idx}] covered_accuracy is null "
                                f"while coverage={pt.get('coverage')!r}, covered_count={covered_cnt!r}."
                            )
                    elif not _is_finite_number(cov_acc) or not (0.0 <= float(cov_acc) <= 1.0):
                        errors.append(
                            f"Model {mname!r} abstain_curve[{pt_idx}] invalid covered_accuracy={cov_acc!r}."
                        )

                if _is_finite_number(pt.get("threshold")) and _is_finite_number(pt.get("abstain_rate")):
                    tau_v = float(pt["threshold"])
                    rate_v = float(pt["abstain_rate"])
                    taus.append(tau_v)
                    rates.append(rate_v)
                    if op_tau is not None and abs(tau_v - op_tau) <= 1e-9:
                        matched_op = pt
                        matched_op_actual_abstain = pt_actual_abstain
                        matched_op_actual_fn = pt_actual_fn
                if _is_finite_number(pt.get("abstain_rate")) and _is_finite_number(pt.get("coverage")):
                    if abs((float(pt["abstain_rate"]) + float(pt["coverage"])) - 1.0) > 1e-5:
                        errors.append(
                            f"Model {mname!r} abstain_curve[{pt_idx}] abstain_rate + coverage != 1.0."
                        )
            if taus:
                if min(taus) > tau_lo + 1e-9 or max(taus) < tau_hi - 1e-9:
                    errors.append(
                        f"Model {mname!r} abstain_curve [{min(taus)}, {max(taus)}] does not cover [{tau_lo}, {tau_hi}]."
                    )
                if any(taus[i] >= taus[i + 1] for i in range(len(taus) - 1)):
                    errors.append(f"Model {mname!r} abstain_curve thresholds must be strictly increasing.")
                if any(rates[i] > rates[i + 1] + 1e-9 for i in range(len(rates) - 1)):
                    errors.append(f"Model {mname!r} abstain_curve abstain_rate must be monotonically non-decreasing.")

            # Mandatory match at operating_threshold (NEVER silently skip when missing!)
            if op_tau is not None:
                if matched_op is None:
                    errors.append(
                        f"Model {mname!r} abstain_curve has no point matching operating_threshold={op_tau} "
                        "(tolerance 1e-9)."
                    )
                else:
                    if _is_finite_number(matched_op.get("abstain_rate")) and _is_finite_number(model_entry.get("abstain_rate")):
                        if abs(float(matched_op["abstain_rate"]) - float(model_entry["abstain_rate"])) > _RATE_PRECISION_TOL:
                            errors.append(
                                f"Model {mname!r} abstain_rate ({model_entry['abstain_rate']}) disagrees with "
                                f"abstain_curve at operating_threshold={op_tau} ({matched_op['abstain_rate']})."
                            )
                    if matched_op_actual_abstain is not None:
                        actual_op_abstain_rate = matched_op_actual_abstain
                        if _is_finite_number(model_entry.get("abstain_rate")):
                            if (
                                abs(
                                    actual_op_abstain_rate
                                    - Fraction(Decimal(str(model_entry["abstain_rate"])))
                                )
                                > _RATE_PRECISION_TOL_FRAC
                            ):
                                errors.append(
                                    f"Model {mname!r} abstain_rate ({model_entry['abstain_rate']}) disagrees with "
                                    f"count-derived abstained_count/{expected_golden_count} "
                                    f"({float(actual_op_abstain_rate):.6f}) at operating_threshold={op_tau}."
                                )
                    if _is_finite_number(matched_op.get("false_negative_rate")) and _is_finite_number(model_entry.get("false_negative_rate")):
                        if abs(float(matched_op["false_negative_rate"]) - float(model_entry["false_negative_rate"])) > _RATE_PRECISION_TOL:
                            errors.append(
                                f"Model {mname!r} false_negative_rate ({model_entry['false_negative_rate']}) disagrees with "
                                f"abstain_curve at operating_threshold={op_tau} ({matched_op['false_negative_rate']})."
                            )
                    if matched_op_actual_fn is not None:
                        actual_op_fn_rate = matched_op_actual_fn
                        if _is_finite_number(model_entry.get("false_negative_rate")):
                            op_hrp_cnt = matched_op.get("high_risk_positive_count")
                            if _is_non_negative_int(op_hrp_cnt) and int(op_hrp_cnt) == 0:
                                if float(model_entry["false_negative_rate"]) != 0.0:
                                    errors.append(
                                        f"Model {mname!r} false_negative_rate ({model_entry['false_negative_rate']}) "
                                        f"must be 0.0 when high_risk_positive_count == 0 at operating_threshold={op_tau}."
                                    )
                            elif (
                                abs(
                                    actual_op_fn_rate
                                    - Fraction(Decimal(str(model_entry["false_negative_rate"])))
                                )
                                > _RATE_PRECISION_TOL_FRAC
                            ):
                                errors.append(
                                    f"Model {mname!r} false_negative_rate ({model_entry['false_negative_rate']}) disagrees with "
                                    f"count-derived fn_count/high_risk_positive_count "
                                    f"({matched_op.get('fn_count')}/{op_hrp_cnt}={float(actual_op_fn_rate):.6f}) "
                                    f"at operating_threshold={op_tau}."
                                )

        # Optional abstain_curve_raw count-vs-rate consistency check (when present)
        if "abstain_curve_raw" in model_entry and model_entry["abstain_curve_raw"] is not None:
            raw_curve = model_entry["abstain_curve_raw"]
            if not isinstance(raw_curve, list) or not raw_curve:
                errors.append(f"Model {mname!r} abstain_curve_raw must be a non-empty list.")
            else:
                for raw_idx, raw_pt in enumerate(raw_curve):
                    if not isinstance(raw_pt, Mapping):
                        errors.append(f"Model {mname!r} abstain_curve_raw[{raw_idx}] must be an object.")
                        continue
                    raw_pt_errors, _, _ = _verify_curve_point_counts(
                        mname,
                        "abstain_curve_raw",
                        raw_idx,
                        raw_pt,
                        expected_golden_count,
                    )
                    errors.extend(raw_pt_errors)

        # Per-node L1 integrity and score separation check
        per_node = model_entry.get("per_node")
        if not isinstance(per_node, Mapping):
            errors.append(f"Model {mname!r} per_node must be an object.")
        else:
            node_keys = set(per_node.keys())
            for nid in node_keys:
                try:
                    redline.assert_l1(str(nid))
                except redline.RedlineViolation as exc:
                    errors.append(f"Model {mname!r} per_node redline violation: {exc}")
            if node_keys != expected_l1_set:
                errors.append(
                    f"Model {mname!r} per_node keys {sorted(node_keys)} != expected 11 L1 nodes {sorted(expected_l1_set)}."
                )
            node_sum = sum(
                int(nd.get("count", 0))
                for nd in per_node.values()
                if isinstance(nd, Mapping)
            )
            if node_sum != expected_golden_count:
                errors.append(
                    f"Model {mname!r} per_node count sum ({node_sum}) != expected golden count ({expected_golden_count})."
                )
            for sc_node in _SCORE_NODES:
                sc_entry = per_node.get(sc_node)
                if isinstance(sc_entry, Mapping):
                    sc_check = sc_entry.get("score_semantics_check")
                    if (
                        not isinstance(sc_check, Mapping)
                        or sc_check.get("separation_verified") is not True
                        or sc_check.get("abstention_field") != "answer_confidence"
                        or sc_check.get("score_field") != "score"
                    ):
                        errors.append(
                            f"Model {mname!r} node {sc_node!r} missing verified score/answer_confidence separation check."
                        )

        # Independent recomputation of per-model verdict using canonical config/thresholds.json.
        # Use exact rational `Fraction` values derived directly from lossless bin `confidence_sum`/
        # `correct_count` and exact integer abstain/FN counts so neither float serialization drift
        # (e.g. B7: 496*0.9051 + 0.9204 vs 425/497 == 1/20) nor rounded summary fields (e.g. B6:
        # 0.955433 - 450/497 > 1/20, 174/497 > 7/20, 11/200 > 1/20) can distort hard-gate verdicts.
        declared_ece_cal = (
            Fraction(Decimal(str(model_entry["ece_calibrated"])))
            if _is_finite_number(model_entry.get("ece_calibrated"))
            else None
        )
        effective_ece_calibrated: Fraction | None = (
            recomputed_ece_cal if recomputed_ece_cal is not None else declared_ece_cal
        )

        declared_abstain_rate = (
            Fraction(Decimal(str(model_entry["abstain_rate"])))
            if _is_finite_number(model_entry.get("abstain_rate"))
            else None
        )
        effective_abstain_rate: Fraction | None = (
            actual_op_abstain_rate if actual_op_abstain_rate is not None else declared_abstain_rate
        )

        declared_fn_rate = (
            Fraction(Decimal(str(model_entry["false_negative_rate"])))
            if _is_finite_number(model_entry.get("false_negative_rate"))
            else None
        )
        effective_fn_rate: Fraction | None = (
            actual_op_fn_rate if actual_op_fn_rate is not None else declared_fn_rate
        )

        l2_fn_frac = (
            Fraction(Decimal(str(l2_fn)))
            if l2_fn is not None and _is_finite_number(l2_fn)
            else None
        )

        if (
            valid_for_overall
            and effective_ece_calibrated is not None
            and effective_abstain_rate is not None
            and effective_fn_rate is not None
        ):
            eff_entry = dict(model_entry)
            eff_entry["ece_calibrated"] = effective_ece_calibrated
            eff_entry["abstain_rate"] = effective_abstain_rate
            eff_entry["false_negative_rate"] = effective_fn_rate
            eff_entry["l2_baseline_fn_rate"] = l2_fn_frac
            effective_models.append(eff_entry)

        declared_verdict = model_entry.get("verdict")
        if declared_verdict not in allowed_verdicts:
            errors.append(
                f"Model {mname!r} invalid verdict {declared_verdict!r} "
                f"(allowed: {sorted(allowed_verdicts)!r})."
            )
        elif (
            valid_for_overall
            and effective_ece_calibrated is not None
            and effective_abstain_rate is not None
            and effective_fn_rate is not None
        ):
            if is_single_model:
                op_tau_frac = (
                    Fraction(Decimal(str(op_tau))) if op_tau is not None else None
                )
                recomputed = evaluate_single_model_verdict(
                    ece_calibrated=effective_ece_calibrated,
                    abstain_rate=effective_abstain_rate,
                    false_negative_rate=effective_fn_rate,
                    l2_baseline_fn_rate=l2_fn_frac,
                    thresholds=expected_thresholds,
                    operating_threshold=op_tau_frac,
                )
            else:
                recomputed = evaluate_model_verdict(
                    ece_calibrated=effective_ece_calibrated,
                    abstain_rate=effective_abstain_rate,
                    false_negative_rate=effective_fn_rate,
                    l2_baseline_fn_rate=l2_fn_frac,
                    thresholds=expected_thresholds,
                )
            if declared_verdict != recomputed["verdict"]:
                errors.append(
                    f"Model {mname!r} verdict mismatch: declared {declared_verdict!r}, "
                    f"expected {recomputed['verdict']!r} (reason={recomputed['reason']!r})."
                )

        if is_single_model:
            # Verify top-level summary metrics match models["kev-4b"] exactly
            for top_k, mod_k in (
                ("ece_calibrated", "ece_calibrated"),
                ("abstain_rate", "abstain_rate"),
                ("fn_rate", "false_negative_rate"),
            ):
                t_val = report.get(top_k)
                m_val = model_entry.get(mod_k)
                if not _is_finite_number(t_val) or not (0.0 <= float(t_val) <= 1.0):
                    errors.append(f"Single-model top-level {top_k!r} invalid: {t_val!r}.")
                elif _is_finite_number(m_val) and abs(float(t_val) - float(m_val)) > 1e-12:
                    errors.append(
                        f"Single-model top-level {top_k!r} ({t_val}) disagrees with "
                        f"model {mname!r} {mod_k!r} ({m_val})."
                    )
            if l2_fn is None:
                errors.append(f"Single-model {mname!r} 'l2_baseline_fn_rate' must not be null.")
            elif _is_finite_number(top_l2_fn) and not _rates_bit_for_bit_equal(l2_fn, top_l2_fn):
                errors.append(
                    f"Single-model {mname!r} 'l2_baseline_fn_rate' ({l2_fn!r}) != "
                    f"top-level 'l2_baseline_fn_rate' ({top_l2_fn!r})."
                )
            if "offline_enforcement" in model_entry:
                oe = model_entry.get("offline_enforcement")
                if (
                    not isinstance(oe, Mapping)
                    or oe.get("sandbox_enforced") is not True
                    or oe.get("sandbox_profile") != "loopback_only"
                ):
                    errors.append(
                        f"Single-model {mname!r} 'offline_enforcement' must specify "
                        f"sandbox_enforced=True and sandbox_profile='loopback_only', got {oe!r}."
                    )

    # Required models check
    if len(seen_names) != len(set(seen_names)):
        errors.append(f"Duplicate model entries detected: {seen_names!r}")
    missing_models = [m for m in required_models if m not in seen_names]
    if missing_models:
        errors.append(f"Missing required model(s): {missing_models!r}")
    if is_single_model:
        extra_models = [m for m in seen_names if m not in required_models]
        if extra_models:
            errors.append(f"Unexpected model(s) in single-model report: {extra_models!r}")

    # Independent recomputation of top-level verdict (using bin/count-conservative ECE, abstain_rate & false_negative_rate)
    declared_top = report.get("verdict")
    recomputed_top_verdict: str | None = None
    if declared_top not in allowed_verdicts:
        errors.append(
            f"Invalid top-level verdict: {declared_top!r} (allowed: {sorted(allowed_verdicts)!r})."
        )
    elif valid_for_overall and effective_models:
        recomputed_top = evaluate_overall_verdict(
            effective_models,
            expected_thresholds,
            required_models=required_models if is_single_model else None,
            single_model_mode=is_single_model,
        )
        recomputed_top_verdict = str(recomputed_top["verdict"])
        if declared_top != recomputed_top_verdict:
            errors.append(
                f"Top-level verdict mismatch: declared {declared_top!r}, "
                f"expected {recomputed_top_verdict!r} (reason={recomputed_top['reason']!r})."
            )

    # Contract 5: Single-model NO-GO MUST include non-empty valid rollback & 11-node error_analysis
    if is_single_model and (declared_top == "NO-GO" or recomputed_top_verdict == "NO-GO"):
        rollback = report.get("rollback")
        if not isinstance(rollback, Mapping) or not rollback:
            errors.append("Single-model NO-GO report missing required non-empty 'rollback' record.")
        else:
            rb_ckpt = rollback.get("checkpoint_id")
            if not _is_safe_relative_identifier(rb_ckpt):
                errors.append(
                    f"Single-model NO-GO 'rollback.checkpoint_id' invalid or contains absolute path: {rb_ckpt!r}."
                )
            elif isinstance(report.get("checkpoint_id"), str) and rb_ckpt != report["checkpoint_id"]:
                errors.append(
                    f"Single-model NO-GO 'rollback.checkpoint_id' ({rb_ckpt!r}) != "
                    f"report 'checkpoint_id' ({report['checkpoint_id']!r})."
                )
            if rollback.get("deprecated") is not True:
                errors.append(
                    f"Single-model NO-GO 'rollback.deprecated' must be strictly true, got {rollback.get('deprecated')!r}."
                )
            has_doc = (
                (isinstance(rollback.get("action"), str) and bool(rollback["action"].strip()))
                or (isinstance(rollback.get("note"), str) and bool(rollback["note"].strip()))
            )
            if not has_doc:
                errors.append(
                    "Single-model NO-GO 'rollback' must include a non-empty 'action' or 'note'."
                )
            if "enables_l1_traffic" in rollback and rollback["enables_l1_traffic"] is not False:
                errors.append("Single-model NO-GO 'rollback.enables_l1_traffic' must be false.")
            if "review_pr_modified" in rollback and rollback["review_pr_modified"] is not False:
                errors.append("Single-model NO-GO 'rollback.review_pr_modified' must be false.")

        error_analysis = report.get("error_analysis")
        if not isinstance(error_analysis, Mapping) or not error_analysis:
            errors.append("Single-model NO-GO report missing required non-empty 'error_analysis'.")
        else:
            ea_nodes = (
                error_analysis["per_node"]
                if isinstance(error_analysis.get("per_node"), Mapping)
                else error_analysis
            )
            if not isinstance(ea_nodes, Mapping) or not ea_nodes:
                errors.append(
                    "Single-model NO-GO 'error_analysis' must contain a non-empty per-node mapping."
                )
            else:
                ea_keys = set(ea_nodes.keys())
                for nid in ea_keys:
                    try:
                        redline.assert_l1(str(nid))
                    except redline.RedlineViolation as exc:
                        errors.append(f"Single-model NO-GO 'error_analysis' redline violation: {exc}")
                missing_ea = sorted(expected_l1_set - ea_keys)
                extra_ea = sorted(ea_keys - expected_l1_set)
                if missing_ea:
                    errors.append(
                        f"Single-model NO-GO 'error_analysis' missing L1 node(s): {missing_ea}."
                    )
                if extra_ea:
                    errors.append(
                        f"Single-model NO-GO 'error_analysis' contains unexpected node(s): {extra_ea}."
                    )
                for nid in sorted(ea_keys & expected_l1_set):
                    entry_val = ea_nodes[nid]
                    if isinstance(entry_val, Mapping):
                        if not entry_val:
                            errors.append(
                                f"Single-model NO-GO 'error_analysis' entry for {nid!r} must be non-empty."
                            )
                    elif not isinstance(entry_val, str) or not entry_val.strip():
                        errors.append(
                            f"Single-model NO-GO 'error_analysis' entry for {nid!r} must be a non-empty object or string."
                        )

    return errors


def _resolve_read_cli_path(raw: str) -> Path:
    cand = Path(raw).expanduser()
    if cand.is_file():
        return cand.resolve()
    if not cand.is_absolute() and ".." not in cand.parts:
        try:
            ov = overlay.resolve_data_path(cand.as_posix(), repo_root=_REPO_ROOT)
        except ValueError:
            ov = None
        if ov is not None and ov.is_file():
            return ov
    return cand if cand.is_absolute() else (_REPO_ROOT / cand)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="verify_benchmark.py",
        description="Verify Phase 1 ECE benchmark JSON report against config/thresholds.json and data/golden/all.jsonl.",
    )
    parser.add_argument("report_json", help="Path to phase1-ece-benchmark.json report.")
    parser.add_argument(
        "--thresholds",
        default=None,
        help="Optional override path to thresholds.json (defaults to config/thresholds.json).",
    )
    parser.add_argument(
        "--golden",
        default=None,
        help="Optional override path to golden all.jsonl (defaults to data/golden/all.jsonl).",
    )
    parser.add_argument(
        "--l2-baseline",
        default=None,
        help="Optional path to empirical L2 baseline JSON report for bit-for-bit cross-verification.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable verification JSON.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    report_path = _resolve_read_cli_path(args.report_json)
    if not report_path.is_file():
        print(f"[ERROR] Report file not found: {report_path}", file=sys.stderr)
        return 2

    thresholds_path = (
        _resolve_read_cli_path(args.thresholds)
        if args.thresholds is not None
        else (_REPO_ROOT / "config" / "thresholds.json")
    )
    if args.golden is not None:
        golden_path = _resolve_read_cli_path(args.golden)
    else:
        golden_path = overlay.resolve_data_path("data/golden/all.jsonl", repo_root=_REPO_ROOT)
        if (
            not golden_path.is_file()
            and not overlay.is_private_mode(_REPO_ROOT)
            and (_REPO_ROOT / "data" / "public" / "all.jsonl").is_file()
        ):
            golden_path = _REPO_ROOT / "data" / "public" / "all.jsonl"

    try:
        raw_text = report_path.read_text(encoding="utf-8")
        report_data = json.loads(raw_text)
        if not isinstance(report_data, dict):
            raise ValueError("Report JSON root must be an object.")
        expected_thresholds = registry.load_thresholds(thresholds_path)
        expected_golden_count = _count_jsonl_lines(golden_path)
        actual_golden_sha256 = hashlib.sha256(golden_path.read_bytes()).hexdigest()
        expected_l1_nodes = [str(n["id"]) for n in registry.l1_nodes()]
    except (FileNotFoundError, ValueError, OSError, json.JSONDecodeError) as exc:
        print(f"[ERROR] Cannot load inputs: {exc}", file=sys.stderr)
        return 2

    l2_baseline_arg: Path | None = None
    if args.l2_baseline is not None:
        l2_baseline_arg = _resolve_read_cli_path(args.l2_baseline)
        if not l2_baseline_arg.is_file():
            print(f"[ERROR] L2 baseline file not found: {l2_baseline_arg}", file=sys.stderr)
            return 2

    errors = verify_report_dict(
        report_data,
        expected_thresholds=expected_thresholds,
        expected_golden_count=expected_golden_count,
        expected_l1_nodes=expected_l1_nodes,
        raw_text=raw_text,
        l2_baseline_path=l2_baseline_arg,
        repo_root=_REPO_ROOT,
        expected_golden_sha256=actual_golden_sha256,
    )

    if args.as_json:
        print(
            json.dumps(
                {
                    "ok": len(errors) == 0,
                    "report": str(report_path.name),
                    "report_mode": report_data.get("report_mode", "three_model"),
                    "verdict": report_data.get("verdict"),
                    "error_count": len(errors),
                    "errors": errors,
                },
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
        )
    else:
        if errors:
            for err in errors:
                print(f"[FAIL] {err}", file=sys.stderr)
            print(f"[ERROR] Benchmark verification failed with {len(errors)} error(s).", file=sys.stderr)
        else:
            if report_data.get("report_mode") == "single_model":
                print(
                    f"[OK] Benchmark verification passed: single_model "
                    f"({report_data.get('model')}, checkpoint={report_data.get('checkpoint_id')}), "
                    f"{expected_golden_count} golden samples, "
                    f"verdict={report_data.get('verdict')} ({report_data.get('verdict_reason')})."
                )
            else:
                print(
                    f"[OK] Benchmark verification passed: 3 models, {expected_golden_count} golden samples, "
                    f"verdict={report_data.get('verdict')} ({report_data.get('verdict_reason')})."
                )

    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
