# 階段交接紀錄：wf15-v2-baseline / p1

## 階段目標
- 修正 `extract_code_units` 固定步長截斷導致密集程式碼尾行遺失的缺陷。
- 將 `data/public/*` 與 `data/public/source_pin.json` 升版至 `@workflow` 提交 `10e02df3b0f1a52b958e9f4756825cf8e5e51320`，並使 `train.jsonl` 中 `WF-15` 的 `high_risk_split` 達 4 筆。
- 同步更新鎖定舊提交 `c32019f5c317db0645e8f34ab0ab4869c3d38b0d` 的既有關聯測試，通過全套公開模式回歸驗證。

## 分支與提交狀態
- 工作樹路徑：`/Users/eason/playground/kev-harness-wf15-v2-p1`
- 分支：`feat/wf15-v2-baseline-p1-code-units-v2`
- 基準 SHA（`origin/feat/wf15-v2-baseline`）：`eecdffa2d2a55151e84d4fb9e97809a785a35eae`
- 紅燈基準 commit：`d6dda87df4a72f015c94b2a64b6f3a5f250690a1`（紅燈證據：`workflow-records:wf15-v2-baseline/red-p1.md`）
- 受審 SHA（`origin/feat/wf15-v2-baseline-p1-code-units-v2`）：`a114aa634e2a1893fafa7bbdd717cf43f21efc2b`（完整驗收報告：`workflow-records:wf15-v2-baseline/acceptance-run-p1.md`）

## 改動檔案清單
- `src/kevh/dataset/sources.py`
- `data/public/WF-01.jsonl`
- `data/public/WF-03.jsonl`
- `data/public/WF-08.jsonl`
- `data/public/WF-12.jsonl`
- `data/public/WF-15.jsonl`
- `data/public/all.jsonl`
- `data/public/train.jsonl`
- `data/public/val.jsonl`
- `data/public/manifest.json`
- `data/public/source_pin.json`
- `tests/test_dataset_pipeline.py`
- `tests/test_split_integration.py`

以下紅燈基準檔案零變動：
- `docs/acceptance/wf15-v2-baseline.md`
- `docs/acceptance/wf15-v2-baseline.tests.md`
- `tests/test_wf15_v2_baseline_bdd.py`

## 關鍵實作說明
- `src/kevh/dataset/sources.py`（`extract_code_units`）：保留 `len(anchors) >= 8` 的函式錨點切片並記錄 `anchor_end_by_start`；在 `len(units) < 24` 的補窗流程改採逐行累加字元預算，遇超出 `max_chars` 且緩衝區非空時於整行邊界停止，將剩餘行保留給下一視窗；單行超長或空行至少推進 1 行；超過 `window_lines * 60` 的長檔依 `max_windows_stride` 推進以維持嚴格遞增。
- `data/public/*` 與 `data/public/source_pin.json`：使用 worktree 內 `scripts/build_dataset.py` 與修正後 `sources.py`，自 `@workflow` 提交 `10e02df3b0f1a52b958e9f4756825cf8e5e51320` 重建公開資料集（`golden=220`、`train=120`、`val=60`，`WF-15` train `high_risk_split=4`），並以 `wf_01.sanitize_public_doc` 重算 `source_pin.json` 內 43 個 `@workflow/*` 雜湊。
- `tests/test_split_integration.py`、`tests/test_dataset_pipeline.py`：將 `workflow_commit` 基準更新為 `10e02df3b0f1a52b958e9f4756825cf8e5e51320`；漂移測試改以隔離 git fixture 重現 `c32019f5c317db0645e8f34ab0ab4869c3d38b0d` 對比 `10e02df3`，並鎖定實測差異數（`all` label diff 10 / content diff 149、`train` label diff 4、`val` label diff 6）。

## 實測驗證指令與退出碼
全部於 `/Users/eason/playground/kev-harness-wf15-v2-p1` 執行，環境變數皆設 `PYTHONDONTWRITEBYTECODE=1` 與 `KEV_HARNESS_PRIVATE_DIR=""`、`PYTHONPATH=src`：

1. `pytest -p no:cacheprovider tests/test_wf15_v2_baseline_bdd.py -v` → 退出碼 `0`（`7 passed`）
2. `pytest -p no:cacheprovider tests -q` → 退出碼 `0`（`626 passed, 106 skipped, 1 warning`）
3. `python -B scripts/build_dataset.py --public --check` → 退出碼 `0`（`golden=220, train=120, val=60`）
4. `python -B scripts/build_dataset.py --public --check-upstream-drift --json` → 退出碼 `0`（`drift_detected: false`，`upstream_head_commit: 10e02df3b0f1a52b958e9f4756825cf8e5e51320`）
5. `python -B scripts/check_public_boundary.py` → 退出碼 `0`（`0 violations across 175 file(s)`）
6. `python -B scripts/secret_scan.py --root . --exclude "vendor,.models,node_modules,.scratch,.venv,.agent,.remember,.private" --url-allowlist config/secret_url_allowlist.json` → 退出碼 `0`（`0 findings across 174 file(s)`）

## 未驗證項目
- 無（本階段實作與公開模式全套回歸測試皆已實測通過；`ac_trace.py --run`、`--verify-chain` 及階段 commit 依流程由整合者執行）。
