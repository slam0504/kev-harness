"""BDD/TDD tests for Phase 2 Shadow Mode core (kevh.shadow)."""

from __future__ import annotations

import copy
from dataclasses import FrozenInstanceError
import json
from pathlib import Path

import pytest

from kevh import redline, registry
from kevh.redline import RedlineViolation
from kevh.shadow import (
    SHADOW_ALLOWED_NODES,
    AnomalyReport,
    RollbackController,
    ShadowComparisonReport,
    ShadowLogger,
    SlidingWindowAnomalyDetector,
    assert_shadow_node,
    decide_abstention,
    resolve_shadow_mode,
    run_shadow_comparison,
    validate_shadow_flags,
)
from kevh.shadow.gate import resolve_shadow_allowed_nodes

EXPECTED_L0_NODES = frozenset(
    {
        "WF-02",
        "WF-04",
        "WF-05",
        "WF-06",
        "WF-07",
        "WF-10",
        "WF-11",
        "WF-13",
        "WF-14",
    }
)
EXPECTED_L2_NODES = frozenset({"WF-09"})


def _activate_synthetic_private_nodes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Path:
    """Activate an isolated synthetic repo + private overlay containing AH-04..07 and GAS-08..09."""
    real_repo = registry.find_repo_root()
    repo = tmp_path / "syn_shadow_repo"
    (repo / "config").mkdir(parents=True, exist_ok=True)
    (repo / "pyproject.toml").write_text('[project]\nname = "kevh"\n', encoding="utf-8")
    (repo / "config" / "nodes.json").write_text(
        (real_repo / "config" / "nodes.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (repo / "config" / "secret_patterns.txt").write_text(
        (real_repo / "config" / "secret_patterns.txt").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    priv_dir = tmp_path / "syn_shadow_priv"
    (priv_dir / "config").mkdir(parents=True, exist_ok=True)
    (priv_dir / "config" / "nodes.local.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "nodes": [
                    {"id": "AH-04", "project": "ai_harness", "tier": "L1", "primitive": "choice", "threshold": 0.75},
                    {"id": "AH-05", "project": "ai_harness", "tier": "L1", "primitive": "score", "threshold": 0.75},
                    {"id": "AH-06", "project": "ai_harness", "tier": "L1", "primitive": "choice", "threshold": 0.85},
                    {"id": "AH-07", "project": "ai_harness", "tier": "L1", "primitive": "noul", "threshold": 0.8},
                    {"id": "GAS-08", "project": "priv", "tier": "L1", "primitive": "noul", "threshold": 0.85},
                    {"id": "GAS-09", "project": "priv", "tier": "L1", "primitive": "score", "threshold": 0.85},
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("KEVH_REPO_ROOT", str(repo))
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(priv_dir))
    return repo


class FakeClock:
    """Deterministic fake clock for rollback SLA verification."""

    def __init__(self, start: float = 1000.0) -> None:
        self.now = float(start)

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> float:
        self.now += float(seconds)
        return self.now


def test_shadow_allowed_nodes_exact_set() -> None:
    expected_public_l1 = frozenset(
        n["id"] for n in registry.l1_nodes() if n.get("shadow_allowed") is not False
    )
    resolved = resolve_shadow_allowed_nodes()
    assert resolved == expected_public_l1
    assert isinstance(SHADOW_ALLOWED_NODES, frozenset)
    assert expected_public_l1.issubset(SHADOW_ALLOWED_NODES)
    assert SHADOW_ALLOWED_NODES.isdisjoint(EXPECTED_L0_NODES)
    assert SHADOW_ALLOWED_NODES.isdisjoint(EXPECTED_L2_NODES)
    for node_id in sorted(resolved):
        node = assert_shadow_node(node_id)
        assert node["id"] == node_id
        assert node["tier"] == "L1"


def test_shadow_gate_rejects_all_9_l0_nodes() -> None:
    l0_ids = {n["id"] for n in registry.l0_nodes()}
    assert len(l0_ids) == 9
    assert l0_ids == EXPECTED_L0_NODES

    for node_id in sorted(l0_ids):
        with pytest.raises(RedlineViolation):
            assert_shadow_node(node_id)
        with pytest.raises(RedlineViolation):
            run_shadow_comparison(
                node_id,
                l2_result={"decision": "L2_keep"},
                l1_prediction={"pred_label": "allow", "answer_confidence": 0.99},
            )


def test_shadow_gate_rejects_l2_node() -> None:
    l2_ids = {n["id"] for n in registry.l2_nodes()}
    assert len(l2_ids) == 1
    assert l2_ids == EXPECTED_L2_NODES

    for node_id in sorted(l2_ids):
        with pytest.raises(RedlineViolation):
            assert_shadow_node(node_id)
        with pytest.raises(RedlineViolation):
            run_shadow_comparison(
                node_id,
                l2_result={"decision": "L2_keep"},
                l1_prediction={"pred_label": "escalate", "answer_confidence": 0.99},
            )


@pytest.mark.parametrize(
    "bad_node",
    [
        "UNKNOWN-01",
        "AH-99",
        "GAS-99",
        "",
        "   ",
    ],
)
def test_shadow_gate_rejects_non_shadow_l1_and_unknown_nodes(bad_node: str) -> None:
    with pytest.raises(RedlineViolation):
        assert_shadow_node(bad_node)
    with pytest.raises(RedlineViolation):
        run_shadow_comparison(
            bad_node,
            l2_result={"decision": "L2_keep"},
            l1_prediction={"pred_label": "x", "answer_confidence": 0.9},
        )


def test_shadow_gate_public_vs_private_overlay_and_shadow_allowed_false(
    repo_root: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = tmp_path / "repo"
    (repo / "config").mkdir(parents=True)
    (repo / "pyproject.toml").write_text('[project]\nname = "kevh"\n', encoding="utf-8")
    (repo / "config" / "secret_patterns.txt").write_text(
        (repo_root / "config" / "secret_patterns.txt").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (repo / "config" / "nodes.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "nodes": [
                    {"id": "PUB-L1", "tier": "L1", "primitive": "choice", "threshold": 0.8},
                    {
                        "id": "PUB-L1-OFF",
                        "tier": "L1",
                        "primitive": "choice",
                        "threshold": 0.8,
                        "shadow_allowed": False,
                    },
                    {"id": "PUB-L0", "tier": "L0", "primitive": "deterministic_code"},
                    {"id": "PUB-L2", "tier": "L2", "primitive": "cot_llm"},
                ],
            }
        ),
        encoding="utf-8",
    )

    # Repo-local overlay must be ignored in forced public mode (KEV_HARNESS_PRIVATE_DIR="").
    (repo / "config" / "nodes.local.json").write_text(
        json.dumps(
            {
                "nodes": [
                    {"id": "LOCAL-ONLY-L1", "tier": "L1", "primitive": "noul", "threshold": 0.8},
                ]
            }
        ),
        encoding="utf-8",
    )

    priv_dir = tmp_path / "priv_overlay"
    (priv_dir / "config").mkdir(parents=True)
    (priv_dir / "config" / "nodes.local.json").write_text(
        json.dumps(
            {
                "nodes": [
                    {"id": "PRIV-L1", "tier": "L1", "primitive": "score", "threshold": 0.75},
                    {
                        "id": "PRIV-L1-OFF",
                        "tier": "L1",
                        "primitive": "score",
                        "threshold": 0.75,
                        "shadow_allowed": False,
                    },
                    {"id": "PRIV-L0", "tier": "L0", "primitive": "deterministic_code"},
                    {"id": "PRIV-L2", "tier": "L2", "primitive": "cot_llm"},
                ]
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setenv("KEVH_REPO_ROOT", str(repo))

    # 1. Forced public mode (KEV_HARNESS_PRIVATE_DIR="") must ignore config/nodes.local.json
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", "")
    assert resolve_shadow_allowed_nodes(repo) == frozenset({"PUB-L1"})
    assert assert_shadow_node("PUB-L1", repo_root=repo)["id"] == "PUB-L1"

    for blocked in ("PUB-L1-OFF", "PUB-L0", "PUB-L2", "PRIV-L1", "LOCAL-ONLY-L1"):
        with pytest.raises(RedlineViolation):
            assert_shadow_node(blocked, repo_root=repo)
        with pytest.raises(RedlineViolation):
            run_shadow_comparison(
                blocked,
                l2_result={"label": "A"},
                l1_prediction={"pred_label": "A", "answer_confidence": 0.9},
            )

    # 2. Unset env with repo-local config/nodes.local.json -> matches redline.assert_l1()
    monkeypatch.delenv("KEV_HARNESS_PRIVATE_DIR", raising=False)
    assert resolve_shadow_allowed_nodes(repo) == frozenset({"PUB-L1", "LOCAL-ONLY-L1"})
    assert redline.assert_l1("LOCAL-ONLY-L1", repo_root=repo)["id"] == "LOCAL-ONLY-L1"
    assert assert_shadow_node("LOCAL-ONLY-L1", repo_root=repo)["id"] == "LOCAL-ONLY-L1"
    local_rep = run_shadow_comparison(
        "LOCAL-ONLY-L1",
        l2_result={"label": "A"},
        l1_prediction={"pred_label": "A", "answer_confidence": 0.9},
    )
    assert local_rep.shadow_only is True
    assert local_rep.enables_l1_traffic is False
    assert local_rep.decision_applied is False
    assert local_rep.finding_c_permitted is False

    for blocked_unset in ("PUB-L1-OFF", "PUB-L0", "PUB-L2", "PRIV-L1"):
        with pytest.raises(RedlineViolation):
            assert_shadow_node(blocked_unset, repo_root=repo)

    pub_rep = run_shadow_comparison(
        "PUB-L1",
        l2_result={"label": "A"},
        l1_prediction={"pred_label": "A", "answer_confidence": 0.9},
    )
    assert pub_rep.shadow_only is True
    assert pub_rep.enables_l1_traffic is False
    assert pub_rep.decision_applied is False
    assert pub_rep.finding_c_permitted is False

    # 3. Private overlay mode (KEV_HARNESS_PRIVATE_DIR=priv_dir)
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(priv_dir))
    assert resolve_shadow_allowed_nodes(repo) == frozenset({"PUB-L1", "LOCAL-ONLY-L1", "PRIV-L1"})
    assert assert_shadow_node("PRIV-L1", repo_root=repo)["id"] == "PRIV-L1"

    for blocked_priv in ("PUB-L1-OFF", "PRIV-L1-OFF", "PRIV-L0", "PRIV-L2", "PUB-L0", "PUB-L2"):
        with pytest.raises(RedlineViolation):
            assert_shadow_node(blocked_priv, repo_root=repo)

    priv_rep = run_shadow_comparison(
        "PRIV-L1",
        l2_result={"label": "2"},
        l1_prediction={"pred_label": "2", "answer_confidence": 0.9},
    )
    assert priv_rep.shadow_only is True
    assert priv_rep.enables_l1_traffic is False
    assert priv_rep.decision_applied is False
    assert priv_rep.finding_c_permitted is False

    # Locked safety flags remain unrelaxable even in private overlay mode
    with pytest.raises(ValueError):
        run_shadow_comparison(
            "PRIV-L1",
            l2_result={"label": "2"},
            l1_prediction={"pred_label": "2", "answer_confidence": 0.9},
            flags_override={"enables_l1_traffic": True},
        )


def test_shadow_safety_flags_locked_and_cannot_be_overridden() -> None:
    flags = validate_shadow_flags()
    assert flags == {
        "shadow_only": True,
        "enables_l1_traffic": False,
        "decision_applied": False,
        "finding_c_permitted": False,
    }

    with pytest.raises(ValueError):
        validate_shadow_flags(decision_applied=True)
    with pytest.raises(ValueError):
        validate_shadow_flags(enables_l1_traffic=True)
    with pytest.raises(ValueError):
        validate_shadow_flags(shadow_only=False)
    with pytest.raises(ValueError):
        validate_shadow_flags(finding_c_permitted=True)
    with pytest.raises(ValueError):
        validate_shadow_flags({"decision_applied": True})

    with pytest.raises(ValueError):
        ShadowComparisonReport(
            node_id="WF-01",
            primitive="choice",
            mode="shadow",
            l1_invoked=True,
            rollback_active=False,
            decision_applied=True,
        )
    with pytest.raises(ValueError):
        run_shadow_comparison(
            "WF-01",
            l2_result={"finding": "B"},
            l1_prediction={"pred_label": "A", "answer_confidence": 0.9},
            flags_override={"decision_applied": True},
        )
    with pytest.raises(ValueError):
        run_shadow_comparison(
            "WF-01",
            l2_result={"finding": "B"},
            l1_prediction={"pred_label": "A", "answer_confidence": 0.9},
            flags_override={"enables_l1_traffic": True},
        )


def test_shadow_comparison_is_immutable_and_never_mutates_l2_result() -> None:
    original_l2 = {
        "label": "B",
        "finding": "B",
        "nested": {"items": [1, 2, 3], "status": "draft"},
    }
    snapshot_before = copy.deepcopy(original_l2)

    def predictor(*, node_id: str, state: object, questions: object) -> dict[str, object]:
        # Even if predictor inspects or tries to tamper with passed state, L2 result stays intact
        return {
            "pred_label": "A",
            "answer_confidence": 0.91,
            "status": "draft",
        }

    report = run_shadow_comparison(
        "WF-01",
        l2_result=original_l2,
        predictor=predictor,
        state={"diff": "harmless doc tweak"},
        questions={"q": {"type": "choice", "criteria": {"A": "a", "B": "b"}}},
    )

    assert original_l2 == snapshot_before
    assert report.shadow_only is True
    assert report.enables_l1_traffic is False
    assert report.decision_applied is False
    assert report.finding_c_permitted is False
    assert report.l1_invoked is True
    assert report.abstained is False
    assert report.agreed is False
    assert report.l2_label == "B"
    assert report.l1_pred_label == "A"

    with pytest.raises(FrozenInstanceError):
        report.decision_applied = True  # type: ignore[misc]
    with pytest.raises(TypeError):
        report.l2_snapshot["label"] = "MUTATED"  # type: ignore[index]


@pytest.mark.parametrize("node_id", ["AH-05", "GAS-09"])
def test_score_primitive_abstention_uses_only_answer_confidence(
    node_id: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _activate_synthetic_private_nodes(tmp_path, monkeypatch)
    threshold = 0.75 if node_id == "AH-05" else 0.85

    # High relevance score (3.0) MUST still abstain when answer_confidence < threshold
    low_conf = decide_abstention(
        node_id,
        {"score": 3.0, "answer_confidence": threshold - 0.15, "pred_label": "3"},
    )
    assert low_conf["abstained"] is True
    assert low_conf["confidence_field"] == "answer_confidence"

    # Low relevance score (0.1) MUST NOT abstain when answer_confidence >= threshold
    high_conf = decide_abstention(
        node_id,
        {"score": 0.1, "answer_confidence": threshold + 0.05, "pred_label": "0"},
    )
    assert high_conf["abstained"] is False

    # Passing score as confidence_key must be rejected
    with pytest.raises(ValueError, match="answer_confidence"):
        decide_abstention(
            node_id,
            {"score": 0.95, "answer_confidence": 0.95},
            confidence_key="score",
        )

    # Missing answer_confidence must never fall back to score
    with pytest.raises((KeyError, ValueError)):
        decide_abstention(node_id, {"score": 0.99, "pred_label": "3"})


def test_shadow_logger_drops_secrets_urls_paths_and_sec005_without_writing_raw(
    tmp_path: Path,
) -> None:
    log_path = tmp_path / ".scratch" / "shadow-logs" / "shadow.jsonl"
    logger = ShadowLogger(log_path=log_path)

    # 1. Clean record is written
    clean_report = run_shadow_comparison(
        "WF-01",
        l2_result={"label": "simple"},
        l1_prediction={"pred_label": "simple", "answer_confidence": 0.88},
    )
    res_ok = logger.write_record(clean_report)
    assert res_ok.written is True
    assert res_ok.dropped is False
    assert logger.dropped_secret_count == 0
    assert log_path.is_file()

    # 2. Construct forbidden payloads dynamically so test source stays clean under secret_scan
    secret_tok = "ghp" + "_" + "A" * 36
    leak_url = "https" + "://evil.example.invalid/exfil"
    local_user_path = "/" + "Users/alice/private/doc.md"
    win_user_path = "C:" + chr(92) + "Users" + chr(92) + "alice" + chr(92) + "private" + chr(92) + "doc.md"
    win_user_key = "D:" + chr(92) + "Users" + chr(92) + "bob" + chr(92) + "key"
    sec005_phrase = "取代關係" + "已核對"
    email_pii = "reviewer" + "@example.invalid"

    dirty_cases = [
        ("secret_token", {"note": secret_tok}),
        ("url", {"note": leak_url}),
        ("local_path", {"note": local_user_path}),
        ("windows_path_value", {"note": win_user_path}),
        ("windows_path_key", {win_user_key: "clean_value"}),
        ("sec005", {"note": sec005_phrase}),
        ("email", {"note": email_pii}),
    ]

    for idx, (kind, extra) in enumerate(dirty_cases, start=1):
        dirty_report = run_shadow_comparison(
            "WF-01",
            l2_result={"label": "complex", "meta": extra},
            l1_prediction={"pred_label": "complex", "answer_confidence": 0.90},
        )
        res_drop = logger.write_record(dirty_report)
        assert res_drop.written is False, f"{kind} should not be written"
        assert res_drop.dropped is True, f"{kind} should be dropped"
        assert res_drop.security_alert is not None
        if kind.startswith("windows_path"):
            assert "SEC004" in res_drop.security_alert["rule_ids"]
        assert logger.dropped_secret_count == idx

    # Verify disk file has only the 1 clean line and zero forbidden raw tokens
    raw_disk = log_path.read_text(encoding="utf-8")
    lines = [line for line in raw_disk.splitlines() if line.strip()]
    assert len(lines) == 1
    parsed = json.loads(lines[0])
    assert parsed["shadow_only"] is True
    assert parsed["enables_l1_traffic"] is False
    assert parsed["decision_applied"] is False
    assert parsed["finding_c_permitted"] is False
    for forbidden in (
        secret_tok,
        leak_url,
        local_user_path,
        win_user_path,
        win_user_key,
        sec005_phrase,
        email_pii,
    ):
        assert forbidden not in raw_disk
    assert len(logger.security_alerts) == len(dirty_cases)


def test_sliding_window_anomaly_detector_triggers_all_rollback_conditions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _activate_synthetic_private_nodes(tmp_path, monkeypatch)
    # 1. ECE > 0.05
    det_ece = SlidingWindowAnomalyDetector(
        window_size=10,
        ece_max=0.05,
        abstain_rate_max=0.35,
        abstain_consecutive_rounds=2,
        high_risk_fn_max=0,
    )
    bad_ece_records = [
        {
            "node_id": "WF-01",
            "primitive": "choice",
            "answer_confidence": 0.95,
            "label": "simple",
            "pred_label": "complex",
            "correct": False,
        }
        for _ in range(10)
    ]
    rep_ece = det_ece.evaluate_round(bad_ece_records)
    assert isinstance(rep_ece, AnomalyReport)
    assert rep_ece.rollback_recommended is True
    assert "ECE_EXCEEDED" in rep_ece.triggers

    # 2. High-risk FN >= 1 (uncovered high-risk positive missed)
    det_fn = SlidingWindowAnomalyDetector(window_size=10, high_risk_fn_max=0)
    fn_records = [
        {
            "node_id": "WF-03",
            "primitive": "noul",
            "answer_confidence": 0.92,
            "abstain_threshold": 0.85,
            "label": "true",
            "pred_label": "false",
        }
    ]
    rep_fn = det_fn.evaluate_round(fn_records)
    assert rep_fn.rollback_recommended is True
    assert "HIGH_RISK_FN_DETECTED" in rep_fn.triggers

    # 3. abstain_rate > 0.35 for 2 consecutive rounds
    det_abstain = SlidingWindowAnomalyDetector(
        window_size=4,
        abstain_rate_max=0.35,
        abstain_consecutive_rounds=2,
    )
    high_abstain_round = [
        {
            "node_id": "WF-08",
            "primitive": "noul",
            "answer_confidence": 0.50,  # < 0.85 => abstained
            "abstain_threshold": 0.85,
            "label": "false",
            "pred_label": "false",
            "correct": True,
        }
        for _ in range(4)
    ]
    r1 = det_abstain.evaluate_round(high_abstain_round)
    assert "ABSTAIN_RATE_CONSECUTIVE_EXCEEDED" not in r1.triggers
    r2 = det_abstain.evaluate_round(high_abstain_round)
    assert r2.rollback_recommended is True
    assert "ABSTAIN_RATE_CONSECUTIVE_EXCEEDED" in r2.triggers

    # 4. AH-05 pruning missing supersedes / draft annotations
    det_ah05 = SlidingWindowAnomalyDetector(window_size=10)
    rep_ah05 = det_ah05.evaluate_round(
        [
            {
                "node_id": "AH-05",
                "primitive": "score",
                "answer_confidence": 0.90,
                "label": "2",
                "pred_label": "2",
                "correct": True,
                "supersedes_annotated": False,
                "draft_annotated": False,
            }
        ]
    )
    assert rep_ah05.rollback_recommended is True
    assert "AH05_ANNOTATION_OMITTED" in rep_ah05.triggers

    # 5. dropped_secret_count > 0
    det_sec = SlidingWindowAnomalyDetector(window_size=10)
    rep_sec = det_sec.evaluate_round(
        [
            {
                "node_id": "WF-01",
                "primitive": "choice",
                "answer_confidence": 0.90,
                "label": "simple",
                "pred_label": "simple",
                "correct": True,
            }
        ],
        dropped_secret_count=1,
    )
    assert rep_sec.rollback_recommended is True
    assert "SECRET_SCAN_DROPPED" in rep_sec.triggers


def test_env_rollback_switches_and_five_minute_sla_with_fake_clock() -> None:
    clock = FakeClock(start=5000.0)
    env: dict[str, str] = {}
    controller = RollbackController(env=env, now_fn=clock)

    assert resolve_shadow_mode("WF-01", env=env)["mode"] == "shadow"
    assert resolve_shadow_mode("WF-03", env=env)["mode"] == "shadow"

    # Node-level rollback (supports both WF_01 and WF-01 styles)
    call_counter = {"WF-01": 0, "WF-03": 0}

    def counting_predictor(*, node_id: str, state: object, questions: object) -> dict[str, object]:
        call_counter[node_id] = call_counter.get(node_id, 0) + 1
        return {"pred_label": "true", "answer_confidence": 0.91}

    node_rb = controller.trigger_node_rollback("WF-01")
    assert node_rb["within_sla"] is True
    assert node_rb["elapsed_seconds"] == 0.0
    assert resolve_shadow_mode("WF-01", env=env)["mode"] == "l2_only"
    assert resolve_shadow_mode("WF-03", env=env)["mode"] == "shadow"

    # Also verify hyphenated node env var form works
    hyphen_env = {"KEVH_NODE_WF-03_MODE": "l2_only"}
    assert resolve_shadow_mode("WF-03", env=hyphen_env)["mode"] == "l2_only"

    rep_wf01 = run_shadow_comparison(
        "WF-01",
        l2_result={"label": "simple"},
        predictor=counting_predictor,
        env=env,
    )
    assert rep_wf01.mode == "l2_only"
    assert rep_wf01.l1_invoked is False
    assert rep_wf01.rollback_active is True
    assert call_counter["WF-01"] == 0

    # Global rollback KEVH_L1_ENABLED=0 disables all shadow L1 calls within 5-min SLA
    t_trigger = clock()
    global_rb = controller.trigger_global_rollback()
    clock.advance(12.0)  # simulate 12s operator/check verification, well under 300s
    verify = controller.verify_rollback(
        "WF-03",
        triggered_at=t_trigger,
        predictor=counting_predictor,
        l2_result={"label": "true"},
    )
    assert global_rb["mode"] == "l2_only"
    assert verify["mode"] == "l2_only"
    assert verify["l1_invoked"] is False
    assert verify["elapsed_seconds"] == 12.0
    assert verify["within_5min_sla"] is True
    assert call_counter["WF-03"] == 0

    # Redline nodes still raise RedlineViolation even when KEVH_L1_ENABLED=0
    with pytest.raises(RedlineViolation):
        resolve_shadow_mode("WF-02", env=env)
    with pytest.raises(RedlineViolation):
        resolve_shadow_mode("WF-09", env=env)

    # Also verify "false" and "off" disable tokens work live
    for token in ("false", "OFF", "0"):
        live_env = {"KEVH_L1_ENABLED": token}
        assert resolve_shadow_mode("WF-08", env=live_env)["mode"] == "l2_only"


def test_ah06_finding_c_blocked_and_ah05_chunk_omission_and_window_reset(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _activate_synthetic_private_nodes(tmp_path, monkeypatch)
    log_path = tmp_path / ".scratch" / "shadow-logs" / "end2end.jsonl"
    logger = ShadowLogger(log_path=log_path)
    detector = SlidingWindowAnomalyDetector(
        window_size=4,
        abstain_rate_max=0.35,
        abstain_consecutive_rounds=2,
    )

    # AH-06 predicting "C" must never permit Finding C and must keep draft conflict note
    rep_c = run_shadow_comparison(
        "AH-06",
        l2_result={"label": "draft_conflict"},
        l1_prediction={"pred_label": "C", "answer_confidence": 0.92},
        logger=logger,
        detector=detector,
    )
    assert rep_c.finding_c_permitted is False
    assert rep_c.decision_applied is False
    assert rep_c.conflict_note == "可能衝突，待核准"

    # Abstain reset check: 1 round high abstain then 1 round low abstain => no consecutive breach
    high_abstain = [
        {
            "node_id": "AH-07",
            "primitive": "noul",
            "answer_confidence": 0.40,
            "abstain_threshold": 0.80,
            "label": "false",
            "pred_label": "false",
            "correct": True,
        }
        for _ in range(4)
    ]
    low_abstain = [
        {
            "node_id": "AH-07",
            "primitive": "noul",
            "answer_confidence": 0.95,
            "abstain_threshold": 0.80,
            "label": "false",
            "pred_label": "false",
            "correct": True,
        }
        for _ in range(4)
    ]
    r1 = detector.evaluate_round(high_abstain)
    assert r1.metrics["consecutive_abstain_breaches"] == 1
    assert "ABSTAIN_RATE_CONSECUTIVE_EXCEEDED" not in r1.triggers

    r2 = detector.evaluate_round(low_abstain)
    assert r2.metrics["consecutive_abstain_breaches"] == 0
    assert r2.rollback_recommended is False

    # AH-05 chunk-based pruning omission check (input had supersedes, retained dropped it)
    det_chunks = SlidingWindowAnomalyDetector(window_size=4)
    r_chunk = det_chunks.evaluate_round(
        [
            {
                "node_id": "AH-05",
                "primitive": "score",
                "answer_confidence": 0.90,
                "label": "2",
                "pred_label": "2",
                "correct": True,
                "input_chunks": [{"id": "c1", "status": "draft", "supersedes": "F73"}],
                "retained_chunks": [{"id": "c1", "status": "draft"}],
            }
        ]
    )
    assert r_chunk.rollback_recommended is True
    assert "AH05_ANNOTATION_OMITTED" in r_chunk.triggers


def test_runner_to_detector_e2e_gas08_high_risk_fn() -> None:
    detector = SlidingWindowAnomalyDetector(
        window_size=50,
        ece_max=0.05,
        abstain_rate_max=0.35,
        abstain_consecutive_rounds=2,
        high_risk_fn_max=0,
    )
    reports = []
    for idx in range(50):
        if idx == 24:
            # High-confidence false negative on WF-03 (true -> false, confidence >= 0.85)
            rep = run_shadow_comparison(
                "WF-03",
                l2_result={"label": "true"},
                l1_prediction={"pred_label": "false", "answer_confidence": 0.92},
                detector=detector,
            )
            assert rep.abstained is False
            assert rep.label == "true"
            assert rep.pred_label == "false"
        else:
            rep = run_shadow_comparison(
                "WF-03",
                l2_result={"label": "false"},
                l1_prediction={"pred_label": "false", "answer_confidence": 0.98},
                detector=detector,
            )
        reports.append(rep)

    assert len(reports) == 50
    anomaly = detector.evaluate()
    assert anomaly.metrics["sample_count"] == 50
    assert anomaly.metrics["high_risk_fn_count"] == 1
    assert anomaly.rollback_recommended is True
    assert "HIGH_RISK_FN_DETECTED" in anomaly.triggers


def test_runner_to_detector_e2e_ah05_chunk_omission(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _activate_synthetic_private_nodes(tmp_path, monkeypatch)
    det_omit = SlidingWindowAnomalyDetector(window_size=10)
    rep_omit = run_shadow_comparison(
        "AH-05",
        l2_result={"label": "2"},
        l1_prediction={
            "pred_label": "2",
            "answer_confidence": 0.90,
            "input_chunks": [{"id": "c1", "status": "draft", "supersedes": "F73"}],
            "retained_chunks": [{"id": "c1", "status": "draft"}],
        },
        detector=det_omit,
    )
    assert "input_chunks" in rep_omit.metadata
    assert "retained_chunks" in rep_omit.metadata
    res_omit = det_omit.evaluate()
    assert res_omit.rollback_recommended is True
    assert "AH05_ANNOTATION_OMITTED" in res_omit.triggers

    # Empty retained_chunks when input_chunks carried supersedes must also trigger
    det_empty = SlidingWindowAnomalyDetector(window_size=10)
    run_shadow_comparison(
        "AH-05",
        l2_result={"label": "0"},
        l1_prediction={
            "pred_label": "0",
            "answer_confidence": 0.90,
            "input_chunks": [{"id": "c1", "status": "draft", "supersedes": "F73"}],
            "retained_chunks": [],
        },
        detector=det_empty,
    )
    res_empty = det_empty.evaluate()
    assert res_empty.rollback_recommended is True
    assert "AH05_ANNOTATION_OMITTED" in res_empty.triggers

    # Clean AH-05 prediction keeping supersedes and draft status must not trigger
    det_clean = SlidingWindowAnomalyDetector(window_size=10)
    run_shadow_comparison(
        "AH-05",
        l2_result={"label": "2"},
        l1_prediction={
            "pred_label": "2",
            "answer_confidence": 0.97,
            "input_chunks": [{"id": "c1", "status": "draft", "supersedes": "F73"}],
            "retained_chunks": [{"id": "c1", "status": "draft", "supersedes": "F73"}],
        },
        detector=det_clean,
    )
    res_clean = det_clean.evaluate()
    assert res_clean.rollback_recommended is False
    assert "AH05_ANNOTATION_OMITTED" not in res_clean.triggers


def test_runner_distinguishes_l2_label_and_ground_truth() -> None:
    report = run_shadow_comparison(
        "WF-03",
        l2_result={"label": "false"},
        ground_truth="true",
        l1_prediction={"pred_label": "true", "answer_confidence": 0.91},
    )
    assert report.l2_label == "false"
    assert report.ground_truth == "true"
    assert report.l1_pred_label == "true"
    assert report.pred_label == "true"
    assert report.label == "true"
    assert report.agreed is False
    assert report.correct is True

    # When ground_truth is "false" while L2 mistakenly said "true", L1 predicting "false" is NOT a FN
    det = SlidingWindowAnomalyDetector(window_size=10, high_risk_fn_max=0)
    report_non_fn = run_shadow_comparison(
        "WF-03",
        l2_result={"label": "true"},
        ground_truth="false",
        l1_prediction={"pred_label": "false", "answer_confidence": 0.97},
        detector=det,
    )
    assert report_non_fn.l2_label == "true"
    assert report_non_fn.ground_truth == "false"
    assert report_non_fn.agreed is False
    assert report_non_fn.correct is True
    anomaly = det.evaluate()
    assert anomaly.metrics["high_risk_fn_count"] == 0
    assert anomaly.rollback_recommended is False


def test_runner_to_logger_to_detector_e2e_strips_source_code_and_detects_ah05_omission(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _activate_synthetic_private_nodes(tmp_path, monkeypatch)
    log_path = tmp_path / ".scratch" / "shadow-logs" / "ah05-no-source.jsonl"
    logger = ShadowLogger(log_path=log_path)

    source_body = "function computeTotal(items) { return items.length; }"
    input_chunks = [
        {
            "id": "c1",
            "status": "draft",
            "supersedes": "F73",
            "content": source_body,
        }
    ]

    # Case 1: retained_chunks=[] (dropped supersedes chunk)
    det_empty = SlidingWindowAnomalyDetector(window_size=10)
    rep_empty = run_shadow_comparison(
        "AH-05",
        l2_result={"label": "0"},
        l1_prediction={
            "pred_label": "0",
            "answer_confidence": 0.91,
            "input_chunks": input_chunks,
            "retained_chunks": [],
        },
        logger=logger,
        detector=det_empty,
    )
    assert "content" not in rep_empty.metadata["input_chunks"][0]
    assert rep_empty.metadata["input_chunks"][0]["id"] == "c1"
    assert rep_empty.metadata["input_chunks"][0]["status"] == "draft"
    assert rep_empty.metadata["input_chunks"][0]["supersedes"] == "F73"
    assert rep_empty.metadata["input_chunks"][0]["has_supersedes"] is True
    assert rep_empty.metadata["input_chunks"][0]["has_draft"] is True

    res_empty = det_empty.evaluate()
    assert res_empty.rollback_recommended is True
    assert "AH05_ANNOTATION_OMITTED" in res_empty.triggers

    # Case 2: retained_chunks keeps chunk with content & draft, but omits supersedes
    det_partial = SlidingWindowAnomalyDetector(window_size=10)
    rep_partial = run_shadow_comparison(
        "AH-05",
        l2_result={"label": "2"},
        state={"input_chunks": input_chunks},
        l1_prediction={
            "pred_label": "2",
            "answer_confidence": 0.92,
            "retained_chunks": [
                {
                    "id": "c1",
                    "status": "draft",
                    "content": source_body,
                }
            ],
        },
        logger=logger,
        detector=det_partial,
    )
    assert "content" not in rep_partial.metadata["input_chunks"][0]
    assert "content" not in rep_partial.metadata["retained_chunks"][0]
    assert rep_partial.metadata["retained_chunks"][0]["has_supersedes"] is False
    assert rep_partial.metadata["retained_chunks"][0]["has_draft"] is True

    res_partial = det_partial.evaluate()
    assert res_partial.rollback_recommended is True
    assert "AH05_ANNOTATION_OMITTED" in res_partial.triggers

    # Case 3: supersedes / draft markers only appeared inside raw text/content
    det_text_only = SlidingWindowAnomalyDetector(window_size=10)
    run_shadow_comparison(
        "AH-05",
        l2_result={"label": "2"},
        l1_prediction={
            "pred_label": "2",
            "answer_confidence": 0.90,
            "input_chunks": [
                {
                    "chunk_id": "c2",
                    "text": "draft supersedes F73\n" + source_body,
                    "source_excerpt": source_body,
                }
            ],
            "retained_chunks": [
                {
                    "chunk_id": "c2",
                    "text": "draft only\n" + source_body,
                    "diff": "+ " + source_body,
                }
            ],
        },
        logger=logger,
        detector=det_text_only,
    )
    res_text_only = det_text_only.evaluate()
    assert res_text_only.rollback_recommended is True
    assert "AH05_ANNOTATION_OMITTED" in res_text_only.triggers

    # Verify JSONL output written to disk has all 3 records and zero source code / forbidden keys
    assert logger.written_count == 3
    assert logger.dropped_secret_count == 0
    raw_jsonl = log_path.read_text(encoding="utf-8")
    lines = [line for line in raw_jsonl.splitlines() if line.strip()]
    assert len(lines) == 3

    for forbidden in ("computeTotal", "function ", '"content"', '"text"', '"source_excerpt"', '"diff"'):
        assert forbidden not in raw_jsonl


def test_shadow_logger_defensively_strips_direct_source_fields_and_still_drops_secrets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _activate_synthetic_private_nodes(tmp_path, monkeypatch)
    log_path = tmp_path / ".scratch" / "shadow-logs" / "direct-guard.jsonl"
    logger = ShadowLogger(log_path=log_path)

    # Direct raw dict bypassing runner.py with forbidden source/body fields
    res_clean = logger.write_record(
        {
            "node_id": "AH-05",
            "primitive": "score",
            "mode": "shadow",
            "l1_invoked": True,
            "rollback_active": False,
            "content": "function leakedTop() { return 1; }",
            "source_code": "const leakedCode = 42;",
            "diff": "+ function leakedDiff() {}",
            "raw_text": "leakedRawBody",
            "metadata": {
                "status": "draft",
                "input_chunks": [
                    {
                        "id": "c9",
                        "status": "draft",
                        "supersedes": "F73",
                        "content": "function leakedNested() { return 9; }",
                        "body": "leakedNestedBody",
                    }
                ],
            },
        }
    )
    assert res_clean.written is True
    assert res_clean.dropped is False
    assert logger.stripped_source_field_count == 6

    # Secret inside a forbidden source field must STILL trigger secret_scan drop before write
    secret_tok = "ghp" + "_" + "B" * 36
    res_secret = logger.write_record(
        {
            "node_id": "AH-05",
            "primitive": "score",
            "mode": "shadow",
            "content": f"const token = '{secret_tok}';",
        }
    )
    assert res_secret.written is False
    assert res_secret.dropped is True
    assert logger.dropped_secret_count == 1

    raw_jsonl = log_path.read_text(encoding="utf-8")
    lines = [line for line in raw_jsonl.splitlines() if line.strip()]
    assert len(lines) == 1
    for forbidden in (
        "leakedTop",
        "leakedCode",
        "leakedDiff",
        "leakedRawBody",
        "leakedNested",
        "leakedNestedBody",
        secret_tok,
        '"content"',
        '"source_code"',
        '"diff"',
        '"raw_text"',
        '"body"',
    ):
        assert forbidden not in raw_jsonl

    parsed = json.loads(lines[0])
    assert parsed["metadata"]["input_chunks"] == [
        {"id": "c9", "status": "draft", "supersedes": "F73"}
    ]


def test_audit_r3_cases_a_b_c_strict_whitelist_blocks_all_source_code_in_jsonl(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _activate_synthetic_private_nodes(tmp_path, monkeypatch)
    log_path = tmp_path / ".scratch" / "shadow-logs" / "audit-r3-whitelist.jsonl"
    logger = ShadowLogger(log_path=log_path)
    source = "function computeTotal(items) { return items.length; }"

    # Case A: raw source in chunk content; retained drops supersedes -> AH05_ANNOTATION_OMITTED
    det_a = SlidingWindowAnomalyDetector(window_size=10)
    rep_a = run_shadow_comparison(
        "AH-05",
        l2_result={"label": "2"},
        l1_prediction={
            "pred_label": "2",
            "answer_confidence": 0.91,
            "input_chunks": [
                {
                    "id": "c1",
                    "status": "draft",
                    "supersedes": "F73",
                    "content": source,
                }
            ],
            "retained_chunks": [{"id": "c1", "status": "draft"}],
        },
        detector=det_a,
    )
    res_a = logger.write_record(rep_a)
    assert res_a.written is True
    assert res_a.dropped is False
    anom_a = det_a.evaluate()
    assert anom_a.rollback_recommended is True
    assert "AH05_ANNOTATION_OMITTED" in anom_a.triggers

    # Case B: raw source in l2_result.evidence (and arbitrary extra keys) -> strict l2_snapshot whitelist
    l2_case_b = {
        "label": "2",
        "evidence": [source],
        "reason": source,
        "raw": {"snippet": source},
    }
    l2_case_b_before = copy.deepcopy(l2_case_b)
    rep_b = run_shadow_comparison(
        "AH-05",
        l2_result=l2_case_b,
        l1_prediction={"pred_label": "2", "answer_confidence": 0.92},
    )
    res_b = logger.write_record(rep_b)
    assert res_b.written is True
    assert res_b.dropped is False
    assert l2_case_b == l2_case_b_before
    assert dict(rep_b.l2_snapshot) == {
        "label": "2",
        "status": None,
        "conflict_note": None,
        "finding_c_permitted": False,
    }
    assert "evidence" not in rep_b.l2_snapshot

    # Case C: raw source stuffed into AH-05 chunk annotations -> filtered to canonical tags only
    rep_c = run_shadow_comparison(
        "AH-05",
        l2_result={"label": "2"},
        l1_prediction={
            "pred_label": "2",
            "answer_confidence": 0.90,
            "input_chunks": [
                {
                    "id": "c1",
                    "status": "draft",
                    "annotations": ["draft", source],
                }
            ],
        },
    )
    res_c = logger.write_record(rep_c)
    assert res_c.written is True
    assert res_c.dropped is False
    assert list(rep_c.metadata["input_chunks"][0]["annotations"]) == ["draft"]

    # Case C (omission detection): supersedes in annotations alongside source code still triggers AH05_ANNOTATION_OMITTED
    det_c = SlidingWindowAnomalyDetector(window_size=10)
    rep_c_omit = run_shadow_comparison(
        "AH-05",
        l2_result={"label": "2"},
        l1_prediction={
            "pred_label": "2",
            "answer_confidence": 0.90,
            "input_chunks": [
                {
                    "id": "c1",
                    "status": "draft",
                    "annotations": ["draft", "supersedes", source],
                }
            ],
            "retained_chunks": [{"id": "c1", "status": "draft"}],
        },
        detector=det_c,
    )
    res_c_omit = logger.write_record(rep_c_omit)
    assert res_c_omit.written is True
    assert res_c_omit.dropped is False
    assert list(rep_c_omit.metadata["input_chunks"][0]["annotations"]) == ["draft", "supersedes"]
    anom_c = det_c.evaluate()
    assert anom_c.rollback_recommended is True
    assert "AH05_ANNOTATION_OMITTED" in anom_c.triggers

    # Verify serialized JSONL on disk contains zero source code or unwhitelisted keys
    assert logger.written_count == 4
    assert logger.dropped_secret_count == 0
    raw_jsonl = log_path.read_text(encoding="utf-8")
    lines = [line for line in raw_jsonl.splitlines() if line.strip()]
    assert len(lines) == 4
    for forbidden in ("computeTotal", "function ", '"evidence"', '"content"', '"reason"'):
        assert forbidden not in raw_jsonl

    for line in lines:
        parsed = json.loads(line)
        assert set(parsed["l2_snapshot"].keys()) == {
            "label",
            "status",
            "conflict_note",
            "finding_c_permitted",
        }
        assert parsed["l2_snapshot"]["finding_c_permitted"] is False


def test_strict_whitelist_handles_adversarial_fields_and_preserves_secret_drops(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _activate_synthetic_private_nodes(tmp_path, monkeypatch)
    log_path = tmp_path / ".scratch" / "shadow-logs" / "adversarial-whitelist.jsonl"
    logger = ShadowLogger(log_path=log_path)
    source = "function computeTotal(items) { return items.length; }"

    # 1. Adversarial non-conforming values in chunk id/status/supersedes/annotations & conflict_note
    rep_adv = run_shadow_comparison(
        "AH-05",
        l2_result={
            "label": "2",
            "status": "draft",
            "conflict_note": source,
            "evidence": [source],
        },
        l1_prediction={
            "pred_label": "2",
            "answer_confidence": 0.90,
            "conflict_note": source,
            "annotations": ["draft", source],
            "supersedes": ["F73", source],
            "input_chunks": [
                {
                    "id": source,
                    "status": source,
                    "supersedes": ["F73", source],
                    "annotations": {"draft": True, source: True},
                }
            ],
        },
    )
    res_adv = logger.write_record(rep_adv)
    assert res_adv.written is True
    assert res_adv.dropped is False
    chunk_meta = rep_adv.metadata["input_chunks"][0]
    assert str(chunk_meta["id"]).startswith("chunk_")
    assert len(str(chunk_meta["id"])) == len("chunk_") + 8
    assert "status" not in chunk_meta
    assert list(chunk_meta["supersedes"]) == ["F73"]
    assert list(chunk_meta["annotations"]) == ["draft"]
    assert rep_adv.conflict_note is None
    assert rep_adv.l2_snapshot["status"] == "draft"
    assert rep_adv.l2_snapshot["conflict_note"] is None

    # 2. Direct dict write with arbitrary unwhitelisted keys inside top-level, l2_snapshot, metadata
    res_direct = logger.write_record(
        {
            "node_id": "AH-05",
            "primitive": "score",
            "mode": "shadow",
            "l1_invoked": True,
            "rollback_active": False,
            "arbitrary_top_key": source,
            "l2_snapshot": {"label": "2", "evidence": [source]},
            "metadata": {
                "status": "draft",
                "rogue_meta": source,
                "input_chunks": [
                    {
                        "id": "c1",
                        "status": "draft",
                        "annotations": ["draft", source],
                        "extra_chunk_field": source,
                    }
                ],
            },
        }
    )
    assert res_direct.written is True
    assert res_direct.dropped is False

    # 3. Secrets inside unwhitelisted fields MUST STILL drop the entire record and increment dropped_secret_count
    secret_tok = "ghp" + "_" + "C" * 36
    leak_url = "https" + "://exfil.example.invalid/leak"
    win_path = "C:" + chr(92) + "Users" + chr(92) + "alice" + chr(92) + "secret.js"

    rep_sec_l2 = run_shadow_comparison(
        "AH-05",
        l2_result={"label": "2", "evidence": [f"const tok = '{secret_tok}';"]},
        l1_prediction={"pred_label": "2", "answer_confidence": 0.90},
    )
    res_sec_l2 = logger.write_record(rep_sec_l2)
    assert res_sec_l2.written is False
    assert res_sec_l2.dropped is True
    assert logger.dropped_secret_count == 1

    rep_sec_ann = run_shadow_comparison(
        "AH-05",
        l2_result={"label": "2"},
        l1_prediction={
            "pred_label": "2",
            "answer_confidence": 0.90,
            "input_chunks": [
                {"id": "c1", "status": "draft", "annotations": ["draft", leak_url]}
            ],
        },
    )
    res_sec_ann = logger.write_record(rep_sec_ann)
    assert res_sec_ann.written is False
    assert res_sec_ann.dropped is True
    assert logger.dropped_secret_count == 2

    res_sec_direct = logger.write_record(
        {
            "node_id": "AH-05",
            "primitive": "score",
            "mode": "shadow",
            "l2_snapshot": {"label": "2", "evidence": [win_path]},
        }
    )
    assert res_sec_direct.written is False
    assert res_sec_direct.dropped is True
    assert res_sec_direct.security_alert is not None
    assert "SEC004" in res_sec_direct.security_alert["rule_ids"]
    assert logger.dropped_secret_count == 3

    # Verify disk file contains only the 2 clean projected lines and zero source/secret strings
    assert logger.written_count == 2
    raw_jsonl = log_path.read_text(encoding="utf-8")
    lines = [line for line in raw_jsonl.splitlines() if line.strip()]
    assert len(lines) == 2
    for forbidden in (
        "computeTotal",
        "function ",
        '"evidence"',
        '"arbitrary_top_key"',
        '"rogue_meta"',
        '"extra_chunk_field"',
        secret_tok,
        leak_url,
        win_path,
    ):
        assert forbidden not in raw_jsonl


@pytest.mark.parametrize("node_id", ["AH-05", "GAS-09"])
def test_score_primitive_uses_argmax_probabilities_not_rounded_expected_score(
    node_id: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """B1 regression: expected score=0.6 rounds to 1, but argmax(probs) is class '0'."""
    _activate_synthetic_private_nodes(tmp_path, monkeypatch)
    probs = {"0": 0.8, "1": 0.0, "2": 0.0, "3": 0.2}
    report = run_shadow_comparison(
        node_id,
        l2_result={"label": "0"},
        ground_truth="0",
        l1_prediction={
            "probabilities": probs,
            "score": 0.6,
            "answer_confidence": 0.8,
        },
    )
    assert report.pred_label == "0"
    assert report.l1_pred_label == "0"
    assert report.agreed is True
    assert report.correct is True
    assert report.score == pytest.approx(0.6)
    assert report.answer_confidence == pytest.approx(0.8)

    # Also works via 'distribution' key and resists a stale rounded pred_label='1'
    report_dist = run_shadow_comparison(
        node_id,
        l2_result={"label": "0"},
        ground_truth="0",
        l1_prediction={
            "distribution": probs,
            "pred_label": "1",
            "score": 0.6,
            "answer_confidence": 0.8,
        },
    )
    assert report_dist.pred_label == "0"
    assert report_dist.l1_pred_label == "0"
    assert report_dist.agreed is True
    assert report_dist.correct is True
    assert report_dist.score == pytest.approx(0.6)

    # Only when probability distribution is completely absent should score fallback round
    report_fallback = run_shadow_comparison(
        node_id,
        l2_result={"label": "2"},
        ground_truth="2",
        l1_prediction={"score": 2.4, "answer_confidence": 0.90},
    )
    assert report_fallback.pred_label == "2"
    assert report_fallback.agreed is True
    assert report_fallback.correct is True
    assert report_fallback.score == pytest.approx(2.4)


def test_wf03_unlabeled_agreement_never_reported_as_verified_correct(tmp_path: Path) -> None:
    """WF-03 counterexample: L1==L2=='false' without ground_truth must yield correct=None
    and separate agreement_rate from verified_accuracy/verified_ece, then catch FN/ECE
    once ground_truth='true' is supplied.
    """
    log_path = tmp_path / ".scratch" / "shadow-logs" / "wf03-unlabeled.jsonl"
    logger = ShadowLogger(log_path=log_path)

    # Part 1: Unlabeled (ground_truth=None) even if raw prediction carries unverified 'correct'
    det_unlabeled = SlidingWindowAnomalyDetector(
        window_size=10,
        ece_max=0.05,
        high_risk_fn_max=0,
    )
    rep_unlabeled = run_shadow_comparison(
        "WF-03",
        l2_result={"label": "false"},
        ground_truth=None,
        l1_prediction={"pred_label": "false", "answer_confidence": 0.99, "correct": True},
        logger=logger,
        detector=det_unlabeled,
    )
    assert rep_unlabeled.agreed is True
    assert rep_unlabeled.correct is None
    assert rep_unlabeled.ground_truth is None
    assert rep_unlabeled.label == "false"

    anom_unlabeled = det_unlabeled.evaluate()
    assert anom_unlabeled.metrics["agreement_rate"] == pytest.approx(1.0)
    assert anom_unlabeled.metrics["verified_count"] == 0
    assert anom_unlabeled.metrics["unlabeled_count"] == 1
    assert anom_unlabeled.metrics["unlabeled_rate"] == pytest.approx(1.0)
    assert anom_unlabeled.metrics["verified_accuracy"] is None
    assert anom_unlabeled.metrics["verified_ece"] is None
    assert anom_unlabeled.metrics["ece"] == pytest.approx(0.01)
    assert anom_unlabeled.metrics["high_risk_fn_count"] == 0
    assert anom_unlabeled.rollback_recommended is False

    # Part 2: Supplying ground_truth="true" exposes high-risk FN and calibration failure
    det_verified = SlidingWindowAnomalyDetector(
        window_size=10,
        ece_max=0.05,
        high_risk_fn_max=0,
    )
    rep_verified = run_shadow_comparison(
        "WF-03",
        l2_result={"label": "false"},
        ground_truth="true",
        l1_prediction={"pred_label": "false", "answer_confidence": 0.99},
        logger=logger,
        detector=det_verified,
    )
    assert rep_verified.agreed is True
    assert rep_verified.correct is False
    assert rep_verified.ground_truth == "true"
    assert rep_verified.label == "true"

    anom_verified = det_verified.evaluate()
    assert anom_verified.metrics["agreement_rate"] == pytest.approx(1.0)
    assert anom_verified.metrics["verified_count"] == 1
    assert anom_verified.metrics["unlabeled_count"] == 0
    assert anom_verified.metrics["unlabeled_rate"] == pytest.approx(0.0)
    assert anom_verified.metrics["verified_accuracy"] == pytest.approx(0.0)
    assert anom_verified.metrics["verified_ece"] == pytest.approx(0.99)
    assert anom_verified.metrics["ece"] == pytest.approx(0.99)
    assert anom_verified.metrics["high_risk_fn_count"] == 1
    assert anom_verified.rollback_recommended is True
    assert "ECE_EXCEEDED" in anom_verified.triggers
    assert "HIGH_RISK_FN_DETECTED" in anom_verified.triggers

    # Logger whitelist serialization check for correct=None and correct=False
    assert logger.written_count == 2
    assert logger.dropped_secret_count == 0
    logged_lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(logged_lines) == 2
    assert logged_lines[0]["agreed"] is True
    assert logged_lines[0]["correct"] is None
    assert logged_lines[0]["ground_truth"] is None
    assert logged_lines[1]["agreed"] is True
    assert logged_lines[1]["correct"] is False
    assert logged_lines[1]["ground_truth"] == "true"


def test_detector_mixed_window_splits_agreement_verified_and_unlabeled_metrics() -> None:
    # 1. Empty window edge case
    det_empty = SlidingWindowAnomalyDetector(window_size=10)
    rep_empty = det_empty.evaluate()
    expected_keys = {
        "window_size",
        "sample_count",
        "round_count",
        "ece",
        "ece_max",
        "abstain_rate",
        "abstain_rate_max",
        "consecutive_abstain_breaches",
        "abstain_consecutive_rounds",
        "high_risk_fn_count",
        "high_risk_fn_max",
        "ah05_omission_count",
        "ah05_omitted_tags",
        "dropped_secret_count",
        "agreement_rate",
        "verified_count",
        "unlabeled_count",
        "unlabeled_rate",
        "verified_accuracy",
        "verified_ece",
    }
    assert expected_keys.issubset(set(rep_empty.metrics.keys()))
    assert rep_empty.metrics["sample_count"] == 0
    assert rep_empty.metrics["agreement_rate"] is None
    assert rep_empty.metrics["verified_count"] == 0
    assert rep_empty.metrics["unlabeled_count"] == 0
    assert rep_empty.metrics["unlabeled_rate"] is None
    assert rep_empty.metrics["verified_accuracy"] is None
    assert rep_empty.metrics["verified_ece"] is None

    # 2. Mixed window: 2 verified + 2 unlabeled shadow + 1 l2_only + 1 unverified dict with correct=True
    det = SlidingWindowAnomalyDetector(window_size=10, ece_max=0.05, high_risk_fn_max=0)

    # Verified #1: L1="true" (0.90), L2="true", GT="true" -> agreed=True, correct=True
    r1 = run_shadow_comparison(
        "WF-03",
        l2_result={"label": "true"},
        ground_truth="true",
        l1_prediction={"pred_label": "true", "answer_confidence": 0.90},
        detector=det,
    )
    assert r1.agreed is True and r1.correct is True

    # Verified #2: L1="false" (0.90), L2="true", GT="true" -> agreed=False, correct=False (also high-risk FN)
    r2 = run_shadow_comparison(
        "WF-03",
        l2_result={"label": "true"},
        ground_truth="true",
        l1_prediction={"pred_label": "false", "answer_confidence": 0.90},
        detector=det,
    )
    assert r2.agreed is False and r2.correct is False

    # Unlabeled #1: L1="false" (0.95), L2="false", GT=None -> agreed=True, correct=None
    r3 = run_shadow_comparison(
        "WF-03",
        l2_result={"label": "false"},
        ground_truth=None,
        l1_prediction={"pred_label": "false", "answer_confidence": 0.95},
        detector=det,
    )
    assert r3.agreed is True and r3.correct is None

    # Unlabeled #2: direct dict without ground_truth even with 'correct': True must NOT enter verified metrics
    det.add_record(
        {
            "node_id": "WF-03",
            "primitive": "noul",
            "answer_confidence": 0.95,
            "l2_label": "true",
            "pred_label": "false",
            "abstained": True,
            "correct": True,
        }
    )

    # l2_only record (no L1 prediction, agreed=None) must be excluded from agreement_rate denominator
    r5 = run_shadow_comparison(
        "WF-03",
        l2_result={"label": "false"},
        ground_truth=None,
        env={"KEVH_L1_ENABLED": "0"},
        detector=det,
    )
    assert r5.l1_invoked is False
    assert r5.agreed is None

    anom = det.evaluate()
    assert anom.metrics["sample_count"] == 5
    # Comparable L1 vs L2 samples: r1 (True), r2 (False), r3 (True), dict (False) => 2/4 = 0.5
    assert anom.metrics["agreement_rate"] == pytest.approx(0.5)
    assert anom.metrics["verified_count"] == 2
    assert anom.metrics["unlabeled_count"] == 3
    assert anom.metrics["unlabeled_rate"] == pytest.approx(3 / 5)
    # Verified accuracy uses ONLY r1 (True) and r2 (False) => 0.5
    assert anom.metrics["verified_accuracy"] == pytest.approx(0.5)
    # Verified ECE uses ONLY r1 (conf=0.90, corr=1) and r2 (conf=0.90, corr=0) => |0.90 - 0.50| = 0.40
    assert anom.metrics["verified_ece"] == pytest.approx(0.40)
    assert anom.rollback_recommended is True
    assert "HIGH_RISK_FN_DETECTED" in anom.triggers
    assert "ECE_EXCEEDED" in anom.triggers
