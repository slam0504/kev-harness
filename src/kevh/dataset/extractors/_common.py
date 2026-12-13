"""Shared deterministic helpers for the 11 L1 node extractors."""

from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

from kevh import secrets
from kevh.dataset.schema import SourceDoc, build_sample
from kevh.dataset.sources import TextUnit, collect_split_units

DEFAULT_SPLIT_BUDGET: dict[str, int] = {
    "golden": 44,
    "train": 24,
    "val": 12,
}


def keyword_hits(text: str, keywords: Sequence[str]) -> list[str]:
    """Return deterministically sorted keywords found (case-insensitive) in text."""
    lower = text.lower()
    return sorted({kw for kw in keywords if kw.lower() in lower})


def regex_any(text: str, patterns: Sequence[str]) -> bool:
    """Return True if any regex pattern matches text."""
    return any(re.search(pat, text) for pat in patterns)


def make_unit_samples(
    *,
    node_id: str,
    primitive: str,
    docs: Sequence[SourceDoc],
    node_meta: Mapping[str, Any],
    question_spec: Mapping[str, Mapping[str, Any]],
    classify_fn: Any,
    split_budget: Mapping[str, int] | None = None,
    max_chars: int = 400,
    priority_terms: Sequence[str] = (),
    secret_patterns: Sequence[secrets.SecretPattern] | None = None,
) -> list[dict[str, Any]]:
    """Extract real units per split and apply deterministic node classifier to build samples."""
    budget = dict(DEFAULT_SPLIT_BUDGET if split_budget is None else split_budget)
    units_by_split = collect_split_units(
        docs,
        per_split_budget=budget,
        max_chars=max_chars,
        priority_terms=priority_terms,
    )
    patterns = secrets.load_patterns() if secret_patterns is None else list(secret_patterns)

    samples: list[dict[str, Any]] = []
    for split in ("golden", "train", "val"):
        units = units_by_split.get(split, [])
        if not units:
            raise ValueError(f"Extractor {node_id} produced 0 source units for split {split!r}")
        for idx, unit in enumerate(units, start=1):
            state, label, case_kind, rule_id = classify_fn(unit, split, idx)
            sample_id = f"{node_id}-{split}-{idx:03d}"
            samples.append(
                build_sample(
                    sample_id=sample_id,
                    node_id=node_id,
                    primitive=primitive,
                    state=state,
                    questions=question_spec,
                    label=label,
                    split=split,
                    source_ref=unit.source_ref,
                    source_sha256=unit.source_sha256,
                    case_kind=case_kind,
                    rule_id=rule_id,
                    node_meta=node_meta,
                    secret_patterns=patterns,
                )
            )
    return samples
