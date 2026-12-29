# 實作規劃書：WF-15 程式碼視窗截斷修正與公開 v2 基準升版（`wf15-v2-baseline`）

- **目標倉庫**：`kev-harness`
- **整合分支**：`feat/wf15-v2-baseline`（基準 tag：`wf15-v2-baseline-base-v1`，規劃 tag：`wf15-v2-baseline-plan-v1`）
- **驗收規格**：`docs/acceptance/wf15-v2-baseline.md`（commit `eecdffa2d2a55151e84d4fb9e97809a785a35eae`）
- **核准紀錄**：`workflow-records:wf15-v2-baseline/acceptance-approval-v1.md`
- **票號／Refs**：`wf15-v2-baseline-plan-v1`

## 階段拆分（單一低耦合批次階段 `p1`）

### Phase `p1`：`feat/wf15-v2-baseline-p1-code-units-v2`
- **允許開始條件**：`wf15-v2-baseline-base-v1` 已建立且 `ac_trace.py --verify-chain` 通過。
- **負責案例 ID**：
  - 新增（須先留 `--red` 紅燈證據）：`KEVV2_S01_1`、`KEVV2_S01_2`、`KEVV2_S01_3`、`KEVV2_S02_1`、`KEVV2_S03_1`
  - 既有回歸：`KEVV2_S02_2`、`KEVV2_S03_2`
- **允許修改檔案**：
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
  - `data/public/README.md`
  - `data/public/source_pin.json`
  - `docs/acceptance/wf15-v2-baseline.tests.md`
  - `tests/test_wf15_v2_baseline_bdd.py`
  - `tests/test_dataset_pipeline.py`
  - `tests/test_split_integration.py`
- **禁止事項**：
  - 嚴禁修改 `.private/*` 或外部倉庫 `@workflow`。
  - 嚴禁於公開檔案寫入本機絕對路徑、機密或 `config/public_boundary.json` 禁用詞彙。
- **完成條件與驗證指令**：
  1. 紅燈前測試 commit 附 `Phase: wf15-v2-baseline-p1` trailer，並以 `ac_trace.py --red KEVV2_S01_1 KEVV2_S01_2 KEVV2_S01_3 KEVV2_S02_1 KEVV2_S03_1 --phase wf15-v2-baseline-p1` 留下 `red-p1.md`。
  2. 完整驗收通過：`PYTHONDONTWRITEBYTECODE=1 python3 ../workflow/bdd-acceptance/tools/ac_trace.py --run`（禁用 `--cases` 與 `--regression`）＋ `ac_trace.py --verify-chain`。
  3. 公開模式全套回歸通過：`PYTHONDONTWRITEBYTECODE=1 KEV_HARNESS_PRIVATE_DIR="" .venv/bin/pytest tests -q`、`build_dataset.py --public --check`、`build_dataset.py --public --check-upstream-drift --json`、`check_public_boundary.py`、`secret_scan.py`。
  4. 獨立唯讀 Codex 審查通過（涵蓋 `bdd-acceptance` v4 七項 + v5 六項）。
