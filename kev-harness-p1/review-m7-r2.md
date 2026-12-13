M7 第 2 輪通過：前輪 B1 已修復，獨立查證未發現阻塞；Finding C 自然語言檢查仍有一項非阻塞建議。完整 pytest 與 shell 原始入口的唯讀限制詳列如下。

## 1. 審查範圍與依據

- 工作目錄：`/Users/eason/playground/kev-harness-m7`
- 受審 SHA：`b8e3feac4b9a6925d993201eae12fc4aa66c0838`，與本輪審查包、原始驗證紀錄一致。
- 已讀完指定的 `request.md`、`milestones.md`、`audit-checklist.md`、`slice-m7.md`、`review-pack-m7-r2.md` 及前輪報告；另讀取 `verify-m7-r2.log`。
- 核對 M7 整體差異及本輪修正，檢視規格書、檢查器、測試、共用檢查函式、資料管線與相關原始來源。
- M7 整體新增 11 個檔案，均在允許範圍；本輪僅修改檢查器與測試。既有測試未刪除或略過，規則計數斷言由至少 5 提高為至少 8。
- `git diff de0e2af HEAD --check` exit 0；審查前後工作樹皆乾淨。本次未修改檔案、未執行 git 寫入或外部服務寫回。

以下相對路徑均以受審工作目錄為根目錄。

## 2. 驗收標準逐項核對

| 項目 | 核對結果與證據 |
|---|---|
| 資料萃取地圖 | 符合。`docs/gas-review-pr-kev-spec.md:13–31` 涵蓋兩模組 ruling、glossary、BDD、patterns 與 F73／F88 部分取代。已反查 M09 BDD `:1563、1567、1572`，文件保留其餘 F73 規則、未恢復 B457_F5，並留在 L2 的描述一致。 |
| draft 隔離、過期與缺源揭露 | 符合。文件 `:39–49` 揭露 43 條 draft、`approved = 0`、禁止 Finding C、固定標註、快照日期與 `SOURCE_UNAVAILABLE`。獨立解析 ruling 條目得 m08 29 條、m09 14 條，全部為 draft。 |
| 增量更新與防洩漏 | 符合規格交付要求。文件 `:69–81` 定義來源雜湊、快取失效與分割防護；已核對 `src/kevh/dataset/pipeline.py:106–131` 的共用程式、擷取器、來源及 split 簽章。 |
| 條件式 LoRA | 符合。文件 `:87–109` 定義 ECE 觸發條件、資料量、split、複測門檻及失敗處置。獨立逐列計數為 golden 497、train 265、val 135，全部保留 draft。 |
| 六步流程、六個 L1 節點與棄權 | 符合。文件 `:119–146` 對應六步流程，包含 AH-04～07、GAS-08～09、低信心退回 L2，以及 `score`／`answer_confidence` 分離；已對照來源 `skills/review-pr.md` 與 `skills/shared/ai-operations.md:22、106`。 |
| 三個 GAS 錨點 | 符合。已親讀 `m09/index.html:2288–2325`、`m09/程式碼.js:23816–23857、26778–26797`，與文件 `:130–135` 的重試排除、快照驗證及 fallback 描述相符。 |
| 假設與風險 | 符合。文件 `:175–190` 明列規則推導標籤、缺 L2 基準、模型實測與裁剪風險，未把文件設計宣稱為實測成果。 |
| AC-5 自動化引用核對 | 通過。Python 3.9、3.13 分別執行 `-B scripts/verify_specs.py --spec gas-review-pr --json`，均 exit 0：53 refs、29 nodes、8 rules、無錯誤。 |
| 前輪 B1 修復 | 確認修復。`scripts/spec_checks/gas_review_pr.py:129–131、218–219、255–265` 已擷取並核對完整 build ID；`tests/test_verify_specs_gas.py:224–251` 補成對測試。獨立記憶體實測：原文件回傳 0；僅將 `B457_F5` 改為 `B457_F999`，回傳 1，錯誤明確指出完整 ID 不存在。 |
| 正反例與本輪 Finding C 案例 | 獨立 pytest 重跑 10 項通過、16 項排除。另以記憶體輸入執行 18 組核心判定，全部符合預期，包含六種允許句被拒絕、三種禁止句通過；不等同完整 26 項 pytest 重跑。 |
| AC-6：M7 機密掃描 | 通過。以 Python 3.13 重跑 `secret_scan.py --root`，目標為 `docs`、`scripts/spec_checks`、M7 fixtures、M7 測試檔，均 exit 0、零發現；掃描檔數分別為 2、4、8、1。 |
| AC-6：四個既有專案不變 | 替代驗證通過。直接在記憶體執行 `check_readonly.sh` 原有 Python compare 程式，exit 0：四個專案均符合 `ro-baseline-pre-m1-v3.json`。 |
| 完整 AC-6 一鍵驗證 | 屬 M8／最終整合驗收，本次未宣稱完成。依據 `milestones.md:276–301`。 |

獨立 pytest 指令：

```text
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B -m pytest \
  tests/test_verify_specs_gas.py -q -s -p no:cacheprovider \
  -k 'real_gas or valid_fixture or bad_fixtures or direct_check'
```

結果：exit 0，`10 passed, 16 deselected`。

記憶體查證僅替換目標文件的讀入內容，沿用真實 CLI、檢查器、來源查找與退出碼判定，未 mock 核心邏輯。負例確實到達目標錯誤判定，並非因初始化或來源載入失敗而通過測試。

## 3. 問題清單

### [阻塞] 無

前輪 B1 已經由程式碼與正反例實測確認修復。未發現測試刪除、越界修改、未實作佔位或其他第一層硬阻塞；亦未發現符合第二層重大三條件的問題。

### [建議] S1：否定詞判定仍可能放過允許句

**證據：**`scripts/spec_checks/gas_review_pr.py:149–170`。

檢查器會將前置片段中的「無」「不」等字視為否定。獨立記憶體實測，在正式文件末尾分別加入以下句子，仍得到 `ok=true, errors=[]`：

- 「無條件允許輸出 Finding `C`。」
- 「不需要審核即可直接輸出 Finding `C`。」

建議縮小否定詞的適用範圍，補上上述成對案例，並明訂機械檢查可支援的措辭。

**雙層判定：**目前正式文件明確禁止 Finding C；本項反映自然語言檢查的覆蓋限制，未證實現行規格或執行流程允許越權，未同時符合第二層重大三條件，因此不升格為阻塞。前輪列出的特定中英文漏檢案例，本輪均已正確拒絕。

## 4. 未驗證項目與原因

- **完整 26 項 pytest 未獨立重跑。**其中 16 項依賴 `scratch_dir` 建立及寫入檔案（`tests/test_verify_specs_gas.py:21–28`），依嚴格唯讀要求排除。已讀取原始紀錄的 `26 passed`，並另做 18 組記憶體核心判定；兩者不能當成本次完整 pytest 通過。
- **shell 原始唯讀比對入口未成功。**`bash scripts/check_readonly.sh compare ../workflow-records/kev-harness-p1/ro-baseline-pre-m1-v3.json` exit 1，原因為第 104 行 here-document 無法建立暫存檔。其原有 Python 比對邏輯已另行執行通過，此環境限制不列產品阻塞。
- **完整 `run_all.sh`、模型推論／評測、LoRA 訓練、Shadow Mode 與五分鐘停用程序未實測。**這些不能由 M7 規格與引用檢查通過推定完成。
- 本機記憶唯讀查驗回傳 exit 0、`NO_CITATIONS`；審查包與 context map 未見 `[ac:…]` 引用，因此沒有可進一步核對的本機記憶引用。未執行任何記憶或索引寫回。

審計結論：通過