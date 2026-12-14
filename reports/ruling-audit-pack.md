# 43 條 Draft Ruling 人工審核包（M7）

> **治理聲明**：僅供 Uria 人工審核升級使用，本工具與 AI 絕不代為核准（status 維持 draft）

## 1. 誠實揭露與治理狀態（Hard Locks）

| 揭露項目 | 現況值 | 治理約束說明 |
|---|---|---|
| `approved_count` | `0` | 目前全庫已核准 ruling 數為 0，不得作正式 C 類依據 |
| `draft_count` | `43` | 全數維持 `status: draft`（`m08`: 29、`m09`: 14） |
| `harness_last_pull` | `2026-12-10` | 新鮮度狀態：`possibly_stale`（快照可能過期，不得宣稱即時最新） |
| `gas_docs_path_status` | `SOURCE_UNAVAILABLE` | 本機文件庫未掛載，`local_owner_doc` 須先核對來源雜湊後方可採信 |
| `finding_c_permitted` | `false` | 嚴禁輸出 Finding `C`，所有疑慮固定標註 `可能衝突，待核准` |

## 2. 唯讀來源檔案 SHA-256 指紋

| 來源 | 相對別名 | 行數 / 值 | SHA-256 |
|---|---|---:|---|
| `m08` | `@ai-harness/knowledge/modules/m08/rulings.md` | 1137 行（29 條） | `8fbf1b90ed498625a01aa5768780e08ea0413d74021ca3c6099d96f1a074b234` |
| `m09` | `@ai-harness/knowledge/modules/m09/rulings.md` | 399 行（14 條） | `ed6a21670af1f9c154da10882786875367a256e97077eba42509ac33ec6d8bb3` |
| `.harness-last-pull` | `@ai-harness/.harness-last-pull` | `2026-12-10` | `1798f1daee7645ba1e2ff80e4b591f85c6eccf6150d4aef1909a58b075fc752b` |

## 3. L1 預篩節點（AH-04..07、GAS-08..09）與 L0／L2 留駐對照摘要

- **L0 永久留駐**：AH-01（draft 隔離與禁 Finding C 硬鎖）、AH-08／GAS-01..07（權限、寫入鎖、金額稅額、IndexedDB 禁刪、狀態機確定性紅線）永久留駐 L0。
- **L2 永久留駐**：AH-10（跨版部分取代鏈、多跳語意合讀、role=log／UNVERIFIED 證據鏈與 L1 低信心退回裁決）永久留駐 L2。
- **`review_impact` 分布**：`C` = 35 條、`B` = 6 條、`none` = 2 條

| L1 節點 | 關聯 ruling 條數 | 節點職責（審核期間邊界） |
|---|---:|---|
| `AH-04` | 43 | 技能路由（`query-ruling` / `review-pr`） |
| `AH-05` | 43 | RAG 片段相關度裁剪（`score` 與 `answer_confidence` 分離） |
| `AH-06` | 41 | 發現預分類（遇 draft 一律判 `draft_conflict`／`可能衝突，待核准`，禁判 `C`） |
| `AH-07` | 43 | 問 Uria 四條件門檻（draft 不得充當已定案免問依據） |
| `GAS-08` | 16 | M09 前端撞票重試與寫入鎖遮罩風險預篩 |
| `GAS-09` | 25 | 列印快照退化與 BDD 相關度初篩 |

## 4. 43 條 Draft Ruling 差異對照總表

| ID | 模組 | Area | 狀態 | Impact | 日期 | Builds | L1 影響節點 | 衝突註記 | 來源行號 |
|---|---|---|---|---|---|---|---|---|---|
| `m08-R001` | `m08` | `contract-number` | `draft` | `C` | `2026-09-18` | `all` | AH-04, AH-05, AH-06, AH-07, GAS-09 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m08/rulings.md:512-523` |
| `m08-R002` | `m08` | `tax-exempt` | `draft` | `C` | `2026-08-28` | `all` | AH-04, AH-05, AH-06, AH-07, GAS-09 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m08/rulings.md:527-538` |
| `m08-R003` | `m08` | `tax-exempt` | `draft` | `C` | `2026-08-28` | `all` | AH-04, AH-05, AH-06, AH-07, GAS-09 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m08/rulings.md:542-553` |
| `m08-R004` | `m08` | `tax-exempt` | `draft` | `C` | `2026-08-28` | `all` | AH-04, AH-05, AH-06, AH-07, GAS-09 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m08/rulings.md:557-568` |
| `m08-R005` | `m08` | `amount-input` | `draft` | `C` | `2026-09-09` | `all` | AH-04, AH-05, AH-06, AH-07, GAS-09 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m08/rulings.md:572-583` |
| `m08-R006` | `m08` | `budget-link` | `draft` | `C` | `2026-04-22` | `B22-` | AH-04, AH-05, AH-06, AH-07, GAS-09 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m08/rulings.md:587-599` |
| `m08-R007` | `m08` | `weekly-report` | `draft` | `B` | `2026-04-22` | `B23` | AH-04, AH-05, AH-06, AH-07, GAS-09 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m08/rulings.md:603-615` |
| `m08-R008` | `m08` | `budget-link` | `draft` | `C` | `2026-08-21` | `B189-` | AH-04, AH-05, AH-06, AH-07, GAS-09 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m08/rulings.md:619-631` |
| `m08-R009` | `m08` | `budget-reconcile` | `draft` | `C` | `2026-09-03` | `all` | AH-04, AH-05, AH-06, AH-07, GAS-09 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m08/rulings.md:635-646` |
| `m08-R010` | `m08` | `tax-exempt` | `draft` | `C` | `2026-08-28` | `all` | AH-04, AH-05, AH-06, AH-07, GAS-09 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m08/rulings.md:650-661` |
| `m08-R011` | `m08` | `save-dedup` | `draft` | `C` | `2026-09-21` | `all` | AH-04, AH-05, AH-06, AH-07, GAS-08 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m08/rulings.md:665-676` |
| `m08-R012` | `m08` | `draft-resend` | `draft` | `C` | `2026-09-21` | `B247-` | AH-04, AH-05, AH-06, AH-07, GAS-08 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m08/rulings.md:680-692` |
| `m08-R013` | `m08` | `agent-ownership` | `draft` | `none` | `2026-09-21` | `all` | AH-04, AH-05, AH-07 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m08/rulings.md:696-707` |
| `m08-R014` | `m08` | `manual-submit` | `draft` | `C` | `2026-09-22` | `all` | AH-04, AH-05, AH-06, AH-07, GAS-08 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m08/rulings.md:711-722` |
| `m08-R015` | `m08` | `local-first-save` | `draft` | `C` | `2026-09-11` | `all` | AH-04, AH-05, AH-06, AH-07, GAS-08, GAS-09 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m08/rulings.md:726-737` |
| `m08-R016` | `m08` | `submit-guard` | `draft` | `C` | `2026-09-10` | `B233` | AH-04, AH-05, AH-06, AH-07, GAS-08 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m08/rulings.md:741-753` |
| `m08-R017` | `m08` | `ghost-projection` | `draft` | `C` | `2026-09-11` | `B234-` | AH-04, AH-05, AH-06, AH-07, GAS-09 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m08/rulings.md:757-769` |
| `m08-R018` | `m08` | `projection-propagation` | `draft` | `C` | `2026-09-11` | `all` | AH-04, AH-05, AH-06, AH-07, GAS-09 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m08/rulings.md:773-784` |
| `m08-R019` | `m08` | `projection-propagation` | `draft` | `C` | `2026-09-11` | `all` | AH-04, AH-05, AH-06, AH-07, GAS-09 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m08/rulings.md:788-799` |
| `m08-R020` | `m08` | `local-first-save` | `draft` | `C` | `2026-09-14` | `all` | AH-04, AH-05, AH-06, AH-07, GAS-08, GAS-09 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m08/rulings.md:803-814` |
| `m08-R021` | `m08` | `write-semantics` | `draft` | `C` | `2026-09-21` | `all` | AH-04, AH-05, AH-06, AH-07, GAS-08 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m08/rulings.md:818-829` |
| `m08-R022` | `m08` | `half-month-schedule` | `draft` | `C` | `2026-08-17` | `B185-` | AH-04, AH-05, AH-06, AH-07, GAS-09 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m08/rulings.md:833-845` |
| `m08-R023` | `m08` | `half-month-input` | `draft` | `C` | `2026-08-17` | `B192-` | AH-04, AH-05, AH-06, AH-07, GAS-09 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m08/rulings.md:849-861` |
| `m08-R024` | `m08` | `half-month-example` | `draft` | `C` | `2026-08-17` | `B192-` | AH-04, AH-05, AH-06, AH-07, GAS-09 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m08/rulings.md:865-877` |
| `m08-R025` | `m08` | `background-sync` | `draft` | `C` | `2026-09-18` | `B245-` | AH-04, AH-05, AH-06, AH-07, GAS-09 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m08/rulings.md:881-893` |
| `m08-R026` | `m08` | `admin-panel` | `draft` | `C` | `2026-09-04` | `B207-` | AH-04, AH-05, AH-06, AH-07 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m08/rulings.md:897-909` |
| `m08-R027` | `m08` | `m10-relay` | `draft` | `C` | `2026-10-06` | `all` | AH-04, AH-05, AH-06, AH-07, GAS-09 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m08/rulings.md:913-924` |
| `m08-R028` | `m08` | `permissions` | `draft` | `C` | `2026-09-24` | `all` | AH-04, AH-05, AH-06, AH-07 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m08/rulings.md:928-939` |
| `m08-R029` | `m08` | `permissions` | `draft` | `C` | `2026-05-13` | `B82-` | AH-04, AH-05, AH-06, AH-07 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m08/rulings.md:943-955` |
| `m09-R001` | `m09` | `claim-write` | `draft` | `C` | `2026-09-03` | `B451-` | AH-04, AH-05, AH-06, AH-07, GAS-08 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m09/rulings.md:163-175` |
| `m09-R002` | `m09` | `server-role` | `draft` | `C` | `2026-09-02` | `B451-` | AH-04, AH-05, AH-06, AH-07, GAS-09 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m09/rulings.md:177-189` |
| `m09-R003` | `m09` | `concurrent-edit` | `draft` | `C` | `2026-09-03` | `B451-` | AH-04, AH-05, AH-06, AH-07, GAS-08 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m09/rulings.md:193-205` |
| `m09-R004` | `m09` | `write-fence` | `draft` | `B` | `2026-09-03` | `B451-` | AH-04, AH-05, AH-06, AH-07, GAS-08 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m09/rulings.md:209-221` |
| `m09-R005` | `m09` | `acceptance` | `draft` | `C` | `2026-08-21` | `B400-` | AH-04, AH-05, AH-06, AH-07, GAS-09 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m09/rulings.md:223-235` |
| `m09-R006` | `m09` | `degrade` | `draft` | `B` | `2026-08-21` | `B333-` | AH-04, AH-05, AH-06, AH-07, GAS-08 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m09/rulings.md:237-249` |
| `m09-R007` | `m09` | `local-cache` | `draft` | `C` | `2026-08-20` | `B383-` | AH-04, AH-05, AH-06, AH-07, GAS-08 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m09/rulings.md:251-263` |
| `m09-R008` | `m09` | `authority-layers` | `draft` | `none` | `2026-08-20` | `all` | AH-04, AH-05, AH-07 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m09/rulings.md:267-278` |
| `m09-R009` | `m09` | `rollback` | `draft` | `B` | `2026-08-17` | `B329-B360` | AH-04, AH-05, AH-06, AH-07, GAS-08 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m09/rulings.md:282-294` |
| `m09-R010` | `m09` | `payment-date` | `draft` | `C` | `2026-08-26` | `B411-` | AH-04, AH-05, AH-06, AH-07, GAS-09 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m09/rulings.md:298-310` |
| `m09-R011` | `m09` | `half-month` | `draft` | `B` | `2026-08-28` | `all` | AH-04, AH-05, AH-06, AH-07, GAS-09 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m09/rulings.md:314-325` |
| `m09-R012` | `m09` | `trigger-quota` | `draft` | `B` | `2026-09-07` | `B457-` | AH-04, AH-05, AH-06, AH-07, GAS-08 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m09/rulings.md:329-341` |
| `m09-R013` | `m09` | `manual-refresh` | `draft` | `C` | `2026-09-06` | `B456-` | AH-04, AH-05, AH-06, AH-07, GAS-08 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m09/rulings.md:345-357` |
| `m09-R014` | `m09` | `read-path` | `draft` | `C` | `2026-09-05` | `B455-` | AH-04, AH-05, AH-06, AH-07, GAS-08, GAS-09 | 可能衝突，待核准 | `@ai-harness/knowledge/modules/m09/rulings.md:361-373` |

## 5. 逐條核准檢核清單（供 Uria 人工審核）

### [m08-R001] (contract-number) 新增合約取號進行中，前端須停用「下一步」且不得送出佔位字「產生中...」

- **基本屬性**：`id=m08-R001` ｜ `module=m08` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-09-18` ｜ `builds=all`
- **裁示摘要**：新增合約取號進行中，前端須停用「下一步」且不得送出佔位字「產生中...」；新增合約建單時，伺服器遇空值、佔位字或不符格式的編號須換號、不得原樣寫入；管理員面板須能為既有幽靈編號補發，並讓其他人的小 P 更新本地快取顯示新號
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-09
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L0 GAS-03：合約取號與佔位字防線屬永久 L0 state 紅線。 L2 AH-10：L1 僅預篩並於信心不足或衝突時退回 L2 深度推理定稿。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m08/rulings.md:512-523` （`sha256: 8fbf1b90ed498625a01aa5768780e08ea0413d74021ca3c6099d96f1a074b234`；`sources: S01, S02, S19, S20`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m08/rulings.md:512-523 所引來源（S01, S02, S19, S20）之行號與 sha256 一致性。
  - [ ] 2. 規格與影響確認：確認 scope.area='contract-number'、builds='all'、effective_date='2026-09-18' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m08-R002] (tax-exempt) 稅額與免稅必須逐筆、逐來源謹慎處理，不得把不同口徑通通一包全部 ÷1.05

- **基本屬性**：`id=m08-R002` ｜ `module=m08` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-08-28` ｜ `builds=all`
- **裁示摘要**：稅額與免稅必須逐筆、逐來源謹慎處理，不得把不同口徑通通一包全部 ÷1.05；每一筆都要記錄是含稅或免稅
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-09
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L0 GAS-06：稅額與免稅計算口徑屬永久 L0 payment/金額紅線。 L2 AH-10：L1 僅預篩並於信心不足或衝突時退回 L2 深度推理定稿。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m08/rulings.md:527-538` （`sha256: 8fbf1b90ed498625a01aa5768780e08ea0413d74021ca3c6099d96f1a074b234`；`sources: S03, S04`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m08/rulings.md:527-538 所引來源（S03, S04）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='tax-exempt'、builds='all'、effective_date='2026-08-28' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m08-R003] (tax-exempt) 免稅以稅別欄的精確文字「免稅」記錄

- **基本屬性**：`id=m08-R003` ｜ `module=m08` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-08-28` ｜ `builds=all`
- **裁示摘要**：免稅以稅別欄的精確文字「免稅」記錄；免稅時總金額欄存未稅值且實付同額；議價、明細、期別與所有報表均套用同一張合約的稅別並標示免稅；建立與編輯合約都提供勾選
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-09
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L0 GAS-06：稅額與免稅計算口徑屬永久 L0 payment/金額紅線。 L2 AH-10：L1 僅預篩並於信心不足或衝突時退回 L2 深度推理定稿。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m08/rulings.md:542-553` （`sha256: 8fbf1b90ed498625a01aa5768780e08ea0413d74021ca3c6099d96f1a074b234`；`sources: S05, S06`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m08/rulings.md:542-553 所引來源（S05, S06）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='tax-exempt'、builds='all'、effective_date='2026-08-28' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m08-R004] (tax-exempt) 混合應稅與免稅的彙總須顯示「未稅基準合計／實付合計／其中免稅張數與金額」

- **基本屬性**：`id=m08-R004` ｜ `module=m08` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-08-28` ｜ `builds=all`
- **裁示摘要**：混合應稅與免稅的彙總須顯示「未稅基準合計／實付合計／其中免稅張數與金額」；案場彙總與匯出增加「免稅合約數」「免稅金額」；既有排版採最小 DOM／table 變更並以視覺證據證明未破壞
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-09
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L0 GAS-06：稅額與免稅計算口徑屬永久 L0 payment/金額紅線。 L2 AH-10：L1 僅預篩並於信心不足或衝突時退回 L2 深度推理定稿。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m08/rulings.md:557-568` （`sha256: 8fbf1b90ed498625a01aa5768780e08ea0413d74021ca3c6099d96f1a074b234`；`sources: S07, S06`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m08/rulings.md:557-568 所引來源（S07, S06）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='tax-exempt'、builds='all'、effective_date='2026-08-28' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m08-R005] (amount-input) 金額欄以鍵盤逐字輸入時，每輸入一字都要即時顯示正確千分位（輸入 4200 顯示 4,200、輸入 420000 顯示 42...

- **基本屬性**：`id=m08-R005` ｜ `module=m08` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-09-09` ｜ `builds=all`
- **裁示摘要**：金額欄以鍵盤逐字輸入時，每輸入一字都要即時顯示正確千分位（輸入 4200 顯示 4,200、輸入 420000 顯示 420,000），不得停在 4,200000 這類非法格式；含稅總額確定後未稅與稅額同步連動，儲存後回讀一致
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-09
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L0 GAS-06：金額千分位與未稅連動屬永久 L0 payment/金額紅線。 L2 AH-10：L1 僅預篩並於信心不足或衝突時退回 L2 深度推理定稿。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m08/rulings.md:572-583` （`sha256: 8fbf1b90ed498625a01aa5768780e08ea0413d74021ca3c6099d96f1a074b234`；`sources: S08, S09, S21, S22`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m08/rulings.md:572-583 所引來源（S08, S09, S21, S22）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='amount-input'、builds='all'、effective_date='2026-09-09' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m08-R006] (budget-link) 預算連結的本質是參照關係，不是金額分配

- **基本屬性**：`id=m08-R006` ｜ `module=m08` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-04-22` ｜ `builds=B22-`
- **裁示摘要**：預算連結的本質是參照關係，不是金額分配：一個合約連結到一個預算品項，只表示這筆合約跟這個預算項目有關
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-09
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L2 AH-10：涉及跨版 builds／取代脈絡或低信心退回，最終裁決永久留駐 L2。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m08/rulings.md:587-599` （`sha256: 8fbf1b90ed498625a01aa5768780e08ea0413d74021ca3c6099d96f1a074b234`；`sources: S10, S11, S13`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m08/rulings.md:587-599 所引來源（S10, S11, S13）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='budget-link'、builds='B22-'、effective_date='2026-04-22' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m08-R007] (weekly-report) Build #23 的週報施工範圍

- **基本屬性**：`id=m08-R007` ｜ `module=m08` ｜ `status=draft` ｜ `review_impact=B` ｜ `effective_date=2026-04-22` ｜ `builds=B23`
- **裁示摘要**：Build #23 的週報施工範圍：Uria 的命令只涉及「案場累計」這一列的邏輯，沒被要求改的先不能改
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-09
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L2 AH-10：涉及跨版 builds／取代脈絡或低信心退回，最終裁決永久留駐 L2。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m08/rulings.md:603-615` （`sha256: 8fbf1b90ed498625a01aa5768780e08ea0413d74021ca3c6099d96f1a074b234`；`sources: S12, S13`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m08/rulings.md:603-615 所引來源（S12, S13）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='weekly-report'、builds='B23'、effective_date='2026-04-22' 與 review_impact='B' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m08-R008] (budget-link) 書儀格式與一般匯入的預算冊都要能作為合約連結標的

- **基本屬性**：`id=m08-R008` ｜ `module=m08` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-08-21` ｜ `builds=B189-`
- **裁示摘要**：書儀格式與一般匯入的預算冊都要能作為合約連結標的；書儀冊的原契約、前次備查、本次提送三區在連結面合併成單一項目集，當一本普通預算冊對待（不分版、不做版本過濾）
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-09
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L2 AH-10：涉及跨版 builds／取代脈絡或低信心退回，最終裁決永久留駐 L2。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m08/rulings.md:619-631` （`sha256: 8fbf1b90ed498625a01aa5768780e08ea0413d74021ca3c6099d96f1a074b234`；`sources: S14, S15, S16`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m08/rulings.md:619-631 所引來源（S14, S15, S16）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='budget-link'、builds='B189-'、effective_date='2026-08-21' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m08-R009] (budget-reconcile) 各案預算的案場顯示名稱（別名）須顯示於各案預算主表、Modal 標題及列印，編輯入口只在 Modal 標題

- **基本屬性**：`id=m08-R009` ｜ `module=m08` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-09-03` ｜ `builds=all`
- **裁示摘要**：各案預算的案場顯示名稱（別名）須顯示於各案預算主表、Modal 標題及列印，編輯入口只在 Modal 標題；新增案場與修改顯示名稱都僅限具「預算管理」權限者
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-09
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L2 AH-10：L1 僅預篩並於信心不足或衝突時退回 L2 深度推理定稿。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m08/rulings.md:635-646` （`sha256: 8fbf1b90ed498625a01aa5768780e08ea0413d74021ca3c6099d96f1a074b234`；`sources: S17, S18`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m08/rulings.md:635-646 所引來源（S17, S18）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='budget-reconcile'、builds='all'、effective_date='2026-09-03' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m08-R010] (tax-exempt) 發包概況 dynamic 分支既有的 ÷1.05 換算須查清並修正，不保留暴力換算

- **基本屬性**：`id=m08-R010` ｜ `module=m08` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-08-28` ｜ `builds=all`
- **裁示摘要**：發包概況 dynamic 分支既有的 ÷1.05 換算須查清並修正，不保留暴力換算
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-09
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L0 GAS-06：稅額與免稅計算口徑屬永久 L0 payment/金額紅線。 L2 AH-10：L1 僅預篩並於信心不足或衝突時退回 L2 深度推理定稿。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m08/rulings.md:650-661` （`sha256: 8fbf1b90ed498625a01aa5768780e08ea0413d74021ca3c6099d96f1a074b234`；`sources: S04, S23`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m08/rulings.md:650-661 所引來源（S04, S23）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='tax-exempt'、builds='all'、effective_date='2026-08-28' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m08-R011] (save-dedup) 防重複寫入，指的是使用者按下儲存之後，對同一筆資料重複寫入

- **基本屬性**：`id=m08-R011` ｜ `module=m08` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-09-21` ｜ `builds=all`
- **裁示摘要**：防重複寫入，指的是使用者按下儲存之後，對同一筆資料重複寫入；如果是系統錯誤或是線路延遲等，使用者按了兩次儲存，那就讓它儲存兩筆不同編號的資料無所謂
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-08
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L0 GAS-03：防重複寫入與 operationId 狀態屬永久 L0 state 紅線。 L2 AH-10：L1 僅預篩並於信心不足或衝突時退回 L2 深度推理定稿。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m08/rulings.md:665-676` （`sha256: 8fbf1b90ed498625a01aa5768780e08ea0413d74021ca3c6099d96f1a074b234`；`sources: S24, S25`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m08/rulings.md:665-676 所引來源（S24, S25）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='save-dedup'、builds='all'、effective_date='2026-09-21' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m08-R012] (draft-resend) 寫入 RAGIC 成功後才消除草稿

- **基本屬性**：`id=m08-R012` ｜ `module=m08` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-09-21` ｜ `builds=B247-`
- **裁示摘要**：寫入 RAGIC 成功後才消除草稿；失敗時由小 P 自動觸發重送，失敗三次即停止自動重送；黃色「修改已保存在本機」提示右側提供「手動送出」按鈕
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-08
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L0 GAS-03：草稿恢復三次上限與移除條件屬永久 L0 state 紅線。 L2 AH-10：涉及跨版 builds／取代脈絡或低信心退回，最終裁決永久留駐 L2。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m08/rulings.md:680-692` （`sha256: 8fbf1b90ed498625a01aa5768780e08ea0413d74021ca3c6099d96f1a074b234`；`sources: S26, S27, S28, S29`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m08/rulings.md:680-692 所引來源（S26, S27, S28, S29）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='draft-resend'、builds='B247-'、effective_date='2026-09-21' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m08-R013] (agent-ownership) 使用者體驗與設計原則由 Uria 檢查

- **基本屬性**：`id=m08-R013` ｜ `module=m08` ｜ `status=draft` ｜ `review_impact=none` ｜ `effective_date=2026-09-21` ｜ `builds=all`
- **裁示摘要**：使用者體驗與設計原則由 Uria 檢查；技術建議與程式碼實作由施工方負責，技術問題由施工方查清並解決，不得交還使用者決定
- **影響 L1 節點**：AH-04, AH-05, AH-07
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L2 AH-10：review_impact=none（協作分工／資料分層說明），不作 Finding B/C 依據。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m08/rulings.md:696-707` （`sha256: 8fbf1b90ed498625a01aa5768780e08ea0413d74021ca3c6099d96f1a074b234`；`sources: S30, S31`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m08/rulings.md:696-707 所引來源（S30, S31）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='agent-ownership'、builds='all'、effective_date='2026-09-21' 與 review_impact='none' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m08-R014] (manual-submit) 合約詳情的「手動送出」按下後須有點擊反饋，讓使用者知道按鈕按了有沒有作用、有沒有重複送出（參考 UIUX 使用者體驗準則）

- **基本屬性**：`id=m08-R014` ｜ `module=m08` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-09-22` ｜ `builds=all`
- **裁示摘要**：合約詳情的「手動送出」按下後須有點擊反饋，讓使用者知道按鈕按了有沒有作用、有沒有重複送出（參考 UIUX 使用者體驗準則）；沒有點擊反饋是失敗的設計
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-08
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L2 AH-10：L1 僅預篩並於信心不足或衝突時退回 L2 深度推理定稿。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m08/rulings.md:711-722` （`sha256: 8fbf1b90ed498625a01aa5768780e08ea0413d74021ca3c6099d96f1a074b234`；`sources: S32, S33`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m08/rulings.md:711-722 所引來源（S32, S33）之行號與 sha256 一致性。
  - [ ] 2. 規格與影響確認：確認 scope.area='manual-submit'、builds='all'、effective_date='2026-09-22' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m08-R015] (local-first-save) 待伺服器確認期間，PDF 與列印照常可用，頁尾標示「含 N 筆尚未同步」（N＝該報表內尚未取得伺服器確認的合約筆數）

- **基本屬性**：`id=m08-R015` ｜ `module=m08` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-09-11` ｜ `builds=all`
- **裁示摘要**：待伺服器確認期間，PDF 與列印照常可用，頁尾標示「含 N 筆尚未同步」（N＝該報表內尚未取得伺服器確認的合約筆數）；待確認標記的文案定案為「已存本機」「尚待伺服器確認」「需修改內容」
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-08, GAS-09
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L2 AH-10：涉及跨版 builds／取代脈絡或低信心退回，最終裁決永久留駐 L2。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m08/rulings.md:726-737` （`sha256: 8fbf1b90ed498625a01aa5768780e08ea0413d74021ca3c6099d96f1a074b234`；`sources: S34, S35, S36`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m08/rulings.md:726-737 所引來源（S34, S35, S36）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='local-first-save'、builds='all'、effective_date='2026-09-11' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m08-R016] (submit-guard) 複價明細儲存前以前次畫面內容比對的舊守門（expectedItemsMaterial）缺乏具體事故與需求，須拆除

- **基本屬性**：`id=m08-R016` ｜ `module=m08` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-09-10` ｜ `builds=B233`
- **裁示摘要**：複價明細儲存前以前次畫面內容比對的舊守門（expectedItemsMaterial）缺乏具體事故與需求，須拆除
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-08
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L2 AH-10：涉及跨版 builds／取代脈絡或低信心退回，最終裁決永久留駐 L2。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m08/rulings.md:741-753` （`sha256: 8fbf1b90ed498625a01aa5768780e08ea0413d74021ca3c6099d96f1a074b234`；`sources: S37, S38, S39`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m08/rulings.md:741-753 所引來源（S37, S38, S39）之行號與 sha256 一致性。
  - [ ] 2. 規格與影響確認：確認 scope.area='submit-guard'、builds='B233'、effective_date='2026-09-10' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m08-R017] (ghost-projection) 2026-09-11 這份驗收資料中，登入後主畫面的合約總投影必須精確為 926 筆（該次驗收資料的 RAGIC 掃描筆數...

- **基本屬性**：`id=m08-R017` ｜ `module=m08` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-09-11` ｜ `builds=B234-`
- **裁示摘要**：2026-09-11 這份驗收資料中，登入後主畫面的合約總投影必須精確為 926 筆（該次驗收資料的 RAGIC 掃描筆數），其中包含合約編號空白與顯示「產生中...」的兩筆
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-09
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L2 AH-10：涉及跨版 builds／取代脈絡或低信心退回，最終裁決永久留駐 L2。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m08/rulings.md:757-769` （`sha256: 8fbf1b90ed498625a01aa5768780e08ea0413d74021ca3c6099d96f1a074b234`；`sources: S40, S41, S42, S43, S44, S45`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m08/rulings.md:757-769 所引來源（S40, S41, S42, S43, S44, S45）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='ghost-projection'、builds='B234-'、effective_date='2026-09-11' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m08-R018] (projection-propagation) A 新建合約後，B 開著 M08、不用重新整理，一分鐘內就在自己的電腦看到這張合約並能點進去看

- **基本屬性**：`id=m08-R018` ｜ `module=m08` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-09-11` ｜ `builds=all`
- **裁示摘要**：A 新建合約後，B 開著 M08、不用重新整理，一分鐘內就在自己的電腦看到這張合約並能點進去看；A 新建後 B 立即按採購主管摘要、週報、發包概況總表，都要列出這張新合約
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-09
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L2 AH-10：L1 僅預篩並於信心不足或衝突時退回 L2 深度推理定稿。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m08/rulings.md:773-784` （`sha256: 8fbf1b90ed498625a01aa5768780e08ea0413d74021ca3c6099d96f1a074b234`；`sources: S46, S47, S48`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m08/rulings.md:773-784 所引來源（S46, S47, S48）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='projection-propagation'、builds='all'、effective_date='2026-09-11' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m08-R019] (projection-propagation) 瀏覽器分頁參與合約投影的連線模型時，產生變更的連線負責把變更送上共用投影（send），其他連線負責接收（receive）

- **基本屬性**：`id=m08-R019` ｜ `module=m08` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-09-11` ｜ `builds=all`
- **裁示摘要**：瀏覽器分頁參與合約投影的連線模型時，產生變更的連線負責把變更送上共用投影（send），其他連線負責接收（receive）
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-09
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L2 AH-10：涉及跨版 builds／取代脈絡或低信心退回，最終裁決永久留駐 L2。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m08/rulings.md:788-799` （`sha256: 8fbf1b90ed498625a01aa5768780e08ea0413d74021ca3c6099d96f1a074b234`；`sources: S49, S50`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m08/rulings.md:788-799 所引來源（S49, S50）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='projection-propagation'、builds='all'、effective_date='2026-09-11' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m08-R020] (local-first-save) 儲存合約時應先存在本地，因此本地會是最新的

- **基本屬性**：`id=m08-R020` ｜ `module=m08` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-09-14` ｜ `builds=all`
- **裁示摘要**：儲存合約時應先存在本地，因此本地會是最新的；儲存後快取未更新是問題
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-08, GAS-09
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L2 AH-10：L1 僅預篩並於信心不足或衝突時退回 L2 深度推理定稿。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m08/rulings.md:803-814` （`sha256: 8fbf1b90ed498625a01aa5768780e08ea0413d74021ca3c6099d96f1a074b234`；`sources: S51, S52`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m08/rulings.md:803-814 所引來源（S51, S52）之行號與 sha256 一致性。
  - [ ] 2. 規格與影響確認：確認 scope.area='local-first-save'、builds='all'、effective_date='2026-09-14' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m08-R021] (write-semantics) 對同一個儲存格寫入同一個值，重複執行兩次，結果仍是該值，不會因為重複寫入而變成另一個值

- **基本屬性**：`id=m08-R021` ｜ `module=m08` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-09-21` ｜ `builds=all`
- **裁示摘要**：對同一個儲存格寫入同一個值，重複執行兩次，結果仍是該值，不會因為重複寫入而變成另一個值
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-08
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L2 AH-10：L1 僅預篩並於信心不足或衝突時退回 L2 深度推理定稿。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m08/rulings.md:818-829` （`sha256: 8fbf1b90ed498625a01aa5768780e08ea0413d74021ca3c6099d96f1a074b234`；`sources: S53`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m08/rulings.md:818-829 所引來源（S53）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='write-semantics'、builds='all'、effective_date='2026-09-21' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m08-R022] (half-month-schedule) 半月結排程規則：每月 1～15 日內送單，當月 30/31 日匯款

- **基本屬性**：`id=m08-R022` ｜ `module=m08` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-08-17` ｜ `builds=B185-`
- **裁示摘要**：半月結排程規則：每月 1～15 日內送單，當月 30/31 日匯款；每月 16～30/31 日內送單，次月 15 日匯款；月底指當月最後一日（2 月為 28 日，閏年 29 日）；半月結排程設定異常的排查工具採全掃
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-09
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L0 GAS-06：半月結排程日期規則屬永久 L0 payment 紅線。 L2 AH-10：涉及跨版 builds／取代脈絡或低信心退回，最終裁決永久留駐 L2。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m08/rulings.md:833-845` （`sha256: 8fbf1b90ed498625a01aa5768780e08ea0413d74021ca3c6099d96f1a074b234`；`sources: S54, S55, S56`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m08/rulings.md:833-845 所引來源（S54, S55, S56）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='half-month-schedule'、builds='B185-'、effective_date='2026-08-17' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m08-R023] (half-month-input) 合約付款條件以申請日期類別（送單日）為主控欄：選「半月結」時，排程類別自動變為「半月結」並鎖定不可改

- **基本屬性**：`id=m08-R023` ｜ `module=m08` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-08-17` ｜ `builds=B192-`
- **裁示摘要**：合約付款條件以申請日期類別（送單日）為主控欄：選「半月結」時，排程類別自動變為「半月結」並鎖定不可改；選回 5 號、10 號、20 號、30 號時，排程類別恢復可選 35 日、50 日、其他；「半月結」不可在排程類別下拉單獨選取
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-09
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L0 GAS-06：半月結付款條件鎖定屬永久 L0 state/payment 紅線。 L2 AH-10：涉及跨版 builds／取代脈絡或低信心退回，最終裁決永久留駐 L2。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m08/rulings.md:849-861` （`sha256: 8fbf1b90ed498625a01aa5768780e08ea0413d74021ca3c6099d96f1a074b234`；`sources: S57, S58`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m08/rulings.md:849-861 所引來源（S57, S58）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='half-month-input'、builds='B192-'、effective_date='2026-08-17' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m08-R024] (half-month-example) 半月結的排程範例文案固定：標題「排程範例（半月結）」，下一行為規則原文，再空一行列兩個範例，分別取 1～15 日段與 16...

- **基本屬性**：`id=m08-R024` ｜ `module=m08` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-08-17` ｜ `builds=B192-`
- **裁示摘要**：半月結的排程範例文案固定：標題「排程範例（半月結）」，下一行為規則原文，再空一行列兩個範例，分別取 1～15 日段與 16 日至月底段各一個代表日，年月依當下實際年月動態計算；逐字內容以來源行為準
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-09
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L2 AH-10：涉及跨版 builds／取代脈絡或低信心退回，最終裁決永久留駐 L2。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m08/rulings.md:865-877` （`sha256: 8fbf1b90ed498625a01aa5768780e08ea0413d74021ca3c6099d96f1a074b234`；`sources: S59, S58`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m08/rulings.md:865-877 所引來源（S59, S58）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='half-month-example'、builds='B192-'、effective_date='2026-08-17' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m08-R025] (background-sync) 背景同步 Trigger 恢復啟用，時間同 M09、每天早上與晚上各執行一次（施工規劃將「同 M09」解析為台灣時間 08

- **基本屬性**：`id=m08-R025` ｜ `module=m08` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-09-18` ｜ `builds=B245-`
- **裁示摘要**：背景同步 Trigger 恢復啟用，時間同 M09、每天早上與晚上各執行一次（施工規劃將「同 M09」解析為台灣時間 08:30、20:30），並加上撕除合約過期標記的功能
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-09
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L2 AH-10：涉及跨版 builds／取代脈絡或低信心退回，最終裁決永久留駐 L2。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m08/rulings.md:881-893` （`sha256: 8fbf1b90ed498625a01aa5768780e08ea0413d74021ca3c6099d96f1a074b234`；`sources: S60, S61, S62`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m08/rulings.md:881-893 所引來源（S60, S61, S62）之行號與 sha256 一致性。
  - [ ] 2. 規格與影響確認：確認 scope.area='background-sync'、builds='B245-'、effective_date='2026-09-18' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m08-R026] (admin-panel) 管理員換新背景同步 Trigger 時，須使用 M08 自訂確認介面（不用瀏覽器原生確認視窗）

- **基本屬性**：`id=m08-R026` ｜ `module=m08` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-09-04` ｜ `builds=B207-`
- **裁示摘要**：管理員換新背景同步 Trigger 時，須使用 M08 自訂確認介面（不用瀏覽器原生確認視窗）：開啟或取消確認時不送出任何請求，只有按下「確認換新」才送出恰一次重新綁定請求
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L2 AH-10：涉及跨版 builds／取代脈絡或低信心退回，最終裁決永久留駐 L2。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m08/rulings.md:897-909` （`sha256: 8fbf1b90ed498625a01aa5768780e08ea0413d74021ca3c6099d96f1a074b234`；`sources: S63, S64`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m08/rulings.md:897-909 所引來源（S63, S64）之行號與 sha256 一致性。
  - [ ] 2. 規格與影響確認：確認 scope.area='admin-panel'、builds='B207-'、effective_date='2026-09-04' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m08-R027] (m10-relay) 核定或取消核定已完成且讀回證明成功後，M10 同步失敗不向操作人顯示警示或通知，也不提供重試入口

- **基本屬性**：`id=m08-R027` ｜ `module=m08` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-10-06` ｜ `builds=all`
- **裁示摘要**：核定或取消核定已完成且讀回證明成功後，M10 同步失敗不向操作人顯示警示或通知，也不提供重試入口；同步回傳不是使用者該負責的工作
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-09
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L2 AH-10：L1 僅預篩並於信心不足或衝突時退回 L2 深度推理定稿。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m08/rulings.md:913-924` （`sha256: 8fbf1b90ed498625a01aa5768780e08ea0413d74021ca3c6099d96f1a074b234`；`sources: S65, S66`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m08/rulings.md:913-924 所引來源（S65, S66）之行號與 sha256 一致性。
  - [ ] 2. 規格與影響確認：確認 scope.area='m10-relay'、builds='all'、effective_date='2026-10-06' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m08-R028] (permissions) 權限矩陣只列出 RAGIC 登入總開關為可登入（yes）的員工

- **基本屬性**：`id=m08-R028` ｜ `module=m08` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-09-24` ｜ `builds=all`
- **裁示摘要**：權限矩陣只列出 RAGIC 登入總開關為可登入（yes）的員工；總開關為 no 的員工不列入矩陣供預先設定
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L0 GAS-01：權限控管（enforceActionPermission_）屬永久 L0 紅線，不得下放 L1。 L2 AH-10：L1 僅預篩並於信心不足或衝突時退回 L2 深度推理定稿。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m08/rulings.md:928-939` （`sha256: 8fbf1b90ed498625a01aa5768780e08ea0413d74021ca3c6099d96f1a074b234`；`sources: S67`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m08/rulings.md:928-939 所引來源（S67）之行號與 sha256 一致性。
  - [ ] 2. 規格與影響確認：確認 scope.area='permissions'、builds='all'、effective_date='2026-09-24' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m08-R029] (permissions) 建立合約 Step 1 的「手動建立廠商資料」與「新建案場」須拆成獨立的細項權限「新增廠商」「新增案場」，讓採購主管控制誰...

- **基本屬性**：`id=m08-R029` ｜ `module=m08` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-05-13` ｜ `builds=B82-`
- **裁示摘要**：建立合約 Step 1 的「手動建立廠商資料」與「新建案場」須拆成獨立的細項權限「新增廠商」「新增案場」，讓採購主管控制誰能新增主檔資料
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L0 GAS-01：權限控管（enforceActionPermission_）屬永久 L0 紅線，不得下放 L1。 L2 AH-10：涉及跨版 builds／取代脈絡或低信心退回，最終裁決永久留駐 L2。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m08/rulings.md:943-955` （`sha256: 8fbf1b90ed498625a01aa5768780e08ea0413d74021ca3c6099d96f1a074b234`；`sources: S68`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m08/rulings.md:943-955 所引來源（S68）之行號與 sha256 一致性。
  - [ ] 2. 規格與影響確認：確認 scope.area='permissions'、builds='B82-'、effective_date='2026-05-13' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. 證據層級確認（RUL008 / UNVERIFIED）：現行來源僅含 role=log，升級 approved 前須補齊 confirmed-decision 或由 Uria 直接於 PR 確認。
  - [ ] 4. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m09-R001] (claim-write) 任何一版在七步或真機操作中出現一次單筆寫入被系統擋下（鎖忙碌、票取不到、版本不符拒絕、busy 分類永久失敗等），即為修改...

- **基本屬性**：`id=m09-R001` ｜ `module=m09` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-09-03` ｜ `builds=B451-`
- **裁示摘要**：任何一版在七步或真機操作中出現一次單筆寫入被系統擋下（鎖忙碌、票取不到、版本不符拒絕、busy 分類永久失敗等），即為修改失敗＝BLOCK，退回重修；reviewer 同受拘束
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-08
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L0 GAS-02：請款寫入守門與撞票保護屬永久 L0 寫入鎖紅線。 L2 AH-10：涉及跨版 builds／取代脈絡或低信心退回，最終裁決永久留駐 L2。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m09/rulings.md:163-175` （`sha256: ed6a21670af1f9c154da10882786875367a256e97077eba42509ac33ec6d8bb3`；`sources: S01`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m09/rulings.md:163-175 所引來源（S01）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='claim-write'、builds='B451-'、effective_date='2026-09-03' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m09-R002] (server-role) 使用者在本機完成動作且本機耐久寫入成功，事實即成立

- **基本屬性**：`id=m09-R002` ｜ `module=m09` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-09-02` ｜ `builds=B451-`
- **裁示摘要**：使用者在本機完成動作且本機耐久寫入成功，事實即成立；伺服器是登記處，不是裁判，遠端快取新鮮度、Trigger 健康與 journal 延遲不得否決本機已成立動作
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-09
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L2 AH-10：涉及跨版 builds／取代脈絡或低信心退回，最終裁決永久留駐 L2。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m09/rulings.md:177-189` （`sha256: ed6a21670af1f9c154da10882786875367a256e97077eba42509ac33ec6d8bb3`；`sources: S02, S03, S05, S09, S10`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m09/rulings.md:177-189 所引來源（S02, S03, S05, S09, S10）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='server-role'、builds='B451-'、effective_date='2026-09-02' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m09-R003] (concurrent-edit) 併發編輯不鎖、不擋、不問

- **基本屬性**：`id=m09-R003` ｜ `module=m09` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-09-03` ｜ `builds=B451-`
- **裁示摘要**：併發編輯不鎖、不擋、不問；各自本機成立、各自背景送出，後到 RAGIC 者留下；改不同欄位互不覆蓋；前一份規劃 §4.5 的 VERSION_DIVERGED 並列由使用者選改為後寫覆蓋、即時顯示
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-08
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L0 GAS-03：併發寫入與版本狀態轉移屬永久 L0 state 紅線。 L2 AH-10：涉及跨版 builds／取代脈絡或低信心退回，最終裁決永久留駐 L2。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m09/rulings.md:193-205` （`sha256: ed6a21670af1f9c154da10882786875367a256e97077eba42509ac33ec6d8bb3`；`sources: S04, S05`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m09/rulings.md:193-205 所引來源（S04, S05）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='concurrent-edit'、builds='B451-'、effective_date='2026-09-03' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m09-R004] (write-fence) 請款寫入 fence 以常數 M09_CWR2_ENFORCEMENT_ENABLED_ = false 暫停生效，程式碼...

- **基本屬性**：`id=m09-R004` ｜ `module=m09` ｜ `status=draft` ｜ `review_impact=B` ｜ `effective_date=2026-09-03` ｜ `builds=B451-`
- **裁示摘要**：請款寫入 fence 以常數 M09_CWR2_ENFORCEMENT_ENABLED_ = false 暫停生效，程式碼保留只觀測；不得重新啟用作互斥
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-08
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L0 GAS-02：請款寫入 fence 開關屬永久 L0 寫入鎖紅線。 L2 AH-10：涉及跨版 builds／取代脈絡或低信心退回，最終裁決永久留駐 L2。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m09/rulings.md:209-221` （`sha256: ed6a21670af1f9c154da10882786875367a256e97077eba42509ac33ec6d8bb3`；`sources: S06, S05`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m09/rulings.md:209-221 所引來源（S06, S05）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='write-fence'、builds='B451-'、effective_date='2026-09-03' 與 review_impact='B' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m09-R005] (acceptance) Q1～Q9 是同一條驗收不變量的兩種表述，必須一起通過，不得只過其一

- **基本屬性**：`id=m09-R005` ｜ `module=m09` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-08-21` ｜ `builds=B400-`
- **裁示摘要**：Q1～Q9 是同一條驗收不變量的兩種表述，必須一起通過，不得只過其一
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-09
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L2 AH-10：涉及跨版 builds／取代脈絡或低信心退回，最終裁決永久留駐 L2。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m09/rulings.md:223-235` （`sha256: ed6a21670af1f9c154da10882786875367a256e97077eba42509ac33ec6d8bb3`；`sources: S07`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m09/rulings.md:223-235 所引來源（S07）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='acceptance'、builds='B400-'、effective_date='2026-08-21' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m09-R006] (degrade) 降級不陪葬

- **基本屬性**：`id=m09-R006` ｜ `module=m09` ｜ `status=draft` ｜ `review_impact=B` ｜ `effective_date=2026-08-21` ｜ `builds=B333-`
- **裁示摘要**：降級不陪葬：自動機制失效的單據必須能回手動處理（可編輯、可列印、可刪除），狀態凍結不再自動同步
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-08
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L2 AH-10：涉及跨版 builds／取代脈絡或低信心退回，最終裁決永久留駐 L2。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m09/rulings.md:237-249` （`sha256: ed6a21670af1f9c154da10882786875367a256e97077eba42509ac33ec6d8bb3`；`sources: S08`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m09/rulings.md:237-249 所引來源（S08）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='degrade'、builds='B333-'、effective_date='2026-08-21' 與 review_impact='B' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m09-R007] (local-cache) IndexedDB 既有紀錄不得因登入登出、身分或權限改變、逾時、寫入或同步失敗、容量壓力等原因被 M09 主動刪除

- **基本屬性**：`id=m09-R007` ｜ `module=m09` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-08-20` ｜ `builds=B383-`
- **裁示摘要**：IndexedDB 既有紀錄不得因登入登出、身分或權限改變、逾時、寫入或同步失敗、容量壓力等原因被 M09 主動刪除；正確處理是分區保存、新 generation 驗證後才原子切換，失敗保留最後已知有效版
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-08
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L0 GAS-05：IndexedDB 禁刪不變量屬永久 L0 靜態安全紅線。 L2 AH-10：涉及跨版 builds／取代脈絡或低信心退回，最終裁決永久留駐 L2。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m09/rulings.md:251-263` （`sha256: ed6a21670af1f9c154da10882786875367a256e97077eba42509ac33ec6d8bb3`；`sources: S11`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m09/rulings.md:251-263 所引來源（S11）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='local-cache'、builds='B383-'、effective_date='2026-08-20' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m09-R008] (authority-layers) M09 本地資料層分工為三層

- **基本屬性**：`id=m09-R008` ｜ `module=m09` ｜ `status=draft` ｜ `review_impact=none` ｜ `effective_date=2026-08-20` ｜ `builds=all`
- **裁示摘要**：M09 本地資料層分工為三層：RAGIC 是正式請款業務資料的權威來源，Google Sheets 是跨電腦共用的 projection cache，瀏覽器 IndexedDB 是各電腦本地讀取加速與操作恢復資料
- **影響 L1 節點**：AH-04, AH-05, AH-07
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L2 AH-10：review_impact=none（協作分工／資料分層說明），不作 Finding B/C 依據。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m09/rulings.md:267-278` （`sha256: ed6a21670af1f9c154da10882786875367a256e97077eba42509ac33ec6d8bb3`；`sources: S16`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m09/rulings.md:267-278 所引來源（S16）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='authority-layers'、builds='all'、effective_date='2026-08-20' 與 review_impact='none' 準確，且取代／候選關係無遺漏。
  - [ ] 3. 證據層級確認（RUL008 / UNVERIFIED）：現行來源僅含 role=log，升級 approved 前須補齊 confirmed-decision 或由 Uria 直接於 PR 確認。
  - [ ] 4. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m09-R009] (rollback) 自我修復事故後確立：優先前滾修根因、不得為避責回退或叫人刪資料

- **基本屬性**：`id=m09-R009` ｜ `module=m09` ｜ `status=draft` ｜ `review_impact=B` ｜ `effective_date=2026-08-17` ｜ `builds=B329-B360`
- **裁示摘要**：自我修復事故後確立：優先前滾修根因、不得為避責回退或叫人刪資料；是否回退由 Uria 決定，需先診斷並提出選項與代價
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-08
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L2 AH-10：涉及跨版 builds／取代脈絡或低信心退回，最終裁決永久留駐 L2。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m09/rulings.md:282-294` （`sha256: ed6a21670af1f9c154da10882786875367a256e97077eba42509ac33ec6d8bb3`；`sources: S12`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m09/rulings.md:282-294 所引來源（S12）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='rollback'、builds='B329-B360'、effective_date='2026-08-17' 與 review_impact='B' 準確，且取代／候選關係無遺漏。
  - [ ] 3. 證據層級確認（RUL008 / UNVERIFIED）：現行來源僅含 role=log，升級 approved 前須補齊 confirmed-decision 或由 Uria 直接於 PR 確認。
  - [ ] 4. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m09-R010] (payment-date) 固定撥款日 30 號的業務意思是當月最後一天

- **基本屬性**：`id=m09-R010` ｜ `module=m09` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-08-26` ｜ `builds=B411-`
- **裁示摘要**：固定撥款日 30 號的業務意思是當月最後一天；公式遇到不存在的 30 號（如二月 30 日）須改判為該月實際月底（平年 28、閏年 29）
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-09
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L0 GAS-06：撥款日期換算屬永久 L0 payment 紅線。 L2 AH-10：涉及跨版 builds／取代脈絡或低信心退回，最終裁決永久留駐 L2。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m09/rulings.md:298-310` （`sha256: ed6a21670af1f9c154da10882786875367a256e97077eba42509ac33ec6d8bb3`；`sources: S13`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m09/rulings.md:298-310 所引來源（S13）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='payment-date'、builds='B411-'、effective_date='2026-08-26' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m09-R011] (half-month) 免合約請款不得新增半月結選項

- **基本屬性**：`id=m09-R011` ｜ `module=m09` ｜ `status=draft` ｜ `review_impact=B` ｜ `effective_date=2026-08-28` ｜ `builds=all`
- **裁示摘要**：免合約請款不得新增半月結選項；既有帶半月結 snapshot 的資料仍需安全顯示與 round-trip、不可改值，也不得藉此改變免合約既有手動預計撥款日行為
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-09
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L0 GAS-06：免合約半月結邊界屬永久 L0 payment 紅線。 L2 AH-10：L1 僅預篩並於信心不足或衝突時退回 L2 深度推理定稿。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m09/rulings.md:314-325` （`sha256: ed6a21670af1f9c154da10882786875367a256e97077eba42509ac33ec6d8bb3`；`sources: S14`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m09/rulings.md:314-325 所引來源（S14）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='half-month'、builds='all'、effective_date='2026-08-28' 與 review_impact='B' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m09-R012] (trigger-quota) M09 每日 90 分鐘 Trigger 配額裁示分配：M08 參考資料心跳 15 分鐘、M09 閒置心跳 24 分鐘、M...

- **基本屬性**：`id=m09-R012` ｜ `module=m09` ｜ `status=draft` ｜ `review_impact=B` ｜ `effective_date=2026-09-07` ｜ `builds=B457-`
- **裁示摘要**：M09 每日 90 分鐘 Trigger 配額裁示分配：M08 參考資料心跳 15 分鐘、M09 閒置心跳 24 分鐘、M09 實際工作 35 分鐘、保留 16 分鐘；預算用完時只留使用者正在等的正式編號繼續，其餘停到隔天
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-08
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L2 AH-10：涉及跨版 builds／取代脈絡或低信心退回，最終裁決永久留駐 L2。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m09/rulings.md:329-341` （`sha256: ed6a21670af1f9c154da10882786875367a256e97077eba42509ac33ec6d8bb3`；`sources: S15`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m09/rulings.md:329-341 所引來源（S15）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='trigger-quota'、builds='B457-'、effective_date='2026-09-07' 與 review_impact='B' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m09-R013] (manual-refresh) 手動重整是使用者當下發出的立即命令，必須走自己的路徑直接執行，不得只登記需求再等 Trigger 排程處理

- **基本屬性**：`id=m09-R013` ｜ `module=m09` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-09-06` ｜ `builds=B456-`
- **裁示摘要**：手動重整是使用者當下發出的立即命令，必須走自己的路徑直接執行，不得只登記需求再等 Trigger 排程處理；即使下一次 Trigger 完全沒有執行，使用者按下重整仍能由手動路徑自行完成；Trigger 是無人操作時的背景維護，不能成為重整能否完成的前置條件
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-08
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L2 AH-10：涉及跨版 builds／取代脈絡或低信心退回，最終裁決永久留駐 L2。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m09/rulings.md:345-357` （`sha256: ed6a21670af1f9c154da10882786875367a256e97077eba42509ac33ec6d8bb3`；`sources: S19, S20`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m09/rulings.md:345-357 所引來源（S19, S20）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='manual-refresh'、builds='B456-'、effective_date='2026-09-06' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。

### [m09-R014] (read-path) 登入、主畫面、搜尋、篩選、開明細、編輯、列印、VC、AP 等一般使用操作只讀本機資料

- **基本屬性**：`id=m09-R014` ｜ `module=m09` ｜ `status=draft` ｜ `review_impact=C` ｜ `effective_date=2026-09-05` ｜ `builds=B455-`
- **裁示摘要**：登入、主畫面、搜尋、篩選、開明細、編輯、列印、VC、AP 等一般使用操作只讀本機資料；本機缺資料時要明確提示，不得在操作中隱性即時回 RAGIC 重讀（Fresh、fallback）
- **影響 L1 節點**：AH-04, AH-05, AH-06, AH-07, GAS-08, GAS-09
- **L0／L2 留駐註記**：L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。 L2 AH-10：涉及跨版 builds／取代脈絡或低信心退回，最終裁決永久留駐 L2。
- **衝突標記**：可能衝突，待核准
- **唯讀出處**：`@ai-harness/knowledge/modules/m09/rulings.md:361-373` （`sha256: ed6a21670af1f9c154da10882786875367a256e97077eba42509ac33ec6d8bb3`；`sources: S22, S23, S24`）
- **人工核准檢核項**：
  - [ ] 1. 原文核對：檢查 @ai-harness/knowledge/modules/m09/rulings.md:361-373 所引來源（S22, S23, S24）之行號與 sha256 一致性（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）。
  - [ ] 2. 規格與影響確認：確認 scope.area='read-path'、builds='B455-'、effective_date='2026-09-05' 與 review_impact='C' 準確，且取代／候選關係無遺漏。
  - [ ] 3. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。
