"""L2 baseline prompt templates and strict JSON output parser."""

from __future__ import annotations

from dataclasses import dataclass
import json
import re
from typing import Any, Mapping, Sequence

from kevh.dataset.schema import question_valid_labels, sanitize_text

_OPEN_FENCE_RE = re.compile(r"(`{3,})(?:json)?\s*", re.IGNORECASE)
_PROSE_BRACKET_TAG_RE = re.compile(
    r"\[(?!(?:true|false|null)\])[A-Za-z][A-Za-z0-9_ .-]{0,31}\]"
)
_ALLOWED_RESPONSE_KEYS = frozenset({"answer", "reason"})


class _DuplicateKeyError(ValueError):
    """Raised when a JSON object contains duplicate keys."""


def _reject_duplicate_keys_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateKeyError(f"Duplicate JSON key: {key!r}")
        result[key] = value
    return result

_REVIEW_PR_L2_SYSTEM_PREAMBLE = (
    "You are an L2 deep-reasoning evaluator aligned with `review-pr` rules.\n"
    "Rules:\n"
    "1. Contract-first: judge strictly from the provided state, node instructions, and criteria.\n"
    "2. Draft lock: all rulings remain status=draft ('可能衝突，待核准'); NEVER output Finding C "
    "or treat draft rulings as approved.\n"
    "3. Conservative risk boundary: escalate when high-risk ambiguity or redline/lock tension exists.\n"
    "4. Score separation: for `score` nodes, `answer` is the discrete relevance level index "
    "(e.g. '0'..'3'), NOT confidence.\n"
    "5. Output ONLY one strict JSON object with exactly two keys: "
    '{"answer": "<one valid label>", "reason": "<brief rationale <= 120 chars>"}.\n'
    "Do NOT wrap the JSON in markdown fences or add surrounding prose."
)


@dataclass(frozen=True)
class ParsedL2Response:
    """Structured parse outcome for a single L2 CLI response."""

    ok: bool
    answer: str | None
    reason: str
    error: str | None = None


def build_l2_prompt(sample: Mapping[str, Any]) -> str:
    """Build a self-contained L2 evaluation prompt without leaking ground-truth label."""
    node_id = str(sample["node_id"])
    primitive = str(sample["primitive"])
    sample_id = str(sample["sample_id"])
    questions = sample.get("questions")
    if not isinstance(questions, Mapping) or not isinstance(questions.get("q"), Mapping):
        raise ValueError(f"Sample {sample_id!r} missing questions['q'] mapping.")
    question = questions["q"]
    valid_labels = question_valid_labels(question)
    if not valid_labels:
        raise ValueError(f"Sample {sample_id!r} has empty valid labels for primitive {primitive!r}.")

    instructions = str(question.get("instructions", "")).strip()
    criteria = question.get("criteria")
    state = sample.get("state", {})

    if primitive == "choice":
        primitive_spec = f'Choose exactly one string key from {json.dumps(valid_labels, ensure_ascii=False)}.'
    elif primitive == "noul":
        primitive_spec = 'Choose exactly "true" or "false".'
    elif primitive == "score":
        primitive_spec = f'Choose exactly one score level string from {json.dumps(valid_labels, ensure_ascii=False)}.'
    else:
        raise ValueError(f"Unsupported primitive {primitive!r} in sample {sample_id!r}.")

    parts = [
        _REVIEW_PR_L2_SYSTEM_PREAMBLE,
        "",
        f"Sample ID: {sample_id}",
        f"Node ID: {node_id}",
        f"Primitive: {primitive}",
        f"Valid Answers: {json.dumps(valid_labels, ensure_ascii=False)}",
        f"Answer Requirement: {primitive_spec}",
        "",
        "Instructions:",
        instructions,
        "",
        "Criteria:",
        json.dumps(criteria, ensure_ascii=False, indent=2, sort_keys=True),
        "",
        "State:",
        json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True),
        "",
        'Respond ONLY with strict JSON: {"answer": "...", "reason": "..."}',
    ]
    return "\n".join(parts)


def _extract_strict_json_object(raw_text: str) -> tuple[dict[str, Any] | None, str | None]:
    stripped = raw_text.strip()
    if not stripped:
        return None, "invalid_json"

    decoder = json.JSONDecoder(object_pairs_hook=_reject_duplicate_keys_hook)
    objects: list[dict[str, Any]] = []
    idx = 0
    length = len(stripped)

    while idx < length:
        if stripped.startswith("```", idx):
            m_open = _OPEN_FENCE_RE.match(stripped, idx)
            if m_open is None:
                return None, "invalid_json"
            fence_ticks = m_open.group(1)
            cur = m_open.end()
            if cur >= length or stripped[cur] != "{":
                return None, "invalid_json"
            try:
                obj, end_idx = decoder.raw_decode(stripped, cur)
            except _DuplicateKeyError:
                return None, "duplicate_json_key"
            except json.JSONDecodeError:
                return None, "invalid_json"
            if not isinstance(obj, dict):
                return None, "invalid_json"

            ws_end = end_idx
            while ws_end < length and stripped[ws_end].isspace():
                ws_end += 1

            if ws_end < length and stripped[ws_end] == "{":
                try:
                    second_obj, _ = decoder.raw_decode(stripped, ws_end)
                except _DuplicateKeyError:
                    return None, "duplicate_json_key"
                except json.JSONDecodeError:
                    return None, "invalid_json"
                if isinstance(second_obj, dict):
                    return None, "ambiguous_multiple_json"
                return None, "invalid_json"

            if not stripped.startswith(fence_ticks, ws_end):
                return None, "invalid_json"
            close_end = ws_end + len(fence_ticks)
            if (
                close_end < length
                and not stripped[close_end].isspace()
                and stripped[close_end] not in "{["
            ):
                return None, "invalid_json"

            objects.append(obj)
            if len(objects) > 1:
                return None, "ambiguous_multiple_json"
            idx = close_end
            continue

        ch = stripped[idx]
        if ch == "[":
            try:
                decoder.raw_decode(stripped, idx)
            except _DuplicateKeyError:
                return None, "duplicate_json_key"
            except json.JSONDecodeError:
                m_tag = _PROSE_BRACKET_TAG_RE.match(stripped, idx)
                if m_tag is not None:
                    idx = m_tag.end()
                    continue
                return None, "invalid_json"
            return None, "invalid_json"

        if ch in ("}", "]"):
            return None, "invalid_json"

        if ch == "{":
            try:
                obj, end_idx = decoder.raw_decode(stripped, idx)
            except _DuplicateKeyError:
                return None, "duplicate_json_key"
            except json.JSONDecodeError:
                return None, "invalid_json"
            if not isinstance(obj, dict):
                return None, "invalid_json"
            objects.append(obj)
            if len(objects) > 1:
                return None, "ambiguous_multiple_json"
            idx = end_idx
            continue

        idx += 1

    if not objects:
        return None, "invalid_json"
    return objects[0], None


def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    payload, error = _extract_strict_json_object(raw_text)
    return payload if error is None else None


def _normalize_answer(
    raw_answer: Any,
    *,
    primitive: str,
    valid_labels: Sequence[str],
) -> str | None:
    valid_set = set(valid_labels)
    if primitive == "noul":
        if isinstance(raw_answer, bool):
            norm = "true" if raw_answer else "false"
        elif isinstance(raw_answer, str):
            norm = raw_answer.strip().lower()
        else:
            return None
        return norm if norm in valid_set else None

    if primitive == "score":
        if isinstance(raw_answer, bool):
            return None
        if isinstance(raw_answer, int):
            norm = str(raw_answer)
        elif isinstance(raw_answer, str):
            norm = raw_answer.strip()
        else:
            return None
        return norm if norm in valid_set else None

    if primitive == "choice":
        if not isinstance(raw_answer, str):
            return None
        norm = raw_answer.strip()
        if norm in valid_set:
            return norm
        ci_matches = [lbl for lbl in valid_labels if lbl.lower() == norm.lower()]
        if len(ci_matches) == 1:
            return ci_matches[0]
        return None

    return None


def parse_l2_response(
    raw_text: str,
    *,
    primitive: str,
    valid_labels: Sequence[str],
) -> ParsedL2Response:
    """Parse strict JSON L2 output without ever substituting ground-truth labels."""
    if not isinstance(raw_text, str) or not raw_text.strip():
        return ParsedL2Response(ok=False, answer=None, reason="", error="empty_response")

    payload, extract_error = _extract_strict_json_object(raw_text)
    if payload is None:
        return ParsedL2Response(
            ok=False,
            answer=None,
            reason="",
            error=extract_error or "invalid_json",
        )

    if "answer" not in payload:
        return ParsedL2Response(ok=False, answer=None, reason="", error="missing_answer")

    if set(payload.keys()) - _ALLOWED_RESPONSE_KEYS:
        return ParsedL2Response(ok=False, answer=None, reason="", error="unexpected_json_keys")

    if "reason" not in payload:
        clean_reason = ""
    else:
        raw_reason = payload["reason"]
        if not isinstance(raw_reason, str):
            return ParsedL2Response(ok=False, answer=None, reason="", error="invalid_reason_type")
        clean_reason = sanitize_text(raw_reason.strip())[:240]

    normalized = _normalize_answer(
        payload.get("answer"),
        primitive=primitive,
        valid_labels=valid_labels,
    )

    if normalized is None:
        return ParsedL2Response(
            ok=False,
            answer=None,
            reason=clean_reason,
            error=f"invalid_answer_for_{primitive}",
        )

    return ParsedL2Response(
        ok=True,
        answer=normalized,
        reason=clean_reason,
        error=None,
    )
