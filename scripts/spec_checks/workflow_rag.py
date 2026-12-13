"""Specification checker for docs/workflow-rag-integration-spec.md (Python 3.9+ stdlib)."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any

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
    "workflow-l0-integ",
    "workflow-l0-p3",
    "rag-harness",
    "spike06",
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
    "score",
    "answer_confidence",
    "ALLOW",
    "ASK",
    "BLOCK",
    "64",
)

_LINE_5427_RE = re.compile(r"5,?427")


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

    # 5. AH-05 5,427-line RAG JSON evidence consistency with @spike06
    if not _LINE_5427_RE.search(text):
        errors.append("Missing AH-05 5,427-line RAG JSON reference in spec.")
    else:
        spike_refs = [ref for ref in refs if ref.alias == "spike06"]
        if spike_refs:
            matched_spike_source = False
            for sref in spike_refs:
                try:
                    if _common.source_file_contains(
                        "spike06", sref.rel_path, "5,427", repo_root=base_root
                    ) or _common.source_file_contains(
                        "spike06", sref.rel_path, "5427", repo_root=base_root
                    ):
                        matched_spike_source = True
                        break
                except (OSError, ValueError, KeyError):
                    continue
            if not matched_spike_source:
                errors.append(
                    "Referenced @spike06 file(s) do not contain 5,427-line AH-05 evidence."
                )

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
        "errors": errors,
    }
