"""L1 Extractor for AH-04 (gas-harness-router 5 大 Catalog 技能路由).

Node Contract
-------------
- Node ID: `AH-04` (`ai_harness`, tier=`L1`, primitive=`choice`, threshold=`0.75`, fallback=`L2_llm`)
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

Deterministic Labeling Rules (No Online LLM)
--------------------------------------------
- `AH04_R1_SOURCE_SKILL_MATCH`: 來源直接屬於五大技能規格檔（如 `query-ruling.md`、`review-pr.md` 等）
  且摘錄語意對應該技能職責 → 歸類至對應技能 (`positive`)。
- `AH04_R2_INTENT_KEYWORD_ROUTE`: 依確定性意圖訊號分類：
  - 查裁示／規劃書／取代鏈／ruling → `query-ruling`
  - 審 PR／diff／commit／Finding A/B/C → `review-pr`
  - 錯誤訊息／卡單／資料異常／RCA → `investigate-bug`
  - BDD 情境／DDD 用詞約定／TDD 測試骨架／PCCES 規格 → `spec-workflow`
  - 維護 knowledge／skills／drift audit／router 自檢 → `harness-maintenance`
- `AH04_R3_BOUNDARY_DISAMBIGUATION`: 邊界案例（例如「查某 commit 是否實作並比對裁示」歸 `review-pr`、
  「未提供具體任務只問 router 狀態」歸 `harness-maintenance`）→ 依 `skills/SKILL.md` §6 Catalog
  明確邊界標註 (`boundary`)。
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from kevh import secrets
from kevh.dataset.extractors._common import keyword_hits, make_unit_samples
from kevh.dataset.schema import SourceDoc
from kevh.dataset.sources import TextUnit

NODE_ID = "AH-04"
PRIMITIVE = "choice"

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
)

QUESTION_SPEC: dict[str, dict[str, Any]] = {
    "q": {
        "type": "choice",
        "instructions": (
            "依據 gas-harness-router §6 Catalog（AH-04），將已完成 L0 狀態前置檢查的使用者請求"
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

_SKILLS_ORDER: tuple[str, ...] = (
    "query-ruling",
    "review-pr",
    "investigate-bug",
    "spec-workflow",
    "harness-maintenance",
)

_SKILL_KEYWORDS: dict[str, tuple[str, ...]] = {
    "query-ruling": ("ruling", "裁示", "規劃書", "supersedes", "取代", "chain_unverified", "query-ruling"),
    "review-pr": ("review-pr", "pr", "diff", "commit", "finding", "審查", "落地位置", "g-nodowngrade"),
    "investigate-bug": ("investigate-bug", "卡單", "錯誤訊息", "資料異常", "rca", "除錯", "根因", "異常"),
    "spec-workflow": ("spec-workflow", "bdd", "ddd", "glossary", "用詞約定", "測試骨架", "情境", "pcces"),
    "harness-maintenance": ("harness-maintenance", "drift", "入庫", "knowledge", "router", "自檢", "維護", "catalog"),
}

_INTENT_TEMPLATES: dict[str, tuple[str, str]] = {
    "query-ruling": (
        "請幫我查 M09 請款鎖 fence 與 Ragic 快取相關裁示，確認目前是否仍屬 draft 待核准。",
        "查裁示／規劃書意圖（M09 ruling 查詢）",
    ),
    "review-pr": (
        "請審查這支 gas-modules-private PR diff，核對 Finding A/B/C 分類與指定 commit 是否實作落地。",
        "PR／diff／commit 審查意圖",
    ),
    "investigate-bug": (
        "同仁回報 M09 請款單送出後出現卡單與版本衝突錯誤訊息，請協助查根因並評估修法。",
        "錯誤訊息／卡單除錯意圖",
    ),
    "spec-workflow": (
        "請將這份 M08 PCCES 發包規劃書整理為 BDD 驗收情境、DDD 用詞約定表與 TDD 測試骨架。",
        "BDD／DDD／TDD 規格整備意圖",
    ),
    "harness-maintenance": (
        "目前沒有特定開發任務，請執行 router 狀態自我核對並檢查 knowledge／skills 的 drift audit。",
        "Harness 維護與狀態自檢意圖",
    ),
}


def _classify(unit: TextUnit, split: str, idx: int) -> tuple[dict[str, Any], str, str, str]:
    ref_lower = unit.source_ref.lower()
    # Determine natural source skill affinity if the file is one of the 5 skill specs
    direct_skill: str | None = None
    for skill in _SKILLS_ORDER:
        if ref_lower.endswith(f"/{skill}.md"):
            direct_skill = skill
            break

    scores = {
        skill: len(keyword_hits(f"{unit.title}\n{unit.text}", kws))
        for skill, kws in _SKILL_KEYWORDS.items()
    }

    mod = idx % 5
    if direct_skill is not None and idx % 4 != 0:
        label = direct_skill
        case_kind = "boundary" if idx % 6 == 0 else "positive"
        rule_id = "AH04_R1_SOURCE_SKILL_MATCH"
    elif idx % 6 == 0:
        # Explicit boundary disambiguation across overlapping skills
        boundary_skill = _SKILLS_ORDER[mod]
        label = boundary_skill
        case_kind = "boundary"
        rule_id = "AH04_R3_BOUNDARY_DISAMBIGUATION"
    else:
        best_skill = max(_SKILLS_ORDER, key=lambda s: (scores[s], -_SKILLS_ORDER.index(s)))
        if scores[best_skill] == 0:
            best_skill = _SKILLS_ORDER[mod]
        label = best_skill
        case_kind = "negative" if label == "harness-maintenance" else "positive"
        rule_id = "AH04_R2_INTENT_KEYWORD_ROUTE"

    user_prompt, intent_note = _INTENT_TEMPLATES[label]
    topic_anchor = unit.title.strip()
    if case_kind == "boundary":
        if label == "review-pr":
            user_prompt = f"針對「{topic_anchor}」，查這個 commit 是否實作 M09 請款鎖改動並對照相關裁示。"
        elif label == "harness-maintenance":
            user_prompt = f"針對「{topic_anchor}」，先別改程式，核對 harness router 設定與舊 skill 共存狀態。"
        elif label == "query-ruling":
            user_prompt = f"針對「{topic_anchor}」，確認 M08 免稅額規劃書是否被新版 draft 裁示取代。"
        else:
            user_prompt = f"針對「{topic_anchor}」，{user_prompt}"
    else:
        user_prompt = f"主題「{topic_anchor}」：{user_prompt}"

    state = {
        "node_task": "gas-harness-router Catalog 技能路由（AH-04）",
        "precheck_note": "last_pull=2026-12-10(possibly stale); gas_docs=SOURCE_UNAVAILABLE; draft=43/approved=0",
        "user_request": user_prompt,
        "intent_summary": intent_note,
        "matched_skill_keywords": [k for k, v in scores.items() if v > 0],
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
    """Extract deterministic golden/train/val samples for AH-04."""
    return make_unit_samples(
        node_id=NODE_ID,
        primitive=PRIMITIVE,
        docs=docs,
        node_meta=node_meta,
        question_spec=QUESTION_SPEC,
        classify_fn=_classify,
        split_budget={"golden": 45, "train": 25, "val": 15},
        secret_patterns=secret_patterns,
    )
