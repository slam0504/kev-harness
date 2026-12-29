# 紅燈證據（--red）

結論：通過

本報告記錄選定案例的測試在目前 HEAD 全部失敗（紅燈）；只有結論為通過時才附證據區塊。

## 執行資訊

- 指令：KEV_HARNESS_PRIVATE_DIR="" PYTHONPATH=src /Users/eason/playground/kev-harness/.venv/bin/pytest -p no:cacheprovider tests/test_sec003_decimal_fp_bdd.py --junitxml={junit_dir}/junit.xml
- 開始：2026-12-29T19:52:07.888+08:00
- 結束：2026-12-29T19:52:08.215+08:00
- 測試指令結束碼：1
- HEAD：af5f3aeb4360cf1fe4bc264816bdb4bca208bb7d
- 規格：docs/acceptance/sec003-decimal-fp.md
- 規格雜湊：9ccff747d38aef6291eacffe3944a2ee802c04f9
- 核准紀錄版本：v1
- Python 版本：3.9.6
- 作業系統：Darwin
- ac_trace.py 路徑：/Users/eason/playground/workflow/bdd-acceptance/tools/ac_trace.py
- ac_trace.py 內容雜湊：2387219ccdf6e7a71a1372792325d8b18cc9857d
- ac_trace.py 所在 commit：10e02df3b0f1a52b958e9f4756825cf8e5e51320
- ac_trace.py 位於受測工作目錄之外：是
- 執行型態：事後回放
- 執行目錄：/Users/eason/playground/kev-harness-sec003-fp-p1/.scratch/ac-runs/4d414789

## 紅燈結果

- KEVS3_S01_1｜tests.test_sec003_decimal_fp_bdd.TestSec003DecimalFpBdd::test_KEVS3_S01_1_decimal_metrics_not_flagged_or_redacted｜failure｜｜AssertionError: positive_float unexpectedly flagged: [{'rule_id': 'SEC003', 'file': 'positive_float.json', 'line': 1, 'start': 13, 'end': 23, 'redacted': '0992***25'}] assert [{'rule_id': ...rt': 13, ...}] == [] Left contains one more item: {'rule_id': 'SEC003', 'file': 'positive_float.json', 'line': 1, 'start': 13, ...} Use -v to get more diff
- KEVS3_S01_2｜tests.test_sec003_decimal_fp_bdd.TestSec003DecimalFpBdd::test_KEVS3_S01_2_mixed_decimal_sha256_and_real_leak_distinguished｜failure｜｜AssertionError: assert [(2, 'SEC003'), (4, 'SEC003')] == [(4, 'SEC003')] At index 0 diff: (2, 'SEC003') != (4, 'SEC003') Left contains one more item: (4, 'SEC003') Use -v to get more diff
- KEVS3_S03_1｜tests.test_sec003_decimal_fp_bdd.TestSec003DecimalFpBdd::test_KEVS3_S03_1_cli_and_benchmark_prewrite_gate_allow_decimal_and_block_leak｜failure｜｜AssertionError: { "files_scanned": 1, "findings": [ { "end": 25, "file": "clean_benchmark.json", "line": 3, "redacted": "0992***25", "rule_id": "SEC003", "start": 15 }, { "end": 26, "file": "clean_benchmark.json", "line": 4, "redacted": "0992***25", "rule_id": "SEC003", "start": 16 } ], "findings_count": 2, "ok": false, [+5 more lines; full report in element text]

## 發現

- 無

## 證據區塊

```json ac-trace-evidence
{"mode": "red", "run_type": "事後回放", "head": "af5f3aeb4360cf1fe4bc264816bdb4bca208bb7d", "spec_path": "docs/acceptance/sec003-decimal-fp.md", "spec_hash": "9ccff747d38aef6291eacffe3944a2ee802c04f9", "approval_version": "v1", "cases": {"KEVS3_S01_1": [{"test": "tests.test_sec003_decimal_fp_bdd.TestSec003DecimalFpBdd::test_KEVS3_S01_1_decimal_metrics_not_flagged_or_redacted", "result": "failure", "type": "", "message": "AssertionError: positive_float unexpectedly flagged: [{'rule_id': 'SEC003', 'file': 'positive_float.json', 'line': 1, 'start': 13, 'end': 23, 'redacted': '0992***25'}]\nassert [{'rule_id': ...rt': 13, ...}] == []\n  \n  Left contains one more item: {'rule_id': 'SEC003', 'file': 'positive_float.json', 'line': 1, 'start': 13, ...}\n  Use -v to get more diff"}], "KEVS3_S01_2": [{"test": "tests.test_sec003_decimal_fp_bdd.TestSec003DecimalFpBdd::test_KEVS3_S01_2_mixed_decimal_sha256_and_real_leak_distinguished", "result": "failure", "type": "", "message": "AssertionError: assert [(2, 'SEC003'), (4, 'SEC003')] == [(4, 'SEC003')]\n  \n  At index 0 diff: (2, 'SEC003') != (4, 'SEC003')\n  Left contains one more item: (4, 'SEC003')\n  Use -v to get more diff"}], "KEVS3_S03_1": [{"test": "tests.test_sec003_decimal_fp_bdd.TestSec003DecimalFpBdd::test_KEVS3_S03_1_cli_and_benchmark_prewrite_gate_allow_decimal_and_block_leak", "result": "failure", "type": "", "message": "AssertionError: {\n    \"files_scanned\": 1,\n    \"findings\": [\n      {\n        \"end\": 25,\n        \"file\": \"clean_benchmark.json\",\n        \"line\": 3,\n        \"redacted\": \"0992***25\",\n        \"rule_id\": \"SEC003\",\n        \"start\": 15\n      },\n      {\n        \"end\": 26,\n        \"file\": \"clean_benchmark.json\",\n        \"line\": 4,\n        \"redacted\": \"0992***25\",\n        \"rule_id\": \"SEC003\",\n        \"start\": 16\n      }\n    ],\n    \"findings_count\": 2,\n    \"ok\": false,\n[+5 more lines; full report in element text]"}]}, "tool": {"path": "/Users/eason/playground/workflow/bdd-acceptance/tools/ac_trace.py", "commit": "10e02df3b0f1a52b958e9f4756825cf8e5e51320", "hash": "2387219ccdf6e7a71a1372792325d8b18cc9857d", "outside_worktree": true}, "external_tools": []}
```

本報告只保證規格、測試清單、本次結果與紅燈證據之間的對照；測試是否真的驗證了預期行為，需由審查核對交付證據。
