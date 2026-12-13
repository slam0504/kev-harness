#!/usr/bin/env python3
"""Verify Phase 1 ECE benchmark JSON report schema, thresholds, curves, and verdict consistency.

Python 3.9+ stdlib compatible. Exit codes: 0 = pass, 1 = verification failure, 2 = usage/input error.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import sys
from typing import Any, Mapping, Sequence

_REPO_ROOT = Path(__file__).resolve().parents[1]
_SRC_DIR = _REPO_ROOT / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from kevh import redline, registry  # noqa: E402
from kevh.bench.verdict import (  # noqa: E402
    REQUIRED_MODELS,
    VALID_VERDICTS,
    evaluate_model_verdict,
    evaluate_overall_verdict,
)

_LOCAL_USERS_PREFIX = "/" + "Users/"
_REQUIRED_MODEL_FIELDS = (
    "model",
    "sample_count",
    "ece_raw",
    "ece_calibrated",
    "temperature",
    "latency_ms",
    "peak_unified_memory_mb",
    "abstain_curve",
    "abstain_rate",
    "false_negative_rate",
    "l2_baseline_fn_rate",
    "verdict",
    "per_node",
)
_SCORE_NODES = ("AH-05", "GAS-09")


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


def verify_report_dict(
    report: Mapping[str, Any],
    *,
    expected_thresholds: Mapping[str, Any],
    expected_golden_count: int,
    expected_l1_nodes: Sequence[str],
    raw_text: str | None = None,
) -> list[str]:
    """Validate report integrity and return list of violation messages (empty == pass)."""
    errors: list[str] = []

    if raw_text is not None and _LOCAL_USERS_PREFIX in raw_text:
        errors.append("Report contains forbidden local absolute user path prefix.")

    # 1. Top-level required keys
    for key in (
        "verdict",
        "thresholds_used",
        "env",
        "models",
        "dataset",
        "disclosures",
        "enables_l1_traffic",
    ):
        if key not in report:
            errors.append(f"Missing top-level field: {key!r}")

    if report.get("enables_l1_traffic") is not False:
        errors.append("Phase 1 report must enforce enables_l1_traffic == false.")

    # 2. Thresholds must strictly equal config/thresholds.json (catch any threshold relaxation)
    thresholds_used = report.get("thresholds_used")
    if not isinstance(thresholds_used, Mapping):
        errors.append("'thresholds_used' must be a JSON object.")
    elif not _thresholds_equal(thresholds_used, expected_thresholds):
        errors.append(
            f"'thresholds_used' mismatch against config/thresholds.json: "
            f"got {dict(thresholds_used)!r}, expected {dict(expected_thresholds)!r}"
        )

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
    models = report.get("models")
    if not isinstance(models, list) or not models:
        errors.append("'models' must be a non-empty list.")
        return errors

    seen_names: list[str] = []
    expected_l1_set = set(expected_l1_nodes)
    tau_lo, tau_hi = (
        float(expected_thresholds["abstain_threshold_range"][0]),
        float(expected_thresholds["abstain_threshold_range"][1]),
    )

    valid_for_overall = True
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

        # Abstain curve check: cover [0.75, 0.85], monotonic thresholds & abstain_rate, confidence_field
        curve = model_entry.get("abstain_curve")
        if not isinstance(curve, list) or len(curve) < 2:
            errors.append(f"Model {mname!r} abstain_curve must contain at least 2 points.")
        else:
            taus: list[float] = []
            rates: list[float] = []
            op_tau = float(model_entry.get("operating_threshold", 0.80))
            matched_op: Mapping[str, Any] | None = None
            for pt_idx, pt in enumerate(curve):
                if not isinstance(pt, Mapping):
                    errors.append(f"Model {mname!r} abstain_curve[{pt_idx}] must be an object.")
                    continue
                if pt.get("confidence_field") != "answer_confidence":
                    errors.append(
                        f"Model {mname!r} abstain_curve[{pt_idx}] must use confidence_field='answer_confidence'."
                    )
                for req_k in ("threshold", "abstain_rate", "coverage", "false_negative_rate"):
                    if not _is_finite_number(pt.get(req_k)):
                        errors.append(f"Model {mname!r} abstain_curve[{pt_idx}] missing numeric {req_k!r}.")
                if _is_finite_number(pt.get("threshold")) and _is_finite_number(pt.get("abstain_rate")):
                    tau_v = float(pt["threshold"])
                    rate_v = float(pt["abstain_rate"])
                    taus.append(tau_v)
                    rates.append(rate_v)
                    if abs(tau_v - op_tau) < 1e-6:
                        matched_op = pt
                if _is_finite_number(pt.get("abstain_rate")) and _is_finite_number(pt.get("coverage")):
                    if abs((float(pt["abstain_rate"]) + float(pt["coverage"])) - 1.0) > 1e-4:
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
            if matched_op is not None:
                if abs(float(matched_op["abstain_rate"]) - float(model_entry["abstain_rate"])) > 1e-6:
                    errors.append(
                        f"Model {mname!r} abstain_rate ({model_entry['abstain_rate']}) disagrees with "
                        f"abstain_curve at operating_threshold={op_tau} ({matched_op['abstain_rate']})."
                    )
                if abs(float(matched_op["false_negative_rate"]) - float(model_entry["false_negative_rate"])) > 1e-6:
                    errors.append(
                        f"Model {mname!r} false_negative_rate ({model_entry['false_negative_rate']}) disagrees with "
                        f"abstain_curve at operating_threshold={op_tau} ({matched_op['false_negative_rate']})."
                    )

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

        # Independent recomputation of per-model verdict using canonical config/thresholds.json
        declared_verdict = model_entry.get("verdict")
        if declared_verdict not in VALID_VERDICTS:
            errors.append(f"Model {mname!r} invalid verdict {declared_verdict!r}.")
        elif valid_for_overall:
            recomputed = evaluate_model_verdict(
                ece_calibrated=float(model_entry["ece_calibrated"]),
                abstain_rate=float(model_entry["abstain_rate"]),
                false_negative_rate=float(model_entry["false_negative_rate"]),
                l2_baseline_fn_rate=l2_fn,
                thresholds=expected_thresholds,
            )
            if declared_verdict != recomputed["verdict"]:
                errors.append(
                    f"Model {mname!r} verdict mismatch: declared {declared_verdict!r}, "
                    f"expected {recomputed['verdict']!r} (reason={recomputed['reason']!r})."
                )

    # Required 3 models check
    if len(seen_names) != len(set(seen_names)):
        errors.append(f"Duplicate model entries detected: {seen_names!r}")
    missing_models = [m for m in REQUIRED_MODELS if m not in seen_names]
    if missing_models:
        errors.append(f"Missing required model(s): {missing_models!r}")

    # Independent recomputation of top-level verdict
    declared_top = report.get("verdict")
    if declared_top not in VALID_VERDICTS:
        errors.append(f"Invalid top-level verdict: {declared_top!r}")
    elif valid_for_overall:
        recomputed_top = evaluate_overall_verdict(models, expected_thresholds)
        if declared_top != recomputed_top["verdict"]:
            errors.append(
                f"Top-level verdict mismatch: declared {declared_top!r}, "
                f"expected {recomputed_top['verdict']!r} (reason={recomputed_top['reason']!r})."
            )

    return errors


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

    report_path = Path(args.report_json)
    if not report_path.is_file():
        print(f"[ERROR] Report file not found: {report_path}", file=sys.stderr)
        return 2

    thresholds_path = (
        Path(args.thresholds)
        if args.thresholds is not None
        else (_REPO_ROOT / "config" / "thresholds.json")
    )
    golden_path = (
        Path(args.golden)
        if args.golden is not None
        else (_REPO_ROOT / "data" / "golden" / "all.jsonl")
    )

    try:
        raw_text = report_path.read_text(encoding="utf-8")
        report_data = json.loads(raw_text)
        if not isinstance(report_data, dict):
            raise ValueError("Report JSON root must be an object.")
        expected_thresholds = registry.load_thresholds(thresholds_path)
        expected_golden_count = _count_jsonl_lines(golden_path)
        expected_l1_nodes = [str(n["id"]) for n in registry.l1_nodes()]
    except (FileNotFoundError, ValueError, OSError, json.JSONDecodeError) as exc:
        print(f"[ERROR] Cannot load inputs: {exc}", file=sys.stderr)
        return 2

    errors = verify_report_dict(
        report_data,
        expected_thresholds=expected_thresholds,
        expected_golden_count=expected_golden_count,
        expected_l1_nodes=expected_l1_nodes,
        raw_text=raw_text,
    )

    if args.as_json:
        print(
            json.dumps(
                {
                    "ok": len(errors) == 0,
                    "report": str(report_path.name),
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
            print(
                f"[OK] Benchmark verification passed: 3 models, {expected_golden_count} golden samples, "
                f"verdict={report_data.get('verdict')} ({report_data.get('verdict_reason')})."
            )

    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
