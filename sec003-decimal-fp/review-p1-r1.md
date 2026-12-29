# sec003-decimal-fp-p1 第 1 輪審查紀錄

基準 SHA：110feb7267ad02cc75f745735da5db356a6197b5
受審 SHA：9f8a137c79010bc9de7cd48a1f3a6a712e412c11

## 一、審查結果與問題清單

本輪符合核准規格與階段完成條件，未發現阻塞問題。以下兩項建議不影響本輪通過。

### [建議] 明確記載無空白編號清單的辨識限制

`config/secret_patterns.txt:34` 新增的負向回顧會排除所有緊接在數字與句點後面的純十碼手機格式。

實測以動態組裝的手機號碼作為輸入，結果如下。

| 前綴 | 修改前命中 | 修改後命中 | 修改後遮蔽 |
|---|---|---|---|
| `0.` | 是 | 否 | 否 |
| `-12.` | 是 | 否 | 否 |
| `1.` | 是 | 否 | 否 |
| `1. ` | 是 | 是 | 是 |
| `電話.` | 是 | 是 | 是 |
| `note.` | 是 | 是 | 是 |
| `tel=` | 是 | 是 | 是 |

記憶體實測 `scan_text`、`sanitize_text`，exit 0。

無空白編號與十進位小數在此規則下無法區分。`docs/acceptance/sec003-decimal-fp.md:52` 明確指定的是編號後加空白，`plan.md:14` 亦明確指定本次正則，因此本輪符合核准範圍。建議記載此限制，避免將交接紀錄中的完整攔截解讀為涵蓋所有文字格式。

### [建議] 修正測試資料來源描述的情境數量

`tests/test_sec003_decimal_fp_bdd.py:170` 宣告 5 種邊界情境，但第 175–182 行實際建立 6 種，且 `.scratch/ac-runs/10bba738/data-sources.jsonl:3` 也記錄為 5 種。

建議改為 6 種或移除固定數量。第 184–187 行確實逐一驗證全部情境，未影響測試有效性。

## 二、變更範圍與交接核對

| 查核項目 | 結果及證據 |
|---|---|
| 分支與版本 | `git rev-parse HEAD origin/feat/sec003-decimal-fp origin/feat/sec003-decimal-fp-p1-regex-fix` exit 0，結果與 `handoff-p1.md:16-17` 一致 |
| 修改範圍 | `git diff --name-status 110feb7 9f8a137` exit 0，僅修改正則、新增測試清單及 BDD 測試，符合 `plan.md:13-16` |
| 正則內容 | `config/secret_patterns.txt:30-36` 僅第 34 行變更，保留原有十六進位字元邊界、TAB 分隔及其他 SEC003 規則 |
| 提交順序 | `git log --format='%h %B' 110feb7..9f8a137` exit 0，先提交測試 `af5f3ae`，再提交修正 `9f8a137`，兩者均有正確的 Phase 與 Refs |
| 工作目錄 | `git --no-optional-locks status --porcelain` exit 0，無輸出 |
| 差異格式 | `git diff --check 110feb7 HEAD` exit 0 |

交接紀錄第 5 行描述的是執行者提交前狀態，第 15–21 行已由整合者補上送審版本與驗收證據。實際 Git 紀錄與補充資訊一致。

## 三、BDD 驗收審查

依 `bdd-acceptance` 第 9 節逐項核對。

### 既有七項

| 項目 | 判定與證據 |
|---|---|
| 1. 實際使用情境 | 通過。規格第 38–39、52–53、66 行涵蓋小數、混合洩漏、既有格式及真實執行入口 |
| 2. 關鍵斷言 | 通過。`tests/test_sec003_decimal_fp_bdd.py:114-116,147,163,187,211,267-276,333-334,352-354` 實際檢查發現內容、行號、遮蔽結果、結束碼及輸出檔案 |
| 3. 紅燈失敗原因 | 通過。`red-p1.md:28-30` 三個新增案例均因小數誤報而失敗，與原始 JUnit 結果一致 |
| 4. 規格與核准版本 | 通過。`acceptance-approval-v1.md:3-9` 與 `git rev-parse HEAD:docs/acceptance/sec003-decimal-fp.md` 取得的規格雜湊一致 |
| 5. 資料來源 | 通過。`.scratch/ac-runs/10bba738/data-sources.jsonl:1-5` 均為 fake，符合動態組裝資料與隔離測試設計。情境數量誤植另列建議 |
| 6. 測試清單 | 通過。`docs/acceptance/sec003-decimal-fp.tests.md:5-9` 五筆登記均對應實際測試及 JUnit 案例 |
| 7. 紅燈後測試修改 | 通過。`git diff --exit-code af5f3ae HEAD -- tests docs` exit 0，無差異 |

### 新增六項

| 項目 | 判定與證據 |
|---|---|
| 1. 逐版核准鏈 | 通過。紀錄目錄只有 v1，實跑 `ac_trace.py --verify-chain` exit 0 |
| 2. 非情境區段 | 通過。規格第 6–25 行與 `acceptance-approval-v1.md:27-30` 一致，沒有額外判定規則 |
| 3. 完整驗收指令 | 通過本階段查核。`plan.md:18-22` 包含逐版核對及完整驗收，`acceptance-run-p1.md:1-15` 記錄完整 5/5，未見縮減案例或改寫結束碼 |
| 4. 跨階段測試變更 | 通過。`git merge-base --is-ancestor af5f3ae HEAD` exit 0，紅燈至受審版本僅正則變更 |
| 5. 既有案例分類 | 通過。修正前 JUnit 中兩個 S02 案例均通過，修正後仍通過，符合既有行為分類 |
| 6. 核准檔案可信度 | 通過。紀錄分支為 `workflow-records`，`git ls-files --error-unmatch`、`git diff --quiet HEAD` 均 exit 0。該核准檔僅有 `c31e205` 一筆提交，無延後驗證例外 |

### 測試替身與實際入口

未發現過度 mock 或未實作的功能。

- `tests/test_sec003_decimal_fp_bdd.py:54-77,260-276` 實際透過子程序執行掃描 CLI。
- 第 278–287 行保留原始規則載入函式，第 317–345 行替換基準報告產生與 Markdown 渲染。
- `scripts/run_benchmark.py:273-310` 實際執行掃描、遇到發現時提前回傳，以及通過後寫入檔案。上述核心判定並未被替換。

## 四、驗證結果

### 本輪獨立實測

| 檢查 | 結果 |
|---|---|
| Git 差異、祖先關係、核准檔追蹤及一致性 | exit 0 |
| `ac_trace.py --verify-chain` | exit 0，v1 通過 |
| `pytest -s -p no:cacheprovider --assert=plain -q tests/test_sec003_decimal_fp_bdd.py -k 'not KEVS3_S03_1'` | exit 0，4 passed、1 deselected |
| `scripts/secret_scan.py`，使用規劃書指定排除清單與 URL 白名單 | exit 0，177 個檔案、0 findings |
| `scripts/check_public_boundary.py` | exit 0，178 個檔案、0 violations |
| 修正前後正則及實際掃描、遮蔽行為比對 | exit 0，7 種前綴結果如問題清單所列 |
| 解析修正前後 JUnit XML | exit 0，結果符合紅燈與完整驗收報告 |

### 既有驗收證據

直接解析 `.scratch/ac-runs/4d414789/junit.xml` 與 `.scratch/ac-runs/10bba738/junit.xml`，取得以下結果。

| 案例 | 修正前 | 修正後 |
|---|---|---|
| KEVS3_S01_1 | 失敗 | 通過 |
| KEVS3_S01_2 | 失敗 | 通過 |
| KEVS3_S02_1 | 通過 | 通過 |
| KEVS3_S02_2 | 通過 | 通過 |
| KEVS3_S03_1 | 失敗 | 通過 |

結果與 `red-p1.md:26-30`、`acceptance-run-p1.md:37-54` 相符。

## 五、未驗證項目與原因

嚴格遵守唯讀限制，以下指令未重新執行。

| 項目 | 原因及替代證據 |
|---|---|
| `ac_trace.py --red`、`--run` | 會建立驗收目錄與報告。已核對既有報告、JUnit、資料來源及提交差異 |
| KEVS3_S03_1 整合測試 | `tests/test_sec003_decimal_fp_bdd.py:230-258,327-354` 會建立暫存檔及輸出檔。已核對既有 JUnit 與實際程式路徑 |
| 完整目標測試組合 | `tests/test_secret_scan.py:99,115,146-156` 等處會寫入測試檔。`handoff-p1.md:8` 記載 30 passed，未獨立重跑 |
| 全套 `pytest tests -q` | 包含寫檔測試。`handoff-p1.md:11` 記載 631 passed、106 skipped、1 warning，未獨立重跑或核實警告內容 |
| 合併後第 4.6、4.7 節驗證 | 尚未進入合併階段。本輪僅核對規劃指令及階段驗收證據 |
| 即時遠端分支狀態 | 未執行會更新 Git 參照的 `git fetch`，僅核對本機既有遠端追蹤參照 |

## 六、試跑觀察

- macOS 的 `/usr/bin/git` 嘗試建立 `xcrun` 快取時遭唯讀沙箱拒絕。後續直接使用 `/Library/Developer/CommandLineTools/usr/bin/git` 並設定 `GIT_OPTIONAL_LOCKS=0`，完成唯讀核對。
- 階段工作目錄沒有獨立 `.venv`，本輪沿用 `acceptance-run-p1.md:8` 指向的主專案虛擬環境，並設定 `PYTHONPATH=src`。
- 本輪未修改檔案，未執行任何 Git 寫入操作。

依草案第 4.4 節雙層阻塞判定，兩項建議均未達阻塞門檻。核准的五個案例、修改範圍、紅燈證據及階段驗收結果皆符合本輪要求。

審查結論：通過