# Handoff: M3 安全護欄：L0/L2 紅線、機密掃描、唯讀防護

- **階段 / 分支**：`kev-harness-p1-m3` (`feat/kev-harness-p1-m3`)
- **基底 SHA**：`821741d`
- **完成 HEAD SHA**：`ea79f6a7103457e96cc98f1cc121299af568b353`（r1 審查基線 `ed7a20487c1ce87f1b49370a2989c96df4c78fd7` + r2 阻塞項 B1 修正）
- **工作樹**：`/Users/eason/playground/kev-harness-m3`
- **工作樹狀態**：`git status --porcelain` 為空（乾淨；無 `uv.lock`，未 commit `.venv/` 或 `.scratch/`）

## 交付檔案（嚴格限於 M3 允許範圍，共 8 檔）
1. `src/kevh/redline.py`：定義 `RedlineViolation(ValueError)`、`assert_l1(node_id)`（透過 `registry.tier_of(node_id)` 拒絕全部 21 個 L0、2 個 L2 `WF-09`/`AH-10` 及任何未知／無效節點，僅 11 個 L1 節點通過並回傳節點物件）、`scan_text_for_l0_terms(text)`（涵蓋 `permission`/`payment`/`state`/`lock`/`hash`/`approved`、GAS 符號 `enforceActionPermission_`/`M8_ACTION_PERM_MAP`/`M09_CWR2_`/`_m09AcquireClaimWriteFence_`/`deleteDatabase`/`objectStore.clear` 與高風險中文關鍵字）與 `assert_no_l0_terms(text)`。r2 將所有英文關鍵字與 GAS 符號規則自 Unicode `\b` 改為 ASCII 詞界 `(?<![A-Za-z0-9_])...(?![A-Za-z0-9_])`（`M09_CWR2_` 與 `objectStore.clear(` 套用前詞界），解決中英緊接漏判。
2. `config/secret_patterns.txt`：完整本地化 `external/ai-harness/setup/check-lib/patterns.txt` 全部 16 條規則，補齊 Google Spreadsheet/Drive ID、GitHub/Google/HF/API Token、私鑰、JWT、email、台灣手機／市話、`https?://` URL、本機絕對路徑與 `query-ruling` 禁用詞（`SEC001`–`SEC005` 共 32 條規則）。
3. `src/kevh/secrets.py` 與 `scripts/secret_scan.py`：Python 3.9+ 與 3.13 標準庫實作，提供 `--root`、`--exclude`、`--patterns`、`--url-allowlist`（預設嚴格攔截所有 URL）、`--json`；退出碼 `0` 乾淨、`1` 違規、`2` 用法／設定錯誤；自動排除 `.git`（含 worktree `.git` 指標檔）、`__pycache__`、`.pytest_cache`、`*.egg-info` 與使用中的規則定義檔本身。
4. `scripts/check_readonly.sh`：Bash 3.2 相容（`source scripts/_lib.sh`）搭配 Python 3.9+ 標準庫引擎，提供 `snapshot <out.json> [--force] [--repos-json <json>]` 與 `compare <baseline.json> [--repos-json <json>]`；預設拒絕覆寫既有基準檔（exit 1）；嚴格對齊 `ro-baseline-pre-m1-v2.json` `schema_version: 2`（以 `git status --porcelain=v1 -uall -z`、遞迴展開目錄逐檔計算 SHA-256、絕不輸出 `"DIR"` 佔位符；非 git 目錄嚴格以 `.git` + `show-toplevel` 判定 `is_git: false` 並計算 `file_hashes`）。
5. `tests/test_redline.py`：驗證全部 21 個 L0、2 個 L2 與 10 種無效／未知節點均丟 `RedlineViolation`，全部 11 個 L1 節點通過，以及 20 筆既有 L0 語意正例、6 筆指定英文詞中英緊接回歸測試（`"請檢查<term>後執行"`）、6 筆 GAS 符號中英緊接測試，與 7 筆乾淨反例（含 `"請檢查statement與block和clock"` 等非紅線詞中英緊接負例）。
6. `tests/test_secret_scan.py`：動態組裝 21 類假機密／PII／URL／路徑／禁用詞並寫入 `.scratch/` 驗證 exit 1、乾淨檔與 SHA-256 通過 exit 0、檔案級 URL allowlist 嚴格行為、`--exclude`／錯誤參數 exit 2，及全 repo 在 Python 3.9 與 3.13 自掃 exit 0。
7. `tests/test_check_readonly.py`：於 `.scratch/` 建立假 git 與非 git repo，覆蓋 shell 語法、乾淨快照比對、HEAD 變更、既有 dirty tracked 檔二次修改（porcelain 不變）、未追蹤 `.agent/` 目錄與巢狀子 repo 內檔案修改（零 `"DIR"` 佔位符）、非 git 目錄異動、未帶 `--force` 拒覆寫、schema/用法錯誤（exit 2），以及真實比對 `../workflow-records/kev-harness-p1/ro-baseline-pre-m1-v2.json` 通過（exit 0）。

## 本機虛擬環境
- 已於 `/Users/eason/playground/kev-harness-m3/.venv` 離線建立 Python 3.13.18 虛擬環境（`uv venv --python /opt/homebrew/bin/python3.13 .venv && uv pip install --offline --python .venv/bin/python -e . pytest`，未產生 `uv.lock`）。

## 驗收指令與實測結果
### r2（針對 B1 修正後工作內容，commit `ea79f6a7103457e96cc98f1cc121299af568b353`）
- `.venv/bin/pytest tests/test_redline.py tests/test_secret_scan.py tests/test_check_readonly.py -v`：`87 passed in 5.06s`
- `python3 scripts/secret_scan.py --root . --exclude vendor,.models,node_modules,.scratch,.venv`：exit 0（`0 findings across 17 file(s)`）
- `bash scripts/check_readonly.sh compare ../workflow-records/kev-harness-p1/ro-baseline-pre-m1-v2.json`：exit 0（`4 repo(s) match baseline`）
- B1 複現指令（`PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src .venv/bin/python -c '...scan_text_for_l0_terms("請檢查"+t+"後執行")...'`）：exit 0（`missed: []`）
- `git status --porcelain`：無輸出（工作樹乾淨）

### r1 紀錄（`ed7a20487c1ce87f1b49370a2989c96df4c78fd7`）
- `/opt/homebrew/bin/python3.13 scripts/secret_scan.py --root . --exclude vendor,.models,node_modules,.scratch,.venv`：exit 0（Python 3.13.18，`0 findings across 17 file(s)`）
- `bash -n scripts/check_readonly.sh`：exit 0
