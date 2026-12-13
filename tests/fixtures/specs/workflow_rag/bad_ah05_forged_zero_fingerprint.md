# Bad Fixture: AH-05 Forged All-Zero Index Fingerprint

## 本地零外部相依 Adapter 契約

- 退出碼 `0` / `1` / `2` / `3` / `4` / `64`，`SCHEMA_VERSION = 1`，`additionalProperties: false`，`ALLOW` / `ASK` / `BLOCK`，`selected_choice`、`options`、`probability`、`decision`、`score`、`scale`、`answer_confidence`、`entropy_confidence`、`abstained`。

## 前後置 L0 護欄銜接

- `@workflow/lib/wf-dispatch.sh:262-292`
- `@workflow/git-branch-workflow/skill/scripts/verify-trailers.sh:28-39`
- `@workflow/teamwork-workflow/skill/scripts/l0-state-gate.py:955-1010`
- `@workflow/teamwork-workflow/skill/scripts/l0-audit-gates.py:890-1407`
- `@workflow/teamwork-workflow/skill/scripts/check-artifacts.sh:493-710`
- `@workflow/bdd-acceptance/tools/ac_trace.py:1180-1240`
- `@rag-harness/setup/rag-lib/teamwork/tw_adapter.py:1-50`
- `WF-01`、`WF-02`、`WF-03`、`WF-04`、`WF-05`、`WF-06`、`WF-07`、`WF-08`、`WF-09`、`WF-10`、`WF-11`、`WF-12`、`WF-13`、`WF-14`、`WF-15`、`AH-01`、`AH-05`、`AH-10`。

## AH-05 5,427 行 RAG JSON 展平裁剪管線

- 引用恰好 5,427 行、查詢相符但 `index.fingerprint` 為全零之偽造檔 `tests/fixtures/specs/workflow_rag/bad_ah05_forged_zero_fingerprint.json`（SHA-256 `acf0f796c83cda03830d803d0ea3d31f7b8d78e86de7d873f79703c74203b8a8`、`index.fingerprint` `0000000000000000000000000000000000000000000000000000000000000000`），並附 `@spike06/REPORT.md:25` 與 `@spike06/docs/05-routing.md:60`。

## Phase 2 Shadow Mode 與 5 分鐘回滾機制

- `shadow_only: true`，`0.05`、`0.35`、`0.75`、`0.85`，5 分鐘回滾。

## Workflow QA 與中性規範合規

- 遵守 `@workflow/workflow-qa/doc-size-gate.sh:1-307` 與中性規範。

## 待驗證假設

- 假設項。

## 相容性風險

- 風險項。
