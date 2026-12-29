# wf15-v2-baseline-p1 第 2 輪獨立審查紀錄

基準 SHA：eecdffa2d2a55151e84d4fb9e97809a785a35eae
受審 SHA：4862c249b710597bd84a8da28b15f35806a912f6

本輪判定 **需修正**。前輪 B1、B2 的原始反例均已通過，但另以不同字元長度組合實測，仍能重現完整行及權限訊號遺失。B3 已補強三種資料竄改情境，CLI 無效參數的零寫入驗證仍有缺口。

公開資料重現、零漂移、公開邊界及機密掃描均通過。紅燈 commit 至本輪 HEAD 的 BDD 測試保留全部原有斷言。

## 一、問題清單

### [阻塞] B1／B2　當前視窗因字元預算停止時，仍可能丟棄未達最低長度的完整內容

**證據**

- `src/kevh/dataset/sources.py:208-228,232-246`
- `docs/acceptance/wf15-v2-baseline.md:29-35,40-41`
- `tests/test_wf15_v2_baseline_bdd.py:153-165,196-216,226-251`

目前實作依據**前一個視窗**是否溢位，決定是否保留未達 `min_chars` 的內容。

```python
if len(snippet) >= min_chars or (prev_overflowed and bool(snippet)):
```

當前一個視窗正常消耗 16 行，而下一個視窗只有一行短訊號能容納時，該短訊號仍會被捨棄。程式隨後執行 `start = consumed_end + 1`，不會再處理已捨棄的行。

#### 前輪反例重新驗證

使用實際 `extract_code_units`，設定 `window_lines=16`、`max_chars=400`、`min_chars=110`。

| 輸入 | 實測結果 | 判定 |
|---|---|---|
| 520 字元首行，第二行為短權限訊號 | L1–L1、L2–L2，訊號保留 | 通過 |
| 前 15 行各 25 字元，第 16 行為短權限訊號 | L1–L15、L16–L16，訊號保留 | 通過 |
| 1,100 行，每行 120 字元，第 4 行含權限訊號 | 367 個視窗，零缺口，訊號保留 | 通過 |

唯讀 Python 探測命令 exit 0。

#### 新反例 A：16 行密集區塊

在記憶體建立以下輸入。

```python
lines = (
    ["x" * 5] * 14
    + ["echo 聚焦權限邊界檢查", "y" * 395]
)
```

實測輸出：

```text
16 1 [(16, 16, 395)]
missing [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15]
signal False
```

前 15 行合計 97 字元，加入第 16 行後超過字元預算。第一個視窗因此停止，但又因未達 110 字元而被捨棄。最後只輸出第 16 行。

#### 新反例 B：1,100 行長檔

```python
lines = (
    ["x" * 15] * 16
    + ["echo 聚焦權限邊界檢查", "y" * 395]
    + ["z" * 120] * 1082
)
```

實測輸出：

```text
1100 363 [(1, 16, 255), (18, 18, 395),
          (19, 21, 362), (22, 24, 362)]
missing [17]
signal False
```

第 17 行完整遺失。

另外執行實際 `wf_15.build_candidate`，只將第 18 行從 395 字元縮短為 385 字元，其他輸入維持不變。

| 第 18 行長度 | 第二個輸出視窗 | WF-15 分類 |
|---|---|---|
| 395 | L18–L18 | `readonly_exempt` |
| 385 | L17–L18 | `high_risk_split` |

分類探測命令 exit 0。分類器實作見 `src/kevh/dataset/extractors/wf_15.py:198-226`。

這組對照證實漏行會影響實際風險分類。原本的長檔固定步長已移除，但輸出視窗仍可能存在缺口。

**判定**：第一層硬阻塞。違反核准規格 `KEVV2_S01` 所列「所有行單調推進不漏行」要求，且實際遺失權限訊號。

**修正要求**

- 同時處理當前視窗因字元預算停止、內容未達 `min_chars` 的情況。
- 加入上述兩個未填充反例，驗證行號、完整內容及實際風險分類。
- 保留原有空白檔、超長行、視窗長度與長檔連續性斷言。
- 修正後重新產生並檢查受影響的公開資料與漂移預期值。

### [阻塞] B3　S03_2 的零寫入斷言仍未完整涵蓋核准條件

**證據**

- `docs/acceptance/wf15-v2-baseline.md:70`
- `tests/test_wf15_v2_baseline_bdd.py:60-70,73-90,424-450`
- `tests/conftest.py:19-22`

本輪新增的 `_snapshot_tree_sha256` 能辨識受測目錄內一般檔案的新增、刪除及內容異動。

S02_2 的三種情境均已在各次 CLI 執行前後分別比較目錄快照。

| 情境 | 結束碼斷言 | 個別完整目錄快照 |
|---|---|---|
| 缺少 pin | 有 | 有，`:350-357` |
| 來源雜湊遭竄改 | 有 | 有，`:359-372` |
| JSONL 遭截短 | 有 | 有，`:374-384` |

**S02_2 的前輪問題已修正。**

S03_2 仍有兩處缺口。

1. `:435-450` 在第一次呼叫前建立快照，第二次呼叫結束後才統一比較。無法獨立證明第一次拒絕執行時未寫入檔案。
2. `:433-437,445-450` 只對 `data/public` 與 `.scratch` 比較內容雜湊，父目錄則只比較項目名稱。`_run_public_cli` 的執行目錄是實際 repo 根目錄，若 CLI 在根目錄新增 `unexpected.json`，上述斷言均無法辨識。

第二點可由 `:85` 的 `cwd=str(repo_root)`，以及 `:437,450` 的 `repo_root.parent.iterdir()` 直接確認。根目錄內新增檔案不會改變其父目錄中的項目名稱。

本輪直接執行 S03_2 測試函式已通過，Python 命令 exit 0。這代表目前 CLI 通過已建立的斷言，尚不足以證明斷言涵蓋完整規格。

**判定**：第一層硬阻塞。核准規格明定兩次拒絕執行均不得寫出任何檔案，現有自動化驗證仍未完整涵蓋。未發現實際 CLI 已造成資料損毀的證據。

**修正要求**：兩次呼叫各自建立執行前後快照，以隔離且可完整比較的執行範圍進行驗證，保留兩個 exit 2 與 `escape.json` 不存在的斷言。

### [建議] S2　交接紀錄仍有過期的下一步

`handoff-p1.md:3,11` 已記載最新提交完成，但 `:9,28-33` 仍要求整合者建立該次提交及執行完整驗收。

實測 `git log --format='%h %B' eecdffa..HEAD` 顯示：

- `4862c24` 已具備 body、正確 `Refs` 與 `Phase`。
- `a114aa6`、`d6dda87` 仍只有 `Phase`，缺少 body 與 `Refs`。

此外，`acceptance-run-p1.md:5-15` 已記載本輪 HEAD 的完整驗收結果。

建議更新交接紀錄的待辦內容，並於整合時依草案 `git-branch-workflow-draft.md:478-492` 處理提交格式。避免改寫已綁定紅燈證據的歷史提交。

## 二、前輪問題追蹤

| 前輪項目 | 本輪判定 | 證據 |
|---|---|---|
| B1 短尾行 | 原反例通過，仍有其他漏行情境 | `sources.py:220-246`，新反例 A |
| B2 長檔跳行 | 固定步長已移除，仍有輸出缺口 | `sources.py:204-246`，新反例 B |
| B3 零寫入 | S02_2 通過，S03_2 尚未完整修正 | BDD 測試 `:350-384,424-450` |
| S1 第二視窗完整內容 | 通過 | BDD 測試 `:151-165` |
| S2 提交與交接格式 | 部分修正 | `git log`、`handoff-p1.md:9,28-33` |

以上判定依據本輪實測及程式碼重新查核，未直接沿用前輪結論。

## 三、BDD v4 七項審查

以下測試行號均指 `tests/test_wf15_v2_baseline_bdd.py`。

| 項目 | 判定 | 查核證據 |
|---|---|---|
| 1. 案例對應實際使用情境 | 通過 | 規格 `:29-70`，測試 `:132-292,294-450`，涵蓋抽取、實際分類器、公開資料與 CLI。 |
| 2. 關鍵斷言確實驗證預期結果 | **未通過** | 新反例 A、B 及 B3。測試 `:226-251,424-450` 尚未涵蓋完整條件。 |
| 3. 紅燈因目標行為尚未實作 | 通過 | `red-p1.md:28-32`，原始 JUnit 五筆失敗與目標行為一致。 |
| 4. 規格與核准版本一致 | 通過 | `acceptance-approval-v1.md:3-9,38-48`，規格 blob 為 `e61ff8de8a94fc45623be43bcbf0581cb0ec2d7e`，`--coverage-only` exit 0。 |
| 5. 資料來源宣告與測試相符 | 通過 | `.scratch/ac-runs/b38bc0b6/data-sources.jsonl:1-7`，五筆 fake、兩筆 sandbox，與測試 `:40-49,93-126,294-450` 相符。 |
| 6. 測試清單完整 | 通過 | `docs/acceptance/wf15-v2-baseline.tests.md:5-11`，`--coverage-only` 顯示七個案例、七列測試、無發現。 |
| 7. 紅燈後測試未削弱斷言 | 通過 | 實際 Git diff 與 Python AST 比對，原有 44 個斷言全部保留，本輪共 65 個。詳見下節。 |

### 紅燈原因與綠燈結果

直接解析兩份原始 JUnit XML。

- `.scratch/ac-runs/942aeaa7/junit.xml`
- `.scratch/ac-runs/b38bc0b6/junit.xml`

| 案例 | 紅燈失敗位置 | 原始失敗原因 |
|---|---|---|
| S01_1 | `:132` | 只產出一個視窗，預期至少兩個 |
| S01_2 | `:162` | 超長行及後續內容只有一個視窗 |
| S01_3 | `:217` | 高風險候選起始行只有 `{433}` |
| S02_1 | `:262` | pin 仍指向 `c32019f5` |
| S03_1 | `:345` | 漂移檢查回傳 1，預期 0 |

原始統計如下。

| 執行目錄 | tests | failures | errors | skipped |
|---|---:|---:|---:|---:|
| `942aeaa7` | 7 | 5 | 0 | 0 |
| `b38bc0b6` | 7 | 0 | 0 | 0 |

JUnit 解析命令 exit 0。兩筆既有案例在紅燈階段即通過，與 `red-p1.md:28-32`、`acceptance-run-p1.md:5-15` 相符。

## 四、紅燈後測試差異專項查核

執行：

```bash
git diff d6dda87 HEAD -- tests/test_wf15_v2_baseline_bdd.py
```

並以 Python `ast` 解析兩版測試，依函式名稱及完整 `Assert` 語法樹進行多重集合比較。

實測命令 exit 0。

```text
asserts 44 65 removed Counter()
```

**原有 44 個斷言全部保留，新增 21 個斷言。**

| 修改內容 | 查核結果 |
|---|---|
| 第一視窗文字與實際行號一致 | 新增，`:151` |
| 第二視窗直接包含完整第 16 行 | 新增，`:152` |
| 無填充短尾行 | 新增，`:153-165,196-216` |
| 1,100 行連續性、首尾及權限訊號 | 新增，`:226-251` |
| 三種資料異常的完整目錄快照 | 新增，`:350-384` |
| 無效旗標及路徑穿越快照 | 新增，`:431-450`，完整性問題見 B3 |

長檔測試資料由原本較短的固定文字，改為較長文字並加入第 4 行權限訊號。原有非空、字元上限、嚴格遞增斷言仍然存在，並增加首尾與相鄰視窗檢查。

因此，這次差異包含測試資料調整與斷言補強，未發現刪除或放寬原有斷言。新增斷言仍有未涵蓋的情境，已另列阻塞。

### 既有回歸測試

- `tests/test_split_integration.py:133-138` 更新鎖定提交，保留 schema、模式、43 筆來源與來源前綴檢查。
- `tests/test_dataset_pipeline.py:2249-2291` 使用舊提交內容建立漂移測試，保留精確差異數、非零結束碼、公開性及零修改檢查。
- `tests/test_dataset_pipeline.py:2432-2487` 保留 HEAD 與工作目錄不一致的雙向驗證，增加內容差異數檢查。

針對 train 預期標籤差異數由基準的 9、前輪的 4 調整為本輪的 1，另以唯讀方式執行 `_extract_public_samples_strict_head` 及 `compute_upstream_drift_report`，對照舊提交 `c32019f5`。

```text
400 []
all   10 149 10
train  1  73  1
val    6  32  6
```

欄位依序為 split、標籤差異數、內容差異數、標籤變更清單長度。命令 exit 0。

本輪預期值有獨立重算依據，未發現為配合測試結果而放寬判定的情況。

## 五、BDD v5 六項審查

| 項目 | 判定 | 查核證據 |
|---|---|---|
| 1. 完整核准歷史鏈 | 通過 | 紀錄目錄只有 v1，`ac_trace.py --verify-chain .../acceptance-approval-v*.md` exit 0。 |
| 2. 非情境區段未改變判定規則 | 通過 | 規格 `:1-27`、核准紀錄 `:29-32,45-48`，未加入漏行或抽樣例外。 |
| 3. 4.6、4.7 驗證指令符合要求 | 規劃通過，實際整合待驗 | `plan.md:36-39` 明定完整 `--run` 加逐版核對，禁止部分驗收與回歸模式。本輪完整報告 `:1-15` 共七項。 |
| 4. 紅燈後及跨階段修改未削弱斷言 | 通過 | `acceptance-run-p1.md:37-41`、實際 diff、AST 比對。單一 p1 尚無跨階段 squash。 |
| 5. 標為既有的案例行為未變 | 通過 | `acceptance-approval-v1.md:26,28`，紅燈兩筆既有案例已通過。CLI 實作與基準相同，`git diff --exit-code` exit 0。 |
| 6. 核准紀錄來源、歷史及延後驗證 | 通過 | 紀錄分支為 `workflow-records`，`git ls-files --error-unmatch` 與 `git diff --quiet HEAD` 均通過，無先前版本及延後驗證例外。 |

核准紀錄歷史另經查核。

```text
2b32568 fix(records): restore full 64-hex fingerprints from ac_trace --diff in v1 approval
a24637a docs(records): record wf15-v2-baseline v1 approval and plan
```

實際比較 `a24637a` 至紀錄分支 HEAD，只有 S03_2 與案例展開檢查清單兩個指紋補齊，見 `acceptance-approval-v1.md:44,46`。未發現核准內容或案例判定遭修改。

## 六、公開資料集、來源鎖定及掃描

### 6.1 重現性與零漂移

以下均為本輪實測，Python 執行時停用 bytecode 寫入，並設定公開模式。

| 檢查 | 結果 |
|---|---|
| `git -C ../workflow rev-parse HEAD` | `10e02df3b0f1a52b958e9f4756825cf8e5e51320` |
| `build_dataset.py --public --check` | exit 0 |
| golden／train／val | 220／120／60 |
| pin 鎖定提交 | 與上游 HEAD 一致 |
| pin 來源雜湊 | 43／43 符合清理後來源 |
| WF-15 train `high_risk_split` | 4 筆，尾碼 001、005、009、013 |
| `--check-upstream-drift --json` | exit 0 |
| `drift_detected` | `false` |
| `public_clean`／`leakage_ok` | `true`／`true` |
| `files_modified` | `[]` |

逐 split 實測結果：

| split | 筆數 | 標籤差異 | 內容差異 | 來源雜湊差異 | state 差異 |
|---|---:|---:|---:|---:|---:|
| all | 220 | 0 | 0 | 0 | 0 |
| train | 120 | 0 | 0 | 0 | 0 |
| val | 60 | 0 | 0 | 0 | 0 |

重建及逐位元組比較程式位於 `scripts/build_dataset.py:1813-1855`。

### 6.2 來源雜湊對抗查證

直接比較 Git 原始檔案 SHA-256 時，43 筆中只有 36 筆相符。進一步讀取實作後確認，公開 pin 使用經公開資料清理程序處理的來源雜湊。

依據：

- `scripts/build_dataset.py:1183-1199`
- `scripts/build_dataset.py:919-939`
- `src/kevh/dataset/extractors/wf_01.py:324-341`

改用正式抽取程序重新計算後，實測 43 筆 pin 全部相符，400 筆公開樣本的來源雜湊也全部與 pin 相符。

另確認正式抽取程序共讀取 44 份來源，公開資料實際引用其中 42 份，pin 記載 43 份。額外鎖定的來源為 `@workflow/install.sh`。正式驗證程式允許額外鎖定來源並檢查其雜湊，見 `scripts/build_dataset.py:1250-1295`。

未將原始檔案與清理後雜湊的差異誤判為來源漂移。

### 6.3 公開邊界與機密掃描

| 指令 | 實測結果 |
|---|---|
| `python -B scripts/check_public_boundary.py` | exit 0，175 個檔案、0 違規 |
| `python -B scripts/secret_scan.py --root . --exclude "vendor,.models,node_modules,.scratch,.venv,.agent,.remember,.private" --url-allowlist config/secret_url_allowlist.json` | exit 0，174 個檔案、0 發現 |

掃描結果在上述設定及涵蓋範圍內通過。

## 七、驗證結果彙整

| 實測命令或檢查 | 結果 |
|---|---|
| `git rev-parse` 核對整合分支、base tag、階段分支、HEAD | 均符合指定版本 |
| `git diff --check eecdffa HEAD` | exit 0 |
| `git diff --stat eecdffa HEAD` | 15 個檔案，965 行新增、469 行刪除，均在 `plan.md:16-32` 允許範圍 |
| `git diff --stat a114aa6 HEAD` | 5 個檔案，140 行新增、57 行刪除 |
| `git merge-base --is-ancestor d6dda87 HEAD` | exit 0 |
| `git diff --exit-code eecdffa HEAD -- docs/acceptance/wf15-v2-baseline.md scripts/build_dataset.py` | exit 0 |
| `ac_trace.py --verify-chain` | exit 0 |
| `ac_trace.py --coverage-only` | exit 0，7／7，無發現 |
| 直接執行 S01_1、S01_2、S01_3、S02_1、S03_2 測試函式 | exit 0，五項通過 |
| 紅綠燈 JUnit 解析 | exit 0，紅燈五項失敗、綠燈七項通過 |
| 紅燈後 AST 斷言比較 | exit 0，44 → 65，移除 0 |
| 前輪三組漏行反例 | exit 0，原反例均已修正 |
| 新增記憶體反例及分類對照 | 探測命令 exit 0，**成功重現規格未達** |
| 舊提交漂移獨立重算 | exit 0，train 標籤差異 1 |
| 公開資料重現、漂移及兩項掃描 | 全部 exit 0 |
| `git status --porcelain` | exit 0，輸出為空 |

探測命令 exit 0 表示探測程序正常完成。其輸出的漏行及分類結果仍構成驗收失敗。

## 八、未驗證項目與原因

| 項目 | 原因及既有證據 |
|---|---|
| 全套 `pytest tests -q` | 會建立暫存資料及 Git 測試倉庫，嚴格唯讀下未重新執行。`handoff-p1.md:21-23` 記載 626 passed、106 skipped、1 warning，未獨立核對全部跳過原因。 |
| 七項完整 pytest | S02_2 需要複製、修改測試資料，S03_1 需要建立及提交 Git fixture。本輪直接執行其餘五項並核對七項原始 JUnit。 |
| `ac_trace.py --red`、`--run` | 會建立執行目錄及報告檔案，未重新執行。已查核既有紅綠燈報告、原始 JUnit、資料來源及提交關係。 |
| 紅燈當時是否實際傳入 `--phase` | `red-p1.md:9,41` 未保存完整外層參數。已確認紅燈提交具有正確 Phase trailer。 |
| 4.6、4.7 實際整合驗證 | 尚未進入合併階段，目前只能查核規劃書與階段驗收報告。 |
| 即時遠端狀態 | 未執行會更新 Git refs 的 fetch，使用本機遠端追蹤分支核對。 |
| 額外 lint、build、typecheck | `plan.md:36-40` 未指定獨立指令，本輪未額外執行。 |

## 九、試跑觀察

1. **前輪反例通過仍不足以證明不漏行。** 當前測試資料集中在前一個視窗已溢位的情境，新反例則由當前視窗首次溢位觸發。兩者在 `sources.py:233` 的判定結果不同。
2. **BDD 自動對照與完整驗收均可能通過，但關鍵行為仍未完整涵蓋。** 本輪 `--coverage-only` 與既存完整驗收均為 7／7，獨立探測仍可重現漏行。
3. **外部驗收工具標示為事後回放。** 紅綠燈報告均記載工具位於受測工作目錄之外，見 `red-p1.md:19-24`、`acceptance-run-p1.md:18-23`。提交祖先關係及原始失敗結果支持先紅後綠的執行順序。
4. **全程維持唯讀。** 未修改檔案、未執行 Git 寫入，最後 `git status --porcelain` exit 0 且輸出為空。

本輪有兩項第一層硬阻塞。應先修正字元預算造成的剩餘漏行問題，補齊 S03_2 個別零寫入驗證，再重新執行公開資料重現、漂移、回歸測試、完整 BDD 驗收及安全掃描，並以最新提交重新送審。

審查結論：需修正