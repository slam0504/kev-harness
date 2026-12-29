# 交接紀錄：wf15-v2-baseline-p1-code-units-v2

- **一句話結論**：R4 修正已提交並推送（受審 SHA：`3ecb3d166d0daf9d17abbe618106713c550276f1`），解完 R3 阻塞 B1（函式錨點交界與截斷錨點覆蓋邊界）與建議 S1（精確註記快照邊界），完成完整驗收待 R4 獨立審查。
- **關鍵事實**：
  1. **變更檔案**（均在 `/Users/eason/playground/kev-harness-wf15-v2-p1`）：`src/kevh/dataset/sources.py`、`tests/test_wf15_v2_baseline_bdd.py`、`data/public/train.jsonl`、`data/public/manifest.json`（未改 `docs/acceptance/*`，`test_wf15_v2_baseline_bdd.py` 斷言 86 → 96 條、零刪除；無未追蹤殘留檔）。
  2. **B1 實測**：`pytest -p no:cacheprovider tests/test_wf15_v2_baseline_bdd.py -v` → `7 passed`（含 7 vs 8 函式錨點對照測試及 8 錨點單一函式截斷尾行防回歸測試，L1–L16 與 L6 權限訊號均保留並判為 `high_risk_split`）。
  3. **全套回歸**：`pytest -p no:cacheprovider tests -q` → `626 passed, 106 skipped, 1 warning`。
  4. **公開重現與掃描**：`--public --check` 與 `--check-upstream-drift --json` 皆 exit 0（`drift_detected: false`，`WF-15` train `high_risk_split=4`，43 份來源鎖定 `10e02df3b0f1a52b958e9f4756825cf8e5e51320`）；邊界 0 違規（175 檔）、機密 0 發現（174 檔）。
  5. **下一步**：進行獨立唯讀 Codex R4 審查（`eecdffa..3ecb3d1`）；通過後依 4.5–4.7 執行整合驗證與合併。

- **目前狀態**：R4 已提交推送並完成完整驗收，待 R4 獨立審查（分支：`feat/wf15-v2-baseline-p1-code-units-v2`，受審 SHA：`3ecb3d166d0daf9d17abbe618106713c550276f1`，完整驗收報告：`workflow-records:wf15-v2-baseline/acceptance-run-p1.md`）
- **基準起點**：`wf15-v2-baseline-base-v1`（`eecdffa2d2a55151e84d4fb9e97809a785a35eae`），紅燈基線：`d6dda87df4a72f015c94b2a64b6f3a5f250690a1`
- **相關連結**：規劃書 `wf15-v2-baseline-plan-v1` ｜ R1 審查 `workflow-records:wf15-v2-baseline/review-p1-r1.md` ｜ R2 審查 `workflow-records:wf15-v2-baseline/review-p1-r2.md` ｜ R3 審查 `workflow-records:wf15-v2-baseline/review-p1-r3.md`

## 1. 本輪（R4）已做的決定
- **B1 函式錨點實際覆蓋邊界與 `stopped_at_anchor` 發射條件（`src/kevh/dataset/sources.py:184-292`）**：
  - 在 `len(anchors) >= 8` 區塊為每個已發射函式錨點以整行累加規則計算實際完整容納於 `max_chars` 內的最後一行 `fit_end`（單行超長時 `fit_end = ctx_start`），存入 `anchor_covered_end[ctx_start] = max(anchor_covered_end.get(ctx_start, 0), fit_end)`，避免被 `max_chars` 截斷的函式尾行誤計為已覆蓋。
  - 在 `len(units) < 24` 補充視窗迴圈中，若 `start` 落於任一 `[s, end]`（`anchor_covered_end`）則重置 `prev_overflowed = False` 並跳至 `max(start + 1, max(covered_ends) + 1)`；主迴圈與補讀 `while` 迴圈遇到 `line_no in anchor_covered_end`（或 `next_line_no in anchor_covered_end`）時設 `stopped_at_anchor = True` 並 `break`；發射條件加入 `(prev_overflowed or overflowed or stopped_at_anchor) and bool(snippet)`，保留錨點前非空短段並維持 `prev_overflowed = overflowed`。
- **B1 對照測試與防回歸（`tests/test_wf15_v2_baseline_bdd.py:214-273`）**：
  - 於 `KEVV2_S01_1` 新增 7 與 8 個函式錨點對照組（`#7() { :; }` vs `f7() { :; }`），驗證兩組皆產出 L1–L16 視窗、保留 `echo 聚焦權限邊界檢查`、視窗長度 `<= 400`，且 `wf_15.build_candidate` 均產出 `>= 1` 筆 `high_risk_split` 並含 `權限` 訊號。
  - 新增 8 錨點單一函式超出 `max_chars` 截斷尾行測試（`f0()` 前 5 行累計 > 395 字元、第 6 行為 `echo 聚焦權限邊界檢查`），驗證第 6 行起之補充視窗補回該行並判為 `high_risk_split`。
- **S1 快照涵蓋範圍精確註解（`tests/test_wf15_v2_baseline_bdd.py:579-590`）**：
  - 更新 `KEVV2_S03_2` 兩條 `_snapshot_repo_surface` 斷言之 `# AC-ASSERT` 註解，明確記載快照範圍為：repo 排除 6 個頂層目錄（`.git`、`.venv`、`node_modules`、`vendor`、`.models`、`.private`）、父目錄僅比對頂層項目名稱（不比對既有檔案內容），且前後快照不監測子程序執行期間建立後再自刪的暫存檔。
- **公開資料重建**：使用修正後 `sources.py` 自 `@workflow` `10e02df3b0f1a52b958e9f4756825cf8e5e51320` 重建 `data/public/`，`data/public/train.jsonl` 與 `data/public/manifest.json` 已更新；`source_pin.json` 維持 43 份來源鎖定，`WF-15` train `high_risk_split` 維持 4 筆（`WF-15-train-001`、`005`、`009`、`013`），`test_dataset_pipeline.py` 與 `test_split_integration.py` 無需調整。

## 2. 已驗證／未驗證
- **已驗證**（`PYTHONDONTWRITEBYTECODE=1 KEV_HARNESS_PRIVATE_DIR="" PYTHONPATH=src`，受審 SHA `3ecb3d166d0daf9d17abbe618106713c550276f1` 實測）：
  - `ac_trace.py --run`（完整驗收，無 `--cases`/`--regression`）→ exit `0`（7/7 必驗案例通過，見 `acceptance-run-p1.md`）
  - `ac_trace.py --verify-chain` → exit `0`（`v1` 通過）
  - `pytest -p no:cacheprovider tests/test_wf15_v2_baseline_bdd.py -v` → exit `0`（`7 passed`，AST 斷言 96 條、零刪除）
  - `pytest -p no:cacheprovider tests -q` → exit `0`（`626 passed, 106 skipped, 1 warning`）
  - `python -B scripts/build_dataset.py --public --check` → exit `0`（`golden=220, train=120, val=60`）
  - `python -B scripts/build_dataset.py --public --check-upstream-drift --json` → exit `0`（`drift_detected: false`、`public_clean: true`、`leakage_ok: true`）
  - `python -B scripts/check_public_boundary.py` → exit `0`（`0 violations across 175 file(s)`）
  - `python -B scripts/secret_scan.py --root . --exclude "vendor,.models,node_modules,.scratch,.venv,.agent,.remember,.private" --url-allowlist config/secret_url_allowlist.json` → exit `0`（`0 findings across 174 file(s)`）
- **未驗證**：
  - 4.4 獨立唯讀 Codex R4 審查與 4.5–4.7 整合驗證（待本輪審查通過後執行）。

## 3. 下一步
1. 獨立唯讀 Codex 執行 R4 複審（基準 `eecdffa2d2a55151e84d4fb9e97809a785a35eae` → 受審 `3ecb3d166d0daf9d17abbe618106713c550276f1`）。
2. R4 審查通過後，整合者依 `git-branch-workflow` 4.5–4.7 執行 squash 合併、`chore(verify)` 整合驗證（完整 `ac_trace.py --run` + `--verify-chain` + 公開回歸）並待使用者確認後合併 `main`。

## 4. 環境設定（嚴禁寫入密碼或 Token）
- 公開模式執行固定設定 `PYTHONDONTWRITEBYTECODE=1 KEV_HARNESS_PRIVATE_DIR="" PYTHONPATH=src`，並以 `config/roots.json` 指向本地唯讀 `@workflow`（`10e02df3b0f1a52b958e9f4756825cf8e5e51320`）。
