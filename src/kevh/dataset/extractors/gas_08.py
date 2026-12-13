"""L1 Extractor for GAS-08 (M09 前端撞票重試掩蓋風險預篩: Noul true / false).

Node Contract
-------------
- Node ID: `GAS-08` (`gas_modules_private`, tier=`L1`, primitive=`noul`, threshold=`0.85`, fallback=`L2_llm`)
- Source Role: `direct_decision_excerpt`（真實 M09 前端 HTML/JS 函式與程式區塊本身即為待預篩對象，
  不含跨 split 重複之假設提案模板）。
- Purpose: 檢核 M09 前端程式碼區塊是否涉及寫入呼叫結合重試／失敗處理／撞票保護邊界：
  - `true`: 存在重試／錯誤處理結合寫入呼叫之掩蓋或重播風險，須保守升級 L2 複審
  - `false`: 純唯讀顯示、格式化或未含重試／錯誤掩蓋語意之函式區塊

Read-Only Source Partition (Globally Disjoint across Splits)
------------------------------------------------------------
- `golden`:
  - `@gas-modules-private/m09/index.html`
  - `@gas-modules-private/m09/VendorClaim_JS.html`
  - `@gas-modules-private/m09/PreReview_JS.html`
- `train`:
  - `@gas-modules-private/m09/admin_JS.html`
  - `@gas-modules-private/m09/VendorAdvance_JS.html`
  - `@gas-modules-private/m09/AP_JS.html`
- `val`:
  - `@gas-modules-private/m09/Sign_JS.html`
  - `@gas-modules-private/m09/CreditNote_JS.html`
  - `@gas-modules-private/m09/WFStamp_JS.html`

Deterministic Labeling Rules (No Online LLM, Pure Function of `state`)
----------------------------------------------------------------------
輸入文字 `text = function_or_block + "\n" + source_excerpt`，與序號或 split 完全無關：
- `GAS08_R1_REPLAY_OR_MASKING_RISK`: 程式碼同時命中重試／錯誤處理訊號（`retry`、`settimeout`、`catch`、
  `withfailurehandler`、`busy`、`ticket`、`fence`、`lock`、`conflict`、`drain`、`rollback`、`resubmit`、
  `backoff`）與寫入呼叫訊號（`save`、`submit`、`approve`、`reject`、`delete`、`void`、`update`、`create`、
  `post`、`write`、`claim`、`mutation`、`google.script.run`），且未命中顯性防重播／對帳護欄詞
  （`reconcile`、`fail-fast`、`readback`、`readonly`、`lockkey`、`inprogress`、`isbusy`、`finally`）
  → `label = "true"` (`positive`)。
- `GAS08_R3_BOUNDARY_SMART_RETRY_TENSION`: 程式碼命中重試／錯誤處理訊號，且同時命中寫入呼叫或防重播護欄
  （邊界智慧重試與 `m09-R001` `draft` 語意張力，保守升級）→ `label = "true"` (`boundary`)。
- `GAS08_R2_SAFE_PRE_POST_OR_READONLY`: 未命中重試／錯誤掩蓋結合寫入之風險模式（純 UI 渲染、查詢、
  或未帶重試／吞錯之一般呼叫）→ `label = "false"`（含寫入關鍵字但無重試者標 `boundary`，其餘標 `negative`）。
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from kevh import secrets
from kevh.dataset.extractors._common import (
    CandidateSample,
    keyword_hits,
    make_scenario_group_id,
    make_unit_key,
    select_stratified_samples,
)
from kevh.dataset.schema import SourceDoc
from kevh.dataset.sources import TextUnit

NODE_ID = "GAS-08"
PRIMITIVE = "noul"
SOURCE_ROLE = "direct_decision_excerpt"

SOURCE_SPECS: tuple[tuple[str, str, str], ...] = (
    ("gas-modules-private", "m09/index.html", "golden"),
    ("gas-modules-private", "m09/VendorClaim_JS.html", "golden"),
    ("gas-modules-private", "m09/PreReview_JS.html", "golden"),
    ("gas-modules-private", "m09/admin_JS.html", "train"),
    ("gas-modules-private", "m09/VendorAdvance_JS.html", "train"),
    ("gas-modules-private", "m09/AP_JS.html", "train"),
    ("gas-modules-private", "m09/Sign_JS.html", "val"),
    ("gas-modules-private", "m09/CreditNote_JS.html", "val"),
    ("gas-modules-private", "m09/WFStamp_JS.html", "val"),
)

QUESTION_SPEC: dict[str, dict[str, Any]] = {
    "q": {
        "type": "noul",
        "instructions": (
            "預篩這段 M09 前端程式碼（GAS-08）是否構成「變相掩蓋重試」、「擴大非冪等 mutation 重播風險」"
            "或觸及請款鎖 fence／m09-R001（draft）衝突邊界（true = 有風險須升級 L2；false = 符合安全邊界）。"
        ),
        "criteria": {
            "false": "未擴大重播風險：僅為唯讀顯示、格式化或無自動重播／錯誤吞沒之安全實作",
            "true": "有掩蓋重試、靜默吞錯、票後重播或請款鎖 fence 語意張力風險，須保守升級 L2 複審",
        },
    }
}

RETRY_OR_FAILURE_SIGNALS: tuple[str, ...] = (
    "retry",
    "settimeout",
    "catch",
    "withfailurehandler",
    "busy",
    "ticket",
    "fence",
    "lock",
    "conflict",
    "drain",
    "rollback",
    "resubmit",
    "backoff",
)

WRITE_CALL_SIGNALS: tuple[str, ...] = (
    "save",
    "submit",
    "approve",
    "reject",
    "delete",
    "void",
    "update",
    "create",
    "post",
    "write",
    "claim",
    "mutation",
    "google.script.run",
)

SAFE_GUARD_SIGNALS: tuple[str, ...] = (
    "reconcile",
    "fail-fast",
    "readback",
    "readonly",
    "lockkey",
    "inprogress",
    "isbusy",
    "finally",
)


def classify_state(state: Mapping[str, Any]) -> tuple[str, str, str]:
    """Pure deterministic GAS-08 classifier depending solely on model-visible `state`."""
    fn_title = str(state.get("function_or_block", ""))
    excerpt = str(state.get("source_excerpt", ""))
    combined = f"{fn_title}\n{excerpt}"

    retry_hits = keyword_hits(combined, RETRY_OR_FAILURE_SIGNALS, split_identifiers=True)
    write_hits = keyword_hits(combined, WRITE_CALL_SIGNALS, split_identifiers=True)
    guard_hits = keyword_hits(combined, SAFE_GUARD_SIGNALS, split_identifiers=True)

    if retry_hits and write_hits and not guard_hits:
        return "true", "positive", "GAS08_R1_REPLAY_OR_MASKING_RISK"
    if retry_hits and (write_hits or guard_hits):
        return "true", "boundary", "GAS08_R3_BOUNDARY_SMART_RETRY_TENSION"
    case_kind = "boundary" if write_hits else "negative"
    return "false", case_kind, "GAS08_R2_SAFE_PRE_POST_OR_READONLY"


def build_candidate(unit: TextUnit, split: str) -> CandidateSample:
    """Build a single GAS-08 candidate purely from a real M09 frontend code block."""
    combined = f"{unit.title}\n{unit.text}"
    retry_hits = keyword_hits(combined, RETRY_OR_FAILURE_SIGNALS, split_identifiers=True)
    write_hits = keyword_hits(combined, WRITE_CALL_SIGNALS, split_identifiers=True)
    guard_hits = keyword_hits(combined, SAFE_GUARD_SIGNALS, split_identifiers=True)
    state: dict[str, Any] = {
        "node_task": "M09 前端撞票重試掩蓋風險預篩（GAS-08）",
        "l0_ruling_status": "m09-R001 (draft, approved=0)",
        "l0_retry_signals": retry_hits[:6],
        "l0_write_signals": write_hits[:6],
        "l0_guard_signals": guard_hits[:6],
        "function_or_block": unit.title,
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
        decision_core=combined.strip(),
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
) -> list[dict[str, Any]]:
    """Extract deterministic golden/train/val samples for GAS-08."""
    return select_stratified_samples(
        node_id=NODE_ID,
        primitive=PRIMITIVE,
        docs=docs,
        node_meta=node_meta,
        question_spec=QUESTION_SPEC,
        build_candidates_fn=_build_split_candidates,
        split_budget={"golden": 44, "train": 24, "val": 12},
        preferred_buckets=(
            ("true", "positive"),
            ("true", "boundary"),
            ("false", "negative"),
            ("false", "boundary"),
        ),
        secret_patterns=secret_patterns,
    )
