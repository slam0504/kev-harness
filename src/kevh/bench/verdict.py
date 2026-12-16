"""Phase 1 Go / No-Go / Trigger-LoRA verdict engine backed by config/thresholds.json."""

from __future__ import annotations

from decimal import Decimal
from fractions import Fraction
import hashlib
import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

from kevh import overlay, registry
from kevh.bench.ece import exact_ece_fraction_from_bins
from kevh.l2.verifier import verify_l2_report_dict

REQUIRED_MODELS: tuple[str, ...] = ("kev-0.8b", "kev-4b", "laya-multilingual")
SINGLE_MODEL_ALLOWED: tuple[str, ...] = ("kev-4b",)
VALID_VERDICTS: frozenset[str] = frozenset({"GO", "NO-GO", "TRIGGER_LORA"})
SINGLE_MODEL_VERDICTS: frozenset[str] = frozenset({"GO", "NO-GO"})

# Contract 1: immutable canonical thresholds locked against relaxation
CANONICAL_THRESHOLDS: dict[str, Any] = {
    "ece_max": 0.05,
    "abstain_rate_max": 0.35,
    "abstain_threshold_range": [0.75, 0.85],
}
_CANONICAL_ECE_MAX = Fraction(1, 20)
_CANONICAL_ABSTAIN_MAX = Fraction(7, 20)
_CANONICAL_TAU_LO = Fraction(3, 4)
_CANONICAL_TAU_HI = Fraction(17, 20)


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


def _is_non_negative_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_finite_metric(value: Any) -> bool:
    if isinstance(value, bool) or value is None:
        return False
    if isinstance(value, Fraction):
        return True
    if isinstance(value, Decimal):
        return value.is_finite()
    if isinstance(value, (int, float)):
        return math.isfinite(float(value))
    return False


def _find_operating_point(entry: Mapping[str, Any]) -> Mapping[str, Any] | None:
    curve = entry.get("abstain_curve")
    op_tau_raw = entry.get("operating_threshold")
    if (
        not isinstance(curve, Sequence)
        or isinstance(curve, (str, bytes))
        or not curve
        or not _is_finite_metric(op_tau_raw)
    ):
        return None
    op_tau = float(op_tau_raw)
    for pt in curve:
        if not isinstance(pt, Mapping):
            continue
        pt_tau_raw = pt.get("threshold")
        if _is_finite_metric(pt_tau_raw) and abs(float(pt_tau_raw) - op_tau) <= 1e-9:
            return pt
    return None


def _resolve_model_abstain_fraction(entry: Mapping[str, Any]) -> Fraction:
    raw_abstain = entry["abstain_rate"]
    if isinstance(raw_abstain, Fraction):
        return raw_abstain
    op_pt = _find_operating_point(entry)
    if op_pt is not None:
        abstained_cnt = op_pt.get("abstained_count")
        if _is_non_negative_int(abstained_cnt):
            abstained_i = int(abstained_cnt)
            total_cnt = op_pt.get("total_count")
            if _is_non_negative_int(total_cnt) and int(total_cnt) > 0:
                if abstained_i <= int(total_cnt):
                    return Fraction(abstained_i, int(total_cnt))
            else:
                covered_cnt = op_pt.get("covered_count")
                if _is_non_negative_int(covered_cnt):
                    total_i = abstained_i + int(covered_cnt)
                    if total_i > 0:
                        return Fraction(abstained_i, total_i)
                sample_cnt = entry.get("sample_count")
                if (
                    _is_non_negative_int(sample_cnt)
                    and int(sample_cnt) > 0
                    and abstained_i <= int(sample_cnt)
                ):
                    return Fraction(abstained_i, int(sample_cnt))
    top_abstained = entry.get("abstained_count")
    top_total = entry.get("total_samples", entry.get("total_count", entry.get("sample_count")))
    if (
        _is_non_negative_int(top_abstained)
        and _is_non_negative_int(top_total)
        and int(top_total) > 0
        and int(top_abstained) <= int(top_total)
    ):
        return Fraction(int(top_abstained), int(top_total))
    return _to_fraction(_coerce_metric(raw_abstain))


def _resolve_model_fn_fraction(entry: Mapping[str, Any]) -> Fraction:
    raw_fn = entry["false_negative_rate"]
    if isinstance(raw_fn, Fraction):
        return raw_fn
    op_pt = _find_operating_point(entry)
    if op_pt is not None:
        fn_cnt = (
            op_pt.get("fn_count")
            if "fn_count" in op_pt
            else op_pt.get("false_negative_count")
        )
        hrp_cnt = op_pt.get("high_risk_positive_count")
        if _is_non_negative_int(fn_cnt) and _is_non_negative_int(hrp_cnt):
            fn_i = int(fn_cnt)
            hrp_i = int(hrp_cnt)
            if hrp_i == 0 and fn_i == 0:
                return Fraction(0)
            if hrp_i > 0 and fn_i <= hrp_i:
                return Fraction(fn_i, hrp_i)
    top_fn = (
        entry.get("fn_count")
        if "fn_count" in entry
        else entry.get("false_negative_count")
    )
    top_hrp = entry.get("high_risk_positive_count")
    if _is_non_negative_int(top_fn) and _is_non_negative_int(top_hrp):
        fn_i = int(top_fn)
        hrp_i = int(top_hrp)
        if hrp_i == 0 and fn_i == 0:
            return Fraction(0)
        if hrp_i > 0 and fn_i <= hrp_i:
            return Fraction(fn_i, hrp_i)
    return _to_fraction(_coerce_metric(raw_fn))


def assert_thresholds_locked(thresholds: Mapping[str, Any]) -> None:
    """Enforce Contract 1: thresholds must match canonical immutable config/thresholds.json values."""
    if not isinstance(thresholds, Mapping):
        raise ValueError("thresholds must be a mapping.")
    required_keys = {"ece_max", "abstain_rate_max", "abstain_threshold_range"}
    missing = required_keys - set(thresholds.keys())
    if missing:
        raise ValueError(f"thresholds missing required keys: {sorted(missing)}")

    raw_ece = thresholds["ece_max"]
    raw_abs = thresholds["abstain_rate_max"]
    raw_range = thresholds["abstain_threshold_range"]
    if isinstance(raw_ece, bool) or not isinstance(raw_ece, (int, float, Decimal, Fraction)):
        raise ValueError(f"Invalid ece_max threshold: {raw_ece!r}")
    if isinstance(raw_abs, bool) or not isinstance(raw_abs, (int, float, Decimal, Fraction)):
        raise ValueError(f"Invalid abstain_rate_max threshold: {raw_abs!r}")
    if (
        not isinstance(raw_range, Sequence)
        or isinstance(raw_range, (str, bytes))
        or len(raw_range) != 2
    ):
        raise ValueError(f"Invalid abstain_threshold_range: {raw_range!r}")

    if _to_fraction(raw_ece) != _CANONICAL_ECE_MAX:
        raise ValueError(
            f"Threshold lock violation (Contract 1): ece_max must equal 0.05, got {raw_ece!r}."
        )
    if _to_fraction(raw_abs) != _CANONICAL_ABSTAIN_MAX:
        raise ValueError(
            f"Threshold lock violation (Contract 1): abstain_rate_max must equal 0.35, got {raw_abs!r}."
        )
    lo_val, hi_val = raw_range[0], raw_range[1]
    if (
        isinstance(lo_val, bool)
        or isinstance(hi_val, bool)
        or _to_fraction(lo_val) != _CANONICAL_TAU_LO
        or _to_fraction(hi_val) != _CANONICAL_TAU_HI
    ):
        raise ValueError(
            "Threshold lock violation (Contract 1): abstain_threshold_range must equal [0.75, 0.85], "
            f"got {list(raw_range)!r}."
        )


def _display_relative_path(target: Path, repo_root: Path | None) -> str:
    """Return a repo-relative POSIX path or basename, never leaking local absolute user paths."""
    resolved = target.resolve()
    roots_to_try: list[Path] = []
    if repo_root is not None:
        roots_to_try.append(Path(repo_root).resolve())
    try:
        roots_to_try.append(registry.find_repo_root().resolve())
    except FileNotFoundError:
        pass
    for root in roots_to_try:
        if resolved.is_relative_to(root):
            return resolved.relative_to(root).as_posix()
    return target.name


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


def _count_nonempty_jsonl_lines(path: Path) -> int:
    return sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.strip())


def _resolve_candidate_path(path: Path | str, root_path: Path) -> Path:
    cand = Path(path)
    if cand.is_absolute():
        return cand
    direct = root_path / cand
    if direct.is_file():
        return direct
    raw = cand.as_posix()
    if not raw.startswith(("~", "/", "\\")) and ".." not in cand.parts:
        try:
            resolved = overlay.resolve_data_path(cand, repo_root=root_path)
            if resolved.is_file():
                return resolved
        except ValueError:
            pass
    if cand.is_file():
        return cand
    return direct


def _resolve_golden_dataset(
    root_path: Path,
    golden_path: Path | str | None,
) -> tuple[int, str | None]:
    """Resolve expected sample count and SHA-256 from an explicit golden file or repo defaults.

    Fails closed: raises `FileNotFoundError` if no dataset file exists, or `ValueError` if
    the resolved dataset contains no non-empty JSONL lines.
    """
    if golden_path is not None:
        golden_file = _resolve_candidate_path(golden_path, root_path)
        if not golden_file.is_file():
            raise FileNotFoundError(f"Golden dataset not found: {golden_file.name}")
        line_count = _count_nonempty_jsonl_lines(golden_file)
        if line_count <= 0:
            raise ValueError(
                f"Golden dataset contains no non-empty JSONL lines: {golden_file.name}"
            )
        return line_count, hashlib.sha256(golden_file.read_bytes()).hexdigest()

    for rel_str in ("data/golden/all.jsonl", "data/public/all.jsonl"):
        candidate_golden = overlay.resolve_data_path(rel_str, repo_root=root_path)
        if candidate_golden.is_file():
            line_count = _count_nonempty_jsonl_lines(candidate_golden)
            if line_count <= 0:
                raise ValueError(
                    f"Golden dataset contains no non-empty JSONL lines: {rel_str}"
                )
            return line_count, hashlib.sha256(candidate_golden.read_bytes()).hexdigest()

    raise FileNotFoundError(
        "Cannot resolve expected_n for empirical L2 baseline verification: "
        "neither data/golden/all.jsonl nor data/public/all.jsonl exists "
        "(provide expected_n or golden_path explicitly)."
    )


def probe_l2_baseline(
    repo_root: Path | str | None = None,
    *,
    l2_report_path: Path | str | None = None,
    require_empirical: bool = False,
    expected_n: int | None = None,
    golden_path: Path | str | None = None,
) -> dict[str, Any]:
    """Load empirical L2 baseline report (fail-loud) or audit `@spike06/data/baseline.json` (legacy A4).

    - When `l2_report_path` is provided or `require_empirical=True`: loads and validates the
      empirical L2 baseline report against Contract 3 (`kevh.l2.verifier.verify_l2_report_dict`).
      When `expected_n` is `None`, dynamically resolves the expected sample count from `golden_path`
      (if provided) or the first existing default dataset at `repo_root / "data/golden/all.jsonl"`
      or `repo_root / "data/public/all.jsonl"`, failing closed if missing (`FileNotFoundError`)
      or empty (`ValueError`).
      Raises `FileNotFoundError` if missing, or `ValueError` on corrupted JSON, null/out-of-range
      `l2_baseline_fn_rate`, failed `secret_scan_passed`, empty/invalid `n`, `n != expected_n`,
      or any Contract 3 error.
    - When neither is specified (legacy Phase 1 3-model default): audits `@spike06/data/baseline.json`
      (returning `SOURCE_UNAVAILABLE` when `spike06` is absent in public mode) and honestly
      returns `l2_baseline_fn_rate = None` when parametric/unverified.
    """
    if l2_report_path is not None or require_empirical:
        if expected_n is not None and (
            isinstance(expected_n, bool) or not isinstance(expected_n, int) or expected_n <= 0
        ):
            raise ValueError(
                f"expected_n must be a positive integer when provided, got {expected_n!r}."
            )
        root_path = (
            Path(repo_root).resolve() if repo_root is not None else registry.find_repo_root()
        )
        if l2_report_path is None:
            report_file = overlay.resolve_data_path(
                "reports/l2-baseline-benchmark.json", repo_root=root_path
            )
        else:
            report_file = _resolve_candidate_path(l2_report_path, root_path)

        if not report_file.is_file():
            raise FileNotFoundError(
                f"Empirical L2 baseline report not found: {report_file.name}"
            )

        expected_input_sha256: str | None = None
        if golden_path is not None:
            golden_count, expected_input_sha256 = _resolve_golden_dataset(root_path, golden_path)
            if expected_n is not None and expected_n != golden_count:
                raise ValueError(
                    f"expected_n ({expected_n}) does not match golden dataset row count ({golden_count})."
                )
            resolved_expected_n = golden_count
        else:
            try:
                golden_count, expected_input_sha256 = _resolve_golden_dataset(root_path, None)
            except FileNotFoundError:
                if expected_n is None:
                    raise
                resolved_expected_n = expected_n
            else:
                if expected_n is not None and expected_n != golden_count:
                    raise ValueError(
                        f"expected_n ({expected_n}) does not match golden dataset row count ({golden_count})."
                    )
                resolved_expected_n = golden_count

        raw_text = report_file.read_text(encoding="utf-8")
        try:
            payload = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"Corrupted JSON in L2 baseline report {report_file.name}: {exc}"
            ) from exc
        if not isinstance(payload, Mapping):
            raise ValueError(
                f"L2 baseline report {report_file.name} root must be a JSON object."
            )

        errors = verify_l2_report_dict(
            payload,
            expected_n=resolved_expected_n,
            expected_input_sha256=expected_input_sha256,
            raw_text=raw_text,
        )
        if errors:
            raise ValueError(
                f"Empirical L2 baseline report failed Contract 3 verification ({len(errors)} error(s)): "
                f"{'; '.join(errors)}"
            )

        raw_fn = payload.get("l2_baseline_fn_rate")
        if (
            raw_fn is None
            or isinstance(raw_fn, bool)
            or not isinstance(raw_fn, (int, float))
            or not math.isfinite(float(raw_fn))
            or not (0.0 <= float(raw_fn) <= 1.0)
        ):
            raise ValueError(
                f"Empirical L2 baseline report has invalid l2_baseline_fn_rate: {raw_fn!r}"
            )

        exact_fn_rate = float(raw_fn)
        display_path = _display_relative_path(report_file, root_path)
        input_sha256 = str(payload["input_sha256"])
        executor = str(payload["executor"])
        sample_n = int(payload["n"])
        return {
            "assumption_id": "A4",
            "source_ref": display_path,
            "source_path": display_path,
            "input_sha256": input_sha256,
            "executor": executor,
            "n": sample_n,
            "secret_scan_passed": True,
            "assumptions_status": "VERIFIED_EMPIRICAL_GOLDEN_L2",
            "empirical_golden_l2_available": True,
            "l2_baseline_fn_rate": exact_fn_rate,
            "note": (
                f"假設 A4 實測基準：已載入並通過契約 3 驗證之實測 L2 基準報告（{display_path}，"
                f"executor={executor}，n={sample_n}，input_sha256={input_sha256[:12]}...，"
                f"secret_scan_passed=true），l2_baseline_fn_rate={exact_fn_rate}。"
            ),
        }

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
                if isinstance(raw_fn, (int, float)) and not isinstance(raw_fn, bool):
                    l2_baseline_fn_rate = float(raw_fn)
                    verified_empirical = True
    except (KeyError, OSError, ValueError, json.JSONDecodeError):
        assumptions_status = "SOURCE_UNAVAILABLE"

    if assumptions_status == "SOURCE_UNAVAILABLE":
        note = (
            "假設 A4 揭露：@spike06/data/baseline.json 目前為 SOURCE_UNAVAILABLE"
            "（未設定 spike06 別名或基準檔無法取得），故 l2_baseline_fn_rate 誠實記錄為 null；"
            "依硬門檻誠實原則，缺乏實測 L2 FN 基準時不得裁決 GO，"
            "最高僅能裁決 NO-GO（INCOMPLETE_L2_BASELINE）或 TRIGGER_LORA。"
        )
    elif verified_empirical and l2_baseline_fn_rate is not None:
        note = (
            f"假設 A4 實測基準：已載入 @spike06/data/baseline.json"
            f"（assumptions_status={assumptions_status}），"
            f"l2_baseline_fn_rate={l2_baseline_fn_rate}。"
        )
    else:
        note = (
            "假設 A4 揭露：經查證 @spike06/data/baseline.json 之 assumptions_status 為 "
            f"{assumptions_status}（參數化假設模型，非黃金集實測 L2 偽陰性基準），"
            "故 l2_baseline_fn_rate 誠實記錄為 null；依硬門檻誠實原則，缺乏實測 L2 FN 基準時"
            "不得裁決 GO，最高僅能裁決 NO-GO（INCOMPLETE_L2_BASELINE）或 TRIGGER_LORA。"
        )

    return {
        "assumption_id": "A4",
        "source_ref": source_ref,
        "assumptions_status": assumptions_status,
        "empirical_golden_l2_available": verified_empirical,
        "l2_baseline_fn_rate": l2_baseline_fn_rate,
        "note": note,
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


def evaluate_single_model_verdict(
    *,
    ece_calibrated: float | Decimal | Fraction,
    abstain_rate: float | Decimal | Fraction,
    false_negative_rate: float | Decimal | Fraction,
    l2_baseline_fn_rate: float | Decimal | Fraction | None,
    thresholds: Mapping[str, Any] | None = None,
    operating_threshold: float | Decimal | Fraction | None = None,
    abstained_count: int | None = None,
    total_samples: int | None = None,
    false_negative_count: int | None = None,
    high_risk_positive_count: int | None = None,
) -> dict[str, Any]:
    """Evaluate Contract 5 verdict for a single post-LoRA model retest (strictly GO or NO-GO).

    Necessary and sufficient conditions for GO (all exact Fraction comparisons):
      1. Locked config/thresholds.json (ece_max=0.05, abstain_rate_max=0.35, range=[0.75, 0.85])
      2. ece_calibrated <= 0.05
      3. abstain_rate <= 0.35 (and operating_threshold within [0.75, 0.85] when supplied)
      4. l2_baseline_fn_rate is not None AND false_negative_rate <= l2_baseline_fn_rate

    When exact integer counts (`abstained_count`/`total_samples` or
    `false_negative_count`/`high_risk_positive_count`) are supplied, exact `Fraction`
    ratios are constructed from those counts to avoid float-rounding boundary drift.
    Any failing gate yields NO-GO (never TRIGGER_LORA, since conditional LoRA has already run).
    """
    active_thresholds = (
        registry.load_thresholds() if thresholds is None else thresholds
    )
    assert_thresholds_locked(active_thresholds)

    if (abstained_count is None) != (total_samples is None):
        raise ValueError("abstained_count and total_samples must be provided together.")
    if abstained_count is not None and total_samples is not None:
        if (
            not _is_non_negative_int(abstained_count)
            or not _is_non_negative_int(total_samples)
            or int(total_samples) <= 0
            or int(abstained_count) > int(total_samples)
        ):
            raise ValueError(
                f"Invalid abstain counts: abstained_count={abstained_count!r}, "
                f"total_samples={total_samples!r}."
            )
        exact_abstain = Fraction(int(abstained_count), int(total_samples))
    else:
        exact_abstain = _to_fraction(abstain_rate)

    if (false_negative_count is None) != (high_risk_positive_count is None):
        raise ValueError(
            "false_negative_count and high_risk_positive_count must be provided together."
        )
    if false_negative_count is not None and high_risk_positive_count is not None:
        if (
            not _is_non_negative_int(false_negative_count)
            or not _is_non_negative_int(high_risk_positive_count)
            or int(false_negative_count) > int(high_risk_positive_count)
        ):
            raise ValueError(
                f"Invalid FN counts: false_negative_count={false_negative_count!r}, "
                f"high_risk_positive_count={high_risk_positive_count!r}."
            )
        exact_fn = (
            Fraction(int(false_negative_count), int(high_risk_positive_count))
            if int(high_risk_positive_count) > 0
            else Fraction(0)
        )
    else:
        exact_fn = _to_fraction(false_negative_rate)

    ece_max_frac = _to_fraction(active_thresholds["ece_max"])
    abstain_max_frac = _to_fraction(active_thresholds["abstain_rate_max"])
    tau_lo_frac = _to_fraction(active_thresholds["abstain_threshold_range"][0])
    tau_hi_frac = _to_fraction(active_thresholds["abstain_threshold_range"][1])

    ece_ok = _to_fraction(ece_calibrated) <= ece_max_frac
    op_tau_ok = (
        True
        if operating_threshold is None
        else (tau_lo_frac <= _to_fraction(operating_threshold) <= tau_hi_frac)
    )
    abstain_ok = exact_abstain <= abstain_max_frac
    l2_present = l2_baseline_fn_rate is not None
    fn_ok = l2_present and exact_fn <= _to_fraction(l2_baseline_fn_rate)

    reasons: list[str] = []
    if not ece_ok:
        reasons.append("ECE_EXCEEDED")
    if not op_tau_ok:
        reasons.append("OPERATING_THRESHOLD_OUT_OF_RANGE")
    if not abstain_ok:
        reasons.append("ABSTAIN_RATE_EXCEEDED")
    if not l2_present:
        reasons.append("INCOMPLETE_L2_BASELINE")
    elif not fn_ok:
        reasons.append("FN_RATE_EXCEEDED")

    if not reasons:
        verdict = "GO"
        primary_reason = "ALL_GATES_PASSED"
    else:
        verdict = "NO-GO"
        primary_reason = reasons[0]

    return {
        "verdict": verdict,
        "reason": primary_reason,
        "reasons": reasons,
        "gates": {
            "ece_ok": ece_ok,
            "operating_threshold_ok": op_tau_ok,
            "abstain_ok": abstain_ok,
            "l2_baseline_present": l2_present,
            "fn_ok": fn_ok,
        },
    }


def evaluate_overall_verdict(
    model_entries: Sequence[Mapping[str, Any]],
    thresholds: Mapping[str, Any],
    *,
    required_models: Sequence[str] | None = None,
    single_model_mode: bool = False,
) -> dict[str, Any]:
    """Compute top-level verdict across evaluated models (3-model default or single-model LoRA mode).

    Rules (3-model default):
      - Any model GO -> overall GO (QUALIFYING_MODEL_FOUND)
      - All models TRIGGER_LORA (no model meets ECE <= ece_max) -> TRIGGER_LORA (ALL_MODELS_EXCEED_ECE)
      - Otherwise (>=1 model meets ECE <= ece_max, but none GO) -> NO-GO with explicit primary reason

    Rules (`single_model_mode=True`):
      - Delegates strictly to `evaluate_single_model_verdict` -> verdict is strictly GO or NO-GO.
    """
    if not model_entries:
        raise ValueError("Cannot evaluate overall verdict with zero models.")

    names_present = [str(entry.get("model") or entry.get("name")) for entry in model_entries]
    if required_models is not None:
        missing = [m for m in required_models if m not in names_present]
        if missing:
            raise ValueError(f"Missing required model(s) for verdict evaluation: {missing!r}")

    if single_model_mode:
        if len(model_entries) != 1:
            raise ValueError(
                f"Single-model verdict requires exactly 1 model entry, got {len(model_entries)}."
            )
        entry = model_entries[0]
        name = str(entry.get("model") or entry.get("name"))
        l2_raw = entry.get("l2_baseline_fn_rate")
        op_tau_raw = entry.get("operating_threshold")
        res = evaluate_single_model_verdict(
            ece_calibrated=_resolve_model_ece_fraction(entry),
            abstain_rate=_resolve_model_abstain_fraction(entry),
            false_negative_rate=_resolve_model_fn_fraction(entry),
            l2_baseline_fn_rate=None if l2_raw is None else _coerce_metric(l2_raw),
            thresholds=thresholds,
            operating_threshold=None if op_tau_raw is None else _coerce_metric(op_tau_raw),
        )
        return {
            "verdict": res["verdict"],
            "reason": res["reason"],
            "reasons": list(res["reasons"]),
            "qualifying_models": [name] if res["verdict"] == "GO" else [],
            "per_model": {name: res},
        }

    per_model: dict[str, dict[str, Any]] = {}
    for entry in model_entries:
        name = str(entry.get("model") or entry.get("name"))
        l2_raw = entry.get("l2_baseline_fn_rate")
        res = evaluate_model_verdict(
            ece_calibrated=_resolve_model_ece_fraction(entry),
            abstain_rate=_resolve_model_abstain_fraction(entry),
            false_negative_rate=_resolve_model_fn_fraction(entry),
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
