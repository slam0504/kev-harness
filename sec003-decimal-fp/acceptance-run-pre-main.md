# 完整驗收（--run）

## 結論與執行資訊

結論：通過

- 必驗案例 5 個（規格共 5 個案例，核准例外 0 個）：通過 5 個、未通過 0 個
- 指令：KEV_HARNESS_PRIVATE_DIR="" PYTHONPATH=src /Users/eason/playground/kev-harness/.venv/bin/pytest -p no:cacheprovider tests/test_sec003_decimal_fp_bdd.py --junitxml={junit_dir}/junit.xml
- 開始：2026-12-29T20:06:30.176+08:00
- 結束：2026-12-29T20:06:30.611+08:00
- 測試指令結束碼：0
- HEAD：4ca1126f08bb0edb465aa7400760e718ffef0726
- 規格：docs/acceptance/sec003-decimal-fp.md
- 規格雜湊：9ccff747d38aef6291eacffe3944a2ee802c04f9
- 核准紀錄版本：v1
- Python 版本：3.15.2
- 作業系統：Darwin
- ac_trace.py 路徑：/Users/eason/playground/workflow/bdd-acceptance/tools/ac_trace.py
- ac_trace.py 內容雜湊：2387219ccdf6e7a71a1372792325d8b18cc9857d
- ac_trace.py 所在 commit：10e02df3b0f1a52b958e9f4756825cf8e5e51320
- ac_trace.py 位於受測工作目錄之外：是
- 執行型態：事後回放
- 執行目錄：/Users/eason/playground/kev-harness-sec003-fp/.scratch/ac-runs/98e42029

## 未通過案例

- 無

## 核准例外

- 無

## 逐案例證據表

實際資料模式只是測試自己宣告的內容，宣告與程式碼是否一致需由審查核對。

### 紅燈證據綁定

- 紅燈 commit af5f3aeb4360cf1fe4bc264816bdb4bca208bb7d 不是 HEAD 的祖先；經 squash commit f6b2c9f69aaf8996949cea905c36d96042845e98（Phase sec003-decimal-fp-p1、Reviewed-SHA 9f8a137c79010bc9de7cd48a1f3a6a712e412c11）追溯，測試檔在 Reviewed-SHA 與 HEAD 相同

### 以 fake 通過

- KEVS3_S01_1｜通過｜預期：`kevh.secrets.scan_text` 回傳空清單（0 筆發現），且 `kevh.dataset.schema.sanitize_text` 原樣保留所有小數值、不插入 `[REDACTED_SEC003]`｜關鍵斷言：tests/test_sec003_decimal_fp_bdd.py:114 assert findings == [], f"{label} unexpectedly flagged: {findings}"  # AC-ASSERT: KEVS3_S01_1 正負小數、多位整數小數與 JSON 字串小數皆不得觸發 scan_text 發現｜紅燈證據：/Users/eason/playground/kev-harness-records/sec003-decimal-fp/red-p1.md｜紅燈 commit af5f3aeb4360cf1fe4bc264816bdb4bca208bb7d｜規格雜湊 9ccff747d38aef6291eacffe3944a2ee802c04f9｜規格資料計畫：fake｜實際資料模式：fake
    - 紅燈失敗訊息：tests.test_sec003_decimal_fp_bdd.TestSec003DecimalFpBdd::test_KEVS3_S01_1_decimal_metrics_not_flagged_or_redacted｜｜AssertionError: positive_float unexpectedly flagged: [{'rule_id': 'SEC003', 'file': 'positive_float.json', 'line': 1, 'start': 13, 'end': 23, 'redacted': '0992*…
    - 測試 tests.test_sec003_decimal_fp_bdd.TestSec003DecimalFpBdd::test_KEVS3_S01_1_decimal_metrics_not_flagged_or_redacted｜tests/test_sec003_decimal_fp_bdd.py:83｜通過｜資料模式：fake
- KEVS3_S01_2｜通過｜預期：`scan_text` 僅檢出真實洩漏行（`SEC003`），小數行與 SHA-256 行均不被誤報｜關鍵斷言：tests/test_sec003_decimal_fp_bdd.py:147 assert [(f["line"], f["rule_id"]) for f in mobile_findings] == [(4, "SEC003")]  # AC-ASSERT: KEVS3_S01_2 混合報告中僅真實 10 碼手機行觸發 SEC003，小數行與 SHA-256 行皆不誤報｜紅燈證據：/Users/eason/playground/kev-harness-records/sec003-decimal-fp/red-p1.md｜紅燈 commit af5f3aeb4360cf1fe4bc264816bdb4bca208bb7d｜規格雜湊 9ccff747d38aef6291eacffe3944a2ee802c04f9｜規格資料計畫：fake｜實際資料模式：fake
    - 紅燈失敗訊息：tests.test_sec003_decimal_fp_bdd.TestSec003DecimalFpBdd::test_KEVS3_S01_2_mixed_decimal_sha256_and_real_leak_distinguished｜｜AssertionError: assert [(2, 'SEC003'), (4, 'SEC003')] == [(4, 'SEC003')] At index 0 diff: (2, 'SEC003') != (4, 'SEC003') Left contains one more item: (4, 'SEC00…
    - 測試 tests.test_sec003_decimal_fp_bdd.TestSec003DecimalFpBdd::test_KEVS3_S01_2_mixed_decimal_sha256_and_real_leak_distinguished｜tests/test_sec003_decimal_fp_bdd.py:118｜通過｜資料模式：fake
- KEVS3_S02_1｜通過｜預期：上述每種情境經 `scan_text` 皆回傳至少 1 筆 `SEC003` 發現｜關鍵斷言：tests/test_sec003_decimal_fp_bdd.py:187 assert len(sec003_hits) >= 1, f"{label} missed SEC003: {findings}"  # AC-ASSERT: KEVS3_S02_1 所有真實 10 碼手機邊界情境（引號、鍵值對、句點前後、清單空白）皆須回傳至少 1 筆 SEC003｜紅燈證據：既有案例，免填｜規格資料計畫：fake｜實際資料模式：fake
    - 測試 tests.test_sec003_decimal_fp_bdd.TestSec003DecimalFpBdd::test_KEVS3_S02_1_real_ten_digit_mobile_boundaries_still_flagged｜tests/test_sec003_decimal_fp_bdd.py:165｜通過｜資料模式：fake
- KEVS3_S02_2｜通過｜預期：皆經 `scan_text` 回傳對應 `SEC003` 發現｜關鍵斷言：tests/test_sec003_decimal_fp_bdd.py:211 assert len(sec003_hits) >= 1, f"{label} missed SEC003: {findings}"  # AC-ASSERT: KEVS3_S02_2 既有連字號手機、市話、email 與非白名單 HTTP/HTTPS URL 皆維持回傳 SEC003｜紅燈證據：既有案例，免填｜規格資料計畫：fake｜實際資料模式：fake
    - 測試 tests.test_sec003_decimal_fp_bdd.TestSec003DecimalFpBdd::test_KEVS3_S02_2_existing_sec003_formats_still_flagged｜tests/test_sec003_decimal_fp_bdd.py:189｜通過｜資料模式：fake
- KEVS3_S03_1｜通過｜預期：純小數報告：`secret_scan.py` 結束碼 0（`findings_count=0`），`run_benchmark.py` 結束碼 0 且寫出目標 JSON/MD；含真實手機報告：兩者皆結束碼 1、含 `SEC003`，且 `run_benchmark.py` 不寫出任何輸出檔｜關鍵斷言：tests/test_sec003_decimal_fp_bdd.py:267 assert clean_res.returncode == 0, clean_res.stderr or clean_res.stdout  # AC-ASSERT: KEVS3_S03_1 secret_scan.py --json 對純小數基準 JSON 必須回傳結束碼 0｜紅燈證據：/Users/eason/playground/kev-harness-records/sec003-decimal-fp/red-p1.md｜紅燈 commit af5f3aeb4360cf1fe4bc264816bdb4bca208bb7d｜規格雜湊 9ccff747d38aef6291eacffe3944a2ee802c04f9｜規格資料計畫：fake｜實際資料模式：fake
    - 紅燈失敗訊息：tests.test_sec003_decimal_fp_bdd.TestSec003DecimalFpBdd::test_KEVS3_S03_1_cli_and_benchmark_prewrite_gate_allow_decimal_and_block_leak｜｜AssertionError: { "files_scanned": 1, "findings": [ { "end": 25, "file": "clean_benchmark.json", "line": 3, "redacted": "0992***25", "rule_id": "SEC003", "start…
    - 測試 tests.test_sec003_decimal_fp_bdd.TestSec003DecimalFpBdd::test_KEVS3_S03_1_cli_and_benchmark_prewrite_gate_allow_decimal_and_block_leak｜tests/test_sec003_decimal_fp_bdd.py:213｜通過｜資料模式：fake

### 以 sandbox／real 通過

- 無

### 未通過或核准例外（不計入通過）

- 無

本報告只保證規格、測試清單、本次結果與紅燈證據之間的對照；測試是否真的驗證了預期行為，需由審查核對交付證據。
