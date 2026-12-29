# 完整驗收（--run）

## 結論與執行資訊

結論：通過

- 必驗案例 7 個（規格共 7 個案例，核准例外 0 個）：通過 7 個、未通過 0 個
- 指令：KEV_HARNESS_PRIVATE_DIR="" PYTHONPATH=src /Users/eason/playground/kev-harness/.venv/bin/pytest -p no:cacheprovider tests/test_wf15_v2_baseline_bdd.py --junitxml={junit_dir}/junit.xml
- 開始：2026-12-29T17:33:35.621+08:00
- 結束：2026-12-29T17:33:47.428+08:00
- 測試指令結束碼：0
- HEAD：0188f7ec606165f3653608553a090c11765c6625
- 規格：docs/acceptance/wf15-v2-baseline.md
- 規格雜湊：e61ff8de8a94fc45623be43bcbf0581cb0ec2d7e
- 核准紀錄版本：v1
- Python 版本：3.9.6
- 作業系統：Darwin
- ac_trace.py 路徑：/Users/eason/playground/workflow/bdd-acceptance/tools/ac_trace.py
- ac_trace.py 內容雜湊：2387219ccdf6e7a71a1372792325d8b18cc9857d
- ac_trace.py 所在 commit：10e02df3b0f1a52b958e9f4756825cf8e5e51320
- ac_trace.py 位於受測工作目錄之外：是
- 執行型態：事後回放
- 執行目錄：/Users/eason/playground/kev-harness-wf15-v2-p1/.scratch/ac-runs/35796aa6

## 未通過案例

- 無

## 核准例外

- 無

## 逐案例證據表

實際資料模式只是測試自己宣告的內容，宣告與程式碼是否一致需由審查核對。

### 紅燈證據綁定

- 紅燈 commit d6dda87df4a72f015c94b2a64b6f3a5f250690a1 是 HEAD 的祖先；測試檔 git diff --stat（紅燈 commit 到 HEAD）：
     tests/test_wf15_v2_baseline_bdd.py | 177 +++++++++++++++++++++++++++++++++++--
     1 file changed, 171 insertions(+), 6 deletions(-)

### 以 fake 通過

- KEVV2_S01_1｜通過｜預期：第 1 個視窗於整行邊界停止且不超過 400 字元，第 2 個視窗緊接實際消耗行號後展開並完整包含第 16 行關鍵字｜關鍵斷言：tests/test_wf15_v2_baseline_bdd.py:174 assert len(units) >= 2  # AC-ASSERT: KEVV2_S01_1 超過字元預算應拆分出至少兩個視窗而非單一截斷視窗｜紅燈證據：/Users/eason/playground/kev-harness-records/wf15-v2-baseline/red-p1.md｜紅燈 commit d6dda87df4a72f015c94b2a64b6f3a5f250690a1｜規格雜湊 e61ff8de8a94fc45623be43bcbf0581cb0ec2d7e｜規格資料計畫：fake｜實際資料模式：fake
    - 紅燈失敗訊息：tests.test_wf15_v2_baseline_bdd.TestWf15V2BaselineBdd::test_KEVV2_S01_1_dense_code_window_advances_without_losing_tail_line｜｜assert 1 >= 2 + where 1 = len([TextUnit(title='dense_block.py:L1-L16', start_line=1, end_line=16, text="step_01_value = 'payload_xxxxxxxxxx'\nstep_0...ipts/dens…
    - 測試 tests.test_wf15_v2_baseline_bdd.TestWf15V2BaselineBdd::test_KEVV2_S01_1_dense_code_window_advances_without_losing_tail_line｜tests/test_wf15_v2_baseline_bdd.py:160｜通過｜資料模式：fake
- KEVV2_S01_2｜通過｜預期：單行超長時嚴格遞增至少推進 1 行且不丟棄下一行；空白檔回傳空清單；長檔正常結束不超時且各視窗長度不超過 `max_chars`｜關鍵斷言：tests/test_wf15_v2_baseline_bdd.py:238 assert len(units_a) >= 2  # AC-ASSERT: KEVV2_S01_2 單行超長後應正常推進並產出後續視窗｜紅燈證據：/Users/eason/playground/kev-harness-records/wf15-v2-baseline/red-p1.md｜紅燈 commit d6dda87df4a72f015c94b2a64b6f3a5f250690a1｜規格雜湊 e61ff8de8a94fc45623be43bcbf0581cb0ec2d7e｜規格資料計畫：fake｜實際資料模式：fake
    - 紅燈失敗訊息：tests.test_wf15_v2_baseline_bdd.TestWf15V2BaselineBdd::test_KEVV2_S01_2_long_single_line_empty_and_long_file_boundaries｜｜assert 1 >= 2 + where 1 = len([TextUnit(title='long_single_line.py:L1-L6', start_line=1, end_line=6, text="single_long = 'AAAAAAAAAAAAAAAAAAAAAAAAAA...long_sing…
    - 測試 tests.test_wf15_v2_baseline_bdd.TestWf15V2BaselineBdd::test_KEVV2_S01_2_long_single_line_empty_and_long_file_boundaries｜tests/test_wf15_v2_baseline_bdd.py:214｜通過｜資料模式：fake
- KEVV2_S01_3｜通過｜預期：`extract_code_units` 產出之視窗同時覆蓋兩處高風險行，經 `wf_15.build_candidate` 均判為 `high_risk_split` 且具 `權限` 訊號｜關鍵斷言：tests/test_wf15_v2_baseline_bdd.py:359 assert len(distinct_starts) >= 2  # AC-ASSERT: KEVV2_S01_3 須產出至少 2 筆不同 start_line 的 high_risk_split 候選｜紅燈證據：/Users/eason/playground/kev-harness-records/wf15-v2-baseline/red-p1.md｜紅燈 commit d6dda87df4a72f015c94b2a64b6f3a5f250690a1｜規格雜湊 e61ff8de8a94fc45623be43bcbf0581cb0ec2d7e｜規格資料計畫：fake｜實際資料模式：fake
    - 紅燈失敗訊息：tests.test_wf15_v2_baseline_bdd.TestWf15V2BaselineBdd::test_KEVV2_S01_3_high_risk_signals_at_l416_and_l436_preserved｜｜assert 1 >= 2 + where 1 = len({433})
    - 測試 tests.test_wf15_v2_baseline_bdd.TestWf15V2BaselineBdd::test_KEVV2_S01_3_high_risk_signals_at_l416_and_l436_preserved｜tests/test_wf15_v2_baseline_bdd.py:332｜通過｜資料模式：fake
- KEVV2_S02_2｜通過｜預期：`build_dataset.py --public --check` 回傳結束碼 1，且不覆寫受測目錄內任何檔案｜關鍵斷言：tests/test_wf15_v2_baseline_bdd.py:435 assert res_no_pin.returncode == 1  # AC-ASSERT: KEVV2_S02_2 刪除 source_pin.json 時必須回傳結束碼 1 fail-closed｜紅燈證據：既有案例，免填｜規格資料計畫：fake｜實際資料模式：fake
    - 測試 tests.test_wf15_v2_baseline_bdd.TestWf15V2BaselineBdd::test_KEVV2_S02_2_missing_or_tampered_source_pin_and_jsonl_fail_closed｜tests/test_wf15_v2_baseline_bdd.py:418｜通過｜資料模式：fake
- KEVV2_S03_2｜通過｜預期：均回傳結束碼 2，拒絕執行且不寫出任何檔案｜關鍵斷言：tests/test_wf15_v2_baseline_bdd.py:520 assert res_conflict.returncode == 2  # AC-ASSERT: KEVV2_S03_2 互斥旗標 --check 與 --check-upstream-drift 必須回傳結束碼 2｜紅燈證據：既有案例，免填｜規格資料計畫：fake｜實際資料模式：fake
    - 測試 tests.test_wf15_v2_baseline_bdd.TestWf15V2BaselineBdd::test_KEVV2_S03_2_invalid_cli_flags_and_path_traversal_rejected｜tests/test_wf15_v2_baseline_bdd.py:503｜通過｜資料模式：fake

### 以 sandbox／real 通過

- KEVV2_S02_1｜通過｜預期：`source_pin.json` 之 `workflow_commit` 為 `10e02df3b0f1a52b958e9f4756825cf8e5e51320` 且含 43 份來源雜湊；`golden=220`、`train=120`、`val=60`、`leakage_ok=true`；`train.jsonl` 中 `WF-15` 之 `high_risk_split` 筆數為 4｜關鍵斷言：tests/test_wf15_v2_baseline_bdd.py:395 assert cat_proc.returncode == 0 and cat_proc.stdout.strip() == "commit"  # AC-ASSERT: KEVV2_S02_1 唯讀 @workflow 倉庫必須存在目標提交 10e02df3｜紅燈證據：/Users/eason/playground/kev-harness-records/wf15-v2-baseline/red-p1.md｜紅燈 commit d6dda87df4a72f015c94b2a64b6f3a5f250690a1｜規格雜湊 e61ff8de8a94fc45623be43bcbf0581cb0ec2d7e｜規格資料計畫：sandbox｜實際資料模式：sandbox
    - 紅燈失敗訊息：tests.test_wf15_v2_baseline_bdd.TestWf15V2BaselineBdd::test_KEVV2_S02_1_public_dataset_and_source_pin_locked_to_10e02df3｜｜AssertionError: assert 'c32019f5c317...b4869c3d38b0d' == '10e02df3b0f1...25cf8e5e51320' - 10e02df3b0f1a52b958e9f4756825cf8e5e51320 + c32019f5c317db0645e8f34ab0a…
    - 測試 tests.test_wf15_v2_baseline_bdd.TestWf15V2BaselineBdd::test_KEVV2_S02_1_public_dataset_and_source_pin_locked_to_10e02df3｜tests/test_wf15_v2_baseline_bdd.py:373｜通過｜資料模式：sandbox
- KEVV2_S03_1｜通過｜預期：`--check` 結束碼 0；`--check-upstream-drift --json` 結束碼 0、`drift_detected=false`、`public_clean=true`、`leakage_ok=true`、各 split `expected_label_diff_count=0` 且 `files_modified=[]`｜關鍵斷言：tests/test_wf15_v2_baseline_bdd.py:484 assert check_proc.returncode == 0  # AC-ASSERT: KEVV2_S03_1 真實 CLI --public --check 必須回傳結束碼 0｜紅燈證據：/Users/eason/playground/kev-harness-records/wf15-v2-baseline/red-p1.md｜紅燈 commit d6dda87df4a72f015c94b2a64b6f3a5f250690a1｜規格雜湊 e61ff8de8a94fc45623be43bcbf0581cb0ec2d7e｜規格資料計畫：sandbox｜實際資料模式：sandbox
    - 紅燈失敗訊息：tests.test_wf15_v2_baseline_bdd.TestWf15V2BaselineBdd::test_KEVV2_S03_1_public_cli_check_and_zero_upstream_drift_at_10e02df3｜｜assert 1 == 0 + where 1 = CompletedProcess(args=['/Users/eason/playground/kev-harness/.venv/bin/python', '-B', '/Users/eason/playground/kev-harn...te_diff_count…
    - 測試 tests.test_wf15_v2_baseline_bdd.TestWf15V2BaselineBdd::test_KEVV2_S03_1_public_cli_check_and_zero_upstream_drift_at_10e02df3｜tests/test_wf15_v2_baseline_bdd.py:465｜通過｜資料模式：sandbox

### 未通過或核准例外（不計入通過）

- 無

本報告只保證規格、測試清單、本次結果與紅燈證據之間的對照；測試是否真的驗證了預期行為，需由審查核對交付證據。
