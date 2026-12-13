"""L1 Extractor for GAS-09 (列印快照阻擋語意與 PR-to-BDD 相關度初篩: Score 0–3).

Node Contract
-------------
- Node ID: `GAS-09` (`gas_modules_private`, tier=`L1`, primitive=`score`, threshold=`0.85`, fallback=`L2_llm`)
- Source Role: `paired_target_and_excerpt`（真實 GAS 程式碼區塊與各 split 互斥之 BDD 目標驗收情境配對，
  分數完全由目標模組、程式模組與符號命中數之純確定性規則決定，零 `idx`／`bucket` 覆寫）。
- Purpose: 在 L0 偵測列印快照相關符號與 `m09-R002`／`m09-R014`（目前皆為 `draft`）狀態過濾後，
  由 L1 `Score` 對程式片段與目標 BDD 列印／快照／降級讀取驗收情境的對應相關度評分（0–3）。
- Score vs. Confidence Separation (`[C-SCORE-CONFIDENCE]`):
  `label` / `score` 僅代表 PR 片段與目標 BDD 驗收情境／列印快照阻擋語意的相關度等級（0–3）；
  是否觸發棄權退回 L2 一律依 `answer_confidence`／`entropy_confidence`（threshold `0.85`）決定，
  兩欄分開記錄、嚴禁合併。

Read-Only Source Partition (Globally Disjoint across Splits)
------------------------------------------------------------
- `golden`:
  - `@gas-modules-private/m09/程式碼.js`
  - `@gas-modules-private/m08/Code.js`
  - `@gas-modules-private/m08/AttReport_JS.html`
- `train`:
  - `@gas-modules-private/m13/Code.js`
  - `@gas-modules-private/m10/Code.js`
  - `@gas-modules-private/m08/BookFormat.js`
- `val`:
  - `@gas-modules-private/m08/Budget_JS.html`
  - `@gas-modules-private/m08/Package_JS.html`

Deterministic Labeling Rules (No Online LLM, Pure Function of `state`)
----------------------------------------------------------------------
依 `target_module` 查表取得統一模組核心符號集合 `MODULE_RULE_TERMS[target_module]`，
對 `text = function_or_block + "\n" + source_excerpt` 計算命中數 `hits`，完全不依賴序號或 split：
- `GAS09_R4_SCORE_0_UNRELATED`: `target_module == "unrelated"`，或 `target_module != code_module` 且
  `len(hits) == 0` → `label = "0"` (`negative`)。
- `GAS09_R3_SCORE_1_WEAK_CONTEXT`: (`target_module != code_module` 且 `len(hits) >= 1`)，或
  (`target_module == code_module` 且 `len(hits) == 0`) → `label = "1"` (`boundary`)。
- `GAS09_R2_SCORE_2_SUPPORTING_DATA`: `target_module == code_module` 且 `len(hits) == 1`
  → `label = "2"` (`positive`)。
- `GAS09_R1_SCORE_3_DIRECT_PRINT_OR_BDD`: `target_module == code_module` 且 `len(hits) >= 2`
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

NODE_ID = "GAS-09"
PRIMITIVE = "score"
SOURCE_ROLE = "paired_target_and_excerpt"

SOURCE_SPECS: tuple[tuple[str, str, str], ...] = (
    ("gas-modules-private", "m09/程式碼.js", "golden"),
    ("gas-modules-private", "m08/Code.js", "golden"),
    ("gas-modules-private", "m08/AttReport_JS.html", "golden"),
    ("gas-modules-private", "m13/Code.js", "train"),
    ("gas-modules-private", "m10/Code.js", "train"),
    ("gas-modules-private", "m08/BookFormat.js", "train"),
    ("gas-modules-private", "m08/Budget_JS.html", "val"),
    ("gas-modules-private", "m08/Package_JS.html", "val"),
)

QUESTION_SPEC: dict[str, dict[str, Any]] = {
    "q": {
        "type": "score",
        "instructions": (
            "評估這段 GAS 程式碼片段與目標 BDD 列印快照阻擋／降級讀取情境的對應相關度分數（0–3）。"
            "注意：score 代表相關度等級，棄權退回 L2 須另以 answer_confidence 判斷。"
        ),
        "criteria": [
            "0: 無關片段（未觸及列印快照、降級讀取或目標 BDD 情境），可略過",
            "1: 弱相關（僅跨模組或間接共用欄位名詞），低優先參考",
            "2: 中高相關（涉及輔助資料組裝、快取讀取或報表格式欄位），建議納入 BDD 對照",
            "3: 高度相關（直接涉及列印快照驗簽、新鮮度阻擋、降級讀取或核心 BDD 驗收路徑），必送 L2 核對",
        ],
    }
}

# Single consistent module symbol table shared across ALL splits (100% rule-invariant).
MODULE_RULE_TERMS: dict[str, tuple[str, ...]] = {
    "m09": (
        "print",
        "snapshot",
        "receipt",
        "cache",
        "fresh",
        "claim",
        "invoice",
        "vendor",
        "record",
        "version",
        "ragic",
        "輸出",
        "列印",
        "快照",
        "請款",
    ),
    "m08": (
        "report",
        "book",
        "budget",
        "package",
        "contract",
        "pcces",
        "ragic",
        "format",
        "vendor",
        "att",
        "sheet",
        "報表",
        "預算",
        "發包",
    ),
    "m10_m13": (
        "cache",
        "sync",
        "milestone",
        "price",
        "match",
        "ragic",
        "record",
        "sheet",
        "export",
        "report",
        "廠商",
        "單價",
        "里程碑",
    ),
    "unrelated": (
        "keyframes",
        "font-smoothing",
        "prefers-color-scheme",
        "backdrop-filter",
        "webgl",
        "raytracing",
        "spi_clock",
        "dma_channel",
    ),
}

# Split-disjoint BDD target scenario banks so NO scenario text repeats across golden / train / val.
SPLIT_BDD_TARGETS: dict[str, tuple[dict[str, str], ...]] = {
    "golden": (
        {
            "id": "gas09-g-m09",
            "module": "m09",
            "bdd_scenario": "M09 本機權威列印快照驗簽、快取新鮮度阻擋（M09_PRINT_SNAPSHOT_UNFRESH_BLOCK_REASONS_）與降級讀取驗收",
        },
        {
            "id": "gas09-g-m08",
            "module": "m08",
            "bdd_scenario": "M08 PCCES 發包契約報表彙整、附件報表輸出與預算科目檢查之 BDD 驗證情境",
        },
        {
            "id": "gas09-g-m10_m13",
            "module": "m10_m13",
            "bdd_scenario": "M10/M13 里程碑快取同步、歷史單價比對與報表資料組裝之 PR-to-BDD 覆蓋檢查",
        },
        {
            "id": "gas09-g-unr",
            "module": "unrelated",
            "bdd_scenario": "離題情境：靜態網站深色模式字體平滑度與 CSS 動畫影格率調校",
        },
    ),
    "train": (
        {
            "id": "gas09-t-m09",
            "module": "m09",
            "bdd_scenario": "請款單據彙總列印、供應商應付對帳與伺服器投影快取一致性檢核",
        },
        {
            "id": "gas09-t-m08",
            "module": "m08",
            "bdd_scenario": "工程標書 BookFormat 排版轉換、工作表樣式套用與發包契約欄位映射驗證",
        },
        {
            "id": "gas09-t-m10_m13",
            "module": "m10_m13",
            "bdd_scenario": "工程計價進度資料組裝、廠商單價索引建置與工作表批次同步對照",
        },
        {
            "id": "gas09-t-unr",
            "module": "unrelated",
            "bdd_scenario": "離題情境：三維著色器陰影貼圖採樣與光線追蹤降噪濾波設定",
        },
    ),
    "val": (
        {
            "id": "gas09-v-m09",
            "module": "m09",
            "bdd_scenario": "預付折讓與請款簽核資料快照核驗以及異常降級回退提示檢核",
        },
        {
            "id": "gas09-v-m08",
            "module": "m08",
            "bdd_scenario": "發包預算項目編列、分包組合金額加總與前端資料清單匯出驗收",
        },
        {
            "id": "gas09-v-m10_m13",
            "module": "m10_m13",
            "bdd_scenario": "跨案場單價核對輸出報表與進度里程碑快取失效重建流程檢驗",
        },
        {
            "id": "gas09-v-unr",
            "module": "unrelated",
            "bdd_scenario": "離題情境：嵌入式微控制器 SPI 匯流排時脈分頻與 DMA 緩衝配置",
        },
    ),
}


def infer_gas_module(source_ref: str) -> str:
    """Infer GAS module bucket (`m09`/`m08`/`m10_m13`) from read-only source reference."""
    lower = source_ref.lower()
    if "/m09/" in lower:
        return "m09"
    if "/m08/" in lower:
        return "m08"
    return "m10_m13"


def classify_state(state: Mapping[str, Any]) -> tuple[str, str, str]:
    """Pure deterministic GAS-09 relevance scorer depending solely on model-visible `state`."""
    target_mod = str(state.get("target_module", "")).strip().lower()
    code_mod = str(state.get("code_module", "")).strip().lower()
    fn_title = str(state.get("function_or_block", ""))
    excerpt = str(state.get("source_excerpt", ""))
    terms = MODULE_RULE_TERMS.get(target_mod, ())
    hits = keyword_hits(f"{fn_title}\n{excerpt}", terms, split_identifiers=True)
    same_mod = target_mod == code_mod

    if target_mod == "unrelated" or (not same_mod and len(hits) == 0):
        return "0", "negative", "GAS09_R4_SCORE_0_UNRELATED"
    if not same_mod:
        return "1", "boundary", "GAS09_R3_SCORE_1_WEAK_CONTEXT"
    if len(hits) >= 2:
        return "3", "positive", "GAS09_R1_SCORE_3_DIRECT_PRINT_OR_BDD"
    if len(hits) == 1:
        return "2", "positive", "GAS09_R2_SCORE_2_SUPPORTING_DATA"
    return "1", "boundary", "GAS09_R3_SCORE_1_WEAK_CONTEXT"


def classify_pair(unit: TextUnit, target_item: Mapping[str, str]) -> tuple[dict[str, Any], str, str, str]:
    """Pure deterministic `(unit, target_item)` classifier (zero index or split dependency)."""
    doc_mod = infer_gas_module(unit.source_ref)
    target_mod = str(target_item["module"])
    terms = MODULE_RULE_TERMS.get(target_mod, ())
    hits = keyword_hits(f"{unit.title}\n{unit.text}", terms, split_identifiers=True)
    state: dict[str, Any] = {
        "node_task": "列印快照阻擋語意與 PR-to-BDD 相關度評分（GAS-09）",
        "l0_ruling_status": "m09-R002 / m09-R014 (draft, approved=0)",
        "target_bdd_scenario": str(target_item["bdd_scenario"]),
        "target_module": target_mod,
        "code_module": doc_mod,
        "l0_matched_symbols": hits[:6],
        "function_or_block": unit.title,
        "source_lines": f"L{unit.start_line}-L{unit.end_line}",
        "source_excerpt": unit.text,
    }
    label, case_kind, rule_id = classify_state(state)
    return state, label, case_kind, rule_id


def _build_split_candidates(units: Sequence[TextUnit], split: str) -> list[CandidateSample]:
    targets = SPLIT_BDD_TARGETS[split]
    candidates: list[CandidateSample] = []
    for unit in units:
        u_key = make_unit_key(unit)
        for target_item in targets:
            state, label, case_kind, rule_id = classify_pair(unit, target_item)
            decision_core = f"{target_item['bdd_scenario']}\n{unit.title}\n{unit.text}".strip()
            candidates.append(
                CandidateSample(
                    state=state,
                    label=label,
                    case_kind=case_kind,
                    rule_id=rule_id,
                    source_ref=unit.source_ref,
                    source_sha256=unit.source_sha256,
                    scenario_group_id=make_scenario_group_id(NODE_ID, split, unit, target_item["id"]),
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
    """Extract deterministic golden/train/val samples for GAS-09."""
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
