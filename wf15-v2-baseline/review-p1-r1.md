# wf15-v2-baseline-p1 第 1 輪獨立審查紀錄

基準 SHA：eecdffa2d2a55151e84d4fb9e97809a785a35eae
受審 SHA：a114aa634e2a1893fafa7bbdd717cf43f21efc2b

本輪判定**需修正**。公開資料集升版、來源鎖定、既有回歸測試及公開安全掃描均有通過證據，但唯讀反例實測仍可重現兩種漏行情況，且部分驗收斷言未完整涵蓋核准規格。

## 一、問題清單

### [阻塞] B1　短尾行仍會因 `min_chars` 被丟棄

**證據**

- `src/kevh/dataset/sources.py:217-228`
- `docs/acceptance/wf15-v2-baseline.md:35,40-41`
- `tests/test_wf15_v2_baseline_bdd.py:125-136,145-165`

目前實作雖然正確計算每個視窗實際消耗的行數，但第 228 行仍會直接捨棄長度未達 `min_chars=110` 的視窗。

使用記憶體建構 `SourceDoc`，以 `max_chars=400` 執行實際 `extract_code_units`，取得以下結果。

| 測試輸入 | 實際輸出視窗 | 關鍵行保留 |
|---|---|---|
| 520 字元首行，第二行為 `echo 聚焦權限邊界檢查` | L1–L1，400 字元 | 否 |
| 前 15 行各 25 字元，第 16 行為上述關鍵行 | L1–L15，389 字元 | 否 |

唯讀 Python 探測命令 exit 0，輸出如下。

```text
2 1 [(1, 1, 400)] retained False
16 1 [(1, 15, 389)] retained False
```

既有新增測試在第 127 行刻意使用較長的尾行，第 151–154 行也在關鍵行後補入四行內容，因此未涵蓋這兩個反例。

**判定**：第一層硬阻塞。違反 `KEVV2_S01_1` 的尾行完整保留及 `KEVV2_S01_2` 的超長行後不得丟棄下一行之要求。

**修正要求**：處理超出字元預算後形成的短視窗，補上無填充行的反例，並保留原有空白檔與長度上限測試。

### [阻塞] B2　長檔仍採固定步長，跳過尚未消耗的完整行

**證據**

- `src/kevh/dataset/sources.py:207,240-243`
- `docs/acceptance/wf15-v2-baseline.md:29-35,41`
- `tests/test_wf15_v2_baseline_bdd.py:176-188`

當 `total // 60 > window_lines`，實作會採用以下推進方式。

```python
start = max(consumed_end + 1, start + max_windows_stride)
```

使用每行約 120 字元、第 4 行帶有權限訊號的無函式錨點檔案，實測結果如下。

```text
1100 62 [(1, 3, 362), (19, 21, 362), (37, 39, 362)] retained False
960 320 [(1, 3, 362), (4, 6, 365), (7, 9, 362)] retained True
```

唯讀 Python 探測命令 exit 0。

1,100 行版本第一個視窗只消耗三行，下一個視窗卻直接從第 19 行開始。第 4–18 行全部遺失。相同內容縮短至 960 行則能保留第 4 行。

現有測試只檢查視窗非空、長度上限及起始行嚴格遞增，無法辨識中間跳行。

**判定**：第一層硬阻塞。`KEVV2_S01` 情境明定所有行單調推進且不漏行，核准規格未列長檔抽樣例外。

**修正要求**：長檔也須依實際消耗行數推進，並增加可偵測視窗間缺口的測試。若業務需求確實允許長檔抽樣，須先依 BDD 流程修訂規格並取得核准。

### [阻塞] B3　負向案例未完整驗證不得寫入檔案

**證據**

- `docs/acceptance/wf15-v2-baseline.md:56,70`
- `tests/test_wf15_v2_baseline_bdd.py:287-315,362-370`

`KEVV2_S02_2` 要求三類驗證失敗均不得覆寫受測目錄內任何檔案，目前的斷言涵蓋如下。

| 情境 | exit 1 | 驗證檔案未修改 |
|---|---|---|
| 缺少 pin | 有 | 無 |
| 來源雜湊遭竄改 | 有 | 無 |
| JSONL 遭截短 | 有 | 僅檢查 WF-01.jsonl |

`KEVV2_S03_2` 也只檢查 `../escape.json` 不存在，未完整驗證兩次拒絕執行均不產生其他輸出。

第 315 行的 `AC-ASSERT` 註解宣稱驗證任何檔案未遭覆寫，實際只比較單一檔案。

**判定**：第一層硬阻塞。核准的驗收條件尚未完整建立自動化斷言。目前沒有證據指出 CLI 已實際造成資料損毀。

**修正要求**：針對每種失敗情境比較執行前後受測範圍的檔案清單與內容雜湊，涵蓋新增、刪除及修改，並保留既有結束碼斷言。

### [建議] S1　密集視窗測試應直接驗證完整內容與第二個視窗

`tests/test_wf15_v2_baseline_bdd.py:132-136` 使用 `any(...)` 搜尋所有視窗的關鍵字，無法排除關鍵字出現在第三個視窗，或原始行只有部分內容保留的情況。

建議直接比對第二個視窗與預期的完整尾行，並檢查第一個視窗文字與其行號範圍一致。對應規格為 `docs/acceptance/wf15-v2-baseline.md:40`。

### [建議] S2　補齊 commit 與交接紀錄格式

`git log --format='%h %B'` 實測兩筆階段 commit 均有正確 `Phase`，但缺少 `Refs` 與說明意圖的 body。

規範見 `git-branch-workflow-draft.md:478-492`，票號已記載於 `plan.md:7`。

另 `handoff-p1.md:1-51` 超過草案第 6 節的精簡格式，亦未獨立列出下一步與驗證點，見 `git-branch-workflow-draft.md:542-559`。建議由整合者依流程處理，避免改寫已留存紅燈證據的 commit。

## 二、BDD v4 七項審查

| 項目 | 判定 | 查核證據 |
|---|---|---|
| 1. 案例對應實際使用情境 | 通過 | 規格 `:29-70` 涵蓋抽取、資料鎖定、CLI 與錯誤處理。測試 `:190-229` 實際呼叫 WF-15 分類器。 |
| 2. 關鍵斷言驗證預期結果 | **未通過** | B1、B2、B3。測試 `:125-188,287-315,362-370` 存在未涵蓋的核准條件。 |
| 3. 紅燈確因目標行為尚未實作 | 通過 | `red-p1.md:28-32` 與原始 JUnit 五筆失敗一致，詳見下節。 |
| 4. 規格與核准版本一致 | 通過 | `acceptance-approval-v1.md:3-9,38-48`，規格 Git blob 為 `e61ff8de8a94fc45623be43bcbf0581cb0ec2d7e`，`--coverage-only` exit 0。 |
| 5. 資料來源宣告與程式一致 | 通過 | `.scratch/ac-runs/74bf8b6e/data-sources.jsonl:1-7`，對照測試 `:39-48,79-112,231-370`，五筆 fake、兩筆 sandbox。 |
| 6. 測試清單完整 | 通過 | `docs/acceptance/wf15-v2-baseline.tests.md:5-11`，`--coverage-only` 顯示七個案例、七列測試，無發現。 |
| 7. 紅燈後是否削弱斷言 | 通過 | `git diff --exit-code d6dda87 HEAD -- tests/test_wf15_v2_baseline_bdd.py docs/acceptance` exit 0。其他既有測試差異已另行查核。 |

### 紅燈原因對抗查證

直接解析 `.scratch/ac-runs/942aeaa7/junit.xml`，並與 `red-p1.md:28-32` 比對。

| 案例 | 原始失敗位置 | 實際失敗原因 |
|---|---|---|
| S01_1 | 測試 `:132` | 只有一個截斷視窗，預期至少兩個 |
| S01_2 | 測試 `:162` | 超長首行及後續內容只有一個視窗 |
| S01_3 | 測試 `:217` | 高風險候選起始行只有 `{433}` |
| S02_1 | 測試 `:262` | pin 仍為 `c32019f5` |
| S03_1 | 測試 `:345` | 上游漂移檢查實際回傳 1 |

兩個標為既有的案例在紅燈階段均已通過。綠燈原始 `.scratch/ac-runs/74bf8b6e/junit.xml` 七筆全部通過，符合 `acceptance-run-p1.md:5-15`。

## 三、BDD v5 六項審查

| 項目 | 判定 | 查核證據 |
|---|---|---|
| 1. 完整核准歷史鏈 | 通過 | 紀錄目錄只有 v1，`ac_trace.py --verify-chain .../acceptance-approval-v*.md` exit 0。 |
| 2. 非情境區段未改變判定規則 | 通過 | 規格 `:1-27` 與核准紀錄 `:29-32,45-48`，未發現隱藏例外。 |
| 3. 整合驗證指令符合要求 | 規劃通過，執行待驗 | `plan.md:36-39` 明定完整 `--run` 加逐版核對，禁止部分驗收與回歸模式。4.6、4.7 尚未執行。 |
| 4. 紅燈後及跨階段測試修改 | 通過 | `acceptance-run-p1.md:37-40` 與實際 Git diff 相符。單一 p1，尚無跨階段 squash。 |
| 5. 既有案例行為確實未變 | 通過 | 核准紀錄 `:26,28`，紅燈 JUnit 中 S02_2、S03_2 已通過，CLI 實作未列於本輪 diff。 |
| 6. 核准紀錄來源、歷史與延後驗證 | 通過 | 紀錄分支 `workflow-records`，`git ls-files --error-unmatch` 與 `git diff --quiet HEAD` 均 exit 0。無舊版及延後驗證例外。 |

核准紀錄曾由 `a24637a` 更新至 `2b32568`。實際比對該次差異，只有 S03_2 與案例展開檢查清單兩筆不完整指紋獲得修復，見 `acceptance-approval-v1.md:44,46`。現行指紋與規格核對通過。

## 四、公開資料集與既有測試查核

### 公開基準升版

以下皆為本輪實測。

| 檢查 | 結果 |
|---|---|
| `git -C ../workflow rev-parse HEAD` | `10e02df3b0f1a52b958e9f4756825cf8e5e51320` |
| 公開資料集檢查 | exit 0，golden 220、train 120、val 60 |
| 來源 pin | 目標提交一致，43 筆來源 |
| WF-15 train 高風險筆數 | 4 筆，ID 尾碼 001、005、009、013 |
| 上游漂移檢查 | exit 0，`drift_detected=false` |
| 三個 split | label、content、source SHA、state 差異均為 0 |
| 公開性與洩漏 | `public_clean=true`、`leakage_ok=true` |
| 檔案修改 | `files_modified=[]` |

`build_dataset.py --public --check` 實際執行的 pin 驗證、來源重建與逐位元組比對邏輯位於 `scripts/build_dataset.py:1811-1855`。

### 既有測試是否削弱

**查核結果為未發現斷言削弱。**

- `tests/test_split_integration.py:133-138` 僅更新目標提交，保留 schema、模式、43 筆來源及來源前綴斷言。
- `tests/test_dataset_pipeline.py:2249-2291` 改以隔離的舊提交內容重現漂移，保留非零結束碼、公開性、洩漏、修改清單與精確差異數斷言。
- `tests/test_dataset_pipeline.py:2432-2487` 保留 HEAD 與 working tree 不一致的雙向驗證，另增 `content_diff_count == 149`。

另以唯讀方式直接呼叫 `_extract_public_samples_strict_head` 讀取舊提交，再執行 `compute_upstream_drift_report`，獨立重算結果如下。

```text
400 []
all 10 149
train 4 81
val 6 32
```

命令 exit 0。欄位依序為 split、標籤差異數、內容差異數。原有 train 預期值由 9 改為 4，與實際重算結果一致，有充分依據。

## 五、驗證結果

本輪所有 Python 檢查均停用 bytecode 寫入，並使用公開模式環境。

| 實測命令或檢查 | 結果 |
|---|---|
| `git rev-parse` 核對整合分支、階段分支與 base tag | 均符合指定版本 |
| `git diff --check` | exit 0 |
| `git diff --stat` | 15 個檔案，882 行新增、469 行刪除，均在 `plan.md:16-32` 允許範圍 |
| `git status --porcelain` | 工作目錄無變更 |
| `ac_trace.py --verify-chain` | exit 0 |
| `ac_trace.py --coverage-only` | exit 0，7／7 |
| 直接執行 S01_1、S01_2、S01_3、S02_1 測試函式 | exit 0，四項均通過 |
| 記憶體視窗邊界反例 | exit 0，成功重現 B1、B2 |
| `scripts/build_dataset.py --public --check` | exit 0 |
| `scripts/build_dataset.py --public --check-upstream-drift --json` | exit 0 |
| `scripts/check_public_boundary.py` | exit 0，175 個檔案、0 違規 |
| `scripts/secret_scan.py`，沿用交接紀錄排除清單及 URL allowlist | exit 0，174 個檔案、0 發現 |

未發現本次提交越界修改、公開資料洩漏、未實作 stub 或以 mock 取代核心抽取與分類行為的情況。依據為實際 diff、`tests/test_wf15_v2_baseline_bdd.py:79-112,208-229,326-353` 及上述掃描結果。

## 六、未驗證項目與原因

| 項目 | 原因及既有證據 |
|---|---|
| 全套 `pytest tests -q` | 會建立暫存檔及 Git fixture，嚴格唯讀下未重跑。`handoff-p1.md:44` 記載 626 passed、106 skipped、1 warning。未獨立確認全部 skip 原因。 |
| 完整七項 pytest | S02_2、S03_1 涉及檔案寫入或 Git fixture，S03_2 涉及測試拒絕輸出路徑。本輪改查原始 JUnit 及程式碼。 |
| `ac_trace.py --red`、`--run` | 會建立執行目錄、JUnit 與資料來源紀錄，未重跑。已核對紅綠燈報告與既存原始輸出。 |
| 紅燈命令是否實際傳入 `--phase` | `red-p1.md:9,41` 未保存完整外層參數。已確認紅燈 commit 具有唯一正確 Phase trailer，無法由報告獨立證明當時的完整參數。 |
| 4.6、4.7 整合驗證 | 尚未進入合併階段，目前只能查核規劃書。 |
| 即時遠端分支狀態 | 本輪未執行會更新 Git refs 的 fetch，使用本機遠端追蹤分支核對。 |

## 七、試跑觀察

1. **驗收工具的通過結果與行為完整性仍有差距。** `acceptance-run-p1.md:7` 記載七項全過，但 B1、B2 的反例均能重現，符合工具要求獨立審查關鍵斷言的設計目的。
2. **外部工具會被標示為事後回放。** 紅綠燈報告均如此標示。`../workflow/bdd-acceptance/tools/ac_trace.py:2266-2269` 顯示該標記由工具是否位於受測工作目錄之外決定，不能單憑標記認定違反先紅後綠流程。
3. **本輪沒有修改任何檔案或執行 Git 寫入操作。** 最終 `git status --porcelain` 輸出為空。

本輪有三項第一層硬阻塞。應修正視窗漏行及驗收斷言，重新執行公開資料集重現、漂移、完整驗收與安全掃描，再以最新提交送交下一輪審查。

審查結論：需修正