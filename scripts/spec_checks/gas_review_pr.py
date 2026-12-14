"""Specification checker for docs/gas-review-pr-kev-spec.md (Python 3.9+ stdlib)."""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path
import re
import threading
import time
from typing import Any, Callable, Mapping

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

_SHADOW_ALLOWED_L1_NODES: tuple[str, ...] = (
    "AH-04",
    "AH-05",
    "AH-06",
    "AH-07",
    "GAS-08",
    "GAS-09",
)

_SHADOW_EXCLUDED_L2_NODES: tuple[str, ...] = (
    "WF-09",
    "AH-10",
)

_SHADOW_REQUIRED_FLAG_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("shadow_only: true", re.compile(r"shadow_only\s*:\s*true\b")),
    ("enables_l1_traffic: false", re.compile(r"enables_l1_traffic\s*:\s*false\b")),
    ("decision_applied: false", re.compile(r"decision_applied\s*:\s*false\b")),
    ("finding_c_permitted: false", re.compile(r"finding_c_permitted\s*:\s*false\b")),
)

_SHADOW_FORBIDDEN_FLAG_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("shadow_only: false", re.compile(r"shadow_only\s*[:=]\s*false\b", re.IGNORECASE)),
    (
        "enables_l1_traffic: true",
        re.compile(r"enables_l1_traffic\s*[:=]\s*true\b", re.IGNORECASE),
    ),
    (
        "decision_applied: true",
        re.compile(r"decision_applied\s*[:=]\s*true\b", re.IGNORECASE),
    ),
    (
        "finding_c_permitted: true",
        re.compile(r"finding_c_permitted\s*[:=]\s*true\b", re.IGNORECASE),
    ),
)

_SHADOW_REDLINE_BAN_RE = re.compile(r"(?:嚴禁|禁止|不得)[^\n。；]{0,30}(?:進入|下放)")
_SHADOW_FAILURE_ISOLATION_RE = re.compile(
    r"(?:失敗隔離|fail-open)[^\n。]*?(?:嚴禁|不得|不影響|不中斷)"
)
_SHADOW_REQUIRED_TOKENS: tuple[str, ...] = (
    "redline.assert_l1()",
    "KEVH_L1_ENABLED=0",
    "KEVH_NODE_<ID>_MODE=l2_only",
    ".scratch/shadow-logs/*.jsonl",
    "secret_scan",
    "可能衝突，待核准",
    "draft",
)
_SHADOW_REQUIRED_CALL_CONTRACT_TOKENS: tuple[str, ...] = (
    "run_shadow_comparison",
    "ShadowLogger",
    "SlidingWindowAnomalyDetector",
    "verify_wiring_gate",
    "serve_kev.sh",
    "kevh.clients.kev_client",
    "build_kev_shadow_predictor",
    "dispatch_review_pr_shadow",
    "one_question_per_request=True",
    "background=True",
    "timeout_seconds",
)

_AH05_SAFE_META_KEYS: frozenset[str] = frozenset(
    {
        "supersedes_annotated",
        "draft_annotated",
        "missing_supersedes",
        "missing_draft",
        "missing_annotations",
        "requires_supersedes",
        "has_supersedes",
        "has_draft",
        "supersedes",
        "superseded_by",
        "annotations",
        "retained_chunks",
        "selected_chunks",
    }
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


def _is_valid_rate(value: Any) -> bool:
    """Return True if value is a finite real number (excluding bool) within [0, 1]."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    fval = float(value)
    return math.isfinite(fval) and 0.0 <= fval <= 1.0


def verify_review_pr_shadow_section(
    review_pr_path: Path | str | None = None,
    *,
    repo_root: Path | str | None = None,
) -> dict[str, Any]:
    """Verify the Phase 2 Shadow Mode bypass section appended to review-pr.md."""
    base_root = (
        Path(repo_root).expanduser().resolve()
        if repo_root is not None
        else registry.find_repo_root()
    )
    if review_pr_path is not None:
        target_path: Path | None = Path(review_pr_path).expanduser().resolve()
    else:
        target_path = _common.resolve_alias_file(
            "ai-harness", "skills/review-pr.md", repo_root=base_root
        )

    if target_path is None or not target_path.is_file():
        return {
            "ok": False,
            "review_pr_path": str(target_path) if target_path is not None else None,
            "section_start_line": None,
            "section_end_line": None,
            "errors": [
                f"review-pr.md not found: {target_path or '@ai-harness/skills/review-pr.md'}"
            ],
        }

    text = target_path.read_text(encoding="utf-8")
    lines = text.splitlines()
    errors: list[str] = []

    # 1. Secret / URL / local absolute path / SEC005 scan across full review-pr.md
    errors.extend(
        _common.check_no_secrets_or_abs_paths(text, file_path=str(target_path))
    )

    # 2. Reject any forbidden live-traffic / Finding C enablement flag anywhere in file
    for label, pattern in _SHADOW_FORBIDDEN_FLAG_PATTERNS:
        if pattern.search(text):
            errors.append(
                f"review-pr.md contains forbidden Shadow Mode override: {label!r}"
            )

    # 3. Locate Phase 2 Shadow Mode section heading and span
    headings = _common.extract_headings(text)
    shadow_idx: int | None = None
    for idx, (_lvl, title, _line_no) in enumerate(headings):
        if "shadow mode" in title.lower():
            shadow_idx = idx
            break

    if shadow_idx is None:
        errors.append("Missing Phase 2 Shadow Mode section heading in review-pr.md.")
        return {
            "ok": False,
            "review_pr_path": str(target_path),
            "section_start_line": None,
            "section_end_line": None,
            "errors": errors,
        }

    sec_level, _sec_title, start_line = headings[shadow_idx]
    end_line = len(lines)
    for next_level, _next_title, next_line_no in headings[shadow_idx + 1 :]:
        if next_level <= sec_level:
            end_line = next_line_no - 1
            break
    while end_line > start_line and not lines[end_line - 1].strip():
        end_line -= 1

    section_text = "\n".join(lines[start_line - 1 : end_line])

    # 4. Mandatory Shadow Mode safety flags
    for label, pattern in _SHADOW_REQUIRED_FLAG_PATTERNS:
        if not pattern.search(section_text):
            errors.append(
                f"review-pr.md Shadow Mode section missing mandatory flag: {label!r}"
            )

    # 5. Mandatory tokens (redline guard, rollback switches, log sanitization, draft note,
    #    executable bypass call contract, and fail-open error isolation)
    for token in _SHADOW_REQUIRED_TOKENS:
        if token not in section_text:
            errors.append(
                f"review-pr.md Shadow Mode section missing required clause: {token!r}"
            )

    for token in _SHADOW_REQUIRED_CALL_CONTRACT_TOKENS:
        if token not in section_text:
            errors.append(
                f"review-pr.md Shadow Mode section missing executable call contract token: {token!r}"
            )

    if not _SHADOW_FAILURE_ISOLATION_RE.search(section_text):
        errors.append(
            "review-pr.md Shadow Mode section must specify fail-open error isolation that does not interrupt or alter main L0 + L2 review flow."
        )

    if not _APPROVED_ZERO_RE.search(section_text):
        errors.append(
            "review-pr.md Shadow Mode section must explicitly disclose 'approved = 0'."
        )

    # 6. Node whitelist & redline isolation (6 L1 allowed; 21 L0 + WF-09 + AH-10 excluded)
    section_nodes = set(_common.extract_node_ids(section_text))
    for allowed_node in _SHADOW_ALLOWED_L1_NODES:
        if allowed_node not in section_nodes:
            errors.append(
                f"review-pr.md Shadow Mode section missing allowed L1 node: {allowed_node}"
            )
    for excluded_node in _SHADOW_EXCLUDED_L2_NODES:
        if excluded_node not in section_nodes:
            errors.append(
                f"review-pr.md Shadow Mode section must explicitly exclude L2 node: {excluded_node}"
            )
    if "21" not in section_text or "L0" not in section_text:
        errors.append(
            "review-pr.md Shadow Mode section must explicitly exclude the 21 L0 redline nodes."
        )
    if not _SHADOW_REDLINE_BAN_RE.search(section_text):
        errors.append(
            "review-pr.md Shadow Mode section must explicitly prohibit L0/WF-09/AH-10 from entering Kev/Shadow Mode."
        )

    # 7. Finding C prohibition and rejection of permissive Finding C phrasing
    if not _FINDING_C_PROHIBITION_RE.search(section_text):
        errors.append(
            "review-pr.md Shadow Mode section must explicitly prohibit outputting Finding C."
        )
    if _has_permissive_finding_c(section_text):
        errors.append(
            "review-pr.md Shadow Mode section must not permit outputting Finding C on draft rulings."
        )

    return {
        "ok": len(errors) == 0,
        "review_pr_path": str(target_path),
        "section_start_line": start_line,
        "section_end_line": end_line,
        "errors": errors,
    }


def verify_wiring_gate(
    benchmark_path: Path | str | None = None,
    review_pr_path: Path | str | None = None,
    *,
    thresholds_path: Path | str | None = None,
    repo_root: Path | str | None = None,
    check_shadow_section: bool = True,
) -> dict[str, Any]:
    """Verify Phase 1/2 GO verdict gate and review-pr.md Shadow Mode wiring contract."""
    base_root = (
        Path(repo_root).expanduser().resolve()
        if repo_root is not None
        else registry.find_repo_root()
    )
    target_benchmark = (
        Path(benchmark_path).expanduser().resolve()
        if benchmark_path is not None
        else (base_root / "reports" / "phase1-lora-benchmark.json").resolve()
    )
    target_thresholds = (
        Path(thresholds_path).expanduser().resolve()
        if thresholds_path is not None
        else (base_root / "config" / "thresholds.json").resolve()
    )

    thresholds = registry.load_thresholds(target_thresholds)
    ece_max = float(thresholds["ece_max"])
    abstain_rate_max = float(thresholds["abstain_rate_max"])
    threshold_range = [float(x) for x in thresholds["abstain_threshold_range"]]

    benchmark_errors: list[str] = []
    parsed_payload: dict[str, Any] | None = None
    if not target_benchmark.is_file():
        benchmark_errors.append(
            f"Wiring gate rejected: benchmark verdict report not found: {target_benchmark}"
        )
    else:
        parsed_ok = False
        payload: Any = None
        try:
            raw_text = target_benchmark.read_text(encoding="utf-8")
            payload = json.loads(raw_text)
            parsed_ok = True
        except (OSError, json.JSONDecodeError) as exc:
            benchmark_errors.append(
                f"Wiring gate rejected: invalid benchmark JSON ({exc})"
            )

        if parsed_ok:
            if not isinstance(payload, dict):
                benchmark_errors.append(
                    f"Wiring gate rejected: benchmark JSON root must be an object "
                    f"(got {type(payload).__name__})."
                )
            else:
                parsed_payload = payload
                report_mode = payload.get("report_mode")
                if report_mode != "single_model":
                    benchmark_errors.append(
                        f"Wiring gate rejected: report_mode is {report_mode!r}, expected 'single_model'."
                    )

                verdict = payload.get("verdict")
                if verdict != "GO":
                    benchmark_errors.append(
                        f"Wiring gate rejected: verdict is {verdict!r}, expected 'GO'."
                    )

                verdict_reason = payload.get("verdict_reason")
                if verdict_reason != "ALL_GATES_PASSED":
                    benchmark_errors.append(
                        f"Wiring gate rejected: verdict_reason is {verdict_reason!r}, "
                        f"expected 'ALL_GATES_PASSED'."
                    )

                models_map = payload.get("models")
                model_name = payload.get("model")
                if (
                    isinstance(models_map, dict)
                    and isinstance(model_name, str)
                    and isinstance(models_map.get(model_name), dict)
                ):
                    model_entry = models_map[model_name]
                    if "verdict" in model_entry and model_entry.get("verdict") != "GO":
                        benchmark_errors.append(
                            f"Wiring gate rejected: models[{model_name!r}].verdict is "
                            f"{model_entry.get('verdict')!r}, expected 'GO'."
                        )
                    if (
                        "verdict_reason" in model_entry
                        and model_entry.get("verdict_reason") != "ALL_GATES_PASSED"
                    ):
                        benchmark_errors.append(
                            f"Wiring gate rejected: models[{model_name!r}].verdict_reason is "
                            f"{model_entry.get('verdict_reason')!r}, expected 'ALL_GATES_PASSED'."
                        )

                l2_fn = payload.get("l2_baseline_fn_rate")
                l2_fn_valid = _is_valid_rate(l2_fn)
                if l2_fn is None or not l2_fn_valid:
                    benchmark_errors.append(
                        "Wiring gate rejected: l2_baseline_fn_rate must be non-null and within [0, 1]."
                    )

                ece = payload.get("ece_calibrated")
                if not _is_valid_rate(ece):
                    benchmark_errors.append(
                        f"Wiring gate rejected: ece_calibrated ({ece!r}) must be a number in [0, 1]."
                    )
                elif float(ece) > ece_max:
                    benchmark_errors.append(
                        f"Wiring gate rejected: ece_calibrated ({ece}) exceeds ece_max ({ece_max})."
                    )

                abstain = payload.get("abstain_rate")
                if not _is_valid_rate(abstain):
                    benchmark_errors.append(
                        f"Wiring gate rejected: abstain_rate ({abstain!r}) must be a number in [0, 1]."
                    )
                elif float(abstain) > abstain_rate_max:
                    benchmark_errors.append(
                        f"Wiring gate rejected: abstain_rate ({abstain}) exceeds "
                        f"abstain_rate_max ({abstain_rate_max})."
                    )

                fn_rate = payload.get("fn_rate")
                if not _is_valid_rate(fn_rate):
                    benchmark_errors.append(
                        f"Wiring gate rejected: fn_rate ({fn_rate!r}) must be a number in [0, 1]."
                    )
                elif l2_fn_valid and float(fn_rate) > float(l2_fn):
                    benchmark_errors.append(
                        f"Wiring gate rejected: fn_rate ({fn_rate}) exceeds "
                        f"l2_baseline_fn_rate ({l2_fn})."
                    )

                thresholds_used = payload.get("thresholds_used")
                if thresholds_used is not None:
                    if not isinstance(thresholds_used, dict):
                        benchmark_errors.append(
                            "Wiring gate rejected: thresholds_used must be an object."
                        )
                    else:
                        used_range = thresholds_used.get("abstain_threshold_range")
                        range_valid = isinstance(used_range, list) and all(
                            not isinstance(x, bool) and isinstance(x, (int, float))
                            for x in used_range
                        )
                        if (
                            thresholds_used.get("ece_max") != thresholds["ece_max"]
                            or thresholds_used.get("abstain_rate_max")
                            != thresholds["abstain_rate_max"]
                            or not range_valid
                            or [float(x) for x in used_range] != threshold_range
                        ):
                            benchmark_errors.append(
                                "Wiring gate rejected: thresholds_used does not match config/thresholds.json."
                            )

    calibrated_temp = (
        _extract_go_calibrated_temperature(parsed_payload)
        if len(benchmark_errors) == 0 and parsed_payload is not None
        else None
    )
    if len(benchmark_errors) == 0 and parsed_payload is not None and calibrated_temp is None:
        benchmark_errors.append(
            "Wiring gate rejected: GO benchmark report missing valid calibrated temperature in [0.05, 20.0]."
        )

    shadow_result: dict[str, Any] | None = None
    if check_shadow_section:
        shadow_result = verify_review_pr_shadow_section(
            review_pr_path, repo_root=base_root
        )

    errors = list(benchmark_errors)
    if shadow_result is not None:
        errors.extend(shadow_result["errors"])

    return {
        "ok": len(errors) == 0,
        "allowed": len(errors) == 0,
        "benchmark_ok": len(benchmark_errors) == 0,
        "shadow_section_ok": True
        if shadow_result is None
        else bool(shadow_result["ok"]),
        "benchmark_path": str(target_benchmark),
        "calibrated_temperature": calibrated_temp,
        "review_pr_path": shadow_result["review_pr_path"]
        if shadow_result is not None
        else None,
        "shadow_section": shadow_result,
        "errors": errors,
    }


def _parse_positive_temperature(
    value: Any,
    *,
    label: str = "temperature",
    min_value: float | None = None,
    max_value: float | None = None,
) -> float:
    if (
        value is None
        or isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(float(value))
    ):
        raise ValueError(f"Invalid {label}: expected finite positive number, got {value!r}.")
    fval = float(value)
    if fval <= 0.0:
        raise ValueError(f"Invalid {label}: must be > 0, got {fval!r}.")
    if min_value is not None and fval < min_value:
        raise ValueError(f"Invalid {label}: {fval!r} below minimum {min_value!r}.")
    if max_value is not None and fval > max_value:
        raise ValueError(f"Invalid {label}: {fval!r} exceeds maximum {max_value!r}.")
    return fval


def _extract_go_calibrated_temperature(benchmark_payload: Any) -> float | None:
    """Extract verified GO calibration temperature from a benchmark report payload."""
    if not isinstance(benchmark_payload, Mapping):
        return None
    if (
        benchmark_payload.get("verdict") != "GO"
        or benchmark_payload.get("verdict_reason") != "ALL_GATES_PASSED"
    ):
        return None

    models_map = benchmark_payload.get("models")
    if not isinstance(models_map, Mapping) or not models_map:
        return None

    model_entry: Mapping[str, Any] | None = None
    model_name = benchmark_payload.get("model")
    if isinstance(model_name, str) and isinstance(models_map.get(model_name), Mapping):
        model_entry = models_map[model_name]
    elif isinstance(models_map.get("kev-4b"), Mapping):
        model_entry = models_map["kev-4b"]
    elif len(models_map) == 1:
        only_entry = next(iter(models_map.values()))
        if isinstance(only_entry, Mapping):
            model_entry = only_entry

    if model_entry is None:
        return None
    if "verdict" in model_entry and model_entry.get("verdict") != "GO":
        return None
    if (
        "verdict_reason" in model_entry
        and model_entry.get("verdict_reason") != "ALL_GATES_PASSED"
    ):
        return None

    raw_temp: Any = None
    temp_scaling = model_entry.get("temperature_scaling")
    if isinstance(temp_scaling, Mapping) and "temperature" in temp_scaling:
        raw_temp = temp_scaling.get("temperature")
    elif "temperature" in model_entry:
        raw_temp = model_entry.get("temperature")

    if (
        raw_temp is None
        or isinstance(raw_temp, bool)
        or not isinstance(raw_temp, (int, float))
        or not math.isfinite(float(raw_temp))
    ):
        return None
    fval = float(raw_temp)
    if not (0.05 <= fval <= 20.0):
        return None
    return fval


def _recalibrate_prediction_if_needed(
    flattened: Mapping[str, Any],
    *,
    primitive: str,
    calibrated_temperature: float | None,
    server_temperature: float | None,
) -> dict[str, Any]:
    """Verify server temperature and apply single-pass post-hoc calibration only when T_server == 1.0."""
    out = dict(flattened)
    if calibrated_temperature is None:
        return out

    cal_t = _parse_positive_temperature(
        calibrated_temperature,
        label="calibrated_temperature",
        min_value=0.05,
        max_value=20.0,
    )

    srv_t = _parse_positive_temperature(
        server_temperature,
        label="server_temperature",
    )

    # Case A: Server already applied the matching GO calibration temperature (including T=1.0 -> 1.0)
    if abs(srv_t - cal_t) <= 1e-3:
        out["calibration_applied"] = "server"
        out["temperature_used"] = srv_t
        return out

    # Case B: Server ran with raw uncalibrated logits (T=1.0) -> apply single-pass scaling
    if abs(srv_t - 1.0) <= 1e-6:
        from kevh.bench.temperature import apply_temperature_to_probs
        from kevh.clients.kev_client import compute_entropy_confidence

        raw_probs = out.get("probabilities")
        if not isinstance(raw_probs, Mapping) or not raw_probs:
            raise ValueError(
                "Cannot recalibrate prediction without non-empty 'probabilities' mapping."
            )
        scaled = apply_temperature_to_probs(raw_probs, cal_t)
        if not isinstance(scaled, Mapping) or not scaled:
            raise ValueError("Temperature scaling returned an empty probability distribution.")
        cal_probs: dict[str, float] = {str(k): float(v) for k, v in scaled.items()}

        ans_conf = round(max(0.0, min(1.0, max(cal_probs.values()))), 6)
        ent_conf = compute_entropy_confidence(list(cal_probs.values()))

        out["probabilities"] = dict(cal_probs)
        out["distribution"] = dict(cal_probs)
        out["answer_confidence"] = ans_conf
        out["entropy_confidence"] = ent_conf

        if primitive == "choice":
            best_choice = max(cal_probs.keys(), key=lambda k: float(cal_probs[k]))
            out["choice"] = best_choice
            out["pred_label"] = best_choice
        elif primitive == "noul":
            if "true" not in cal_probs:
                raise ValueError(
                    f"Noul calibrated probabilities missing 'true' key: {list(cal_probs.keys())!r}."
                )
            p_true = max(0.0, min(1.0, float(cal_probs["true"])))
            out["noul"] = round(p_true, 6)
            out["pred_label"] = "true" if p_true >= 0.5 else "false"
        elif primitive == "score":
            out["pred_label"] = max(cal_probs.keys(), key=lambda k: float(cal_probs[k]))
            try:
                expected_score = sum(float(k) * float(p) for k, p in cal_probs.items())
            except ValueError as exc:
                raise ValueError(
                    "Score calibrated probabilities require numeric class keys to recompute "
                    f"expected score: {list(cal_probs.keys())!r}."
                ) from exc
            out["score"] = round(expected_score, 6)
        else:
            raise ValueError(f"Unsupported primitive for recalibration: {primitive!r}.")

        out["calibration_applied"] = "client_adapter"
        out["temperature_used"] = cal_t
        return out

    # Case C: Mismatched server temperature (neither 1.0 nor calibrated_temperature) -> fail-closed
    raise ValueError(
        f"Server temperature mismatch (server={srv_t}, expected calibrated={cal_t} or raw=1.0); "
        "refusing double calibration."
    )


def _extract_flattened_kev_prediction(
    *,
    node_id: str,
    target_qid: str,
    raw_answer: Any,
    isolation_mode: Any = None,
) -> dict[str, Any]:
    """Flatten one normalized Kev answer onto the top-level dict expected by Shadow runner."""
    if hasattr(raw_answer, "to_dict") and callable(raw_answer.to_dict):
        answer = raw_answer.to_dict()
    elif isinstance(raw_answer, Mapping):
        answer = dict(raw_answer)
    else:
        raise ValueError(
            f"KevClient answer for {target_qid!r} must be a mapping, "
            f"got {type(raw_answer).__name__}."
        )

    qtype = answer.get("type")
    if qtype not in ("choice", "score", "noul"):
        raise ValueError(
            f"Unsupported Kev answer type for {target_qid!r}: {qtype!r}."
        )

    raw_conf = answer.get("answer_confidence")
    if (
        raw_conf is None
        or isinstance(raw_conf, bool)
        or not isinstance(raw_conf, (int, float))
        or not math.isfinite(float(raw_conf))
    ):
        raise ValueError(
            "Score/confidence separation violation [C-SCORE-CONFIDENCE]: "
            f"Kev answer for {target_qid!r} must include numeric 'answer_confidence' "
            "(never derived from 'score')."
        )
    ans_conf = float(raw_conf)
    if ans_conf < -1e-9 or ans_conf > 1.0 + 1e-9:
        raise ValueError(
            f"answer_confidence for {target_qid!r} must be in [0.0, 1.0], got {ans_conf!r}."
        )
    ans_conf = max(0.0, min(1.0, ans_conf))

    raw_probs = answer.get("probabilities")
    if not isinstance(raw_probs, Mapping) or not raw_probs:
        raise ValueError(
            f"Kev answer for {target_qid!r} missing non-empty 'probabilities' map."
        )
    probs: dict[str, float] = {}
    for k, v in raw_probs.items():
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
            raise ValueError(
                f"Kev answer for {target_qid!r} has invalid probability for key {k!r}: {v!r}."
            )
        probs[str(k)] = float(v)

    flattened: dict[str, Any] = {
        "node_id": node_id,
        "question_id": target_qid,
        "type": qtype,
        "answer_confidence": ans_conf,
        "probabilities": probs,
        "distribution": dict(probs),
    }

    ent_conf = answer.get("entropy_confidence")
    if (
        ent_conf is not None
        and not isinstance(ent_conf, bool)
        and isinstance(ent_conf, (int, float))
        and math.isfinite(float(ent_conf))
    ):
        flattened["entropy_confidence"] = float(ent_conf)

    raw_server_conf = answer.get("raw_confidence")
    if (
        raw_server_conf is not None
        and not isinstance(raw_server_conf, bool)
        and isinstance(raw_server_conf, (int, float))
        and math.isfinite(float(raw_server_conf))
    ):
        flattened["raw_confidence"] = float(raw_server_conf)

    if isolation_mode is not None:
        flattened["isolation_mode"] = str(isolation_mode)

    if qtype == "choice":
        choice_val = answer.get("choice")
        if not isinstance(choice_val, str) or not choice_val.strip():
            raise ValueError(
                f"Choice answer for {target_qid!r} missing non-empty 'choice'."
            )
        flattened["choice"] = choice_val
        flattened["pred_label"] = choice_val
    elif qtype == "noul":
        noul_val = answer.get("noul")
        if (
            noul_val is None
            or isinstance(noul_val, bool)
            or not isinstance(noul_val, (int, float))
            or not math.isfinite(float(noul_val))
        ):
            raise ValueError(f"Noul answer for {target_qid!r} missing numeric 'noul'.")
        p_true = max(0.0, min(1.0, float(noul_val)))
        flattened["noul"] = p_true
        flattened["pred_label"] = "true" if p_true >= 0.5 else "false"
    else:  # qtype == "score"
        score_val = answer.get("score")
        if (
            score_val is None
            or isinstance(score_val, bool)
            or not isinstance(score_val, (int, float))
            or not math.isfinite(float(score_val))
        ):
            raise ValueError(f"Score answer for {target_qid!r} missing numeric 'score'.")
        score_num = float(score_val)
        flattened["score"] = score_num
        # Discrete predicted class is argmax(probabilities), matching bench/runner.py:741
        # while keeping expected score strictly separate from answer_confidence ([C-SCORE-CONFIDENCE]).
        flattened["pred_label"] = max(probs.keys(), key=lambda k: float(probs[k]))
        legend = answer.get("legend")
        if isinstance(legend, Mapping):
            flattened["legend"] = {str(k): str(v) for k, v in legend.items()}

    if isinstance(answer.get("conflict_note"), str):
        flattened["conflict_note"] = answer["conflict_note"]
    if isinstance(answer.get("metadata"), Mapping):
        flattened["metadata"] = dict(answer["metadata"])

    return flattened


def build_kev_shadow_predictor(
    client: Any,
    *,
    question_id: str | None = None,
    model: str | None = None,
    one_question_per_request: bool = True,
    calibrated_temperature: float | None = None,
    server_temperature: float | None = None,
) -> Callable[..., dict[str, Any]]:
    """Build a Shadow Mode `predictor` callable adapting `KevClient.system_one()`.

    - Validates typed Kev questions (`choice` / `score` / `noul`) and resolves the
      single target `question_id` (rejecting ambiguous multi-question mappings
      when `question_id` is omitted).
    - Invokes `client.system_one(state=..., questions=..., model=...,
      one_question_per_request=...)` without passing `node_id`.
    - Unpacks `resp["answers"][target_qid]` to top-level fields required by
      `run_shadow_comparison()`, strictly separating `score` from
      `answer_confidence` (`[C-SCORE-CONFIDENCE]`).
    - When `calibrated_temperature` is set (`!= 1.0`), verifies `server_temperature`
      (via cached `client.health()`) to prevent double calibration and applies
      single-pass post-hoc temperature scaling only if the server is running raw `T=1.0`.
    """
    if isinstance(client, type) or not callable(getattr(client, "system_one", None)):
        raise TypeError(
            "build_kev_shadow_predictor() requires a KevClient instance with callable "
            f"system_one(), got {type(client).__name__}."
        )
    if question_id is not None and (
        not isinstance(question_id, str) or not question_id.strip()
    ):
        raise ValueError(
            f"question_id must be a non-empty string, got {question_id!r}."
        )

    validated_cal_temp: float | None = (
        _parse_positive_temperature(
            calibrated_temperature,
            label="calibrated_temperature",
            min_value=0.05,
            max_value=20.0,
        )
        if calibrated_temperature is not None
        else None
    )
    explicit_server_temp: float | None = (
        _parse_positive_temperature(server_temperature, label="server_temperature")
        if server_temperature is not None
        else None
    )

    health_lock = threading.Lock()
    cached_server_temp: dict[str, float | None] = {"value": explicit_server_temp}

    def _resolve_server_temperature() -> float:
        if cached_server_temp["value"] is not None:
            return float(cached_server_temp["value"])
        with health_lock:
            if cached_server_temp["value"] is not None:
                return float(cached_server_temp["value"])
            health_fn = getattr(client, "health", None)
            if not callable(health_fn):
                raise ValueError(
                    "KevClient missing callable health() to verify server temperature; "
                    "refusing unverified calibration."
                )
            health_info = health_fn()
            if not isinstance(health_info, Mapping):
                raise ValueError(
                    "KevClient.health() must return a mapping containing 'temperature'; "
                    f"got {type(health_info).__name__}."
                )
            srv_temp = _parse_positive_temperature(
                health_info.get("temperature"),
                label="server temperature from GET /v1/models",
            )
            cached_server_temp["value"] = srv_temp
            return srv_temp

    from kevh.clients.kev_client import _validate_questions

    def _kev_shadow_predictor(
        *,
        node_id: str,
        state: Any,
        questions: Mapping[str, Any] | None,
    ) -> dict[str, Any]:
        if not isinstance(questions, Mapping) or not questions:
            raise ValueError(
                "Kev shadow predictor requires a non-empty typed questions mapping "
                "({'<qid>': {'type': 'choice'|'score'|'noul', ...}})."
            )
        _validate_questions(questions)

        if question_id is not None:
            if question_id not in questions:
                raise ValueError(
                    f"Specified question_id {question_id!r} not found in questions "
                    f"(available: {sorted(questions)!r})."
                )
            target_qid = question_id
        elif len(questions) == 1:
            target_qid = next(iter(questions.keys()))
        else:
            raise ValueError(
                f"Ambiguous multi-question payload ({sorted(questions)!r}) without "
                "explicit question_id; specify question_id or pass one typed question."
            )

        effective_server_temp: float | None = explicit_server_temp
        if validated_cal_temp is not None:
            effective_server_temp = _resolve_server_temperature()

        resp = client.system_one(
            state=state,
            questions=questions,
            model=model,
            one_question_per_request=bool(one_question_per_request),
        )
        if not isinstance(resp, Mapping):
            raise ValueError(
                f"KevClient.system_one() must return a mapping, got {type(resp).__name__}."
            )
        answers = resp.get("answers")
        if not isinstance(answers, Mapping) or target_qid not in answers:
            raise ValueError(
                f"KevClient.system_one() response missing answers[{target_qid!r}]."
            )

        flattened = _extract_flattened_kev_prediction(
            node_id=node_id,
            target_qid=target_qid,
            raw_answer=answers[target_qid],
            isolation_mode=resp.get("isolation_mode"),
        )
        flattened = _recalibrate_prediction_if_needed(
            flattened,
            primitive=str(flattened["type"]),
            calibrated_temperature=validated_cal_temp,
            server_temperature=effective_server_temp,
        )

        # Preserve strictly whitelisted AH-05 structured metadata if present on the question
        # without copying any raw source code or unwhitelisted fields.
        if node_id == "AH-05":
            qspec_meta = questions[target_qid].get("metadata")
            if isinstance(qspec_meta, Mapping):
                safe_meta = {
                    str(k): copy.deepcopy(v)
                    for k, v in qspec_meta.items()
                    if str(k) in _AH05_SAFE_META_KEYS
                }
                if safe_meta:
                    merged_meta = dict(safe_meta)
                    existing_meta = flattened.get("metadata")
                    if isinstance(existing_meta, Mapping):
                        merged_meta.update(existing_meta)
                    flattened["metadata"] = merged_meta

        return flattened

    return _kev_shadow_predictor


class ShadowDispatchHandle:
    """Thread-safe handle for observing a background Shadow Mode execution."""

    def __init__(self, *, initial_result: dict[str, Any] | None = None) -> None:
        self._done_event = threading.Event()
        self._lock = threading.Lock()
        self._result: dict[str, Any] | None = (
            dict(initial_result) if initial_result is not None else None
        )
        if initial_result is not None:
            self._done_event.set()

    def _complete(self, outcome: dict[str, Any]) -> None:
        with self._lock:
            if self._result is None:
                self._result = dict(outcome)
            self._done_event.set()

    @property
    def done(self) -> bool:
        """Return True once the background shadow task finishes or times out."""
        return self._done_event.is_set()

    @property
    def result(self) -> dict[str, Any] | None:
        """Return a shallow copy of the completed outcome dict, or None while running."""
        with self._lock:
            return dict(self._result) if self._result is not None else None

    def wait(self, timeout: float | None = None) -> dict[str, Any] | None:
        """Block until the background shadow task finishes or `timeout` elapses."""
        if not self._done_event.wait(timeout=timeout):
            return None
        return self.result


def _execute_shadow_with_timeout(
    *,
    run_fn: Callable[[], Any],
    timeout_seconds: float,
    cancelled: threading.Event,
) -> dict[str, Any]:
    """Run `run_fn()` on a daemon worker thread guarded by `worker.join(timeout)`."""
    t0 = time.monotonic()
    worker_state: dict[str, Any] = {"report": None, "error": None}
    worker_done = threading.Event()

    def _worker() -> None:
        try:
            worker_state["report"] = run_fn()
        except BaseException as exc:  # isolate all bypass failures from main flow
            worker_state["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            worker_done.set()

    worker = threading.Thread(
        target=_worker,
        name="kevh-shadow-worker",
        daemon=True,
    )
    worker.start()
    worker.join(timeout=timeout_seconds)
    elapsed = round(max(0.0, time.monotonic() - t0), 6)

    if worker.is_alive() or not worker_done.is_set():
        cancelled.set()
        err_msg = (
            f"ShadowTimeoutError: shadow bypass exceeded timeout of "
            f"{timeout_seconds:.3f}s"
        )
        return {
            "ok": False,
            "report": None,
            "shadow_error": err_msg,
            "timed_out": True,
            "elapsed_seconds": elapsed,
            "shadow_only": True,
            "enables_l1_traffic": False,
            "decision_applied": False,
            "finding_c_permitted": False,
            "errors": [f"Shadow bypass isolated error: {err_msg}"],
        }

    if worker_state["error"] is not None:
        err_msg = str(worker_state["error"])
        return {
            "ok": False,
            "report": None,
            "shadow_error": err_msg,
            "timed_out": False,
            "elapsed_seconds": elapsed,
            "shadow_only": True,
            "enables_l1_traffic": False,
            "decision_applied": False,
            "finding_c_permitted": False,
            "errors": [f"Shadow bypass isolated error: {err_msg}"],
        }

    report = worker_state["report"]
    return {
        "ok": True,
        "report": report,
        "shadow_error": None,
        "timed_out": False,
        "elapsed_seconds": elapsed,
        "shadow_only": bool(report.shadow_only),
        "enables_l1_traffic": bool(report.enables_l1_traffic),
        "decision_applied": bool(report.decision_applied),
        "finding_c_permitted": bool(report.finding_c_permitted),
        "errors": [],
    }


def dispatch_review_pr_shadow(
    node_id: str,
    l2_result: Any,
    *,
    predictor: Callable[..., Any] | None = None,
    kev_client: Any | None = None,
    question_id: str | None = None,
    model: str | None = None,
    one_question_per_request: bool = True,
    calibrated_temperature: float | None = None,
    server_temperature: float | None = None,
    l1_prediction: Any = None,
    state: Any = None,
    questions: Mapping[str, Any] | None = None,
    ground_truth: str | None = None,
    abstain_threshold: float | None = None,
    env: Mapping[str, str] | None = None,
    logger: Any | None = None,
    detector: Any | None = None,
    benchmark_path: Path | str | None = None,
    review_pr_path: Path | str | None = None,
    thresholds_path: Path | str | None = None,
    repo_root: Path | str | None = None,
    nodes_path: Path | str | None = None,
    flags_override: Mapping[str, Any] | None = None,
    background: bool = True,
    timeout_seconds: float = 2.0,
) -> dict[str, Any]:
    """Gate and dispatch a review-pr Shadow Mode observation with fail-open L2 isolation.

    1. Validates `timeout_seconds > 0` and runs `verify_wiring_gate()` synchronously;
       any non-GO / malformed verdict rejects immediately with zero threads, zero
       predictor calls, and zero log writes.
    2. Checks `resolve_shadow_mode(node_id, env=env)` so rollback kill switches
       (`KEVH_L1_ENABLED=0` or `KEVH_NODE_<ID>_MODE=l2_only`) take the fast
       `l2_only` path immediately without launching inference.
    3. Adapts `kev_client` via `build_kev_shadow_predictor()` or accepts a callable
       `predictor`; invalid types/callables are isolated into `shadow_error`.
    4. When `background=True` (default), launches a daemon monitor + daemon worker
       with `worker.join(timeout=timeout_seconds)` and returns immediately with
       `handle=<ShadowDispatchHandle>` without blocking L2. When `background=False`,
       enforces `timeout_seconds` synchronously on a daemon worker thread.
    5. Operates solely on deep copies of `l2_result`, `state`, and `questions` so
       caller objects are never mutated.
    """
    if (
        isinstance(timeout_seconds, bool)
        or not isinstance(timeout_seconds, (int, float))
        or not math.isfinite(float(timeout_seconds))
        or float(timeout_seconds) <= 0.0
    ):
        raise ValueError(
            f"timeout_seconds must be a positive finite number, got {timeout_seconds!r}."
        )
    timeout_val = float(timeout_seconds)
    t_start = time.monotonic()

    gate = verify_wiring_gate(
        benchmark_path=benchmark_path,
        review_pr_path=review_pr_path,
        thresholds_path=thresholds_path,
        repo_root=repo_root,
        check_shadow_section=True,
    )
    if not gate["allowed"]:
        return {
            "ok": False,
            "allowed": False,
            "gate_allowed": False,
            "dispatched": False,
            "background": bool(background),
            "timed_out": False,
            "elapsed_seconds": round(max(0.0, time.monotonic() - t_start), 6),
            "gate": gate,
            "l2_result": l2_result,
            "report": None,
            "handle": None,
            "shadow_error": None,
            "shadow_only": True,
            "enables_l1_traffic": False,
            "decision_applied": False,
            "finding_c_permitted": False,
            "errors": list(gate["errors"]),
        }

    from kevh.shadow import resolve_shadow_mode, run_shadow_comparison

    def _isolated_error(err_msg: str) -> dict[str, Any]:
        return {
            "ok": False,
            "allowed": True,
            "gate_allowed": True,
            "dispatched": False,
            "background": bool(background),
            "timed_out": False,
            "elapsed_seconds": round(max(0.0, time.monotonic() - t_start), 6),
            "gate": gate,
            "l2_result": l2_result,
            "report": None,
            "handle": None,
            "shadow_error": err_msg,
            "shadow_only": True,
            "enables_l1_traffic": False,
            "decision_applied": False,
            "finding_c_permitted": False,
            "errors": [f"Shadow bypass isolated error: {err_msg}"],
        }

    # Resolve predictor / kev_client and isolate any type/configuration error
    try:
        if kev_client is not None and predictor is not None:
            raise ValueError("Cannot specify both 'kev_client' and 'predictor'.")
        if kev_client is not None:
            effective_cal_temp = (
                calibrated_temperature
                if calibrated_temperature is not None
                else gate.get("calibrated_temperature")
            )
            if effective_cal_temp is None:
                raise ValueError(
                    "Missing valid calibrated temperature from GO benchmark report; "
                    "refusing uncalibrated shadow dispatch."
                )
            resolved_predictor: Callable[..., Any] | None = build_kev_shadow_predictor(
                kev_client,
                question_id=question_id,
                model=model,
                one_question_per_request=one_question_per_request,
                calibrated_temperature=effective_cal_temp,
                server_temperature=server_temperature,
            )
        elif predictor is not None:
            if not callable(predictor):
                raise TypeError(
                    f"predictor must be callable, got {type(predictor).__name__}."
                )
            resolved_predictor = predictor
        else:
            resolved_predictor = None

        env_copy = dict(env) if env is not None else None
        l2_copy = copy.deepcopy(l2_result)
        state_copy = copy.deepcopy(state)
        questions_copy = copy.deepcopy(questions)
        flags_copy = copy.deepcopy(flags_override) if flags_override is not None else None

        # Fast-path rollback check (also enforces L0/L2 redline via assert_shadow_node)
        mode_info = resolve_shadow_mode(
            node_id, env=env_copy, nodes_path=nodes_path
        )
    except Exception as exc:
        return _isolated_error(f"{type(exc).__name__}: {exc}")

    cancelled = threading.Event()
    is_l2_only = mode_info["mode"] == "l2_only"

    if is_l2_only:
        effective_predictor: Callable[..., Any] | None = None
        effective_l1_prediction: Any = None
    elif resolved_predictor is not None:
        base_predictor = resolved_predictor

        def _guarded_predictor(*, node_id: str, state: Any, questions: Any) -> Any:
            pred = base_predictor(node_id=node_id, state=state, questions=questions)
            if cancelled.is_set():
                raise TimeoutError(
                    "Shadow bypass worker completed after timeout; result discarded."
                )
            return pred

        effective_predictor = _guarded_predictor
        effective_l1_prediction = l1_prediction
    else:
        effective_predictor = None
        effective_l1_prediction = l1_prediction

    def _run_shadow() -> Any:
        return run_shadow_comparison(
            node_id=node_id,
            l2_result=l2_copy,
            predictor=effective_predictor,
            l1_prediction=effective_l1_prediction,
            state=state_copy,
            questions=questions_copy,
            ground_truth=ground_truth,
            abstain_threshold=abstain_threshold,
            env=env_copy,
            logger=logger,
            detector=detector,
            nodes_path=nodes_path,
            flags_override=flags_copy,
        )

    if background:
        handle = ShadowDispatchHandle()

        def _monitor() -> None:
            outcome = _execute_shadow_with_timeout(
                run_fn=_run_shadow,
                timeout_seconds=timeout_val,
                cancelled=cancelled,
            )
            handle._complete(outcome)

        monitor = threading.Thread(
            target=_monitor,
            name="kevh-shadow-monitor",
            daemon=True,
        )
        monitor.start()
        return {
            "ok": True,
            "allowed": True,
            "gate_allowed": True,
            "dispatched": True,
            "background": True,
            "timed_out": False,
            "elapsed_seconds": round(max(0.0, time.monotonic() - t_start), 6),
            "gate": gate,
            "l2_result": l2_result,
            "report": None,
            "handle": handle,
            "shadow_error": None,
            "shadow_only": True,
            "enables_l1_traffic": False,
            "decision_applied": False,
            "finding_c_permitted": False,
            "errors": [],
        }

    # Synchronous time-bounded mode (background=False)
    outcome = _execute_shadow_with_timeout(
        run_fn=_run_shadow,
        timeout_seconds=timeout_val,
        cancelled=cancelled,
    )
    handle = ShadowDispatchHandle(initial_result=outcome)
    return {
        "ok": bool(outcome["ok"]),
        "allowed": True,
        "gate_allowed": True,
        "dispatched": bool(outcome["ok"]),
        "background": False,
        "timed_out": bool(outcome["timed_out"]),
        "elapsed_seconds": float(outcome["elapsed_seconds"]),
        "gate": gate,
        "l2_result": l2_result,
        "report": outcome["report"],
        "handle": handle,
        "shadow_error": outcome["shadow_error"],
        "shadow_only": bool(outcome["shadow_only"]),
        "enables_l1_traffic": bool(outcome["enables_l1_traffic"]),
        "decision_applied": bool(outcome["decision_applied"]),
        "finding_c_permitted": bool(outcome["finding_c_permitted"]),
        "errors": list(outcome["errors"]),
    }


def check(
    doc_path: Path | str | None = None,
    *,
    repo_root: Path | str | None = None,
    benchmark_path: Path | str | None = None,
    review_pr_path: Path | str | None = None,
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

    # 7. For the official docs/gas-review-pr-kev-spec.md, run full wiring gate
    #    (benchmark GO verdict + review-pr.md Shadow Mode section) & verify exact anchors
    shadow_section_checked = False
    wiring_gate_checked = False
    wiring_gate_ok: bool | None = None
    default_doc = (base_root / DEFAULT_DOC_REL).resolve()
    if target_doc == default_doc:
        shadow_section_checked = True
        wiring_gate_checked = True
        gate_result = verify_wiring_gate(
            benchmark_path=benchmark_path,
            review_pr_path=review_pr_path,
            repo_root=base_root,
            check_shadow_section=True,
        )
        wiring_gate_ok = bool(gate_result["ok"])
        errors.extend(gate_result["errors"])
        shadow_result = gate_result.get("shadow_section") or {}
        s_start = shadow_result.get("section_start_line")
        s_end = shadow_result.get("section_end_line")
        if s_start is not None and s_end is not None:
            review_pr_spans = {
                (ref.start_line, ref.end_line)
                for ref in refs
                if ref.alias == "ai-harness" and ref.rel_path == "skills/review-pr.md"
            }
            if (s_start, s_end) not in review_pr_spans:
                errors.append(
                    f"Official spec missing exact Shadow Mode anchor "
                    f"@ai-harness/skills/review-pr.md:{s_start}-{s_end}."
                )
            if (29, 194) not in review_pr_spans:
                errors.append(
                    "Official spec missing original review-pr anchor "
                    "@ai-harness/skills/review-pr.md:29-194."
                )

    return {
        "ok": len(errors) == 0,
        "spec": SPEC_NAME,
        "doc_path": str(target_doc),
        "refs_checked": len(refs),
        "nodes_checked": len(node_ids),
        "rules_checked": rules_checked,
        "shadow_section_checked": shadow_section_checked,
        "wiring_gate_checked": wiring_gate_checked,
        "wiring_gate_ok": wiring_gate_ok,
        "errors": errors,
    }
