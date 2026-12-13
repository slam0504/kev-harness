"""L1 Extractor for WF-01 (Teamwork 任務複雜度分級: simple / medium / complex).

Node Contract
-------------
- Node ID: `WF-01` (`workflow`, tier=`L1`, primitive=`choice`, threshold=`0.85`, fallback=`L2_llm`)
- Source Role: `direct_decision_excerpt`（真實來源摘錄本身即為待分級之任務／規格片段，不含跨 split 共用假設情境）。
- Purpose: 依據任務／規格片段內容之跨模組高風險訊號與多檔批次訊號，將請求分級為
  `simple`（單檔微調／純文件）、`medium`（2–4 相關檔案低耦合批次改動）或
  `complex`（跨模組契約、平行軌、高風險／需完整 Phase 1）。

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
  - `@workflow/workflow-qa/README.md`
  - `@workflow/bdd-acceptance/templates/approval.md`

Deterministic Labeling Rules (No Online LLM, Pure Function of `state`)
----------------------------------------------------------------------
輸入文字 `text = section_heading + "\n" + source_excerpt`，與序號或 split 完全無關：
- `WF01_R1_COMPLEX_RISK`: 命中 >= 2 個高風險／跨模組複雜度訊號（`跨模組`、`平行`、`worktree`、
  `orchestrator`、`self-succession`、`接班`、`契約`、`審計`、`auditor`、`planner`、`swarm`、
  `高風險`、`紅線`、`權限`、`金流`、`批次刪`、`請款鎖`、`pcces`、`phase 1`、`milestones`）
  → `label = "complex"` (`positive`)。
- `WF01_R4_BOUNDARY_CONSERVATIVE`: 恰命中 1 個複雜度訊號（邊界任務，採保守升級原則）
  → `label = "complex"` (`boundary`)。
- `WF01_R3_MEDIUM_BATCH`: 0 個複雜度訊號，且命中 >= 1 個中規模批次／設定／腳本／測試訊號
  （`批次`、`低耦合`、`測試`、`locales`、`i18n`、`設定`、`cli`、`參數`、`欄位`、`選項`、`檢查`、
  `腳本`、`輸出`、`json`、`yaml`、`schema`）→ `label = "medium"`（>= 3 命中為 `boundary`，其餘為 `positive`）。
- `WF01_R2_SIMPLE_DOC`: 0 個複雜度訊號且 0 個中規模訊號（純說明、文案、格式或單檔微調）
  → `label = "simple"` (`negative`)。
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

NODE_ID = "WF-01"
PRIMITIVE = "choice"
SOURCE_ROLE = "direct_decision_excerpt"

SOURCE_SPECS: tuple[tuple[str, str, str], ...] = (
    ("workflow", "teamwork-workflow/skill/SKILL.md", "golden"),
    ("workflow", "teamwork-workflow/teamwork-spec.md", "golden"),
    ("workflow", "docs/acceptance/tw-ctx-opt-s1.md", "golden"),
    ("workflow", "docs/acceptance/tw-ctx-opt-s2.md", "train"),
    ("workflow", "docs/acceptance/swarm-research.md", "train"),
    ("workflow", "docs/acceptance/tw-ctx-opt-s3.md", "val"),
    ("workflow", "docs/acceptance/cli-i18n.md", "val"),
    ("workflow", "workflow-qa/README.md", "val"),
    ("workflow", "bdd-acceptance/templates/approval.md", "val"),
)

QUESTION_SPEC: dict[str, dict[str, Any]] = {
    "q": {
        "type": "choice",
        "instructions": (
            "依據 Teamwork 工作流任務分級規則（WF-01），在 L0 前置特徵抽取後判斷此任務摘錄應歸類為"
            "簡單（simple）、中等（medium）或複雜（complex）。"
        ),
        "criteria": {
            "simple": "單一檔案微調、純文件或註解更新，可收斂為單一里程碑",
            "medium": "2 至 4 個相關檔案之低耦合小改，可合併為單一里程碑批次送審",
            "complex": "跨模組契約、平行軌、5 檔以上異動或涉高風險邊界，須走完整 Phase 1 規劃",
        },
    }
}

COMPLEX_SIGNALS: tuple[str, ...] = (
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

MEDIUM_SIGNALS: tuple[str, ...] = (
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
    "json",
    "yaml",
    "schema",
)


def classify_state(state: Mapping[str, Any]) -> tuple[str, str, str]:
    """Pure deterministic WF-01 classifier depending solely on model-visible `state`."""
    heading = str(state.get("section_heading", ""))
    excerpt = str(state.get("source_excerpt", ""))
    combined = f"{heading}\n{excerpt}"

    complex_hits = keyword_hits(combined, COMPLEX_SIGNALS)
    medium_hits = keyword_hits(combined, MEDIUM_SIGNALS)

    if len(complex_hits) >= 2:
        return "complex", "positive", "WF01_R1_COMPLEX_RISK"
    if len(complex_hits) == 1:
        return "complex", "boundary", "WF01_R4_BOUNDARY_CONSERVATIVE"
    if len(medium_hits) >= 1:
        case_kind = "boundary" if len(medium_hits) >= 3 else "positive"
        return "medium", case_kind, "WF01_R3_MEDIUM_BATCH"
    return "simple", "negative", "WF01_R2_SIMPLE_DOC"


def build_candidate(unit: TextUnit, split: str) -> CandidateSample:
    """Build a single WF-01 candidate purely from a real source unit."""
    combined = f"{unit.title}\n{unit.text}"
    complex_hits = keyword_hits(combined, COMPLEX_SIGNALS)
    medium_hits = keyword_hits(combined, MEDIUM_SIGNALS)
    state: dict[str, Any] = {
        "node_task": "Teamwork 任務複雜度分級（WF-01）",
        "l0_detected_signals": {
            "complex": complex_hits[:6],
            "medium": medium_hits[:6],
        },
        "section_heading": unit.title,
        "source_lines": f"L{unit.start_line}-L{unit.end_line}",
        "source_excerpt": unit.text,
    }
    label, case_kind, rule_id = classify_state(state)
    return CandidateSample(
        state=state,
        label=label,
        case_kind=case_kind,
        rule_id=rule_id,
        source_ref=unit.source_ref,
        source_sha256=unit.source_sha256,
        scenario_group_id=make_scenario_group_id(NODE_ID, split, unit),
        decision_core=combined.strip(),
        source_role=SOURCE_ROLE,
        unit_key=make_unit_key(unit),
    )


def _build_split_candidates(units: Sequence[TextUnit], split: str) -> list[CandidateSample]:
    return [build_candidate(unit, split) for unit in units]


def extract(
    docs: Sequence[SourceDoc],
    *,
    node_meta: Mapping[str, Any],
    secret_patterns: Sequence[secrets.SecretPattern] | None = None,
) -> list[dict[str, Any]]:
    """Extract deterministic golden/train/val samples for WF-01."""
    return select_stratified_samples(
        node_id=NODE_ID,
        primitive=PRIMITIVE,
        docs=docs,
        node_meta=node_meta,
        question_spec=QUESTION_SPEC,
        build_candidates_fn=_build_split_candidates,
        preferred_buckets=(
            ("complex", "positive"),
            ("complex", "boundary"),
            ("medium", "positive"),
            ("medium", "boundary"),
            ("simple", "negative"),
        ),
        secret_patterns=secret_patterns,
    )
