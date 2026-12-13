# Handoff: M6 規格書 `workflow-rag-integration-spec` 與規格核對框架

- **階段 / 分支**：`kev-harness-p1-m6` (`feat/kev-harness-p1-m6`)
- **基底 SHA**：`8595f20`
- **完成 HEAD SHA**：`0bbebeb83f2ee27b58868867cd40bfc35f7d7279`（r4 上游對齊修正結案 r3 B1、B2 與 S1；r3 受審 SHA 為 `d31e862c64583e1f9569d5abcf2be327a9612aaf`，r2 受審 SHA 為 `4842626bc8d64a73006fbc4f7c3bb7055df384f9`，r1 受審 SHA 為 `1d8a06a46cce6689e3f0ac84e1ad74820c79a235`）
- **工作樹**：`/Users/eason/playground/kev-harness-m6`
- **工作樹狀態**：`git status --porcelain` 為空（乾淨；無 `uv.lock`，未 commit `.venv/` 或 `.scratch/`）

## 交付檔案（嚴格限於 M6 允許範圍，共 24 檔；未修改 `config/**`）
1. `docs/workflow-rag-integration-spec.md`（419 行）：
   - 明確標註版本對齊：`@workflow` `main` @ `c32019f`（已合併 `feat/workflow-l0-gates`，取代原基準 `cf3a6bc`；歷史暫存 worktree `workflow-l0-integ` 與 `workflow-l0-p3` 已清除並誠實記錄脈絡）、`@rag-harness`（`afa991c`）、`@spike06`（`dd01793`）。
   - 本地零外部相依 Adapter 契約：輸入／輸出 JSON Schema（完整定義 `choice` 的 `selected_choice`/`options`、`noul` 的 `probability`/`decision`、`score` 的 `score`/`scale`、共同欄位 `answer_confidence`/`entropy_confidence`/`abstained` 與型別化 `payload`）、退出碼對齊 `tw_adapter.py`（`0/1/2/3/4/64`）、凍結 `rag_query`/`rag_verify` 的 `additionalProperties: false` 與 `SCHEMA_VERSION = 1`、只吸收 `ALLOW / ASK / BLOCK` 與預算帳本模式、嚴格分離 `score` 與 `answer_confidence`。
   - 前後置 L0 護欄銜接圖（Mermaid + 全量節點表）：全部改為 `@workflow/...` 主幹路徑（已實地核對存在且行號未越界），覆蓋 `wf-dispatch.sh`、`install.sh --with-rag`、`WORKFLOW_RAG_HARNESS_ROOT`/`WORKFLOW_RAG_DB`、`verify-trailers.sh`（`WF-14`）、`l0-state-gate.py`（`WF-02/04/05/06/10`）、`l0-audit-gates.py`（`WF-11/13`）、`check-artifacts.sh skip --workdir`（`WF-07`）、`ac_trace.py --red --phase`、5 個 workflow L1 節點（`WF-01/03/08/12/15`）與永久保留 L2 節點（`WF-09`、`AH-10`）。
   - `AH-05` 5,427 行 RAG JSON 展平裁剪管線（r3 結案 B1）：移除 `RAW_EVIDENCE_UNAVAILABLE`，改為直接引用實測落盤之原始證據檔 `tests/fixtures/specs/workflow_rag/ah05_rag_query_live_5427.json`（SHA-256 `888474d20dceee61daded31769514c0f57c4090d050c06d88aaccf3e7e2167dc`、`query.text="M09 鎖 fence 裁示"`、`limit=5`、`len(hits)=5`、`index.schema_version=1`、`index.fingerprint="894a206f798d71066e8bce4935ecc8ddef801725db264923c8a6469b2bd9712c"`、`wc -l` 與 `splitlines()` 皆嚴格為 `5,427` 行），保留 `@spike06/REPORT.md:25` 與 `@spike06/docs/05-routing.md:60` 互相印證；置於 `AH-01` 之後以外層 sidecar 執行，`answer_confidence < 0.75` 退回 L2。
   - Phase 2 Shadow Mode 與 5 分鐘回滾機制：旁路日誌 JSON Schema（`shadow_only: true`、`decision_applied: false`）、對齊 `config/thresholds.json`（`0.05` / `0.35` / `0.75–0.85`）、5 分鐘節點級 feature flag 回滾觸發條件與步驟。
   - Workflow QA 與中性規範合規（不塞進 `SKILL.md`、對齊 `doc-size-gate.sh` 16KB/20KB/36KB 上限、`check-agent-neutrality.sh`、Bash 3.2 與冷啟動 MCP 隔離），以及「`## 待驗證假設`」（已移除 A5 `RAW_EVIDENCE_UNAVAILABLE`）與「`## 相容性風險`」（更新對齊 `workflow/main @ c32019f`）章節。
2. `scripts/verify_specs.py`（114 行）：Python 3.9+ 標準庫外掛式載入器，將 `--spec <name>` 連字號轉底線動態載入 `spec_checks.<name_underscore>.check(doc_path=...)`；未知名稱／用法錯誤回 exit `2`，檢查失敗回 exit `1`，通過回 exit `0`。
3. `scripts/spec_checks/__init__.py` 與 `scripts/spec_checks/_common.py`（317 行）：支援完整 Unicode／中文檔名之 `@alias/rel/path[:start[-end]]` 解析、`resolve_alias_file`、`count_file_lines`、`config/roots.json` 存在／行號範圍驗證、`config/nodes.json` 節點與層級核對、Markdown 標題核對與 `kevh.secrets.scan_text` 掃描。
4. `scripts/spec_checks/workflow_rag.py`（463 行，r4 結案 r3 B1 + S1）：
   - 移除 `workflow-l0-integ`／`workflow-l0-p3` 過期別名需求，改為要求 `@workflow`（涵蓋已合併進 `main` 的 5 個 L0 gates：`verify-trailers.sh`、`l0-state-gate.py`、`l0-audit-gates.py`、`check-artifacts.sh`、`ac_trace.py`）與 `@rag-harness`、`@spike06`。
   - 實開證據檔嚴格核對合法 UTF-8 JSON、`len(splitlines()) == 5427` 且 `count("\n") == 5427`、查詢來源（`query.text == "M09 鎖 fence 裁示"`、`query.limit == 5`、`isinstance(hits, list) and len(hits) == 5`、`index.schema_version == 1`、`result == "HITS"`）、非全零 64-hex `index.fingerprint`，並強制比對實檔計算之 SHA-256 與 `data["index"]["fingerprint"]` 皆須與規格書宣告一致（不符或全零回 exit 1）；`--json` 輸出 `raw_rag_json_evidence: "VERIFIED_RAW_FILE"`、`raw_rag_json_path`、`raw_rag_json_lines`、`raw_rag_json_sha256` 與 `raw_rag_json_index_fingerprint`。
5. `tests/fixtures/specs/workflow_rag/`（18 檔）：
   - 真實原始證據：`ah05_rag_query_live_5427.json`（5,427 行，由唯讀 MCP `ai-harness-rag` `rag_query("M09 鎖 fence 裁示", limit=5)` 實測落盤，`secret_scan.py` 0 findings）。
   - 合法規格：`valid_spec.md`（已全面對齊 `@workflow/...` 與宣告真實 SHA-256 / `index.fingerprint`，不設 `KEVH_ROOT_*` 覆寫即可通過）。
   - 13 個純唯讀壞規格與 3 個負例 JSON：原有 10 組壞規格已同步移除 `@workflow-l0-*` 依賴並補齊 `@workflow/...` 與實檔雜湊；另新增 `bad_ah05_forged_zero_fingerprint.md` + `.json`（全零 64-hex fingerprint）、`bad_ah05_mismatched_sha256.md`（SHA-256 不符）、`bad_ah05_mismatched_fingerprint.md`（`index.fingerprint` 不符）。
6. `tests/test_verify_specs_workflow.py`（388 行，25 個測試）：覆蓋真規格雙 Python 版本通過與 `VERIFIED_RAW_FILE` / SHA-256 / `index.fingerprint` 核對、13 組純唯讀壞 fixture exit 1、5,426 行 off-by-one、錯誤 `limit`/`len(hits)`/`schema_version`、偽造全零/不符 `index.fingerprint` 與不符 SHA-256、外部 `@alias/*.json` 偽造拒收、中文路徑與越界行號、`/Users/` 絕對路徑與缺標題回歸。

## 本機虛擬環境
- 已於 `/Users/eason/playground/kev-harness-m6/.venv` 離線建立 Python 3.13.18 虛擬環境（`uv venv --python /opt/homebrew/bin/python3.13 .venv && uv pip install --offline --python .venv/bin/python -e . pytest`，未產生 `uv.lock`）。

## 驗收指令與實測結果（於 HEAD `0bbebeb83f2ee27b58868867cd40bfc35f7d7279` 實跑，無 `KEVH_ROOT_*` 覆寫）
- `wc -l tests/fixtures/specs/workflow_rag/ah05_rag_query_live_5427.json`：`5427`
- `python3 scripts/verify_specs.py --spec workflow-rag --json`（Python 3.9.6）：exit 0，`refs_checked: 71`、`nodes_checked: 18`、`raw_rag_json_evidence: "VERIFIED_RAW_FILE"`、`raw_rag_json_lines: 5427`、`raw_rag_json_sha256: "888474d20dceee61daded31769514c0f57c4090d050c06d88aaccf3e7e2167dc"`、`raw_rag_json_index_fingerprint: "894a206f798d71066e8bce4935ecc8ddef801725db264923c8a6469b2bd9712c"`
- `/opt/homebrew/bin/python3.13 scripts/verify_specs.py --spec workflow-rag --json`（Python 3.13.18）：exit 0（同上）
- `.venv/bin/pytest tests/test_verify_specs_workflow.py -v`：`25 passed in 1.73s`
- `python3 scripts/secret_scan.py --root docs`：exit 0（`0 findings across 1 file(s)`）
- `python3 scripts/secret_scan.py --root . --exclude vendor,.models,node_modules,.scratch,.venv`：exit 0（`0 findings across 41 file(s)`）
- `bash scripts/check_readonly.sh compare ../workflow-records/kev-harness-p1/ro-baseline-pre-m1-v3.json`：exit 0（`4 repo(s) match baseline`）
- `git log -1 --format=%B | git interpret-trailers --parse`：`Refs: kev-harness-p1-plan-v1`、`Phase: kev-harness-p1-m6`
- `git status --porcelain`：無輸出（工作樹乾淨）
