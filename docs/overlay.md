# 公開／私密掛載指南（Local Overlay）

本文件說明 `slam0504/kev-harness` 如何將公開離線評測引擎與本機私密業務資料分離，以及如何透過 `KEV_HARNESS_PRIVATE_DIR` 與 `config/*.local.json` 在本機掛載私密資料與延伸節點。

## 公開與私密架構邊界

公開倉庫僅追蹤可公開的系統框架、純公開資料集與合成／去識別化範例，不包含任何私密業務資料、內部評測報告或外部私密倉庫路徑。

| 層級 | 追蹤狀態 | 包含內容 |
| --- | --- | --- |
| 公開引擎（Public Repo） | Git 追蹤 | `src/kevh/`、`scripts/`、`tests/`、`config/nodes.json`（15 個 `WF-*` 公開節點）、`config/roots.json`、`config/thresholds.json`、`config/public_boundary.json`、`config/*.example.local.json`、`data/public/`（5 個 `WF-*` L1 節點：golden 220 / train 120 / val 60）、`docs/workflow-rag-integration-spec.md`、`docs/overlay.md` |
| 私密掛載（Local Overlay） | `.gitignore` 排除（`.private/` 或外部目錄） | 私密 `data/golden/*.jsonl`、`data/lora/*.jsonl`、Phase 1 / L2 / LoRA / Ruling / 人工抽核報告、私密規格與檢查腳本、`config/roots.local.json`、`config/nodes.local.json`、`MANIFEST.sha256`、`MIGRATION_LIST.json` |

公開邊界由兩道自動化守門把關：

- `scripts/check_public_boundary.py`：依據 `config/public_boundary.json` 檢查 `forbidden_path_globs` 與 `forbidden_terms`。
- `scripts/secret_scan.py`：依據 `config/secret_patterns.txt`（`SEC001`–`SEC005`）與 `config/secret_url_allowlist.json` 掃描機密、PII、未列管 URL 與本機絕對路徑。

## 環境變數 `KEV_HARNESS_PRIVATE_DIR` 解析規則

`src/kevh/overlay.py` 為公開／私密模式切換的單一真相來源（`private_dir()`、`is_private_mode()`、`is_forced_public_mode()`、`overlay_path()`、`local_config_path()`）：

1. **強制公開模式（設為空字串或純空白）**：例如 `KEV_HARNESS_PRIVATE_DIR=""`，`is_forced_public_mode()` 回傳 `True`，`private_dir()` 回傳 `None`，`local_config_path()` 回傳 `[]`。即使本機存在 `.private/` 或 `config/*.local.json`，系統仍完全以公開模式執行。
2. **指定私密目錄（設為非空路徑）**：例如 `KEV_HARNESS_PRIVATE_DIR=/path/to/my-private-overlay` 或相對路徑 `../my-private-overlay`（相對路徑以 repo 根目錄為基準解析）。目錄存在時回傳解析後路徑；目錄不存在時，`strict=False`（預設）回傳 `None`，`strict=True` 拋出 `FileNotFoundError`。
3. **預設自動偵測（未設定 `KEV_HARNESS_PRIVATE_DIR`）**：檢查 `<repo_root>/.private` 是否為既有目錄；存在則啟用私密掛載模式，否則維持公開模式。

路徑安全限制：`overlay_path(rel)` 僅接受相對路徑，會以 `ValueError` 拒絕絕對路徑、`~` 家目錄前綴、`..` 上層遍歷，以及解析後跳出私密目錄的 symlink。

## `.private/` 目錄結構與搬移清單

建議本機私密掛載目錄採用與 repo 根目錄對應的相對結構：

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
├── scripts/
│   └── spec_checks/
└── tests/
    └── fixtures/
```

`scripts/overlay_migrate.py` 定義的搬移檔案分類如下：

| 類別（`kind`） | 涵蓋檔案與路徑模式 |
| --- | --- |
| `copied` | `data/golden/*.jsonl`、`data/lora/*.jsonl`、`reports/ruling-audit-pack.json`、`.md`、`reports/human-audit-sheet.csv`、`reports/dataset-validation.json`、`reports/l2-baseline-benchmark.json`、`.md`、`reports/phase1-ece-benchmark.json`、`.md`、`reports/phase1-lora-benchmark.json`、`.md`、私密審查規格與 spec check（`docs/gas-review-pr-kev-spec.md`、`scripts/spec_checks/gas_review_pr.py`）、私密測試 fixtures |
| `generated_overlay_config` | 由公開與私密設定分離產生的 `config/roots.local.json` 與 `config/nodes.local.json` |

### 使用 `scripts/overlay_migrate.py` 備份與驗證

```bash
# 1. 預覽搬移清單與 sha256（不寫入磁碟）
.venv/bin/python scripts/overlay_migrate.py --plan

# 2. 非破壞性複製私密檔案至 .private/（或以 --dest 指定目錄），並產生 MANIFEST.sha256 與 MIGRATION_LIST.json
.venv/bin/python scripts/overlay_migrate.py --copy

# 3. 驗證目的地備份檔案與 MANIFEST.sha256 / MIGRATION_LIST.json 一致性
.venv/bin/python scripts/overlay_migrate.py --verify
```

可加上 `--json` 取得機器可讀輸出，或以 `--dest <dir>` 指定外部備份路徑。

## `config/*.local.json` 合併規則

`src/kevh/registry.py` 的 `load_roots()` 與 `load_nodes()` 會透過 `local_config_path()` 依序載入設定覆寫檔（在強制公開模式 `KEV_HARNESS_PRIVATE_DIR=""` 下會略過所有 `.local.json`）：

1. `<repo_root>/config/<stem>.local.json`（已被 `.gitignore` 與 `config/public_boundary.json` 禁止追蹤）
2. `<private_dir>/config/<stem>.local.json`（當私密掛載模式啟用時）

### `config/roots.local.json` 規則

- 格式必須為 JSON 物件，鍵為專案別名（alias），值為**非空相對路徑**。
- 禁止絕對路徑、`/` / `~` / `\` 開頭、以及本機使用者目錄路徑片段；違反會立即拋出 `ValueError`。
- `load_roots()` 會先讀取 `config/roots.json`，再依序以 `dict.update()` 合併 `.local.json` 的別名鍵。
- 範本請參考 `config/roots.local.json.example`。

### `config/nodes.local.json` 規則

- 格式必須為包含 `"nodes"` 陣列的 JSON 物件（例如 `{"schema_version": 1, "nodes": [...]}`）。
- 每個節點必須有非空字串 `id`，且不得與 `config/nodes.json` 或先前載入的節點 `id` 重複；`tier` 若有指定必須為 `L0`、`L1` 或 `L2`。
- 範本請參考 `config/nodes.local.json.example`。

## `ai-agent-loop` 與 `workflow` 別名對照

本專案已對齊 `slam0504/ai-agent-loop` 體系，同時保留既有公開專案別名以維持向後相容：

| 專案／用途 | `config/roots.json` 預設別名 | 建議 `config/roots.local.json` 選填別名 | 環境變數覆寫（`resolve_root`） |
| --- | --- | --- | --- |
| 工作流與治理規範主體 | `workflow`、`workflow-l0-integ`、`workflow-l0-p3` | `ai-agent-loop` | `KEVH_ROOT_WORKFLOW` / `KEVH_ROOT_AI_AGENT_LOOP` |
| RAG / Context 檢索元件 | `rag-harness` | `agent-context-mcp-server` | `KEVH_ROOT_RAG_HARNESS` / `KEVH_ROOT_AGENT_CONTEXT_MCP_SERVER` |
| 本機私密倉庫 | — | 自訂私密別名（如 `private-modules`、`private-harness`） | `KEVH_ROOT_<ALIAS>`（`-` 轉 `_` 大寫） |

## 掛載與驗收指令

### 1. 本機設定 Overlay

```bash
cp config/roots.local.json.example config/roots.local.json
cp config/nodes.local.json.example config/nodes.local.json
# 依本機相對目錄位置編輯 config/roots.local.json 與 config/nodes.local.json
```

### 2. 純公開模式驗收（公開規格檢查 `workflow-rag` 依賴公開上游 `workflow` 與 `rag-harness`，不依賴任何私密資料或私密倉庫）

```bash
KEV_HARNESS_PRIVATE_DIR="" bash scripts/run_all.sh --public
KEV_HARNESS_PRIVATE_DIR="" .venv/bin/python scripts/build_dataset.py --public --check
.venv/bin/python scripts/check_public_boundary.py
.venv/bin/python scripts/secret_scan.py --root . --exclude "vendor,.models,node_modules,.scratch,.venv,.agent,.remember,.private" --url-allowlist config/secret_url_allowlist.json
```

### 3. 本機私密掛載模式驗收

```bash
export KEV_HARNESS_PRIVATE_DIR="${PWD}/.private"
bash scripts/run_all.sh --baseline ../workflow-records/kev-harness-p1/ro-baseline-pre-m1-v3.json
```
