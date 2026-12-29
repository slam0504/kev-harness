# 測試清單：WF-15 程式碼視窗截斷修正與公開 v2 基準升版（KEVV2）

| 案例 ID | 測試識別 | 原始檔 |
|---|---|---|
| KEVV2_S01_1 | tests.test_wf15_v2_baseline_bdd.TestWf15V2BaselineBdd::test_KEVV2_S01_1_dense_code_window_advances_without_losing_tail_line | tests/test_wf15_v2_baseline_bdd.py |
| KEVV2_S01_2 | tests.test_wf15_v2_baseline_bdd.TestWf15V2BaselineBdd::test_KEVV2_S01_2_long_single_line_empty_and_long_file_boundaries | tests/test_wf15_v2_baseline_bdd.py |
| KEVV2_S01_3 | tests.test_wf15_v2_baseline_bdd.TestWf15V2BaselineBdd::test_KEVV2_S01_3_high_risk_signals_at_l416_and_l436_preserved | tests/test_wf15_v2_baseline_bdd.py |
| KEVV2_S02_1 | tests.test_wf15_v2_baseline_bdd.TestWf15V2BaselineBdd::test_KEVV2_S02_1_public_dataset_and_source_pin_locked_to_10e02df3 | tests/test_wf15_v2_baseline_bdd.py |
| KEVV2_S02_2 | tests.test_wf15_v2_baseline_bdd.TestWf15V2BaselineBdd::test_KEVV2_S02_2_missing_or_tampered_source_pin_and_jsonl_fail_closed | tests/test_wf15_v2_baseline_bdd.py |
| KEVV2_S03_1 | tests.test_wf15_v2_baseline_bdd.TestWf15V2BaselineBdd::test_KEVV2_S03_1_public_cli_check_and_zero_upstream_drift_at_10e02df3 | tests/test_wf15_v2_baseline_bdd.py |
| KEVV2_S03_2 | tests.test_wf15_v2_baseline_bdd.TestWf15V2BaselineBdd::test_KEVV2_S03_2_invalid_cli_flags_and_path_traversal_rejected | tests/test_wf15_v2_baseline_bdd.py |
