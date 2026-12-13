"""L1 Extractor for AH-05 (ai-harness-rag 長脈絡 Chunk 相關度評分裁剪: Score 0–3).

Node Contract
-------------
- Node ID: `AH-05` (`ai_harness`, tier=`L1`, primitive=`score`, threshold=`0.75`, fallback=`L2_llm`)
- Source Role: `paired_target_and_excerpt`（真實來源規格片段與各 split 互斥之 RAG 查詢配對，
  分數完全由查詢模組、片段模組與內容命中數之純確定性規則決定，零 `idx`／`bucket` 覆寫）。
- Purpose: L0 先完成來源 SHA-256 核對、`status == draft` 標記與 RAG 回傳片段展平，
  再由 L1 `Score` 對單一展平片段評定 0–3 相關度等級以供裁剪。
- Score vs. Confidence Separation (`[C-SCORE-CONFIDENCE]`):
  `label` / `score` 僅代表片段相關度等級（0–3）；是否棄權退回 L2 一律由 `answer_confidence`
  或 `entropy_confidence`（threshold `0.75`）決定，兩者分欄記錄、絕不合併。

Read-Only Source Partition (Globally Disjoint across Splits)
------------------------------------------------------------
- `golden`:
  - `@ai-harness/knowledge/modules/m09/specs/bdd-scenarios.md`
  - `@ai-harness/knowledge/modules/m08/specs/bdd-scenarios.md`
  - `@ai-harness/knowledge/modules/m09/specs/glossary.md`
- `train`:
  - `@ai-harness/knowledge/modules/m10/specs/bdd-scenarios.md`
  - `@ai-harness/knowledge/modules/m08/specs/glossary.md`
  - `@ai-harness/knowledge/modules/m09/specs/ddd-context-map.md`
- `val`:
  - `@ai-harness/knowledge/modules/m10/specs/glossary.md`
  - `@ai-harness/knowledge/modules/m08/specs/ddd-context-map.md`

Deterministic Labeling Rules (No Online LLM, Pure Function of `state`)
----------------------------------------------------------------------
依 `query_module` 查表取得該模組之統一核心檢索詞集合 `MODULE_RULE_TERMS[query_module]`，
對 `text = section_heading + "\n" + source_excerpt` 計算命中數 `hits`，完全不依賴序號或 split：
- `AH05_R4_SCORE_0_IRRELEVANT`: `query_module == "unrelated"`，或 `query_module != chunk_module` 且
  `len(hits) == 0` → `label = "0"` (`negative`)。
- `AH05_R3_SCORE_1_WEAK`: (`query_module != chunk_module` 且 `len(hits) >= 1`)，或
  (`query_module == chunk_module` 且 `len(hits) == 0`) → `label = "1"` (`boundary`)。
- `AH05_R2_SCORE_2_MEDIUM`: `query_module == chunk_module` 且 `len(hits) == 1`
  → `label = "2"` (`positive`)。
- `AH05_R1_SCORE_3_HIGH`: `query_module == chunk_module` 且 `len(hits) >= 2`
  → `label = "3"` (`positive`)。
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from kevh import secrets
from kevh.dataset.extractors._common import (
    CandidateSample,
    keyword_hits,
    make_scenario_group_id,
    make_unit_key,
    select_stratified_samples,
)
from kevh.dataset.schema import SourceDoc
from kevh.dataset.sources import TextUnit

NODE_ID = "AH-05"
PRIMITIVE = "score"
SOURCE_ROLE = "paired_target_and_excerpt"

SOURCE_SPECS: tuple[tuple[str, str, str], ...] = (
    ("ai-harness", "knowledge/modules/m09/specs/bdd-scenarios.md", "golden"),
    ("ai-harness", "knowledge/modules/m08/specs/bdd-scenarios.md", "golden"),
    ("ai-harness", "knowledge/modules/m09/specs/glossary.md", "golden"),
    ("ai-harness", "knowledge/modules/m10/specs/bdd-scenarios.md", "train"),
    ("ai-harness", "knowledge/modules/m08/specs/glossary.md", "train"),
    ("ai-harness", "knowledge/modules/m09/specs/ddd-context-map.md", "train"),
    ("ai-harness", "knowledge/modules/m10/specs/glossary.md", "val"),
    ("ai-harness", "knowledge/modules/m08/specs/ddd-context-map.md", "val"),
)

QUESTION_SPEC: dict[str, dict[str, Any]] = {
    "q": {
        "type": "score",
        "instructions": (
            "評估這段已經 L0 展平的 ai-harness-rag 知識片段對檢索查詢的相關度分數（0–3）。"
            "注意：score 代表相關度等級，棄權退回 L2 須另以 answer_confidence 判斷。"
        ),
        "criteria": [
            "0: 完全無關或跨模組離題片段，應裁剪略過以節省 L2 context",
            "1: 弱相關（僅背景名詞或跨模組間接提及），僅在配額充裕時保留",
            "2: 中高相關（同模組直接涉及相關規則或欄位定義），建議保留送 L2",
            "3: 高度相關（直接命中核心查詢條件、情境或裁示關鍵字），必須優先保留",
        ],
    }
}

# Single consistent module term table shared across ALL splits (100% rule-invariant).
MODULE_RULE_TERMS: dict[str, tuple[str, ...]] = {
    "m09": (
        "請款",
        "鎖",
        "fence",
        "寫入",
        "indexeddb",
        "快取",
        "列印",
        "快照",
        "同步",
        "ragic",
        "應付",
    ),
    "m08": (
        "pcces",
        "發包",
        "合約",
        "契約",
        "免稅",
        "預算",
        "廠商",
        "ragic",
        "里程碑",
        "金額",
        "m08",
    ),
    "m10": (
        "m10",
        "里程碑",
        "cache",
        "快取",
        "同步",
        "請款",
        "廠商",
        "ragic",
        "情境",
        "欄位",
    ),
    "unrelated": (
        "kubernetes",
        "helm",
        "dockerfile",
        "ingress",
        "pod",
        "terraform",
        "jetpack",
        "compose",
        "webrtc",
    ),
}

# Split-disjoint natural-language queries so NO query phrasing leaks across golden / train / val.
SPLIT_QUERY_BANKS: dict[str, tuple[dict[str, str], ...]] = {
    "golden": (
        {
            "id": "ah05-g-m09",
            "module": "m09",
            "query": "請款系統寫入鎖定、撞票重試策略與瀏覽器 IndexedDB 本地暫存同步邊界",
        },
        {
            "id": "ah05-g-m08",
            "module": "m08",
            "query": "工程發包 PCCES 編碼、免稅額度核定與預算分項寫入檢核規則",
        },
        {
            "id": "ah05-g-m10",
            "module": "m10",
            "query": "工程里程碑快取刷新、計價進度請款與跨表單界線定義",
        },
        {
            "id": "ah05-g-unr",
            "module": "unrelated",
            "query": "Kubernetes Helm Chart 滾動升級、映像檔簽章與 Ingress 憑證輪替策略",
        },
    ),
    "train": (
        {
            "id": "ah05-t-m09",
            "module": "m09",
            "query": "供應商發票預審流程、應付帳款快照投影與伺服器寫入保護機制",
        },
        {
            "id": "ah05-t-m08",
            "module": "m08",
            "query": "採購標案合約維護、廠商單價對照表與發包總額控管條款",
        },
        {
            "id": "ah05-t-m10",
            "module": "m10",
            "query": "專案里程碑驗收進度回報、分期計價摘要與資料同步欄位對應",
        },
        {
            "id": "ah05-t-unr",
            "module": "unrelated",
            "query": "Android Jetpack Compose 介面轉場動畫與 Gradle 建置快取分層調校",
        },
    ),
    "val": (
        {
            "id": "ah05-v-m09",
            "module": "m09",
            "query": "應付單據列印版本驗簽、折讓單沖銷紀錄與簽核狀態鎖定規格",
        },
        {
            "id": "ah05-v-m08",
            "module": "m08",
            "query": "歷史議價契約查詢、標書格式匯出與發包權限脈絡對映規範",
        },
        {
            "id": "ah05-v-m10",
            "module": "m10",
            "query": "M10 領域名詞表定義、階段結算條件與外部系統整合邊界",
        },
        {
            "id": "ah05-v-unr",
            "module": "unrelated",
            "query": "即時音訊串流 WebRTC 編解碼器位元率自適應與封包遺失補償機制",
        },
    ),
}


def infer_doc_module(source_ref: str) -> str:
    """Infer domain module (`m08`/`m09`/`m10`/`other`) from a read-only source reference."""
    lower = source_ref.lower()
    for mod in ("m08", "m09", "m10"):
        if f"/{mod}/" in lower:
            return mod
    return "other"


def classify_state(state: Mapping[str, Any]) -> tuple[str, str, str]:
    """Pure deterministic AH-05 relevance scorer depending solely on model-visible `state`."""
    query_mod = str(state.get("query_module", "")).strip().lower()
    chunk_mod = str(state.get("chunk_module", "")).strip().lower()
    heading = str(state.get("section_heading", ""))
    excerpt = str(state.get("source_excerpt", ""))
    terms = MODULE_RULE_TERMS.get(query_mod, ())
    hits = keyword_hits(f"{heading}\n{excerpt}", terms)
    same_module = query_mod == chunk_mod

    if query_mod == "unrelated" or (not same_module and len(hits) == 0):
        return "0", "negative", "AH05_R4_SCORE_0_IRRELEVANT"
    if not same_module:
        return "1", "boundary", "AH05_R3_SCORE_1_WEAK"
    if len(hits) >= 2:
        return "3", "positive", "AH05_R1_SCORE_3_HIGH"
    if len(hits) == 1:
        return "2", "positive", "AH05_R2_SCORE_2_MEDIUM"
    return "1", "boundary", "AH05_R3_SCORE_1_WEAK"


def classify_pair(unit: TextUnit, query_item: Mapping[str, str]) -> tuple[dict[str, Any], str, str, str]:
    """Pure deterministic `(unit, query_item)` classifier (zero index or split dependency)."""
    doc_mod = infer_doc_module(unit.source_ref)
    query_mod = str(query_item["module"])
    terms = MODULE_RULE_TERMS.get(query_mod, ())
    hits = keyword_hits(f"{unit.title}\n{unit.text}", terms)
    state: dict[str, Any] = {
        "node_task": "RAG 長脈絡展平片段相關度裁剪（AH-05）",
        "rag_query": str(query_item["query"]),
        "query_module": query_mod,
        "chunk_module": doc_mod,
        "l0_flattened": True,
        "l0_matched_terms": hits[:6],
        "section_heading": unit.title,
        "source_lines": f"L{unit.start_line}-L{unit.end_line}",
        "source_excerpt": unit.text,
    }
    label, case_kind, rule_id = classify_state(state)
    return state, label, case_kind, rule_id


def _build_split_candidates(units: Sequence[TextUnit], split: str) -> list[CandidateSample]:
    queries = SPLIT_QUERY_BANKS[split]
    candidates: list[CandidateSample] = []
    for unit in units:
        u_key = make_unit_key(unit)
        for q_item in queries:
            state, label, case_kind, rule_id = classify_pair(unit, q_item)
            decision_core = f"{q_item['query']}\n{unit.title}\n{unit.text}".strip()
            candidates.append(
                CandidateSample(
                    state=state,
                    label=label,
                    case_kind=case_kind,
                    rule_id=rule_id,
                    source_ref=unit.source_ref,
                    source_sha256=unit.source_sha256,
                    scenario_group_id=make_scenario_group_id(NODE_ID, split, unit, q_item["id"]),
                    decision_core=decision_core,
                    source_role=SOURCE_ROLE,
                    unit_key=u_key,
                )
            )
    return candidates


def extract(
    docs: Sequence[SourceDoc],
    *,
    node_meta: Mapping[str, Any],
    secret_patterns: Sequence[secrets.SecretPattern] | None = None,
) -> list[dict[str, Any]]:
    """Extract deterministic golden/train/val samples for AH-05."""
    return select_stratified_samples(
        node_id=NODE_ID,
        primitive=PRIMITIVE,
        docs=docs,
        node_meta=node_meta,
        question_spec=QUESTION_SPEC,
        build_candidates_fn=_build_split_candidates,
        split_budget={"golden": 48, "train": 24, "val": 12},
        preferred_buckets=(
            ("3", "positive"),
            ("2", "positive"),
            ("1", "boundary"),
            ("0", "negative"),
        ),
        secret_patterns=secret_patterns,
    )
