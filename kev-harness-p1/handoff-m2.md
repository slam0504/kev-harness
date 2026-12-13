# Handoff: M2 (Kev / Laya 安裝、服務健康檢查與冒煙測試)

- **Branch**: `feat/kev-harness-p1-m2`
- **Base SHA**: `821741d`
- **HEAD SHA**: `1ecf40e950b7b7258f6f2f361e62791917f97fe8`
- **Worktree**: `/Users/eason/playground/kev-harness-m2`
- **Smoke Log (r3)**: `/Users/eason/playground/workflow-records/kev-harness-p1/verify-m2-smoke-r3.log`
- **Smoke Log (r2)**: `/Users/eason/playground/workflow-records/kev-harness-p1/verify-m2-smoke-r2.log`
- **Smoke Log (r1)**: `/Users/eason/playground/workflow-records/kev-harness-p1/verify-m2-smoke.log`

## 交付檔案（12 檔，嚴格限於 M2 允許清單）
- `scripts/install_kev.sh`: 自 GitHub source (`jaredpalmer/kev@63cb7e57b5dfb017908c10b32267e6c01f8bba97`) clone 至 `${KEVH_VENDOR_DIR:-$REPO_ROOT/vendor}/kev`，以 `uv sync --extra serve` 安裝（嚴禁 `pip install kev`），引用 `scripts/serve_kev.sh` 共用變數暖下載鎖定版 `jaredpalmer/kev-0.8b@bf75a6a8848ea6960ff2ed108d9ed44c2941174f`、`jaredpalmer/kev-4b@6cfce5c2fa4b4bd64026336ab649c5ca78857d52` 及其 Qwen3.5 底座至本機 HF 快取，寫入 `reports/install-manifest.json`。
- `scripts/install_laya.sh`: 以 `/opt/homebrew/bin/npm` 安裝 `@receptron/laya@0.2.0`，以可續傳 `curl` 下載 `laya-multilingual`（322M mmBERT-base ONNX）至 `${KEVH_MODELS_DIR:-$REPO_ROOT/.models}/laya-multilingual`，驗證離線 `modelDir` 載入，並以串流 SHA-256 自動計算與寫入 5 個核心檔案相對路徑之 `bundle_sha256` 至 `reports/install-manifest.json`。
- `scripts/serve_kev.sh`: 離線模式（預設 `HF_HUB_OFFLINE=1`、`TRANSFORMERS_OFFLINE=1`、`uv run --offline --no-sync --extra serve`）並以共用固定變數鎖定 `--run jaredpalmer/kev-0.8b@bf75a6a8848ea6960ff2ed108d9ed44c2941174f` 與 `jaredpalmer/kev-4b@6cfce5c2fa4b4bd64026336ab649c5ca78857d52` 啟動 `python -m kev.serve`。
- `scripts/health_check.sh`: 輪詢 `http://127.0.0.1:<port>/v1/models`，就緒回 `0`、逾時回 `1`、用法錯誤回 `2`。
- `scripts/smoke_test.sh`: 強制離線模式（實測啟用 macOS `sandbox-exec` + `lsof -w` 迴路稽核）；`audit_loopback_only()` 嚴格區分退出碼：`0` 為存活且所有 socket 皆 loopback（或 0 IP socket 且無錯誤）、`3` 僅限執行 `lsof` 前確認目標程序已自然結束、`1` 為任何外部／wildcard／不可解析 socket 或工具異常（即使 `lsof` 後程序結束亦必回 `1`，絕不回 `3`）；`run_laya_smoke()` 降級輪詢改為捕捉確切 `rc`，僅 `rc=3` 允許跳出迴圈，任何其他非 0 一律標記 `audit_failed=1` 並 fail-closed 返回 `1`，不再以 `kill -0` 覆蓋失敗。對 `kev-0.8b`、`kev-4b`、`laya-multilingual` 逐一實測 `choice`/`score`/`noul` 並以 `trap` 乾淨關閉背景服務。
- `src/kevh/clients/__init__.py`、`src/kevh/clients/kev_client.py`: Python 3.9+ 標準庫（`urllib.request`）`/v1/systemone` 客戶端；預設一題一列獨立請求（註明 Qwen3.5 hybrid Gated DeltaNet `is_hybrid()` / `forward_rows_batch()` 隔離），嚴格分離 `score`、`answer_confidence`（`max(p)`）與 `entropy_confidence`。
- `src/kevh/clients/laya_runner.mjs`: 嚴格離線 `Laya.load({ modelDir })`（缺檔立即退出碼 `1`，不連網），以 `decide()` 包裝 `@receptron/laya@0.2.0` 的 `laya.systemOne()`，輸出與 `kev_client.py` 對齊之 JSON。
- `package.json`、`package-lock.json`: `@receptron/laya@0.2.0`（含 `onnxruntime-node@1.31.1` darwin/arm64 原生二進位）。
- `tests/test_clients.py`: 16 項離線單元測試（不依賴模型與實體 TCP socket），涵蓋客戶端拆題與欄位分離、`audit_loopback_only()` 退出碼分離（程序已結束回 `3`、未設 PID／工具錯誤／非 loopback／wildcard 及「偵測違規同時程序結束」皆必回 `1`）、B1 回歸測試驗證 `run_laya_smoke()` 在「第 1 次稽核回 `0`、第 2 次稽核於目標結束後回 `1`」必 fail-closed 返回 `1` 且不輸出通過或不進入 validator（另驗證 `rc=3` 自然結束路徑），以及 Kev revision 共用鎖定驗證。
- `reports/install-manifest.json`: 紀錄實際安裝版本、commit SHA、兩個 Kev adapter checkpoint revision（`bf75a6a8848ea6960ff2ed108d9ed44c2941174f`、`6cfce5c2fa4b4bd64026336ab649c5ca78857d52`）、`.models/laya-multilingual/` 5 個核心檔案相對路徑與 SHA-256 雜湊、模型快取狀態與 A1/A2/離線證明實測結果（零 `/Users/` 路徑、零 URL、零機密）。

## 假設實測結果（A1 / A2 / 離線證明）
- **A1（已驗證通過）**: `jaredpalmer/kev@63cb7e57b5df` 於 Python 3.13.18 / macOS 27.2.1 (Apple M1 Max, 64GB) 成功以 `uv sync --extra serve` 安裝（`mlx==0.32.2`, `mlx-lm==0.31.3`, `torch==2.8.0`, `transformers==5.17.0`），`kev-0.8b` 與 `kev-4b` 皆確認為 `is_hybrid=True` 並於 `mps` 以 `mlx` 後端離線啟動成功。
- **A2（已驗證通過，附兩項實測細節）**:
  1. `@receptron/laya@0.2.0` 支援離線 `Laya.load({ modelDir })`（冷載入 ~1.0s，三原語推論 ~137ms），且三原語皆回傳獨立 `answer_confidence`（`max(p)`），與 `score` 及熵信心（`confidence`）明確分離。
  2. API 名稱實測差異：`@receptron/laya@0.2.0` 實際方法為 `laya.systemOne(state, questions)`（無 `laya.decide`）；`laya_runner.mjs` 以 `decide()` 封裝相容呼叫。
  3. 模型來源實測差異：`receptron/laya-onnx` 僅發布英文 ModernBERT 權重（`multilingual/` 回 404）；已鎖定 Apache-2.0 之 `@receptron/laya` 相容 mmBERT-base 多語匯出 `duration465/laya-onnx/multilingual@94d8afa4944520285b8ccebc174be4d24896d796`。
- **離線證明（已驗證通過）**: `scripts/smoke_test.sh` 於本機成功啟用 `sandbox_exec_and_lsof_audit`（`sandbox_strict=1` 封鎖 `laya_runner.mjs` 全部網路、`sandbox_loopback=1` 僅允 `kev.serve` 與 `kev_client.py` 使用 `localhost` 迴路，並附 `lsof` 確認零對外 socket）。

## 驗證指令與實測輸出摘要（r3）
1. `bash -n scripts/install_kev.sh scripts/install_laya.sh scripts/serve_kev.sh scripts/health_check.sh scripts/smoke_test.sh` -> exit `0`
2. `.venv/bin/pytest tests/test_clients.py -v` -> **16 passed** (2.75s，無網路沙箱執行，含 B1 回歸測試與退出碼 `3`/`1` 分離驗證)
3. 串流 SHA-256 驗證：以 `scripts/install_laya.sh` 相同之 Node.js `createReadStream` 邏輯比對 `.models/laya-multilingual/` 5 個核心檔案，雜湊全數與 `reports/install-manifest.json` 一致
4. `bash scripts/smoke_test.sh` -> exit `0` (17s，`mode=sandbox_exec_and_lsof_audit`，完整日誌見 `/Users/eason/playground/workflow-records/kev-harness-p1/verify-m2-smoke-r3.log`)：
   - `kev-0.8b@bf75a6a8848ea6960ff2ed108d9ed44c2941174f`: PASS (`choice=simple/0.9031`, `score=0.6337 / ans_conf=0.643636`, `noul=0.0283 / ans_conf=0.9717`)
   - `kev-4b@6cfce5c2fa4b4bd64026336ab649c5ca78857d52`: PASS (`choice=simple/0.9931`, `score=0.124 / ans_conf=0.924`, `noul=0.0049 / ans_conf=0.9951`)
   - `laya-multilingual`: PASS (`choice=simple/0.7528`, `score=1.5579 / ans_conf=0.4749`, `noul=0.9882 / ans_conf=0.9882`)
5. 路徑與狀態掃描：`! git grep -n '/Users/' -- scripts/ src/ tests/ reports/ package.json package-lock.json` 與 `git diff --check` 通過；`git status --porcelain` 為空。

## 給整合者 / M5 接續提示
- `kev-0.8b` 與 `kev-4b` 權重已預暖在共享本機 HuggingFace 快取，主 worktree 或 M5 worktree 合併 M2 後可直接離線啟動 `kev.serve`（但各 worktree 仍需 `vendor/kev`、`.models/laya-multilingual`、`node_modules` 或設定 `KEVH_VENDOR_DIR` / `KEVH_MODELS_DIR` 指向共用位置）。
