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
  - `@ai-harness/knowledge/modules/m09/specs/evidence/build-changelog-127-triage.md`
- `train`:
  - `@ai-harness/knowledge/collaboration/review-discipline.md`
  - `@ai-harness/knowledge/standards/design-guideline-v37.md`
  - `@ai-harness/skills/review-pr/templates.md`
  - `@ai-harness/docs/superpowers/plans/2026-10-06-pr17-review-skill-improvement-proposal-v2.md`
  - `@ai-harness/knowledge/modules/m09/specs/evidence/impl-verification.md`
- `val`:
  - `@ai-harness/knowledge/governance/authority-order.md`
  - `@ai-harness/docs/superpowers/plans/2026-12-01-review-pr-closure-assertions.md`
  - `@ai-harness/docs/superpowers/plans/2026-10-06-pr17-bdd-tdd-gap-handoff.md`

Deterministic Labeling Rules (No Online LLM, Pure Function of `state`)
----------------------------------------------------------------------
先排除含有字面答案洩漏字樣（`Finding A/B/C`、`A/B/C 類`、`分類 A/B/C`、`review_impact: C` 等）
以及純表格索引說明、純名詞／責任分配／任務單欄位／證據等級定義表與純出處引文之原始單元，
再僅對待分類正文 `body = strip_metadata_headers(source_excerpt)`（排除 `section_heading` 與元資料列，
並對英文訊號詞強制套用 ASCII 詞界，避免 `builds` 誤中 `ui` 或 `confirmed` 誤中 `confirm`）
執行純確定性判定（與序號或 split 無關）：
- `AH06_R1_DRAFT_CONFLICT_NO_C`: 未命中否定衝突／非裁示守門（`未見與…衝突`、`無衝突`、`未衝突`、`不衝突`、
  `沒有衝突`、`不判衝突`、`未違反裁示`、`不涉及裁示`、`未找到 Uria 裁示`、`不需 Uria 裁示`、`| 非裁示來源 |` 等），
  排除 CSS／技術衝突詞（`border-collapse 衝突`、`CSS 衝突`、`merge conflict`、`alias 衝突` 等），
  且命中 >= 1 個明確指向 ruling／draft 裁示的訊號（`m09-R###`、`m08-R###`、`draft ruling`、`draft 裁示`、
  `draft 條目`、`status: draft`、`草稿裁示`、`裁示衝突`、`與裁示衝突`、`待裁示衝突`、`違反裁示`、
  `可能衝突，待核准`、`待核准`、`未核准`、`請款鎖`、`寫入鎖`、`請款寫入守門`、`supersedes`、`superseded_by`、
  `取代鏈`、`候選取代關係`、`明文取代`、`有效裁示`、`正式裁示`、`升格裁示`、`模組裁示`、`逐項裁示`、
  `同一裁示`、`既有裁示`、`Uria 裁示`、`ruling id`；已徹底移除寬鬆單詞 `衝突`、`取代`、`鎖定`、`fence`、`裁示`）
  → 因 `approved = 0` 嚴禁輸出 `C`，一律標為 `label = "draft_conflict"`
  （同時命中操作變動複合規則時標 `boundary`，否則標 `positive`）。
- `AH06_R2_FINDING_B_UX_CHANGE`: 未命中 draft 裁示訊號，未命中「不改變操作／純 CSS 視覺修補／不被擋」否定守門，
  且滿足明確的「同仁操作／互動／顯示方式變動」複合規則（移除單獨的 `流程`、`畫面`、`欄位`、`提示`、`步驟`
  等寬鬆泛用名詞，並排除 `未改變／不改變` 等否定動詞）：
  1. 命中明確複合詞（如 `改變同仁操作`、`改變操作方式`、`介面變動`、`操作流程變更`、`對話框改為`、
     `按鈕行為改變`、`提示文案變更`、`拒絕儲存`、`重新操作`、`跳出確認視窗`、`加確認視窗`、`加守門` 等），或
  2. 同時命中 >= 1 個面向使用者的操作／互動／介面語意詞（`UX_INTERACTION_SIGNALS`）**且**
     >= 1 個明確的變動／行為改變語意詞（`UX_CHANGE_VERBS`，排除 `Build 變更紀錄` 等元資料字樣）
  → `label = "B"` (`positive`)。
- `AH06_R3_FINDING_A_TECH_DEFECT`: 兩者皆未命中（純技術實作、CSS 視覺修補、欄位驗證、斷言、資料結構或測試細節）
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
    ("ai-harness", "knowledge/modules/m09/specs/evidence/build-changelog-127-triage.md", "golden"),
    ("ai-harness", "knowledge/collaboration/review-discipline.md", "train"),
    ("ai-harness", "knowledge/standards/design-guideline-v37.md", "train"),
    ("ai-harness", "skills/review-pr/templates.md", "train"),
    (
        "ai-harness",
        "docs/superpowers/plans/2026-10-06-pr17-review-skill-improvement-proposal-v2.md",
        "train",
    ),
    ("ai-harness", "knowledge/modules/m09/specs/evidence/impl-verification.md", "train"),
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

# Explicit ruling / draft-conflict signals ONLY (NO bare loose words like '衝突', '取代', '鎖定', 'fence', '裁示', 'draft').
DRAFT_RULING_SIGNALS: tuple[str, ...] = (
    "draft ruling",
    "draft 裁示",
    "draft 條目",
    "status: draft",
    "草稿裁示",
    "裁示衝突",
    "與裁示衝突",
    "待裁示衝突",
    "違反裁示",
    "可能衝突，待核准",
    "待核准",
    "未核准",
    "請款鎖",
    "寫入鎖",
    "請款寫入守門",
    "supersedes",
    "superseded_by",
    "取代鏈",
    "候選取代關係",
    "明文取代",
    "有效裁示",
    "正式裁示",
    "升格裁示",
    "模組裁示",
    "逐項裁示",
    "同一裁示",
    "既有裁示",
    "Uria 裁示",
    "ruling id",
)

RULING_ID_RE = re.compile(r"(?<![a-z0-9_])m0[89]-r\d+(?![a-z0-9_])", re.IGNORECASE)

# Technical / CSS / git conflicts that are NOT ruling conflicts (stripped as defense-in-depth).
_TECH_CONFLICT_NOISE_RE = re.compile(
    r"border-collapse\s*衝突|css\s*衝突|樣式衝突|merge\s+conflict|git\s+conflict|"
    r"alias\s*衝突|鍵名衝突|命名衝突|版本號衝突",
    re.IGNORECASE,
)

# Explicit negation guards: excerpts stating there is NO conflict, NO ruling violation, or non-ruling status
# MUST NEVER be classified as `draft_conflict`.
_DRAFT_CONFLICT_NEGATION_RE = re.compile(
    r"未見與[^。\n；;]*衝突|未見[^。\n；;]*明確衝突|無衝突|未衝突|不衝突|沒有衝突|"
    r"不判(?:待裁示)?衝突|不構成[^。\n；;]*衝突|"
    r"未違反[^。\n；;]*裁示|不違反[^。\n；;]*裁示|未違反\s*m0[89]-r\d+|不違反\s*m0[89]-r\d+|"
    r"不涉及裁示|未見與[^。\n；;]*牴觸|未見具體文字牴觸|一律零改動|零邏輯改動|"
    r"未找到\s*Uria\s*裁示|查無\s*Uria\s*裁示|沒有找到(?:任何)?\s*Uria\s*裁示|"
    r"沒有可成條的\s*Uria\s*裁示|不需(?:要)?\s*Uria\s*裁示|無需\s*Uria\s*裁示|"
    r"\|\s*非裁示來源\s*\|",
    re.IGNORECASE,
)

# Non-ruling-source metadata phrases (block draft_conflict unless an explicit m08/m09-R### ID or draft 條目 is present).
_NON_RULING_SOURCE_RE = re.compile(
    r"非裁示來源|非\s*Uria\s*本人逐字裁示|無逐字\s*Uria\s*裁示|不代表逐欄位裁示",
    re.IGNORECASE,
)

# Pure table cross-reference notes or quote attributions carry no review-finding semantics.
_NON_FINDING_INDEX_RE = re.compile(
    r"已寫在上表|見上表|見下表|見下一列|見上一列|同上，屬|^\s*[（(]出處[：:]",
    re.MULTILINE,
)

# Neutral terminology, responsibility-allocation, task-card, or evidence-level definition tables
# (e.g., ai-operations.md:51-56, 77-85, 90-95) describe process vocabulary rather than review findings.
_NEUTRAL_DEFINITION_TABLE_RE = re.compile(
    r"^\s*\|\s*(?:類型|既有情境|共用層|完成條件|遺留事項|欄位|目的|範圍|輸入|碰到範圍外的線索|等級|實測|查無|候選)\s*\|",
    re.MULTILINE,
)
_TABLE_SEPARATOR_LINE_RE = re.compile(r"^\|[\s\-:|]+\|$")
_CANDIDATE_ROW_RE = re.compile(r"^\s*\|\s*候選\s*\d+", re.MULTILINE)

# Part (A): User-facing operation / interaction / UI target semantics (NO bare 流程/畫面/欄位/提示/步驟/同仁/使用者/顯示)
UX_INTERACTION_SIGNALS: tuple[str, ...] = (
    "操作方式",
    "同仁操作",
    "使用者操作",
    "操作流程",
    "操作步驟",
    "按鈕",
    "對話框",
    "彈窗",
    "確認視窗",
    "複核視窗",
    "表單",
    "顯示文案",
    "提示文案",
    "畫面文字",
    "畫面訊息",
    "畫面提示",
    "歡迎畫面",
    "預設值",
    "燈號",
    "輸入框",
    "半月結選項",
    "alert",
    "confirm",
    "modal",
    "toast",
    "ui",
    "ux",
)

# Part (B): Explicit change / behavior-alteration semantics paired with Part (A)
UX_CHANGE_VERBS: tuple[str, ...] = (
    "改變",
    "變更",
    "改為",
    "改成",
    "改用",
    "改由",
    "改名",
    "切換為",
    "移除",
    "拿掉",
    "隱藏",
    "新增步驟",
    "新增按鈕",
    "新增",
    "加上",
    "多一步",
    "省略確認",
    "攔截提示",
    "攔截",
    "拒絕儲存",
    "拒絕",
    "影響操作",
    "要求同仁",
    "跳出",
    "彈出",
    "等待",
    "重新操作",
    "不顯示",
    "不得新增",
    "加確認",
    "加守門",
    "調整",
    "修改",
    "禁止使用",
)

# Self-contained unambiguous compound phrases denoting colleague/user operation changes
UX_COMPOUND_PHRASES: tuple[str, ...] = (
    "改變同仁操作",
    "改變操作方式",
    "介面變動",
    "操作流程變更",
    "對話框改為",
    "按鈕行為改變",
    "提示文案變更",
    "拒絕儲存",
    "重新操作",
    "跳出確認視窗",
    "跳出自訂確認視窗",
    "加確認視窗",
    "加守門",
    "歡迎畫面等待",
    "未授權入口移除",
    "人工重載步驟",
    "手動重整按鈕",
    "要求使用者人工",
    "不得新增半月結選項",
    "刻意不警示",
    "使用者操作被擋",
)

# Explicit negation guards: excerpts stating colleague operations are NOT changed/blocked or pure CSS visual tweaks.
_UX_NEGATED_UNCHANGED_RE = re.compile(
    r"不改變同仁|沒有改變既定行為|未改變[^。\n；;]*行為|未改變列印內容|僅視覺呈現修補|"
    r"純\s*CSS(?:/UI)?\s*(?:樣式|欄寬|排版|layout|視覺)|不接管既有\s*UI|不影響[^。\n；;]*操作|"
    r"不改(?:動)?既有操作|使用者操作不被擋|沒有被擋|沒有要求使用者|不要求使用者",
    re.IGNORECASE,
)

# Negated action verbs (e.g., "未改變", "不修改") must not count as positive UX-change verbs.
_UX_NEGATED_VERB_RE = re.compile(r"(?:未|不|沒|沒有)(?:改變|變更|修改|調整|移除|新增)")

# Non-action metadata phrases that should not count as behavior-change verbs (e.g., "Build 變更紀錄").
_META_CHANGELOG_NOISE_RE = re.compile(r"Build\s*變更紀錄|變更紀錄|變更歷史")


def _is_non_finding_unit(body: str) -> bool:
    """Return True for pure index notes, header-only markdown tables, or neutral definition tables."""
    if _NON_FINDING_INDEX_RE.search(body):
        return True
    lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
    if not lines:
        return True
    # Pure markdown table header + separator without any data rows
    if len(lines) == 2 and lines[0].startswith("|") and _TABLE_SEPARATOR_LINE_RE.match(lines[1]):
        return True
    # Pure neutral definition tables (responsibility types, task-card fields, evidence levels, header rows)
    if _NEUTRAL_DEFINITION_TABLE_RE.search(body) and not _CANDIDATE_ROW_RE.search(body):
        return True
    return False


def _draft_signal_hits(body: str) -> list[str]:
    """Detect explicit draft-ruling signals with negation and technical-conflict guards."""
    if _DRAFT_CONFLICT_NEGATION_RE.search(body):
        return []
    cleaned = _TECH_CONFLICT_NOISE_RE.sub("", body)
    hits = set(keyword_hits(cleaned, DRAFT_RULING_SIGNALS))
    ruling_ids = [match.group(0)[:5].lower() for match in RULING_ID_RE.finditer(cleaned)]
    hits.update(ruling_ids)
    if _NON_RULING_SOURCE_RE.search(cleaned) and not ruling_ids and "draft 條目" not in hits:
        return []
    return sorted(hits)


def _ux_change_signal_hits(body: str) -> list[str]:
    """Detect genuine colleague-operation/UX changes via strict compound rules (zero bare generic nouns)."""
    if _UX_NEGATED_UNCHANGED_RE.search(body):
        return []
    cleaned = _META_CHANGELOG_NOISE_RE.sub("", body)
    cleaned = _UX_NEGATED_VERB_RE.sub("", cleaned)
    compound_hits = keyword_hits(cleaned, UX_COMPOUND_PHRASES)
    interaction_hits = keyword_hits(cleaned, UX_INTERACTION_SIGNALS)
    verb_hits = keyword_hits(cleaned, UX_CHANGE_VERBS)

    matched: set[str] = set(compound_hits)
    if interaction_hits and verb_hits:
        matched.update(interaction_hits)
        matched.update(verb_hits)
    return sorted(matched)


def classify_state(state: Mapping[str, Any]) -> tuple[str, str, str]:
    """Pure deterministic AH-06 classifier depending solely on finding excerpt body in `state` (zero Finding C)."""
    body = strip_metadata_headers(str(state.get("source_excerpt", "")))

    draft_hits = _draft_signal_hits(body)
    ux_hits = _ux_change_signal_hits(body)

    if draft_hits:
        case_kind = "boundary" if ux_hits else "positive"
        return "draft_conflict", case_kind, "AH06_R1_DRAFT_CONFLICT_NO_C"
    if ux_hits:
        return "B", "positive", "AH06_R2_FINDING_B_UX_CHANGE"
    return "A", "negative", "AH06_R3_FINDING_A_TECH_DEFECT"


def build_candidate(unit: TextUnit, split: str) -> CandidateSample | None:
    """Build a single AH-06 candidate from a real source unit, skipping answer leaks and neutral definition tables."""
    body = strip_metadata_headers(unit.text)
    if _is_non_finding_unit(body):
        return None
    draft_hits = _draft_signal_hits(body)
    ux_hits = _ux_change_signal_hits(body)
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
