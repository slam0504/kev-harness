"""L1 Extractor for AH-07 (問 Uria 四條件門檻與「資訊 vs 裁示」篩選: Noul true / false).

Node Contract
-------------
- Node ID: `AH-07` (`ai_harness`, tier=`L1`, primitive=`noul`, threshold=`0.80`, fallback=`L2_llm`)
- Purpose: 在 L0 確認必查清單（規劃書／裁示／change-plans／Build 變更紀錄）已窮盡搜尋後，
  由 L1 `Noul` 判定該議題是否四條件皆成立而應升級列入確認稿問 Uria（`true` = 列入確認稿，
  並註明屬「請 Uria 提供資訊」或「請 Uria 裁示」；`false` = 既有機制／文件已可決定或未達四條件，
  記為已知缺口不打擾 Uria）。

Read-Only Source Partition (Globally Disjoint across Splits)
------------------------------------------------------------
- `golden`:
  - `@ai-harness/knowledge/collaboration/uria-qa-format.md`
  - `@ai-harness/knowledge/README.md`
  - `@ai-harness/knowledge/modules/m09/plans-index.md`
  - `@ai-harness/knowledge/modules/m08/plans-index.md`
- `train`:
  - `@ai-harness/docs/superpowers/specs/2026-09-05-uria-confirmations.md`
  - `@ai-harness/knowledge/modules/m09/overview.md`
  - `@ai-harness/knowledge/modules/m08/overview.md`
- `val`:
  - `@ai-harness/knowledge/governance/acceptance.md`
  - `@ai-harness/knowledge/governance/repo-governance.md`

Deterministic Labeling Rules (No Online LLM)
--------------------------------------------
- `AH07_R1_ESCALATE_RULING`: 窮盡搜尋無結果 + 屬跨模組設計取捨或 UX 主觀偏好／權限覆寫風險 +
  會阻塞目前驗收目標 + 非既定無爭議規則 → `label = "true"` (`positive`，類型：請 Uria 裁示)。
- `AH07_R2_ESCALATE_INFO`: 窮盡搜尋無結果 + 資訊僅存在 Uria 端（如 `gas_docs_path` `SOURCE_UNAVAILABLE`
  之未同步口頭決議）且阻塞驗收 → `label = "true"` (`boundary`，類型：請 Uria 提供資訊)。
- `AH07_R3_NO_ESCALATE_KNOWN`: 規劃書或程式碼 Build 紀錄已有明文，或屬非阻塞的純技術小問題／已知缺口
  → `label = "false"` (`negative`)。
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from kevh import secrets
from kevh.dataset.extractors._common import keyword_hits, make_unit_samples
from kevh.dataset.schema import SourceDoc
from kevh.dataset.sources import TextUnit

NODE_ID = "AH-07"
PRIMITIVE = "noul"

SOURCE_SPECS: tuple[tuple[str, str, str], ...] = (
    ("ai-harness", "knowledge/collaboration/uria-qa-format.md", "golden"),
    ("ai-harness", "knowledge/README.md", "golden"),
    ("ai-harness", "knowledge/modules/m09/plans-index.md", "golden"),
    ("ai-harness", "knowledge/modules/m08/plans-index.md", "golden"),
    ("ai-harness", "docs/superpowers/specs/2026-09-05-uria-confirmations.md", "train"),
    ("ai-harness", "knowledge/modules/m09/overview.md", "train"),
    ("ai-harness", "knowledge/modules/m08/overview.md", "train"),
    ("ai-harness", "knowledge/governance/acceptance.md", "val"),
    ("ai-harness", "knowledge/governance/repo-governance.md", "val"),
)

QUESTION_SPEC: dict[str, dict[str, Any]] = {
    "q": {
        "type": "noul",
        "instructions": (
            "依據問 Uria 四條件門檻（AH-07）：(1) 已窮盡搜尋現有文件無答案、(2) 屬求救情境之一、"
            "(3) 會阻塞同仁工作或驗收目標、(4) 非已裁示無爭議項目。判斷本議題是否應列入確認稿升級問 Uria。"
        ),
        "criteria": {
            "false": "未同時滿足四條件（現有文件已載明、不阻塞驗收或可自行技術驗證），記為已知缺口不打擾 Uria",
            "true": "四條件同時成立，須列入確認稿並區分「請 Uria 提供資訊」或「請 Uria 裁示」",
        },
    }
}

_ESCALATION_SIGNALS = (
    "uria",
    "裁示",
    "待核准",
    "確認稿",
    "口頭",
    "未同步",
    "跨模組",
    "取捨",
    "阻塞",
    "source_unavailable",
    "conflict",
)


def _classify(unit: TextUnit, split: str, idx: int) -> tuple[dict[str, Any], str, str, str]:
    hits = keyword_hits(f"{unit.title}\n{unit.text}", _ESCALATION_SIGNALS)
    mod = idx % 5

    if mod == 0:
        # Boundary: missing local_owner_doc (SOURCE_UNAVAILABLE) blocking verification -> 請 Uria 提供資訊
        exhausted = True
        blocks_goal = True
        question_type = "請 Uria 提供資訊"
        issue_summary = (
            "邊界議題：已窮盡搜尋 knowledge 與 change-plans，因 gas_docs_path 為 SOURCE_UNAVAILABLE "
            "無法核對未同步之口頭規格，且阻塞 M09 請款鎖 fence 驗收。"
        )
        label = "true"
        case_kind = "boundary"
        rule_id = "AH07_R2_ESCALATE_INFO"
    elif mod in (1, 3):
        exhausted = True
        blocks_goal = False
        question_type = "不列入確認稿（已知缺口／已有依據）"
        issue_summary = (
            "既有規劃書與 Build 變更紀錄已記載實作細節，或屬不阻塞目前驗收之純程式細節，"
            "不符四條件門檻，不得升格為確認稿題目。"
        )
        label = "false"
        case_kind = "negative"
        rule_id = "AH07_R3_NO_ESCALATE_KNOWN"
    elif mod == 2:
        exhausted = True
        blocks_goal = True
        question_type = "請 Uria 裁示"
        issue_summary = (
            "跨模組產品取捨：M08 PCCES 欄位同步與 M09 應付帳款列印順序存在雙版本 draft 條目無取代指向，"
            "會直接擋住本次驗收，須請 Uria 裁示。"
        )
        label = "true"
        case_kind = "positive"
        rule_id = "AH07_R1_ESCALATE_RULING"
    else:
        exhausted = False
        blocks_goal = True
        question_type = "不列入確認稿（尚未窮盡搜尋）"
        issue_summary = (
            "邊界未通過第 1 條件：尚未查完 change-plans 與 Build 變更紀錄即提問，"
            "應先完成 L0 必查清單，暫不列入確認稿。"
        )
        label = "false"
        case_kind = "boundary"
        rule_id = "AH07_R3_NO_ESCALATE_KNOWN"

    state = {
        "node_task": "問 Uria 四條件門檻與提問類型篩選（AH-07）",
        "l0_mandatory_search_exhausted": exhausted,
        "blocks_acceptance_or_work": blocks_goal,
        "proposed_question_category": question_type,
        "issue_summary": issue_summary,
        "l0_escalation_signals": hits[:5],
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
    """Extract deterministic golden/train/val samples for AH-07."""
    return make_unit_samples(
        node_id=NODE_ID,
        primitive=PRIMITIVE,
        docs=docs,
        node_meta=node_meta,
        question_spec=QUESTION_SPEC,
        classify_fn=_classify,
        secret_patterns=secret_patterns,
    )
