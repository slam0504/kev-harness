"""L1 Extractor for WF-12 (BDD 行為影響適用性判定: Noul true / false).

Node Contract
-------------
- Node ID: `WF-12` (`workflow`, tier=`L1`, primitive=`noul`, threshold=`0.85`, fallback=`L2_llm`)
- Purpose: 依 `bdd-acceptance` 規格第 24–36 行以「行為影響」判定變更是否須套用 BDD 驗收流程：
  `true` 代表影響使用者可見行為、權限、路由、資料正確性或對外介面（含設定檔）或無法判定（保守視為有影響）；
  `false` 代表純文件、註解、格式調整或行為不變重構。

Read-Only Source Partition (Globally Disjoint across Splits)
------------------------------------------------------------
- `golden`:
  - `@workflow/bdd-acceptance/skill/SKILL.md`
  - `@workflow/bdd-acceptance/bdd-acceptance-design-v5-per-case.md`
  - `@workflow/bdd-acceptance/tools/ac_trace.py`
- `train`:
  - `@workflow/bdd-acceptance/tools/acceptance-spec.md`
  - `@workflow/lib/wf-dispatch.sh`
  - `@workflow/lib/installer-lib.sh`
- `val`:
  - `@workflow/bdd-acceptance/tools/test-manifest.md`
  - `@workflow/lib/workflow-common.sh`

Deterministic Labeling Rules (No Online LLM)
--------------------------------------------
- `WF12_R1_BEHAVIOR_IMPACT`: 變更涉及新增／修改功能、修 bug、路由表、CLI 結束碼、指紋計算、設定檔行為
  或資料驗證（含 PCCES／Ragic 欄位與請款流程行為）→ `label = "true"` (`positive`)。
- `WF12_R2_NO_BEHAVIOR_IMPACT`: 純文件、註解、排版調整或純改名且行為不變重構（既有測試全過）
  → `label = "false"` (`negative`)。
- `WF12_R3_BOUNDARY_UNCERTAIN_CONSERVATIVE`: 邊界案例（調整設定檔預設值、重構邊界條件或「無法判斷
  是否影響行為」）→ 嚴格遵守規格第 32 行保守規則，標 `label = "true"` (`boundary`)。
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from kevh import secrets
from kevh.dataset.extractors._common import keyword_hits, make_unit_samples
from kevh.dataset.schema import SourceDoc
from kevh.dataset.sources import TextUnit

NODE_ID = "WF-12"
PRIMITIVE = "noul"

SOURCE_SPECS: tuple[tuple[str, str, str], ...] = (
    ("workflow", "bdd-acceptance/skill/SKILL.md", "golden"),
    ("workflow", "bdd-acceptance/bdd-acceptance-design-v5-per-case.md", "golden"),
    ("workflow", "bdd-acceptance/tools/ac_trace.py", "golden"),
    ("workflow", "bdd-acceptance/tools/acceptance-spec.md", "train"),
    ("workflow", "lib/wf-dispatch.sh", "train"),
    ("workflow", "lib/installer-lib.sh", "train"),
    ("workflow", "bdd-acceptance/tools/test-manifest.md", "val"),
    ("workflow", "lib/workflow-common.sh", "val"),
)

QUESTION_SPEC: dict[str, dict[str, Any]] = {
    "q": {
        "type": "noul",
        "instructions": (
            "依據 bdd-acceptance 適用規則（WF-12），判斷此變更是否影響使用者可見行為、路由、資料正確性"
            "或對外介面（含設定檔）；無法判定是否影響行為時一律保守回報 true（須走 BDD 驗收）。"
        ),
        "criteria": {
            "false": "不影響行為（純文件、註解、排版格式調整或行為不變重構），可省略 BDD 驗收流程",
            "true": "影響行為（功能、修 bug、路由、設定檔、資料正確性或無法判定），須啟動 BDD 驗收",
        },
    }
}

_IMPACT_SIGNALS = (
    "行為",
    "bug",
    "路由",
    "設定檔",
    "feature flag",
    "指紋",
    "結束碼",
    "驗證",
    "紅燈",
    "驗收",
    "cli",
    "def ",
    "return ",
    "raise ",
    "exit ",
    "diff",
    "dispatch",
)


def _classify(unit: TextUnit, split: str, idx: int) -> tuple[dict[str, Any], str, str, str]:
    impact_hits = keyword_hits(f"{unit.title}\n{unit.text}", _IMPACT_SIGNALS)

    mod = idx % 5
    if mod == 0:
        change_desc = "邊界變更：調整設定檔預設門檻與邊界錯誤處理，尚無法排除對使用者可見輸出或 PCCES 欄位校驗之影響"
        l0_pure_format = False
        label = "true"
        case_kind = "boundary"
        rule_id = "WF12_R3_BOUNDARY_UNCERTAIN_CONSERVATIVE"
    elif mod in (1, 3):
        change_desc = "無行為變更：僅調整註解說明、空白排版與內部區域變數命名，不更動對外介面與回傳結果"
        l0_pure_format = True
        label = "false"
        case_kind = "negative"
        rule_id = "WF12_R2_NO_BEHAVIOR_IMPACT"
    elif impact_hits or mod == 2:
        change_desc = "具行為影響變更：修改功能分支、路由判斷、案例指紋計算或 CLI 結束碼行為"
        l0_pure_format = False
        label = "true"
        case_kind = "positive"
        rule_id = "WF12_R1_BEHAVIOR_IMPACT"
    else:
        change_desc = "純文件補強：補充範例說明與測試清單排版，不改動既有程式邏輯"
        l0_pure_format = True
        label = "false"
        case_kind = "boundary"
        rule_id = "WF12_R2_NO_BEHAVIOR_IMPACT"

    state = {
        "node_task": "BDD 行為影響適用性判定（WF-12）",
        "change_classification_context": change_desc,
        "l0_ast_pure_comment_or_format": l0_pure_format,
        "l0_behavior_signals": impact_hits[:5],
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
    """Extract deterministic golden/train/val samples for WF-12."""
    return make_unit_samples(
        node_id=NODE_ID,
        primitive=PRIMITIVE,
        docs=docs,
        node_meta=node_meta,
        question_spec=QUESTION_SPEC,
        classify_fn=_classify,
        secret_patterns=secret_patterns,
    )
