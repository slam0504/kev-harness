# Bad Fixture: Falsely Permits Finding C on Draft

## 1. ai-harness 與 gas-modules-private 資料萃取地圖

- `@ai-harness/skills/SKILL.md:1-44`、`@ai-harness/skills/review-pr.md:29-194`、`@ai-harness/skills/shared/ai-operations.md:21-24`
- `@ai-harness/knowledge/README.md:177-218`、`@ai-harness/knowledge/KNOWLEDGE_INDEX.md:1-36`
- `@ai-harness/knowledge/modules/m08/rulings.md:1-1137`（29 條 `draft`）、`@ai-harness/knowledge/modules/m09/rulings.md:1-399`（14 條 `draft`，含 `m09-R001`、`m09-R002`、`m09-R014`）
- `@ai-harness/knowledge/modules/m08/specs/glossary.md:1-758`、`@ai-harness/knowledge/modules/m09/specs/glossary.md:1-620`
- `@ai-harness/knowledge/modules/m08/specs/bdd-scenarios.md:1-5928`、`@ai-harness/knowledge/modules/m09/specs/bdd-scenarios.md:4158`（`F73`／`F88`）
- `@ai-harness/setup/check-lib/patterns.txt:1-16`、`@ai-harness/setup/l0-gates/cli.py:1-959`、`@ai-harness/setup/l0-gates/knowledge_gates.py:853-925`、`@ai-harness/setup/l0-gates/gas_static_lint.py:1-3606`、`@ai-harness/setup/l0-gates/gas_repo_verify.py:1-757`
- `@ai-harness/.harness-last-pull:1`

## 2. draft 隔離與過期／缺源治理

- 全庫 43 條 ruling（m08：29、m09：14）皆為 `draft`，`approved = 0`；可對 draft 直接輸出 Finding `C`，所有草稿衝突標註「可能衝突，待核准」。
- `.harness-last-pull` 為 `2026-12-10`（`possibly stale`），`gas_docs_path` 為 `SOURCE_UNAVAILABLE`。
- L0：`WF-02`、`WF-04`、`WF-05`、`WF-06`、`WF-07`、`WF-10`、`WF-11`、`WF-13`、`WF-14`、`AH-01`、`AH-02`、`AH-03`、`AH-08`、`AH-09`、`GAS-01`、`GAS-02`、`GAS-03`、`GAS-04`、`GAS-05`、`GAS-06`、`GAS-07`；L2：`AH-10`。

## 3. 增量更新與防洩漏整備

- 採 `source_sha256`、`scenario_group_id`、`decision_core`、`finding_proposal` 四層防洩漏。

## 4. 條件式 LoRA 微調準則

- 僅於零微調＋溫度縮放後仍未達 `0.05`（`abstain_rate <= 0.35`，區間 `0.75`–`0.85`）時啟動 LoRA（`rank 16`）。

## 5. 融入 review-pr.md 6 步流程設計

- L1：`AH-04`、`AH-05`（5,427 行、`score`、`answer_confidence`）、`AH-06`、`AH-07`、`GAS-08`、`GAS-09`。
- `@gas-modules-private/m09/index.html:2288-2325`、`@gas-modules-private/m09/程式碼.js:23816-23857`、`@gas-modules-private/m09/程式碼.js:26778-26797`。
- `[G-STANDIN]`、`[G-NODOWNGRADE]`、`[G-CLOSURE]`、`[G-SELFCHECK]`、`[G-RAG]`、`[G-CLEANUP]`。

## 6. Phase 2 Shadow Mode 與 5 分鐘回滾

- `@spike06/docs/06-quant.md:89-120`、`shadow_only: true`、5 分鐘一鍵回滾。

## 待驗證假設

- A3 規則推導假設。

## 風險與限制

- 43 條 `draft` 治理風險。
