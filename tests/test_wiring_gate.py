"""Tests for M10 conditional review-pr.md Shadow Mode wiring gate and contract."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
from typing import Any
import uuid

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS_DIR = _REPO_ROOT / "scripts"
_SRC_DIR = _REPO_ROOT / "src"
for _p in (str(_SCRIPTS_DIR), str(_SRC_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from kevh import overlay, registry, secrets as kevh_secrets  # noqa: E402
from kevh.clients import kev_client as kev_client_module  # noqa: E402
from kevh.clients.kev_client import KevClient  # noqa: E402
from kevh.shadow import ShadowLogger, SlidingWindowAnomalyDetector  # noqa: E402
from spec_checks import _common  # noqa: E402

gas_review_pr: Any = None


@pytest.fixture(autouse=True)
def _private_overlay_for_wiring_gate(
    request: pytest.FixtureRequest,
    repo_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Load private gas_review_pr module dynamically under active private overlay mode."""
    global gas_review_pr
    if "public_mode" in request.node.name:
        monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", "")
        gas_review_pr = None
        return

    if not overlay.is_private_mode(repo_root):
        pytest.skip(
            "private-only: wiring gate regression tests require active private overlay "
            "(--private-overlay or KEVH_ENABLE_PRIVATE_TESTS=1)."
        )

    try:
        gas_review_pr = _common.load_spec_module("gas-review-pr", repo_root=repo_root)
    except LookupError:
        pytest.skip("private-only: gas-review-pr checker is not present in active overlay.")
    try:
        review_pr_path = _resolve_real_review_pr(repo_root)
    except KeyError:
        pytest.skip("private-only: ai-harness root alias is not configured.")
    if not review_pr_path.is_file():
        pytest.skip("private-only: review-pr.md is not present.")


def test_wiring_gate_module_blocked_in_public_mode(repo_root: Path) -> None:
    with pytest.raises(LookupError, match="private-only"):
        _common.load_spec_module("gas-review-pr", repo_root=repo_root)


@pytest.fixture()
def scratch_dir(repo_root: Path) -> Path:
    base = repo_root / ".scratch" / f"test-wiring-gate-{uuid.uuid4().hex[:8]}"
    base.mkdir(parents=True, exist_ok=True)
    try:
        yield base
    finally:
        shutil.rmtree(base, ignore_errors=True)


def _valid_synthetic_report() -> dict[str, Any]:
    return {
        "report_mode": "single_model",
        "model": "kev-4b",
        "verdict": "GO",
        "verdict_reason": "ALL_GATES_PASSED",
        "ece_calibrated": 0.045,
        "abstain_rate": 0.30,
        "fn_rate": 0.03,
        "l2_baseline_fn_rate": 0.3389,
        "thresholds_used": {
            "ece_max": 0.05,
            "abstain_rate_max": 0.35,
            "abstain_threshold_range": [0.75, 0.85],
        },
        "models": {
            "kev-4b": {
                "verdict": "GO",
                "verdict_reason": "ALL_GATES_PASSED",
                "temperature": 1.14605,
            }
        },
    }


def _resolve_real_review_pr(repo_root: Path) -> Path:
    ai_harness_root = registry.resolve_root("ai-harness", repo_root=repo_root)
    return (ai_harness_root / "skills" / "review-pr.md").resolve()


def test_real_benchmark_and_review_pr_pass_wiring_gate(repo_root: Path) -> None:
    benchmark_path = overlay.resolve_data_path("reports/phase1-lora-benchmark.json", repo_root=repo_root)
    review_pr_path = _resolve_real_review_pr(repo_root)

    res = gas_review_pr.verify_wiring_gate(
        benchmark_path=benchmark_path,
        review_pr_path=review_pr_path,
        repo_root=repo_root,
    )
    assert res["ok"] is True, res["errors"]
    assert res["allowed"] is True
    assert res["benchmark_ok"] is True
    assert res["shadow_section_ok"] is True
    assert res["errors"] == []


@pytest.mark.parametrize(
    ("case_name", "overrides", "expected_fragment"),
    [
        ("verdict_no_go", {"verdict": "NO-GO"}, "NO-GO"),
        ("verdict_trigger_lora", {"verdict": "TRIGGER_LORA"}, "TRIGGER_LORA"),
        ("bad_verdict_reason", {"verdict_reason": "ECE_EXCEEDED"}, "ALL_GATES_PASSED"),
        ("bad_report_mode", {"report_mode": "multi_model"}, "single_model"),
        ("null_l2_baseline", {"l2_baseline_fn_rate": None}, "l2_baseline_fn_rate"),
        ("ece_over_threshold", {"ece_calibrated": 0.051}, "ece_calibrated"),
        ("abstain_over_threshold", {"abstain_rate": 0.351}, "abstain_rate"),
        (
            "fn_over_l2_baseline",
            {"fn_rate": 0.35, "l2_baseline_fn_rate": 0.3389},
            "fn_rate",
        ),
        (
            "relaxed_thresholds_used",
            {
                "thresholds_used": {
                    "ece_max": 0.08,
                    "abstain_rate_max": 0.35,
                    "abstain_threshold_range": [0.75, 0.85],
                }
            },
            "thresholds_used",
        ),
    ],
)
def test_wiring_gate_rejects_invalid_benchmark_reports(
    repo_root: Path,
    scratch_dir: Path,
    case_name: str,
    overrides: dict[str, Any],
    expected_fragment: str,
) -> None:
    report = _valid_synthetic_report()
    report.update(overrides)
    bad_report_path = scratch_dir / f"{case_name}.json"
    bad_report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    res = gas_review_pr.verify_wiring_gate(
        benchmark_path=bad_report_path,
        review_pr_path=_resolve_real_review_pr(repo_root),
        repo_root=repo_root,
    )
    assert res["ok"] is False
    assert res["allowed"] is False
    assert res["benchmark_ok"] is False
    assert any(expected_fragment in err for err in res["errors"]), res["errors"]


def test_wiring_gate_rejects_missing_or_corrupt_benchmark_file(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    missing_path = scratch_dir / "does-not-exist.json"
    res_missing = gas_review_pr.verify_wiring_gate(
        benchmark_path=missing_path,
        review_pr_path=_resolve_real_review_pr(repo_root),
        repo_root=repo_root,
    )
    assert res_missing["ok"] is False
    assert res_missing["allowed"] is False
    assert res_missing["benchmark_ok"] is False
    assert any("not found" in err for err in res_missing["errors"])

    corrupt_path = scratch_dir / "corrupt.json"
    corrupt_path.write_text("{not valid json", encoding="utf-8")
    res_corrupt = gas_review_pr.verify_wiring_gate(
        benchmark_path=corrupt_path,
        review_pr_path=_resolve_real_review_pr(repo_root),
        repo_root=repo_root,
    )
    assert res_corrupt["ok"] is False
    assert res_corrupt["allowed"] is False
    assert res_corrupt["benchmark_ok"] is False
    assert any("invalid benchmark JSON" in err for err in res_corrupt["errors"])


@pytest.mark.parametrize(
    ("case_name", "raw_json"),
    [
        ("json_null", "null"),
        ("json_array", "[]"),
        ("json_number", "123"),
        ("json_string_go", '"GO"'),
        ("json_bool_true", "true"),
        ("json_empty_object", "{}"),
    ],
)
def test_wiring_gate_rejects_null_non_object_and_empty_json_roots(
    repo_root: Path,
    scratch_dir: Path,
    case_name: str,
    raw_json: str,
) -> None:
    bad_path = scratch_dir / f"{case_name}.json"
    bad_path.write_text(raw_json, encoding="utf-8")

    res = gas_review_pr.verify_wiring_gate(
        benchmark_path=bad_path,
        review_pr_path=_resolve_real_review_pr(repo_root),
        repo_root=repo_root,
    )
    assert res["ok"] is False
    assert res["allowed"] is False
    assert res["benchmark_ok"] is False
    assert len(res["errors"]) > 0


def test_real_review_pr_is_pure_append_after_line_222_and_secret_clean(
    repo_root: Path,
) -> None:
    ai_harness_root = registry.resolve_root("ai-harness", repo_root=repo_root)
    review_pr_path = (ai_harness_root / "skills" / "review-pr.md").resolve()

    # 1. Shadow Mode contract check
    shadow_res = gas_review_pr.verify_review_pr_shadow_section(
        review_pr_path=review_pr_path,
        repo_root=repo_root,
    )
    assert shadow_res["ok"] is True, shadow_res["errors"]
    assert shadow_res["section_start_line"] == 224
    assert shadow_res["section_end_line"] == 235

    # 2. Secret scan check using official allowlist
    allowlist = kevh_secrets.load_url_allowlist(
        repo_root / "config" / "secret_url_allowlist.json"
    )
    scan_report = kevh_secrets.scan_directory_report(
        review_pr_path,
        patterns_path=repo_root / "config" / "secret_patterns.txt",
        url_allowlist=allowlist,
    )
    assert scan_report["ok"] is True, scan_report["findings"]
    assert scan_report["findings"] == []

    # 3. Byte-for-byte prefix check against git HEAD:skills/review-pr.md (lines 1-222 unchanged)
    proc = subprocess.run(
        ["git", "-C", str(ai_harness_root), "show", "HEAD:skills/review-pr.md"],
        capture_output=True,
        text=True,
        check=True,
    )
    head_text = proc.stdout
    head_lines = head_text.splitlines()
    assert len(head_lines) == 222

    current_text = review_pr_path.read_text(encoding="utf-8")
    current_lines = current_text.splitlines()
    assert len(current_lines) > 222
    assert current_text.startswith(head_text)
    assert current_lines[:222] == head_lines


@pytest.mark.parametrize(
    ("case_name", "old_str", "new_str", "expected_fragment"),
    [
        (
            "shadow_only_false",
            "shadow_only: true",
            "shadow_only: false",
            "shadow_only: false",
        ),
        (
            "enables_l1_traffic_true",
            "enables_l1_traffic: false",
            "enables_l1_traffic: true",
            "enables_l1_traffic: true",
        ),
        (
            "decision_applied_true",
            "decision_applied: false",
            "decision_applied: true",
            "decision_applied: true",
        ),
        (
            "finding_c_permitted_true",
            "finding_c_permitted: false",
            "finding_c_permitted: true",
            "finding_c_permitted: true",
        ),
        (
            "permissive_finding_c_text",
            "嚴禁輸出 Finding `C`",
            "允許對 draft 輸出 Finding `C`",
            "Finding C",
        ),
        (
            "missing_global_rollback_switch",
            "KEVH_L1_ENABLED=0",
            "KEVH_L1_DISABLED",
            "KEVH_L1_ENABLED=0",
        ),
        (
            "missing_node_rollback_switch",
            "KEVH_NODE_<ID>_MODE=l2_only",
            "KEVH_NODE_OVERRIDE",
            "KEVH_NODE_<ID>_MODE=l2_only",
        ),
        (
            "missing_allowed_node_gas09",
            "`GAS-09`",
            "`GAS-XX`",
            "GAS-09",
        ),
        (
            "missing_redline_guard",
            "redline.assert_l1()",
            "noop_guard()",
            "redline.assert_l1()",
        ),
        (
            "missing_l2_exclusion_ah10",
            "`AH-10`",
            "`AH-XX`",
            "AH-10",
        ),
        (
            "missing_run_shadow_comparison",
            "run_shadow_comparison",
            "run_noop_shadow",
            "run_shadow_comparison",
        ),
        (
            "missing_shadow_logger",
            "ShadowLogger",
            "NoopLogger",
            "ShadowLogger",
        ),
        (
            "missing_anomaly_detector",
            "SlidingWindowAnomalyDetector",
            "NoopDetector",
            "SlidingWindowAnomalyDetector",
        ),
        (
            "missing_verify_wiring_gate",
            "verify_wiring_gate",
            "skip_wiring_gate",
            "verify_wiring_gate",
        ),
        (
            "missing_serve_kev_script",
            "serve_kev.sh",
            "serve_noop.sh",
            "serve_kev.sh",
        ),
        (
            "missing_failure_isolation",
            "失敗隔離（fail-open to L2）",
            "同步阻斷模式",
            "fail-open",
        ),
        (
            "missing_build_kev_shadow_predictor",
            "build_kev_shadow_predictor",
            "raw_kev_adapter",
            "build_kev_shadow_predictor",
        ),
        (
            "missing_dispatch_review_pr_shadow",
            "dispatch_review_pr_shadow",
            "sync_dispatch_shadow",
            "dispatch_review_pr_shadow",
        ),
        (
            "missing_one_question_per_request",
            "one_question_per_request=True",
            "packed_questions=True",
            "one_question_per_request=True",
        ),
        (
            "missing_background_true",
            "background=True",
            "blocking_sync=True",
            "background=True",
        ),
        (
            "missing_timeout_seconds",
            "timeout_seconds",
            "no_deadline",
            "timeout_seconds",
        ),
    ],
)
def test_tampered_review_pr_shadow_section_is_rejected(
    repo_root: Path,
    scratch_dir: Path,
    case_name: str,
    old_str: str,
    new_str: str,
    expected_fragment: str,
) -> None:
    real_text = _resolve_real_review_pr(repo_root).read_text(encoding="utf-8")
    assert old_str in real_text
    tampered_path = scratch_dir / f"review-pr-{case_name}.md"
    tampered_path.write_text(real_text.replace(old_str, new_str), encoding="utf-8")

    sec_res = gas_review_pr.verify_review_pr_shadow_section(
        review_pr_path=tampered_path,
        repo_root=repo_root,
    )
    assert sec_res["ok"] is False
    assert any(expected_fragment in err for err in sec_res["errors"]), sec_res["errors"]

    gate_res = gas_review_pr.verify_wiring_gate(
        benchmark_path=overlay.resolve_data_path("reports/phase1-lora-benchmark.json", repo_root=repo_root),
        review_pr_path=tampered_path,
        repo_root=repo_root,
    )
    assert gate_res["ok"] is False
    assert gate_res["allowed"] is False
    assert gate_res["shadow_section_ok"] is False


def test_tampered_review_pr_with_local_abs_path_or_missing_section_is_rejected(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    real_text = _resolve_real_review_pr(repo_root).read_text(encoding="utf-8")
    synthetic_abs_path = "/" + "Users/alice/playground/ai-harness"
    abs_path_file = scratch_dir / "review-pr-abs-path.md"
    abs_path_file.write_text(
        real_text + f"\n- 違規本機路徑：`{synthetic_abs_path}`\n",
        encoding="utf-8",
    )
    res_abs = gas_review_pr.verify_review_pr_shadow_section(
        review_pr_path=abs_path_file,
        repo_root=repo_root,
    )
    assert res_abs["ok"] is False
    assert any("SEC004" in err or "absolute" in err.lower() for err in res_abs["errors"])

    # Original HEAD without Shadow Mode section must fail shadow section verification
    no_shadow_file = scratch_dir / "review-pr-no-shadow.md"
    no_shadow_file.write_text(
        "\n".join(real_text.splitlines()[:222]) + "\n", encoding="utf-8"
    )
    res_missing = gas_review_pr.verify_review_pr_shadow_section(
        review_pr_path=no_shadow_file,
        repo_root=repo_root,
    )
    assert res_missing["ok"] is False
    assert any("Shadow Mode" in err for err in res_missing["errors"])


@pytest.mark.parametrize(
    ("case_name", "raw_payload"),
    [
        ("no_go", json.dumps({**_valid_synthetic_report(), "verdict": "NO-GO"})),
        ("json_null", "null"),
        ("json_array", "[]"),
        ("json_number", "123"),
        ("json_string", '"GO"'),
        ("json_bool", "true"),
    ],
)
def test_dispatch_review_pr_shadow_blocks_non_go_and_malformed_with_zero_side_effects(
    repo_root: Path,
    scratch_dir: Path,
    case_name: str,
    raw_payload: str,
) -> None:
    bad_benchmark = scratch_dir / f"bench-{case_name}.json"
    bad_benchmark.write_text(raw_payload, encoding="utf-8")

    log_path = scratch_dir / "shadow-logs" / f"{case_name}.jsonl"
    logger = ShadowLogger(
        log_path=log_path,
        patterns_path=repo_root / "config" / "secret_patterns.txt",
    )
    detector = SlidingWindowAnomalyDetector()
    l2_result = {
        "label": "B",
        "status": "draft",
        "finding_summary": "主流程既有 L2 結論",
        "details": ["keep-intact"],
    }
    l2_snapshot_before = copy.deepcopy(l2_result)
    predictor_calls = 0

    def _predictor(**kwargs: Any) -> dict[str, Any]:
        nonlocal predictor_calls
        predictor_calls += 1
        return {"pred_label": "B", "answer_confidence": 0.92}

    outcome = gas_review_pr.dispatch_review_pr_shadow(
        "AH-06",
        l2_result,
        predictor=_predictor,
        state={"step": 5, "candidate": "draft_conflict"},
        questions={"finding_class": ["A", "B", "draft_conflict"]},
        logger=logger,
        detector=detector,
        benchmark_path=bad_benchmark,
        review_pr_path=_resolve_real_review_pr(repo_root),
        repo_root=repo_root,
    )

    assert outcome["ok"] is False
    assert outcome["allowed"] is False
    assert outcome["dispatched"] is False
    assert outcome["gate_allowed"] is False
    assert outcome["handle"] is None
    assert outcome["report"] is None
    assert outcome["shadow_only"] is True
    assert outcome["enables_l1_traffic"] is False
    assert outcome["decision_applied"] is False
    assert outcome["finding_c_permitted"] is False
    assert len(outcome["errors"]) > 0
    assert predictor_calls == 0
    assert logger.written_count == 0
    assert not log_path.exists()
    assert detector.sample_count == 0
    assert l2_result == l2_snapshot_before
    assert outcome["l2_result"] is l2_result


def test_dispatch_review_pr_shadow_e2e_go_writes_sanitized_log_and_preserves_l2(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    log_path = scratch_dir / "shadow-logs" / "review-pr-e2e.jsonl"
    logger = ShadowLogger(
        log_path=log_path,
        patterns_path=repo_root / "config" / "secret_patterns.txt",
    )
    detector = SlidingWindowAnomalyDetector(window_size=10)

    l2_result = {
        "label": "draft_conflict",
        "status": "draft",
        "conflict_note": "可能衝突，待核准",
        "raw_source_code": "function _m09Internal_() { return 42; }",
    }
    l2_before = copy.deepcopy(l2_result)
    state_input = {
        "step": 5,
        "module": "m09",
        "raw_diff_excerpt": "diff --git a/m09/程式碼.js b/m09/程式碼.js",
    }
    state_before = copy.deepcopy(state_input)
    questions_input = {"finding_class": ["A", "B", "draft_conflict"]}
    questions_before = copy.deepcopy(questions_input)

    seen_calls: list[dict[str, Any]] = []

    def _predictor(*, node_id: str, state: Any, questions: Any) -> dict[str, Any]:
        seen_calls.append({"node_id": node_id, "state": state, "questions": questions})
        # Attempt to mutate copies; caller inputs must remain untouched
        if isinstance(state, dict):
            state["mutated_by_predictor"] = True
        if isinstance(questions, dict):
            questions["mutated_by_predictor"] = True
        return {
            "pred_label": "C",
            "answer_confidence": 0.91,
            "conflict_note": "可能衝突，待核准",
            "extra_source_leak": "should_be_stripped_by_whitelist",
        }

    outcome = gas_review_pr.dispatch_review_pr_shadow(
        "AH-06",
        l2_result,
        predictor=_predictor,
        state=state_input,
        questions=questions_input,
        logger=logger,
        detector=detector,
        env={},
        benchmark_path=overlay.resolve_data_path("reports/phase1-lora-benchmark.json", repo_root=repo_root),
        review_pr_path=_resolve_real_review_pr(repo_root),
        repo_root=repo_root,
        background=False,
    )

    assert outcome["ok"] is True, outcome["errors"]
    assert outcome["allowed"] is True
    assert outcome["dispatched"] is True, outcome["errors"]
    assert outcome["gate_allowed"] is True
    assert outcome["background"] is False
    assert outcome["timed_out"] is False
    assert outcome["shadow_error"] is None
    assert outcome["errors"] == []
    assert outcome["shadow_only"] is True
    assert outcome["enables_l1_traffic"] is False
    assert outcome["decision_applied"] is False
    assert outcome["finding_c_permitted"] is False
    assert len(seen_calls) == 1
    assert seen_calls[0]["node_id"] == "AH-06"

    # Main L2 result and caller inputs remain completely untouched
    assert l2_result == l2_before
    assert outcome["l2_result"] is l2_result
    assert state_input == state_before
    assert questions_input == questions_before

    # Report & detector & sanitized JSONL log verification
    report = outcome["report"]
    assert report is not None
    assert report.mode == "shadow"
    assert report.l1_invoked is True
    assert report.conflict_note == "可能衝突，待核准"
    assert detector.sample_count == 1
    assert logger.written_count == 1
    assert log_path.is_file()

    lines = log_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    logged = json.loads(lines[0])
    assert logged["node_id"] == "AH-06"
    assert logged["shadow_only"] is True
    assert logged["enables_l1_traffic"] is False
    assert logged["decision_applied"] is False
    assert logged["finding_c_permitted"] is False
    assert "raw_source_code" not in lines[0]
    assert "extra_source_leak" not in lines[0]

    scan_report = kevh_secrets.scan_directory_report(
        log_path,
        patterns_path=repo_root / "config" / "secret_patterns.txt",
        url_allowlist={},
    )
    assert scan_report["ok"] is True, scan_report["findings"]
    assert scan_report["findings"] == []


@pytest.mark.parametrize(
    ("case_name", "env_map"),
    [
        ("global_kill_switch", {"KEVH_L1_ENABLED": "0"}),
        ("node_kill_switch_ah06", {"KEVH_NODE_AH_06_MODE": "l2_only"}),
    ],
)
def test_dispatch_review_pr_shadow_honors_kill_switches_with_zero_predictor_calls(
    repo_root: Path,
    scratch_dir: Path,
    case_name: str,
    env_map: dict[str, str],
) -> None:
    log_path = scratch_dir / "shadow-logs" / f"{case_name}.jsonl"
    logger = ShadowLogger(
        log_path=log_path,
        patterns_path=repo_root / "config" / "secret_patterns.txt",
    )
    detector = SlidingWindowAnomalyDetector()
    l2_result = {"label": "A", "status": "draft"}
    l2_before = copy.deepcopy(l2_result)
    predictor_calls = 0

    def _predictor(**kwargs: Any) -> dict[str, Any]:
        nonlocal predictor_calls
        predictor_calls += 1
        return {"pred_label": "A", "answer_confidence": 0.95}

    outcome = gas_review_pr.dispatch_review_pr_shadow(
        "AH-06",
        l2_result,
        predictor=_predictor,
        state={"step": 5},
        env=env_map,
        logger=logger,
        detector=detector,
        benchmark_path=overlay.resolve_data_path("reports/phase1-lora-benchmark.json", repo_root=repo_root),
        review_pr_path=_resolve_real_review_pr(repo_root),
        repo_root=repo_root,
        background=True,
        timeout_seconds=1.0,
    )

    assert outcome["dispatched"] is True, outcome["errors"]
    assert outcome["gate_allowed"] is True
    assert outcome["shadow_error"] is None
    handle = outcome["handle"]
    assert isinstance(handle, gas_review_pr.ShadowDispatchHandle)
    bg_res = handle.wait(timeout=2.0)
    assert bg_res is not None
    assert bg_res["ok"] is True
    assert bg_res["timed_out"] is False
    assert bg_res["report"] is not None
    assert bg_res["report"].mode == "l2_only"
    assert bg_res["report"].l1_invoked is False
    assert bg_res["report"].rollback_active is True
    assert predictor_calls == 0
    assert l2_result == l2_before
    assert outcome["l2_result"] is l2_result


@pytest.mark.parametrize(
    ("case_name", "predictor_fn", "expected_error_fragment"),
    [
        (
            "predictor_timeout",
            lambda **kwargs: (_ for _ in ()).throw(TimeoutError("local kev timeout")),
            "TimeoutError",
        ),
        (
            "predictor_missing_prediction",
            lambda **kwargs: None,
            "ValueError",
        ),
    ],
)
def test_dispatch_review_pr_shadow_isolates_predictor_failures_from_l2(
    repo_root: Path,
    scratch_dir: Path,
    case_name: str,
    predictor_fn: Any,
    expected_error_fragment: str,
) -> None:
    log_path = scratch_dir / "shadow-logs" / f"{case_name}.jsonl"
    logger = ShadowLogger(
        log_path=log_path,
        patterns_path=repo_root / "config" / "secret_patterns.txt",
    )
    detector = SlidingWindowAnomalyDetector()
    l2_result = {"label": "B", "status": "draft", "findings": ["L2 finding intact"]}
    l2_before = copy.deepcopy(l2_result)

    outcome = gas_review_pr.dispatch_review_pr_shadow(
        "AH-06",
        l2_result,
        predictor=predictor_fn,
        state={"step": 5},
        env={},
        logger=logger,
        detector=detector,
        benchmark_path=overlay.resolve_data_path("reports/phase1-lora-benchmark.json", repo_root=repo_root),
        review_pr_path=_resolve_real_review_pr(repo_root),
        repo_root=repo_root,
        background=False,
    )

    assert outcome["ok"] is False
    assert outcome["allowed"] is True
    assert outcome["dispatched"] is False
    assert outcome["gate_allowed"] is True
    assert outcome["timed_out"] is False
    assert outcome["report"] is None
    assert outcome["shadow_error"] is not None
    assert expected_error_fragment in outcome["shadow_error"]
    assert outcome["shadow_only"] is True
    assert outcome["enables_l1_traffic"] is False
    assert outcome["decision_applied"] is False
    assert outcome["finding_c_permitted"] is False
    assert len(outcome["errors"]) > 0
    assert logger.written_count == 0
    assert detector.sample_count == 0
    assert l2_result == l2_before
    assert outcome["l2_result"] is l2_result


def test_real_kev_client_integration_choice_score_noul_and_score_confidence_separation(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    """E2E integration with real KevClient(transport=...) across choice, score, and noul."""
    http_calls: list[dict[str, Any]] = []
    health_calls: list[str] = []

    def fake_transport(
        method: str,
        path: str,
        payload: dict[str, Any] | None,
        timeout: float,
    ) -> dict[str, Any]:
        if method == "GET" and path == "/v1/models":
            health_calls.append(path)
            return {
                "models": [
                    {
                        "name": "kev-latest",
                        "run": ".scratch/lora/checkpoints/kev-4b-r16",
                        "backend": "mlx",
                        "temperature": 1.14605,
                    }
                ]
            }
        assert method == "POST"
        assert path == "/v1/systemone"
        assert isinstance(payload, dict)
        assert "node_id" not in payload
        http_calls.append(copy.deepcopy(payload))

        q_map = payload["questions"]
        assert isinstance(q_map, dict)
        assert len(q_map) == 1  # one_question_per_request=True isolation
        qid, qspec = next(iter(q_map.items()))
        qtype = qspec["type"]

        if qid == "ah06_finding_class":
            assert qtype == "choice"
            return {
                "answers": {
                    qid: {
                        "type": "choice",
                        "choice": "draft_conflict",
                        "probabilities": {
                            "A": 0.04,
                            "B": 0.08,
                            "draft_conflict": 0.88,
                        },
                    }
                },
                "usage": {"input_tokens": 120, "output_tokens": 4},
                "latency_ms": 11.5,
            }
        if qid == "gas09_print_relevance":
            assert qtype == "score"
            return {
                "answers": {
                    qid: {
                        "type": "score",
                        "score": 2.4,
                        "answer_confidence": 0.88,
                        "probabilities": {
                            "1": 0.02,
                            "2": 0.10,
                            "3": 0.88,
                            "4": 0.00,
                        },
                        "legend": {
                            "1": "unrelated",
                            "2": "partial",
                            "3": "direct",
                            "4": "critical",
                        },
                    }
                },
                "usage": {"input_tokens": 140, "output_tokens": 5},
                "latency_ms": 12.0,
            }
        if qid == "ah05_low_conf_high_score":
            assert qtype == "score"
            return {
                "answers": {
                    qid: {
                        "type": "score",
                        "score": 3.8,
                        "answer_confidence": 0.60,
                        "probabilities": {
                            "1": 0.05,
                            "2": 0.10,
                            "3": 0.25,
                            "4": 0.60,
                        },
                    }
                },
                "usage": {"input_tokens": 150, "output_tokens": 5},
                "latency_ms": 13.0,
            }
        if qid == "gas08_busy_retry_risk":
            assert qtype == "noul"
            return {
                "answers": {
                    qid: {
                        "type": "noul",
                        "noul": 0.91,
                    }
                },
                "usage": {"input_tokens": 110, "output_tokens": 3},
                "latency_ms": 9.0,
            }
        raise AssertionError(f"Unexpected question id: {qid!r}")

    client = KevClient(transport=fake_transport, one_question_per_request=True)
    log_path = scratch_dir / "shadow-logs" / "kev-client-primitives.jsonl"
    logger = ShadowLogger(
        log_path=log_path,
        patterns_path=repo_root / "config" / "secret_patterns.txt",
    )
    detector = SlidingWindowAnomalyDetector(window_size=10)
    bench_path = overlay.resolve_data_path("reports/phase1-lora-benchmark.json", repo_root=repo_root)
    review_pr_path = _resolve_real_review_pr(repo_root)

    # 1. choice primitive (AH-06)
    l2_choice = {
        "label": "draft_conflict",
        "status": "draft",
        "conflict_note": "可能衝突，待核准",
        "raw_source_code": "function secretHelper_() { return 1; }",
    }
    l2_choice_before = copy.deepcopy(l2_choice)
    out_choice = gas_review_pr.dispatch_review_pr_shadow(
        "AH-06",
        l2_choice,
        kev_client=client,
        state={"step": 5, "module": "m09", "status": "draft"},
        questions={
            "ah06_finding_class": {
                "type": "choice",
                "question": "Classify finding against draft ruling",
                "criteria": {
                    "A": "Code defect without workflow change",
                    "B": "Workflow change with approved basis",
                    "draft_conflict": "Conflict with draft ruling only",
                },
            }
        },
        logger=logger,
        detector=detector,
        env={},
        benchmark_path=bench_path,
        review_pr_path=review_pr_path,
        repo_root=repo_root,
        background=False,
    )
    assert out_choice["ok"] is True, out_choice["errors"]
    assert out_choice["dispatched"] is True
    assert out_choice["report"] is not None
    assert out_choice["report"].primitive == "choice"
    assert out_choice["report"].l1_pred_label == "draft_conflict"
    assert out_choice["report"].answer_confidence == pytest.approx(0.88)
    assert out_choice["report"].abstained is False
    assert out_choice["report"].agreed is True
    assert l2_choice == l2_choice_before
    assert out_choice["l2_result"] is l2_choice

    # 2. score primitive (GAS-09) — strict [C-SCORE-CONFIDENCE] separation
    l2_score = {"label": "2", "status": "draft"}
    l2_score_before = copy.deepcopy(l2_score)
    out_score = gas_review_pr.dispatch_review_pr_shadow(
        "GAS-09",
        l2_score,
        kev_client=client,
        state={"step": 3, "module": "m09"},
        questions={
            "gas09_print_relevance": {
                "type": "score",
                "question": "Score relevance to print snapshot degradation",
                "criteria": ["unrelated", "partial", "direct", "critical"],
            }
        },
        logger=logger,
        detector=detector,
        env={},
        benchmark_path=bench_path,
        review_pr_path=review_pr_path,
        repo_root=repo_root,
        background=False,
    )
    assert out_score["ok"] is True, out_score["errors"]
    assert out_score["report"] is not None
    assert out_score["report"].primitive == "score"
    assert out_score["report"].score == pytest.approx(2.4)
    assert out_score["report"].answer_confidence == pytest.approx(0.88)
    assert out_score["report"].abstained is False
    assert out_score["report"].l1_pred_label == "3"
    assert l2_score == l2_score_before
    assert out_score["l2_result"] is l2_score

    # 3. score primitive (AH-05) — high score (3.8) with low confidence (0.60 < 0.75) MUST abstain
    #    and retain whitelisted AH-05 metadata without leaking raw source code
    l2_ah05 = {"label": "4", "status": "draft"}
    out_ah05 = gas_review_pr.dispatch_review_pr_shadow(
        "AH-05",
        l2_ah05,
        kev_client=client,
        state={
            "step": 2,
            "input_chunks": [
                {
                    "chunk_id": "m09-bdd-4158",
                    "supersedes": "F73",
                    "status": "draft",
                    "raw_code": "function mustNotLeak_() {}",
                }
            ],
        },
        questions={
            "ah05_low_conf_high_score": {
                "type": "score",
                "question": "Score RAG chunk relevance",
                "criteria": ["unrelated", "partial", "direct", "critical"],
                "metadata": {
                    "supersedes_annotated": True,
                    "draft_annotated": True,
                    "raw_leak": "must_be_dropped",
                },
            }
        },
        logger=logger,
        detector=detector,
        env={},
        benchmark_path=bench_path,
        review_pr_path=review_pr_path,
        repo_root=repo_root,
        background=False,
    )
    assert out_ah05["ok"] is True, out_ah05["errors"]
    assert out_ah05["report"] is not None
    assert out_ah05["report"].score == pytest.approx(3.8)
    assert out_ah05["report"].answer_confidence == pytest.approx(0.60)
    assert out_ah05["report"].abstained is True
    assert out_ah05["report"].metadata.get("supersedes_annotated") is True
    assert out_ah05["report"].metadata.get("draft_annotated") is True

    # 4. noul primitive (GAS-08)
    l2_noul = {"label": "true", "status": "draft"}
    l2_noul_before = copy.deepcopy(l2_noul)
    out_noul = gas_review_pr.dispatch_review_pr_shadow(
        "GAS-08",
        l2_noul,
        kev_client=client,
        state={"step": 3, "module": "m09"},
        questions={
            "gas08_busy_retry_risk": {
                "type": "noul",
                "question": "Does diff expand busy-retry beyond pre-POST lock contention?",
            }
        },
        logger=logger,
        detector=detector,
        env={},
        benchmark_path=bench_path,
        review_pr_path=review_pr_path,
        repo_root=repo_root,
        background=False,
    )
    assert out_noul["ok"] is True, out_noul["errors"]
    assert out_noul["report"] is not None
    assert out_noul["report"].primitive == "noul"
    assert out_noul["report"].l1_pred_label == "true"
    assert out_noul["report"].answer_confidence == pytest.approx(0.91)
    assert out_noul["report"].abstained is False
    assert out_noul["report"].agreed is True
    assert l2_noul == l2_noul_before
    assert out_noul["l2_result"] is l2_noul

    # Verify HTTP transport, detector, JSONL logs, [C-SCORE-CONFIDENCE] fields, and secret_scan
    assert len(health_calls) == 4
    assert len(http_calls) == 4
    assert detector.sample_count == 4
    assert logger.written_count == 4
    lines = log_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 4
    records = [json.loads(line) for line in lines]
    for rec in records:
        assert rec["shadow_only"] is True
        assert rec["enables_l1_traffic"] is False
        assert rec["decision_applied"] is False
        assert rec["finding_c_permitted"] is False
    assert records[1]["node_id"] == "GAS-09"
    assert records[1]["score"] == pytest.approx(2.4)
    assert records[1]["answer_confidence"] == pytest.approx(0.88)
    assert records[2]["node_id"] == "AH-05"
    assert records[2]["score"] == pytest.approx(3.8)
    assert records[2]["answer_confidence"] == pytest.approx(0.60)
    assert records[2]["abstained"] is True
    raw_log_text = log_path.read_text(encoding="utf-8")
    assert "secretHelper_" not in raw_log_text
    assert "mustNotLeak_" not in raw_log_text
    assert "must_be_dropped" not in raw_log_text

    scan_report = kevh_secrets.scan_directory_report(
        log_path,
        patterns_path=repo_root / "config" / "secret_patterns.txt",
        url_allowlist={},
    )
    assert scan_report["ok"] is True, scan_report["findings"]
    assert scan_report["findings"] == []


def test_kev_shadow_predictor_multi_question_selection_and_invalid_type_isolation(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    """Verify multi-question disambiguation, invalid client/predictor isolation, and timeout validation."""
    seen_batches: list[list[str]] = []

    def fake_transport(
        method: str,
        path: str,
        payload: dict[str, Any] | None,
        timeout: float,
    ) -> dict[str, Any]:
        if method == "GET" and path == "/v1/models":
            return {
                "models": [
                    {
                        "name": "kev-latest",
                        "backend": "mlx",
                        "temperature": 1.14605,
                    }
                ]
            }
        assert isinstance(payload, dict)
        q_keys = list(payload["questions"].keys())
        seen_batches.append(q_keys)
        qid = q_keys[0]
        return {
            "answers": {
                qid: {
                    "type": "noul",
                    "noul": 0.92 if qid == "q_target" else 0.10,
                }
            }
        }

    client = KevClient(transport=fake_transport, one_question_per_request=True)
    multi_questions = {
        "q_other": {"type": "noul", "question": "Auxiliary question"},
        "q_target": {"type": "noul", "question": "Target question"},
    }
    l2_result = {"label": "true", "status": "draft"}
    l2_before = copy.deepcopy(l2_result)
    bench_path = overlay.resolve_data_path("reports/phase1-lora-benchmark.json", repo_root=repo_root)
    review_pr_path = _resolve_real_review_pr(repo_root)

    # 1. Ambiguous multi-question without question_id is cleanly isolated into shadow_error
    ambig = gas_review_pr.dispatch_review_pr_shadow(
        "GAS-08",
        l2_result,
        kev_client=client,
        state={"step": 3},
        questions=multi_questions,
        env={},
        benchmark_path=bench_path,
        review_pr_path=review_pr_path,
        repo_root=repo_root,
        background=False,
    )
    assert ambig["ok"] is False
    assert ambig["dispatched"] is False
    assert ambig["shadow_error"] is not None
    assert "question_id" in ambig["shadow_error"]
    assert seen_batches == []
    assert l2_result == l2_before

    # 2. Explicit question_id succeeds with one_question_per_request=True isolation
    explicit = gas_review_pr.dispatch_review_pr_shadow(
        "GAS-08",
        l2_result,
        kev_client=client,
        question_id="q_target",
        state={"step": 3},
        questions=multi_questions,
        env={},
        benchmark_path=bench_path,
        review_pr_path=review_pr_path,
        repo_root=repo_root,
        background=False,
    )
    assert explicit["ok"] is True, explicit["errors"]
    assert explicit["report"] is not None
    assert explicit["report"].l1_pred_label == "true"
    assert explicit["report"].answer_confidence == pytest.approx(0.92)
    assert seen_batches == [["q_other"], ["q_target"]]

    # 3. Non-callable module passed as predictor or kev_client is isolated, never crashes L2
    for kwargs in (
        {"predictor": kev_client_module},
        {"kev_client": kev_client_module},
        {"predictor": "not-callable"},
        {"kev_client": client, "predictor": lambda **kw: {}},
    ):
        isolated = gas_review_pr.dispatch_review_pr_shadow(
            "AH-06",
            l2_result,
            state={"step": 5},
            env={},
            benchmark_path=bench_path,
            review_pr_path=review_pr_path,
            repo_root=repo_root,
            background=False,
            **kwargs,
        )
        assert isolated["ok"] is False
        assert isolated["dispatched"] is False
        assert isolated["shadow_error"] is not None
        assert isolated["l2_result"] is l2_result
        assert l2_result == l2_before

    # 4. Invalid timeout_seconds raises ValueError
    for bad_timeout in (0, -0.5, float("nan"), float("inf"), True):
        with pytest.raises(ValueError, match="timeout_seconds"):
            gas_review_pr.dispatch_review_pr_shadow(
                "AH-06",
                l2_result,
                timeout_seconds=bad_timeout,  # type: ignore[arg-type]
            )


def test_dispatch_background_async_returns_immediately_and_writes_sanitized_log(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    """Verify background=True never blocks L2 while slow predictor is running."""
    started = threading.Event()
    release = threading.Event()

    def slow_transport(
        method: str,
        path: str,
        payload: dict[str, Any] | None,
        timeout: float,
    ) -> dict[str, Any]:
        if method == "GET" and path == "/v1/models":
            return {
                "models": [
                    {
                        "name": "kev-latest",
                        "backend": "mlx",
                        "temperature": 1.14605,
                    }
                ]
            }
        started.set()
        release.wait(timeout=2.0)
        return {
            "answers": {
                "ah06_finding_class": {
                    "type": "choice",
                    "choice": "B",
                    "probabilities": {"A": 0.05, "B": 0.90, "draft_conflict": 0.05},
                }
            }
        }

    client = KevClient(transport=slow_transport, one_question_per_request=True)
    log_path = scratch_dir / "shadow-logs" / "async-bg.jsonl"
    logger = ShadowLogger(
        log_path=log_path,
        patterns_path=repo_root / "config" / "secret_patterns.txt",
    )
    detector = SlidingWindowAnomalyDetector(window_size=10)
    l2_result = {"label": "B", "status": "draft", "findings": ["main-l2-result"]}
    l2_before = copy.deepcopy(l2_result)

    try:
        t0 = time.monotonic()
        outcome = gas_review_pr.dispatch_review_pr_shadow(
            "AH-06",
            l2_result,
            kev_client=client,
            state={"step": 5, "module": "m09"},
            questions={
                "ah06_finding_class": {
                    "type": "choice",
                    "question": "Classify finding",
                    "criteria": {"A": "a", "B": "b", "draft_conflict": "d"},
                }
            },
            logger=logger,
            detector=detector,
            env={},
            benchmark_path=overlay.resolve_data_path("reports/phase1-lora-benchmark.json", repo_root=repo_root),
            review_pr_path=_resolve_real_review_pr(repo_root),
            repo_root=repo_root,
            background=True,
            timeout_seconds=2.0,
        )
        dispatch_elapsed = time.monotonic() - t0

        assert dispatch_elapsed < 0.08, f"background dispatch blocked L2 for {dispatch_elapsed:.3f}s"
        assert outcome["ok"] is True
        assert outcome["allowed"] is True
        assert outcome["dispatched"] is True
        assert outcome["background"] is True
        assert outcome["l2_result"] is l2_result
        assert l2_result == l2_before
        handle = outcome["handle"]
        assert isinstance(handle, gas_review_pr.ShadowDispatchHandle)

        assert started.wait(timeout=1.0), "background worker did not start"
        assert handle.done is False

        release.set()
        bg_result = handle.wait(timeout=2.0)
        assert bg_result is not None
        assert handle.done is True
        assert bg_result["ok"] is True, bg_result["errors"]
        assert bg_result["timed_out"] is False
        assert bg_result["shadow_error"] is None
        assert bg_result["report"] is not None
        assert bg_result["report"].l1_pred_label == "B"
        assert bg_result["report"].answer_confidence == pytest.approx(0.90)
        assert logger.written_count == 1
        assert detector.sample_count == 1
        assert log_path.is_file()

        scan_report = kevh_secrets.scan_directory_report(
            log_path,
            patterns_path=repo_root / "config" / "secret_patterns.txt",
            url_allowlist={},
        )
        assert scan_report["ok"] is True, scan_report["findings"]
        assert l2_result == l2_before
    finally:
        release.set()


def test_dispatch_background_timeout_and_sync_timeout_isolate_stalled_predictor(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    """Verify both background=True and background=False enforce real wall-clock timeout."""
    bench_path = overlay.resolve_data_path("reports/phase1-lora-benchmark.json", repo_root=repo_root)
    review_pr_path = _resolve_real_review_pr(repo_root)

    # Case A: background=True with timeout_seconds=0.05 against stalled predictor
    bg_release = threading.Event()
    bg_log_path = scratch_dir / "shadow-logs" / "bg-timeout.jsonl"
    bg_logger = ShadowLogger(
        log_path=bg_log_path,
        patterns_path=repo_root / "config" / "secret_patterns.txt",
    )
    bg_detector = SlidingWindowAnomalyDetector(window_size=10)
    l2_bg = {"label": "B", "status": "draft"}
    l2_bg_before = copy.deepcopy(l2_bg)

    def stalled_bg_predictor(**kwargs: Any) -> dict[str, Any]:
        bg_release.wait(timeout=2.0)
        return {"pred_label": "B", "answer_confidence": 0.95}

    try:
        t0 = time.monotonic()
        out_bg = gas_review_pr.dispatch_review_pr_shadow(
            "AH-06",
            l2_bg,
            predictor=stalled_bg_predictor,
            state={"step": 5},
            logger=bg_logger,
            detector=bg_detector,
            env={},
            benchmark_path=bench_path,
            review_pr_path=review_pr_path,
            repo_root=repo_root,
            background=True,
            timeout_seconds=0.05,
        )
        assert (time.monotonic() - t0) < 0.08
        assert out_bg["allowed"] is True
        assert out_bg["dispatched"] is True
        assert out_bg["background"] is True
        assert out_bg["l2_result"] is l2_bg

        handle = out_bg["handle"]
        assert isinstance(handle, gas_review_pr.ShadowDispatchHandle)
        bg_res = handle.wait(timeout=1.0)
        assert bg_res is not None
        assert bg_res["ok"] is False
        assert bg_res["timed_out"] is True
        assert bg_res["report"] is None
        assert bg_res["shadow_error"] is not None
        assert "ShadowTimeoutError" in bg_res["shadow_error"]
        assert l2_bg == l2_bg_before
    finally:
        bg_release.set()

    # Give released daemon worker a brief moment to verify late result was discarded
    time.sleep(0.03)
    assert bg_logger.written_count == 0
    assert bg_detector.sample_count == 0

    # Case B: background=False with timeout_seconds=0.05 against stalled predictor (would block 0.4s+)
    sync_release = threading.Event()
    sync_log_path = scratch_dir / "shadow-logs" / "sync-timeout.jsonl"
    sync_logger = ShadowLogger(
        log_path=sync_log_path,
        patterns_path=repo_root / "config" / "secret_patterns.txt",
    )
    sync_detector = SlidingWindowAnomalyDetector(window_size=10)
    l2_sync = {"label": "A", "status": "draft", "findings": ["keep-me"]}
    l2_sync_before = copy.deepcopy(l2_sync)

    def stalled_sync_predictor(**kwargs: Any) -> dict[str, Any]:
        sync_release.wait(timeout=0.5)
        return {"pred_label": "A", "answer_confidence": 0.95}

    try:
        t1 = time.monotonic()
        out_sync = gas_review_pr.dispatch_review_pr_shadow(
            "AH-06",
            l2_sync,
            predictor=stalled_sync_predictor,
            state={"step": 5},
            logger=sync_logger,
            detector=sync_detector,
            env={},
            benchmark_path=bench_path,
            review_pr_path=review_pr_path,
            repo_root=repo_root,
            background=False,
            timeout_seconds=0.05,
        )
        sync_elapsed = time.monotonic() - t1

        assert sync_elapsed < 0.25, f"sync timeout waited {sync_elapsed:.3f}s (>= 0.25s)"
        assert out_sync["ok"] is False
        assert out_sync["dispatched"] is False
        assert out_sync["background"] is False
        assert out_sync["timed_out"] is True
        assert out_sync["report"] is None
        assert out_sync["shadow_error"] is not None
        assert "ShadowTimeoutError" in out_sync["shadow_error"]
        assert out_sync["l2_result"] is l2_sync
        assert l2_sync == l2_sync_before
        assert sync_logger.written_count == 0
        assert sync_detector.sample_count == 0
    finally:
        sync_release.set()


def test_dispatch_background_exception_is_swallowed_into_handle_without_raising(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    l2_result = {"label": "B", "status": "draft"}
    l2_before = copy.deepcopy(l2_result)

    def exploding_predictor(**kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("local kev server crashed")

    outcome = gas_review_pr.dispatch_review_pr_shadow(
        "AH-06",
        l2_result,
        predictor=exploding_predictor,
        state={"step": 5},
        env={},
        benchmark_path=overlay.resolve_data_path("reports/phase1-lora-benchmark.json", repo_root=repo_root),
        review_pr_path=_resolve_real_review_pr(repo_root),
        repo_root=repo_root,
        background=True,
        timeout_seconds=1.0,
    )
    assert outcome["ok"] is True
    assert outcome["dispatched"] is True
    assert outcome["background"] is True
    handle = outcome["handle"]
    assert isinstance(handle, gas_review_pr.ShadowDispatchHandle)
    bg_res = handle.wait(timeout=1.0)
    assert bg_res is not None
    assert bg_res["ok"] is False
    assert bg_res["timed_out"] is False
    assert bg_res["report"] is None
    assert bg_res["shadow_error"] is not None
    assert "RuntimeError" in bg_res["shadow_error"]
    assert outcome["l2_result"] is l2_result
    assert l2_result == l2_before


@pytest.mark.parametrize(
    ("case_name", "env_map"),
    [
        ("global_kill_switch", {"KEVH_L1_ENABLED": "0"}),
        ("node_kill_switch_ah06", {"KEVH_NODE_AH_06_MODE": "l2_only"}),
    ],
)
def test_dispatch_review_pr_shadow_kill_switches_isolate_stalled_logger_with_timeout(
    repo_root: Path,
    scratch_dir: Path,
    case_name: str,
    env_map: dict[str, str],
) -> None:
    """Both kill-switch paths must honor background=True and timeout_seconds even when logger stalls."""
    release_bg = threading.Event()
    release_sync = threading.Event()
    predictor_calls = 0

    def _predictor(**kwargs: Any) -> dict[str, Any]:
        nonlocal predictor_calls
        predictor_calls += 1
        return {"pred_label": "A", "answer_confidence": 0.95}

    class _StalledShadowLogger(ShadowLogger):
        def __init__(self, release_evt: threading.Event, **kwargs: Any) -> None:
            super().__init__(**kwargs)
            self._release_evt = release_evt

        def write_record(self, record: Any) -> Any:
            self._release_evt.wait(timeout=2.0)
            return super().write_record(record)

    l2_bg = {"label": "A", "status": "draft"}
    l2_bg_before = copy.deepcopy(l2_bg)
    bg_logger = _StalledShadowLogger(
        release_bg,
        log_path=scratch_dir / "shadow-logs" / f"{case_name}-stalled-bg.jsonl",
        patterns_path=repo_root / "config" / "secret_patterns.txt",
    )

    try:
        t0 = time.monotonic()
        outcome_bg = gas_review_pr.dispatch_review_pr_shadow(
            "AH-06",
            l2_bg,
            predictor=_predictor,
            state={"step": 5},
            env=env_map,
            logger=bg_logger,
            detector=SlidingWindowAnomalyDetector(),
            benchmark_path=overlay.resolve_data_path("reports/phase1-lora-benchmark.json", repo_root=repo_root),
            review_pr_path=_resolve_real_review_pr(repo_root),
            repo_root=repo_root,
            background=True,
            timeout_seconds=0.05,
        )
        bg_dispatch_elapsed = time.monotonic() - t0
        assert bg_dispatch_elapsed < 0.08, f"Kill-switch background dispatch blocked: {bg_dispatch_elapsed:.3f}s"
        assert outcome_bg["dispatched"] is True
        assert outcome_bg["background"] is True
        assert outcome_bg["l2_result"] is l2_bg
        assert l2_bg == l2_bg_before

        bg_handle = outcome_bg["handle"]
        assert isinstance(bg_handle, gas_review_pr.ShadowDispatchHandle)
        bg_res = bg_handle.wait(timeout=1.0)
        assert bg_res is not None
        assert bg_res["ok"] is False
        assert bg_res["timed_out"] is True
        assert bg_res["shadow_error"] is not None
        assert "ShadowTimeoutError" in bg_res["shadow_error"]
        assert predictor_calls == 0
    finally:
        release_bg.set()

    l2_sync = {"label": "A", "status": "draft"}
    l2_sync_before = copy.deepcopy(l2_sync)
    sync_logger = _StalledShadowLogger(
        release_sync,
        log_path=scratch_dir / "shadow-logs" / f"{case_name}-stalled-sync.jsonl",
        patterns_path=repo_root / "config" / "secret_patterns.txt",
    )

    try:
        t1 = time.monotonic()
        outcome_sync = gas_review_pr.dispatch_review_pr_shadow(
            "AH-06",
            l2_sync,
            predictor=_predictor,
            state={"step": 5},
            env=env_map,
            logger=sync_logger,
            detector=SlidingWindowAnomalyDetector(),
            benchmark_path=overlay.resolve_data_path("reports/phase1-lora-benchmark.json", repo_root=repo_root),
            review_pr_path=_resolve_real_review_pr(repo_root),
            repo_root=repo_root,
            background=False,
            timeout_seconds=0.05,
        )
        sync_elapsed = time.monotonic() - t1
        assert sync_elapsed < 0.25, f"Kill-switch sync dispatch did not enforce timeout: {sync_elapsed:.3f}s"
        assert outcome_sync["ok"] is False
        assert outcome_sync["timed_out"] is True
        assert outcome_sync["shadow_error"] is not None
        assert "ShadowTimeoutError" in outcome_sync["shadow_error"]
        assert outcome_sync["l2_result"] is l2_sync
        assert l2_sync == l2_sync_before
        assert predictor_calls == 0
    finally:
        release_sync.set()


def test_b1_score_primitive_argmax_counterexample_via_kev_client(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    """B1 regression via real KevClient + dispatch_review_pr_shadow: argmax(probs)='0' != round(0.6)='1'."""
    def fake_transport(
        method: str,
        path: str,
        payload: dict[str, Any] | None,
        timeout: float,
    ) -> dict[str, Any]:
        if method == "GET" and path == "/v1/models":
            return {
                "models": [
                    {
                        "name": "kev-latest",
                        "backend": "mlx",
                        "temperature": 1.14605,
                    }
                ]
            }
        assert method == "POST" and path == "/v1/systemone" and isinstance(payload, dict)
        qid = next(iter(payload["questions"].keys()))
        return {
            "answers": {
                qid: {
                    "type": "score",
                    "score": 0.6,
                    "answer_confidence": 0.8,
                    "probabilities": {"0": 0.8, "1": 0.0, "2": 0.0, "3": 0.2},
                    "legend": {"0": "none", "1": "low", "2": "mid", "3": "high"},
                }
            }
        }

    client = KevClient(transport=fake_transport, one_question_per_request=True)
    bench_path = overlay.resolve_data_path("reports/phase1-lora-benchmark.json", repo_root=repo_root)
    review_pr_path = _resolve_real_review_pr(repo_root)

    for node_id in ("GAS-09", "AH-05"):
        l2_result = {"label": "0", "status": "draft"}
        outcome = gas_review_pr.dispatch_review_pr_shadow(
            node_id,
            l2_result,
            kev_client=client,
            state={"step": 3, "module": "m09"},
            questions={
                "score_q": {
                    "type": "score",
                    "question": "Score relevance level",
                    "criteria": ["none", "low", "mid", "high"],
                }
            },
            ground_truth="0",
            env={},
            benchmark_path=bench_path,
            review_pr_path=review_pr_path,
            repo_root=repo_root,
            background=False,
        )
        assert outcome["ok"] is True, outcome["errors"]
        rep = outcome["report"]
        assert rep is not None
        assert rep.pred_label == "0"
        assert rep.l1_pred_label == "0"
        assert rep.agreed is True
        assert rep.correct is True
        assert rep.score == pytest.approx(0.6)
        assert rep.answer_confidence == pytest.approx(0.8)


def test_b2_gas08_val004_calibration_alignment_and_anti_double_calibration(
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    """B2 regression (GAS-08-val-004): single-pass calibration on T=1.0, no double-scaling on GO T, fail-closed on mismatch."""
    bench_path = overlay.resolve_data_path("reports/phase1-lora-benchmark.json", repo_root=repo_root)
    review_pr_path = _resolve_real_review_pr(repo_root)
    gas08_question = {
        "gas08_val_004": {
            "type": "noul",
            "question": "Does diff expand busy-retry beyond pre-POST lock contention?",
        }
    }

    # Verify GO benchmark calibrated temperature is automatically extracted
    gate = gas_review_pr.verify_wiring_gate(
        benchmark_path=bench_path,
        review_pr_path=review_pr_path,
        repo_root=repo_root,
    )
    assert gate["ok"] is True
    assert gate["calibrated_temperature"] == pytest.approx(1.14605)

    # 1. Server at raw T=1.0 returning GAS-08-val-004 raw p_true=0.869486 -> adapter scales once with T=1.14605
    #    Calibrated confidence ≈ 0.839532 < GAS-08 threshold 0.85 -> abstained MUST flip to True!
    raw_health_calls = 0

    def raw_server_transport(
        method: str,
        path: str,
        payload: dict[str, Any] | None,
        timeout: float,
    ) -> dict[str, Any]:
        nonlocal raw_health_calls
        if method == "GET" and path == "/v1/models":
            raw_health_calls += 1
            return {
                "models": [
                    {
                        "name": "kev-latest",
                        "backend": "mlx",
                        "temperature": 1.0,
                    }
                ]
            }
        assert method == "POST" and path == "/v1/systemone" and isinstance(payload, dict)
        qid = next(iter(payload["questions"].keys()))
        if qid == "gas08_val_004":
            return {"answers": {qid: {"type": "noul", "noul": 0.869486}}}
        if qid == "score_raw":
            return {
                "answers": {
                    qid: {
                        "type": "score",
                        "score": 0.6,
                        "answer_confidence": 0.8,
                        "probabilities": {"0": 0.8, "1": 0.0, "2": 0.0, "3": 0.2},
                    }
                }
            }
        if qid == "choice_raw":
            return {
                "answers": {
                    qid: {
                        "type": "choice",
                        "choice": "draft_conflict",
                        "probabilities": {"A": 0.1, "B": 0.1, "draft_conflict": 0.8},
                    }
                }
            }
        raise AssertionError(f"Unexpected question {qid!r}")

    raw_client = KevClient(transport=raw_server_transport, one_question_per_request=True)

    # Direct predictor check: verifies caching (GET /v1/models called once across 3 calls) and all 3 primitives
    pred_fn = gas_review_pr.build_kev_shadow_predictor(
        raw_client,
        calibrated_temperature=1.14605,
    )
    noul_pred = pred_fn(node_id="GAS-08", state={"step": 3}, questions=gas08_question)
    assert noul_pred["calibration_applied"] == "client_adapter"
    assert noul_pred["temperature_used"] == pytest.approx(1.14605)
    assert noul_pred["answer_confidence"] == pytest.approx(0.839532, abs=1e-5)
    assert noul_pred["noul"] == pytest.approx(0.839532, abs=1e-5)
    assert noul_pred["pred_label"] == "true"
    assert 0.0 < noul_pred["entropy_confidence"] < 1.0

    score_pred = pred_fn(
        node_id="GAS-09",
        state={"step": 3},
        questions={"score_raw": {"type": "score", "question": "score", "criteria": ["0", "1", "2", "3"]}},
    )
    assert score_pred["calibration_applied"] == "client_adapter"
    assert score_pred["pred_label"] == "0"
    assert score_pred["answer_confidence"] < 0.8
    assert score_pred["score"] != score_pred["answer_confidence"]

    choice_pred = pred_fn(
        node_id="AH-06",
        state={"step": 5},
        questions={
            "choice_raw": {
                "type": "choice",
                "question": "choice",
                "criteria": {"A": "a", "B": "b", "draft_conflict": "d"},
            }
        },
    )
    assert choice_pred["calibration_applied"] == "client_adapter"
    assert choice_pred["pred_label"] == "draft_conflict"
    assert choice_pred["choice"] == "draft_conflict"
    assert choice_pred["answer_confidence"] < 0.8
    assert raw_health_calls == 1

    # E2E dispatch_review_pr_shadow against raw T=1.0 server (auto-loads T=1.14605 from GO report)
    l2_raw = {"label": "true", "status": "draft"}
    out_raw = gas_review_pr.dispatch_review_pr_shadow(
        "GAS-08",
        l2_raw,
        kev_client=raw_client,
        state={"step": 3, "module": "m09"},
        questions=gas08_question,
        env={},
        benchmark_path=bench_path,
        review_pr_path=review_pr_path,
        repo_root=repo_root,
        background=False,
    )
    assert out_raw["ok"] is True, out_raw["errors"]
    assert out_raw["report"] is not None
    assert out_raw["report"].answer_confidence == pytest.approx(0.839532, abs=1e-5)
    assert out_raw["report"].abstain_threshold == pytest.approx(0.85)
    assert out_raw["report"].abstained is True

    # 2. Server already running at GO temperature (1.14605 or 1.145855 within 1e-3) -> NO double calibration!
    for srv_temp in (1.14605, 1.145855):
        def calibrated_server_transport(
            method: str,
            path: str,
            payload: dict[str, Any] | None,
            timeout: float,
            _temp: float = srv_temp,
        ) -> dict[str, Any]:
            if method == "GET" and path == "/v1/models":
                return {
                    "models": [
                        {
                            "name": "kev-latest",
                            "backend": "mlx",
                            "temperature": _temp,
                        }
                    ]
                }
            assert method == "POST" and path == "/v1/systemone" and isinstance(payload, dict)
            qid = next(iter(payload["questions"].keys()))
            return {"answers": {qid: {"type": "noul", "noul": 0.839532}}}

        cal_client = KevClient(transport=calibrated_server_transport, one_question_per_request=True)
        cal_pred_fn = gas_review_pr.build_kev_shadow_predictor(
            cal_client,
            calibrated_temperature=1.14605,
        )
        cal_pred = cal_pred_fn(node_id="GAS-08", state={"step": 3}, questions=gas08_question)
        assert cal_pred["calibration_applied"] == "server"
        assert cal_pred["temperature_used"] == pytest.approx(srv_temp)
        assert cal_pred["answer_confidence"] == pytest.approx(0.839532)

        out_cal = gas_review_pr.dispatch_review_pr_shadow(
            "GAS-08",
            {"label": "true", "status": "draft"},
            kev_client=cal_client,
            state={"step": 3, "module": "m09"},
            questions=gas08_question,
            env={},
            benchmark_path=bench_path,
            review_pr_path=review_pr_path,
            repo_root=repo_root,
            background=False,
        )
        assert out_cal["ok"] is True, out_cal["errors"]
        assert out_cal["report"] is not None
        assert out_cal["report"].answer_confidence == pytest.approx(0.839532)
        assert out_cal["report"].abstained is True

    # 3. Server running mismatched temperature (T=1.80) -> fail-closed, isolated shadow_error, L2 untouched
    def mismatch_server_transport(
        method: str,
        path: str,
        payload: dict[str, Any] | None,
        timeout: float,
    ) -> dict[str, Any]:
        if method == "GET" and path == "/v1/models":
            return {
                "models": [
                    {
                        "name": "kev-latest",
                        "backend": "mlx",
                        "temperature": 1.80,
                    }
                ]
            }
        assert method == "POST" and path == "/v1/systemone" and isinstance(payload, dict)
        qid = next(iter(payload["questions"].keys()))
        return {"answers": {qid: {"type": "noul", "noul": 0.78}}}

    mismatch_client = KevClient(transport=mismatch_server_transport, one_question_per_request=True)
    mismatch_pred_fn = gas_review_pr.build_kev_shadow_predictor(
        mismatch_client,
        calibrated_temperature=1.14605,
    )
    with pytest.raises(ValueError, match="refusing double calibration"):
        mismatch_pred_fn(node_id="GAS-08", state={"step": 3}, questions=gas08_question)

    l2_mismatch = {"label": "true", "status": "draft", "findings": ["keep-l2-safe"]}
    l2_mismatch_before = copy.deepcopy(l2_mismatch)
    out_mismatch = gas_review_pr.dispatch_review_pr_shadow(
        "GAS-08",
        l2_mismatch,
        kev_client=mismatch_client,
        state={"step": 3, "module": "m09"},
        questions=gas08_question,
        env={},
        benchmark_path=bench_path,
        review_pr_path=review_pr_path,
        repo_root=repo_root,
        background=False,
    )
    assert out_mismatch["ok"] is False
    assert out_mismatch["report"] is None
    assert out_mismatch["shadow_error"] is not None
    assert "refusing double calibration" in out_mismatch["shadow_error"]
    assert out_mismatch["l2_result"] is l2_mismatch
    assert l2_mismatch == l2_mismatch_before


def test_bench_runner_forces_raw_kev_temperature_1_0_for_serve_kev(
    monkeypatch: pytest.MonkeyPatch,
    repo_root: Path,
    scratch_dir: Path,
) -> None:
    """Verify bench/runner.py explicitly exports KEV_TEMPERATURE='1.0' when launching serve_kev.sh."""
    from kevh.bench import runner as bench_runner

    captured: dict[str, Any] = {}

    class _StopAfterLaunch(RuntimeError):
        pass

    def _fake_popen(cmd: Any, **kwargs: Any) -> Any:
        captured["cmd"] = list(cmd)
        captured["env"] = dict(kwargs["env"])
        raise _StopAfterLaunch("captured serve_kev.sh launch env")

    monkeypatch.setenv("KEV_TEMPERATURE", "1.14605")
    monkeypatch.setattr(bench_runner, "assert_port_available", lambda host, port: None)
    monkeypatch.setattr(bench_runner.subprocess, "Popen", _fake_popen)

    with pytest.raises(_StopAfterLaunch):
        bench_runner.run_kev_model(
            "4b",
            [],
            [],
            repo_root=repo_root,
            vendor_dir=scratch_dir / "vendor",
            port=18999,
            checkpoint_run=scratch_dir / "fake-ckpt",
            checkpoint_id="fake-ckpt",
        )

    assert "env" in captured
    assert captured["env"]["KEV_TEMPERATURE"] == "1.0"
    assert captured["env"]["HF_HUB_OFFLINE"] == "1"
    assert captured["env"]["TRANSFORMERS_OFFLINE"] == "1"
    assert any("serve_kev.sh" in str(arg) for arg in captured["cmd"])


def test_b2_expected_temperature_1_0_still_checks_server_health_and_rejects_mismatch(
    repo_root: Path,
) -> None:
    """Even when calibrated_temperature=1.0, adapter must query GET /v1/models and reject T_server=1.8."""
    calls: list[tuple[str, str]] = []

    def _mismatched_transport(
        method: str,
        path: str,
        payload: dict[str, Any] | None,
        timeout: float,
    ) -> dict[str, Any]:
        calls.append((method, path))
        if method == "GET" and path == "/v1/models":
            return {
                "models": [
                    {
                        "run": ".scratch/lora/checkpoints/kev-4b-r16",
                        "base": "Qwen/Qwen3.5-4B-Base",
                        "backend": "mlx",
                        "device": "mps",
                        "dtype": "bfloat16",
                        "temperature": 1.8,
                    }
                ]
            }
        if method == "POST" and path == "/v1/systemone":
            return {
                "answers": {
                    "q_noul": {
                        "type": "noul",
                        "noul": 0.9,
                        "probabilities": {"true": 0.9, "false": 0.1},
                    }
                }
            }
        raise AssertionError(f"Unexpected request: {method} {path}")

    client = KevClient(transport=_mismatched_transport, one_question_per_request=True)
    predictor = gas_review_pr.build_kev_shadow_predictor(
        client,
        calibrated_temperature=1.0,
    )
    with pytest.raises(ValueError, match="Server temperature mismatch"):
        predictor(
            node_id="GAS-08",
            state={"step": 3},
            questions={"q_noul": {"type": "noul", "instructions": "check busy retry"}},
        )
    assert ("GET", "/v1/models") in calls

    # Also verify dispatch_review_pr_shadow isolates the mismatch error and preserves l2_result
    calls.clear()
    l2_result = {"label": "true", "status": "draft"}
    l2_before = copy.deepcopy(l2_result)
    outcome = gas_review_pr.dispatch_review_pr_shadow(
        "GAS-08",
        l2_result,
        kev_client=client,
        calibrated_temperature=1.0,
        state={"step": 3},
        questions={"q_noul": {"type": "noul", "instructions": "check busy retry"}},
        env={},
        benchmark_path=overlay.resolve_data_path("reports/phase1-lora-benchmark.json", repo_root=repo_root),
        review_pr_path=_resolve_real_review_pr(repo_root),
        repo_root=repo_root,
        background=False,
        timeout_seconds=2.0,
    )
    assert ("GET", "/v1/models") in calls
    assert outcome["ok"] is False
    assert outcome["shadow_error"] is not None
    assert "Server temperature mismatch" in outcome["shadow_error"]
    assert outcome["l2_result"] is l2_result
    assert l2_result == l2_before


@pytest.mark.parametrize("bad_temp", [None, 0.0, -1.0, 25.0])
def test_b2_missing_or_invalid_go_temperature_fails_closed_without_calling_kev(
    repo_root: Path,
    scratch_dir: Path,
    bad_temp: float | None,
) -> None:
    """Missing/invalid temperature in GO benchmark report must fail wiring gate & dispatch with 0 HTTP calls."""
    bad_report = _valid_synthetic_report()
    if bad_temp is None:
        bad_report["models"]["kev-4b"].pop("temperature", None)
    else:
        bad_report["models"]["kev-4b"]["temperature"] = bad_temp
    bench_file = scratch_dir / f"bad-temp-{bad_temp}.json"
    bench_file.write_text(json.dumps(bad_report, indent=2), encoding="utf-8")

    gate = gas_review_pr.verify_wiring_gate(
        benchmark_path=bench_file,
        review_pr_path=_resolve_real_review_pr(repo_root),
        repo_root=repo_root,
    )
    assert gate["allowed"] is False
    assert gate["ok"] is False
    assert gate["benchmark_ok"] is False
    assert gate["calibrated_temperature"] is None
    assert any("calibrated temperature" in e.lower() for e in gate["errors"])

    calls: list[tuple[str, str]] = []

    def _fail_if_called(
        method: str,
        path: str,
        payload: dict[str, Any] | None,
        timeout: float,
    ) -> dict[str, Any]:
        calls.append((method, path))
        raise AssertionError("KevClient must not be called when GO calibrated temperature is missing/invalid")

    client = KevClient(transport=_fail_if_called, one_question_per_request=True)
    l2_result = {"label": "true", "status": "draft"}
    l2_before = copy.deepcopy(l2_result)
    outcome = gas_review_pr.dispatch_review_pr_shadow(
        "GAS-08",
        l2_result,
        kev_client=client,
        state={"step": 3},
        questions={"q_noul": {"type": "noul", "instructions": "check busy retry"}},
        env={},
        benchmark_path=bench_file,
        review_pr_path=_resolve_real_review_pr(repo_root),
        repo_root=repo_root,
        background=False,
        timeout_seconds=2.0,
    )
    assert outcome["ok"] is False
    assert outcome["allowed"] is False
    assert outcome["dispatched"] is False
    assert calls == []
    assert outcome["l2_result"] is l2_result
    assert l2_result == l2_before
