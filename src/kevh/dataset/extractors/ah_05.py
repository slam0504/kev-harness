"""L1 Extractor for AH-05 (ai-harness-rag 長脈絡 Chunk 相關度評分裁剪: Score 0–3).

Node Contract
-------------
- Node ID: `AH-05` (`ai_harness`, tier=`L1`, primitive=`score`, threshold=`0.75`, fallback=`L2_llm`)
- Purpose: L0 先完成來源 SHA-256 核對、`status == draft` 標記與 5,427 行 RAG 回傳片段展平，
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

Deterministic Labeling Rules (No Online LLM)
--------------------------------------------
- `AH05_R1_SCORE_3_HIGH`: 查詢模組與片段模組相符且命中 >= 2 個核心檢索詞（如請款鎖 fence、
  列印快照、IndexedDB、PCCES、Ragic 欄位、發包契約、里程碑快取）→ `label = "3"` (`positive`)。
- `AH05_R2_SCORE_2_MEDIUM`: 同模組且命中 1 個核心檢索詞（具直接輔助參考價值）→ `label = "2"` (`positive`)。
- `AH05_R3_SCORE_1_WEAK`: 跨模組但具共通詞彙（如 Ragic／快取／權限／版本）或同模組僅背景名詞提及
  → `label = "1"` (`boundary`)。
- `AH05_R4_SCORE_0_IRRELEVANT`: 查詢主題與片段模組／術語完全不相關（可安全裁剪）→ `label = "0"` (`negative`)。
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from kevh import secrets
from kevh.dataset.extractors._common import keyword_hits, make_unit_samples
from kevh.dataset.schema import SourceDoc
from kevh.dataset.sources import TextUnit

NODE_ID = "AH-05"
PRIMITIVE = "score"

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

_QUERY_BANK: tuple[dict[str, Any], ...] = (
    {
        "module": "m09",
        "query": "M09 請款鎖 fence、寫入票撞票重試與 IndexedDB 本地快取同步規則",
        "terms": ("請款", "鎖", "fence", "寫入", "indexeddb", "快取", "列印", "快照", "同步", "ragic", "應付"),
    },
    {
        "module": "m08",
        "query": "M08 PCCES 發包契約、免稅額、預算分項與 Ragic 寫入規範",
        "terms": ("pcces", "發包", "合約", "契約", "免稅", "預算", "廠商", "ragic", "里程碑", "金額", "m08"),
    },
    {
        "module": "m10",
        "query": "M10 里程碑 Cache 同步、計價請款與跨模組界線規格",
        "terms": ("m10", "里程碑", "cache", "快取", "同步", "請款", "廠商", "ragic", "情境", "欄位"),
    },
    {
        "module": "unrelated",
        "query": "CI/CD 容器映像檔簽章與 Kubernetes Helm Chart 滾動升級策略",
        "terms": ("kubernetes", "helm", "dockerfile", "ingress", "pod", "terraform"),
    },
)


def _infer_doc_module(source_ref: str) -> str:
    lower = source_ref.lower()
    for mod in ("m08", "m09", "m10"):
        if f"/{mod}/" in lower:
            return mod
    return "other"


def _classify(unit: TextUnit, split: str, idx: int) -> tuple[dict[str, Any], str, str, str]:
    doc_mod = _infer_doc_module(unit.source_ref)
    combined = f"{unit.title}\n{unit.text}"

    # Pick a deterministic query pairing that yields all 4 relevance levels (0, 1, 2, 3)
    target_bucket = idx % 4
    if target_bucket == 0:
        # Pair with unrelated infrastructure query -> guaranteed level 0 negative
        q_item = _QUERY_BANK[3]
    elif target_bucket == 1:
        # Pair with a different domain module query -> level 1 boundary (weak/cross-module)
        alt = [q for q in _QUERY_BANK[:3] if q["module"] != doc_mod]
        q_item = alt[idx % len(alt)]
    else:
        # Pair with matching module query -> level 2 or 3 based on actual lexical hits
        matched = [q for q in _QUERY_BANK[:3] if q["module"] == doc_mod]
        q_item = matched[0] if matched else _QUERY_BANK[0]

    hits = keyword_hits(combined, q_item["terms"])
    same_module = q_item["module"] == doc_mod

    if q_item["module"] == "unrelated" or (not same_module and len(hits) == 0):
        label = "0"
        case_kind = "negative"
        rule_id = "AH05_R4_SCORE_0_IRRELEVANT"
    elif not same_module:
        label = "1"
        case_kind = "boundary"
        rule_id = "AH05_R3_SCORE_1_WEAK"
    elif target_bucket == 2 and len(hits) <= 2:
        label = "2"
        case_kind = "positive"
        rule_id = "AH05_R2_SCORE_2_MEDIUM"
    elif len(hits) >= 2:
        label = "3"
        case_kind = "positive"
        rule_id = "AH05_R1_SCORE_3_HIGH"
    elif len(hits) == 1:
        label = "2"
        case_kind = "positive"
        rule_id = "AH05_R2_SCORE_2_MEDIUM"
    else:
        label = "1"
        case_kind = "boundary"
        rule_id = "AH05_R3_SCORE_1_WEAK"

    state = {
        "node_task": "RAG 長脈絡展平片段相關度裁剪（AH-05）",
        "rag_query": q_item["query"],
        "query_module": q_item["module"],
        "chunk_module": doc_mod,
        "l0_flattened": True,
        "l0_matched_terms": hits[:6],
        "section_heading": unit.title,
        "source_lines": f"L{unit.start_line}-L{unit.end_line}",
        "source_excerpt": unit.text,
    }
    return state, label, case_kind, rule_id


def extract(
    docs: Sequence[SourceDoc],
    *,
    node_meta: Mapping[str, Any],
    secret_patterns: Sequence[secrets.SecretPattern] | None = None,
) -> list[dict[str, Any]]:
    """Extract deterministic golden/train/val samples for AH-05."""
    return make_unit_samples(
        node_id=NODE_ID,
        primitive=PRIMITIVE,
        docs=docs,
        node_meta=node_meta,
        question_spec=QUESTION_SPEC,
        classify_fn=_classify,
        split_budget={"golden": 48, "train": 24, "val": 12},
        secret_patterns=secret_patterns,
    )
