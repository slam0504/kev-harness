"""CSV audit sheet formatter with strict redline and secret-scan guards."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path
import re
from typing import Any, Iterator, Mapping, Sequence

from kevh import redline, secrets
from kevh.audit.sampler import classify_stratum
from kevh.dataset import schema

AUDIT_SHEET_COLUMNS: tuple[str, ...] = (
    "sample_id",
    "node_id",
    "primitive",
    "stratum",
    "case_kind",
    "rule_id",
    "source_ref",
    "status",
    "conflict_note",
    "state_summary",
    "question_instructions",
    "options_summary",
    "auto_label",
    "reviewer_label",
    "reviewer_agreement",
    "reviewer_notes",
)

_WHITESPACE_RE = re.compile(r"\s+")

_CANONICAL_STATE_KEYS: tuple[str, ...] = (
    "node_task",
    "section_heading",
    "source_lines",
    "rag_query",
    "query_module",
    "chunk_module",
    "code_module",
    "target_module",
    "function_or_block",
    "target_bdd_scenario",
    "precheck_note",
    "finding_proposal",
    "issue_summary",
    "blocking_assessment",
    "l0_search_audit",
    "escalation_scope_note",
    "source_excerpt",
)


class AuditSecurityError(ValueError):
    """Raised when an audit sheet cell or CSV fails secret/path/URL scanning."""


def _collapse_ws(text: Any) -> str:
    return _WHITESPACE_RE.sub(" ", str(text or "")).strip()


def _normalize_state_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _normalize_state_value(value[k]) for k in sorted(value.keys(), key=str)}
    if isinstance(value, list):
        return [_normalize_state_value(item) for item in value]
    return value


def _iter_strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for k, v in value.items():
            yield str(k)
            yield from _iter_strings(v)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _iter_strings(item)


def format_state_summary(
    state: Mapping[str, Any],
    *,
    max_excerpt_chars: int | None = None,
) -> str:
    """Serialize all sample state keys/values deterministically for human reviewers."""
    ordered: dict[str, Any] = {}
    canonical_set = set(_CANONICAL_STATE_KEYS)

    for key in _CANONICAL_STATE_KEYS:
        if key in state:
            val = state[key]
            if (
                key == "source_excerpt"
                and max_excerpt_chars is not None
                and isinstance(val, str)
                and len(val) > max_excerpt_chars
            ):
                val = val[: max(0, max_excerpt_chars - 3)].rstrip() + "..."
            ordered[key] = _normalize_state_value(val)

    for key in sorted((k for k in state.keys() if k not in canonical_set), key=str):
        ordered[str(key)] = _normalize_state_value(state[key])

    return json.dumps(ordered, ensure_ascii=False, separators=(", ", ": "))


def format_options_summary(question: Mapping[str, Any]) -> str:
    """Format valid answer options and criteria for human reviewers."""
    criteria = question.get("criteria")
    if isinstance(criteria, Mapping) and criteria:
        return " | ".join(f"{k}: {_collapse_ws(v)}" for k, v in criteria.items())
    if isinstance(criteria, list) and criteria:
        return " | ".join(_collapse_ws(item) for item in criteria)
    return " | ".join(schema.question_valid_labels(question))


def _scan_text_fail_loud(
    text: str,
    *,
    patterns: Sequence[secrets.SecretPattern],
    location: str,
) -> None:
    findings = secrets.scan_text(
        text,
        patterns=patterns,
        file_path=location,
        allowed_url_prefixes=(),
    )
    if findings:
        summary = ", ".join(f"{f['rule_id']}@{f['line']}({f['redacted']})" for f in findings[:5])
        raise AuditSecurityError(f"Secret/policy violation in {location}: {summary}")


def build_audit_rows(
    records: Sequence[Mapping[str, Any]],
    *,
    nodes_path: Path | str | None = None,
    patterns_path: Path | str | None = None,
) -> list[dict[str, str]]:
    """Convert sampled L1 records into sanitized CSV row dicts with empty reviewer columns."""
    patterns = secrets.load_patterns(patterns_path)
    rows: list[dict[str, str]] = []

    for rec in records:
        node_id = str(rec.get("node_id", ""))
        redline.assert_l1(node_id, path=nodes_path)

        sample_id = str(rec.get("sample_id", "")).strip()
        if not sample_id:
            raise ValueError("Sample record missing sample_id.")

        questions = rec.get("questions")
        if not isinstance(questions, Mapping) or not isinstance(questions.get("q"), Mapping):
            raise ValueError(f"Sample {sample_id!r} missing questions['q'].")
        q = questions["q"]

        state = rec.get("state")
        if not isinstance(state, Mapping):
            raise ValueError(f"Sample {sample_id!r} missing state mapping.")
        for idx, raw_text in enumerate(_iter_strings(state)):
            _scan_text_fail_loud(
                raw_text,
                patterns=patterns,
                location=f"{sample_id}.state[{idx}]",
            )

        stratum = str(rec.get("stratum") or classify_stratum(rec))
        row: dict[str, str] = {
            "sample_id": sample_id,
            "node_id": node_id,
            "primitive": str(rec.get("primitive", "")),
            "stratum": stratum,
            "case_kind": str(rec.get("case_kind", "")),
            "rule_id": str(rec.get("rule_id", "")),
            "source_ref": str(rec.get("source_ref", "")),
            "status": str(rec.get("status", "")),
            "conflict_note": str(rec.get("conflict_note", "")),
            "state_summary": format_state_summary(state),
            "question_instructions": _collapse_ws(q.get("instructions", "")),
            "options_summary": format_options_summary(q),
            "auto_label": str(rec.get("label", "")),
            "reviewer_label": "",
            "reviewer_agreement": "",
            "reviewer_notes": "",
        }
        for col, val in row.items():
            _scan_text_fail_loud(val, patterns=patterns, location=f"{sample_id}.{col}")
        rows.append(row)

    return rows


def write_audit_sheet_csv(
    records: Sequence[Mapping[str, Any]],
    output_path: Path | str,
    *,
    nodes_path: Path | str | None = None,
    patterns_path: Path | str | None = None,
) -> Path:
    """Render audit rows to CSV, verify zero secret findings, and write to disk."""
    patterns = secrets.load_patterns(patterns_path)
    rows = build_audit_rows(records, nodes_path=nodes_path, patterns_path=patterns_path)

    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=AUDIT_SHEET_COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    csv_text = buf.getvalue()

    out = Path(output_path)
    _scan_text_fail_loud(csv_text, patterns=patterns, location=out.name)

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(csv_text, encoding="utf-8")
    return out
