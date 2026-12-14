# kev-harness

`kev-harness` 是針對本地 System 1 輕量推論模型（`jaredpalmer/kev` 0.8B / 4B MLX 與對照組 `@receptron/laya` `laya-multilingual` 322M ONNX）建立的**離線評測、校準驗證、條件式 LoRA 微調複測、Shadow Mode 旁路觀測與整合技術規格基線**。

## 1. 專案目的與非目標

### 專案目的
- 建立可重現的純離線 3 模型推論與冒煙測試管線（`Choice` / `Score` / `Noul` 三原語），驗證 `score`（相關度／量表期望分數）與 `answer_confidence`（棄權依據）嚴格分離（`[C-SCORE-CONFIDENCE]`），以及 `kev` 混合 Gated DeltaNet 架構之單題一列獨立請求隔離。
- 以嚴格隔離的 `train`（265 筆，僅供條件式 LoRA 訓練）、`val`（135 筆，僅供早停與溫度縮放擬合）與凍結 `golden`（497 筆，11 個 L1 節點）執行 Phase 1 零微調 ECE 基準、Phase 2 實測 L2 基準（A4）、條件式 `kev-4b` LoRA rank 16 實訓與離線複測裁決，以及 A3 人工抽核表與 43 條 draft ruling 審核包產出。
- 產出兩份可施工技術規格書（`docs/workflow-rag-integration-spec.md`、`docs/gas-review-pr-kev-spec.md`），並於 `GO` 裁決達成後提供 `shadow_only: true` 旁路核心（`src/kevh/shadow/`）與條件式 `review-pr.md` 接線，全程以自動化腳本核對引用與唯讀邊界。

### 明確非目標（保護邊界）
- **嚴格唯讀邊界與條件式白名單**：
  - 3 個外部專案（`workflow`、`rag-harness`、`external/gas-modules-private`）**全程零修改**，由 `scripts/check_readonly.sh` 於施工前後與每次驗證前後執行 SHA-256 與 Git 狀態比對。
  - `external/ai-harness` 在 M5 正式通過 `GO` 裁決前同樣嚴格唯讀；僅於 M5 通過 `GO` 裁決（`ALL_GATES_PASSED` 且 `l2_baseline_fn_rate` 非 `null`）後，經唯讀比對白名單模式（`--allow external/ai-harness/skills/review-pr.md`）放行單檔 `skills/review-pr.md` 附加 `shadow_only: true` 旁路接線（維持 `enables_l1_traffic: false`、`decision_applied: false`、`finding_c_permitted: false`）。`ai-harness` 內其餘檔案（包含所有 43 條 `draft` ruling）一律維持零修改。
- **不啟用任何線上 L1 流量**：無論 Phase 1 或 Phase 2 Shadow Mode，皆強制鎖定 `enables_l1_traffic: false`、`shadow_only: true`、`decision_applied: false`，不介入正式審查裁決。
- **L0 21 節點與 L2 2 節點紅線隔離**：`config/nodes.json` 登錄的 21 個 L0 確定性節點與 2 個 L2 深度推理節點（`WF-09`、`AH-10`）嚴禁下放至 Kev/Laya 或進入 Shadow Mode；`src/kevh/redline.py` 之 `assert_l1(node_id)` 會在所有 L1 資料流、評測與 Shadow 入口強制攔截並拋出 `RedlineViolation`。
- **嚴格資料隔離與不放寬門檻**：`config/thresholds.json` 全程零修改（`ece_max = 0.05`、`abstain_rate_max = 0.35`、`abstain_threshold_range = [0.75, 0.85]`）。Phase 1 僅透過 `scripts/lora_trigger.py` 做唯讀判定（`training_executed = false`）；Phase 2 條件式 LoRA 微調僅使用 `data/lora/train.jsonl` 與 `data/lora/val.jsonl`，嚴禁 `data/golden/all.jsonl` 參與訓練梯度、早停或溫度縮放。
- **draft ruling 硬鎖（`finding_c_permitted: false`）**：43 條 `ai-harness` ruling 目前全數維持 `status: "draft"`（`approved = 0`），絕不代為核准，且嚴禁對 draft ruling 輸出 Finding `C`（僅可標註「可能衝突，待核准」）。
- **零外部閘門套件依賴**：僅吸收早期閘門設計模式（`ALLOW / ASK / BLOCK` 三態政策與預算帳本），不引入未授權或外部網路閘門套件。

---

## 2. 安裝順序（僅限首次建置聯網，推論與訓練全程離線）

> **重要警告**：**切勿執行 `pip install kev`**！PyPI 上的 `kev` 為無關的舊版套件。必須依下列順序從指定來源與鎖定版本安裝。

1. **建立 Python 3.13 本機虛擬環境與開發依賴**（於專案根目錄執行）：
   ```bash
   uv venv --python python3.13 .venv
   uv sync --extra dev
   ```
   本機測試統一使用 `.venv/bin/pytest`（或 `uv run pytest`），不依賴全域 `pytest`。
2. **安裝 `jaredpalmer/kev` 與預熱本機 Hugging Face 快取**（固定 commit 與模型 revision）：
   ```bash
   bash scripts/install_kev.sh
   ```
   此腳本會將 `jaredpalmer/kev` 原始碼 clone 至 `vendor/kev`（或透過 `KEVH_VENDOR_DIR` 覆寫）、以 `uv sync --extra serve` 安裝相依套件，並下載 `kev-0.8b` 與 `kev-4b`（含 `Qwen/Qwen3.5-4B-Base` 骨幹權重）至本機快取以供離線載入。
3. **安裝 `@receptron/laya` 與 `laya-multilingual` ONNX 權重包**：
   ```bash
   bash scripts/install_laya.sh
   ```
   此腳本會透過 `npm ci` 安裝 `@receptron/laya` 至 `node_modules`，並下載 `laya-multilingual` ONNX bundle 至 `.models/laya-multilingual`（或透過 `KEVH_MODELS_DIR` 覆寫），接著立即以 `HF_HUB_OFFLINE=1` 驗證本機載入並更新 `reports/install-manifest.json`。

---

## 3. 離線推論、訓練與網路稽核說明

除首次建置（`scripts/install_kev.sh`、`scripts/install_laya.sh`）以及經使用者明確授權、輸入預先通過 `secret_scan.py` 之 A4 實測 L2 基準（`scripts/run_l2_baseline.py`）外，其餘所有推論、LoRA 微調與驗證腳本皆在嚴格離線條件下運作：
- **環境變數封鎖**：LoRA 訓練與推論複測強制設定 `HF_HUB_OFFLINE=1` 與 `TRANSFORMERS_OFFLINE=1`，禁止任何遠端模型或設定下載。
- **macOS `sandbox-exec`（Seatbelt）沙盒隔離**：
  - `kev-0.8b` 與 `kev-4b` 採用 `loopback_only` profile（`sandbox_loopback_kev = true`），阻斷一切對外網路，僅允許 `localhost` 迴環綁定與連線以供 `/v1/systemone` 本機通訊。
  - `laya-multilingual` 採用 `strict_deny_network` profile（`sandbox_strict_laya = true`），完全禁止所有網路權限。
- **`lsof` Fail-Closed 實時稽核**：`scripts/smoke_test.sh` 與 `scripts/run_benchmark.py` 會在服務啟動與推論前後透過 `lsof -w -nP -a -p <pids> -i` 檢查整棵子程序樹之 IP socket；只要出現任何非 `127.0.0.1` / `::1` / `localhost` 連線、或 `lsof` 異常退出，即以 fail-closed 原則立即終止並判定失敗。
- **離線實證紀錄**：
  - Phase 1 三模型基準（`reports/phase1-ece-benchmark.md`）：`mode = sandbox_exec_and_lsof_audit`，通過 `6` 次 `lsof` 稽核、`outbound_sockets_detected = 0`。
  - Phase 2 `kev-4b` LoRA 單模型複測（`reports/phase1-lora-benchmark.md`）：`mode = sandbox_exec_and_lsof_audit`，通過 `2` 次 `lsof` 稽核、`outbound_sockets_detected = 0`。

---

## 4. 完整驗收指令與退出碼契約

### 統一退出碼規範
所有檢查腳本遵循一致契約：
- `0`：驗證全數通過（`lora_trigger.py` 代表完成唯讀裁決評估）。
- `1`：檢查失敗、比對發現差異，或 `run_all.sh` 使用了 `--skip-smoke`。
- `2`：CLI 用法錯誤、缺少必要檔案或設定格式不合法。

### 一鍵全套驗收（主入口）
```bash
bash scripts/run_all.sh --baseline ../workflow-records/kev-harness-p1/ro-baseline-pre-m1-v3.json
```
`scripts/run_all.sh` 會嚴格依序執行以下 **12 個步驟**（即使前面步驟失敗，仍會跑完後續檢查與兩次唯讀比對，並在結尾列印完整通過／失敗／略過清單）：
1. `readonly_snapshot`：建立本次執行起點快照 `.scratch/ro-run-start.json`（絕不覆寫 `--baseline`）。
2. `pytest`：執行 `.venv/bin/pytest tests -q`（涵蓋全部 Phase 1 與 Phase 2 測試）。
3. `smoke_test`：執行 `bash scripts/smoke_test.sh`（於 worktree 若本機無 `vendor/kev`、`.models/laya-multilingual`、`node_modules`，會自動對 `../kev-harness/...` 做環境變數 fallback）。
4. `verify_benchmark_phase1`：執行 `python3 scripts/verify_benchmark.py reports/phase1-ece-benchmark.json`。
5. `verify_l2_baseline`：執行 `python3 scripts/verify_l2_baseline.py reports/l2-baseline-benchmark.json`。
6. `verify_benchmark_lora`：執行 `python3 scripts/verify_benchmark.py reports/phase1-lora-benchmark.json --l2-baseline reports/l2-baseline-benchmark.json`。
7. `verify_ruling_audit_pack`：執行 `python3 scripts/verify_ruling_audit_pack.py reports/ruling-audit-pack.json`。
8. `verify_spec_workflow_rag`：執行 `python3 scripts/verify_specs.py --spec workflow-rag`。
9. `verify_spec_gas_review_pr`：執行 `python3 scripts/verify_specs.py --spec gas-review-pr`。
10. `secret_scan`：驗證 `config/secret_url_allowlist.json` 存在，並以該嚴格限縮之靜態 6 鍵 URL 白名單掃描全倉儲（排除 `vendor,.models,node_modules,.scratch,.venv,.agent,.remember`）。
11. `readonly_compare_baseline`（**嚴格 fail-closed `GO`/`NO-GO` 分流**）：
    - 僅當 Step 6（`verify_benchmark_lora`）退出碼為 `0`，**且**解析 `reports/phase1-lora-benchmark.json` 確認為 JSON 物件、`verdict == "GO"`、`verdict_reason == "ALL_GATES_PASSED"` 且 `l2_baseline_fn_rate` 為有效非 bool 數值（非 `null`）時，才啟用白名單比對：`bash scripts/check_readonly.sh compare <baseline> --allow external/ai-harness/skills/review-pr.md`。
    - 其餘一切情況（`NO-GO`、`TRIGGER_LORA`、缺檔、格式錯誤、`l2_baseline_fn_rate` 為 `null` 或 Step 6 失敗），一律 fail-closed 退回 4 專案全唯讀嚴格比對（不傳 `--allow`）。
12. `readonly_compare_run_start`：一律執行嚴格比對 `bash scripts/check_readonly.sh compare .scratch/ro-run-start.json`（絕不加 `--allow`，確保 `run_all.sh` 執行期間零修改任何外部檔案）。

> **開發專用旗標 `--skip-smoke`**：僅供開發除錯時暫時略過 3 模型冒煙測試（`bash scripts/run_all.sh --skip-smoke`）。使用時會輸出明確的「略過（SKIP）」警告，且**最終強制回傳退出碼 `1`**，絕不可當成完整驗收通過。

### 各項獨立檢查與 Phase 2 工具指令
| 用途 | 指令 | 說明 |
|---|---|---|
| 單元與整合測試 | `.venv/bin/pytest tests -q` | 執行全部 Phase 1 + Phase 2 自動化測試套件（含紅線、資料集、ECE、L2、LoRA、抽核、Ruling、Shadow、規格、唯讀與 `run_all.sh` 測試） |
| 3 模型離線冒煙測試 | `bash scripts/smoke_test.sh` | 驗證 `kev-0.8b`、`kev-4b`、`laya-multilingual` 三原語與離線網路稽核 |
| Phase 1 基準報告核對 | `.venv/bin/python scripts/verify_benchmark.py reports/phase1-ece-benchmark.json` | 驗證 Phase 1 三模型報告結構、溫度縮放、棄權曲線、原語分離與裁決一致性 |
| Phase 2 L2 基準報告核對 | `.venv/bin/python scripts/verify_l2_baseline.py reports/l2-baseline-benchmark.json` | 驗證 A4 實測 L2 報告 schema（497 筆、11 節點）並重算 `l2_baseline_fn_rate` |
| Phase 2 LoRA 基準報告核對 | `.venv/bin/python scripts/verify_benchmark.py reports/phase1-lora-benchmark.json --l2-baseline reports/l2-baseline-benchmark.json` | 驗證單模型 `kev-4b` LoRA 複測報告、與 L2 報告逐位一致性、`GO`/`NO-GO` 裁決與離線稽核 |
| 43 條 Draft Ruling 審核包核對 | `.venv/bin/python scripts/verify_ruling_audit_pack.py reports/ruling-audit-pack.json` | 驗證 43 條 ruling（`m08`: 29、`m09`: 14）`draft` 隔離鎖、來源 SHA-256、揭露欄位與機密掃描 |
| A3 人工抽核表生成 | `.venv/bin/python scripts/build_human_audit_sheet.py --output reports/human-audit-sheet.csv` | 由凍結 `data/golden/all.jsonl` 產出跨 11 節點分層抽核 CSV（預設 66 筆） |
| A3 人工覆核結果匯入 | `.venv/bin/python scripts/import_human_audit.py reports/human-audit-sheet.csv --json` | 檢核人工填寫之覆核表、驗證標籤集合並計算一致率與 Cohen's κ |
| 條件式 LoRA 觸發判定 | `.venv/bin/python scripts/lora_trigger.py reports/phase1-ece-benchmark.json` | 唯讀評估是否觸發 LoRA（不執行訓練） |
| 規格書引用核對 | `.venv/bin/python scripts/verify_specs.py --spec workflow-rag`<br>`.venv/bin/python scripts/verify_specs.py --spec gas-review-pr` | 驗證規格書引用之檔案路徑、行號、規則 ID 與紅線邊界 |
| 機密／URL／絕對路徑掃描 | `.venv/bin/python scripts/secret_scan.py --root . --exclude "vendor,.models,node_modules,.scratch,.venv,.agent,.remember" --url-allowlist config/secret_url_allowlist.json` | 掃描 Token、PII、未允許 URL、絕對路徑與 `SEC005` 禁用詞 |
| 唯讀專案比對（嚴格 4 專案） | `bash scripts/check_readonly.sh compare ../workflow-records/kev-harness-p1/ro-baseline-pre-m1-v3.json` | 確認四個外部專案毫無變更（`NO-GO` 模式） |
| 唯讀專案比對（`GO` 白名單） | `bash scripts/check_readonly.sh compare ../workflow-records/kev-harness-p1/ro-baseline-pre-m1-v3.json --allow external/ai-harness/skills/review-pr.md` | 確認 3 個外部專案與 `ai-harness` 其餘檔案零修改，僅放行 `skills/review-pr.md`（`GO` 模式） |

---

## 5. Phase 1 ECE 實測結果摘要與解讀（零微調基線）

依據 `reports/phase1-ece-benchmark.md`（於 `MacBookPro18,2`、Apple M1 Max 64.0 GB、macOS 27.2.1 離線實測，基準門檻取自 `config/thresholds.json`：`ece_max = 0.05`、`abstain_rate_max = 0.35`、`abstain_threshold_range = [0.75, 0.85]`）：

| 模型 | 準確率（Golden 497 筆） | 原始 ECE | 校準後 ECE | 溫度 `T`（Val 135 筆） | 棄權率（`τ=0.80`） | 高風險 FN 率（`τ=0.80`） | 單模型裁決 |
|---|---:|---:|---:|---:|---:|---:|---|
| `kev-4b` | 0.5634 | 0.0612 | **0.0537** | 0.9946 | 0.8712 | 0.0084 | `TRIGGER_LORA` (`ECE_EXCEEDED`) |
| `laya-multilingual` | 0.4024 | 0.3531 | **0.0613** | 10.0000 | 1.0000 | 0.0000 | `TRIGGER_LORA` (`ECE_EXCEEDED`) |
| `kev-0.8b` | 0.4266 | 0.1289 | **0.0813** | 1.8822 | 1.0000 | 0.0000 | `TRIGGER_LORA` (`ECE_EXCEEDED`) |

- **Phase 1 頂層裁決**：**`TRIGGER_LORA`**（原因：`ALL_MODELS_EXCEED_ECE`），`enables_l1_traffic = false`，`training_executed = false`。
- **結果解讀**：零微調階段三個候選模型在 `golden`（497 筆）上校準後 ECE 皆高於 `0.05` 且棄權率高於 `0.35`，依門檻誠實原則觸發 Phase 2 條件式 LoRA 實訓（優先針對 `kev-4b`）。

---

## 6. Phase 2 實測結果與裁決摘要

### 6.1 A4 實測 L2 基準（`reports/l2-baseline-benchmark.json`）
在先完成 `secret_scan.py` 前置檢核（`secret_scan_passed = true`、`secret_scan_findings_count = 0`）後，針對凍結 `data/golden/all.jsonl` 497 筆樣本執行本機非互動 L2 基準評測：
- **執行器與樣本數**：`executor = claude`、`n = 497`、`parse_failures = 0`（零解析失敗）。
- **整體表現**：`overall_accuracy = 0.6137`（`305 / 497`）。
- **實測高風險漏判基準**：`l2_baseline_fn_rate = 0.3389`（`81 / 239`），正式取代 Phase 1 的 `null` 佔位值，供 Phase 2 條件式 LoRA 複測作為硬性門檻比對依據。

### 6.2 條件式 `kev-4b` LoRA rank 16 實訓與 MLX 離線複測（`reports/phase1-lora-benchmark.json`）
依 `docs/gas-review-pr-kev-spec.md` 與 LoRA 訓練契約，以 `Qwen/Qwen3.5-4B-Base`（固定 revision）與 rank 16 在 `data/lora/train.jsonl`（265 筆，零丟棄 `truncated_records=0`）訓練、`data/lora/val.jsonl`（135 筆）早停與溫度縮放（`T = 1.1461`），嚴格確保 `data/golden/all.jsonl` 全程凍結（`golden_touched = false`），再於離線 MLX 服務複測：

| 指標 | 實測值（`kev-4b` LoRA r16） | 門檻契約（`config/thresholds.json` + A4） | 達標狀態 |
|---|---:|---|---|
| 整體準確率（Golden 497 筆） | **0.7847** | 參考指標（相對零微調 `0.5634` 提升 `+0.2213`） | — |
| 覆蓋準確率（`τ = 0.80`） | **0.9072**（`334 / 497` 覆蓋） | 參考指標 | — |
| 校準後 ECE（`ece_calibrated`） | **0.0475** | `<= 0.05` | PASS |
| 棄權率（`abstain_rate` @ `τ = 0.80`） | **0.3280**（`163 / 497`） | `<= 0.35`（`τ ∈ [0.75, 0.85]`） | PASS |
| 高風險漏判率（`fn_rate` @ `τ = 0.80`） | **0.0293**（`7 / 239`） | `<= l2_baseline_fn_rate`（`0.3389`） | PASS |
| 離線與網路稽核 | `sandbox_exec_and_lsof_audit` | `lsof_checks_passed = 2`、`outbound_sockets_detected = 0` | PASS |

- **Phase 2 頂層裁決**：**`GO`**（`verdict_reason = ALL_GATES_PASSED`），三項門檻同時達標，且 `enables_l1_traffic` 仍維持 **`false`**（僅開放 `shadow_only: true` 旁路觀測，不啟用正式 L1 決策流量）。

### 6.3 A3 人工抽核工具（`reports/human-audit-sheet.csv`）
- 透過 `scripts/build_human_audit_sheet.py` 自凍結 `data/golden/all.jsonl` 產出 **66 筆**跨全部 11 個 L1 節點之分層抽核表 `reports/human-audit-sheet.csv`（每節點 6 筆、優先涵蓋高風險與邊界案例，並通過機密掃描）。
- 人工審閱完成後，可透過 `scripts/import_human_audit.py reports/human-audit-sheet.csv --require-complete --json` 驗證標籤合法性並計算逐節點／整體一致率與 Cohen's κ，作為後續正式放量前之 A3 外部效度證據。

### 6.4 43 條 Draft Ruling 審核包（`reports/ruling-audit-pack.{json,md}`）
- 由 `scripts/build_ruling_audit_pack.py` 唯讀萃取並產出完整人工審核包（`reports/ruling-audit-pack.json` 與 `reports/ruling-audit-pack.md`），並由 `scripts/verify_ruling_audit_pack.py` 驗證：
  - 涵蓋全部 **43 條** ruling（`m08`: **29** 條、`m09`: **14** 條）。
  - 狀態統計：**`approved = 0`**、**`draft = 43`**；來源狀態揭露 `.harness-last-pull: 2026-12-10`（`possibly stale`）、`gas_docs_path: SOURCE_UNAVAILABLE`。
  - 強制鎖定 **`finding_c_permitted: false`**，每條均標註「可能衝突，待核准」與審核清單，**僅供 Uria 人工審核升級使用**，本專案與 AI 絕不代為改為 `approved`，亦絕不允許對 draft ruling 輸出 Finding `C`。

### 6.5 Phase 2 Shadow Mode 旁路核心、`review-pr.md` 接線與 5 分鐘回滾
- **旁路核心（`src/kevh/shadow/`）**：實作 `gate.py`、`runner.py`、`logger.py`、`detector.py`、`rollback.py`，固定輸出 `shadow_only: true`、`enables_l1_traffic: false`、`decision_applied: false`，僅放行 6 個審查相關 L1 節點（`AH-04..07`、`GAS-08..09`）；所有 21 個 L0 節點與 `WF-09`、`AH-10` 一律先由 `redline.assert_l1()` 攔截並拋出 `RedlineViolation`。Shadow 日誌寫入 `.scratch/shadow-logs/*.jsonl` 前均經 `secrets.sanitize_text` / `scan_text` 過濾。
- **`review-pr.md` 條件式接線**：因 M5 正式達成 `GO (ALL_GATES_PASSED)`，依規格於 `external/ai-harness/skills/review-pr.md` 附加 `shadow_only: true` 旁路段落（`enables_l1_traffic: false`、`decision_applied: false`、`finding_c_permitted: false`），不改變既有 L0/L2 審查結論。
- **5 分鐘即時回滾指令**（環境變數立即生效，免改程式碼與免重訓）：
  ```bash
  # 全域一鍵關閉 L1 Shadow 旁路，立即退回純 L2 流程
  export KEVH_L1_ENABLED=0

  # 單節點即時退回 L2（以 AH-06 為例，亦適用 AH-04..07、GAS-08..09）
  export KEVH_NODE_AH_06_MODE=l2_only
  ```

---

## 7. 兩份可施工規格書導覽

1. **`docs/workflow-rag-integration-spec.md`**（Workflow × RAG-Harness L1 整合技術規格書）
   - 定義 `workflow` 調度層與 `rag-harness`（`SCHEMA_VERSION = 1`、`rag_query` / `rag_verify`）之間的外層 sidecar L1 整合架構。
   - 涵蓋三態政策（`ALLOW / ASK / BLOCK`）與預算帳本對應、前後置 L0 確定性護欄、`AH-05` 長脈絡裁剪管線、Phase 2 Shadow Mode 旁路觀測設計與 5 分鐘回滾程序。
   - 驗證指令：`.venv/bin/python scripts/verify_specs.py --spec workflow-rag`。

2. **`docs/gas-review-pr-kev-spec.md`**（GAS Review-PR × Kev L1 整合與資料整備技術規格書）
   - 盤點 `ai-harness` 與 `gas-modules-private` 之資料萃取地圖（含 `m08` 表格與 `m09` `### <ID>` 雙格式術語表、以及強制留駐 L2 `AH-10` 之 `F73`/`F88` 跨版部分取代契約）。
   - 規範 `draft` 隔離鎖（嚴禁輸出 Finding `C` 阻斷）、資料匯入與增量更新流程、條件式 LoRA 微調準則，以及融入 `review-pr.md` 六步審查流程之 `AH-04..07`、`GAS-08..09` 預篩與棄權退回 L2 機制。
   - 驗證指令：`.venv/bin/python scripts/verify_specs.py --spec gas-review-pr`。

---

## 8. 未驗證項目與誠實揭露

1. **假設 A4（已實測補齊）**：
   - Phase 1 原先缺乏實測 L2 FN 基準（`l2_baseline_fn_rate = null`）；Phase 2 已透過 `reports/l2-baseline-benchmark.json`（`executor = claude`、`n = 497`、`parse_failures = 0`、`l2_baseline_fn_rate = 0.3389` / `81/239`）完成實測取代，不再使用參數化假設值。
2. **假設 A3（仍待人工覆核完成）**：
   - 資料集（`train` 265 筆、`val` 135 筆、`golden` 497 筆）標籤係由確定性規則推導產生，**不等同人工標註**。雖已備妥 66 筆分層抽核表（`reports/human-audit-sheet.csv`）與一致率／Cohen's κ 匯入檢核工具（`scripts/import_human_audit.py`），但實際人工覆核尚未完成；在人工抽核驗證外部效度前，不得將 `GO` 結果直接擴大為正式線上決策流量。
3. **`ai-harness` 知識庫現況（43 條仍全為 `draft`、可能過期、缺源）**：
   - `ai-harness` 全庫 43 條 ruling（`m08`: 29 條、`m09`: 14 條）目前仍為 **`draft = 43`、`approved = 0`**，且 **`finding_c_permitted = false`**。
   - `.harness-last-pull` 為 **`2026-12-10`**（`possibly stale`），且 `gas_docs_path` 為 **`SOURCE_UNAVAILABLE`**。
   - 所有相關樣本、審核包與 Shadow 輸出均強制保留 `status: "draft"` 與「可能衝突，待核准」標註，嚴禁視為已核准規則輸出 Finding `C`。
4. **流量隔離狀態（`enables_l1_traffic = false`）**：
   - 即使 Phase 2 `kev-4b` LoRA 複測達成 `GO (ALL_GATES_PASSED)`，`enables_l1_traffic` 仍強制維持 **`false`**；`review-pr.md` 僅接入 `shadow_only: true`、`decision_applied: false` 旁路觀測，不改動任何正式審查裁決。
5. **RSS 與 Apple Silicon Metal 統一記憶體量測限制**：
   - 記憶體量測採 `ps -o rss=` 以 100ms 週期輪詢整個推論子程序樹常駐記憶體峰值（輔以 `resource.getrusage(RUSAGE_CHILDREN)` 對照）。
   - 在 Apple Silicon 統一記憶體（Unified Memory）架構下，MLX / Metal GPU 配置的 wired / IOSurface 緩衝區不一定完整計入 CPU process RSS，故實測峰值（Phase 1：`kev-4b` 13917.9 MB、`kev-0.8b` 3053.2 MB、`laya-multilingual` 1194.8 MB；Phase 2 LoRA：`kev-4b` 15749.8 MB）屬**保守下界參考**，不等同系統層 Metal 實體記憶體總占用。
6. **`run_all.sh` 機密掃描 URL 白名單範圍說明**：
   - 執行 `scripts/run_all.sh` 的 `secret_scan` 步驟時，會先確認 `config/secret_url_allowlist.json` 存在，再以 `--url-allowlist` 傳入該靜態檔案級 URL 白名單。
   - `config/secret_url_allowlist.json` 共涵蓋 **6 個鍵**：M2 既有的 5 個必要檔案（`package-lock.json`、`scripts/health_check.sh`、`scripts/install_kev.sh`、`scripts/install_laya.sh`、`src/kevh/clients/kev_client.py`）各自明確列舉的合法公開／loopback URL 前綴，以及該白名單自身 `config/secret_url_allowlist.json`（彙整上述 5 檔共 7 個 URL 前綴）。`scripts/run_all.sh` 本身零 URL，不需也不應列入白名單。
   - 此白名單**絕不使用 `"*"` 全域通配**，亦**絕不放行 `docs/`、`data/`、`reports/`、`tests/`** 或其他任何未列舉之檔案；任何檔案內若出現未授權 URL、機密、PII 或本機使用者家目錄絕對路徑，仍會被 `secret_scan.py` 立即攔截。
