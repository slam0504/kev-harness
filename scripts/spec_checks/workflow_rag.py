"""Specification checker for docs/workflow-rag-integration-spec.md (Python 3.9+ stdlib)."""

from __future__ import annotations

from pathlib import Path
import ast
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from typing import Any, Mapping, Sequence

from kevh import overlay, registry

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

_PUBLIC_ALIASES: tuple[str, ...] = (
    "workflow",
    "rag-harness",
)

_PRIVATE_ONLY_ALIASES: frozenset[str] = frozenset(
    {
        "spike06",
        "ai-harness",
        "private-modules",
    }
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

_PUBLIC_NODE_TIERS: dict[str, str] = {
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
}

_PRIVATE_NODE_TIERS: dict[str, str] = {
    "AH-01": "L0",
    "AH-05": "L1",
    "AH-10": "L2",
}

_REQUIRED_NODE_TIERS: dict[str, str] = {**_PUBLIC_NODE_TIERS, **_PRIVATE_NODE_TIERS}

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

_TW_ADAPTER_ALIAS = "rag-harness"
_TW_ADAPTER_REL = "setup/rag-lib/teamwork/tw_adapter.py"
_EXPECTED_TW_ROLES: tuple[str, ...] = (
    "explorer",
    "planner",
    "builder",
    "auditor",
    "sentinel",
)
_EXPECTED_PAYLOAD_KEY_TYPES: dict[str, str] = {
    "query": "object",
    "result": "string",
    "index": "object",
    "hits": "array",
    "constraints": "array",
    "excluded": "array",
    "warnings": "array",
    "checked": "array",
    "failures": "array",
    "citations": "array",
    "profile": "string",
    "violations": "array",
    "violation_codes": "array",
}
_EXPECTED_PAYLOAD_ARRAY_ITEM_TYPES: dict[str, str] = {
    "hits": "object",
    "constraints": "object",
    "excluded": "object",
    "warnings": "object",
    "checked": "object",
    "failures": "object",
    "citations": "string",
    "violations": "object",
    "violation_codes": "string",
}
_FENCE_OPEN_CLOSE_RE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")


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
        ov_target = overlay.overlay_path(rel_str, repo_root=repo_root)
        if ov_target is not None and ov_target.is_file():
            target = ov_target
        else:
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


def _iter_non_nested_nodes(node: ast.AST) -> list[ast.AST]:
    """Return AST nodes within the current scope without descending into nested defs/classes."""
    nodes: list[ast.AST] = []
    stack: list[ast.AST] = [node]
    while stack:
        cur = stack.pop()
        nodes.append(cur)
        for child in ast.iter_child_nodes(cur):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            stack.append(child)
    return nodes


def _mentions_name(node: ast.AST, var_name: str) -> bool:
    """Return True if var_name appears in node within the current scope."""
    return any(
        isinstance(sub, ast.Name) and sub.id == var_name
        for sub in _iter_non_nested_nodes(node)
    )


def _extract_dict_literal_keys(
    dict_node: ast.Dict,
    *,
    role_name: str,
    tw_adapter_path: Path,
    lineno: int,
) -> list[str]:
    """Extract string literal keys from an ast.Dict, rejecting unpacking or dynamic keys."""
    keys: list[str] = []
    for key_node in dict_node.keys:
        if not (isinstance(key_node, ast.Constant) and isinstance(key_node.value, str)):
            raise ValueError(
                f"Non-literal dict key in _emit_role_result({role_name!r}) at "
                f"{tw_adapter_path}:{lineno}"
            )
        keys.append(key_node.value)
    return keys


def _extract_str_subscript_target(
    target: ast.expr,
    var_name: str,
) -> str | None:
    """Return string key if target is `<var_name>[<str_const>]`, else None."""
    if not isinstance(target, ast.Subscript):
        return None
    if not (isinstance(target.value, ast.Name) and target.value.id == var_name):
        return None
    if isinstance(target.slice, ast.Constant) and isinstance(target.slice.value, str):
        return target.slice.value
    return None


def _validate_conditional_var_mutations(
    stmts: Sequence[ast.stmt],
    var_name: str,
    *,
    role_name: str,
    tw_adapter_path: Path,
) -> list[str]:
    """Validate conditional statements touching var_name allow only literal optional-key sets."""
    optional_keys: list[str] = []
    for sub_stmt in stmts:
        if isinstance(sub_stmt, ast.If):
            if _mentions_name(sub_stmt.test, var_name):
                raise ValueError(
                    f"Unsupported conditional test referencing {var_name!r} for role "
                    f"{role_name!r} at {tw_adapter_path}:{sub_stmt.lineno}"
                )
            optional_keys.extend(
                _validate_conditional_var_mutations(
                    sub_stmt.body,
                    var_name,
                    role_name=role_name,
                    tw_adapter_path=tw_adapter_path,
                )
            )
            optional_keys.extend(
                _validate_conditional_var_mutations(
                    sub_stmt.orelse,
                    var_name,
                    role_name=role_name,
                    tw_adapter_path=tw_adapter_path,
                )
            )
            continue

        if not _mentions_name(sub_stmt, var_name):
            continue

        if isinstance(sub_stmt, ast.Assign) and len(sub_stmt.targets) == 1:
            opt_key = _extract_str_subscript_target(sub_stmt.targets[0], var_name)
            if opt_key is not None and not _mentions_name(sub_stmt.value, var_name):
                optional_keys.append(opt_key)
                continue

        raise ValueError(
            f"Unsupported conditional mutation of {var_name!r} for role {role_name!r} "
            f"at {tw_adapter_path}:{sub_stmt.lineno}"
        )
    return optional_keys


def _collect_scope_emit_calls(
    stmts: Sequence[ast.stmt],
) -> list[tuple[ast.stmt, ast.Call]]:
    """Find (top_stmt, call_node) for _emit_role_result() calls in the current scope."""
    found: list[tuple[ast.stmt, ast.Call]] = []
    for top_stmt in stmts:
        if isinstance(top_stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        calls: list[ast.Call] = []
        for node in _iter_non_nested_nodes(top_stmt):
            if not isinstance(node, ast.Call):
                continue
            is_emit_call = (
                isinstance(node.func, ast.Name) and node.func.id == "_emit_role_result"
            ) or (
                isinstance(node.func, ast.Attribute) and node.func.attr == "_emit_role_result"
            )
            if is_emit_call:
                calls.append(node)
        calls.sort(key=lambda c: (c.lineno, c.col_offset))
        for call_node in calls:
            found.append((top_stmt, call_node))
    return found


def _resolve_local_payload_keys(
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef,
    emit_stmt: ast.stmt,
    emit_call: ast.Call,
    var_name: str,
    *,
    role_name: str,
    tw_adapter_path: Path,
) -> tuple[list[str], list[str]]:
    """Resolve base and conditional optional dict keys for a single-init local variable."""
    param_names = {
        arg.arg
        for arg in (
            *getattr(fn_node.args, "posonlyargs", ()),
            *fn_node.args.args,
            *fn_node.args.kwonlyargs,
        )
    }
    if fn_node.args.vararg is not None:
        param_names.add(fn_node.args.vararg.arg)
    if fn_node.args.kwarg is not None:
        param_names.add(fn_node.args.kwarg.arg)
    if var_name in param_names:
        raise ValueError(
            f"Function parameter {var_name!r} cannot be resolved statically for role "
            f"{role_name!r} at {tw_adapter_path}:{emit_call.lineno}"
        )

    try:
        emit_idx = fn_node.body.index(emit_stmt)
    except ValueError as exc:
        raise ValueError(
            f"Emit statement for role {role_name!r} is not in function body at "
            f"{tw_adapter_path}:{emit_call.lineno}"
        ) from exc

    if not (isinstance(emit_stmt, ast.Expr) and emit_stmt.value is emit_call):
        raise ValueError(
            f"Unsupported nested _emit_role_result({role_name!r}) with variable payload "
            f"{var_name!r} at {tw_adapter_path}:{emit_call.lineno}"
        )

    other_mentions = sum(
        1
        for node in _iter_non_nested_nodes(emit_stmt)
        if isinstance(node, ast.Name) and node.id == var_name
    )
    if other_mentions != 1:
        raise ValueError(
            f"Ambiguous reference to {var_name!r} in _emit_role_result({role_name!r}) at "
            f"{tw_adapter_path}:{emit_call.lineno}"
        )

    base_keys: list[str] | None = None
    optional_keys: list[str] = []

    for stmt in fn_node.body[:emit_idx]:
        if isinstance(stmt, (ast.Global, ast.Nonlocal)) and var_name in stmt.names:
            raise ValueError(
                f"Non-local payload variable {var_name!r} for role {role_name!r} at "
                f"{tw_adapter_path}:{stmt.lineno}"
            )

        is_single_assign = (
            isinstance(stmt, ast.Assign)
            and len(stmt.targets) == 1
            and isinstance(stmt.targets[0], ast.Name)
            and stmt.targets[0].id == var_name
        )
        is_ann_assign = (
            isinstance(stmt, ast.AnnAssign)
            and isinstance(stmt.target, ast.Name)
            and stmt.target.id == var_name
        )
        if is_single_assign or is_ann_assign:
            if base_keys is not None:
                raise ValueError(
                    f"Multiple assignments to payload variable {var_name!r} for role "
                    f"{role_name!r} at {tw_adapter_path}:{stmt.lineno}"
                )
            rhs = stmt.value
            if not isinstance(rhs, ast.Dict) or _mentions_name(rhs, var_name):
                raise ValueError(
                    f"Non-dict initialization of payload variable {var_name!r} for role "
                    f"{role_name!r} at {tw_adapter_path}:{stmt.lineno}"
                )
            base_keys = _extract_dict_literal_keys(
                rhs,
                role_name=role_name,
                tw_adapter_path=tw_adapter_path,
                lineno=stmt.lineno,
            )
            continue

        if base_keys is None:
            if _mentions_name(stmt, var_name):
                raise ValueError(
                    f"Reference to uninitialized payload variable {var_name!r} for role "
                    f"{role_name!r} at {tw_adapter_path}:{stmt.lineno}"
                )
            continue

        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
            uncond_key = _extract_str_subscript_target(stmt.targets[0], var_name)
            if uncond_key is not None and not _mentions_name(stmt.value, var_name):
                base_keys.append(uncond_key)
                continue

        if isinstance(stmt, ast.If):
            if _mentions_name(stmt.test, var_name):
                raise ValueError(
                    f"Unsupported conditional test referencing {var_name!r} for role "
                    f"{role_name!r} at {tw_adapter_path}:{stmt.lineno}"
                )
            optional_keys.extend(
                _validate_conditional_var_mutations(
                    stmt.body,
                    var_name,
                    role_name=role_name,
                    tw_adapter_path=tw_adapter_path,
                )
            )
            optional_keys.extend(
                _validate_conditional_var_mutations(
                    stmt.orelse,
                    var_name,
                    role_name=role_name,
                    tw_adapter_path=tw_adapter_path,
                )
            )
            continue

        if _mentions_name(stmt, var_name):
            raise ValueError(
                f"Unsupported mutation or opaque use of payload variable {var_name!r} for "
                f"role {role_name!r} at {tw_adapter_path}:{stmt.lineno}"
            )

    if base_keys is None:
        raise ValueError(
            f"Unresolvable payload variable {var_name!r} for role {role_name!r} at "
            f"{tw_adapter_path}:{emit_call.lineno}"
        )

    return (base_keys, optional_keys)


def _extract_tw_adapter_role_payload_details(
    tw_adapter_path: Path,
) -> tuple[dict[str, tuple[str, ...]], dict[str, tuple[str, ...]]]:
    """Extract base and conditional optional payload keys per role via Python AST."""
    source = tw_adapter_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(tw_adapter_path))

    role_payloads: dict[str, tuple[str, ...]] = {}
    role_optional_payloads: dict[str, tuple[str, ...]] = {}

    scopes: list[tuple[ast.FunctionDef | ast.AsyncFunctionDef | None, Sequence[ast.stmt]]] = [
        (None, tree.body)
    ]
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            scopes.append((node, node.body))

    for fn_node, body in scopes:
        for emit_stmt, call_node in _collect_scope_emit_calls(body):
            kw_map = {kw.arg: kw.value for kw in call_node.keywords if kw.arg is not None}
            role_node = call_node.args[0] if len(call_node.args) >= 1 else kw_map.get("role")
            payload_node = (
                call_node.args[2] if len(call_node.args) >= 3 else kw_map.get("payload")
            )

            if not (isinstance(role_node, ast.Constant) and isinstance(role_node.value, str)):
                raise ValueError(
                    f"Non-literal role argument in _emit_role_result() at "
                    f"{tw_adapter_path}:{call_node.lineno}"
                )
            role_name = role_node.value
            if role_name in role_payloads:
                raise ValueError(
                    f"Duplicate _emit_role_result({role_name!r}) call at "
                    f"{tw_adapter_path}:{call_node.lineno}"
                )

            opt_keys: list[str] = []
            if isinstance(payload_node, ast.Dict):
                keys = _extract_dict_literal_keys(
                    payload_node,
                    role_name=role_name,
                    tw_adapter_path=tw_adapter_path,
                    lineno=call_node.lineno,
                )
            elif isinstance(payload_node, ast.Name) and fn_node is not None:
                keys, opt_keys = _resolve_local_payload_keys(
                    fn_node,
                    emit_stmt,
                    call_node,
                    payload_node.id,
                    role_name=role_name,
                    tw_adapter_path=tw_adapter_path,
                )
            else:
                raise ValueError(
                    f"Non-dict payload literal for role {role_name!r} at "
                    f"{tw_adapter_path}:{call_node.lineno}"
                )

            role_payloads[role_name] = tuple(dict.fromkeys(keys))
            role_optional_payloads[role_name] = tuple(dict.fromkeys(opt_keys))

    missing_roles = [r for r in _EXPECTED_TW_ROLES if r not in role_payloads]
    if missing_roles:
        raise ValueError(
            f"Missing _emit_role_result() call(s) in {tw_adapter_path}: {', '.join(missing_roles)}"
        )
    return (role_payloads, role_optional_payloads)


def _extract_tw_adapter_role_payloads(tw_adapter_path: Path) -> dict[str, tuple[str, ...]]:
    """Extract emitted payload keys per role from tw_adapter.py via Python AST."""
    role_payloads, _optional_payloads = _extract_tw_adapter_role_payload_details(tw_adapter_path)
    return role_payloads


def _extract_adapter_output_schemas(
    text: str,
) -> tuple[list[tuple[int, dict[str, Any]]], list[str]]:
    """Extract ```json fenced blocks defining Adapter Output Schema ('role' + 'payload')."""
    schemas: list[tuple[int, dict[str, Any]]] = []
    errors: list[str] = []

    in_fence = False
    fence_char = ""
    fence_len = 0
    fence_info = ""
    start_line = 0
    buf: list[str] = []

    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        fence_match = _FENCE_OPEN_CLOSE_RE.match(raw_line)
        if fence_match:
            marker = fence_match.group(1)
            rest = fence_match.group(2).strip()
            ch = marker[0]
            mlen = len(marker)
            if not in_fence:
                in_fence = True
                fence_char = ch
                fence_len = mlen
                fence_info = rest.split()[0].lower() if rest else ""
                start_line = line_no
                buf = []
                continue
            if ch == fence_char and mlen >= fence_len and not rest:
                in_fence = False
                if fence_info == "json":
                    block_text = "\n".join(buf)
                    try:
                        parsed = json.loads(block_text)
                    except json.JSONDecodeError as exc:
                        if '"payload"' in block_text and '"role"' in block_text:
                            errors.append(
                                f"Invalid JSON in Adapter Output Schema block at line {start_line}: {exc}"
                            )
                    else:
                        if isinstance(parsed, dict) and isinstance(
                            parsed.get("properties"), dict
                        ):
                            props = parsed["properties"]
                            if "payload" in props and "role" in props:
                                schemas.append((start_line, parsed))
                fence_char = ""
                fence_len = 0
                fence_info = ""
                buf = []
                continue
        if in_fence:
            buf.append(raw_line)

    return (schemas, errors)


def _validate_payload_prop_types(
    props: dict[str, Any],
    context_label: str,
) -> list[str]:
    """Validate known upstream payload property types and array item types."""
    errors: list[str] = []
    for key, prop_def in props.items():
        if key not in _EXPECTED_PAYLOAD_KEY_TYPES:
            continue
        expected_type = _EXPECTED_PAYLOAD_KEY_TYPES[key]
        actual_type = prop_def.get("type") if isinstance(prop_def, dict) else None
        if actual_type != expected_type:
            errors.append(
                f"{context_label} field {key!r} has type {actual_type!r}, expected {expected_type!r}."
            )
        if expected_type == "array":
            expected_item_type = _EXPECTED_PAYLOAD_ARRAY_ITEM_TYPES[key]
            items_def = prop_def.get("items") if isinstance(prop_def, dict) else None
            if not isinstance(items_def, dict):
                errors.append(
                    f"{context_label} array field {key!r} must define an 'items' object "
                    f"with type {expected_item_type!r}."
                )
            else:
                actual_item_type = items_def.get("type")
                if actual_item_type != expected_item_type:
                    errors.append(
                        f"{context_label} array field {key!r} items.type is {actual_item_type!r}, "
                        f"expected {expected_item_type!r}."
                    )
        if key == "result" and isinstance(prop_def, dict) and "enum" in prop_def:
            enum_vals = prop_def.get("enum")
            if not isinstance(enum_vals, list) or not {"HITS", "NO_HITS"}.issubset(
                set(enum_vals)
            ):
                errors.append(
                    f"{context_label} field 'result' enum {enum_vals!r} must include 'HITS' and 'NO_HITS'."
                )
    return errors


def _validate_single_adapter_schema(
    schema: dict[str, Any],
    role_payloads: dict[str, tuple[str, ...]],
) -> list[str]:
    """Validate one Adapter Output JSON Schema against tw_adapter.py role payloads."""
    errors: list[str] = []
    props = schema.get("properties")
    if not isinstance(props, dict):
        return ["Adapter Output Schema must define a 'properties' object."]

    role_schema = props.get("role")
    role_enum = role_schema.get("enum") if isinstance(role_schema, dict) else None
    if not isinstance(role_enum, list):
        errors.append("Adapter Output Schema properties.role must define an 'enum' list.")
    else:
        missing_enum_roles = [r for r in role_payloads if r not in role_enum]
        if missing_enum_roles:
            errors.append(
                "Adapter Output Schema properties.role.enum missing upstream role(s): "
                + ", ".join(missing_enum_roles)
            )

    payload_schema = props.get("payload")
    if not isinstance(payload_schema, dict):
        errors.append("Adapter Output Schema properties.payload must be an object schema.")
        return errors

    payload_props = payload_schema.get("properties")
    if not isinstance(payload_props, dict):
        errors.append("Adapter Output Schema properties.payload must define a 'properties' object.")
    else:
        if payload_schema.get("additionalProperties") is False:
            for role_name in _EXPECTED_TW_ROLES:
                upstream_keys = role_payloads.get(role_name, ())
                missing_keys = [k for k in upstream_keys if k not in payload_props]
                if missing_keys:
                    errors.append(
                        f"Adapter Output Schema properties.payload sets additionalProperties: false "
                        f"but omits upstream {role_name!r} field(s): {', '.join(missing_keys)}"
                    )
        errors.extend(
            _validate_payload_prop_types(payload_props, "Adapter Output Schema properties.payload")
        )

    if "allOf" not in schema:
        errors.append(
            "Adapter Output Schema must define top-level 'allOf' covering all upstream roles."
        )
        return errors

    all_of = schema.get("allOf")
    if not isinstance(all_of, list):
        errors.append("Adapter Output Schema 'allOf' must be a list.")
        return errors

    role_branches: dict[str, dict[str, Any]] = {}
    for idx, branch in enumerate(all_of):
        if not isinstance(branch, dict):
            continue
        if_obj = branch.get("if")
        if_props = if_obj.get("properties") if isinstance(if_obj, dict) else None
        if_role = if_props.get("role") if isinstance(if_props, dict) else None
        if not isinstance(if_role, dict) or "const" not in if_role:
            continue

        role_const = if_role.get("const")
        if not isinstance(role_const, str):
            errors.append(f"Adapter Output Schema allOf[{idx}] role.const must be a string.")
            continue
        if role_const not in role_payloads:
            errors.append(
                f"Adapter Output Schema allOf[{idx}] references unknown role {role_const!r}."
            )
            continue
        if role_const in role_branches:
            errors.append(
                f"Adapter Output Schema allOf has duplicate branch for role {role_const!r}."
            )
            continue
        role_branches[role_const] = branch

        then_obj = branch.get("then")
        then_props = then_obj.get("properties") if isinstance(then_obj, dict) else None
        then_payload = then_props.get("payload") if isinstance(then_props, dict) else None
        if not isinstance(then_payload, dict):
            errors.append(
                f"Adapter Output Schema allOf branch for role {role_const!r} must define "
                "then.properties.payload."
            )
            continue

        upstream_keys = role_payloads[role_const]
        upstream_set = set(upstream_keys)
        branch_props = then_payload.get("properties")
        if then_payload.get("additionalProperties") is False:
            if not isinstance(branch_props, dict):
                errors.append(
                    f"Adapter Output Schema allOf branch for role {role_const!r} sets "
                    "additionalProperties: false without properties."
                )
            else:
                missing_branch = [k for k in upstream_keys if k not in branch_props]
                if missing_branch:
                    errors.append(
                        f"Adapter Output Schema allOf branch for role {role_const!r} sets "
                        f"additionalProperties: false but omits upstream field(s): "
                        f"{', '.join(missing_branch)}"
                    )
                extra_branch = sorted(set(branch_props.keys()) - upstream_set)
                if extra_branch:
                    errors.append(
                        f"Adapter Output Schema allOf branch for role {role_const!r} defines "
                        f"non-upstream field(s) in properties: {', '.join(extra_branch)}"
                    )

        if isinstance(branch_props, dict):
            errors.extend(
                _validate_payload_prop_types(
                    branch_props,
                    f"Adapter Output Schema allOf[{role_const}]",
                )
            )

        branch_req = then_payload.get("required")
        if branch_req is None:
            errors.append(
                f"Adapter Output Schema allOf branch for role {role_const!r} "
                "must declare 'required' matching upstream field(s)."
            )
        elif not isinstance(branch_req, list) or not all(
            isinstance(x, str) for x in branch_req
        ):
            errors.append(
                f"Adapter Output Schema allOf branch for role {role_const!r} "
                "'required' must be a list of strings."
            )
        else:
            req_set = set(branch_req)
            missing_req = [k for k in upstream_keys if k not in req_set]
            if missing_req:
                errors.append(
                    f"Adapter Output Schema allOf branch for role {role_const!r} "
                    f"'required' omits upstream field(s): {', '.join(missing_req)}"
                )
            extra_req = sorted(req_set - upstream_set)
            if extra_req:
                errors.append(
                    f"Adapter Output Schema allOf branch for role {role_const!r} "
                    f"'required' includes non-upstream field(s): {', '.join(extra_req)}"
                )

    missing_allof_roles = [r for r in _EXPECTED_TW_ROLES if r not in role_branches]
    if missing_allof_roles:
        errors.append(
            "Adapter Output Schema allOf missing branch(es) for upstream role(s): "
            + ", ".join(missing_allof_roles)
        )

    return errors


def _check_adapter_payload_schema_compat(
    text: str,
    *,
    repo_root: Path,
) -> tuple[dict[str, list[str]], list[str]]:
    """Verify Adapter Output JSON Schema in spec matches tw_adapter.py AST role payloads."""
    errors: list[str] = []
    roles_summary: dict[str, list[str]] = {}

    try:
        tw_adapter_path = _common.resolve_alias_file(
            _TW_ADAPTER_ALIAS,
            _TW_ADAPTER_REL,
            repo_root=repo_root,
        )
    except (OSError, KeyError, ValueError) as exc:
        errors.append(f"Failed to resolve @{_TW_ADAPTER_ALIAS}/{_TW_ADAPTER_REL}: {exc}")
        return (roles_summary, errors)

    if tw_adapter_path is None:
        errors.append(
            f"Upstream adapter file @{_TW_ADAPTER_ALIAS}/{_TW_ADAPTER_REL} does not exist."
        )
        return (roles_summary, errors)

    try:
        role_payloads = _extract_tw_adapter_role_payloads(tw_adapter_path)
    except (OSError, SyntaxError, ValueError) as exc:
        errors.append(f"Failed to parse upstream role payloads from {tw_adapter_path.name}: {exc}")
        return (roles_summary, errors)

    roles_summary = {role: list(keys) for role, keys in role_payloads.items()}

    schemas, parse_errors = _extract_adapter_output_schemas(text)
    errors.extend(parse_errors)
    if not schemas:
        if not parse_errors:
            errors.append(
                "Missing Adapter Output JSON Schema fenced block "
                "(```json defining properties 'role' and 'payload')."
            )
        return (roles_summary, errors)

    for _start_line, schema in schemas:
        errors.extend(_validate_single_adapter_schema(schema, role_payloads))

    return (roles_summary, errors)


def _matches_json_type(value: Any, json_type: str) -> bool:
    """Return True if value matches the given JSON Schema primitive type name."""
    if json_type == "null":
        return value is None
    if json_type == "boolean":
        return isinstance(value, bool)
    if json_type == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if json_type == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if json_type == "string":
        return isinstance(value, str)
    if json_type == "array":
        return isinstance(value, list)
    if json_type == "object":
        return isinstance(value, dict)
    return False


def _json_equal(lhs: Any, rhs: Any) -> bool:
    """Compare JSON values while keeping bool distinct from int/float."""
    if isinstance(lhs, bool) != isinstance(rhs, bool):
        return False
    return bool(lhs == rhs)


def _validate_value_against_json_schema(
    value: Any,
    prop_schema: Mapping[str, Any],
    *,
    context: str,
) -> list[str]:
    """Validate a single JSON value against a subset of JSON Schema constraints."""
    errors: list[str] = []

    if "const" in prop_schema and not _json_equal(value, prop_schema["const"]):
        errors.append(
            f"{context} value {value!r} does not match const {prop_schema['const']!r}."
        )

    if "enum" in prop_schema:
        enum_vals = prop_schema["enum"]
        if not isinstance(enum_vals, list) or not any(
            _json_equal(value, candidate) for candidate in enum_vals
        ):
            errors.append(
                f"{context} value {value!r} is not in enum {enum_vals!r}."
            )

    expected_type = prop_schema.get("type")
    if expected_type is not None:
        allowed_types = (
            [expected_type]
            if isinstance(expected_type, str)
            else list(expected_type)
            if isinstance(expected_type, list)
            else []
        )
        if allowed_types and not any(_matches_json_type(value, t) for t in allowed_types):
            errors.append(
                f"{context} has type {type(value).__name__}, expected {expected_type!r}."
            )
            return errors

    if isinstance(value, list):
        items_schema = prop_schema.get("items")
        if isinstance(items_schema, Mapping):
            for idx, item in enumerate(value):
                errors.extend(
                    _validate_value_against_json_schema(
                        item,
                        items_schema,
                        context=f"{context}[{idx}]",
                    )
                )

    if isinstance(value, dict) and any(
        k in prop_schema for k in ("properties", "required", "additionalProperties")
    ):
        errors.extend(
            _validate_object_against_json_schema(value, prop_schema, context=context)
        )

    return errors


def _validate_object_against_json_schema(
    obj: Any,
    obj_schema: Mapping[str, Any],
    *,
    context: str,
) -> list[str]:
    """Validate a JSON object against required, properties, and additionalProperties."""
    if not isinstance(obj, dict):
        return [f"{context} must be an object, got {type(obj).__name__}."]

    errors: list[str] = []
    props = obj_schema.get("properties")
    prop_map = props if isinstance(props, Mapping) else {}

    required_keys = obj_schema.get("required")
    if isinstance(required_keys, list):
        for req_key in required_keys:
            if req_key not in obj:
                errors.append(f"{context} missing required field {req_key!r}.")

    if obj_schema.get("additionalProperties") is False:
        extra_keys = sorted(set(obj.keys()) - set(prop_map.keys()))
        if extra_keys:
            errors.append(
                f"{context} contains undeclared field(s) disallowed by "
                f"additionalProperties: {', '.join(extra_keys)}"
            )

    for key, val in obj.items():
        if key not in prop_map:
            continue
        key_schema = prop_map[key]
        if isinstance(key_schema, Mapping):
            errors.extend(
                _validate_value_against_json_schema(
                    val,
                    key_schema,
                    context=f"{context}.{key}",
                )
            )

    return errors


def validate_adapter_output_against_schema(
    output_obj: Any,
    schema: Mapping[str, Any],
) -> list[str]:
    """Validate one tw_adapter.py CLI output against the spec Adapter Output Schema."""
    if not isinstance(output_obj, dict):
        return [f"Adapter output must be a JSON object, got {type(output_obj).__name__}."]

    errors: list[str] = []
    expected_envelope = {"role", "ok", "payload"}
    missing_env = sorted(expected_envelope - set(output_obj.keys()))
    if missing_env:
        errors.append(
            f"Adapter output missing envelope field(s): {', '.join(missing_env)}"
        )
    extra_env = sorted(set(output_obj.keys()) - expected_envelope)
    if extra_env:
        errors.append(
            f"Adapter output contains unexpected envelope field(s): {', '.join(extra_env)}"
        )

    props = schema.get("properties")
    if not isinstance(props, Mapping):
        return errors + ["Adapter Output Schema missing 'properties' object."]

    role_val = output_obj.get("role")
    role_schema = props.get("role")
    if isinstance(role_schema, Mapping):
        errors.extend(
            _validate_value_against_json_schema(
                role_val,
                role_schema,
                context="adapter.role",
            )
        )
    if not isinstance(role_val, str):
        return errors

    ok_val = output_obj.get("ok")
    ok_schema = props.get("ok")
    if isinstance(ok_schema, Mapping):
        errors.extend(
            _validate_value_against_json_schema(
                ok_val,
                ok_schema,
                context="adapter.ok",
            )
        )

    payload_val = output_obj.get("payload")
    shared_payload_schema = props.get("payload")
    if not isinstance(shared_payload_schema, Mapping):
        errors.append("Adapter Output Schema missing 'properties.payload' object.")
    else:
        errors.extend(
            _validate_object_against_json_schema(
                payload_val,
                shared_payload_schema,
                context=f"adapter[{role_val}].shared_payload",
            )
        )

    all_of = schema.get("allOf")
    if not isinstance(all_of, list):
        errors.append("Adapter Output Schema missing 'allOf' list.")
        return errors

    matched_branch: Mapping[str, Any] | None = None
    for branch in all_of:
        if not isinstance(branch, Mapping):
            continue
        if_obj = branch.get("if")
        if_props = if_obj.get("properties") if isinstance(if_obj, Mapping) else None
        if_role = if_props.get("role") if isinstance(if_props, Mapping) else None
        if isinstance(if_role, Mapping) and if_role.get("const") == role_val:
            matched_branch = branch
            break

    if matched_branch is None:
        errors.append(
            f"Adapter Output Schema allOf has no branch for role {role_val!r}."
        )
        return errors

    then_obj = matched_branch.get("then")
    then_props = then_obj.get("properties") if isinstance(then_obj, Mapping) else None
    branch_payload_schema = (
        then_props.get("payload") if isinstance(then_props, Mapping) else None
    )
    if not isinstance(branch_payload_schema, Mapping):
        errors.append(
            f"Adapter Output Schema allOf[{role_val}] missing then.properties.payload."
        )
        return errors

    errors.extend(
        _validate_object_against_json_schema(
            payload_val,
            branch_payload_schema,
            context=f"adapter[{role_val}].payload",
        )
    )
    return errors


def validate_adapter_cli_outputs_contract(
    outputs: Sequence[Mapping[str, Any]] | Mapping[str, Mapping[str, Any]],
    schema: Mapping[str, Any],
) -> list[str]:
    """Validate a 5-role set of tw_adapter.py CLI outputs against the spec schema."""
    errors: list[str] = []
    by_role: dict[str, Mapping[str, Any]] = {}

    if isinstance(outputs, Mapping):
        for key_role, output_obj in outputs.items():
            if not isinstance(output_obj, Mapping):
                errors.append(
                    f"Output for role {key_role!r} must be an object, got {type(output_obj).__name__}."
                )
                continue
            actual_role = output_obj.get("role")
            if actual_role != key_role:
                errors.append(
                    f"Role key {key_role!r} does not match output role {actual_role!r}."
                )
            by_role[str(key_role)] = output_obj
            errors.extend(validate_adapter_output_against_schema(output_obj, schema))
    else:
        for idx, output_obj in enumerate(outputs):
            if not isinstance(output_obj, Mapping):
                errors.append(
                    f"Output[{idx}] must be an object, got {type(output_obj).__name__}."
                )
                continue
            role_val = output_obj.get("role")
            if isinstance(role_val, str):
                if role_val in by_role:
                    errors.append(f"Duplicate output for role {role_val!r}.")
                by_role[role_val] = output_obj
            errors.extend(validate_adapter_output_against_schema(output_obj, schema))

    missing_roles = [r for r in _EXPECTED_TW_ROLES if r not in by_role]
    if missing_roles:
        errors.append(
            "Missing adapter CLI output(s) for role(s): " + ", ".join(missing_roles)
        )

    return errors


def _build_isolated_tw_cli_workspace(
    work_dir: Path,
) -> tuple[Path, Path, Path, Path, Path, Path]:
    """Populate an isolated temporary corpus, report, and staged draft for 5-role CLI checks."""
    docs_dir = work_dir / "docs"
    corpus_docs = work_dir / "corpus" / "docs"
    staging_dir = work_dir / "staging"
    reports_dir = work_dir / "reports"
    home_dir = work_dir / "home"
    for directory in (docs_dir, corpus_docs, staging_dir, reports_dir, home_dir):
        directory.mkdir(parents=True, exist_ok=True)

    owner_src = docs_dir / "owner-rule.md"
    owner_text = (
        "# Isolated Owner Rule\n"
        "Rule 1: m6_contract_keyword approved active constraint.\n"
        "Rule 2: deterministic verification baseline.\n"
    )
    owner_src.write_text(owner_text, encoding="utf-8")
    owner_sha = hashlib.sha256(owner_text.encode("utf-8")).hexdigest()

    (corpus_docs / "starter-010.md").write_text(
        "---\n"
        'title: "M6 Approved Contract Rule"\n'
        'doc_id: "starter-010"\n'
        'document_type: "adr"\n'
        'status: "approved"\n'
        'owner: "maintainer"\n'
        "supersedes: []\n"
        "sources:\n"
        '  - id: "S01"\n'
        '    kind: "local_owner_doc"\n'
        '    ref: "owner-rule.md"\n'
        '    lines: "L1-L3"\n'
        f'    sha256: "{owner_sha}"\n'
        '    role: "baseline"\n'
        "---\n\n"
        "# starter-010\n\n"
        "Contains m6_contract_keyword for real explorer and planner retrieval.\n",
        encoding="utf-8",
    )

    (corpus_docs / "starter-020.md").write_text(
        "---\n"
        'title: "M6 Draft Excluded Rule"\n'
        'doc_id: "starter-020"\n'
        'document_type: "guide"\n'
        'status: "draft"\n'
        'owner: "maintainer"\n'
        "supersedes: []\n"
        "---\n\n"
        "# starter-020\n\n"
        "Contains m6_contract_keyword as draft so planner excludes it.\n",
        encoding="utf-8",
    )

    report_file = reports_dir / "audit_report.md"
    report_file.write_text(
        "# Audit Report\n\nVerified against [doc:starter-010] baseline.\n",
        encoding="utf-8",
    )

    staged_draft = staging_dir / "starter-099.md"
    staged_draft.write_text(
        "---\n"
        'title: "M6 Valid Staged Draft"\n'
        'doc_id: "starter-099"\n'
        'document_type: "guide"\n'
        "status: draft\n"
        'owner: "maintainer"\n'
        "sources:\n"
        "  - id: S01\n"
        "    kind: owner_statement\n"
        '    date: "2026-10-01"\n'
        '    summary: "Isolated M6 contract verification draft."\n'
        "supersedes: []\n"
        "---\n\n"
        "# starter-099\n\n"
        "Valid staged draft without deny pattern hits.\n",
        encoding="utf-8",
    )

    return (docs_dir, work_dir / "corpus", staging_dir, report_file, staged_draft, home_dir)


def _collect_real_tw_adapter_cli_outputs(
    tw_adapter_path: Path,
    *,
    repo_root: Path | None = None,
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Run real 5-role tw_adapter.py subcommands against an isolated temp index."""
    resolved_adapter = tw_adapter_path.resolve()
    if len(resolved_adapter.parents) < 3:
        return (
            {},
            [f"Invalid tw_adapter.py path layout (cannot locate rag-lib parent): {resolved_adapter.name}"],
        )
    rag_lib = resolved_adapter.parents[1]
    rag_cli = rag_lib / "rag.py"
    starter_profile = rag_lib / "profiles" / "starter.profile.json"
    missing_deps: list[str] = []
    if not rag_cli.is_file():
        missing_deps.append("Missing required tw_adapter CLI dependency: rag.py")
    if not starter_profile.is_file():
        missing_deps.append(
            "Missing required tw_adapter CLI dependency: profiles/starter.profile.json"
        )
    if missing_deps:
        return ({}, missing_deps)

    rag_root = rag_lib.parents[1] if len(rag_lib.parents) >= 2 else rag_lib.parent
    effective_root = (
        Path(repo_root).expanduser().resolve()
        if repo_root is not None
        else registry.find_repo_root()
    )
    scratch_root = effective_root / ".scratch"
    scratch_parent = scratch_root / "loop-hardening"
    scratch_parent.mkdir(parents=True, exist_ok=True)

    py_exe = sys.executable or "/usr/bin/python3"
    errors: list[str] = []
    outputs: dict[str, dict[str, Any]] = {}

    try:
        with tempfile.TemporaryDirectory(
            prefix="kevh-tw-cli-",
            dir=str(scratch_parent),
        ) as tmp_dir:
            work_dir = Path(tmp_dir)
            docs_dir, corpus_dir, staging_dir, report_file, staged_draft, home_dir = (
                _build_isolated_tw_cli_workspace(work_dir)
            )
            db_path = work_dir / "index.sqlite"

            iso_env = os.environ.copy()
            iso_env["HOME"] = str(home_dir)
            iso_env["PYTHONDONTWRITEBYTECODE"] = "1"

            idx_proc = subprocess.run(
                [
                    py_exe,
                    str(rag_cli),
                    "index",
                    "--db",
                    str(db_path),
                    "--corpus",
                    f"{starter_profile}:{corpus_dir}",
                ],
                cwd=str(rag_root),
                env=iso_env,
                capture_output=True,
                text=True,
                check=False,
            )
            if idx_proc.returncode != 0:
                errors.append(
                    f"Failed to build isolated tw_adapter test index (rc={idx_proc.returncode}): "
                    f"{idx_proc.stderr.strip()}"
                )
                return ({}, errors)

            role_cmds: dict[str, list[str]] = {
                "explorer": [
                    "explorer",
                    "--db",
                    str(db_path),
                    "--text",
                    "m6_contract_keyword",
                    "--docs-path",
                    str(docs_dir),
                ],
                "planner": [
                    "planner",
                    "--db",
                    str(db_path),
                    "--text",
                    "m6_contract_keyword",
                    "--docs-path",
                    str(docs_dir),
                ],
                "builder": [
                    "builder",
                    "--db",
                    str(db_path),
                    "--doc-id",
                    "starter-010",
                    "--docs-path",
                    str(docs_dir),
                ],
                "auditor": [
                    "auditor",
                    "--db",
                    str(db_path),
                    "--report",
                    str(report_file),
                    "--docs-path",
                    str(docs_dir),
                ],
                "sentinel": [
                    "sentinel",
                    "--profile",
                    str(starter_profile),
                    "--file",
                    str(staged_draft),
                    "--staging-dir",
                    str(staging_dir),
                    "--corpus-root",
                    str(corpus_dir),
                ],
            }

            for role_name, role_args in role_cmds.items():
                proc = subprocess.run(
                    [py_exe, str(resolved_adapter), *role_args],
                    cwd=str(rag_root),
                    env=iso_env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if proc.returncode != 0:
                    errors.append(
                        f"Real tw_adapter.py {role_name!r} CLI failed (rc={proc.returncode}): "
                        f"{proc.stderr.strip() or proc.stdout.strip()}"
                    )
                    continue
                try:
                    parsed = json.loads(proc.stdout)
                except json.JSONDecodeError as exc:
                    errors.append(
                        f"Real tw_adapter.py {role_name!r} CLI emitted invalid JSON: {exc}"
                    )
                    continue
                if not isinstance(parsed, dict):
                    errors.append(
                        f"Real tw_adapter.py {role_name!r} CLI output must be a JSON object."
                    )
                    continue
                outputs[role_name] = parsed
    finally:
        for dir_to_prune in (scratch_parent, scratch_root):
            try:
                if dir_to_prune.is_dir() and not any(dir_to_prune.iterdir()):
                    dir_to_prune.rmdir()
            except OSError:
                pass

    return (outputs, errors)


def _check_adapter_cli_outputs_compat(
    text: str,
    *,
    repo_root: Path,
    schema_errors: Sequence[str],
) -> tuple[list[str], list[str]]:
    """Run real 5-role tw_adapter.py CLI outputs and validate them against spec schema."""
    if schema_errors:
        return ([], [])

    try:
        tw_adapter_path = _common.resolve_alias_file(
            _TW_ADAPTER_ALIAS,
            _TW_ADAPTER_REL,
            repo_root=repo_root,
        )
    except (OSError, KeyError, ValueError) as exc:
        return (
            [],
            [
                f"Failed to resolve @{_TW_ADAPTER_ALIAS}/{_TW_ADAPTER_REL} "
                f"for 5-role CLI verification: {exc}"
            ],
        )

    if tw_adapter_path is None:
        return (
            [],
            [
                f"Upstream adapter file @{_TW_ADAPTER_ALIAS}/{_TW_ADAPTER_REL} "
                "does not exist for 5-role CLI verification."
            ],
        )

    schemas, parse_errors = _extract_adapter_output_schemas(text)
    if parse_errors:
        return ([], list(parse_errors))
    if not schemas:
        return (
            [],
            ["Missing Adapter Output JSON Schema fenced block for 5-role CLI verification."],
        )

    outputs_by_role, collect_errors = _collect_real_tw_adapter_cli_outputs(
        tw_adapter_path,
        repo_root=repo_root,
    )
    errors = list(collect_errors)
    checked_roles = [r for r in _EXPECTED_TW_ROLES if r in outputs_by_role]

    if not outputs_by_role:
        if not errors:
            errors.append(
                "Real 5-role tw_adapter.py CLI verification produced no role outputs."
            )
        return (checked_roles, errors)

    for _start_line, schema in schemas:
        errors.extend(validate_adapter_cli_outputs_contract(outputs_by_role, schema))

    missing_roles = [r for r in _EXPECTED_TW_ROLES if r not in outputs_by_role]
    if missing_roles and not any("Missing adapter CLI output(s)" in err for err in errors):
        errors.append(
            "Real 5-role tw_adapter.py CLI verification incomplete; missing role(s): "
            + ", ".join(missing_roles)
        )

    exp_payload = outputs_by_role.get("explorer", {}).get("payload")
    if isinstance(exp_payload, dict) and not exp_payload.get("hits"):
        errors.append("Real tw_adapter.py 'explorer' CLI output returned empty 'hits'.")

    plan_payload = outputs_by_role.get("planner", {}).get("payload")
    if isinstance(plan_payload, dict):
        if not plan_payload.get("constraints"):
            errors.append(
                "Real tw_adapter.py 'planner' CLI output returned empty 'constraints'."
            )
        if not plan_payload.get("excluded"):
            errors.append(
                "Real tw_adapter.py 'planner' CLI output returned empty 'excluded'."
            )

    return (checked_roles, errors)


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

    private_active = overlay.is_private_mode(base_root)

    # 3. @alias/path references
    refs = _common.extract_alias_refs(text)
    refs_to_validate = (
        refs
        if private_active
        else [ref for ref in refs if ref.alias not in _PRIVATE_ONLY_ALIASES]
    )
    required_aliases = _REQUIRED_ALIASES if private_active else _PUBLIC_ALIASES
    if not refs_to_validate:
        errors.append("Spec must contain at least one @alias/rel/path reference.")
    else:
        errors.extend(_common.validate_alias_refs(refs_to_validate, repo_root=base_root))
        seen_aliases = {ref.alias for ref in refs_to_validate}
        for req_alias in required_aliases:
            if req_alias not in seen_aliases:
                errors.append(
                    f"Missing required root alias reference @{req_alias}/... in spec."
                )
        workflow_paths = {ref.rel_path for ref in refs_to_validate if ref.alias == "workflow"}
        for gate_rel in _REQUIRED_WORKFLOW_L0_GATES:
            if gate_rel not in workflow_paths:
                errors.append(
                    f"Missing required merged L0 gate reference @workflow/{gate_rel} in spec."
                )

    # 4. Node ID registry and required node coverage
    node_ids = _common.extract_node_ids(text)
    check_node_ids = (
        node_ids
        if private_active
        else [nid for nid in node_ids if nid not in _PRIVATE_NODE_TIERS]
    )
    required_node_tiers = _REQUIRED_NODE_TIERS if private_active else _PUBLIC_NODE_TIERS
    if not check_node_ids:
        errors.append("Spec must reference registered node IDs (WF/AH/GAS-NN).")
    else:
        errors.extend(
            _common.validate_node_ids(
                check_node_ids, nodes_path=base_root / "config" / "nodes.json"
            )
        )
        errors.extend(
            _common.validate_node_tiers(
                required_node_tiers,
                nodes_path=base_root / "config" / "nodes.json",
            )
        )
        seen_nodes = set(check_node_ids)
        for req_node in sorted(required_node_tiers):
            if req_node not in seen_nodes:
                errors.append(f"Spec missing required node coverage: {req_node}")

    # 5. AH-05 5,427-line RAG JSON: strictly require on-disk raw evidence file in private mode;
    # in public mode (not is_private_mode), explicitly skip/degrade private AH-05/spike06 evidence.
    if private_active:
        raw_rag_json_evidence, raw_evidence_meta, ah05_errors = _verify_ah05_raw_evidence(
            text, refs, repo_root=base_root
        )
        errors.extend(ah05_errors)
    else:
        raw_rag_json_evidence = "SKIPPED_PUBLIC_MODE"
        raw_evidence_meta = {
            "path": None,
            "line_count": None,
            "sha256": None,
            "index_fingerprint": None,
        }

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

    # 7. AST-driven upstream tw_adapter.py role payload compatibility check
    adapter_roles_checked, adapter_compat_errors = _check_adapter_payload_schema_compat(
        text, repo_root=base_root
    )
    errors.extend(adapter_compat_errors)

    # 8. Real 5-role tw_adapter.py CLI output contract verification against spec schema
    adapter_cli_checked, adapter_cli_errors = _check_adapter_cli_outputs_compat(
        text, repo_root=base_root, schema_errors=adapter_compat_errors
    )
    errors.extend(adapter_cli_errors)

    return {
        "ok": len(errors) == 0,
        "spec": SPEC_NAME,
        "doc_path": str(target_doc),
        "private_mode": private_active,
        "refs_checked": len(refs_to_validate),
        "nodes_checked": len(check_node_ids),
        "adapter_roles_checked": adapter_roles_checked,
        "adapter_cli_checked": adapter_cli_checked,
        "raw_rag_json_evidence": raw_rag_json_evidence,
        "raw_rag_json_path": raw_evidence_meta["path"],
        "raw_rag_json_lines": raw_evidence_meta["line_count"],
        "raw_rag_json_sha256": raw_evidence_meta["sha256"],
        "raw_rag_json_index_fingerprint": raw_evidence_meta["index_fingerprint"],
        "errors": errors,
    }
