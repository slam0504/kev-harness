"""Schema, sanitization, redline enforcement, and validation for M4 datasets."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
from typing import Any, Mapping, Sequence

from kevh import redline, registry, secrets

VALID_SPLITS: tuple[str, ...] = ("train", "val", "golden")
VALID_PRIMITIVES: tuple[str, ...] = ("choice", "noul", "score")
VALID_CASE_KINDS: tuple[str, ...] = ("positive", "negative", "boundary")
VALID_SOURCE_ROLES: tuple[str, ...] = (
    "direct_decision_excerpt",
    "paired_target_and_excerpt",
)

DRAFT_STATUS = "draft"
DRAFT_CONFLICT_NOTE = "可能衝突，待核准"

ASSUMPTION_A3_DISCLOSURE = (
    "假設 A3：本資料集標籤由確定性規則推導，不等同人工標註，"
    "ECE 外部效度須後續人工抽樣複核。"
)

REQUIRED_SAMPLE_FIELDS: tuple[str, ...] = (
    "sample_id",
    "node_id",
    "primitive",
    "state",
    "questions",
    "label",
    "split",
    "status",
    "conflict_note",
    "source_ref",
    "source_sha256",
)

_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_SOURCE_REF_RE = re.compile(r"^@[A-Za-z0-9_-]+/[A-Za-z0-9_./\u4e00-\u9fff-]+$")

# Answer-label literal leakage guards inside sample `state`
_AH06_STATE_ANSWER_LEAK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Finding A/B/C", re.compile(r"Finding\s*[ABC]\b", re.IGNORECASE)),
    ("A/B/C 類", re.compile(r"(?:^|[\s（(「『【/／,，、：:])[ABC]\s*類")),
    ("分類 A/B/C", re.compile(r"分類\s*[ABC]")),
    ("review_impact A/B/C", re.compile(r"review_impact\s*[:：]\s*[ABC]", re.IGNORECASE)),
    ("draft_conflict literal", re.compile(r"\bdraft_conflict\b")),
    ("Finding B fixed prefix", re.compile(r"此修法會改變同仁操作方式[:：]")),
)

_AH04_STATE_ANSWER_LEAK_RE = re.compile(
    r"\b(?:query-ruling|review-pr|investigate-bug|spec-workflow|harness-maintenance)\b",
    re.IGNORECASE,
)

# Extended span-cleanup regexes (constructed dynamically so config/secret_patterns.txt
# remains the single source of truth and source code itself carries zero SEC* literals).
_SPAN_CLEANUP_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"/" + r"Users/[^\s\"'`<>)\],;]+"), "[LOCAL_PATH]"),
    (re.compile(r"[A-Za-z]:\\" + r"Users\\[^\s\"'`<>)\],;]+"), "[LOCAL_PATH]"),
    (re.compile(r"\bhttps?" + r"://[^\s\"'`<>)\]]+"), "[REDACTED_URL]"),
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}"), "[REDACTED_EMAIL]"),
)


@lru_cache(maxsize=4)
def _cached_secret_patterns(patterns_path: str | None = None) -> tuple[secrets.SecretPattern, ...]:
    return tuple(secrets.load_patterns(patterns_path))


@dataclass(frozen=True)
class SourceDoc:
    """Loaded read-only source document with verified SHA-256 hash and split assignment."""

    alias: str
    rel_path: str
    source_ref: str
    source_sha256: str
    split: str
    text: str
    lines: tuple[str, ...]


def sha256_file(path: Path) -> str:
    """Compute lowercase 64-hex SHA-256 of a file without modifying it."""
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def sanitize_text(
    text: str,
    *,
    patterns: Sequence[secrets.SecretPattern] | None = None,
) -> str:
    """Remove secrets, URLs, PII, local user paths, and SEC005 forbidden terms."""
    if not isinstance(text, str):
        text = str(text)
    cleaned = text
    for span_re, replacement in _SPAN_CLEANUP_RULES:
        cleaned = span_re.sub(replacement, cleaned)
    active_patterns = _cached_secret_patterns() if patterns is None else patterns
    for pat in active_patterns:
        cleaned = pat.regex.sub(f"[REDACTED_{pat.rule_id}]", cleaned)
    return cleaned


def sanitize_value(value: Any) -> Any:
    """Recursively sanitize strings inside JSON-compatible containers."""
    if isinstance(value, str):
        return sanitize_text(value)
    if isinstance(value, list):
        return [sanitize_value(item) for item in value]
    if isinstance(value, dict):
        return {str(k): sanitize_value(v) for k, v in value.items()}
    return value


def question_valid_labels(question: Mapping[str, Any]) -> list[str]:
    """Return valid label keys aligned with kev /v1/systemone question_keys()."""
    qtype = question.get("type")
    criteria = question.get("criteria")
    if qtype == "choice":
        if not isinstance(criteria, Mapping) or not criteria:
            return []
        return [str(k) for k in criteria.keys()]
    if qtype == "noul":
        return ["false", "true"]
    if qtype == "score":
        if not isinstance(criteria, list) or not criteria:
            return []
        return [str(i) for i in range(len(criteria))]
    return []


def build_score_semantics(
    *,
    target_level: int,
    scale_max: int,
    abstention_threshold: float,
) -> dict[str, Any]:
    """Build explicit score-vs-confidence contract metadata for Score nodes."""
    return {
        "target_field": "score",
        "target_level": int(target_level),
        "scale_min": 0,
        "scale_max": int(scale_max),
        "abstention_field": "answer_confidence",
        "entropy_confidence_field": "entropy_confidence",
        "abstention_threshold": float(abstention_threshold),
        "separation_contract": (
            "score 僅表示相關度或量表期望分數，不得與棄權依據 answer_confidence / "
            "entropy_confidence 合併。"
        ),
    }


def check_answer_leakage(node_id: str, state: Any) -> list[str]:
    """Detect direct answer-label literal leakage inside a sample's `state` payload."""
    serialized_state = json.dumps(state, ensure_ascii=False, sort_keys=True)
    leaks: list[str] = []
    if node_id == "AH-06":
        for label_name, pat in _AH06_STATE_ANSWER_LEAK_PATTERNS:
            if pat.search(serialized_state):
                leaks.append(f"AH-06 state contains forbidden answer-leak pattern: {label_name}")
    elif node_id == "AH-04":
        match = _AH04_STATE_ANSWER_LEAK_RE.search(serialized_state)
        if match:
            leaks.append(f"AH-04 state contains literal skill-id answer leak: {match.group(0)!r}")
    return leaks


def build_sample(
    *,
    sample_id: str,
    node_id: str,
    primitive: str,
    state: Any,
    questions: Mapping[str, Mapping[str, Any]],
    label: str,
    split: str,
    source_ref: str,
    source_sha256: str,
    case_kind: str,
    rule_id: str,
    scenario_group_id: str | None = None,
    decision_core: str | None = None,
    source_role: str = "direct_decision_excerpt",
    node_meta: Mapping[str, Any] | None = None,
    secret_patterns: Sequence[secrets.SecretPattern] | None = None,
) -> dict[str, Any]:
    """Construct, redline-check, sanitize, and secret-scan a single JSONL sample."""
    # Mandatory L1 redline guard on every sample
    registered = redline.assert_l1(node_id)
    expected_primitive = str(registered["primitive"])
    if primitive != expected_primitive:
        raise ValueError(
            f"Primitive mismatch for {node_id}: got {primitive!r}, expected {expected_primitive!r}"
        )
    if split not in VALID_SPLITS:
        raise ValueError(f"Invalid split {split!r}: expected one of {VALID_SPLITS}")
    if case_kind not in VALID_CASE_KINDS:
        raise ValueError(f"Invalid case_kind {case_kind!r}: expected one of {VALID_CASE_KINDS}")
    if source_role not in VALID_SOURCE_ROLES:
        raise ValueError(f"Invalid source_role {source_role!r}: expected one of {VALID_SOURCE_ROLES}")
    if not _SHA256_HEX_RE.match(source_sha256):
        raise ValueError(f"Invalid source_sha256 for {sample_id}: {source_sha256!r}")
    if not isinstance(source_ref, str) or not source_ref.startswith("@") or ("/" + "Users/") in source_ref:
        raise ValueError(f"Invalid source_ref for {sample_id}: {source_ref!r}")
    if node_id == "AH-06" and str(label).strip().upper() == "C":
        raise ValueError(
            f"AH-06 Finding C is strictly forbidden while approved=0 / draft=43 ({sample_id})."
        )

    clean_state = sanitize_value(state)
    answer_leaks = check_answer_leakage(node_id, clean_state)
    if answer_leaks:
        raise ValueError(f"Answer-leakage guard rejected {sample_id}: {'; '.join(answer_leaks)}")

    clean_questions = sanitize_value(dict(questions))
    if not clean_questions or "q" not in clean_questions:
        raise ValueError(f"questions for {sample_id} must contain primary question key 'q'.")
    primary_q = clean_questions["q"]
    if primary_q.get("type") != primitive:
        raise ValueError(
            f"Primary question type {primary_q.get('type')!r} != primitive {primitive!r}"
        )
    valid_labels = question_valid_labels(primary_q)
    label_str = str(label)
    if label_str not in valid_labels:
        raise ValueError(
            f"Label {label_str!r} not in valid keys {valid_labels!r} for {sample_id}"
        )

    resolved_group_id = (
        str(scenario_group_id).strip()
        if scenario_group_id is not None and str(scenario_group_id).strip()
        else f"{node_id}:{source_sha256[:12]}"
    )
    resolved_core = (
        sanitize_text(str(decision_core)).strip()
        if decision_core is not None and str(decision_core).strip()
        else sanitize_text(json.dumps(clean_state, ensure_ascii=False, sort_keys=True))
    )

    sample: dict[str, Any] = {
        "sample_id": str(sample_id),
        "node_id": node_id,
        "primitive": primitive,
        "state": clean_state,
        "questions": clean_questions,
        "label": label_str,
        "split": split,
        "status": DRAFT_STATUS,
        "conflict_note": DRAFT_CONFLICT_NOTE,
        "source_ref": source_ref,
        "source_sha256": source_sha256,
        "case_kind": case_kind,
        "rule_id": str(rule_id),
        "scenario_group_id": resolved_group_id,
        "decision_core": resolved_core,
        "source_role": source_role,
    }

    if primitive == "score":
        threshold = float((node_meta or registered).get("threshold") or 0.75)
        scale_max = len(primary_q["criteria"]) - 1
        sample["score_semantics"] = build_score_semantics(
            target_level=int(label_str),
            scale_max=scale_max,
            abstention_threshold=threshold,
        )

    serialized = json.dumps(sample, ensure_ascii=False, sort_keys=True)
    findings = secrets.scan_text(
        serialized,
        patterns=secret_patterns,
        file_path=sample_id,
    )
    if findings:
        rules = ", ".join(sorted({f["rule_id"] for f in findings}))
        raise ValueError(
            f"Secret scan rejected sample {sample_id} with {len(findings)} finding(s): {rules}"
        )

    return sample


def validate_sample(
    sample: Mapping[str, Any],
    *,
    l1_nodes_by_id: Mapping[str, Mapping[str, Any]] | None = None,
    secret_patterns: Sequence[secrets.SecretPattern] | None = None,
    check_secrets: bool = True,
) -> list[str]:
    """Validate one dataset sample against all M4 schema, redline, draft, and secret rules."""
    errors: list[str] = []
    if not isinstance(sample, Mapping):
        return ["Sample must be a JSON object."]

    sample_id = str(sample.get("sample_id", "<missing>"))
    for field in REQUIRED_SAMPLE_FIELDS:
        if field not in sample:
            errors.append(f"{sample_id}: missing required field {field!r}")
    if errors:
        return errors

    node_id = sample["node_id"]
    try:
        node_entry = (
            l1_nodes_by_id[node_id]
            if (l1_nodes_by_id is not None and node_id in l1_nodes_by_id)
            else redline.assert_l1(node_id)
        )
    except redline.RedlineViolation as exc:
        errors.append(f"{sample_id}: {exc}")
        node_entry = None

    if node_entry is not None:
        if node_entry.get("tier") != "L1":
            errors.append(f"{sample_id}: node {node_id!r} is not L1")
        if sample["primitive"] != node_entry.get("primitive"):
            errors.append(
                f"{sample_id}: primitive {sample['primitive']!r} != {node_entry.get('primitive')!r}"
            )

    if sample["split"] not in VALID_SPLITS:
        errors.append(f"{sample_id}: invalid split {sample['split']!r}")
    if sample["status"] != DRAFT_STATUS:
        errors.append(f"{sample_id}: status must be {DRAFT_STATUS!r}, got {sample['status']!r}")
    if sample["conflict_note"] != DRAFT_CONFLICT_NOTE:
        errors.append(
            f"{sample_id}: conflict_note must be {DRAFT_CONFLICT_NOTE!r}, got {sample['conflict_note']!r}"
        )
    if not isinstance(sample["source_sha256"], str) or not _SHA256_HEX_RE.match(
        sample["source_sha256"]
    ):
        errors.append(f"{sample_id}: invalid 64-hex source_sha256 {sample['source_sha256']!r}")
    source_ref = sample["source_ref"]
    if not isinstance(source_ref, str) or not source_ref.startswith("@") or ("/" + "Users/") in source_ref:
        errors.append(f"{sample_id}: invalid source_ref {source_ref!r}")

    questions = sample["questions"]
    if not isinstance(questions, Mapping) or "q" not in questions or not isinstance(questions["q"], Mapping):
        errors.append(f"{sample_id}: questions must be an object containing 'q'")
    else:
        q = questions["q"]
        if q.get("type") != sample["primitive"]:
            errors.append(f"{sample_id}: questions.q.type mismatch with primitive")
        valid_labels = question_valid_labels(q)
        if str(sample["label"]) not in valid_labels:
            errors.append(f"{sample_id}: label {sample['label']!r} not in {valid_labels!r}")

    if node_id == "AH-06" and str(sample["label"]).strip().upper() == "C":
        errors.append(f"{sample_id}: AH-06 must never output Finding C")

    for leak_msg in check_answer_leakage(str(node_id), sample.get("state")):
        errors.append(f"{sample_id}: {leak_msg}")

    if "source_role" in sample and sample["source_role"] not in VALID_SOURCE_ROLES:
        errors.append(f"{sample_id}: invalid source_role {sample['source_role']!r}")
    if "scenario_group_id" in sample and not str(sample["scenario_group_id"]).strip():
        errors.append(f"{sample_id}: scenario_group_id must be non-empty")
    if "decision_core" in sample and not str(sample["decision_core"]).strip():
        errors.append(f"{sample_id}: decision_core must be non-empty")

    if sample["primitive"] == "score":
        sem = sample.get("score_semantics")
        if not isinstance(sem, Mapping):
            errors.append(f"{sample_id}: score sample missing score_semantics")
        elif sem.get("target_field") != "score" or sem.get("abstention_field") != "answer_confidence":
            errors.append(
                f"{sample_id}: score_semantics must separate target_field='score' and abstention_field='answer_confidence'"
            )

    if check_secrets:
        serialized = json.dumps(sample, ensure_ascii=False, sort_keys=True)
        if ("/" + "Users/") in serialized:
            errors.append(f"{sample_id}: contains forbidden local path prefix")
        findings = secrets.scan_text(serialized, patterns=secret_patterns, file_path=sample_id)
        if findings:
            rules = ", ".join(sorted({f["rule_id"] for f in findings}))
            errors.append(f"{sample_id}: secret scan findings ({rules})")

    return errors


def load_l1_nodes_by_id(repo_root: Path | None = None) -> dict[str, dict[str, Any]]:
    """Load the 11 registered L1 nodes from config/nodes.json keyed by id."""
    nodes_path = (
        (repo_root / "config" / "nodes.json")
        if repo_root is not None
        else (registry.find_repo_root() / "config" / "nodes.json")
    )
    all_nodes = registry.load_nodes(nodes_path)
    return {str(node["id"]): dict(node) for node in registry.l1_nodes(all_nodes)}
