# Handoff: M4 11 個 L1 節點的黃金評測集與 LoRA 資料整備管線（r2 修正版）

- **階段 / 分支**：`kev-harness-p1-m4` (`feat/kev-harness-p1-m4`)
- **基底 SHA**：`8595f2068f03ef36b55495daf016fd2697cfd9ae`
- **r1 受審 SHA**：`22d498738bb59deee3d2ff376bfc7168d1194381`
- **r2 完成 HEAD SHA**：`482b972e01e8f1c547a1ad435c241854609a4101`
- **工作樹**：`/Users/eason/playground/kev-harness-m4`
- **工作樹狀態**：`git status --porcelain` 為空（乾淨；無 `uv.lock`，未 commit `.venv/` 或 `.scratch/`）
- **Commit Trailers**：`Refs: kev-harness-p1-plan-v1`、`Phase: kev-harness-p1-m4`（`git interpret-trailers --parse` 驗證連續有效）

## r2 修正摘要（回應 `audit-m4-r1.md` B1、B2 與建議項）
1. **徹底消除 B1（序號依賴標籤與規則不一致）**：
   - 全部 11 個萃取器（含 `ah_05.py`、`gas_09.py`）徹底移除 `idx` / `target_bucket` / `bucket` 對標籤的影響，統一對外暴露純確定性 `classify_state(state)`（Score 節點另提供 `classify_pair(unit, target)`），標籤 100% 僅由模型可見 `state` 與模組文件明訂規則決定。
   - 透過 `_common.py` 的 `select_stratified_candidates` 對真實來源候選做自然分層抽樣（`AH-05` 與 `GAS-09` 各於 `golden=48 / train=24 / val=12` 自然取得完全平衡的 `0/1/2/3` 分佈），897 筆資料經逐筆獨立核對**零規則違規**。
2. **徹底消除 B2（固定判斷情境跨 split 洩漏 + 字面答案洩漏）**：
   - 盤點並重寫全部 11 個萃取器，移除跨 `train`/`val`/`golden` 共用的固定假設情境模板：9 個 choice/noul 節點改採 `source_role="direct_decision_excerpt"` 直接以各 split 互斥真實來源段落作為 `decision_core`；2 個 score 節點（`AH-05`、`GAS-09`）改採 `source_role="paired_target_and_excerpt"` 並以 `SPLIT_QUERY_BANKS` / `SPLIT_BDD_TARGETS` 確保查詢與目標 BDD 情境在 `golden`/`train`/`val` 之間完全互斥。
   - 每筆樣本新增 `scenario_group_id`、`decision_core` 與 `source_role` 欄位；在 `schema.py` 新增 `check_answer_leakage()` 硬守門，確保 `AH-06` 的 `state` 零 `Finding A/B/C`、`A/B/C 類`、`分類 A/B/C`、`review_impact: C`、`draft_conflict` 與固定 B 類前綴，`AH-04` 的 `state` 零字面技能 ID slug 洩漏（`answer_leak_count = 0`、`finding_c_count = 0`）。
3. **強化 `leakage.py` 兩層防洩漏與自動化回歸測試**：
   - `leakage.py` 同時執行四項跨 split 檢查：`source_sha256` 重疊（`0`）、`scenario_group_id` 重疊（`0`）、整段 `state` 近重複（`0`，最大相似度 `0.6207`）、核心判斷情境 `decision_core` 與剝除背景摘錄之情境欄位精確／近重複（`0`，最大相似度 `0.5625`）。
   - 新增負例 fixture `tests/fixtures/dataset/leak_decision_core.jsonl`（不同 `source_sha256`、不同長背景摘錄使全 state 相似度低於 0.80，但判斷情境相同，驗證 `check_decision_core_leakage` 與 `check_all_leakage` 確實攔截失敗）與 `tests/fixtures/dataset/leak_scenario_group.jsonl`。
   - `tests/test_dataset_pipeline.py` 擴充至 12 項測試，新增 B1 序號不變性與全量逐筆獨立規則核對、`AH-06`/`AH-04` 零答案字面洩漏斷言、B2 核心情境負例攔截，以及全部 11 節點獨立手工預期答案單元測試。

## 交付檔案（嚴格限於 M4 允許範圍，本輪異動 34 檔）
- `src/kevh/dataset/{schema,leakage,pipeline}.py`
- `src/kevh/dataset/extractors/{_common,wf_01,wf_03,wf_08,wf_12,wf_15,ah_04,ah_05,ah_06,ah_07,gas_08,gas_09}.py`
- `scripts/build_dataset.py`
- `data/golden/{AH-04,AH-05,AH-06,AH-07,GAS-08,GAS-09,WF-01,WF-03,WF-08,WF-12,WF-15,all}.jsonl`、`data/lora/{train,val}.jsonl`
- `reports/dataset-validation.json`（含假設 A3 與 `source_role_disclosure` 明文揭露）
- `tests/test_dataset_pipeline.py`、`tests/fixtures/dataset/{leak_decision_core,leak_scenario_group}.jsonl`

## 驗收指令與實測結果（commit `482b972e01e8f1c547a1ad435c241854609a4101`）
- `/opt/homebrew/bin/python3.13 scripts/build_dataset.py`（二次執行）：exit 0（首次 `recomputed=11, cached=0`，二次 `recomputed=0, cached=11`；`total=897 (golden=497, train=265, val=135), hash_overlaps=0, group_overlaps=0, near_dups=0, core_dups=0`）
- `/opt/homebrew/bin/python3.13 scripts/build_dataset.py --check` 與 `python3 scripts/build_dataset.py --check`：皆 exit 0
- `.venv/bin/pytest tests/test_dataset_pipeline.py -v`：**12 passed in 21.81s**
- `python3 scripts/secret_scan.py --root data`：exit 0（`0 findings across 14 file(s)`）
- `python3 scripts/secret_scan.py --root reports`：exit 0（`0 findings across 1 file(s)`）
- `python3 scripts/secret_scan.py --root . --exclude vendor,.models,node_modules,.scratch,.venv`：exit 0（`0 findings across 56 file(s)`）
- `bash scripts/check_readonly.sh compare ../workflow-records/kev-harness-p1/ro-baseline-pre-m1-v2.json`：**exit 1（外部環境異動，非本 Builder 寫入）**：
  - `rag-harness`、`external/ai-harness`、`external/gas-modules-private` 三個唯讀專案完全符合 `ro-baseline-pre-m1-v2.json`。
  - `workflow` HEAD 由 `cf3a6bcb520460225ff2e2b77af18ead21ba0102` 變更為 `c32019f5c317db0645e8f34ab0ab4869c3d38b0d`（另一獨立工作流於 `2026-12-13 19:50:45 +0800` 合併 `feat/workflow-l0-gates` 進 `workflow/main` 並推送 `origin/main`；本 Builder 全程未對四個唯讀專案做任何寫入，亦未修改基準檔，請整合者依流程核實並更新唯讀基準）。
- `git status --porcelain`：無輸出（工作樹乾淨）
