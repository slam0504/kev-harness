# 測試清單：SEC003 台灣手機正則排除小數誤報（KEVS3）

| 案例 ID | 測試識別 | 原始檔 |
|---|---|---|
| KEVS3_S01_1 | tests.test_sec003_decimal_fp_bdd.TestSec003DecimalFpBdd::test_KEVS3_S01_1_decimal_metrics_not_flagged_or_redacted | tests/test_sec003_decimal_fp_bdd.py |
| KEVS3_S01_2 | tests.test_sec003_decimal_fp_bdd.TestSec003DecimalFpBdd::test_KEVS3_S01_2_mixed_decimal_sha256_and_real_leak_distinguished | tests/test_sec003_decimal_fp_bdd.py |
| KEVS3_S02_1 | tests.test_sec003_decimal_fp_bdd.TestSec003DecimalFpBdd::test_KEVS3_S02_1_real_ten_digit_mobile_boundaries_still_flagged | tests/test_sec003_decimal_fp_bdd.py |
| KEVS3_S02_2 | tests.test_sec003_decimal_fp_bdd.TestSec003DecimalFpBdd::test_KEVS3_S02_2_existing_sec003_formats_still_flagged | tests/test_sec003_decimal_fp_bdd.py |
| KEVS3_S03_1 | tests.test_sec003_decimal_fp_bdd.TestSec003DecimalFpBdd::test_KEVS3_S03_1_cli_and_benchmark_prewrite_gate_allow_decimal_and_block_leak | tests/test_sec003_decimal_fp_bdd.py |
