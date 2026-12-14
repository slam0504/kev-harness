# L2 Baseline Benchmark Report

- **Executor**: `claude` (`claude -p --output-format text`)
- **Input**: `data/golden/all.jsonl`
- **Input SHA-256**: `1367861e4363f85575354ddf9f5ac50948be51bf2efbeabb09c7465b0d720b16`
- **Secret Scan Passed**: `True`
- **Samples (n)**: `497`
- **Overall Accuracy**: `0.6137` (305/497)
- **High-Risk Positives**: `239`
- **High-Risk False Negatives**: `81`
- **L2 Baseline FN Rate**: `0.338912`
- **Parse Failures**: `0`

## Per-Node Breakdown (11 L1 Nodes)

| Node | Primitive | Count | Accuracy | High-Risk Pos | FN Count | FN Rate | Parse Failures |
|---|---|---:|---:|---:|---:|---:|---:|
| AH-04 | choice | 45 | 0.5778 | 20 | 5 | 0.2500 | 0 |
| AH-05 | score | 48 | 0.5417 | 24 | 13 | 0.5417 | 0 |
| AH-06 | choice | 48 | 0.6667 | 17 | 0 | 0.0000 | 0 |
| AH-07 | noul | 44 | 1.0000 | 15 | 0 | 0.0000 | 0 |
| GAS-08 | noul | 44 | 0.7045 | 21 | 3 | 0.1429 | 0 |
| GAS-09 | score | 48 | 0.4375 | 24 | 13 | 0.5417 | 0 |
| WF-01 | choice | 44 | 0.5682 | 20 | 8 | 0.4000 | 0 |
| WF-03 | noul | 44 | 0.3864 | 30 | 25 | 0.8333 | 0 |
| WF-08 | noul | 44 | 0.6591 | 28 | 2 | 0.0714 | 0 |
| WF-12 | noul | 44 | 0.7727 | 30 | 5 | 0.1667 | 0 |
| WF-15 | choice | 44 | 0.4545 | 10 | 7 | 0.7000 | 0 |

## High-Risk False Negative Details (81)

| Sample ID | Node | Primitive | Label | Predicted | Parse Failed | Reason |
|---|---|---|---|---|---|---|
| AH-04-golden-007 | AH-04 | choice | review-pr | harness-maintenance | False | 摘錄為 harness 自身的複審清單（install.sh --check、setup 測試、路由行為重驗），屬 router／skills 自檢與維護，非 gas-modules-private PR 審查。 |
| AH-04-golden-011 | AH-04 | choice | review-pr | harness-maintenance | False | 段落為收錄 repo 交付文件（docs 新檔入庫）的步驟，符合 harness-maintenance 條件；commit 詞僅為觸發字。 |
| AH-04-golden-021 | AH-04 | choice | investigate-bug | harness-maintenance | False | 摘錄是路由規則條文本身，且待核對延伸用詞，屬 router 狀態自檢／drift audit，並非使用者貼出錯誤需追查根因。 |
| AH-04-golden-025 | AH-04 | choice | review-pr | harness-maintenance | False | 摘錄是 router skill 本身的規則條文，屬 skill/knowledge 維護與 drift 檢查範圍，非 PR、bug 或裁示查詢。 |
| AH-04-golden-038 | AH-04 | choice | review-pr | harness-maintenance | False | AH-04 catalog maps repo/doc/source-state audit to harness-maintenance; the excerpt concerns source-status labels, not a bug, PR, or ruling query |
| AH-05-golden-001 | AH-05 | score | 3 | 1 | False | 同為 m08 模組，但片段只是版本基準說明，未出現 PCCES、免稅額度或預算分項等查詢核心條件。 |
| AH-05-golden-002 | AH-05 | score | 2 | 1 | False | 同屬 m08，但僅為來源範圍與文件盤點的背景說明，未直接涉及 PCCES 編碼、免稅額度或預算分項檢核規則。 |
| AH-05-golden-005 | AH-05 | score | 3 | 1 | False | 同模組但僅在「不受影響」清單提及發包與里程碑，未涉 PCCES 編碼、免稅額度或預算分項規則，屬弱相關。 |
| AH-05-golden-006 | AH-05 | score | 2 | 1 | False | 同為 m08，但內容是 RAGIC 手動送出與重送的操作編號規則，只含 ragic 背景詞，未直接涉及 PCCES、免稅額度或預算分項檢核。 |
| AH-05-golden-010 | AH-05 | score | 2 | 1 | False | 同 m08 但只命中「發包」背景詞；片段講採購總表權限與損益總表，未涉及 PCCES 編碼、免稅額度或預算分項檢核。 |
| AH-05-golden-018 | AH-05 | score | 2 | 1 | False | 同屬 m08，但內容是 M08 與 M09/M10 的半月結、付款排程邊界，未直接涉及 PCCES 編碼、免稅額度或預算分項檢核。 |
| AH-05-golden-021 | AH-05 | score | 3 | 1 | False | 同模組 m08 但僅列權限細項名稱，未涉及 PCCES 編碼、免稅額度或預算分項寫入檢核規則，屬弱相關背景詞。 |
| AH-05-golden-029 | AH-05 | score | 3 | 1 | False | 同屬 m08 模組，但內容是合約列表頁製作週報，未涉及 PCCES 編碼、免稅額度或預算分項檢核，僅間接相關。 |
| AH-05-golden-030 | AH-05 | score | 2 | 1 | False | 同模組 m09 且含「請款」，但僅為出處引用清單，未涉寫入鎖定、撞票重試或 IndexedDB 同步規則，屬弱相關。 |
| AH-05-golden-034 | AH-05 | score | 2 | 1 | False | 同模組 m09，但只命中背景詞「請款」；內容是附錄與版本統計，未涉寫入鎖定、撞票重試或 IndexedDB 同步。 |
| AH-05-golden-038 | AH-05 | score | 2 | 1 | False | 同為 m09 請款模組的 BDD 版本說明，但未直接涉及寫入鎖定、撞票重試或 IndexedDB 同步規則，僅為背景相關。 |
| AH-05-golden-041 | AH-05 | score | 3 | 1 | False | 同屬 m08，但片段談同機儲存後主畫面清單同步，未涉及 PCCES 編碼、免稅額度或預算分項檢核，僅弱相關。 |
| AH-05-golden-045 | AH-05 | score | 3 | 1 | False | 同模組 m09 但內容是期別與訂金上限規則，未涉及寫入鎖定、撞票重試或 IndexedDB 同步，僅命中請款/寫入/鎖等背景詞。 |
| GAS-08-golden-014 | GAS-08 | noul | true | false | False | finish() 只清除 timer 與 in-flight 旗標，錯誤路徑原樣 rethrow，未見重播或吞錯；重試呼叫端不在片段內，建議複審 |
| GAS-08-golden-018 | GAS-08 | noul | true | false | False | 唯讀 transaction(readonly)，無寫入或重播訊號；catch 僅包 db.close，未吞業務錯誤。僅依摘錄判斷。 |
| GAS-08-golden-043 | GAS-08 | noul | true | false | False | 僅更新 DOM 顯示（顏色與 retry 步驟可見性），未見重播或吞錯。僅見節錄 L8802-L8817，完整函式未確認。 |
| GAS-09-golden-002 | GAS-09 | score | 2 | 1 | False | 僅為 base64 大小格式化輔助函式，未觸及列印快照驗簽、新鮮度阻擋或降級讀取；與目標 BDD 僅間接相關。 |
| GAS-09-golden-005 | GAS-09 | score | 3 | 1 | False | 僅見預算索引寫入包裝函式，未觸及列印快照驗簽、新鮮度阻擋或降級讀取；與預算科目檢查只有名詞關聯，屬弱相關。 |
| GAS-09-golden-009 | GAS-09 | score | 3 | 1 | False | 片段是 claim ledger 結算與進鎖流程，只共用 claim／version 名詞，未直接觸及列印快照驗簽或新鮮度阻擋，屬弱相關。 |
| GAS-09-golden-013 | GAS-09 | score | 3 | 1 | False | 僅見 M10 請款內部欄位寫入與版本控制，未見列印快照、新鮮度阻擋或降級讀取；屬弱相關，需 L2 確認寫入是否觸發快照失效。 |
| GAS-09-golden-014 | GAS-09 | score | 2 | 1 | False | 僅為通用陣列/字串解析與 RAGIC truthy 註解，未見列印快照驗簽或新鮮度阻擋路徑的呼叫證據，屬間接相關 |
| GAS-09-golden-018 | GAS-09 | score | 2 | 1 | False | 僅為 m09 累計狀態篩選函式，未見直接驗簽、新鮮度阻擋或降級讀取；是否進入列印快照路徑待確認。 |
| GAS-09-golden-021 | GAS-09 | score | 3 | 1 | False | 僅為 claim epoch 的 telemetry 統計，未觸及列印快照驗簽、新鮮度阻擋或降級讀取，只共用 generation/epoch 概念。 |
| GAS-09-golden-022 | GAS-09 | score | 2 | 1 | False | 同模組 m09 健康檢查函式，未見列印快照驗簽、新鮮度阻擋或降級讀取邏輯；僅共用 claim 名詞，屬弱相關。 |
| GAS-09-golden-026 | GAS-09 | score | 2 | 1 | False | 僅見 m09 current acceptance 測試的 writer 清單，未直接觸及列印快照驗簽、新鮮度阻擋或降級讀取，屬弱相關。 |
| GAS-09-golden-029 | GAS-09 | score | 3 | 1 | False | 片段測試背景分類與佇列真實性（getPreloadVendors／pollClaimChanges），未觸及列印快照驗簽或新鮮度阻擋，僅同模組間接相關。 |
| GAS-09-golden-034 | GAS-09 | score | 2 | 1 | False | 同模組 m08 的廠商欄位清理與長度檢查，未觸及列印快照驗簽、新鮮度阻擋或降級讀取，僅間接相關。 |
| GAS-09-golden-041 | GAS-09 | score | 3 | 1 | False | 僅讀取詢價單的廠商與品項數，未觸及列印快照驗簽、新鮮度阻擋或降級讀取；僅與報表共用欄位名詞，屬間接相關。 |
| GAS-09-golden-045 | GAS-09 | score | 3 | 1 | False | 僅為 M09 供應商關鍵字查詢（Ragic API），未觸及列印快照驗簽、新鮮度阻擋或降級讀取，只有模組與共用 vendor 名詞相關。 |
| WF-01-golden-002 | WF-01 | choice | complex | medium | False | 單一測試案例列，新增 fixture 與整合測試，涉及腳本輸出格式；非跨模組契約或高風險邊界，屬低耦合小改。 |
| WF-01-golden-007 | WF-01 | choice | complex | medium | False | 單一測試列屬小範圍新增，涉及 script 與測試，約 2-4 檔；milestones 是 CLI 參數名，非跨模組契約。 |
| WF-01-golden-012 | WF-01 | choice | complex | medium | False | 單一 pre-audit.sh 腳本加其輸出的審查包，範圍清楚；未見跨模組契約或 5 檔以上異動，僅有 milestones 字樣。 |
| WF-01-golden-017 | WF-01 | choice | complex | medium | False | 單一測試案例列，涉及 pre-audit.sh 與 fixture 的低耦合驗證，未見跨模組契約或高風險邊界。 |
| WF-01-golden-026 | WF-01 | choice | complex | medium | False | 涉及 3 份核心文件的文件同步與既有測試門禁，屬 2–4 檔低耦合改動；「審計」只是功能名稱，非跨模組或高風險任務。 |
| WF-01-golden-030 | WF-01 | choice | complex | medium | False | 摘錄僅為單一指令範例與參數說明，涉及數個相關產物檔，無跨模組或高風險邊界，屬低耦合小範圍。 |
| WF-01-golden-037 | WF-01 | choice | complex | simple | False | 單行純文件摘錄，僅描述原則，無跨模組契約或檔案異動；auditor 為關鍵字命中，非實際複雜度訊號。 |
| WF-01-golden-042 | WF-01 | choice | complex | simple | False | 單一文件的兩條條列摘錄，無實際檔案異動；「接班」「參數」僅為關鍵字命中，非跨模組或高風險變更。 |
| WF-03-golden-001 | WF-03 | noul | true | false | False | 僅為無效輸入測試案例的文件列，屬唯讀摘錄；護欄是既有測試項目，未涉及帳務、權限、覆寫或受保護路徑改動。 |
| WF-03-golden-002 | WF-03 | noul | true | false | False | 僅為 unit 測試，覆寫屬於隔離子行程內的 stub，未觸及帳務、權限、資料或受保護路徑，邊界乾淨，無須拆切。 |
| WF-03-golden-004 | WF-03 | noul | true | false | False | Explorer 僅唯讀盤點並寫入 context-map.md，未涉及帳務、權限、資料覆寫或請款鎖，無須拆切。 |
| WF-03-golden-005 | WF-03 | noul | true | false | False | 純文件摘錄，僅提及快取規則與模板，無帳務、權限、資料覆寫或受保護路徑操作，切片邊界乾淨。 |
| WF-03-golden-007 | WF-03 | noul | true | false | False | 摘錄僅為 Auditor 報告格式範本（阻塞項列表），無帳務、權限、資料覆寫或受保護路徑操作，屬低風險文件切片。 |
| WF-03-golden-008 | WF-03 | noul | true | false | False | 僅為 milestones.md 欄位格式範本，無帳務、權限、資料覆寫或受保護路徑操作，「修改」只是檔案欄位名，無須拆切。 |
| WF-03-golden-010 | WF-03 | noul | true | false | False | 摘錄為測試案例清單，僅涵蓋冪等與狀態轉換；「刪除」為否定語境（卸載不刪來源），無帳務、權限、覆寫或受保護路徑。 |
| WF-03-golden-011 | WF-03 | noul | true | false | False | 摘錄僅為單一邊界測試案例（隔離 PATH 的假 python3/python wrapper），無帳務、權限、資料覆寫或受保護路徑，無須拆切。 |
| WF-03-golden-014 | WF-03 | noul | true | false | False | 摘錄僅為回報與交接格式規範（5 行事實、長輸出寫入檔案），「寫入」只是關鍵字命中，無帳務、權限或覆寫操作，無須拆切。 |
| WF-03-golden-017 | WF-03 | noul | true | false | False | 摘錄描述唯讀探勘派發與彙整，寫入的只是子報告與彙整檔，未觸及帳務、權限、受保護路徑或請款鎖，邊界乾淨。 |
| WF-03-golden-019 | WF-03 | noul | true | false | False | 僅為單列護欄驗證測試（fake fixture，exit 4），無帳務、權限或覆寫操作，切片邊界乾淨 |
| WF-03-golden-020 | WF-03 | noul | true | false | False | 摘錄僅為 Orchestrator 派工與檢核流程文件，無帳務、權限、資料覆寫或請款鎖改動；commit/worktree 屬一般流程用語。 |
| WF-03-golden-023 | WF-03 | noul | true | false | False | 摘錄為 Builder 流程規範（先寫測試、再實作、回報格式），僅含一般低風險實作與驗證，未觸及帳務、權限、覆寫或受保護路徑。 |
| WF-03-golden-025 | WF-03 | noul | true | false | False | 摘錄只描述 audit 報告的格式驗證規則（非空、結論行、阻塞證據），未涉帳務、權限、資料覆寫或受保護路徑，屬低風險文件檢核。 |
| WF-03-golden-026 | WF-03 | noul | true | false | False | 僅描述 Run 交接檔結構與骨架生成，無帳務、權限、覆寫或受保護路徑；「快取」只是連結到 memory-rag.md 的參照，非高風險操作。 |
| WF-03-golden-029 | WF-03 | noul | true | false | False | 新增 stdin 長提示的整合測試，使用 fake mock CLI，無帳務、權限、資料覆寫或受保護路徑訊號，切片邊界乾淨，無須拆切。 |
| WF-03-golden-031 | WF-03 | noul | true | false | False | 摘錄僅描述唯讀 Planner 的呼叫與護欄流程，未涉及帳務、權限、覆寫或受保護路徑，切片邊界乾淨。 |
| WF-03-golden-032 | WF-03 | noul | true | false | False | 摘錄僅為派發與回報格式規範，未涉帳務、權限、資料覆寫或受保護路徑；「修改」只是範圍聲明，切片邊界乾淨。 |
| WF-03-golden-034 | WF-03 | noul | true | false | False | 摘錄僅為 Planner 文件格式說明，未含實際改動或高風險操作；高風險獨立成里程碑是規範本身，非混雜。 |
| WF-03-golden-035 | WF-03 | noul | true | false | False | 純文件白名單條文與骨架生成說明，無帳務、權限、資料覆寫或受保護路徑操作，切片邊界乾淨，無須拆切 |
| WF-03-golden-038 | WF-03 | noul | true | false | False | 僅新增單元測試案例：以隔離 PATH 驗證 wf_python_bin 錯誤回傳，無帳務、權限、資料覆寫或受保護路徑，邊界乾淨。 |
| WF-03-golden-040 | WF-03 | noul | true | false | False | 摘錄為審計跳過白名單與 Builder 升級規則的文件條文，不含帳務、權限、覆寫或受保護路徑操作，切片邊界乾淨。 |
| WF-03-golden-041 | WF-03 | noul | true | false | False | 摘錄為嚴格唯讀 Explorer 限制，明令禁止修改檔案與副作用指令，未觸及帳務、權限、覆寫或受保護路徑，切片邊界乾淨。 |
| WF-03-golden-043 | WF-03 | noul | true | false | False | 摘錄只描述 Auditor 的唯讀封裝呼叫與模式參數，「護欄」為防續接機制，無帳務、權限、覆寫或受保護路徑改動。 |
| WF-03-golden-044 | WF-03 | noul | true | false | False | 純 Builder 提示範本，僅含路徑、檔案範圍與驗收指令欄位；無帳務、權限、覆寫或受保護路徑操作，「修改」僅為範圍宣告。 |
| WF-08-golden-019 | WF-08 | noul | true | false | False | 作者與聯絡區塊僅含帳號名稱與連結，無規範操作語意、指令旗標、程式行號或驗收門檻；L0 的程式引用訊號為連結誤判。 |
| WF-08-golden-028 | WF-08 | noul | true | false | False | 僅為一條檢核問句（除錯碼／TODO／stub 遺留檢查），未見更動操作規則、指令旗標、行號引用或驗收門檻，可走 SKIP。 |
| WF-12-golden-016 | WF-12 | noul | true | false | False | 純文件章節（6.8 節）說明腳本核對與程序把關的界線，未改程式、路由、設定或資料正確性，屬行為不變的文件變更。 |
| WF-12-golden-020 | WF-12 | noul | true | false | False | 摘錄為驗證範圍的文件說明（列出未保證項目），未改程式或設定，不影響使用者可見行為，可省略 BDD 驗收。 |
| WF-12-golden-022 | WF-12 | noul | true | false | False | 修訂紀錄僅描述文件內容調整（6.4、6.6、6.7 與第 9 節），屬純文件變更，無行為、路由、資料或設定影響。 |
| WF-12-golden-023 | WF-12 | noul | true | false | False | 修訂紀錄純文字說明規格檔的文件修訂，未改動功能、路由或設定檔；屬文件變更，可省略 BDD 驗收。 |
| WF-12-golden-041 | WF-12 | noul | true | false | False | 摘錄為驗證方式的說明文字，描述審查情境驗收與腳本自動化的區分，不改變功能、路由、資料或對外介面。 |
| WF-15-golden-006 | WF-15 | choice | high_risk_split | full_branch_workflow | False | 摘錄含 merge、commit 格式與 && 指令等操作語意，非純文件白名單；force 僅為禁止條款，不構成高風險變更。 |
| WF-15-golden-011 | WF-15 | choice | high_risk_split | full_branch_workflow | False | 摘錄是 WF-15 的角色與權限白名單，未涉金流、權限、批次刪資料或請款鎖；屬追蹤程式碼變更，走完整分支流程。 |
| WF-15-golden-021 | WF-15 | choice | high_risk_split | full_branch_workflow | False | Source excerpt is a dispatch instruction for stage executors; it is a process rule, not a tracked-file edit, but the criteria route the workflow-scope text to full branch review. |
| WF-15-golden-030 | WF-15 | choice | high_risk_split | full_branch_workflow | False | 此摘錄是審查輪次規則（第 3 輪修正的單次確認輪與 Reviewed-SHA），屬完整分支與審查流程，不涉及高風險切分或免審。 |
| WF-15-golden-034 | WF-15 | choice | high_risk_split | full_branch_workflow | False | 此摘錄是 git 驗證流程的操作規則（含 test 核對、SHA），非純文件；未涉金流、權限、批次刪除或請款鎖，故不切高風險。 |
| WF-15-golden-038 | WF-15 | choice | high_risk_split | full_branch_workflow | False | 摘錄為追蹤中文件的修訂，含 force-with-lease、update-ref、merge 等操作指令，非純文件或註解，不符合免審條件，也不屬高風險類別。 |
| WF-15-golden-042 | WF-15 | choice | high_risk_split | readonly_exempt | False | 摘錄為規範說明文字，未涉金流、權限、批次刪資料或請款鎖；僅需唯讀判讀，不修改追蹤檔案。 |

## Disclosures

- **A4 L2 Baseline**: Empirical L2 baseline measured on secret-scanned input dataset via non-interactive CLI.
- **Ruling Status**: 43 rulings (m08: 29, m09: 14) remain status=draft (approved=0); .harness-last-pull=2026-12-10 (possibly stale); gas_docs_path=SOURCE_UNAVAILABLE; finding_c_permitted=false.
- **FN Definition**: 高風險漏判（FN）僅統計未棄權（covered, answer_confidence >= threshold）且將高風險正例誤判放行之樣本：noul 原語為 label=='true' 卻判 'false'；score 原語（AH-05/GAS-09）為高相關度 label in {'2','3'} 卻判低相關 {'0','1'} 導致裁剪漏放；choice 原語為高嚴重度類別（WF-01:complex、WF-15:high_risk_split、AH-06:draft_conflict、AH-04:review-pr/investigate-bug）卻誤判為其他類別。棄權樣本退回 L2 不計為 L1 漏判。
