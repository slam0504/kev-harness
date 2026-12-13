M5 第 7 輪未發現阻塞問題；前輪 B7 已修復。三模型的品質裁決仍為 `TRIGGER_LORA`，本次審計通過不代表可以啟用線上 L1 流量。

## 1. 審查範圍與依據

- 工作目錄：`/Users/eason/playground/kev-harness-m5`
- 里程碑基準：`de0e2af34150c316cb6d67f7cd40f30377bc940e`
- 前輪版本：`50b732f551e66d80c1f9dcae755a3171e17e5cac`
- 本輪受審版本：`c5cfb143eff27c8b008052fe9cb6e21db2dd96d3`

已完整讀取指定的需求、337 行里程碑規劃、反偷懶檢查清單、M5 切片、第 7 輪審查包與前輪審計報告，並檢查程式、測試、JSON／Markdown 報告與保存日誌。本輪為一般 Milestone Audit，未套用 3C 範圍限制。

相對里程碑基準，17 個變更檔案均在允許範圍。`git diff --check de0e2af34150c316cb6d67f7cd40f30377bc940e HEAD` exit 0；審查前後工作樹查詢均未列出變更。全程未修改檔案、未執行 git 寫入。

以下程式路徑均相對上述工作目錄。

## 2. 驗收標準逐項核對

| 驗收項目 | 核對結果與證據 |
|---|---|
| 10-bin ECE、已知答案與邊界 | 通過。`src/kevh/bench/ece.py:91–195` 計算 ECE，保存 `confidence_sum` 與整數 `correct_count`；本次七個 ECE 測試通過。另獨立重算報告六組 bins，均與保存 ECE 一致。 |
| 僅用 val 擬合溫度、golden 評估 | 通過。`temperature.py:180–217` 限制擬合 split；`runner.py:990–1003` 分開擬合與評估。本次四個溫度測試通過。 |
| 0.75–0.85 棄權曲線 | 通過。`abstain.py:118–155` 計算棄權、覆蓋準確率及 FN；本次四個相關測試通過。另核對三模型原始／校準曲線共 30 點，筆數與比例一致。 |
| 三模型、逐節點推論 | 程式及保存證據符合。`runner.py:739–759`、`:884–918` 逐筆推論；兩份 `.scratch/bench-kev-*.log` 各有 632 筆成功 POST，符合 135 val＋497 golden。本次未重跑模型。 |
| L1 範圍、draft 與資料隔離 | 通過本次核對。`runner.py:403`、`:746`、`:891` 檢查 L1。本次讀取 632 筆輸入，golden 涵蓋指定 11 節點；val／golden 的來源雜湊與 sample ID 交集均為 0，全部保留 draft 與衝突註記。 |
| Score／confidence 分離、多題隔離 | 通過。`runner.py:578–596` 分欄保存，`:749–752` 使用獨立列請求；`temperature.py:245–259` 保留 score。ECE／棄權使用 `answer_confidence`，相關測試通過。 |
| p50／p95 與記憶體峰值 | 已交付。`runner.py:1067–1129` 彙整延遲與 RSS；`memory.py:51–75`、`:88–131` 實作程序樹量測。報告 `reports/phase1-ece-benchmark.md:38–40` 保存結果，`:158` 揭露 RSS 不等同完整 Metal 記憶體占用。 |
| 硬門檻、缺 L2 基準與裁決 | 通過。`verdict.py:99–159` 使用精確分數比較；`runner.py:1074–1089` 將精確 ECE／棄權／FN 比例交給裁決。本次 A4 探查仍為 `UNVERIFIED_PARAMETRIC_MODEL`，未虛構 L2 基準。 |
| LoRA 觸發工具 | 通過。`scripts/lora_trigger.py` 本次 exit 0，三模型觸發，明確輸出 `Training Executed: False`。 |
| JSON／Markdown 與揭露 | 通過。本次確認 Markdown 與 `render_markdown_report()` 輸出完全一致；報告 `:156–160` 揭露 A3、A4、RSS 與原語限制。 |
| AC-3：報告驗證器 | 通過。`python3 -B scripts/verify_benchmark.py reports/phase1-ece-benchmark.json` 與 `.venv/bin/python -B` 同指令均 exit 0。 |
| AC-1：M5 離線部分 | 程式與保存證據符合。`runner.py:67–80` 定義封鎖規則，`:663–693`、`:830–859` 套用；報告保存三模型沙盒啟用、六次連線稽核及對外 socket 為 0。本次未重新驗證模型執行期間的網路行為。 |
| 機密與唯讀邊界 | 通過。本次 reports、bench、三支腳本與涵蓋四個 bench 測試的掃描均 exit 0；在記憶體執行既有唯讀比較程式，exit 0，四個專案符合 v3 基準。 |

本次獨立重跑：

```text
.venv/bin/python -B -m pytest -q -s -p no:cacheprovider \
  tests/test_bench_ece.py tests/test_bench_temperature.py \
  tests/test_bench_abstain.py \
  tests/test_bench_verdict.py::test_per_model_verdict_all_branches \
  tests/test_bench_verdict.py::test_overall_verdict_aggregation \
  tests/test_bench_verdict.py::test_b2_lsof_parser_and_degraded_markdown_disclosure \
  tests/test_bench_verdict.py::test_b5_blocks_ece_exceeding_hard_gate_within_bin_tolerance_with_declared_005_go
```

結果：**exit 0，19 passed**。另讀取同 SHA 的 `verify-m5-r7.log`，保存結果為 **36 passed**；不將其混同為本次完整重跑。

前輪 B7 的對抗查證結果：

| 控制輸入 | 精確 ECE | 真正驗證器結果 |
|---|---:|---|
| 496 筆 0.9051＋一筆 0.9203，425 筆正確 | `248499/4970000` | GO 報告通過 |
| 最後一筆改為 0.9204 | `1/20` | GO 報告通過 |
| 最後一筆改為 0.9205 | `248501/4970000` | 拒絕 GO；接受 TRIGGER_LORA |
| 舊 B6：497 筆 0.955433，450 筆正確 | `24850201/497000000` | 拒絕 GO；接受 TRIGGER_LORA |

上述獨立記憶體實驗 exit 0；缺失、非有限值及越界 `confidence_sum` 亦被拒絕。載入前版驗證器後，合法邊界仍重現為 `0.05000000000000000301810865189`，確認本輪修正確實解除原缺陷。

三模型校準後 ECE 分別約 **0.081295、0.053725、0.061272**，均超過 0.05；棄權率亦未達標。依 `milestones.md:323`，誠實交付未達標結果是預期允許的結果，不構成里程碑失敗；`enables_l1_traffic` 保持 false。

## 3. 問題清單

**[阻塞] 無。**

前輪 B7 已解除；未發現其他第一層硬阻塞。

**[建議 S1] 保存逐筆推論結果與資料集指紋。**

`src/kevh/bench/runner.py:1095–1134` 保存彙整結果，未保存完整逐筆機率、延遲與輸入資料集指紋，因此提交產物仍不足以獨立重新擬合溫度或重建全部曲線。延續前輪建議，後續保存經機密掃描的逐筆結果及資料集指紋。

本項未證明同時滿足第二層重大三條件，維持建議。

反偷懶檢查未發現刪除／skip 既有測試、以 mock 取代核心計算、依特定測試輸入硬編碼答案或未實作 stub。新測試執行真正計算與驗證器；前版對照亦重現目標缺陷。審查包所列 `SystemExit(main())`／`process.exit(code)` 為正常 CLI 結束路徑。

## 4. 未驗證項目與原因

- 未完整重跑 36 個測試：本次執行 19 個無須寫檔的測試；其餘涉及暫存檔、socket 或子程序的案例未執行，以遵守嚴格唯讀限制。B7 的核心驗證另以記憶體實驗查證。
- 未重跑 `run_benchmark.py --offline`、smoke test 或安裝：這些流程會寫入報告、日誌、沙盒設定或其他檔案。模型執行、延遲與 RSS 結論限於程式及保存證據。
- 未重建完整逐筆推論、溫度擬合與延遲分布：提交產物未保存完整逐筆結果。
- 唯讀比較執行既有腳本內的 Python compare，未執行 Bash heredoc 入口、snapshot 或改寫基準。
- Git 查詢成功，但 `xcrun` 嘗試建立系統暫存快取遭沙盒拒絕；未提升權限。
- agent-context Auditor 唯讀 CLI exit 0，回報 `NO_CITATIONS`；未寫回記憶或索引。
- L2 實測基準仍缺失，不能據此宣稱模型品質 GO。
- AC-2 完整資料管線、AC-4／AC-5 規格及 AC-6 一鍵整合屬其他里程碑，本次未重新驗收。

審計結論：通過