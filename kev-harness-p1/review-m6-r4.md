M6 第 4 輪通過。前輪兩項阻塞已解除；本次獨立重跑未發現新的阻塞。此結論限於 M6，不代表整體 Phase 1 或線上整合已驗收。

**1. 審查範圍與依據**

- 工作目錄：`/Users/eason/playground/kev-harness-m6`
- 基準 SHA：`8595f2068f03ef36b55495daf016fd2697cfd9ae`
- 受審 SHA：`0bbebeb83f2ee27b58868867cd40bfc35f7d7279`
- 已完整讀取指定的 `request.md`、`milestones.md`、`audit-checklist.md`、`slice-m6.md`、`review-pack-m6-r4.md`、`audit-m6-r3.md`，並讀取本輪程式碼、測試、規格、執行紀錄及相關上游契約。
- 基準至受審 SHA 的 24 個變更檔案均在 M6 允許範圍。審計前後工作樹乾淨、SHA 不變；未修改檔案，未執行 git 寫入。

以下相對路徑均以目標工作目錄為基準。

**2. 驗收標準逐項核對**

| 驗收項目 | 結果與證據 |
|---|---|
| 本地零外部相依 Adapter 契約 | 通過。輸入／輸出 schema、三原語、三態政策及預算帳本見 `docs/workflow-rag-integration-spec.md:30–218`。 |
| 凍結契約及退出碼 | 通過。規格第 34、220–231 行與上游 `rag-harness/setup/rag-lib/ragcore/contracts.py:16–59`、`mcp_server.py:38–122` 相符，保留 `additionalProperties: false`。 |
| workflow 與 L0 前後置護欄 | 通過。現行版本、銜接圖及節點映射見規格第 16–20、235–278 行；引用已改指 `workflow/main`。檢查器第 403–408 行仍要求五個 L0 腳本，未以刪除必要引用檢查換取通過。 |
| AH-01 先於 AH-05、展平裁剪及退回 L2 | 通過規格審查。流程見規格第 302–316 行；Score 與 confidence 分離、多題隔離見第 217–218、311–314 行。 |
| AH-05 原始 5,427 行證據 | 通過。檢查器核得 5,427 行、5 筆 hits、正確查詢及 schema version。另以唯讀 MCP 重跑 `rag_query(text="M09 鎖 fence 裁示", limit=5)`，與保存 JSON 解析後完全一致。 |
| 原始證據完整性 | 通過。SHA-256 為 `888474d20dceee61daded31769514c0f57c4090d050c06d88aaccf3e7e2167dc`；文件宣告與實檔 fingerprint 一致。比對實作見 `scripts/spec_checks/workflow_rag.py:237–288`。 |
| Shadow Mode 與五分鐘 rollback | 通過規格審查。旁路日誌、`decision_applied: false`、棄權、觸發條件及步驟見規格第 320–392 行；未將文件內容視為實際 rollback 成效。 |
| 文件大小、中性限制、假設及風險 | 通過。見規格第 396–419 行。 |
| 動態載入及退出碼 | 通過。`scripts/verify_specs.py:49–64` 實作名稱轉換與動態載入，第 110 行傳遞檢查結果；未知／非法名稱測試通過。 |
| 引用、節點及行號核對 | 通過。`scripts/spec_checks/_common.py:54–200` 實作引用抽取、路徑、行號及節點核對；正式文件實測為 71 refs、18 nodes，無錯誤。 |
| 正反例測試 | 本次獨立重跑 **21 passed、4 deselected**。不存在路徑、中文路徑、未知節點、越界行號、錯誤查詢、零值 fingerprint、雜湊不符等反例均遭拒。既有完整紀錄另為 **25 passed**。 |
| 機密掃描 | 本次 docs 掃描 exit `0`：1 檔、0 findings；依規劃排除依賴及暫存目錄後，全專案掃描 exit `0`：41 檔、0 findings。 |
| 外部唯讀保護 | 本次直接執行既有 `run_compare()`，exit `0`，四個專案均符合 v3 基準。另確認 v2→v3 僅 `workflow.head` 改變，其餘三倉紀錄完全一致。 |

主要獨立實測：

```text
PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/verify_specs.py --spec workflow-rag --json
exit 0：71 refs、18 nodes、errors=[]

PYTHONDONTWRITEBYTECODE=1 /opt/homebrew/bin/python3.13 -B scripts/verify_specs.py --spec workflow-rag
exit 0

PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B -m pytest -s -p no:cacheprovider tests/test_verify_specs_workflow.py -q -k 'not abs_user_path and not missing_required_heading and not missing_doc_override and not evidence_edge_cases'
exit 0：21 passed、4 deselected
```

前輪問題重新查證結果：

- **B1 解除**：正式規格已對齊現行上游，無根路徑覆寫亦能通過。
- **B2 解除**：現行 `milestones.md` 已記錄接受外部合併的 v3 基準，v1／v2 仍保留；本次比較符合 v3。此結果證明目前狀態符合已記錄基準，不用來推定歷史操作者。
- **S1 已處理**：新增文件宣告雜湊與 fingerprint 比對，對應不符反例已獨立執行並通過。

**3. 問題清單與雙層判定**

- **[阻塞] 無。** 本輪未發現 M6 驗收失敗、越界修改、核心邏輯被 mock、刪除／skip 測試或未實作 stub。`raise SystemExit(main())` 為正常退出碼傳遞。
- **[建議] 保留既定 M6.5 整合工作。** `config/roots.json:4–5` 仍指向已移除的兩個 L0 工作樹；現行 M6 已不依賴這兩個別名，因此不構成本輪阻塞，但須依規劃於後續整合前處理。

依雙層規則，本輪沒有第一層硬阻塞；上述後續整合事項已有獨立里程碑處理，不另升級為第二層阻塞。

**4. 未驗證項目與原因**

- **4 個會建立暫存檔的測試未獨立重跑**：使用 `scratch_dir` 建檔，見 `tests/test_verify_specs_workflow.py:23–30`，依嚴格唯讀要求排除。已讀取 `verify-m6-r4.log` 的完整 25 passed 紀錄，未冒稱本次全部重跑。
- **未重跑 Bash 唯讀比較入口**：為避免 heredoc 暫存需求，將原有 Python 程式載入記憶體，直接呼叫 `run_compare()`；未執行快照寫入分支。
- **未實測未來 Adapter、裁剪品質、Shadow Mode 或五分鐘 rollback**：M6 交付為規格及核對框架，尚不能證明這些執行成效。
- **未執行完整 `run_all.sh`**：屬 M8 整合範圍；本輪驗收 AC-4 與 AC-6 的 M6 責任部分，未重新驗收 AC-1／2／3／5。
- agent-context 唯讀查核 exit `0`、`NO_CITATIONS`，沒有可進一步核對的本機記憶引用。git 唯讀命令出現 xcrun 快取寫入遭沙盒拒絕的警告，但仍取得 SHA、diff 與工作樹結果。

審計結論：通過