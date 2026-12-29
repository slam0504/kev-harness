# 核准紀錄：WF-15 程式碼視窗截斷修正與公開 v2 基準升版（KEVV2） v1

- 版本：v1
- 規格路徑：docs/acceptance/wf15-v2-baseline.md
- 規格 commit：eecdffa2d2a55151e84d4fb9e97809a785a35eae
- 規格雜湊：e61ff8de8a94fc45623be43bcbf0581cb0ec2d7e
- 核准日期：2026-12-29
- 使用者原話：「核准 v1 規格（commit eecdffa）：同意 docs/acceptance/wf15-v2-baseline.md 全部 3 個情境與 7 筆案例，無人工例外。」
- 核准範圍：新增 7、修改 0、移除 0、未變 0；區段變動：開頭、案例展開檢查清單、人工例外申請、索取清單

## 接受的例外

| 案例 ID | 例外種類 | 剩餘風險 |
|---|---|---|

## 本版差異

- 摘要：新增 7、修改 0、移除 0、未變 0；區段變動：開頭、案例展開檢查清單、人工例外申請、索取清單

| 異動 | 項目 | 說明 | 來源 |
|---|---|---|---|
| 新增 | KEVV2_S01_1 | 16 行密集程式碼超過 `max_chars=400`，關鍵字位於第 16 行 | 使用者核定方案（修 `extract_code_units` 截斷漏行） |
| 新增 | KEVV2_S01_2 | 單行字元數大於 `max_chars` 後緊接另一關鍵行、空白檔與超過 `window_lines * 60` 行的長檔 | 案例展開檢查清單（輸入邊界值防無窮迴圈） |
| 新增 | KEVV2_S01_3 | 模擬 `test-reviewer-adapter.sh` 兩處 `聚焦權限邊界檢查` 位移至第 416 與第 436 行 | 漂移實測根因（修補 `WF-15` 訓練集高風險遺失） |
| 新增 | KEVV2_S02_1 | 檢驗公開資料集與 `source_pin.json` 升版鎖定狀態 | 使用者核定方案（升版鎖定至 `workflow` `10e02df3`） |
| 新增 | KEVV2_S02_2 | 於隔離暫存目錄移除 `source_pin.json` 或竄改來源雜湊與 JSONL 內容 | 既有 M7 fail-closed 行為回歸保護（行為狀態：既有） |
| 新增 | KEVV2_S03_1 | 以子程序執行 `build_dataset.py --public --check` 與 `--public --check-upstream-drift --json`（鎖定 `@workflow` 提交 `10e02df3`） | 案例展開檢查清單（真實 CLI 入口端到端驗證） |
| 新增 | KEVV2_S03_2 | 以無效旗標組合 `--public --check --check-upstream-drift` 與路徑穿越 `--review-out ../escape.json` 呼叫 CLI | 既有 M7 CLI 防呆回歸保護（行為狀態：既有） |
| 區段新增 | 區段：開頭 | 不影響案例指紋 | v1 規格初版建立 |
| 區段新增 | 區段：案例展開檢查清單 | 不影響案例指紋 | `bdd-acceptance` 八項展開檢查 |
| 區段新增 | 區段：人工例外申請 | 不影響案例指紋 | v1 無人工例外聲明 |
| 區段新增 | 區段：索取清單 | 不影響案例指紋 | 揭露 `sandbox` 案例所需唯讀 `@workflow` 倉庫 |

## 指紋表

| 項目 | 指紋 | 狀態 | 核准於 |
|---|---|---|---|
| KEVV2_S01_1 | a962f580e7a4c27400c69481562d4097d0992135b02e4c665f9b209e6c06d9b5 | 有效 | v1 |
| KEVV2_S01_2 | ce269be31ef491ee33c0a851d32c006221a6c0b586b02ca56d6bae9fbe07839e | 有效 | v1 |
| KEVV2_S01_3 | 1b8cb45a8045e816e69ab6be407b5550917eeb502e5043b0664833c8274316f2 | 有效 | v1 |
| KEVV2_S02_1 | bf572374723deb7375b5678d8acdfb49788ea4d4e79214ffe9cc0be5f207a7aa | 有效 | v1 |
| KEVV2_S02_2 | 59ba3a75c093a22315ca969d0f935b2703931ff2c9369f34fd92f335c9284636 | 有效 | v1 |
| KEVV2_S03_1 | ed7b85764ff018851ec3a16cebd400ac3300be9df58ee9779d7a4625652f4012 | 有效 | v1 |
| KEVV2_S03_2 | b8541d018115d3af947922b512404d7f99c24633a86b5a65114c120a8e8efcfb | 有效 | v1 |
| 區段：開頭 | 64674470a6c9ddaebb248cc8a07745a894bc2ac7a6c39b79c5885ed8abb606a4 | 有效 | v1 |
| 區段：案例展開檢查清單 | 4c5ff7ac8982e8b36b67d9305e521b7987d08ca212a9492048647097d9193fa3 | 有效 | v1 |
| 區段：人工例外申請 | ee5a7cd22f00fc36baa7315e1f84824c87342c8698b20e1d7b9b4d66ae417014 | 有效 | v1 |
| 區段：索取清單 | 412ed075c47aebeba92bff12adff2a6e21f8460d964427a7036e950e337a17bb | 有效 | v1 |
