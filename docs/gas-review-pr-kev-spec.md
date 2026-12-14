# GAS Review-PR × Kev L1 整合與資料整備技術規格書

> **文件狀態**：Phase 1 可施工規格基線（`enables_l1_traffic: false`）
> **適用範圍**：`ai-harness` 知識庫與 `gas-modules-private` 之資料萃取整備、條件式 LoRA 微調準則，以及融入 `@ai-harness/skills/review-pr.md` 六步審查流程之 L0／L1／L2 整合架構。
> **引用與安全規範**：本文件全面採用 `config/roots.json` 相對別名 `@<alias>/<rel-path>[:start[-end]]`，嚴禁本機使用者絕對路徑、外部 URL 或 `SEC005` 禁用確認詞。

---

## 1. `ai-harness` 與 `gas-modules-private` 資料萃取地圖

### 1.1 知識庫結構與萃取清點

依 `@ai-harness/knowledge/README.md:1-228`、`@ai-harness/knowledge/KNOWLEDGE_INDEX.md:1-36` 與 `@ai-harness/skills/SKILL.md:1-44`，`ai-harness` 知識庫與 L0 靜態閘門之萃取來源盤點如下：

| 來源檔案（別名與行號） | 類型與現況 | 格式與結構特徵 | 目標用途與層級歸屬 |
|---|---|---|---|
| `@ai-harness/knowledge/modules/m08/rulings.md:1-1137` | 29 條 ruling（`m08-R001`–`m08-R029`），全數 `status: draft` | `ruling` YAML fenced code block；`approved = 0` | 供 `AH-06` 草稿衝突預篩樣本；**僅作草稿比對基準** |
| `@ai-harness/knowledge/modules/m09/rulings.md:1-399` | 14 條 ruling（`m09-R001`–`m09-R014`），全數 `status: draft`；另含 N1 批 5 筆待核對候選（`:385-399`） | `ruling` YAML fenced code block（`m09-R001`: `:163-175`、`m09-R002`: `:177-189`、`m09-R014`: `:361-373`） | 供 `AH-06`、`GAS-08`、`GAS-09` 草稿對照樣本；**嚴禁判 C** |
| `@ai-harness/knowledge/modules/m08/specs/glossary.md:1-758` | M08 用詞約定 v1.9，`status: draft` | **Markdown 表格雙格式之一**：表頭 `| 詞 | 定義（逐字引用） | 出處 | 使用的 BDD Scenario | 備註 |`（如 `:594`、`:609`、`:635`），0 個 `###` 詞條標題 | 供 `AH-05` 展平檢索與 `AH-09`（L0）共同語言覆蓋比對 |
| `@ai-harness/knowledge/modules/m09/specs/glossary.md:1-620` | M09 用詞約定 v1.7，`status: draft` | **Markdown `### <ID>` 雙格式之二**：分節標題 `### <ID> <詞>`（如 `:318` `### A1 重整`），共 37 個 `###` 標題、0 列表格列 | 供 `AH-05` 展平檢索與 `AH-09`（L0）`parse_glossary()` 雙格式解析 |
| `@ai-harness/knowledge/modules/m08/specs/bdd-scenarios.md:1-5928` | M08 BDD 情境 v1.16，`status: draft` | 結構化 Feature／Scenario 與條款出處 | 供 `AH-05` RAG 片段裁剪與 PR-to-BDD 情境對應 |
| `@ai-harness/knowledge/modules/m09/specs/bdd-scenarios.md:1-5833` | M09 BDD 情境 v2.71，`status: draft` | 第 4 節「衝突、取代關係與待核對範圍」（`:4153-4215`）紀錄跨版部分取代，如 **`F73`／`F88`**（`:4158`、`:1562-1567`、`:1572`） | `AH-05` 裁剪標的；**`F73`／`F88` 跨版部分取代強制留駐 L2 `AH-10`** |
| `@ai-harness/setup/check-lib/patterns.txt:1-16` | L0 機密／PII／URL 規範 | `SEC001`–`SEC003` 共 16 條正則規則；搭配 `@ai-harness/setup/check-lib/schema.json:1-203` | 對應 `config/secret_patterns.txt` 前置清洗（永久 L0） |
| `@ai-harness/setup/l0-gates/cli.py:1-959` | Phase 0 L0 確定性閘門 CLI | `main()`（`:941`）與 `build_parser()`（`:780`），exit `0`／`1`／`2` | **永久 L0**，絕不下放至 Kev L1 |
| `@ai-harness/setup/l0-gates/knowledge_gates.py:1-1063` | 權威排序、裁示 lint 與術語表閘門 | `evaluate_authority()`（`:337`）、`lint_ruling_output()`（`:762`）、`parse_glossary()`（`:853-925` 同時解析 m08 表格與 m09 `### <ID>` 雙格式） | **永久 L0**（`AH-01`、`AH-02`、`AH-03`、`AH-09`） |
| `@ai-harness/setup/l0-gates/gas_static_lint.py:1-3606` | GAS V3.7 靜態安全不變量與公開面 linter | `check_public_surface()`（`:873`）、`lint_gas_v37()`（`:3533`）涵蓋權限、寫入鎖、`callRagicApi_`、IndexedDB 禁刪 | **永久 L0**（`AH-08`、`GAS-01`–`GAS-06`） |
| `@ai-harness/setup/l0-gates/gas_repo_verify.py:1-757` | 跨平台唯讀 GAS 倉庫衛生驗證器 | `verify_gas_repo()`（`:300`），移植自 `@gas-modules-private/tools/verify-repo.ps1:1-516` 與 `@gas-modules-private/tools/m09-public-surface.cjs:1-152` | **永久 L0**（`GAS-04`、`GAS-07`） |

### 1.2 `F73`／`F88` 跨版部分取代保留 L2 `AH-10` 契約

依 `@ai-harness/knowledge/modules/m09/specs/bdd-scenarios.md:4158`、`1562-1567`、`1572` 實證紀錄，`F88`（2026-09-23）僅取代 `F73`（2026-09-21）的「自動觸發節奏」（改為首次恢復可立即送、之後非手動情況下每筆至少間隔 60 秒取得下一次自動機會），並**不**影響 `F73` 其餘規則（失敗保留草稿、手動每按一次送一次、三次停止等），亦**不**恢復更早被 `F73` 取代的 `B457_F5` 立即重試。此類跨文件部分子句取代與多跳語意合讀，屬於 System 1 已知多跳更新瓶頸（`@spike06/docs/03-nodes-ai-harness.md:51`），**必須永久留駐 L2 `AH-10`**，嚴禁下放至 Kev L1。

---

## 2. `draft` 隔離與過期／缺源治理

### 2.1 全庫 `draft` 現況與「嚴禁輸出 Finding C」硬鎖

1. **全庫裁示數量與核准狀態揭露**：
   - `ai-harness` 目前收錄共 **43 條** ruling（`@ai-harness/knowledge/modules/m08/rulings.md` **29** 條、`@ai-harness/knowledge/modules/m09/rulings.md` **14** 條），全數處於 `status: draft`（`draft = 43`、**`approved = 0`**），且 `modules/<m>/specs/` 下之 `glossary.md` 與 `bdd-scenarios.md` 亦全為 `status: draft`（對齊 `@ai-harness/knowledge/modules/m09/rulings.md:159` 與 `reports/dataset-validation.json` `ruling_corpus_disclosure`）。
2. **嚴禁輸出 Finding `C`（強制阻斷）**：
   - 依 `@ai-harness/knowledge/README.md:179` 與 `@ai-harness/skills/shared/ai-operations.md:22`，**唯有 `status: approved` 之 ruling 方可作為 Finding `C` 裁決依據**。
   - 在 `approved = 0` 的現行基線下，無論任何階段（Phase 1 離線評測、Phase 2 Shadow Mode 或審查整合），Kev L1 與審查外層 Sidecar **嚴禁輸出 Finding `C`**（`finding_c_permitted: false`）。
   - 凡涉及 `draft` ruling（包含 `m09-R001`、`m09-R002`、`m09-R014` 等 `review_impact: C` 草稿條目）之任何疑似衝突，一律由 L0 硬鎖固定標註為 **「可能衝突，待核准」**（樣本欄位固定 `status: "draft"` 與 `conflict_note: "可能衝突，待核准"`），不得升級為已核准之阻斷判決。

### 2.2 過期快照與缺源狀態揭露（`2026-12-10` / `SOURCE_UNAVAILABLE`）

1. **知識庫新鮮度揭露**：`@ai-harness/.harness-last-pull:1` 內容為 **`2026-12-10`**，依 `@ai-harness/skills/SKILL.md:21` 標註為 **`possibly stale`**；所有依賴該快照產出之評估結果與資料集報告均須連帶標記快取日期，不得宣稱為即時最新狀態。
2. **本機文件目錄缺源揭露**：在無掛載本機文件庫時，`gas_docs_path` 狀態為 **`SOURCE_UNAVAILABLE`**（依 `@ai-harness/skills/SKILL.md:24` 與 `@ai-harness/knowledge/README.md:199-218` 決策樹判定）。在此狀態下只可依據 `ai-harness/knowledge/` 內已有檔案與 `KNOWLEDGE_INDEX.md` 作答，嚴禁推論或捏造未取用文件內容；對照 `local_owner_doc` 之來源雜湊若缺檔則標註 `SOURCE_UNAVAILABLE`，若雜湊不符則標註 `SOURCE_HASH_MISMATCH` 並立即停止引用。

### 2.3 永久排除清單（21 個 L0 紅線節點與 `AH-10` 永不進 Kev 資料集）

依 `config/nodes.json` 與 `src/kevh/redline.py`（`redline.assert_l1()` 違規即拋 `RedlineViolation`），以下節點**永久禁止**下放至 Kev／Laya 或混入任何 `data/golden/`、`data/lora/` 資料集：

- **21 個 L0 確定性紅線節點**（涵蓋 `permission`、`payment`、`state`、`lock`、`hash`、`approved` 紅線）：
  - `workflow`（9 個）：`WF-02`、`WF-04`、`WF-05`、`WF-06`、`WF-07`、`WF-10`、`WF-11`、`WF-13`、`WF-14`
  - `ai_harness`（5 個）：`AH-01`、`AH-02`、`AH-03`、`AH-08`、`AH-09`
  - `gas_modules_private`（7 個）：`GAS-01`、`GAS-02`、`GAS-03`、`GAS-04`、`GAS-05`、`GAS-06`、`GAS-07`
- **2 個 L2 深度推理節點**（永久保留 System 2）：`AH-10`、`WF-09`

僅已註冊之 11 個 L1 節點（含與 `review-pr.md` 直接相關之 `AH-04`、`AH-05`、`AH-06`、`AH-07`、`GAS-08`、`GAS-09`）可進入 Kev 資料集與離線評測管線。

---

## 3. 增量更新與防洩漏整備流程

本節對齊已合併落地之 M4 資料整備管線（`src/kevh/dataset/schema.py`、`src/kevh/dataset/pipeline.py`、`src/kevh/dataset/leakage.py` 與 `reports/dataset-validation.json`）：

### 3.1 `source_sha256` 增量比對與快取失效機制

1. **檔案層級雜湊追蹤**：所有來源文件於讀取時計算 64 碼小寫十六進位 `source_sha256`（`schema.py:91-97` `sha256_file()`），並與 `source_ref`（別名＋相對路徑）綁定。
2. **雙層快取簽章**：`pipeline.py:106-131` 透過 `_shared_code_fingerprint()`（對 `schema.py`、`sources.py`、`leakage.py`、`extractors/_common.py` 計算雜湊）與 `_node_cache_signature()`（結合節點擷取器 SHA-256、所有來源檔 `sources` 雜湊映射與 `splits` 指派），僅在簽章未變動時重用既有節點樣本；只要任一唯讀來源檔或擷取規則異動，即自動失效並重算受影響節點。
3. **唯讀一致性驗證**：`scripts/build_dataset.py --check` 重新從唯讀來源計算全量樣本並逐列比對磁碟上之 `data/golden/*.jsonl`、`data/lora/train.jsonl`、`data/lora/val.jsonl`，確保無漂移、無手工竄改且零修改四個唯讀專案。

### 3.2 四層零洩漏防護與 `secret_scan.py` 前置清洗

1. **第一層 — `source_sha256` 跨 split 零重疊**：同一唯讀來源檔之 `source_sha256` 只允許指派至單一 split（`train`／`val`／`golden` 互斥），`leakage.py:156-194` 驗證全域與每節點重疊數均為 `0`。
2. **第二層 — `scenario_group_id` 跨 split 零重疊**：同一情境群組識別碼不得跨 split 出現（`leakage.py:197-235`），全域與每節點重疊數均為 `0`。
3. **第三層 — `state` 內答案字面防洩漏**：`schema.py:167-179` `check_answer_leakage()` 強制阻擋樣本 `state` 內夾帶答案字面（如 `AH-06` 之 `Finding A/B/C`、`review_impact: A/B/C`、`draft_conflict`、`此修法會改變同仁操作方式：` 及 `AH-04` 之技能名稱字面），`answer_leak_count = 0`。
4. **第四層 — `decision_core`／`finding_proposal` 與全狀態近重複檢核**：`leakage.py:82-128` `extract_decision_core_views()` 剝除 `source_excerpt` 與背景中繼欄位後，獨立針對 `decision_core` 與 `finding_proposal` 等核心情境欄位及全狀態文字執行 5-gram 字元 shingle Jaccard（門檻 `< 0.80`）跨 split 比對。依 `reports/dataset-validation.json` 實測，`decision_core.max_cross_split_similarity = 0.3612`、`near_duplicate.max_cross_split_similarity = 0.6707`，精確重複與近重複皆為 `0`。
5. **`secret_scan.py` 前置清洗**：資料寫出前經 `schema.py:100-125` `sanitize_text()` 依 `config/secret_patterns.txt`（`SEC001`–`SEC005`）清洗任何 Google 資源 ID、密鑰、PII、外部 URL、本機使用者絕對路徑與 `SEC005` 禁用確認詞，確保 `secret_scan_findings = 0`。目前 M4 實產 11 個 L1 節點共 **897** 筆樣本（`golden`: **497**、`train`: **265**、`val`: **135**），全數保留 `status: "draft"` 與 `conflict_note: "可能衝突，待核准"`。

---

## 4. 條件式 LoRA 微調觸發與驗收準則

### 4.1 觸發門檻（嚴格條件式啟動）

1. **零微調＋溫度縮放優先**：Phase 1 先以凍結預訓練權重（`kev-0.8b`、`kev-4b` 與備選 `laya-multilingual`）執行離線評測，並僅利用 `val` 分割進行溫度縮放（temperature scaling）校準 `ece_calibrated`。
2. **唯一觸發條件**：僅當零微調＋`val` 溫度縮放後於 `golden` 集仍**未達** `config/thresholds.json` 規定之 **`ece_max = 0.05`**（即 `ece_calibrated > 0.05`，報告裁決 `verdict == "TRIGGER_LORA"`）時，方得觸發條件式 LoRA 微調。若零微調＋溫度縮放已滿足 `ECE <= 0.05` 且 `abstain_rate <= 0.35`（在 `abstain_threshold` `0.75`–`0.85` 區間），禁止無故啟動微調。

### 4.2 資料量、分層防洩漏切分與 Kev LoRA 架構參數

| 項目 | 規格基準與強制要求 |
|---|---|
| **訓練集（`train`）** | 使用 `data/lora/train.jsonl`（M4 現況 **265** 筆，11 個 L1 節點各 `24–25` 筆）；擴充時每節點至少 `24` 筆且來源檔案必須與 `val`／`golden` 嚴格互斥 |
| **驗證／校準集（`val`）** | 使用 `data/lora/val.jsonl`（M4 現況 **135** 筆，11 個 L1 節點各 `12–15` 筆）；專供早停選擇與溫度縮放擬合，禁止外洩進訓練梯度 |
| **黃金盲測集（`golden`）** | 使用 `data/golden/all.jsonl`（M4 現況 **497** 筆，每節點 `44–48` 筆 `>= 40`）；全程凍結僅供最終評測，嚴禁參與任何訓練或超參數調校 |
| **四層防洩漏重驗** | 任何微調資料擴充後必重跑 `scripts/build_dataset.py --check`，確認 `source_sha256`、`scenario_group_id`、`state`、`decision_core` 與 `finding_proposal` 零跨分割洩漏 |
| **基礎架構與 LoRA Rank** | 對齊 `@spike06/docs/01-oss-matrix.md:24` 與 `@spike06/REPORT.md:53`：`jaredpalmer/kev` 凍結 Qwen3.5（`0.8B`／`4B`）底座＋**LoRA rank 16**＋pointer head，於 Apple Silicon MLX 本機訓練與推論；多題評估嚴格走 `is_hybrid()` / `forward_rows_batch()` 或一題一列隔離路徑 |
| **禁止引入未核准定案標籤** | 微調訓練集沿用 `status: "draft"` 與 `conflict_note: "可能衝突，待核准"` 隔離，不得寫入 Finding `C` 樣本 |

### 4.3 微調後複測驗收與失敗回滾準則

1. **三項強制驗收門檻**（缺一不可，且嚴禁放寬 `config/thresholds.json`）：
   - 校準後期望校準誤差：**`ece_calibrated <= 0.05`**（`ece_max`）
   - 棄權率與信心分離：於 `abstain_threshold` ∈ `[0.75, 0.85]` 區間內依 **`answer_confidence`**／`entropy_confidence`（非 `score`）觸發棄權，實測 **`abstain_rate <= 0.35`**（`abstain_rate_max`）
   - 風險控制：高風險偽陰性率 **`false_negative_rate <= l2_baseline_fn_rate`**（不劣於 L2 基線）。
2. **未達標回滾處置**：若條件式 LoRA 微調後複測仍未通過上述任一門檻（`verdict == "NO-GO"`），**立即放棄該 LoRA 檢查點**，維持既有的 **`L0 + L2`** 雙層架構（`enables_l1_traffic: false`），並擴充 `train`/`golden` 人工覆核樣本後才可重新評測。

---

## 5. 融入 `@ai-harness/skills/review-pr.md` 6 步審查流程設計

本節將 `@ai-harness/skills/review-pr.md:29-194` 的六步審查流程、六大硬閘門與 `@ai-harness/skills/shared/ai-operations.md:21-24,105-106` 拆解為 **L0（確定性程式，0 token）→ L1（Kev 型別化預篩，低信心棄權）→ L2（System 2 深度推理）** 三層協作架構：

### 5.1 六步審查流程分層映射表

| `review-pr.md` 步驟 | L0 確定性閘門（0 token，永久留 L0） | L1 Kev 預篩節點（`abstain_threshold = 0.75–0.85` 依 `answer_confidence` 退回 L2） | L2 深度推理與最終定稿（含 `AH-10`） |
|---|---|---|---|
| **步驟 1：鎖定審查邊界**<br/>（`review-pr.md:38-59`） | 鎖定 `base`／`head`／`merge-base` 三個 SHA、三點 `git diff <base>...<head>`、`fetch_review_threads.sh` 兩層分頁與 `[G-CLEANUP]` 暫存 worktree／`refs/review-tmp/` 權責 | 無 L1 節點（邊界與 git 狀態屬 `state` 紅線） | PR 討論串失敗碼與 merge readiness 影響判讀 |
| **步驟 2：建立契約：先讀文件，再看程式碼**<br/>（`review-pr.md:60-90`） | `AH-01`（`status == approved` 過濾、`SOURCE_HASH_MISMATCH`、`draft` 鎖）、`AH-03`（6 步／5 級 `role` 排序）、`AH-09`（`glossary.md` 雙格式覆蓋檢查）、先凍結展開檔 SHA-256 | **`AH-04`**（`Choice`，`threshold: 0.75`：技能路由與輸入分流）<br/>**`AH-05`**（`Score`，`threshold: 0.75`：對 **5,427** 行 RAG JSON 展平後以 `score` 裁剪 Top-K 片段，`< 0.75` 依 `answer_confidence` 退回 L2）<br/>**`AH-07`**（`Noul`，`threshold: 0.80`：L0 核對已搜尋範圍後，依 `ai-operations.md:105-106` 預篩問 Uria 四條件門檻） | **`AH-10`** 裁決跨版部分取代鏈（如 `F73`／`F88`）；依最終結果子句撰寫「同仁做什麼→最後看到什麼」完成條件清單與凍結審查案例表 |
| **步驟 3：讀 diff，並追蹤功能落地位置**<br/>（`review-pr.md:92-112`） | `GAS-01`–`GAS-07` 與 `@ai-harness/setup/l0-gates/gas_static_lint.py`、`@gas-modules-private/tools/m09-public-surface.cjs:1-152`、`@gas-modules-private/tools/verify-repo.ps1:1-516`（權限 `enforceActionPermission_`、寫入鎖 `M09_CWR2_*`、`callRagicApi_`、IndexedDB 禁刪、`alert()`/`confirm()` diff lint） | **`GAS-08`**（`Noul`，`threshold: 0.85`：針對 `@gas-modules-private/m09/index.html:2288-2325` 預篩撞票重試遮罩／擴張風險）<br/>**`GAS-09`**（`Score`，`threshold: 0.85`：針對 `@gas-modules-private/m09/程式碼.js:23816-23857` 與 `@gas-modules-private/m09/程式碼.js:26778-26797` 預篩列印快照退化與 BDD 相關度） | 逐檔完成「每段變更三問」、追問**第四問**（完成條件走不走得完）與**兩種失敗**（暫時性失敗 vs 確定性失敗）至最終畫面與可行出口 |
| **步驟 4：比例驗證**<br/>（`review-pr.md:113-126`） | `git ls-files` 核實測試檔、`git -c core.whitespace=cr-at-eol diff --check`、`process.env` 分支盤點與 `[G-STANDIN]` 替身限制檢查 | 無 L1 節點（測試執行與退出碼判讀屬確定性證據） | behavioral fixture 語意判讀與跨模組覆蓋缺口評估 |
| **步驟 5：整合為 finding**<br/>（`review-pr.md:128-152`） | **L0 草稿硬鎖**：全庫 `approved = 0`，阻斷任何 Finding `C` 輸出並強制加註「可能衝突，待核准」；檢核 B 類固定前綴「此修法會改變同仁操作方式：…」與 `[G-NODOWNGRADE]` 嚴重度下限 | **`AH-06`**（`Choice`，`threshold: 0.85`：對齊 `ai-operations.md:21-24` 執行 Finding `A`／`B`／`draft_conflict` 預分類；低於 `0.85` 依 `answer_confidence` 退回 L2） | 撰寫三段式 finding、具出處之 `[G-CLOSURE]` 關閉斷言、`[G-SELFCHECK]` 修法自檢與五態判定（`Confirmed`／`Partially confirmed`／`Duplicate`／`Rejected`／`Unverified`） |
| **步驟 6：交付前自檢與報告**<br/>（`review-pr.md:154-194`） | L0 逐項檢核六大硬閘門 **`[G-STANDIN]`、`[G-NODOWNGRADE]`、`[G-CLOSURE]`、`[G-SELFCHECK]`、`[G-RAG]`、`[G-CLEANUP]`**、完整報告與 PR 留言分離規則、以及禁止未經跨工具複審發布 | 無 L1 節點（交付閘門必須 `fail-closed`） | 跨工具獨立複審（如 Codex CLI 唯讀複審）與 merge readiness 總結 |

### 5.2 三大 `gas-modules-private` 實碼錨點與 L1 預篩邊界

1. **`GAS-08` — 前端撞票重試遮罩風險預篩（`@gas-modules-private/m09/index.html:2288-2325`）**：
   - 該區段實作 Build #335 `M09_BUSY_RETRY_DELAYS_MS_ = [2000, 3000, 4500, 6750, 10125]` 與 `_m09IsClaimWriteBusyError_`（`:2318-2325`），僅在「取票被擋（未送出 POST）」時退避重試，並明確排除 `claim_write_reservation_(lost|release_failed|readback_mismatch|renew_readback_mismatch)` 與 `rollback drain`（`:2298-2301`、`:2321`），重試期間維持 `showLoading` 遮罩與 `lockKey` 防雙發（`:2304-2305`）。
   - **L0 → L1 → L2 分工**：L0 先靜態核對錯誤碼排除正則、退避陣列與 POST 前置位置；L1 `GAS-08`（`Noul`，`threshold: 0.85`）預篩 diff 是否將重試範圍擴及票後失敗／確定性失敗，或演變為變相「把擋做得更聰明」掩蓋第四問無終點停等。因 `m09-R001` 目前為 `draft`，任何疑慮均於 `answer_confidence < 0.85` 時退回 L2，且僅得標註「可能衝突，待核准」，嚴禁輸出 Finding `C`。
2. **`GAS-09` — 列印快照驗證與靜默退化預篩（`@gas-modules-private/m09/程式碼.js:23816-23857` 與 `@gas-modules-private/m09/程式碼.js:26778-26797`）**：
   - `_m09CollectClaimPrintDataFromSnapshot_`（`:23816-23857`）先驗 `_m09VerifyClaimOutputSnapshot_`、`readClaimCacheRow_`、`_assertM09ClaimScope_`、`recordVersion` 一致性及 `_m09ClaimDetailCacheFresh_`（遇 `M09_PRINT_SNAPSHOT_UNFRESH_BLOCK_REASONS_` 則回傳 `null`）；`handleGenerateClaimPrint`（`:26778-26797`）於 `:26781` 呼叫 `_m09CollectClaimPrintDataFromSnapshot_(data) || collectClaimPrintData_(data.claimId, { mode:'auto' })`。
   - **L0 → L1 → L2 分工**：L0 先過濾快照驗證與 `enforceActionPermission_` 符號異動；L1 `GAS-09`（`Score`，`threshold: 0.85`）將 PR diff 與 BDD 列印情境（及 `m09-R002`／`m09-R014` 草稿條目）執行相關度評分（`score` 排序）並檢核快照退回 `collectClaimPrintData_` 時是否違反只讀本機原則或造成靜默退化；棄權依據嚴格使用 `answer_confidence < 0.85`（與 `score` 分離），不確定即退回 L2。

### 5.3 六大 L1 節點 `abstain_threshold` 統一棄權契約

依 `config/thresholds.json`（`ece_max = 0.05`、`abstain_rate_max = 0.35`、`abstain_threshold_range = [0.75, 0.85]`）與 `config/nodes.json`：

- `AH-04`（`choice`）：`abstain_threshold = 0.75`
- `AH-05`（`score`）：`abstain_threshold = 0.75`（`score` 僅作片段相關度排序與裁剪，棄權必依 `answer_confidence`／`entropy_confidence`）
- `AH-06`（`choice`）：`abstain_threshold = 0.85`（`draft` 衝突一律鎖為「可能衝突，待核准」，禁輸出 Finding `C`）
- `AH-07`（`noul`）：`abstain_threshold = 0.80`（L0 先確認窮盡搜尋範圍，四條件預篩不足信心退回 L2）
- `GAS-08`（`noul`）：`abstain_threshold = 0.85`
- `GAS-09`（`score`）：`abstain_threshold = 0.85`（`score` 僅作 BDD 匹配排序，棄權必依 `answer_confidence`／`entropy_confidence`）

---

## 6. 效率與品質量化目標、Phase 2 Shadow Mode 與回滾

### 6.1 Spike-06 參數假設（`UNVERIFIED`）與待實測取代指標

| 指標類別 | Spike-06 參數試算假設（`UNVERIFIED`） | Phase 1 / Phase 2 實測取代目標與硬門檻 |
|---|---|---|
| **校準誤差（ECE）** | 模型群組假設 `e_L1`：`0.04`–`0.05`（`@spike06/docs/06-quant.md:80-84`） | **硬門檻**：實測 `ece_calibrated <= 0.05`（黃金集離線與 Phase 2 連續 `>= 200` 筆線上影子實測） |
| **棄權率（`abstain_rate`）** | 假設 `0.15`（WF）／`0.20`（AH）／`0.18`（GAS） | **硬門檻**：於 `abstain_threshold` `0.75–0.85` 區間實測 `abstain_rate <= 0.35` |
| **高風險漏攔（偽陰性）** | 假設三層整體誤差降至 `0.0294`（相對降 `50.86%`） | **硬門檻**：`false_negative_rate <= l2_baseline_fn_rate`，高風險漏攔（含 Finding B/C 邊界與 Major 缺陷）`= 0` |
| **RAG 裁剪與 Token 節省** | 假設 `AH-05` 將 5,427 行 RAG 壓縮 70% 至 `5,400` tokens，總 Token 節省 `68.28%`（`@spike06/docs/06-quant.md:95,112`） | 以 Phase 1/2 實測壓縮比、多跳線索保留率與真實 Token 消耗取代 `@spike06/data/quant_model.json` 假設值 |
| **本機延遲與記憶體** | 本機 Apple M1 Max 64GB 延遲與峰值為 `UNVERIFIED` | 以 `kev-0.8b`／`kev-4b`（MLX）與 `laya-multilingual`（ONNX）實測 `latency_ms.p50/p95` 與 `peak_unified_memory_mb` 取代 |

### 6.2 Phase 2 Shadow Mode 與 5 分鐘回滾機制

1. **Phase 2 Shadow Mode 運作契約**（對齊 `@spike06/docs/07-roadmap.md:56-59,77`、`@spike06/data/roadmap.json:109-148` 與 `@ai-harness/skills/review-pr.md:224-235`）：
   - 嚴格設定 **`shadow_only: true`**、**`enables_l1_traffic: false`**、**`decision_applied: false`**、**`finding_c_permitted: false`**（條件式接線閘門 `verify_wiring_gate()` 僅於 `reports/phase1-lora-benchmark.json` 達成 `verdict == "GO"` 時始放行；`@ai-harness/skills/review-pr.md:224-235` 純附加旁路小節，不改動既有第 1–222 行主流程與 6 項硬閘門）。
   - 審查主流程 100% 由既有 **L0 + L2** 執行；本機離線服務由 `scripts/serve_kev.sh` 啟動（`127.0.0.1`、`HF_HUB_OFFLINE=1`），經 `dispatch_review_pr_shadow(..., kev_client=KevClient(...), background=True, timeout_seconds=2.0)` 串接 `verify_wiring_gate()`、`resolve_shadow_mode()`、`build_kev_shadow_predictor(KevClient(...), one_question_per_request=True)`（將型別化 `questions` 與 `answers[qid]` 展開為頂層 `answer_confidence` 並嚴格維持 `[C-SCORE-CONFIDENCE]` `score`／`answer_confidence` 分離）與 `kevh.shadow.run_shadow_comparison()`（搭配 `ShadowLogger` 與 `SlidingWindowAnomalyDetector`），於步驟 2／3／5 取得 L2 結果後以只讀深拷貝、daemon 背景非同步與雙層逾時保護（fail-open to L2）寫入 `.scratch/shadow-logs/*.jsonl`（嚴禁寫入源程式碼、密鑰、PII、URL 或本機使用者絕對路徑，須通過 `secret_scan.py`）。
2. **觸發回滾條件**：滑動視窗（`>= 50` 筆）實測 `ECE > 0.05`、高風險偽陰性漏攔 `>= 1` 次、`abstain_rate > 0.35` 持續兩輪、`AH-05` 裁剪遺漏 `supersedes`/`draft` 標註，或旁路日誌觸發 `secret_scan.py` 告警。
3. **5 分鐘內停用 L1 預篩開關（一鍵回滾步驟）**：
   - **第 0–1 分鐘**：切換全域環境開關 `KEVH_L1_ENABLED=0` 或節點級開關 `KEVH_NODE_<ID>_MODE=l2_only`（停用目標 `AH-04`..`AH-07`、`GAS-08`、`GAS-09` 之 L1 預篩），下一次審查調度立即無損退回全量 `L2_llm`。
   - **第 1–3 分鐘**：確認所有審查步驟皆已回復 `L0 + L2` 路徑，且 L0 硬閘門（`AH-01`、`gas_static_lint.py`、`gas_repo_verify.py`、`[G-STANDIN]`..`[G-CLEANUP]`、`draft` 禁 Finding `C` 鎖）維持啟用且零放寬。
   - **第 3–5 分鐘**：對 `.scratch/shadow-logs/` 執行 `secret_scan.py` 稽核並封存異常視窗紀錄供離線覆盤。

---

## 待驗證假設

1. **A3 確定性規則推導標籤假設（`assumption_a3`）**：依 `reports/dataset-validation.json` 揭露，M4 資料集（含 `AH-05`／`AH-06`／`AH-07`／`GAS-09` 之 `paired_target_and_excerpt` 配對情境）標籤由確定性規則推導，不等同真實歷史 PR 人工標註；ECE 外部效度必須於後續經人工抽樣雙重覆核驗證。
2. **A4 L2 審查基線與跨工具複審一致性假設**：目前尚未取得真實多輪 GAS PR 之 L2 基線偽陰性率分布，且不同唯讀複審模型（如初審與複審實例）在第四問與 `bounded gap` 判定上的一致性基線仍屬 `UNVERIFIED`，須於 Phase 2 Shadow Mode 對照實測。
3. **繁體中文＋GAS 領域 ECE 與硬體資源實測前提**：`kev-0.8b`、`kev-4b` 與 `laya-multilingual` 在繁體中文與 M08/M09 業務術語下的實際 `ECE`、棄權曲線與 Apple M1 Max 64GB 統一記憶體峰值／p95 延遲均為 `UNVERIFIED`，未達 `ECE <= 0.05` 前絕不進入 Phase 2／Phase 3。
4. **`AH-05` 展平 70% 壓縮無失真假設**：5,427 行 RAG JSON 經 L0 展平再由 `AH-05` `Score` 裁剪 70% 後，對間接跨版取代線索（如 `F73`／`F88` 鄰近段落）是否造成漏接，尚待 Phase 1/2 實測確認。

---

## 風險與限制

1. **43 條 `draft` ruling 治理與資料過期／缺源風險**：`ai-harness` 全庫 43 條 ruling（`m08`: 29、`m09`: 14）目前 `approved = 0`、`.harness-last-pull` 為 `2026-12-10`（`possibly stale`）、且 `gas_docs_path` 為 `SOURCE_UNAVAILABLE`。在完成 Uria 人工核准升級前，系統永遠嚴禁輸出 Finding `C`，所有草稿衝突僅標「可能衝突，待核准」，可能導致 `AH-06` 審查輔助價值受限與保守棄權率偏高。
2. **Kev 混合底座多題串味風險**：Qwen3.5 屬混合底座（含忽略 attention mask 的 Gated DeltaNet 層），若實作端未走 `is_hybrid()` / `forward_rows_batch()` 或一題一列隔離路徑，將造成多題評測（如 `AH-05`／`GAS-09`）機率污染與校準失真。
3. **兩份 `glossary.md` 格式分歧解析風險**：`m08/specs/glossary.md` 採 Markdown 表格格式而 `m09/specs/glossary.md` 採 `### <ID>` 分節標題格式，任何自寫擷取器若未對齊 `@ai-harness/setup/l0-gates/knowledge_gates.py:853-925` 的 `parse_glossary()` 雙格式解析器，將造成術語遺漏或錯行對照。
4. **`gas-modules-private` 行號漂移與 PowerShell 跨平台落差**：`@gas-modules-private/m09/index.html:2288-2325` 與 `@gas-modules-private/m09/程式碼.js:23816-23857`、`@gas-modules-private/m09/程式碼.js:26778-26797` 行號綁定現行唯讀基準 commit；上游若修改檔案，需同步更新錨點並重跑 `verify_specs.py --spec gas-review-pr`，且日常驗證須統一依 `@ai-harness/setup/l0-gates/gas_repo_verify.py` 跨平台執行，不可仰賴 Windows 專屬之 `verify-repo.ps1`。
5. **模型微調過擬合與門檻誠實原則**：條件式 LoRA（rank 16）於小樣本（每節點 `train` 24–25 筆）下存在過擬合風險；若實測未達 `ECE <= 0.05` 或偽陰性劣於 L2，必須如實判定 `NO-GO` 並回滾至 `L0 + L2`，嚴禁放寬 `config/thresholds.json`。
