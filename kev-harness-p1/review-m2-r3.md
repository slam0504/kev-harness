M2 第 3 輪未發現阻塞問題。前輪 B1 已修復；本輪獨立控制流程查證支持修正有效，保存的執行證據支持三模型離線冒煙測試通過。

**1. 審查範圍與依據**

- 工作目錄：`/Users/eason/playground/kev-harness-m2`
- 基準 SHA：`821741d87a1039737f4d52144f34cb3f63d4b03a`
- 前輪 SHA：`64f8896b5463f8d9747514f677878220f214fe1e`
- 受審 SHA：`1ecf40e950b7b7258f6f2f361e62791917f97fe8`

已全文閱讀指定的 `request.md`、`milestones.md`、`audit-checklist.md`、`slice-m2.md`、`review-pack-m2-r3.md`、`audit-m2-r2.md`，以及全部 12 個 M2 變更檔、共用函式、測試設定、相關上游載入程式與保存執行紀錄。

本輪依 Teamwork 與 Git 工作流的獨立唯讀審查規則，審查 **M2／AC-1**。AC-2～AC-6 的後續里程碑交付不列為本輪缺漏。本輪是第 3 輪一般審計，並非限定差異的 `3C` 確認輪。

相對前輪僅修改 `install_laya.sh`、`smoke_test.sh`、`test_clients.py`；相對基準的 12 個變更檔均在允許範圍內。審查前後 `git status --porcelain=v1 -uall` 均無輸出。未修改任何檔案或執行 Git 寫入。

以下程式路徑相對於工作目錄；紀錄路徑相對於 `/Users/eason/playground/workflow-records/kev-harness-p1/`。

**2. 驗收標準逐項核對**

| 驗收項目 | 結果與證據 |
|---|---|
| Kev 從 source 安裝、固定版本 | 符合。`scripts/install_kev.sh:24–25、80–101` 固定來源 commit，以 `uv sync --extra serve` 安裝。本輪讀取 vendor HEAD，為 `63cb7e57b5dfb017908c10b32267e6c01f8bba97`，與 manifest 一致。 |
| Kev checkpoint 與 base revision | 符合。`scripts/serve_kev.sh:15–29` 固定兩個 checkpoint；安裝腳本 `18–19、109–124、153–165` 共用設定並記錄 base revision。`vendor/kev/kev/checkpoint.py:38–45` 確實傳遞 revision。本輪版本鎖定測試通過。 |
| Laya 安裝、本機載入與 API 相容 | 符合現有執行證據。`scripts/install_laya.sh:19–21、62–109` 固定 ONNX bundle；`src/kevh/clients/laya_runner.mjs:237–244、292–309` 使用本機 `modelDir`，並轉接實際的 `systemOne()`。上游 `node_modules/@receptron/laya/dist/laya.js:31–47` 顯示指定目錄時不進下載分支。來源追溯限制見建議。 |
| 服務與健康檢查 | 靜態契約及保存實測符合。`scripts/serve_kev.sh:102–111` 預設離線啟動；`scripts/health_check.sh:95–137` 輪詢並在逾時後失敗。`verify-m2-smoke-r3.log:3、9` 記錄鎖定 revision、MLX／mps。 |
| Kev 多題隔離 | 符合。`src/kevh/clients/kev_client.py:344–382` 預設每題獨立請求；`tests/test_clients.py:90–122` 驗證三次請求、每次一題、完整答案集合。本輪通過。 |
| Score 與信心值分離 | 符合。`kev_client.py:175–216`、`laya_runner.mjs:219–228` 分欄輸出。`tests/test_clients.py:159–194` 使用不同 score 與信心值核對，本輪通過。 |
| 三模型各跑 Choice／Score／Noul | 保存實測支持。`verify-m2-smoke-r3.log:1–16` 記錄三模型通過；兩份 `.scratch/smoke-kev-*.log:10–12` 各有三次成功 POST。本輪另抽出實際驗證器，重新檢查三份保存 JSON，均 exit 0。 |
| 離線及無資料外送 | 保存紀錄顯示使用 sandbox 封鎖網路；程式 `smoke_test.sh:381–402、439–460` 設定離線環境與 sandbox。前輪降級分支成功誤判已修復，詳見下方對抗查證。此結論限於已保存執行及受審程式。 |
| A1／A2、版本與雜湊紀錄 | `reports/install-manifest.json:15–45、47–86` 記錄版本、API 差異與離線結果。本輪重新計算 Laya 五個 bundle 檔案 SHA-256，全部相符；`install_laya.sh:127–158、262–269` 現已自動產生並保存雜湊，前輪相關建議已處理。 |
| 測試與腳本檢查 | 本輪獨立執行 **9 passed、7 deselected**；六支 shell 腳本逐檔 `bash -n` 均 exit 0；`git diff --check 821741d HEAD` exit 0。完整 **16 passed** 屬保存紀錄，見 `verify-m2-r3.log:9–29`。 |

本輪 pytest 命令：

```text
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B -m pytest --capture=sys -p no:cacheprovider tests/test_clients.py -q -k 'not cli_main and not laya_runner and not health_check and not audit_loopback_only and not audit_failure_after_target_exit'
```

結果：`9 passed, 7 deselected`，exit 0。

**前輪 B1 的對抗查證**

`smoke_test.sh:164–168` 只在執行 `lsof` **之前**發現程序已結束時回傳 3；工具錯誤或違規仍回傳 1。呼叫端 `348–363` 保留失敗狀態，不再用後續存活檢查覆蓋它。

本輪從實際檔案抽出 `run_laya_smoke()`，僅在記憶體中將輸出重新導向 `/dev/null`，替換程序、稽核與驗證邊界，保留受測控制流程：

| 情境 | 本輪結果 |
|---|---|
| 首次成功，第二次稽核失敗且程序已結束 | exit 1；未進入結果驗證 |
| 首次成功，第二次回傳程序自然結束的 3 | exit 0；進入結果驗證 |
| 首次成功，第二次回傳工具錯誤 2 | exit 1；未進入結果驗證 |
| 換回第 2 輪函式，重播相同失敗情境 | exit 0；錯誤進入結果驗證 |

因此，前輪批評可重現，且本輪修正能改變目標終點狀態。這是控制流程驗證，**不是真實網路外送實驗**。

另以記憶體輸入執行實際 socket 解析器：外部遠端、wildcard、無法解析的端點均 exit 1；IPv4／IPv6 loopback 均 exit 0。

**反偷懶與雙層阻塞判定**

- 已檢視測試差異，未發現刪除案例或加入 skip。既有不存在 PID 的斷言改為精確要求 exit 3，符合新增的退出碼契約。
- 新增回歸測試 `tests/test_clients.py:581–679` 檢查稽核次數、程序已結束、不得輸出成功、不得進入驗證器；並非只檢查非零退出。
- 客戶端測試替換傳輸邊界，仍執行實際拆題與解析。降級控制流程測試與實際解析器測試分別承擔不同驗證範圍。
- 保存紀錄收集 16 項，與目前 16 個測試函式一致。未發現未實作 stub 或針對測試輸入硬編碼的產品邏輯。
- 第一層未發現測試／AC 失敗、假測試、越界修改或安全缺陷；下列來源追溯疑慮未滿足第二層重大三條件，列為建議。

**3. 問題清單**

**[阻塞] 無。**

**[建議] 補齊 Laya 第三方 ONNX bundle 與指定模型的轉換對應證據。**

`reports/install-manifest.json:19、44` 已揭露實際使用 `duration465/laya-onnx/multilingual`，並保存固定 revision 與檔案雜湊。但本輪尚未獨立建立其與需求指定 `convaiinnovations/laya-multilingual` 的來源權重／轉換對應關係。

建議保存轉換來源 revision、轉換工具版本及一致性檢查證據。目前未證實模型錯誤，不能把證據不足直接判成替換了錯誤模型，因此不升為阻塞。

**4. 未驗證項目與原因**

- **未重跑安裝及完整 `smoke_test.sh`。**它們會下載或寫入模型、manifest、sandbox profile、日誌及 JSON，違反嚴格唯讀要求。
- **未完整重跑 16 項 pytest。**六項使用 `tmp_path` 寫檔；健康檢查測試透過 Bash here-document 執行，本環境可能需要建立暫存檔。本輪排除七項，未將保存的 16 項通過當成獨立重跑結果。
- **未重新啟動模型、實測健康檢查或重現 sandbox 網路封鎖。**本輪以原始保存紀錄、實際程式、JSON 驗證及模型雜湊交叉核對；未宣稱獨立重現完整推論。
- **未重新比對四個外部專案的施工前不可變基準，亦未執行 M3 機密掃描。**本輪僅確認受審 diff 沒有越界；不能由此證明外部專案整段施工期間完全未變。
- 本機記憶唯讀 CLI 回傳 `ok: true`、`NO_CITATIONS`，只表示審查包沒有可供核對的該類引用，不代表其他來源已驗證。
- Git 唯讀命令出現系統快取建立遭沙盒拒絕的警告，但相關命令成功回傳；未解除唯讀限制。

審計結論：通過