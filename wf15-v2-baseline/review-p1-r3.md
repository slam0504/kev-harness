# wf15-v2-baseline-p1 第 3 輪獨立審查紀錄

基準 SHA：eecdffa2d2a55151e84d4fb9e97809a785a35eae
受審 SHA：0188f7ec606165f3653608553a090c11765c6625

**本輪判定需修正。** R2 反例 A、B 與 S03_2 兩次獨立快照均已通過，但新增反例仍可重現完整 16 行遺失，並使 WF-15 高風險訊號消失。

公開資料重現、零漂移、公開邊界及機密掃描均通過。紅燈後的 BDD 測試未發現既有斷言遭削弱。

## 一、問題清單

### [阻塞] B1　補充視窗遇到函式錨點時，仍會捨棄未達最低字元數的完整行

**證據**

- `src/kevh/dataset/sources.py:184-206,232-255,267-268`
- `docs/acceptance/wf15-v2-baseline.md:29-35,40-42`
- `tests/test_wf15_v2_baseline_bdd.py:160-215,274-330`

當函式錨點至少有 8 個，但符合最低字元數的函式片段未達 24 個時，程式仍會進入補充視窗。

本輪新增的延伸讀取邏輯遇到下一個函式片段起點時，會直接停止：

```python
if next_line_no in anchor_end_by_start:
    break
```

此時若目前片段未達 `min_chars`，前後視窗也沒有溢位，且尚未抵達檔尾，便不符合任何輸出條件。程式仍會推進 `start`，永久跳過該片段。

#### 獨立重現

使用實際 `extract_code_units`、`wf_15.build_candidate` 與測試檔既有 `_make_source_doc`，設定 `window_lines=16`、`max_chars=400`、`min_chars=110`。

```python
lines = (
    ["true"] * 15
    + [
        "echo 聚焦權限邊界檢查",
        "#" + "a" * 349,
        "# b",
        "f0() {",
        "echo ok",
        "}",
    ]
    + [f"f{i}() {{ :; }}" for i in range(1, 7)]
    + [last]
)
```

兩組輸入僅改變最後一行的第一個字元。第 2 至第 17 行合計均為 434 字元。

| 最後一行 | 函式錨點數 | 實際輸出行號 | 權限訊號 | WF-15 高風險候選 |
|---|---:|---|---|---:|
| `#7() { :; }` | 7 | L1–16、L17–23、L24–28 | 保留 | 1 |
| `f7() { :; }` | 8 | L17–21、L22–28 | 遺失 | 0 |

唯讀 Python 探測命令 exit 0，實際輸出：

```text
#7() { :; } 434 [(1, 16, 88, 'high_risk_split'),
                 (17, 23, 395, 'readonly_exempt'),
                 (24, 28, 59, 'readonly_exempt')] True

f7() { :; } 434 [(17, 21, 371, 'readonly_exempt'),
                 (22, 28, 83, 'readonly_exempt')] False
```

第二組只有一個符合最低字元數的函式片段，因此確實進入 `sources.py:204` 的補充視窗。第 1 至第 16 行共 88 字元，在第 17 行遇到函式片段起點後遭捨棄。

**判定為第一層硬阻塞。** 核准規格要求補充視窗推進不漏行。此反例具有超過字元預算的 16 行區段，且實際遺失完整權限訊號，影響分類結果。

#### 修正要求

1. 補充視窗因下一個函式片段起點而停止時，保留尚未被其他片段涵蓋的非空短段。
2. 加入上述 7 與 8 個錨點的對照測試，驗證完整行號、權限訊號及實際分類。
3. 保留 R2 反例 A、B、超長單行、長檔與短檔尾的既有斷言。
4. 修正後重新檢查公開資料、漂移預期值、完整 BDD 驗收與回歸測試。

### [建議] S1　S03_2 快照的驗證範圍仍應精確描述

**證據**

- `tests/test_wf15_v2_baseline_bdd.py:60-62,78-98,510-535`
- `tests/conftest.py:19-22`
- `handoff-p1.md:17`

本輪已補足 R2 指出的兩個主要缺口，包括第一次呼叫後立即比較，以及偵測 repo 根目錄新增檔案。

目前快照仍有以下邊界：

- 排除六個頂層目錄。
- 父目錄只比較項目名稱，未比較既有檔案內容。
- 前後快照無法辨識執行期間建立後又刪除的檔案。

兩次 CLI 實測均通過，未發現實際越界寫入。上述限制目前沒有足以證明實作違反零寫入要求的反例，故列為建議。

建議交接紀錄與斷言註解明確說明快照涵蓋範圍，避免將結果解讀為所有檔案系統寫入均已受到監測。

## 二、R2 問題複驗

### B1／B2　當前視窗溢位與短尾段

使用實際擷取函式進行記憶體探測，命令 exit 0。

| 測試輸入 | 本輪實測結果 | 判定 |
|---|---|---|
| R2 反例 A | L1–15 共 97 字元、L16 共 395 字元，保留權限訊號 | 通過 |
| R2 反例 B | 364 個視窗，L17 獨立保留，1100 行零缺口 | 通過 |
| 17 行，前 16 行各 15 字元 | 第 17 行完整保留 | 通過 |
| 33 行短內容 | L1–23、L24–33，零缺口 | 通過 |
| 1100 行短內容 | 48 個視窗，零缺口 | 通過 |
| 8 個函式錨點，前段未達 110 字元 | 遺失 L1–16，權限訊號消失 | 未通過 |

R2 反例 A、B 均經實際分類器判定為 `high_risk_split`。

另測得整份檔案不足 110 字元、沒有溢位且沒有既有片段時，仍可能回傳空清單。這與目前最低字元數篩選條件一致，未單獨列為阻塞。見 `sources.py:250-255`。

### B3　S03_2 兩次獨立零寫入驗證

| 檢查項目 | 證據 | 結果 |
|---|---|---|
| 第一次呼叫前後獨立快照 | `tests/test_wf15_v2_baseline_bdd.py:518-522` | 通過 |
| 第二次呼叫前後獨立快照 | 同檔 `:524-529` | 通過 |
| 兩次均要求 exit 2 | 同檔 `:520,526` | 通過 |
| `../escape.json` 不存在 | 同檔 `:510-511,527` | 通過 |
| repo 根目錄遞迴比較 | 同檔 `:78-98` | 通過，範圍見 S1 |
| 原有公開資料與 `.scratch` 斷言 | 同檔 `:530-535` | 保留 |

直接執行 `test_KEVV2_S03_2_invalid_cli_flags_and_path_traversal_rejected`，Python 命令 exit 0。

**R2 指出的兩次呼叫共用快照及根目錄漏查問題已修正。**

## 三、BDD 驗收查核

### v4 第 6.2 節七項

| 項目 | 判定與證據 |
|---|---|
| 1. 案例符合實際使用情境 | 已核對。涵蓋程式碼擷取、風險分類、公開資料鎖定、資料竄改及 CLI 入口。`docs/acceptance/wf15-v2-baseline.md:29-70`。 |
| 2. 關鍵斷言確實驗證預期結果 | **部分未達。** 既有七案斷言均有實際檢查，但 S01 尚未涵蓋本輪 B1 的函式錨點交界。`tests/test_wf15_v2_baseline_bdd.py:174-215,274-330,359-370`。 |
| 3. 紅燈原因符合尚未實作的目標行為 | 通過。原始 JUnit 顯示五個新增案例分別因視窗不足、後續行遺失、高風險候選不足、舊版 pin 及上游漂移而失敗。`red-p1.md:9-24,41`。 |
| 4. 規格與核准版本一致 | 通過。`acceptance-approval-v1.md:3-9`，規格雜湊 `e61ff8de8a94fc45623be43bcbf0581cb0ec2d7e`。`--verify-chain`、`--coverage-only` 均 exit 0。 |
| 5. 資料來源宣告符合程式碼 | 通過。實際解析 `.scratch/ac-runs/35796aa6/data-sources.jsonl:1-7`，五案 fake、兩案 sandbox，與測試實作相符。S03_2 的隔離範圍限制見 S1。 |
| 6. 測試清單完整 | 通過。`docs/acceptance/wf15-v2-baseline.tests.md:5-11`，`--coverage-only` 實測七案、七列、無發現。 |
| 7. 紅燈後測試是否削弱斷言 | 通過。按測試函式及 Python AST 比對，44 → 65 → 86，兩次比較均移除 0 條。另已核對測試輸入差異。 |

### v5 第 6.8 節六項

| 項目 | 判定與證據 |
|---|---|
| 1. 核准歷史逐版核對 | 通過。紀錄目錄只有 v1，`ac_trace.py --verify-chain .../acceptance-approval-v*.md` exit 0。 |
| 2. 非情境區段未帶入判定規則 | 通過。`git diff --exit-code eecdffa HEAD -- docs/acceptance/wf15-v2-baseline.md` exit 0，規格未變更。 |
| 3. 4.6、4.7 驗證指令完整 | 階段規劃符合。`plan.md:36-40` 明訂完整驗收及逐版核對，禁止 `--cases`、`--regression`。`acceptance-run-p1.md:1-15` 記載七案完整執行。實際整合階段尚未執行。 |
| 4. 紅燈後及跨階段測試未削弱 | 通過。`git merge-base --is-ancestor d6dda87 HEAD` exit 0，AST 比較零移除。尚無跨階段 squash 變更。 |
| 5. 標為既有的案例未改變行為 | 通過。S02_2、S03_2 在紅燈 JUnit 即已通過，CLI 實作 `scripts/build_dataset.py` 相對基準無差異，exit 0。 |
| 6. 核准紀錄為受追蹤且未異動的版本 | 通過。紀錄分支 `workflow-records`，`git ls-files --error-unmatch`、`git diff --quiet HEAD` 均 exit 0。`git log` 僅見 `a24637a`、`2b32568`，後者為指紋修正。無較早版本及延後驗證例外。 |

### 紅燈至受審版本的斷言比較

直接從各提交讀取測試原始碼，以函式名稱及 `ast.Assert` 結構進行多重集合比對。

```text
d6dda87 44 lost 0
4862c24 65 lost 0
0188f7e 86 lost 0
```

命令 exit 0。

另讀取 `git diff -U0 d6dda87 HEAD -- tests/test_wf15_v2_baseline_bdd.py`，確認：

- 1100 行測試改用較長內容，並加入第 4 行權限訊號及連續性檢查。見 `:274-320`。
- 原有 JSONL 截短後內容相等斷言仍保留，並新增目錄快照比較。見 `:453-463`。
- R3 新增兩次獨立快照，原有公開資料及 `.scratch` 檢查仍保留。見 `:518-535`。

未發現以刪除斷言、降低預期或改用 mock 規避失敗的情況。

### 既有回歸測試變更

`tests/test_dataset_pipeline.py:2252-2287,2435-2488` 將漂移測試改用固定舊版提交建立 fixture，並調整 train 標籤差異預期值，由 9 改為 1。

`tests/test_split_integration.py:136-138` 更新鎖定提交，保留 43 份來源的數量斷言。

這些檔案位於 `plan.md:16-32` 明列的允許範圍。既有漂移檢查仍要求確切差異數及回傳碼，未發現放寬為任意差異即可通過。舊版 fixture 的實際執行受唯讀限制，本輪未重新執行。

## 四、驗證結果

### Git 與交接紀錄

| 命令或檢查 | 實測結果 |
|---|---|
| `git rev-parse` 核對整合分支、base tag、階段分支及 HEAD | 與指定版本一致 |
| `git diff --check eecdffa HEAD` | exit 0 |
| `git diff --stat eecdffa HEAD` | 15 個檔案，1,072 行新增、469 行刪除，均在規劃允許範圍 |
| `git diff --stat 4862c24 HEAD` | 4 個檔案，123 行新增、16 行刪除，符合 `handoff-p1.md:5` |
| `git merge-base --is-ancestor d6dda87 HEAD` | exit 0 |
| `git diff --exit-code eecdffa HEAD -- docs/acceptance/wf15-v2-baseline.md scripts/build_dataset.py` | exit 0 |
| `git log` 核對紅燈提交 | `d6dda87` 具正確 `Phase: wf15-v2-baseline-p1` |
| `git status --porcelain` | exit 0，輸出為空 |

交接紀錄的提交、變更檔案及驗收報告版本均相符。`handoff-p1.md:3,16` 對漏行問題已完全解決的判斷，受到本輪 B1 反例否證。

### BDD 與測試證據

| 檢查 | 實測結果 |
|---|---|
| `ac_trace.py --verify-chain` | exit 0，v1 通過 |
| `ac_trace.py --coverage-only --tests tests` | exit 0，7／7，無發現 |
| 直接執行 S01_1、S01_2、S01_3、S02_1、S03_2 | exit 0，五項通過 |
| 紅燈 JUnit `942aeaa7/junit.xml` | 五項新增案例失敗，兩項既有案例通過 |
| 綠燈 JUnit `35796aa6/junit.xml` | 七項全部通過 |
| 紅綠燈資料來源與測試名稱比對 | exit 0，七項均有對應 |
| AST 斷言比較 | exit 0，44 → 65 → 86，零移除 |
| R2 反例 A、B 及新增短段探測 | R2 原反例通過 |
| 函式錨點交界探測 | 命令 exit 0，成功重現 B1 規格未達 |

首次執行 `--coverage-only` 時將測試檔誤作 `--tests` 的目錄參數，工具回傳 exit 2。改為 `--tests tests` 後重新執行並通過，未將首次參數錯誤列為產品驗證失敗。

### 公開資料重現與安全掃描

執行環境採 `PYTHONDONTWRITEBYTECODE=1`、`KEV_HARNESS_PRIVATE_DIR=""`、`PYTHONPATH=src`。

| 命令 | 實測結果 |
|---|---|
| `python3 -B scripts/build_dataset.py --public --check` | exit 0，golden 220、train 120、val 60 |
| `python3 -B scripts/build_dataset.py --public --check-upstream-drift --json` | exit 0，零漂移 |
| `python3 -B scripts/check_public_boundary.py` | exit 0，175 個檔案、0 違規 |
| `python3 -B scripts/secret_scan.py --root . --exclude "vendor,.models,node_modules,.scratch,.venv,.agent,.remember,.private" --url-allowlist config/secret_url_allowlist.json` | exit 0，174 個檔案、0 發現 |

漂移檢查原始輸出顯示：

- `drift_detected=false`
- `public_clean=true`
- `leakage_ok=true`
- `files_modified=[]`
- 鎖定提交與上游 HEAD 均為 `10e02df3b0f1a52b958e9f4756825cf8e5e51320`。

| Split | 筆數 | 內容差異 | 標籤差異 | 來源雜湊差異 | 狀態差異 |
|---|---:|---:|---:|---:|---:|
| all | 220 | 0 | 0 | 0 | 0 |
| train | 120 | 0 | 0 | 0 | 0 |
| val | 60 | 0 | 0 | 0 | 0 |

S02_1 直接執行亦通過，確認 43 份來源及 WF-15 訓練集 4 筆 `high_risk_split`。見 `tests/test_wf15_v2_baseline_bdd.py:395-416`。

## 五、未驗證項目與原因

| 項目 | 原因及現有證據 |
|---|---|
| 全套 `pytest -p no:cacheprovider tests -q` | 會建立暫存資料及 Git 測試倉庫，嚴格唯讀下未執行。`handoff-p1.md:25` 記載 626 passed、106 skipped、1 warning，未獨立查核全部跳過原因。 |
| 七項完整 pytest | S02_2 會複製及竄改測試資料，S03_1 會建立並提交 Git fixture。已直接執行其餘五項，並核對七項原始 JUnit。 |
| `ac_trace.py --red`、`ac_trace.py --run` | 會建立執行目錄及報告。已核對既有報告、JUnit、資料來源、規格雜湊與提交祖先關係。 |
| 紅燈當時是否實際傳入 `--phase` | `red-p1.md:9,41` 未保存完整外層命令參數。已確認提交具正確 Phase trailer。 |
| 舊版上游 Git fixture 漂移回歸 | 測試需要建立 Git 倉庫及提交。本輪已讀取變更，未重新執行 fixture。 |
| 4.6、4.7 整合驗證 | 尚未進入合併階段。`handoff-p1.md:30-35` 明列待執行。 |
| 即時遠端狀態 | 未執行會寫入 refs 的 `git fetch`，使用本機遠端追蹤分支核對。 |
| 額外 lint、build、typecheck | `plan.md:36-40` 未指定獨立指令，本輪未額外執行。 |

## 六、試跑觀察

1. **R2 的兩個漏行反例確實已修正。** 本輪剩餘問題發生於 `sources.py:238-239` 的函式片段交界，與 R2 的字元溢位停止條件不同。
2. **公開資料零漂移與擷取邏輯完整性需要分別驗證。** 本輪公開資料的所有差異計數均為零，仍能以獨立輸入重現高風險訊號遺失。
3. **BDD 七案通過仍有未涵蓋的輸入組合。** `acceptance-run-p1.md:5-15` 與原始 JUnit 均支持七案通過，但尚未涵蓋函式錨點數跨越 8 的交界。
4. **本輪不符合進入 3C 的條件。** 草案第 4.4 節第 3 點要求已無第一層硬阻塞。本輪 B1 仍屬規格未達。
5. 全程維持唯讀，未修改檔案、未執行 Git 寫入。最後 `git status --porcelain` exit 0，輸出為空。

本輪共一項阻塞、一項建議。應先修正函式片段交界的漏行問題，補入對照測試並重新驗收，再以最新提交送審。

審查結論：需修正