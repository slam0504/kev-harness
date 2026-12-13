M4 第 10 輪未發現阻塞問題；前輪 B11 已修復，AC-2 的資料、護欄與驗證證據符合本里程碑要求。完整增量寫檔測試採用相同 SHA 的既存執行紀錄，未於本次唯讀審計重跑。

**1. 審查範圍與依據**

- 工作目錄：`/Users/eason/playground/kev-harness-m4`
- 受審 SHA：`04b410c9ea01d6a6b31b33a943ee641526d67f5b`
- 前輪 SHA：`3e21a8c4e70e52db22a721c055fa27df69db09df`
- 里程碑基準：`8595f2068f03ef36b55495daf016fd2697cfd9ae`

已讀完指定的需求規格、337 行里程碑規劃、反偷懶檢查清單、M4 切片、第 10 輪審查包及第 9 輪審計報告。另檢查資料管線、schema、來源載入、洩漏檢查、萃取器規則、測試、提交資料及原始執行紀錄。

本次限 **M4／AC-2**。相對前輪變更 5 個檔案；基準至受審版本共變更 39 個檔案，均在 M4 允許範圍。審計前後 HEAD 相同，工作樹乾淨；未修改檔案或執行 git 寫入。以下相對路徑均以工作目錄為根目錄。

**2. 驗收標準逐項核對**

| 驗收項目 | 核對結果與證據 |
|---|---|
| 11 個獨立 L1 萃取器，具來源及確定性標籤規則 | 通過。註冊集合與模組文件測試位於 `tests/test_dataset_pipeline.py:93`，本輪實跑通過。 |
| 每節點至少 40 筆 golden，包含正例、負例與邊界例 | 獨立解析確認：AH-04 為 45 筆；AH-05、AH-06、GAS-09 各 48 筆；其餘各 44 筆。各節點 golden 均含三種案例，共 497 筆。 |
| 節點集合恰為指定 11 個 L1，沒有 L0／L2 混入 | 獨立集合斷言通過；對應測試為 `tests/test_dataset_pipeline.py:114`。每筆建構呼叫 `assert_l1()`：`src/kevh/dataset/schema.py:203`。 |
| 100% 保留正確來源雜湊 | 獨立重算 95 個來源檔案 SHA-256，897／897 筆樣本全部相符。來源載入實算位置：`src/kevh/dataset/sources.py:50`。 |
| 保留 draft 與衝突標註 | 獨立確認 897／897 筆均為 `status="draft"` 且含「可能衝突，待核准」。建構位置：`src/kevh/dataset/schema.py:263`。 |
| 禁止產生 Finding C | 建構與驗證均拒絕：`src/kevh/dataset/schema.py:219`、`:363`。拒絕測試本輪通過。 |
| 來源文件分組切分及近重複檢查 | 獨立確認來源雜湊、情境群組均未跨 split。完整 state、decision core 及四類洩漏負例測試通過：`tests/test_dataset_pipeline.py:432`。 |
| 每筆輸出經機密掃描 | 完整樣本掃描位於 `src/kevh/dataset/schema.py:283`；本輪全庫掃描 56 個檔案，0 findings。 |
| 增量更新與冪等 | 快取比對來源及程式雜湊：`src/kevh/dataset/pipeline.py:119`、`:367`。測試檢查兩次產出逐位元組相同、單一來源變更僅重算對應節點：`tests/test_dataset_pipeline.py:1640`。相同 SHA 的完整紀錄顯示通過，詳見下方限制。 |
| JSONL 與驗證報告齊全，符合目前來源 | Python 3.13 與系統 Python 的 `--check` 均 exit 0。檢查會停用快取，在記憶體重新萃取並比對提交資料：`src/kevh/dataset/pipeline.py:557`。總數為 golden 497、train 265、val 135。 |
| A3 與合成配對限制揭露 | `reports/dataset-validation.json:2` 明列規則推導不等同人工標註；`:507`、`:533` 揭露 AH-06 合成欄位及來源雜湊的保證範圍。 |
| Score 與 confidence 分離 | `src/kevh/dataset/schema.py:145` 分別定義 `score` 目標與 `answer_confidence` 棄權依據；對應測試通過。 |
| 外部四個專案符合唯讀基準 | 在記憶體執行 `scripts/check_readonly.sh` 已讀取的 Python 比對主體，exit 0；四個專案目前均符合 v3 不可變基準。 |

本輪直接實測結果：

| 命令或檢查 | 結果 |
|---|---|
| `PYTHONDONTWRITEBYTECODE=1 python3.13 -B scripts/build_dataset.py --check` | exit 0；897 筆，四類洩漏計數皆為 0 |
| `PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 -B scripts/build_dataset.py --check` | exit 0 |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B -m pytest -s -p no:cacheprovider tests/test_dataset_pipeline.py -q -k 'not incremental'` | exit 0；21 passed、1 deselected |
| 同上 pytest 命令，改用 `-k b11` | exit 0；1 passed、21 deselected |
| `PYTHONDONTWRITEBYTECODE=1 python3.13 -B scripts/secret_scan.py --root . --exclude vendor,.models,node_modules,.scratch,.venv` | exit 0；56 個檔案，0 findings |
| `git diff --check 8595f2068f03ef36b55495daf016fd2697cfd9ae HEAD` | exit 0 |
| 指定 agent-context 唯讀 auditor CLI 核對本輪審查包 | exit 0；`NO_CITATIONS`，沒有可進一步驗證的記憶引用 |

**前輪問題與反偷懶查核**

- **B11 已修復。** 已親讀原始來源 `build-changelog-127-triage.md:197`、`:307`，確認兩筆均描述 Build #37 的編輯入口擴充。新增測試直接讀取這兩行並要求判為 B：`tests/test_dataset_pipeline.py:1394`；本輪通過。
- 修正包含入口／操作能力擴充辨識，以及只從表格一萃取 Build 條目，避免表格一、二重複：`src/kevh/dataset/extractors/ah_06.py:404`、`:1059`。本輪檢查未再發現前輪錯標。
- **測試確實能攔截舊錯誤。** 在記憶體載入第 9 輪分類器，執行新增 B11 測試，程序 exit 1，失敗於 `tests/test_dataset_pipeline.py:1376` 的分類斷言；並非 import 或 fixture 失敗。現行版本同一測試 exit 0。
- 前輪 `finding_proposal` 洩漏檢查建議已處理：`src/kevh/dataset/leakage.py:52`。新增負例確認，即使來源雜湊、群組及長背景不同，共用提案仍會被抓到：`tests/test_dataset_pipeline.py:1477`。
- 本輪測試變更為新增回歸測試，未刪除前輪測試；未見 skip、xfail 或 mock 核心分類器來取得通過。
- 分類器與提交標籤的一致性檢查仍只代表一致性，不能代替獨立答案核定；本次另核對前輪原始來源及修正後 AH-06 golden 內容。

**3. 問題清單與雙層阻塞判定**

- **[阻塞] 無。** 本次未發現測試／驗證失敗、AC 未達、假測試、越界修改、stub 或安全缺陷。
- **[建議] 無新增項目。** 前輪洩漏檢查建議已完成並有負例測試。

第二層亦未發現同時符合「主流程或高風險路徑、依現狀必錯、且現有關卡無法攔截」三條件的未解問題。以下驗證限制保留，不將其擴張為已確認缺陷。

**4. 未驗證項目與原因**

- **完整增量寫檔測試未獨立重跑。** 該測試會建立目錄、複製來源並寫入產出，與本次嚴格唯讀限制不符。已讀取相同受審 SHA 的 [verify-m4-r10.log:36](/Users/eason/playground/workflow-records/kev-harness-p1/verify-m4-r10.log:36)，該項通過；第 38–39 行記錄完整 22 項通過及 exit 0。這是既存執行證據。
- **唯讀 shell 包裝未原樣執行。** 為避免 here-document 的暫存寫入，改在記憶體執行已讀取的 Python 比對主體；未驗證 shell 包裝本身。
- **未完成全部程式分支的變異測試及 897 筆人工語意核定。** 本輪僅對 B11 執行舊實作失敗／現行實作通過的對照。
- **無法證明施工期間外部專案從未被修改。** 本輪基準比對只證明目前狀態一致。
- git 與系統 Python 曾回報建立 `/tmp/xcrun_db-*` 快取遭沙盒拒絕；相關查詢及資料檢查仍正常完成、exit 0，未提升權限。
- AC-1／3／4／5／6 的整體驗收，包括模型推論、ECE、整合規格及一鍵完整驗證，不在本次 M4 審計範圍；本結論不代表 Phase 1 已通過或允許線上 L1 流量。

審計結論：通過