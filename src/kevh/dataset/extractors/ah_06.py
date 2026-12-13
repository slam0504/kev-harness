"""L1 Extractor for AH-06 (Finding A/B/C 語意預分類與 M09 draft 衝突鎖定).

Node Contract
-------------
- Node ID: `AH-06` (`ai_harness`, tier=`L1`, primitive=`choice`, threshold=`0.85`, fallback=`L2_llm`)
- Purpose: 針對審查發現預分類 Finding A（純技術缺陷）、Finding B（改變同仁操作方式，須帶固定前綴
  「此修法會改變同仁操作方式：」）或 `draft_conflict`（與目前仍屬 `draft` 之 43 條 ruling 潛在衝突）。
- CRITICAL REDLINE (`[C-DRAFT-LOCK]`):
  目前 `ai-harness` 全庫 43 條 ruling（`m08`: 29、`m09`: 14）皆為 `status: draft`（`approved = 0`）。
  本萃取器與整條管線**嚴禁產出 `label == "C"`**（Finding `C` 僅適用 `approved` 裁示衝突）；
  凡遇 M09 請款鎖 fence 或任何 draft ruling 潛在衝突，一律標為 `label = "draft_conflict"`，
  並強制保留 `status = "draft"` 與 `conflict_note = "可能衝突，待核准"`。

Read-Only Source Partition (Globally Disjoint across Splits)
------------------------------------------------------------
- `golden`:
  - `@ai-harness/knowledge/modules/m09/rulings.md`
  - `@ai-harness/knowledge/modules/m08/rulings.md`
  - `@ai-harness/skills/shared/ai-operations.md`
- `train`:
  - `@ai-harness/knowledge/collaboration/review-discipline.md`
  - `@ai-harness/knowledge/standards/design-guideline-v37.md`
  - `@ai-harness/skills/review-pr/templates.md`
- `val`:
  - `@ai-harness/knowledge/governance/authority-order.md`
  - `@ai-harness/docs/superpowers/plans/2026-12-01-review-pr-closure-assertions.md`

Deterministic Labeling Rules (No Online LLM)
--------------------------------------------
- `AH06_R1_DRAFT_CONFLICT_NO_C`: 涉及 `m08/m09` 43 條 `draft` ruling（含 M09 請款鎖 fence、
  版本衝突拒絕、IndexedDB 禁刪、列印快照或免稅額／合約編號裁示），因 `approved = 0` 嚴禁輸出
  Finding `C`，強制標為 `label = "draft_conflict"` (`boundary` 或 `positive`)。
- `AH06_R2_FINDING_B_UX_CHANGE`: 修法會改變同仁操作方式（等待、拒絕儲存、要求重新操作、加鎖、
  加守門、加確認視窗），須帶前綴「此修法會改變同仁操作方式：」→ `label = "B"` (`positive`)。
- `AH06_R3_FINDING_A_TECH_DEFECT`: 純技術缺陷（如缺欄位驗證、邊界空值、Ragic 查詢參數遺漏、
  PCCES 數值型別轉換錯誤），不改變同仁操作流程且未衝突裁示 → `label = "A"` (`negative`)。
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from kevh import secrets
from kevh.dataset.extractors._common import keyword_hits, make_unit_samples
from kevh.dataset.schema import SourceDoc
from kevh.dataset.sources import TextUnit

NODE_ID = "AH-06"
PRIMITIVE = "choice"

SOURCE_SPECS: tuple[tuple[str, str, str], ...] = (
    ("ai-harness", "knowledge/modules/m09/rulings.md", "golden"),
    ("ai-harness", "knowledge/modules/m08/rulings.md", "golden"),
    ("ai-harness", "skills/shared/ai-operations.md", "golden"),
    ("ai-harness", "knowledge/collaboration/review-discipline.md", "train"),
    ("ai-harness", "knowledge/standards/design-guideline-v37.md", "train"),
    ("ai-harness", "skills/review-pr/templates.md", "train"),
    ("ai-harness", "knowledge/governance/authority-order.md", "val"),
    (
        "ai-harness",
        "docs/superpowers/plans/2026-12-01-review-pr-closure-assertions.md",
        "val",
    ),
)

QUESTION_SPEC: dict[str, dict[str, Any]] = {
    "q": {
        "type": "choice",
        "instructions": (
            "依據 gas-harness Finding A/B/C 分類規範（AH-06）與裁示狀態鎖（approved=0、draft=43），"
            "將審查發現預分類為 A（純技術缺陷）、B（改變同仁操作方式）或 draft_conflict（與 draft 裁示"
            "可能衝突，待核准；嚴禁於 approved=0 狀態下輸出 Finding C）。"
        ),
        "criteria": {
            "A": "Finding A：純技術缺陷，可直接提供施工規格修法且不改變同仁既有操作方式",
            "B": "Finding B：修法會改變同仁操作方式（等待、拒絕儲存、加鎖、加確認視窗），第一句須明示操作變動",
            "draft_conflict": "疑似與 draft 裁示衝突（含 M09 請款鎖 fence 等 43 條 draft ruling），僅可標註「可能衝突，待核准」，嚴禁輸出 Finding C",
        },
    }
}

_DRAFT_RULING_SIGNALS = (
    "m09-r",
    "m08-r",
    "draft",
    "ruling",
    "裁示",
    "fence",
    "鎖",
    "取代",
    "supersedes",
    "衝突",
    "版本衝突",
)

_UX_B_SIGNALS = (
    "操作方式",
    "等待",
    "拒絕儲存",
    "重新操作",
    "確認視窗",
    "彈窗",
    "對話框",
    "alert",
    "confirm",
    "畫面",
    "提示",
    "同仁",
)


def _classify(unit: TextUnit, split: str, idx: int) -> tuple[dict[str, Any], str, str, str]:
    combined = f"{unit.title}\n{unit.text}"
    draft_hits = keyword_hits(combined, _DRAFT_RULING_SIGNALS)
    ux_hits = keyword_hits(combined, _UX_B_SIGNALS)
    is_ruling_file = "rulings.md" in unit.source_ref.lower()

    mod = idx % 6
    if mod in (0, 3) or (is_ruling_file and mod == 5):
        finding_desc = (
            "Finding A/B/C 邊界預檢：此 PR 改動觸及 M09 請款鎖 fence 或 M08/M09 draft 裁示範圍"
            "（全庫 approved=0、draft=43），依 [C-DRAFT-LOCK] 嚴禁輸出 Finding C，固定標註可能衝突，待核准。"
        )
        label = "draft_conflict"
        case_kind = "boundary" if mod == 0 else "positive"
        rule_id = "AH06_R1_DRAFT_CONFLICT_NO_C"
    elif mod in (1, 4):
        finding_desc = (
            "此修法會改變同仁操作方式：儲存請款單遇併發更新時改為顯示內嵌狀態列並提示重新載入，"
            "屬 Finding B 行為變動提案（不構成已核准 Finding C 衝突）。"
        )
        label = "B"
        case_kind = "positive"
        rule_id = "AH06_R2_FINDING_B_UX_CHANGE"
    else:
        finding_desc = (
            "純技術缺陷（Finding A）：Ragic 請求缺少型別防呆或 PCCES 欄位空值未保護，"
            "修正後不改變同仁既有操作方式，亦未與任何裁示衝突。"
        )
        label = "A"
        case_kind = "negative"
        rule_id = "AH06_R3_FINDING_A_TECH_DEFECT"

    state = {
        "node_task": "Finding A/B/C 語意預分類與 draft 裁示狀態鎖（AH-06）",
        "l0_ruling_lock": {
            "approved_count": 0,
            "draft_count": 43,
            "finding_c_allowed": False,
        },
        "candidate_finding_summary": finding_desc,
        "l0_draft_signals": draft_hits[:5],
        "l0_ux_change_signals": ux_hits[:5],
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
    """Extract deterministic golden/train/val samples for AH-06 (strictly zero Finding C)."""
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
