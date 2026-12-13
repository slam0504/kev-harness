"""Specification checker for docs/workflow-rag-integration-spec.md (Python 3.9+ stdlib)."""

from __future__ import annotations

from pathlib import Path
import hashlib
import json
import re
from typing import Any, Sequence

from kevh import registry

from spec_checks import _common

SPEC_NAME = "workflow-rag"
DEFAULT_DOC_REL = Path("docs") / "workflow-rag-integration-spec.md"

_REQUIRED_EXACT_HEADINGS: tuple[str, ...] = (
    "待驗證假設",
    "相容性風險",
)

_REQUIRED_HEADING_KEYWORDS: tuple[str, ...] = (
    "Adapter",
    "L0",
    "AH-05",
    "Shadow Mode",
    "回滾",
    "中性",
)

_REQUIRED_ALIASES: tuple[str, ...] = (
    "workflow",
    "rag-harness",
    "spike06",
)

_REQUIRED_WORKFLOW_L0_GATES: tuple[str, ...] = (
    "git-branch-workflow/skill/scripts/verify-trailers.sh",
    "teamwork-workflow/skill/scripts/l0-state-gate.py",
    "teamwork-workflow/skill/scripts/l0-audit-gates.py",
    "teamwork-workflow/skill/scripts/check-artifacts.sh",
    "bdd-acceptance/tools/ac_trace.py",
)

_REQUIRED_NODE_TIERS: dict[str, str] = {
    "WF-01": "L1",
    "WF-02": "L0",
    "WF-03": "L1",
    "WF-04": "L0",
    "WF-05": "L0",
    "WF-06": "L0",
    "WF-07": "L0",
    "WF-08": "L1",
    "WF-09": "L2",
    "WF-10": "L0",
    "WF-11": "L0",
    "WF-12": "L1",
    "WF-13": "L0",
    "WF-14": "L0",
    "WF-15": "L1",
    "AH-01": "L0",
    "AH-05": "L1",
    "AH-10": "L2",
}

_REQUIRED_TOKENS: tuple[str, ...] = (
    "5 分鐘",
    "回滾",
    "Shadow Mode",
    "shadow_only",
    "additionalProperties",
    "SCHEMA_VERSION",
    "selected_choice",
    "options",
    "probability",
    "decision",
    "score",
    "scale",
    "answer_confidence",
    "entropy_confidence",
    "abstained",
    "ALLOW",
    "ASK",
    "BLOCK",
    "64",
)

EXPECTED_AH05_EVIDENCE_REL = (
    "tests/fixtures/specs/workflow_rag/ah05_rag_query_live_5427.json"
)
EXPECTED_AH05_LINE_COUNT = 5427
EXPECTED_AH05_QUERY_TEXT = "M09 鎖 fence 裁示"
EXPECTED_AH05_QUERY_LIMIT = 5
EXPECTED_AH05_HITS_COUNT = 5
EXPECTED_AH05_SCHEMA_VERSION = 1

_LINE_5427_RE = re.compile(r"5,?427")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_ZERO_HEX64 = "0" * 64
_DECLARED_SHA256_RE = re.compile(
    r"SHA-?256[^0-9a-fA-F\n]{0,20}([0-9a-fA-F]{64})(?![0-9a-fA-F])",
    re.IGNORECASE,
)
_DECLARED_FINGERPRINT_RE = re.compile(
    r"(?:index\.)?fingerprint[^0-9a-fA-F\n]{0,20}([0-9a-fA-F]{64})(?![0-9a-fA-F])",
    re.IGNORECASE,
)
_AH05_EVIDENCE_REF_RE = re.compile(
    r"(?<![A-Za-z0-9_./@-])"
    r"(tests/fixtures/specs/workflow_rag/[A-Za-z0-9_.-]+\.json)"
    r"(?![A-Za-z0-9_.-])"
)
_SECONDARY_SPIKE06_SOURCES: tuple[str, ...] = (
    "REPORT.md",
    "docs/05-routing.md",
)


def _validate_ah05_json_file(
    rel_str: str,
    *,
    repo_root: Path,
) -> tuple[dict[str, Any], list[str]]:
    """Validate a repo-local AH-05 raw RAG JSON evidence file on disk."""
    meta: dict[str, Any] = {
        "path": rel_str,
        "line_count": None,
        "sha256": None,
        "index_fingerprint": None,
    }
    errors: list[str] = []

    rel_parts = Path(rel_str).parts
    if not rel_parts or any(part == ".." for part in rel_parts):
        errors.append(f"Unsafe AH-05 raw RAG JSON path: {rel_str!r}")
        return (meta, errors)

    root_resolved = repo_root.resolve()
    target = (root_resolved / rel_str).resolve()
    try:
        target.relative_to(root_resolved)
    except ValueError:
        errors.append(f"AH-05 raw RAG JSON path escapes repo root: {rel_str!r}")
        return (meta, errors)

    if not target.is_file():
        errors.append(
            f"Referenced AH-05 raw RAG JSON evidence file does not exist: {rel_str!r}"
        )
        return (meta, errors)

    raw_bytes = target.read_bytes()
    meta["sha256"] = hashlib.sha256(raw_bytes).hexdigest()
    try:
        raw_text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        errors.append(f"AH-05 raw RAG JSON {rel_str!r} is not valid UTF-8: {exc}")
        return (meta, errors)

    splitlines_count = len(raw_text.splitlines())
    newline_count = raw_text.count("\n")
    meta["line_count"] = splitlines_count
    if splitlines_count != EXPECTED_AH05_LINE_COUNT or newline_count != EXPECTED_AH05_LINE_COUNT:
        errors.append(
            f"AH-05 raw RAG JSON {rel_str!r} has {splitlines_count} line(s) "
            f"(newlines={newline_count}), expected {EXPECTED_AH05_LINE_COUNT}."
        )

    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        errors.append(f"AH-05 raw RAG JSON {rel_str!r} is invalid JSON: {exc}")
        return (meta, errors)

    if not isinstance(data, dict):
        errors.append(f"AH-05 raw RAG JSON {rel_str!r} top-level JSON must be an object.")
        return (meta, errors)

    query = data.get("query")
    if not isinstance(query, dict):
        errors.append(f"AH-05 raw RAG JSON {rel_str!r} missing object field 'query'.")
    else:
        q_text = query.get("text")
        if q_text != EXPECTED_AH05_QUERY_TEXT:
            errors.append(
                f"AH-05 raw RAG JSON {rel_str!r} query.text is {q_text!r}, "
                f"expected {EXPECTED_AH05_QUERY_TEXT!r}."
            )
        q_limit = query.get("limit")
        if type(q_limit) is not int or q_limit != EXPECTED_AH05_QUERY_LIMIT:
            errors.append(
                f"AH-05 raw RAG JSON {rel_str!r} query.limit is {q_limit!r}, "
                f"expected {EXPECTED_AH05_QUERY_LIMIT}."
            )

    hits = data.get("hits")
    if not isinstance(hits, list) or len(hits) != EXPECTED_AH05_HITS_COUNT:
        actual_hits = len(hits) if isinstance(hits, list) else type(hits).__name__
        errors.append(
            f"AH-05 raw RAG JSON {rel_str!r} hits length is {actual_hits!r}, "
            f"expected list of length {EXPECTED_AH05_HITS_COUNT}."
        )

    index = data.get("index")
    if not isinstance(index, dict):
        errors.append(f"AH-05 raw RAG JSON {rel_str!r} missing object field 'index'.")
    else:
        schema_ver = index.get("schema_version")
        if type(schema_ver) is not int or schema_ver != EXPECTED_AH05_SCHEMA_VERSION:
            errors.append(
                f"AH-05 raw RAG JSON {rel_str!r} index.schema_version is {schema_ver!r}, "
                f"expected {EXPECTED_AH05_SCHEMA_VERSION}."
            )
        fingerprint = index.get("fingerprint")
        if (
            not isinstance(fingerprint, str)
            or not _HEX64_RE.fullmatch(fingerprint)
            or fingerprint == _ZERO_HEX64
        ):
            errors.append(
                f"AH-05 raw RAG JSON {rel_str!r} index.fingerprint must be a "
                f"non-zero 64-hex string (got {fingerprint!r})."
            )
        else:
            meta["index_fingerprint"] = fingerprint

    result_state = data.get("result")
    if result_state != "HITS":
        errors.append(
            f"AH-05 raw RAG JSON {rel_str!r} result is {result_state!r}, expected 'HITS'."
        )

    return (meta, errors)


def _verify_spec_hash_and_fingerprint(
    text: str,
    rel_str: str,
    meta: dict[str, Any],
) -> list[str]:
    """Ensure spec-declared SHA-256 and index.fingerprint match the on-disk file."""
    errors: list[str] = []
    actual_sha = meta.get("sha256")
    if isinstance(actual_sha, str) and actual_sha:
        sha_present = bool(
            re.search(
                rf"(?<![0-9a-fA-F]){re.escape(actual_sha)}(?![0-9a-fA-F])",
                text,
                re.IGNORECASE,
            )
        )
        if not sha_present:
            errors.append(
                f"Spec does not declare matching SHA-256 {actual_sha} for "
                f"AH-05 raw RAG JSON {rel_str!r}."
            )
        for match in _DECLARED_SHA256_RE.finditer(text):
            declared_sha = match.group(1).lower()
            if declared_sha != actual_sha:
                errors.append(
                    f"Spec declared SHA-256 {match.group(1)!r} does not match "
                    f"AH-05 raw RAG JSON {rel_str!r} SHA-256 {actual_sha!r}."
                )

    actual_fp = meta.get("index_fingerprint")
    if isinstance(actual_fp, str) and actual_fp:
        fp_present = bool(
            re.search(
                rf"(?<![0-9a-fA-F]){re.escape(actual_fp)}(?![0-9a-fA-F])",
                text,
                re.IGNORECASE,
            )
        )
        if not fp_present:
            errors.append(
                f"Spec does not declare matching index.fingerprint {actual_fp} for "
                f"AH-05 raw RAG JSON {rel_str!r}."
            )
        for match in _DECLARED_FINGERPRINT_RE.finditer(text):
            declared_fp = match.group(1).lower()
            if declared_fp != actual_fp:
                errors.append(
                    f"Spec declared index.fingerprint {match.group(1)!r} does not match "
                    f"AH-05 raw RAG JSON {rel_str!r} index.fingerprint {actual_fp!r}."
                )

    return errors


def _verify_ah05_raw_evidence(
    text: str,
    refs: Sequence[_common.AliasRef],
    *,
    repo_root: Path,
) -> tuple[str, dict[str, Any], list[str]]:
    """Strictly verify AH-05 5,427-line raw RAG JSON file, line count, and query provenance."""
    empty_meta: dict[str, Any] = {
        "path": None,
        "line_count": None,
        "sha256": None,
        "index_fingerprint": None,
    }
    errors: list[str] = []

    if not _LINE_5427_RE.search(text):
        errors.append("Missing AH-05 5,427-line RAG JSON reference in spec.")

    if "RAW_EVIDENCE_UNAVAILABLE" in text:
        errors.append(
            "Spec must not declare 'RAW_EVIDENCE_UNAVAILABLE'; "
            f"live 5,427-line AH-05 raw RAG JSON ({EXPECTED_AH05_EVIDENCE_REL}) is required."
        )

    spike_paths = {ref.rel_path for ref in refs if ref.alias == "spike06"}
    for sec_rel in _SECONDARY_SPIKE06_SOURCES:
        if sec_rel not in spike_paths:
            errors.append(
                f"AH-05 corroborating source @spike06/{sec_rel} must be referenced in spec."
            )
            continue
        try:
            has_5427 = _common.source_file_contains(
                "spike06", sec_rel, "5,427", repo_root=repo_root
            ) or _common.source_file_contains(
                "spike06", sec_rel, "5427", repo_root=repo_root
            )
        except (OSError, ValueError, KeyError):
            has_5427 = False
        if not has_5427:
            errors.append(
                f"Referenced corroborating source @spike06/{sec_rel} does not record 5,427-line AH-05 evidence."
            )

    evidence_paths = list(dict.fromkeys(_AH05_EVIDENCE_REF_RE.findall(text)))
    if not evidence_paths:
        errors.append(
            "Missing required AH-05 raw RAG JSON evidence file reference "
            f"(expected {EXPECTED_AH05_EVIDENCE_REL!r})."
        )
        return ("MISSING_RAW_EVIDENCE", empty_meta, errors)

    primary_meta = empty_meta
    file_errors: list[str] = []
    for idx, rel_str in enumerate(evidence_paths):
        meta, cur_errors = _validate_ah05_json_file(rel_str, repo_root=repo_root)
        cur_errors.extend(_verify_spec_hash_and_fingerprint(text, rel_str, meta))
        if idx == 0:
            primary_meta = meta
        file_errors.extend(cur_errors)

    errors.extend(file_errors)
    if not errors:
        return ("VERIFIED_RAW_FILE", primary_meta, [])
    if file_errors:
        return ("INVALID_RAW_FILE", primary_meta, errors)
    return ("MISSING_RAW_EVIDENCE", primary_meta, errors)


def check(
    doc_path: Path | str | None = None,
    *,
    repo_root: Path | str | None = None,
) -> dict[str, Any]:
    """Verify workflow-rag-integration-spec.md against repo roots, nodes, and security rules."""
    base_root = (
        Path(repo_root).expanduser().resolve()
        if repo_root is not None
        else registry.find_repo_root()
    )
    target_doc = (
        Path(doc_path).expanduser().resolve()
        if doc_path is not None
        else (base_root / DEFAULT_DOC_REL).resolve()
    )
    if not target_doc.is_file():
        raise FileNotFoundError(f"Spec file not found: {target_doc}")

    text = target_doc.read_text(encoding="utf-8")
    errors: list[str] = []

    # 1. Secret / URL / local absolute path scan
    errors.extend(
        _common.check_no_secrets_or_abs_paths(text, file_path=str(target_doc))
    )

    # 2. Required sections and keywords
    errors.extend(_common.check_exact_headings(text, _REQUIRED_EXACT_HEADINGS))
    errors.extend(_common.check_heading_keywords(text, _REQUIRED_HEADING_KEYWORDS))

    # 3. @alias/path references
    refs = _common.extract_alias_refs(text)
    if not refs:
        errors.append("Spec must contain at least one @alias/rel/path reference.")
    else:
        errors.extend(_common.validate_alias_refs(refs, repo_root=base_root))
        seen_aliases = {ref.alias for ref in refs}
        for req_alias in _REQUIRED_ALIASES:
            if req_alias not in seen_aliases:
                errors.append(
                    f"Missing required root alias reference @{req_alias}/... in spec."
                )
        workflow_paths = {ref.rel_path for ref in refs if ref.alias == "workflow"}
        for gate_rel in _REQUIRED_WORKFLOW_L0_GATES:
            if gate_rel not in workflow_paths:
                errors.append(
                    f"Missing required merged L0 gate reference @workflow/{gate_rel} in spec."
                )

    # 4. Node ID registry and required node coverage
    node_ids = _common.extract_node_ids(text)
    if not node_ids:
        errors.append("Spec must reference registered node IDs (WF/AH/GAS-NN).")
    else:
        errors.extend(
            _common.validate_node_ids(
                node_ids, nodes_path=base_root / "config" / "nodes.json"
            )
        )
        errors.extend(
            _common.validate_node_tiers(
                _REQUIRED_NODE_TIERS,
                nodes_path=base_root / "config" / "nodes.json",
            )
        )
        seen_nodes = set(node_ids)
        for req_node in sorted(_REQUIRED_NODE_TIERS):
            if req_node not in seen_nodes:
                errors.append(f"Spec missing required node coverage: {req_node}")

    # 5. AH-05 5,427-line RAG JSON: strictly require on-disk raw evidence file,
    # exact 5,427 line count, and bound query provenance (M09 鎖 fence 裁示, limit=5).
    raw_rag_json_evidence, raw_evidence_meta, ah05_errors = _verify_ah05_raw_evidence(
        text, refs, repo_root=base_root
    )
    errors.extend(ah05_errors)

    # 6. Required contract tokens and thresholds
    for token in _REQUIRED_TOKENS:
        if token not in text:
            errors.append(f"Missing required specification content: {token!r}")

    thresholds = registry.load_thresholds(base_root / "config" / "thresholds.json")
    ece_str = str(thresholds["ece_max"])
    abstain_rate_str = str(thresholds["abstain_rate_max"])
    low_t, high_t = thresholds["abstain_threshold_range"]
    for t_val in (ece_str, abstain_rate_str, str(low_t), str(high_t)):
        if t_val not in text:
            errors.append(f"Missing required threshold value {t_val!r} from config/thresholds.json")

    return {
        "ok": len(errors) == 0,
        "spec": SPEC_NAME,
        "doc_path": str(target_doc),
        "refs_checked": len(refs),
        "nodes_checked": len(node_ids),
        "raw_rag_json_evidence": raw_rag_json_evidence,
        "raw_rag_json_path": raw_evidence_meta["path"],
        "raw_rag_json_lines": raw_evidence_meta["line_count"],
        "raw_rag_json_sha256": raw_evidence_meta["sha256"],
        "raw_rag_json_index_fingerprint": raw_evidence_meta["index_fingerprint"],
        "errors": errors,
    }
