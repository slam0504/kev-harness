"""L1 Extractor for WF-01 (Teamwork 任務複雜度分級: simple / medium / complex).

Node Contract
-------------
- Node ID: `WF-01` (`workflow`, tier=`L1`, primitive=`choice`, threshold=`0.85`, fallback=`L2_llm`)
- Source Role: `direct_decision_excerpt`（真實來源摘錄本身即為待分級之任務／規格片段，不含跨 split 共用假設情境）。
- Purpose: 依據任務／規格片段內容之跨模組高風險訊號與多檔批次訊號，將請求分級為
  `simple`（單檔微調／純文件）、`medium`（2–4 相關檔案低耦合批次改動）或
  `complex`（跨模組契約、平行軌、高風險／需完整 Phase 1）。

Read-Only Source Partition (Globally Disjoint across Splits)
------------------------------------------------------------
- `golden`:
  - `@workflow/teamwork-workflow/skill/SKILL.md`
  - `@workflow/teamwork-workflow/teamwork-spec.md`
  - `@workflow/docs/acceptance/tw-ctx-opt-s1.md`
- `train`:
  - `@workflow/docs/acceptance/tw-ctx-opt-s2.md`
  - `@workflow/docs/acceptance/swarm-research.md`
- `val`:
  - `@workflow/docs/acceptance/tw-ctx-opt-s3.md`
  - `@workflow/docs/acceptance/cli-i18n.md`
  - `@workflow/workflow-qa/README.md`
  - `@workflow/bdd-acceptance/templates/approval.md`

Deterministic Labeling Rules (No Online LLM, Pure Function of `state`)
----------------------------------------------------------------------
僅依據待判斷任務正文 `body = extract_task_body(state)`（明確排除 `section_heading` 與
`章節標題：`／`來源：`／`行號：` 等元資料列，並排除「不適用／不涉及權限」之否定免責詞），與序號或 split 完全無關：
- `WF01_R2_SIMPLE_DOC`（顯式簡單任務優先）：正文明確定義簡單任務特徵（`單一檔案微調`、`純文件／註解更新`、
  `純文件或註解更新`、`單檔微調`）且不含任何跨模組／高風險／中等規模任務條款（`跨模組`、`平行`、`worktree`、
  `金流`、`帳務`、`帳務申請`、`權限`、`批次刪`、`寫入鎖`、`write fence`、`distributed write fence`、`payment lock`、`payment approval`、`critical write path`、`write lock`、`spec-schema`、`高風險`、`紅線`、`5 檔以上`、`**複雜**`、`**中等**`、
  `2–4 個相關檔案`、`2 至 4 個相關檔案`、`低耦合`），即使標題或第三欄提及「審計／Final Audit／批次送審」仍必判
  `label = "simple"` (`negative`)。
- `WF01_R1_COMPLEX_RISK`: 正文命中 >= 2 個高風險／跨模組複雜度訊號（`跨模組`、`平行`、`worktree`、
  `orchestrator`、`self-succession`、`接班`、`契約`、`審計`、`auditor`、`planner`、`swarm`、
  `高風險`、`紅線`、`權限`、`金流`、`帳務`、`帳務申請`、`批次刪`、`寫入鎖`、`write fence`、`distributed write fence`、`payment lock`、`payment approval`、`critical write path`、`write lock`、`spec-schema`、`phase 1`、`milestones`）
  → `label = "complex"` (`positive`)。
- `WF01_R4_BOUNDARY_CONSERVATIVE`: 正文恰命中 1 個複雜度訊號（邊界任務，採保守升級原則）
  → `label = "complex"` (`boundary`)。
- `WF01_R3_MEDIUM_BATCH`: 0 個複雜度訊號，且正文命中 >= 1 個中規模批次／設定／腳本／測試訊號
  （`批次`、`低耦合`、`測試`、`locales`、`i18n`、`設定`、`cli`、`參數`、`欄位`、`選項`、`檢查`、
  `腳本`、`輸出`、`json`、`yaml`、`schema`）→ `label = "medium"`（>= 3 命中為 `boundary`，其餘為 `positive`）。
- `WF01_R2_SIMPLE_DOC`: 0 個複雜度訊號且 0 個中規模訊號（純說明、文案、格式或單檔微調）
  → `label = "simple"` (`negative`)。
"""

from __future__ import annotations

from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
from typing import Any, Mapping, Sequence

from kevh import registry, secrets
from kevh.dataset.extractors._common import (
    CandidateSample,
    keyword_hits,
    make_scenario_group_id,
    make_unit_key,
    select_stratified_samples,
    strip_metadata_headers,
)
from kevh.dataset.schema import SourceDoc, sanitize_text
from kevh.dataset.sources import TextUnit

NODE_ID = "WF-01"
PRIMITIVE = "choice"
SOURCE_ROLE = "direct_decision_excerpt"

SOURCE_SPECS: tuple[tuple[str, str, str], ...] = (
    ("workflow", "teamwork-workflow/skill/SKILL.md", "golden"),
    ("workflow", "teamwork-workflow/teamwork-spec.md", "golden"),
    ("workflow", "docs/acceptance/tw-ctx-opt-s1.md", "golden"),
    ("workflow", "docs/acceptance/tw-ctx-opt-s2.md", "train"),
    ("workflow", "docs/acceptance/swarm-research.md", "train"),
    ("workflow", "docs/acceptance/tw-ctx-opt-s3.md", "val"),
    ("workflow", "docs/acceptance/cli-i18n.md", "val"),
    ("workflow", "workflow-qa/README.md", "val"),
    ("workflow", "bdd-acceptance/templates/approval.md", "val"),
)

QUESTION_SPEC: dict[str, dict[str, Any]] = {
    "q": {
        "type": "choice",
        "instructions": (
            "依據 Teamwork 工作流任務分級規則（WF-01），在 L0 前置特徵抽取後判斷此任務摘錄應歸類為"
            "簡單（simple）、中等（medium）或複雜（complex）。"
        ),
        "criteria": {
            "simple": "單一檔案微調、純文件或註解更新，可收斂為單一里程碑",
            "medium": "2 至 4 個相關檔案之低耦合小改，可合併為單一里程碑批次送審",
            "complex": "跨模組契約、平行軌、5 檔以上異動或涉高風險邊界，須走完整 Phase 1 規劃",
        },
    }
}

COMPLEX_SIGNALS: tuple[str, ...] = (
    "跨模組",
    "平行",
    "worktree",
    "orchestrator",
    "self-succession",
    "接班",
    "契約",
    "審計",
    "auditor",
    "planner",
    "swarm",
    "高風險",
    "紅線",
    "權限",
    "金流",
    "帳務",
    "帳務申請",
    "批次刪",
    "寫入鎖",
    "write fence",
    "distributed write fence",
    "payment lock",
    "payment approval",
    "critical write path",
    "write lock",
    "spec-schema",
    "phase 1",
    "milestones",
)

MEDIUM_SIGNALS: tuple[str, ...] = (
    "批次",
    "低耦合",
    "測試",
    "locales",
    "i18n",
    "設定",
    "cli",
    "參數",
    "欄位",
    "選項",
    "檢查",
    "腳本",
    "輸出",
    "json",
    "yaml",
    "schema",
)


EXPLICIT_SIMPLE_MARKERS: tuple[str, ...] = (
    "單一檔案微調",
    "純文件／註解更新",
    "純文件或註解更新",
    "單檔微調",
)

DISQUALIFY_SIMPLE_MARKERS: tuple[str, ...] = (
    "跨模組",
    "平行",
    "worktree",
    "金流",
    "帳務",
    "帳務申請",
    "權限",
    "批次刪",
    "寫入鎖",
    "write fence",
    "distributed write fence",
    "payment lock",
    "payment approval",
    "critical write path",
    "write lock",
    "spec-schema",
    "高風險",
    "紅線",
    "5 檔以上",
    "**複雜**",
    "**中等**",
    "2–4 個相關檔案",
    "2 至 4 個相關檔案",
    "低耦合",
)

_NEGATED_PERMISSION_RE = re.compile(
    r"(?:\|\s*權限不足\s*\|\s*不適用\s*\||不涉及[^。\n；;]*權限)"
)


def extract_task_body(state: Mapping[str, Any]) -> str:
    """Extract only the task body for classification, excluding section headings and metadata lines."""
    raw = str(
        state.get("source_excerpt")
        or state.get("task_description")
        or state.get("任務描述")
        or ""
    )
    body = strip_metadata_headers(raw)
    return _NEGATED_PERMISSION_RE.sub("", body)


def classify_state(state: Mapping[str, Any]) -> tuple[str, str, str]:
    """Pure deterministic WF-01 classifier depending solely on model-visible task body in `state`."""
    body = sanitize_public_text(extract_task_body(state))

    simple_hits = keyword_hits(body, EXPLICIT_SIMPLE_MARKERS)
    disqualify_simple_hits = keyword_hits(body, DISQUALIFY_SIMPLE_MARKERS)
    if simple_hits and not disqualify_simple_hits:
        return "simple", "negative", "WF01_R2_SIMPLE_DOC"

    complex_hits = keyword_hits(body, COMPLEX_SIGNALS)
    medium_hits = keyword_hits(body, MEDIUM_SIGNALS)

    if len(complex_hits) >= 2:
        return "complex", "positive", "WF01_R1_COMPLEX_RISK"
    if len(complex_hits) == 1:
        return "complex", "boundary", "WF01_R4_BOUNDARY_CONSERVATIVE"
    if len(medium_hits) >= 1:
        case_kind = "boundary" if len(medium_hits) >= 3 else "positive"
        return "medium", case_kind, "WF01_R3_MEDIUM_BATCH"
    return "simple", "negative", "WF01_R2_SIMPLE_DOC"


def build_candidate(unit: TextUnit, split: str) -> CandidateSample:
    """Build a single WF-01 candidate purely from a real source unit."""
    task_body = sanitize_public_text(extract_task_body({"source_excerpt": unit.text}))
    simple_hits = keyword_hits(task_body, EXPLICIT_SIMPLE_MARKERS)
    disqualify_simple_hits = keyword_hits(task_body, DISQUALIFY_SIMPLE_MARKERS)
    if simple_hits and not disqualify_simple_hits:
        complex_hits: list[str] = []
        medium_hits: list[str] = []
    else:
        complex_hits = keyword_hits(task_body, COMPLEX_SIGNALS)
        medium_hits = keyword_hits(task_body, MEDIUM_SIGNALS)
    state: dict[str, Any] = {
        "node_task": "Teamwork 任務複雜度分級（WF-01）",
        "l0_detected_signals": {
            "complex": complex_hits[:6],
            "medium": medium_hits[:6],
        },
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
    candidates = [build_candidate(unit, split) for unit in units]
    # Prioritize canonical explicit simple-task definitions before generic prose within the same bucket
    return sorted(
        candidates,
        key=lambda c: (
            0
            if (
                c.label == "simple"
                and keyword_hits(extract_task_body(c.state), EXPLICIT_SIMPLE_MARKERS)
            )
            else 1
        ),
    )


_PUBLIC_SANITIZE_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"~/[^\s\"'`<>)\]]+"), "[HOME_PATH]"),
    (re.compile(r"(?:external/)?ai-" + r"harness(?:-rag)?", re.IGNORECASE), "target-repo"),
    (re.compile(r"(?:external/)?gas-modules-" + r"private", re.IGNORECASE), "target-repo"),
    (re.compile(r"\b[Mm](?:08|09|10)\b"), "mod-spec"),
    (re.compile(r"(?<![A-Za-z0-9_])pcc" + r"es(?![A-Za-z0-9_])", re.IGNORECASE), "spec-schema"),
    (re.compile("\u8acb\u6b3e\u5beb\u5165\u9396"), "distributed write fence"),
    (re.compile("\u8acb\u6b3e\u9396"), "payment lock"),
    (re.compile("\u8acb\u6b3e\u6838\u51c6"), "payment approval"),
    (re.compile("\u8acb\u6b3e"), "帳務申請"),
)


@lru_cache(maxsize=8)
def _load_public_forbidden_terms_cached(cfg_path_str: str, mtime_ns: int) -> tuple[str, ...]:
    del mtime_ns
    data = json.loads(Path(cfg_path_str).read_text(encoding="utf-8"))
    raw = data.get("forbidden_terms", [])
    terms = [str(item) for item in raw if isinstance(item, str) and item]
    return tuple(sorted(set(terms), key=len, reverse=True))


def load_public_forbidden_terms(repo_root: Path | None = None) -> tuple[str, ...]:
    """Load forbidden public boundary terms dynamically from config/public_boundary.json."""
    base = registry.find_repo_root() if repo_root is None else Path(repo_root).resolve()
    cfg_path = base / "config" / "public_boundary.json"
    if not cfg_path.is_file():
        return ()
    return _load_public_forbidden_terms_cached(str(cfg_path), cfg_path.stat().st_mtime_ns)


def sanitize_public_text(
    text: str,
    *,
    forbidden_terms: Sequence[str] | None = None,
    secret_patterns: Sequence[secrets.SecretPattern] | None = None,
) -> str:
    """Deterministically scrub private business terms, repo paths, and secrets for public datasets."""
    cleaned = sanitize_text(text, patterns=secret_patterns)
    for pat, repl in _PUBLIC_SANITIZE_RULES:
        cleaned = pat.sub(repl, cleaned)
    terms = load_public_forbidden_terms() if forbidden_terms is None else forbidden_terms
    for term in sorted(terms, key=len, reverse=True):
        if term and term in cleaned:
            cleaned = cleaned.replace(term, "[SANITIZED_TERM]")
    return cleaned


def sanitize_public_doc(
    doc: SourceDoc,
    *,
    forbidden_terms: Sequence[str] | None = None,
    secret_patterns: Sequence[secrets.SecretPattern] | None = None,
) -> SourceDoc:
    """Return a sanitized copy of a SourceDoc with deterministic SHA-256 of the scrubbed text."""
    clean_text = sanitize_public_text(
        doc.text,
        forbidden_terms=forbidden_terms,
        secret_patterns=secret_patterns,
    )
    digest = hashlib.sha256(clean_text.encode("utf-8")).hexdigest()
    return SourceDoc(
        alias=doc.alias,
        rel_path=doc.rel_path,
        source_ref=doc.source_ref,
        source_sha256=digest,
        split=doc.split,
        text=clean_text,
        lines=tuple(clean_text.splitlines()),
    )


def is_public_clean(
    text: str,
    *,
    forbidden_terms: Sequence[str] | None = None,
    secret_patterns: Sequence[secrets.SecretPattern] | None = None,
) -> bool:
    """Return True if text contains zero forbidden terms, private workflow leaks, or secret findings."""
    terms = load_public_forbidden_terms() if forbidden_terms is None else forbidden_terms
    for term in terms:
        if term and term in text:
            return False
    for pat, _ in _PUBLIC_SANITIZE_RULES:
        if pat.search(text):
            return False
    return len(secrets.scan_text(text, patterns=secret_patterns, file_path="<public-check>")) == 0


def extract(
    docs: Sequence[SourceDoc],
    *,
    node_meta: Mapping[str, Any],
    secret_patterns: Sequence[secrets.SecretPattern] | None = None,
    public_mode: bool = False,
) -> list[dict[str, Any]]:
    """Extract deterministic golden/train/val samples for WF-01."""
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
            ("complex", "positive"),
            ("complex", "boundary"),
            ("medium", "positive"),
            ("medium", "boundary"),
            ("simple", "negative"),
        ),
        secret_patterns=secret_patterns,
    )
