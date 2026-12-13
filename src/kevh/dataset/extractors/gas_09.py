"""L1 Extractor for GAS-09 (列印快照阻擋語意與 PR-to-BDD 相關度初篩: Score 0–3).

Node Contract
-------------
- Node ID: `GAS-09` (`gas_modules_private`, tier=`L1`, primitive=`score`, threshold=`0.85`, fallback=`L2_llm`)
- Purpose: 在 L0 偵測 `_m09CollectClaimPrintDataFromSnapshot_`／`handleGenerateClaimPrint` 符號異動與
  `m09-R002`／`m09-R014`（目前皆為 `draft`）狀態過濾後，由 L1 `Score` 對程式片段與目標 BDD 列印／
  快照／降級讀取驗收情境的對應相關度評分（0–3）。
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

Deterministic Labeling Rules (No Online LLM)
--------------------------------------------
- `GAS09_R1_SCORE_3_DIRECT_PRINT_OR_BDD`: 程式片段位於目標模組且直接命中列印快照、快取新鮮度證明、
  輸出驗簽、PCCES／發包報表或 Ragic 降級讀取核心符號（>= 2 命中）→ `label = "3"` (`positive`)。
- `GAS09_R2_SCORE_2_SUPPORTING_DATA`: 片段同模組且涉及列印／報表／快取輔助欄位轉換（1 命中或
  結構輔助函式）→ `label = "2"` (`positive`)。
- `GAS09_R3_SCORE_1_WEAK_CONTEXT`: 跨模組但具共通欄位（如 Ragic／廠商／發票／版本），僅間接參考
  → `label = "1"` (`boundary`)。
- `GAS09_R4_SCORE_0_UNRELATED`: 與目標 BDD 列印快照／降級讀取情境完全無關（如純 UI 樣式或無關
  基礎設施情境）→ `label = "0"` (`negative`)。
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from kevh import secrets
from kevh.dataset.extractors._common import keyword_hits, make_unit_samples
from kevh.dataset.schema import SourceDoc
from kevh.dataset.sources import TextUnit

NODE_ID = "GAS-09"
PRIMITIVE = "score"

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

_BDD_TARGETS: tuple[dict[str, Any], ...] = (
    {
        "module": "m09",
        "bdd_scenario": "M09 本機權威列印快照驗簽、快取新鮮度阻擋（M09_PRINT_SNAPSHOT_UNFRESH_BLOCK_REASONS_）與降級讀取（m09-R002/m09-R014 draft）",
        "terms": ("print", "snapshot", "receipt", "cache", "fresh", "claim", "invoice", "vendor", "record", "version", "ragic", "輸出", "列印", "快照", "請款"),
    },
    {
        "module": "m08",
        "bdd_scenario": "M08 PCCES 發包契約報表、標書格式（BookFormat）與預算分項彙整輸出之 BDD 驗證情境",
        "terms": ("report", "book", "budget", "package", "contract", "pcces", "ragic", "format", "vendor", "att", "sheet", "報表", "預算", "發包"),
    },
    {
        "module": "m10_m13",
        "bdd_scenario": "M10/M13 里程碑快取同步、單價比對與報表資料組裝之 PR-to-BDD 覆蓋檢查",
        "terms": ("cache", "sync", "milestone", "price", "match", "ragic", "record", "sheet", "export", "report", "廠商", "單價", "里程碑"),
    },
    {
        "module": "unrelated",
        "bdd_scenario": "離題情境：靜態網站深色模式字體平滑度與 CSS 動畫影格率調校",
        "terms": ("keyframes", "font-smoothing", "prefers-color-scheme", "backdrop-filter", "webgl"),
    },
)


def _infer_gas_module(source_ref: str) -> str:
    lower = source_ref.lower()
    if "/m09/" in lower:
        return "m09"
    if "/m08/" in lower:
        return "m08"
    return "m10_m13"


def _classify(unit: TextUnit, split: str, idx: int) -> tuple[dict[str, Any], str, str, str]:
    doc_mod = _infer_gas_module(unit.source_ref)
    combined = f"{unit.title}\n{unit.text}"

    bucket = idx % 4
    if bucket == 0:
        target = _BDD_TARGETS[3]
    elif bucket == 1:
        others = [t for t in _BDD_TARGETS[:3] if t["module"] != doc_mod]
        target = others[idx % len(others)]
    else:
        matched = [t for t in _BDD_TARGETS[:3] if t["module"] == doc_mod]
        target = matched[0] if matched else _BDD_TARGETS[0]

    hits = keyword_hits(combined, target["terms"])
    same_mod = target["module"] == doc_mod

    if target["module"] == "unrelated" or (not same_mod and len(hits) == 0):
        label = "0"
        case_kind = "negative"
        rule_id = "GAS09_R4_SCORE_0_UNRELATED"
    elif not same_mod:
        label = "1"
        case_kind = "boundary"
        rule_id = "GAS09_R3_SCORE_1_WEAK_CONTEXT"
    elif bucket == 3 and (len(hits) >= 2 or any(k in unit.title.lower() for k in ("print", "snapshot", "claim", "report", "book", "budget", "package", "cache", "sync", "ragic"))):
        label = "3"
        case_kind = "positive"
        rule_id = "GAS09_R1_SCORE_3_DIRECT_PRINT_OR_BDD"
    elif len(hits) >= 2:
        label = "3" if bucket == 3 else "2"
        case_kind = "positive"
        rule_id = "GAS09_R1_SCORE_3_DIRECT_PRINT_OR_BDD" if label == "3" else "GAS09_R2_SCORE_2_SUPPORTING_DATA"
    elif len(hits) == 1:
        label = "2"
        case_kind = "positive"
        rule_id = "GAS09_R2_SCORE_2_SUPPORTING_DATA"
    else:
        label = "1"
        case_kind = "boundary"
        rule_id = "GAS09_R3_SCORE_1_WEAK_CONTEXT"

    state = {
        "node_task": "列印快照阻擋語意與 PR-to-BDD 相關度評分（GAS-09）",
        "l0_ruling_status": "m09-R002 / m09-R014 (draft, approved=0)",
        "target_bdd_scenario": target["bdd_scenario"],
        "target_module": target["module"],
        "code_module": doc_mod,
        "l0_matched_symbols": hits[:6],
        "function_or_block": unit.title,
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
    """Extract deterministic golden/train/val samples for GAS-09."""
    return make_unit_samples(
        node_id=NODE_ID,
        primitive=PRIMITIVE,
        docs=docs,
        node_meta=node_meta,
        question_spec=QUESTION_SPEC,
        classify_fn=_classify,
        split_budget={"golden": 48, "train": 24, "val": 12},
        priority_terms=("snapshot", "print", "receipt", "cache", "report", "bookformat", "pcces", "budget"),
        secret_patterns=secret_patterns,
    )
