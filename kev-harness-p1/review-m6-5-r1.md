M6.5 第 1 輪未發現阻塞問題；兩個舊別名已正確指向 `../workflow`，變更符合本里程碑範圍。

**1. 審查範圍與依據**

- 工作目錄：`/Users/eason/playground/kev-harness-m6-5`
- 基準 SHA：`e8d42b1d0c998cff0c201cc005de61ce21d45a65`
- 受審 SHA：`483c970b36fcd9b2b9a835fc8e199dce49ae4301`
- 已讀完指定的 `request.md`、`milestones.md`、`audit-checklist.md`、`slice-m6.5.md`、`review-pack-m6.5-r1.md`，並查閱實際差異、完整 `tests/test_registry.py`、路徑解析程式、驗證腳本與 `verify-m6.5-r1.log`。
- 全程未修改檔案或執行 git 寫入；審查前後工作樹皆無未提交變更。

本次核對 M6.5 對 AC-4、AC-6 的貢獻，不將本次結果視為兩項完整 AC 或整個專案已完成驗收。

**2. 驗收標準逐項核對**

| 核對項目 | 結果與證據 |
|---|---|
| 兩個舊別名改指 `../workflow` | 通過。`config/roots.json:4–5` 保留原別名並更新目標。 |
| 保持相對路徑及七個別名 | 通過。`config/roots.json:2–8`；本次以實際 `load_roots()`、`resolve_root()` 檢查七個路徑均為相對設定且目錄存在，exit 0。三個 workflow 別名解析至同一目錄，無 `KEVH_` 環境變數覆寫。 |
| 上游狀態符合修正前提 | 通過。唯讀指令確認 `../workflow` 位於 `main`，HEAD 為 `c32019f5c317db0645e8f34ab0ab4869c3d38b0d`；兩個舊 worktree 目錄均不存在。 |
| 註冊表測試通過 | 送審紀錄 `verify-m6.5-r1.log:1–19` 綁定相同受審 SHA，記錄六項全部通過、exit 0。本次獨立重跑不需暫存目錄的四項測試：`4 passed, 2 deselected`、exit 0。 |
| 新增斷言能攔截錯誤 | 通過。`tests/test_registry.py:124–145` 的原始斷言已在記憶體直接執行。再分別將輸入設定恢復為兩個舊路徑，均在預期的第 140、141 行失敗；未修改實體檔案。 |
| 設定不含機密或禁止路徑 | 通過。本次執行 `PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/secret_scan.py --root config`，exit 0，三個檔案、零發現。 |
| 四個既有專案未偏離基準 | 通過。同一份 `scripts/check_readonly.sh` 內嵌 Python 的 `compare` 分支，在記憶體執行並比對 `ro-baseline-pre-m1-v3.json`，exit 0，四個專案均符合基準。Bash 入口限制另列於下方。 |
| 僅修改允許檔案 | 通過。`git diff --name-only HEAD^ HEAD` 僅列出 `config/roots.json`、`tests/test_registry.py`，與 `milestones.md:239–240` 的邊界一致。 |

以上工作目錄內的程式路徑皆相對於 `/Users/eason/playground/kev-harness-m6-5`；紀錄路徑皆相對於 `/Users/eason/playground/workflow-records/kev-harness-p1`。

**3. 問題清單與雙層阻塞判定**

- **[阻塞] 無。** 第一層未發現本次變更造成的規格未達、測試造假、越界修改、stub 或安全缺陷。第二層亦未發現同時符合重大三條件的問題。
- **[建議] 無必要修正項目。**

對抗查證結果：未直接採信審查包的「無硬阻塞」。實際 diff 顯示既有測試僅增加斷言，沒有刪除、skip 或放寬檢查；新增檢查會拒絕舊設定。六項案例數亦與完整執行紀錄一致。

本機記憶唯讀查核回傳 `ok: true`、`NO_CITATIONS`，表示審查包沒有可核對的 `[ac:...]` 引用，不代表已驗證任何記憶內容。

**4. 未驗證項目與原因**

- **完整六項 pytest 未於本次獨立重跑。** 初次執行在 pytest 輸出擷取初始化時，因無可寫暫存目錄而 exit 1，尚未進入測試。改用 `-s -p no:cacheprovider` 後四項通過；另外兩項會建立 `tmp_path` 目錄（`tests/test_registry.py:147–148、186–187`），依嚴格唯讀要求未執行。完整六項通過的證據來自已讀取的送審 log。
- **唯讀比對的原始 Bash 入口未成功重跑。** `bash scripts/check_readonly.sh compare ../workflow-records/kev-harness-p1/ro-baseline-pre-m1-v3.json` 因第 104 行 here-document 無法建立暫存檔而 exit 1；替代驗證使用原檔內嵌 Python，未改寫比較邏輯。
- **完整 AC-4 規格檢查與 AC-6 一鍵驗證未執行。** 本工作樹尚無 `scripts/verify_specs.py`、`scripts/run_all.sh`；其交付分別屬 M6、M8，本次不宣稱完整 AC 已通過。
- 基準比對證明目前受檢狀態一致，無法據此證明歷史期間從未發生過寫入後還原。

審計結論：通過