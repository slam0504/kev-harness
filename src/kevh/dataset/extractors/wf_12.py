"""L1 Extractor for WF-12 (BDD 行為影響適用性判定: Noul true / false).

Node Contract
-------------
- Node ID: `WF-12` (`workflow`, tier=`L1`, primitive=`noul`, threshold=`0.85`, fallback=`L2_llm`)
- Source Role: `direct_decision_excerpt`（真實來源摘錄本身即為待判定之變更片段，不含跨 split 共用假設情境）。
- Purpose: 依 `bdd-acceptance` 規格以「行為影響」判定變更是否須套用 BDD 驗收流程：
  `true` 代表影響使用者可見行為、權限、路由、資料正確性或對外介面（含設定檔）或無法判定（保守視為有影響）；
  `false` 代表純文件、註解、格式調整或行為不變敘述。

Read-Only Source Partition (Globally Disjoint across Splits)
------------------------------------------------------------
- `golden`:
  - `@workflow/bdd-acceptance/skill/SKILL.md`
  - `@workflow/bdd-acceptance/bdd-acceptance-design-v5-per-case.md`
  - `@workflow/bdd-acceptance/tools/ac_trace.py`
- `train`:
  - `@workflow/bdd-acceptance/tools/acceptance-spec.md`
  - `@workflow/lib/wf-dispatch.sh`
  - `@workflow/lib/installer-lib.sh`
- `val`:
  - `@workflow/bdd-acceptance/tools/test-manifest.md`
  - `@workflow/lib/workflow-common.sh`

Deterministic Labeling Rules (No Online LLM, Pure Function of `state`)
----------------------------------------------------------------------
僅依據待判定變更正文 `body = strip_metadata_headers(source_excerpt)`（排除 `section_heading` 與元資料列，
避免章節標題中的「紅燈／指紋／腳本」把純日期版本標頭或路徑索引錯標為影響行為），與序號或 split 完全無關：
- `WF12_R1_BEHAVIOR_IMPACT`: 命中 >= 1 個直接行為／執行路徑訊號（`def `、`return `、`raise `、
  `exit `、`bug`、`路由`、`指紋`、`結束碼`、`cli`、`dispatch`、`schema`、`驗證`、`紅燈`、`權限`、
  `資料正確性`、`功能`、`行為`）→ `label = "true"` (`positive`)。
- `WF12_R3_BOUNDARY_UNCERTAIN_CONSERVATIVE`: 未命中直接行為訊號，但命中 >= 1 個設定檔／預設門檻／
  參數／重構邊界訊號（`設定檔`、`config`、`default`、`預設`、`門檻`、`threshold`、`flag`、`參數`、
  `環境`、`重構`、`邊界`、`無法判斷`、`腳本`、`變數`；純檔案路徑索引列表不計入 `腳本`）→ 依保守原則標
  `label = "true"` (`boundary`)。
- `WF12_R2_NO_BEHAVIOR_IMPACT`: 兩者皆未命中（純文件、註解、日期標頭、路徑清單或排版說明）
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
    select_stratified_samples,
    strip_metadata_headers,
)
from kevh.dataset.extractors.wf_01 import sanitize_public_doc
from kevh.dataset.schema import SourceDoc
from kevh.dataset.sources import TextUnit

NODE_ID = "WF-12"
PRIMITIVE = "noul"
SOURCE_ROLE = "direct_decision_excerpt"

SOURCE_SPECS: tuple[tuple[str, str, str], ...] = (
    ("workflow", "bdd-acceptance/skill/SKILL.md", "golden"),
    ("workflow", "bdd-acceptance/bdd-acceptance-design-v5-per-case.md", "golden"),
    ("workflow", "bdd-acceptance/tools/ac_trace.py", "golden"),
    ("workflow", "bdd-acceptance/tools/acceptance-spec.md", "train"),
    ("workflow", "lib/wf-dispatch.sh", "train"),
    ("workflow", "lib/installer-lib.sh", "train"),
    ("workflow", "bdd-acceptance/tools/test-manifest.md", "val"),
    ("workflow", "lib/workflow-common.sh", "val"),
)

QUESTION_SPEC: dict[str, dict[str, Any]] = {
    "q": {
        "type": "noul",
        "instructions": (
            "依據 bdd-acceptance 適用規則（WF-12），判斷此變更摘錄是否影響使用者可見行為、路由、資料正確性"
            "或對外介面（含設定檔）；無法判定是否影響行為時一律保守回報 true（須走 BDD 驗收）。"
        ),
        "criteria": {
            "false": "不影響行為（純文件、註解、排版格式調整或行為不變重構），可省略 BDD 驗收流程",
            "true": "影響行為（功能、修 bug、路由、設定檔、資料正確性或無法判定），須啟動 BDD 驗收",
        },
    }
}

DIRECT_BEHAVIOR_SIGNALS: tuple[str, ...] = (
    "def ",
    "return ",
    "raise ",
    "exit ",
    "bug",
    "路由",
    "指紋",
    "結束碼",
    "cli",
    "dispatch",
    "schema",
    "驗證",
    "紅燈",
    "權限",
    "資料正確性",
    "功能",
    "行為",
)

CONFIG_BOUNDARY_SIGNALS: tuple[str, ...] = (
    "設定檔",
    "config",
    "default",
    "預設",
    "門檻",
    "threshold",
    "flag",
    "參數",
    "環境",
    "重構",
    "邊界",
    "無法判斷",
    "腳本",
    "變數",
)

# Pure file-path inventory bullets (e.g., "- 核對腳本：`../tools/ac_trace.py`" or "- 現行腳本：`[LOCAL_PATH]`")
# carry no behavior-change semantics.
_PATH_LISTING_LINE_RE = re.compile(
    r"^\s*[-*]\s*[^：:\n]{1,16}[：:]\s*`[^`]+`",
)


def _is_pure_path_listing(body: str) -> bool:
    lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
    return bool(lines) and all(_PATH_LISTING_LINE_RE.match(ln) for ln in lines)


def classify_state(state: Mapping[str, Any]) -> tuple[str, str, str]:
    """Pure deterministic WF-12 classifier depending solely on excerpt body in `state`."""
    body = strip_metadata_headers(str(state.get("source_excerpt", "")))
    if _is_pure_path_listing(body):
        return "false", "negative", "WF12_R2_NO_BEHAVIOR_IMPACT"

    behavior_hits = keyword_hits(body, DIRECT_BEHAVIOR_SIGNALS)
    config_hits = keyword_hits(body, CONFIG_BOUNDARY_SIGNALS)

    if behavior_hits:
        return "true", "positive", "WF12_R1_BEHAVIOR_IMPACT"
    if config_hits:
        return "true", "boundary", "WF12_R3_BOUNDARY_UNCERTAIN_CONSERVATIVE"
    return "false", "negative", "WF12_R2_NO_BEHAVIOR_IMPACT"


def build_candidate(unit: TextUnit, split: str) -> CandidateSample:
    """Build a single WF-12 candidate purely from a real source unit."""
    body = strip_metadata_headers(unit.text)
    if _is_pure_path_listing(body):
        behavior_hits: list[str] = []
        config_hits: list[str] = []
    else:
        behavior_hits = keyword_hits(body, DIRECT_BEHAVIOR_SIGNALS)
        config_hits = keyword_hits(body, CONFIG_BOUNDARY_SIGNALS)
    state: dict[str, Any] = {
        "node_task": "BDD 行為影響適用性判定（WF-12）",
        "l0_behavior_signals": behavior_hits[:6],
        "l0_config_boundary_signals": config_hits[:6],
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
    return [build_candidate(unit, split) for unit in units]


def extract(
    docs: Sequence[SourceDoc],
    *,
    node_meta: Mapping[str, Any],
    secret_patterns: Sequence[secrets.SecretPattern] | None = None,
    public_mode: bool = False,
) -> list[dict[str, Any]]:
    """Extract deterministic golden/train/val samples for WF-12."""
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
