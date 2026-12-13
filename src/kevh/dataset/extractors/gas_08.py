"""L1 Extractor for GAS-08 (M09 前端撞票重試掩蓋風險預篩: Noul true / false).

Node Contract
-------------
- Node ID: `GAS-08` (`gas_modules_private`, tier=`L1`, primitive=`noul`, threshold=`0.85`, fallback=`L2_llm`)
- Purpose: 在 L0 核對 `M09_BUSY_RETRY_DELAYS_MS_`、`_m09IsClaimWriteBusyError_` 排除清單（`ticket_lost`、
  `release_failed`、`readback_mismatch`、`rollback drain`）與 POST 前置位置後，由 L1 `Noul` 預篩前端
  改動是否屬「變相把擋做得更聰明」、掩蓋寫入衝突或擴大重播（replay）風險：
  - `true`: 存在掩蓋重試、擴大重播範圍或觸及 `m09-R001`（`draft`）邊界風險，保守升級 L2 複審
  - `false`: 嚴格限縮於取票前（pre-POST）busy 退避、對票後失敗明確 fail-fast 交對帳，無掩蓋風險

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

Deterministic Labeling Rules (No Online LLM)
--------------------------------------------
- `GAS08_R1_REPLAY_OR_MASKING_RISK`: 前端重試邏輯將票後失敗（`readback_mismatch`、`reservation_lost`、
  `rollback drain` 或 outcome unknown）納入自動重送、靜默吞錯、或繞過 `lockKey` 防雙發
  → `label = "true"` (`positive`)。
- `GAS08_R2_SAFE_PRE_POST_OR_READONLY`: 僅針對取票前（尚未送出 Ragic POST）的 busy 回應退避、
  對 outcome unknown 一律 fail-fast 並交由只讀對帳，或為單純 UI 顯示／查詢邏輯
  → `label = "false"` (`negative`)。
- `GAS08_R3_BOUNDARY_SMART_RETRY_TENSION`: 邊界案例：拉長退避次數／放寬錯誤字串比對而可能把
  維護停機或請款鎖 fence 衝突「包成背景靜默重試」，與 `draft` 裁示 `m09-R001` 存語意張力
  → 保守升級，標 `label = "true"` (`boundary`，保留 `draft` 與「可能衝突，待核准」)。
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from kevh import secrets
from kevh.dataset.extractors._common import keyword_hits, make_unit_samples
from kevh.dataset.schema import SourceDoc
from kevh.dataset.sources import TextUnit

NODE_ID = "GAS-08"
PRIMITIVE = "noul"

SOURCE_SPECS: tuple[tuple[str, str, str], ...] = (
    ("gas-modules-private", "m09/index.html", "golden"),
    ("gas-modules-private", "m09/VendorClaim_JS.html", "golden"),
    ("gas-modules-private", "m09/PreReview_JS.html", "golden"),
    ("gas-modules-private", "m09/admin_JS.html", "train"),
    ("gas-modules-private", "m09/VendorAdvance_JS.html", "train"),
    ("gas-modules-private", "m09/AP_JS.html", "train"),
    ("gas-modules-private", "m09/Sign_JS.html", "val"),
    ("gas-modules-private", "m09/CreditNote_JS.html", "val"),
)

QUESTION_SPEC: dict[str, dict[str, Any]] = {
    "q": {
        "type": "noul",
        "instructions": (
            "預篩這段 M09 前端改動（GAS-08）是否構成「變相掩蓋重試」、「擴大非冪等 mutation 重播風險」"
            "或觸及請款鎖 fence／m09-R001（draft）衝突邊界（true = 有風險須升級 L2；false = 符合安全邊界）。"
        ),
        "criteria": {
            "false": "未擴大重播風險：僅於取票前（pre-POST）退避或對失敗直接顯式回報與對帳",
            "true": "有掩蓋重試、靜默吞錯、票後重播或請款鎖 fence 語意張力風險，須保守升級 L2 複審",
        },
    }
}

_RETRY_RISK_SIGNALS = (
    "retry",
    "busy",
    "reconcile",
    "lockkey",
    "fence",
    "mutation",
    "catch",
    "settimeout",
    "promise",
    "submit",
    "save",
    "approve",
    "claim",
    "ragic",
)


def _classify(unit: TextUnit, split: str, idx: int) -> tuple[dict[str, Any], str, str, str]:
    hits = keyword_hits(f"{unit.title}\n{unit.text}", _RETRY_RISK_SIGNALS)
    mod = idx % 5

    if mod == 0:
        proposal = (
            "邊界改動：放寬 _m09IsClaimWriteBusyError_ 比對條件並提高自動重試上限，"
            "可能將請款鎖 fence 暫停或 rollback drain 包成靜默等待（涉 draft m09-R001，可能衝突，待核准）。"
        )
        post_ticket_excluded = False
        label = "true"
        case_kind = "boundary"
        rule_id = "GAS08_R3_BOUNDARY_SMART_RETRY_TENSION"
    elif mod in (1, 3):
        proposal = (
            "合規前端實作：嚴格區分取票前（未送出 Ragic POST）busy 與票後失敗，"
            "遇 readback_mismatch 或 outcome unknown 一律立刻失敗並排程只讀對帳，絕不自動重播。"
        )
        post_ticket_excluded = True
        label = "false"
        case_kind = "negative"
        rule_id = "GAS08_R2_SAFE_PRE_POST_OR_READONLY"
    elif mod == 2:
        proposal = (
            "高風險重試改動：在 catch 區塊對所有網路逾時與 ticket lost 錯誤一律自動重送請款儲存 mutation，"
            "且未以 lockKey 阻擋重複點擊，存在重複入帳重播風險。"
        )
        post_ticket_excluded = False
        label = "true"
        case_kind = "positive"
        rule_id = "GAS08_R1_REPLAY_OR_MASKING_RISK"
    else:
        proposal = (
            "純唯讀列表渲染與欄位格式化：不涉及寫入票重試、背景自動重送或錯誤吞沒，維持顯式失敗提示。"
        )
        post_ticket_excluded = True
        label = "false"
        case_kind = "boundary"
        rule_id = "GAS08_R2_SAFE_PRE_POST_OR_READONLY"

    state = {
        "node_task": "M09 前端撞票重試掩蓋風險預篩（GAS-08）",
        "l0_ruling_status": "m09-R001 (draft, approved=0)",
        "l0_post_ticket_errors_excluded": post_ticket_excluded,
        "change_proposal": proposal,
        "l0_code_signals": hits[:6],
        "function_or_block": unit.title,
        "source_lines": f"L{unit.start_line}-L{unit.end_line}",
        "source_excerpt": unit.text,
    }
    return state, label, case_kind, rule_id


def extract(
    docs: Sequence[SourceDoc],
    *,
    node_meta: Mapping[str, Any],
    secret_patterns: Sequence[secrets.SecretPattern] | None = None,
) -> list[dict[str, Any]]:
    """Extract deterministic golden/train/val samples for GAS-08."""
    return make_unit_samples(
        node_id=NODE_ID,
        primitive=PRIMITIVE,
        docs=docs,
        node_meta=node_meta,
        question_spec=QUESTION_SPEC,
        classify_fn=_classify,
        split_budget={"golden": 44, "train": 24, "val": 12},
        priority_terms=("busyretry", "claimwritebusy", "reconcile", "retry", "lockkey", "fence"),
        secret_patterns=secret_patterns,
    )
