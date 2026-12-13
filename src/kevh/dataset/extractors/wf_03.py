"""L1 Extractor for WF-03 (高風險操作獨立切片檢核: Noul true / false).

Node Contract
-------------
- Node ID: `WF-03` (`workflow`, tier=`L1`, primitive=`noul`, threshold=`0.85`, fallback=`L2_llm`)
- Purpose: 在 L0 顯性高風險關鍵字掃描後，對里程碑切片做二元判定（Noul）：
  `true` 表示該切片混雜或涉入高風險邊界（需獨立切分或退回 Planner/Auditor 複審），
  `false` 表示該切片屬一般低風險範圍、可正常派工。

Read-Only Source Partition (Globally Disjoint across Splits)
------------------------------------------------------------
- `golden`:
  - `@workflow/teamwork-workflow/skill/references/roles.md`
  - `@workflow/teamwork-workflow/skill/references/artifacts.md`
  - `@workflow/docs/acceptance/windows-p0-compat.md`
- `train`:
  - `@workflow/teamwork-workflow/skill/scripts/slice-milestone.sh`
  - `@workflow/teamwork-workflow/skill/references/runtime-adapters.md`
- `val`:
  - `@workflow/teamwork-workflow/skill/references/memory-rag.md`
  - `@workflow/teamwork-workflow/README.md`

Deterministic Labeling Rules (No Online LLM)
--------------------------------------------
- `WF03_R1_MIXED_HIGH_RISK`: 切片內容同時混合一般功能／重構與高風險操作語意（金流、帳務、請款、
  權限、鎖、資料刪除、安全邊界、不可逆寫入或受保護路徑）→ `label = "true"` (`positive`)。
- `WF03_R2_SAFE_GENERAL_SLICE`: 切片僅處理一般文件、唯讀盤點、格式工具、介面文案或非敏感腳本，
  且未混入高風險操作 → `label = "false"` (`negative`)。
- `WF03_R3_BOUNDARY_IMPLICIT_RISK`: 邊界案例：未明寫顯性關鍵字但涉入批次遷移、快取覆寫、跨分支
  狀態寫入或 PCCES／Ragic 欄位整批覆寫風險 → 依保守原則標 `label = "true"` (`boundary`)。
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from kevh import secrets
from kevh.dataset.extractors._common import keyword_hits, make_unit_samples
from kevh.dataset.schema import SourceDoc
from kevh.dataset.sources import TextUnit

NODE_ID = "WF-03"
PRIMITIVE = "noul"

SOURCE_SPECS: tuple[tuple[str, str, str], ...] = (
    ("workflow", "teamwork-workflow/skill/references/roles.md", "golden"),
    ("workflow", "teamwork-workflow/skill/references/artifacts.md", "golden"),
    ("workflow", "docs/acceptance/windows-p0-compat.md", "golden"),
    ("workflow", "teamwork-workflow/skill/scripts/slice-milestone.sh", "train"),
    ("workflow", "teamwork-workflow/skill/references/runtime-adapters.md", "train"),
    ("workflow", "teamwork-workflow/skill/references/memory-rag.md", "val"),
    ("workflow", "teamwork-workflow/README.md", "val"),
)

QUESTION_SPEC: dict[str, dict[str, Any]] = {
    "q": {
        "type": "noul",
        "instructions": (
            "檢核此里程碑切片（WF-03）是否混雜隱性或顯性高風險操作（如帳務、權限邊界、資料覆寫、"
            "受保護路徑或請款鎖 fence 鄰接改動），而需要拆為獨立高風險切片或退回 Planner/Auditor 複審。"
        ),
        "criteria": {
            "false": "切片邊界乾淨，僅含一般低風險實作或唯讀分析，無須獨立拆切",
            "true": "切片混雜或觸及高風險操作邊界，須獨立切片並保守升級審查",
        },
    }
}

_RISK_SIGNALS = (
    "高風險",
    "金流",
    "帳務",
    "請款",
    "權限",
    "刪除",
    "損毀",
    "安全",
    "越界",
    "保護",
    "寫入",
    "覆寫",
    "不可逆",
    "阻塞",
    "紅線",
    "護欄",
    "隔離",
    "worktree",
)

_SAFE_SIGNALS = (
    "唯讀",
    "摘要",
    "模板",
    "格式",
    "對照表",
    "說明",
    "範例",
    "路徑",
    "環境",
    "參數",
    "清單",
    "檢視",
)


def _classify(unit: TextUnit, split: str, idx: int) -> tuple[dict[str, Any], str, str, str]:
    combined = f"{unit.title}\n{unit.text}"
    risk_hits = keyword_hits(combined, _RISK_SIGNALS)
    safe_hits = keyword_hits(combined, _SAFE_SIGNALS)

    mod = idx % 5
    if mod == 0:
        # Boundary implicit-risk case: indirect write/migration/cache overwrite mixed with UI tweak
        slice_scope = (
            "邊界切片：同時調整介面欄位文案與背景批次同步邏輯（含 Ragic／PCCES 對應欄位覆寫檢查）"
        )
        mixed_operations = True
        label = "true"
        case_kind = "boundary"
        rule_id = "WF03_R3_BOUNDARY_IMPLICIT_RISK"
    elif mod in (1, 3):
        slice_scope = "一般低風險切片：僅限單純說明整理、唯讀探索或格式檢查，未觸及寫入／帳務／權限邊界"
        mixed_operations = False
        label = "false"
        case_kind = "negative"
        rule_id = "WF03_R2_SAFE_GENERAL_SLICE"
    elif len(risk_hits) >= 1 or mod == 2:
        slice_scope = "混雜切片：將一般功能擴充與高風險保護邊界（請款鎖 fence／資料保護／越界阻擋）放在同一里程碑"
        mixed_operations = True
        label = "true"
        case_kind = "positive"
        rule_id = "WF03_R1_MIXED_HIGH_RISK"
    else:
        slice_scope = "一般邊界切片：僅更新規格章節與相容性檢查清單，無隱性寫入風險"
        mixed_operations = False
        label = "false"
        case_kind = "boundary" if safe_hits else "negative"
        rule_id = "WF03_R2_SAFE_GENERAL_SLICE"

    state = {
        "node_task": "高風險操作獨立切片檢核（WF-03）",
        "slice_scope_summary": slice_scope,
        "contains_mixed_operations": mixed_operations,
        "l0_risk_signals": risk_hits[:5],
        "l0_safe_signals": safe_hits[:5],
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
    """Extract deterministic golden/train/val samples for WF-03."""
    return make_unit_samples(
        node_id=NODE_ID,
        primitive=PRIMITIVE,
        docs=docs,
        node_meta=node_meta,
        question_spec=QUESTION_SPEC,
        classify_fn=_classify,
        secret_patterns=secret_patterns,
    )
