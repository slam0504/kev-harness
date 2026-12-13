# Bad Fixture: Missing Raw Evidence Disclosure

## 本地零外部相依 Adapter 契約

- 退出碼 `0` / `1` / `2` / `3` / `4` / `64`，`SCHEMA_VERSION = 1`，`additionalProperties: false`，`ALLOW` / `ASK` / `BLOCK`，`selected_choice`、`options`、`probability`、`decision`、`score`、`scale`、`answer_confidence`、`entropy_confidence`、`abstained`。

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

- `@workflow/lib/wf-dispatch.sh:262-292`
- `@workflow/git-branch-workflow/skill/scripts/verify-trailers.sh:28-39`
- `@workflow/teamwork-workflow/skill/scripts/l0-state-gate.py:955-1010`
- `@workflow/teamwork-workflow/skill/scripts/l0-audit-gates.py:890-1407`
- `@workflow/teamwork-workflow/skill/scripts/check-artifacts.sh:493-710`
- `@workflow/bdd-acceptance/tools/ac_trace.py:1180-1240`
- `@rag-harness/setup/rag-lib/teamwork/tw_adapter.py:1-50`
- `WF-01`、`WF-02`、`WF-03`、`WF-04`、`WF-05`、`WF-06`、`WF-07`、`WF-08`、`WF-09`、`WF-10`、`WF-11`、`WF-12`、`WF-13`、`WF-14`、`WF-15`、`AH-01`、`AH-05`、`AH-10`。

## AH-05 5,427 行 RAG JSON 展平裁剪管線

- 僅提及 `@spike06/REPORT.md:25` 與 `@spike06/docs/05-routing.md:58-85` 的 `5,427` 行，既未引用真實 5,427 行原始檔也未誠實揭露缺口。

## Phase 2 Shadow Mode 與 5 分鐘回滾機制

- `shadow_only: true`，`0.05`、`0.35`、`0.75`、`0.85`，5 分鐘回滾。

## Workflow QA 與中性規範合規

- 遵守 `@workflow/workflow-qa/doc-size-gate.sh:1-307` 與中性規範。

## 待驗證假設

- 假設項。

## 相容性風險

- 風險項。
