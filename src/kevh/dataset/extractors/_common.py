"""Shared deterministic helpers for the 11 L1 node extractors."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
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


def keyword_hits(text: str, keywords: Sequence[str]) -> list[str]:
    """Return deterministically sorted keywords found (case-insensitive) in text."""
    lower = text.lower()
    return sorted({kw for kw in keywords if kw.lower() in lower})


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
