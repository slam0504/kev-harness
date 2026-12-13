"""L1 Extractor for AH-07 (問 Uria 四條件門檻與「資訊 vs 裁示」篩選: Noul true / false).

Node Contract
-------------
- Node ID: `AH-07` (`ai_harness`, tier=`L1`, primitive=`noul`, threshold=`0.80`, fallback=`L2_llm`)
- Source Role: `paired_target_and_excerpt`（真實唯讀來源摘錄與各 split 互斥之 L0 查核／分流案件配對，
  標籤完全由模型可見 `state` 經四條件嚴格合取 `c1 AND c2 AND c3 AND c4` 決定，零序號或 split 依賴）。
- Purpose: 依 `@ai-harness/skills/shared/ai-operations.md`「問 Uria 門檻」四條件同時成立才輸出 `true`：
  1. 條件 1 (`c1_exhaustive_search_unresolved`)：已先窮舉查核既有規劃書／裁示／change-plans／會議紀錄／
     程式碼檔頭 Build 變更紀錄後仍查無明確答案（unresolved gap）。
  2. 條件 2 (`c2_blocking_impact`)：明確阻塞同仁完成工作或目前驗收／審查／決策進度（不可為一般背景或目錄說明）。
  3. 條件 3 (`c3_beyond_ai_needs_uria`)：屬求救情境之一（連 Codex 都判不出的純技術、跨模組設計決策、
     UX 主觀偏好、安全／權限／資料覆蓋風險，或資訊僅存於 Uria 端）超出 AI 可由程式碼與已核准文件自行推論範圍，
     需 Uria 提供資訊或裁示；單純出現人名 `Uria` 絕不構成條件 3。
  4. 條件 4 (`c4_not_already_ruled_or_exempt`)：非已裁示、已入庫定案、已上線且無爭議、免升級條款，
     且摘錄非純目錄用途表或既有治理規格說明。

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
`classify_state(state)` 對 `state` 中所有可見欄位（`issue_summary`、`l0_search_audit`、
`blocking_assessment`、`escalation_scope_note`、`section_heading`、`source_excerpt`）分別判定四條件，
與序號或 split 完全無關：
- `AH07_R1_ALL_FOUR_CONDITIONS_MET`: `c1 and c2 and c3 and c4` 全部成立 → `label = "true"` (`positive`)。
- `AH07_R2_MISSING_CONDITION_NO_ESCALATE`: 四條件未同時成立，但前三個升級條件命中至少兩項（缺任一條件的
  近失邊界例，例如尚未窮舉搜尋、不阻塞驗收、AI 可自行驗證或已有既定裁示）→ `label = "false"` (`boundary`)。
- `AH07_R3_NON_ESCALATION_DOC_OR_KNOWN`: 其餘一般目錄說明（含提及 `Uria` 但無未決阻塞議題之條目）、
  治理規範、已入庫裁示或背景說明 → `label = "false"` (`negative`)。
"""

from __future__ import annotations

import hashlib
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
SOURCE_ROLE = "paired_target_and_excerpt"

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
            "依據問 Uria 四條件門檻（AH-07，須四條件同時成立才輸出 true）："
            "(1) 已窮盡搜尋規劃書／裁示／change-plans／會議紀錄／程式碼檔頭 Build 變更紀錄仍查無明確答案；"
            "(2) 明確阻塞同仁完成工作或目前驗收／審查／決策進度（非一般背景或目錄說明）；"
            "(3) 屬求救情境之一（連 Codex 都判不出的純技術、跨模組設計決策、UX 主觀偏好、安全／權限／資料覆蓋風險，"
            "或資訊僅存於 Uria 端）超出 AI 可由程式碼與已核准文件自行推論範圍，需 Uria 提供資訊或裁示；"
            "(4) 非已裁示、已入庫定案、已上線且無爭議或免升級條款。"
            "判斷本議題是否四條件同時成立而應列入確認稿問 Uria。"
        ),
        "criteria": {
            "false": "缺四條件任一（未窮盡搜尋、不阻塞工作或驗收、AI 可自行驗證、已裁示／已上線無爭議，或僅為提及 Uria 之目錄／治理說明），不得升格為確認稿",
            "true": "四條件同時成立，須列入確認稿並區分「請 Uria 提供資訊」或「請 Uria 裁示」",
        },
    }
}

# Condition 1: Exhaustive search across plans/rulings/change-plans/meetings/Build logs found no answer
C1_SEARCH_EVIDENCE: tuple[str, ...] = (
    "窮盡搜尋",
    "已窮盡搜尋",
    "已窮舉查核",
    "窮舉查核",
    "已完成全量檢索",
    "已遍查",
    "遍查既有",
    "全量查核",
    "已檢索規劃書",
    "已逐一查核",
    "已查遍",
    "已搜尋規劃書",
    "已核對規劃書",
    "已清查",
    "完整翻查",
    "全數檢索",
)

C1_UNRESOLVED_EVIDENCE: tuple[str, ...] = (
    "查無",
    "無明確答案",
    "ruling_not_found",
    "未找到對應",
    "命中為零",
    "無任何紀錄",
    "無既定答案",
    "無對應結論",
    "找不到",
    "缺口",
    "待裁示",
    "待確認",
    "未定案",
    "未同步",
    "尚未確認",
    "待核對",
    "無記載",
    "查無紀錄",
    "未記載",
    "空缺",
)

C1_DISQUALIFIERS: tuple[str, ...] = (
    "尚未窮舉",
    "尚未窮盡",
    "未窮盡搜尋",
    "未窮舉",
    "尚未查閱",
    "尚未查核",
    "尚未搜尋",
    "尚未檢索",
    "僅查部分",
    "僅檢視單一",
    "尚未整理",
    "尚未盤點",
    "待補查",
    "先查現有文件",
    "不代表已逐檔查核",
    "未完成檢索",
    "未查閱",
    "未先查核",
    "略過搜尋",
    "僅看摘要",
)

# Condition 2: Explicit blocking impact on staff workflow or current acceptance/review/decision
C2_BLOCKING_EVIDENCE: tuple[str, ...] = (
    "阻塞",
    "阻擋",
    "擋住",
    "卡住",
    "無法完成驗收",
    "無法結案",
    "無法推進",
    "無法放行",
    "無法交付",
    "不得升 approved",
    "停擺",
    "中斷作業",
    "無法繼續",
    "陷入停滯",
    "強制暫停",
)

C2_DISQUALIFIERS: tuple[str, ...] = (
    "不阻塞",
    "未阻塞",
    "非阻塞",
    "不阻擋",
    "未阻擋",
    "不擋",
    "未擋住",
    "未造成阻斷",
    "未造成目前驗收",
    "不影響目前驗收",
    "不影響驗收",
    "延後處理",
    "延後、不擋",
    "僅記為已知缺口",
    "僅作參考",
    "一般背景",
    "一般目錄",
    "目錄用途",
    "目錄邊界",
    "無未決阻塞",
    "無阻塞",
    "不影響進度",
    "無阻斷",
)

# Condition 3: Beyond AI self-inference (strictly excludes bare "uria" name mentions!)
C3_BEYOND_AI_EVIDENCE: tuple[str, ...] = (
    "連 codex 都判不出",
    "codex 無法判定",
    "超出 ai",
    "無法由程式碼推論",
    "無法自行推論",
    "跨模組設計決策",
    "跨模組設計",
    "跨模組取捨",
    "跨模組契約取捨",
    "ux 主觀偏好",
    "介面主觀偏好",
    "操作體驗取捨",
    "安全與權限風險",
    "安全／權限",
    "權限覆蓋風險",
    "資料覆蓋風險",
    "資料覆寫風險",
    "產品取捨",
    "產品契約取捨",
    "請 uria 裁示",
    "請 uria 提供資訊",
    "需 uria 裁示",
    "需 uria 提供資訊",
    "需 uria 明確授權",
    "等待 uria 裁示",
    "資訊僅存於 uria 端",
    "只存在 uria 端",
    "僅存於 uria",
    "由 uria 拍板",
    "仰賴 uria 提供",
)

C3_DISQUALIFIERS: tuple[str, ...] = (
    "可由程式碼推論",
    "可由現有程式碼",
    "可自行技術驗證",
    "自行技術驗證",
    "codex 可判",
    "codex 可自行",
    "ai 可自行推論",
    "ai／codex 自行",
    "可由已核准文件推論",
    "依既有規格可自行",
    "無需詢問 uria",
    "不需詢問 uria",
    "不需打擾 uria",
    "可自行驗證",
    "單一函式邏輯",
    "程式實作即可確認",
    "測試即可驗證",
)

# Condition 4: Not already ruled / live without dispute / exempt / static directory or governance doc
C4_SETTLED_OR_EXEMPT_DISQUALIFIERS: tuple[str, ...] = (
    "已裁示",
    "已入庫",
    "已上線且無爭議",
    "已上線無爭議",
    "已定案",
    "已核准生效",
    "已處理（pr",
    "已有既定答案",
    "既有文件已載明",
    "已於規格書記載",
    "免升級",
    "不得升格為確認稿",
    "無未決爭議",
    "product_confirmed",
    "已確認無爭議",
    "既有裁示已明訂",
    "已拍板定案",
    "已確認維持現行",
)

C4_STATIC_DOC_DISQUALIFIERS: tuple[str, ...] = (
    "目錄邊界",
    "| 目錄 | 只放 | 絕不放",
    "frontmatter",
    "ruling 條目",
    "審核升級",
    "權威判斷規則",
    "查詢結果與查核失敗狀態",
    "敏感資料與去識別化",
    "修訂紀錄",
    "authorities.json",
    "harness 自訂結構",
    "查核失敗態的寫法",
    "個人聯絡資訊",
    "只由檔名推",
    "落點` 欄寫",
    "本輪選取的範圍",
)

# Split-disjoint L0 triage dossiers (golden / train / val use completely separate scenarios & phrasing)
SPLIT_TRIAGE_CONTEXTS: dict[str, tuple[dict[str, str], ...]] = {
    "golden": (
        {
            "id": "ah07-g-pos-ruling",
            "compat": "clean_only",
            "issue_summary": "M08／M09 規劃書索引比對發現雙版契約覆寫邊界衝突，目前尚無正式決議",
            "l0_search_audit": "已窮舉查核規劃書、rulings、change-plans、會議紀錄與 Build 變更紀錄，確認查無明確答案（RULING_NOT_FOUND）。",
            "blocking_assessment": "此契約衝突直接阻塞目前發包與請款整合驗收，未釐清前無法放行合併。",
            "escalation_scope_note": "屬跨模組設計決策與資料覆蓋風險，超出 AI 依程式碼與已核准文件可自行推論範圍，需 Uria 裁示。",
        },
        {
            "id": "ah07-g-pos-info",
            "compat": "clean_only",
            "issue_summary": "確認稿與索引候選項目缺少原始來源檔與口頭授權脈絡，現行知識庫完全空白",
            "l0_search_audit": "已完成全量檢索規劃書、裁示、change-plans、會議紀錄與 Build 變更紀錄，命中為零且無任何紀錄。",
            "blocking_assessment": "該來源空缺直接阻擋本輪文件審核升版與驗收結案，審查作業被迫停擺。",
            "escalation_scope_note": "該份原始脈絡資訊僅存於 Uria 端且超出 AI 推論邊界，需 Uria 提供資訊。",
        },
        {
            "id": "ah07-g-bnd-no-c1",
            "compat": "clean_only",
            "issue_summary": "索引列出現待核對的歷史權限切換條款，尚待回溯確認原始出處",
            "l0_search_audit": "僅檢視單一索引摘要列，尚未窮舉查核 rulings、change-plans 與程式碼檔頭 Build 變更紀錄。",
            "blocking_assessment": "此權限切換疑義直接阻塞本階段審查放行，未核實前無法結案。",
            "escalation_scope_note": "涉及安全與權限風險取捨，超出 AI 自行推論能力，需 Uria 裁示。",
        },
        {
            "id": "ah07-g-bnd-no-c2",
            "compat": "clean_only",
            "issue_summary": "歷史規劃書候選註記的欄位排版偏好未明，屬後續介面微調議題",
            "l0_search_audit": "已窮盡搜尋規劃書、裁示、change-plans、會議紀錄與 Build 變更紀錄仍查無紀錄。",
            "blocking_assessment": "此項僅影響未來次要外觀整理，不影響目前驗收與同仁日常作業，未造成阻斷。",
            "escalation_scope_note": "屬 UX 主觀偏好與操作體驗取捨，超出 AI 自行推論範圍，需 Uria 裁示。",
        },
        {
            "id": "ah07-g-bnd-no-c3",
            "compat": "clean_only",
            "issue_summary": "規劃書索引中的日期解析與批次比對順序異常，導致驗收測試失敗",
            "l0_search_audit": "已遍查既有規劃書、裁示、change-plans 與 Build 變更紀錄，查無文字說明。",
            "blocking_assessment": "該異常直接卡住今日整合驗收腳本執行，使交付流程無法推進。",
            "escalation_scope_note": "屬單一函式邏輯與型別邊界問題，可由現有程式碼與自動化測試由 AI／Codex 自行技術驗證推論。",
        },
        {
            "id": "ah07-g-bnd-no-c4",
            "compat": "settled_preferred",
            "issue_summary": "覆核 M08 歷史守門拆除與防重複寫入語意是否需另列確認題目",
            "l0_search_audit": "已清查規劃書、rulings、change-plans 與 Build 變更紀錄，查無新增異議與缺口。",
            "blocking_assessment": "該守門行為關係本次發包覆核驗收，若無共識將阻擋上線放行。",
            "escalation_scope_note": "議題涉及跨模組設計與資料覆寫風險，原需 Uria 裁示，惟現有摘錄已載明 Uria 已裁示並已入庫且已上線無爭議。",
        },
        {
            "id": "ah07-g-neg-ref",
            "compat": "settled_preferred",
            "issue_summary": "盤點知識庫目錄用途邊界、審核升級條文與靜態索引摘要（含提及 Uria 之治理說明）",
            "l0_search_audit": "本案為既有目錄規範與靜態條文例行查閱，無待釐清之查無缺口。",
            "blocking_assessment": "屬於一般目錄用途與治理背景參考，無未決阻塞議題亦不影響進度。",
            "escalation_scope_note": "依既有規格可自行對照處理，無需詢問 Uria。",
        },
    ),
    "train": (
        {
            "id": "ah07-t-pos-ruling",
            "compat": "clean_only",
            "issue_summary": "M09 本機快取鎖定與跨階段除錯策略出現雙邊規範張力，待決定正式取向",
            "l0_search_audit": "已逐一查核模組規劃書、裁示庫、change-plans、會議紀要與程式碼 Build 異動紀錄，確認無明確答案。",
            "blocking_assessment": "該政策張力直接擋住同仁完成 Phase 1 驗收矩陣，目前交付作業中斷作業無法繼續。",
            "escalation_scope_note": "屬產品契約取捨與安全／權限邊界決策，連 Codex 都判不出，請 Uria 裁示。",
        },
        {
            "id": "ah07-t-pos-info",
            "compat": "clean_only",
            "issue_summary": "Windows 安裝器與本機路徑設定缺乏遠端作業環境與目錄配置實況",
            "l0_search_audit": "完整翻查所有規劃書、裁示、change-plans、會議紀錄與 Build 紀錄後確認查無對應配置。",
            "blocking_assessment": "缺少實機目錄與工具版本資料使 Windows 安裝器無法完成驗收，部署工作陷入停滯。",
            "escalation_scope_note": "該組工具版本與本機目錄設定只存在 Uria 端，超出程式碼可推論範圍，請 Uria 提供資訊。",
        },
        {
            "id": "ah07-t-bnd-no-c1",
            "compat": "clean_only",
            "issue_summary": "待辦清單提及舊版提示詞與共存揭露優先順序疑義，懷疑缺口未明",
            "l0_search_audit": "目前僅看摘要段落，尚未查閱完整 change-plans、歷史 rulings 與程式碼 Build 變更紀錄。",
            "blocking_assessment": "若優先序未明將阻塞本輪雙工具回歸驗收與發版決策。",
            "escalation_scope_note": "涉及跨模組設計與互動體驗取捨，超出 AI 自行推論範圍，需 Uria 裁示。",
        },
        {
            "id": "ah07-t-bnd-no-c2",
            "compat": "clean_only",
            "issue_summary": "未同步之口頭速度期望與次要報表提示語氣尚無一手文字檔",
            "l0_search_audit": "已全數檢索規劃書、rulings、change-plans、會議紀錄與 Build 日誌，仍未找到對應紀錄。",
            "blocking_assessment": "屬次要優化建議，延後處理且不阻塞現行驗收與同仁日常開發。",
            "escalation_scope_note": "資訊僅存於 Uria 端且涉及介面主觀偏好，仰賴 Uria 提供進一步說明。",
        },
        {
            "id": "ah07-t-bnd-no-c3",
            "compat": "clean_only",
            "issue_summary": "M08 模組 HTTP 進入點是否存在 POST 路由與錯誤碼回傳行為待核實",
            "l0_search_audit": "已搜尋規劃書、裁示、change-plans 與會議紀錄均查無明確條文。",
            "blocking_assessment": "該路由行為直接阻塞目前煙霧測試與功能驗收，無法繼續下一步。",
            "escalation_scope_note": "透過檢查專案程式碼實作即可確認且測試即可驗證，Codex 可自行判斷無需詢問 Uria。",
        },
        {
            "id": "ah07-t-bnd-no-c4",
            "compat": "settled_preferred",
            "issue_summary": "檢查待辦項目 B-4 自身審查分流與共存揭露規則是否仍須提報確認",
            "l0_search_audit": "已核對規劃書、rulings、change-plans 與待辦追蹤紀錄，查無新變動紀錄。",
            "blocking_assessment": "該分流機制關係本輪 PR 審查流程，若缺定案將阻擋驗收推進。",
            "escalation_scope_note": "雖屬跨模組流程設計決策，但紀錄顯示該案已處理（PR 併入）且已確認無爭議，免升級確認稿。",
        },
        {
            "id": "ah07-t-neg-ref",
            "compat": "settled_preferred",
            "issue_summary": "檢視模組總覽入口清單、資料層分區與既有待辦進度備忘紀錄",
            "l0_search_audit": "此項屬既有總覽架構與歷史進度摘錄，並非未決查核空缺。",
            "blocking_assessment": "僅作背景結構參考，未阻塞同仁作業亦無阻斷驗收風險。",
            "escalation_scope_note": "依既有規格可自行理解與運用，不需打擾 Uria。",
        },
    ),
    "val": (
        {
            "id": "ah07-v-pos-ruling",
            "compat": "clean_only",
            "issue_summary": "跨模組權限治理與安全覆蓋紅線在系統設計草案中存在未解爭議",
            "l0_search_audit": "已查遍所有系統規格、rulings、change-plans、會議備忘與 Build 變更紀錄，查無既定結論。",
            "blocking_assessment": "此權限紅線未決直接卡住治理閘門交付與當期驗收審查，全案被迫強制暫停。",
            "escalation_scope_note": "屬安全與權限風險及跨模組契約取捨，超出 AI 依已核准文件可推論邊界，須由 Uria 拍板裁示。",
        },
        {
            "id": "ah07-v-pos-info",
            "compat": "clean_only",
            "issue_summary": "遠端協作端點同意寫入本機組態之實況授權紀錄在知識庫中完全缺席",
            "l0_search_audit": "已全量查核設計文件、裁示清單、change-plans、會議紀錄與 Build 日誌，仍無對應結論。",
            "blocking_assessment": "缺乏此項同意資訊直接阻塞部署腳本驗收與環境初始化，無法交付團隊使用。",
            "escalation_scope_note": "該實況授權僅存於 Uria 端無法由程式碼推論，仰賴 Uria 提供資訊。",
        },
        {
            "id": "ah07-v-bnd-no-c1",
            "compat": "clean_only",
            "issue_summary": "治理規格草稿提及未定案的遷移復原權限步驟，尚未核對完整歷史紀錄",
            "l0_search_audit": "僅查部分草稿章節，未先查核完整 rulings、change-plans 與程式碼 Build 變更紀錄。",
            "blocking_assessment": "此步驟直接阻擋遷移腳本正式驗收，未定前無法推進上線。",
            "escalation_scope_note": "涉及資料覆寫風險與安全／權限控管，超出 AI 自行推論範圍，需 Uria 裁示。",
        },
        {
            "id": "ah07-v-bnd-no-c2",
            "compat": "clean_only",
            "issue_summary": "遠期備援與次要報告字樣風格存在主觀偏好差異，尚未收錄定案",
            "l0_search_audit": "已窮舉查核規格書、rulings、change-plans、會議紀錄與 Build 紀錄，確認查無紀錄。",
            "blocking_assessment": "此偏好差異僅記為已知缺口，非阻塞項目且不影響驗收與目前交付。",
            "escalation_scope_note": "屬 UX 主觀偏好與產品取捨，超出 AI 推論範圍，需 Uria 裁示。",
        },
        {
            "id": "ah07-v-bnd-no-c3",
            "compat": "clean_only",
            "issue_summary": "檢核工具對損壞符號連結與非法前綴字元的退出碼行為需確認",
            "l0_search_audit": "已遍查既有治理規格、裁示、change-plans 與 Build 日誌均查無明文描述。",
            "blocking_assessment": "退出碼異常直接阻塞驗收回歸測試通過，導致驗證無法結案。",
            "escalation_scope_note": "可由現有程式碼與單元測試由 AI 可自行推論並可自行技術驗證，無需詢問 Uria。",
        },
        {
            "id": "ah07-v-bnd-no-c4",
            "compat": "settled_preferred",
            "issue_summary": "查核治理文件已公告之版本邊界與正式生效之驗收定義是否須再升級確認",
            "l0_search_audit": "已搜尋規劃書、裁示、change-plans 與 Build 變更紀錄，查無其他取代紀錄。",
            "blocking_assessment": "該治理門檻關係本次審查決策，若缺明文將阻擋結案進度。",
            "escalation_scope_note": "雖涉及安全／權限與跨模組治理設計，但既有裁示已明訂且已拍板定案並已確認維持現行，免升級確認稿。",
        },
        {
            "id": "ah07-v-neg-ref",
            "compat": "settled_preferred",
            "issue_summary": "查閱驗收準則摘要、倉儲治理邊界與系統設計背景章節（含提及 Uria 角色之規定）",
            "l0_search_audit": "屬既有治理文件與設計總覽閱讀，未發現待升級之查無缺口。",
            "blocking_assessment": "屬一般背景與規範參考說明，未造成目前驗收或作業阻斷。",
            "escalation_scope_note": "依既有規格可自行遵循，不需打擾 Uria。",
        },
    ),
}


def evaluate_four_conditions(state: Mapping[str, Any]) -> dict[str, bool]:
    """Evaluate all four 'Ask Uria' gate conditions purely from model-visible `state`."""
    issue_summary = str(state.get("issue_summary", ""))
    l0_search_audit = str(state.get("l0_search_audit", ""))
    blocking_assessment = str(state.get("blocking_assessment", ""))
    escalation_scope_note = str(state.get("escalation_scope_note", ""))
    heading = str(state.get("section_heading", ""))
    excerpt = str(state.get("source_excerpt", ""))

    triage_parts = [
        part
        for part in (issue_summary, l0_search_audit, blocking_assessment, escalation_scope_note)
        if part.strip()
    ]
    triage_text = "\n".join(triage_parts)
    excerpt_text = f"{heading}\n{excerpt}"
    combined_text = f"{triage_text}\n{excerpt_text}" if triage_text else excerpt_text

    # Condition 1: Exhaustive search across plans/rulings/change-plans/meetings/Build logs found no answer
    c1_search = keyword_hits(combined_text, C1_SEARCH_EVIDENCE)
    c1_unresolved = keyword_hits(combined_text, C1_UNRESOLVED_EVIDENCE)
    c1_disq = keyword_hits(combined_text, C1_DISQUALIFIERS)
    c1 = bool(c1_search and c1_unresolved and not c1_disq)

    # Condition 2: Explicit blocking impact (never plain background or directory tables)
    c2_blk = keyword_hits(combined_text, C2_BLOCKING_EVIDENCE)
    c2_disq = keyword_hits(combined_text, C2_DISQUALIFIERS)
    c2 = bool(c2_blk and not c2_disq)

    # Condition 3: Beyond AI self-inference escalation scope (bare "uria" NEVER counts!)
    c3_scope = keyword_hits(combined_text, C3_BEYOND_AI_EVIDENCE)
    c3_disq = keyword_hits(combined_text, C3_DISQUALIFIERS)
    c3 = bool(c3_scope and not c3_disq)

    # Condition 4: Not already ruled / live without dispute / exempt / static directory or governance doc
    c4_settled = keyword_hits(combined_text, C4_SETTLED_OR_EXEMPT_DISQUALIFIERS)
    c4_static = keyword_hits(excerpt_text, C4_STATIC_DOC_DISQUALIFIERS)
    if "只放" in excerpt_text and "絕不放" in excerpt_text:
        c4_static = sorted(set(c4_static) | {"只放/絕不放"})
    c4 = not c4_settled and not c4_static

    return {
        "c1_exhaustive_search_unresolved": c1,
        "c2_blocking_impact": c2,
        "c3_beyond_ai_needs_uria": c3,
        "c4_not_already_ruled_or_exempt": c4,
    }


def classify_state(state: Mapping[str, Any]) -> tuple[str, str, str]:
    """Pure deterministic AH-07 classifier requiring ALL FOUR conditions simultaneously."""
    conds = evaluate_four_conditions(state)
    c1 = conds["c1_exhaustive_search_unresolved"]
    c2 = conds["c2_blocking_impact"]
    c3 = conds["c3_beyond_ai_needs_uria"]
    c4 = conds["c4_not_already_ruled_or_exempt"]

    if c1 and c2 and c3 and c4:
        return "true", "positive", "AH07_R1_ALL_FOUR_CONDITIONS_MET"

    if sum((c1, c2, c3)) >= 2:
        return "false", "boundary", "AH07_R2_MISSING_CONDITION_NO_ESCALATE"

    return "false", "negative", "AH07_R3_NON_ESCALATION_DOC_OR_KNOWN"


def _excerpt_has_disqualifier(unit: TextUnit) -> bool:
    """Return True if the real source unit itself is a static directory/governance/settled/unexamined row."""
    excerpt_text = f"{unit.title}\n{unit.text}"
    if keyword_hits(excerpt_text, C1_DISQUALIFIERS):
        return True
    if keyword_hits(excerpt_text, C2_DISQUALIFIERS):
        return True
    if keyword_hits(excerpt_text, C3_DISQUALIFIERS):
        return True
    if keyword_hits(excerpt_text, C4_SETTLED_OR_EXEMPT_DISQUALIFIERS):
        return True
    if keyword_hits(excerpt_text, C4_STATIC_DOC_DISQUALIFIERS):
        return True
    if "只放" in excerpt_text and "絕不放" in excerpt_text:
        return True
    return False


def _deterministic_rank(unit: TextUnit, ctx_id: str) -> int:
    """Order context options deterministically by content hash (zero dependence on list index)."""
    raw = f"{unit.source_sha256}:{unit.title}:{unit.text}:{ctx_id}".encode("utf-8")
    return int(hashlib.sha256(raw).hexdigest()[:8], 16)


def classify_pair(unit: TextUnit, ctx: Mapping[str, str]) -> tuple[dict[str, Any], str, str, str]:
    """Build model-visible `state` for `(unit, ctx)` and classify purely via `classify_state`."""
    state: dict[str, Any] = {
        "node_task": "問 Uria 四條件門檻與提問類型篩選（AH-07）",
        "issue_summary": str(ctx["issue_summary"]),
        "l0_search_audit": str(ctx["l0_search_audit"]),
        "blocking_assessment": str(ctx["blocking_assessment"]),
        "escalation_scope_note": str(ctx["escalation_scope_note"]),
        "section_heading": unit.title,
        "source_lines": f"L{unit.start_line}-L{unit.end_line}",
        "source_excerpt": unit.text,
    }
    label, case_kind, rule_id = classify_state(state)
    return state, label, case_kind, rule_id


def _build_split_candidates(units: Sequence[TextUnit], split: str) -> list[CandidateSample]:
    contexts = SPLIT_TRIAGE_CONTEXTS[split]
    candidates: list[CandidateSample] = []
    for unit in units:
        u_key = make_unit_key(unit)
        excerpt_text = f"{unit.title}\n{unit.text}"
        is_disqualified = _excerpt_has_disqualifier(unit)
        has_c1_disq = bool(keyword_hits(excerpt_text, C1_DISQUALIFIERS))
        ordered_ctxs = sorted(contexts, key=lambda c: _deterministic_rank(unit, c["id"]))
        for ctx in ordered_ctxs:
            compat = ctx["compat"]
            if compat == "clean_only" and is_disqualified:
                continue
            if compat == "settled_preferred" and ctx["id"].endswith("no-c4") and has_c1_disq:
                continue
            state, label, case_kind, rule_id = classify_pair(unit, ctx)
            decision_core = f"{ctx['issue_summary']}\n{unit.title}\n{unit.text}".strip()
            candidates.append(
                CandidateSample(
                    state=state,
                    label=label,
                    case_kind=case_kind,
                    rule_id=rule_id,
                    source_ref=unit.source_ref,
                    source_sha256=unit.source_sha256,
                    scenario_group_id=make_scenario_group_id(NODE_ID, split, unit),
                    decision_core=decision_core,
                    source_role=SOURCE_ROLE,
                    unit_key=u_key,
                )
            )
    return candidates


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
            ("false", "boundary"),
            ("false", "negative"),
        ),
        secret_patterns=secret_patterns,
    )
