# Handoff: M7 規格書 `gas-review-pr-kev-spec` 與其核對檢查

- **階段 / 分支**：`kev-harness-p1-m7` (`feat/kev-harness-p1-m7`)
- **基底 SHA**：`de0e2af34150c316cb6d67f7cd40f30377bc940e`
- **完成 HEAD SHA**：`b8e3feac4b9a6925d993201eae12fc4aa66c0838`（r1 基底 `2a67a14586dd7579d3f233f95bb4531d793b6954` + r2 修正 `b8e3feac4b9a6925d993201eae12fc4aa66c0838`）
- **工作樹**：`/Users/eason/playground/kev-harness-m7`
- **工作樹狀態**：`git status --porcelain` 為空（乾淨；無 `uv.lock`，未 commit `.venv/` 或 `.scratch/`）

## 交付檔案（嚴格限於 M7 允許範圍，共 11 檔；未修改 `config/**`、`src/**`、`data/**`、`reports/**`、`scripts/verify_specs.py`、`scripts/spec_checks/{__init__,_common,workflow_rag}.py`、`docs/workflow-rag-integration-spec.md` 與四個唯讀專案）

1. `docs/gas-review-pr-kev-spec.md`（200 行）：
   - **`ai-harness` 與 `gas-modules-private` 資料萃取地圖**：實地查證並盤點 `@ai-harness/knowledge/modules/m08/rulings.md`（29 條 `draft`：`m08-R001`–`m08-R029`）、`@ai-harness/knowledge/modules/m09/rulings.md`（14 條 `draft`：`m09-R001`–`m09-R014`）、`glossary.md` 雙格式差異（`m08` Markdown 表格 vs `m09` `### <ID>` 分節標題，對齊 `knowledge_gates.py:853-925` `parse_glossary()`）、`bdd-scenarios.md`（明確指出 `F73`／`F88` 跨版部分取代須永久留駐 L2 `AH-10`，不可下放 L1）、`@ai-harness/setup/check-lib/{patterns.txt,schema.json}` 與 `@ai-harness/setup/l0-gates/{cli,knowledge_gates,gas_static_lint,gas_repo_verify}.py`（永久 L0）。
   - **`draft` 隔離與過期／缺源治理**：明確揭露全庫 43 條 ruling（m08：29、m09：14）皆為 `draft`、`approved = 0`；**嚴禁輸出 Finding `C`**（`finding_c_permitted: false`），所有草稿衝突固定標註「可能衝突，待核准」；明確揭露 `@ai-harness/.harness-last-pull` 為 `2026-12-10`（`possibly stale`）與 `gas_docs_path` 為 `SOURCE_UNAVAILABLE`；列出全部 21 個 L0 紅線節點與 `AH-10`／`WF-09` 永不進入 Kev 資料集。
   - **增量更新與防洩漏整備流程**：對齊已落地之 M4 管線（`source_sha256` + `_shared_code_fingerprint()` 增量比對、`source_sha256`／`scenario_group_id`／`state` 答案字面／`decision_core` 與 `finding_proposal` 四層零洩漏、`secret_scan.py` 前置清洗與 `897` 筆樣本實況）。
   - **條件式 LoRA 微調觸發與驗收準則**：僅在零微調＋`val` 溫度縮放後仍未達 `ECE <= 0.05`（`config/thresholds.json`）時觸發；對齊 `data/lora/{train,val}.jsonl` 與凍結 `data/golden/all.jsonl` 切分、LoRA `rank 16`（Kev 基礎架構與 `is_hybrid()` / `forward_rows_batch()` 隔離）及微調後三項複測驗收／失敗回滾至 `L0 + L2`。
   - **融入 `@ai-harness/skills/review-pr.md` 6 步審查流程設計**：逐步標明 L0（既有 `l0-gates/` 與 `review-pr.md` 六大硬閘門 `[G-STANDIN]`..`[G-CLEANUP]`）、L1 預篩（`AH-04`, `AH-05`, `AH-06`, `AH-07`, `GAS-08`, `GAS-09`，依 `answer_confidence` 與 `abstain_threshold = 0.75–0.85` 退回 L2，與 `score` 分離）及 L2 深度推理（`AH-10`、第四問與兩種失敗、跨工具複審），對齊 `skills/shared/ai-operations.md` 與三大 GAS 實碼錨點（`@gas-modules-private/m09/index.html:2288-2325`、`@gas-modules-private/m09/程式碼.js:23816-23857`、`@gas-modules-private/m09/程式碼.js:26778-26797`）。
   - **效率與品質量化目標、Phase 2 Shadow Mode 與回滾**：區分 Spike-06 參數試算假設（`UNVERIFIED`）與待 Phase 1/2 實測取代指標，附 `shadow_only: true` 與 5 分鐘內停用 L1 預篩開關（`KEVH_L1_ENABLED=0` / `KEVH_NODE_<ID>_MODE=l2_only`）。
   - **`## 待驗證假設` 與 `## 風險與限制`**：明確揭露 `assumption_a3`（A3）、A4 L2 基準、繁中 ECE 實測前提與 43 條 `draft` ruling 治理風險。
2. `scripts/spec_checks/gas_review_pr.py`（Python 3.9+ stdlib）：
   - 對齊 `scripts/verify_specs.py` 載入器介面（`SPEC_NAME = "gas-review-pr"`），複用 `spec_checks/_common.py` 驗證：必備章節與關鍵字、`@ai-harness/...`（17 份核心檔）與 `@gas-modules-private/...` 路徑存在性與行號範圍（含中文檔名 `m09/程式碼.js:23816-23857` 與 `:26778-26797`）、三大強制 GAS 錨點、規則 ID（`F73`, `F88`, `m09-R001`, `m09-R002`, `m09-R014` 及所有出現的 `m08/m09-R\d{3}`、獨立 `F\d{2,3}` 與完整 build feature ID `B\d+_F\d+` 如 `B457_F5`）於 `@ai-harness/knowledge/modules/{m08,m09}/` 對應 `bdd-scenarios.md`／`rulings.md` 來源檔存在性、節點 ID 註冊表與 19 個 `AH`/`GAS` 節點層級覆蓋（含 6 個 L1 節點 `AH-04..07`, `GAS-08..09` 與 `AH-10`）、強制揭露項目（`draft`、`approved = 0`、`43`、`2026-12-10`、`SOURCE_UNAVAILABLE`、「可能衝突，待核准」）、嚴禁輸出 Finding `C`（缺禁令或出現未否定之中英文允許語句如「准許／允許／可直接輸出 Finding C」或 `allow(s|ed)? (direct )?(emitting|outputting) Finding C` 即報錯，並保留「嚴禁／禁止直接輸出 Finding C」與 `Do not allow ...` 等否定禁令通過）、零 `/Users/` 絕對路徑與 `kevh.secrets.scan_text` 0 findings。
3. `tests/fixtures/specs/gas_review_pr/`（8 檔）：1 組 `valid_spec.md` 與 7 組壞 fixture（缺 `@ai-harness/...` 路徑、中文檔名行號越界 `m09/程式碼.js:999999`、來源檔找不到的假規則 ID `m09-R999`、未知節點 `GAS-99`、缺 `approved = 0` 揭露、誤稱可對 draft 輸出 Finding `C`、缺強制 GAS 錨點）。
4. `tests/test_verify_specs_gas.py`（26 項測試）：驗證正式 `docs/gas-review-pr-kev-spec.md` 於 Python 3.9 與 3.13 皆 exit 0、合法 fixture exit 0、7 組壞 fixture + `F999` + `B457_F5`（通過）對 `B457_F999`（exit 1）成對測試 + 中英文矛盾允許句（`准許／允許／可直接輸出 Finding C`、`allow(s|ed)? (direct )?(emitting|outputting) Finding C`）exit 1 與否定禁令變體通過 + 合成 `/Users/` 路徑 + 合成外部 URL + 缺必備標題 + 缺 Finding C 禁令 + 缺 `draft` 關鍵字全部如預期。

## 本機虛擬環境
- 已於 `/Users/eason/playground/kev-harness-m7/.venv` 離線建立 Python 3.13.18 虛擬環境（`uv venv --python /opt/homebrew/bin/python3.13 .venv && uv pip install --offline --python .venv/bin/python -e . pytest`，未產生 `uv.lock`）。

## 驗收指令與實測結果（於 committed HEAD `b8e3feac4b9a6925d993201eae12fc4aa66c0838` 實跑）
- `/usr/bin/python3 scripts/verify_specs.py --spec gas-review-pr --json`（Python 3.9.6）：exit 0，`refs_checked: 53`、`nodes_checked: 29`、`rules_checked: 8`（含 `B457_F5`）、`errors: []`
- `/opt/homebrew/bin/python3.13 scripts/verify_specs.py --spec gas-review-pr`（Python 3.13.18）：exit 0，`[OK] Spec 'gas-review-pr' passed (53 ref(s), 29 node(s)).`
- `.venv/bin/pytest tests/test_verify_specs_gas.py -v`：`26 passed in 3.83s`
- `python3 scripts/secret_scan.py --root docs`：exit 0（`0 findings across 2 file(s)`）
- `python3 scripts/secret_scan.py --root scripts/spec_checks`：exit 0（`0 findings across 4 file(s)`）
- `python3 scripts/secret_scan.py --root tests/test_verify_specs_gas.py`：exit 0（`0 findings across 1 file(s)`）
- `python3 scripts/secret_scan.py --root tests/fixtures/specs/gas_review_pr`：exit 0（`0 findings across 8 file(s)`）
- 註記（整庫既有基線現象，非 M7 引入）：`python3 scripts/secret_scan.py --root . --exclude vendor,.models,node_modules,.scratch,.venv` 回報 32 筆既有 `SEC003` URL 命中（`package-lock.json` x28、`scripts/health_check.sh:95`、`scripts/install_kev.sh:24`、`scripts/install_laya.sh:86`、`src/kevh/clients/kev_client.py:263`），上述 M1/M3 既有檔案屬 M7 禁止修改範圍故維持原狀；M7 新增／修改之 11 檔均為 0 findings。
- `bash scripts/check_readonly.sh compare ../workflow-records/kev-harness-p1/ro-baseline-pre-m1-v3.json`：exit 0（`4 repo(s) match baseline`）
- `git log -1 --format=%B | git interpret-trailers --parse`：`Refs: kev-harness-p1-plan-v1`、`Phase: kev-harness-p1-m7`
- `git status --porcelain`：無輸出（工作樹乾淨）
