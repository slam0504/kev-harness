M1 第 2 輪未發現阻塞問題；前輪缺少完整驗收成功證據的問題，已由相同受審 SHA 的原始執行日誌補齊。本次獨立重跑與來源比對結果亦一致。

**1. 審查範圍與依據**

- 工作目錄：`/Users/eason/playground/kev-harness-m1`
- 基準 SHA：`96ba66e003f0a0a6c99070500e492144b52599b4`
- 受審 SHA：`ab5f44a767710c637f77ef84a618796d2d27e086`
- 已全文閱讀指定的需求規格、320 行里程碑規劃、反偷懶檢查清單、M1 切片、本輪審查包及前輪報告，並閱讀全部 10 個變更檔案。
- 另查閱原始驗收日誌、Spike-06 來源矩陣、施工前唯讀基準及目前 Git 狀態。
- 全程未修改檔案、未執行 Git 寫入。本結論僅涵蓋 M1 對 AC-2、AC-6 的基礎部分。

以下程式碼路徑均相對於上述工作目錄。

**2. 驗收標準逐項核對**

| 驗收項目 | 核對結果與證據 |
|---|---|
| Python 與測試基礎設施 | `pyproject.toml:9` 宣告最低 Python 3.9，無執行期相依，`dev` 包含 pytest；`.venv/pyvenv.cfg` 記錄實際環境為 Python 3.13.18。本機虛擬環境可執行測試。 |
| 忽略本機產物 | `.gitignore:1` 起涵蓋全部指定目錄；實際 `/Users/eason/playground/kev-harness/.git/info/exclude` 亦含 `.scratch/`。獨立執行 `git check-ignore -q .scratch/x` exit 0。 |
| 七組相對路徑別名 | `config/roots.json:2` 起全部為相對路徑。獨立斷言確認七組目錄皆存在；Python 環境變數覆寫及未知別名 `KeyError` 均符合實作契約（`src/kevh/registry.py:120`）。 |
| 固定門檻 | `config/thresholds.json:2` 起為 `0.05`、`0.35`、`[0.75,0.85]`；`tests/test_registry.py:114` 的原始測試獨立重跑通過。 |
| 節點數量及集合 | `tests/test_registry.py:53` 的原始測試獨立重跑通過：L0 21 筆、L1 11 筆、L2 2 筆，L1 集合正確，L2 僅 `WF-09`、`AH-10`。另獨立確認全部 34 個 ID 唯一。 |
| 來源衍生與雜湊 | 獨立解析 `../ai-spikes-2026q4/spike-06-jev-ai-analysis/data/routing_matrix.json`，逐筆核對全部 34 筆的 ID、project、tier、primitive、threshold、token_class、fallback，均一致。頂層及逐筆雜湊皆符合來源：`de14d2b15589afe0e79710b0d97432751838ee4ce3baecc89ff1f7f46c3e0c83`。 |
| Registry 介面 | `src/kevh/registry.py:44`、`:68`、`:86` 提供載入、L1 選取及層級查詢。獨立確認全部 34 筆 `tier_of()` 正確，未知節點測試亦通過。 |
| Shell 共用函式 | `scripts/_lib.sh:6`、`:12`、`:20`、`:58` 提供根目錄、日誌、退出碼及別名解析。`bash -n scripts/_lib.sh` exit 0；根目錄、環境覆寫及 `kevh_die` 的 0／1／2、無效碼與缺參數分支均獨立實測符合預期。預設解析另有下述沙盒限制。 |
| 修改範圍及工作樹 | 基準至受審 SHA 僅新增允許的 10 個檔案，共 870 行。`git diff --check 96ba66e HEAD` exit 0；`git --no-optional-locks status --porcelain=v1 -uall` exit 0、輸出為空。 |
| 四個唯讀專案 | 以唯讀程式逐一比對施工前基準：四專案目前 HEAD、porcelain、diff 雜湊及基準所列 dirty 檔案內容雜湊均一致，檢查 exit 0。 |
| 完整 M1 驗收證據 | 已直接閱讀 [verify-m1-r2.log](/Users/eason/playground/workflow-records/kev-harness-p1/verify-m1-r2.log:1)：SHA 與目前受審版本一致；第 11–19 行記錄六項測試全部通過，第 20–28 行記錄其餘驗收指令皆 exit 0。這是提供的完整執行證據，並非宣稱本次沙盒完整重跑成功。 |

本次可唯讀重跑的 pytest：

```text
PYTHONDONTWRITEBYTECODE=1 .venv/bin/pytest -s -p no:cacheprovider tests/test_registry.py -q -k 'not roots_have and not shell_lib'
4 passed, 2 deselected
exit 0
```

反偷懶與對抗查證結果：

- 六項測試均有實質斷言；未發現 skip、核心邏輯 mock、空泛斷言或未實作 stub。環境變數測試的 `monkeypatch` 未取代受測核心邏輯。
- 在記憶體內分別植入「L1 回傳空集合」「所有層級回傳 L1」「放寬 ECE 門檻」，對應原始測試均因目標斷言失敗，未修改檔案。
- `scripts/_lib.sh:90`、`:93` 的 `sys.exit()` 分別處理未知別名與無效設定；外層有錯誤轉換，並非偷略實作。
- 未發現 `[ac:...]` 本機記憶引用，未執行記憶寫回。

**3. 問題清單與雙層阻塞判定**

- **[阻塞] 無。** 前輪的完整驗收證據缺口已補齊。此次沙盒限制發生於暫存檔建立階段，不能據此判定產品測試失敗，也不應忽略已取得的相同 SHA 完整成功日誌。
- **[建議] 將逐筆來源欄位比對納入持續測試。** `tests/test_registry.py:89` 驗證來源雜湊，但未逐筆核對所有衍生欄位。本次獨立比對已確認全部正確，因此不構成目前規格未達；此建議未同時滿足第二層重大三條件，不升級為阻塞。

第一層未發現測試造假、規格未達、越界修改、stub 或安全缺陷；第二層亦無符合全部重大三條件的發現。

**4. 未驗證項目與原因**

- **本次未完整重跑六項 pytest。** 初次未停用輸出擷取的執行 exit 1，原因為 pytest 無法建立暫存檔，尚未進入測試；停用擷取後四項通過，另兩項需要 `tmp_path` 寫入，因此未執行。完整六項結果採用已閱讀的原始日誌。
- **Shell 預設別名解析未在本次沙盒完成。** `PYTHONDONTWRITEBYTECODE=1 /bin/bash -c 'source scripts/_lib.sh; kevh_resolve_root workflow'` exit 1，明確顯示 here-document 暫存檔遭拒。該路徑與未知別名分支已有完整測試日誌支持。
- 未重跑 `pre-audit.sh`，亦未獨立重現審查包所述的符號連結判定問題；本結論以實際程式碼、來源比對及驗收日誌為依據。
- 自動化機密掃描、模型推論、資料管線、ECE、規格核對與 `run_all.sh` 屬後續里程碑，本輪未執行。
- 四專案基準比對僅證明目前受記錄狀態相符，無法證明施工期間從未發生後來被還原的變更。

審計結論：通過