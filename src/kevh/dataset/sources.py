"""Read-only source loader and structural excerpt helpers for M4 extractors."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Mapping, Sequence

from kevh import registry
from kevh.dataset.schema import SourceDoc, sanitize_text, sha256_file

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_JS_FUNC_RE = re.compile(r"^\s*(?:async\s+)?function\s+([A-Za-z0-9_$]+)\s*\(")
_PY_DEF_RE = re.compile(r"^\s*def\s+([A-Za-z0-9_]+)\s*\(")
_SH_FUNC_RE = re.compile(r"^\s*(?:function\s+)?([A-Za-z0-9_-]+)\s*\(\)\s*\{")


@dataclass(frozen=True)
class TextUnit:
    """A bounded, sanitized real excerpt taken from a read-only source file."""

    title: str
    start_line: int
    end_line: int
    text: str
    source_ref: str
    source_sha256: str
    split: str


def load_source_docs(
    source_specs: Sequence[tuple[str, str, str]],
    *,
    repo_root: Path | None = None,
    root_overrides: Mapping[str, Path] | None = None,
) -> list[SourceDoc]:
    """Load read-only source files resolved via config/roots.json (never writes to sources)."""
    docs: list[SourceDoc] = []
    for alias, rel_path, split in source_specs:
        if root_overrides is not None:
            if alias in root_overrides:
                base = Path(root_overrides[alias]).expanduser().resolve()
            elif alias.replace("_", "-") in root_overrides:
                base = Path(root_overrides[alias.replace("_", "-")]).expanduser().resolve()
            elif alias.replace("-", "_") in root_overrides:
                base = Path(root_overrides[alias.replace("-", "_")]).expanduser().resolve()
            else:
                base = registry.resolve_root(alias, repo_root=repo_root)
        else:
            base = registry.resolve_root(alias, repo_root=repo_root)
        full_path = (base / rel_path).resolve()
        if not full_path.is_file():
            raise FileNotFoundError(
                f"Read-only source missing for @{alias}/{rel_path}: {full_path}"
            )
        digest = sha256_file(full_path)
        raw_text = full_path.read_text(encoding="utf-8", errors="replace")
        lines = tuple(raw_text.splitlines())
        docs.append(
            SourceDoc(
                alias=alias,
                rel_path=rel_path,
                source_ref=f"@{alias}/{rel_path}",
                source_sha256=digest,
                split=split,
                text=raw_text,
                lines=lines,
            )
        )
    return docs


def extract_markdown_units(
    doc: SourceDoc,
    *,
    max_chars: int = 420,
    min_chars: int = 48,
) -> list[TextUnit]:
    """Slice a Markdown file into distinct sanitized paragraph/bullet/table/section units."""
    units: list[TextUnit] = []
    current_heading = Path(doc.rel_path).stem
    in_frontmatter = False
    in_code_block = False
    buf_lines: list[str] = []
    buf_start = 1

    def flush(end_line: int) -> None:
        nonlocal buf_lines
        if not buf_lines:
            return
        joined = sanitize_text("\n".join(buf_lines).strip())
        buf_lines = []
        if len(joined) < min_chars:
            return
        clipped = joined[:max_chars].strip()
        if len(clipped) < min_chars:
            return
        units.append(
            TextUnit(
                title=sanitize_text(current_heading)[:100],
                start_line=buf_start,
                end_line=end_line,
                text=clipped,
                source_ref=doc.source_ref,
                source_sha256=doc.source_sha256,
                split=doc.split,
            )
        )

    for idx, raw_line in enumerate(doc.lines, start=1):
        stripped = raw_line.strip()
        if idx == 1 and stripped == "---":
            in_frontmatter = True
            continue
        if in_frontmatter:
            if stripped == "---":
                in_frontmatter = False
            continue
        if stripped.startswith("```"):
            in_code_block = not in_code_block
            if not in_code_block:
                flush(idx)
            continue

        heading_match = None if in_code_block else _HEADING_RE.match(stripped)
        if heading_match:
            flush(idx - 1)
            current_heading = heading_match.group(2).strip()
            buf_start = idx + 1
            continue

        if not stripped:
            flush(idx - 1)
            buf_start = idx + 1
            continue

        # Split dense markdown tables or bullet lists into distinct items so we get fine-grained units
        if (
            not in_code_block
            and buf_lines
            and (
                (stripped.startswith("|") and not set(stripped) <= {"|", "-", ":", " "})
                or stripped.startswith("- ")
                or stripped.startswith("* ")
                or re.match(r"^\d+\.\s+", stripped)
            )
            and len("\n".join(buf_lines)) >= 90
        ):
            flush(idx - 1)
            buf_start = idx

        if not buf_lines:
            buf_start = idx
        buf_lines.append(raw_line)
        if len("\n".join(buf_lines)) >= max_chars:
            flush(idx)
            buf_start = idx + 1

    flush(len(doc.lines))
    return units


def extract_code_units(
    doc: SourceDoc,
    *,
    window_lines: int = 16,
    max_chars: int = 440,
    min_chars: int = 110,
) -> list[TextUnit]:
    """Slice JS/HTML/Python/Shell files into distinct function/block excerpts."""
    units: list[TextUnit] = []
    lines = doc.lines
    total = len(lines)
    if total == 0:
        return units

    anchors: list[tuple[int, str]] = []
    for idx, line in enumerate(lines, start=1):
        m = _JS_FUNC_RE.match(line) or _PY_DEF_RE.match(line) or _SH_FUNC_RE.match(line)
        if m:
            anchors.append((idx, m.group(1)))

    anchor_covered_end: dict[int, int] = {}
    if len(anchors) >= 8:
        for pos, (start_line, fn_name) in enumerate(anchors):
            next_start = anchors[pos + 1][0] - 1 if pos + 1 < len(anchors) else total
            end_line = min(next_start, start_line + window_lines - 1)
            # Include up to 2 preceding comment lines for authentic context
            ctx_start = max(1, start_line - 2)
            snippet = sanitize_text("\n".join(lines[ctx_start - 1 : end_line]).strip())
            if len(snippet) >= min_chars:
                fit_end = ctx_start - 1
                fit_buf: list[str] = []
                for line_no in range(ctx_start, end_line + 1):
                    fit_buf.append(lines[line_no - 1])
                    if len(sanitize_text("\n".join(fit_buf).strip())) > max_chars:
                        break
                    fit_end = line_no
                if fit_end < ctx_start:
                    fit_end = ctx_start
                anchor_covered_end[ctx_start] = max(
                    anchor_covered_end.get(ctx_start, 0),
                    fit_end,
                )
                units.append(
                    TextUnit(
                        title=sanitize_text(fn_name)[:100],
                        start_line=ctx_start,
                        end_line=end_line,
                        text=snippet[:max_chars].strip(),
                        source_ref=doc.source_ref,
                        source_sha256=doc.source_sha256,
                        split=doc.split,
                    )
                )

    if len(units) < 24:
        # Complement with non-overlapping character-budgeted windows for files without enough named functions
        start = 1
        prev_overflowed = False
        while start <= total:
            covered_ends = [
                end for s, end in anchor_covered_end.items() if s <= start <= end
            ]
            if covered_ends:
                prev_overflowed = False
                start = max(start + 1, max(covered_ends) + 1)
                continue
            max_end = min(total, start + window_lines - 1)
            buf: list[str] = []
            consumed_end = start - 1
            overflowed = False
            stopped_at_anchor = False
            for line_no in range(start, max_end + 1):
                if line_no in anchor_covered_end:
                    stopped_at_anchor = True
                    break
                candidate_san = sanitize_text("\n".join(buf + [lines[line_no - 1]]).strip())
                if buf and len(candidate_san) > max_chars:
                    overflowed = True
                    break
                buf.append(lines[line_no - 1])
                consumed_end = line_no
                if len(candidate_san) >= max_chars:
                    if line_no < max_end or len(candidate_san) > max_chars:
                        overflowed = True
                    break
            if consumed_end < start:
                consumed_end = start
                buf = [lines[start - 1]]
            while (
                not overflowed
                and not stopped_at_anchor
                and consumed_end < total
                and len(sanitize_text("\n".join(buf).strip())) < min_chars
            ):
                next_line_no = consumed_end + 1
                if next_line_no in anchor_covered_end:
                    stopped_at_anchor = True
                    break
                candidate_san = sanitize_text("\n".join(buf + [lines[next_line_no - 1]]).strip())
                if buf and len(candidate_san) > max_chars:
                    overflowed = True
                    break
                buf.append(lines[next_line_no - 1])
                consumed_end = next_line_no
                if len(candidate_san) >= max_chars:
                    if next_line_no < total or len(candidate_san) > max_chars:
                        overflowed = True
                    break
            snippet = sanitize_text("\n".join(buf).strip())[:max_chars].strip()
            if (
                len(snippet) >= min_chars
                or ((prev_overflowed or overflowed or stopped_at_anchor) and bool(snippet))
                or (consumed_end == total and bool(units) and bool(snippet))
            ):
                units.append(
                    TextUnit(
                        title=f"{Path(doc.rel_path).name}:L{start}-L{consumed_end}",
                        start_line=start,
                        end_line=consumed_end,
                        text=snippet,
                        source_ref=doc.source_ref,
                        source_sha256=doc.source_sha256,
                        split=doc.split,
                    )
                )
            prev_overflowed = overflowed
            start = consumed_end + 1
    return units


def extract_units_for_doc(doc: SourceDoc, *, max_chars: int = 420) -> list[TextUnit]:
    """Dispatch extraction by file extension while preserving line provenance."""
    lower = doc.rel_path.lower()
    if lower.endswith(".md") or lower.endswith(".txt"):
        return extract_markdown_units(doc, max_chars=max_chars)
    return extract_code_units(doc, max_chars=max_chars)


def sample_evenly(units: Sequence[TextUnit], target: int) -> list[TextUnit]:
    """Deterministically select up to `target` evenly spaced units from `units`."""
    if target <= 0 or not units:
        return []
    if len(units) <= target:
        return list(units)
    if target == 1:
        return [units[0]]
    chosen: list[TextUnit] = []
    used: set[int] = set()
    step = (len(units) - 1) / float(target - 1)
    for i in range(target):
        idx = int(round(i * step))
        while idx in used and idx + 1 < len(units):
            idx += 1
        if idx not in used:
            used.add(idx)
            chosen.append(units[idx])
    return chosen


def collect_split_units(
    docs: Sequence[SourceDoc],
    *,
    per_split_budget: Mapping[str, int],
    max_chars: int = 420,
    priority_terms: Sequence[str] = (),
) -> dict[str, list[TextUnit]]:
    """Collect balanced, non-overlapping real excerpts per split across each split's source files."""
    docs_by_split: dict[str, list[SourceDoc]] = {"golden": [], "train": [], "val": []}
    for doc in docs:
        docs_by_split.setdefault(doc.split, []).append(doc)

    lower_terms = tuple(t.lower() for t in priority_terms)
    result: dict[str, list[TextUnit]] = {}
    for split, target_total in per_split_budget.items():
        split_docs = docs_by_split.get(split, [])
        if not split_docs:
            result[split] = []
            continue
        raw_per_doc = [extract_units_for_doc(doc, max_chars=max_chars) for doc in split_docs]
        counts = [min(len(u), max(1, target_total // len(split_docs))) for u in raw_per_doc]
        deficit = target_total - sum(counts)
        idx = 0
        guard = 0
        while deficit > 0 and guard < 10000:
            guard += 1
            i = idx % len(raw_per_doc)
            if counts[i] < len(raw_per_doc[i]):
                counts[i] += 1
                deficit -= 1
            elif all(counts[j] >= len(raw_per_doc[j]) for j in range(len(raw_per_doc))):
                break
            idx += 1

        selected: list[TextUnit] = []
        for units, quota in zip(raw_per_doc, counts):
            if lower_terms and len(units) > quota:
                prioritized = [
                    u
                    for u in units
                    if any(t in u.title.lower() or t in u.text.lower() for t in lower_terms)
                ]
                prioritized_set = set(prioritized)
                rest = [u for u in units if u not in prioritized_set]
                pri_quota = min(len(prioritized), max(1, quota // 2))
                rem_quota = quota - pri_quota
                picked = sample_evenly(prioritized, pri_quota) + sample_evenly(rest, rem_quota)
                selected.extend(picked[:quota])
            else:
                selected.extend(sample_evenly(units, quota))
        result[split] = selected
    return result
