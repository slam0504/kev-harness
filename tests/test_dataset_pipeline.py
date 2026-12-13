"""Automated acceptance tests for the M4 11-L1-node dataset pipeline (AC-2)."""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest

from kevh import redline, registry, secrets
from kevh.dataset.extractors import EXTRACTORS_BY_NODE_ID, L1_EXTRACTOR_MODULES
from kevh.dataset.leakage import check_near_duplicate_leakage, check_source_hash_leakage
from kevh.dataset.pipeline import (
    MIN_GOLDEN_PER_NODE,
    build_dataset,
    check_dataset,
)
from kevh.dataset.schema import (
    DRAFT_CONFLICT_NOTE,
    DRAFT_STATUS,
    REQUIRED_SAMPLE_FIELDS,
    build_sample,
    sanitize_text,
    validate_sample,
)

EXPECTED_L1_NODES = {
    "WF-01",
    "WF-03",
    "WF-08",
    "WF-12",
    "WF-15",
    "AH-04",
    "AH-05",
    "AH-06",
    "AH-07",
    "GAS-08",
    "GAS-09",
}
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _read_jsonl(path: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _load_all_committed_samples(repo_root: Path) -> list[dict]:
    golden = _read_jsonl(repo_root / "data" / "golden" / "all.jsonl")
    train = _read_jsonl(repo_root / "data" / "lora" / "train.jsonl")
    val = _read_jsonl(repo_root / "data" / "lora" / "val.jsonl")
    return golden + train + val


def test_eleven_independent_l1_extractors_documented(repo_root: Path) -> None:
    """Every L1 node has its own extractor module with docstring and >= 3 disjoint split files."""
    assert set(EXTRACTORS_BY_NODE_ID.keys()) == EXPECTED_L1_NODES
    assert len(L1_EXTRACTOR_MODULES) == 11

    seen_refs: set[tuple[str, str]] = set()
    for module in L1_EXTRACTOR_MODULES:
        doc = (module.__doc__ or "").strip()
        assert len(doc) >= 120, f"{module.NODE_ID} missing detailed extractor docstring"
        assert "Deterministic" in doc or "確定性" in doc
        specs = module.SOURCE_SPECS
        assert len(specs) >= 3, f"{module.NODE_ID} must use >= 3 real source files"
        splits = {split for _, _, split in specs}
        assert splits == {"golden", "train", "val"}, f"{module.NODE_ID} missing split coverage"
        for alias, rel, _ in specs:
            key = (alias, rel)
            assert key not in seen_refs, f"Duplicate source file across extractors: {key}"
            seen_refs.add(key)


def test_committed_dataset_exact_11_l1_nodes_and_min_golden(repo_root: Path) -> None:
    """Dataset contains exactly the 11 L1 nodes (0 L0/L2) and >= 40 golden samples per node."""
    all_samples = _load_all_committed_samples(repo_root)
    assert len(all_samples) > 0

    present_nodes = {s["node_id"] for s in all_samples}
    assert present_nodes == EXPECTED_L1_NODES

    l0_ids = {n["id"] for n in registry.l0_nodes()}
    l2_ids = {n["id"] for n in registry.l2_nodes()}
    assert present_nodes.isdisjoint(l0_ids)
    assert present_nodes.isdisjoint(l2_ids)

    for node_id in sorted(EXPECTED_L1_NODES):
        per_node_golden = _read_jsonl(repo_root / "data" / "golden" / f"{node_id}.jsonl")
        assert len(per_node_golden) >= MIN_GOLDEN_PER_NODE
        assert all(s["node_id"] == node_id and s["split"] == "golden" for s in per_node_golden)

        node_samples = [s for s in all_samples if s["node_id"] == node_id]
        splits = {s["split"] for s in node_samples}
        assert splits == {"golden", "train", "val"}
        case_kinds = {s.get("case_kind") for s in node_samples}
        assert {"positive", "negative", "boundary"}.issubset(case_kinds)


def test_100_percent_source_sha256_draft_status_and_schema(repo_root: Path) -> None:
    """100% of samples have 64-hex source_sha256, status='draft', conflict_note, and valid schema."""
    all_samples = _load_all_committed_samples(repo_root)
    patterns = secrets.load_patterns(repo_root / "config" / "secret_patterns.txt")
    l1_by_id = {n["id"]: n for n in registry.l1_nodes()}

    full_corpus_text_parts: list[str] = []
    for sample in all_samples:
        for field in REQUIRED_SAMPLE_FIELDS:
            assert field in sample
        assert _SHA256_RE.match(sample["source_sha256"])
        assert sample["status"] == DRAFT_STATUS
        assert sample["conflict_note"] == DRAFT_CONFLICT_NOTE
        assert sample["source_ref"].startswith("@")
        assert ("/" + "Users/") not in sample["source_ref"]
        assert validate_sample(sample, l1_nodes_by_id=l1_by_id, secret_patterns=patterns) == []
        full_corpus_text_parts.append(json.dumps(sample, ensure_ascii=False))

    corpus = "\n".join(full_corpus_text_parts)
    for term in ("PCCES", "請款鎖 fence", "Finding A/B/C", "Ragic"):
        assert term in corpus, f"Expected domain term {term!r} in dataset corpus"


def test_ah06_zero_finding_c_and_redline_guards(repo_root: Path) -> None:
    """AH-06 never outputs Finding C, and redline guards reject L0/L2/Finding C."""
    all_samples = _load_all_committed_samples(repo_root)
    ah06_samples = [s for s in all_samples if s["node_id"] == "AH-06"]
    assert len(ah06_samples) >= MIN_GOLDEN_PER_NODE
    assert all(str(s["label"]).strip().upper() != "C" for s in ah06_samples)
    assert "draft_conflict" in {s["label"] for s in ah06_samples}

    # Verify build_sample actively blocks Finding C on AH-06
    with pytest.raises(ValueError, match="Finding C"):
        build_sample(
            sample_id="NEG-AH06-C",
            node_id="AH-06",
            primitive="choice",
            state={"text": "test"},
            questions={
                "q": {
                    "type": "choice",
                    "instructions": "test",
                    "criteria": {"A": "a", "B": "b", "C": "c"},
                }
            },
            label="C",
            split="golden",
            source_ref="@ai-harness/knowledge/modules/m09/rulings.md",
            source_sha256="1" * 64,
            case_kind="negative",
            rule_id="TEST",
        )

    # Verify build_sample actively blocks L0 and L2 nodes via redline.assert_l1
    for forbidden_node in ("WF-02", "WF-09", "WF-14", "AH-01", "AH-10", "GAS-02", "GAS-03"):
        with pytest.raises(redline.RedlineViolation):
            build_sample(
                sample_id=f"NEG-{forbidden_node}",
                node_id=forbidden_node,
                primitive="noul",
                state={"text": "test"},
                questions={
                    "q": {
                        "type": "noul",
                        "instructions": "test",
                        "criteria": {"false": "no", "true": "yes"},
                    }
                },
                label="true",
                split="golden",
                source_ref="@workflow/README.md",
                source_sha256="2" * 64,
                case_kind="negative",
                rule_id="TEST",
            )


def test_score_nodes_separate_score_and_answer_confidence(repo_root: Path) -> None:
    """Score nodes (AH-05, GAS-09) explicitly distinguish score target from answer_confidence."""
    all_samples = _load_all_committed_samples(repo_root)
    for node_id in ("AH-05", "GAS-09"):
        node_samples = [s for s in all_samples if s["node_id"] == node_id]
        assert len(node_samples) >= MIN_GOLDEN_PER_NODE
        for sample in node_samples:
            assert sample["primitive"] == "score"
            assert isinstance(sample["questions"]["q"]["criteria"], list)
            sem = sample["score_semantics"]
            assert sem["target_field"] == "score"
            assert sem["abstention_field"] == "answer_confidence"
            assert sem["entropy_confidence_field"] == "entropy_confidence"
            assert sem["target_level"] == int(sample["label"])


def test_zero_cross_split_leakage_and_negative_fixtures(repo_root: Path) -> None:
    """Real dataset has zero hash/near-duplicate leakage, and negative fixtures are caught."""
    all_samples = _load_all_committed_samples(repo_root)

    real_hash_check = check_source_hash_leakage(all_samples)
    assert real_hash_check["ok"] is True
    assert real_hash_check["global_overlap_count"] == 0
    assert real_hash_check["per_node_overlap_count"] == 0

    real_ndup_check = check_near_duplicate_leakage(all_samples)
    assert real_ndup_check["ok"] is True
    assert real_ndup_check["near_duplicate_count"] == 0

    # Negative fixture 1: same source_sha256 across train and val MUST be blocked
    hash_fixture = _read_jsonl(repo_root / "tests" / "fixtures" / "dataset" / "leak_source_hash.jsonl")
    hash_leak_res = check_source_hash_leakage(hash_fixture)
    assert hash_leak_res["ok"] is False
    assert hash_leak_res["global_overlap_count"] == 1

    # Negative fixture 2: different source_sha256 but near-duplicate state across train and golden MUST be blocked
    ndup_fixture = _read_jsonl(
        repo_root / "tests" / "fixtures" / "dataset" / "leak_near_duplicate.jsonl"
    )
    assert check_source_hash_leakage(ndup_fixture)["ok"] is True
    ndup_leak_res = check_near_duplicate_leakage(ndup_fixture)
    assert ndup_leak_res["ok"] is False
    assert ndup_leak_res["near_duplicate_count"] >= 1


def test_no_secrets_or_local_paths_in_outputs_and_sanitizer(repo_root: Path) -> None:
    """Zero secret findings or local home absolute paths in data/ and reports/; sanitizer cleans inputs."""
    data_findings = secrets.scan_directory(repo_root / "data")
    report_findings = secrets.scan_directory(repo_root / "reports")
    assert data_findings == []
    assert report_findings == []

    local_prefix = "/" + "Users/"
    for target_dir in (repo_root / "data", repo_root / "reports"):
        for file_path in sorted(target_dir.rglob("*")):
            if file_path.is_file():
                assert local_prefix not in file_path.read_text(encoding="utf-8")

    # Dynamically construct synthetic secret strings so test source stays clean
    dirty = " ".join(
        [
            local_prefix + "tester/secret.md",
            "https" + "://example.internal/private",
            "ghp_" + "A" * 36,
            "身分" + "已核對",
        ]
    )
    cleaned = sanitize_text(dirty)
    assert secrets.scan_text(cleaned) == []
    assert local_prefix not in cleaned


def test_validation_report_discloses_assumption_a3(repo_root: Path) -> None:
    """reports/dataset-validation.json passes all gates and explicitly discloses Assumption A3."""
    report = json.loads(
        (repo_root / "reports" / "dataset-validation.json").read_text(encoding="utf-8")
    )
    assert report["ok"] is True
    a3 = report["assumption_a3"]
    assert "A3" in a3
    assert "確定性規則" in a3
    assert "不等同人工標註" in a3
    assert "ECE" in a3
    assert report["coverage"]["source_sha256_coverage"] == 1.0
    assert report["coverage"]["draft_status_coverage"] == 1.0
    assert report["coverage"]["finding_c_count"] == 0
    assert report["coverage"]["secret_scan_findings"] == 0
    assert report["ruling_corpus_disclosure"]["approved_rulings"] == 0
    assert report["ruling_corpus_disclosure"]["draft_rulings"] == 43
    assert report["leakage"]["ok"] is True


def test_incremental_idempotency_selective_recompute_and_check_cli(
    repo_root: Path,
    tmp_path: Path,
) -> None:
    """Two incremental builds are byte-for-byte identical; changing 1 source only recomputes 1 node."""
    out_dir = tmp_path / "out"
    cache_file = tmp_path / "cache.json"

    res1 = build_dataset(repo_root=repo_root, output_root=out_dir, cache_path=cache_file, use_cache=True)
    assert res1["ok"] is True
    assert all(v == "recomputed" for v in res1["cache_status"].values())

    snapshot1 = {
        p.relative_to(out_dir).as_posix(): p.read_bytes()
        for p in sorted(out_dir.rglob("*"))
        if p.is_file() and ".scratch" not in p.parts
    }

    res2 = build_dataset(repo_root=repo_root, output_root=out_dir, cache_path=cache_file, use_cache=True)
    assert res2["ok"] is True
    assert all(v == "cached" for v in res2["cache_status"].values())

    snapshot2 = {
        p.relative_to(out_dir).as_posix(): p.read_bytes()
        for p in sorted(out_dir.rglob("*"))
        if p.is_file() and ".scratch" not in p.parts
    }
    assert snapshot1 == snapshot2

    # Selective recompute: copy only WF-01's workflow root files into tmp_path and mutate 1 WF-01 file
    wf_src = registry.resolve_root("workflow", repo_root=repo_root)
    wf_copy = tmp_path / "workflow_copy"
    for module in L1_EXTRACTOR_MODULES:
        for alias, rel, _ in module.SOURCE_SPECS:
            if alias == "workflow":
                dst = wf_copy / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(wf_src / rel, dst)

    # First prime cache against wf_copy
    res3 = build_dataset(
        repo_root=repo_root,
        output_root=out_dir,
        root_overrides={"workflow": wf_copy},
        cache_path=cache_file,
        use_cache=True,
    )
    assert all(v == "cached" for v in res3["cache_status"].values())

    # Mutate one file belonging exclusively to WF-01 (val split)
    wf01_file = wf_copy / "docs" / "acceptance" / "cli-i18n.md"
    wf01_file.write_text(
        wf01_file.read_text(encoding="utf-8") + "\n\n## 增量更新測試註記\n確認僅重算單一節點。\n",
        encoding="utf-8",
    )
    res4 = build_dataset(
        repo_root=repo_root,
        output_root=out_dir,
        root_overrides={"workflow": wf_copy},
        cache_path=cache_file,
        use_cache=True,
    )
    assert res4["cache_status"]["WF-01"] == "recomputed"
    other_cached = [k for k, v in res4["cache_status"].items() if k != "WF-01" and v == "cached"]
    assert len(other_cached) == 10

    # Verify --check catches tampered artifact without overwriting it
    check_ok = check_dataset(repo_root=repo_root, output_root=out_dir, root_overrides={"workflow": wf_copy})
    assert check_ok["ok"] is True

    tampered_path = out_dir / "data" / "golden" / "WF-01.jsonl"
    tampered_content = tampered_path.read_text(encoding="utf-8").splitlines()[0] + "\n"
    tampered_path.write_text(tampered_content, encoding="utf-8")
    check_fail = check_dataset(
        repo_root=repo_root,
        output_root=out_dir,
        root_overrides={"workflow": wf_copy},
    )
    assert check_fail["ok"] is False
    # --check must not overwrite tampered file
    assert tampered_path.read_text(encoding="utf-8") == tampered_content

    # CLI --check on committed repository artifacts returns exit 0
    proc = subprocess.run(
        [sys.executable, str(repo_root / "scripts" / "build_dataset.py"), "--check"],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
