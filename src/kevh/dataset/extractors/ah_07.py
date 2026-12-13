"""L1 Extractor for AH-07 (問 Uria 四條件門檻與「資訊 vs 裁示」篩選: Noul true / false).

Node Contract
-------------
- Node ID: `AH-07` (`ai_harness`, tier=`L1`, primitive=`noul`, threshold=`0.80`, fallback=`L2_llm`)
- Source Role: `direct_decision_excerpt`（真實來源摘錄本身即為待篩選之議題／治理段落，不含跨 split 共用假設情境）。
- Purpose: 在 L0 確認必查清單已窮盡搜尋後，由 L1 `Noul` 判定該議題是否滿足升級條件而應列入確認稿問 Uria
  （`true` = 存未決裁示／未同步資訊而應列入確認稿；`false` = 既有文件已載明或無未決爭議，不打擾 Uria）。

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
  - `@ai-harness/docs/superpowers/backlog.md`
- `val`:
  - `@ai-harness/knowledge/governance/acceptance.md`
  - `@ai-harness/knowledge/governance/repo-governance.md`
  - `@ai-harness/docs/superpowers/specs/2026-09-04-gas-harness-design.md`

Deterministic Labeling Rules (No Online LLM, Pure Function of `state`)
----------------------------------------------------------------------
輸入文字 `text = section_heading + "\n" + source_excerpt`，與序號或 split 完全無關：
- `AH07_R1_ESCALATE_RULING`: 同時命中 >= 1 個未決／提問升級訊號（`待裁示`、`待核准`、`待確認`、`確認稿`、
  `請 uria`、`問 uria`、`口頭`、`未同步`、`未定案`、`爭議`、`取捨`、`衝突`、`並列`、`尚未確認`、
  `source_unavailable`、`待決定`、`缺口`、`uria`）與 >= 1 個阻塞／風險影響訊號（`阻塞`、`阻擋`、`卡住`、
  `驗收`、`不可`、`禁止`、`必須`、`高風險`、`跨模組`、`權限`、`覆寫`、`鎖`、`請款`、`失敗`、`錯誤`）
  → `label = "true"` (`positive`)。
- `AH07_R2_ESCALATE_INFO`: 命中 >= 1 個未決／提問升級訊號，但無顯性阻塞詞（邊界資訊確認案件）
  → `label = "true"` (`boundary`)。
- `AH07_R3_NO_ESCALATE_KNOWN`: 0 個未決／提問升級訊號（既有規則、總覽或已定案紀錄，不應打擾 Uria）
  → `label = "false"`（若同時含嚴格門檻／阻塞詞屬已定案邊界標 `boundary`，其餘標 `negative`）。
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

NODE_ID = "AH-07"
PRIMITIVE = "noul"
SOURCE_ROLE = "direct_decision_excerpt"

SOURCE_SPECS: tuple[tuple[str, str, str], ...] = (
    ("ai-harness", "knowledge/collaboration/uria-qa-format.md", "golden"),
    ("ai-harness", "knowledge/README.md", "golden"),
    ("ai-harness", "knowledge/modules/m09/plans-index.md", "golden"),
    ("ai-harness", "knowledge/modules/m08/plans-index.md", "golden"),
    ("ai-harness", "docs/superpowers/specs/2026-09-05-uria-confirmations.md", "train"),
    ("ai-harness", "knowledge/modules/m09/overview.md", "train"),
    ("ai-harness", "knowledge/modules/m08/overview.md", "train"),
    ("ai-harness", "docs/superpowers/backlog.md", "train"),
    ("ai-harness", "knowledge/governance/acceptance.md", "val"),
    ("ai-harness", "knowledge/governance/repo-governance.md", "val"),
    ("ai-harness", "docs/superpowers/specs/2026-09-04-gas-harness-design.md", "val"),
)

QUESTION_SPEC: dict[str, dict[str, Any]] = {
    "q": {
        "type": "noul",
        "instructions": (
            "依據問 Uria 四條件門檻（AH-07）：(1) 已窮盡搜尋現有文件無答案、(2) 屬求救情境之一、"
            "(3) 會阻塞同仁工作或驗收目標、(4) 非已裁示無爭議項目。判斷本議題摘錄是否應列入確認稿升級問 Uria。"
        ),
        "criteria": {
            "false": "未同時滿足四條件（現有文件已載明、不阻塞驗收或可自行技術驗證），記為已知缺口不打擾 Uria",
            "true": "四條件同時成立，須列入確認稿並區分「請 Uria 提供資訊」或「請 Uria 裁示」",
        },
    }
}

ESCALATION_SIGNALS: tuple[str, ...] = (
    "待裁示",
    "待核准",
    "待確認",
    "確認稿",
    "請 uria",
    "問 uria",
    "口頭",
    "未同步",
    "未定案",
    "爭議",
    "取捨",
    "衝突",
    "並列",
    "尚未確認",
    "source_unavailable",
    "待決定",
    "缺口",
    "uria",
)

BLOCKING_SIGNALS: tuple[str, ...] = (
    "阻塞",
    "阻擋",
    "卡住",
    "驗收",
    "不可",
    "禁止",
    "必須",
    "高風險",
    "跨模組",
    "權限",
    "覆寫",
    "鎖",
    "請款",
    "失敗",
    "錯誤",
)


def classify_state(state: Mapping[str, Any]) -> tuple[str, str, str]:
    """Pure deterministic AH-07 classifier depending solely on model-visible `state`."""
    heading = str(state.get("section_heading", ""))
    excerpt = str(state.get("source_excerpt", ""))
    combined = f"{heading}\n{excerpt}"

    esc_hits = keyword_hits(combined, ESCALATION_SIGNALS)
    blk_hits = keyword_hits(combined, BLOCKING_SIGNALS)

    if esc_hits and blk_hits:
        return "true", "positive", "AH07_R1_ESCALATE_RULING"
    if esc_hits:
        return "true", "boundary", "AH07_R2_ESCALATE_INFO"
    case_kind = "boundary" if blk_hits else "negative"
    return "false", case_kind, "AH07_R3_NO_ESCALATE_KNOWN"


def build_candidate(unit: TextUnit, split: str) -> CandidateSample:
    """Build a single AH-07 candidate purely from a real source unit."""
    combined = f"{unit.title}\n{unit.text}"
    esc_hits = keyword_hits(combined, ESCALATION_SIGNALS)
    blk_hits = keyword_hits(combined, BLOCKING_SIGNALS)
    state: dict[str, Any] = {
        "node_task": "問 Uria 四條件門檻與提問類型篩選（AH-07）",
        "l0_escalation_signals": esc_hits[:6],
        "l0_blocking_signals": blk_hits[:6],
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
    """Extract deterministic golden/train/val samples for AH-07."""
    return select_stratified_samples(
        node_id=NODE_ID,
        primitive=PRIMITIVE,
        docs=docs,
        node_meta=node_meta,
        question_spec=QUESTION_SPEC,
        build_candidates_fn=_build_split_candidates,
        preferred_buckets=(
            ("true", "positive"),
            ("true", "boundary"),
            ("false", "negative"),
            ("false", "boundary"),
        ),
        secret_patterns=secret_patterns,
    )
