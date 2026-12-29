# 驗收規格：WF-15 程式碼視窗截斷修正與公開 v2 基準升版（KEVV2）

- 主題：修正 `extract_code_units` 固定行距視窗截斷漏行問題，並將公開資料集與 `source_pin.json` 升版鎖定至 `workflow` 提交 `10e02df3b0f1a52b958e9f4756825cf8e5e51320`
- ID 前綴：KEVV2

## 案例展開檢查清單

| 項目 | 是否適用 | 對應情境或不適用原因 |
|---|---|---|
| 正常流程 | 適用 | KEVV2_S01（KEVV2_S01_1）、KEVV2_S02（KEVV2_S02_1） |
| 輸入邊界值 | 適用 | KEVV2_S01_2（單行超長、空白檔與超長檔推進）、KEVV2_S01_3（第 416 行高風險詞不被截斷） |
| 無效輸入 | 適用 | KEVV2_S02_2（缺檔與竄改雜湊 fail-closed）、KEVV2_S03_2（互斥參數與路徑穿越拒絕） |
| 權限不足 | 不適用 | 資料集抽取與 CLI 驗證為本機檔案處理，不含使用者權限模型 |
| 外部相依失敗 | 適用 | KEVV2_S02_2（遺失或無效 `source_pin.json` 時 fail-closed，不降級） |
| 重複或併發操作 | 不適用 | 資料集抽取為純確定性批次建置與唯讀比對，無併發共用寫入狀態 |
| 狀態轉換 | 不適用 | 抽取與鎖定比對無狀態機轉換 |
| 真實入口路徑 | 適用 | KEVV2_S03_1 與 KEVV2_S03_2 透過子程序端到端呼叫 `scripts/build_dataset.py --public` |

## 人工例外申請

無。

## 索取清單

| 要什麼 | 格式 | 為什麼無法模擬 | 用在哪些案例 | 提供方式（環境變數名稱或機密設定位置） |
|---|---|---|---|---|
| 唯讀 `@workflow` Git 倉庫（含提交 `10e02df3b0f1a52b958e9f4756825cf8e5e51320`） | 本地 Git 儲存庫 | 須對照真實上游提交之 43 份來源檔案雜湊與公開資料集逐位元組重現性 | KEVV2_S02_1、KEVV2_S03_1 | `config/roots.json` 預設相對路徑或 `KEVH_ROOT_WORKFLOW` 環境變數 |

## KEVV2_S01 程式碼視窗逐行字元預算推進不漏行

```gherkin
Scenario: 密集程式碼區塊超過 max_chars 時以實際消耗行推進，不遺失尾行訊號
  Given 一份不含足夠函式錨點的程式碼檔案且單一 16 行區段字元總長超過 max_chars
  When 呼叫 extract_code_units 切片並交由 WF-15 規則分類
  Then 超過 max_chars 的尾行會完整出現在下一個 TextUnit，所有行單調推進不漏行且不進入無窮迴圈
```

| 案例 ID | 描述 | 預期結果 | 類型 | 行為狀態 | 自動化手段 | 資料計畫 |
|---|---|---|---|---|---|---|
| KEVV2_S01_1 | 16 行密集程式碼超過 `max_chars=400`，關鍵字位於第 16 行 | 第 1 個視窗於整行邊界停止且不超過 400 字元，第 2 個視窗緊接實際消耗行號後展開並完整包含第 16 行關鍵字 | 正常 | 新增 | unit | fake（記憶體構造多行 `SourceDoc` 測試夾具） |
| KEVV2_S01_2 | 單行字元數大於 `max_chars` 後緊接另一關鍵行、空白檔與超過 `window_lines * 60` 行的長檔 | 單行超長時嚴格遞增至少推進 1 行且不丟棄下一行；空白檔回傳空清單；長檔正常結束不超時且各視窗長度不超過 `max_chars` | 邊界 | 新增 | unit | fake（記憶體構造三種邊界 `SourceDoc` 測試夾具） |
| KEVV2_S01_3 | 模擬 `test-reviewer-adapter.sh` 兩處 `聚焦權限邊界檢查` 位移至第 416 與第 436 行 | `extract_code_units` 產出之視窗同時覆蓋兩處高風險行，經 `wf_15.build_candidate` 均判為 `high_risk_split` 且具 `權限` 訊號 | 邊界 | 新增 | unit | fake（記憶體構造 450 行 shell 測試腳本 `SourceDoc`） |

## KEVV2_S02 公開資料集升版鎖定至 workflow 10e02df3

```gherkin
Scenario: 公開資料集與 source_pin.json 升版至 10e02df3 並維持零洩漏與 WF-15 高風險樣本完整
  Given 唯讀 @workflow 倉庫已包含提交 10e02df3b0f1a52b958e9f4756825cf8e5e51320
  When 檢驗 data/public/source_pin.json、manifest.json 與各 split JSONL
  Then workflow_commit 為 10e02df3b0f1a52b958e9f4756825cf8e5e51320、WF-15 訓練集保有 4 筆 high_risk_split，且竄改或遺失 pin 時 fail-closed
```

| 案例 ID | 描述 | 預期結果 | 類型 | 行為狀態 | 自動化手段 | 資料計畫 |
|---|---|---|---|---|---|---|
| KEVV2_S02_1 | 檢驗公開資料集與 `source_pin.json` 升版鎖定狀態 | `source_pin.json` 之 `workflow_commit` 為 `10e02df3b0f1a52b958e9f4756825cf8e5e51320` 且含 43 份來源雜湊；`golden=220`、`train=120`、`val=60`、`leakage_ok=true`；`train.jsonl` 中 `WF-15` 之 `high_risk_split` 筆數為 4 | 正常 | 新增 | integration | sandbox（唯讀比對本機 `@workflow` 提交 `10e02df3b0f1a52b958e9f4756825cf8e5e51320` 與 `data/public/` 產物） |
| KEVV2_S02_2 | 於隔離暫存目錄移除 `source_pin.json` 或竄改來源雜湊與 JSONL 內容 | `build_dataset.py --public --check` 回傳結束碼 1，且不覆寫受測目錄內任何檔案 | 錯誤 | 既有 | integration | fake（複製 `data/public/` 至隔離暫存目錄並於副本上注入缺檔與雜湊竄改） |

## KEVV2_S03 真實 CLI 入口可重現性與無漂移驗證

```gherkin
Scenario: 透過真實 CLI 驗證公開資料集可重現且與上游 10e02df3 零漂移
  Given 隔離公開環境變數 KEV_HARNESS_PRIVATE_DIR="" 與唯讀 @workflow 倉庫
  When 執行 build_dataset.py --public --check 與 --check-upstream-drift --json
  Then 兩支 CLI 均回傳結束碼 0、drift_detected=false、公開邊界與機密掃描通過，且無效參數回傳結束碼 2
```

| 案例 ID | 描述 | 預期結果 | 類型 | 行為狀態 | 自動化手段 | 資料計畫 |
|---|---|---|---|---|---|---|
| KEVV2_S03_1 | 以子程序執行 `build_dataset.py --public --check` 與 `--public --check-upstream-drift --json`（鎖定 `@workflow` 提交 `10e02df3`） | `--check` 結束碼 0；`--check-upstream-drift --json` 結束碼 0、`drift_detected=false`、`public_clean=true`、`leakage_ok=true`、各 split `expected_label_diff_count=0` 且 `files_modified=[]` | 入口 | 新增 | integration | sandbox（子程序執行真實 CLI 並對照唯讀 `@workflow` 提交 `10e02df3b0f1a52b958e9f4756825cf8e5e51320` 之隔離 git fixture） |
| KEVV2_S03_2 | 以無效旗標組合 `--public --check --check-upstream-drift` 與路徑穿越 `--review-out ../escape.json` 呼叫 CLI | 均回傳結束碼 2，拒絕執行且不寫出任何檔案 | 入口 | 既有 | integration | fake（子程序以隔離暫存目錄與無效參數呼叫真實 CLI） |
