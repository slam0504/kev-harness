# kev-harness

`kev-harness` 是針對本地 System 1 輕量推論模型（`jaredpalmer/kev` 0.8B / 4B MLX 與對照組 `@receptron/laya` `laya-multilingual` 322M ONNX）建立的**離線評測、校準驗證與整合技術規格基線**。

## 1. 專案目的與非目標

### 專案目的
- 建立可重現的純離線 3 模型推論與冒煙測試管線（`Choice` / `Score` / `Noul` 三原語），驗證 `score`（相關度／量表期望分數）與 `answer_confidence`（棄權依據）嚴格分離（`[C-SCORE-CONFIDENCE]`），以及 `kev` 混合 Gated DeltaNet 架構之單題一列獨立請求隔離。
- 以嚴格隔離的 `val`（135 筆，溫度縮放擬合）與 `golden`（497 筆，11 個 L1 節點）執行 Phase 1 ECE 校準、選擇性棄權曲線（`0.75–0.85`）與門檻裁決，並將實證結果寫入 `reports/phase1-ece-benchmark.json` 與 `reports/phase1-ece-benchmark.md`。
- 產出兩份可施工技術規格書（`docs/workflow-rag-integration-spec.md`、`docs/gas-review-pr-kev-spec.md`），並以自動化核對腳本確認所有跨倉庫引用與唯讀守護。

### 明確非目標（保護邊界）
- **絕不修改四個既有唯讀專案**：`workflow`、`rag-harness`、`external/ai-harness`、`external/gas-modules-private` 全程維持唯讀，由 `scripts/check_readonly.sh` 於施工前後與每次驗證前後進行 SHA-256 與 Git 狀態比對。
- **不啟用任何線上 L1 流量**：Phase 1 固定 `enables_l1_traffic = false`，所有模型僅於離線評測與規格基線運作。
- **L0 21 節點與 L2 2 節點紅線隔離**：`config/nodes.json` 登錄的 21 個 L0 確定性節點與 2 個 L2 深度推理節點（`WF-09`、`AH-10`）嚴禁下放至 Kev/Laya；`src/kevh/redline.py` 之 `assert_l1(node_id)` 會在所有 L1 資料流與評測入口強制攔截並拋出 `RedlineViolation`。
- **不執行模型訓練**：Phase 1 僅透過 `scripts/lora_trigger.py` 做條件式 LoRA 觸發唯讀判定（`training_executed = false`），不進行微調訓練。
- **零外部閘門套件依賴**：僅吸收早期閘門設計模式（`ALLOW / ASK / BLOCK` 三態政策與預算帳本），不引入未授權或外部網路閘門套件。

---

## 2. 安裝順序（僅限首次建置聯網，推論全程離線）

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
   此腳本會將 `jaredpalmer/kev` 原始碼 clone 至 `vendor/kev`（或透過 `KEVH_VENDOR_DIR` 覆寫）、以 `uv sync --extra serve` 安裝相依套件，並下載 `kev-0.8b` 與 `kev-4b`（含骨幹權重）至本機快取以供離線載入。
3. **安裝 `@receptron/laya` 與 `laya-multilingual` ONNX 權重包**：
   ```bash
   bash scripts/install_laya.sh
   ```
   此腳本會透過 `npm ci` 安裝 `@receptron/laya` 至 `node_modules`，並下載 `laya-multilingual` ONNX bundle 至 `.models/laya-multilingual`（或透過 `KEVH_MODELS_DIR` 覆寫），接著立即以 `HF_HUB_OFFLINE=1` 驗證本機載入並更新 `reports/install-manifest.json`。

---

## 3. 離線推論與網路稽核說明

除 `scripts/install_kev.sh` 與 `scripts/install_laya.sh` 外，其餘所有執行與測試腳本皆在嚴格離線條件下運作：
- **環境變數封鎖**：推論階段強制設定 `HF_HUB_OFFLINE=1` 與 `TRANSFORMERS_OFFLINE=1`，禁止任何遠端模型或設定下載。
- **macOS `sandbox-exec`（Seatbelt）沙盒隔離**：
  - `kev-0.8b` 與 `kev-4b` 採用 `loopback_only` profile（`sandbox_loopback_kev = true`），阻斷一切對外網路，僅允許 `localhost` 迴環綁定與連線以供 `/v1/systemone` 本機通訊。
  - `laya-multilingual` 採用 `strict_deny_network` profile（`sandbox_strict_laya = true`），完全禁止所有網路權限。
- **`lsof` Fail-Closed 實時稽核**：`scripts/smoke_test.sh` 與 `scripts/run_benchmark.py` 會在服務啟動與推論前後透過 `lsof -w -nP -a -p <pids> -i` 檢查整棵子程序樹之 IP socket；只要出現任何非 `127.0.0.1` / `::1` / `localhost` 連線、或 `lsof` 異常退出，即以 fail-closed 原則立即終止並判定失敗。
- **Phase 1 實證紀錄**：`reports/phase1-ece-benchmark.md` 實測模式為 `sandbox_exec_and_lsof_audit`，共通過 `6` 次 `lsof` 稽核、`outbound_sockets_detected = 0`，證實零對外資料外送。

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
`scripts/run_all.sh` 會嚴格依序執行以下 9 個步驟（即使前面步驟失敗，仍會跑完後續檢查與兩次唯讀比對，並在結尾列印完整通過／失敗／略過清單）：
1. `readonly_snapshot`：建立本次執行起點快照 `.scratch/ro-run-start.json`（絕不覆寫 `--baseline`）。
2. `pytest`：執行 `.venv/bin/pytest tests -q`。
3. `smoke_test`：執行 `bash scripts/smoke_test.sh`（於 worktree 若本機無 `vendor/kev`、`.models/laya-multilingual`、`node_modules`，會自動對 `../kev-harness/...` 做環境變數 fallback）。
4. `verify_benchmark`：執行 `python3 scripts/verify_benchmark.py reports/phase1-ece-benchmark.json`。
5. `verify_spec_workflow_rag`：執行 `python3 scripts/verify_specs.py --spec workflow-rag`。
6. `verify_spec_gas_review_pr`：執行 `python3 scripts/verify_specs.py --spec gas-review-pr`。
7. `secret_scan`：驗證 `config/secret_url_allowlist.json` 存在，並以該嚴格限縮之靜態 6 鍵 URL 白名單掃描全倉儲（排除 `vendor,.models,node_modules,.scratch,.venv,.agent,.remember`）。
8. `readonly_compare_baseline`：比對施工前不可變基準（`--baseline`）。
9. `readonly_compare_run_start`：比對本次執行起點快照 `.scratch/ro-run-start.json`。

> **開發專用旗標 `--skip-smoke`**：僅供開發除錯時暫時略過 3 模型冒煙測試（`bash scripts/run_all.sh --skip-smoke`）。使用時會輸出明確的「略過（SKIP）」警告，且**最終強制回傳退出碼 `1`**，絕不可當成完整驗收通過。

### 各項獨立檢查指令
| 用途 | 指令 | 說明 |
|---|---|---|
| 單元與整合測試 | `.venv/bin/pytest -q` | 執行全部自動化測試套件（含紅線、資料集、ECE、規格、唯讀與整合測試） |
| 3 模型離線冒煙測試 | `bash scripts/smoke_test.sh` | 驗證 `kev-0.8b`、`kev-4b`、`laya-multilingual` 三原語與離線網路稽核 |
| 基準報告一致性核對 | `.venv/bin/python scripts/verify_benchmark.py reports/phase1-ece-benchmark.json` | 驗證報告結構、溫度縮放、棄權曲線、原語分離與裁決一致性 |
| 條件式 LoRA 觸發判定 | `.venv/bin/python scripts/lora_trigger.py reports/phase1-ece-benchmark.json` | 唯讀評估是否觸發 LoRA（不執行訓練） |
| 規格書引用核對 | `.venv/bin/python scripts/verify_specs.py --spec workflow-rag`<br>`.venv/bin/python scripts/verify_specs.py --spec gas-review-pr` | 驗證規格書引用之檔案路徑、行號、規則 ID 與紅線邊界 |
| 機密／URL／絕對路徑掃描 | `.venv/bin/python scripts/secret_scan.py --root . --exclude "vendor,.models,node_modules,.scratch,.venv,.agent,.remember" --url-allowlist config/secret_url_allowlist.json` | 掃描 Token、PII、未允許 URL、絕對路徑與 `SEC005` 禁用詞 |
| 唯讀專案比對 | `bash scripts/check_readonly.sh compare ../workflow-records/kev-harness-p1/ro-baseline-pre-m1-v3.json` | 確認四個既有唯讀專案毫無變更 |

---

## 5. Phase 1 ECE 實測結果摘要與解讀

依據 `reports/phase1-ece-benchmark.md`（於 `MacBookPro18,2`、Apple M1 Max 64.0 GB、macOS 27.2.1 離線實測，基準門檻取自 `config/thresholds.json`：`ece_max = 0.05`、`abstain_rate_max = 0.35`、`abstain_threshold_range = [0.75, 0.85]`）：

| 模型 | 準確率（Golden 497 筆） | 原始 ECE | 校準後 ECE | 溫度 `T`（Val 135 筆） | 棄權率（`τ=0.80`） | 高風險 FN 率（`τ=0.80`） | 單模型裁決 |
|---|---:|---:|---:|---:|---:|---:|---|
| `kev-4b` | 0.5634 | 0.0612 | **0.0537** | 0.9946 | 0.8712 | 0.0084 | `TRIGGER_LORA` (`ECE_EXCEEDED`) |
| `laya-multilingual` | 0.4024 | 0.3531 | **0.0613** | 10.0000 | 1.0000 | 0.0000 | `TRIGGER_LORA` (`ECE_EXCEEDED`) |
| `kev-0.8b` | 0.4266 | 0.1289 | **0.0813** | 1.8822 | 1.0000 | 0.0000 | `TRIGGER_LORA` (`ECE_EXCEEDED`) |

- **頂層裁決**：**`TRIGGER_LORA`**（原因：`ALL_MODELS_EXCEED_ECE`），`enables_l1_traffic = false`，`training_executed = false`。
- **結果解讀**：
  - 經 `val`（135 筆）溫度縮放後，`kev-4b` 的校準 ECE（`0.0537`）最接近門檻 `0.05`，但三個候選模型在 `golden`（497 筆）上皆高於 `0.05`，且於棄權門檻 `0.75–0.85` 區間棄權率皆超過 `0.35`（`kev-0.8b` 與 `laya-multilingual` 為 `1.0000`，`kev-4b` 於 `τ=0.80` 為 `0.8712`）。
  - 依**門檻誠實原則**，本階段絕不放寬門檻或強行上線，而是如實裁決 `TRIGGER_LORA` 並維持 `enables_l1_traffic = false`。
- **後續條件式 LoRA 評估方式**：
  - 應先完成資料集人工抽樣複核與 `ai-harness` 裁示核准狀態收斂後，針對超標模型（優先評估 `kev-4b`）依 `docs/gas-review-pr-kev-spec.md` 之 LoRA 整備流程進行條件式微調實驗，並以同一套離線基準與 `verify_benchmark.py` / `lora_trigger.py` 重新評估。

---

## 6. 兩份可施工規格書導覽

1. **`docs/workflow-rag-integration-spec.md`**（Workflow × RAG-Harness L1 整合技術規格書）
   - 定義 `workflow` 調度層與 `rag-harness`（`SCHEMA_VERSION = 1`、`rag_query` / `rag_verify`）之間的外層 sidecar L1 整合架構。
   - 涵蓋三態政策（`ALLOW / ASK / BLOCK`）與預算帳本對應、前後置 L0 確定性護欄、`AH-05` 長脈絡裁剪管線、Phase 2 Shadow Mode 旁路觀測設計與 5 分鐘回滾程序。
   - 驗證指令：`python3 scripts/verify_specs.py --spec workflow-rag`。

2. **`docs/gas-review-pr-kev-spec.md`**（GAS Review-PR × Kev L1 整合與資料整備技術規格書）
   - 盤點 `ai-harness` 與 `gas-modules-private` 之資料萃取地圖（含 `m08` 表格與 `m09` `### <ID>` 雙格式術語表、以及強制留駐 L2 `AH-10` 之 `F73`/`F88` 跨版部分取代契約）。
   - 規範 `draft` 隔離鎖（嚴禁輸出 Class C 阻斷）、資料匯入與增量更新流程、條件式 LoRA 微調準則，以及融入 `review-pr.md` 六步審查流程之 `AH-04..07`、`GAS-08..09` 預篩與棄權退回 L2 機制。
   - 驗證指令：`python3 scripts/verify_specs.py --spec gas-review-pr`。

---

## 7. 未驗證項目與誠實揭露

1. **假設 A3（規則推導標籤與外部效度）**：
   - 本階段資料集（`val` 135 筆、`golden` 497 筆）之標籤係由確定性規則推導產生，**不等同人工標註**；ECE 與準確率之外部效度仍須後續人工抽樣複核後始可作為上線依據。
2. **假設 A4（缺乏實測 L2 FN 基準，`l2_baseline_fn_rate = null`）**：
   - 經查證 `@spike06/data/baseline.json` 之 `assumptions_status` 為 `UNVERIFIED_PARAMETRIC_MODEL`（屬參數化假設模型，並非本 497 筆黃金集上的實測 L2 偽陰性基準）。
   - 因此報告中 `l2_baseline_fn_rate` 誠實記錄為 `null`；依門檻誠實原則，在缺乏實測 L2 FN 基準前**絕不得裁決 `GO`**。
3. **`ai-harness` 知識庫現況（全數 `draft`、可能過期、缺源）**：
   - `ai-harness` 全庫 43 條 ruling（`m08`: 29 條、`m09`: 14 條）目前為 **`draft = 43`、`approved = 0`**。
   - `.harness-last-pull` 為 **`2026-12-10`**（`possibly stale`），且 `gas_docs_path` 為 **`SOURCE_UNAVAILABLE`**。
   - 所有相關資料樣本與規格均強制保留 `status: "draft"` 與「可能衝突，待核准」標註，嚴禁視為已核准規則輸出 Class C 阻斷。
4. **RSS 與 Apple Silicon Metal 統一記憶體量測限制**：
   - 記憶體量測採 `ps -o rss=` 以 100ms 週期輪詢整個推論子程序樹常駐記憶體峰值（輔以 `resource.getrusage(RUSAGE_CHILDREN)` 對照）。
   - 在 Apple Silicon 統一記憶體（Unified Memory）架構下，MLX / Metal GPU 配置的 wired / IOSurface 緩衝區不一定完整計入 CPU process RSS，故實測峰值（`kev-4b` 13917.9 MB、`kev-0.8b` 3053.2 MB、`laya-multilingual` 1194.8 MB）屬**保守下界參考**，不等同系統層 Metal 實體記憶體總占用。
5. **`run_all.sh` 機密掃描 URL 白名單範圍說明**：
   - 執行 `scripts/run_all.sh` 的 `secret_scan` 步驟時，會先確認 `config/secret_url_allowlist.json` 存在，再以 `--url-allowlist` 傳入該靜態檔案級 URL 白名單。
   - `config/secret_url_allowlist.json` 共涵蓋 **6 個鍵**：M2 既有的 5 個必要檔案（`package-lock.json`、`scripts/health_check.sh`、`scripts/install_kev.sh`、`scripts/install_laya.sh`、`src/kevh/clients/kev_client.py`）各自明確列舉的合法公開／loopback URL 前綴，以及該白名單自身 `config/secret_url_allowlist.json`（彙整上述 5 檔共 7 個 URL 前綴）。`scripts/run_all.sh` 本身零 URL，不需也不應列入白名單。
   - 此白名單**絕不使用 `"*"` 全域通配**，亦**絕不放行 `docs/`、`data/`、`reports/`、`tests/`** 或其他任何未列舉之檔案；任何檔案內若出現未授權 URL、機密、PII 或本機使用者家目錄絕對路徑，仍會被 `secret_scan.py` 立即攔截。
