# 規劃書：sec003-decimal-fp（SEC003 台灣手機正則排除小數誤報）

- 票號／規劃基準：`sec003-decimal-fp-plan-v1`
- 驗收規格：`docs/acceptance/sec003-decimal-fp.md`（commit `110feb7267ad02cc75f745735da5db356a6197b5`）
- 核准紀錄：`workflow-records:sec003-decimal-fp/acceptance-approval-v1.md`（v1，已通過 `--verify-chain`）
- 整合分支：`feat/sec003-decimal-fp`（worktree：`../kev-harness-sec003-fp`）

## 階段切分（單階段批次實作與送審）

### 階段 `sec003-decimal-fp-p1`
- **分支**：`feat/sec003-decimal-fp-p1-regex-fix`（worktree：`../kev-harness-sec003-fp-p1`）
- **起點**：`sec003-decimal-fp-base-v1`
- **允許修改檔案**：
  - `config/secret_patterns.txt`（僅第 34 行純 10 碼台灣手機正則，補上 `(?<![0-9]\.)` 排除十進位小數前綴）
  - `docs/acceptance/sec003-decimal-fp.tests.md`
  - `tests/test_sec003_decimal_fp_bdd.py`
- **負責案例 ID**：`KEVS3_S01_1`、`KEVS3_S01_2`、`KEVS3_S02_1`、`KEVS3_S02_2`、`KEVS3_S03_1`（其中 `KEVS3_S01_1`、`KEVS3_S01_2`、`KEVS3_S03_1` 為 `新增`，須先建立紅燈證據）
- **驗證指令**：
  - `ac_trace.py --verify-chain` + `ac_trace.py --run`（完整 5/5 通過）
  - `scripts/secret_scan.py --root . --exclude "vendor,.models,node_modules,.scratch,.venv,.agent,.remember,.private" --url-allowlist config/secret_url_allowlist.json`
  - `scripts/check_public_boundary.py`
  - `KEV_HARNESS_PRIVATE_DIR="" PYTHONPATH=src .venv/bin/pytest -p no:cacheprovider tests -q`
