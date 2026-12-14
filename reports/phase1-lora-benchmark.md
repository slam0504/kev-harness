# Phase 1 條件式 LoRA 單模型複測與裁決報告（`kev-4b`）

- **產出時間（UTC）**：`2026-12-14T03:22:30Z`
- **離線封鎖與稽核實證**：`mode = sandbox_exec_and_lsof_audit`（`HF_HUB_OFFLINE=1`，`sandbox_loopback_kev = true`，`sandbox_strict_laya = false`，通過 `2` 次 fail-closed `lsof` 稽核，`outbound_sockets_detected = 0`，於 macOS Seatbelt + `lsof` 實證下未發生對外網路外送）
- **Phase 1 流量開關（`enables_l1_traffic`）**：`False`
- **頂層裁決（`verdict`）**：**`GO`**（原因：`ALL_GATES_PASSED`）
- **報告模式（`report_mode`）**：`single_model`（模型：`kev-4b`，檢查點：`.scratch/lora/checkpoints/kev-4b-r16`）
- **實測 L2 基準來源**：`reports/l2-baseline-benchmark.json`（`input_sha256=1367861e4363f85575354ddf9f5ac50948be51bf2efbeabb09c7465b0d720b16`，`l2_baseline_fn_rate=0.3389121338912134`）
- **資料規模**：`val` = 135 筆（僅用於溫度縮放擬合）、`golden` = 497 筆（11 個 L1 節點評估，零 L0/L2 混入）
- **門檻（唯讀自 `config/thresholds.json`）**：`ece_max = 0.05`、`abstain_rate_max = 0.35`、`abstain_threshold_range = [0.75, 0.85]`

## 1. 實測硬體、工具鏈與離線稽核證據

| 項目 | 實測環境值 |
|---|---|
| 機型（`hw.model`） | `MacBookPro18,2` |
| 處理器 | `Apple M1 Max`（`arm64`） |
| 統一記憶體總量 | `64.0 GB` |
| 作業系統 | `macOS 27.2.1 (26B131)` |
| Python | `3.13.18` |
| Node.js | `v26.14.0` |
| MLX（`vendor/kev`） | `0.32.2` |
| `onnxruntime-node` / `@receptron/laya` | `1.31.1` / `0.2.0` |
| 離線封鎖模式（`offline_proof.mode`） | `sandbox_exec_and_lsof_audit` |
| `sandbox_loopback_kev` / `sandbox_strict_laya` | `True` / `False` |
| `lsof` 稽核通過次數 / 對外 socket 偵測數 | `2` / `0` |

### 1.1 逐模型離線封鎖與 `lsof` 稽核明細

| 模型 | 強制模式 | `sandbox-exec` 啟用 | `sandbox_profile` | `lsof` 通過次數 | 偵測對外 socket 數 |
|---|---|---|---:|---:|---:|
| `kev-4b` | `sandbox_exec_loopback_and_lsof` | `True` | `loopback_only` | 2 | 0 |

## 2. 單模型複測總覽表（Golden 497 筆）

| 模型 | 準確率 | 原始 ECE | 校準後 ECE | 溫度 T（val 擬合） | p50 / p95 延遲（ms） | RSS 峰值（MB） | 棄權率（τ=0.80） | FN 率（τ=0.80） | L2 FN 基準 | 裁決 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `kev-4b` | 0.7847 | 0.0662 | 0.0475 | 1.1461 | 727.1 / 1128.1 | 15749.8 | 0.3280 | 0.0293 | `0.3389` | **`GO`** (`ALL_GATES_PASSED`) |

## 3. 溫度縮放驗證（Val 135 筆擬合，嚴格無 Golden 洩漏）

| 模型 | 擬合 split | Val 筆數 | Val NLL（前 → 後） | Val ECE（前 → 後） | 最佳溫度 T | Golden ECE（前 → 後） |
|---|---|---:|---:|---:|---:|---:|
| `kev-4b` | `val` | 135 | 0.4193 → 0.4161 | 0.0418 → 0.0594 | 1.1461 | 0.0662 → 0.0475 |

**訓練與校準證據索引（相對路徑，均經機密掃描）**：
- 訓練摘要與零丟棄實證：`.scratch/lora/checkpoints/kev-4b-r16/lora_train_summary.json`（`epochs=3`、`best_epoch=3`、`early_stopped=false`；三個 epoch 皆為 `records_seen=265 / requested_records=265`、`truncated_records=0`、`rejected_records=0`、`golden_touched=false`）。
- 訓練端 Val 校準摘要：`.scratch/lora/checkpoints/kev-4b-r16/lora_calibration.json`（`T=1.145855`，`val_nll` 由零微調 `0.8905` → Epoch 1 `0.6929` → Epoch 2 `0.5831` → Epoch 3 `0.4193` → 校準後 `0.4161`）。
- 溫度差異說明：訓練端（`.scratch/lora/checkpoints/kev-4b-r16/lora_calibration.json`）係於 MLX 評估各 epoch 存檔之 `val_predictions.json` 擬合 `T=1.145855`，而本報告 Section 3 之 `T=1.1461` 係獨立重啟 MLX 服務於離線複測階段以 `val`（135 筆）重新推論並擬合所得，兩者相差 `0.0002` 屬浮點推論微小數值差異，且均嚴格無 Golden 洩漏。

## 4. 選擇性棄權曲線（0.75–0.85，嚴格依據校準後 `answer_confidence`）

> 高風險漏判（FN）僅統計未棄權（covered, answer_confidence >= threshold）且將高風險正例誤判放行之樣本：noul 原語為 label=='true' 卻判 'false'；score 原語（AH-05/GAS-09）為高相關度 label in {'2','3'} 卻判低相關 {'0','1'} 導致裁剪漏放；choice 原語為高嚴重度類別（WF-01:complex、WF-15:high_risk_split、AH-06:draft_conflict、AH-04:review-pr/investigate-bug）卻誤判為其他類別。棄權樣本退回 L2 不計為 L1 漏判。

### 4.1 `kev-4b`

| 門檻 τ | 棄權率 | 覆蓋率 | 覆蓋準確率 | 高風險漏判率（FN） | 覆蓋筆數 / 總筆數 |
|---:|---:|---:|---:|---:|---:|
| 0.750 | 0.2777 | 0.7223 | 0.8858 | 0.0335 | 359 / 497 |
| 0.775 | 0.2938 | 0.7062 | 0.8860 | 0.0335 | 351 / 497 |
| 0.800 | 0.3280 | 0.6720 | 0.9072 | 0.0293 | 334 / 497 |
| 0.825 | 0.3602 | 0.6398 | 0.9151 | 0.0209 | 318 / 497 |
| 0.850 | 0.3903 | 0.6097 | 0.9208 | 0.0209 | 303 / 497 |

## 5. 各 L1 節點明細（11 節點，Golden 497 筆）

### 5.1 `kev-4b` 逐節點表現

| 節點 | 原語 | 筆數 | 節點門檻 | 準確率 | 原始 ECE | 校準後 ECE | 節點門檻棄權率 | 節點門檻 FN 率 | p50 / p95（ms） |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `AH-04` | `choice` | 45 | 0.75 | 0.8222 | 0.1181 | 0.0943 | 0.2444 | 0.0000 | 776.8 / 1071.1 |
| `AH-05` | `score` | 48 | 0.75 | 0.4792 | 0.3489 | 0.3133 | 0.2917 | 0.0000 | 844.3 / 1107.2 |
| `AH-06` | `choice` | 48 | 0.85 | 0.9167 | 0.0433 | 0.0506 | 0.1875 | 0.0000 | 897.4 / 1312.0 |
| `AH-07` | `noul` | 44 | 0.80 | 0.9773 | 0.0576 | 0.0630 | 0.0909 | 0.0000 | 1030.9 / 1227.4 |
| `GAS-08` | `noul` | 44 | 0.85 | 0.7955 | 0.0926 | 0.1073 | 0.5227 | 0.0000 | 672.8 / 767.6 |
| `GAS-09` | `score` | 48 | 0.85 | 0.3958 | 0.1598 | 0.1333 | 0.9583 | 0.0000 | 800.1 / 873.4 |
| `WF-01` | `choice` | 44 | 0.85 | 0.9318 | 0.1016 | 0.0865 | 0.2727 | 0.0000 | 640.2 / 836.7 |
| `WF-03` | `noul` | 44 | 0.85 | 0.8636 | 0.1085 | 0.1101 | 0.1364 | 0.1000 | 673.6 / 824.9 |
| `WF-08` | `noul` | 44 | 0.85 | 0.8636 | 0.1107 | 0.1027 | 0.1364 | 0.0714 | 699.7 / 808.6 |
| `WF-12` | `noul` | 44 | 0.85 | 0.9318 | 0.0560 | 0.0876 | 0.3182 | 0.0000 | 618.2 / 755.8 |
| `WF-15` | `choice` | 44 | 0.85 | 0.7045 | 0.1320 | 0.1115 | 0.7500 | 0.0000 | 710.0 / 959.8 |

**Score 原語分離查核（`score` vs `answer_confidence`）**：
- `AH-05`: `mean_score=2.077646`, `mean_answer_confidence=0.789627`, `score_mae=0.641321`, `separation_verified=True`
- `GAS-09`: `mean_score=1.53039`, `mean_answer_confidence=0.510977`, `score_mae=0.859827`, `separation_verified=True`

## 7. 假設揭露與量測限制（A3 / A4 / 統一記憶體 / 原語分離）

- **假設 A3（規則推導標籤與 draft 狀態鎖）**：假設 A3 揭露：本資料集（val 135 筆、golden 497 筆）之標籤係由確定性規則推導產生，不等同人工標註，ECE 外部效度仍須後續人工抽樣複核；且 ai-harness 全庫 43 條 ruling（m08: 29、m09: 14）目前皆為 draft（approved = 0），.harness-last-pull 為 2026-12-10（possibly stale），gas_docs_path 為 SOURCE_UNAVAILABLE，所有樣本均保留 status='draft' 與「可能衝突，待核准」標註。
- **假設 A4（L2 偽陰性基準）**：假設 A4 實測基準：已載入並通過契約 3 驗證之實測 L2 基準報告（reports/l2-baseline-benchmark.json，executor=claude，n=497，input_sha256=1367861e4363...，secret_scan_passed=true），l2_baseline_fn_rate=0.3389121338912134。
- **記憶體量測限制**：量測對象為本機推論子程序樹之常駐記憶體峰值 RSS（MB），透過 macOS `ps -o rss=` 以 100ms 週期輪詢整個程序樹加總並取峰值，輔以 `resource.getrusage(RUSAGE_CHILDREN)` 作為對照。限制說明：在 Apple Silicon 統一記憶體（Unified Memory）架構下，MLX / Metal GPU 配置之 wired/IOSurface 緩衝區不一定完整計入 CPU process RSS，因此本數值屬保守下界參考，不等同系統層 Metal 實體記憶體總占用。
- **Score / Answer Confidence 分離契約**：Score 與 Answer Confidence 嚴格分離（[C-SCORE-CONFIDENCE]）：針對 score 原語節點（AH-05、GAS-09），score 僅表示相關度／量表期望分數（sum(i * p_i)），而 ECE 校準與選擇性棄權曲線一律僅以 answer_confidence（max(p)）為依據，絕不混用或合併。
