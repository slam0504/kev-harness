"""L1 Extractor for WF-08 (.md diff 操作語意引用與 SKIP 禁令檢核: Noul true / false).

Node Contract
-------------
- Node ID: `WF-08` (`workflow`, tier=`L1`, primitive=`noul`, threshold=`0.85`, fallback=`L2_llm`)
- Source Role: `direct_decision_excerpt`（真實來源摘錄本身即為待檢核之變更片段，不含跨 split 共用假設情境）。
- Purpose: 在 L0 副檔名白名單與 `:<line>`／反引號正則預篩後，判定文件變更是否更動規範操作語意
  或引用他處函式／指令行為：`true` 代表具操作語意異動（禁止 `SKIP`，須送審）；`false` 代表純文字、
  錯字或排版調整（可走白名單 `SKIP` 留痕）。

Read-Only Source Partition (Globally Disjoint across Splits)
------------------------------------------------------------
- `golden`:
  - `@workflow/teamwork-workflow/skill/references/audit-checklist.md`
  - `@workflow/README.md`
  - `@workflow/bdd-acceptance/bdd-acceptance-design.md`
- `train`:
  - `@workflow/teamwork-workflow/skill/scripts/check-artifacts.sh`
  - `@workflow/teamwork-workflow/skill/scripts/pre-audit.sh`
- `val`:
  - `@workflow/teamwork-workflow/skill/scripts/check-stale.sh`
  - `@workflow/teamwork-workflow/skill/scripts/scaffold-artifact.sh`
  - `@workflow/docs/acceptance/tw-ctx-opt-s1.tests.md`
  - `@workflow/docs/acceptance/swarm-research.tests.md`

Deterministic Labeling Rules (No Online LLM, Pure Function of `state`)
----------------------------------------------------------------------
僅依據待檢核變更正文 `body = strip_metadata_headers(source_excerpt)`（排除 `section_heading` 與元資料列，
並排除僅含標題與分隔線的空表格），與序號或 split 完全無關：
- `WF08_R1_SEMANTIC_FORBID_SKIP`: 片段命中程式碼／指令／行號／旗標正則（`:<line>`、反引號程式碼、
  `--flag`、`exit N`、`MUST/SHOULD/REQUIRED/FAIL/BLOCK`、shell 控制敘述 `if [` / `return ` / `function `）
  → `label = "true"` (`positive`)。
- `WF08_R3_BOUNDARY_NORMATIVE_WORDING`: 未命中程式碼正則，但包含 >= 1 個明確規範性語氣詞
  （`必須`、`嚴禁`、`禁止`、`不可`、`不得`、`退回`、`阻塞`、`門檻`、`結束碼`、`退出碼`、`白名單`、`強制`；
  移除泛用名詞 `審查`、`驗收`、`規則`，避免版本標頭或目錄註解被誤判）→ 保守禁止 `SKIP`，標 `label = "true"` (`boundary`)。
- `WF08_R2_PURE_PROSE_ALLOW_SKIP`: 兩者皆未命中（純說明文字、格式或敘述段落）
  → `label = "false"` (`negative`)。
"""

from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

from kevh import secrets
from kevh.dataset.extractors._common import (
    CandidateSample,
    keyword_hits,
    make_scenario_group_id,
    make_unit_key,
    regex_any,
    select_stratified_samples,
    strip_metadata_headers,
)
from kevh.dataset.extractors.wf_01 import sanitize_public_doc
from kevh.dataset.schema import SourceDoc
from kevh.dataset.sources import TextUnit

NODE_ID = "WF-08"
PRIMITIVE = "noul"
SOURCE_ROLE = "direct_decision_excerpt"

SOURCE_SPECS: tuple[tuple[str, str, str], ...] = (
    ("workflow", "teamwork-workflow/skill/references/audit-checklist.md", "golden"),
    ("workflow", "README.md", "golden"),
    ("workflow", "bdd-acceptance/bdd-acceptance-design.md", "golden"),
    ("workflow", "teamwork-workflow/skill/scripts/check-artifacts.sh", "train"),
    ("workflow", "teamwork-workflow/skill/scripts/pre-audit.sh", "train"),
    ("workflow", "teamwork-workflow/skill/scripts/check-stale.sh", "val"),
    ("workflow", "teamwork-workflow/skill/scripts/scaffold-artifact.sh", "val"),
    ("workflow", "docs/acceptance/tw-ctx-opt-s1.tests.md", "val"),
    ("workflow", "docs/acceptance/swarm-research.tests.md", "val"),
)

QUESTION_SPEC: dict[str, dict[str, Any]] = {
    "q": {
        "type": "noul",
        "instructions": (
            "依據 WF-08 規則，判定此文件或腳本變更摘錄是否更動規範操作語意、引用他處行號／函式／指令行為"
            "或驗收門檻（true = 具操作語意變動，禁止 SKIP 必須送審；false = 純文案／錯字／排版，可走 SKIP）。"
        ),
        "criteria": {
            "false": "純文字潤飾、錯字修正或排版整理，不改變任何操作規則或程式引用，可走 SKIP",
            "true": "更動規範操作語意、指令旗標、行號／函式引用或驗收門檻，保守禁止 SKIP",
        },
    }
}

SEMANTIC_REGEXES: tuple[str, ...] = (
    r":[0-9]+",
    r"`[^`]+`",
    r"--[a-z][a-z0-9-]+",
    r"\bexit\s+[0-9]+\b",
    r"\b(?:MUST|SHOULD|REQUIRED|FAIL|BLOCK)\b",
    r"^\s*(?:if\s+\[|return\s+|function\s+)",
)

NORMATIVE_KEYWORDS: tuple[str, ...] = (
    "必須",
    "嚴禁",
    "禁止",
    "不可",
    "不得",
    "退回",
    "阻塞",
    "門檻",
    "結束碼",
    "退出碼",
    "白名單",
    "強制",
)

_TABLE_SEPARATOR_LINE_RE = re.compile(r"^\|[\s\-:|]+\|$")


def _is_header_only_table(body: str) -> bool:
    lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
    return len(lines) == 2 and lines[0].startswith("|") and bool(_TABLE_SEPARATOR_LINE_RE.match(lines[1]))


def classify_state(state: Mapping[str, Any]) -> tuple[str, str, str]:
    """Pure deterministic WF-08 classifier depending solely on excerpt body in `state`."""
    body = strip_metadata_headers(str(state.get("source_excerpt", "")))

    has_code_ref = regex_any(body, SEMANTIC_REGEXES)
    norm_hits = keyword_hits(body, NORMATIVE_KEYWORDS)

    if has_code_ref:
        return "true", "positive", "WF08_R1_SEMANTIC_FORBID_SKIP"
    if norm_hits:
        return "true", "boundary", "WF08_R3_BOUNDARY_NORMATIVE_WORDING"
    return "false", "negative", "WF08_R2_PURE_PROSE_ALLOW_SKIP"


def build_candidate(unit: TextUnit, split: str) -> CandidateSample | None:
    """Build a single WF-08 candidate purely from a real source unit, skipping header-only tables."""
    body = strip_metadata_headers(unit.text)
    if _is_header_only_table(body):
        return None
    has_code_ref = regex_any(body, SEMANTIC_REGEXES)
    norm_hits = keyword_hits(body, NORMATIVE_KEYWORDS)
    state: dict[str, Any] = {
        "node_task": "SKIP 語意引用與規範變更檢核（WF-08）",
        "l0_regex_code_ref_detected": has_code_ref,
        "l0_normative_keywords": norm_hits[:6],
        "section_heading": unit.title,
        "source_lines": f"L{unit.start_line}-L{unit.end_line}",
        "source_excerpt": unit.text,
    }
    label, case_kind, rule_id = classify_state(state)
    return CandidateSample(
        state=state,
        label=label,
        case_kind=case_kind,
        rule_id=rule_id,
        source_ref=unit.source_ref,
        source_sha256=unit.source_sha256,
        scenario_group_id=make_scenario_group_id(NODE_ID, split, unit),
        decision_core=unit.text.strip(),
        source_role=SOURCE_ROLE,
        unit_key=make_unit_key(unit),
    )


def _build_split_candidates(units: Sequence[TextUnit], split: str) -> list[CandidateSample]:
    results: list[CandidateSample] = []
    for unit in units:
        cand = build_candidate(unit, split)
        if cand is not None:
            results.append(cand)
    return results


def extract(
    docs: Sequence[SourceDoc],
    *,
    node_meta: Mapping[str, Any],
    secret_patterns: Sequence[secrets.SecretPattern] | None = None,
    public_mode: bool = False,
) -> list[dict[str, Any]]:
    """Extract deterministic golden/train/val samples for WF-08."""
    active_docs = (
        [sanitize_public_doc(d, secret_patterns=secret_patterns) for d in docs]
        if public_mode
        else docs
    )
    return select_stratified_samples(
        node_id=NODE_ID,
        primitive=PRIMITIVE,
        docs=active_docs,
        node_meta=node_meta,
        question_spec=QUESTION_SPEC,
        build_candidates_fn=_build_split_candidates,
        preferred_buckets=(
            ("true", "positive"),
            ("true", "boundary"),
            ("false", "negative"),
        ),
        secret_patterns=secret_patterns,
    )
