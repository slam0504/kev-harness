# wf15-v2-baseline-p1 第 4 輪獨立審查紀錄

基準 SHA：eecdffa2d2a55151e84d4fb9e97809a785a35eae
受審 SHA：3ecb3d166d0daf9d17abbe618106713c550276f1

**本輪判定通過。** R3 B1 的兩種漏行情境均已獨立重測通過。紅燈以來的 44 條原始斷言全部保留，本輪共 96 條。公開資料重現、零漂移、公開邊界及機密掃描均實測通過。

另發現一項既有設計限制，列為非阻塞建議。

## 一、問題清單

### [建議] S1　函式片段達 24 個時仍可能遺失高風險行

**證據**：`src/kevh/dataset/sources.py:184-218`、`docs/acceptance/wf15-v2-baseline.md:32-35`。

本輪使用記憶體建立不同數量的函式錨點，直接呼叫 `extract_code_units` 與 `wf_15.build_candidate`，逐行比對原始文字及輸出內容。

| 測試條件 | 遺失行號 | 權限訊號 |
|---|---|---|
| 7 個函式，前段含 L16 關鍵字 | 無 | 保留 |
| 8 個函式，前段含 L16 關鍵字 | 無 | 保留 |
| 23 個有效函式片段，前段含 L16 關鍵字 | 無 | 保留 |
| 24 個有效函式片段，前段含 L16 關鍵字 | L1–16 | 遺失 |
| 8 個有效函式片段，首個函式遭截斷 | 無 | 保留 |
| 23 個有效函式片段，首個函式遭截斷 | 無 | 保留 |
| 24 個有效函式片段，首個函式遭截斷 | L6–7 | 遺失 |

獨立 Python 探測命令 exit 0，成功重現上述差異。

原因是 `sources.py:218` 僅在 `len(units) < 24` 時執行補充視窗。達到門檻後，即使已經計算出 `anchor_covered_end`，也不會補回未涵蓋的行。

**判定依據**：

- 基準版本 `git show eecdffa:src/kevh/dataset/sources.py` 第 204 行已有相同門檻。
- 核准規格 `docs/acceptance/wf15-v2-baseline.md:33` 明定情境前提為不含足夠函式錨點的檔案。
- 本輪未發現該限制導致核准案例或指定公開資料集驗證失敗。

因此不構成第一層硬阻塞，也沒有足夠證據認定符合第二層全部重大條件。建議後續另行確認是否要將逐行完整涵蓋擴及已有足夠函式片段的檔案。

## 二、R3 問題複驗

### B1　函式錨點交界與截斷尾行

**已修正，通過。**

| 查核內容 | 證據 | 結果 |
|---|---|---|
| 依實際字元預算計算完整涵蓋行 | `sources.py:193-205` | 通過 |
| 補充視窗跳過已涵蓋區間 | `sources.py:223-229` | 通過 |
| 主迴圈遇到函式錨點保留短段 | `sources.py:235-238,272-277` | 通過 |
| 延伸讀取遇到錨點保留短段 | `sources.py:252-261,272-277` | 通過 |
| 7／8 個函式錨點對照 | `tests/test_wf15_v2_baseline_bdd.py:214-246` | 通過 |
| 截斷錨點後補回 L6 權限訊號 | 同檔 `:248-273` | 通過 |

除直接執行既有測試外，另以 1、15、16、17、32 行的不同前段長度，搭配 7、8、23 個函式進行交界探測。15 組均保留完整原始行與權限訊號，所有輸出文字長度均未超過 400 字元。

截斷測試亦確認 8、23 個有效函式片段時，補充視窗從 L6 開始，WF-15 產生 `high_risk_split`。

### S1　快照涵蓋範圍

**已修正，通過。**

`tests/test_wf15_v2_baseline_bdd.py:60-98,579-590` 已明確揭露排除目錄、父目錄比對範圍及無法偵測執行期間建立後自行刪除之檔案的限制。

直接執行 `KEVV2_S03_2` 通過，兩次 CLI 呼叫各自具有獨立的前後快照。

## 三、BDD 完整審查

### v4 第 6.2 節七項

| 項目 | 判定與證據 |
|---|---|
| 1. 案例對應實際使用情境 | 通過。涵蓋密集程式碼、長檔、權限訊號、公開資料升版、異常資料及 CLI 入口。`docs/acceptance/wf15-v2-baseline.md:29-70`。 |
| 2. 關鍵斷言確實檢查預期結果 | 通過。檢查文字完整性、視窗連續性、分類訊號、資料筆數、回傳碼及檔案快照。`tests/test_wf15_v2_baseline_bdd.py:174-273,299-431,456-596`。 |
| 3. 紅燈原因符合未實作行為 | 通過。原始 JUnit 共 7 案、5 failures、0 errors、0 skipped，失敗原因分別為密集視窗不足、超長單行後續遺失、高風險候選不足、舊版 pin、上游漂移。`red-p1.md:26-32`、`.scratch/ac-runs/942aeaa7/junit.xml:1`。 |
| 4. 規格與核准版本一致 | 通過。`git hash-object` 實測規格雜湊為 `e61ff8de8a94fc45623be43bcbf0581cb0ec2d7e`，符合 `acceptance-approval-v1.md:3-8`。規格差異檢查 exit 0。 |
| 5. 資料來源宣告符合程式碼 | 通過。解析 `.scratch/ac-runs/98806700/data-sources.jsonl:1-7`，五案 fake、兩案 sandbox，逐筆測試識別均與 JUnit 相符。實作見測試檔 `:40-49,121-154,434-596`。 |
| 6. 測試清單完整 | 通過。`ac_trace.py --coverage-only` exit 0，規格 7 案、清單 7 列、無發現。原始 JUnit 亦有七項測試。 |
| 7. 紅燈後修改未削弱斷言 | 通過。逐提交比對 Python AST，原有斷言遺失數均為 0，詳見下節。 |

### v5 第 6.8 節六項

| 項目 | 判定與證據 |
|---|---|
| 1. 核准紀錄逐版核對 | 通過。紀錄目錄只有 v1，`ac_trace.py --verify-chain .../acceptance-approval-v*.md` exit 0。 |
| 2. 非情境區段未引入判定規則 | 通過。`git diff --exit-code eecdffa HEAD -- docs/acceptance/wf15-v2-baseline.md` exit 0。核准範圍見 `acceptance-approval-v1.md:18-32`。 |
| 3. 完整驗證指令未縮減案例或改寫結束碼 | 通過規劃與現有報告查核。`plan.md:36-40`、`handoff-p1.md:26-35,39-41`、`acceptance-run-p1.md:5-15`。未見 `--cases`、`--regression` 或改寫結束碼。4.6、4.7 尚未實際執行。 |
| 4. 紅燈後及跨階段修改未削弱斷言 | 通過。`git diff --stat d6dda87 HEAD -- tests/test_wf15_v2_baseline_bdd.py` 為新增 232 行、刪除 6 行。逐提交 AST 比對無遺失。本案只有 p1，無跨階段修改。 |
| 5. 既有案例行為未變 | 通過。S02_2、S03_2 為既有錯誤處理行為，`acceptance-approval-v1.md:26,28`。`scripts/build_dataset.py` 自基準至受審版本無差異，exit 0。 |
| 6. 核准紀錄受追蹤且版本正確 | 通過。紀錄分支為 `workflow-records`，`git ls-files --error-unmatch`、`git diff --quiet HEAD` 均 exit 0。歷史只有 `a24637a`、`2b32568`，後者修復完整指紋。無較早核准版本及延後驗證例外。 |

## 四、紅燈至本輪的斷言比對

使用 Python AST 解析各提交的測試原始碼，以測試方法名稱及完整 `assert` 語法樹進行多重集合比對，保留重複斷言的數量資訊。

| 提交 | 斷言數 | 相較前版遺失 |
|---|---:|---:|
| `d6dda87` | 44 | 0 |
| `a114aa6` | 44 | 0 |
| `4862c24` | 65 | 0 |
| `0188f7e` | 86 | 0 |
| `3ecb3d1` | 96 | 0 |

實測命令 exit 0。

另以 `git diff -U0 d6dda87 HEAD` 檢視六行刪除內容。包含註解調整、長檔測試資料補強及原有斷言註解更新。原有 `wf01_path.read_text(...) == first_line_only` 仍保留於 `tests/test_wf15_v2_baseline_bdd.py:523`。

長檔測試改用更密集的資料，並增加首尾行號、相鄰視窗連續性及權限訊號檢查，見同檔 `:334-359`。

**未發現原始斷言遭刪除、放寬或失去原有驗證意義。**

### 既有回歸測試修改

`tests/test_dataset_pipeline.py:2252-2287,2435-2488` 將漂移來源固定為舊提交，並將 train 標籤差異預期值從 9 改為 1。

本輪直接使用正式抽取與漂移計算函式，從唯讀 Git 物件重新計算舊版提交 `c32019f5` 與本輪公開資料的差異。

| Split | 標籤差異 | 內容差異 |
|---|---:|---:|
| all | 10 | 149 |
| train | 1 | 69 |
| val | 6 | 32 |

實測命令 exit 0。結果支持更新後的精確斷言，未發現為使測試通過而放寬標準。

`tests/test_split_integration.py:136-138` 更新鎖定提交，仍要求 43 份來源。

## 五、驗證結果

### Git、修改範圍與交接

| 檢查 | 實測結果 |
|---|---|
| `git rev-parse HEAD` 與本機遠端追蹤分支 | 符合指定版本 |
| `git diff --check eecdffa HEAD` | exit 0 |
| `git diff --stat eecdffa HEAD` | 15 個檔案，新增 1,154 行、刪除 468 行 |
| `git diff --stat 0188f7e HEAD` | 4 個檔案，新增 140 行、刪除 57 行 |
| `git merge-base --is-ancestor d6dda87 HEAD` | exit 0 |
| `git --no-optional-locks status --porcelain` | 無輸出 |
| 紅燈 commit trailer | 存在 `Phase: wf15-v2-baseline-p1` |
| 紀錄分支交接、紅燈與驗收報告 `git diff --quiet HEAD` | exit 0 |

所有修改均位於 `plan.md:16-32` 允許範圍。本輪四個變更檔案與 `handoff-p1.md:5` 一致。

### 唯讀測試與 BDD 證據

| 檢查 | 實測結果 |
|---|---|
| `ac_trace.py --verify-chain` | exit 0，v1 通過 |
| `ac_trace.py --coverage-only --tests tests` | exit 0，7／7，無發現 |
| 直接執行 S01_1、S01_2、S01_3 | 全部通過 |
| 直接執行 S02_1、S03_2 | 全部通過 |
| 原始紅燈 JUnit | 7 案、5 failures、0 errors、0 skipped |
| 本輪原始 JUnit | 7 案、0 failures、0 errors、0 skipped |
| 原始與本輪資料來源紀錄 | 各 7 筆，與 JUnit 識別一致 |
| `ac_trace.py` 內容雜湊 | `2387219ccdf6e7a71a1372792325d8b18cc9857d`，符合驗收報告第 19 行 |

### 公開資料重現與掃描

執行環境設定為 `PYTHONDONTWRITEBYTECODE=1`、`KEV_HARNESS_PRIVATE_DIR=""`、`PYTHONPATH=src`。

| 命令 | 實測結果 |
|---|---|
| `python3 -B scripts/build_dataset.py --public --check` | exit 0，golden 220、train 120、val 60 |
| `python3 -B scripts/build_dataset.py --public --check-upstream-drift --json` | exit 0，零漂移 |
| `python3 -B scripts/check_public_boundary.py` | exit 0，175 個檔案、0 違規 |
| `python3 -B scripts/secret_scan.py --root . --exclude "vendor,.models,node_modules,.scratch,.venv,.agent,.remember,.private" --url-allowlist config/secret_url_allowlist.json` | exit 0，174 個檔案、0 發現 |

漂移報告實測結果：

- `drift_detected=false`
- `public_clean=true`
- `leakage_ok=true`
- `files_modified=[]`
- 三個 split 的內容、標籤、狀態與來源雜湊差異均為 0。
- `pinned_workflow_commit` 與 `upstream_head_commit` 均為 `10e02df3b0f1a52b958e9f4756825cf8e5e51320`。

另逐一讀取上游 Git 物件，依 `scripts/build_dataset.py:1250-1289` 的公開資料清理方式重新計算雜湊，**43／43 份一致**。

初次直接比較原始 Git 內容雜湊時得到不一致。查核 `data/public/source_pin.json:2-5` 與正式驗證程式後，確認此處採用清理後的內容雜湊，依正式語意重新驗證通過。

WF-15 訓練集實測保留四筆 `high_risk_split`：

- `WF-15-train-001`
- `WF-15-train-005`
- `WF-15-train-009`
- `WF-15-train-013`

與 `handoff-p1.md:24` 一致。

## 六、未驗證項目與原因

| 項目 | 原因與替代證據 |
|---|---|
| `pytest -p no:cacheprovider tests -q` | 全套測試會建立暫存資料及 Git 測試倉庫，受嚴格唯讀限制未重跑。`handoff-p1.md:31` 記載 626 passed、106 skipped、1 warning，未獨立核實全部跳過原因。 |
| 完整七案 pytest | S02_2 會複製及竄改資料，S03_1 會建立並提交 Git fixture。已直接執行其餘五案，並解析完整七案 JUnit。相關程式見測試檔 `:121-154,479-554`。 |
| `ac_trace.py --red`、`ac_trace.py --run` | 會建立執行目錄及報告。已核對既有報告、JUnit、資料來源、工具雜湊與提交祖先關係。 |
| 實際重建並寫出公開資料 | 唯讀限制。已執行正式 `--public --check` 及零漂移命令。 |
| 4.5–4.7 合併與整合驗證 | 尚未進入該階段，且不屬唯讀審查者權限。 |
| 遠端即時分支狀態 | 未執行 `git fetch`，僅核對本機遠端追蹤分支與指定 SHA。 |

以上限制未視為已獨立執行通過。

## 七、試跑觀察

1. **R3 反例已納入自動化測試。** `tests/test_wf15_v2_baseline_bdd.py:214-273` 同時涵蓋函式數量交界與截斷後補回尾行，且檢查實際分類訊號。
2. **斷言數量與斷言內容均可追溯。** 逐提交 AST 比對確認 44 → 96 條、零遺失，補足單看 `git diff --stat` 無法判斷測試強度的限制。
3. **公開來源雜湊必須依清理後內容驗證。** `scripts/build_dataset.py:919-927,1277-1289` 已明定此語意，後續獨立查核可直接沿用。
4. **逐行完整涵蓋仍有既有適用範圍。** 本輪確認補充視窗路徑通過，達 24 個有效函式片段後的限制另列 S1，避免將本輪結果擴大解讀為所有程式碼檔案都不漏行。

本輪依草案第 4.4 節進行完整複審，未採用 3C 縮限範圍。未發現第一層硬阻塞或符合第二層全部重大條件的問題。

審查結論：通過