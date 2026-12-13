"""Shared extraction and validation helpers for specification checkers (Python 3.9+ stdlib)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any, Mapping, Sequence

from kevh import registry, secrets


@dataclass(frozen=True)
class AliasRef:
    """Parsed @alias/rel/path[:start[-end]] reference from a Markdown spec."""

    alias: str
    rel_path: str
    start_line: int | None = None
    end_line: int | None = None
    line_no: int = 0
    raw: str = ""


# Terminate path segments only on whitespace, quotes/backticks, ASCII delimiters,
# and CJK/fullwidth punctuation & brackets; preserve '.', '-', '_', '/', and Unicode/CJK.
_PATH_SEG_CHAR = (
    r"[^\s/`'\"<>()\[\]{},;:!?|\\*"
    r"\u3001\uff0c\u3002\uff1b\uff1a\uff1f\uff01"
    r"\uff08\uff09\u300c\u300d\u300e\u300f\u3010\u3011"
    r"\u300a\u300b\u3008\u3009\u3014\u3015\uff3b\uff3d\uff5b\uff5d"
    r"\uff0f\uff3c\uff5c\uff1c\uff1e\uff02\uff07"
    r"\u2018\u2019\u201c\u201d\u2014\u2013\u2026\u00b7\u2027\uff5e#]"
)

_ALIAS_REF_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])"
    r"@(?P<alias>[A-Za-z0-9][A-Za-z0-9_-]*)"
    rf"/(?P<rel_path>{_PATH_SEG_CHAR}+(?:/{_PATH_SEG_CHAR}+)*/?)"
    r"(?::(?P<start>\d+)(?:-(?P<end>\d+))?|#[Ll](?P<hstart>\d+)(?:-[Ll]?(?P<hend>\d+))?)?"
)

_NODE_ID_RE = re.compile(r"(?<![A-Za-z0-9_-])((?:WF|AH|GAS)-\d{2})(?![A-Za-z0-9_-])")
_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_WIN_USERS_RE = re.compile(r"[A-Za-z]:\\Users\\")


def _line_count(file_path: Path) -> int:
    text = file_path.read_text(encoding="utf-8", errors="replace")
    return len(text.splitlines())


def extract_alias_refs(text: str) -> list[AliasRef]:
    """Extract all @alias/rel/path[:start[-end]] references from text."""
    refs: list[AliasRef] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        for match in _ALIAS_REF_RE.finditer(line):
            alias = match.group("alias")
            rel_path = match.group("rel_path")
            start_str = match.group("start") or match.group("hstart")
            end_str = match.group("end") or match.group("hend")
            if (
                start_str is None
                and rel_path.endswith(".")
                and not rel_path.endswith("..")
                and not rel_path.endswith("/.")
            ):
                rel_path = rel_path.rstrip(".")
            if not rel_path:
                continue
            start_line = int(start_str) if start_str is not None else None
            end_line = int(end_str) if end_str is not None else None
            refs.append(
                AliasRef(
                    alias=alias,
                    rel_path=rel_path,
                    start_line=start_line,
                    end_line=end_line,
                    line_no=line_no,
                    raw=match.group(0),
                )
            )
    return refs


def validate_alias_refs(
    refs: Sequence[AliasRef],
    *,
    repo_root: Path | None = None,
) -> list[str]:
    """Validate that every @alias/rel/path exists and line numbers are in bounds."""
    base_root = repo_root if repo_root is not None else registry.find_repo_root()
    roots = registry.load_roots(base_root / "config" / "roots.json")
    errors: list[str] = []
    line_count_cache: dict[Path, int] = {}

    for ref in refs:
        if ref.alias not in roots:
            errors.append(
                f"line {ref.line_no}: unknown root alias @{ref.alias} in {ref.raw!r}"
            )
            continue

        rel_parts = [p for p in ref.rel_path.split("/") if p]
        if not rel_parts or any(part == ".." for part in rel_parts):
            errors.append(
                f"line {ref.line_no}: unsafe relative path in {ref.raw!r}"
            )
            continue

        root_dir = registry.resolve_root(ref.alias, repo_root=base_root)
        if not root_dir.exists():
            errors.append(
                f"line {ref.line_no}: resolved root for @{ref.alias} does not exist: {root_dir}"
            )
            continue

        target = (root_dir / ref.rel_path).resolve()
        try:
            target.relative_to(root_dir.resolve())
        except ValueError:
            errors.append(
                f"line {ref.line_no}: path escapes root @{ref.alias}: {ref.raw!r}"
            )
            continue

        if not target.exists():
            errors.append(
                f"line {ref.line_no}: referenced path does not exist: {ref.raw!r}"
            )
            continue

        if ref.start_line is not None:
            if not target.is_file():
                errors.append(
                    f"line {ref.line_no}: line range specified for non-file path: {ref.raw!r}"
                )
                continue
            if target not in line_count_cache:
                line_count_cache[target] = _line_count(target)
            total_lines = line_count_cache[target]
            if ref.start_line < 1 or ref.start_line > total_lines:
                errors.append(
                    f"line {ref.line_no}: start line {ref.start_line} out of bounds "
                    f"(1..{total_lines}) for {ref.raw!r}"
                )
                continue
            if ref.end_line is not None:
                if ref.end_line < ref.start_line or ref.end_line > total_lines:
                    errors.append(
                        f"line {ref.line_no}: line range {ref.start_line}-{ref.end_line} "
                        f"out of bounds (1..{total_lines}) for {ref.raw!r}"
                    )

    return errors


def extract_node_ids(text: str) -> list[str]:
    """Return sorted unique (WF|AH|GAS)-NN node IDs referenced in text."""
    return sorted(set(_NODE_ID_RE.findall(text)))


def load_node_map(nodes_path: Path | None = None) -> dict[str, dict[str, Any]]:
    """Load config/nodes.json keyed by node ID."""
    return {str(node["id"]): node for node in registry.load_nodes(nodes_path)}


def validate_node_ids(
    node_ids: Sequence[str],
    *,
    nodes_path: Path | None = None,
) -> list[str]:
    """Verify that every extracted node ID exists in config/nodes.json."""
    node_map = load_node_map(nodes_path)
    errors: list[str] = []
    for nid in node_ids:
        if nid not in node_map:
            errors.append(f"Unknown node ID {nid!r}: not registered in config/nodes.json")
    return errors


def validate_node_tiers(
    expected_tiers: Mapping[str, str],
    *,
    nodes_path: Path | None = None,
) -> list[str]:
    """Verify expected L0/L1/L2 tiers for a mapping of node IDs."""
    node_map = load_node_map(nodes_path)
    errors: list[str] = []
    for nid, expected_tier in expected_tiers.items():
        node = node_map.get(nid)
        if node is None:
            errors.append(f"Required node ID {nid!r} missing from config/nodes.json")
        elif node.get("tier") != expected_tier:
            errors.append(
                f"Node {nid!r} has tier {node.get('tier')!r} in config/nodes.json, "
                f"expected {expected_tier!r}"
            )
    return errors


def extract_headings(text: str) -> list[tuple[int, str, int]]:
    """Extract (level, title, line_no) for Markdown headings outside fenced code blocks."""
    headings: list[tuple[int, str, int]] = []
    in_fence = False
    fence_char = ""
    fence_len = 0

    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        fence_match = _FENCE_RE.match(raw_line)
        if fence_match:
            marker = fence_match.group(1)
            ch = marker[0]
            mlen = len(marker)
            if not in_fence:
                in_fence = True
                fence_char = ch
                fence_len = mlen
            elif ch == fence_char and mlen >= fence_len:
                in_fence = False
                fence_char = ""
                fence_len = 0
            continue
        if in_fence:
            continue
        h_match = _HEADING_RE.match(raw_line)
        if h_match:
            headings.append((len(h_match.group(1)), h_match.group(2).strip(), line_no))
    return headings


def check_exact_headings(text: str, required_titles: Sequence[str]) -> list[str]:
    """Verify each required Markdown heading title exists verbatim (ignoring # depth)."""
    titles = {title for _lvl, title, _line in extract_headings(text)}
    errors: list[str] = []
    for title in required_titles:
        if title not in titles:
            errors.append(f"Missing required heading: {title!r}")
    return errors


def check_heading_keywords(text: str, required_keywords: Sequence[str]) -> list[str]:
    """Verify at least one Markdown heading contains each required keyword (case-insensitive)."""
    lowered_titles = [title.lower() for _lvl, title, _line in extract_headings(text)]
    errors: list[str] = []
    for kw in required_keywords:
        needle = kw.lower()
        if not any(needle in title for title in lowered_titles):
            errors.append(f"Missing required section heading containing {kw!r}")
    return errors


def check_no_secrets_or_abs_paths(
    text: str,
    *,
    file_path: str = "<spec>",
) -> list[str]:
    """Scan text using kevh.secrets and explicit local-path checks."""
    errors: list[str] = []
    findings = secrets.scan_text(text, file_path=file_path)
    for item in findings:
        errors.append(
            f"Secret/path scan hit {item['rule_id']} at line {item['line']} ({item['redacted']})"
        )

    users_prefix = "/" + "Users/"
    if not findings:
        for line_no, line in enumerate(text.splitlines(), start=1):
            if users_prefix in line or _WIN_USERS_RE.search(line):
                errors.append(
                    f"Local absolute user path detected at line {line_no}"
                )
    return errors


def resolve_alias_file(
    alias: str,
    rel_path: str,
    *,
    repo_root: Path | None = None,
) -> Path | None:
    """Resolve an @alias/rel/path safely and return it if it is an existing file."""
    base_root = repo_root if repo_root is not None else registry.find_repo_root()
    root_dir = registry.resolve_root(alias, repo_root=base_root)
    target = (root_dir / rel_path).resolve()
    target.relative_to(root_dir.resolve())
    if not target.is_file():
        return None
    return target


def source_file_contains(
    alias: str,
    rel_path: str,
    needle: str,
    *,
    repo_root: Path | None = None,
) -> bool:
    """Return True if the resolved external file contains needle."""
    target = resolve_alias_file(alias, rel_path, repo_root=repo_root)
    if target is None:
        return False
    return needle in target.read_text(encoding="utf-8", errors="replace")


def count_file_lines(
    alias: str,
    rel_path: str,
    *,
    repo_root: Path | None = None,
) -> int | None:
    """Return line count for a resolved @alias/rel/path file, or None if missing."""
    target = resolve_alias_file(alias, rel_path, repo_root=repo_root)
    if target is None:
        return None
    return _line_count(target)
