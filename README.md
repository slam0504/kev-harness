# kev-harness

針對本地輕量推論模型（Kev / Laya）建立的離線評測、校準、LoRA 複測與 Shadow Mode 旁路引擎，對齊 `slam0504/ai-agent-loop` 工作流節點架構並支援公開／私密本地掛載（Local Overlay）。

狀態：維護中

## 系統架構

```mermaid
flowchart LR
  subgraph S1["資料隔離與公開／私密掛載"]
    PUB["公開資料集 data/public/ (WF-*)"]
    OV["本機私密掛載 .private/ (可選)"]
  end

  subgraph S2["紅線守門與純離線沙盒"]
    RL["L0 / L2 紅線守門 (assert_l1)"]
    SB["sandbox-exec + lsof 零外聯沙盒"]
    M["離線推論引擎 (kev-0.8b / kev-4b / laya)"]
    RL --> SB --> M
  end

  subgraph S3["評測、校準與裁決"]
    CAL["ECE 校準 / 棄權門檻 (config/thresholds.json)"]
    GATE["GO / NO-GO 閘門 (不通過即阻斷)"]
    CAL --> GATE
  end

  subgraph S4["Shadow Mode 旁路與回滾"]
    SH["Shadow 旁路 (shadow_only: true / enables_l1_traffic: false)"]
    RB["5 分鐘環境變數回滾 (KEVH_L1_ENABLED=0)"]
    SH --> RB
  end

  PUB --> RL
  OV -. "KEV_HARNESS_PRIVATE_DIR" .-> RL
  M --> CAL
  GATE --> SH
```

整個流程在嚴格資料隔離與 `sandbox-exec`／`lsof` 零外聯沙盒下完成離線評測與 LoRA 複測，通過 `GO` 門檻後僅開放 `shadow_only: true` 旁路觀測並支援環境變數即時回滾。

## 功能

- [x] 執行純離線 3 模型推論與冒煙測試（`kev-0.8b`、`kev-4b` MLX 與 `laya-multilingual` 322M ONNX），支援 `Choice` / `Score` / `Noul` 三原語並嚴格分離 `score` 與 `answer_confidence`（`[C-SCORE-CONFIDENCE]`）
- [x] 提供純公開 `WF-*` 工作流資料集（`data/public/`：5 個 `WF-*` L1 節點 `WF-01`、`WF-03`、`WF-08`、`WF-12`、`WF-15`，包含 golden 220 筆、train 120 筆、val 60 筆），並支援動態掛載 `.private/` 本機私密資料集與報告
- [x] 透過 macOS `sandbox-exec`（Seatbelt）與 `lsof` Fail-Closed 實時稽核，確保推論與訓練全程離線（`outbound_sockets_detected = 0`）
- [x] 提供一鍵驗收管線（`scripts/run_all.sh`），支援 `--public` 純公開模式與完整私密掛載模式，整合單元測試、公開邊界檢查、規格引用檢查、機密掃描與外部專案唯讀比對
- [x] 提供 `shadow_only: true` 旁路核心（`src/kevh/shadow/`）與環境變數 5 分鐘即時回滾機制，強制鎖定 `enables_l1_traffic: false`、`decision_applied: false`
- [x] 產出並自動驗證公開整合技術規格書（[Workflow × RAG-Harness 整合規格書](docs/workflow-rag-integration-spec.md)）與本地掛載指南（[公開／私密掛載指南](docs/overlay.md)）

### 公開資料集與校準門檻摘要

公開倉庫預設包含純公開且去識別化／合成的 `WF-*` 工作流 L1 資料集（`data/public/`）：

| 資料集檔案 | 用途 | 筆數 | 涵蓋節點 |
| --- | --- | ---: | --- |
| `data/public/WF-*.jsonl` | 單節點 golden 評測集 | 各 44 | `WF-01`、`WF-03`、`WF-08`、`WF-12`、`WF-15` |
| `data/public/all.jsonl` | 合併 golden 評測集 | 220 | 5 個 `WF-*` L1 節點 |
| `data/public/train.jsonl` | 公開訓練集（與 val/golden 嚴格隔離） | 120 | 5 個 `WF-*` L1 節點 |
| `data/public/val.jsonl` | 公開驗證集（早停與溫度縮放） | 60 | 5 個 `WF-*` L1 節點 |

校準與棄權門檻契約定義於 `config/thresholds.json`（`ece_max = 0.05`、`abstain_rate_max = 0.35`、`abstain_threshold_range = [0.75, 0.85]`）。完整私密基準實測報告與 LoRA 複測結果僅保存於本機私密掛載目錄（`.private/reports/`）。

### 已知限制與保護邊界

- **唯讀與公開邊界保護**：公開倉庫追蹤檔案嚴禁包含私密業務資料、本機絕對路徑、機密金鑰或私密倉庫專用詞彙，並由 `scripts/check_public_boundary.py`（規則檔 `config/public_boundary.json`）與 `scripts/secret_scan.py` 自動把關；外部對齊倉庫（`workflow`、`rag-harness`、選填 `ai-agent-loop`）於驗收期間維持唯讀保護。
- **L0 / L2 紅線隔離**：公開 `config/nodes.json` 登錄的 9 個 L0 節點與 1 個 L2 深度推理節點（`WF-09`），以及透過 `config/nodes.local.json` 擴充的本機 L0 / L2 節點，嚴禁下放至 Kev/Laya 或進入 Shadow Mode，由 `src/kevh/redline.py` 之 `assert_l1()` 強制攔截並拋出 `RedlineViolation`。
- **機密掃描 URL 白名單**：`config/secret_url_allowlist.json` 僅列舉 6 個靜態檔案鍵（5 個既有必要檔案與白名單自身），不使用 `"*"` 通配，亦不放行 `README.md`、`docs/`、`data/`、`reports/`、`tests/`。

## 公開／私密掛載（Local Overlay）

`slam0504/kev-harness` 採用「公開核心 + 本機私密掛載（Local Overlay）」架構，並對齊 `slam0504/ai-agent-loop` 體系。完整規格、搬移分類與 `scripts/overlay_migrate.py` 操作步驟請見 [公開／私密掛載指南](docs/overlay.md)。

### 1. `KEV_HARNESS_PRIVATE_DIR` 與 `.private/` 結構

`src/kevh/overlay.py` 依序依下列規則解析私密目錄：

- **`KEV_HARNESS_PRIVATE_DIR=""`（空字串／純空白）**：強制進入純公開模式，忽略本機 `.private/` 與 `config/*.local.json`。
- **`KEV_HARNESS_PRIVATE_DIR=<path>`（非空路徑）**：掛載指定的本機私密目錄（支援相對或絕對路徑）。
- **未設定 `KEV_HARNESS_PRIVATE_DIR`**：若 `<repo_root>/.private/` 存在則自動掛載，否則維持公開模式。

`.private/`（已納入 `.gitignore`）建議採用與專案根目錄對應的目錄結構：

```text
.private/
├── MANIFEST.sha256
├── MIGRATION_LIST.json
├── config/
│   ├── nodes.local.json
│   └── roots.local.json
├── data/
│   ├── golden/
│   └── lora/
├── docs/
├── reports/
├── scripts/spec_checks/
└── tests/fixtures/
```

### 2. `config/roots.local.json`、`config/nodes.local.json` 與 `ai-agent-loop` 對齊

`src/kevh/registry.py` 的 `load_roots()` 與 `load_nodes()` 會自動合併 `config/<name>.local.json` 與 `<private_dir>/config/<name>.local.json`（強制公開模式下略過）：

- **`config/roots.json` 與選填別名**：預設保留向後相容的 `workflow`（`workflow`、`workflow-l0-integ`、`workflow-l0-p3`）與 `rag-harness` 相對別名；對齊 `slam0504/ai-agent-loop` 體系時，可在 `config/roots.local.json` 新增選填別名 `ai-agent-loop`、`agent-context-mcp-server` 以及本機私密 repo 別名（皆必須為相對路徑）。範本見 `config/roots.local.json.example`。
- **`config/nodes.local.json`**：以 `{"schema_version": 1, "nodes": [...]}` 註冊額外 L0 / L1 / L2 節點（不可與 `config/nodes.json` 的 `WF-*` 節點 ID 重複）。範本見 `config/nodes.local.json.example`。

### 3. 公開模式驗收指令

在無任何私密資料或私密倉庫的環境下，可直接執行公開模式驗收（公開規格檢查 `workflow-rag` 依賴上游公開倉庫 `workflow` 與 `rag-harness`，不含任何私密倉庫）：

```bash
KEV_HARNESS_PRIVATE_DIR="" bash scripts/run_all.sh --public
```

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

執行純公開模式一鍵驗收（不需要外部私密倉庫或私密報告；私密專用步驟會明確印出 `[SKIP] private-only`）：

```bash
KEV_HARNESS_PRIVATE_DIR="" bash scripts/run_all.sh --public
```

執行完整私密掛載模式 12 步驟一鍵驗收管線（需先備妥 `.private/` 或設定 `KEV_HARNESS_PRIVATE_DIR` 與唯讀基準檔）：

```bash
bash scripts/run_all.sh --baseline ../workflow-records/kev-harness-p1/ro-baseline-pre-m1-v3.json
```

開發除錯時可用 `bash scripts/run_all.sh --skip-smoke` 暫時略過 3 模型冒煙測試，但該旗標會強制回傳退出碼 `1`，不可作為完整驗收依據。

各項獨立公開驗證工具指令：

```bash
KEV_HARNESS_PRIVATE_DIR="" .venv/bin/python scripts/build_dataset.py --public --check
.venv/bin/python scripts/verify_specs.py --spec workflow-rag
.venv/bin/python scripts/check_public_boundary.py
.venv/bin/python scripts/secret_scan.py --root . --exclude "vendor,.models,node_modules,.scratch,.venv,.agent,.remember,.private" --url-allowlist config/secret_url_allowlist.json
```

本機私密檔案備份與 sha256 清點指令（非破壞性）：

```bash
.venv/bin/python scripts/overlay_migrate.py --plan
.venv/bin/python scripts/overlay_migrate.py --copy
.venv/bin/python scripts/overlay_migrate.py --verify
```

### 離線稽核與 5 分鐘回滾

- **離線沙盒**：`kev-0.8b` / `kev-4b` 使用 `loopback_only` profile（僅允許本機 `/v1/systemone` 迴環通訊）；`laya-multilingual` 使用 `strict_deny_network` profile（完全禁止網路）。`scripts/smoke_test.sh` 與 `scripts/run_benchmark.py` 會在推論前後以 `lsof` 掃描子程序樹，偵測到任何非本機連線即 fail-closed 終止。
- **5 分鐘即時回滾**：透過環境變數即時退回純 L2 流程，無需修改程式碼或重新訓練：

```bash
export KEVH_L1_ENABLED=0
export KEVH_NODE_WF_01_MODE=l2_only
```

## 環境變數

本專案不需建立 `.env` 檔，所有環境變數皆為選填或由離線腳本自動設定：

| 名稱 | 必填 | 用途 | 去哪裡拿 |
| --- | --- | --- | --- |
| `KEV_HARNESS_PRIVATE_DIR` | 否 | 指定本機私密掛載目錄；設為空字串 `""` 時強制純公開模式；未設定時自動偵測 `.private/` | 依公開／私密模式需求設定 |
| `KEVH_L1_ENABLED` | 否 | 設為 `0` 時全域一鍵關閉 L1 Shadow 旁路，立即退回純 L2 流程 | 依維運回滾需求自行設定 |
| `KEVH_NODE_<ID>_MODE` | 否 | 設為 `l2_only` 時將單一節點（如 `KEVH_NODE_WF_01_MODE`）即時退回 L2 | 依 `config/nodes.json` 或 `nodes.local.json` 節點 ID 設定 |
| `KEVH_ROOT_<ALIAS>` | 否 | 覆寫 `config/roots.json` 專案別名路徑（如 `KEVH_ROOT_AI_AGENT_LOOP`） | 依本機目錄規劃自行設定 |
| `KEVH_VENDOR_DIR` | 否 | 覆寫 `jaredpalmer/kev` 安裝目錄（預設為 `vendor`） | 依本機目錄規劃自行設定 |
| `KEVH_MODELS_DIR` | 否 | 覆寫 `laya-multilingual` ONNX 權重目錄（預設為 `.models`） | 依本機目錄規劃自行設定 |
| `KEVH_HF_HOME` | 否 | 覆寫 Hugging Face 本機快取目錄 `HF_HOME` | 依本機快取路徑自行設定 |
| `HF_HUB_OFFLINE` | 否 | 設為 `1` 禁止 Hugging Face Hub 遠端連線（離線腳本會自動強制設定） | 離線驗證與訓練固定設為 `1` |
| `TRANSFORMERS_OFFLINE` | 否 | 設為 `1` 禁止 Transformers 遠端下載（離線腳本會自動強制設定） | 離線驗證與訓練固定設為 `1` |

## 資料夾結構

```text
config/     公開節點登錄表（nodes.json）、專案別名（roots.json）、local overlay 範本（*.example.local.json）、門檻契約（thresholds.json）、公開邊界與機密掃描規則
data/       公開資料集目錄 data/public/（5 個 WF-* L1 節點：golden 220 筆、train 120 筆、val 60 筆）
docs/       公開整合技術規格書（Workflow × RAG-Harness）與本地掛載指南（overlay.md）
reports/    環境安裝清單（install-manifest.json）；私密評測報告僅存於 .private/reports/
scripts/    安裝、資料集建置、overlay 備份驗證、離線冒煙測試、評測、LoRA 訓練、規格與公開邊界檢查、機密掃描及 run_all.sh 主入口
src/        kevh Python 套件（audit、bench、clients、dataset、l2、lora、overlay、redline、registry、rulings、secrets、shadow）
tests/      自動化單元、契約與公開邊界測試套件
```

相關技術文件：

- [Workflow × RAG-Harness L1 整合技術規格書](docs/workflow-rag-integration-spec.md)
- [公開／私密掛載指南（Local Overlay）](docs/overlay.md)

## 作者與聯絡

GitHub：`@slam0504`

## 授權

本專案採用 [MIT License](LICENSE) 授權。
