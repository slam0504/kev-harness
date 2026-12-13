# Valid Fixture: Workflow × RAG Integration

## 本地零外部相依 Adapter 契約

- 退出碼對齊 `tw_adapter.py`（`0`、`1`、`2`、`3`、`4`、`64`）。
- 嚴守 `@rag-harness/setup/rag-lib/ragcore/contracts.py:16` 的 `SCHEMA_VERSION = 1` 與 `@rag-harness/setup/rag-lib/ragcore/mcp_server.py:38-122` `additionalProperties: false` 不改動。
- 僅吸收 `ALLOW` / `ASK` / `BLOCK` 與預算帳本模式；`l1_decision` 明確定義 `choice`（`selected_choice`、`options`）、`noul`（`probability`、`decision`）、`score`（`score`、`scale`）與共同欄位 `answer_confidence`、`entropy_confidence`、`abstained`。

```json
{
  "type": "object",
  "additionalProperties": false,
  "required": ["schema_version", "node_id", "role", "ok", "policy_state", "shadow_only", "l1_decision", "budget_ledger", "payload"],
  "properties": {
    "schema_version": { "type": "integer", "const": 1 },
    "node_id": { "type": "string" },
    "role": { "type": "string", "enum": ["explorer", "planner", "builder", "auditor", "sentinel"] },
    "ok": { "type": "boolean" },
    "policy_state": { "type": "string", "enum": ["ALLOW", "ASK", "BLOCK"] },
    "shadow_only": { "type": "boolean" },
    "l1_decision": { "type": "object" },
    "budget_ledger": { "type": "object" },
    "payload": {
      "type": "object",
      "additionalProperties": false,
      "properties": {
        "query": { "type": "object" },
        "result": { "type": "string", "enum": ["HITS", "NO_HITS"] },
        "index": { "type": "object" },
        "hits": { "type": "array", "items": { "type": "object" } },
        "constraints": { "type": "array", "items": { "type": "object" } },
        "excluded": { "type": "array", "items": { "type": "object" } },
        "warnings": { "type": "array", "items": { "type": "string" } },
        "checked": { "type": "array", "items": { "type": "object" } },
        "failures": { "type": "array", "items": { "type": "object" } },
        "citations": { "type": "array", "items": { "type": "string" } },
        "profile": { "type": "string" },
        "violations": { "type": "array", "items": { "type": "object" } },
        "violation_codes": { "type": "array", "items": { "type": "string" } }
      }
    }
  },
  "allOf": [
    {
      "if": { "properties": { "role": { "const": "explorer" } } },
      "then": {
        "properties": {
          "payload": {
            "type": "object",
            "additionalProperties": false,
            "required": ["query", "result", "index", "hits", "warnings"],
            "properties": {
              "query": { "type": "object" },
              "result": { "type": "string", "enum": ["HITS", "NO_HITS"] },
              "index": { "type": "object" },
              "hits": { "type": "array", "items": { "type": "object" } },
              "warnings": { "type": "array", "items": { "type": "string" } }
            }
          }
        }
      }
    },
    {
      "if": { "properties": { "role": { "const": "planner" } } },
      "then": {
        "properties": {
          "payload": {
            "type": "object",
            "additionalProperties": false,
            "required": ["query", "index", "constraints", "excluded", "warnings"],
            "properties": {
              "query": { "type": "object" },
              "index": { "type": "object" },
              "constraints": { "type": "array", "items": { "type": "object" } },
              "excluded": { "type": "array", "items": { "type": "object" } },
              "warnings": { "type": "array", "items": { "type": "string" } }
            }
          }
        }
      }
    },
    {
      "if": { "properties": { "role": { "const": "builder" } } },
      "then": {
        "properties": {
          "payload": {
            "type": "object",
            "additionalProperties": false,
            "required": ["checked", "failures"],
            "properties": {
              "checked": { "type": "array", "items": { "type": "object" } },
              "failures": { "type": "array", "items": { "type": "object" } }
            }
          }
        }
      }
    },
    {
      "if": { "properties": { "role": { "const": "auditor" } } },
      "then": {
        "properties": {
          "payload": {
            "type": "object",
            "additionalProperties": false,
            "required": ["citations", "checked", "failures"],
            "properties": {
              "citations": { "type": "array", "items": { "type": "string" } },
              "checked": { "type": "array", "items": { "type": "object" } },
              "failures": { "type": "array", "items": { "type": "object" } }
            }
          }
        }
      }
    },
    {
      "if": { "properties": { "role": { "const": "sentinel" } } },
      "then": {
        "properties": {
          "payload": {
            "type": "object",
            "additionalProperties": false,
            "required": ["profile", "violations", "violation_codes"],
            "properties": {
              "profile": { "type": "string" },
              "violations": { "type": "array", "items": { "type": "object" } },
              "violation_codes": { "type": "array", "items": { "type": "string" } }
            }
          }
        }
      }
    }
  ]
}
```

## 前後置 L0 護欄銜接

- `@workflow/lib/wf-dispatch.sh:262-292`、`@workflow/install.sh:612-625`
- `@workflow/git-branch-workflow/skill/scripts/verify-trailers.sh:28-39`（`WF-14`）
- `@workflow/teamwork-workflow/skill/scripts/l0-state-gate.py:955-1010`（`WF-02`、`WF-04`、`WF-05`、`WF-06`、`WF-10`）
- `@workflow/teamwork-workflow/skill/scripts/l0-audit-gates.py:890-1407`（`WF-11`、`WF-13`）
- `@workflow/teamwork-workflow/skill/scripts/check-artifacts.sh:493-710`（`WF-07`）
- `@workflow/bdd-acceptance/tools/ac_trace.py:1180-1240`
- `@gas-modules-private/m09/程式碼.js:23816-23857`（中文檔名有效路徑與行號回歸驗證）
- L1 節點：`WF-01`、`WF-03`、`WF-08`、`WF-12`、`WF-15`；L2 節點：`WF-09`、`AH-10`。

## AH-05 5,427 行 RAG JSON 展平裁剪管線

- 引用落盤之實測原始證據檔 `tests/fixtures/specs/workflow_rag/ah05_rag_query_live_5427.json`（5,427 行、`M09 鎖 fence 裁示`、`limit=5`、SHA-256 `888474d20dceee61daded31769514c0f57c4090d050c06d88aaccf3e7e2167dc`、`index.fingerprint` `894a206f798d71066e8bce4935ecc8ddef801725db264923c8a6469b2bd9712c`），並與 `@spike06/REPORT.md:25` 及 `@spike06/docs/05-routing.md:60` 互相印證。
- 在 `AH-01` 之後執行展平，再由 `AH-05` `score` 排序、`answer_confidence < 0.75` 退回 L2。

## Phase 2 Shadow Mode 與 5 分鐘回滾機制

- `shadow_only: true`，`ece_max = 0.05`、`abstain_rate_max = 0.35`，區間 `0.75`–`0.85`。
- 異常時於 5 分鐘內透過 feature flag 一鍵回滾至 `L2_llm`。

## Workflow QA 與中性規範合規

- 遵守 `@workflow/workflow-qa/doc-size-gate.sh:1-307` 與 `@workflow/workflow-qa/check-agent-neutrality.sh:144-149`。

## 待驗證假設

- Phase 1 繁中 ECE 尚待實測驗證。

## 相容性風險

- `@workflow` `main` @ `c32019f` 已合併 `feat/workflow-l0-gates`，後續調整需保持路徑對齊。
