"""L0/L2 redline guards and semantic boundary scanner for kevh."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any, Pattern

from kevh import registry


class RedlineViolation(ValueError):
    """Raised when an L0/L2/unknown node or L0 redline term crosses into System 1."""


@dataclass(frozen=True)
class _L0TermRule:
    category: str
    term: str
    pattern: Pattern[str]


_ASCII_BOUNDARY_PREFIX = r"(?<![A-Za-z0-9_])"
_ASCII_BOUNDARY_SUFFIX = r"(?![A-Za-z0-9_])"


def _ascii_word(pattern: str, *, flags: int = 0) -> Pattern[str]:
    """Compile an ASCII-word-bounded pattern so CJK-adjacent English terms still match."""
    return re.compile(f"{_ASCII_BOUNDARY_PREFIX}(?:{pattern}){_ASCII_BOUNDARY_SUFFIX}", flags)


_L0_TERM_RULES: tuple[_L0TermRule, ...] = (
    # Core L0 redline English keywords
    _L0TermRule("permission", "permission", _ascii_word(r"permissions?", flags=re.IGNORECASE)),
    _L0TermRule("payment", "payment", _ascii_word(r"payments?", flags=re.IGNORECASE)),
    _L0TermRule("state", "state", _ascii_word(r"state", flags=re.IGNORECASE)),
    _L0TermRule("lock", "lock", _ascii_word(r"locks?", flags=re.IGNORECASE)),
    _L0TermRule("hash", "hash", _ascii_word(r"hash(?:es|ing)?|sha-?256", flags=re.IGNORECASE)),
    _L0TermRule("approved", "approved", _ascii_word(r"approved", flags=re.IGNORECASE)),
    # GAS / deterministic code identifiers (L0 hard gates)
    _L0TermRule(
        "permission",
        "enforceActionPermission_",
        _ascii_word(r"enforceActionPermission_"),
    ),
    _L0TermRule(
        "permission",
        "M8_ACTION_PERM_MAP",
        _ascii_word(r"M8_ACTION_PERM_MAP"),
    ),
    _L0TermRule(
        "lock",
        "M09_CWR2_",
        re.compile(rf"{_ASCII_BOUNDARY_PREFIX}M09_CWR2_[A-Za-z0-9_]*"),
    ),
    _L0TermRule(
        "lock",
        "_m09AcquireClaimWriteFence_",
        _ascii_word(r"_m09AcquireClaimWriteFence_"),
    ),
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
    _L0TermRule("payment", "請款核准", re.compile(r"請款核准")),
    _L0TermRule("lock", "寫入鎖", re.compile(r"寫入鎖")),
    _L0TermRule("permission", "權限核放", re.compile(r"權限核放")),
    _L0TermRule("destructive_data", "批次刪資料", re.compile(r"批次刪資料")),
    _L0TermRule("state", "狀態機", re.compile(r"狀態機")),
    _L0TermRule("hash", "雜湊校驗", re.compile(r"雜湊(?:校驗|驗證)")),
    _L0TermRule("approved", "正式核准", re.compile(r"(?:正式|越權)核准")),
)


def assert_l1(node_id: str, path: Path | str | None = None) -> dict[str, Any]:
    """Assert that node_id is a registered L1 node and return its registry entry.

    Raises RedlineViolation for all L0 nodes, L2 nodes (WF-09, AH-10),
    non-string/empty inputs, and unknown node IDs.
    """
    if not isinstance(node_id, str) or not node_id.strip():
        raise RedlineViolation(f"Invalid node_id {node_id!r}: must be a non-empty string.")

    tier = registry.tier_of(node_id, path=path)
    if tier is None:
        raise RedlineViolation(
            f"Unknown node_id {node_id!r}: only registered L1 nodes are permitted."
        )
    if tier != "L1":
        raise RedlineViolation(
            f"Redline node {node_id!r} has tier {tier!r}: only L1 nodes may be routed to Kev/Laya."
        )

    node = registry.node_by_id(node_id, path=path)
    if node is None or node.get("tier") != "L1":
        raise RedlineViolation(
            f"Registry inconsistency for node_id {node_id!r}: expected L1 node entry."
        )
    return node


def scan_text_for_l0_terms(text: str) -> list[dict[str, Any]]:
    """Scan text for L0 redline English, GAS, and Chinese high-risk terms.

    Returns a deterministically ordered list of structured hit dictionaries.
    """
    if not isinstance(text, str):
        raise TypeError(f"text must be str, got {type(text).__name__}")
    if not text:
        return []

    hits: list[dict[str, Any]] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        for rule in _L0_TERM_RULES:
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


def assert_no_l0_terms(text: str) -> None:
    """Raise RedlineViolation if text contains any L0 redline term."""
    hits = scan_text_for_l0_terms(text)
    if hits:
        summary = ", ".join(sorted({f"{h['category']}:{h['term']}" for h in hits}))
        raise RedlineViolation(f"L0 redline terms detected in text: {summary}")
