# 紅燈證據（--red）

結論：通過

本報告記錄選定案例的測試在目前 HEAD 全部失敗（紅燈）；只有結論為通過時才附證據區塊。

## 執行資訊

- 指令：KEV_HARNESS_PRIVATE_DIR="" PYTHONPATH=src /Users/eason/playground/kev-harness/.venv/bin/pytest -p no:cacheprovider tests/test_wf15_v2_baseline_bdd.py --junitxml={junit_dir}/junit.xml
- 開始：2026-12-29T16:48:45.093+08:00
- 結束：2026-12-29T16:48:56.825+08:00
- 測試指令結束碼：1
- HEAD：d6dda87df4a72f015c94b2a64b6f3a5f250690a1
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
- 執行目錄：/Users/eason/playground/kev-harness-wf15-v2-p1/.scratch/ac-runs/942aeaa7

## 紅燈結果

- KEVV2_S01_1｜tests.test_wf15_v2_baseline_bdd.TestWf15V2BaselineBdd::test_KEVV2_S01_1_dense_code_window_advances_without_losing_tail_line｜failure｜｜assert 1 >= 2 + where 1 = len([TextUnit(title='dense_block.py:L1-L16', start_line=1, end_line=16, text="step_01_value = 'payload_xxxxxxxxxx'\nstep_0...ipts/dense_block.py', source_sha256='aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', split='train')])
- KEVV2_S01_2｜tests.test_wf15_v2_baseline_bdd.TestWf15V2BaselineBdd::test_KEVV2_S01_2_long_single_line_empty_and_long_file_boundaries｜failure｜｜assert 1 >= 2 + where 1 = len([TextUnit(title='long_single_line.py:L1-L6', start_line=1, end_line=6, text="single_long = 'AAAAAAAAAAAAAAAAAAAAAAAAAA...long_single_line.py', source_sha256='aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', split='train')])
- KEVV2_S01_3｜tests.test_wf15_v2_baseline_bdd.TestWf15V2BaselineBdd::test_KEVV2_S01_3_high_risk_signals_at_l416_and_l436_preserved｜failure｜｜assert 1 >= 2 + where 1 = len({433})
- KEVV2_S02_1｜tests.test_wf15_v2_baseline_bdd.TestWf15V2BaselineBdd::test_KEVV2_S02_1_public_dataset_and_source_pin_locked_to_10e02df3｜failure｜｜AssertionError: assert 'c32019f5c317...b4869c3d38b0d' == '10e02df3b0f1...25cf8e5e51320' - 10e02df3b0f1a52b958e9f4756825cf8e5e51320 + c32019f5c317db0645e8f34ab0ab4869c3d38b0d
- KEVV2_S03_1｜tests.test_wf15_v2_baseline_bdd.TestWf15V2BaselineBdd::test_KEVV2_S03_1_public_cli_check_and_zero_upstream_drift_at_10e02df3｜failure｜｜assert 1 == 0 + where 1 = CompletedProcess(args=['/Users/eason/playground/kev-harness/.venv/bin/python', '-B', '/Users/eason/playground/kev-harn...te_diff_count": 27\n }\n },\n "upstream_head_commit": "6d3a0369b66707bf8900936a198e91c5c505498c"\n}\n', stderr='').returncode

## 發現

- 無

## 證據區塊

```json ac-trace-evidence
{"mode": "red", "run_type": "事後回放", "head": "d6dda87df4a72f015c94b2a64b6f3a5f250690a1", "spec_path": "docs/acceptance/wf15-v2-baseline.md", "spec_hash": "e61ff8de8a94fc45623be43bcbf0581cb0ec2d7e", "approval_version": "v1", "cases": {"KEVV2_S01_1": [{"test": "tests.test_wf15_v2_baseline_bdd.TestWf15V2BaselineBdd::test_KEVV2_S01_1_dense_code_window_advances_without_losing_tail_line", "result": "failure", "type": "", "message": "assert 1 >= 2\n +  where 1 = len([TextUnit(title='dense_block.py:L1-L16', start_line=1, end_line=16, text=\"step_01_value = 'payload_xxxxxxxxxx'\\nstep_0...ipts/dense_block.py', source_sha256='aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', split='train')])"}], "KEVV2_S01_2": [{"test": "tests.test_wf15_v2_baseline_bdd.TestWf15V2BaselineBdd::test_KEVV2_S01_2_long_single_line_empty_and_long_file_boundaries", "result": "failure", "type": "", "message": "assert 1 >= 2\n +  where 1 = len([TextUnit(title='long_single_line.py:L1-L6', start_line=1, end_line=6, text=\"single_long = 'AAAAAAAAAAAAAAAAAAAAAAAAAA...long_single_line.py', source_sha256='aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', split='train')])"}], "KEVV2_S01_3": [{"test": "tests.test_wf15_v2_baseline_bdd.TestWf15V2BaselineBdd::test_KEVV2_S01_3_high_risk_signals_at_l416_and_l436_preserved", "result": "failure", "type": "", "message": "assert 1 >= 2\n +  where 1 = len({433})"}], "KEVV2_S02_1": [{"test": "tests.test_wf15_v2_baseline_bdd.TestWf15V2BaselineBdd::test_KEVV2_S02_1_public_dataset_and_source_pin_locked_to_10e02df3", "result": "failure", "type": "", "message": "AssertionError: assert 'c32019f5c317...b4869c3d38b0d' == '10e02df3b0f1...25cf8e5e51320'\n  \n  - 10e02df3b0f1a52b958e9f4756825cf8e5e51320\n  + c32019f5c317db0645e8f34ab0ab4869c3d38b0d"}], "KEVV2_S03_1": [{"test": "tests.test_wf15_v2_baseline_bdd.TestWf15V2BaselineBdd::test_KEVV2_S03_1_public_cli_check_and_zero_upstream_drift_at_10e02df3", "result": "failure", "type": "", "message": "assert 1 == 0\n +  where 1 = CompletedProcess(args=['/Users/eason/playground/kev-harness/.venv/bin/python', '-B', '/Users/eason/playground/kev-harn...te_diff_count\": 27\\n    }\\n  },\\n  \"upstream_head_commit\": \"6d3a0369b66707bf8900936a198e91c5c505498c\"\\n}\\n', stderr='').returncode"}]}, "tool": {"path": "/Users/eason/playground/workflow/bdd-acceptance/tools/ac_trace.py", "commit": "10e02df3b0f1a52b958e9f4756825cf8e5e51320", "hash": "2387219ccdf6e7a71a1372792325d8b18cc9857d", "outside_worktree": true}, "external_tools": []}
```

本報告只保證規格、測試清單、本次結果與紅燈證據之間的對照；測試是否真的驗證了預期行為，需由審查核對交付證據。
