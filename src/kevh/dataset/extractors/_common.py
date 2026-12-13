"""Shared deterministic helpers for the 11 L1 node extractors."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import re
from typing import Any, Callable, Mapping, Sequence

from kevh import secrets
from kevh.dataset.leakage import (
    DEFAULT_SHINGLE_K,
    char_shingles,
    jaccard_similarity,
    normalize_for_similarity,
    render_state_for_dedup,
)
from kevh.dataset.schema import SourceDoc, build_sample
from kevh.dataset.sources import TextUnit, extract_units_for_doc

DEFAULT_SPLIT_BUDGET: dict[str, int] = {
    "golden": 44,
    "train": 24,
    "val": 12,
}

# Strict intra/inter-split deduplication margin below the 0.80 leakage gate.
SELECTION_DEDUP_THRESHOLD = 0.72


@dataclass(frozen=True)
class CandidateSample:
    """A candidate sample whose label was computed purely deterministically from its content."""

    state: dict[str, Any]
    label: str
    case_kind: str
    rule_id: str
    source_ref: str
    source_sha256: str
    scenario_group_id: str
    decision_core: str
    source_role: str
    unit_key: str


_METADATA_HEADER_LINE_RE = re.compile(
    r"^\s*(?:章節標題|章節|來源|行號|section_heading|source_ref|source_lines)\s*[:：]",
    re.IGNORECASE,
)


def strip_metadata_headers(text: str) -> str:
    """Remove provenance/metadata prefix lines so classifiers focus strictly on task body."""
    kept = [line for line in text.splitlines() if not _METADATA_HEADER_LINE_RE.match(line)]
    return "\n".join(kept).strip()


_ASCII_WORD_CHAR_RE = re.compile(r"[a-z0-9_]")
_CAMEL_SPLIT_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_IDENT_RUN_RE = re.compile(r"[A-Za-z0-9_]+")


def expand_code_identifiers(text: str) -> str:
    """Append camelCase/snake_case sub-word tokens beside multi-part code identifiers.

    Single lowercase English words (e.g., ``builds``, ``pattern``, ``block``) remain untouched
    so ASCII word-boundary matching never falsely triggers on internal substrings (e.g., ``ui``
    inside ``builds`` or ``att`` inside ``pattern``), while JS identifiers such as ``saveClaim``
    or ``_m09BusyRetryLockKey_`` expose whole sub-words (``save``, ``claim``, ``busy``, ``retry``,
    ``lock``) alongside the original full identifier (``lockKey``).
    """

    def _expand(match: re.Match[str]) -> str:
        tok = match.group(0)
        parts: list[str] = []
        for seg in tok.split("_"):
            if not seg:
                continue
            parts.extend(_CAMEL_SPLIT_RE.sub(" ", seg).split())
        if len(parts) > 1 or (len(parts) == 1 and parts[0] != tok):
            return f"{tok} {' '.join(parts)}"
        return tok

    return _IDENT_RUN_RE.sub(_expand, text)


@lru_cache(maxsize=512)
def _compile_keyword_pattern(kw_lower: str) -> re.Pattern[str] | None:
    """Compile a boundary-aware regex for keywords touching ASCII word/symbol characters.

    - Pure ASCII words or phrases starting/ending with ``[a-z0-9_]`` require ASCII word
      boundaries ``(?<![a-z0-9_])`` / ``(?![a-z0-9_])``, allowing adjacent CJK characters
      (e.g., ``修改UI按鈕`` matches ``ui``) while blocking intra-word substrings (e.g.,
      ``builds`` never matches ``ui``).
    - Intentional underscore-terminated prefixes (e.g., ``M09_CWR2_``) enforce only the
      left boundary ``(?<![a-z0-9_])``.
    - CLI flags starting with ``-`` (e.g., ``--mode``) enforce ``(?<![a-z0-9_-])`` on the
      left and ``(?![a-z0-9_-])`` on the right when ending with an ASCII word char.
    - File extensions starting with ``.`` (e.g., ``.md``) enforce ``(?![a-z0-9_])`` on the
      right so ``.md`` matches ``README.md`` but not ``README.mdx``.
    - Pure CJK/non-ASCII keywords return ``None`` for direct substring lookup.
    """
    if not kw_lower:
        return None
    starts_word = bool(_ASCII_WORD_CHAR_RE.match(kw_lower[0]))
    ends_word = bool(_ASCII_WORD_CHAR_RE.match(kw_lower[-1]))

    if kw_lower.endswith("_") and starts_word:
        return re.compile(r"(?<![a-z0-9_])" + re.escape(kw_lower))
    if kw_lower.startswith("-"):
        right = r"(?![a-z0-9_-])" if ends_word else ""
        return re.compile(r"(?<![a-z0-9_-])" + re.escape(kw_lower) + right)
    if kw_lower.startswith("."):
        right = r"(?![a-z0-9_])" if ends_word else ""
        return re.compile(re.escape(kw_lower) + right)
    if starts_word or ends_word:
        left = r"(?<![a-z0-9_])" if starts_word else ""
        right = r"(?![a-z0-9_])" if ends_word else ""
        return re.compile(left + re.escape(kw_lower) + right)
    return None


def keyword_hits(
    text: str,
    keywords: Sequence[str],
    *,
    split_identifiers: bool = False,
) -> list[str]:
    """Return deterministically sorted keywords found (case-insensitive, ASCII-word-bounded) in text."""
    target = expand_code_identifiers(text) if split_identifiers else text
    lower = target.lower()
    hits: set[str] = set()
    for kw in keywords:
        kl = kw.lower()
        if not kl:
            continue
        pat = _compile_keyword_pattern(kl)
        if pat is None:
            if kl in lower:
                hits.add(kw)
        elif pat.search(lower):
            hits.add(kw)
    return sorted(hits)


def regex_any(text: str, patterns: Sequence[str]) -> bool:
    """Return True if any regex pattern matches text."""
    return any(re.search(pat, text, flags=re.MULTILINE) for pat in patterns)


def make_unit_key(unit: TextUnit) -> str:
    """Stable unique key identifying a real excerpt within a source file."""
    return f"{unit.source_sha256[:12]}:L{unit.start_line}-L{unit.end_line}"


def make_scenario_group_id(
    node_id: str,
    split: str,
    unit: TextUnit,
    extra: str = "",
) -> str:
    """Build a deterministic, content-derived scenario group ID independent of `split`.

    `split` is kept only for call-site compatibility and is intentionally excluded from
    both the hash input and returned identifier so identical content placed in different
    splits resolves to the exact same `scenario_group_id` and is caught by `leakage.py`.
    """
    del split, extra
    norm_content = normalize_for_similarity(f"{unit.title}\n{unit.text}")
    digest_input = f"{node_id}:{norm_content}"
    short_hash = hashlib.sha256(digest_input.encode("utf-8")).hexdigest()[:12]
    return f"{node_id}:grp:{short_hash}"


def _shingle_pair(candidate: CandidateSample) -> tuple[frozenset[str], frozenset[str]]:
    core_norm = normalize_for_similarity(candidate.decision_core)
    state_norm = normalize_for_similarity(render_state_for_dedup(candidate.state))
    return (
        char_shingles(core_norm, k=DEFAULT_SHINGLE_K),
        char_shingles(state_norm, k=DEFAULT_SHINGLE_K),
    )


def _is_too_similar(
    cand_core: frozenset[str],
    cand_state: frozenset[str],
    accepted: Sequence[tuple[frozenset[str], frozenset[str]]],
    threshold: float = SELECTION_DEDUP_THRESHOLD,
) -> bool:
    if not cand_core or not cand_state:
        return True
    for acc_core, acc_state in accepted:
        if jaccard_similarity(cand_core, acc_core) >= threshold:
            return True
        if jaccard_similarity(cand_state, acc_state) >= threshold:
            return True
    return False


def _interleave_by_source(items: Sequence[CandidateSample]) -> list[CandidateSample]:
    """Order candidates deterministically while interleaving across distinct source files."""
    by_src: dict[str, list[CandidateSample]] = defaultdict(list)
    for item in items:
        by_src[item.source_ref].append(item)
    src_keys = sorted(by_src.keys())
    ordered: list[CandidateSample] = []
    pos = 0
    while True:
        added = False
        for src in src_keys:
            bucket = by_src[src]
            if pos < len(bucket):
                ordered.append(bucket[pos])
                added = True
        if not added:
            break
        pos += 1
    return ordered


def _evenly_ordered(items: Sequence[CandidateSample]) -> list[CandidateSample]:
    """Deterministically spread selection order across the full list (stride order)."""
    n = len(items)
    if n <= 2:
        return list(items)
    # Deterministic bit-reversal / Golden-ratio-like stride visiting spread indices first
    visited: set[int] = set()
    result: list[CandidateSample] = []
    step = max(1, n // 7)
    for offset in range(step):
        for i in range(offset, n, step):
            if i not in visited:
                visited.add(i)
                result.append(items[i])
    return result


def select_stratified_samples(
    *,
    node_id: str,
    primitive: str,
    docs: Sequence[SourceDoc],
    node_meta: Mapping[str, Any],
    question_spec: Mapping[str, Mapping[str, Any]],
    build_candidates_fn: Callable[[Sequence[TextUnit], str], Sequence[CandidateSample]],
    split_budget: Mapping[str, int] | None = None,
    max_chars: int = 400,
    preferred_buckets: Sequence[tuple[str, str]] | None = None,
    secret_patterns: Sequence[secrets.SecretPattern] | None = None,
) -> list[dict[str, Any]]:
    """Build stratified samples strictly from naturally-classified real source candidates.

    Labels are NEVER overridden by index or split: `build_candidates_fn` classifies every
    real source excerpt (or query+excerpt pair) purely from its content, and this selector
    picks balanced quotas across natural `(label, case_kind)` buckets while enforcing
    strict cross-split and intra-split deduplication on both `decision_core` and full `state`.
    """
    budget = dict(DEFAULT_SPLIT_BUDGET if split_budget is None else split_budget)
    patterns = secrets.load_patterns() if secret_patterns is None else list(secret_patterns)

    docs_by_split: dict[str, list[SourceDoc]] = {"golden": [], "train": [], "val": []}
    for doc in docs:
        docs_by_split.setdefault(doc.split, []).append(doc)

    all_samples: list[dict[str, Any]] = []
    accepted_shingles: list[tuple[frozenset[str], frozenset[str]]] = []

    for split in ("golden", "train", "val"):
        target = int(budget.get(split, 0))
        if target <= 0:
            continue
        split_docs = docs_by_split.get(split, [])
        if not split_docs:
            raise ValueError(f"Extractor {node_id} has 0 source docs for split {split!r}")

        units: list[TextUnit] = []
        for doc in split_docs:
            units.extend(extract_units_for_doc(doc, max_chars=max_chars))
        if not units:
            raise ValueError(f"Extractor {node_id} produced 0 source units for split {split!r}")

        candidates = list(build_candidates_fn(units, split))
        if not candidates:
            raise ValueError(f"Extractor {node_id} produced 0 valid candidates for split {split!r}")

        by_bucket: dict[tuple[str, str], list[CandidateSample]] = defaultdict(list)
        for cand in candidates:
            by_bucket[(cand.label, cand.case_kind)].append(cand)

        if preferred_buckets:
            bucket_order = [b for b in preferred_buckets if b in by_bucket]
            for b in sorted(by_bucket.keys()):
                if b not in bucket_order:
                    bucket_order.append(b)
        else:
            bucket_order = sorted(by_bucket.keys())

        queues: dict[tuple[str, str], list[CandidateSample]] = {
            b: _evenly_ordered(_interleave_by_source(by_bucket[b])) for b in bucket_order
        }
        cursors: dict[tuple[str, str], int] = {b: 0 for b in bucket_order}

        chosen: list[CandidateSample] = []
        used_units: set[str] = set()

        # Round-robin across natural (label, case_kind) buckets to preserve label/case diversity
        while len(chosen) < target:
            progressed = False
            for b in bucket_order:
                if len(chosen) >= target:
                    break
                q = queues[b]
                while cursors[b] < len(q):
                    cand = q[cursors[b]]
                    cursors[b] += 1
                    if cand.unit_key in used_units:
                        continue
                    c_core, c_state = _shingle_pair(cand)
                    if _is_too_similar(c_core, c_state, accepted_shingles):
                        continue
                    used_units.add(cand.unit_key)
                    accepted_shingles.append((c_core, c_state))
                    chosen.append(cand)
                    progressed = True
                    break
            if not progressed:
                break

        if len(chosen) < target:
            raise ValueError(
                f"Extractor {node_id} split {split!r} selected {len(chosen)} < target {target} "
                f"distinct deduplicated candidates."
            )

        for idx, cand in enumerate(chosen, start=1):
            sample_id = f"{node_id}-{split}-{idx:03d}"
            all_samples.append(
                build_sample(
                    sample_id=sample_id,
                    node_id=node_id,
                    primitive=primitive,
                    state=cand.state,
                    questions=question_spec,
                    label=cand.label,
                    split=split,
                    source_ref=cand.source_ref,
                    source_sha256=cand.source_sha256,
                    case_kind=cand.case_kind,
                    rule_id=cand.rule_id,
                    scenario_group_id=cand.scenario_group_id,
                    decision_core=cand.decision_core,
                    source_role=cand.source_role,
                    node_meta=node_meta,
                    secret_patterns=patterns,
                )
            )

    return all_samples
