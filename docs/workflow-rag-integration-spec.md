# Workflow × RAG-Harness L1 整合技術規格書

> **文件狀態**：Phase 1 可施工規格基線（`enables_l1_traffic: false`）
> **適用範圍**：`workflow` 多 Agent 調度層與 `rag-harness`（`setup/rag-lib`）之間的本地 L0/L1/L2 整合架構與保護邊界

---

## 架構總覽與版本對齊

本規格書定義 `workflow` 與 `rag-harness` 在導入 System 1（`kev` / `laya-multilingual`）L1 分層路由時的整合介面、前後置 L0 確定性護欄、`AH-05` 長脈絡裁剪管線、Phase 2 Shadow Mode 旁路觀測與 5 分鐘回滾程序。所有路徑引用均使用 `config/roots.json` 定義之 `@<alias>/<rel-path>` 相對別名，嚴禁寫入本機使用者絕對路徑或外部 URL。

### 對齊專案與基準 Commit

| 別名 | 角色與定位 | 分支 / 基準 Commit | 核心引用檔案 |
|---|---|---|---|
| `@workflow` | 上游工作流主幹（調度器、安裝器、L0 閘門與 QA 門禁） | `main` @ `c32019f`（已合併 `feat/workflow-l0-gates`） | `@workflow/lib/wf-dispatch.sh`、`@workflow/install.sh`、`@workflow/git-branch-workflow/skill/scripts/verify-trailers.sh`、`@workflow/teamwork-workflow/skill/scripts/l0-state-gate.py`、`@workflow/teamwork-workflow/skill/scripts/l0-audit-gates.py`、`@workflow/teamwork-workflow/skill/scripts/check-artifacts.sh`、`@workflow/bdd-acceptance/tools/ac_trace.py` |
| `@rag-harness` | 通用 SQLite FTS5 RAG 引擎與 Teamwork Adapter | `main` @ `afa991c` | `@rag-harness/setup/rag-lib/CONTRACTS.md`、`@rag-harness/setup/rag-lib/teamwork/tw_adapter.py` |
| `@spike06` | 三層路由矩陣、5,427 行 RAG 實證與量化基線 | `main` @ `dd01793` | `@spike06/REPORT.md`、`@spike06/docs/05-routing.md`、`@spike06/docs/07-roadmap.md` |

> **歷史脈絡說明**：`feat/workflow-l0-gates`（原開發期間曾分別於暫存 worktree `workflow-l0-integ` @ `84766a4`/`cfbfc36` 與 `workflow-l0-p3` @ `44a6398`/`c4674a0` 驗證）已於 `c32019f` 合併進 `@workflow` `main`（取代原施工前基準 `cf3a6bc`），舊暫存 worktree 已清除；本規格書所有 L0 閘門引用均已統一對齊 `@workflow` 主幹路徑。

### 知識庫狀態與紅線前提

1. **知識庫現況誠實揭露**：依 `@spike06/REPORT.md:83` 與 `@spike06/docs/03-nodes-ai-harness.md:6-9` 實地盤點，`ai-harness` 全庫 43 條 ruling（`m08`: 29、`m09`: 14）目前 `approved = 0`、`draft = 43`，`.harness-last-pull` 為 `2026-12-10`（`possibly stale`），且 `gas_docs_path` 為 `SOURCE_UNAVAILABLE`。凡涉及 `draft` 條目之評估與提示一律保留 `status: "draft"` 與「可能衝突，待核准」標註，嚴禁輸出為已核准之 Class C 阻斷。
2. **紅線不可下放原則**：21 個 L0 節點（含 `WF-02`、`WF-04`、`WF-05`、`WF-06`、`WF-07`、`WF-10`、`WF-11`、`WF-13`、`WF-14` 與 `AH-01`）與 2 個 L2 深度推理節點（`WF-09`、`AH-10`）嚴禁下放至 Kev/Laya；僅 11 個已註冊 L1 節點（含 `workflow` 的 `WF-01`、`WF-03`、`WF-08`、`WF-12`、`WF-15` 與 `ai_harness` 的 `AH-05` 等）可於 Phase 1 離線評測及後續 Shadow Mode 觀測。
3. **唯讀專案邊界**：`@workflow`、`@rag-harness`、`@ai-harness/knowledge/README.md` 與 `@gas-modules-private` 所在倉儲全程維持唯讀，所有 L1 包裝器與旁路邏輯以外層 sidecar 形式實作於本專案。

---

## 本地零外部相依 Adapter 契約

### 凍結邊界與零外部套件原則

- **凍結契約不改動**：嚴守 `@rag-harness/setup/rag-lib/ragcore/contracts.py:16` 定義之 `SCHEMA_VERSION = 1` 與 `@rag-harness/setup/rag-lib/ragcore/mcp_server.py:38-122` 中 `rag_query`、`rag_verify` 的 JSON Schema（`additionalProperties: false`、`annotations.readOnlyHint = true`）。L1 路由器不得新增欄位至 `rag_query` 或 `rag_verify` 參數，亦不得修改 `tw_adapter.py` 的原生 stdout JSON 結構。
- **純 Python 3.9+ stdlib 與雙相容性**：外層 L1 Adapter Wrapper 僅依賴 Python 3.9+ 標準函式庫（同時相容 Python 3.13），不引入網路框架或外部閘門套件。
- **僅吸收設計模式、零外部閘門依賴**：對 `@spike06/docs/01-oss-matrix.md` 盤點之 6 個早期閘門工具（含授權 `UNVERIFIED` 之早期閘門套件），本整合架構**僅吸收三態政策（`ALLOW / ASK / BLOCK`）與預算帳本（token/latency/cost budget ledger）設計模式**，禁止於 `pyproject.toml` 或執行環境安裝任何外部閘門套件。

### 三態政策與預算帳本對應

| 決策態 | 觸發條件 | Adapter 行為 | 對齊後置護欄 |
|---|---|---|---|
| `ALLOW` | 前置 L0 通過 + `answer_confidence >= abstain_threshold` + 預算帳本未超支 | 輸出 L1 推薦類別／排序，仍經 L0 後置輸出閘門覆核 | 通過 `WF-13` / `AH-01` 雜湊與 `draft` 鎖定 |
| `ASK` | `answer_confidence < abstain_threshold`（`0.75–0.85`）、多跳取代鏈或預算告警 | 主動棄權（Abstain），將完整脈絡退回 `L2_llm`（或標註 `human_review`） | 退回 `WF-09` / `AH-10` 層級深度推理 |
| `BLOCK` | L0 紅線命中（權限／鎖／狀態機／雜湊不符／`SOURCE_HASH_MISMATCH`／機密外洩） | 立即 fail-closed 阻斷（0 token 進 L1/L2） | 對齊 `tw_adapter.py` exit `1` |

### 外層 Wrapper 輸入／輸出 JSON Schema 與退出碼對齊

外層 L1 Sidecar Adapter 封裝 `@rag-harness/setup/rag-lib/teamwork/tw_adapter.py:306-309` 既有的 `canonical_json({"role", "ok", "payload"})` 輸出，並以獨立 sidecar 欄位或獨立 JSON 檔案記錄 L1 輔助判斷，不破壞既有 `tw_adapter.py` CLI 消費端。

#### 輸入 JSON Schema（Wrapper 請求與三原語型別化輸入）

```json
{
  "type": "object",
  "additionalProperties": false,
  "required": ["schema_version", "node_id", "role", "primitive", "query_text", "shadow_only"],
  "properties": {
    "schema_version": { "type": "integer", "const": 1 },
    "node_id": { "type": "string", "pattern": "^(WF|AH|GAS)-[0-9]{2}$" },
    "role": { "type": "string", "enum": ["explorer", "planner", "builder", "auditor", "sentinel"] },
    "primitive": { "type": "string", "enum": ["choice", "noul", "score"] },
    "query_text": { "type": "string", "minLength": 1 },
    "options": {
      "type": "array",
      "items": { "type": "string", "minLength": 1 },
      "minItems": 2,
      "uniqueItems": true
    },
    "proposition": { "type": "string", "minLength": 1 },
    "scale": {
      "type": "object",
      "additionalProperties": false,
      "required": ["min", "max"],
      "properties": {
        "min": { "type": "number" },
        "max": { "type": "number" },
        "step": { "type": ["number", "null"], "exclusiveMinimum": 0 }
      }
    },
    "shadow_only": { "type": "boolean" },
    "abstain_threshold": { "type": "number", "minimum": 0.75, "maximum": 0.85 },
    "budget": {
      "type": "object",
      "additionalProperties": false,
      "required": ["max_input_tokens", "max_latency_ms"],
      "properties": {
        "max_input_tokens": { "type": "integer", "minimum": 1 },
        "max_latency_ms": { "type": "integer", "minimum": 1 }
      }
    },
    "rag_context": {
      "type": "object",
      "additionalProperties": false,
      "properties": {
        "db_label": { "type": "string" },
        "project": { "type": ["string", "null"] },
        "limit": { "type": "integer", "minimum": 1 }
      }
    }
  },
  "allOf": [
    {
      "if": { "properties": { "primitive": { "const": "choice" } } },
      "then": { "required": ["options"] }
    },
    {
      "if": { "properties": { "primitive": { "const": "noul" } } },
      "then": { "required": ["proposition"] }
    },
    {
      "if": { "properties": { "primitive": { "const": "score" } } },
      "then": { "required": ["scale"] }
    }
  ]
}
```

- **三原語輸入來源明訂**：
  - `choice`（如 `WF-01`、`WF-15`）：`options` 由節點定義的有限類別清單注入（例如 `["簡單", "中等", "複雜"]`），不可留空或由模型自由發散類別。
  - `noul`（如 `WF-03`、`WF-08`、`WF-12`）：`proposition` 注入明確二元判斷命題（例如「是否包含高風險操作」或「是否影響使用者可見行為」）。
  - `score`（如 `AH-05`）：`scale` 明確定義評分上下界與步進（預設 `{"min": 0.0, "max": 1.0, "step": null}`）。

#### 輸出 JSON Schema（Wrapper 回應、三原語 `l1_decision` 與 Score／Confidence 分離）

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
    "l1_decision": {
      "type": "object",
      "additionalProperties": false,
      "required": ["primitive", "answer_confidence", "entropy_confidence", "abstained", "fallback_target"],
      "properties": {
        "primitive": { "type": "string", "enum": ["choice", "noul", "score"] },
        "selected_choice": { "type": ["string", "null"] },
        "options": {
          "type": "array",
          "items": { "type": "string", "minLength": 1 },
          "minItems": 2
        },
        "probability": { "type": ["number", "null"], "minimum": 0.0, "maximum": 1.0 },
        "decision": { "type": ["boolean", "null"] },
        "score": { "type": ["number", "null"] },
        "scale": {
          "type": "object",
          "additionalProperties": false,
          "required": ["min", "max"],
          "properties": {
            "min": { "type": "number" },
            "max": { "type": "number" },
            "step": { "type": ["number", "null"], "exclusiveMinimum": 0 }
          }
        },
        "answer_confidence": { "type": "number", "minimum": 0.0, "maximum": 1.0 },
        "entropy_confidence": { "type": ["number", "null"], "minimum": 0.0, "maximum": 1.0 },
        "abstained": { "type": "boolean" },
        "fallback_target": { "type": "string", "enum": ["none", "L2_llm", "human_review"] }
      },
      "allOf": [
        {
          "if": { "properties": { "primitive": { "const": "choice" } } },
          "then": { "required": ["selected_choice", "options"] }
        },
        {
          "if": { "properties": { "primitive": { "const": "noul" } } },
          "then": { "required": ["probability", "decision"] }
        },
        {
          "if": { "properties": { "primitive": { "const": "score" } } },
          "then": { "required": ["score", "scale"] }
        }
      ]
    },
    "budget_ledger": {
      "type": "object",
      "additionalProperties": false,
      "required": ["input_tokens", "latency_ms", "exceeded"],
      "properties": {
        "input_tokens": { "type": "integer", "minimum": 0 },
        "latency_ms": { "type": "number", "minimum": 0 },
        "exceeded": { "type": "boolean" }
      }
    },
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
        "warnings": { "type": "array", "items": { "type": "object" } },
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
              "warnings": { "type": "array", "items": { "type": "object" } }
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
              "warnings": { "type": "array", "items": { "type": "object" } }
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

- **三原語結果與型別化 `payload` 邊界（禁止任意欄位塞入 `payload`）**：
  - `choice` 必填 `selected_choice`（必屬輸入 `options` 之一；當 `abstained: true` 或 `BLOCK` 時為 `null`）與 `options`；`noul` 必填 `probability`（`[0.0, 1.0]` 校準機率）與 `decision`（`true`/`false`，棄權或阻斷時為 `null`）；`score` 必填 `score` 與 `scale`。
  - 共同欄位 `answer_confidence`、`entropy_confidence`、`abstained` 與 `fallback_target` 統一置於 `l1_decision`（`additionalProperties: false`）；`payload` 依 `@rag-harness/setup/rag-lib/teamwork/tw_adapter.py:333-712` 五角色契約（及 `@rag-harness/setup/rag-lib/teamwork/INTEGRATION.md:8-18`）100% 透傳既有角色輸出欄位（`explorer`：`query`/`result`/`index`/`hits`/`warnings`；`planner`：`query`/`index`/`constraints`/`excluded`/`warnings`；`builder`：`checked`/`failures`；`auditor`：`citations`/`checked`/`failures`；`sentinel`：`profile`/`violations`/`violation_codes`），並以頂層 `allOf` + `additionalProperties: false` 逐角色鎖定型別與必填鍵，禁止將未定義的 L1 決策屬性塞進 `payload` 或混用他角色欄位。
- **`Score` 原語語意分離（強制）**：依 `@spike06/docs/05-routing.md:62`，`score` 僅代表 `scale` 上之片段相關度或量表期望分數（供排序與預算裁剪），`answer_confidence`（或 `entropy_confidence`）才代表模型對自身判斷的不確定度並作為 `abstain_threshold` 棄權依據；兩者嚴禁合併或混用。
- **Kev 多題隔離規則**：呼叫 `kev` 進行多題評分（如 `AH-05` 批次片段裁剪）時，必須走 `is_hybrid()` / `forward_rows_batch()` 或「一題一列」獨立請求，禁止將多筆 chunk 問題共享未重置的混合快取狀態。

#### 退出碼對齊表（完全對齊 `tw_adapter.py`）

依 `@rag-harness/setup/rag-lib/ragcore/contracts.py:22-59`、`@rag-harness/setup/rag-lib/teamwork/tw_adapter.py:737-745` 與 `@rag-harness/setup/rag-lib/teamwork/INTEGRATION.md:22-31`，stderr 必為單行 `<CODE>: <訊息>` 且不得含本機絕對路徑：

| 退出碼 | 契約常數 | 意義 | 觸發條件（含 L0/L1 Wrapper） |
|---:|---|---|---|
| `0` | `EXIT_OK` | 成功（含 `NO_HITS` 與 `ASK` 正常退回） | 查詢或驗證通過；L1 `ALLOW` 或 `ASK` 安全退回 L2（Shadow Mode 下亦回 `0`） |
| `1` | `EXIT_VERIFY_FAILED` | 驗證／預檢／審查／寫回失敗（`ok: false`） | `DOC_NOT_FOUND`、`DOC_SUPERSEDED`、`SOURCE_HASH_MISMATCH`、`W001`–`W008` 違規、L0 紅線 `BLOCK` |
| `2` | `EXIT_UNAVAILABLE` | 資源不可用 | `INDEX_UNAVAILABLE`、`SOURCE_UNAVAILABLE`、`FTS5_UNAVAILABLE` |
| `3` | `EXIT_DATA_ERROR` | 資料解析失敗 | `CORPUS_PARSE_ERROR`、`PROFILE_VIOLATION` |
| `4` | `EXIT_CONFIG_ERROR` | 設定或護欄違規 | `PROFILE_INVALID`、`PROFILE_UNKNOWN`、`CONFIG_ERROR`（亦對齊 `wf-dispatch.sh` guardrail exit `4`） |
| `64` | `EXIT_USAGE_ERROR` | CLI 用法錯誤 | `USAGE_ERROR`（缺必填參數或未知子命令） |

---

## 前後置 L0 護欄銜接圖與節點映射

### 安裝、環境變數與調度隔離銜接

- **安裝與註冊**：`@workflow/install.sh:612-625` 透過 `--with-rag`、`--rag-db` 與 `--rag-repo-url` 設定 `roles.conf` 中的 `rag_harness_root` 與 `rag_db_path`，並於 `@workflow/install.sh:1285-1301` 呼叫 `@workflow/lib/rag-mcp-config.sh:96-118` 檢查唯讀 MCP 註冊狀態。
- **調度與唯讀防線**：`@workflow/lib/wf-dispatch.sh:732-787` 解析 `--rag-harness-root` / `WORKFLOW_RAG_HARNESS_ROOT` 與 `--rag-db` / `WORKFLOW_RAG_DB`，並透過 `_wf_validate_rag_value`（`@workflow/lib/wf-dispatch.sh:352-370`）與 `wf_validate_readonly_cmd`（`@workflow/lib/wf-dispatch.sh:108-229`）阻斷任何 `rag_draft`、`stage_draft`、`rebuild`、`--write` 等可寫操作（違規回 exit `4`）。
- **唯讀 Guidance 與冷啟動 MCP 隔離**：`RAG_ACTIVE=1` 時，`@workflow/lib/wf-dispatch.sh:262-292` 注入 `Read-Only RAG Context Guidance:`（僅開放 `rag_query`、`rag_verify` 與 `tw_adapter.py <role>`）；當 `RAG_ACTIVE=0` 且 `AC_ACTIVE=0`（且未設 `WORKFLOW_DISABLE_MCP_ISOLATION=1`）時，`@workflow/lib/wf-dispatch.sh:980-997` 透過 `agent_${AGENT}_mcp_isolation_argv` 強制冷啟動 MCP 隔離。

### L0 → L1 → L2 前後置護欄流程圖

```mermaid
flowchart LR
    Dispatch["workflow install.sh --with-rag / wf-dispatch.sh\nWORKFLOW_RAG_HARNESS_ROOT + WORKFLOW_RAG_DB"] --> L0Dispatch["L0 調度護欄\nwf_validate_readonly_cmd / MCP 隔離"]
    L0Dispatch --> L0State["L0 狀態與前置閘門\nWF-02/04/05/06/10 l0-state-gate.py\nWF-07 check-artifacts.sh skip --workdir\nWF-13 audit-preflight / AH-01 雜湊與 approved 過濾"]
    L0State -->|"紅線命中 / 測試失敗 / 權限或鎖"| Block["L0 BLOCK (0 token)\nexit 1 or 4"]
    L0State -->|"通過 L0 前置"| Sidecar["外層 L1 Sidecar (僅限 11 個 L1 節點)\nWF-01/03/08/12/15 與 AH-05 5,427 行展平裁剪"]
    Sidecar -->|"shadow_only=true"| ShadowLog["Phase 2 旁路非同步日誌\n(不改決策流 -> 全走 L2)"]
    Sidecar -->|"answer_confidence >= threshold (ALLOW)"| L0Post["L0 後置輸出與結案閘門\nWF-11 verify-refs / WF-14 verify-trailers.sh\nBDD ac_trace.py --red --phase / draft 標註鎖"]
    Sidecar -->|"answer_confidence < threshold (ASK) 或多跳"| L2["L2 深度推理\nWF-09 / AH-10 / 完整 LLM 審查"]
    L2 --> L0Post
```

### 全量 Workflow 與 RAG 核心節點銜接對照表

| 節點 ID | 層級 | 對應實作腳本與行號 | 銜接時機與契約說明 |
|---|---|---|---|
| `WF-02` | `L0` | `@workflow/teamwork-workflow/skill/scripts/l0-state-gate.py:361-425`、`962-964` | `route-plan`：解析里程碑數與相依 DAG 平行軌，不交由 L1 |
| `WF-04` | `L0` | `@workflow/teamwork-workflow/skill/scripts/l0-state-gate.py:427-471`、`966-968` | `audit-route`：單一非 `skipped-audit` 里程碑直接切 `--mode final` |
| `WF-05` | `L0` | `@workflow/teamwork-workflow/skill/scripts/l0-state-gate.py:473-573`、`970-972` | `escalation`：依退回輪次計數確定性升級（`fast -> default -> high`） |
| `WF-06` | `L0` | `@workflow/teamwork-workflow/skill/scripts/l0-state-gate.py:575-863`、`974-996` | `succession`：四門檻計數判定，達標產出 `handover.md` |
| `WF-07` | `L0` | `@workflow/teamwork-workflow/skill/scripts/check-artifacts.sh:493-710` | `skip --workdir`：比對真實 `git diff` 與 untracked 差集，嚴格白名單驗證 |
| `WF-10` | `L0` | `@workflow/teamwork-workflow/skill/scripts/l0-state-gate.py:865-952`、`998-1008` | `confirm-gate`：`3C` 確認輪資格硬閘門 |
| `WF-11` | `L0` | `@workflow/teamwork-workflow/skill/scripts/l0-audit-gates.py:890-1305` | `verify-refs`：驗證審計報告 `[阻塞]` `<path>:<line>` 與命令證據 |
| `WF-13` | `L0` | `@workflow/teamwork-workflow/skill/scripts/l0-audit-gates.py:1308-1407` | `audit-preflight`：核對 `[ac:...]` 登記、`SOURCE_HASH_MISMATCH`、`draft` 禁 Class C 與唯讀回寫禁止 |
| `WF-14` | `L0` | `@workflow/git-branch-workflow/skill/scripts/verify-trailers.sh:28-39`、`220-310` | `git interpret-trailers` 驗證 `Reviewed-SHA` / `Skip-Review`、`Refs`、`Phase`；搭配 `@workflow/bdd-acceptance/tools/ac_trace.py:1180-1240` `--red --phase` 驗證紅燈 commit `Phase` trailer |
| `WF-01` | `L1` | `@spike06/docs/02-nodes-workflow.md:39` | 任務分級（`choice`，`threshold: 0.85`）；L0 先統計檔數與高風險詞，低信心退回 `L2_llm` |
| `WF-03` | `L1` | `@spike06/docs/02-nodes-workflow.md:40` | 高風險操作獨立切片檢核（`noul`，`threshold: 0.85`）；低信心退回 `L2_llm` |
| `WF-08` | `L1` | `@spike06/docs/02-nodes-workflow.md:41` | `.md` diff `SKIP` 操作語意檢核（`noul`，`threshold: 0.85`）；信心不足禁 `SKIP` |
| `WF-12` | `L1` | `@spike06/docs/02-nodes-workflow.md:42` | BDD 行為影響二元判定（`noul`，`threshold: 0.85`）；不確定一律視為有影響 |
| `WF-15` | `L1` | `@spike06/docs/02-nodes-workflow.md:43` | `git-branch-workflow` 適用範圍與免審預篩（`choice`，`threshold: 0.85`）；低信心退回 `L2_llm` |
| `WF-09` | `L2` | `@spike06/docs/02-nodes-workflow.md:51` | 雙層阻塞第二層重大三條件與靜默失敗盲區：**永久保留 L2** |
| `AH-01` | `L0` | `@spike06/docs/03-nodes-ai-harness.md:28` | `status == approved` 過濾與 `SOURCE_HASH_MISMATCH` 雜湊核對：**強制排在 `AH-05` 之前** |
| `AH-05` | `L1` | `@spike06/docs/05-routing.md:58-85` | 5,427 行 RAG JSON 展平裁剪（`score`，`threshold: 0.75`）；低信心退回 `L2_llm` |
| `AH-10` | `L2` | `@spike06/docs/03-nodes-ai-harness.md:51` | 跨版取代鏈部分子句矛盾裁決：**永久保留 L2** |

---

## AH-05 5,427 行 RAG JSON 展平裁剪管線

### 問題實證出處與實測原始證據（5,427 行 JSON）

依實測與研究紀錄 `@spike06/REPORT.md:25`、`@spike06/REPORT.md:83`、`@spike06/docs/05-routing.md:60` 與 `@spike06/data/decision_nodes_ai_harness.json:64`，呼叫 `ai-harness-rag` `rag_query("M09 鎖 fence 裁示", limit=5)` 回傳高達 **5,427 行 JSON**，單一 `module-spec` chunk 夾帶跨多版修訂（`v1.7–v2.0`、`B332–F88`）；依 `@spike06/REPORT.md:191` 敏感度分析，未經展平壓縮直接注入會將輸入暴增至約 `24,000` tokens 且 L1 誤差升高；直接交由 System 1 推理長文又易發生多跳取代失效。

> **實測落盤原始證據（已獨立核實 5,427 行）**：
> - **原始證據檔**：`tests/fixtures/specs/workflow_rag/ah05_rag_query_live_5427.json`
> - **SHA-256**：`888474d20dceee61daded31769514c0f57c4090d050c06d88aaccf3e7e2167dc`
> - **查詢來源與實測摘要**：透過唯讀 MCP `ai-harness-rag` 呼叫 `rag_query(text="M09 鎖 fence 裁示", limit=5)`，經 `json.dumps(d, ensure_ascii=False, indent=2) + "\n"` 落盤；核對 `result = "HITS"`、`query.text = "M09 鎖 fence 裁示"`、`query.limit = 5`、`len(hits) = 5`、`index.schema_version = 1`、`index.fingerprint = "894a206f798d71066e8bce4935ecc8ddef801725db264923c8a6469b2bd9712c"`，實檔行數（`wc -l` 與 `splitlines()`）皆嚴格為 **`5,427` 行**，與 `@spike06/REPORT.md:25`、`@spike06/docs/05-routing.md:60` 互相印證，且經 `secret_scan.py` 確認 0 findings。
> - **CLI 等價重現介面**：亦對應 `@rag-harness/setup/rag-lib/rag.py`（介面定義見 `@rag-harness/setup/rag-lib/ragcore/cli.py:201-247`）：
>
> ```bash
> python3 setup/rag-lib/rag.py query \
>   --db "${WORKFLOW_RAG_DB}" \
>   --text "M09 鎖 fence 裁示" \
>   --limit 5 \
>   | python3 -m json.tool | wc -l
> ```

### 外層 Wrapper / Sidecar 四階段管線

本管線作為 `@rag-harness/setup/rag-lib/ragcore/mcp_server.py` 與 `tw_adapter.py` 之外層 sidecar 執行，絕不更動 `rag_query` 回傳結構與 `SCHEMA_VERSION = 1`：

1. **Stage 1 — `AH-01` L0 前置驗證與展平（必先於 L1）**：
   - 呼叫 `tw_adapter.py planner` 或 `service.verify()` 核對 `verification_state`（攔截 `SOURCE_HASH_MISMATCH`、`LINES_OUT_OF_RANGE`），檢查 `status == approved` 與 `inactive_statuses`（`superseded`、`deprecated`、`historical`）。
   - 若命中華容中全部 `draft` 條目（`approved = 0`、`draft = 43`），強制附加 `status: "draft"` 與「可能衝突，待核准」標記，嚴禁轉成已核准決策。
   - **結構化展平（Deterministic Flatten）**：依 `doc_id`、`chunk_id`（`<project>:<doc_id>#<ord>`）、修訂版本與 `supersedes`/`superseded_by` 邊界切分長段落，移除冗餘 JSON 包裝鍵並保留 `doc_id` 與出處錨點。
2. **Stage 2 — `AH-05` L1 `Score` 相關度裁剪**：
   - 以 `kev`（一題一列或 `forward_rows_batch()`）對展平後候選片段執行 `Score` 原語評分，目標壓縮約 70%（對應 `@spike06/docs/07-roadmap.md:58` 壓縮漂移監測基準）。
   - **欄位分離**：以 `score` 排序並擷取 Top-K 高相關片段；以獨立 `answer_confidence`（非 `score`）評估判斷把握度。
3. **Stage 3 — 棄權門檻與 L2 退回**：
   - 當 `answer_confidence < 0.75`（`config/nodes.json` 註冊之 `AH-05` 門檻）、片段間出現跨版部分子句衝突（例如 `F88` 僅取代 `F73` 節奏）或超出單次預算帳本上限時，強制轉為 `policy_state = "ASK"`，將已核對出處與候選原文退回 `L2_llm`（`AH-10` 深度合讀）。
4. **Stage 4 — L0 後置輸出閘門**：
   - 檢查輸出不可含禁用確認詞（`SEC005`）、不可含本機使用者絕對路徑（`SEC004`）或外部 URL（`SEC003`），並維持 `WF-13` `audit-preflight` 登記一致。

---

## Phase 2 Shadow Mode 與 5 分鐘回滾機制

### 旁路非同步日誌 JSON Schema（`shadow_only: true`）

依 `@spike06/docs/07-roadmap.md:56-59` 與 `@spike06/docs/07-roadmap.md:77`，Phase 2 僅於通過 Phase 1 離線校準（`ece_max = 0.05`、`abstain_rate_max = 0.35`、`abstain_threshold_range = [0.75, 0.85]`）後啟動。Shadow Mode 嚴格設定 **`shadow_only: true`**，L1 推論結果**絕不介入決策流向**，主流程 100% 由既有 L0 + L2 執行，僅將比對紀錄非同步寫入本地 `.scratch/shadow-logs/*.jsonl`（嚴禁寫入源程式碼片段、密鑰、PII、URL 或本機使用者絕對路徑，須通過 `secret_scan.py`）：

```json
{
  "type": "object",
  "additionalProperties": false,
  "required": [
    "schema_version",
    "timestamp_utc",
    "trace_id",
    "node_id",
    "shadow_only",
    "decision_applied",
    "model_id",
    "primitive",
    "score",
    "answer_confidence",
    "abstain_threshold",
    "l1_abstained",
    "l1_pred",
    "l2_actual",
    "agreed",
    "ah05_raw_lines",
    "ah05_retained_lines",
    "latency_ms",
    "peak_memory_mb"
  ],
  "properties": {
    "schema_version": { "type": "integer", "const": 1 },
    "timestamp_utc": { "type": "string" },
    "trace_id": { "type": "string" },
    "node_id": { "type": "string", "pattern": "^(WF|AH|GAS)-[0-9]{2}$" },
    "shadow_only": { "type": "boolean", "const": true },
    "decision_applied": { "type": "boolean", "const": false },
    "model_id": { "type": "string" },
    "primitive": { "type": "string", "enum": ["choice", "noul", "score"] },
    "score": { "type": ["number", "null"] },
    "answer_confidence": { "type": "number", "minimum": 0.0, "maximum": 1.0 },
    "abstain_threshold": { "type": "number", "minimum": 0.75, "maximum": 0.85 },
    "l1_abstained": { "type": "boolean" },
    "l1_pred": { "type": "string" },
    "l2_actual": { "type": "string" },
    "agreed": { "type": "boolean" },
    "ah05_raw_lines": { "type": ["integer", "null"] },
    "ah05_retained_lines": { "type": ["integer", "null"] },
    "latency_ms": { "type": "number", "minimum": 0 },
    "peak_memory_mb": { "type": "number", "minimum": 0 }
  }
}
```

### 低信心自動棄權退回與雙指標監控

- **棄權區間與門檻**：全系統採用 `config/thresholds.json` 唯一門檻：`ece_max = 0.05`、`abstain_rate_max = 0.35`、`abstain_threshold_range = [0.75, 0.85]`。任一節點 `answer_confidence < threshold`（如 `AH-05` 為 `0.75`，`WF-01/03/08/12/15` 為 `0.85`）即自動記錄 `l1_abstained: true` 並退回 `L2_llm`。
- **觀察期出閘條件**：連續 `>= 200` 筆線上影子請求滾動實測 `ECE <= 0.05`、高風險漏攔 `= 0`、`abstain_rate <= 0.35`、且 `AH-05` 5,427 行 RAG 展平壓縮無跨版多跳截斷失真。

### 5 分鐘回滾機制（觸發條件與執行步驟）

#### 自動／人工觸發條件（命中任一即回滾）

1. **校準或準確度劣化**：任意滑動視窗（`>= 50` 筆）實測 `ECE > 0.05`，或出現 `>= 1` 次高風險偽陰性漏攔（相較 `L2_llm` 基線）。
2. **棄權率或資源失控**：`abstain_rate > 0.35` 持續兩輪檢查，或本機統一記憶體／p95 延遲超出現行預算帳本上限。
3. **裁剪截斷與安全違規**：`AH-05` 裁剪遺漏有效 `supersedes`／`draft` 標註，或旁路日誌觸發 `secret_scan.py` 任一規則告警。

#### 5 分鐘內一鍵回滾步驟（節點級 Feature Flag）

1. **第 0–1 分鐘（立即止血）**：將全域環境旗標 `KEVH_L1_ENABLED=0` 或節點級開關（`config/feature_flags.json` 或對應環境覆寫 `KEVH_NODE_<ID>_MODE=l2_only` / `shadow_only`）切換為停用 L1 流量，於 `wf-dispatch.sh` 與外層 sidecar 下一次調度立即生效（0 重啟延遲）。
2. **第 1–3 分鐘（驗證降級狀態）**：確認目標節點全量流量已退回 `L2_llm`（或旁路完全關閉），並確認 L0 前後置閘門（`l0-state-gate.py`、`l0-audit-gates.py`、`verify-trailers.sh`、`AH-01` 雜湊核對）維持啟用且零放寬。
3. **第 3–5 分鐘（封存與稽核）**：執行 `secret_scan.py` 確認旁路日誌無外洩、凍結觸發時段之 `.scratch/shadow-logs/` 供離線覆盤，並於進度紀錄註記回滾事件與受影響 `node_id`。

---

## Workflow QA 與中性規範合規

- **核心規範檔案大小上限**：依據 `@workflow/workflow-qa/doc-size-gate.sh:1-307` 與 `@workflow/workflow-qa/doc-size-limits.conf:5-13`，`teamwork-workflow/skill/SKILL.md` 上限為 `16000` bytes、`git-branch-workflow/skill/SKILL.md` 為 `20000` bytes、`bdd-acceptance/skill/SKILL.md` 為 `36000` bytes（參考檔 `6000`–`14000` bytes、`teamwork-spec.md` `24000` bytes）。因此所有 L1 adapter、5,427 行展平管線與 shadow logger 實作**必須獨立於外層 adapter 腳本**，絕不將程式碼或長篇 schema 塞進 `SKILL.md`。
- **Agent 中立性**：依據 `@workflow/workflow-qa/check-agent-neutrality.sh:144-149`，寫入 `workflow` 規範檔與共用腳本之內容嚴禁寫死特定供應商或模型名稱（須透過角色配置與中性術語描述）。
- **Bash 3.2 相容與冷啟動 MCP 隔離**：未來任何銜接至 `@workflow/lib/wf-dispatch.sh` 或 `@workflow/install.sh` 的 shell 包裝層皆須通過 macOS `/bin/bash` 3.2 相容檢核（禁用 Bash 4+ 關聯陣列與 `mapfile`）與 ShellCheck 檢查，並尊重 `WORKFLOW_DISABLE_MCP_ISOLATION` 與冷啟動 MCP 隔離契約。

---

## 待驗證假設

1. **繁體中文與領域校準假設（已完成零微調 Phase 1 實測；條件式 LoRA 與後續驗證待測）**：`@spike06/data/quant_model.json` 原標註為 `UNVERIFIED` 之項目已完成零微調 Phase 1 黃金集（`497` 筆，11 個 L1 節點）與 `val`（`135` 筆）離線實測，詳見 `reports/phase1-ece-benchmark.md` 與 `reports/phase1-ece-benchmark.json`：溫度縮放校準後 ECE 分別為 `kev-4b` `0.0537`、`laya-multilingual` `0.0613`、`kev-0.8b` `0.0813`，三者皆未達 `ECE <= 0.05` 且棄權率偏高（`τ=0.80` 時 `kev-4b` 為 `0.8712`、`kev-0.8b` 與 `laya-multilingual` 皆為 `1.0000`），系統已依門檻誠實原則回報頂層裁決 **`TRIGGER_LORA`**、`enables_l1_traffic = false`，並因缺乏 497 筆黃金集實測 L2 基準而將 `l2_baseline_fn_rate` 誠實記為 `null`。**尚待驗證項目**：條件式 LoRA 微調後之 ECE／棄權率改善幅度、實測 L2 偽陰性基準、`AH-05` 壓縮品質與 Phase 2 Shadow Mode 線上觀察。
2. **`AH-05` 70% 壓縮無失真假設**：原始 5,427 行 RAG JSON 已於 `tests/fixtures/specs/workflow_rag/ah05_rag_query_live_5427.json` 實測落盤並核實行數與查詢來源，但將該 5,427 行 JSON 經 L0 展平後再由 `AH-05` `Score` 裁剪 70%，是否會截斷跨版修訂的間接取代線索，尚待 Phase 1/2 對照實測確認。
3. **43 條 `draft` ruling 核准進度**：目前 `ai-harness` 全庫 `approved = 0`、`draft = 43`（`m08`: 29、`m09`: 14），在完成人工審核升級前，`Planner` 有效 `constraints` 覆蓋率可能偏低且大量命中 `excluded (not_approved)`。
4. **冷啟動延遲與記憶體預算**：在 Apple M1 Max 64GB 環境同時載入 `kev` MLX 模型與執行 `tw_adapter.py` + SQLite FTS5 查詢時，並行子代理的統一記憶體峰值需實測驗證是否低於預算上限。

---

## 相容性風險

1. **`workflow` L0 整合基準對齊與後續上游演進風險**：`feat/workflow-l0-gates`（原暫存於 `workflow-l0-integ` 與 `workflow-l0-p3` worktree）已於 `c32019f` 合併進 `@workflow` `main`（取代原施工前基準 `cf3a6bc`），舊暫存 worktree 已清除，現行 L0 腳本（`l0-state-gate.py`、`l0-audit-gates.py`、`verify-trailers.sh`、`check-artifacts.sh skip --workdir`、`ac_trace.py --phase`）已統一駐留於 `@workflow`；若未來上游 `main` 調整路徑或旗標，外層 adapter 與規格引用須同步對齊並重跑 `verify_specs.py`。
2. **`gas_docs_path` 缺漏與來源過期**：`.harness-last-pull`（`2026-12-10`）可能過期且 `gas_docs_path` 為 `SOURCE_UNAVAILABLE`，可能導致 `tw_adapter.py` 頻繁輸出 `warnings` 或 `SOURCE_UNAVAILABLE`，進而使 L1 觸發保守棄權（`abstain_rate` 升高）。
3. **MCP `additionalProperties: false` 擴充限制**：`rag_query` 與 `rag_verify` 契約已凍結，若未來需要在遠端 MCP 模式下直接回傳 L1 `score` 與 `answer_confidence`，無法直接擴充既有 MCP 工具回傳鍵，必須維持 CLI / Sidecar 外層通道。
4. **`kev` 混合架構批次狀態污染風險**：若呼叫端誤用非隔離批次路徑或對 `jaredpalmer/kev` 使用錯誤的 PyPI 套件安裝，將導致 logits 校準失真或產生靜默推論錯誤（必須鎖定 source 安裝與 `is_hybrid()` / `forward_rows_batch()` 隔離）。
5. **macOS Bash 3.2 與 GNU/BSD 工具差異**：如 `@workflow/teamwork-workflow/skill/scripts/check-artifacts.sh:5` 註記，macOS BSD `awk` 在 UTF-8 locale 下 `strcoll()` 可能誤判中文標題相等，任何與 `workflow` 共用之 shell 檢查皆須顯式設定 `LC_ALL=C`。
