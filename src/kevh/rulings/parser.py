"""Strict read-only YAML/Markdown parser for external/ai-harness m08/m09 rulings."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any

from kevh import registry
from kevh.dataset.schema import sanitize_text, sanitize_value, sha256_file

EXPECTED_M08_COUNT = 29
EXPECTED_M09_COUNT = 14
EXPECTED_TOTAL_COUNT = EXPECTED_M08_COUNT + EXPECTED_M09_COUNT
EXPECTED_HARNESS_LAST_PULL = "2026-12-10"

DRAFT_STATUS = "draft"
DRAFT_CONFLICT_NOTE = "可能衝突，待核准"
FRESHNESS_STATUS = "possibly_stale"
GAS_DOCS_PATH_STATUS = "SOURCE_UNAVAILABLE"
GOVERNANCE_NOTICE = "僅供 Uria 人工審核升級使用，本工具與 AI 絕不代為核准（status 維持 draft）"

MODULE_SPECS: tuple[tuple[str, str, int], ...] = (
    ("m08", "knowledge/modules/m08/rulings.md", EXPECTED_M08_COUNT),
    ("m09", "knowledge/modules/m09/rulings.md", EXPECTED_M09_COUNT),
)

_RULING_OPEN_RE = re.compile(r"^```ruling\s*$")
_FENCE_CLOSE_RE = re.compile(r"^```\s*$")
_FREE_TEXT_YAML_KEYS = frozenset({"statement", "summary", "title", "description", "note", "notes"})


@dataclass(frozen=True)
class ParsedRuling:
    """Single parsed ruling block from a read-only rulings.md file."""

    id: str
    module: str
    area: str
    builds: str | None
    effective_date: str
    sources: tuple[str, ...]
    status: str
    superseded_by: str | None
    review_impact: str
    statement: str
    source_ref: str
    source_line_start: int
    source_line_end: int
    source_sha256: str
    source_details: tuple[dict[str, Any], ...]


@dataclass(frozen=True)
class ParsedModuleFile:
    """Parsed contents of one module's rulings.md file."""

    module: str
    source_ref: str
    source_sha256: str
    line_count: int
    rulings: tuple[ParsedRuling, ...]
    frontmatter_sources: dict[str, dict[str, Any]]


def _unquoted_free_text_line(line: str) -> bool:
    """Return True if line is an unquoted scalar for a free-text YAML key."""
    stripped = line.lstrip()
    if stripped.startswith("- "):
        stripped = stripped[2:].lstrip()
    if not stripped or stripped.startswith(("#", '"', "'", "[")):
        return False
    for idx, ch in enumerate(stripped):
        if ch == ":" and (idx + 1 == len(stripped) or stripped[idx + 1].isspace()):
            key = stripped[:idx].strip()
            if key not in _FREE_TEXT_YAML_KEYS:
                return False
            val = stripped[idx + 1 :].lstrip()
            return bool(val) and not val.startswith(('"', "'", "["))
    return False


def _strip_inline_comment(line: str) -> str:
    """Strip YAML full-line and inline comments without truncating #numbers or free-text scalars."""
    is_unquoted_free_text = _unquoted_free_text_line(line)
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_double:
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if idx == 0 or not line[:idx].strip():
                return ""
            if line[idx - 1].isspace() and not is_unquoted_free_text:
                # Preserve #<id/number> tokens (e.g. Build #23, #335); only strip `# ` or trailing `#`.
                if idx + 1 == len(line) or line[idx + 1].isspace():
                    return line[:idx].rstrip()
    return line.rstrip()


def _parse_scalar(raw: str) -> Any:
    val = raw.strip()
    if val == "null" or val == "~" or val == "":
        return None
    if val == "true":
        return True
    if val == "false":
        return False
    if (val.startswith('"') and val.endswith('"') and len(val) >= 2) or (
        val.startswith("'") and val.endswith("'") and len(val) >= 2
    ):
        inner = val[1:-1]
        if val.startswith('"'):
            inner = inner.replace('\\"', '"').replace("\\\\", "\\")
        else:
            inner = inner.replace("''", "'")
        return inner
    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        if not inner:
            return []
        return [_parse_scalar(part) for part in _split_flow_items(inner)]
    if re.fullmatch(r"-?\d+", val):
        return int(val)
    return val


def _split_flow_items(inner: str) -> list[str]:
    items: list[str] = []
    cur: list[str] = []
    in_single = False
    in_double = False
    for ch in inner:
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "," and not in_single and not in_double:
            items.append("".join(cur).strip())
            cur = []
            continue
        cur.append(ch)
    if cur or inner.endswith(","):
        items.append("".join(cur).strip())
    return [item for item in items if item != ""]


def _split_key_value(content: str) -> tuple[str, str]:
    in_single = False
    in_double = False
    for idx, ch in enumerate(content):
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == ":" and not in_single and not in_double:
            if idx + 1 == len(content) or content[idx + 1].isspace():
                return content[:idx].strip(), content[idx + 1 :].strip()
    raise ValueError(f"Invalid YAML key-value line: {content!r}")


def parse_yaml_subset(block_text: str) -> dict[str, Any]:
    """Parse the restricted YAML subset used in ai-harness frontmatter and ruling blocks."""
    raw_lines = block_text.splitlines()
    tokens: list[tuple[int, str]] = []
    for raw_line in raw_lines:
        cleaned = _strip_inline_comment(raw_line)
        if not cleaned.strip():
            continue
        indent = len(cleaned) - len(cleaned.lstrip(" "))
        tokens.append((indent, cleaned.strip()))

    if not tokens:
        return {}

    def _parse_block(index: int, expected_indent: int) -> tuple[Any, int]:
        if tokens[index][1].startswith("- ") or tokens[index][1] == "-":
            items: list[Any] = []
            while index < len(tokens):
                indent, content = tokens[index]
                if indent < expected_indent or not (
                    content.startswith("- ") or content == "-"
                ):
                    break
                if indent > expected_indent:
                    raise ValueError(f"Unexpected list indentation at {content!r}")
                rest = content[1:].strip()
                index += 1
                if not rest:
                    if index < len(tokens) and tokens[index][0] > indent:
                        nested, index = _parse_block(index, tokens[index][0])
                        items.append(nested)
                    else:
                        items.append(None)
                elif ":" in rest and not rest.startswith(('"', "'", "[")):
                    # Inline mapping item in a list: `- id: S01` followed by indented keys.
                    k, v = _split_key_value(rest)
                    item_map: dict[str, Any] = {}
                    if v == "":
                        if index < len(tokens) and tokens[index][0] > indent + 2:
                            nested_val, index = _parse_block(index, tokens[index][0])
                            item_map[k] = nested_val
                        else:
                            item_map[k] = None
                    else:
                        item_map[k] = _parse_scalar(v)
                    child_indent = indent + 2
                    while index < len(tokens) and tokens[index][0] >= child_indent:
                        c_indent, c_content = tokens[index]
                        if c_content.startswith("- ") and c_indent == indent:
                            break
                        ck, cv = _split_key_value(c_content)
                        index += 1
                        if cv == "":
                            if index < len(tokens) and tokens[index][0] > c_indent:
                                nested_val, index = _parse_block(index, tokens[index][0])
                                item_map[ck] = nested_val
                            else:
                                item_map[ck] = None
                        else:
                            item_map[ck] = _parse_scalar(cv)
                    items.append(item_map)
                else:
                    items.append(_parse_scalar(rest))
            return items, index

        mapping: dict[str, Any] = {}
        while index < len(tokens):
            indent, content = tokens[index]
            if indent < expected_indent:
                break
            if indent > expected_indent:
                raise ValueError(f"Unexpected mapping indentation at {content!r}")
            if content.startswith("- ") or content == "-":
                break
            key, val_raw = _split_key_value(content)
            index += 1
            if val_raw == "":
                if index < len(tokens) and tokens[index][0] > indent:
                    nested, index = _parse_block(index, tokens[index][0])
                    mapping[key] = nested
                else:
                    mapping[key] = None
            else:
                mapping[key] = _parse_scalar(val_raw)
        return mapping, index

    parsed, next_idx = _parse_block(0, tokens[0][0])
    if next_idx != len(tokens):
        raise ValueError(f"Unparsed trailing YAML tokens starting at {tokens[next_idx]!r}")
    if not isinstance(parsed, dict):
        raise ValueError("Top-level YAML ruling/frontmatter block must be a mapping.")
    return parsed


def _read_text_readonly(path: Path) -> str:
    """Strictly open source files in read-only text mode ('r')."""
    with path.open("r", encoding="utf-8") as handle:
        return handle.read()


def read_harness_last_pull(ai_harness_root: Path) -> tuple[str, str]:
    """Read .harness-last-pull strictly read-only and return (date_str, sha256)."""
    pull_path = (ai_harness_root / ".harness-last-pull").resolve()
    if not pull_path.is_file():
        raise FileNotFoundError(f"Missing read-only .harness-last-pull: {pull_path}")
    digest = sha256_file(pull_path)
    content = _read_text_readonly(pull_path).strip()
    return content, digest


def _extract_frontmatter(lines: list[str]) -> dict[str, Any]:
    if not lines or lines[0].strip() != "---":
        return {}
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            return parse_yaml_subset("\n".join(lines[1:idx]))
    return {}


def parse_rulings_markdown(
    path: Path,
    *,
    module: str,
    source_ref: str,
) -> ParsedModuleFile:
    """Strictly read-only parse a module rulings.md file into structured rulings."""
    resolved = path.resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"Missing read-only rulings file: {resolved}")

    digest = sha256_file(resolved)
    raw_text = _read_text_readonly(resolved)
    lines = raw_text.splitlines()
    frontmatter = _extract_frontmatter(lines)

    fm_sources: dict[str, dict[str, Any]] = {}
    for src in frontmatter.get("sources") or []:
        if isinstance(src, dict) and "id" in src:
            sid = str(src["id"])
            fm_sources[sid] = dict(sanitize_value(src))

    rulings: list[ParsedRuling] = []
    idx = 0
    while idx < len(lines):
        if _RULING_OPEN_RE.match(lines[idx]):
            start_line = idx + 1  # 1-based line number of opening ```ruling
            end_idx = None
            for cursor in range(idx + 1, len(lines)):
                if _FENCE_CLOSE_RE.match(lines[cursor]):
                    end_idx = cursor
                    break
            if end_idx is None:
                raise ValueError(f"Unclosed ```ruling block at {source_ref}:{start_line}")
            end_line = end_idx + 1  # 1-based line number of closing ```
            block_text = "\n".join(lines[idx + 1 : end_idx])
            data = parse_yaml_subset(block_text)

            scope = data.get("scope")
            if not isinstance(scope, dict):
                raise ValueError(f"Ruling at {source_ref}:{start_line} missing mapping 'scope'")

            ruling_id = sanitize_text(str(data.get("id", ""))).strip()
            ruling_module = sanitize_text(str(scope.get("module", module))).strip()
            area = sanitize_text(str(scope.get("area", ""))).strip()
            builds_raw = scope.get("builds")
            builds = sanitize_text(str(builds_raw)).strip() if builds_raw is not None else None
            effective_date = sanitize_text(str(data.get("effective_date", ""))).strip()
            sources_list = tuple(str(s) for s in (data.get("sources") or []))
            status = sanitize_text(str(data.get("status", ""))).strip()
            superseded_raw = data.get("superseded_by")
            superseded_by = (
                sanitize_text(str(superseded_raw)).strip() if superseded_raw is not None else None
            )
            review_impact = sanitize_text(str(data.get("review_impact", ""))).strip()
            statement = sanitize_text(str(data.get("statement", ""))).strip()

            source_details = tuple(
                fm_sources[sid] if sid in fm_sources else {"id": sid, "missing_in_frontmatter": True}
                for sid in sources_list
            )

            rulings.append(
                ParsedRuling(
                    id=ruling_id,
                    module=ruling_module,
                    area=area,
                    builds=builds,
                    effective_date=effective_date,
                    sources=sources_list,
                    status=status,
                    superseded_by=superseded_by,
                    review_impact=review_impact,
                    statement=statement,
                    source_ref=source_ref,
                    source_line_start=start_line,
                    source_line_end=end_line,
                    source_sha256=digest,
                    source_details=source_details,
                )
            )
            idx = end_idx + 1
        else:
            idx += 1

    return ParsedModuleFile(
        module=module,
        source_ref=source_ref,
        source_sha256=digest,
        line_count=len(lines),
        rulings=tuple(rulings),
        frontmatter_sources=fm_sources,
    )


def load_all_rulings(
    *,
    repo_root: Path | None = None,
    ai_harness_root: Path | None = None,
    strict: bool = True,
) -> tuple[list[ParsedModuleFile], str, str, list[str]]:
    """Load m08 + m09 rulings and .harness-last-pull strictly read-only.

    Returns (parsed_modules, harness_last_pull, last_pull_sha256, anomalies).
    When strict=True, raises ValueError if any count or draft-status assertion fails.
    """
    resolved_ai = (
        Path(ai_harness_root).expanduser().resolve()
        if ai_harness_root is not None
        else registry.resolve_root("ai-harness", repo_root=repo_root)
    )
    harness_last_pull, last_pull_sha256 = read_harness_last_pull(resolved_ai)

    anomalies: list[str] = []
    parsed_modules: list[ParsedModuleFile] = []
    seen_ids: set[str] = set()

    for module, rel_path, expected_count in MODULE_SPECS:
        full_path = (resolved_ai / rel_path).resolve()
        source_ref = f"@ai-harness/{rel_path}"
        parsed = parse_rulings_markdown(full_path, module=module, source_ref=source_ref)
        parsed_modules.append(parsed)

        if len(parsed.rulings) != expected_count:
            anomalies.append(
                f"Module {module}: expected {expected_count} rulings, found {len(parsed.rulings)}"
            )

        for ruling in parsed.rulings:
            if ruling.id in seen_ids:
                anomalies.append(f"Duplicate ruling id: {ruling.id!r}")
            seen_ids.add(ruling.id)
            if ruling.module != module:
                anomalies.append(
                    f"Ruling {ruling.id}: scope.module {ruling.module!r} != expected {module!r}"
                )
            if ruling.status != DRAFT_STATUS:
                anomalies.append(
                    f"Ruling {ruling.id}: status must be {DRAFT_STATUS!r}, got {ruling.status!r}"
                )

    total_count = sum(len(m.rulings) for m in parsed_modules)
    if total_count != EXPECTED_TOTAL_COUNT:
        anomalies.append(
            f"Total rulings count mismatch: expected {EXPECTED_TOTAL_COUNT}, found {total_count}"
        )
    if harness_last_pull != EXPECTED_HARNESS_LAST_PULL:
        anomalies.append(
            f".harness-last-pull mismatch: expected {EXPECTED_HARNESS_LAST_PULL!r}, "
            f"found {harness_last_pull!r}"
        )

    if strict and anomalies:
        raise ValueError("Ruling audit assertion failed: " + "; ".join(anomalies))

    return parsed_modules, harness_last_pull, last_pull_sha256, anomalies
