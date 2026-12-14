# kev-harness

針對本地輕量推論模型（Kev / Laya）建立的離線評測、校準、LoRA 複測與 Shadow Mode 旁路工具。

狀態：維護中

## 畫面

![kev-harness 系統架構圖：由左至右為資料隔離、L0/L2 紅線守門與純離線三模型沙盒、Phase 1/2 評測與 LoRA 複測裁決、Shadow Mode 旁路與 5 分鐘回滾，底部為 12 步驟一鍵驗收與外部唯讀邊界](docs/architecture.png)

整個流程在嚴格資料隔離與 `sandbox-exec`／`lsof` 零外聯沙盒下完成離線評測與 LoRA 複測，通過 `GO` 門檻後僅開放 `shadow_only: true` 旁路觀測並支援環境變數即時回滾。

## 功能

- [x] 執行純離線 3 模型推論與冒煙測試（`kev-0.8b`、`kev-4b` MLX 與 `laya-multilingual` 322M ONNX），支援 `Choice` / `Score` / `Noul` 三原語並嚴格分離 `score` 與 `answer_confidence`（`[C-SCORE-CONFIDENCE]`）
- [x] 隔離 `train`（265 筆）、`val`（135 筆）與凍結 `golden`（497 筆、11 個 L1 節點）資料集，執行 Phase 1 零微調 ECE 基準、Phase 2 A4 實測 L2 基準與條件式 `kev-4b` LoRA rank 16 實訓複測
- [x] 透過 macOS `sandbox-exec`（Seatbelt）與 `lsof` Fail-Closed 實時稽核，確保推論與訓練全程離線（`outbound_sockets_detected = 0`）
- [x] 提供 12 步驟一鍵驗收管線（`scripts/run_all.sh`），整合單元測試、報告核對、規格引用檢查、機密掃描與外部專案唯讀比對
- [x] 產出 43 條 `ai-harness` draft ruling 審核包（`reports/ruling-audit-pack.json` 與 `reports/ruling-audit-pack.md`）與 66 筆分層人工抽核表（`reports/human-audit-sheet.csv`）
- [x] 提供 `shadow_only: true` 旁路核心（`src/kevh/shadow/`）與環境變數 5 分鐘即時回滾機制，強制鎖定 `enables_l1_traffic: false`、`decision_applied: false`
- [x] 產出並自動驗證兩份可施工整合技術規格書（[Workflow × RAG-Harness 整合規格書](docs/workflow-rag-integration-spec.md)、[GAS Review-PR × Kev 整合規格書](docs/gas-review-pr-kev-spec.md)）
- [ ] 完成 66 筆 A3 人工抽核表的實際人工覆核與一致率／Cohen's κ 外部效度驗證（待人工審閱）

### Phase 1 與 Phase 2 實測結果摘要

#### Phase 1 零微調 ECE 基準（`reports/phase1-ece-benchmark.md`）

門檻契約取自 `config/thresholds.json`（`ece_max = 0.05`、`abstain_rate_max = 0.35`、`abstain_threshold_range = [0.75, 0.85]`），於 Apple M1 Max 64.0 GB、macOS 27.2.1 離線實測（`lsof` 通過 6 次、`outbound_sockets_detected = 0`）：

| 模型 | 準確率（Golden 497 筆） | 原始 ECE | 校準後 ECE | 溫度 `T`（Val 135 筆） | 棄權率（`τ=0.80`） | 高風險 FN 率（`τ=0.80`） | 單模型裁決 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `kev-4b` | 0.5634 | 0.0612 | **0.0537** | 0.9946 | 0.8712 | 0.0084 | `TRIGGER_LORA` (`ECE_EXCEEDED`) |
| `laya-multilingual` | 0.4024 | 0.3531 | **0.0613** | 10.0000 | 1.0000 | 0.0000 | `TRIGGER_LORA` (`ECE_EXCEEDED`) |
| `kev-0.8b` | 0.4266 | 0.1289 | **0.0813** | 1.8822 | 1.0000 | 0.0000 | `TRIGGER_LORA` (`ECE_EXCEEDED`) |

Phase 1 頂層裁決為 **`TRIGGER_LORA`**（`ALL_MODELS_EXCEED_ECE`），`enables_l1_traffic = false`、`training_executed = false`。

#### Phase 2 A4 實測 L2 基準與 `kev-4b` LoRA r16 複測

- **A4 實測 L2 基準（`reports/l2-baseline-benchmark.json`）**：通過前置機密掃描後，針對凍結 `data/golden/all.jsonl` 497 筆樣本以 `executor = claude` 執行非互動評測（`parse_failures = 0`），測得 `overall_accuracy = 0.6137`（305 / 497）、`l2_baseline_fn_rate = 0.3389`（81 / 239）。
- **條件式 `kev-4b` LoRA rank 16 實訓與離線複測（`reports/phase1-lora-benchmark.json`）**：以 `Qwen/Qwen3.5-4B-Base` 在 `data/lora/train.jsonl`（265 筆，`truncated_records = 0`）訓練、`data/lora/val.jsonl`（135 筆）早停與溫度縮放（`T = 1.1461`），`golden_touched = false`，離線複測 `lsof` 通過 2 次、`outbound_sockets_detected = 0`：

| 指標 | 實測值（`kev-4b` LoRA r16） | 門檻契約（`config/thresholds.json` + A4） | 達標狀態 |
| --- | ---: | --- | --- |
| 整體準確率（Golden 497 筆） | **0.7847** | 參考指標（相對零微調 `0.5634` 提升 `+0.2213`） | — |
| 覆蓋準確率（`τ = 0.80`） | **0.9072**（334 / 497 覆蓋） | 參考指標 | — |
| 校準後 ECE（`ece_calibrated`） | **0.0475** | `<= 0.05` | PASS |
| 棄權率（`abstain_rate` @ `τ = 0.80`） | **0.3280**（163 / 497） | `<= 0.35`（`τ ∈ [0.75, 0.85]`） | PASS |
| 高風險漏判率（`fn_rate` @ `τ = 0.80`） | **0.0293**（7 / 239） | `<= l2_baseline_fn_rate`（`0.3389`） | PASS |

Phase 2 頂層裁決為 **`GO`**（`verdict_reason = ALL_GATES_PASSED`），但 `enables_l1_traffic` 仍強制鎖定為 `false`，僅開放 `shadow_only: true` 旁路觀測。

### 已知限制與保護邊界

- **唯讀保護邊界**：3 個外部專案（`workflow`、`rag-harness`、`external/gas-modules-private`）全程零修改；`external/ai-harness` 僅於 M5 正式通過 `GO` 裁決後，以白名單模式（`--allow external/ai-harness/skills/review-pr.md`）放行單檔 `shadow_only: true` 接線，其餘檔案一律零修改。
- **L0 / L2 紅線隔離**：`config/nodes.json` 登錄的 21 個 L0 節點與 2 個 L2 深度推理節點（`WF-09`、`AH-10`）嚴禁下放至 Kev/Laya 或進入 Shadow Mode，由 `src/kevh/redline.py` 之 `assert_l1()` 強制攔截並拋出 `RedlineViolation`。
- **A3 人工覆核尚未完成**：資料集標籤由確定性規則推導產生，不等同人工標註；在完成 `reports/human-audit-sheet.csv`（66 筆）的人工覆核前，不得啟用正式線上決策流量。
- **Draft Ruling 硬鎖（`finding_c_permitted: false`）**：`ai-harness` 全庫 43 條 ruling（`m08`: 29、`m09`: 14）目前全數為 `draft`（`approved = 0`），來源 `.harness-last-pull` 為 `2026-12-10`（`possibly stale`）且 `gas_docs_path` 為 `SOURCE_UNAVAILABLE`；嚴禁代為核准或輸出 Finding `C`。
- **統一記憶體量測限制**：Apple Silicon 統一記憶體架構下，CPU process RSS 輪詢（Phase 1：`kev-4b` 13917.9 MB、`kev-0.8b` 3053.2 MB、`laya-multilingual` 1194.8 MB；Phase 2 LoRA：`kev-4b` 15749.8 MB）屬保守下界參考，不等同系統層 Metal 實體記憶體總占用。
- **機密掃描 URL 白名單**：`config/secret_url_allowlist.json` 僅列舉 6 個靜態檔案鍵（5 個既有必要檔案與白名單自身），不使用 `"*"` 通配，亦不放行 `README.md`、`docs/`、`data/`、`reports/`、`tests/`。

## 使用技術

- Python 3（實測環境 3.13，`pyproject.toml` 要求 `>=3.9`）
- Node.js 26（ESM，執行 `@receptron/laya` ONNX 推論）
- `jaredpalmer/kev`（MLX 0、PyTorch 2、Transformers 5、FastAPI 0、Uvicorn 0）
- `@receptron/laya`（ONNX Runtime Node 1）
- pytest（自動化單元與整合測試）
- uv（Python 虛擬環境與相依套件管理）
- npm（Node.js 套件管理，鎖定檔為 `package-lock.json`）

## 安裝與執行

### 環境需求

- macOS（Apple Silicon arm64，用於 MLX 推論與 `sandbox-exec` 網路沙盒隔離）
- Python 3.13（`pyproject.toml` 最低要求 Python 3.9，實測版本 3.13.18）
- Node.js 26（實測版本 v26.14.0）
- `uv`（Python 虛擬環境管理）
- `npm`（與專案 `package-lock.json` 對應）

### 安裝步驟

切勿執行 `pip install kev`（PyPI 上的 `kev` 為無關的舊版套件）。首次建置需聯網下載鎖定版本套件與模型快取，之後推論與訓練全程離線執行。

1. 取得儲存庫並建立 Python 3.13 虛擬環境與開發依賴：

```bash
gh repo clone slam0504/kev-harness
cd kev-harness
uv venv --python python3.13 .venv
uv sync --extra dev
```

2. 安裝鎖定版本的 `jaredpalmer/kev`（至 `vendor/kev`）並預熱 `kev-0.8b` / `kev-4b` 本機 Hugging Face 快取：

```bash
bash scripts/install_kev.sh
```

3. 透過 `npm ci` 安裝 `@receptron/laya` 並下載 `laya-multilingual` ONNX 權重包至 `.models/laya-multilingual`，同時以離線模式驗證載入並更新 `reports/install-manifest.json`：

```bash
bash scripts/install_laya.sh
```

安裝完成後，執行 3 模型離線冒煙測試；看到所有模型通過且 `outbound_sockets_detected = 0` 即表示本機環境建置成功。

### 執行測試

所有檢查腳本遵循統一退出碼契約：`0` 代表全數通過、`1` 代表檢查失敗或使用了 `--skip-smoke`、`2` 代表 CLI 用法錯誤或缺少必要檔案。

執行全部自動化單元與整合測試：

```bash
.venv/bin/pytest tests -q
```

執行 3 模型離線冒煙測試（含 `sandbox-exec` 與 `lsof` 網路稽核）：

```bash
bash scripts/smoke_test.sh
```

執行完整 12 步驟一鍵驗收管線（包含唯讀快照、pytest、冒煙測試、Phase 1 / L2 / LoRA / Ruling 報告核對、兩份規格書引用核對、機密掃描與兩次外部專案唯讀比對）：

```bash
bash scripts/run_all.sh --baseline ../workflow-records/kev-harness-p1/ro-baseline-pre-m1-v3.json
```

開發除錯時可用 `bash scripts/run_all.sh --skip-smoke` 暫時略過 3 模型冒煙測試，但該旗標會強制回傳退出碼 `1`，不可作為完整驗收依據。

各項獨立驗證工具指令：

```bash
.venv/bin/python scripts/verify_benchmark.py reports/phase1-ece-benchmark.json
.venv/bin/python scripts/verify_l2_baseline.py reports/l2-baseline-benchmark.json
.venv/bin/python scripts/verify_benchmark.py reports/phase1-lora-benchmark.json --l2-baseline reports/l2-baseline-benchmark.json
.venv/bin/python scripts/verify_ruling_audit_pack.py reports/ruling-audit-pack.json
.venv/bin/python scripts/verify_specs.py --spec workflow-rag
.venv/bin/python scripts/verify_specs.py --spec gas-review-pr
.venv/bin/python scripts/secret_scan.py --root . --exclude "vendor,.models,node_modules,.scratch,.venv,.agent,.remember" --url-allowlist config/secret_url_allowlist.json
```

A3 人工抽核表生成與覆核匯入指令：

```bash
.venv/bin/python scripts/build_human_audit_sheet.py --output reports/human-audit-sheet.csv
.venv/bin/python scripts/import_human_audit.py reports/human-audit-sheet.csv --require-complete --json
```

### 離線稽核與 5 分鐘回滾

- **離線沙盒**：`kev-0.8b` / `kev-4b` 使用 `loopback_only` profile（僅允許本機 `/v1/systemone` 迴環通訊）；`laya-multilingual` 使用 `strict_deny_network` profile（完全禁止網路）。`scripts/smoke_test.sh` 與 `scripts/run_benchmark.py` 會在推論前後以 `lsof` 掃描子程序樹，偵測到任何非本機連線即 fail-closed 終止。
- **5 分鐘即時回滾**：透過環境變數即時退回純 L2 流程，無需修改程式碼或重新訓練：

```bash
export KEVH_L1_ENABLED=0
export KEVH_NODE_AH_06_MODE=l2_only
```

## 環境變數

本專案不需建立 `.env` 檔，所有環境變數皆為選填或由離線腳本自動設定：

| 名稱 | 必填 | 用途 | 去哪裡拿 |
| --- | --- | --- | --- |
| `KEVH_L1_ENABLED` | 否 | 設為 `0` 時全域一鍵關閉 L1 Shadow 旁路，立即退回純 L2 流程 | 依維運回滾需求自行設定 |
| `KEVH_NODE_<ID>_MODE` | 否 | 設為 `l2_only` 時將單一節點（如 `KEVH_NODE_AH_06_MODE`）即時退回 L2 | 依 `config/nodes.json` 節點 ID 自行設定 |
| `KEVH_VENDOR_DIR` | 否 | 覆寫 `jaredpalmer/kev` 安裝目錄（預設為 `vendor`） | 依本機目錄規劃自行設定 |
| `KEVH_MODELS_DIR` | 否 | 覆寫 `laya-multilingual` ONNX 權重目錄（預設為 `.models`） | 依本機目錄規劃自行設定 |
| `KEVH_HF_HOME` | 否 | 覆寫 Hugging Face 本機快取目錄 `HF_HOME` | 依本機快取路徑自行設定 |
| `HF_HUB_OFFLINE` | 否 | 設為 `1` 禁止 Hugging Face Hub 遠端連線（離線腳本會自動強制設定） | 離線驗證與訓練固定設為 `1` |
| `TRANSFORMERS_OFFLINE` | 否 | 設為 `1` 禁止 Transformers 遠端下載（離線腳本會自動強制設定） | 離線驗證與訓練固定設為 `1` |

## 資料夾結構

```text
config/     節點登錄表（nodes.json）、門檻契約（thresholds.json）、機密掃描規則與 URL 白名單
data/       嚴格隔離的資料集：golden/（凍結 497 筆評測集）與 lora/（train 265 筆、val 135 筆）
docs/       兩份可施工整合技術規格書（Workflow × RAG-Harness、GAS Review-PR × Kev）
reports/    環境安裝清單、Phase 1 / L2 / LoRA 實測報告、66 筆人工抽核表與 43 條 Ruling 審核包
scripts/    安裝、離線冒煙測試、評測、LoRA 訓練、規格與報告核對、機密掃描及 run_all.sh 主入口
src/        kevh Python 套件（audit、bench、clients、dataset、l2、lora、rulings、shadow、redline、secrets）
tests/      Phase 1 與 Phase 2 自動化單元與整合測試套件
```

相關技術規格書：

- [Workflow × RAG-Harness L1 整合技術規格書](docs/workflow-rag-integration-spec.md)
- [GAS Review-PR × Kev L1 整合與資料整備技術規格書](docs/gas-review-pr-kev-spec.md)

## 作者與聯絡

GitHub：`@slam0504`

## 授權

本專案採用 [MIT License](LICENSE) 授權。
