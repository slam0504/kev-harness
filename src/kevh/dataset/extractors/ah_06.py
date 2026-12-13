"""L1 Extractor for AH-06 (審查發現語意預分類與 M09 draft 衝突鎖定).

Node Contract
-------------
- Node ID: `AH-06` (`ai_harness`, tier=`L1`, primitive=`choice`, threshold=`0.85`, fallback=`L2_llm`)
- Source Role: `direct_decision_excerpt`（真實來源摘錄經排除含字面答案類別之條目後即為待分類之審查發現／規範片段，
  不含跨 split 共用模板，亦嚴禁在 `state` 中洩漏 `Finding A/B/C` 或 `A/B/C 類` 等字面標籤）。
- Purpose: 針對審查發現預分類為 `A`（純技術缺陷）、`B`（改變同仁操作方式）或 `draft_conflict`
  （涉及目前仍屬 `draft` 之 43 條 ruling 潛在衝突）。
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
  - `@ai-harness/docs/superpowers/plans/2026-10-06-pr17-review-skill-improvement-proposal-v2.md`
- `val`:
  - `@ai-harness/knowledge/governance/authority-order.md`
  - `@ai-harness/docs/superpowers/plans/2026-12-01-review-pr-closure-assertions.md`
  - `@ai-harness/docs/superpowers/plans/2026-10-06-pr17-bdd-tdd-gap-handoff.md`

Deterministic Labeling Rules (No Online LLM, Pure Function of `state`)
----------------------------------------------------------------------
先排除含有字面答案洩漏字樣（`Finding A/B/C`、`A/B/C 類`、`分類 A/B/C`、`review_impact: C` 等）
以及純表格索引說明／純出處引文（無實際技術或操作變動內容之段落）之原始單元，
再僅對待分類正文 `body = strip_metadata_headers(source_excerpt)`（排除 `section_heading` 與元資料列，
並對英文訊號詞強制套用 ASCII 詞界，避免 `builds` 誤中 `ui` 或 `confirmed` 誤中 `confirm`）
執行純確定性判定（與序號或 split 無關）：
- `AH06_R1_DRAFT_CONFLICT_NO_C`: 命中 >= 1 個 draft 裁示／鎖定／衝突訊號（`m09-R###`、`m08-R###`、`draft`、
  `ruling`、`裁示`、`fence`、`請款鎖`、`鎖定`、`取代`、`supersedes`、`衝突`、`待核准`、`未核准`、
  `權威來源`、`不可刪`）→ 因 `approved = 0` 嚴禁輸出 `C`，一律標為 `label = "draft_conflict"`
  （同時命中操作變動訊號時標 `boundary`，否則標 `positive`）。
- `AH06_R2_FINDING_B_UX_CHANGE`: 未命中 draft 裁示訊號，但命中 >= 1 個同仁操作／介面變動訊號
  （`操作方式`、`等待`、`拒絕儲存`、`重新操作`、`確認視窗`、`彈窗`、`對話框`、`按鈕`、`畫面`、
  `提示`、`同仁`、`使用者`、`流程`、`顯示`、`隱藏`、`alert`、`confirm`、`modal`、`toast`、`ui`）
  → `label = "B"` (`positive`)。
- `AH06_R3_FINDING_A_TECH_DEFECT`: 兩者皆未命中（純技術實作、欄位驗證、斷言、資料結構或測試細節）
  → `label = "A"` (`negative`)。
"""

from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

from kevh import secrets
from kevh.dataset.extractors._common import (
    CandidateSample,
    keyword_hits,
    make_scenario_group_id,
    make_unit_key,
    select_stratified_samples,
    strip_metadata_headers,
)
from kevh.dataset.schema import SourceDoc, check_answer_leakage
from kevh.dataset.sources import TextUnit

NODE_ID = "AH-06"
PRIMITIVE = "choice"
SOURCE_ROLE = "direct_decision_excerpt"

SOURCE_SPECS: tuple[tuple[str, str, str], ...] = (
    ("ai-harness", "knowledge/modules/m09/rulings.md", "golden"),
    ("ai-harness", "knowledge/modules/m08/rulings.md", "golden"),
    ("ai-harness", "skills/shared/ai-operations.md", "golden"),
    ("ai-harness", "knowledge/collaboration/review-discipline.md", "train"),
    ("ai-harness", "knowledge/standards/design-guideline-v37.md", "train"),
    ("ai-harness", "skills/review-pr/templates.md", "train"),
    (
        "ai-harness",
        "docs/superpowers/plans/2026-10-06-pr17-review-skill-improvement-proposal-v2.md",
        "train",
    ),
    ("ai-harness", "knowledge/governance/authority-order.md", "val"),
    (
        "ai-harness",
        "docs/superpowers/plans/2026-12-01-review-pr-closure-assertions.md",
        "val",
    ),
    (
        "ai-harness",
        "docs/superpowers/plans/2026-10-06-pr17-bdd-tdd-gap-handoff.md",
        "val",
    ),
)

QUESTION_SPEC: dict[str, dict[str, Any]] = {
    "q": {
        "type": "choice",
        "instructions": (
            "依據 gas-harness Finding A/B/C 分類規範（AH-06）與裁示狀態鎖（approved=0、draft=43），"
            "將審查發現摘錄預分類為 A（純技術缺陷）、B（改變同仁操作方式）或 draft_conflict（與 draft 裁示"
            "可能衝突，待核准；嚴禁於 approved=0 狀態下輸出 Finding C）。"
        ),
        "criteria": {
            "A": "Finding A：純技術缺陷，可直接提供施工規格修法且不改變同仁既有操作方式",
            "B": "Finding B：修法會改變同仁操作方式（等待、拒絕儲存、加鎖、加確認視窗），第一句須明示操作變動",
            "draft_conflict": "疑似與 draft 裁示衝突（含 M09 請款鎖 fence 等 43 條 draft ruling），僅可標註「可能衝突，待核准」，嚴禁輸出 Finding C",
        },
    }
}

DRAFT_RULING_SIGNALS: tuple[str, ...] = (
    "draft",
    "ruling",
    "裁示",
    "fence",
    "請款鎖",
    "鎖定",
    "取代",
    "supersedes",
    "衝突",
    "待核准",
    "未核准",
    "權威來源",
    "不可刪",
)

RULING_ID_RE = re.compile(r"(?<![a-z0-9_])m0[89]-r\d+(?![a-z0-9_])", re.IGNORECASE)

# Pure table cross-reference notes or quote attributions carry no review-finding semantics.
_NON_FINDING_INDEX_RE = re.compile(
    r"已寫在上表|見上表|見下表|^\s*[（(]出處[：:]",
    re.MULTILINE,
)

UX_CHANGE_SIGNALS: tuple[str, ...] = (
    "操作方式",
    "等待",
    "拒絕儲存",
    "重新操作",
    "確認視窗",
    "彈窗",
    "對話框",
    "按鈕",
    "畫面",
    "提示",
    "同仁",
    "使用者",
    "流程",
    "顯示",
    "隱藏",
    "alert",
    "confirm",
    "modal",
    "toast",
    "ui",
)


def _draft_signal_hits(body: str) -> list[str]:
    """Detect draft-ruling signals including full ASCII-bounded m08-R### / m09-R### IDs."""
    hits = set(keyword_hits(body, DRAFT_RULING_SIGNALS))
    for match in RULING_ID_RE.finditer(body):
        hits.add(match.group(0)[:5].lower())
    return sorted(hits)


def classify_state(state: Mapping[str, Any]) -> tuple[str, str, str]:
    """Pure deterministic AH-06 classifier depending solely on finding excerpt body in `state` (zero Finding C)."""
    body = strip_metadata_headers(str(state.get("source_excerpt", "")))

    draft_hits = _draft_signal_hits(body)
    ux_hits = keyword_hits(body, UX_CHANGE_SIGNALS)

    if draft_hits:
        case_kind = "boundary" if ux_hits else "positive"
        return "draft_conflict", case_kind, "AH06_R1_DRAFT_CONFLICT_NO_C"
    if ux_hits:
        return "B", "positive", "AH06_R2_FINDING_B_UX_CHANGE"
    return "A", "negative", "AH06_R3_FINDING_A_TECH_DEFECT"


def build_candidate(unit: TextUnit, split: str) -> CandidateSample | None:
    """Build a single AH-06 candidate from a real source unit, skipping answer leaks and pure index notes."""
    body = strip_metadata_headers(unit.text)
    if _NON_FINDING_INDEX_RE.search(body):
        return None
    draft_hits = _draft_signal_hits(body)
    ux_hits = keyword_hits(body, UX_CHANGE_SIGNALS)
    state: dict[str, Any] = {
        "node_task": "審查發現語意預分類與 draft 裁示狀態鎖（AH-06）",
        "l0_ruling_lock": {
            "approved_count": 0,
            "draft_count": 43,
            "finding_c_allowed": False,
        },
        "l0_draft_signals": draft_hits[:6],
        "l0_ux_change_signals": ux_hits[:6],
        "section_heading": unit.title,
        "source_lines": f"L{unit.start_line}-L{unit.end_line}",
        "source_excerpt": unit.text,
    }
    if check_answer_leakage(NODE_ID, state):
        return None
    label, case_kind, rule_id = classify_state(state)
    return CandidateSample(
        state=state,
        label=label,
        case_kind=case_kind,
        rule_id=rule_id,
        source_ref=unit.source_ref,
        source_sha256=unit.source_sha256,
        scenario_group_id=make_scenario_group_id(NODE_ID, split, unit),
        decision_core=unit.text.strip(),
        source_role=SOURCE_ROLE,
        unit_key=make_unit_key(unit),
    )


def _build_split_candidates(units: Sequence[TextUnit], split: str) -> list[CandidateSample]:
    results: list[CandidateSample] = []
    for unit in units:
        cand = build_candidate(unit, split)
        if cand is not None:
            results.append(cand)
    return results


def extract(
    docs: Sequence[SourceDoc],
    *,
    node_meta: Mapping[str, Any],
    secret_patterns: Sequence[secrets.SecretPattern] | None = None,
) -> list[dict[str, Any]]:
    """Extract deterministic golden/train/val samples for AH-06 (strictly zero Finding C and zero label leak)."""
    return select_stratified_samples(
        node_id=NODE_ID,
        primitive=PRIMITIVE,
        docs=docs,
        node_meta=node_meta,
        question_spec=QUESTION_SPEC,
        build_candidates_fn=_build_split_candidates,
        split_budget={"golden": 48, "train": 24, "val": 12},
        preferred_buckets=(
            ("draft_conflict", "positive"),
            ("draft_conflict", "boundary"),
            ("B", "positive"),
            ("A", "negative"),
        ),
        secret_patterns=secret_patterns,
    )
