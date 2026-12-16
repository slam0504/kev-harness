"""Contract 3 verifier for L2 baseline benchmark JSON reports."""

from __future__ import annotations

from collections import Counter
from decimal import Decimal, InvalidOperation
from fractions import Fraction
import math
from pathlib import Path
import re
from typing import Any, Mapping, Sequence

from kevh import redline, registry, secrets

VALID_EXECUTORS: frozenset[str] = frozenset({"claude", "codex"})
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_LOCAL_USERS_PREFIX = "/" + "Users/"
_RATE_TOL_FRAC = Fraction(1, 10**6)


def _is_non_neg_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool) and val >= 0


def _to_fraction(val: Any) -> Fraction | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, Fraction):
        return val
    if isinstance(val, Decimal):
        return Fraction(val) if val.is_finite() else None
    if isinstance(val, int):
        return Fraction(val)
    if isinstance(val, float):
        if not math.isfinite(val):
            return None
        try:
            return Fraction(Decimal(str(val)))
        except InvalidOperation:
            return None
    if isinstance(val, str) and val.strip():
        try:
            dec = Decimal(val.strip())
        except InvalidOperation:
            return None
        return Fraction(dec) if dec.is_finite() else None
    return None


def verify_l2_report_dict(
    report: Mapping[str, Any],
    *,
    expected_n: int | None = None,
    expected_l1_nodes: Sequence[str] | None = None,
    expected_input_sha256: str | None = None,
    golden_sha256: str | None = None,
    raw_text: str | None = None,
    patterns_path: Path | str | None = None,
) -> list[str]:
    """Validate an L2 baseline benchmark report dict; return list of error strings."""
    errors: list[str] = []

    if raw_text is not None:
        if _LOCAL_USERS_PREFIX in raw_text:
            errors.append("Report contains forbidden local absolute user path prefix.")
        findings = secrets.scan_text(
            raw_text,
            patterns=secrets.load_patterns(patterns_path),
            file_path="l2-baseline-benchmark.json",
        )
        if findings:
            rule_ids = sorted({str(item["rule_id"]) for item in findings})
            errors.append(
                f"Report failed secret scan with {len(findings)} finding(s): {rule_ids}"
            )

    if report.get("dry_run") is True:
        errors.append("Dry-run artifact cannot pass L2 baseline verification (dry_run == true).")

    required_fields = (
        "l2_baseline_fn_rate",
        "n",
        "per_node",
        "high_risk_fn_details",
        "input_sha256",
        "secret_scan_passed",
        "executor",
    )
    for field in required_fields:
        if field not in report:
            errors.append(f"Missing required field: {field!r}")

    # 1. Executor
    executor = report.get("executor")
    if not isinstance(executor, str) or executor not in VALID_EXECUTORS:
        errors.append(
            f"'executor' must be one of {sorted(VALID_EXECUTORS)!r}, got {executor!r}."
        )

    # 2. secret_scan_passed == True
    if report.get("secret_scan_passed") is not True:
        errors.append(
            f"'secret_scan_passed' must be strictly true, got {report.get('secret_scan_passed')!r}."
        )

    # 3. input_sha256
    effective_expected_sha: str | None = None
    if expected_input_sha256 is not None and golden_sha256 is not None:
        if expected_input_sha256 != golden_sha256:
            errors.append(
                "Conflicting expected SHA-256 digests: "
                f"expected_input_sha256 ({expected_input_sha256!r}) != golden_sha256 ({golden_sha256!r})."
            )
    for param_name, param_val in (
        ("expected_input_sha256", expected_input_sha256),
        ("golden_sha256", golden_sha256),
    ):
        if param_val is not None:
            if not isinstance(param_val, str) or not _SHA256_RE.fullmatch(param_val):
                errors.append(
                    f"'{param_name}' must be a 64-char lowercase hex SHA-256 string, got {param_val!r}."
                )
            elif effective_expected_sha is None:
                effective_expected_sha = param_val

    input_sha256 = report.get("input_sha256")
    if not isinstance(input_sha256, str) or not _SHA256_RE.fullmatch(input_sha256):
        errors.append(
            f"'input_sha256' must be a 64-char lowercase hex SHA-256 string, got {input_sha256!r}."
        )
    elif effective_expected_sha is not None and input_sha256 != effective_expected_sha:
        errors.append(
            f"'input_sha256' ({input_sha256}) != expected input SHA-256 ({effective_expected_sha})."
        )

    # 4. n > 0 and (when expected_n is provided) n == expected_n
    if expected_n is not None and (
        isinstance(expected_n, bool) or not isinstance(expected_n, int) or expected_n <= 0
    ):
        errors.append(
            f"'expected_n' must be a positive integer when provided, got {expected_n!r}."
        )

    n_val = report.get("n")
    if not _is_non_neg_int(n_val) or int(n_val) <= 0:
        errors.append(f"'n' must be a positive integer, got {n_val!r}.")
    elif (
        expected_n is not None
        and not isinstance(expected_n, bool)
        and isinstance(expected_n, int)
        and int(n_val) != expected_n
    ):
        errors.append(f"'n' must equal {expected_n}, got {n_val!r}.")

    # 4b. Completion & zero-parse-failure checks
    if "evaluated_count" in report:
        eval_cnt = report.get("evaluated_count")
        if not _is_non_neg_int(eval_cnt) or int(eval_cnt) <= 0:
            errors.append(
                f"'evaluated_count' must be a positive integer, got {eval_cnt!r}."
            )
        elif _is_non_neg_int(n_val) and int(n_val) > 0 and int(eval_cnt) != int(n_val):
            errors.append(
                f"'evaluated_count' ({eval_cnt}) != report 'n' ({n_val})."
            )

    if "parse_failures" in report:
        pf = report.get("parse_failures")
        if isinstance(pf, bool) or not isinstance(pf, int) or pf != 0:
            errors.append(
                f"'parse_failures' must be 0 for a valid empirical L2 baseline, got {pf!r}."
            )

    if "parse_failure_sample_ids" in report:
        pf_ids = report.get("parse_failure_sample_ids")
        if not isinstance(pf_ids, list) or len(pf_ids) != 0:
            errors.append(
                "'parse_failure_sample_ids' must be an empty list for a valid empirical L2 baseline, "
                f"got {pf_ids!r}."
            )

    # 5. l2_baseline_fn_rate non-null and in [0, 1]
    raw_fn_rate = report.get("l2_baseline_fn_rate")
    reported_fn_frac = _to_fraction(raw_fn_rate)
    if raw_fn_rate is None or reported_fn_frac is None:
        errors.append(
            f"'l2_baseline_fn_rate' must be a non-null finite number in [0, 1], got {raw_fn_rate!r}."
        )
    elif reported_fn_frac < 0 or reported_fn_frac > 1:
        errors.append(
            f"'l2_baseline_fn_rate' must be within [0, 1], got {raw_fn_rate!r}."
        )

    # 6. per_node covers all active L1 nodes
    l1_list = (
        list(expected_l1_nodes)
        if expected_l1_nodes is not None
        else [str(node["id"]) for node in registry.l1_nodes()]
    )
    expected_l1_set = set(l1_list)
    if not expected_l1_set:
        errors.append("Expected L1 node set must not be empty.")

    per_node = report.get("per_node")
    sum_count = 0
    sum_pos = 0
    sum_fn = 0
    per_node_valid = True

    if not isinstance(per_node, Mapping):
        errors.append("'per_node' must be a JSON object.")
        per_node_valid = False
    else:
        actual_nodes = set(per_node.keys())
        missing_nodes = sorted(expected_l1_set - actual_nodes)
        extra_nodes = sorted(actual_nodes - expected_l1_set)
        if missing_nodes:
            errors.append(f"'per_node' missing L1 node(s): {missing_nodes}")
            per_node_valid = False
        if extra_nodes:
            errors.append(f"'per_node' contains unexpected/non-L1 node(s): {extra_nodes}")
            per_node_valid = False

        for nid in sorted(actual_nodes):
            try:
                redline.assert_l1(nid)
            except redline.RedlineViolation as exc:
                errors.append(f"'per_node' redline violation for {nid!r}: {exc}")
                per_node_valid = False

            entry = per_node[nid]
            if not isinstance(entry, Mapping):
                errors.append(f"'per_node[{nid!r}]' must be a JSON object.")
                per_node_valid = False
                continue

            for req_key in (
                "count",
                "correct_count",
                "accuracy",
                "high_risk_positive_count",
                "fn_count",
                "fn_rate",
            ):
                if req_key not in entry:
                    errors.append(f"'per_node[{nid!r}]' missing required field {req_key!r}.")
                    per_node_valid = False

            if "parse_failures" in entry:
                node_pf = entry.get("parse_failures")
                if isinstance(node_pf, bool) or not isinstance(node_pf, int) or node_pf != 0:
                    errors.append(
                        f"'per_node[{nid!r}].parse_failures' must be 0 for a valid empirical L2 baseline, "
                        f"got {node_pf!r}."
                    )
                    per_node_valid = False

            cnt = entry.get("count")
            corr = entry.get("correct_count")
            pos = entry.get("high_risk_positive_count")
            fn_cnt = entry.get("fn_count")

            if not _is_non_neg_int(cnt) or int(cnt) == 0:
                errors.append(f"'per_node[{nid!r}].count' must be a positive integer, got {cnt!r}.")
                per_node_valid = False
                continue

            if not _is_non_neg_int(corr) or int(corr) > int(cnt):
                errors.append(
                    f"'per_node[{nid!r}].correct_count' invalid: {corr!r} (count={cnt})."
                )
                per_node_valid = False
            else:
                acc_frac = _to_fraction(entry.get("accuracy"))
                exp_acc = Fraction(int(corr), int(cnt))
                if acc_frac is None or abs(acc_frac - exp_acc) > _RATE_TOL_FRAC:
                    errors.append(
                        f"'per_node[{nid!r}].accuracy' ({entry.get('accuracy')!r}) "
                        f"!= correct_count/count ({float(exp_acc):.6f})."
                    )

            if not _is_non_neg_int(pos) or int(pos) > int(cnt):
                errors.append(
                    f"'per_node[{nid!r}].high_risk_positive_count' invalid: {pos!r} (count={cnt})."
                )
                per_node_valid = False
            elif not _is_non_neg_int(fn_cnt) or int(fn_cnt) > int(pos):
                errors.append(
                    f"'per_node[{nid!r}].fn_count' invalid: {fn_cnt!r} (pos={pos})."
                )
                per_node_valid = False
            else:
                node_fn_frac = _to_fraction(entry.get("fn_rate"))
                exp_node_fn = Fraction(int(fn_cnt), int(pos)) if int(pos) > 0 else Fraction(0)
                if node_fn_frac is None or abs(node_fn_frac - exp_node_fn) > _RATE_TOL_FRAC:
                    errors.append(
                        f"'per_node[{nid!r}].fn_rate' ({entry.get('fn_rate')!r}) "
                        f"!= fn_count/high_risk_positive_count ({float(exp_node_fn):.6f})."
                    )
                sum_pos += int(pos)
                sum_fn += int(fn_cnt)

            sum_count += int(cnt)

        if _is_non_neg_int(n_val) and sum_count != int(n_val):
            errors.append(
                f"Sum of per_node counts ({sum_count}) != report 'n' ({n_val})."
            )

        if "high_risk_positive_count" in report:
            top_pos = report.get("high_risk_positive_count")
            if not _is_non_neg_int(top_pos) or int(top_pos) != sum_pos:
                errors.append(
                    f"Top-level 'high_risk_positive_count' ({top_pos!r}) != sum of per_node ({sum_pos})."
                )
        if "fn_count" in report:
            top_fn = report.get("fn_count")
            if not _is_non_neg_int(top_fn) or int(top_fn) != sum_fn:
                errors.append(
                    f"Top-level 'fn_count' ({top_fn!r}) != sum of per_node ({sum_fn})."
                )

    # 7. high_risk_fn_details consistency & recomputation
    details = report.get("high_risk_fn_details")
    if not isinstance(details, list):
        errors.append("'high_risk_fn_details' must be a list.")
    else:
        detail_node_counts: Counter[str] = Counter()
        for idx, item in enumerate(details):
            if not isinstance(item, Mapping):
                errors.append(f"'high_risk_fn_details[{idx}]' must be an object.")
                continue
            for req_k in ("sample_id", "node_id", "primitive", "label", "pred_label"):
                if req_k not in item:
                    errors.append(
                        f"'high_risk_fn_details[{idx}]' missing required field {req_k!r}."
                    )
            if item.get("parse_failed") is True:
                errors.append(
                    f"'high_risk_fn_details[{idx}]' has parse_failed=True; "
                    "parse/timeout failures cannot support GO."
                )
            pred_label = item.get("pred_label")
            if not isinstance(pred_label, str) or not pred_label.strip():
                errors.append(
                    f"'high_risk_fn_details[{idx}].pred_label' must be a non-empty string, "
                    f"got {pred_label!r}."
                )
            item_nid = item.get("node_id")
            if isinstance(item_nid, str):
                detail_node_counts[item_nid] += 1

        if per_node_valid:
            if len(details) != sum_fn:
                errors.append(
                    f"len(high_risk_fn_details) ({len(details)}) != sum(per_node[*].fn_count) ({sum_fn})."
                )
            if isinstance(per_node, Mapping):
                for nid, entry in per_node.items():
                    if isinstance(entry, Mapping) and _is_non_neg_int(entry.get("fn_count")):
                        if detail_node_counts.get(nid, 0) != int(entry["fn_count"]):
                            errors.append(
                                f"high_risk_fn_details count for {nid!r} ({detail_node_counts.get(nid, 0)}) "
                                f"!= per_node[{nid!r}].fn_count ({entry['fn_count']})."
                            )

    # 8. Exact Fraction recomputation check against l2_baseline_fn_rate
    if per_node_valid and reported_fn_frac is not None:
        recomputed_per_node = Fraction(sum_fn, sum_pos) if sum_pos > 0 else Fraction(0)
        if abs(recomputed_per_node - reported_fn_frac) > _RATE_TOL_FRAC:
            errors.append(
                f"Recomputed l2_baseline_fn_rate from per_node ({float(recomputed_per_node):.8f}) "
                f"!= reported ({float(reported_fn_frac):.8f})."
            )
        if isinstance(details, list):
            recomputed_details = Fraction(len(details), sum_pos) if sum_pos > 0 else Fraction(0)
            if abs(recomputed_details - reported_fn_frac) > _RATE_TOL_FRAC:
                errors.append(
                    f"Recomputed l2_baseline_fn_rate from high_risk_fn_details ({float(recomputed_details):.8f}) "
                    f"!= reported ({float(reported_fn_frac):.8f})."
                )

    return errors
