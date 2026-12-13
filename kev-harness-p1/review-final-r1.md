發現 **1 項阻塞**：Workflow Adapter 規格的輸出 schema 與上游實際契約不相容，因此 AC-4 尚未達成。其餘已重跑的唯讀檢查均通過；三模型的 `TRIGGER_LORA` 裁決符合門檻誠實原則。

**1. 審查範圍與依據**

受審目錄為 `/Users/eason/playground/kev-harness`，HEAD 為 `ff92d6c48b763837dbc9956abcf9185dcd0e8d6b`，與最終審查包一致。

已完整讀取指定的 `request.md`、`milestones.md`、`audit-checklist.md`、`review-pack-final.md`，並核對資料管線、模型客戶端、校準與裁決程式、規格檢查器、安全檢查、相關測試及 `verify-final.log`。另直接讀取上游 `rag-harness` Adapter 原始碼查證契約。

全程未修改檔案、未執行 git 寫入。下表中的相對路徑均以受審目錄為根目錄。

**2. 驗收標準逐項核對**

| 標準 | 核對結果與證據 |
|---|---|
| AC-1 安裝及離線推論 | **既有實測證據支持，本次未重跑模型。** `scripts/install_kev.sh:24–25,95–101` 鎖定來源與安裝方式；`scripts/install_laya.sh:19–21,62–68` 鎖定 ONNX 來源與套件安裝。`verify-final.log:12–27` 記錄兩個 Kev 模型使用 MLX/MPS、三模型三原語成功及網路封鎖／稽核。另讀取 `.scratch/smoke-*-out.json` 核對實際輸出。`src/kevh/clients/kev_client.py:359–372` 預設逐題獨立請求。 |
| AC-2 資料集與 LoRA 整備 | **本次重跑通過。** `scripts/build_dataset.py --check` exit 0：897 筆，golden 497、train 265、val 135，11 個 L1 節點，來源雜湊、情境群組及近重複跨分割重疊均為 0。此檢查會重新萃取當前來源並比對已提交資料，見 `src/kevh/dataset/pipeline.py:557–572`。資料管線測試 **21 passed、1 deselected**；略過的是需寫檔的增量重建測試。 |
| AC-3 Phase 1 報告 | **報告交付與一致性檢查通過。** `python3 -B scripts/verify_benchmark.py reports/phase1-ece-benchmark.json` exit 0。報告記錄原始／校準後 ECE、延遲、RSS、五個棄權門檻及裁決，見 `reports/phase1-ece-benchmark.md:34–82`。三模型校準後 ECE 分別為 **0.0813、0.0537、0.0613**，均未達 0.05，正確回報 `TRIGGER_LORA`。L2 基準缺失、RSS 量測限制已揭露於同檔 `:156–159`；不能據此宣稱可上線。 |
| AC-4 Workflow 整合規格 | **未達成。** 引用檢查 exit 0，核對 71 個引用、18 個節點；規格包含 L0 銜接、5,427 行證據、Shadow Mode 與五分鐘停用程序。然而輸出 schema 排除了上游實際角色輸出，詳見阻塞 B1。 |
| AC-5 GAS 整合規格 | **本次檢查通過。** `python3 -B scripts/verify_specs.py --spec gas-review-pr` exit 0，核對 53 個引用、29 個節點。資料導入與增量更新見 `docs/gas-review-pr-kev-spec.md:65–81`，條件式 LoRA 見 `:85–109`，六步審查映射及棄權契約見 `:113–146`。草稿狀態、缺源及禁止 Finding C 均有明確揭露。 |
| AC-6 一鍵驗證與唯讀邊界 | **既有完整執行證據通過，本次部分重驗。** 同 SHA 的 `verify-final.log:1–54` 記錄 237 項測試及全部九步通過、沒有略過。本次機密掃描 exit 0，124 個檔案、0 findings；另以 `check_readonly.sh` 內嵌 Python 的原有 `run_compare()` 唯讀執行，exit 0，四個專案均符合核准的 v3 基準。完整 `run_all.sh` 本次未重跑。 |

反偷懶查證另取得以下結果：

- 本次實跑測試合計 **89 passed**；收集結果為 **237 項**，與既有完整執行紀錄吻合。
- 在記憶體內分別竄改 ECE 門檻、頂層 GO 裁決、對外 socket 數及 ECE bin 正確筆數，四種錯誤皆被驗證器拒絕。
- 直接執行兩組規格 fixture 檢查，共 22 份，其預期通過／拒絕結果全部吻合。
- 客戶端與一鍵執行器的 mock 用於解析、呼叫次數及失敗傳遞測試；未將這些結果當成真實模型推論證據。

**3. 問題清單**

1. **[阻塞 B1] Adapter 的 `payload` schema 無法透傳既有角色輸出，違反 AC-4 的相容契約。**

   證據：[docs/workflow-rag-integration-spec.md:192](/Users/eason/playground/kev-harness/docs/workflow-rag-integration-spec.md:192) 設定 `additionalProperties: false`，但白名單未包含下列上游欄位：

   | 角色 | 上游實際輸出、卻被規格禁止的欄位 | 上游證據 |
   |---|---|---|
   | builder | `checked`、`failures` | [tw_adapter.py:557](/Users/eason/playground/rag-harness/setup/rag-lib/teamwork/tw_adapter.py:557) |
   | auditor | `citations`、`checked`、`failures` | [tw_adapter.py:673](/Users/eason/playground/rag-harness/setup/rag-lib/teamwork/tw_adapter.py:673) |
   | sentinel | `profile`、`violations`、`violation_codes` | [tw_adapter.py:704](/Users/eason/playground/rag-harness/setup/rag-lib/teamwork/tw_adapter.py:704) |

   已用 Python AST 擷取上游輸出鍵，與規格 JSON schema 逐項比對，確認上述差集；explorer、planner 沒有此問題。因此這不是單純缺少說明：照規格施工會拒絕合法上游回應，或迫使實作者刪除既有欄位，與規格 `:216` 宣稱的透傳行為矛盾。

   現有 `verify_specs.py --spec workflow-rag` 仍回傳成功；檢查器主要核對引用、章節及關鍵字，見 [workflow_rag.py:387](/Users/eason/playground/kev-harness/scripts/spec_checks/workflow_rag.py:387)，未驗證角色 payload 相容性。

   **修正要求：**對齊上游各角色輸出 schema，保留既有欄位與型別，加入角色契約測試，避免再次只憑引用檢查判定相容。此項屬第一層「驗收標準未達」，必須阻塞。

2. **[建議] 保存逐筆推論證據，以便獨立重算。**

   [runner.py:1093](/Users/eason/playground/kev-harness/src/kevh/bench/runner.py:1093) 輸出聚合統計與 ECE bins，未將逐筆預測記錄納入報告。目前可重算 bins 所代表的 ECE，但無法只靠交付 JSON 重做溫度擬合、延遲分位數及逐筆錯誤分析。建議保存帶 `sample_id` 的機率、延遲及資料集雜湊；本次不將新增的證據格式要求列為阻塞。

3. **[建議] 更新兩份規格的實測狀態。**

   `docs/workflow-rag-integration-spec.md:406` 與 `docs/gas-review-pr-kev-spec.md:179` 仍將 Phase 1 模型量測描述為待測／`UNVERIFIED`。建議引用目前的 `TRIGGER_LORA` 報告，並把尚未驗證的壓縮品質、L2 基準及並行情境分開表述。

第二層設計／品質疑慮未另增阻塞。唯讀環境限制也未被當成產品測試失敗。

**4. 未驗證項目與原因**

- **未重新安裝或執行完整 smoke／benchmark／run_all：**這些入口會寫入模型、manifest、`.scratch`、日誌或報告，違反本次嚴格唯讀授權。相關判斷明確依據既有執行證據，並非本次重新量測。
- **未重跑全部 237 項測試：**多項測試需要建立暫存檔或假 repo。首次 pytest 因輸出擷取需要暫存檔而 exit 1，原因為 `No usable temporary directory`；改用 `-s -p no:cacheprovider` 後，已完成上述 89 項唯讀測試。
- **原始 shell 唯讀比對入口未成功：**`bash scripts/check_readonly.sh compare …` exit 1，因 shell 無法建立 here-document 暫存檔。其內嵌 Python 的唯讀比較函式已另外執行成功；不宣稱原始 shell 指令成功。
- **未驗證真實 L2 偽陰性基準、人工黃金標籤、完整 Metal 記憶體占用及 Phase 2 效果：**現有交付亦已揭露這些限制。
- 本機記憶唯讀 auditor 檢查 exit 0，回報 `NO_CITATIONS`；沒有記憶引用可供驗證。

審計結論：需修正