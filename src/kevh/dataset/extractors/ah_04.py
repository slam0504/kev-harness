"""L1 Extractor for AH-04 (gas-harness-router 5 大 Catalog 技能路由).

Node Contract
-------------
- Node ID: `AH-04` (`ai_harness`, tier=`L1`, primitive=`choice`, threshold=`0.75`, fallback=`L2_llm`)
- Source Role: `direct_decision_excerpt`（真實來源摘錄經移除字面技能名稱後即為待路由之需求／規格片段，
  不含跨 split 重複之假設模板，亦無字面技能 ID 答案洩漏）。
- Purpose: 在 L0 執行 `gas-harness-router` §1–§5 前置檢查（`.harness-last-pull` 為 `2026-12-10`
  `possibly stale`、`gas_docs_path` 為 `SOURCE_UNAVAILABLE`、舊 skill 共存揭露）後，將使用者意圖
  路由至 5 大 Catalog 技能之一：
  `query-ruling`、`review-pr`、`investigate-bug`、`spec-workflow`、`harness-maintenance`。

Read-Only Source Partition (Globally Disjoint across Splits)
------------------------------------------------------------
- `golden`:
  - `@ai-harness/skills/SKILL.md`
  - `@ai-harness/skills/query-ruling.md`
  - `@ai-harness/skills/review-pr.md`
  - `@ai-harness/skills/investigate-bug.md`
  - `@ai-harness/skills/spec-workflow.md`
  - `@ai-harness/skills/harness-maintenance.md`
- `train`:
  - `@ai-harness/docs/superpowers/plans/2026-09-06-gas-harness-phase0b3-runtime-routing-governance.md`
  - `@ai-harness/docs/superpowers/smoke/2026-09-21-phase1-full-matrix.md`
- `val`:
  - `@ai-harness/docs/superpowers/plans/2026-09-13-phase1-entrypoint-capability-survey.md`
  - `@ai-harness/skills/README.md`
  - `@ai-harness/docs/superpowers/smoke/2026-09-14-phase1-r0-hook-anomaly-investigation.md`
  - `@ai-harness/docs/superpowers/plans/2026-09-08-gas-harness-phase1-chain-contract-v3.md`

Deterministic Labeling Rules (No Online LLM, Pure Function of `state`)
----------------------------------------------------------------------
先將 `state` 中字面技能 ID（`query-ruling` 等五個 slug）遮罩為 `[TARGET_SKILL]` 避免字面答案洩漏，
再對 `text = section_heading + "\n" + source_excerpt` 計算五大技能領域關鍵詞命中數（與序號、split 無關）：
- `query-ruling`: `ruling`、`裁示`、`規劃書`、`supersedes`、`取代`、`chain_unverified`、`draft`、`核准`
- `review-pr`: `pr`、`diff`、`commit`、`審查`、`落地位置`、`g-nodowngrade`、`合併`、`程式碼審查`
- `investigate-bug`: `卡單`、`錯誤訊息`、`資料異常`、`rca`、`除錯`、`根因`、`異常`、`故障`、`報錯`、`bug`
- `spec-workflow`: `bdd`、`ddd`、`glossary`、`用詞約定`、`測試骨架`、`情境`、`pcces`、`規格`、`tdd`
- `harness-maintenance`: `drift`、`入庫`、`knowledge`、`router`、`自檢`、`維護`、`catalog`、`skill`、`安裝`

判定規則：
- `AH04_R2_FALLBACK_MAINTENANCE`: 五大技能皆 0 命中 → 預設歸 `harness-maintenance` (`negative`)。
- `AH04_R3_BOUNDARY_DISAMBIGUATION`: 最高分技能與次高分技能同分（多重意圖邊界）→ 依固定優先序
  `query-ruling > review-pr > investigate-bug > spec-workflow > harness-maintenance` 消歧 (`boundary`)。
- `AH04_R1_INTENT_KEYWORD_ROUTE`: 唯一最高分技能勝出 → 歸該技能（`harness-maintenance` 標 `negative`，
  其餘四項標 `positive`）。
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
)
from kevh.dataset.schema import SourceDoc
from kevh.dataset.sources import TextUnit

NODE_ID = "AH-04"
PRIMITIVE = "choice"
SOURCE_ROLE = "direct_decision_excerpt"

SOURCE_SPECS: tuple[tuple[str, str, str], ...] = (
    ("ai-harness", "skills/SKILL.md", "golden"),
    ("ai-harness", "skills/query-ruling.md", "golden"),
    ("ai-harness", "skills/review-pr.md", "golden"),
    ("ai-harness", "skills/investigate-bug.md", "golden"),
    ("ai-harness", "skills/spec-workflow.md", "golden"),
    ("ai-harness", "skills/harness-maintenance.md", "golden"),
    (
        "ai-harness",
        "docs/superpowers/plans/2026-09-06-gas-harness-phase0b3-runtime-routing-governance.md",
        "train",
    ),
    ("ai-harness", "docs/superpowers/smoke/2026-09-21-phase1-full-matrix.md", "train"),
    (
        "ai-harness",
        "docs/superpowers/plans/2026-09-13-phase1-entrypoint-capability-survey.md",
        "val",
    ),
    ("ai-harness", "skills/README.md", "val"),
    (
        "ai-harness",
        "docs/superpowers/smoke/2026-09-14-phase1-r0-hook-anomaly-investigation.md",
        "val",
    ),
    (
        "ai-harness",
        "docs/superpowers/plans/2026-09-08-gas-harness-phase1-chain-contract-v3.md",
        "val",
    ),
)

QUESTION_SPEC: dict[str, dict[str, Any]] = {
    "q": {
        "type": "choice",
        "instructions": (
            "依據 gas-harness-router §6 Catalog（AH-04），將已完成 L0 狀態前置檢查的請求摘錄"
            "分派至五大目標技能之一。"
        ),
        "criteria": {
            "query-ruling": "查裁示、查規劃書、查取代鏈與 ruling 狀態",
            "review-pr": "審查 gas-modules-private 的 PR、diff、commit 或追蹤功能落地位置",
            "investigate-bug": "使用者貼出錯誤訊息、卡單或資料異常，需追查根因與驗證修法",
            "spec-workflow": "把規劃書整理成 BDD 情境、DDD 用詞約定與 TDD 測試骨架",
            "harness-maintenance": "維護 knowledge／skills、docs 新檔入庫、drift audit 或 router 狀態自檢",
        },
    }
}

SKILLS_ORDER: tuple[str, ...] = (
    "query-ruling",
    "review-pr",
    "investigate-bug",
    "spec-workflow",
    "harness-maintenance",
)

SKILL_KEYWORDS: dict[str, tuple[str, ...]] = {
    "query-ruling": ("ruling", "裁示", "規劃書", "supersedes", "取代", "chain_unverified", "draft", "核准"),
    "review-pr": ("pr", "diff", "commit", "審查", "落地位置", "g-nodowngrade", "合併", "程式碼審查"),
    "investigate-bug": ("卡單", "錯誤訊息", "資料異常", "rca", "除錯", "根因", "異常", "故障", "報錯", "bug"),
    "spec-workflow": ("bdd", "ddd", "glossary", "用詞約定", "測試骨架", "情境", "pcces", "規格", "tdd"),
    "harness-maintenance": ("drift", "入庫", "knowledge", "router", "自檢", "維護", "catalog", "skill", "安裝"),
}

_SKILL_SLUG_RE = re.compile(
    r"\b(?:query-ruling|review-pr|investigate-bug|spec-workflow|harness-maintenance)\b",
    re.IGNORECASE,
)


def mask_skill_slugs(text: str) -> str:
    """Replace literal skill-ID slugs with `[TARGET_SKILL]` to prevent answer leakage in `state`."""
    return _SKILL_SLUG_RE.sub("[TARGET_SKILL]", text)


def classify_state(state: Mapping[str, Any]) -> tuple[str, str, str]:
    """Pure deterministic AH-04 classifier depending solely on model-visible `state`."""
    heading = mask_skill_slugs(str(state.get("section_heading", "")))
    excerpt = mask_skill_slugs(str(state.get("source_excerpt", "")))
    combined = f"{heading}\n{excerpt}"

    scores = {skill: len(keyword_hits(combined, kws)) for skill, kws in SKILL_KEYWORDS.items()}
    ranked = sorted(SKILLS_ORDER, key=lambda s: (-scores[s], SKILLS_ORDER.index(s)))
    top, second = ranked[0], ranked[1]

    if scores[top] == 0:
        return "harness-maintenance", "negative", "AH04_R2_FALLBACK_MAINTENANCE"
    if scores[top] == scores[second]:
        return top, "boundary", "AH04_R3_BOUNDARY_DISAMBIGUATION"
    case_kind = "negative" if top == "harness-maintenance" else "positive"
    return top, case_kind, "AH04_R1_INTENT_KEYWORD_ROUTE"


def build_candidate(unit: TextUnit, split: str) -> CandidateSample:
    """Build a single AH-04 candidate purely from a real source unit (with skill slugs masked)."""
    masked_heading = mask_skill_slugs(unit.title)
    masked_excerpt = mask_skill_slugs(unit.text)
    combined = f"{masked_heading}\n{masked_excerpt}"
    matched_terms: list[str] = sorted(
        {kw for kws in SKILL_KEYWORDS.values() for kw in keyword_hits(combined, kws)}
    )
    state: dict[str, Any] = {
        "node_task": "gas-harness-router Catalog 技能路由（AH-04）",
        "precheck_note": "last_pull=2026-12-10(possibly stale); gas_docs=SOURCE_UNAVAILABLE; draft=43/approved=0",
        "l0_matched_intent_terms": matched_terms[:8],
        "section_heading": masked_heading,
        "source_lines": f"L{unit.start_line}-L{unit.end_line}",
        "source_excerpt": masked_excerpt,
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
    """Extract deterministic golden/train/val samples for AH-04."""
    return select_stratified_samples(
        node_id=NODE_ID,
        primitive=PRIMITIVE,
        docs=docs,
        node_meta=node_meta,
        question_spec=QUESTION_SPEC,
        build_candidates_fn=_build_split_candidates,
        split_budget={"golden": 45, "train": 25, "val": 15},
        preferred_buckets=(
            ("query-ruling", "positive"),
            ("review-pr", "positive"),
            ("investigate-bug", "positive"),
            ("spec-workflow", "positive"),
            ("harness-maintenance", "negative"),
            ("query-ruling", "boundary"),
            ("review-pr", "boundary"),
            ("investigate-bug", "boundary"),
            ("spec-workflow", "boundary"),
            ("harness-maintenance", "boundary"),
        ),
        secret_patterns=secret_patterns,
    )
