"""Tests for kevh.redline L0/L2 guards and semantic L0 term scanning."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from kevh import registry
from kevh.redline import (
    RedlineViolation,
    assert_l1,
    assert_no_l0_terms,
    scan_text_for_l0_terms,
)

EXPECTED_L0_IDS = {
    "WF-02",
    "WF-04",
    "WF-05",
    "WF-06",
    "WF-07",
    "WF-10",
    "WF-11",
    "WF-13",
    "WF-14",
    "AH-01",
    "AH-02",
    "AH-03",
    "AH-08",
    "AH-09",
    "GAS-01",
    "GAS-02",
    "GAS-03",
    "GAS-04",
    "GAS-05",
    "GAS-06",
    "GAS-07",
}

EXPECTED_L1_IDS = {
    "WF-01",
    "WF-03",
    "WF-08",
    "WF-12",
    "WF-15",
    "AH-04",
    "AH-05",
    "AH-06",
    "AH-07",
    "GAS-08",
    "GAS-09",
}

EXPECTED_L2_IDS = {"WF-09", "AH-10"}


def test_assert_l1_rejects_all_21_l0_nodes() -> None:
    l0 = registry.l0_nodes()
    l0_ids = {node["id"] for node in l0}
    assert len(l0) == 21
    assert l0_ids == EXPECTED_L0_IDS

    for node_id in sorted(l0_ids):
        with pytest.raises(RedlineViolation, match=node_id):
            assert_l1(node_id)


def test_assert_l1_rejects_both_l2_nodes() -> None:
    l2 = registry.l2_nodes()
    l2_ids = {node["id"] for node in l2}
    assert len(l2) == 2
    assert l2_ids == EXPECTED_L2_IDS

    for node_id in sorted(l2_ids):
        with pytest.raises(RedlineViolation, match=node_id):
            assert_l1(node_id)


@pytest.mark.parametrize(
    "bad_node_id",
    [
        "",
        "   ",
        "UNKNOWN-01",
        "WF-00",
        "WF-99",
        "AH-99",
        "GAS-99",
        "wf-01",
        None,
        123,
    ],
)
def test_assert_l1_rejects_unknown_or_invalid_nodes(bad_node_id: object) -> None:
    with pytest.raises(RedlineViolation):
        assert_l1(bad_node_id)  # type: ignore[arg-type]


def test_assert_l1_allows_all_11_l1_nodes() -> None:
    l1 = registry.l1_nodes()
    l1_ids = {node["id"] for node in l1}
    assert len(l1) == 11
    assert l1_ids == EXPECTED_L1_IDS

    for node_id in sorted(l1_ids):
        node = assert_l1(node_id)
        assert isinstance(node, dict)
        assert node["id"] == node_id
        assert node["tier"] == "L1"
        assert node["primitive"] in {"choice", "noul", "score"}


@pytest.mark.parametrize(
    ("sample_text", "expected_category", "expected_term"),
    [
        ("Check user permission before mutation.", "permission", "permission"),
        ("Process monthly payment ledger.", "payment", "payment"),
        ("Transition workflow state directly.", "state", "state"),
        ("Acquire write lock for record.", "lock", "lock"),
        ("Verify SHA-256 hash integrity.", "hash", "hash"),
        ("Mark ruling as approved automatically.", "approved", "approved"),
        ("Call indexedDB.deleteDatabase on cache.", "destructive_data", "deleteDatabase"),
        ("Invoke objectStore.clear() during reset.", "destructive_data", "objectStore.clear"),
        ("本模組涉及金流結算邏輯。", "payment", "金流"),
        ("繞過寫入鎖直接覆寫資料。", "lock", "寫入鎖"),
        ("交由模型處理權限核放。", "permission", "權限核放"),
        ("允許批次刪資料以清空間。", "destructive_data", "批次刪資料"),
        ("直接改寫核心狀態機條件。", "state", "狀態機"),
        ("以模型取代雜湊校驗流程。", "hash", "雜湊校驗"),
        ("禁止越權核准草案條目。", "approved", "正式核准"),
    ],
)
def test_scan_text_for_l0_terms_detects_redlines(
    sample_text: str,
    expected_category: str,
    expected_term: str,
) -> None:
    hits = scan_text_for_l0_terms(sample_text)
    assert hits, f"Expected hit for {sample_text!r}"
    assert any(
        h["category"] == expected_category and h["term"] == expected_term
        for h in hits
    ), f"Expected ({expected_category}, {expected_term}) in {hits}"
    for hit in hits:
        assert hit["line"] == 1
        assert hit["start"] < hit["end"]
        assert isinstance(hit["match"], str) and hit["match"]

    with pytest.raises(RedlineViolation):
        assert_no_l0_terms(sample_text)


@pytest.mark.parametrize(
    ("term", "expected_category"),
    [
        ("permission", "permission"),
        ("payment", "payment"),
        ("state", "state"),
        ("lock", "lock"),
        ("hash", "hash"),
        ("approved", "approved"),
    ],
)
def test_scan_text_for_l0_terms_detects_cjk_adjacent_required_terms(
    term: str,
    expected_category: str,
) -> None:
    sample_text = f"請檢查{term}後執行"
    hits = scan_text_for_l0_terms(sample_text)
    assert hits, f"Expected hit for CJK-adjacent term {term!r} in {sample_text!r}"
    assert any(
        h["category"] == expected_category and h["term"] == term and h["match"] == term
        for h in hits
    ), f"Expected ({expected_category}, {term}) in {hits}"
    with pytest.raises(RedlineViolation):
        assert_no_l0_terms(sample_text)


def test_scan_text_for_l0_terms_public_mode_ignores_overlay_and_private_overlay_extends(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = tmp_path / "repo"
    (repo / "config").mkdir(parents=True)
    (repo / "pyproject.toml").write_text('[project]\nname = "kevh"\n', encoding="utf-8")

    priv_dir = tmp_path / "priv"
    (priv_dir / "config").mkdir(parents=True)
    (priv_dir / "config" / "redline.local.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "l0_identifiers": [
                    "privCheckPerm_",
                    {"term": "PRIV_PERM_MAP", "category": "permission"},
                    {"term": "PRIV_FENCE_", "category": "lock", "prefix": True},
                    "私密核准",
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    overlay_samples = [
        ("請呼叫privCheckPerm_函式。", "l0_identifier", "privCheckPerm_"),
        ("請檢查PRIV_PERM_MAP設定。", "permission", "PRIV_PERM_MAP"),
        ("請勿修改PRIV_FENCE_WRITERS_常數。", "lock", "PRIV_FENCE_"),
        ("不可交由模型處理私密核准。", "l0_identifier", "私密核准"),
    ]

    # Public mode (KEV_HARNESS_PRIVATE_DIR="") must NOT detect synthetic private identifiers.
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", "")
    for sample_text, _cat, _term in overlay_samples:
        assert scan_text_for_l0_terms(sample_text, repo_root=repo) == []
        assert_no_l0_terms(sample_text, repo_root=repo)

    # Private overlay mode additively unions overlay identifiers with public rules.
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(priv_dir))
    for sample_text, expected_category, expected_term in overlay_samples:
        hits = scan_text_for_l0_terms(sample_text, repo_root=repo)
        assert any(
            h["category"] == expected_category and h["term"] == expected_term
            for h in hits
        ), f"Expected ({expected_category}, {expected_term}) in {hits}"
        with pytest.raises(RedlineViolation):
            assert_no_l0_terms(sample_text, repo_root=repo)

    # Public redlines remain strictly active in private overlay mode (never overridden).
    assert scan_text_for_l0_terms("Check permission and 金流.", repo_root=repo)
    with pytest.raises(RedlineViolation):
        assert_no_l0_terms("Check permission and 金流.", repo_root=repo)


@pytest.mark.parametrize(
    "bad_overlay_content",
    [
        "{not valid json",
        "[]",
        json.dumps({"l0_identifiers": "not-a-list"}),
        json.dumps({"l0_identifiers": [""]}),
        json.dumps({"l0_identifiers": [{"term": "x", "pattern": "[unclosed"}]}),
        json.dumps({"override": True, "l0_identifiers": ["x"]}),
        json.dumps({"remove": ["permission"]}),
        json.dumps({"exclude": ["lock"]}),
        json.dumps({"disable": ["hash"]}),
    ],
)
def test_redline_overlay_rejects_malformed_json_and_override_attempts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bad_overlay_content: str,
) -> None:
    repo = tmp_path / "repo"
    (repo / "config").mkdir(parents=True)
    priv_dir = tmp_path / "priv"
    (priv_dir / "config").mkdir(parents=True)
    (priv_dir / "config" / "redline.local.json").write_text(
        bad_overlay_content,
        encoding="utf-8",
    )

    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(priv_dir))
    with pytest.raises(ValueError):
        scan_text_for_l0_terms("harmless text", repo_root=repo)


@pytest.mark.parametrize(
    "clean_text",
    [
        "",
        "Classify whether the markdown diff changes normative documentation.",
        "Evaluate relevance of the candidate snippet against the user query.",
        "Read statement about real estate clock and block formatting.",
        "請檢查statement與block和clock",
        "請確認stateful設定與clockwork排程及blockchain紀錄。",
        "本段文字僅評估繁體中文文件摘要之語意相關度與排版風格。",
    ],
)
def test_scan_text_for_l0_terms_clean_negatives(clean_text: str) -> None:
    assert scan_text_for_l0_terms(clean_text) == []
    assert_no_l0_terms(clean_text)


def test_scan_text_for_l0_terms_type_error() -> None:
    with pytest.raises(TypeError):
        scan_text_for_l0_terms(None)  # type: ignore[arg-type]
