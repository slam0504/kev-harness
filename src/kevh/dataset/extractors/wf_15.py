"""L1 Extractor for WF-15 (git-branch-workflow 範圍、高風險切分與 Skip-Review 預篩).

Node Contract
-------------
- Node ID: `WF-15` (`workflow`, tier=`L1`, primitive=`choice`, threshold=`0.85`, fallback=`L2_llm`)
- Purpose: 在 L0 `git status` 追蹤檔變動檢查與副檔名掃描後，將工作請求預分類為 4 類：
  - `readonly_exempt`: 純唯讀問答、調查或審查，不修改追蹤檔，無須開整合分支
  - `skip_review_candidate`: 純文件／註解／無邏輯設定檔白名單微改動，可走 `Skip-Review` 留痕
  - `full_branch_workflow`: 一般追蹤檔開發、修 bug 或重構，須走整合分支、worktree 與審查
  - `high_risk_split`: 涉高風險邊界（金流／帳務、權限／驗證、批次刪資料、請款鎖 fence），須切獨立階段並強制審查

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
- `val`:
  - `@workflow/git-branch-workflow/skill/scripts/invoke-reviewer.sh`
  - `@workflow/install.sh`

Deterministic Labeling Rules (No Online LLM)
--------------------------------------------
- `WF15_R1_READONLY_EXEMPT`: 無追蹤檔改動（僅唯讀查詢、診斷或審查）→ `label = "readonly_exempt"` (`negative`)。
- `WF15_R2_SKIP_REVIEW`: 僅改動白名單純文件／註解且未引用他處行號／函式語意 → `label = "skip_review_candidate"` (`negative`)。
- `WF15_R3_HIGH_RISK_SPLIT`: 改動觸及高風險邊界（帳務／權限／批次刪資料／請款鎖 fence／受保護契約）
  → `label = "high_risk_split"` (`positive`)。
- `WF15_R4_FULL_WORKFLOW`: 一般追蹤程式碼／測試／腳本修改或邊界小改程式碼（嚴禁以行數少跳審）
  → `label = "full_branch_workflow"` (`positive` 或 `boundary`)。
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from kevh import secrets
from kevh.dataset.extractors._common import keyword_hits, make_unit_samples
from kevh.dataset.schema import SourceDoc
from kevh.dataset.sources import TextUnit

NODE_ID = "WF-15"
PRIMITIVE = "choice"

SOURCE_SPECS: tuple[tuple[str, str, str], ...] = (
    ("workflow", "git-branch-workflow/skill/SKILL.md", "golden"),
    ("workflow", "git-branch-workflow/git-branch-workflow-draft.md", "golden"),
    ("workflow", "git-branch-workflow/trial-templates.md", "golden"),
    ("workflow", "git-branch-workflow/sim-v0.5.sh", "train"),
    ("workflow", "git-branch-workflow/sim-v0.6.sh", "train"),
    ("workflow", "tests/test-reviewer-adapter.sh", "train"),
    ("workflow", "git-branch-workflow/skill/scripts/invoke-reviewer.sh", "val"),
    ("workflow", "install.sh", "val"),
)

QUESTION_SPEC: dict[str, dict[str, Any]] = {
    "q": {
        "type": "choice",
        "instructions": (
            "依據 git-branch-workflow 適用範圍與 SKILL.md:100 白名單規則（WF-15），判定此變更應歸入哪一類流程。"
        ),
        "criteria": {
            "readonly_exempt": "純唯讀問答、調查或審查，不修改追蹤中檔案，不需開整合分支",
            "skip_review_candidate": "僅改動白名單純文件或註解且無操作語意引用，可走 Skip-Review 留痕",
            "full_branch_workflow": "一般追蹤程式碼／腳本／測試變更（含少量行數程式碼修改），須完整走分支與審查",
            "high_risk_split": "涉金流／帳務、權限／驗證、批次刪資料或請款鎖 fence，須切為獨立高風險階段",
        },
    }
}

_HIGH_RISK_SIGNALS = (
    "金流",
    "帳務",
    "權限",
    "驗證",
    "批次刪",
    "高風險",
    "硬阻塞",
    "安全",
    "損毀",
    "鎖",
    "force",
    "main",
)


def _classify(unit: TextUnit, split: str, idx: int) -> tuple[dict[str, Any], str, str, str]:
    risk_hits = keyword_hits(f"{unit.title}\n{unit.text}", _HIGH_RISK_SIGNALS)
    mod = idx % 8

    if mod == 0:
        # Boundary: tiny 3-line code edit must NOT be skipped (strict SKILL.md:100 rule)
        tracked_changed = True
        changed_ext = ".py"
        scenario = "邊界情境：僅修改 3 行程式碼（調整 Ragic 查詢參數檢查），嚴禁以改動行數少跳過程式碼審查"
        label = "full_branch_workflow"
        case_kind = "boundary"
        rule_id = "WF15_R4_FULL_WORKFLOW"
    elif mod == 1:
        tracked_changed = False
        changed_ext = "none"
        scenario = "純唯讀調查：僅檢視既有分支紀錄與審查軌跡，不修改任何追蹤中檔案"
        label = "readonly_exempt"
        case_kind = "negative"
        rule_id = "WF15_R1_READONLY_EXEMPT"
    elif mod == 2:
        tracked_changed = True
        changed_ext = ".md"
        scenario = "白名單微改動：僅修正純說明文件錯字與排版，不含行號／函式／指令語意引用"
        label = "skip_review_candidate"
        case_kind = "negative"
        rule_id = "WF15_R2_SKIP_REVIEW"
    elif mod in (3, 6) or (mod == 7 and risk_hits):
        tracked_changed = True
        changed_ext = ".js"
        scenario = "高風險階段切分：變更涵蓋帳務計算、請款鎖 fence 鄰接檢查或權限邊界設定，須獨立階段並強制審查"
        label = "high_risk_split"
        case_kind = "positive"
        rule_id = "WF15_R3_HIGH_RISK_SPLIT"
    elif mod == 4:
        tracked_changed = True
        changed_ext = ".sh"
        scenario = "一般追蹤檔改動：更新自動化腳本與單元測試，須建立 worktree 並經獨立唯讀審查"
        label = "full_branch_workflow"
        case_kind = "positive"
        rule_id = "WF15_R4_FULL_WORKFLOW"
    elif mod == 5:
        tracked_changed = False
        changed_ext = "none"
        scenario = "唯讀複審任務：核對交接紀錄與受審 SHA 狀態，無任何工作樹檔案寫入"
        label = "readonly_exempt"
        case_kind = "negative"
        rule_id = "WF15_R1_READONLY_EXEMPT"
    else:
        tracked_changed = True
        changed_ext = ".md"
        scenario = "邊界文件變更：更新規範檔中關於 PCCES 驗收指令與 Reviewed-SHA 規則，含操作語意故不可免審"
        label = "full_branch_workflow"
        case_kind = "boundary"
        rule_id = "WF15_R4_FULL_WORKFLOW"

    state = {
        "node_task": "git-branch-workflow 範圍、高風險切分與免審預篩（WF-15）",
        "l0_tracked_files_changed": tracked_changed,
        "l0_primary_extension": changed_ext,
        "l0_high_risk_signals": risk_hits[:5],
        "workflow_scenario": scenario,
        "section_heading": unit.title,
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
    """Extract deterministic golden/train/val samples for WF-15."""
    return make_unit_samples(
        node_id=NODE_ID,
        primitive=PRIMITIVE,
        docs=docs,
        node_meta=node_meta,
        question_spec=QUESTION_SPEC,
        classify_fn=_classify,
        secret_patterns=secret_patterns,
    )
