"""Cross-split source_sha256 and near-duplicate leakage detection (Python 3.9+ stdlib)."""

from __future__ import annotations

from collections import defaultdict
import json
import math
import re
from typing import Any, Mapping, Sequence

DEFAULT_NEAR_DUP_THRESHOLD = 0.80
DEFAULT_SHINGLE_K = 5

_WHITESPACE_AND_PUNCT_RE = re.compile(r"[\s`*_~>|#\[\](){}<>.,;:!?\"'，。、；：！？「」『』（）【】\-—–/\\]+")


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


def check_near_duplicate_leakage(
    samples: Sequence[Mapping[str, Any]],
    *,
    threshold: float = DEFAULT_NEAR_DUP_THRESHOLD,
    shingle_k: int = DEFAULT_SHINGLE_K,
) -> dict[str, Any]:
    """Exact cross-split near-duplicate detector via AllPairs prefix filtering + exact hash.

    Guarantees zero false negatives for Jaccard similarity >= `threshold` across
    different splits (`train` vs `val`, `train` vs `golden`, `val` vs `golden`),
    while running in milliseconds on 1,000+ samples using only Python stdlib.
    """
    if not 0.0 < threshold <= 1.0:
        raise ValueError(f"threshold must be in (0, 1], got {threshold!r}")

    prepared: list[tuple[int, str, str, str, str, frozenset[str], tuple[str, ...]]] = []
    exact_buckets: dict[str, list[int]] = defaultdict(list)

    for idx, sample in enumerate(samples):
        sample_id = str(sample.get("sample_id", f"idx-{idx}"))
        node_id = str(sample.get("node_id", ""))
        split = str(sample.get("split", ""))
        raw_state = render_state_for_dedup(sample.get("state", ""))
        norm = normalize_for_similarity(raw_state)
        shingles = char_shingles(norm, k=shingle_k)
        ordered = tuple(sorted(shingles))
        prepared.append((idx, sample_id, node_id, split, norm, shingles, ordered))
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

    # 2. Exact Prefix Filtering (AllPairs): any pair with Jaccard >= threshold MUST
    # share at least one shingle in their sorted prefixes of length |S| - ceil(t * |S|) + 1.
    posting_list: dict[str, list[int]] = defaultdict(list)
    for idx, _, _, _, _, shingles, ordered in prepared:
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
        # Only cross-split pairs passing the size-ratio lower bound
        for i in range(len(indices)):
            a_idx = indices[i]
            a_split = prepared[a_idx][3]
            a_len = len(prepared[a_idx][5])
            for j in range(i + 1, len(indices)):
                b_idx = indices[j]
                if prepared[b_idx][3] == a_split:
                    continue
                b_len = len(prepared[b_idx][5])
                if min(a_len, b_len) / float(max(a_len, b_len)) < threshold:
                    continue
                pair = (a_idx, b_idx) if a_idx < b_idx else (b_idx, a_idx)
                candidate_pairs.add(pair)

    leaks: list[dict[str, Any]] = []
    max_sim = 0.0
    for a_idx, b_idx in sorted(candidate_pairs):
        _, a_id, a_node, a_split, a_norm, a_shingles, _ = prepared[a_idx]
        _, b_id, b_node, b_split, b_norm, b_shingles, _ = prepared[b_idx]
        sim = 1.0 if (a_norm and a_norm == b_norm) else jaccard_similarity(a_shingles, b_shingles)
        if sim > max_sim:
            max_sim = sim
        if sim >= threshold:
            leaks.append(
                {
                    "sample_a": a_id,
                    "node_a": a_node,
                    "split_a": a_split,
                    "sample_b": b_id,
                    "node_b": b_node,
                    "split_b": b_split,
                    "similarity": round(sim, 4),
                }
            )

    leaks.sort(key=lambda item: (-item["similarity"], item["sample_a"], item["sample_b"]))
    return {
        "ok": len(leaks) == 0,
        "threshold": threshold,
        "shingle_k": shingle_k,
        "near_duplicate_count": len(leaks),
        "max_cross_split_similarity": round(max_sim, 4),
        "pairs": leaks[:25],
    }


def check_all_leakage(
    samples: Sequence[Mapping[str, Any]],
    *,
    near_dup_threshold: float = DEFAULT_NEAR_DUP_THRESHOLD,
    shingle_k: int = DEFAULT_SHINGLE_K,
) -> dict[str, Any]:
    """Run both source_sha256 and near-duplicate cross-split leakage checks."""
    source_check = check_source_hash_leakage(samples)
    near_dup_check = check_near_duplicate_leakage(
        samples,
        threshold=near_dup_threshold,
        shingle_k=shingle_k,
    )
    return {
        "ok": bool(source_check["ok"] and near_dup_check["ok"]),
        "source_sha256": source_check,
        "near_duplicate": near_dup_check,
    }


def summarize_jsonl_samples(samples: Sequence[Mapping[str, Any]]) -> str:
    """Helper to produce deterministic JSON summary string for debugging."""
    return json.dumps(check_all_leakage(samples), ensure_ascii=False, indent=2, sort_keys=True)
