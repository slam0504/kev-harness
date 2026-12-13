"""Tests for kevh.redline L0/L2 guards and semantic L0 term scanning."""

from __future__ import annotations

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
        ("Call enforceActionPermission_ in handler.", "permission", "enforceActionPermission_"),
        ("Inspect M8_ACTION_PERM_MAP entries.", "permission", "M8_ACTION_PERM_MAP"),
        ("Check M09_CWR2_KNOWN_UNFENCED_WRITERS_ constant.", "lock", "M09_CWR2_"),
        ("Bypass _m09AcquireClaimWriteFence_ call.", "lock", "_m09AcquireClaimWriteFence_"),
        ("Call indexedDB.deleteDatabase on cache.", "destructive_data", "deleteDatabase"),
        ("Invoke objectStore.clear() during reset.", "destructive_data", "objectStore.clear"),
        ("本模組涉及金流結算邏輯。", "payment", "金流"),
        ("繞過寫入鎖直接覆寫資料。", "lock", "寫入鎖"),
        ("交由模型處理權限核放。", "permission", "權限核放"),
        ("允許批次刪資料以清空間。", "destructive_data", "批次刪資料"),
        ("不可由模型自行進行請款核准。", "payment", "請款核准"),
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


@pytest.mark.parametrize(
    ("sample_text", "expected_category", "expected_term"),
    [
        ("請呼叫enforceActionPermission_函式。", "permission", "enforceActionPermission_"),
        ("請檢查M8_ACTION_PERM_MAP設定。", "permission", "M8_ACTION_PERM_MAP"),
        ("請勿修改M09_CWR2_KNOWN_UNFENCED_WRITERS_常數。", "lock", "M09_CWR2_"),
        ("請呼叫_m09AcquireClaimWriteFence_鎖定。", "lock", "_m09AcquireClaimWriteFence_"),
        ("請勿執行deleteDatabase清除。", "destructive_data", "deleteDatabase"),
        ("請勿呼叫objectStore.clear(store)重置。", "destructive_data", "objectStore.clear"),
    ],
)
def test_scan_text_for_l0_terms_detects_cjk_adjacent_gas_identifiers(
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
    with pytest.raises(RedlineViolation):
        assert_no_l0_terms(sample_text)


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
