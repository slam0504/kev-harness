"""Stratified, reproducible, risk-weighted sampler for A3 human auditing."""

from __future__ import annotations

from collections import defaultdict
import json
from pathlib import Path
import random
from typing import Any, Mapping, Sequence

from kevh import redline, registry
from kevh.bench import abstain

DEFAULT_AUDIT_SEED: int = 20261214
DEFAULT_PER_NODE: int = 6


def load_golden_records(
    path: Path | str | None = None,
    *,
    nodes_path: Path | str | None = None,
) -> list[dict[str, Any]]:
    """Load golden dataset JSONL records and enforce L1-only redline checks."""
    golden_path = (
        Path(path).expanduser().resolve()
        if path is not None
        else registry.find_repo_root() / "data" / "golden" / "all.jsonl"
    )
    if not golden_path.is_file():
        raise FileNotFoundError(f"Golden dataset not found: {golden_path}")

    records: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for line_no, raw_line in enumerate(
        golden_path.read_text(encoding="utf-8").splitlines(),
        start=1,
    ):
        stripped = raw_line.strip()
        if not stripped:
            continue
        item = json.loads(stripped)
        if not isinstance(item, dict):
            raise ValueError(f"Line {line_no} in {golden_path} must be a JSON object.")
        sample_id = str(item.get("sample_id", "")).strip()
        if not sample_id:
            raise ValueError(f"Line {line_no} in {golden_path} missing sample_id.")
        if sample_id in seen_ids:
            raise ValueError(f"Duplicate sample_id {sample_id!r} in {golden_path}.")
        seen_ids.add(sample_id)

        node_id = str(item.get("node_id", ""))
        redline.assert_l1(node_id, path=nodes_path)
        records.append(item)

    if not records:
        raise ValueError(f"No records loaded from {golden_path}")
    return records


def _is_boundary_case(record: Mapping[str, Any]) -> bool:
    if str(record.get("case_kind", "")) == "boundary":
        return True
    if str(record.get("label", "")) == "draft_conflict":
        return True
    if str(record.get("primitive", "")) == "score" and str(record.get("label", "")) in {"1", "2"}:
        return True
    return False


def classify_stratum(record: Mapping[str, Any]) -> str:
    """Classify a record into an audit stratum based on risk and boundary signals."""
    high_risk = abstain.is_high_risk_positive(record)
    boundary = _is_boundary_case(record)
    if high_risk and boundary:
        return "high_risk_boundary"
    if high_risk:
        return "high_risk_positive"
    if boundary:
        return "boundary"
    return "standard"


def sample_weight(record: Mapping[str, Any]) -> float:
    """Compute positive sampling weight emphasizing high-risk positives and boundary cases."""
    weight = 1.0
    if abstain.is_high_risk_positive(record):
        weight += 2.0
    if str(record.get("case_kind", "")) == "boundary":
        weight += 2.0
    if str(record.get("label", "")) == "draft_conflict":
        weight += 1.5
    if str(record.get("primitive", "")) == "score":
        label = str(record.get("label", ""))
        if label in {"1", "2"}:
            weight += 1.0
        elif label == "3":
            weight += 0.5
    return weight


def _weighted_sample_without_replacement(
    items: Sequence[dict[str, Any]],
    k: int,
    rng: random.Random,
) -> list[dict[str, Any]]:
    """Efraimidis-Spirakis weighted sampling without replacement."""
    ordered = sorted(items, key=lambda rec: str(rec.get("sample_id", "")))
    if k > len(ordered):
        raise ValueError(f"Requested {k} samples, but node only has {len(ordered)} records.")
    scored: list[tuple[float, str, dict[str, Any]]] = []
    for rec in ordered:
        weight = sample_weight(rec)
        u = max(rng.random(), 1e-12)
        key = u ** (1.0 / weight)
        scored.append((key, str(rec.get("sample_id", "")), rec))
    scored.sort(key=lambda entry: (-entry[0], entry[1]))
    chosen = [entry[2] for entry in scored[:k]]
    chosen.sort(key=lambda rec: str(rec.get("sample_id", "")))
    return chosen


def stratified_sample(
    records: Sequence[Mapping[str, Any]],
    *,
    per_node: int = DEFAULT_PER_NODE,
    seed: int = DEFAULT_AUDIT_SEED,
    nodes_path: Path | str | None = None,
    require_all_l1_nodes: bool = True,
) -> list[dict[str, Any]]:
    """Sample >= per_node items per L1 node with risk/boundary weighting and fixed seed."""
    if int(per_node) < 1:
        raise ValueError(f"per_node must be >= 1, got {per_node!r}")
    per_node_int = int(per_node)

    all_nodes = registry.load_nodes(nodes_path)
    l1_node_ids = [str(node["id"]) for node in registry.l1_nodes(all_nodes)]

    by_node: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rec in records:
        node_id = str(rec.get("node_id", ""))
        redline.assert_l1(node_id, path=nodes_path)
        by_node[node_id].append(dict(rec))

    target_nodes = (
        l1_node_ids
        if require_all_l1_nodes
        else [nid for nid in l1_node_ids if nid in by_node]
    )

    missing_nodes = [nid for nid in target_nodes if nid not in by_node]
    if missing_nodes:
        raise ValueError(f"Missing L1 node(s) in dataset: {missing_nodes}")

    rng = random.Random(int(seed))
    sampled: list[dict[str, Any]] = []
    for node_id in target_nodes:
        group = by_node[node_id]
        if len(group) < per_node_int:
            raise ValueError(
                f"Node {node_id!r} has only {len(group)} records (< per_node={per_node_int})."
            )
        picked = _weighted_sample_without_replacement(group, per_node_int, rng)
        for rec in picked:
            enriched = dict(rec)
            enriched["stratum"] = classify_stratum(enriched)
            enriched["sample_weight"] = sample_weight(enriched)
            sampled.append(enriched)

    return sampled
