# Handoff: M4 11 個 L1 節點的黃金評測集與 LoRA 資料整備管線（r10 修正版）

- **階段 / 分支**：`kev-harness-p1-m4` (`feat/kev-harness-p1-m4`)
- **基底 SHA**：`8595f2068f03ef36b55495daf016fd2697cfd9ae`
- **r1 受審 SHA**：`22d498738bb59deee3d2ff376bfc7168d1194381`
- **r2 受審 SHA**：`482b972e01e8f1c547a1ad435c241854609a4101`
- **r3 受審 SHA**：`aac5b5f60fca70e6bbb1fb7d4640604ba1486422`
- **r4 受審 SHA**：`5f168248344434d1b7cf220461400b6453f4f900`
- **r5 受審 SHA**：`5bf2a454d25ef7f26c5f04f0b573649356e949a5`
- **r6 受審 SHA**：`5c6f695f371c9d6b3fa03a77b218a0a742e14d08`
- **r7 受審 SHA**：`308546c768d3abb77f62f8dbdf8ed34a2945a914`
- **r8 受審 SHA**：`9b8cc98f7d4fe4b91a522fda1f47a46d4bdfe9c0`
- **r9 受審 SHA**：`3e21a8c4e70e52db22a721c055fa27df69db09df`
- **r10 完成 HEAD SHA**：`04b410c9ea01d6a6b31b33a943ee641526d67f5b`
- **工作樹**：`/Users/eason/playground/kev-harness-m4`
- **工作樹狀態**：`git status --porcelain` 為空（乾淨；無 `uv.lock`，未 commit `.venv/` 或 `.scratch/`）
- **Commit Trailers**：`Refs: kev-harness-p1-plan-v1`、`Phase: kev-harness-p1-m4`（`git interpret-trailers --parse` 驗證連續有效）

## r10 修正摘要（根治 `audit-m4-r9.md` 唯一阻塞項 B11 與建議項）
1. **根治 B11（`ah_06.py` 辨識操作入口／編輯範圍擴充語意，消除同 Build 重複摘要並逐筆核淨全部 `A` 類樣本）**：
   - 更新 `src/kevh/dataset/extractors/ah_06.py`：
     - **補齊操作入口與能力擴充規則**：於 `UX_INTERACTION_SIGNALS` 補上 `入口`、`操作能力`、`編輯範圍`、`顯示邏輯`；於 `UX_CHANGE_VERBS` 補上 `擴充`、`開啟`（同步於 `_UX_NEGATED_VERB_RE` 排除否定前綴）；於 `UX_COMPOUND_PHRASES` 補上 `入口擴充`、`入口新增`、`新增入口`、`開放編輯`、`開放操作`、`窄幅開啟`、`改inline可編輯`、`inline編輯範圍擴充`、`範圍的暫時性擴充`、`列鎖定`、`移除獨立panel`、`移除獨立內部處理panel`、`顯示邏輯調整`、`改顯示`、`逃逸機制`、`打勾功能`、`可留空`、`留空自動挑`、`UI重做`、`視覺重做`、`改唯讀`、`改一行式`；新增 `_UX_ENTRY_EXPANSION_RE`（`原僅…可用`、`原無…入口`、`恢復…入口`、`也能編輯…`、`不再全域擋住編輯`），並移除會誤把 `#124` 後端空值防呆判為 `B` 之單獨複合詞 `加守門`（保留於 `UX_CHANGE_VERBS` 搭配面向使用者目標使用）及過度寬鬆之 `_TABLE_ROW_PURE_CSS_VERDICT_RE` 中 `UI文字與輸入框樣式調整` 分支（保留純 CSS 排版／欄寬／表頭修補守門）。
     - **確認 Build #37 雙處一致判 `B` 且 `golden` 無同 Build 重複**：實測 `build-changelog-127-triage.md` 第 307 行（「編輯(F03)簽核日期功能之入口擴充(原僅無合約單可用)，後端邏輯不變」）與第 197 行詳細段均判 `("B", "positive", "AH06_R2_FINDING_B_UX_CHANGE")`（「後端邏輯不變」絕不抵銷前端新增操作入口）；`_build_golden_candidates` 僅取具完整 `原文摘要` 之「表格一」，略過省略 `原文摘要` 且重複 Build ID 之「表格二」，確保 `data/golden/AH-06.jsonl` 零重複 Build ID、零同事件矛盾標籤。
     - **逐筆核查全部 `AH-06` `A` 類樣本（`golden` 15 筆 + `train` 7 筆 + `val` 3 筆）**：
       - `golden` 15 筆 `A` 類：`AH-06-golden-004`（`m08-R015` PDF 頁尾累加迴圈重構）、`008`（`#437` 建單 outbox 背景閉合）、`012`（`#324` IndexedDB 分階段復原 worker）、`016`（`#298` 孤兒髒列重試上限）、`020`（`#265` shadow receipt 不接管既有 UI）、`023`（`#202` 系統管理面板去符號與版次照實更新，零邏輯變更）、`026`（`#80` sync 結束移除進度 banner DOM bug 修復）、`029`（`#19` 員工權限欄位中文名抽至 ScriptProperties 組態化）、`032`（`#457_F6` Trigger 心跳背景排程公平性）、`035`（`#436` 歷史 pending WAL 背景補綁）、`038`（`#323` 原子持久化與有界租約協調）、`041`（`#297` mutation-inflight lane 單一修復 owner）、`043`（`#264` nested callback 遺失導致永久 syncing 修復）、`045`（`#199` 表頭折三行純 CSS 修正）、`047`（`#79` RAGIC pagination `start→offset` bug 修復）——全數確認為純技術缺陷／效能／CSS／底層重構，0 筆含操作方式或入口能力擴充；`train` 7 筆與 `val` 3 筆 `A` 類同樣逐筆確認 0 筆漏判。
2. **解決 Codex 建議項（`src/kevh/dataset/leakage.py:49` 原生納管 `finding_proposal`）**：
   - 於 `src/kevh/dataset/leakage.py` 的 `_EXPLICIT_SCENARIO_KEYS` 加入 `"finding_proposal"`，使 `check_decision_core_leakage` 與 `check_all_leakage` 原生獨立比對 `finding_proposal` 跨 split 精確與近重複（0 重疊）。
3. **補齊 B11 獨立回歸測試（`tests/test_dataset_pipeline.py`）**：
   - 新增 `test_b11_ah06_entry_point_expansion_is_class_b_and_leakage_checks_finding_proposal`：直接以行內原文及實檔讀取驗證 `build-changelog-127-triage.md` 第 307 行與第 197 行均判 `B`，驗證多類操作入口／編輯範圍擴充正例與純技術／否定負例，窮舉檢查 `data/golden/AH-06.jsonl` 零 `A` 類入口擴充漏判且零重複 Build ID，並以不同 `source_sha256`、不同 `scenario_group_id`、不同長背景摘錄但相同 `finding_proposal` 之跨 split 負例驗證 `leakage.py` 原生攔截。

## 本輪異動檔案（嚴格限於 M4 允許範圍，共 5 檔）
- `src/kevh/dataset/extractors/ah_06.py`
- `src/kevh/dataset/leakage.py`
- `tests/test_dataset_pipeline.py`
- `data/golden/{AH-06,all}.jsonl`（`data/lora/{train,val}.jsonl` 與 `reports/dataset-validation.json` 經重建與 `--check` 驗證為一致無差異）

## 驗收指令與實測結果（commit `04b410c9ea01d6a6b31b33a943ee641526d67f5b`）
- `/opt/homebrew/bin/python3.13 scripts/build_dataset.py`（二次冪等執行）：exit 0（`total=897 (golden=497, train=265, val=135), recomputed=0, cached=11, hash_overlaps=0, group_overlaps=0, near_dups=0, core_dups=0`；`near_dup max_sim=0.6707`、`decision_core max_sim=0.3612`、`finding_c_count=0`、`answer_leak_count=0`）
- `/opt/homebrew/bin/python3.13 scripts/build_dataset.py --check`：exit 0
- `/usr/bin/python3 scripts/build_dataset.py --check`（Python 3.9.6）：exit 0
- `.venv/bin/pytest tests/test_dataset_pipeline.py -v`：**22 passed in 49.12s**
- `/opt/homebrew/bin/python3.13 scripts/secret_scan.py --root . --exclude vendor,.models,node_modules,.scratch,.venv`：exit 0（`0 findings across 56 file(s)`）
- `/opt/homebrew/bin/python3.13 scripts/secret_scan.py --root data`：exit 0（`0 findings across 14 file(s)`）
- `/opt/homebrew/bin/python3.13 scripts/secret_scan.py --root reports`：exit 0（`0 findings across 1 file(s)`）
- `bash scripts/check_readonly.sh compare ../workflow-records/kev-harness-p1/ro-baseline-pre-m1-v3.json`：exit 0（`4 repo(s) match baseline`）
- `git diff --check 8595f2068f03ef36b55495daf016fd2697cfd9ae HEAD`：exit 0
- `git status --porcelain`：無輸出（工作樹乾淨）
