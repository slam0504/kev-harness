"""L0/L2 redline guards and semantic boundary scanner for kevh."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Any, Pattern

from kevh import overlay, registry


class RedlineViolation(ValueError):
    """Raised when an L0/L2/unknown node or L0 redline term crosses into System 1."""


@dataclass(frozen=True)
class _L0TermRule:
    category: str
    term: str
    pattern: Pattern[str]


_ASCII_BOUNDARY_PREFIX = r"(?<![A-Za-z0-9_])"
_ASCII_BOUNDARY_SUFFIX = r"(?![A-Za-z0-9_])"
_ALLOWED_OVERLAY_TOP_KEYS: frozenset[str] = frozenset(
    {"schema_version", "description", "notes", "l0_identifiers", "l0_terms"}
)
_ALLOWED_ENTRY_KEYS: frozenset[str] = frozenset(
    {"term", "category", "pattern", "prefix", "ignore_case"}
)


def _ascii_word(pattern: str, *, flags: int = 0) -> Pattern[str]:
    """Compile an ASCII-word-bounded pattern so CJK-adjacent English terms still match."""
    return re.compile(f"{_ASCII_BOUNDARY_PREFIX}(?:{pattern}){_ASCII_BOUNDARY_SUFFIX}", flags)


_PUBLIC_L0_TERM_RULES: tuple[_L0TermRule, ...] = (
    # Core L0 redline English keywords
    _L0TermRule("permission", "permission", _ascii_word(r"permissions?", flags=re.IGNORECASE)),
    _L0TermRule("payment", "payment", _ascii_word(r"payments?", flags=re.IGNORECASE)),
    _L0TermRule("state", "state", _ascii_word(r"state", flags=re.IGNORECASE)),
    _L0TermRule("lock", "lock", _ascii_word(r"locks?", flags=re.IGNORECASE)),
    _L0TermRule("hash", "hash", _ascii_word(r"hash(?:es|ing)?|sha-?256", flags=re.IGNORECASE)),
    _L0TermRule("approved", "approved", _ascii_word(r"approved", flags=re.IGNORECASE)),
    # Generic deterministic / destructive API gates
    _L0TermRule(
        "destructive_data",
        "deleteDatabase",
        _ascii_word(r"deleteDatabase"),
    ),
    _L0TermRule(
        "destructive_data",
        "objectStore.clear",
        re.compile(rf"{_ASCII_BOUNDARY_PREFIX}objectStore\.clear\s*\("),
    ),
    # High-risk Traditional Chinese keywords
    _L0TermRule("payment", "金流", re.compile(r"金流")),
    _L0TermRule("lock", "寫入鎖", re.compile(r"寫入鎖")),
    _L0TermRule("permission", "權限核放", re.compile(r"權限核放")),
    _L0TermRule("destructive_data", "批次刪資料", re.compile(r"批次刪資料")),
    _L0TermRule("state", "狀態機", re.compile(r"狀態機")),
    _L0TermRule("hash", "雜湊校驗", re.compile(r"雜湊(?:校驗|驗證)")),
    _L0TermRule("approved", "正式核准", re.compile(r"(?:正式|越權)核准")),
)

_L0_TERM_RULES: tuple[_L0TermRule, ...] = _PUBLIC_L0_TERM_RULES


def _compile_string_rule(
    raw_term: str,
    *,
    category: str = "l0_identifier",
    prefix: bool = False,
    ignore_case: bool = False,
) -> _L0TermRule:
    flags = re.IGNORECASE if ignore_case else 0
    term = raw_term
    effective_prefix = prefix
    if not effective_prefix and term.endswith("*") and len(term) > 1 and term[:-1].isascii():
        term = term[:-1]
        effective_prefix = True

    if effective_prefix:
        if term.isascii():
            compiled = re.compile(
                rf"{_ASCII_BOUNDARY_PREFIX}{re.escape(term)}[A-Za-z0-9_]*",
                flags,
            )
        else:
            compiled = re.compile(re.escape(term), flags)
    elif term.isascii():
        compiled = _ascii_word(re.escape(term), flags=flags)
    else:
        compiled = re.compile(re.escape(term), flags)

    return _L0TermRule(category=category, term=term, pattern=compiled)


def _compile_overlay_rule(entry: Any, source_label: str, index: int) -> _L0TermRule:
    if isinstance(entry, str):
        if not entry or not entry.strip():
            raise ValueError(
                f"Invalid redline entry at index {index} in {source_label}: must be non-empty string."
            )
        return _compile_string_rule(entry)

    if isinstance(entry, dict):
        unknown_keys = sorted(set(entry.keys()) - _ALLOWED_ENTRY_KEYS)
        if unknown_keys:
            raise ValueError(
                f"Unsupported redline entry key(s) {unknown_keys} at index {index} in {source_label}."
            )
        term = entry.get("term")
        if not isinstance(term, str) or not term.strip():
            raise ValueError(
                f"Redline entry at index {index} in {source_label} must have a non-empty string 'term'."
            )
        category = entry.get("category", "l0_identifier")
        if not isinstance(category, str) or not category.strip():
            raise ValueError(
                f"Redline entry {term!r} in {source_label} must have a non-empty string 'category'."
            )
        prefix = entry.get("prefix", False)
        if not isinstance(prefix, bool):
            raise ValueError(
                f"Redline entry {term!r} in {source_label} field 'prefix' must be boolean."
            )
        ignore_case = entry.get("ignore_case", False)
        if not isinstance(ignore_case, bool):
            raise ValueError(
                f"Redline entry {term!r} in {source_label} field 'ignore_case' must be boolean."
            )

        raw_pattern = entry.get("pattern")
        if raw_pattern is not None:
            if not isinstance(raw_pattern, str) or not raw_pattern.strip():
                raise ValueError(
                    f"Redline entry {term!r} in {source_label} field 'pattern' must be a non-empty string."
                )
            flags = re.IGNORECASE if ignore_case else 0
            try:
                compiled = re.compile(raw_pattern, flags)
            except re.error as exc:
                raise ValueError(
                    f"Invalid regex pattern {raw_pattern!r} for {term!r} in {source_label}: {exc}"
                ) from exc
            return _L0TermRule(category=category.strip(), term=term, pattern=compiled)

        return _compile_string_rule(
            term,
            category=category.strip(),
            prefix=prefix,
            ignore_case=ignore_case,
        )

    raise ValueError(
        f"Redline entry at index {index} in {source_label} must be a string or JSON object."
    )


def _load_overlay_rules_from_file(file_path: Path) -> list[_L0TermRule]:
    source_label = str(file_path)
    try:
        raw_text = file_path.read_text(encoding="utf-8")
        data = json.loads(raw_text)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid redline overlay JSON in {source_label}: {exc}") from exc

    if not isinstance(data, dict):
        raise ValueError(f"Redline overlay {source_label} must be a JSON object.")

    unknown_top = sorted(set(data.keys()) - _ALLOWED_OVERLAY_TOP_KEYS)
    if unknown_top:
        raise ValueError(
            f"Redline overlay {source_label} is additive-only and rejects unsupported/override key(s): "
            f"{unknown_top}"
        )

    rules: list[_L0TermRule] = []
    for key in ("l0_identifiers", "l0_terms"):
        if key not in data:
            continue
        entries = data[key]
        if not isinstance(entries, list):
            raise ValueError(f"Redline overlay {source_label} field {key!r} must be a JSON list.")
        for idx, entry in enumerate(entries):
            rules.append(_compile_overlay_rule(entry, source_label, idx))
    return rules


def load_l0_term_rules(repo_root: Path | str | None = None) -> tuple[_L0TermRule, ...]:
    """Return public L0 redline rules unioned additively with active overlay rules."""
    rules: list[_L0TermRule] = list(_PUBLIC_L0_TERM_RULES)
    try:
        overlay_files = overlay.local_config_path("redline.json", repo_root=repo_root)
    except FileNotFoundError:
        if repo_root is not None:
            raise
        overlay_files = []

    for overlay_file in overlay_files:
        rules.extend(_load_overlay_rules_from_file(overlay_file))
    return tuple(rules)


def assert_l1(
    node_id: str,
    path: Path | str | None = None,
    *,
    repo_root: Path | str | None = None,
) -> dict[str, Any]:
    """Assert that node_id is a registered L1 node and return its registry entry.

    Raises RedlineViolation for all L0 nodes, L2 nodes (WF-09, AH-10),
    non-string/empty inputs, and unknown node IDs.
    """
    if not isinstance(node_id, str) or not node_id.strip():
        raise RedlineViolation(f"Invalid node_id {node_id!r}: must be a non-empty string.")

    tier = registry.tier_of(node_id, path=path, repo_root=repo_root)
    if tier is None:
        raise RedlineViolation(
            f"Unknown node_id {node_id!r}: only registered L1 nodes are permitted."
        )
    if tier != "L1":
        raise RedlineViolation(
            f"Redline node {node_id!r} has tier {tier!r}: only L1 nodes may be routed to Kev/Laya."
        )

    node = registry.node_by_id(node_id, path=path, repo_root=repo_root)
    if node is None or node.get("tier") != "L1":
        raise RedlineViolation(
            f"Registry inconsistency for node_id {node_id!r}: expected L1 node entry."
        )
    return node


def scan_text_for_l0_terms(
    text: str,
    *,
    repo_root: Path | str | None = None,
) -> list[dict[str, Any]]:
    """Scan text for public L0 redline terms and active overlay L0 identifiers.

    Returns a deterministically ordered list of structured hit dictionaries.
    """
    if not isinstance(text, str):
        raise TypeError(f"text must be str, got {type(text).__name__}")
    if not text:
        return []

    rules = load_l0_term_rules(repo_root=repo_root)
    hits: list[dict[str, Any]] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        for rule in rules:
            for match in rule.pattern.finditer(line):
                hits.append(
                    {
                        "category": rule.category,
                        "term": rule.term,
                        "match": match.group(0),
                        "line": line_no,
                        "start": match.start(),
                        "end": match.end(),
                    }
                )

    hits.sort(key=lambda item: (item["line"], item["start"], item["end"], item["category"], item["term"]))
    return hits


def assert_no_l0_terms(
    text: str,
    *,
    repo_root: Path | str | None = None,
) -> None:
    """Raise RedlineViolation if text contains any L0 redline term."""
    hits = scan_text_for_l0_terms(text, repo_root=repo_root)
    if hits:
        summary = ", ".join(sorted({f"{h['category']}:{h['term']}" for h in hits}))
        raise RedlineViolation(f"L0 redline terms detected in text: {summary}")
