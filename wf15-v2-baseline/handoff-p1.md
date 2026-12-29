# 交接紀錄：wf15-v2-baseline-p1-code-units-v2

- **一句話結論**：R2 修正已完成並推送（受審 SHA：`4862c249b710597bd84a8da28b15f35806a912f6`），B1、B2、B3 與 S1 全數解完，待 R2 獨立審查。
- **關鍵事實（最多 5 行）**：
  1. **變更檔案**：`src/kevh/dataset/sources.py`、`data/public/train.jsonl`、`data/public/manifest.json`、`tests/test_wf15_v2_baseline_bdd.py`、`tests/test_dataset_pipeline.py`（未改 `docs/acceptance/*`）。
  2. **B1/B2/B3/S1 實測**：`pytest -p no:cacheprovider tests/test_wf15_v2_baseline_bdd.py -v` → `7 passed`（含無填充短尾行、1,100 行零缺口及樹狀雜湊無寫入驗證）。
  3. **全套回歸**：`pytest -p no:cacheprovider tests -q` → `626 passed, 106 skipped, 1 warning`。
  4. **公開重現與掃描**：`--public --check` 與 `--check-upstream-drift --json` 皆 exit 0（`drift_detected: false`，`WF-15` train `high_risk_split=4`）；邊界 0 違規、機密 0 發現。
  5. **下一步與驗證點**：整合者依規範補 `Refs`／body 建立階段 commit 並重跑 `ac_trace.py --run`、`--verify-chain` 及 R2 唯讀 Codex 審查。

- **目前狀態**：R2 修正已提交並推送，待 R2 獨立審查（分支：`feat/wf15-v2-baseline-p1-code-units-v2`，受審 SHA：`4862c249b710597bd84a8da28b15f35806a912f6`，完整驗收報告：`workflow-records:wf15-v2-baseline/acceptance-run-p1.md`）
- **基準起點**：`wf15-v2-baseline-base-v1`（`eecdffa2d2a55151e84d4fb9e97809a785a35eae`），紅燈基線：`d6dda87df4a72f015c94b2a64b6f3a5f250690a1`
- **相關連結**：規劃書 `wf15-v2-baseline-plan-v1` ｜ 票單 `wf15-v2-baseline-plan-v1` ｜ R1 審查 `workflow-records:wf15-v2-baseline/review-p1-r1.md`

## 1. 已做的決定
- **B1 短尾行保留（`src/kevh/dataset/sources.py`）**：以 `prev_overflowed` 追蹤前一視窗是否因 `max_chars` 截斷或超長行溢位，發射條件放寬為 `len(snippet) >= min_chars or (prev_overflowed and bool(snippet))`，遇函式錨點跳躍重置 `prev_overflowed = False`。
- **B2 零跳行推進（`src/kevh/dataset/sources.py`）**：移除 `max_windows_stride` 長檔固定步長，補窗迴圈一律以 `start = consumed_end + 1` 逐行推進。
- **漂移鎖定更新（`tests/test_dataset_pipeline.py`）**：因 B1/B2 修正使 `c32019f5` 與 `10e02df3` 在 `WF-15` train 的標籤不再漂移，依實測值將兩處 `splits["train"]["expected_label_diff_count"]` 與 `len(splits["train"]["label_changes"])` 更新為 `1`。

## 2. 已驗證／未驗證
- **已驗證**（`PYTHONDONTWRITEBYTECODE=1 KEV_HARNESS_PRIVATE_DIR="" PYTHONPATH=src`，未 commit 工作樹實測）：
  - `pytest -p no:cacheprovider tests/test_wf15_v2_baseline_bdd.py -v` → exit `0`（`7 passed`）
  - `pytest -p no:cacheprovider tests -q` → exit `0`（`626 passed, 106 skipped, 1 warning`）
  - `python -B scripts/build_dataset.py --public --check` → exit `0`（`golden=220, train=120, val=60`）
  - `python -B scripts/build_dataset.py --public --check-upstream-drift --json` → exit `0`（`drift_detected: false`、`public_clean: true`、`leakage_ok: true`）
  - `python -B scripts/check_public_boundary.py` → exit `0`（`0 violations across 175 file(s)`）
  - `python -B scripts/secret_scan.py --root . --exclude "vendor,.models,node_modules,.scratch,.venv,.agent,.remember,.private" --url-allowlist config/secret_url_allowlist.json` → exit `0`（`0 findings across 174 file(s)`）
- **未驗證**：
  - `ac_trace.py --run`、`ac_trace.py --verify-chain` 與階段 R2 commit（依角色分工由整合者執行）

## 3. 下一步
1. 整合者檢視 `/Users/eason/playground/kev-harness-wf15-v2-p1` 工作樹變更並建立帶 `Refs: wf15-v2-baseline-plan-v1` 與 `Phase: wf15-v2-baseline-p1` 之 commit，將新 SHA 填入本檔「受審 SHA」。
2. 執行完整 `ac_trace.py --run`、`ac_trace.py --verify-chain` 與獨立唯讀 Codex R2 審查。

## 4. 環境設定（嚴禁寫入密碼或 Token）
- 公開模式執行固定設定 `PYTHONDONTWRITEBYTECODE=1 KEV_HARNESS_PRIVATE_DIR="" PYTHONPATH=src`，並以 `config/roots.json` 指向本地唯讀 `@workflow`（`10e02df3b0f1a52b958e9f4756825cf8e5e51320`）。
