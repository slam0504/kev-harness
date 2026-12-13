# Handoff: M6.5 對齊上游 workflow/main 合併後之 roots.json 別名

- **階段 / 分支**：`kev-harness-p1-m6-5` (`feat/kev-harness-p1-m6-5`)
- **基底 SHA**：`e8d42b1d0c998cff0c201cc005de61ce21d45a65`
- **完成 HEAD SHA**：`483c970b36fcd9b2b9a835fc8e199dce49ae4301`
- **工作樹**：`/Users/eason/playground/kev-harness-m6-5`
- **工作樹狀態**：`git status --porcelain` 為空（乾淨）

## 交付檔案（嚴格限於 M6.5 允許範圍，共 2 檔）
1. `config/roots.json`：將已合併至 `workflow/main`（`c32019f`）的舊暫存別名 `workflow-l0-integ` 與 `workflow-l0-p3` 改指向 `../workflow`（全相對路徑、零本機絕對路徑）。
2. `tests/test_registry.py`：於 `test_roots_have_no_users_prefix_and_resolve` 補充斷言 `len(roots) == 7`、兩個舊別名皆為 `../workflow` 且與 `workflow` 解析至同一存在目錄。

## 本機虛擬環境
- 已於 `/Users/eason/playground/kev-harness-m6-5/.venv` 建立 Python 3.13.18 虛擬環境並透過 `uv pip install --offline --python .venv/bin/python -e . pytest` 安裝（未產生 `uv.lock`）。

## 驗收指令與實測結果（皆於最後一次 commit 後執行）
- `.venv/bin/pytest tests/test_registry.py -v`：`6 passed in 0.18s`
- `python3 scripts/secret_scan.py --root config`：`[OK] Secret scan passed: 0 findings across 3 file(s).`
- `bash scripts/check_readonly.sh compare ../workflow-records/kev-harness-p1/ro-baseline-pre-m1-v3.json`：`[OK] Readonly check passed: 4 repo(s) match baseline.`
- `git status --porcelain`：無輸出（工作樹乾淨）
