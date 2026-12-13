# Handoff: M1 Repo 骨架、節點註冊表與共用規範

- **階段 / 分支**：`kev-harness-p1-m1` (`feat/kev-harness-p1-m1`)
- **基底 SHA**：`96ba66e`
- **完成 HEAD SHA**：`ab5f44a767710c637f77ef84a618796d2d27e086`
- **工作樹**：`/Users/eason/playground/kev-harness-m1`
- **工作樹狀態**：`git status --porcelain` 為空（乾淨）

## 交付檔案（嚴格限於 M1 允許範圍，共 10 檔）
1. `pyproject.toml`：`kevh` 套件定義（`src` layout、`requires-python = ">=3.9"`、零 runtime 外部依賴、optional `dev = ["pytest"]`）。
2. `.gitignore`：涵蓋 `.venv/`、`.scratch/`、`.agent/`、`vendor/`、`.models/`、`node_modules/`、`__pycache__/`、`*.pyc`、`*.egg-info/`、`.pytest_cache/`、`build/`、`dist/`；`.git/info/exclude` 已確認含 `.scratch/` 與 `.agent/`。
3. `config/roots.json`：7 個根目錄別名（`spike06`、`workflow`、`workflow-l0-integ`、`workflow-l0-p3`、`rag-harness`、`ai-harness`、`gas-modules-private`）皆採相對路徑，零本機使用者目錄絕對路徑。
4. `config/thresholds.json`：`{"ece_max": 0.05, "abstain_rate_max": 0.35, "abstain_threshold_range": [0.75, 0.85]}`。
5. `config/nodes.json`：自 `@spike06/data/routing_matrix.json`（SHA-256 `de14d2b15589afe0e79710b0d97432751838ee4ce3baecc89ff1f7f46c3e0c83`）唯讀衍生，共 34 筆（L0=21、L1=11、L2=2 僅 `WF-09` 與 `AH-10`），每筆含 `id`、`project`、`tier`、`primitive`、`threshold`、`token_class`、`fallback`、`source_sha256`。
6. `src/kevh/__init__.py` 與 `src/kevh/registry.py`：提供 `find_repo_root`、`load_nodes`、`l0_nodes`、`l1_nodes`、`l2_nodes`、`node_by_id`、`tier_of`、`load_thresholds`、`load_roots`、`resolve_root`（支援 `KEVH_ROOT_<ALIAS>` 覆寫，Python 3.9.6 與 3.13.18 皆相容）。
7. `scripts/_lib.sh`：Bash 3.2 相容（`set -euo pipefail`），提供 `kevh_repo_root`、`kevh_resolve_root`、`kevh_log_info`、`kevh_log_error`、`kevh_die`（退出碼 0/1/2）。
8. `tests/conftest.py` 與 `tests/test_registry.py`：6 個測試涵蓋節點數與集合、SHA-256 一致性、門檻值、相對路徑與 env 覆寫、`scripts/_lib.sh` 語法與執行。

## 本機虛擬環境
- 已於 `/Users/eason/playground/kev-harness-m1/.venv` 建立 Python 3.13.18 虛擬環境並透過 `uv pip install --python .venv/bin/python -e . pytest`（未產生 `uv.lock`；因沙盒阻擋 PyPI DNS，僅該安裝指令使用 `BypassSandbox: true`）。

## 驗收指令與實測結果（皆於最後一次修改 commit 後執行）
- `.venv/bin/pytest tests/test_registry.py -q`：`6 passed in 0.38s`
- `/opt/homebrew/bin/python3.13 -c "import json;d=json.load(open('config/nodes.json'));assert sum(n['tier']=='L1' for n in d['nodes'])==11"`：exit 0
- `git check-ignore -q .scratch/x`：exit 0
- `bash -n scripts/_lib.sh`：exit 0
- `PYTHONPATH=src /usr/bin/python3 -c "import kevh; assert len(kevh.l1_nodes()) == 11; assert kevh.tier_of('WF-09') == 'L2'; print('py39 ok')"`：輸出 `py39 ok`（Python 3.9.6）
- `git status --porcelain`：無輸出（工作樹乾淨）
