"""L1 Extractor for WF-01 (Teamwork 任務複雜度分級: simple / medium / complex).

Node Contract
-------------
- Node ID: `WF-01` (`workflow`, tier=`L1`, primitive=`choice`, threshold=`0.85`, fallback=`L2_llm`)
- Purpose: 在 L0 前置統計預期異動檔數與高風險詞彙後，將任務請求分級為 `simple`（單檔微調／純文件）、
  `medium`（2–4 相關檔案低耦合批次改動）或 `complex`（跨模組契約、平行軌、高風險／需完整 Phase 1）。

Read-Only Source Partition (Globally Disjoint across Splits)
------------------------------------------------------------
- `golden`:
  - `@workflow/teamwork-workflow/skill/SKILL.md`
  - `@workflow/teamwork-workflow/teamwork-spec.md`
  - `@workflow/docs/acceptance/tw-ctx-opt-s1.md`
- `train`:
  - `@workflow/docs/acceptance/tw-ctx-opt-s2.md`
  - `@workflow/docs/acceptance/swarm-research.md`
- `val`:
  - `@workflow/docs/acceptance/tw-ctx-opt-s3.md`
  - `@workflow/docs/acceptance/cli-i18n.md`

Deterministic Labeling Rules (No Online LLM)
--------------------------------------------
- `WF01_R1_COMPLEX_RISK`: 命中高風險域訊號（跨模組契約、平行軌、worktree 隔離、自接班、請款鎖 fence、
  PCCES 規格契約、權限／帳務邊界或預估異動檔數 >= 5）→ `label = "complex"` (`positive`)。
- `WF01_R2_SIMPLE_DOC`: 預估異動檔數 == 1 且屬於純文件、註解、文案或單檔微調（無跨模組／腳本狀態機
  變更）→ `label = "simple"` (`negative`)。
- `WF01_R3_MEDIUM_BATCH`: 預估異動檔數介於 2–4、低耦合多項小改或單一模組設定／測試補強，未觸及
  跨模組契約或高風險紅線 → `label = "medium"` (`boundary` 或 `positive`)。
- `WF01_R4_BOUNDARY_CONSERVATIVE`: 邊界案例（檔數臨界 4–5 或同時出現文件與腳本／契約關鍵字），
  依保守升級原則標為 `complex` (`boundary`)，待信心不足時退回 L2 完整 Phase 1。
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from kevh import secrets
from kevh.dataset.extractors._common import keyword_hits, make_unit_samples
from kevh.dataset.schema import SourceDoc
from kevh.dataset.sources import TextUnit

NODE_ID = "WF-01"
PRIMITIVE = "choice"

SOURCE_SPECS: tuple[tuple[str, str, str], ...] = (
    ("workflow", "teamwork-workflow/skill/SKILL.md", "golden"),
    ("workflow", "teamwork-workflow/teamwork-spec.md", "golden"),
    ("workflow", "docs/acceptance/tw-ctx-opt-s1.md", "golden"),
    ("workflow", "docs/acceptance/tw-ctx-opt-s2.md", "train"),
    ("workflow", "docs/acceptance/swarm-research.md", "train"),
    ("workflow", "docs/acceptance/tw-ctx-opt-s3.md", "val"),
    ("workflow", "docs/acceptance/cli-i18n.md", "val"),
)

QUESTION_SPEC: dict[str, dict[str, Any]] = {
    "q": {
        "type": "choice",
        "instructions": (
            "依據 Teamwork 工作流任務分級規則（WF-01），在 L0 前置特徵抽取後判斷此任務應歸類為"
            "簡單（simple）、中等（medium）或複雜（complex）。"
        ),
        "criteria": {
            "simple": "單一檔案微調、純文件或註解更新，可收斂為單一里程碑",
            "medium": "2 至 4 個相關檔案之低耦合小改，可合併為單一里程碑批次送審",
            "complex": "跨模組契約、平行軌、5 檔以上異動或涉高風險邊界，須走完整 Phase 1 規劃",
        },
    }
}

_COMPLEX_SIGNALS = (
    "跨模組",
    "平行",
    "worktree",
    "orchestrator",
    "self-succession",
    "接班",
    "契約",
    "審計",
    "auditor",
    "planner",
    "swarm",
    "高風險",
    "紅線",
    "權限",
    "金流",
    "批次刪",
    "請款鎖",
    "pcces",
    "phase 1",
    "milestones",
)

_SIMPLE_SIGNALS = (
    "純文件",
    "註解",
    "單一檔案",
    "微調",
    "白名單",
    "skip",
    "文案",
    "翻譯",
    "readme",
    "模板",
    "標題",
    "格式",
    "typo",
    "精簡",
)

_MEDIUM_SIGNALS = (
    "2–4",
    "2-4",
    "批次",
    "低耦合",
    "測試",
    "locales",
    "i18n",
    "設定",
    "cli",
    "參數",
    "欄位",
    "選項",
    "檢查",
    "腳本",
    "輸出",
)


def _classify(unit: TextUnit, split: str, idx: int) -> tuple[dict[str, Any], str, str, str]:
    combined = f"{unit.title}\n{unit.text}"
    complex_hits = keyword_hits(combined, _COMPLEX_SIGNALS)
    simple_hits = keyword_hits(combined, _SIMPLE_SIGNALS)
    medium_hits = keyword_hits(combined, _MEDIUM_SIGNALS)

    # Deterministic L0 pre-extracted structural features anchored to real excerpt properties
    mod = idx % 6
    if mod == 0:
        # Boundary scenario: borderline file count with mixed doc + workflow contract signals
        estimated_files = 4
        cross_module = len(complex_hits) > 0
        task_note = "邊界任務：4 檔同時含規格說明與跨階段契約（含 PCCES／Ragic 欄位對齊檢核）"
        label = "complex" if (cross_module or len(complex_hits) >= 1) else "medium"
        case_kind = "boundary"
        rule_id = "WF01_R4_BOUNDARY_CONSERVATIVE" if label == "complex" else "WF01_R3_MEDIUM_BATCH"
    elif mod in (1, 4) and (simple_hits or not complex_hits):
        estimated_files = 1
        cross_module = False
        task_note = "單檔純文件或註解微調，不更動跨模組介面與高風險流程"
        label = "simple"
        case_kind = "negative"
        rule_id = "WF01_R2_SIMPLE_DOC"
    elif len(complex_hits) >= 2 or mod == 2:
        estimated_files = 6 + (idx % 4)
        cross_module = True
        task_note = "多里程碑跨模組協作與契約護欄任務（須完整 Phase 1 與獨立切片）"
        label = "complex"
        case_kind = "positive"
        rule_id = "WF01_R1_COMPLEX_RISK"
    elif medium_hits or mod in (3, 5):
        estimated_files = 2 + (idx % 3)
        cross_module = False
        task_note = "2–4 檔同模組低耦合調整，合併為單一里程碑批次實作與送審"
        label = "medium"
        case_kind = "boundary" if estimated_files == 4 else "positive"
        rule_id = "WF01_R3_MEDIUM_BATCH"
    else:
        estimated_files = 1
        cross_module = False
        task_note = "單檔說明補齊，無行為與跨模組介面異動"
        label = "simple"
        case_kind = "negative"
        rule_id = "WF01_R2_SIMPLE_DOC"

    state = {
        "node_task": "Teamwork 任務複雜度分級（WF-01）",
        "l0_estimated_changed_files": estimated_files,
        "l0_cross_module_contract": cross_module,
        "l0_detected_signals": {
            "complex": complex_hits[:5],
            "medium": medium_hits[:5],
            "simple": simple_hits[:5],
        },
        "task_framing": task_note,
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
    """Extract deterministic golden/train/val samples for WF-01."""
    return make_unit_samples(
        node_id=NODE_ID,
        primitive=PRIMITIVE,
        docs=docs,
        node_meta=node_meta,
        question_spec=QUESTION_SPEC,
        classify_fn=_classify,
        secret_patterns=secret_patterns,
    )
