M8 第 2 輪未發現阻塞。前輪基準檔案別名問題已修正，快照失敗測試亦已補齊；本次可唯讀重跑的檢查均通過。完整整合結果採用已核對 SHA 的原始執行紀錄，未冒稱本次重新執行。

## 1. 審查範圍與依據

- 工作目錄：`/Users/eason/playground/kev-harness-m8`
- 受審 SHA：`bbf3d8f858252d12e280b44a23d107f7a5d44791`
- M8 起點：`326740182d162167ca2fd230598dbca96b5a2148`
- 前輪 SHA：`156cad10147fc4d3237b636eb6871f996f12ad1c`

已全文讀取指定六份依據：`request.md`、`milestones.md`、反偷懶檢查清單、`slice-m8.md`、`review-pack-m8-r2.md`、`audit-m8-r1.md`。另全文讀取三個受審檔案、共用 Shell 函式、唯讀比較器及原始 `verify-m8-r2.log`，並檢查本輪差異。

以下程式路徑相對於工作目錄；紀錄路徑相對於 `/Users/eason/playground/workflow-records/kev-harness-p1/`。

`git diff --name-status 3267401 HEAD` 僅列出允許的三個新增檔案；本輪相對前輪只修改 `scripts/run_all.sh`、`tests/test_run_all.py`。工作樹狀態輸出為空，`git diff --check 3267401 HEAD` 無差異格式錯誤。全程未修改檔案、未執行 Git 寫入。

## 2. 驗收標準逐項核對

| 驗收項目 | 結果與證據 |
|---|---|
| 基準存在、預設路徑及 `--baseline` | 通過。`scripts/run_all.sh:45`、`:69–124` 提供預設值、參數解析及一般檔案檢查。 |
| 建立執行快照且不覆寫基準 | 通過。`:102–115` 拒絕快照或暫存目錄的符號連結；`:159–174` 使用 `realpath` 與 `samefile` 辨識同一檔案；所有檢查均早於 `:221` 的快照寫入。 |
| 依序執行九步檢查 | 通過。`scripts/run_all.sh:218–339` 包含快照、pytest、smoke、benchmark、兩份規格、機密掃描及兩次唯讀比較。`verify-m8-r2.log:3–54` 記載九步全部通過、無略過。 |
| 任一步失敗須非零退出並列出失敗步驟 | 通過。各步記錄退出碼，`:341–375` 彙整失敗並退出 1。`tests/test_run_all.py:264–295` 驗證六種步驟失敗及後續比較；`:433–456`、`:474–509` 涵蓋快照與兩種比較失敗。 |
| `--skip-smoke` 警告及非零退出 | 通過。`scripts/run_all.sh:242–244`、`:368–375`；`tests/test_run_all.py:298–318` 同時檢查警告、未呼叫 smoke、退出碼及兩次比較。 |
| README 安裝、離線、指令、結果及限制 | 通過。`README.md:21–90`、`:94–144` 均涵蓋；明列規則推導標籤、缺 L2 實測基準及記憶體量測限制。 |
| 測試真實性與總數 | 符合 M8 指定的 stub 測法。`tests/test_run_all.py:143–156` 呼叫真正的 runner，替代的是下游步驟；`:214–228` 檢查九次呼叫與順序。本次收集 **19 項 M8 測試、237 項全套測試**，與原始紀錄的 237 passed 相符。 |
| AC-1：三模型離線推論 | 整合證據通過。`verify-m8-r2.log:12–27` 記載三模型 Choice／Score／Noul 通過、離線模式及 loopback 網路稽核。本次未重新推論。 |
| AC-2：資料管線 | 本輪整合回扣通過。runner 執行整個 `tests` 目錄（`:232`）；本次收集包含資料管線測試，同 SHA 紀錄為 237 passed。本次未重新產生資料集。 |
| AC-3：benchmark 報告 | 本次核對 **exit 0**：三模型、497 筆 golden、`TRIGGER_LORA (ALL_MODELS_EXCEED_ECE)`。這是報告一致性檢查，非重新量測。 |
| AC-4、AC-5：規格引用 | 本次兩項檢查均 **exit 0**：workflow-rag 為 71 個引用／18 個節點；gas-review-pr 為 53 個引用／29 個節點。 |
| AC-6：機密掃描與四倉不變 | 本次掃描 **exit 0**：124 檔、0 findings。以原比較器 Python 本體分別比對施工前基準及既有執行快照，均 **exit 0**，四倉相符。 |

本次直接執行的主要檢查如下；Python 執行均停用 bytecode 寫入：

```text
.venv/bin/python -B scripts/verify_benchmark.py reports/phase1-ece-benchmark.json
.venv/bin/python -B scripts/verify_specs.py --spec workflow-rag
.venv/bin/python -B scripts/verify_specs.py --spec gas-review-pr
.venv/bin/python -B scripts/secret_scan.py --root . --exclude vendor,.models,node_modules,.scratch,.venv,.agent,.remember --url-allowlist config/secret_url_allowlist.json
```

以上均 exit 0。另外以 `-s -p no:cacheprovider` 執行不需寫檔的 Shell 語法／執行權限及三個變更檔機密掃描測試，結果 **exit 0，2 passed**。

### 前輪意見對抗查證

**B1：基準與快照的檔案別名問題——已解除。**

- [scripts/run_all.sh:159](/Users/eason/playground/kev-harness-m8/scripts/run_all.sh:159) 解析符號連結後比較實際路徑。
- [scripts/run_all.sh:169](/Users/eason/playground/kev-harness-m8/scripts/run_all.sh:169) 另以檔案身分比較攔截硬連結。
- `tests/test_run_all.py:345–427` 分別建立兩種方向的符號連結及硬連結，斷言退出 2、未呼叫任何下游步驟、原檔內容與雜湊不變；硬連結案例先斷言 `samefile` 成立，沒有停在初始化階段。

本次另抽取**未修改的路徑檢查 Python 本體**，利用既有 `.venv/bin/python` 符號連結查證，未建立檔案：

```text
一般基準：exit 0
基準符號連結指向快照所代表的同一檔案：exit 2
快照路徑為符號連結：exit 2
```

這項實測確認檢查本體的拒絕行為；不等同完整 runner 或硬連結案例的獨立重跑。

**S1：舊快照存在時，快照建立失敗——已補齊。**

`tests/test_run_all.py:433–456` 建立舊快照、令快照步驟回傳 1，再斷言整體退出 1、出現 `[FAIL] readonly_snapshot`，且九步仍執行。

## 3. 問題清單與雙層阻塞判定

- **[阻塞]：無。** 未發現第一層所列的驗證失敗、AC 未達、越界修改、假測試、未實作佔位符或資料損毀缺陷。
- **[建議]：無新增事項。** 前輪建議已補測；未發現同時符合第二層重大三條件的問題。

審查包標記的五處 `sys.exit(2)` 均為路徑檢查的明確拒絕分支，見 `scripts/run_all.sh:151–178`，不是未實作佔位符。本輪差異未刪除或略過既有測試。

## 4. 未驗證項目與原因

- **未獨立重跑完整 runner、19 項 M8 測試或237項全套測試**：會建立快照、替代腳本及暫存資料，違反嚴格唯讀限制。完整通過證據來自已讀取、SHA 與目前 HEAD 相符的 `verify-m8-r2.log:1–54`。
- **未重新安裝、執行模型 smoke、重新量測 benchmark 或重新產生資料集**：涉及寫入及服務執行；本輪僅核對既有紀錄與報告。
- **未實際建立硬連結或進行覆寫重現**：遵守唯讀邊界。硬連結防護依程式路徑、具明確前提的測試及同 SHA 全套通過紀錄核對。
- **唯讀比較器的 Shell 包裝入口未重跑**：改以 `python -B -c` 執行原檔未修改的 Python 本體及相同 compare 參數，避開 Shell here-document 可能需要暫存檔的限制；兩次比較均通過。
- **未執行變異測試**：未修改實作；測試對錯誤分支的敏感度依斷言與控制流程查核。
- 本機記憶唯讀 auditor 檢查 **exit 0**，回報 `NO_CITATIONS`；審查包沒有可進一步核對的 `[ac:…]` 引用。
- Git 讀取指令出現系統快取寫入遭沙盒拒絕的警告，但指令正常回傳結果；未提升權限。

本結論僅核可 M8 整合里程碑；模型仍維持 `TRIGGER_LORA`，不代表通過線上啟用門檻。

審計結論：通過