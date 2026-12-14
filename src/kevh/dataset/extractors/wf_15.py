"""L1 Extractor for WF-15 (git-branch-workflow 範圍、高風險切分與 Skip-Review 預篩).

Node Contract
-------------
- Node ID: `WF-15` (`workflow`, tier=`L1`, primitive=`choice`, threshold=`0.85`, fallback=`L2_llm`)
- Source Role: `direct_decision_excerpt`（真實來源摘錄本身即為待預篩之工作／變更片段，不含跨 split 共用假設情境）。
- Purpose: 依據工作／變更片段內容，將請求預分類為 4 類：
  - `high_risk_split`: 涉金流／帳務、權限、批次刪資料、高風險硬阻塞、關鍵寫入鎖（critical write fence）或受保護主分支操作
  - `full_branch_workflow`: 一般追蹤程式碼／腳本／測試／分支整合變更（即使同時提及說明／唯讀，仍不可跳審）
  - `skip_review_candidate`: 純文件／註解／範本／排版白名單微改動（不含程式碼／腳本／分支寫入訊號）
  - `readonly_exempt`: 純唯讀問答、調查、盤點或未涉及檔案修改

Read-Only Source Partition (Globally Disjoint across Splits)
------------------------------------------------------------
- `golden`:
  - `@workflow/git-branch-workflow/skill/SKILL.md`
  - `@workflow/git-branch-workflow/git-branch-workflow-draft.md`
  - `@workflow/git-branch-workflow/trial-templates.md`
- `train`:
  - `@workflow/git-branch-workflow/sim-v0.5.sh`
  - `@workflow/git-branch-workflow/sim-v0.6.sh`
  - `@workflow/tests/test-reviewer-adapter.sh`
  - `@workflow/docs/acceptance/windows-p0-compat.tests.md`
- `val`:
  - `@workflow/git-branch-workflow/skill/scripts/invoke-reviewer.sh`
  - `@workflow/install.sh`
  - `@workflow/docs/acceptance/cli-i18n.tests.md`
  - `@workflow/bdd-acceptance/tools/tests/fixtures/junit/SOURCES.md`

Deterministic Labeling Rules (No Online LLM, Pure Function of `state`)
----------------------------------------------------------------------
僅依據待預篩工作正文 `body = strip_metadata_headers(source_excerpt)`（排除 `section_heading` 與元資料列，
並移除單獨 `main` 避免一般合併回 `main` 的角色說明被誤判為高風險切片），與序號或 split 完全無關：
- `WF15_R3_HIGH_RISK_SPLIT`: 命中 >= 1 個高風險訊號（`金流`、`帳務`、`帳務申請`、`權限`、`批次刪`、`高風險`、
  `硬阻塞`、`損毀`、`寫入鎖`、`write fence`、`distributed write fence`、`payment lock`、`payment approval`、`critical write path`、`write lock`、`鎖`、`安全`、`越界`、`force`）→ `label = "high_risk_split"` (`positive`)。
- `WF15_R1_READONLY_EXEMPT`: 未命中高風險或程式碼／分支寫入訊號，且命中唯讀查詢訊號（`唯讀`、`查詢`、
  `檢視`、`read-only`、`readonly`、`不修改`、`盤點`、`審查報告`、`git status`、`git log`、`git diff`、
  `查閱`、`調查`）或無任何寫入／文件改動訊號 → `label = "readonly_exempt"` (`negative`)。
- `WF15_R2_SKIP_REVIEW`: 未命中高風險、唯讀或程式碼寫入訊號，僅命中純文件／白名單訊號（`錯字`、`排版`、
  `註解`、`純文件`、`skip-review`、`白名單`、`格式`、`文案`、`範本`、`模板`、`readme`、`標題`、`說明`）
  → `label = "skip_review_candidate"` (`negative`)。
- `WF15_R4_FULL_WORKFLOW`: 命中一般追蹤程式碼／腳本／分支／測試訊號（`worktree`、`branch`、`commit`、
  `merge`、`sha`、`bash`、`function `、`exit `、`腳本`、`重構`、`程式碼`、`實作`、`整合分支`、`階段`、
  `測試`、`patch`）→ `label = "full_branch_workflow"`（同時含唯讀或文件詞彙之邊界情況標 `boundary`，否則 `positive`）。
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
from kevh.dataset.extractors.wf_01 import sanitize_public_doc, sanitize_public_text
from kevh.dataset.schema import SourceDoc
from kevh.dataset.sources import TextUnit

NODE_ID = "WF-15"
PRIMITIVE = "choice"
SOURCE_ROLE = "direct_decision_excerpt"

SOURCE_SPECS: tuple[tuple[str, str, str], ...] = (
    ("workflow", "git-branch-workflow/skill/SKILL.md", "golden"),
    ("workflow", "git-branch-workflow/git-branch-workflow-draft.md", "golden"),
    ("workflow", "git-branch-workflow/trial-templates.md", "golden"),
    ("workflow", "git-branch-workflow/sim-v0.5.sh", "train"),
    ("workflow", "git-branch-workflow/sim-v0.6.sh", "train"),
    ("workflow", "tests/test-reviewer-adapter.sh", "train"),
    ("workflow", "docs/acceptance/windows-p0-compat.tests.md", "train"),
    ("workflow", "git-branch-workflow/skill/scripts/invoke-reviewer.sh", "val"),
    ("workflow", "install.sh", "val"),
    ("workflow", "docs/acceptance/cli-i18n.tests.md", "val"),
    ("workflow", "bdd-acceptance/tools/tests/fixtures/junit/SOURCES.md", "val"),
)

QUESTION_SPEC: dict[str, dict[str, Any]] = {
    "q": {
        "type": "choice",
        "instructions": (
            "依據 git-branch-workflow 適用範圍與白名單規則（WF-15），判定此工作摘錄應歸入哪一類流程。"
        ),
        "criteria": {
            "readonly_exempt": "純唯讀問答、調查或審查，不修改追蹤中檔案，不需開整合分支",
            "skip_review_candidate": "僅改動白名單純文件或註解且無操作語意引用，可走 Skip-Review 留痕",
            "full_branch_workflow": "一般追蹤程式碼／腳本／測試變更（含少量行數程式碼修改），須完整走分支與審查",
            "high_risk_split": "涉金流／帳務、權限／驗證、批次刪資料或關鍵寫入鎖（critical write fence），須切為獨立高風險階段",
        },
    }
}

HIGH_RISK_SIGNALS: tuple[str, ...] = (
    "金流",
    "帳務",
    "帳務申請",
    "權限",
    "批次刪",
    "高風險",
    "硬阻塞",
    "損毀",
    "寫入鎖",
    "write fence",
    "distributed write fence",
    "payment lock",
    "payment approval",
    "critical write path",
    "write lock",
    "鎖",
    "安全",
    "越界",
    "force",
)

READONLY_SIGNALS: tuple[str, ...] = (
    "唯讀",
    "查詢",
    "檢視",
    "read-only",
    "readonly",
    "不修改",
    "盤點",
    "審查報告",
    "git status",
    "git log",
    "git diff",
    "查閱",
    "調查",
)

SKIP_DOC_SIGNALS: tuple[str, ...] = (
    "錯字",
    "排版",
    "註解",
    "純文件",
    "skip-review",
    "白名單",
    "格式",
    "文案",
    "範本",
    "模板",
    "readme",
    "標題",
    "說明",
)

FULL_WORKFLOW_SIGNALS: tuple[str, ...] = (
    "worktree",
    "branch",
    "commit",
    "merge",
    "sha",
    "bash",
    "function ",
    "exit ",
    "腳本",
    "重構",
    "程式碼",
    "實作",
    "整合分支",
    "階段",
    "測試",
    "patch",
)

_DOC_VERSION_HEADER_RE = re.compile(r"^\s*-\s*(?:版本|日期)[：:]", re.MULTILINE)


def _is_doc_version_header(body: str) -> bool:
    lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
    return bool(lines) and all(_DOC_VERSION_HEADER_RE.match(ln) for ln in lines)


def classify_state(state: Mapping[str, Any]) -> tuple[str, str, str]:
    """Pure deterministic WF-15 classifier depending solely on excerpt body in `state`."""
    body = sanitize_public_text(strip_metadata_headers(str(state.get("source_excerpt", ""))))

    risk_hits = keyword_hits(body, HIGH_RISK_SIGNALS)
    readonly_hits = keyword_hits(body, READONLY_SIGNALS)
    skip_hits = keyword_hits(body, SKIP_DOC_SIGNALS)
    workflow_hits = keyword_hits(body, FULL_WORKFLOW_SIGNALS)

    if risk_hits:
        return "high_risk_split", "positive", "WF15_R3_HIGH_RISK_SPLIT"
    if workflow_hits:
        case_kind = "boundary" if (readonly_hits or skip_hits) else "positive"
        return "full_branch_workflow", case_kind, "WF15_R4_FULL_WORKFLOW"
    if skip_hits and not readonly_hits:
        return "skip_review_candidate", "negative", "WF15_R2_SKIP_REVIEW"
    return "readonly_exempt", "negative", "WF15_R1_READONLY_EXEMPT"


def build_candidate(unit: TextUnit, split: str) -> CandidateSample | None:
    """Build a single WF-15 candidate purely from a real source unit, skipping version-header metadata."""
    raw_body = strip_metadata_headers(unit.text)
    if _is_doc_version_header(raw_body):
        return None
    body = sanitize_public_text(raw_body)
    risk_hits = keyword_hits(body, HIGH_RISK_SIGNALS)
    workflow_hits = keyword_hits(body, FULL_WORKFLOW_SIGNALS)
    state: dict[str, Any] = {
        "node_task": "git-branch-workflow 範圍、高風險切分與免審預篩（WF-15）",
        "l0_high_risk_signals": risk_hits[:6],
        "l0_workflow_signals": workflow_hits[:6],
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
    """Extract deterministic golden/train/val samples for WF-15."""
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
            ("high_risk_split", "positive"),
            ("full_branch_workflow", "positive"),
            ("full_branch_workflow", "boundary"),
            ("skip_review_candidate", "negative"),
            ("readonly_exempt", "negative"),
        ),
        secret_patterns=secret_patterns,
    )
