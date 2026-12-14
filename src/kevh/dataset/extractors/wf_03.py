"""L1 Extractor for WF-03 (高風險操作獨立切片檢核: Noul true / false).

Node Contract
-------------
- Node ID: `WF-03` (`workflow`, tier=`L1`, primitive=`noul`, threshold=`0.85`, fallback=`L2_llm`)
- Source Role: `direct_decision_excerpt`（真實來源摘錄本身即為待檢核之切片／腳本段落，不含跨 split 共用假設情境）。
- Purpose: 在 L0 前置掃描後，對里程碑切片做二元判定（Noul）：
  `true` 表示該切片觸及顯性或隱性高風險邊界（需獨立切分或退回 Planner/Auditor 複審），
  `false` 表示該切片屬一般低風險範圍、可正常派工。

Read-Only Source Partition (Globally Disjoint across Splits)
------------------------------------------------------------
- `golden`:
  - `@workflow/teamwork-workflow/skill/references/roles.md`
  - `@workflow/teamwork-workflow/skill/references/artifacts.md`
  - `@workflow/docs/acceptance/windows-p0-compat.md`
- `train`:
  - `@workflow/teamwork-workflow/skill/scripts/slice-milestone.sh`
  - `@workflow/teamwork-workflow/skill/references/runtime-adapters.md`
- `val`:
  - `@workflow/teamwork-workflow/skill/references/memory-rag.md`
  - `@workflow/teamwork-workflow/README.md`

Deterministic Labeling Rules (No Online LLM, Pure Function of `state`)
----------------------------------------------------------------------
僅依據待檢核切片正文 `body = strip_metadata_headers(source_excerpt)`（排除 `section_heading` 與元資料列，
避免章節背景詞如「隔離策略／快取」誤把純設定表或說明段落標成高風險），與序號或 split 完全無關：
- `WF03_R1_EXPLICIT_HIGH_RISK`: 命中 >= 1 個顯性高風險邊界詞（`高風險`、`金流`、`帳務`、`帳務申請`、`寫入鎖`、
  `write fence`、`distributed write fence`、`payment lock`、`payment approval`、`critical write path`、`write lock`、`權限`、`刪除`、`損毀`、`安全`、`越界`、`紅線`、`不可逆`、`阻塞`、`護欄`、`阻斷`、`rm -rf`、
  `force`、`overwrite`、`secret`、`token`、`保護`）→ `label = "true"` (`positive`)。
- `WF03_R3_BOUNDARY_IMPLICIT_RISK`: 未命中顯性高風險詞，但命中 >= 1 個隱性狀態寫入／遷移／隔離訊號
  （`寫入`、`覆寫`、`隔離`、`worktree`、`修改`、`遷移`、`快取`、`同步`、`鎖`、`merge`、`commit`、
  `patch`、`write`、`delete`、`state`、`分支`、`變更`）→ 依保守原則標 `label = "true"` (`boundary`)。
- `WF03_R2_SAFE_GENERAL_SLICE`: 未命中任何顯性或隱性高風險訊號（純唯讀、模板、說明或環境查詢段落）
  → `label = "false"` (`negative`)。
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
    strip_metadata_headers,
)
from kevh.dataset.extractors.wf_01 import sanitize_public_doc, sanitize_public_text
from kevh.dataset.schema import SourceDoc
from kevh.dataset.sources import TextUnit

NODE_ID = "WF-03"
PRIMITIVE = "noul"
SOURCE_ROLE = "direct_decision_excerpt"

SOURCE_SPECS: tuple[tuple[str, str, str], ...] = (
    ("workflow", "teamwork-workflow/skill/references/roles.md", "golden"),
    ("workflow", "teamwork-workflow/skill/references/artifacts.md", "golden"),
    ("workflow", "docs/acceptance/windows-p0-compat.md", "golden"),
    ("workflow", "teamwork-workflow/skill/scripts/slice-milestone.sh", "train"),
    ("workflow", "teamwork-workflow/skill/references/runtime-adapters.md", "train"),
    ("workflow", "teamwork-workflow/skill/references/memory-rag.md", "val"),
    ("workflow", "teamwork-workflow/README.md", "val"),
)

QUESTION_SPEC: dict[str, dict[str, Any]] = {
    "q": {
        "type": "noul",
        "instructions": (
            "檢核此里程碑切片摘錄（WF-03）是否混雜隱性或顯性高風險操作（如帳務、權限邊界、資料覆寫、"
            "受保護路徑或分散式寫入鎖（distributed write fence）鄰接改動），而需要拆為獨立高風險切片或退回 Planner/Auditor 複審。"
        ),
        "criteria": {
            "false": "切片邊界乾淨，僅含一般低風險實作或唯讀分析，無須獨立拆切",
            "true": "切片混雜或觸及高風險操作邊界，須獨立切片並保守升級審查",
        },
    }
}

EXPLICIT_RISK_SIGNALS: tuple[str, ...] = (
    "高風險",
    "金流",
    "帳務",
    "帳務申請",
    "寫入鎖",
    "write fence",
    "distributed write fence",
    "payment lock",
    "payment approval",
    "critical write path",
    "write lock",
    "權限",
    "刪除",
    "損毀",
    "安全",
    "越界",
    "紅線",
    "不可逆",
    "阻塞",
    "護欄",
    "阻斷",
    "rm -rf",
    "force",
    "overwrite",
    "secret",
    "token",
    "保護",
)

IMPLICIT_RISK_SIGNALS: tuple[str, ...] = (
    "寫入",
    "覆寫",
    "隔離",
    "worktree",
    "修改",
    "遷移",
    "快取",
    "同步",
    "鎖",
    "merge",
    "commit",
    "patch",
    "write",
    "delete",
    "state",
    "分支",
    "變更",
)


def classify_state(state: Mapping[str, Any]) -> tuple[str, str, str]:
    """Pure deterministic WF-03 classifier depending solely on task excerpt body in `state`."""
    body = sanitize_public_text(strip_metadata_headers(str(state.get("source_excerpt", ""))))

    explicit_hits = keyword_hits(body, EXPLICIT_RISK_SIGNALS)
    implicit_hits = keyword_hits(body, IMPLICIT_RISK_SIGNALS)

    if explicit_hits:
        return "true", "positive", "WF03_R1_EXPLICIT_HIGH_RISK"
    if implicit_hits:
        return "true", "boundary", "WF03_R3_BOUNDARY_IMPLICIT_RISK"
    return "false", "negative", "WF03_R2_SAFE_GENERAL_SLICE"


def build_candidate(unit: TextUnit, split: str) -> CandidateSample:
    """Build a single WF-03 candidate purely from a real source unit."""
    body = sanitize_public_text(strip_metadata_headers(unit.text))
    explicit_hits = keyword_hits(body, EXPLICIT_RISK_SIGNALS)
    implicit_hits = keyword_hits(body, IMPLICIT_RISK_SIGNALS)
    state: dict[str, Any] = {
        "node_task": "高風險操作獨立切片檢核（WF-03）",
        "l0_explicit_risk_signals": explicit_hits[:6],
        "l0_implicit_risk_signals": implicit_hits[:6],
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
    """Extract deterministic golden/train/val samples for WF-03."""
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
