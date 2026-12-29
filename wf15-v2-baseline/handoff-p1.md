# 交接紀錄：wf15-v2-baseline-p1-code-units-v2

- **一句話結論**：R3 修正已提交並推送（受審 SHA：`0188f7ec606165f3653608553a090c11765c6625`），B1/B2 當前視窗溢位漏行與 B3 `KEVV2_S03_2` 雙次完整 repo 快照均已解完並通過完整驗收，待 R3 獨立審查。
- **關鍵事實**：
  1. **變更檔案**：`src/kevh/dataset/sources.py`、`data/public/train.jsonl`、`data/public/manifest.json`、`tests/test_wf15_v2_baseline_bdd.py`（未改 `docs/acceptance/*`，`test_wf15_v2_baseline_bdd.py` 斷言 65 → 86 條、零刪除）。
  2. **B1/B2/B3 實測**：`pytest -p no:cacheprovider tests/test_wf15_v2_baseline_bdd.py -v` → `7 passed`（含 R2 反例 A、反例 B、17 行短尾及 `KEVV2_S03_2` 兩次獨立 `_snapshot_repo_surface` 零寫入驗證）。
  3. **全套回歸**：`pytest -p no:cacheprovider tests -q` → `626 passed, 106 skipped, 1 warning`。
  4. **公開重現與掃描**：`--public --check` 與 `--check-upstream-drift --json` 皆 exit 0（`drift_detected: false`，`WF-15` train `high_risk_split=4`）；邊界 0 違規（175 檔）、機密 0 發現（174 檔）。
  5. **下一步**：進行獨立唯讀 Codex R3 審查（`eecdffa..0188f7e`）；審查通過後依 4.5–4.7 進行整合驗證與合併。

- **目前狀態**：R3 已提交推送並完成完整驗收，待 R3 獨立審查（分支：`feat/wf15-v2-baseline-p1-code-units-v2`，受審 SHA：`0188f7ec606165f3653608553a090c11765c6625`，完整驗收報告：`workflow-records:wf15-v2-baseline/acceptance-run-p1.md`）
- **基準起點**：`wf15-v2-baseline-base-v1`（`eecdffa2d2a55151e84d4fb9e97809a785a35eae`），紅燈基線：`d6dda87df4a72f015c94b2a64b6f3a5f250690a1`
- **相關連結**：規劃書 `wf15-v2-baseline-plan-v1` ｜ R1 審查 `workflow-records:wf15-v2-baseline/review-p1-r1.md` ｜ R2 審查 `workflow-records:wf15-v2-baseline/review-p1-r2.md`

## 1. 本輪（R3）已做的決定
- **B1/B2 當前視窗補讀與發射條件（`src/kevh/dataset/sources.py:229-263`）**：當本視窗未溢位且 `consumed_end < total`、但 `len(sanitize_text("\n".join(buf).strip())) < min_chars` 時向後延續讀行（遇 `anchor_end_by_start`、超出 `max_chars` 或達 `max_chars` 停並標 `overflowed`）；發射條件涵蓋 `len(snippet) >= min_chars`、`prev_overflowed or overflowed` 且非空，以及已有 `units` 時的檔尾非空短尾段。
- **B3 完整 repo 範圍雙次獨立快照（`tests/test_wf15_v2_baseline_bdd.py:67-88,505-527`）**：新增 `_snapshot_repo_surface(repo_root)` 遞迴雜湊 `repo_root`（僅排除頂層 `.git`、`.venv`、`node_modules`、`vendor`、`.models`、`.private`）並記錄 `repo_root.parent` 頂層項目，分別於 `--check --check-upstream-drift` 與 `--check-upstream-drift --review-out ../escape.json` 呼叫前後比對 `after == before`，保留全部既有斷言。
- **公開資料重建**：重算後 `data/public/train.jsonl` 與 `data/public/manifest.json` 隨 `sources.py` 更新；`source_pin.json` 維持 43 份來源鎖定於 `10e02df3b0f1a52b958e9f4756825cf8e5e51320`，`WF-15` train `high_risk_split` 維持 4 筆（`001`、`005`、`009`、`013`），`test_dataset_pipeline.py` 既有漂移數值無需調整。

## 2. 已驗證／未驗證
- **已驗證**（`PYTHONDONTWRITEBYTECODE=1 KEV_HARNESS_PRIVATE_DIR="" PYTHONPATH=src`，受審 SHA `0188f7ec606165f3653608553a090c11765c6625` 實測）：
  - `ac_trace.py --run`（完整驗收，無 `--cases`/`--regression`）→ exit `0`（7/7 必驗案例通過，見 `acceptance-run-p1.md`）
  - `ac_trace.py --verify-chain` → exit `0`（`v1` 通過）
  - `pytest -p no:cacheprovider tests/test_wf15_v2_baseline_bdd.py -v` → exit `0`（`7 passed`，AST 斷言 44 → 65 → 86，零刪除）
  - `pytest -p no:cacheprovider tests -q` → exit `0`（`626 passed, 106 skipped, 1 warning`）
  - `python -B scripts/build_dataset.py --public --check` → exit `0`（`golden=220, train=120, val=60`）
  - `python -B scripts/build_dataset.py --public --check-upstream-drift --json` → exit `0`（`drift_detected: false`、`public_clean: true`、`leakage_ok: true`）
  - `python -B scripts/check_public_boundary.py` → exit `0`（`0 violations across 175 file(s)`）
  - `python -B scripts/secret_scan.py --root . --exclude "vendor,.models,node_modules,.scratch,.venv,.agent,.remember,.private" --url-allowlist config/secret_url_allowlist.json` → exit `0`（`0 findings across 174 file(s)`）
- **未驗證**：
  - 4.4 獨立唯讀 Codex R3 審查與 4.6／4.7 整合驗證（待本輪審查通過後執行）。

## 3. 下一步
1. 獨立唯讀 Codex 執行 R3 複審（基準 `eecdffa2d2a55151e84d4fb9e97809a785a35eae` → 受審 `0188f7ec606165f3653608553a090c11765c6625`）。
2. R3 審查通過後，整合者依 `git-branch-workflow` 4.5–4.7 執行 squash 合併、`chore(verify)` 整合驗證（完整 `ac_trace.py --run` + `--verify-chain` + 公開回歸）並待使用者確認後合併 `main`。

## 4. 環境設定（嚴禁寫入密碼或 Token）
- 公開模式執行固定設定 `PYTHONDONTWRITEBYTECODE=1 KEV_HARNESS_PRIVATE_DIR="" PYTHONPATH=src`，並以 `config/roots.json` 指向本地唯讀 `@workflow`（`10e02df3b0f1a52b958e9f4756825cf8e5e51320`）。
