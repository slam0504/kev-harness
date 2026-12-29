"""Automated acceptance tests for the M4 11-L1-node dataset pipeline (AC-2)."""

from __future__ import annotations

import inspect
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest

from kevh import overlay, redline, registry, secrets
from kevh.dataset.extractors import (
    EXTRACTORS_BY_NODE_ID,
    L1_EXTRACTOR_MODULES,
    ah_04,
    ah_05,
    ah_06,
    ah_07,
    gas_08,
    gas_09,
    wf_01,
    wf_03,
    wf_08,
    wf_12,
    wf_15,
)
from kevh.dataset.extractors._common import (
    expand_code_identifiers,
    keyword_hits,
    make_scenario_group_id,
    strip_metadata_headers,
)
from kevh.dataset.leakage import (
    check_all_leakage,
    check_decision_core_leakage,
    check_near_duplicate_leakage,
    check_scenario_group_leakage,
    check_source_hash_leakage,
    normalize_for_similarity,
)
from kevh.dataset.pipeline import (
    MIN_GOLDEN_PER_NODE,
    build_dataset,
    check_dataset,
    extract_all_samples,
)
from kevh.dataset.schema import (
    DRAFT_CONFLICT_NOTE,
    DRAFT_STATUS,
    REQUIRED_SAMPLE_FIELDS,
    VALID_SOURCE_ROLES,
    build_sample,
    check_answer_leakage,
    sanitize_text,
    validate_sample,
)
from kevh.dataset.sources import TextUnit

EXPECTED_L1_NODES = {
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
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _read_jsonl(path: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _load_all_committed_samples(repo_root: Path) -> list[dict]:
    if not overlay.is_private_mode(repo_root):
        golden = _read_jsonl(repo_root / "data" / "public" / "all.jsonl")
        train = _read_jsonl(repo_root / "data" / "public" / "train.jsonl")
        val = _read_jsonl(repo_root / "data" / "public" / "val.jsonl")
        return golden + train + val
    golden = _read_jsonl(overlay.overlay_path("data/golden/all.jsonl", repo_root=repo_root))
    train = _read_jsonl(overlay.overlay_path("data/lora/train.jsonl", repo_root=repo_root))
    val = _read_jsonl(overlay.overlay_path("data/lora/val.jsonl", repo_root=repo_root))
    return golden + train + val


def test_eleven_independent_l1_extractors_documented(repo_root: Path) -> None:
    """Every L1 node has its own extractor module with docstring and >= 3 disjoint split files."""
    assert set(EXTRACTORS_BY_NODE_ID.keys()) == EXPECTED_L1_NODES
    assert len(L1_EXTRACTOR_MODULES) == 11

    seen_refs: set[tuple[str, str]] = set()
    for module in L1_EXTRACTOR_MODULES:
        doc = (module.__doc__ or "").strip()
        assert len(doc) >= 120, f"{module.NODE_ID} missing detailed extractor docstring"
        assert "Deterministic" in doc or "確定性" in doc
        assert hasattr(module, "classify_state"), f"{module.NODE_ID} must expose pure classify_state()"
        specs = module.SOURCE_SPECS
        assert len(specs) >= 3, f"{module.NODE_ID} must use >= 3 real source files"
        splits = {split for _, _, split in specs}
        assert splits == {"golden", "train", "val"}, f"{module.NODE_ID} missing split coverage"
        for alias, rel, _ in specs:
            key = (alias, rel)
            assert key not in seen_refs, f"Duplicate source file across extractors: {key}"
            seen_refs.add(key)


def test_committed_dataset_exact_11_l1_nodes_and_min_golden(repo_root: Path) -> None:
    """Dataset contains exact registered L1 nodes (0 L0/L2) and >= MIN_GOLDEN_PER_NODE golden samples per node."""
    all_samples = _load_all_committed_samples(repo_root)
    assert len(all_samples) > 0

    is_priv = overlay.is_private_mode(repo_root)
    expected_nodes = EXPECTED_L1_NODES if is_priv else {"WF-01", "WF-03", "WF-08", "WF-12", "WF-15"}
    present_nodes = {s["node_id"] for s in all_samples}
    assert present_nodes == expected_nodes

    l0_ids = {n["id"] for n in registry.l0_nodes()}
    l2_ids = {n["id"] for n in registry.l2_nodes()}
    assert present_nodes.isdisjoint(l0_ids)
    assert present_nodes.isdisjoint(l2_ids)

    if not is_priv:
        assert sum(1 for s in all_samples if s["split"] == "golden") == 220
        assert sum(1 for s in all_samples if s["split"] == "train") == 120
        assert sum(1 for s in all_samples if s["split"] == "val") == 60

    for node_id in sorted(expected_nodes):
        if is_priv:
            node_golden_path = overlay.overlay_path(f"data/golden/{node_id}.jsonl", repo_root=repo_root)
        else:
            node_golden_path = repo_root / "data" / "public" / f"{node_id}.jsonl"
        per_node_golden = _read_jsonl(node_golden_path)
        assert len(per_node_golden) >= MIN_GOLDEN_PER_NODE
        assert all(s["node_id"] == node_id and s["split"] == "golden" for s in per_node_golden)

        node_samples = [s for s in all_samples if s["node_id"] == node_id]
        splits = {s["split"] for s in node_samples}
        assert splits == {"golden", "train", "val"}
        case_kinds = {s.get("case_kind") for s in node_samples}
        assert {"positive", "negative", "boundary"}.issubset(case_kinds)


def test_100_percent_source_sha256_draft_status_and_schema(repo_root: Path) -> None:
    """100% of samples have 64-hex source_sha256, status='draft', conflict_note, and valid schema."""
    all_samples = _load_all_committed_samples(repo_root)
    patterns = secrets.load_patterns(repo_root / "config" / "secret_patterns.txt")
    l1_by_id = {n["id"]: n for n in registry.l1_nodes()}

    full_corpus_text_parts: list[str] = []
    for sample in all_samples:
        for field in REQUIRED_SAMPLE_FIELDS:
            assert field in sample
        assert _SHA256_RE.match(sample["source_sha256"])
        assert sample["status"] == DRAFT_STATUS
        assert sample["conflict_note"] == DRAFT_CONFLICT_NOTE
        assert sample["source_ref"].startswith("@")
        assert ("/" + "Users/") not in sample["source_ref"]
        assert sample.get("source_role") in VALID_SOURCE_ROLES
        assert isinstance(sample.get("scenario_group_id"), str) and sample["scenario_group_id"].strip()
        assert isinstance(sample.get("decision_core"), str) and sample["decision_core"].strip()
        assert validate_sample(sample, l1_nodes_by_id=l1_by_id, secret_patterns=patterns) == []
        full_corpus_text_parts.append(json.dumps(sample, ensure_ascii=False))

    corpus = "\n".join(full_corpus_text_parts)
    expected_terms = (
        ("PCCES", "\u8acb\u6b3e\u9396 fence", "Finding A/B/C", "Ragic")
        if overlay.is_private_mode(repo_root)
        else ("worktree", "BDD", "teamwork")
    )
    for term in expected_terms:
        assert term in corpus, f"Expected domain term {term!r} in dataset corpus"


def test_ah06_zero_finding_c_and_redline_guards(
    repo_root: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AH-06 never outputs Finding C, and redline guards reject L0/L2/Finding C."""
    if overlay.is_private_mode(repo_root):
        all_samples = _load_all_committed_samples(repo_root)
        ah06_samples = [s for s in all_samples if s["node_id"] == "AH-06"]
        assert len(ah06_samples) >= MIN_GOLDEN_PER_NODE
        assert all(str(s["label"]).strip().upper() != "C" for s in ah06_samples)
        assert "draft_conflict" in {s["label"] for s in ah06_samples}

    # Verify build_sample actively blocks Finding C on AH-06 (using synthetic overlay in public mode)
    priv_dir = tmp_path / "priv_ah06"
    (priv_dir / "config").mkdir(parents=True)
    (priv_dir / "config" / "nodes.local.json").write_text(
        json.dumps({"nodes": [{"id": "AH-06", "tier": "L1", "primitive": "choice", "threshold": 0.8}]}),
        encoding="utf-8",
    )
    with monkeypatch.context() as mp:
        mp.setenv("KEV_HARNESS_PRIVATE_DIR", str(priv_dir))
        with pytest.raises(ValueError, match="Finding C"):
            build_sample(
                sample_id="NEG-AH06-C",
                node_id="AH-06",
                primitive="choice",
                state={"section_heading": "測試", "source_excerpt": "請款欄位檢查"},
                questions={
                    "q": {
                        "type": "choice",
                        "instructions": "test",
                        "criteria": {"A": "a", "B": "b", "C": "c"},
                    }
                },
                label="C",
                split="golden",
                source_ref="@ai-harness/knowledge/modules/m09/rulings.md",
                source_sha256="1" * 64,
                case_kind="negative",
                rule_id="TEST",
            )

    # Verify build_sample actively blocks L0 and L2 nodes via redline.assert_l1
    for forbidden_node in ("WF-02", "WF-09", "WF-14", "AH-01", "AH-10", "GAS-02", "GAS-03"):
        with pytest.raises(redline.RedlineViolation):
            build_sample(
                sample_id=f"NEG-{forbidden_node}",
                node_id=forbidden_node,
                primitive="noul",
                state={"text": "test"},
                questions={
                    "q": {
                        "type": "noul",
                        "instructions": "test",
                        "criteria": {"false": "no", "true": "yes"},
                    }
                },
                label="true",
                split="golden",
                source_ref="@workflow/README.md",
                source_sha256="2" * 64,
                case_kind="negative",
                rule_id="TEST",
            )


def test_ah06_and_ah04_zero_answer_label_leakage_in_state(
    repo_root: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AH-06 state never contains Finding A/B/C or A/B/C 類; AH-04 state never contains literal skill slugs."""
    # Verify build_sample and validate_sample actively block AH-06 answer leakage in state
    priv_dir = tmp_path / "priv_ah06_leak"
    (priv_dir / "config").mkdir(parents=True)
    (priv_dir / "config" / "nodes.local.json").write_text(
        json.dumps({"nodes": [{"id": "AH-06", "tier": "L1", "primitive": "choice", "threshold": 0.8}]}),
        encoding="utf-8",
    )
    with monkeypatch.context() as mp:
        mp.setenv("KEV_HARNESS_PRIVATE_DIR", str(priv_dir))
        for leaky_text in (
            "純技術缺陷（Finding A）：缺少空值保護。",
            "屬 Finding B 行為變動提案。",
            "嚴禁輸出 Finding C。",
            "不得作 C 類依據。",
        ):
            with pytest.raises(ValueError, match="Answer-leakage guard"):
                build_sample(
                    sample_id="NEG-AH06-LEAK",
                    node_id="AH-06",
                    primitive="choice",
                    state={"section_heading": "測試", "source_excerpt": leaky_text},
                    questions=ah_06.QUESTION_SPEC,
                    label="A",
                    split="golden",
                    source_ref="@ai-harness/knowledge/modules/m09/rulings.md",
                    source_sha256="3" * 64,
                    case_kind="negative",
                    rule_id="TEST",
                )

    if not overlay.is_private_mode(repo_root):
        pytest.skip("private-only: AH-06/AH-04 committed dataset moved to .private/")

    all_samples = _load_all_committed_samples(repo_root)

    ah06_samples = [s for s in all_samples if s["node_id"] == "AH-06"]
    assert len(ah06_samples) >= MIN_GOLDEN_PER_NODE
    forbidden_ah06_re = re.compile(
        r"Finding\s*[ABC]\b|(?:^|[\s（(「『【/／,，、：:])[ABC]\s*類|分類\s*[ABC]|review_impact\s*[:：]\s*[ABC]|\bdraft_conflict\b|此修法會改變同仁操作方式[:：]",
        re.IGNORECASE,
    )
    for sample in ah06_samples:
        state_json = json.dumps(sample["state"], ensure_ascii=False)
        assert not forbidden_ah06_re.search(state_json), (
            f"{sample['sample_id']} leaked answer label in state: {state_json}"
        )
        assert check_answer_leakage("AH-06", sample["state"]) == []

    ah04_samples = [s for s in all_samples if s["node_id"] == "AH-04"]
    assert len(ah04_samples) >= MIN_GOLDEN_PER_NODE
    for sample in ah04_samples:
        assert check_answer_leakage("AH-04", sample["state"]) == []


def test_score_nodes_separate_score_and_answer_confidence(repo_root: Path) -> None:
    """Score nodes (AH-05, GAS-09) explicitly distinguish score target from answer_confidence."""
    if not overlay.is_private_mode(repo_root):
        pytest.skip("private-only: score nodes AH-05/GAS-09 committed dataset moved to .private/")
    all_samples = _load_all_committed_samples(repo_root)
    for node_id in ("AH-05", "GAS-09"):
        node_samples = [s for s in all_samples if s["node_id"] == node_id]
        assert len(node_samples) >= MIN_GOLDEN_PER_NODE
        for sample in node_samples:
            assert sample["primitive"] == "score"
            assert isinstance(sample["questions"]["q"]["criteria"], list)
            sem = sample["score_semantics"]
            assert sem["target_field"] == "score"
            assert sem["abstention_field"] == "answer_confidence"
            assert sem["entropy_confidence_field"] == "entropy_confidence"
            assert sem["target_level"] == int(sample["label"])


def test_b1_score_classifiers_pure_deterministic_and_zero_rule_violations(repo_root: Path) -> None:
    """Regression test for B1: AH-05 and GAS-09 labels depend strictly on content, never on index."""
    # 1. Verify classifier signatures contain zero index/bucket parameters
    for fn in (ah_05.classify_state, ah_05.classify_pair, gas_09.classify_state, gas_09.classify_pair):
        params = set(inspect.signature(fn).parameters.keys())
        assert params.isdisjoint({"idx", "index", "bucket", "target_bucket", "split"}), (
            f"{fn.__qualname__} must not accept index/bucket/split parameters: {params}"
        )

    # 2. Permuting unit position (idx=0..5) in candidate generation produces identical label for same input
    ah05_unit = TextUnit(
        title="請款單寫入鎖定與快取更新",
        start_line=10,
        end_line=20,
        text="送出請款單前檢查鎖狀態並更新 Ragic 快取投影。",
        source_ref="@ai-harness/knowledge/modules/m09/specs/bdd-scenarios.md",
        source_sha256="a" * 64,
        split="golden",
    )
    gas09_unit = TextUnit(
        title="handleGenerateClaimPrint",
        start_line=100,
        end_line=115,
        text="function handleGenerateClaimPrint(claimId) { var snap = buildSnapshot(claimId); return printReceipt(snap); }",
        source_ref="@gas_modules_private/m09/程式碼.js",
        source_sha256="b" * 64,
        split="golden",
    )
    dummy_ah05 = TextUnit(
        title="背景附錄",
        start_line=1,
        end_line=2,
        text="一般系統說明段落不含特定關鍵字。",
        source_ref="@ai-harness/knowledge/modules/m08/specs/glossary.md",
        source_sha256="c" * 64,
        split="golden",
    )
    dummy_gas09 = TextUnit(
        title="noopHelper",
        start_line=1,
        end_line=2,
        text="function noopHelper(x) { return x + 1; }",
        source_ref="@gas_modules_private/m08/Code.js",
        source_sha256="d" * 64,
        split="golden",
    )

    ah05_results_by_pos: list[dict[str, tuple[str, str, str]]] = []
    gas09_results_by_pos: list[dict[str, tuple[str, str, str]]] = []
    for pos in range(6):
        seq_ah05 = [dummy_ah05] * pos + [ah05_unit]
        cands_ah05 = [
            c for c in ah_05._build_split_candidates(seq_ah05, "golden") if c.source_sha256 == "a" * 64
        ]
        ah05_results_by_pos.append(
            {c.state["rag_query"]: (c.label, c.case_kind, c.rule_id) for c in cands_ah05}
        )

        seq_gas09 = [dummy_gas09] * pos + [gas09_unit]
        cands_gas09 = [
            c for c in gas_09._build_split_candidates(seq_gas09, "golden") if c.source_sha256 == "b" * 64
        ]
        gas09_results_by_pos.append(
            {c.state["target_bdd_scenario"]: (c.label, c.case_kind, c.rule_id) for c in cands_gas09}
        )

    for pos in range(1, 6):
        assert ah05_results_by_pos[pos] == ah05_results_by_pos[0]
        assert gas09_results_by_pos[pos] == gas09_results_by_pos[0]

    # 3. 分類器與提交標籤一致性檢查（exhaustive classifier-to-committed-label consistency check, 0 mismatches）
    all_samples = _load_all_committed_samples(repo_root)
    for sample in all_samples:
        mod = EXTRACTORS_BY_NODE_ID[sample["node_id"]]
        got_label, got_kind, got_rule = mod.classify_state(sample["state"])
        assert (got_label, got_kind, got_rule) == (
            sample["label"],
            sample["case_kind"],
            sample["rule_id"],
        ), f"Rule mismatch on {sample['sample_id']}"

    # Independent verification of documented AH-05 and GAS-09 scoring rules (not calling classify_state)
    def _independent_score(
        query_mod: str,
        doc_mod: str,
        text: str,
        terms: tuple[str, ...],
        *,
        split_identifiers: bool = False,
    ) -> str:
        target = text
        if split_identifiers:
            camel_re = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
            target = re.sub(
                r"[A-Za-z0-9_]+",
                lambda m: (
                    m.group(0)
                    + " "
                    + " ".join(
                        sub
                        for seg in m.group(0).split("_")
                        if seg
                        for sub in camel_re.sub(" ", seg).split()
                    )
                ),
                text,
            )
        lower = target.lower()
        hits: set[str] = set()
        for kw in terms:
            kl = kw.lower()
            if re.match(r"^[a-z0-9_]", kl) or re.search(r"[a-z0-9_]$", kl):
                pre = r"(?<![a-z0-9_])" if re.match(r"[a-z0-9_]", kl[0]) else ""
                post = r"(?![a-z0-9_])" if re.search(r"[a-z0-9_]$", kl) else ""
                if re.search(pre + re.escape(kl) + post, lower):
                    hits.add(kw)
            elif kl in lower:
                hits.add(kw)
        same = query_mod == doc_mod
        if query_mod == "unrelated" or (not same and len(hits) == 0):
            return "0"
        if not same:
            return "1"
        if len(hits) >= 2:
            return "3"
        if len(hits) == 1:
            return "2"
        return "1"

    for sample in [s for s in all_samples if s["node_id"] == "AH-05"]:
        st = sample["state"]
        expected = _independent_score(
            st["query_module"],
            st["chunk_module"],
            f"{st['section_heading']}\n{st['source_excerpt']}",
            ah_05.MODULE_RULE_TERMS[st["query_module"]],
            split_identifiers=False,
        )
        assert sample["label"] == expected, f"AH-05 rule violation on {sample['sample_id']}"

    for sample in [s for s in all_samples if s["node_id"] == "GAS-09"]:
        st = sample["state"]
        expected = _independent_score(
            st["target_module"],
            st["code_module"],
            f"{st['function_or_block']}\n{st['source_excerpt']}",
            gas_09.MODULE_RULE_TERMS[st["target_module"]],
            split_identifiers=True,
        )
        assert sample["label"] == expected, f"GAS-09 rule violation on {sample['sample_id']}"


def test_zero_cross_split_leakage_and_negative_fixtures(repo_root: Path) -> None:
    """Real dataset has zero hash/group/state/decision-core leakage, and all negative fixtures fail."""
    all_samples = _load_all_committed_samples(repo_root)

    full_check = check_all_leakage(all_samples)
    assert full_check["ok"] is True
    assert full_check["source_sha256"]["global_overlap_count"] == 0
    assert full_check["source_sha256"]["per_node_overlap_count"] == 0
    assert full_check["scenario_group_id"]["global_overlap_count"] == 0
    assert full_check["scenario_group_id"]["per_node_overlap_count"] == 0
    assert full_check["near_duplicate"]["near_duplicate_count"] == 0
    assert full_check["decision_core"]["near_duplicate_count"] == 0
    assert full_check["decision_core"]["exact_match_count"] == 0

    # Verify zero train/val -> golden exact lookup overlap on decision_core and key text fields per node
    for node_id in sorted({str(n["id"]) for n in registry.l1_nodes()}):
        node_rows = [s for s in all_samples if s["node_id"] == node_id]
        train_cores = {normalize_for_similarity(r["decision_core"]) for r in node_rows if r["split"] == "train"}
        val_cores = {normalize_for_similarity(r["decision_core"]) for r in node_rows if r["split"] == "val"}
        gold_cores = {normalize_for_similarity(r["decision_core"]) for r in node_rows if r["split"] == "golden"}
        assert train_cores.isdisjoint(gold_cores), f"{node_id} train/golden decision_core overlap"
        assert val_cores.isdisjoint(gold_cores), f"{node_id} val/golden decision_core overlap"
        assert train_cores.isdisjoint(val_cores), f"{node_id} train/val decision_core overlap"

    # Negative fixture 1: same source_sha256 across train and val MUST be blocked
    hash_fixture = _read_jsonl(repo_root / "tests" / "fixtures" / "dataset" / "leak_source_hash.jsonl")
    hash_leak_res = check_source_hash_leakage(hash_fixture)
    assert hash_leak_res["ok"] is False
    assert hash_leak_res["global_overlap_count"] == 1

    # Negative fixture 2: different source_sha256 but near-duplicate full state MUST be blocked
    ndup_fixture = _read_jsonl(
        repo_root / "tests" / "fixtures" / "dataset" / "leak_near_duplicate.jsonl"
    )
    assert check_source_hash_leakage(ndup_fixture)["ok"] is True
    ndup_leak_res = check_near_duplicate_leakage(ndup_fixture)
    assert ndup_leak_res["ok"] is False
    assert ndup_leak_res["near_duplicate_count"] >= 1

    # Negative fixture 3 (B2 regression): SAME decision scenario + DIFFERENT long background excerpts
    # Passes source_sha256 AND full-state near-dup check, but MUST be caught by check_decision_core_leakage!
    core_fixture = _read_jsonl(
        repo_root / "tests" / "fixtures" / "dataset" / "leak_decision_core.jsonl"
    )
    assert check_source_hash_leakage(core_fixture)["ok"] is True
    assert check_near_duplicate_leakage(core_fixture)["ok"] is True
    core_leak_res = check_decision_core_leakage(core_fixture)
    assert core_leak_res["ok"] is False
    assert core_leak_res["near_duplicate_count"] >= 1
    assert check_all_leakage(core_fixture)["ok"] is False

    # Negative fixture 4: SAME scenario_group_id across train and golden MUST be blocked
    group_fixture = _read_jsonl(
        repo_root / "tests" / "fixtures" / "dataset" / "leak_scenario_group.jsonl"
    )
    assert check_source_hash_leakage(group_fixture)["ok"] is True
    group_leak_res = check_scenario_group_leakage(group_fixture)
    assert group_leak_res["ok"] is False
    assert group_leak_res["global_overlap_count"] == 1
    assert check_all_leakage(group_fixture)["ok"] is False


def test_independent_handcrafted_rules_all_11_nodes() -> None:
    """Independent hand-crafted unit tests verifying expected answers across all 11 classifiers."""
    # WF-01
    assert wf_01.classify_state({"section_heading": "跨模組契約", "source_excerpt": "新增 worktree 隔離與高風險紅線檢查"})[0] == "complex"
    assert wf_01.classify_state({"section_heading": "邊界任務", "source_excerpt": "調整一份契約檔案的欄位說明"}) == ("complex", "boundary", "WF01_R4_BOUNDARY_CONSERVATIVE")
    assert wf_01.classify_state({"section_heading": "語系補齊", "source_excerpt": "更新 i18n 測試與 CLI 參數輸出"})[0] == "medium"
    assert wf_01.classify_state({"section_heading": "標題修訂", "source_excerpt": "修正段落錯別字與標點符號"})[0] == "simple"

    # WF-03
    assert wf_03.classify_state({"section_heading": "帳務檢查", "source_excerpt": "修改請款權限與刪除保護"}) == ("true", "positive", "WF03_R1_EXPLICIT_HIGH_RISK")
    assert wf_03.classify_state({"section_heading": "快取同步", "source_excerpt": "批次遷移並覆寫本地狀態"}) == ("true", "boundary", "WF03_R3_BOUNDARY_IMPLICIT_RISK")
    assert wf_03.classify_state({"section_heading": "名詞表", "source_excerpt": "整理介面術語與對照清單"}) == ("false", "negative", "WF03_R2_SAFE_GENERAL_SLICE")

    # WF-08
    assert wf_08.classify_state({"section_heading": "檢查規範", "source_excerpt": "請執行 `verify.py --check` 並驗證 exit 0"}) == ("true", "positive", "WF08_R1_SEMANTIC_FORBID_SKIP")
    assert wf_08.classify_state({"section_heading": "審查規定", "source_excerpt": "本步驟必須經過獨立審查，禁止略過"}) == ("true", "boundary", "WF08_R3_BOUNDARY_NORMATIVE_WORDING")
    assert wf_08.classify_state({"section_heading": "致謝", "source_excerpt": "補充章節說明與背景簡介文字"}) == ("false", "negative", "WF08_R2_PURE_PROSE_ALLOW_SKIP")

    # WF-12
    assert wf_12.classify_state({"section_heading": "路由修正", "source_excerpt": "修正 CLI 結束碼與指紋驗證邏輯"}) == ("true", "positive", "WF12_R1_BEHAVIOR_IMPACT")
    assert wf_12.classify_state({"section_heading": "預設值調整", "source_excerpt": "微調設定檔門檻參數"}) == ("true", "boundary", "WF12_R3_BOUNDARY_UNCERTAIN_CONSERVATIVE")
    assert wf_12.classify_state({"section_heading": "文件附錄", "source_excerpt": "調整段落空行與標題字體"}) == ("false", "negative", "WF12_R2_NO_BEHAVIOR_IMPACT")

    # WF-15
    assert wf_15.classify_state({"section_heading": "帳務修改", "source_excerpt": "更新寫入鎖與高風險權限檢查"})[0] == "high_risk_split"
    assert wf_15.classify_state({"section_heading": "腳本實作", "source_excerpt": "在 worktree 開發並提交 commit 與測試"})[0] == "full_branch_workflow"
    assert wf_15.classify_state({"section_heading": "文件排版", "source_excerpt": "修正說明文字錯字與純文件格式"})[0] == "skip_review_candidate"
    assert wf_15.classify_state({"section_heading": "現況盤點", "source_excerpt": "僅做唯讀檢視與 git status 調查，不修改檔案"})[0] == "readonly_exempt"

    # AH-04
    assert ah_04.classify_state({"section_heading": "裁示追蹤", "source_excerpt": "查詢這份規劃書的裁示與取代鏈狀態"})[0] == "query-ruling"
    assert ah_04.classify_state({"section_heading": "程式碼檢核", "source_excerpt": "審查這筆 PR diff 與 commit 落地位置"})[0] == "review-pr"
    assert ah_04.classify_state({"section_heading": "異常追查", "source_excerpt": "送單出現卡單與錯誤訊息，需要查根因與除錯"})[0] == "investigate-bug"
    assert ah_04.classify_state({"section_heading": "規格整備", "source_excerpt": "將 PCCES 規格轉為 BDD 情境與 TDD 測試骨架"})[0] == "spec-workflow"
    assert ah_04.classify_state({"section_heading": "雜項", "source_excerpt": "一般說明文字無任何特定領域訊號"}) == ("harness-maintenance", "negative", "AH04_R2_FALLBACK_MAINTENANCE")

    # AH-05 (Score 0/1/2/3 pure rule checks)
    assert ah_05.classify_state({"query_module": "m09", "chunk_module": "m09", "section_heading": "請款快照", "source_excerpt": "寫入前檢查鎖與快取同步"}) == ("3", "positive", "AH05_R1_SCORE_3_HIGH")
    assert ah_05.classify_state({"query_module": "m09", "chunk_module": "m09", "section_heading": "欄位附註", "source_excerpt": "此處僅列出一般文字與請款日期格式"}) == ("2", "positive", "AH05_R2_SCORE_2_MEDIUM")
    assert ah_05.classify_state({"query_module": "m09", "chunk_module": "m08", "section_heading": "共用表單", "source_excerpt": "透過 Ragic API 讀取基本主檔資料"}) == ("1", "boundary", "AH05_R3_SCORE_1_WEAK")
    assert ah_05.classify_state({"query_module": "m09", "chunk_module": "m09", "section_heading": "簡介", "source_excerpt": "本章節概述系統背景與團隊分工"}) == ("1", "boundary", "AH05_R3_SCORE_1_WEAK")
    assert ah_05.classify_state({"query_module": "unrelated", "chunk_module": "m09", "section_heading": "寫入鎖", "source_excerpt": "寫入鎖與快取同步規則"}) == ("0", "negative", "AH05_R4_SCORE_0_IRRELEVANT")
    assert ah_05.classify_state({"query_module": "m08", "chunk_module": "m09", "section_heading": "簡介", "source_excerpt": "一般文字無任何相符關鍵字"}) == ("0", "negative", "AH05_R4_SCORE_0_IRRELEVANT")

    # AH-06 (Zero Finding C)
    assert ah_06.classify_state({"section_heading": "鎖定爭議", "source_excerpt": "改動觸及 m09-R001 draft 裁示與寫入鎖衝突"}) == ("draft_conflict", "positive", "AH06_R1_DRAFT_CONFLICT_NO_C")
    assert ah_06.classify_state({"section_heading": "介面調整", "source_excerpt": "儲存失敗時跳出確認視窗並要求同仁重新操作"}) == ("B", "positive", "AH06_R2_FINDING_B_UX_CHANGE")
    assert ah_06.classify_state({"section_heading": "型別保護", "source_excerpt": "數值解析前補上空字串檢查避免 NaN"}) == ("A", "negative", "AH06_R3_FINDING_A_TECH_DEFECT")

    # AH-07 (strict four-condition conjunction aligned with ai-operations.md:105-106)
    assert ah_07.classify_state(
        {
            "section_heading": "跨模組取捨",
            "source_excerpt": "已窮盡搜尋規劃書、裁示、change-plans、會議紀錄與 Build 變更紀錄仍查無明確答案；此跨模組權限設計決策直接阻塞本次驗收且尚未定案，需請 Uria 裁示。",
        }
    ) == ("true", "positive", "AH07_R1_ALL_FOUR_CONDITIONS_MET")
    assert ah_07.classify_state(
        {
            "section_heading": "缺口紀錄",
            "source_excerpt": "有一筆未同步口頭說明尚待確認",
        }
    )[0] == "false"
    assert ah_07.classify_state(
        {
            "section_heading": "1. 目錄邊界",
            "source_excerpt": "| `collaboration/` | 協作契約、代號、流程紀律 | 個人聯絡資訊 | Uria 交付規範、`docs/` 自述 |",
        }
    ) == ("false", "negative", "AH07_R3_NON_ESCALATION_DOC_OR_KNOWN")
    assert ah_07.classify_state(
        {
            "section_heading": "系統總覽",
            "source_excerpt": "表單結構與欄位清單已於規格書記載",
        }
    ) == ("false", "negative", "AH07_R3_NON_ESCALATION_DOC_OR_KNOWN")

    # GAS-08
    assert gas_08.classify_state({"function_or_block": "saveClaim", "source_excerpt": "google.script.run.withFailureHandler(function(){ setTimeout(saveClaim, 500); }).saveClaim(data);"}) == ("true", "positive", "GAS08_R1_REPLAY_OR_MASKING_RISK")
    assert gas_08.classify_state({"function_or_block": "retryWithGuard", "source_excerpt": "if (busy && lockKey) { reconcile(); }"}) == ("true", "boundary", "GAS08_R3_BOUNDARY_SMART_RETRY_TENSION")
    assert gas_08.classify_state({"function_or_block": "formatCurrency", "source_excerpt": "function formatCurrency(v) { return Number(v).toLocaleString(); }"}) == ("false", "negative", "GAS08_R2_SAFE_PRE_POST_OR_READONLY")

    # GAS-09 (Score 0/1/2/3 pure rule checks)
    assert gas_09.classify_state({"target_module": "m09", "code_module": "m09", "function_or_block": "printClaim", "source_excerpt": "var snap = loadSnapshot(id); return printReceipt(snap);"}) == ("3", "positive", "GAS09_R1_SCORE_3_DIRECT_PRINT_OR_BDD")
    assert gas_09.classify_state({"target_module": "m09", "code_module": "m09", "function_or_block": "formatRow", "source_excerpt": "return row.vendorName;"}) == ("2", "positive", "GAS09_R2_SCORE_2_SUPPORTING_DATA")
    assert gas_09.classify_state({"target_module": "m09", "code_module": "m08", "function_or_block": "fetchRagic", "source_excerpt": "return ragicGet(path);"}) == ("1", "boundary", "GAS09_R3_SCORE_1_WEAK_CONTEXT")
    assert gas_09.classify_state({"target_module": "m09", "code_module": "m09", "function_or_block": "padZero", "source_excerpt": "return String(n).padStart(2, '0');"}) == ("1", "boundary", "GAS09_R3_SCORE_1_WEAK_CONTEXT")
    assert gas_09.classify_state({"target_module": "unrelated", "code_module": "m09", "function_or_block": "printClaim", "source_excerpt": "return printSnapshot(id);"}) == ("0", "negative", "GAS09_R4_SCORE_0_UNRELATED")


def test_b3_ah07_strict_four_conditions_and_negative_cases(repo_root: Path) -> None:
    """Regression test for B3: AH-07 requires ALL FOUR conditions simultaneously; Uria mention / dir table -> false."""
    # 1. Exact knowledge/README.md:9 directory table mentioning Uria MUST be false (even under escalation framing)
    readme_l9_text = (
        "| `collaboration/` | 協作契約、代號、流程紀律 | 個人聯絡資訊 | Uria 交付規範、`docs/` 自述 |\n"
        "| `modules/<m>/overview.md` | 模組職責、入口、資料層、功能區地圖、改 code 紅線 | 函式逐行索引 | gas repo 指定 commit 的程式碼 |"
    )
    readme_l9_standalone = {"section_heading": "1. 目錄邊界", "source_excerpt": readme_l9_text}
    assert ah_07.classify_state(readme_l9_standalone) == (
        "false",
        "negative",
        "AH07_R3_NON_ESCALATION_DOC_OR_KNOWN",
    )
    assert ah_07.evaluate_four_conditions(readme_l9_standalone) == {
        "c1_exhaustive_search_unresolved": False,
        "c2_blocking_impact": False,
        "c3_beyond_ai_needs_uria": False,
        "c4_not_already_ruled_or_exempt": False,
    }
    # Even if paired with an aggressive escalation dossier, static directory table still fails C4 -> false
    assert ah_07.classify_state(
        {
            "issue_summary": "目錄權限疑義",
            "l0_search_audit": "已窮盡搜尋規劃書與裁示仍查無答案。",
            "blocking_assessment": "直接阻塞本次驗收進度。",
            "escalation_scope_note": "屬跨模組設計決策，請 Uria 裁示。",
            "section_heading": "1. 目錄邊界",
            "source_excerpt": readme_l9_text,
        }
    )[0] == "false"

    # 2. Governance/approval rules mentioning Uria MUST be false
    assert ah_07.classify_state(
        {
            "section_heading": "1. 目錄邊界",
            "source_excerpt": "| 目錄 | 只放 | 絕不放 | 權威來源 |\n| `governance/` | Git／GAS 操作邊界、驗收定義、權威判斷規則 | 模組業務規則 | gas repo 三份治理文件、Uria 明文規範 |",
        }
    )[0] == "false"
    assert ah_07.classify_state(
        {
            "section_heading": "4. 審核升級",
            "source_excerpt": "若任一來源是 owner_statement，必須存在一筆 pr_confirmation 且 confirmed_by 為 uria。",
        }
    )[0] == "false"

    # 3. Missing ANY ONE of the four conditions MUST yield false
    base_state = {
        "issue_summary": "M08／M09 契約覆寫衝突",
        "l0_search_audit": "已窮盡搜尋規劃書、rulings、change-plans、會議紀錄與 Build 變更紀錄仍查無明確答案。",
        "blocking_assessment": "直接阻塞目前驗收關卡，無法繼續推進。",
        "escalation_scope_note": "屬跨模組設計決策與資料覆蓋風險，超出 AI 自行推論範圍，需 Uria 裁示。",
        "section_heading": "待確認事項",
        "source_excerpt": "候選條目尚未定案。",
    }
    # All 4 met -> true (ruling)
    assert ah_07.classify_state(base_state) == ("true", "positive", "AH07_R1_ALL_FOUR_CONDITIONS_MET")
    # All 4 met -> true (info)
    info_state = {
        **base_state,
        "escalation_scope_note": "該份原始紀錄資訊僅存於 Uria 端，超出程式碼可推論範圍，請 Uria 提供資訊。",
    }
    assert ah_07.classify_state(info_state) == ("true", "positive", "AH07_R1_ALL_FOUR_CONDITIONS_MET")

    # Missing C1 only (not exhaustively searched) -> false
    no_c1 = {**base_state, "l0_search_audit": "僅檢視單一索引摘要，尚未窮舉查核 rulings 與 Build 變更紀錄。"}
    assert ah_07.evaluate_four_conditions(no_c1)["c1_exhaustive_search_unresolved"] is False
    assert ah_07.classify_state(no_c1) == ("false", "boundary", "AH07_R2_MISSING_CONDITION_NO_ESCALATE")

    # Missing C2 only (non-blocking / verbal note only) -> false
    no_c2 = {**base_state, "blocking_assessment": "僅記為已知缺口，不阻塞目前驗收與同仁日常作業。"}
    assert ah_07.evaluate_four_conditions(no_c2)["c2_blocking_impact"] is False
    assert ah_07.classify_state(no_c2) == ("false", "boundary", "AH07_R2_MISSING_CONDITION_NO_ESCALATE")

    # Missing C3 only (solvable by AI/Codex from code & tests) -> false
    no_c3 = {**base_state, "escalation_scope_note": "屬單一函式邏輯問題，可由現有程式碼與自動化測試自行技術驗證，無需詢問 Uria。"}
    assert ah_07.evaluate_four_conditions(no_c3)["c3_beyond_ai_needs_uria"] is False
    assert ah_07.classify_state(no_c3) == ("false", "boundary", "AH07_R2_MISSING_CONDITION_NO_ESCALATE")

    # Missing C4 only (already ruled / recorded / live without dispute) -> false
    no_c4 = {**base_state, "source_excerpt": "Uria 已裁示此守門必須拆除，已入庫為 m08-R016 且已上線無爭議。"}
    assert ah_07.evaluate_four_conditions(no_c4)["c4_not_already_ruled_or_exempt"] is False
    assert ah_07.classify_state(no_c4) == ("false", "boundary", "AH07_R2_MISSING_CONDITION_NO_ESCALATE")

    # 4. Verify committed AH-07 samples strictly satisfy four-condition invariants and have ample +/- coverage
    if overlay.is_private_mode(repo_root):
        all_samples = _load_all_committed_samples(repo_root)
        ah07_samples = [s for s in all_samples if s["node_id"] == "AH-07"]
        for split, min_pos, min_neg in (("golden", 12, 20), ("train", 6, 12), ("val", 3, 6)):
            rows = [s for s in ah07_samples if s["split"] == split]
            pos_rows = [s for s in rows if s["label"] == "true"]
            neg_rows = [s for s in rows if s["label"] == "false"]
            assert len(pos_rows) >= min_pos, f"AH-07 {split} positive count too low: {len(pos_rows)}"
            assert len(neg_rows) >= min_neg, f"AH-07 {split} negative count too low: {len(neg_rows)}"
            for s in pos_rows:
                conds = ah_07.evaluate_four_conditions(s["state"])
                assert all(conds.values()), f"{s['sample_id']} labeled true without all 4 conditions: {conds}"
                assert "knowledge/README.md" not in s["source_ref"], f"{s['sample_id']} must not label README as true"
            for s in neg_rows:
                conds = ah_07.evaluate_four_conditions(s["state"])
                assert not all(conds.values()), f"{s['sample_id']} labeled false despite all 4 conditions true"

        golden_neg_with_uria = [
            s
            for s in ah07_samples
            if s["split"] == "golden"
            and s["label"] == "false"
            and "uria" in s["state"]["source_excerpt"].lower()
        ]
        assert len(golden_neg_with_uria) >= 3, "AH-07 golden must include Uria-mentioning negative examples"


def test_b4_wf01_excludes_heading_noise_and_simple_definitions_stay_simple(repo_root: Path) -> None:
    """Regression test for B4: WF-01 classifies strictly on task body (not heading) and keeps simple definitions simple."""
    # 1. Exact Teamwork SKILL.md:25 table row with heading containing '審計' MUST be 'simple'
    skill_l25_state = {
        "section_heading": "任務分級與角色分工（不可擅自替換規劃與審計引擎）",
        "source_excerpt": (
            "| 級別 | 適用特徵 | 執行與送審策略 |\n"
            "|---|---|---|\n"
            "| **簡單** | 單一檔案微調、純文件／註解更新 | 收斂為單一里程碑；符合白名單可走 `SKIP` 留痕，仍須 Final Audit |"
        ),
    }
    assert wf_01.classify_state(skill_l25_state) == ("simple", "negative", "WF01_R2_SIMPLE_DOC")

    # 2. Exact '簡單任務（單一檔案微調、純文件／註解更新）' (both standalone & with P0-7 sub-heading) MUST be 'simple'
    simple_standalone = {
        "section_heading": "任務分級與角色分工（不可擅自替換規劃與審計引擎）",
        "source_excerpt": "簡單任務（單一檔案微調、純文件／註解更新）",
    }
    assert wf_01.classify_state(simple_standalone) == ("simple", "negative", "WF01_R2_SIMPLE_DOC")

    spec_p07_state = {
        "section_heading": "中立模型分級策略與任務分級（Reasoning Tier & Task Sizing）",
        "source_excerpt": (
            "4. **任務分級與批次送審（P0-7）**：\n"
            "   - **簡單任務**（單一檔案微調、純文件／註解更新）：可直接收斂為單一里程碑，"
            "若符合白名單可走 `SKIP` 留痕，但仍受 Final Success Audit 把關。"
        ),
    }
    assert wf_01.classify_state(spec_p07_state) == ("simple", "negative", "WF01_R2_SIMPLE_DOC")

    # 3. Metadata prefix lines inside source_excerpt ('章節標題：' / '來源：') MUST be stripped
    prefixed_state = {
        "section_heading": "審計與跨模組契約",
        "source_excerpt": (
            "章節標題：跨模組契約與審計引擎\n"
            "來源：@workflow/teamwork-workflow/skill/SKILL.md\n"
            "單一檔案微調、純文件／註解更新，修正說明文字與標點。"
        ),
    }
    assert wf_01.classify_state(prefixed_state) == ("simple", "negative", "WF01_R2_SIMPLE_DOC")

    # 4. Adversarial check: adding genuine cross-module / high-risk conditions MUST NOT be downgraded to simple
    mixed_high_risk = {
        "section_heading": "任務分級",
        "source_excerpt": "單一檔案微調，但涉及跨模組契約與寫入鎖權限變更。",
    }
    assert wf_01.classify_state(mixed_high_risk)[0] == "complex"

    # 5. Heading-perturbation invariance across WF-01, WF-03, and AH-06
    noisy_heading = "跨模組契約、審計、高風險、worktree、隔離策略、快取、審查流程"
    assert wf_01.classify_state(
        {"section_heading": noisy_heading, "source_excerpt": "修正段落錯別字與標點符號"}
    ) == ("simple", "negative", "WF01_R2_SIMPLE_DOC")
    assert wf_03.classify_state(
        {"section_heading": noisy_heading, "source_excerpt": "整理介面術語與對照清單"}
    ) == ("false", "negative", "WF03_R2_SAFE_GENERAL_SLICE")
    assert ah_06.classify_state(
        {"section_heading": noisy_heading, "source_excerpt": "數值解析前補上空字串檢查避免 NaN"}
    ) == ("A", "negative", "AH06_R3_FINDING_A_TECH_DEFECT")

    # 6. Exhaustive check over committed WF-01 golden AND all real WF-01 golden source units:
    #    any excerpt explicitly stating '單一檔案微調、純文件／註解更新' without high-risk/cross-module/medium clauses -> simple
    wf01_golden_path = (
        overlay.overlay_path("data/golden/WF-01.jsonl", repo_root=repo_root)
        if overlay.is_private_mode(repo_root)
        else repo_root / "data" / "public" / "WF-01.jsonl"
    )
    wf01_golden = _read_jsonl(wf01_golden_path)
    matched_simple_defs = 0
    for sample in wf01_golden:
        excerpt = sample["state"]["source_excerpt"]
        if "單一檔案微調、純文件／註解更新" in excerpt and not any(
            k in excerpt for k in ("跨模組", "平行", "金流", "權限", "批次刪", "**複雜**", "**中等**")
        ):
            matched_simple_defs += 1
            assert sample["label"] == "simple", (
                f"{sample['sample_id']} describes simple task but was labeled {sample['label']!r}: {excerpt!r}"
            )
            assert sample["state"]["l0_detected_signals"] == {"complex": [], "medium": []}, (
                f"{sample['sample_id']} leaked heading signals into l0_detected_signals"
            )
    assert matched_simple_defs >= 1, (
        "Expected at least 1 explicit simple-task definition in committed WF-01 golden"
    )

    # Also verify BOTH canonical source units (SKILL.md:25 and teamwork-spec.md P0-7) from live read-only docs
    from kevh.dataset.sources import extract_units_for_doc, load_source_docs

    wf01_golden_docs = [
        d for d in load_source_docs(wf_01.SOURCE_SPECS, repo_root=repo_root) if d.split == "golden"
    ]
    live_simple_defs = 0
    for doc in wf01_golden_docs:
        for unit in extract_units_for_doc(doc):
            if "單一檔案微調、純文件／註解更新" in unit.text and not any(
                k in unit.text for k in ("跨模組", "平行", "金流", "權限", "批次刪", "**複雜**", "**中等**")
            ):
                live_simple_defs += 1
                cand = wf_01.build_candidate(unit, "golden")
                assert (cand.label, cand.case_kind, cand.rule_id) == (
                    "simple",
                    "negative",
                    "WF01_R2_SIMPLE_DOC",
                ), f"Live unit {unit.source_ref}:L{unit.start_line} misclassified as {cand.label!r}"
    assert live_simple_defs >= 2, f"Expected >= 2 canonical simple-task units in WF-01 sources, found {live_simple_defs}"


def test_b5_ascii_word_boundary_prevents_substring_false_hits(repo_root: Path) -> None:
    """Regression test for B5: ASCII keywords enforce word boundaries so 'builds' never falsely matches 'ui'."""
    # 1. Exact B5 keyword_hits contract: 'builds' MUST NOT match 'ui'; CJK-adjacent '修改UI按鈕行為' MUST match 'ui'
    r399_text = "候選的 Scenario 對應已寫在上表。N1 批新增的範圍外線索只有上一段 R012 的 builds 適用性。"
    assert keyword_hits(r399_text, ("ui",)) == []
    assert keyword_hits("N1 批新增的範圍外線索只有上一段 R012 的 builds 適用性", ("ui",)) == []
    assert keyword_hits("修改UI按鈕行為", ("ui",)) == ["ui"]
    assert keyword_hits("調整 ui/ux 排版", ("ui", "ux")) == ["ui", "ux"]

    # 2. Prefix / CLI flag / file extension and cross-extractor substring false-hit guards
    assert keyword_hits("使用 MOD_KEY_LOCK 保護寫入", ("MOD_KEY_",)) == ["MOD_KEY_"]
    assert keyword_hits("XMOD_KEY_LOCK", ("MOD_KEY_",)) == []
    assert keyword_hits("執行 --mode fast", ("--mode",)) == ["--mode"]
    assert keyword_hits("執行 --mode-extra 與 foo--mode", ("--mode",)) == []
    assert keyword_hits("更新 README.md 文件", (".md",)) == [".md"]
    assert keyword_hits("更新 README.mdx 與 checksum.md5", (".md",)) == []

    assert keyword_hits("證據等級五態 Confirmed / Rejected", ("confirm",)) == []
    assert keyword_hits("approved print output", ("pr",)) == []
    assert keyword_hits("檢核 PR #17 的變更", ("pr",)) == ["pr"]
    assert keyword_hits("呼叫 wf-dispatch.sh 分派", ("patch",)) == []
    assert keyword_hits("def tokenize_glob(x): pass", ("token",)) == []
    assert keyword_hits("[TARGET_SKILL] 路由說明", ("skill",)) == []
    assert keyword_hits("block pattern attribute position", ("lock", "att", "post"), split_identifiers=True) == []
    assert keyword_hits("AttReport_JS.html saveClaim loadSnapshot", ("att", "save", "snapshot"), split_identifiers=True) == [
        "att",
        "save",
        "snapshot",
    ]

    # 3. Exact m09/rulings.md:399 text MUST NEVER be classified as Finding B by ah_06.classify_state
    r399_state = {
        "section_heading": "N1 批候選對應總表",
        "source_excerpt": r399_text,
    }
    label_399, _, _ = ah_06.classify_state(r399_state)
    assert label_399 != "B", f"m09/rulings.md:399 must never be labeled B, got {label_399!r}"

    # Pure table-index cross-reference note is also excluded from AH-06 dataset candidates
    r399_unit = TextUnit(
        title="N1 批候選對應總表",
        start_line=399,
        end_line=399,
        text=r399_text,
        source_ref="@ai-harness/knowledge/modules/m09/rulings.md",
        source_sha256="e" * 64,
        split="golden",
    )
    assert ah_06.build_candidate(r399_unit, "golden") is None

    # Genuine UI change still -> B, and explicit violation of m09-R001 ruling ID -> draft_conflict
    assert ah_06.classify_state({"section_heading": "按鈕調整", "source_excerpt": "修改UI按鈕行為"}) == (
        "B",
        "positive",
        "AH06_R2_FINDING_B_UX_CHANGE",
    )
    assert ah_06.classify_state({"section_heading": "裁示對照", "source_excerpt": "本案修法違反 m09-R001 裁示邊界"}) == (
        "draft_conflict",
        "positive",
        "AH06_R1_DRAFT_CONFLICT_NO_C",
    )

    # 4. Exhaustive check across ALL committed samples (all 11 nodes, golden/train/val):
    #    - Zero m09/rulings.md:399 pure-index rows in AH-06
    #    - Zero substring-only ASCII keyword signals anywhere in l0_* fields
    all_samples = _load_all_committed_samples(repo_root)
    for sample in all_samples:
        nid = sample["node_id"]
        st = sample["state"]
        if nid == "AH-06":
            assert "R012 的 builds" not in st["source_excerpt"], (
                f"{sample['sample_id']} still includes m09/rulings.md:399 index note"
            )
            ah06_body = ah_06.extract_finding_body(st)
            assert "ui" not in st["l0_ux_change_signals"] or re.search(
                r"(?<![a-z0-9_])ui(?![a-z0-9_])",
                ah06_body.lower(),
            ), f"{sample['sample_id']} has substring-only 'ui' hit"

        if nid == "AH-06":
            text = ah_06.extract_finding_body(st)
        elif nid in ("WF-01", "WF-03", "WF-08", "WF-12", "WF-15"):
            text = strip_metadata_headers(st["source_excerpt"])
        elif nid in ("GAS-08", "GAS-09"):
            text = f"{st['function_or_block']}\n{st['source_excerpt']}"
        else:
            text = f"{st.get('section_heading', '')}\n{st.get('source_excerpt', '')}"
        target = (expand_code_identifiers(text) if nid in ("GAS-08", "GAS-09") else text).lower()

        l0_signals: list[str] = []
        for k, v in st.items():
            if not k.startswith("l0_"):
                continue
            if isinstance(v, list):
                l0_signals.extend(x for x in v if isinstance(x, str))
            elif isinstance(v, dict):
                for vv in v.values():
                    if isinstance(vv, list):
                        l0_signals.extend(x for x in vv if isinstance(x, str))

        for kw in l0_signals:
            if nid == "AH-06" and kw in ("m09-r", "m08-r"):
                assert re.search(r"(?<![a-z0-9_])" + re.escape(kw) + r"\d+(?![a-z0-9_])", target), (
                    f"{sample['sample_id']} invalid ruling prefix signal {kw!r}"
                )
                continue
            kl = kw.lower()
            if re.match(r"^[a-z0-9_]", kl) or re.search(r"[a-z0-9_]$", kl):
                pre = r"(?<![a-z0-9_])" if re.match(r"[a-z0-9_]", kl[0]) else ""
                post = r"(?![a-z0-9_])" if re.search(r"[a-z0-9_]$", kl) else ""
                assert re.search(pre + re.escape(kl) + post, target), (
                    f"{sample['sample_id']} ({nid}) substring-only ASCII signal {kw!r}"
                )


def test_b6_ah06_neutral_definition_with_workflow_word_is_not_class_b(repo_root: Path) -> None:
    """Regression test for B6: AH-06 distinguishes mentioning generic nouns ('流程') from UX/operation changes."""
    # 1. Exact ai-operations.md:55-56 responsibility-allocation definition table MUST NEVER be classified as B
    ai_ops_l55_text = (
        "| 既有情境 | 已知的卡單或診斷情境 |\n"
        "| 共用層 | 多條流程都會經過的層，例如錯誤轉換、RPC 封裝、共用 helper |"
    )
    ai_ops_l55_state = {
        "section_heading": "派出前：責任分配表",
        "source_excerpt": ai_ops_l55_text,
    }
    label_l55, _, _ = ah_06.classify_state(ai_ops_l55_state)
    assert label_l55 != "B", f"ai-operations.md:55 neutral definition must never be labeled B, got {label_l55!r}"

    # Pure neutral definition table is also filtered out of AH-06 dataset candidates
    ai_ops_l55_unit = TextUnit(
        title="派出前：責任分配表",
        start_line=55,
        end_line=56,
        text=ai_ops_l55_text,
        source_ref="@ai-harness/skills/shared/ai-operations.md",
        source_sha256="f" * 64,
        split="golden",
    )
    assert ah_06.build_candidate(ai_ops_l55_unit, "golden") is None

    # Bare loose generic nouns (流程/畫面/欄位/提示/步驟/同仁/使用者/顯示) alone must NOT yield B
    for neutral_text in (
        "委派不得讓實際的審查流程或規格流程割裂。",
        "共用層是多條流程都會經過的層，例如錯誤轉換、RPC 封裝、共用 helper。",
        "| 欄位 | 內容 |\n|---|---|\n| 目的 | 這份工作服務哪幾條完成條件 |",
        "請在說明文件列出畫面欄位與步驟說明，供同仁查閱。",
        "本修法不改變同仁既有操作方式，使用者操作不被擋。",
    ):
        lbl, _, _ = ah_06.classify_state({"section_heading": "說明", "source_excerpt": neutral_text})
        assert lbl != "B", f"Neutral text falsely classified as B: {neutral_text!r}"

    # 2. Genuine colleague-operation-changing fixes MUST be classified as B
    genuine_ux_change_state = {
        "section_heading": "核銷送出確認",
        "source_excerpt": "將原本點擊送出後直接寫入，改為先跳出自訂確認視窗並要求同仁填寫核銷備註",
    }
    assert ah_06.classify_state(genuine_ux_change_state) == (
        "B",
        "positive",
        "AH06_R2_FINDING_B_UX_CHANGE",
    )
    assert ah_06.classify_state(
        {
            "section_heading": "按鈕調整",
            "source_excerpt": "儲存成功後移除自動彈窗，並在主清單新增手動重整按鈕改由使用者刷新。",
        }
    ) == ("B", "positive", "AH06_R2_FINDING_B_UX_CHANGE")

    # 3. Exhaustive check over committed data/golden/AH-06.jsonl (when private overlay active):
    #    - ai-operations.md:55 never appears labeled B (or at all)
    #    - every golden B sample satisfies the compound UX-change rule with non-empty signals and zero neutral tables
    if overlay.is_private_mode(repo_root):
        ah06_golden = _read_jsonl(overlay.overlay_path("data/golden/AH-06.jsonl", repo_root=repo_root))
        b_samples = [s for s in ah06_golden if s["label"] == "B"]
        assert len(b_samples) >= 8, f"Expected >= 8 genuine B samples in AH-06 golden, got {len(b_samples)}"
        for sample in ah06_golden:
            excerpt = sample["state"]["source_excerpt"]
            assert "多條流程都會經過的層" not in excerpt, (
                f"{sample['sample_id']} must not include neutral responsibility table from ai-operations.md:55"
            )
        for sample in b_samples:
            st = sample["state"]
            excerpt = st["source_excerpt"]
            assert st["l0_ux_change_signals"], f"{sample['sample_id']} labeled B without UX change signals"
            assert not ah_06._is_non_finding_unit(strip_metadata_headers(excerpt)), (
                f"{sample['sample_id']} labeled B is a non-finding neutral unit"
            )

    # 4. Horizontal cross-extractor negative guards (WF-08, WF-12, WF-15) against loose-word / heading false hits
    # WF-08: version/status metadata header & directory tree comment must stay false (allow SKIP)
    assert wf_08.classify_state(
        {
            "section_heading": "bdd-acceptance skill 設計文件",
            "source_excerpt": "- 版本：v5（2026-12-07）\n- 狀態：定稿。第四輪設計審查通過；審查紀錄列在標頭。",
        }
    ) == ("false", "negative", "WF08_R2_PURE_PROSE_ALLOW_SKIP")
    assert wf_08.classify_state(
        {
            "section_heading": "6.1 交付物",
            "source_excerpt": "bdd-acceptance/\n  templates/acceptance-spec.md  # 驗收規格模板",
        }
    ) == ("false", "negative", "WF08_R2_PURE_PROSE_ALLOW_SKIP")

    # WF-12: pure date/version metadata under a heading containing '紅燈' & pure path listing must stay false
    assert wf_12.classify_state(
        {
            "section_heading": "設計：以案例為核准與紅燈證據的單位",
            "source_excerpt": "- 日期：2026-12-06\n- 狀態：第 12 版。第 11 版已由使用者核定。",
        }
    ) == ("false", "negative", "WF12_R2_NO_BEHAVIOR_IMPACT")
    assert wf_12.classify_state(
        {
            "section_heading": "bdd-acceptance",
            "source_excerpt": "- 測試清單模板：`../templates/test-manifest.md`\n- 核對腳本：`../tools/ac_trace.py`",
        }
    ) == ("false", "negative", "WF12_R2_NO_BEHAVIOR_IMPACT")

    # WF-15: normal integrator role description mentioning '合併回 main' is full_branch_workflow, NOT high_risk_split
    assert wf_15.classify_state(
        {
            "section_heading": "3. 分支結構與角色",
            "source_excerpt": "| 整合者 | 固定的整合 worktree | 核對 SHA 並依序合併階段、執行整合驗證、合併回 `main` |",
        }
    )[0] == "full_branch_workflow"


def test_b7_ah06_tech_conflict_and_negated_conflict_not_draft_conflict(repo_root: Path) -> None:
    """Regression test for B7: AH-06 separates CSS/tech conflicts and negated conflicts from draft-ruling conflicts."""
    # 1. Loose bare words ('衝突', '取代', '鎖定', 'fence', '裁示') must not exist in DRAFT_RULING_SIGNALS
    for loose_word in ("衝突", "取代", "鎖定", "fence", "裁示", "draft", "ruling"):
        assert loose_word not in ah_06.DRAFT_RULING_SIGNALS, (
            f"Loose bare signal {loose_word!r} must be removed from ah_06.DRAFT_RULING_SIGNALS"
        )

    # 2. Exact build-changelog-127-triage.md:189 (#58 border-collapse CSS conflict) MUST NOT be draft_conflict (or B)
    triage_l189_text = (
        "| #58 | 2026-04-29 | m09/程式碼.js:4249 | 「vendor區隔線改3px double（解border-collapse衝突）」："
        "兩處同步——`_buildAPPrintCss`(列印)改3px double #999、AP_TPL.html(Modal)改3px double #ccc；"
        "因1px double多數瀏覽器fallback成solid故改3px。 | 1(七步)、5(列印) | "
        "應付帳款總表(F07)列印CSS樣式修正，未改變列印內容或業務資料，僅視覺呈現修補。 |"
    )
    res_l189 = ah_06.classify_state({"section_heading": "表格一：127 筆逐筆分類", "source_excerpt": triage_l189_text})
    assert res_l189[0] != "draft_conflict", f"border-collapse CSS conflict mislabeled draft_conflict: {res_l189}"
    assert res_l189 == ("A", "negative", "AH06_R3_FINDING_A_TECH_DEFECT")

    # Also verify build-changelog-127-triage.md:190 (#57 border-collapse + 純CSS樣式調整被B58取代) -> A
    triage_l190_text = (
        "| #57 | 2026-04-29 | m09/程式碼.js:4257 | 「vendor區隔線粗細對齊thead（1px solid #999）」："
        "應付帳款總表Modal螢幕版樣式調整，並註記Build #58發現此版本被border-collapse衝突蓋掉而重做。 | "
        "提及但行為無關 | 純CSS樣式調整(後續被B58取代)，未涉及業務資料或列印輸出本身內容，未明文提及列印。 |"
    )
    res_l190 = ah_06.classify_state({"section_heading": "表格一：127 筆逐筆分類", "source_excerpt": triage_l190_text})
    assert res_l190[0] != "draft_conflict"
    assert res_l190 == ("A", "negative", "AH06_R3_FINDING_A_TECH_DEFECT")

    # 3. Exact build-changelog-127-triage.md:216 (#448_F4 race condition, negated conflict) MUST NOT be draft_conflict
    triage_l216_text = (
        "| #448_F4 | 2026-09-03 | 1(七步) | 無較新影響 | (無對應現有情境) | 完整比對 | "
        "實作層 race condition 修復，未見與現有情境衝突。 【09-29主審複核：本輪已逐條讀 "
        "`m09-bdd-scenarios-v1.8.md` 對應情境（1.1/1.3、3.1/3.5）完整 Given/When/Then 與「變更紀錄對照」欄後判定，"
        "非僅 grep，屬完整比對】 |  |"
    )
    res_l216 = ah_06.classify_state(
        {"section_heading": "表格二：相關條目的情境影響判定（101 筆）", "source_excerpt": triage_l216_text}
    )
    assert res_l216[0] != "draft_conflict", f"Negated conflict mislabeled draft_conflict: {res_l216}"
    assert res_l216 == ("A", "negative", "AH06_R3_FINDING_A_TECH_DEFECT")

    # 4. Technical conflicts & explicit conflict/ruling negation guards MUST NEVER yield draft_conflict
    for non_draft_text in (
        "修正 CSS 衝突與 border-collapse 格線重疊問題，僅視覺呈現修補。",
        "rebase 分支時解開 merge conflict 並補齊單元測試。",
        "CLEAN marker alias 衝突 fail closed，不改資料契約。",
        "實作層調整與既有規則無衝突。",
        "確認此次重構與現有流程未衝突且沒有衝突。",
        "這筆修補與既有情境不衝突。",
        "經查證本修法未違反裁示，亦不涉及裁示條文。",
        "核對結果未違反 m09-R001 裁示規範，無需調整。",
        "固定版本行為符合規格，不需 Uria 裁示。",
        "| 26.1 | 2023 | 本身無逐字 Uria 裁示引用 | 無 | 非裁示來源 | 掃描無 Uria 句 |",
    ):
        lbl, _, _ = ah_06.classify_state({"section_heading": "審查紀錄", "source_excerpt": non_draft_text})
        assert lbl != "draft_conflict", f"Non-ruling / negated text falsely labeled draft_conflict: {non_draft_text!r}"

    # 5. Genuine m09-R001 draft ruling write-lock conflict MUST yield draft_conflict and NEVER Finding C
    genuine_draft_ruling_state = {
        "section_heading": "寫入鎖審查發現",
        "source_excerpt": "本修法在未取得寫入鎖情況下直接覆寫請款狀態，違反 m09-R001 draft ruling 寫入鎖裁示，可能衝突，待核准。",
    }
    res_r001 = ah_06.classify_state(genuine_draft_ruling_state)
    assert res_r001 == ("draft_conflict", "positive", "AH06_R1_DRAFT_CONFLICT_NO_C")
    assert res_r001[0] != "C"

    # 6. Exhaustive check over committed data/golden/AH-06.jsonl (when private overlay active):
    #    - Zero CSS/tech conflicts or negated conflict phrases labeled draft_conflict
    #    - Healthy non-zero class balance across A, B, draft_conflict in golden
    if overlay.is_private_mode(repo_root):
        ah06_golden = _read_jsonl(overlay.overlay_path("data/golden/AH-06.jsonl", repo_root=repo_root))
        assert len(ah06_golden) == 48
        golden_counts = {
            lbl: sum(1 for s in ah06_golden if s["label"] == lbl)
            for lbl in ("A", "B", "draft_conflict")
        }
        assert golden_counts["A"] >= 10, f"AH-06 golden A count too low: {golden_counts}"
        assert golden_counts["B"] >= 10, f"AH-06 golden B count too low: {golden_counts}"
        assert golden_counts["draft_conflict"] >= 10, f"AH-06 golden draft_conflict count too low: {golden_counts}"

        forbidden_in_draft_conflict_re = re.compile(
            r"border-collapse|merge\s+conflict|css\s*衝突|alias\s*衝突|"
            r"未見與[^。\n；;]*衝突|無衝突|未衝突|不衝突|沒有衝突|未違反[^。\n；;]*裁示|不涉及裁示|\|\s*非裁示來源\s*\|",
            re.IGNORECASE,
        )
        all_ah06 = [s for s in _load_all_committed_samples(repo_root) if s["node_id"] == "AH-06"]
        for sample in all_ah06:
            st = sample["state"]
            assert "衝突" not in st["l0_draft_signals"], (
                f"{sample['sample_id']} still emits bare '衝突' in l0_draft_signals"
            )
            if sample["label"] == "draft_conflict":
                assert st["l0_draft_signals"], f"{sample['sample_id']} labeled draft_conflict with empty signals"
                assert not forbidden_in_draft_conflict_re.search(st["source_excerpt"]), (
                    f"{sample['sample_id']} labeled draft_conflict despite tech/negated conflict: {st['source_excerpt']!r}"
                )


def test_b8_ah06_terminology_and_authority_order_not_draft_conflict(repo_root: Path) -> None:
    """Regression test for B8: AH-06 excludes terminology/authority-order definitions and mention-only ruling names."""
    # 1. Mention-only ruling terms must NOT be in DRAFT_RULING_SIGNALS
    for mention_only in (
        "Uria 裁示",
        "同一裁示",
        "有效裁示",
        "正式裁示",
        "升格裁示",
        "模組裁示",
        "逐項裁示",
        "既有裁示",
        "ruling id",
    ):
        assert mention_only not in ah_06.DRAFT_RULING_SIGNALS, (
            f"Mention-only term {mention_only!r} must be removed from ah_06.DRAFT_RULING_SIGNALS"
        )

    # 2. Exact build-changelog-127-triage.md:65 terminology & authority-order paragraph MUST NOT be draft_conflict
    triage_l65_text = (
        "- 「細化」「取代」「衝突」「情境缺口」「另一條路徑（不涵蓋）」：均為本任務指定的影響判定用語，"
        "判定時一律先比對權威順序（Uria 裁示 ＞ 七步標準(0903) ＞ 規劃書與 change-plans ＞ Build 變更紀錄）"
        "與日期先後；「情境缺口」專指某規則完全未被現有情境的 Given/When/Then 提及"
        "（非細化既有規則，是規則本身缺席）。"
    )
    res_l65 = ah_06.classify_state({"section_heading": "用詞約定", "source_excerpt": triage_l65_text})
    assert res_l65[0] != "draft_conflict", f"Terminology/authority-order text mislabeled draft_conflict: {res_l65}"
    assert res_l65 == ("A", "negative", "AH06_R3_FINDING_A_TECH_DEFECT")

    # Also verify build_candidate filters pure terminology / authority-order definitions out of candidates
    triage_l65_unit = TextUnit(
        title="用詞約定",
        start_line=65,
        end_line=65,
        text=triage_l65_text,
        source_ref="@ai-harness/knowledge/modules/m09/specs/evidence/build-changelog-127-triage.md",
        source_sha256="c" * 64,
        split="golden",
    )
    assert ah_06.build_candidate(triage_l65_unit, "golden") is None

    # 3. Other pure terminology / classification definitions and bare ruling-name mentions MUST NOT be draft_conflict
    for non_conflict_text in (
        "- 「去向」分四類：draft 條目、待核對候選、非裁示來源、歷史；一個情境的不同 Then 去向不同時，寫「draft 條目＋待核對候選」。",
        "判定順序依權威順序（Uria 裁示 ＞ 規劃書 ＞ Build 變更紀錄）排列。",
        "把本原則套用到列印場景，屬同一裁示的落地，不是新裁示。",
        "建議條文均為草稿，尚未修改 harness、升格裁示或建立 PR。",
        "內容屬單一模組裁示，依目錄邊界歸入模組資料夾。",
    ):
        lbl, _, _ = ah_06.classify_state({"section_heading": "說明", "source_excerpt": non_conflict_text})
        assert lbl != "draft_conflict", f"Terminology/mention-only text falsely labeled draft_conflict: {non_conflict_text!r}"

    # 4. Exhaustive check over committed data/golden/AH-06.jsonl (when private overlay active):
    #    - build-changelog-127-triage.md:65 never appears labeled draft_conflict (and is filtered from golden)
    #    - Zero terminology/authority-order definitions labeled draft_conflict
    if overlay.is_private_mode(repo_root):
        ah06_golden = _read_jsonl(overlay.overlay_path("data/golden/AH-06.jsonl", repo_root=repo_root))
        for sample in ah06_golden:
            excerpt = sample["state"]["source_excerpt"]
            assert "均為本任務指定的影響判定用語" not in excerpt, (
                f"{sample['sample_id']} must not include build-changelog-127-triage.md:65 terminology definition"
            )
            assert "權威順序（Uria 裁示" not in excerpt, (
                f"{sample['sample_id']} must not include authority-order definition"
            )

        all_ah06 = [s for s in _load_all_committed_samples(repo_root) if s["node_id"] == "AH-06"]
        for sample in all_ah06:
            st = sample["state"]
            assert "Uria 裁示" not in st["l0_draft_signals"]
            assert "同一裁示" not in st["l0_draft_signals"]
            if sample["label"] == "draft_conflict":
                assert not ah_06._is_non_finding_unit(
                    strip_metadata_headers(st["source_excerpt"]),
                    section_heading=st.get("section_heading", ""),
                ), f"{sample['sample_id']} labeled draft_conflict is a non-finding definition unit"


def test_b9_ah06_clause_scoped_negation_preserves_explicit_conflict_and_ux_change() -> None:
    """Regression test for B9: negation in clause A never suppresses explicit draft_conflict or UX change in clause B."""
    # 1. Unrelated CSS no-conflict sentence before explicit m09-R001 draft ruling violation -> draft_conflict
    case_1 = (
        "CSS 樣式無衝突。"
        "本修法在未取得寫入鎖情況下直接覆寫請款狀態，違反 m09-R001 draft ruling 寫入鎖裁示，可能衝突，待核准。"
    )
    res_1 = ah_06.classify_state({"section_heading": "請款寫入檢查", "source_excerpt": case_1})
    assert res_1 == ("draft_conflict", "positive", "AH06_R1_DRAFT_CONFLICT_NO_C")

    # 2. Adversative comma transition ('，但') after zero-logic-change clause -> draft_conflict
    case_2 = "本輪零邏輯改動，但發現現有程式違反 m09-R001 draft ruling，可能衝突，待核准。"
    res_2 = ah_06.classify_state({"section_heading": "相容性核查", "source_excerpt": case_2})
    assert res_2 == ("draft_conflict", "positive", "AH06_R1_DRAFT_CONFLICT_NO_C")

    # 3. Pure CSS / no-impact clause followed by explicit UX/operation change clause -> B
    case_3 = "純 CSS 樣式微調未改列印內容。但送出按鈕改為強制先跳出自訂確認視窗並要求同仁填寫核銷備註。"
    res_3 = ah_06.classify_state({"section_heading": "送出互動", "source_excerpt": case_3})
    assert res_3 == ("B", "positive", "AH06_R2_FINDING_B_UX_CHANGE")

    # Additional mixed UX clauses (sentence boundary and comma adversative transition) -> B
    for mixed_ux in (
        "視覺微調不影響操作。但送出按鈕改為先跳出確認視窗並要求同仁輸入核銷備註。",
        "純樣式修補不改操作，但送出按鈕改為先跳出確認視窗並要求同仁輸入核銷備註。",
    ):
        res_ux = ah_06.classify_state({"section_heading": "操作變動", "source_excerpt": mixed_ux})
        assert res_ux == ("B", "positive", "AH06_R2_FINDING_B_UX_CHANGE"), (
            f"Mixed UX narrative misclassified as {res_ux}: {mixed_ux!r}"
        )

    # 4. Single-clause negation cases MUST still stay neither draft_conflict nor B (i.e. A)
    for single_neg in (
        "實作層 race condition 修復，未見與現有情境衝突",
        "border-collapse 造成區隔線樣式衝突，未改變列印內容或業務資料",
        "本輪零邏輯改動，未改變列印內容。",
    ):
        res_neg = ah_06.classify_state({"section_heading": "技術修補", "source_excerpt": single_neg})
        assert res_neg[0] not in ("draft_conflict", "B"), (
            f"Single-clause negation falsely classified as {res_neg}: {single_neg!r}"
        )
        assert res_neg == ("A", "negative", "AH06_R3_FINDING_A_TECH_DEFECT")


def test_b10_ah06_raw_draft_ruling_metadata_is_not_draft_conflict(repo_root: Path) -> None:
    """Regression test for B10: raw draft-ruling metadata/explanations MUST NEVER trigger draft_conflict."""
    # 1. Pure metadata tokens and bare ruling references must NOT exist in DRAFT_RULING_SIGNALS
    for forbidden_meta in (
        "status: draft",
        "superseded_by",
        "supersedes",
        "m08-r",
        "m09-r",
        "draft ruling",
        "draft 裁示",
        "draft 條目",
        "草稿裁示",
        "待核准",
        "未核准",
        "寫入鎖",
        "請款寫入守門",
    ):
        assert forbidden_meta not in ah_06.DRAFT_RULING_SIGNALS, (
            f"Non-conflict metadata/reference token {forbidden_meta!r} must not be in ah_06.DRAFT_RULING_SIGNALS"
        )

    # 2. Exact verbatim m09/rulings.md:268 (three-layer data authority, status: draft, superseded_by: null,
    #    review_impact: none) MUST NEVER be classified as draft_conflict (and build_candidate returns None)
    m09_r268_raw = (
        "id: m09-R008\n"
        "statement: M09 本地資料層分工為三層：RAGIC 是正式請款業務資料的權威來源，"
        "Google Sheets 是跨電腦共用的 projection cache，瀏覽器 IndexedDB 是各電腦本地讀取加速與操作恢復資料\n"
        "scope:\n"
        "  module: m09\n"
        "  area: authority-layers\n"
        'effective_date: "2026-08-20"\n'
        "sources: [S16]\n"
        "status: draft\n"
        "superseded_by: null\n"
        "review_impact: none"
    )
    res_r268 = ah_06.classify_state({"section_heading": "m09 有效裁示總表", "source_excerpt": m09_r268_raw})
    assert res_r268[0] != "draft_conflict", f"Raw m09/rulings.md:268 mislabeled draft_conflict: {res_r268}"

    # Verify live read-only m09/rulings.md:268 block directly from disk when private overlay active
    if overlay.is_private_mode(repo_root):
        ai_harness_root = registry.resolve_root("ai-harness", repo_root=repo_root)
        m09_lines = (ai_harness_root / "knowledge" / "modules" / "m09" / "rulings.md").read_text(encoding="utf-8").splitlines()
        live_r268 = "\n".join(m09_lines[267:277])
        assert "review_impact: none" in live_r268 and "superseded_by: null" in live_r268
        assert ah_06.classify_state({"section_heading": "m09 rulings", "source_excerpt": live_r268})[0] != "draft_conflict"

        r268_unit = TextUnit(
            title="m09 有效裁示總表",
            start_line=268,
            end_line=277,
            text=live_r268,
            source_ref="@ai-harness/knowledge/modules/m09/rulings.md",
            source_sha256="a" * 64,
            split="golden",
        )
        assert ah_06.build_candidate(r268_unit, "golden") is None

    # 3. Any metadata-only paragraph (status: draft + superseded_by: null + m09-R001 / m09-R011 without
    #    contradiction/violation finding semantics) MUST NEVER trigger draft_conflict
    for metadata_only in (
        "id: m09-R011\nstatement: 三層資料分工說明。\nstatus: draft\nsuperseded_by: null\nreview_impact: none",
        "id: m09-R001\nstatus: draft\nsuperseded_by: null\nstatement: 請款寫入守門與背景同步原則說明。",
        "條目 m09-R001 目前狀態為 status: draft，superseded_by: null，尚無取代關係。",
        "本案涉及 m09-R001 邊界，僅記錄相關裁示條文編號供後續查閱。",
        "PR 僅重構快取函式並完全遵守 m09-R001 draft ruling 規範，未改變操作方式。",
        "| 31.12 | 2449 | Uria 本人裁定 | m08-R002、m08-R010 | draft 條目 | 原則句對應 R002 |",
    ):
        lbl, _, _ = ah_06.classify_state({"section_heading": "裁示元資料", "source_excerpt": metadata_only})
        assert lbl != "draft_conflict", f"Metadata-only text falsely labeled draft_conflict: {metadata_only!r}"

    # 4. Explicit PR finding satisfying two-condition conjunction (ruling ref AND violation/conflict action)
    #    MUST return draft_conflict (positive or boundary) and NEVER Finding C
    explicit_conflict = ah_06.classify_state(
        {
            "finding_proposal": "PR 修法在未取得寫入鎖情況下直接拒絕送出，明確違反 m09-R001（draft 裁示），可能衝突，待核准。",
            "section_heading": "請款寫入審查",
            "source_excerpt": "裁示背景摘錄 m09-R001（m09/claim-write）：單筆寫入不得被系統擋下。",
        }
    )
    assert explicit_conflict == ("draft_conflict", "positive", "AH06_R1_DRAFT_CONFLICT_NO_C")
    assert explicit_conflict[0] != "C"

    boundary_conflict = ah_06.classify_state(
        {
            "finding_proposal": "PR 擬於併發編輯時鎖定表單並跳出確認視窗，與草稿裁示 m09-R003 直接衝突，可能衝突，待核准。",
            "section_heading": "併發編輯審查",
            "source_excerpt": "裁示背景摘錄 m09-R003（m09/concurrent-edit）：併發編輯不鎖、不擋、不問。",
        }
    )
    assert boundary_conflict == ("draft_conflict", "boundary", "AH06_R1_DRAFT_CONFLICT_NO_C")

    # 5. Exhaustive check over ALL committed AH-06 samples (when private overlay active):
    #    - Zero raw ruling YAML / review_impact: none / superseded_by: null / m09-R008 / m08-R013
    #    - Every sample carries paired finding_proposal & zero cross-split finding_proposal near-duplicates
    #    - Every draft_conflict sample has genuine conflict-action semantics (not metadata-only)
    if overlay.is_private_mode(repo_root):
        all_ah06 = [s for s in _load_all_committed_samples(repo_root) if s["node_id"] == "AH-06"]
        assert len(all_ah06) == 84
        raw_meta_re = re.compile(r"superseded_by\s*:|review_impact\s*:\s*none|status\s*:\s*draft", re.IGNORECASE)
        for sample in all_ah06:
            st = sample["state"]
            assert sample["source_role"] == "paired_target_and_excerpt"
            assert isinstance(st.get("finding_proposal"), str) and st["finding_proposal"].strip()
            assert not raw_meta_re.search(st["source_excerpt"]), (
                f"{sample['sample_id']} contains raw ruling YAML metadata in source_excerpt"
            )
            assert not raw_meta_re.search(st["finding_proposal"]), (
                f"{sample['sample_id']} contains raw ruling YAML metadata in finding_proposal"
            )
            assert "m09-R008" not in st["source_excerpt"] and "m08-R013" not in st["source_excerpt"], (
                f"{sample['sample_id']} includes review_impact: none ruling"
            )
            if sample["label"] == "draft_conflict":
                prop = st["finding_proposal"]
                assert any(
                    tok in prop
                    for tok in ("違反", "牴觸", "衝突", "背離", "繞過", "推翻", "覆寫", "未遵守", "不符", "落在鐵律禁止")
                ), f"{sample['sample_id']} labeled draft_conflict without explicit conflict action: {prop!r}"

        from kevh.dataset.leakage import _detect_cross_split_text_duplicates

        prop_records = [
            (s["sample_id"], s["node_id"], s["split"], "finding_proposal", s["state"]["finding_proposal"])
            for s in all_ah06
        ]
        prop_leak = _detect_cross_split_text_duplicates(prop_records, threshold=0.80, shingle_k=5)
        assert prop_leak["ok"] is True, f"Cross-split finding_proposal leakage detected: {prop_leak}"


def test_b11_ah06_entry_point_expansion_is_class_b_and_leakage_checks_finding_proposal(repo_root: Path) -> None:
    """Regression test for B11: entry-point expansion MUST classify as B, and leakage.py natively checks finding_proposal."""
    # 1. Exact build-changelog-127-triage.md:307 summary (and inline paraphrase) MUST classify as B
    #    ("後端邏輯不變" MUST NEVER cancel frontend entry-point / capability expansion)
    triage_l307_inline = (
        "| #37 | 2026-04-23 | 1(七步) | 無較新影響 | (無對應現有情境) | 完整比對 | "
        "編輯(F03)簽核日期功能之入口擴充(原僅無合約單可用)，後端邏輯不變。 |"
    )
    assert ah_06.classify_state({"section_heading": "表格二：相關條目的情境影響判定（101 筆）", "source_excerpt": triage_l307_inline}) == (
        "B",
        "positive",
        "AH06_R2_FINDING_B_UX_CHANGE",
    )
    assert ah_06.classify_state(
        {
            "finding_proposal": "Build 異動審查發現：簽核日期功能之入口擴充（原僅無合約單可用），後端邏輯不變。",
            "section_heading": "Build #37",
            "source_excerpt": triage_l307_inline,
        }
    ) == ("B", "positive", "AH06_R2_FINDING_B_UX_CHANGE")

    # Verify live read-only build-changelog-127-triage.md line 307 AND line 197 when private overlay active
    if overlay.is_private_mode(repo_root):
        ai_harness_root = registry.resolve_root("ai-harness", repo_root=repo_root)
        triage_lines = (
            ai_harness_root / "knowledge" / "modules" / "m09" / "specs" / "evidence" / "build-changelog-127-triage.md"
        ).read_text(encoding="utf-8").splitlines()
        live_l197 = triage_lines[196]
        live_l307 = triage_lines[306]
        assert "#37" in live_l197 and "#37" in live_l307 and "入口擴充" in live_l307
        assert ah_06.classify_state({"section_heading": "表格一：127 筆逐筆分類", "source_excerpt": live_l197}) == (
            "B",
            "positive",
            "AH06_R2_FINDING_B_UX_CHANGE",
        )
        assert ah_06.classify_state({"section_heading": "表格二：相關條目的情境影響判定（101 筆）", "source_excerpt": live_l307}) == (
            "B",
            "positive",
            "AH06_R2_FINDING_B_UX_CHANGE",
        )

    # Additional entry-point / editing-scope expansion phrasings MUST classify as B
    for expansion_text in (
        "前端新增入口供有合約單編輯簽核日期，後端邏輯不變。",
        "開放編輯無合約單列表三欄內容，後端僅補寫入分支。",
        "開放操作能力讓採購主管直接調整期程日期。",
        "合約單原無編輯入口，本次窄幅開啟且僅限待複核狀態。",
        "主清單 inline編輯範圍擴充，讓同仁可直接修改用途說明。",
    ):
        assert ah_06.classify_state({"section_heading": "入口擴充", "source_excerpt": expansion_text}) == (
            "B",
            "positive",
            "AH06_R2_FINDING_B_UX_CHANGE",
        ), f"Entry-point expansion misclassified: {expansion_text!r}"

    # Pure technical fixes / negated entry-point wording MUST stay A
    for tech_only in (
        "RAGIC pagination 參數修正（start→offset），未擴充操作入口亦未改變畫面。",
        "修正 verified:false 後 nested callback 遺失造成永久 syncing 的同步狀態 bug。",
    ):
        assert ah_06.classify_state({"section_heading": "技術修補", "source_excerpt": tech_only}) == (
            "A",
            "negative",
            "AH06_R3_FINDING_A_TECH_DEFECT",
        )

    # 2. Exhaustive audit over committed data/golden/AH-06.jsonl (when private overlay active):
    #    - Zero A-class samples contain entry-point/capability expansion semantics
    #    - Zero duplicate Build IDs across golden (no contradictory Table 1 vs Table 2 duplicates)
    if overlay.is_private_mode(repo_root):
        ah06_golden = _read_jsonl(overlay.overlay_path("data/golden/AH-06.jsonl", repo_root=repo_root))
        entry_expansion_guard_re = re.compile(
            r"入口擴充|新增入口|入口新增|開放編輯|開放操作|窄幅開啟|原僅[^。\n；;，,]{1,16}可用|原無[^。\n；;，,]{0,8}入口|inline編輯範圍擴充"
        )
        seen_build_ids: dict[str, str] = {}
        for sample in ah06_golden:
            prop = sample["state"]["finding_proposal"]
            if sample["label"] == "A":
                assert not entry_expansion_guard_re.search(prop), (
                    f"{sample['sample_id']} labeled A despite entry-point expansion wording: {prop!r}"
                )
            m = re.search(r"\|\s*(#[0-9A-Za-z_]+)\s*\|", prop)
            if m:
                bid = m.group(1)
                assert bid not in seen_build_ids, (
                    f"Duplicate Build {bid} in AH-06 golden: {seen_build_ids[bid]} and {sample['sample_id']}"
                )
                seen_build_ids[bid] = sample["sample_id"]

    # 3. leakage.py natively includes 'finding_proposal' in _EXPLICIT_SCENARIO_KEYS and catches
    #    cross-split identical finding_proposal even with different source_sha256, different
    #    scenario_group_id, and long distinct source_excerpts that dilute full-state/decision_core similarity
    from kevh.dataset.leakage import _EXPLICIT_SCENARIO_KEYS, extract_decision_core_views

    assert "finding_proposal" in _EXPLICIT_SCENARIO_KEYS
    shared_proposal = "PR 擬將核銷送出按鈕改為先跳出確認視窗並要求同仁檢核金額，未違反既有裁示。"
    long_bg_a = (
        "甲檔案背景摘錄：本章節詳細說明 M08 合約模組於 2026 年初導入本機快取投影與分段同步機制後的"
        "設計演進歷程，涵蓋批次重建排程、配額監控門檻、報表匯出欄位對齊、稅額拆算驗算與多裝置登入"
        "身分快取失效重試策略等完整架構背景說明，長度遠大於單一審查發現摘要。"
    )
    long_bg_b = (
        "乙檔案背景摘錄：此規劃文件完整記載 M09 請款模組七步讀秒測試、管理員面板唯讀探針、歷史單據"
        "安全接合台、附件權限細項矩陣、跨公司隔離通知與外部系統限流保護的歷史脈絡與檢核步驟清單，"
        "內容與甲檔案完全無關且足以稀釋整段 state 字串相似度。"
    )
    proposal_leak_pair = [
        {
            "sample_id": "NEG-PROP-TRAIN",
            "node_id": "AH-06",
            "split": "train",
            "source_sha256": "1" * 64,
            "scenario_group_id": "AH-06:grp:aaaaaaaaaaaa",
            "decision_core": f"{shared_proposal}\n{long_bg_a}",
            "state": {
                "finding_proposal": shared_proposal,
                "section_heading": "甲背景",
                "source_excerpt": long_bg_a,
            },
        },
        {
            "sample_id": "NEG-PROP-GOLDEN",
            "node_id": "AH-06",
            "split": "golden",
            "source_sha256": "2" * 64,
            "scenario_group_id": "AH-06:grp:bbbbbbbbbbbb",
            "decision_core": f"{shared_proposal}\n{long_bg_b}",
            "state": {
                "finding_proposal": shared_proposal,
                "section_heading": "乙背景",
                "source_excerpt": long_bg_b,
            },
        },
    ]
    views = dict(extract_decision_core_views(proposal_leak_pair[0]))
    assert "state_scenario_fields" in views and shared_proposal in views["state_scenario_fields"]
    assert check_source_hash_leakage(proposal_leak_pair)["ok"] is True
    assert check_scenario_group_leakage(proposal_leak_pair)["ok"] is True
    assert check_near_duplicate_leakage(proposal_leak_pair)["ok"] is True
    core_leak = check_decision_core_leakage(proposal_leak_pair)
    assert core_leak["ok"] is False
    assert core_leak["exact_match_count"] >= 1
    assert check_all_leakage(proposal_leak_pair)["ok"] is False


def test_scenario_group_id_independent_of_split_and_caught_by_leakage(repo_root: Path) -> None:
    """scenario_group_id must depend strictly on content (never split) so leakage.py independently catches reuse."""
    all_samples = _load_all_committed_samples(repo_root)
    for sample in all_samples:
        gid = sample["scenario_group_id"]
        assert not any(sp in gid.lower() for sp in ("golden", "train", "val")), (
            f"{sample['sample_id']} scenario_group_id embeds split name: {gid!r}"
        )

    unit_train = TextUnit(
        title="寫入鎖定檢查",
        start_line=10,
        end_line=18,
        text="送出請款單前應先核對鎖定狀態並記錄異動來源雜湊。",
        source_ref="@ai-harness/knowledge/file_a.md",
        source_sha256="a" * 64,
        split="train",
    )
    unit_golden = TextUnit(
        title="寫入鎖定檢查",
        start_line=92,
        end_line=100,
        text="送出請款單前應先核對鎖定狀態並記錄異動來源雜湊。",
        source_ref="@ai-harness/knowledge/file_b.md",
        source_sha256="b" * 64,
        split="golden",
    )
    gid_train = make_scenario_group_id("AH-07", "train", unit_train, "ctx-train")
    gid_golden = make_scenario_group_id("AH-07", "golden", unit_golden, "ctx-golden")
    assert gid_train == gid_golden
    assert "train" not in gid_train and "golden" not in gid_golden

    # Even with different source_sha256 and different wrapped state text, shared group ID MUST be caught
    synthetic_pair = [
        {
            "sample_id": "SYN-GRP-TRAIN",
            "node_id": "AH-07",
            "split": "train",
            "source_sha256": unit_train.source_sha256,
            "scenario_group_id": gid_train,
            "decision_core": "訓練側獨立背景文字甲",
            "state": {"section_heading": "甲", "source_excerpt": "訓練側獨立背景文字甲"},
        },
        {
            "sample_id": "SYN-GRP-GOLDEN",
            "node_id": "AH-07",
            "split": "golden",
            "source_sha256": unit_golden.source_sha256,
            "scenario_group_id": gid_golden,
            "decision_core": "黃金側完全不同描述乙",
            "state": {"section_heading": "乙", "source_excerpt": "黃金側完全不同描述乙"},
        },
    ]
    assert check_source_hash_leakage(synthetic_pair)["ok"] is True
    grp_res = check_scenario_group_leakage(synthetic_pair)
    assert grp_res["ok"] is False
    assert grp_res["global_overlap_count"] == 1
    assert check_all_leakage(synthetic_pair)["ok"] is False


def test_no_secrets_or_local_paths_in_outputs_and_sanitizer(repo_root: Path) -> None:
    """Zero secret findings or local home absolute paths in data/ and reports/; sanitizer cleans inputs."""
    data_findings = secrets.scan_directory(repo_root / "data")
    report_findings = secrets.scan_directory(repo_root / "reports")
    assert data_findings == []
    assert report_findings == []

    local_prefix = "/" + "Users/"
    for target_dir in (repo_root / "data", repo_root / "reports"):
        for file_path in sorted(target_dir.rglob("*")):
            if file_path.is_file():
                assert local_prefix not in file_path.read_text(encoding="utf-8")

    # Dynamically construct synthetic secret strings so test source stays clean
    dirty = " ".join(
        [
            local_prefix + "tester/secret.md",
            "https" + "://example.internal/private",
            "ghp_" + "A" * 36,
            "身分" + "已核對",
        ]
    )
    cleaned = sanitize_text(dirty)
    assert secrets.scan_text(cleaned) == []
    assert local_prefix not in cleaned


def test_validation_report_discloses_assumption_a3(repo_root: Path) -> None:
    """reports/dataset-validation.json passes all gates and explicitly discloses Assumption A3 and source roles."""
    if not overlay.is_private_mode(repo_root):
        pytest.skip("private-only: reports/dataset-validation.json moved to .private/")
    report = json.loads(
        overlay.overlay_path("reports/dataset-validation.json", repo_root=repo_root).read_text(
            encoding="utf-8"
        )
    )
    assert report["ok"] is True
    a3 = report["assumption_a3"]
    assert "A3" in a3
    assert "確定性規則" in a3
    assert "不等同人工標註" in a3
    assert "ECE" in a3
    assert "direct_decision_excerpt" in report["source_role_disclosure"]
    assert "paired_target_and_excerpt" in report["source_role_disclosure"]
    paired_desc = report["source_role_disclosure"]["paired_target_and_excerpt"]
    assert "AH-06" in paired_desc
    assert "AH-07" in paired_desc
    assert "非歷史事件記錄" in paired_desc
    prov = report["provenance_disclosure"]
    assert "source_sha256" in prov["source_sha256_scope"]
    assert "AH-06" in prov["paired_synthetic_contexts"]
    ah06_prov = prov["paired_synthetic_contexts"]["AH-06"]
    assert ah06_prov["source_role"] == "paired_target_and_excerpt"
    assert ah06_prov["synthetic_fields"] == ["finding_proposal"]
    assert "非歷史 PR 事件記錄" in ah06_prov["assumption"]
    assert "AH-07" in prov["paired_synthetic_contexts"]
    ah07_prov = prov["paired_synthetic_contexts"]["AH-07"]
    assert ah07_prov["source_role"] == "paired_target_and_excerpt"
    assert "SPLIT_TRIAGE_CONTEXTS" in ah07_prov["assumption"]
    assert "非歷史事件記錄" in ah07_prov["assumption"]
    assert sum(report["source_role_distribution"].values()) == report["totals"]["all"]
    assert report["coverage"]["source_sha256_coverage"] == 1.0
    assert report["coverage"]["draft_status_coverage"] == 1.0
    assert report["coverage"]["finding_c_count"] == 0
    assert report["coverage"]["answer_leak_count"] == 0
    assert report["coverage"]["secret_scan_findings"] == 0
    assert report["ruling_corpus_disclosure"]["approved_rulings"] == 0
    assert report["ruling_corpus_disclosure"]["draft_rulings"] == 43
    assert report["leakage"]["ok"] is True
    assert report["leakage"]["decision_core"]["ok"] is True
    assert report["leakage"]["scenario_group_id"]["ok"] is True


def _load_verify_wiring_gate(repo_root: Path):
    """Dynamically import verify_wiring_gate from scripts/spec_checks/gas_review_pr.py."""
    scripts_dir = str(repo_root / "scripts")
    added = scripts_dir not in sys.path
    if added:
        sys.path.insert(0, scripts_dir)
    try:
        from spec_checks.gas_review_pr import verify_wiring_gate
    finally:
        if added and scripts_dir in sys.path:
            sys.path.remove(scripts_dir)
    return verify_wiring_gate


def _build_pre_m10_ai_harness_view(
    ai_harness_root: Path,
    target_dir: Path,
    head_bytes: bytes,
) -> Path:
    """Create a symlinked ai-harness view with skills/review-pr.md restored to HEAD bytes."""
    target_dir.mkdir(parents=True, exist_ok=True)
    for entry in ai_harness_root.iterdir():
        if entry.name == "skills":
            skills_dir = target_dir / "skills"
            skills_dir.mkdir(parents=True, exist_ok=True)
            for skill_entry in entry.iterdir():
                if skill_entry.name == "review-pr.md":
                    (skills_dir / "review-pr.md").write_bytes(head_bytes)
                else:
                    (skills_dir / skill_entry.name).symlink_to(skill_entry.resolve())
        else:
            (target_dir / entry.name).symlink_to(entry.resolve())
    return target_dir


def test_incremental_idempotency_selective_recompute_and_check_cli(
    repo_root: Path,
    tmp_path: Path,
) -> None:
    """Two incremental builds are byte-for-byte identical; changing 1 source only recomputes 1 node."""
    out_dir = tmp_path / "out"
    cache_file = tmp_path / "cache.json"

    res1 = build_dataset(repo_root=repo_root, output_root=out_dir, cache_path=cache_file, use_cache=True)
    assert res1["ok"] is True
    assert all(v == "recomputed" for v in res1["cache_status"].values())

    snapshot1 = {
        p.relative_to(out_dir).as_posix(): p.read_bytes()
        for p in sorted(out_dir.rglob("*"))
        if p.is_file() and ".scratch" not in p.parts
    }

    res2 = build_dataset(repo_root=repo_root, output_root=out_dir, cache_path=cache_file, use_cache=True)
    assert res2["ok"] is True
    assert all(v == "cached" for v in res2["cache_status"].values())

    snapshot2 = {
        p.relative_to(out_dir).as_posix(): p.read_bytes()
        for p in sorted(out_dir.rglob("*"))
        if p.is_file() and ".scratch" not in p.parts
    }
    assert snapshot1 == snapshot2

    # Selective recompute: copy only WF-01's workflow root files into tmp_path and mutate 1 WF-01 file
    wf_src = registry.resolve_root("workflow", repo_root=repo_root)
    wf_copy = tmp_path / "workflow_copy"
    for module in L1_EXTRACTOR_MODULES:
        for alias, rel, _ in module.SOURCE_SPECS:
            if alias == "workflow":
                dst = wf_copy / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(wf_src / rel, dst)

    # First prime cache against wf_copy
    res3 = build_dataset(
        repo_root=repo_root,
        output_root=out_dir,
        root_overrides={"workflow": wf_copy},
        cache_path=cache_file,
        use_cache=True,
    )
    assert all(v == "cached" for v in res3["cache_status"].values())

    # Mutate one file belonging exclusively to WF-01 (val split)
    wf01_file = wf_copy / "docs" / "acceptance" / "cli-i18n.md"
    wf01_file.write_text(
        wf01_file.read_text(encoding="utf-8") + "\n\n## 增量更新測試註記\n確認僅重算單一節點。\n",
        encoding="utf-8",
    )
    res4 = build_dataset(
        repo_root=repo_root,
        output_root=out_dir,
        root_overrides={"workflow": wf_copy},
        cache_path=cache_file,
        use_cache=True,
    )
    assert res4["cache_status"]["WF-01"] == "recomputed"
    other_cached = [k for k, v in res4["cache_status"].items() if k != "WF-01" and v == "cached"]
    assert len(other_cached) == len(registry.l1_nodes()) - 1

    # Verify --check catches tampered artifact without overwriting it
    check_ok = check_dataset(repo_root=repo_root, output_root=out_dir, root_overrides={"workflow": wf_copy})
    assert check_ok["ok"] is True

    tampered_path = out_dir / "data" / "golden" / "WF-01.jsonl"
    tampered_content = tampered_path.read_text(encoding="utf-8").splitlines()[0] + "\n"
    tampered_path.write_text(tampered_content, encoding="utf-8")
    check_fail = check_dataset(
        repo_root=repo_root,
        output_root=out_dir,
        root_overrides={"workflow": wf_copy},
    )
    assert check_fail["ok"] is False
    # --check must not overwrite tampered file
    assert tampered_path.read_text(encoding="utf-8") == tampered_content

    # CLI --check on committed repository artifacts
    from kevh import overlay

    if not overlay.is_private_mode(repo_root):
        pub_proc = subprocess.run(
            [sys.executable, str(repo_root / "scripts" / "build_dataset.py"), "--public", "--check"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            check=False,
        )
        assert pub_proc.returncode == 0, pub_proc.stderr or pub_proc.stdout
        return

    proc = subprocess.run(
        [sys.executable, str(repo_root / "scripts" / "build_dataset.py"), "--check"],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
    )

    verify_wiring_gate = _load_verify_wiring_gate(repo_root)
    gate = verify_wiring_gate(repo_root=repo_root)
    ai_harness_root = registry.resolve_root("ai-harness", repo_root=repo_root)
    review_pr_path = ai_harness_root / "skills" / "review-pr.md"
    head_proc = subprocess.run(
        ["git", "-C", str(ai_harness_root), "show", "HEAD:skills/review-pr.md"],
        capture_output=True,
        check=False,
    )
    live_bytes = review_pr_path.read_bytes() if review_pr_path.is_file() else b""
    head_bytes = head_proc.stdout if head_proc.returncode == 0 else b""
    review_pr_modified = (
        head_proc.returncode == 0
        and review_pr_path.is_file()
        and live_bytes != head_bytes
    )

    if gate.get("allowed") is True and review_pr_modified:
        assert live_bytes.startswith(head_bytes), (
            "Post-GO review-pr.md modification must only append Shadow Mode section after HEAD bytes."
        )
        assert proc.returncode == 1, proc.stderr or proc.stdout

        fresh_samples, _, _ = extract_all_samples(repo_root=repo_root, use_cache=False)
        fresh_golden = [s for s in fresh_samples if s["split"] == "golden"]
        fresh_train = [s for s in fresh_samples if s["split"] == "train"]
        fresh_val = [s for s in fresh_samples if s["split"] == "val"]

        disk_golden = _read_jsonl(overlay.resolve_data_path("data/golden/all.jsonl", repo_root=repo_root))
        disk_train = _read_jsonl(overlay.resolve_data_path("data/lora/train.jsonl", repo_root=repo_root))
        disk_val = _read_jsonl(overlay.resolve_data_path("data/lora/val.jsonl", repo_root=repo_root))

        assert len(disk_train) == 265
        assert len(disk_val) == 135
        assert len(disk_golden) == 497
        assert fresh_train == disk_train
        assert fresh_val == disk_val
        assert len(fresh_golden) == len(disk_golden)

        diff_rows = [
            (idx, fresh_row, disk_row)
            for idx, (fresh_row, disk_row) in enumerate(zip(fresh_golden, disk_golden))
            if fresh_row != disk_row
        ]
        assert len(diff_rows) == 12, (
            f"Expected 12 AH-04 review-pr.md diffs, got {len(diff_rows)}"
        )
        for idx, fresh_row, disk_row in diff_rows:
            assert fresh_row["node_id"] == "AH-04"
            assert disk_row["node_id"] == "AH-04"
            assert fresh_row["source_ref"] == "@ai-harness/skills/review-pr.md"
            assert disk_row["source_ref"] == "@ai-harness/skills/review-pr.md"
            assert set(fresh_row.keys()) == set(disk_row.keys())
            diff_fields = {k for k in fresh_row if fresh_row[k] != disk_row[k]}
            assert diff_fields == {"source_sha256"}, (
                f"Golden row {idx} differed in unexpected fields: {diff_fields}"
            )

        pre_m10_ai_harness = _build_pre_m10_ai_harness_view(
            ai_harness_root,
            out_dir / "pre_m10_ai_harness",
            head_bytes,
        )
        pre_m10_proc = subprocess.run(
            [sys.executable, str(repo_root / "scripts" / "build_dataset.py"), "--check"],
            cwd=str(repo_root),
            env={**os.environ, "KEVH_ROOT_AI_HARNESS": str(pre_m10_ai_harness)},
            capture_output=True,
            text=True,
            check=False,
        )
        assert pre_m10_proc.returncode == 0, pre_m10_proc.stderr or pre_m10_proc.stdout
    else:
        assert proc.returncode == 0, proc.stderr


def test_public_5_wf_nodes_and_overlay_11_nodes_dynamic_pipeline(
    repo_root: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pipeline adapts dynamically to 5 WF-* public nodes, 11 overlay nodes, empty L1 error, and missing extractor error."""
    from kevh.dataset import EXPECTED_L1_NODE_COUNT as PKG_EXPECTED_L1_NODE_COUNT
    from kevh.dataset.pipeline import (
        EXPECTED_L1_NODE_COUNT as MOD_EXPECTED_L1_NODE_COUNT,
        build_validation_report,
    )

    assert PKG_EXPECTED_L1_NODE_COUNT == 11
    assert MOD_EXPECTED_L1_NODE_COUNT == 11

    wf_root = registry.resolve_root("workflow", repo_root=repo_root)

    all_nodes_cfg = json.loads((repo_root / "config" / "nodes.json").read_text(encoding="utf-8"))
    wf_only_nodes = [n for n in all_nodes_cfg["nodes"] if str(n["id"]).startswith("WF-")]

    # 1. Public mode: 5 WF-* L1 nodes only (no AH-*/GAS-*, no spike06)
    pub_repo = tmp_path / "pub_repo"
    (pub_repo / "config").mkdir(parents=True)
    (pub_repo / "config" / "nodes.json").write_text(
        json.dumps({"schema_version": 1, "nodes": wf_only_nodes}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (pub_repo / "config" / "roots.json").write_text(
        json.dumps({"workflow": "../workflow"}, indent=2),
        encoding="utf-8",
    )
    shutil.copy2(
        repo_root / "config" / "secret_patterns.txt",
        pub_repo / "config" / "secret_patterns.txt",
    )

    monkeypatch.setenv("KEVH_REPO_ROOT", str(pub_repo))
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", "")

    pub_out = tmp_path / "pub_out"
    pub_res = build_dataset(
        repo_root=pub_repo,
        output_root=pub_out,
        root_overrides={"workflow": wf_root},
        use_cache=False,
    )
    assert pub_res["ok"] is True
    pub_report = pub_res["report"]
    expected_wf_ids = ["WF-01", "WF-03", "WF-08", "WF-12", "WF-15"]
    assert pub_report["node_guard"]["expected_l1_nodes"] == expected_wf_ids
    assert pub_report["node_guard"]["present_nodes"] == expected_wf_ids
    assert pub_report["node_guard"]["l1_node_count"] == 5
    assert pub_report["node_guard"]["l1_exact_match"] is True
    assert sorted(pub_report["per_node"].keys()) == expected_wf_ids
    assert pub_report["totals"]["golden"] > 0

    golden_files = sorted(p.name for p in (pub_out / "data" / "golden").glob("*.jsonl"))
    assert golden_files == [
        "WF-01.jsonl",
        "WF-03.jsonl",
        "WF-08.jsonl",
        "WF-12.jsonl",
        "WF-15.jsonl",
        "all.jsonl",
    ]
    pub_check = check_dataset(
        repo_root=pub_repo,
        output_root=pub_out,
        root_overrides={"workflow": wf_root},
    )
    assert pub_check["ok"] is True, pub_check["errors"]

    # 2. Overlay mode: merge 6 private AH-*/GAS-* L1 nodes via KEV_HARNESS_PRIVATE_DIR -> 11 nodes
    if overlay.is_private_mode(repo_root):
        ah_root = registry.resolve_root("ai-harness", repo_root=repo_root)
        gas_root = registry.resolve_root("gas_modules_private", repo_root=repo_root)
        merged_nodes = registry.load_nodes(repo_root=repo_root)
        non_wf_nodes = [n for n in merged_nodes if not str(n["id"]).startswith("WF-")]
        priv_dir = tmp_path / "priv_overlay"
        (priv_dir / "config").mkdir(parents=True)
        (priv_dir / "config" / "nodes.local.json").write_text(
            json.dumps({"nodes": non_wf_nodes}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(priv_dir))

        overlay_out = tmp_path / "overlay_out"
        overlay_res = build_dataset(
            repo_root=pub_repo,
            output_root=overlay_out,
            root_overrides={
                "workflow": wf_root,
                "ai-harness": ah_root,
                "gas_modules_private": gas_root,
            },
            use_cache=False,
        )
        assert overlay_res["ok"] is True
        assert overlay_res["report"]["node_guard"]["l1_node_count"] == 11
        assert overlay_res["report"]["node_guard"]["l1_exact_match"] is True
        assert overlay_res["report"]["totals"]["golden"] == 497
        overlay_check = check_dataset(
            repo_root=pub_repo,
            output_root=overlay_out,
            root_overrides={
                "workflow": wf_root,
                "ai-harness": ah_root,
                "gas_modules_private": gas_root,
            },
        )
        assert overlay_check["ok"] is True, overlay_check["errors"]

    # 3. Empty L1 node set -> ValueError
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", "")
    empty_repo = tmp_path / "empty_l1_repo"
    (empty_repo / "config").mkdir(parents=True)
    l0_only = [n for n in wf_only_nodes if n.get("tier") == "L0"]
    (empty_repo / "config" / "nodes.json").write_text(
        json.dumps({"schema_version": 1, "nodes": l0_only}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    shutil.copy2(
        repo_root / "config" / "secret_patterns.txt",
        empty_repo / "config" / "secret_patterns.txt",
    )
    with pytest.raises(ValueError, match="empty"):
        extract_all_samples(repo_root=empty_repo, use_cache=False)
    with pytest.raises(ValueError, match="empty"):
        build_dataset(repo_root=empty_repo, output_root=tmp_path / "empty_out", use_cache=False)
    with pytest.raises(ValueError, match="empty"):
        check_dataset(repo_root=empty_repo, output_root=tmp_path / "empty_out")
    with pytest.raises(ValueError, match="empty"):
        build_validation_report([], l1_nodes_by_id={})

    # 4. Registered L1 node missing extractor -> clear RuntimeError
    missing_ext_repo = tmp_path / "missing_ext_repo"
    (missing_ext_repo / "config").mkdir(parents=True)
    bad_nodes = wf_only_nodes + [
        {
            "id": "WF-99",
            "project": "workflow",
            "tier": "L1",
            "primitive": "noul",
            "threshold": 0.85,
        }
    ]
    (missing_ext_repo / "config" / "nodes.json").write_text(
        json.dumps({"schema_version": 1, "nodes": bad_nodes}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    shutil.copy2(
        repo_root / "config" / "secret_patterns.txt",
        missing_ext_repo / "config" / "secret_patterns.txt",
    )
    with pytest.raises(RuntimeError, match="WF-99"):
        extract_all_samples(repo_root=missing_ext_repo, use_cache=False)


def _load_build_dataset_module(repo_root: Path):
    import importlib.util

    script_path = repo_root / "scripts" / "build_dataset.py"
    spec = importlib.util.spec_from_file_location("build_dataset_m7_test", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _snapshot_dir_sha256(directory: Path) -> dict[str, str]:
    import hashlib

    return {
        p.relative_to(directory).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(directory.rglob("*"))
        if p.is_file()
    }


def _scratch_case_dir(repo_root: Path, case_name: str) -> Path:
    base = repo_root / ".scratch" / "loop-hardening" / case_name
    if base.exists():
        shutil.rmtree(base)
    base.mkdir(parents=True, exist_ok=True)
    return base


def _run_public_cli(
    repo_root: Path,
    *args: str,
    env_overrides: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["KEV_HARNESS_PRIVATE_DIR"] = ""
    if env_overrides:
        env.update(env_overrides)
    return subprocess.run(
        [sys.executable, "-B", str(repo_root / "scripts" / "build_dataset.py"), "--public", *args],
        cwd=str(repo_root),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_public_source_pin_reproducible_and_fail_closed(repo_root: Path) -> None:
    """UC-6 / C2: --public --check reproduces data/public from pinned commit and fails closed on pin errors."""
    pub_dir = repo_root / "data" / "public"
    before_hashes = _snapshot_dir_sha256(pub_dir)
    scratch = _scratch_case_dir(repo_root, "m7_source_pin")
    try:
        # (a) Default --public --check passes against pinned workflow commit.
        ok_proc = _run_public_cli(repo_root, "--check")
        assert ok_proc.returncode == 0, ok_proc.stderr or ok_proc.stdout
        pin_path = pub_dir / "source_pin.json"
        assert pin_path.is_file()
        pin_text = pin_path.read_text(encoding="utf-8")
        pin_data = json.loads(pin_text)
        assert pin_data["schema_version"] == 1
        assert pin_data["mode"] == "public"
        assert pin_data["provenance_mode"] == "sanitized"
        assert pin_data["workflow_commit"] == "10e02df3b0f1a52b958e9f4756825cf8e5e51320"
        assert len(pin_data["sources"]) == 43
        assert wf_01.is_public_clean(
            pin_text,
            forbidden_terms=wf_01.load_public_forbidden_terms(repo_root),
            secret_patterns=secrets.load_patterns(repo_root / "config" / "secret_patterns.txt"),
        )

        # (b) Missing source_pin.json fails closed (must NOT fall back to manifest-only or synthetic).
        no_pin_dir = scratch / "no_pin"
        shutil.copytree(pub_dir, no_pin_dir)
        (no_pin_dir / "source_pin.json").unlink()
        res_no_pin = _run_public_cli(repo_root, "--check", "--out-dir", str(no_pin_dir))
        assert res_no_pin.returncode == 1
        assert "source_pin" in (res_no_pin.stderr + res_no_pin.stdout).lower()

        # (c) Corrupt JSON source_pin.json fails closed.
        corrupt_dir = scratch / "corrupt_pin"
        shutil.copytree(pub_dir, corrupt_dir)
        (corrupt_dir / "source_pin.json").write_text("{not-json", encoding="utf-8")
        res_corrupt = _run_public_cli(repo_root, "--check", "--out-dir", str(corrupt_dir))
        assert res_corrupt.returncode == 1

        # (d) Unavailable fake 40-hex commit fails closed.
        bad_commit_dir = scratch / "bad_commit"
        shutil.copytree(pub_dir, bad_commit_dir)
        bad_commit_pin = dict(pin_data, workflow_commit="0" * 40)
        (bad_commit_dir / "source_pin.json").write_text(
            json.dumps(bad_commit_pin, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        res_bad_commit = _run_public_cli(repo_root, "--check", "--out-dir", str(bad_commit_dir))
        assert res_bad_commit.returncode == 1

        # (e) Tampered sanitized source hash fails closed.
        bad_hash_dir = scratch / "bad_hash"
        shutil.copytree(pub_dir, bad_hash_dir)
        first_ref = sorted(pin_data["sources"])[0]
        bad_sources = dict(pin_data["sources"])
        bad_sources[first_ref] = "f" * 64
        (bad_hash_dir / "source_pin.json").write_text(
            json.dumps(dict(pin_data, sources=bad_sources), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        res_bad_hash = _run_public_cli(repo_root, "--check", "--out-dir", str(bad_hash_dir))
        assert res_bad_hash.returncode == 1

        # (f) Missing source entry (42 of 43) fails closed.
        missing_ref_dir = scratch / "missing_ref"
        shutil.copytree(pub_dir, missing_ref_dir)
        short_sources = dict(pin_data["sources"])
        short_sources.pop(first_ref)
        (missing_ref_dir / "source_pin.json").write_text(
            json.dumps(dict(pin_data, sources=short_sources), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        res_missing_ref = _run_public_cli(repo_root, "--check", "--out-dir", str(missing_ref_dir))
        assert res_missing_ref.returncode == 1

        # (g) Extra missing source file in pin fails closed.
        extra_missing_dir = scratch / "extra_missing"
        shutil.copytree(pub_dir, extra_missing_dir)
        extra_sources = dict(pin_data["sources"])
        extra_sources["@workflow/does-not-exist-m7.md"] = "a" * 64
        (extra_missing_dir / "source_pin.json").write_text(
            json.dumps(dict(pin_data, sources=extra_sources), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        res_extra_missing = _run_public_cli(repo_root, "--check", "--out-dir", str(extra_missing_dir))
        assert res_extra_missing.returncode == 1

        # (h) Dirty term / local path in source_pin.json fails closed.
        dirty_dir = scratch / "dirty_pin"
        shutil.copytree(pub_dir, dirty_dir)
        dirty_pin = dict(pin_data, note="/" + "Users/someone/secret")
        (dirty_dir / "source_pin.json").write_text(
            json.dumps(dirty_pin, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        res_dirty = _run_public_cli(repo_root, "--check", "--out-dir", str(dirty_dir))
        assert res_dirty.returncode == 1

        # (i) Tampered WF-01.jsonl fails closed without overwriting.
        tampered_dir = scratch / "tampered_jsonl"
        shutil.copytree(pub_dir, tampered_dir)
        wf01_path = tampered_dir / "WF-01.jsonl"
        tampered_text = wf01_path.read_text(encoding="utf-8").splitlines()[0] + "\n"
        wf01_path.write_text(tampered_text, encoding="utf-8")
        res_tampered = _run_public_cli(repo_root, "--check", "--out-dir", str(tampered_dir))
        assert res_tampered.returncode == 1
        assert wf01_path.read_text(encoding="utf-8") == tampered_text

        # (j) Real data/public remained completely untouched.
        assert _snapshot_dir_sha256(pub_dir) == before_hashes
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_public_upstream_drift_detects_changes_without_modifying_public_data(
    repo_root: Path,
) -> None:
    """UC-6 / C2: --check-upstream-drift reports drift & human review list without writing data/public/*."""
    pub_dir = repo_root / "data" / "public"
    before_hashes = _snapshot_dir_sha256(pub_dir)
    scratch = _scratch_case_dir(repo_root, "m7_drift")
    try:
        wf_real = registry.resolve_root("workflow", repo_root=repo_root)
        drifted_commit = "c32019f5c317db0645e8f34ab0ab4869c3d38b0d"
        wf_drifted = scratch / "wf_drifted"
        _git_fixture_commit_blobs(
            wf_real,
            wf_drifted,
            drifted_commit,
            init=True,
            message="drifted fixture",
        )
        review_rel = ".scratch/loop-hardening/m7_drift/review.json"
        proc = _run_public_cli(
            repo_root,
            "--check-upstream-drift",
            "--review-out",
            review_rel,
            "--json",
            env_overrides={"KEVH_ROOT_WORKFLOW": str(wf_drifted)},
        )
        assert proc.returncode == 1, proc.stderr or proc.stdout
        payload = json.loads(proc.stdout)
        assert payload["drift_detected"] is True
        assert payload["leakage_ok"] is True
        assert payload["public_clean"] is True
        assert payload["files_modified"] == []
        assert payload["pinned_workflow_commit"] == "10e02df3b0f1a52b958e9f4756825cf8e5e51320"
        assert payload["review_out"] == review_rel
        assert ("/" + "Users/") not in proc.stdout

        splits = payload["splits"]
        assert splits["all"]["expected_label_diff_count"] == 10
        assert splits["all"]["content_diff_count"] == 149
        assert splits["train"]["expected_label_diff_count"] == 1
        assert splits["val"]["expected_label_diff_count"] == 6
        assert len(splits["all"]["label_changes"]) == 10
        assert len(splits["train"]["label_changes"]) == 1
        assert len(splits["val"]["label_changes"]) == 6
        for split_key in ("all", "train", "val"):
            for item in splits[split_key]["label_changes"]:
                assert item["source_ref"].startswith("@workflow/")
                assert item["review_action"] == "human_review_required"
                assert item["disk_expected_label"] != item["head_expected_label"]

        review_file = repo_root / review_rel
        assert review_file.is_file()
        review_text = review_file.read_text(encoding="utf-8")
        assert ("/" + "Users/") not in review_text
        assert wf_01.is_public_clean(
            review_text,
            forbidden_terms=wf_01.load_public_forbidden_terms(repo_root),
            secret_patterns=secrets.load_patterns(repo_root / "config" / "secret_patterns.txt"),
        )
        assert json.loads(review_text)["splits"]["all"]["expected_label_diff_count"] == 10

        # Zero bytes changed in data/public/*
        assert _snapshot_dir_sha256(pub_dir) == before_hashes
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _git_fixture_commit_blobs(
    wf_real: Path,
    wf_dir: Path,
    rev: str,
    *,
    init: bool = False,
    message: str = "fixture commit",
) -> str:
    if init:
        wf_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", str(wf_dir)], capture_output=True, check=True)
        subprocess.run(["git", "-C", str(wf_dir), "config", "user.name", "fixture"], capture_output=True, check=True)
        subprocess.run(
            ["git", "-C", str(wf_dir), "config", "user.email", "fixture-local"],
            capture_output=True,
            check=True,
        )
    for mod in (wf_01, wf_03, wf_08, wf_12, wf_15):
        for _alias, rel_path, _split in mod.SOURCE_SPECS:
            blob = subprocess.run(
                ["git", "-C", str(wf_real), "--no-optional-locks", "show", f"{rev}:{rel_path}"],
                capture_output=True,
                check=True,
            )
            dest = wf_dir / rel_path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(blob.stdout)
    subprocess.run(["git", "-C", str(wf_dir), "add", "-A"], capture_output=True, check=True)
    subprocess.run(
        ["git", "-C", str(wf_dir), "commit", "--no-verify", "--allow-empty", "-m", message],
        capture_output=True,
        check=True,
    )
    head = subprocess.run(
        ["git", "-C", str(wf_dir), "--no-optional-locks", "rev-parse", "--verify", "HEAD^{commit}"],
        capture_output=True,
        text=True,
        check=True,
    )
    return head.stdout.strip()


def _assert_no_local_paths(text: str, *forbidden_paths: Path) -> None:
    assert ("/" + "Users/") not in text, text
    assert ("/" + "private/var/") not in text, text
    for path in forbidden_paths:
        assert str(path) not in text, text
        assert str(path.resolve()) not in text, text


def test_public_source_pin_rejects_null_and_non_object_json(repo_root: Path) -> None:
    """B1 / UC-6: null and all non-object JSON values in source_pin.json must fail closed."""
    pub_dir = repo_root / "data" / "public"
    scratch = _scratch_case_dir(repo_root, "m7_pin_non_object")
    try:
        for idx, raw_payload in enumerate(("null", "[]", "123", '""', "true")):
            case_dir = scratch / f"case_{idx}"
            shutil.copytree(pub_dir, case_dir)
            (case_dir / "source_pin.json").write_text(raw_payload, encoding="utf-8")

            res_check = _run_public_cli(repo_root, "--check", "--out-dir", str(case_dir), "--json")
            assert res_check.returncode == 1, f"check accepted {raw_payload!r}: {res_check.stdout}"
            check_payload = json.loads(res_check.stdout)
            assert check_payload["ok"] is False
            assert any("json object" in err.lower() for err in check_payload["errors"]), check_payload
            _assert_no_local_paths(res_check.stdout + res_check.stderr, repo_root, case_dir)

            res_drift = _run_public_cli(
                repo_root,
                "--check-upstream-drift",
                "--out-dir",
                str(case_dir),
                "--json",
            )
            assert res_drift.returncode == 1, f"drift accepted {raw_payload!r}: {res_drift.stdout}"
            drift_payload = json.loads(res_drift.stdout)
            assert drift_payload["ok"] is False
            assert any("json object" in err.lower() for err in drift_payload["errors"]), drift_payload
            _assert_no_local_paths(res_drift.stdout + res_drift.stderr, repo_root, case_dir)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_public_upstream_drift_exits_zero_when_matching_pinned_workflow(repo_root: Path) -> None:
    """UC-6 / C2: --check-upstream-drift exits 0 when upstream git HEAD equals the pinned commit tree."""
    scratch = _scratch_case_dir(repo_root, "m7_no_drift")
    try:
        wf_real = registry.resolve_root("workflow", repo_root=repo_root)
        pinned_commit = "10e02df3b0f1a52b958e9f4756825cf8e5e51320"
        wf_fixture = scratch / "wf_git_pinned"
        fixture_head = _git_fixture_commit_blobs(
            wf_real,
            wf_fixture,
            pinned_commit,
            init=True,
            message="pinned fixture",
        )

        proc = _run_public_cli(
            repo_root,
            "--check-upstream-drift",
            "--json",
            env_overrides={"KEVH_ROOT_WORKFLOW": str(wf_fixture)},
        )
        assert proc.returncode == 0, proc.stderr or proc.stdout
        payload = json.loads(proc.stdout)
        assert payload["drift_detected"] is False
        assert payload["upstream_head_commit"] == fixture_head
        assert payload["leakage_ok"] is True
        assert payload["public_clean"] is True
        assert payload["splits"]["all"]["content_diff_count"] == 0
        assert payload["splits"]["all"]["expected_label_diff_count"] == 0
        assert payload["splits"]["train"]["expected_label_diff_count"] == 0
        assert payload["splits"]["val"]["expected_label_diff_count"] == 0
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_public_upstream_drift_reads_head_not_working_tree(repo_root: Path) -> None:
    """B2 / UC-6: --check-upstream-drift must read locked git HEAD blobs and reject non-git repos."""
    scratch = _scratch_case_dir(repo_root, "m7_head_vs_wt")
    try:
        wf_real = registry.resolve_root("workflow", repo_root=repo_root)
        pinned_commit = "10e02df3b0f1a52b958e9f4756825cf8e5e51320"
        drifted_commit = "c32019f5c317db0645e8f34ab0ab4869c3d38b0d"

        # (a) HEAD drifted while working tree is reverted to pinned content -> MUST detect drift.
        wf_drifted_head = scratch / "wf_drifted_head"
        _git_fixture_commit_blobs(wf_real, wf_drifted_head, pinned_commit, init=True, message="pinned base")
        drifted_head_sha = _git_fixture_commit_blobs(
            wf_real,
            wf_drifted_head,
            drifted_commit,
            init=False,
            message="drifted head",
        )
        for mod in (wf_01, wf_03, wf_08, wf_12, wf_15):
            for _alias, rel_path, _split in mod.SOURCE_SPECS:
                blob = subprocess.run(
                    ["git", "-C", str(wf_real), "--no-optional-locks", "show", f"{pinned_commit}:{rel_path}"],
                    capture_output=True,
                    check=True,
                )
                dest = wf_drifted_head / rel_path
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(blob.stdout)

        res_drifted = _run_public_cli(
            repo_root,
            "--check-upstream-drift",
            "--json",
            env_overrides={"KEVH_ROOT_WORKFLOW": str(wf_drifted_head)},
        )
        assert res_drifted.returncode == 1, res_drifted.stderr or res_drifted.stdout
        drifted_payload = json.loads(res_drifted.stdout)
        assert drifted_payload["drift_detected"] is True
        assert drifted_payload["upstream_head_commit"] == drifted_head_sha
        assert drifted_payload["splits"]["all"]["expected_label_diff_count"] == 10
        assert drifted_payload["splits"]["all"]["content_diff_count"] == 149
        assert drifted_payload["splits"]["train"]["expected_label_diff_count"] == 1
        assert drifted_payload["splits"]["val"]["expected_label_diff_count"] == 6
        _assert_no_local_paths(res_drifted.stdout + res_drifted.stderr, repo_root, wf_drifted_head)

        # (b) HEAD equals pinned while working tree has uncommitted drift -> MUST report no drift.
        wf_dirty_wt = scratch / "wf_dirty_wt"
        pinned_head_sha = _git_fixture_commit_blobs(
            wf_real,
            wf_dirty_wt,
            pinned_commit,
            init=True,
            message="pinned base",
        )
        for mod in (wf_01, wf_03, wf_08, wf_12, wf_15):
            for _alias, rel_path, _split in mod.SOURCE_SPECS:
                blob = subprocess.run(
                    ["git", "-C", str(wf_real), "--no-optional-locks", "show", f"{drifted_commit}:{rel_path}"],
                    capture_output=True,
                    check=True,
                )
                dest = wf_dirty_wt / rel_path
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(blob.stdout)

        res_dirty_wt = _run_public_cli(
            repo_root,
            "--check-upstream-drift",
            "--json",
            env_overrides={"KEVH_ROOT_WORKFLOW": str(wf_dirty_wt)},
        )
        assert res_dirty_wt.returncode == 0, res_dirty_wt.stderr or res_dirty_wt.stdout
        dirty_wt_payload = json.loads(res_dirty_wt.stdout)
        assert dirty_wt_payload["drift_detected"] is False
        assert dirty_wt_payload["upstream_head_commit"] == pinned_head_sha
        assert dirty_wt_payload["splits"]["all"]["content_diff_count"] == 0
        assert dirty_wt_payload["splits"]["all"]["expected_label_diff_count"] == 0

        # (c) Non-git directory (nested under repo_root/.scratch/) -> MUST fail closed.
        wf_non_git = scratch / "wf_non_git"
        wf_non_git.mkdir(parents=True)
        for mod in (wf_01, wf_03, wf_08, wf_12, wf_15):
            for _alias, rel_path, _split in mod.SOURCE_SPECS:
                blob = subprocess.run(
                    ["git", "-C", str(wf_real), "--no-optional-locks", "show", f"{pinned_commit}:{rel_path}"],
                    capture_output=True,
                    check=True,
                )
                dest = wf_non_git / rel_path
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(blob.stdout)

        res_non_git = _run_public_cli(
            repo_root,
            "--check-upstream-drift",
            "--json",
            env_overrides={"KEVH_ROOT_WORKFLOW": str(wf_non_git)},
        )
        assert res_non_git.returncode == 1, res_non_git.stdout
        non_git_payload = json.loads(res_non_git.stdout)
        assert non_git_payload["ok"] is False
        assert non_git_payload.get("errors")
        _assert_no_local_paths(res_non_git.stdout + res_non_git.stderr, repo_root, wf_non_git)

        # (d) Initialized git repo with unborn HEAD (no commits) -> MUST fail closed.
        wf_unborn = scratch / "wf_unborn"
        wf_unborn.mkdir(parents=True)
        subprocess.run(["git", "init", str(wf_unborn)], capture_output=True, check=True)
        res_unborn = _run_public_cli(
            repo_root,
            "--check-upstream-drift",
            "--json",
            env_overrides={"KEVH_ROOT_WORKFLOW": str(wf_unborn)},
        )
        assert res_unborn.returncode == 1, res_unborn.stdout
        unborn_payload = json.loads(res_unborn.stdout)
        assert unborn_payload["ok"] is False
        assert unborn_payload.get("errors")
        _assert_no_local_paths(res_unborn.stdout + res_unborn.stderr, repo_root, wf_unborn)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_public_error_reports_redact_local_paths(repo_root: Path) -> None:
    """B3 / UC-6: invalid JSONL error branches must not leak local absolute paths in stdout or stderr."""
    pub_dir = repo_root / "data" / "public"
    scratch = _scratch_case_dir(repo_root, "m7_path_leak")
    try:
        for label, bad_content in (("null", "null\n"), ("corrupt", "{not-json\n")):
            bad_dir = scratch / f"bad_all_{label}"
            shutil.copytree(pub_dir, bad_dir)
            (bad_dir / "all.jsonl").write_text(bad_content, encoding="utf-8")

            for sub_args in (
                ("--check-upstream-drift", "--out-dir", str(bad_dir), "--json"),
                ("--check-upstream-drift", "--out-dir", str(bad_dir)),
                ("--check", "--out-dir", str(bad_dir), "--json"),
                ("--check", "--out-dir", str(bad_dir)),
            ):
                proc = _run_public_cli(repo_root, *sub_args)
                assert proc.returncode == 1, f"{sub_args} unexpectedly returned {proc.returncode}"
                combined = proc.stdout + proc.stderr
                _assert_no_local_paths(combined, repo_root, bad_dir)
                if label == "null":
                    assert "all.jsonl:1" in combined, combined
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_public_review_out_rejects_path_escape_and_symlink(repo_root: Path) -> None:
    """UC-6 / C2: --review-out strictly enforces .scratch/ containment and rejects .., absolute escapes, symlinks."""
    scratch = _scratch_case_dir(repo_root, "m7_review_guard")
    try:
        outside_target = repo_root / "escape_m7_test.json"
        link_dir = scratch / "link_dir"
        link_dir.symlink_to(repo_root / "data" / "public")
        link_file = scratch / "link_file.json"
        link_file.symlink_to(outside_target)

        bad_paths = (
            "../escape_m7_test.json",
            ".scratch/../data/public/escape_m7_test.json",
            str(outside_target),
            str(repo_root / "data" / "public" / "escape_m7_test.json"),
            ".scratch/loop-hardening/m7_review_guard/link_dir/escape_m7_test.json",
            ".scratch/loop-hardening/m7_review_guard/link_file.json",
        )
        for bad_path in bad_paths:
            proc = _run_public_cli(repo_root, "--check-upstream-drift", "--review-out", bad_path)
            assert proc.returncode != 0, f"Should have rejected --review-out {bad_path!r}"
            assert ("/" + "Users/") not in (proc.stderr + proc.stdout)
        assert not outside_target.exists()
        assert not (repo_root / "data" / "public" / "escape_m7_test.json").exists()

        # Conflicting flag combinations are rejected.
        assert _run_public_cli(repo_root, "--review-out", ".scratch/loop-hardening/m7_review_guard/x.json").returncode != 0
        assert _run_public_cli(repo_root, "--check", "--check-upstream-drift").returncode != 0
        assert _run_public_cli(repo_root, "--synthetic", "--check-upstream-drift").returncode != 0
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_source_pin_pure_guards_reject_invalid_types_and_compute_drift(repo_root: Path) -> None:
    """Pure guard unit tests: bool schema_version, bad commit/ref/hash, and drift calculation."""
    cli_mod = _load_build_dataset_module(repo_root)
    valid_pin = {
        "schema_version": 1,
        "mode": "public",
        "provenance_mode": "sanitized",
        "workflow_commit": "a" * 40,
        "sources": {"@workflow/a.md": "b" * 64},
    }
    assert cli_mod.validate_source_pin(valid_pin, required_source_refs=["@workflow/a.md"]) == []
    assert cli_mod.validate_source_pin(dict(valid_pin, schema_version=True))
    assert cli_mod.validate_source_pin(dict(valid_pin, workflow_commit="abc"))
    assert cli_mod.validate_source_pin(dict(valid_pin, sources={"@workflow/../a.md": "b" * 64}))
    assert cli_mod.validate_source_pin(dict(valid_pin, sources={"@other/a.md": "b" * 64}))
    assert cli_mod.validate_source_pin(dict(valid_pin, sources={"@workflow/a.md": "short"}))
    assert cli_mod.validate_source_pin(valid_pin, required_source_refs=["@workflow/missing.md"])
    assert cli_mod.verify_pinned_source_hashes(
        {"@workflow/a.md": "b" * 64},
        {"@workflow/a.md": "c" * 64},
    )
    assert cli_mod.verify_pinned_source_hashes(
        {"@workflow/a.md": "b" * 64},
        {"@workflow/a.md": "b" * 64},
        disk_source_hashes={"@workflow/unpinned.md": "d" * 64},
    )

    drift = cli_mod.compute_upstream_drift_report(
        disk_rows_by_split={
            "all": [
                {
                    "sample_id": "s1",
                    "node_id": "WF-01",
                    "source_ref": "@workflow/a.md",
                    "source_sha256": "1" * 64,
                    "state": {"x": 1},
                    "label": "simple",
                    "expected_label": "simple",
                    "rule_id": "R1",
                }
            ],
            "train": [],
            "val": [],
        },
        head_rows_by_split={
            "all": [
                {
                    "sample_id": "s1",
                    "node_id": "WF-01",
                    "source_ref": "@workflow/a.md",
                    "source_sha256": "2" * 64,
                    "state": {"x": 2},
                    "label": "complex",
                    "expected_label": "complex",
                    "rule_id": "R2",
                }
            ],
            "train": [],
            "val": [],
        },
    )
    assert drift["drift_detected"] is True
    assert drift["splits"]["all"]["expected_label_diff_count"] == 1
    assert drift["splits"]["all"]["state_diff_count"] == 1
    assert drift["splits"]["all"]["source_sha256_diff_count"] == 1
    assert drift["splits"]["all"]["content_diff_count"] == 1


def test_public_check_rejects_crlf_line_endings_byte_for_byte(repo_root: Path) -> None:
    """B4 / UC-6: --public --check must compare raw bytes so CRLF vs LF differences fail closed."""
    pub_dir = repo_root / "data" / "public"
    scratch = _scratch_case_dir(repo_root, "m7_crlf_bytes")
    try:
        # (a) Sanitized copy with CRLF in manifest.json only (reaches byte-for-byte rebuild check).
        case_manifest = scratch / "crlf_manifest"
        shutil.copytree(pub_dir, case_manifest)
        manifest_path = case_manifest / "manifest.json"
        manifest_crlf = manifest_path.read_bytes().replace(b"\n", b"\r\n")
        assert b"\r\n" in manifest_crlf
        manifest_path.write_bytes(manifest_crlf)

        proc_manifest = _run_public_cli(
            repo_root,
            "--check",
            "--out-dir",
            str(case_manifest),
            "--json",
        )
        assert proc_manifest.returncode == 1, proc_manifest.stdout
        payload_manifest = json.loads(proc_manifest.stdout)
        assert payload_manifest["ok"] is False
        assert any("manifest.json" in err for err in payload_manifest.get("errors", [])), payload_manifest

        # (b) Sanitized copy with CRLF in a JSONL file.
        case_jsonl = scratch / "crlf_jsonl"
        shutil.copytree(pub_dir, case_jsonl)
        wf01_path = case_jsonl / "WF-01.jsonl"
        wf01_path.write_bytes(wf01_path.read_bytes().replace(b"\n", b"\r\n"))

        proc_jsonl = _run_public_cli(
            repo_root,
            "--check",
            "--out-dir",
            str(case_jsonl),
            "--json",
        )
        assert proc_jsonl.returncode == 1, proc_jsonl.stdout
        payload_jsonl = json.loads(proc_jsonl.stdout)
        assert payload_jsonl["ok"] is False
        assert any("WF-01.jsonl" in err for err in payload_jsonl.get("errors", [])), payload_jsonl

        # (c) Synthetic build copy with CRLF in manifest.json must also fail --public --check --synthetic.
        case_synth = scratch / "crlf_synthetic"
        build_synth = _run_public_cli(
            repo_root,
            "--synthetic",
            "--out-dir",
            str(case_synth),
        )
        assert build_synth.returncode == 0, build_synth.stderr or build_synth.stdout
        synth_manifest = case_synth / "manifest.json"
        synth_manifest.write_bytes(synth_manifest.read_bytes().replace(b"\n", b"\r\n"))

        proc_synth = _run_public_cli(
            repo_root,
            "--check",
            "--synthetic",
            "--out-dir",
            str(case_synth),
            "--json",
        )
        assert proc_synth.returncode == 1, proc_synth.stdout
        payload_synth = json.loads(proc_synth.stdout)
        assert payload_synth["ok"] is False
        assert any("manifest.json" in err for err in payload_synth.get("errors", [])), payload_synth
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_public_upstream_drift_redacts_report_on_secret_scan_failure(repo_root: Path) -> None:
    """B5 / UC-6: secret scan failure in drift report must fail closed with zero raw sample leakage."""
    pub_dir = repo_root / "data" / "public"
    scratch = _scratch_case_dir(repo_root, "m7_secret_drift")
    try:
        # Dynamically assembled synthetic token (SEC002) so test source stays clean under secret_scan.py.
        synthetic_secret = "Bearer " + "SyntheticSecretToken" + "999999"

        # (a) First is_public_clean gate: secret present in drift report content via all.jsonl.
        case_dir = scratch / "secret_in_all"
        shutil.copytree(pub_dir, case_dir)
        all_path = case_dir / "all.jsonl"
        lines = all_path.read_text(encoding="utf-8").splitlines()
        first_row = json.loads(lines[0])
        first_row["expected_label"] = synthetic_secret
        lines[0] = json.dumps(first_row, ensure_ascii=False)
        all_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

        review_rel = ".scratch/loop-hardening/m7_secret_drift/blocked_review.json"
        for extra_args in (("--json",), ()):
            proc = _run_public_cli(
                repo_root,
                "--check-upstream-drift",
                "--out-dir",
                str(case_dir),
                "--review-out",
                review_rel,
                *extra_args,
            )
            assert proc.returncode == 1, proc.stdout
            assert synthetic_secret not in proc.stdout
            assert synthetic_secret not in proc.stderr
            assert not (repo_root / review_rel).exists()
            if "--json" in extra_args:
                payload = json.loads(proc.stdout)
                assert payload["schema_version"] == 1
                assert payload["mode"] == "public-upstream-drift"
                assert payload["ok"] is False
                assert payload["public_clean"] is False
                assert payload["files_modified"] == []
                assert payload.get("errors")
                assert "splits" not in payload
                assert "label_changes" not in payload
                assert "review_items" not in payload

        # (b) Second is_public_clean gate: secret token embedded in --review-out filename.
        wf_real = registry.resolve_root("workflow", repo_root=repo_root)
        pinned_commit = "10e02df3b0f1a52b958e9f4756825cf8e5e51320"
        wf_fixture = scratch / "wf_git_pinned"
        _git_fixture_commit_blobs(wf_real, wf_fixture, pinned_commit, init=True, message="pinned")
        secret_filename_token = "ghp_" + ("A" * 36)
        review_secret_rel = f".scratch/loop-hardening/m7_secret_drift/{secret_filename_token}.json"
        proc_review = _run_public_cli(
            repo_root,
            "--check-upstream-drift",
            "--review-out",
            review_secret_rel,
            "--json",
            env_overrides={"KEVH_ROOT_WORKFLOW": str(wf_fixture)},
        )
        assert proc_review.returncode == 1, proc_review.stdout
        assert secret_filename_token not in proc_review.stdout
        assert secret_filename_token not in proc_review.stderr
        assert not (repo_root / review_secret_rel).exists()
        payload_review = json.loads(proc_review.stdout)
        assert payload_review["ok"] is False
        assert payload_review["public_clean"] is False
        assert "splits" not in payload_review
        assert "label_changes" not in payload_review
        assert "review_items" not in payload_review
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_public_source_pin_secret_key_never_leaks_across_all_cli_modes(
    repo_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """B6 / UC-6: secret keys or invalid fields in source_pin.json and CLI outputs must never leak."""
    pub_dir = repo_root / "data" / "public"
    scratch = _scratch_case_dir(repo_root, "m7_b6_pin_secret")
    try:
        patterns = secrets.load_patterns(repo_root / "config" / "secret_patterns.txt")
        forbidden_terms = wf_01.load_public_forbidden_terms(repo_root)
        # Dynamically assembled synthetic SEC002 token so source stays clean under secret_scan.py.
        synthetic_pin_secret = "Bearer " + "SyntheticPinTok" + ("9" * 16)
        assert secrets.scan_text(synthetic_pin_secret, patterns=patterns, file_path="<test>")

        # 1. Pure guard: validate_source_pin returns only safe static scan error on secret key.
        cli_mod = _load_build_dataset_module(repo_root)
        base_pin = json.loads((pub_dir / "source_pin.json").read_text(encoding="utf-8"))
        poisoned_pin = dict(base_pin)
        poisoned_sources = dict(base_pin["sources"])
        poisoned_sources[synthetic_pin_secret] = "a" * 64
        poisoned_pin["sources"] = poisoned_sources

        pin_errs = cli_mod.validate_source_pin(
            poisoned_pin,
            forbidden_terms=forbidden_terms,
            secret_patterns=patterns,
        )
        assert pin_errs == ["source_pin.json failed public boundary / secret scan."]
        assert synthetic_pin_secret not in "\n".join(pin_errs)

        # 1b. Pure guard: invalid source_ref / alias / relative path / digest / required_ref never echoed.
        bad_ref = "invalid-" + "RefMarker" + "12345"
        bad_alias = "@other/" + "AliasMarker" + ".md"
        bad_rel = "@workflow/../" + "PathMarker" + ".md"
        bad_req = "@workflow/" + "ReqMarker" + ".md"
        no_echo_pin = {
            "schema_version": 1,
            "mode": "public",
            "provenance_mode": "sanitized",
            "workflow_commit": "a" * 40,
            "sources": {
                bad_ref: "b" * 64,
                bad_alias: "b" * 64,
                bad_rel: "not-a-sha",
            },
        }
        no_echo_errs = "\n".join(
            cli_mod.validate_source_pin(
                no_echo_pin,
                required_source_refs=[bad_req],
            )
        )
        for marker in ("RefMarker", "AliasMarker", "PathMarker", "ReqMarker", "not-a-sha"):
            assert marker not in no_echo_errs, no_echo_errs

        # 2. All 4 real CLI modes against a copied data/public dir with poisoned source_pin.json.
        case_dir = scratch / "pin_secret_case"
        shutil.copytree(pub_dir, case_dir)
        (case_dir / "source_pin.json").write_text(
            json.dumps(poisoned_pin, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        cli_modes = (
            ("--check", "--out-dir", str(case_dir), "--json"),
            ("--check", "--out-dir", str(case_dir)),
            ("--check-upstream-drift", "--out-dir", str(case_dir), "--json"),
            ("--check-upstream-drift", "--out-dir", str(case_dir)),
        )
        for mode_args in cli_modes:
            proc = _run_public_cli(repo_root, *mode_args)
            assert proc.returncode == 1, f"{mode_args} returned {proc.returncode}"
            assert synthetic_pin_secret not in proc.stdout, f"Leaked in stdout for {mode_args}"
            assert synthetic_pin_secret not in proc.stderr, f"Leaked in stderr for {mode_args}"
            if "--json" in mode_args:
                payload = json.loads(proc.stdout)
                assert payload["ok"] is False
                assert payload["public_clean"] is False
                assert any(
                    "public boundary / secret scan" in err.lower()
                    for err in payload.get("errors", [])
                ), payload
            else:
                assert "public boundary / secret scan" in proc.stderr.lower(), proc.stderr

        # 3. Single-point CLI output gate defense-in-depth across all 4 modes on poisoned return payloads.
        synthetic_gate_secret = "Bearer " + "SyntheticGateTok" + ("8" * 16)
        assert secrets.scan_text(synthetic_gate_secret, patterns=patterns, file_path="<test>")
        monkeypatch.setattr(
            cli_mod,
            "check_public_dataset",
            lambda **kwargs: {
                "ok": False,
                "mode": "public",
                "out_dir": "data/public",
                "errors": [f"untrusted error {synthetic_gate_secret}"],
                "manifest": {"leaked": synthetic_gate_secret},
            },
        )
        monkeypatch.setattr(
            cli_mod,
            "check_public_upstream_drift",
            lambda **kwargs: {
                "schema_version": 1,
                "mode": "public-upstream-drift",
                "ok": False,
                "errors": [f"untrusted drift error {synthetic_gate_secret}"],
                "files_modified": [],
            },
        )
        gate_cases = (
            (["--public", "--check", "--json"], "public"),
            (["--public", "--check"], "public"),
            (["--public", "--check-upstream-drift", "--json"], "public-upstream-drift"),
            (["--public", "--check-upstream-drift"], "public-upstream-drift"),
        )
        for argv, expected_mode in gate_cases:
            rc = cli_mod.main(argv)
            captured = capsys.readouterr()
            assert rc == 1, f"{argv} returned {rc}"
            assert synthetic_gate_secret not in captured.out
            assert synthetic_gate_secret not in captured.err
            if "--json" in argv:
                payload = json.loads(captured.out)
                assert payload == {
                    "schema_version": 1,
                    "mode": expected_mode,
                    "ok": False,
                    "public_clean": False,
                    "errors": ["Output blocked: failed public boundary / secret scan."],
                    "files_modified": [],
                }
            else:
                assert captured.err.strip() == "[ERROR] Output blocked: failed public boundary / secret scan."
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
