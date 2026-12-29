# 驗收規格：SEC003 台灣手機正則排除小數誤報（KEVS3）

- 主題：修正 `config/secret_patterns.txt` 的 `SEC003` 純 10 碼台灣手機正則，排除十進位小數前綴（`[0-9]\.`）誤報，同時維持所有真實台灣手機與既有 `SEC003` 洩漏規則之完整攔截
- ID 前綴：KEVS3

## 案例展開檢查清單

| 項目 | 是否適用 | 對應情境或不適用原因 |
|---|---|---|
| 正常流程 | 適用 | KEVS3_S01_1（十進位小數指標不被誤判為 `SEC003` 且 `sanitize_text` 完整保留數值） |
| 輸入邊界值 | 適用 | KEVS3_S01_2（同份報告並存小數與真實洩漏、64 碼 SHA-256 含 `09` 區段）、KEVS3_S02_1（引號／鍵值對／句點／清單空白相鄰之真實手機） |
| 無效輸入 | 適用 | KEVS3_S02_2（既有連字號手機、市話、email、非白名單 URL 皆維持回傳 `SEC003` 失敗） |
| 權限不足 | 不適用 | 機密與個資掃描為本機檔案與文字比對，不含使用者權限模型 |
| 外部相依失敗 | 不適用 | 純本機正則編譯與文字掃描，不呼叫外部服務或網路 |
| 重複或併發操作 | 不適用 | 規則載入與掃描為無狀態純比對，無併發共用寫入狀態 |
| 狀態轉換 | 不適用 | 機密掃描為單次判定，無狀態機轉換 |
| 真實入口路徑 | 適用 | KEVS3_S03_1 以子程序端到端執行 `scripts/secret_scan.py --json`（含系統 `python3` 相容性）並驗證 `scripts/run_benchmark.py` 寫前掃描閘門 |

## 人工例外申請

無。

## 索取清單

無。

## KEVS3_S01 十進位小數指標不誤判為 SEC003

```gherkin
Scenario: 基準報告與文字中的十進位小數包含 09 開頭十位數字時不觸發 SEC003
  Given config/secret_patterns.txt 已載入最新 SEC003 規則
  When 對包含正負十進位小數與字串格式小數（小數點後為 09 接 8 位數字）之 JSON 報告呼叫 scan_text 與 sanitize_text
  Then scan_text 回傳零筆發現且 sanitize_text 完整保留原始小數數值；同檔若另含真實 SEC003 洩漏仍精準攔截
```

| 案例 ID | 描述 | 預期結果 | 類型 | 行為狀態 | 自動化手段 | 資料計畫 |
|---|---|---|---|---|---|---|
| KEVS3_S01_1 | 基準報告 JSON 與純文字含正小數、負小數、多位整數小數及字串小數（`[0-9].` 後接 `09` 與 8 位數字） | `kevh.secrets.scan_text` 回傳空清單（0 筆發現），且 `kevh.dataset.schema.sanitize_text` 原樣保留所有小數值、不插入 `[REDACTED_SEC003]` | 正常 | 新增 | unit | fake（記憶體動態組裝含 `09` 接 8 位小數的測試文字與 JSON） |
| KEVS3_S01_2 | 同一份 JSON 基準報告同時含十進位小數（`[0-9].` 後接 `09` 與 8 位數字）、64 碼 SHA-256 含 `09` 區段，以及另一行真實 10 碼台灣手機或 email | `scan_text` 僅檢出真實洩漏行（`SEC003`），小數行與 SHA-256 行均不被誤報 | 邊界 | 新增 | unit | fake（記憶體動態組裝混合小數、SHA-256 與真實洩漏的多行 JSON） |

## KEVS3_S02 真實台灣手機號碼與既有 SEC003 規則維持完整攔截

```gherkin
Scenario: 所有真實台灣手機格式與既有 SEC003 個資規則維持攔截不退步
  Given config/secret_patterns.txt 已載入最新 SEC003 規則
  When 以各類邊界字元包夾之真實 10 碼手機與連字號手機、市話、email、URL 呼叫 scan_text
  Then 所有真實敏感資訊均穩定回傳 SEC003 發現，不因排除小數前綴而漏攔
```

| 案例 ID | 描述 | 預期結果 | 類型 | 行為狀態 | 自動化手段 | 資料計畫 |
|---|---|---|---|---|---|---|
| KEVS3_S02_1 | 真實 10 碼台灣手機出現於引號內、`tel=` 後、句尾句點前、非數字字元加句點後（如中文或英文詞接 `.`）以及編號清單加空白後（`1. `） | 上述每種情境經 `scan_text` 皆回傳至少 1 筆 `SEC003` 發現 | 邊界 | 既有 | unit | fake（記憶體以字串拼接動態組裝各邊界情境，原始碼不保留明文號碼） |
| KEVS3_S02_2 | 既有連字號手機（`09XX-XXX-XXX`、`09XX-XXXXXX`）、區碼市話、email 與非白名單 HTTP／HTTPS URL | 皆經 `scan_text` 回傳對應 `SEC003` 發現 | 錯誤 | 既有 | unit | fake（記憶體以字串拼接動態組裝既有 `SEC003` 違規樣本） |

## KEVS3_S03 真實 CLI 與基準報告寫前掃描入口驗證

```gherkin
Scenario: 真實 CLI 掃描與 run_benchmark 寫前閘門放行含小數之基準報告並續擋真實洩漏
  Given 隔離暫存目錄中的基準報告 JSON（僅含十進位小數）與對照洩漏報告（含真實 10 碼手機）
  When 以子程序執行 scripts/secret_scan.py --json 並透過 scripts/run_benchmark.py 執行寫前掃描
  Then 僅含小數之報告結束碼為 0 且正常寫出 JSON/MD 檔；含真實手機之報告結束碼為 1、回報 SEC003 且不寫出檔案
```

| 案例 ID | 描述 | 預期結果 | 類型 | 行為狀態 | 自動化手段 | 資料計畫 |
|---|---|---|---|---|---|---|
| KEVS3_S03_1 | 以子程序執行 `scripts/secret_scan.py --json`（含 `.venv` 與系統 `/usr/bin/python3` 若存在），並呼叫 `scripts/run_benchmark.py`（隔離 stub 輸出含 `0.09` 接 8 位小數的報告與含真實手機之對照報告） | 純小數報告：`secret_scan.py` 結束碼 0（`findings_count=0`），`run_benchmark.py` 結束碼 0 且寫出目標 JSON/MD；含真實手機報告：兩者皆結束碼 1、含 `SEC003`，且 `run_benchmark.py` 不寫出任何輸出檔 | 入口 | 新增 | integration | fake（隔離暫存目錄與動態組裝測試報告，以 `subprocess` 執行真實 `secret_scan.py` 並於記憶體 stub `run_offline_benchmark` 驗證 `run_benchmark.py` 寫前閘門） |
