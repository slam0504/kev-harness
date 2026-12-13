"""Cross-split source_sha256, scenario_group_id, full-state, and decision-core leakage detection."""

from __future__ import annotations

from collections import defaultdict
import json
import math
import re
from typing import Any, Mapping, Sequence

DEFAULT_NEAR_DUP_THRESHOLD = 0.80
DEFAULT_SHINGLE_K = 5

_WHITESPACE_AND_PUNCT_RE = re.compile(
    r"[\s`*_~>|#\[\](){}<>.,;:!?\"'，。、；：！？「」『』（）【】\-—–/\\]+"
)

# Fields inside `state` that represent background/provenance/task boilerplate rather than
# a separate synthetic decision scenario. When a sample carries an explicit scenario/proposal
# field alongside `source_excerpt`, stripping these keys isolates the core decision text.
_BACKGROUND_OR_BOILERPLATE_KEYS: frozenset[str] = frozenset(
    {
        "source_excerpt",
        "source_lines",
        "sample_index",
        "section_heading",
        "function_or_block",
        "node_task",
        "precheck_note",
        "l0_ruling_lock",
        "l0_ruling_status",
        "l0_flattened",
        "l0_detected_signals",
        "l0_risk_signals",
        "l0_safe_signals",
        "l0_normative_keywords",
        "l0_behavior_signals",
        "l0_high_risk_signals",
        "l0_draft_signals",
        "l0_ux_change_signals",
        "l0_escalation_signals",
        "l0_code_signals",
        "l0_matched_terms",
        "l0_matched_symbols",
        "matched_skill_keywords",
    }
)

_EXPLICIT_SCENARIO_KEYS: tuple[str, ...] = (
    "candidate_finding_summary",
    "change_proposal",
    "finding_proposal",
    "issue_summary",
    "workflow_scenario",
    "diff_summary",
    "slice_scope_summary",
    "change_classification_context",
    "task_framing",
    "user_request",
    "rag_query",
    "target_bdd_scenario",
)


def render_state_for_dedup(state: Any) -> str:
    """Deterministically flatten a sample's state field into comparable text."""
    if isinstance(state, str):
        return state
    if isinstance(state, Mapping):
        parts: list[str] = []
        for key in sorted(state.keys()):
            # Exclude provenance line numbers so two identical texts from different lines still get caught
            if key in {"source_lines", "sample_index"}:
                continue
            parts.append(f"{key}:{render_state_for_dedup(state[key])}")
        return "\n".join(parts)
    if isinstance(state, list):
        return "\n".join(render_state_for_dedup(item) for item in state)
    return str(state)


def extract_decision_core_views(sample: Mapping[str, Any]) -> list[tuple[str, str]]:
    """Return comparable `(view_name, text)` representations of a sample's decision core.

    This inspects BOTH:
    1. Explicit top-level `decision_core` (when provided by M4 extractors), AND
    2. Explicit scenario/proposal/finding/query sub-fields inside `state` stripped of
       `source_excerpt` and boilerplate metadata — catching "same judgment scenario +
       different attached source excerpt" leakage even when full-state Jaccard < 0.80.
    """
    views: list[tuple[str, str]] = []
    explicit_core = sample.get("decision_core")
    if isinstance(explicit_core, str) and explicit_core.strip():
        views.append(("decision_core", explicit_core.strip()))

    state = sample.get("state")
    if isinstance(state, Mapping):
        # Extract explicit scenario/proposal/query fields isolated from background source_excerpt
        explicit_parts: list[str] = []
        for key in _EXPLICIT_SCENARIO_KEYS:
            val = state.get(key)
            if isinstance(val, str) and val.strip():
                explicit_parts.append(f"{key}:{val.strip()}")
        if explicit_parts:
            views.append(("state_scenario_fields", "\n".join(explicit_parts)))

        # Also if no explicit `decision_core` was set, fall back to non-background state fields
        if not views:
            stripped_parts: list[str] = []
            for key in sorted(state.keys()):
                if key in _BACKGROUND_OR_BOILERPLATE_KEYS:
                    continue
                val = state[key]
                rendered = render_state_for_dedup(val).strip()
                if rendered:
                    stripped_parts.append(f"{key}:{rendered}")
            if stripped_parts:
                views.append(("state_stripped", "\n".join(stripped_parts)))
            else:
                fallback = render_state_for_dedup(state).strip()
                if fallback:
                    views.append(("state_fallback", fallback))
    elif not views:
        fallback = render_state_for_dedup(state).strip()
        if fallback:
            views.append(("state_fallback", fallback))

    return views


def normalize_for_similarity(text: str) -> str:
    """Normalize text for exact and n-gram shingle near-duplicate comparisons."""
    return _WHITESPACE_AND_PUNCT_RE.sub("", text.lower())


def char_shingles(normalized_text: str, k: int = DEFAULT_SHINGLE_K) -> frozenset[str]:
    """Return character k-gram shingles (works uniformly across Traditional Chinese and English)."""
    if not normalized_text:
        return frozenset()
    if len(normalized_text) <= k:
        return frozenset({normalized_text})
    return frozenset(normalized_text[i : i + k] for i in range(len(normalized_text) - k + 1))


def jaccard_similarity(a: frozenset[str], b: frozenset[str]) -> float:
    """Exact Jaccard similarity |A ∩ B| / |A ∪ B| in [0.0, 1.0]."""
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a) + len(b) - inter
    return inter / float(union) if union else 0.0


def check_source_hash_leakage(samples: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Verify zero source_sha256 overlap across splits (globally and per-node)."""
    global_hash_splits: dict[str, set[str]] = defaultdict(set)
    per_node_hash_splits: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))

    for sample in samples:
        digest = str(sample.get("source_sha256", ""))
        split = str(sample.get("split", ""))
        node_id = str(sample.get("node_id", ""))
        if digest and split:
            global_hash_splits[digest].add(split)
            if node_id:
                per_node_hash_splits[node_id][digest].add(split)

    global_overlaps = [
        {"source_sha256": digest, "splits": sorted(splits)}
        for digest, splits in sorted(global_hash_splits.items())
        if len(splits) > 1
    ]

    per_node_overlaps: dict[str, list[dict[str, Any]]] = {}
    per_node_overlap_count = 0
    for node_id, mapping in sorted(per_node_hash_splits.items()):
        leaks = [
            {"source_sha256": digest, "splits": sorted(splits)}
            for digest, splits in sorted(mapping.items())
            if len(splits) > 1
        ]
        if leaks:
            per_node_overlaps[node_id] = leaks
            per_node_overlap_count += len(leaks)

    return {
        "ok": len(global_overlaps) == 0 and per_node_overlap_count == 0,
        "global_overlap_count": len(global_overlaps),
        "global_overlaps": global_overlaps,
        "per_node_overlap_count": per_node_overlap_count,
        "per_node_overlaps": per_node_overlaps,
    }


def check_scenario_group_leakage(samples: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Verify zero scenario_group_id overlap across splits (globally and per-node)."""
    global_group_splits: dict[str, set[str]] = defaultdict(set)
    per_node_group_splits: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))

    for sample in samples:
        group_id = str(sample.get("scenario_group_id", "")).strip()
        split = str(sample.get("split", ""))
        node_id = str(sample.get("node_id", ""))
        if group_id and split:
            global_group_splits[group_id].add(split)
            if node_id:
                per_node_group_splits[node_id][group_id].add(split)

    global_overlaps = [
        {"scenario_group_id": gid, "splits": sorted(splits)}
        for gid, splits in sorted(global_group_splits.items())
        if len(splits) > 1
    ]

    per_node_overlaps: dict[str, list[dict[str, Any]]] = {}
    per_node_overlap_count = 0
    for node_id, mapping in sorted(per_node_group_splits.items()):
        leaks = [
            {"scenario_group_id": gid, "splits": sorted(splits)}
            for gid, splits in sorted(mapping.items())
            if len(splits) > 1
        ]
        if leaks:
            per_node_overlaps[node_id] = leaks
            per_node_overlap_count += len(leaks)

    return {
        "ok": len(global_overlaps) == 0 and per_node_overlap_count == 0,
        "global_overlap_count": len(global_overlaps),
        "global_overlaps": global_overlaps,
        "per_node_overlap_count": per_node_overlap_count,
        "per_node_overlaps": per_node_overlaps,
    }


def _detect_cross_split_text_duplicates(
    records: Sequence[tuple[str, str, str, str, str]],
    *,
    threshold: float,
    shingle_k: int,
) -> dict[str, Any]:
    """Run exact + AllPairs prefix-filtered Jaccard cross-split duplicate check on `(sample_id, node_id, split, view, text)`."""
    if not 0.0 < threshold <= 1.0:
        raise ValueError(f"threshold must be in (0, 1], got {threshold!r}")

    prepared: list[tuple[int, str, str, str, str, str, frozenset[str], tuple[str, ...]]] = []
    exact_buckets: dict[str, list[int]] = defaultdict(list)

    for idx, (sample_id, node_id, split, view, raw_text) in enumerate(records):
        norm = normalize_for_similarity(raw_text)
        shingles = char_shingles(norm, k=shingle_k)
        ordered = tuple(sorted(shingles))
        prepared.append((idx, sample_id, node_id, split, view, norm, shingles, ordered))
        if norm:
            exact_buckets[norm].append(idx)

    candidate_pairs: set[tuple[int, int]] = set()

    # 1. Exact normalized text matches across different splits
    for indices in exact_buckets.values():
        if len(indices) < 2:
            continue
        for i in range(len(indices)):
            a_idx = indices[i]
            a_split = prepared[a_idx][3]
            for j in range(i + 1, len(indices)):
                b_idx = indices[j]
                if prepared[b_idx][3] != a_split:
                    pair = (a_idx, b_idx) if a_idx < b_idx else (b_idx, a_idx)
                    candidate_pairs.add(pair)

    # 2. Exact Prefix Filtering (AllPairs): guarantees zero false negatives for Jaccard >= threshold
    posting_list: dict[str, list[int]] = defaultdict(list)
    for idx, _, _, _, _, _, shingles, ordered in prepared:
        n = len(ordered)
        if n == 0:
            continue
        prefix_len = n - math.ceil(threshold * n) + 1
        prefix_len = max(1, min(n, prefix_len))
        for token in ordered[:prefix_len]:
            posting_list[token].append(idx)

    for indices in posting_list.values():
        if len(indices) < 2:
            continue
        for i in range(len(indices)):
            a_idx = indices[i]
            a_split = prepared[a_idx][3]
            a_len = len(prepared[a_idx][6])
            for j in range(i + 1, len(indices)):
                b_idx = indices[j]
                if prepared[b_idx][3] == a_split:
                    continue
                b_len = len(prepared[b_idx][6])
                if min(a_len, b_len) / float(max(a_len, b_len)) < threshold:
                    continue
                pair = (a_idx, b_idx) if a_idx < b_idx else (b_idx, a_idx)
                candidate_pairs.add(pair)

    # Deduplicate leaks by `(sample_a, sample_b)` keeping highest similarity view
    best_by_sample_pair: dict[tuple[str, str], dict[str, Any]] = {}
    max_sim = 0.0
    exact_match_count = 0

    for a_idx, b_idx in sorted(candidate_pairs):
        _, a_id, a_node, a_split, a_view, a_norm, a_shingles, _ = prepared[a_idx]
        _, b_id, b_node, b_split, b_view, b_norm, b_shingles, _ = prepared[b_idx]
        if a_id == b_id:
            continue
        is_exact = bool(a_norm and a_norm == b_norm)
        sim = 1.0 if is_exact else jaccard_similarity(a_shingles, b_shingles)
        if sim > max_sim:
            max_sim = sim
        if sim >= threshold:
            key = (a_id, b_id) if a_id <= b_id else (b_id, a_id)
            prev = best_by_sample_pair.get(key)
            if prev is None or sim > prev["similarity"]:
                best_by_sample_pair[key] = {
                    "sample_a": a_id,
                    "node_a": a_node,
                    "split_a": a_split,
                    "view_a": a_view,
                    "sample_b": b_id,
                    "node_b": b_node,
                    "split_b": b_split,
                    "view_b": b_view,
                    "similarity": round(sim, 4),
                    "exact": is_exact,
                }

    leaks = list(best_by_sample_pair.values())
    exact_match_count = sum(1 for item in leaks if item["exact"])
    leaks.sort(key=lambda item: (-item["similarity"], item["sample_a"], item["sample_b"]))

    return {
        "ok": len(leaks) == 0,
        "threshold": threshold,
        "shingle_k": shingle_k,
        "exact_match_count": exact_match_count,
        "near_duplicate_count": len(leaks),
        "max_cross_split_similarity": round(max_sim, 4),
        "pairs": leaks[:25],
    }


def check_near_duplicate_leakage(
    samples: Sequence[Mapping[str, Any]],
    *,
    threshold: float = DEFAULT_NEAR_DUP_THRESHOLD,
    shingle_k: int = DEFAULT_SHINGLE_K,
) -> dict[str, Any]:
    """Exact cross-split full-state near-duplicate detector via AllPairs prefix filtering."""
    records: list[tuple[str, str, str, str, str]] = []
    for idx, sample in enumerate(samples):
        sample_id = str(sample.get("sample_id", f"idx-{idx}"))
        node_id = str(sample.get("node_id", ""))
        split = str(sample.get("split", ""))
        raw_state = render_state_for_dedup(sample.get("state", ""))
        records.append((sample_id, node_id, split, "full_state", raw_state))
    return _detect_cross_split_text_duplicates(records, threshold=threshold, shingle_k=shingle_k)


def check_decision_core_leakage(
    samples: Sequence[Mapping[str, Any]],
    *,
    threshold: float = DEFAULT_NEAR_DUP_THRESHOLD,
    shingle_k: int = DEFAULT_SHINGLE_K,
) -> dict[str, Any]:
    """Exact cross-split decision-core duplicate/near-duplicate detector.

    Checks BOTH explicit `decision_core` and scenario fields stripped of background
    `source_excerpt`, so identical judgment scenarios paired with different background
    excerpts are always caught across `train` / `val` / `golden`.
    """
    records: list[tuple[str, str, str, str, str]] = []
    for idx, sample in enumerate(samples):
        sample_id = str(sample.get("sample_id", f"idx-{idx}"))
        node_id = str(sample.get("node_id", ""))
        split = str(sample.get("split", ""))
        for view_name, text in extract_decision_core_views(sample):
            records.append((sample_id, node_id, split, view_name, text))
    return _detect_cross_split_text_duplicates(records, threshold=threshold, shingle_k=shingle_k)


def check_all_leakage(
    samples: Sequence[Mapping[str, Any]],
    *,
    near_dup_threshold: float = DEFAULT_NEAR_DUP_THRESHOLD,
    shingle_k: int = DEFAULT_SHINGLE_K,
) -> dict[str, Any]:
    """Run source_sha256, scenario_group_id, full-state, and decision-core cross-split leakage checks."""
    source_check = check_source_hash_leakage(samples)
    group_check = check_scenario_group_leakage(samples)
    near_dup_check = check_near_duplicate_leakage(
        samples,
        threshold=near_dup_threshold,
        shingle_k=shingle_k,
    )
    decision_core_check = check_decision_core_leakage(
        samples,
        threshold=near_dup_threshold,
        shingle_k=shingle_k,
    )
    return {
        "ok": bool(
            source_check["ok"]
            and group_check["ok"]
            and near_dup_check["ok"]
            and decision_core_check["ok"]
        ),
        "source_sha256": source_check,
        "scenario_group_id": group_check,
        "near_duplicate": near_dup_check,
        "decision_core": decision_core_check,
    }


def summarize_jsonl_samples(samples: Sequence[Mapping[str, Any]]) -> str:
    """Helper to produce deterministic JSON summary string for debugging."""
    return json.dumps(check_all_leakage(samples), ensure_ascii=False, indent=2, sort_keys=True)
