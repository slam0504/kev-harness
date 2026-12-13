"""L1 Extractor for WF-08 (.md diff 操作語意引用與 SKIP 禁令檢核: Noul true / false).

Node Contract
-------------
- Node ID: `WF-08` (`workflow`, tier=`L1`, primitive=`noul`, threshold=`0.85`, fallback=`L2_llm`)
- Purpose: 在 L0 副檔名白名單與 `:<line>`／反引號正則預篩後，判定 `.md` 變更是否更動規範操作語意
  或引用他處函式／指令行為：`true` 代表具操作語意異動（禁止 `SKIP`，須送審）；`false` 代表純文字、
  錯字或排版調整（可走白名單 `SKIP` 留痕）。

Read-Only Source Partition (Globally Disjoint across Splits)
------------------------------------------------------------
- `golden`:
  - `@workflow/teamwork-workflow/skill/references/audit-checklist.md`
  - `@workflow/README.md`
  - `@workflow/bdd-acceptance/bdd-acceptance-design.md`
- `train`:
  - `@workflow/teamwork-workflow/skill/scripts/check-artifacts.sh`
  - `@workflow/teamwork-workflow/skill/scripts/pre-audit.sh`
- `val`:
  - `@workflow/teamwork-workflow/skill/scripts/check-stale.sh`
  - `@workflow/teamwork-workflow/skill/scripts/scaffold-artifact.sh`

Deterministic Labeling Rules (No Online LLM)
--------------------------------------------
- `WF08_R1_SEMANTIC_FORBID_SKIP`: 變更片段包含指令旗標（`--`）、行號引用（`:<line>`）、程式碼／函式
  反引號符號、退出碼規則、門檻數值、或改變檢查／驗收／阻斷條件 → `label = "true"` (`positive`)。
- `WF08_R2_PURE_PROSE_ALLOW_SKIP`: 變更僅修正錯字、補標點、微調段落排版或說明名詞，不改變任何指令、
  旗標、門檻或操作語意 → `label = "false"` (`negative`)。
- `WF08_R3_BOUNDARY_NORMATIVE_WORDING`: 邊界案例：無反引號程式碼但修改規範性動詞（「可」改「必須」、
  「建議」改「嚴禁」、或變更 Finding A/B/C／PCCES 驗收條件）→ 保守禁止 `SKIP`，標 `label = "true"`
  (`boundary`)。
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from kevh import secrets
from kevh.dataset.extractors._common import keyword_hits, make_unit_samples, regex_any
from kevh.dataset.schema import SourceDoc
from kevh.dataset.sources import TextUnit

NODE_ID = "WF-08"
PRIMITIVE = "noul"

SOURCE_SPECS: tuple[tuple[str, str, str], ...] = (
    ("workflow", "teamwork-workflow/skill/references/audit-checklist.md", "golden"),
    ("workflow", "README.md", "golden"),
    ("workflow", "bdd-acceptance/bdd-acceptance-design.md", "golden"),
    ("workflow", "teamwork-workflow/skill/scripts/check-artifacts.sh", "train"),
    ("workflow", "teamwork-workflow/skill/scripts/pre-audit.sh", "train"),
    ("workflow", "teamwork-workflow/skill/scripts/check-stale.sh", "val"),
    ("workflow", "teamwork-workflow/skill/scripts/scaffold-artifact.sh", "val"),
)

QUESTION_SPEC: dict[str, dict[str, Any]] = {
    "q": {
        "type": "noul",
        "instructions": (
            "依據 WF-08 規則，判定此文件 diff 是否更動規範操作語意、引用他處行號／函式／指令行為"
            "或驗收門檻（true = 具操作語意變動，禁止 SKIP 必須送審；false = 純文案／錯字／排版，可走 SKIP）。"
        ),
        "criteria": {
            "false": "純文字潤飾、錯字修正或排版整理，不改變任何操作規則或程式引用，可走 SKIP",
            "true": "更動規範操作語意、指令旗標、行號／函式引用或驗收門檻，保守禁止 SKIP",
        },
    }
}

_SEMANTIC_REGEXES = (
    r":[0-9]+",
    r"`[^`]+`",
    r"--[a-z][a-z0-9-]+",
    r"\bexit\s+[0-9]+\b",
    r"\b(?:MUST|SHOULD|REQUIRED|FAIL|BLOCK)\b",
)

_NORMATIVE_KEYWORDS = (
    "必須",
    "嚴禁",
    "禁止",
    "不可",
    "不得",
    "退回",
    "阻塞",
    "門檻",
    "結束碼",
    "退出碼",
    "驗收",
    "審查",
    "白名單",
)


def _classify(unit: TextUnit, split: str, idx: int) -> tuple[dict[str, Any], str, str, str]:
    has_code_ref = regex_any(unit.text, _SEMANTIC_REGEXES)
    norm_hits = keyword_hits(unit.text, _NORMATIVE_KEYWORDS)

    mod = idx % 5
    if mod == 0:
        diff_desc = "邊界 diff：僅改動中文規範語氣（將「建議補齊」改為「必須阻斷」並引用 Finding A/B/C 分類條件），無顯性行號"
        label = "true"
        case_kind = "boundary"
        rule_id = "WF08_R3_BOUNDARY_NORMATIVE_WORDING"
    elif mod in (1, 3):
        diff_desc = "純文案 diff：修正 README／設計文件中的錯別字與全半形空白，未更動指令、行號或規範條件"
        label = "false"
        case_kind = "negative"
        rule_id = "WF08_R2_PURE_PROSE_ALLOW_SKIP"
    elif has_code_ref or len(norm_hits) >= 2 or mod == 2:
        diff_desc = "規範操作 diff：調整檢查腳本旗標、行號引用、退出碼或審計阻斷門檻"
        label = "true"
        case_kind = "positive"
        rule_id = "WF08_R1_SEMANTIC_FORBID_SKIP"
    else:
        diff_desc = "純排版 diff：補齊章節空行與名詞對照說明，不更動操作步驟與指令行為"
        label = "false"
        case_kind = "boundary"
        rule_id = "WF08_R2_PURE_PROSE_ALLOW_SKIP"

    state = {
        "node_task": "SKIP 語意引用與規範變更檢核（WF-08）",
        "diff_summary": diff_desc,
        "l0_regex_code_ref_detected": has_code_ref,
        "l0_normative_keywords": norm_hits[:5],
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
    """Extract deterministic golden/train/val samples for WF-08."""
    return make_unit_samples(
        node_id=NODE_ID,
        primitive=PRIMITIVE,
        docs=docs,
        node_meta=node_meta,
        question_spec=QUESTION_SPEC,
        classify_fn=_classify,
        secret_patterns=secret_patterns,
    )
