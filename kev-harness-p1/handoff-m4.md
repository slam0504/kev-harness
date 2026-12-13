# Handoff: M4 11 個 L1 節點的黃金評測集與 LoRA 資料整備管線

- **階段 / 分支**：`kev-harness-p1-m4` (`feat/kev-harness-p1-m4`)
- **基底 SHA**：`8595f20`
- **完成 HEAD SHA**：`22d498738bb59deee3d2ff376bfc7168d1194381`
- **工作樹**：`/Users/eason/playground/kev-harness-m4`
- **工作樹狀態**：`git status --porcelain` 為空（乾淨；無 `uv.lock`，未 commit `.venv/` 或 `.scratch/`）
- **Commit Trailers**：`Refs: kev-harness-p1-plan-v1`、`Phase: kev-harness-p1-m4`（`git interpret-trailers --parse` 驗證連續有效）

## 交付檔案（嚴格限於 M4 允許範圍，共 37 檔）
1. `src/kevh/dataset/{__init__,schema,sources,leakage,pipeline}.py`：
   - `schema.py`：標準化 JSONL schema（對齊 `/v1/systemone` 的 `choice` / `noul` / `score` 結構），每筆樣本輸出前強制呼叫 `redline.assert_l1(node_id)`、鎖定 `status: "draft"` 與 `conflict_note: "可能衝突，待核准"`、禁止 `AH-06` 輸出 Finding `C`、為 `Score` 節點（`AH-05`、`GAS-09`）附加 `score_semantics` 明確分離 `score` 與 `answer_confidence`／`entropy_confidence`，並即時引用 `config/secret_patterns.txt` 執行清理與 `secrets.scan_text` 拒收。
   - `sources.py`：僅透過 `registry.resolve_root` 唯讀載入來源檔並計算真實檔案 `source_sha256`，以 Markdown／程式碼結構切片擷取實質摘錄。
   - `leakage.py`：全域與逐節點 `source_sha256` 跨 split 重疊檢查 + AllPairs Prefix Filtering 精確字元 5-gram Jaccard 近重複偵測器（threshold=`0.80`，零假陰性）。
   - `pipeline.py`：支援依 `(source_sha256, extractor_sha256)` 增量快取（預設存於 `.scratch/dataset_cache.json`，無變動跳過重算、單檔變動僅重算受影響節點，產出位元組級冪等），並提供唯讀 `--check` 完整性與新鮮度驗證（不覆寫、不一致回傳 exit 1）。
2. `src/kevh/dataset/extractors/{__init__,_common,wf_01,wf_03,wf_08,wf_12,wf_15,ah_04,ah_05,ah_06,ah_07,gas_08,gas_09}.py`：
   - 11 個獨立 L1 節點萃取器，模組 docstring 明列唯讀來源與確定性標籤規則（無線上模型）。
   - 全數從 `@workflow`、`@ai-harness`、`@gas-modules-private` 共 **87 個互不重複的真實唯讀檔案**（87 個獨立 `source_sha256`，全域跨 split 完全互斥）取材，涵蓋正例、負例與邊界例及繁體中文領域詞彙（`PCCES`、`請款鎖 fence`、`Finding A/B/C`、`Ragic` 等）。
3. `scripts/build_dataset.py`：Python 3.9+ 與 3.13 標準庫 CLI，支援預設增量建置、`--check`（唯讀驗證）、`--no-cache`、`--output-root`、`--cache-path`、`--json`。
4. `data/golden/{AH-04,AH-05,AH-06,AH-07,GAS-08,GAS-09,WF-01,WF-03,WF-08,WF-12,WF-15,all}.jsonl` 與 `data/lora/{train,val}.jsonl`：
   - 總計 **897 筆**（`golden`: **497**、`train`: **265**、`val`: **135**）；11 個 L1 節點各自 `golden` 達 **44–48 筆**（皆 `>= 40`），零 L0/L2 節點。
5. `reports/dataset-validation.json`：完整記錄逐節點 split 筆數、標籤與案例類型分布、`source_sha256` 覆蓋率 `1.0`、`draft` 與 `conflict_note` 覆蓋率 `1.0`、`finding_c_count = 0`、`secret_scan_findings = 0`、跨 split `source_sha256` 重疊 `0`、近重複跨 split 重疊 `0`（最大跨 split 相似度 `0.70`），以及假設 **A3** 明文揭露與 43 條 `draft` ruling 狀態揭露。
6. `tests/test_dataset_pipeline.py` 與 `tests/fixtures/dataset/{leak_source_hash,leak_near_duplicate}.jsonl`：9 項自動化驗收測試，涵蓋 11 節點完整性、100% 雜湊與 `draft` 標註、L0/L2 與 `AH-06` Finding `C` 拒收、Score 語意分離、負例 fixture 驗證跨 split 雜湊與近重複攔截、機密／路徑淨空、A3 揭露、增量快取冪等與單節點選擇性重算，以及 `--check` 竄改偵測。

## 驗收指令與實測結果（commit `22d498738bb59deee3d2ff376bfc7168d1194381`）
- `/opt/homebrew/bin/python3.13 scripts/build_dataset.py`：exit 0（`11 L1 nodes, total=897 (golden=497, train=265, val=135), hash_overlaps=0, near_dups=0`；二次執行 `recomputed=0, cached=11`）
- `/opt/homebrew/bin/python3.13 scripts/build_dataset.py --check`：exit 0（Python 3.13.18 與系統 Python 3.9.6 皆通過）
- `.venv/bin/pytest tests/test_dataset_pipeline.py -v`：`9 passed in 32.03s`（全套 `.venv/bin/pytest -q`：`102 passed in 26.02s`）
- `python3 scripts/secret_scan.py --root data`：exit 0（`0 findings across 14 file(s)`）
- `python3 scripts/secret_scan.py --root reports`：exit 0（`0 findings across 1 file(s)`）
- `python3 scripts/secret_scan.py --root . --exclude vendor,.models,node_modules,.scratch,.venv`：exit 0（`0 findings across 54 file(s)`）
- `bash scripts/check_readonly.sh compare ../workflow-records/kev-harness-p1/ro-baseline-pre-m1-v2.json`：exit 0（`4 repo(s) match baseline`）
- `git status --porcelain`：無輸出（工作樹乾淨）
