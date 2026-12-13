"""Specification checker for docs/gas-review-pr-kev-spec.md (Python 3.9+ stdlib)."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any

from kevh import registry

from spec_checks import _common

SPEC_NAME = "gas-review-pr"
DEFAULT_DOC_REL = Path("docs") / "gas-review-pr-kev-spec.md"

_REQUIRED_EXACT_HEADINGS: tuple[str, ...] = (
    "待驗證假設",
    "風險與限制",
)

_REQUIRED_HEADING_KEYWORDS: tuple[str, ...] = (
    "萃取地圖",
    "draft",
    "增量更新",
    "LoRA",
    "review-pr",
    "Shadow Mode",
    "回滾",
)

_REQUIRED_ALIASES: tuple[str, ...] = (
    "ai-harness",
    "gas-modules-private",
    "spike06",
)

_REQUIRED_AI_HARNESS_PATHS: tuple[str, ...] = (
    "skills/SKILL.md",
    "skills/review-pr.md",
    "skills/shared/ai-operations.md",
    "knowledge/README.md",
    "knowledge/KNOWLEDGE_INDEX.md",
    "knowledge/modules/m08/rulings.md",
    "knowledge/modules/m09/rulings.md",
    "knowledge/modules/m08/specs/glossary.md",
    "knowledge/modules/m09/specs/glossary.md",
    "knowledge/modules/m08/specs/bdd-scenarios.md",
    "knowledge/modules/m09/specs/bdd-scenarios.md",
    "setup/check-lib/patterns.txt",
    "setup/l0-gates/cli.py",
    "setup/l0-gates/knowledge_gates.py",
    "setup/l0-gates/gas_static_lint.py",
    "setup/l0-gates/gas_repo_verify.py",
    ".harness-last-pull",
)

_REQUIRED_GAS_ANCHORS: tuple[tuple[str, int, int], ...] = (
    ("m09/index.html", 2288, 2325),
    ("m09/程式碼.js", 23816, 23857),
    ("m09/程式碼.js", 26778, 26797),
)

_REQUIRED_NODE_TIERS: dict[str, str] = {
    "AH-01": "L0",
    "AH-02": "L0",
    "AH-03": "L0",
    "AH-04": "L1",
    "AH-05": "L1",
    "AH-06": "L1",
    "AH-07": "L1",
    "AH-08": "L0",
    "AH-09": "L0",
    "AH-10": "L2",
    "GAS-01": "L0",
    "GAS-02": "L0",
    "GAS-03": "L0",
    "GAS-04": "L0",
    "GAS-05": "L0",
    "GAS-06": "L0",
    "GAS-07": "L0",
    "GAS-08": "L1",
    "GAS-09": "L1",
}

_REQUIRED_RULE_IDS: tuple[str, ...] = (
    "F73",
    "F88",
    "m09-R001",
    "m09-R002",
    "m09-R014",
)

_REQUIRED_TOKENS: tuple[str, ...] = (
    "draft",
    "43",
    "29",
    "14",
    "2026-12-10",
    "possibly stale",
    "SOURCE_UNAVAILABLE",
    "可能衝突，待核准",
    "answer_confidence",
    "score",
    "source_sha256",
    "scenario_group_id",
    "decision_core",
    "finding_proposal",
    "LoRA",
    "rank 16",
    "溫度縮放",
    "Shadow Mode",
    "shadow_only",
    "5 分鐘",
    "回滾",
    "[G-STANDIN]",
    "[G-NODOWNGRADE]",
    "[G-CLOSURE]",
    "[G-SELFCHECK]",
    "[G-RAG]",
    "[G-CLEANUP]",
    "A3",
)

_APPROVED_ZERO_RE = re.compile(r"approved\s*=\s*0")
_LINE_5427_RE = re.compile(r"5,?427")
_RULING_ID_TEXT_RE = re.compile(r"(?<![A-Za-z0-9_-])(m(?:08|09)-R\d{3})(?![A-Za-z0-9_-])")
_RULING_ID_DEF_RE = re.compile(r"^id:\s*(m(?:08|09)-R\d{3})\s*$", re.MULTILINE)
_FEATURE_ID_TEXT_RE = re.compile(r"(?<![A-Za-z0-9_])(F\d{2,3})(?![A-Za-z0-9_])")
_BUILD_FEATURE_ID_TEXT_RE = re.compile(
    r"(?<![A-Za-z0-9_])(B\d+_F\d+)(?![A-Za-z0-9_])"
)

_FINDING_C_PROHIBITION_RE = re.compile(
    r"(?:(?:嚴禁|禁止|不得|不可)[^\n。；]{0,30}Finding\s*[`'\"]?C(?![A-Za-z0-9_]))"
    r"|(?:Finding\s*[`'\"]?C[`'\"]?\s*(?:禁止|不可|不得|嚴禁))",
)

_FINDING_C_PERMISSIVE_RE = re.compile(
    r"(?:(?:准許|允許|容許|許可|核准|可以|可直接|可對|直接|正常)[^\n。；;，,]{0,25}"
    r"(?:輸出|產出|發出|發布|給出|判為|歸類為|判定為)[^\n。；;，,]{0,15}Finding\s*[`'\"]?C(?![A-Za-z0-9_]))"
    r"|(?:對\s*draft[^\n。；;，,]{0,25}(?:輸出|產出|判)[^\n。；;，,]{0,15}Finding\s*[`'\"]?C(?![A-Za-z0-9_]))"
    r"|(?:\b(?:allow(?:s|ed)?|permit(?:s|ted)?|can|may)\s+(?:direct\s+|directly\s+)?"
    r"(?:emitting|outputting|emit|output|to\s+emit|to\s+output)\s+(?:of\s+)?(?:a\s+)?"
    r"Finding\s*[`'\"]?C(?![A-Za-z0-9_]))"
    r"|(?:finding_c_permitted\s*[:=]\s*true)",
    re.IGNORECASE,
)

_FINDING_C_NEGATION_PREFIX_RE = re.compile(
    r"(?:不|非|無|未|勿|免|禁|嚴禁|禁止|不得|不可|絕不|決不|永不)"
    r"|(?:\b(?:not|never|no|cannot|can't|won't|don't|do\s+not|does\s+not|"
    r"did\s+not|must\s+not|shall\s+not|should\s+not|prohibit\w*|forbid\w*|disallow\w*)\b)",
    re.IGNORECASE,
)


def _has_permissive_finding_c(text: str) -> bool:
    """Return True if text contains an unnegated permissive Finding C statement."""
    for match in _FINDING_C_PERMISSIVE_RE.finditer(text):
        matched_text = match.group(0)
        if matched_text.lower().startswith("finding_c_permitted"):
            return True
        raw_prefix = text[max(0, match.start() - 24) : match.start()]
        clause_prefix = re.split(
            r"[\n。；;，,（()\[\]、]|Finding|但|卻|\b(?:but|however|yet)\b",
            raw_prefix,
            flags=re.IGNORECASE,
        )[-1]
        if not _FINDING_C_NEGATION_PREFIX_RE.search(clause_prefix):
            return True
    return False


def _load_source_text(
    rel_path: str,
    *,
    repo_root: Path,
    label: str = "source",
) -> tuple[str | None, list[str]]:
    target = _common.resolve_alias_file("ai-harness", rel_path, repo_root=repo_root)
    if target is None:
        return (None, [f"Missing {label} file @ai-harness/{rel_path}"])
    return (target.read_text(encoding="utf-8", errors="replace"), [])


def _validate_rule_ids(
    text: str,
    *,
    repo_root: Path,
) -> tuple[int, list[str]]:
    errors: list[str] = []

    m08_rulings_text, errs_m08 = _load_source_text(
        "knowledge/modules/m08/rulings.md", repo_root=repo_root, label="ruling source"
    )
    m09_rulings_text, errs_m09 = _load_source_text(
        "knowledge/modules/m09/rulings.md", repo_root=repo_root, label="ruling source"
    )
    m08_bdd_text, errs_b08 = _load_source_text(
        "knowledge/modules/m08/specs/bdd-scenarios.md",
        repo_root=repo_root,
        label="BDD source",
    )
    m09_bdd_text, errs_b09 = _load_source_text(
        "knowledge/modules/m09/specs/bdd-scenarios.md",
        repo_root=repo_root,
        label="BDD source",
    )
    errors.extend(errs_m08 + errs_m09 + errs_b08 + errs_b09)
    if errors:
        return (0, errors)

    m08_rulings = set(_RULING_ID_DEF_RE.findall(m08_rulings_text or ""))
    m09_rulings = set(_RULING_ID_DEF_RE.findall(m09_rulings_text or ""))

    ruling_ids = sorted(set(_RULING_ID_TEXT_RE.findall(text)))
    feature_ids = sorted(set(_FEATURE_ID_TEXT_RE.findall(text)))
    build_feature_ids = sorted(set(_BUILD_FEATURE_ID_TEXT_RE.findall(text)))
    seen_all = set(ruling_ids) | set(feature_ids) | set(build_feature_ids)

    for req_rule in _REQUIRED_RULE_IDS:
        if req_rule not in seen_all:
            errors.append(f"Spec missing required rule ID coverage: {req_rule}")

    for rid in ruling_ids:
        if rid.startswith("m08-"):
            if rid not in m08_rulings:
                errors.append(
                    f"Rule ID {rid!r} not found in @ai-harness/knowledge/modules/m08/rulings.md"
                )
        elif rid.startswith("m09-"):
            if rid not in m09_rulings:
                errors.append(
                    f"Rule ID {rid!r} not found in @ai-harness/knowledge/modules/m09/rulings.md"
                )

    combined_bdd = (m09_bdd_text or "") + "\n" + (m08_bdd_text or "")
    for fid in feature_ids:
        if not re.search(
            rf"(?<![A-Za-z0-9_]){re.escape(fid)}(?![A-Za-z0-9_])", combined_bdd
        ):
            errors.append(
                f"Feature/rule ID {fid!r} not found in @ai-harness/knowledge/modules/m09/specs/bdd-scenarios.md "
                f"or m08/specs/bdd-scenarios.md"
            )

    combined_bdd_rulings = "\n".join(
        (
            m09_bdd_text or "",
            m08_bdd_text or "",
            m09_rulings_text or "",
            m08_rulings_text or "",
        )
    )
    for bfid in build_feature_ids:
        if not re.search(
            rf"(?<![A-Za-z0-9_]){re.escape(bfid)}(?![A-Za-z0-9_])",
            combined_bdd_rulings,
        ):
            errors.append(
                f"Build feature/rule ID {bfid!r} not found in @ai-harness/knowledge/modules/m09/specs/bdd-scenarios.md, "
                f"m08/specs/bdd-scenarios.md, or m08/m09 rulings.md"
            )

    return (len(ruling_ids) + len(feature_ids) + len(build_feature_ids), errors)


def check(
    doc_path: Path | str | None = None,
    *,
    repo_root: Path | str | None = None,
) -> dict[str, Any]:
    """Verify gas-review-pr-kev-spec.md against ai-harness, gas-modules-private, and kevh contracts."""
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

    # 1. Secret / URL / local absolute path / SEC005 forbidden confirmation phrase scan
    errors.extend(
        _common.check_no_secrets_or_abs_paths(text, file_path=str(target_doc))
    )

    # 2. Required sections and keywords
    errors.extend(_common.check_exact_headings(text, _REQUIRED_EXACT_HEADINGS))
    errors.extend(_common.check_heading_keywords(text, _REQUIRED_HEADING_KEYWORDS))

    # 3. @alias/path references, bounds (including CJK paths), and mandatory anchors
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

        ah_paths = {ref.rel_path for ref in refs if ref.alias == "ai-harness"}
        for req_rel in _REQUIRED_AI_HARNESS_PATHS:
            if req_rel not in ah_paths:
                errors.append(
                    f"Missing required ai-harness source reference @ai-harness/{req_rel} in spec."
                )

        gas_spans = {
            (ref.rel_path, ref.start_line, ref.end_line)
            for ref in refs
            if ref.alias == "gas-modules-private"
        }
        for anchor_rel, start_l, end_l in _REQUIRED_GAS_ANCHORS:
            if (anchor_rel, start_l, end_l) not in gas_spans:
                errors.append(
                    f"Missing required GAS anchor @gas-modules-private/{anchor_rel}:{start_l}-{end_l} in spec."
                )

    # 4. Rule ID existence verification in ai-harness rulings.md & bdd-scenarios.md
    rules_checked, rule_errors = _validate_rule_ids(text, repo_root=base_root)
    errors.extend(rule_errors)

    # 5. Node ID registry and required node coverage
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

    # 6. Mandatory disclosures, thresholds, and Finding C prohibition
    if not _APPROVED_ZERO_RE.search(text):
        errors.append("Spec must explicitly disclose 'approved = 0' (or 'approved=0').")

    if not _LINE_5427_RE.search(text):
        errors.append("Spec must reference AH-05 5,427-line RAG JSON constraint.")

    if not _FINDING_C_PROHIBITION_RE.search(text):
        errors.append(
            "Spec must explicitly prohibit outputting Finding C while rulings remain draft."
        )
    if _has_permissive_finding_c(text):
        errors.append(
            "Spec must not permit outputting Finding C on draft rulings (forbidden permissive Finding C statement)."
        )

    for token in _REQUIRED_TOKENS:
        if token not in text:
            errors.append(f"Missing required specification content: {token!r}")

    thresholds = registry.load_thresholds(base_root / "config" / "thresholds.json")
    ece_str = str(thresholds["ece_max"])
    abstain_rate_str = str(thresholds["abstain_rate_max"])
    low_t, high_t = thresholds["abstain_threshold_range"]
    for t_val in (ece_str, abstain_rate_str, str(low_t), str(high_t)):
        if t_val not in text:
            errors.append(
                f"Missing required threshold value {t_val!r} from config/thresholds.json"
            )

    return {
        "ok": len(errors) == 0,
        "spec": SPEC_NAME,
        "doc_path": str(target_doc),
        "refs_checked": len(refs),
        "nodes_checked": len(node_ids),
        "rules_checked": rules_checked,
        "errors": errors,
    }
