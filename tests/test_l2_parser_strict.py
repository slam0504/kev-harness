"""Strict L2 JSON parser tests covering ambiguity rejection and compatibility."""

from __future__ import annotations

import json
import pytest

from kevh.l2 import parse_l2_response


@pytest.mark.parametrize(
    "raw_text,expected_error",
    [
        (
            '{"answer": "false", "reason": "a"}\n{"answer": "true", "reason": "b"}',
            "ambiguous_multiple_json",
        ),
        (
            '{"answer": "false", "reason": "a"}{"answer": "true", "reason": "b"}',
            "ambiguous_multiple_json",
        ),
        (
            '```json\n{"answer": "false", "reason": "a"}\n```\n```json\n{"answer": "true", "reason": "b"}\n```',
            "ambiguous_multiple_json",
        ),
        (
            '{"answer": "false", "reason": "outside"}\n```json\n{"answer": "true", "reason": "inside"}\n```',
            "ambiguous_multiple_json",
        ),
        (
            '{"answer": "false", "answer": "true", "reason": "dup"}',
            "duplicate_json_key",
        ),
        (
            '{"answer": "true", "reason": "first", "reason": "second"}',
            "duplicate_json_key",
        ),
        (
            '{"answer": "true", "reason": "ok", "meta": {"x": 1, "x": 2}}',
            "duplicate_json_key",
        ),
        (
            '{"answer": "true", "reason": "ok", "extra": 1}',
            "unexpected_json_keys",
        ),
        (
            '{"answer": "true", "reason": {"nested": "bad"}}',
            "invalid_reason_type",
        ),
        (
            '{"answer": "true", "reason": ["not", "a", "string"]}',
            "invalid_reason_type",
        ),
        (
            '{"answer": "true", "reason": true}',
            "invalid_reason_type",
        ),
        (
            '{"answer": "true", "reason": 42}',
            "invalid_reason_type",
        ),
        (
            '{"answer": "true", "reason": null}',
            "invalid_reason_type",
        ),
        (
            '{"answer": true, "reason": null}',
            "invalid_reason_type",
        ),
        (
            '[{"answer": true, "reason": "ok"}]',
            "invalid_json",
        ),
        (
            'Prefix: [{"answer": true, "reason": "ok"}]',
            "invalid_json",
        ),
        (
            '```json\n[{"answer": true, "reason": "ok"}]\n```',
            "invalid_json",
        ),
        (
            '{"wrapper": {"answer": true, "reason": "ok"}, broken}',
            "invalid_json",
        ),
        (
            'Prefix: {"wrapper": {"answer": true, "reason": "ok"}, broken}',
            "invalid_json",
        ),
        (
            '```json\n{"wrapper": {"answer": true, "reason": "ok"}, broken}\n```',
            "invalid_json",
        ),
        (
            '[{"answer": true, "reason": "ok"}, broken]',
            "invalid_json",
        ),
        (
            'Prefix: [{"answer": true, "reason": "ok"}, broken]',
            "invalid_json",
        ),
        (
            '```json\n{"answer": "false", "reason": "a"}\n{"answer": "true", "reason": "b"}\n```',
            "ambiguous_multiple_json",
        ),
        (
            '[{"answer": "false"}]\n```json\n{"answer": "true", "reason": "inside"}\n```',
            "invalid_json",
        ),
        (
            '```json\n{"answer": "true", "reason": "inside"}\n```\n{"answer": "false", "reason": "outside"}',
            "ambiguous_multiple_json",
        ),
        (
            '```json\n{"answer": true, "reason": "unclosed"}',
            "invalid_json",
        ),
        (
            "```json\n```",
            "invalid_json",
        ),
        (
            '```python\n{"answer": true, "reason": "wrong lang"}\n```',
            "invalid_json",
        ),
        (
            '```json\n{"answer": true, "reason": "ok"}\n````',
            "invalid_json",
        ),
        (
            '````json\n{"answer": true, "reason": "ok"}\n```',
            "invalid_json",
        ),
        (
            '```json\n{"answer": true, "reason": "ok"}\n```json',
            "invalid_json",
        ),
        (
            '[true, {"answer": true, "reason": "ok"}, broken]',
            "invalid_json",
        ),
        (
            '[, {"answer": true, "reason": "ok"}]',
            "invalid_json",
        ),
        (
            '[1, broken, {"answer": true, "reason": "ok"}]',
            "invalid_json",
        ),
        (
            '[unclosed {"answer": true, "reason": "ok"}',
            "invalid_json",
        ),
        (
            '], {"answer": true, "reason": "ok"}',
            "invalid_json",
        ),
        (
            '[true]\n{"answer": true, "reason": "ok"}',
            "invalid_json",
        ),
        (
            '[false]\n{"answer": true, "reason": "ok"}',
            "invalid_json",
        ),
        (
            '[null]\n{"answer": true, "reason": "ok"}',
            "invalid_json",
        ),
        (
            '[foo {"answer": true, "reason": "ok"}]',
            "invalid_json",
        ),
        (
            '[broken, {"answer": true, "reason": "ok"}]',
            "invalid_json",
        ),
        (
            '["x", broken {"answer": true, "reason": "ok"}]',
            "invalid_json",
        ),
        (
            '{"answer": true, "reason": "ok"}}',
            "invalid_json",
        ),
        (
            '{"answer": true, "reason": "ok"}]',
            "invalid_json",
        ),
        (
            "```json\n"
            + json.dumps({"answer": False, "reason": "first ```code```"})
            + "\n```\n```json\n"
            + json.dumps({"answer": True, "reason": "second ```code```"})
            + "\n```",
            "ambiguous_multiple_json",
        ),
    ],
)
def test_parse_l2_response_rejects_ambiguous_or_malformed_json(
    raw_text: str, expected_error: str
) -> None:
    parsed = parse_l2_response(
        raw_text,
        primitive="noul",
        valid_labels=["true", "false"],
    )
    assert parsed.ok is False
    assert parsed.answer is None
    assert parsed.error == expected_error


def test_parse_l2_response_preserves_compatible_formats_and_long_reasons() -> None:
    # Single fenced JSON
    fenced = parse_l2_response(
        '```json\n{"answer": "complex", "reason": "multi-module change"}\n```',
        primitive="choice",
        valid_labels=["complex", "simple"],
    )
    assert fenced.ok is True
    assert fenced.answer == "complex"
    assert fenced.reason == "multi-module change"

    # Case-insensitive choice match
    ci_choice = parse_l2_response(
        '{"answer": "COMPLEX", "reason": "case insensitive"}',
        primitive="choice",
        valid_labels=["complex", "simple"],
    )
    assert ci_choice.ok is True
    assert ci_choice.answer == "complex"

    # Reason containing braces / JSON-like text inside string literal
    braces_in_reason = parse_l2_response(
        '{"answer": "true", "reason": "checked {a: 1} and {\\"answer\\": \\"false\\"}"}',
        primitive="noul",
        valid_labels=["true", "false"],
    )
    assert braces_in_reason.ok is True
    assert braces_in_reason.answer == "true"

    # Brief non-JSON preamble with single valid JSON object
    preamble = parse_l2_response(
        'Evaluation result:\n{"answer": false, "reason": "safe change"}',
        primitive="noul",
        valid_labels=["true", "false"],
    )
    assert preamble.ok is True
    assert preamble.answer == "false"

    # Long reasons in 123-178 chars range must succeed without rejection
    for length in (123, 150, 178):
        long_reason = "r" * length
        long_parsed = parse_l2_response(
            f'{{"answer": "true", "reason": "{long_reason}"}}',
            primitive="noul",
            valid_labels=["true", "false"],
        )
        assert long_parsed.ok is True
        assert long_parsed.answer == "true"
        assert long_parsed.reason == long_reason

    # Reasons > 240 chars are truncated to 240
    over_240 = parse_l2_response(
        f'{{"answer": "true", "reason": "{"x" * 300}"}}',
        primitive="noul",
        valid_labels=["true", "false"],
    )
    assert over_240.ok is True
    assert len(over_240.reason) == 240

    # Score accepts int and str, rejects bool
    score_int = parse_l2_response(
        '{"answer": 3, "reason": "high match"}',
        primitive="score",
        valid_labels=["0", "1", "2", "3"],
    )
    assert score_int.ok is True
    assert score_int.answer == "3"

    score_str = parse_l2_response(
        '{"answer": "2", "reason": "partial match"}',
        primitive="score",
        valid_labels=["0", "1", "2", "3"],
    )
    assert score_str.ok is True
    assert score_str.answer == "2"

    score_bool = parse_l2_response(
        '{"answer": true, "reason": "bool invalid for score"}',
        primitive="score",
        valid_labels=["0", "1", "2", "3"],
    )
    assert score_bool.ok is False
    assert score_bool.answer is None

    # Omitted reason defaults to empty string; explicit null reason is rejected
    omitted_reason = parse_l2_response(
        '{"answer": true}',
        primitive="noul",
        valid_labels=["true", "false"],
    )
    assert omitted_reason.ok is True
    assert omitted_reason.answer == "true"
    assert omitted_reason.reason == ""

    null_reason = parse_l2_response(
        '{"answer": true, "reason": null}',
        primitive="noul",
        valid_labels=["true", "false"],
    )
    assert null_reason.ok is False
    assert null_reason.answer is None
    assert null_reason.error == "invalid_reason_type"


def test_parse_l2_response_allows_markdown_fences_and_brackets_inside_reason_strings() -> None:
    # 1. Unwrapped JSON with triple-backtick code block inside reason string
    triple_ticks = parse_l2_response(
        json.dumps({"answer": True, "reason": "use ```code``` blocks"}),
        primitive="noul",
        valid_labels=["true", "false"],
    )
    assert triple_ticks.ok is True
    assert triple_ticks.answer == "true"
    assert triple_ticks.reason == "use ```code``` blocks"
    assert triple_ticks.error is None

    # 2. Outer fenced JSON whose reason string itself contains ```json ... ```
    inner_json_fence_reason = 'use ```json\n{"a":1}\n``` blocks'
    fenced_with_inner_fence = parse_l2_response(
        "```json\n" + json.dumps({"answer": True, "reason": inner_json_fence_reason}) + "\n```",
        primitive="noul",
        valid_labels=["true", "false"],
    )
    assert fenced_with_inner_fence.ok is True
    assert fenced_with_inner_fence.answer == "true"
    assert fenced_with_inner_fence.reason == inner_json_fence_reason

    # 3. Conflicting JSON example inside reason string must not trigger ambiguity
    quoted_conflict_reason = 'avoid ```json\n{"answer": false, "reason": "bad"}\n``` output'
    for raw in (
        json.dumps({"answer": True, "reason": quoted_conflict_reason}),
        "```json\n" + json.dumps({"answer": True, "reason": quoted_conflict_reason}) + "\n```",
        "````json\n" + json.dumps({"answer": True, "reason": quoted_conflict_reason}) + "\n````",
    ):
        parsed_conflict_str = parse_l2_response(
            raw,
            primitive="noul",
            valid_labels=["true", "false"],
        )
        assert parsed_conflict_str.ok is True
        assert parsed_conflict_str.answer == "true"
        assert parsed_conflict_str.reason == quoted_conflict_reason

    # 4. JSON array and object literals inside reason string
    brackets_and_braces = parse_l2_response(
        json.dumps({"answer": True, "reason": "array [1, 2] and {brace} inside string"}),
        primitive="noul",
        valid_labels=["true", "false"],
    )
    assert brackets_and_braces.ok is True
    assert brackets_and_braces.answer == "true"
    assert brackets_and_braces.reason == "array [1, 2] and {brace} inside string"

    # 5. Single and double backticks inside reason string, plus non-JSON [L2] preamble
    inline_ticks = parse_l2_response(
        '{"answer": true, "reason": "inline `foo` and ``bar`` tick"}',
        primitive="noul",
        valid_labels=["true", "false"],
    )
    assert inline_ticks.ok is True
    assert inline_ticks.answer == "true"
    assert inline_ticks.reason == "inline `foo` and ``bar`` tick"

    tagged_preamble = parse_l2_response(
        "[L2] Evaluation:\n" + json.dumps({"answer": True, "reason": "use ```code``` blocks"}),
        primitive="noul",
        valid_labels=["true", "false"],
    )
    assert tagged_preamble.ok is True
    assert tagged_preamble.answer == "true"
    assert tagged_preamble.reason == "use ```code``` blocks"

    note_tag_preamble = parse_l2_response(
        "[Note 1] Final judgment:\n" + json.dumps({"answer": False, "reason": "verified"}),
        primitive="noul",
        valid_labels=["true", "false"],
    )
    assert note_tag_preamble.ok is True
    assert note_tag_preamble.answer == "false"
    assert note_tag_preamble.reason == "verified"
