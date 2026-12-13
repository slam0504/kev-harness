"""L1 Extractor for AH-06 (審查發現語意預分類與 M09 draft 衝突鎖定).

Node Contract
-------------
- Node ID: `AH-06` (`ai_harness`, tier=`L1`, primitive=`choice`, threshold=`0.85`, fallback=`L2_llm`)
- Source Role: `paired_target_and_excerpt`（真實唯讀來源摘錄與各 split 互斥、不重複之 PR 審查發現提案
  `finding_proposal` 配對；對於 `m08/m09/rulings.md` 僅取具 `review_impact: C/B` 之真實裁示條文並剝除
  `review_impact` 字面以避免答案洩漏，嚴格排除 `review_impact: none` 純說明與術語表；對於 `build-changelog`
  採真實 Build 異動條目配對；`train`/`val` 採各 split 互斥之獨立 PR 審查發現提案配對）。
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
先將待分類正文取出（有 `finding_proposal` 時取 `finding_proposal`，獨立呼叫時取 `strip_metadata_headers(source_excerpt)`），
排除純裁示 YAML 元資料列（`id:`、`status:`、`superseded_by:`、`supersedes:`、`review_impact:` 等）與純術語／權威順序定義，
依子句界線（`[。；;！？!?\n]` 以及逗號後轉折詞 `但／但是／然而／惟／不過／卻`）切分為獨立子句，
**逐子句獨立套用否定守門與雙條件合取比對**（任一子句的否定守門僅抑制該子句本身，絕不跨子句覆蓋其他子句）：
- `AH06_R1_DRAFT_CONFLICT_NO_C`（**子句級雙條件合取**）：存在至少一個非 YAML 元資料、非術語定義、且未命中裁示否定守門
  （`未見與…衝突`、`無衝突`、`未衝突`、`不衝突`、`沒有衝突`、`未違反`、`不違反`、`沒有違反`、`並未違反`、`未牴觸`、
  `非鐵律違反`、`不涉及裁示`、`無裁示衝突`、`零邏輯改動`、`| 非裁示來源 |` 等）的子句，於排除 CSS／技術衝突詞
  （`border-collapse 衝突`、`CSS 衝突`、`merge conflict`、`alias 衝突` 等）後，**同時滿足**：
  1. 明確指涉 draft 裁示／ruling 規範（`m08/m09-R###`、`draft ruling`、`draft 裁示`、`草稿裁示`、`既有裁示`、
     `現有裁示`、`寫入鎖裁示`、`裁示條文`、`裁示規範`、`09-03 鐵律`、`鐵律`、`請款寫入守門`、`請款鎖`、`寫入鎖`），**且**
  2. 具備明確的矛盾／衝突／違反／偏離／繞過／推翻語意（`違反`、`牴觸`、`直接衝突`、`可能衝突`、`背離`、`繞過`、
     `推翻`、`覆寫既有裁示`、`未遵守`、`不符`、`衝突`），或命中本身即同時含裁示與衝突之複合詞 `DRAFT_RULING_SIGNALS`。
  純元資料（`status: draft`、`superseded_by: null`、`supersedes`、`review_impact: none`）與單獨出現之 `m08/m09-R###`
  **絕不觸發** `draft_conflict`；因 `approved = 0` 嚴禁輸出 `C`，一律標為 `label = "draft_conflict"`
  （同時存在命中操作變動複合規則之子句時標 `boundary`，否則標 `positive`）。
- `AH06_R2_FINDING_B_UX_CHANGE`: 未命中 draft 裁示衝突合取，且存在至少一個未命中「不改變操作／純 CSS 視覺修補／不被擋」
  子句否定守門的子句，滿足明確的「同仁操作／互動／顯示方式變動」或「操作入口／可用範圍擴充」複合規則
  （如 `入口擴充`、`新增入口`、`開放編輯`、`開放操作`、`原僅…可用`、`窄幅開啟`、`入口／操作能力 + 擴充／開放／新增`；
  「後端邏輯不變」不可抵銷前端新增操作入口）
  → `label = "B"` (`positive`)。
- `AH06_R3_FINDING_A_TECH_DEFECT`: 兩者皆未命中（純技術實作、CSS 視覺修補、欄位驗證、斷言、資料結構或合規不衝突修補）
  → `label = "A"` (`negative`)。
"""

from __future__ import annotations

import hashlib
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
SOURCE_ROLE = "paired_target_and_excerpt"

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
            "將審查發現提案預分類為 A（純技術缺陷）、B（改變同仁操作方式）或 draft_conflict（與 draft 裁示"
            "存在潛在衝突／違反，待核准；嚴禁於 approved=0 狀態下輸出 Finding C）。"
        ),
        "criteria": {
            "A": "Finding A：純技術缺陷，可直接提供施工規格修法且不改變同仁既有操作方式，亦未違反 draft 裁示",
            "B": "Finding B：修法會改變同仁操作方式（等待、拒絕儲存、加鎖、加確認視窗），第一句須明示操作變動，且無裁示衝突",
            "draft_conflict": "PR 修法明確違反、繞過或疑似與 draft 裁示衝突（含 M09 請款鎖 fence 等 43 條 draft ruling），僅可標註「可能衝突，待核准」，嚴禁輸出 Finding C",
        },
    }
}

# Self-contained compound conflict signals ONLY (every phrase inherently combines BOTH a ruling/norm
# reference AND conflict/violation semantics). Pure metadata ('status: draft', 'superseded_by',
# 'supersedes'), bare ruling IDs ('m08-r', 'm09-r'), bare mention-only ruling terms, and bare loose
# words are STRICTLY EXCLUDED.
DRAFT_RULING_SIGNALS: tuple[str, ...] = (
    "裁示衝突",
    "與裁示衝突",
    "待裁示衝突",
    "違反裁示",
    "牴觸裁示",
    "違反鐵律",
    "與 09-03 鐵律直接衝突",
    "實作不符 09-03 鐵律",
    "落在鐵律禁止",
    "覆寫既有裁示",
    "繞過既有裁示",
    "背離既有裁示",
    "推翻既有裁示",
)

# Condition (1) of clause-level conjunction: explicit reference to a draft ruling / ruling norm.
# NEVER triggers draft_conflict on its own without Condition (2) in the same non-negated clause!
RULING_ID_RE = re.compile(r"(?<![a-z0-9_])m0[89]-r\d+(?![a-z0-9_])", re.IGNORECASE)

DRAFT_RULING_REF_SIGNALS: tuple[str, ...] = (
    "draft ruling",
    "draft 裁示",
    "草稿裁示",
    "既有裁示",
    "現有裁示",
    "寫入鎖裁示",
    "裁示條文",
    "裁示規範",
    "09-03 鐵律",
    "鐵律",
    "請款寫入守門",
    "請款鎖",
    "寫入鎖",
)

# Condition (2) of clause-level conjunction: explicit contradiction / violation / deviation / bypass /
# override / noncompliance finding semantics. NEVER triggers draft_conflict without Condition (1)!
CONFLICT_ACTION_SIGNALS: tuple[str, ...] = (
    "違反",
    "牴觸",
    "直接衝突",
    "可能衝突",
    "背離",
    "繞過",
    "推翻",
    "覆寫既有裁示",
    "未遵守",
    "不符",
    "衝突",
)

# Pure ruling YAML metadata lines (NEVER treated as PR finding conflict signals).
_RAW_RULING_YAML_LINE_RE = re.compile(
    r"^\s*(?:id|scope|module|area|builds|effective_date|sources|status|superseded_by|supersedes|review_impact)\s*:",
    re.IGNORECASE,
)

# Clause splitter: splits on sentence/line boundaries and comma + adversative conjunctions so that
# negation in clause A only suppresses clause A and NEVER masks explicit conflict or UX change in clause B.
_CLAUSE_SPLIT_RE = re.compile(
    r"[。；;！？!?\n]+|[，,、]\s*(?=(?:但是|但|然而|惟|不過|卻))"
)

# Technical / CSS / git conflicts that are NOT ruling conflicts (stripped as defense-in-depth).
_TECH_CONFLICT_NOISE_RE = re.compile(
    r"border-collapse\s*衝突|css\s*衝突|樣式衝突|merge\s+conflict|git\s+conflict|"
    r"alias\s*衝突|鍵名衝突|命名衝突|版本號衝突",
    re.IGNORECASE,
)

# Explicit negation guards (evaluated per clause): a clause stating NO conflict, NO ruling violation,
# compliance with a ruling, zero logic change, or non-ruling status suppresses ONLY that clause.
_DRAFT_CONFLICT_NEGATION_RE = re.compile(
    r"未見與[^。\n；;]*衝突|未見[^。\n；;]*明確衝突|無衝突|未衝突|不衝突|沒有衝突|無裁示衝突|"
    r"不判(?:待裁示)?衝突|不構成[^。\n；;]*衝突|無涉裁示|"
    r"(?:未|不|沒有|並未|並不)(?:違反|牴觸|背離|繞過)[^。\n；;]*(?:裁示|鐵律|規範|m0[89]-r\d+)|"
    r"非鐵律違反|非裁示違反|"
    r"不涉及裁示|未見與[^。\n；;]*牴觸|未見具體文字牴觸|一律零改動|零邏輯改動|"
    r"未找到\s*Uria\s*裁示|查無\s*Uria\s*裁示|沒有找到(?:任何)?\s*Uria\s*裁示|"
    r"沒有可成條的\s*Uria\s*裁示|不需(?:要)?\s*Uria\s*裁示|無需\s*Uria\s*裁示|"
    r"\|\s*非裁示來源\s*\|",
    re.IGNORECASE,
)

# Non-ruling-source metadata phrases (block draft_conflict in a clause unless an explicit m08/m09-R### ID is present).
_NON_RULING_SOURCE_RE = re.compile(
    r"非裁示來源|非\s*Uria\s*本人逐字裁示|無逐字\s*Uria\s*裁示|不代表逐欄位裁示",
    re.IGNORECASE,
)

# Excerpt safety check: prevent pairing a draft_conflict proposal with an excerpt containing
# tech-conflict or negated-conflict phrases that would create semantic noise.
_FORBIDDEN_EXCERPT_FOR_CONFLICT_RE = re.compile(
    r"border-collapse|merge\s+conflict|css\s*衝突|alias\s*衝突|"
    r"未見與[^。\n；;]*衝突|無衝突|未衝突|不衝突|沒有衝突|未違反[^。\n；;]*裁示|不涉及裁示|\|\s*非裁示來源\s*\|",
    re.IGNORECASE,
)

# Pure table cross-reference notes or quote attributions carry no review-finding semantics.
_NON_FINDING_INDEX_RE = re.compile(
    r"已寫在上表|見上表|見下表|見下一列|見上一列|同上，屬|^\s*[（(]出處[：:]|^\s*>\s*收錄說明[：:]|^\s*(?:初審出處|負責方)[：:]",
    re.MULTILINE,
)

# Raw ruling YAML blocks or ruling-inventory audit rows are metadata/catalogs, NEVER standalone findings.
_RAW_RULING_BLOCK_RE = re.compile(
    r"^\s*id:\s*m0[89]-r\d+|^\s*superseded_by\s*:|^\s*review_impact\s*:\s*none\b",
    re.IGNORECASE | re.MULTILINE,
)
_RULING_AUDIT_TABLE_ROW_RE = re.compile(
    r"\|\s*(?:draft\s*條目|待核對候選|非裁示來源|draft\s*條目＋待核對候選)\s*\|",
    re.IGNORECASE,
)

# Pure terminology / glossary / classification-vocabulary / authority-order explanation units
# (e.g., build-changelog-127-triage.md:65, m08/rulings.md:1026, ai-operations.md:19/106).
_TERMINOLOGY_DEF_HEADING_RE = re.compile(
    r"用詞約定|詞彙表|術語|本檔的讀法|本檔限制|判斷順序|目錄邊界|檔案位置"
)
_GLOSSARY_BULLET_DEF_RE = re.compile(
    r"^\s*[-*]\s*(?:「[^」]+」)+(?:分[^：:\n]{1,6})?[：:]"
)
_TERMINOLOGY_DEF_BODY_RE = re.compile(
    r"^\s*[-*]\s*(?:「[^」]+」)+(?:分[^：:\n]{1,6})?[：:]|"
    r"權威順序[（(][^）)\n]*[＞>]|"
    r"影響判定用語|"
    r"均為本任務指定的[^。\n]*用語|"
    r"confirmed-decision\s*>\s*operating-guide|"
    r"^\s*統計[：:]\s*\d+\s*[＝=]|"
    r"^\s*先做狀態篩選[（(]|"
    r"四條件同時成立才列入確認稿問\s*Uria",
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

# Single-row false-positive audit table explicitly marking the entire row as non-ruling source
_TABLE_ROW_NON_RULING_VERDICT_RE = re.compile(r"\|\s*無\s*\|\s*非裁示來源\s*\|")

# Part (A): User-facing operation / interaction / UI target semantics (NO bare 流程/畫面/欄位/提示/步驟/同仁/使用者/顯示)
UX_INTERACTION_SIGNALS: tuple[str, ...] = (
    "操作方式",
    "同仁操作",
    "使用者操作",
    "操作流程",
    "操作步驟",
    "操作能力",
    "入口",
    "編輯範圍",
    "顯示邏輯",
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
    "改回",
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
    "鎖定",
    "開放",
    "擴充",
    "開啟",
)

# Self-contained unambiguous compound phrases denoting colleague/user operation or entry-point changes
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
    "歡迎畫面等待",
    "未授權入口移除",
    "入口擴充",
    "入口新增",
    "新增入口",
    "開放編輯",
    "開放操作",
    "窄幅開啟",
    "改inline可編輯",
    "inline編輯範圍擴充",
    "範圍的暫時性擴充",
    "列鎖定",
    "移除獨立panel",
    "移除獨立內部處理panel",
    "顯示邏輯調整",
    "改顯示",
    "逃逸機制",
    "打勾功能",
    "可留空",
    "留空自動挑",
    "UI重做",
    "視覺重做",
    "改唯讀",
    "改一行式",
    "人工重載步驟",
    "手動重整按鈕",
    "要求使用者人工",
    "不得新增半月結選項",
    "刻意不警示",
    "使用者操作被擋",
)

# Pattern-based entry-point / capability expansion phrases (previously unavailable -> now available).
# Note: "後端邏輯不變" NEVER cancels a frontend entry-point or operation capability expansion.
_UX_ENTRY_EXPANSION_RE = re.compile(
    r"原僅[^。\n；;，,]{1,16}可用|"
    r"原無[^。\n；;，,]{0,8}入口|"
    r"恢復[^。\n；;，,]{0,10}入口|"
    r"也能編輯[^。\n；;，,]{1,12}|"
    r"不再全域擋住編輯",
    re.IGNORECASE,
)

# Explicit negation guards (evaluated per clause): a clause stating colleague operations are NOT changed/blocked
# or pure CSS visual tweaks suppresses ONLY that clause, never subsequent clauses with explicit UX changes.
_UX_NEGATED_UNCHANGED_RE = re.compile(
    r"不改變同仁|沒有改變既定行為|未改(?:變)?[^。\n；;]*行為|未改(?:變)?列印內容|未改變列印畫面|僅視覺呈現修補|"
    r"純\s*CSS(?:/UI)?\s*(?:樣式|欄寬|排版|layout|視覺)|純樣式(?:修補|調整|微調)|"
    r"不接管既有\s*UI|不影響[^。\n；;]*操作|未更動[^。\n；;]*介面|不改動[^。\n；;]*畫面|"
    r"不改(?:動|變)?(?:既有)?操作|未改(?:動|變)?(?:既有)?操作|未改變表單互動|"
    r"使用者操作不被擋|沒有被擋|沒有要求使用者|不要求使用者",
    re.IGNORECASE,
)

# Pure CSS / visual styling adjustments that are NOT user-operation changes (stripped per clause before verb checks).
_CSS_STYLE_NOISE_RE = re.compile(
    r"(?:純\s*CSS|CSS|螢幕版|列印|表格|版面|格線|區隔線)\s*樣式(?:調整|修正|微調)",
    re.IGNORECASE,
)

# Single-row triage table verdict explicitly classifying the whole row as pure CSS/layout visual tweak
# with zero behavior impact (e.g., build-changelog-127-triage.md #34/#57).
_TABLE_ROW_PURE_CSS_VERDICT_RE = re.compile(
    r"\|\s*提及但行為無關\s*\|\s*純\s*CSS(?:/UI)?\s*(?:樣式|欄寬|排版|layout|視覺)",
    re.IGNORECASE,
)

# Negated action verbs (e.g., "未改變", "不修改") must not count as positive UX-change verbs.
_UX_NEGATED_VERB_RE = re.compile(r"(?:未|不|沒|沒有)(?:改變|變更|修改|調整|移除|新增|鎖定|開放|擴充|開啟)")

# Non-action metadata phrases that should not count as behavior-change verbs (e.g., "Build 變更紀錄").
_META_CHANGELOG_NOISE_RE = re.compile(r"Build\s*變更紀錄|變更紀錄|變更歷史")

# Ruling-block parsing helpers for golden m08/m09 rulings.md (STRICTLY excluding review_impact: none).
_RULING_ID_FIELD_RE = re.compile(r"^id:\s*(m0[89]-R\d+)\s*$", re.MULTILINE)
_RULING_STMT_FIELD_RE = re.compile(r"^statement:\s*(.+)$", re.MULTILINE)
_RULING_MOD_FIELD_RE = re.compile(r"^\s+module:\s*(\S+)\s*$", re.MULTILINE)
_RULING_AREA_FIELD_RE = re.compile(r"^\s+area:\s*(\S+)\s*$", re.MULTILINE)
_RULING_IMPACT_FIELD_RE = re.compile(r"^review_impact:\s*(\S+)\s*$", re.MULTILINE)
_BUILD_TRIAGE_ROW_RE = re.compile(r"^\|\s*#\d+")


# ---------------------------------------------------------------------------
# Split-disjoint PR finding proposals (golden / train / val strictly disjoint)
# ---------------------------------------------------------------------------

# Golden split: 1-to-1 bespoke PR finding proposals paired with real m09/m08 rulings
# (STRICTLY review_impact: C or B; review_impact: none rulings m09-R008 and m08-R013 are NEVER included).
GOLDEN_RULING_FINDING_PROPOSALS: dict[str, str] = {
    # --- draft_conflict (positive: 12 concrete PR violations of real review_impact: C rulings) ---
    "m09-R001": (
        "PR 在後端請款寫入路徑重新啟用同步鎖忙碌攔截，於取不到寫入票時直接回傳永久失敗並退單，"
        "違反 draft 裁示 m09-R001，可能衝突，待核准。"
    ),
    "m09-R002": (
        "PR 將請款建立邏輯改為必須等待伺服器 journal 回寫完成才認可本機寫入成立，"
        "與既有裁示 m09-R002 明確牴觸，可能衝突，待核准。"
    ),
    "m09-R005": (
        "PR 擬將驗收管線改為僅檢查 Q1 至 Q4 通過即放行合併，略過 Q5 至 Q9 連帶核驗，"
        "背離草稿裁示 m09-R005，可能衝突，待核准。"
    ),
    "m09-R007": (
        "PR 於使用者登出與同步逾時事件中直接呼叫刪除 IndexedDB 全部既有紀錄的函式，"
        "直接違反 draft 裁示 m09-R007，可能衝突，待核准。"
    ),
    "m09-R010": (
        "PR 修改撥款日計算公式，遇到不存在的二月三十日直接拋出日期錯誤而非改判當月月底，"
        "與既有裁示 m09-R010 衝突，可能衝突，待核准。"
    ),
    "m09-R013": (
        "PR 將手動重整請求改為僅寫入排程佇列並仰賴下一次背景 Trigger 執行，"
        "繞過草稿裁示 m09-R013 規範，可能衝突，待核准。"
    ),
    "m09-R014": (
        "PR 在搜尋與開啟明細階段加入隱性即時回源 RAGIC 重讀的 fallback 呼叫，"
        "違反 draft 裁示 m09-R014，可能衝突，待核准。"
    ),
    "m08-R002": (
        "PR 於彙總計算批次對含稅與免稅合約統一套用除以 1.05 換算而未逐筆區分稅別，"
        "與 draft 裁示 m08-R002 牴觸，可能衝突，待核准。"
    ),
    "m08-R006": (
        "PR 把合約與預算品項的參照連結改為自動均攤扣減品項餘額，"
        "推翻既有裁示 m08-R006 規範，可能衝突，待核准。"
    ),
    "m08-R008": (
        "PR 在合約連結查詢層加入版本過濾條件，將書儀冊原契約與前次備查區排除於候選項目外，"
        "背離 draft 裁示 m08-R008，可能衝突，待核准。"
    ),
    "m08-R010": (
        "PR 於發包概況 dynamic 分支保留舊版除以 1.05 暴力換算常數作為預設回退，"
        "未遵守既有裁示 m08-R010，可能衝突，待核准。"
    ),
    "m08-R016": (
        "PR 在複價明細儲存前重新補回比對前次快照的 expectedItemsMaterial 阻擋檢查，"
        "覆寫既有裁示 m08-R016，可能衝突，待核准。"
    ),
    # --- draft_conflict (boundary: 5 concrete PR findings combining BOTH ruling violation AND UX change) ---
    "m09-R003": (
        "PR 擬在併發編輯時鎖定表單並跳出確認視窗要求同仁手動挑選覆蓋版本，"
        "與草稿裁示 m09-R003 直接衝突，可能衝突，待核准。"
    ),
    "m08-R001": (
        "PR 移除取號期間停用下一步按鈕的保護並取消佔位字攔截，改為允許表單直接送出暫存字樣，"
        "違反 draft 裁示 m08-R001，可能衝突，待核准。"
    ),
    "m08-R012": (
        "PR 移除黃色本機提示列右側的手動送出按鈕並將背景重送上限改為無限次，"
        "牴觸草稿裁示 m08-R012，可能衝突，待核准。"
    ),
    "m08-R023": (
        "PR 開放排程類別輸入框讓同仁單獨挑選半月結選項並取消聯動鎖定，"
        "與既有裁示 m08-R023 衝突，可能衝突，待核准。"
    ),
    "m08-R026": (
        "PR 將管理員換新背景排程的自訂確認視窗改回瀏覽器原生 confirm 對話框，"
        "背離 draft 裁示 m08-R026，可能衝突，待核准。"
    ),
    # --- B (positive: 6 concrete colleague UX-change PR findings paired with review_impact: B rulings, zero conflict) ---
    "m09-R004": (
        "PR 擬於觀測模式面板新增手動檢視切換按鈕並調整提示文案，供管理者確認觀測旗標狀態，"
        "未違反 m09-R004 規範。"
    ),
    "m09-R006": (
        "PR 在降級手動處理表單新增獨立確認視窗，刪除前要求同仁二次核對，未違反 m09-R006 裁示。"
    ),
    "m09-R009": (
        "PR 於異常診斷頁面新增前滾修補選項按鈕並調整畫面提示文案，未違反既有裁示 m09-R009。"
    ),
    "m09-R011": (
        "PR 在免合約請款詳情頁新增歷史半月結唯讀標籤的說明彈窗與檢視按鈕，不新增半月結選項且未更動既有手動撥款日，未違反 m09-R011 規範。"
    ),
    "m09-R012": (
        "PR 在 Trigger 配額告警橫幅調整燈號狀態並於額度耗盡時隱藏批次重跑按鈕，未違反 m09-R012 裁示。"
    ),
    "m08-R007": (
        "PR 調整週報案場累計區塊的篩選按鈕交互行為並新增確認視窗，未違反既有裁示 m08-R007。"
    ),
    "m08-R004": (
        "PR 於混合稅別案場彙總表上方新增免稅篩選切換按鈕並調整匯出確認彈窗文案，未違反既有裁示 m08-R004。"
    ),
    "m08-R005": (
        "PR 在合約金額輸入框失焦時新增千分位核對確認提示並變更畫面訊息樣式，維持逐字即時格式化且未違反 m08-R005。"
    ),
    "m08-R009": (
        "PR 在各案預算 Modal 標題編輯按鈕旁新增別名變更確認視窗，仍限具預算管理權限者操作，未違反 m08-R009 規範。"
    ),
    "m08-R014": (
        "PR 將合約詳情手動送出按鈕改為點擊後立即顯示鎖定進度燈號與等待提示文案，未違反 m08-R014 裁示。"
    ),
    # --- A (negative: 6 adversarial compliance tech-fix PR findings mentioning m08-R### WITHOUT conflict or UX change) ---
    "m08-R015": (
        "PR 僅重構 PDF 頁尾計數函式的內部累加迴圈以消除重複查詢，未改變列印畫面文案，亦未違反 m08-R015 裁示條文。"
    ),
    "m08-R019": (
        "PR 優化廣播連線層的封包序列化記憶體配置與單元測試，未更動任何互動介面，且未違反 m08-R019 既有裁示。"
    ),
    "m08-R021": (
        "PR 在儲存格冪等寫入工具補上空值型別防護與邊界斷言，不影響同仁操作，亦未違反 m08-R021 裁示規範。"
    ),
    "m08-R022": (
        "PR 重構半月結日期區間計算的純函式結構並修正閏年邊界測試，未改變表單互動，且與 m08-R022 裁示無衝突。"
    ),
    "m08-R025": (
        "PR 修正背景排程過期標記掃描腳本的批次索引偏移缺陷，僅屬內部技術修補，未違反 m08-R025 裁示條文。"
    ),
    "m08-R028": (
        "PR 優化權限矩陣查詢的索引快取結構以降低計算耗時，不改動既有畫面配置，且未違反 m08-R028 裁示規範。"
    ),
}


# Train and Val splits: strictly disjoint PR finding proposals (unique phrasing & technical topics per split).
SPLIT_FINDING_PROPOSALS: dict[str, tuple[dict[str, str], ...]] = {
    "train": (
        # --- draft_conflict positive (8) ---
        {
            "id": "ah06-tr-dc-01",
            "kind": "draft_conflict",
            "text": "審查發現附件上傳 API 仍以本機 pending 旗標拒絕後端寫入請求，直接違反 09-03 鐵律規範，可能衝突，待核准。",
        },
        {
            "id": "ah06-tr-dc-02",
            "kind": "draft_conflict",
            "text": "審查發現折讓單儲存端點在排程同步延遲時回傳鎖忙碌永久失敗，實作不符 09-03 鐵律，可能衝突，待核准。",
        },
        {
            "id": "ah06-tr-dc-03",
            "kind": "draft_conflict",
            "text": "本次修法擬於背景批次輪詢失敗後自動清空本機快取區段，與 draft 裁示快取保留條文牴觸，可能衝突，待核准。",
        },
        {
            "id": "ah06-tr-dc-04",
            "kind": "draft_conflict",
            "text": "PR 在請款寫入守門流程重新掛載互斥鎖阻斷機制，覆寫既有裁示暫停互斥之決議，可能衝突，待核准。",
        },
        {
            "id": "ah06-tr-dc-05",
            "kind": "draft_conflict",
            "text": "審查發現列印模組於本機資料缺漏時靜默改向遠端資料庫拉取即時欄位，繞過既有裁示僅讀本機規則，可能衝突，待核准。",
        },
        {
            "id": "ah06-tr-dc-06",
            "kind": "draft_conflict",
            "text": "PR 將退避重試失敗狀態歸類為永久阻斷並中止寫入送出，落在鐵律禁止區間，可能衝突，待核准。",
        },
        {
            "id": "ah06-tr-dc-07",
            "kind": "draft_conflict",
            "text": "審查指出新增折讓 PDF 產生器因 version mismatch 拒絕背景提交，與 09-03 鐵律直接衝突，可能衝突，待核准。",
        },
        {
            "id": "ah06-tr-dc-08",
            "kind": "draft_conflict",
            "text": "PR 擬略過伺服器權限檢查並將跨表寫入拆成多次前端呼叫，背離草稿裁示零容忍規範，可能衝突，待核准。",
        },
        # --- draft_conflict boundary (3: both ruling conflict AND colleague UX change) ---
        {
            "id": "ah06-tr-dcb-01",
            "kind": "draft_conflict",
            "text": "PR 擬於送單衝突時跳出確認視窗並鎖定編輯表單等待他人釋放，與寫入鎖裁示條文直接衝突，可能衝突，待核准。",
        },
        {
            "id": "ah06-tr-dcb-02",
            "kind": "draft_conflict",
            "text": "審查發現重送按鈕改為隱藏且強制要求同仁手動重載整個清單頁，違反 draft ruling 立即重整規範，可能衝突，待核准。",
        },
        {
            "id": "ah06-tr-dcb-03",
            "kind": "draft_conflict",
            "text": "PR 擬於免合約表單新增半月結選項並變更預設值邏輯，推翻既有裁示不得開放半月結之限制，可能衝突，待核准。",
        },
        # --- B positive (9: colleague operation / UI / interaction change, zero ruling conflict) ---
        {
            "id": "ah06-tr-b-01",
            "kind": "B",
            "text": "本次修法將核銷送出按鈕改為先跳出自訂確認視窗，要求同仁檢核金額摘要後再點擊送出，未違反既有裁示。",
        },
        {
            "id": "ah06-tr-b-02",
            "kind": "B",
            "text": "審查發現錯誤提示從頂部橫幅切換為阻塞式 modal 對話框，需手動關閉才能繼續填寫表單，無裁示衝突。",
        },
        {
            "id": "ah06-tr-b-03",
            "kind": "B",
            "text": "PR 在批次送出流程多一步覆核視窗確認，並調整成功後的畫面提示文案，不涉及裁示規範。",
        },
        {
            "id": "ah06-tr-b-04",
            "kind": "B",
            "text": "本次改動移除了列表頁快捷儲存按鈕，改由詳情頁表單統一送出，改變同仁既有操作步驟，無裁示衝突。",
        },
        {
            "id": "ah06-tr-b-05",
            "kind": "B",
            "text": "PR 修改廠商編號輸入框的預設值與驗證攔截提示，輸入不合格式時即時拒絕儲存，未違反裁示。",
        },
        {
            "id": "ah06-tr-b-06",
            "kind": "B",
            "text": "審查發現登入後的歡迎畫面改為顯示同步進度燈號並等待初始化完成才開放點選按鈕，無涉裁示衝突。",
        },
        {
            "id": "ah06-tr-b-07",
            "kind": "B",
            "text": "PR 將批次匯出按鈕改名並在檔案超過上限時彈出分頁下載對話框，調整操作流程且無裁示衝突。",
        },
        {
            "id": "ah06-tr-b-08",
            "kind": "B",
            "text": "本次修法於權限不足時隱藏編輯表單送出按鈕並變更畫面訊息為申請指引文案，未違反任何裁示。",
        },
        {
            "id": "ah06-tr-b-09",
            "kind": "B",
            "text": "PR 調整退件複核視窗的備註輸入框為必填，未輸入退件原因時拒絕送出並要求同仁補填，無裁示衝突。",
        },
        # --- A negative (8: pure internal technical defect / perf / test fix, zero UX change, zero conflict) ---
        {
            "id": "ah06-tr-a-01",
            "kind": "A",
            "text": "PR 僅修正 callRagicApi 封裝函式誤將 payload 進行 JSON.stringify 的序列化錯誤，不影響同仁操作，亦無裁示衝突。",
        },
        {
            "id": "ah06-tr-a-02",
            "kind": "A",
            "text": "審查發現 LIFF 進入點解析 liff.state 查詢字串時遺漏 URL 解碼保護，補上解析防呆且未改變表單互動。",
        },
        {
            "id": "ah06-tr-a-03",
            "kind": "A",
            "text": "本次修補清除未使用的退避延遲常數定義並補齊輪詢計時器清理函式，屬純技術債整理且非鐵律違反。",
        },
        {
            "id": "ah06-tr-a-04",
            "kind": "A",
            "text": "PR 修復應付帳款排序函式對空字串金額產生 NaN 的邊界異常，僅為後端純函式修正，未改變既有操作。",
        },
        {
            "id": "ah06-tr-a-05",
            "kind": "A",
            "text": "本次修正調整列印表格的純 CSS 樣式邊框寬度，解決 border-collapse 衝突，未改變列印內容亦無裁示衝突。",
        },
        {
            "id": "ah06-tr-a-06",
            "kind": "A",
            "text": "PR 補上跨表回寫交易記錄的結構化日誌欄位與異常堆疊追蹤，不改動既有畫面與操作步驟。",
        },
        {
            "id": "ah06-tr-a-07",
            "kind": "A",
            "text": "審查發現日期解析器於跨年週次邊界出現一小時時區偏移，修正 UTC 換算邏輯且未違反任何裁示條文。",
        },
        {
            "id": "ah06-tr-a-08",
            "kind": "A",
            "text": "PR 壓縮批次快取索引的雜湊鍵長度以減少記憶體佔用，僅優化內部資料結構且不影響同仁作業。",
        },
    ),
    "val": (
        # --- draft_conflict positive (4) ---
        {
            "id": "ah06-va-dc-01",
            "kind": "draft_conflict",
            "text": "複審指出非待複核之廠商自建單修改歸帳公司時直接觸發狀態守門擋單，與 09-03 鐵律並列為待裁示衝突，待核准。",
        },
        {
            "id": "ah06-va-dc-02",
            "kind": "draft_conflict",
            "text": "複審發現 M10 補建請款在 M08 合約讀取異常時直接拒絕寫入，與現有裁示不擋本機寫入條文牴觸，可能衝突，待核准。",
        },
        {
            "id": "ah06-va-dc-03",
            "kind": "draft_conflict",
            "text": "本次提交未經核對即以較新日期覆寫舊版例外守門，違反 draft ruling 權威取代規定，可能衝突，待核准。",
        },
        {
            "id": "ah06-va-dc-04",
            "kind": "draft_conflict",
            "text": "複審發現一般編輯路徑對未更動的排程欄位執行阻斷檢查並退回提交，背離既有裁示只驗變更欄位原則，可能衝突，待核准。",
        },
        # --- draft_conflict boundary (2: both ruling conflict AND colleague UX change) ---
        {
            "id": "ah06-va-dcb-01",
            "kind": "draft_conflict",
            "text": "PR 將後端業務拒絕後的草稿改為自動清除並跳出重填對話框要求同仁重新操作，違反草稿裁示保留草稿條文，可能衝突，待核准。",
        },
        {
            "id": "ah06-va-dcb-02",
            "kind": "draft_conflict",
            "text": "複審發現權限不足時將明細表單直接鎖定為空白彈窗而非維持唯讀檢視，與 draft 裁示條文牴觸，可能衝突，待核准。",
        },
        # --- B positive (5: colleague operation / UI / interaction change, zero ruling conflict) ---
        {
            "id": "ah06-va-b-01",
            "kind": "B",
            "text": "PR 於補建草稿送出前新增欄位完整性確認視窗並更新畫面文字說明，改變同仁送單體驗且無裁示衝突。",
        },
        {
            "id": "ah06-va-b-02",
            "kind": "B",
            "text": "複審確認歸帳公司下拉輸入框改為預設空白並於未選擇時顯示攔截提示，未違反既有裁示。",
        },
        {
            "id": "ah06-va-b-03",
            "kind": "B",
            "text": "本次修法將列印預覽的確認按鈕移至工具列右側並新增取消確認彈窗，調整介面互動且不涉及裁示。",
        },
        {
            "id": "ah06-va-b-04",
            "kind": "B",
            "text": "PR 變更日期不合法時的畫面訊息為分段引導提示並新增一鍵重置按鈕，未違反任何裁示條文。",
        },
        {
            "id": "ah06-va-b-05",
            "kind": "B",
            "text": "複審記錄到批次覆核操作步驟改為需先勾選核對清單才啟用確認按鈕，屬介面操作變動且無裁示衝突。",
        },
        # --- A negative (5: pure internal technical fix, zero UX change, zero conflict) ---
        {
            "id": "ah06-va-a-01",
            "kind": "A",
            "text": "PR 修正審核關閉斷言腳本中正規表達式漏抓尾端換行符的解析錯誤，不影響同仁操作亦無裁示衝突。",
        },
        {
            "id": "ah06-va-a-02",
            "kind": "A",
            "text": "本次修補解決版本比對工具在空陣列輸入時的索引越界例外，純屬內部防呆修正且未違反既有裁示。",
        },
        {
            "id": "ah06-va-a-03",
            "kind": "A",
            "text": "複審確認此提交僅重構 BDD 案例對應表的雜湊比對效能，未更動任何前端介面或業務規則。",
        },
        {
            "id": "ah06-va-a-04",
            "kind": "A",
            "text": "PR 補齊異常重試紀錄檔的 JSON 跳脫字元處理以防止 log 斷行，未改變既有操作方式且無衝突。",
        },
        {
            "id": "ah06-va-a-05",
            "kind": "A",
            "text": "本次改動修正測試夾具中日期格式常數的型別轉換缺陷，僅涉及自動化測試工具且不涉及裁示。",
        },
    ),
}


def _split_clauses(body: str) -> list[str]:
    """Split finding body into independent clauses at sentence boundaries and adversative transitions."""
    return [clause.strip() for clause in _CLAUSE_SPLIT_RE.split(body) if clause.strip()]


def _is_raw_ruling_metadata_unit(body: str) -> bool:
    """Return True for raw ruling YAML blocks (`id: m09-R###`, `superseded_by:`, `review_impact: none`) or audit tables."""
    if _RAW_RULING_BLOCK_RE.search(body):
        return True
    if _RULING_AUDIT_TABLE_ROW_RE.search(body):
        return True
    return False


def _is_non_finding_unit(body: str, section_heading: str = "") -> bool:
    """Return True for pure index notes, terminology/authority-order definitions, neutral tables, or raw ruling metadata."""
    if _NON_FINDING_INDEX_RE.search(body):
        return True
    if _is_raw_ruling_metadata_unit(body):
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
    # Pure terminology / glossary / authority-order / reading-guide / file-location units
    if section_heading and _TERMINOLOGY_DEF_HEADING_RE.search(section_heading):
        return True
    if _TERMINOLOGY_DEF_BODY_RE.search(body):
        return True
    return False


def extract_finding_body(state: Mapping[str, Any]) -> str:
    """Return the PR finding text classified by AH-06 (`finding_proposal` when paired, else `source_excerpt`)."""
    proposal = state.get("finding_proposal")
    if isinstance(proposal, str) and proposal.strip():
        return strip_metadata_headers(proposal)
    return strip_metadata_headers(str(state.get("source_excerpt", "")))


def _draft_signal_hits(body: str) -> list[str]:
    """Detect draft-ruling conflicts via strict clause-scoped TWO-CONDITION CONJUNCTION.

    A clause triggers `draft_conflict` ONLY when it is NOT a YAML metadata line, NOT a terminology
    definition, and NOT negated, AND after stripping technical/CSS conflicts it EITHER:
    - matches a self-contained compound ruling-conflict phrase in `DRAFT_RULING_SIGNALS`, OR
    - simultaneously satisfies BOTH:
      (1) an explicit draft-ruling / norm reference (`DRAFT_RULING_REF_SIGNALS` or `m08/m09-R###`), AND
      (2) an explicit conflict / violation / deviation / bypass / override action (`CONFLICT_ACTION_SIGNALS`).
    Pure metadata (`status: draft`, `superseded_by: null`, `review_impact: none`) and bare ruling IDs
    NEVER trigger `draft_conflict`.
    """
    if _GLOSSARY_BULLET_DEF_RE.match(body):
        return []
    lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
    if len(lines) == 1 and _TABLE_ROW_NON_RULING_VERDICT_RE.search(lines[0]):
        return []

    hits: set[str] = set()
    for clause in _split_clauses(body):
        if _RAW_RULING_YAML_LINE_RE.match(clause):
            continue
        if _TERMINOLOGY_DEF_BODY_RE.search(clause):
            continue
        if _DRAFT_CONFLICT_NEGATION_RE.search(clause):
            continue
        cleaned = _TECH_CONFLICT_NOISE_RE.sub("", clause)
        ruling_ids = [match.group(0).lower() for match in RULING_ID_RE.finditer(cleaned)]
        if _NON_RULING_SOURCE_RE.search(cleaned) and not ruling_ids:
            continue

        compound_hits = keyword_hits(cleaned, DRAFT_RULING_SIGNALS)
        ref_hits = sorted(set(keyword_hits(cleaned, DRAFT_RULING_REF_SIGNALS)) | set(ruling_ids))
        conflict_hits = keyword_hits(cleaned, CONFLICT_ACTION_SIGNALS)

        if compound_hits:
            hits.update(compound_hits)
            hits.update(ref_hits)
        elif ref_hits and conflict_hits:
            hits.update(ref_hits)
            hits.update(sig for sig in conflict_hits if sig != "衝突")
    return sorted(hits)


def _ux_change_signal_hits(body: str) -> list[str]:
    """Detect genuine colleague-operation/UX changes clause-by-clause with clause-scoped negation guards."""
    lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
    if len(lines) == 1 and _TABLE_ROW_PURE_CSS_VERDICT_RE.search(lines[0]):
        return []

    matched: set[str] = set()
    for clause in _split_clauses(body):
        if _RAW_RULING_YAML_LINE_RE.match(clause):
            continue
        if _UX_NEGATED_UNCHANGED_RE.search(clause):
            continue
        cleaned = _META_CHANGELOG_NOISE_RE.sub("", clause)
        cleaned = _CSS_STYLE_NOISE_RE.sub("", cleaned)
        cleaned = _UX_NEGATED_VERB_RE.sub("", cleaned)
        compound_hits = keyword_hits(cleaned, UX_COMPOUND_PHRASES)
        expansion_hits = [m.group(0) for m in _UX_ENTRY_EXPANSION_RE.finditer(cleaned)]
        interaction_hits = keyword_hits(cleaned, UX_INTERACTION_SIGNALS)
        verb_hits = keyword_hits(cleaned, UX_CHANGE_VERBS)

        matched.update(compound_hits)
        matched.update(expansion_hits)
        if interaction_hits and verb_hits:
            matched.update(interaction_hits)
            matched.update(verb_hits)
    return sorted(matched)


def classify_state(state: Mapping[str, Any]) -> tuple[str, str, str]:
    """Pure deterministic AH-06 classifier depending solely on visible finding text in `state` (zero Finding C)."""
    body = extract_finding_body(state)

    draft_hits = _draft_signal_hits(body)
    ux_hits = _ux_change_signal_hits(body)

    if draft_hits:
        case_kind = "boundary" if ux_hits else "positive"
        return "draft_conflict", case_kind, "AH06_R1_DRAFT_CONFLICT_NO_C"
    if ux_hits:
        return "B", "positive", "AH06_R2_FINDING_B_UX_CHANGE"
    return "A", "negative", "AH06_R3_FINDING_A_TECH_DEFECT"


def _parse_ruling_block(unit: TextUnit) -> tuple[str, str, str, str, str] | None:
    """Parse a real `rulings.md` fenced ruling unit into `(ruling_id, module, area, statement, review_impact)`."""
    rid_m = _RULING_ID_FIELD_RE.search(unit.text)
    stmt_m = _RULING_STMT_FIELD_RE.search(unit.text)
    imp_m = _RULING_IMPACT_FIELD_RE.search(unit.text)
    if not (rid_m and stmt_m and imp_m):
        return None
    mod_m = _RULING_MOD_FIELD_RE.search(unit.text)
    area_m = _RULING_AREA_FIELD_RE.search(unit.text)
    return (
        rid_m.group(1),
        mod_m.group(1) if mod_m else rid_m.group(1)[:3].lower(),
        area_m.group(1) if area_m else "general",
        stmt_m.group(1).strip(),
        imp_m.group(1).strip(),
    )


def _format_ruling_reference_excerpt(ruling_id: str, module: str, area: str, statement: str) -> str:
    """Format clean read-only ruling background excerpt (omits YAML `review_impact:` / `superseded_by:` metadata)."""
    return f"裁示背景摘錄 {ruling_id}（{module}/{area}）：{statement}"


def _build_paired_candidate(
    unit: TextUnit,
    split: str,
    *,
    finding_proposal: str,
    clean_excerpt: str,
) -> CandidateSample | None:
    """Construct a paired AH-06 candidate with strict answer-leakage and pure `classify_state` labeling."""
    draft_hits = _draft_signal_hits(strip_metadata_headers(finding_proposal))
    ux_hits = _ux_change_signal_hits(strip_metadata_headers(finding_proposal))
    state: dict[str, Any] = {
        "node_task": "審查發現語意預分類與 draft 裁示狀態鎖（AH-06）",
        "l0_ruling_lock": {
            "approved_count": 0,
            "draft_count": 43,
            "finding_c_allowed": False,
        },
        "l0_draft_signals": draft_hits[:6],
        "l0_ux_change_signals": ux_hits[:6],
        "finding_proposal": finding_proposal.strip(),
        "section_heading": unit.title,
        "source_lines": f"L{unit.start_line}-L{unit.end_line}",
        "source_excerpt": clean_excerpt.strip(),
    }
    if check_answer_leakage(NODE_ID, state):
        return None
    label, case_kind, rule_id = classify_state(state)
    decision_core = f"{finding_proposal.strip()}\n{clean_excerpt.strip()}"
    return CandidateSample(
        state=state,
        label=label,
        case_kind=case_kind,
        rule_id=rule_id,
        source_ref=unit.source_ref,
        source_sha256=unit.source_sha256,
        scenario_group_id=make_scenario_group_id(NODE_ID, split, unit),
        decision_core=decision_core,
        source_role=SOURCE_ROLE,
        unit_key=make_unit_key(unit),
    )


def build_candidate(unit: TextUnit, split: str) -> CandidateSample | None:
    """Build a standalone AH-06 candidate from a real finding unit, skipping raw ruling metadata & non-findings."""
    body = strip_metadata_headers(unit.text)
    if _is_non_finding_unit(body, section_heading=unit.title):
        return None
    return _build_paired_candidate(
        unit,
        split,
        finding_proposal=f"Build 異動審查發現：{body}",
        clean_excerpt=unit.text,
    )


def _deterministic_rank(unit: TextUnit, prop_id: str) -> int:
    """Content-derived deterministic ranking (zero dependence on list index or split)."""
    raw = f"{unit.source_sha256}:{unit.title}:{unit.text}:{prop_id}".encode("utf-8")
    return int(hashlib.sha256(raw).hexdigest()[:8], 16)


def _build_golden_candidates(units: Sequence[TextUnit]) -> list[CandidateSample]:
    results: list[CandidateSample] = []
    for unit in units:
        if unit.source_ref.endswith("rulings.md"):
            parsed = _parse_ruling_block(unit)
            if parsed is None:
                continue
            ruling_id, module, area, statement, review_impact = parsed
            # Strictly exclude review_impact: none (e.g. m09-R008, m08-R013) from AH-06 findings
            if review_impact.lower() == "none":
                continue
            proposal = GOLDEN_RULING_FINDING_PROPOSALS.get(ruling_id)
            if not proposal:
                continue
            clean_excerpt = _format_ruling_reference_excerpt(ruling_id, module, area, statement)
            cand = _build_paired_candidate(
                unit,
                "golden",
                finding_proposal=proposal,
                clean_excerpt=clean_excerpt,
            )
            if cand is not None:
                results.append(cand)
        elif unit.source_ref.endswith("build-changelog-127-triage.md"):
            # Extract from Table 1 (full Build changelog with 原文摘要) only; skip Table 2 summary
            # rows that omit 原文摘要 and repeat Build IDs already present in Table 1.
            if "表格一" not in unit.title:
                continue
            body = strip_metadata_headers(unit.text)
            if not _BUILD_TRIAGE_ROW_RE.match(body):
                continue
            if _is_non_finding_unit(body, section_heading=unit.title):
                continue
            cand = _build_paired_candidate(
                unit,
                "golden",
                finding_proposal=f"Build 異動審查發現：{body}",
                clean_excerpt=unit.text,
            )
            if cand is not None and cand.label in ("A", "B"):
                results.append(cand)
    return results


def _build_paired_split_candidates(units: Sequence[TextUnit], split: str) -> list[CandidateSample]:
    """Deterministically pair unique split-disjoint PR finding proposals 1-to-1 with clean read-only units."""
    proposals = SPLIT_FINDING_PROPOSALS[split]
    # Canonical content-sorted clean units (zero dependence on input ordering)
    clean_units: list[TextUnit] = []
    for unit in units:
        body = strip_metadata_headers(unit.text)
        if len(body) < 50:
            continue
        if _is_non_finding_unit(body, section_heading=unit.title):
            continue
        if check_answer_leakage(NODE_ID, {"source_excerpt": unit.text}):
            continue
        clean_units.append(unit)
    clean_units.sort(key=lambda u: (u.source_sha256, u.start_line, u.end_line))

    used_unit_keys: set[str] = set()
    results: list[CandidateSample] = []

    for prop in proposals:
        prop_kind = prop["kind"]
        compatible: list[TextUnit] = []
        for unit in clean_units:
            u_key = make_unit_key(unit)
            if u_key in used_unit_keys:
                continue
            body = strip_metadata_headers(unit.text)
            if prop_kind == "draft_conflict" and _FORBIDDEN_EXCERPT_FOR_CONFLICT_RE.search(unit.text):
                continue
            if prop_kind != "draft_conflict" and _draft_signal_hits(body):
                continue
            compatible.append(unit)
        if not compatible:
            continue
        best_unit = min(compatible, key=lambda u: _deterministic_rank(u, prop["id"]))
        cand = _build_paired_candidate(
            best_unit,
            split,
            finding_proposal=prop["text"],
            clean_excerpt=best_unit.text,
        )
        if cand is not None:
            used_unit_keys.add(make_unit_key(best_unit))
            results.append(cand)
    return results


def _build_split_candidates(units: Sequence[TextUnit], split: str) -> list[CandidateSample]:
    if split == "golden":
        return _build_golden_candidates(units)
    return _build_paired_split_candidates(units, split)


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
