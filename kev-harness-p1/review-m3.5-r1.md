M3.5 第 1 輪未發現阻塞問題；本次通過僅涵蓋此里程碑，不代表 M8 全量整合或整體 AC-6 已完成驗收。

**1. 審查範圍與依據**

工作目錄：`/Users/eason/playground/kev-harness-m3.5`

受審 SHA：`4c8364bca615c05427db3a334b310158eff45f36`；差異範圍為 `HEAD^..HEAD`。

已全文閱讀指定的 `request.md`、`milestones.md`、`audit-checklist.md`、`slice-m3.5.md`、`review-pack-m3.5-r1.md`，並核對三個變更檔案、掃描器實作、唯讀比對腳本及原始驗證紀錄。全程未修改檔案或執行 git 寫入。

**2. 驗收標準逐項核對**

以下程式碼路徑皆相對於目標工作目錄。

| 核對項目 | 結果與證據 |
|---|---|
| 僅修改允許檔案 | 符合。`git diff --name-status HEAD^ HEAD` 僅列出指定三檔；審計前後工作樹皆無追蹤變更或未追蹤檔案。 |
| 靜態 URL 白名單限於指定五檔及自身 | 符合。[白名單](/Users/eason/playground/kev-harness-m3.5/config/secret_url_allowlist.json:1) 共六個精確檔案鍵、14 個前綴，無 `*`，未涵蓋禁止目錄或其他腳本；各前綴已對照實際 M2 檔案用途。 |
| 真實不可變基準改為 v3 | 符合。[測試第 308–313 行](/Users/eason/playground/kev-harness-m3.5/tests/test_check_readonly.py:308) 使用 v3，保留基準存在與 exit 0 斷言。另實際比較 v2/v3，僅 `workflow` 條目不同，v3 HEAD 為規劃指定的 `c32019f…`。 |
| 全 repo 自檢使用指定排除項目及白名單 | 符合。[測試第 259–283 行](/Users/eason/playground/kev-harness-m3.5/tests/test_secret_scan.py:259) 兩次掃描均傳入相同排除項目與白名單。 |
| 白名單限制斷言 | 符合。[第 238–257 行](/Users/eason/playground/kev-harness-m3.5/tests/test_secret_scan.py:238) 檢查原始及正規化鍵無全域 `*`、禁止目錄未放行、檔案存在、前綴非空且無 `*`。 |
| Python 3.9／3.13 實跑 | 通過。本次確認版本為 3.9.6／3.13.18；兩者執行 `secret_scan.py --root . --exclude vendor,.models,node_modules,.scratch,.venv,.agent,.remember --url-allowlist config/secret_url_allowlist.json`，皆 exit 0，121 檔、0 findings。 |
| 兩個測試檔的驗證結果 | 本次收集到 34 案，與[原始紀錄](/Users/eason/playground/workflow-records/kev-harness-p1/verify-m3.5-r1.log:9)一致；原紀錄同 SHA 為 34 passed。本次可直接執行的 shell 語法與 repository self-check 子集為 **2 passed**。完整重跑限制見下節。 |
| 四個既有專案符合不可變基準 | 本次直接執行原腳本內嵌 Python 的 `compare` 路徑，exit 0：`4 repo(s) match baseline`。原 shell 入口受沙盒限制，詳見下節。 |

反偷懶與對抗查證結果：

- 未發現刪除案例、增加 skip、mock 核心邏輯或 stub。測試修改是 M3.5 明確指定的內容，未因「有修改測試」即判定作弊。
- 21 種合成違規均在記憶體中重新送入實際掃描器，**21/21 偵測成功**。
- 使用實際白名單查證全部 14 個前綴：合法 URL 可通過，外來 URL 與合成 Token 仍被攔截；相同 URL 放到禁止目錄或其他腳本路徑亦被攔截。
- 本機記憶唯讀查核回傳 exit 0、`NO_CITATIONS`，沒有待驗證的 `[ac:…]` 引用。

**3. 問題清單與雙層阻塞判定**

- **[阻塞] 無。** 未查得第一層的實作／驗收失敗、假測試、越界修改或安全缺陷。沙盒造成的啟動失敗發生在目標斷言之前，不能當成產品失敗。
- **[建議] 將六個允許檔案鍵固定為集合斷言。** [第 248–257 行](/Users/eason/playground/kev-harness-m3.5/tests/test_secret_scan.py:248)目前檢查禁止目錄與檔案存在，但若日後加入另一支既有腳本，這些結構斷言本身不會拒絕。目前設定確實只有核准六檔，因此屬後續防回歸建議，不構成第二層阻塞。
- **[建議] 後續送審將驗收命令納入前置機械檢查。** [審查包第 25 行](/Users/eason/playground/workflow-records/kev-harness-p1/review-pack-m3.5-r1.md:25)記載未提供 `--verify-cmd`；補充紀錄已有同 SHA 執行結果，本次亦完成核心獨立查證，故不據此阻塞。

**4. 未驗證項目與原因**

- **未獨立重跑完整 34 案。** 多數案例會在 `.scratch` 寫檔，部分會建立假 git repo 並提交，與本次嚴格唯讀限制不符。完整結果採用已閱讀的同 SHA 原始紀錄，未冒稱為本次重跑。
- 初次 pytest 子集命令因預設輸出擷取需要暫存檔而 exit 1；加上 `-s -p no:cacheprovider` 後，兩個唯讀案例通過。
- `bash scripts/check_readonly.sh compare …v3.json` 因第 104 行 here-document 需要暫存檔而 exit 1。替代驗證是在記憶體中直接執行該檔原有 Python 程式與相同參數，通過四倉比對；**shell 入口本次未成功完成**。
- 未執行 `scripts/run_all.sh`、模型冒煙測試或完整 AC-1 至 AC-6 驗收；這些屬 M8／最終審計範圍。
- Git 與系統 Python 曾輸出 xcrun 暫存快取寫入被拒警告；相關唯讀查詢及掃描仍成功返回，未將警告隱藏。

審計結論：通過