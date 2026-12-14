"""Tests for scripts/overlay_migrate.py (M7 non-destructive backup and verification)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest


def _run_migrate(repo_root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    script = repo_root / "scripts" / "overlay_migrate.py"
    return subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _create_synthetic_repo(tmp_root: Path) -> tuple[Path, list[str]]:
    """Create a synthetic git repo mirroring public + private files for migration tests."""
    repo = tmp_root / "repo"
    repo.mkdir(parents=True)

    private_files: dict[str, str] = {
        "data/golden/AH-04.jsonl": '{"id": "ah-1"}\n',
        "data/golden/GAS-08.jsonl": '{"id": "gas-1"}\n',
        "data/golden/WF-01.jsonl": '{"id": "wf-raw-1"}\n',
        "data/golden/all.jsonl": '{"id": "all-1"}\n',
        "data/lora/train.jsonl": '{"text": "train"}\n',
        "data/lora/val.jsonl": '{"text": "val"}\n',
        "reports/ruling-audit-pack.json": '{"rulings": []}\n',
        "reports/ruling-audit-pack.md": "# Audit Pack\n",
        "reports/human-audit-sheet.csv": "id,label\n1,ok\n",
        "reports/dataset-validation.json": '{"ok": true}\n',
        "reports/l2-baseline-benchmark.json": '{"score": 0.9}\n',
        "reports/l2-baseline-benchmark.md": "# L2 Benchmark\n",
        "reports/phase1-ece-benchmark.json": '{"ece": 0.02}\n',
        "reports/phase1-ece-benchmark.md": "# ECE\n",
        "reports/phase1-lora-benchmark.json": '{"acc": 0.95}\n',
        "reports/phase1-lora-benchmark.md": "# LoRA\n",
        "docs/gas-review-pr-kev-spec.md": "# Spec\n",
        "scripts/spec_checks/gas_review_pr.py": "def check() -> bool:\n    return True\n",
        "tests/fixtures/specs/gas_review_pr/valid_spec.md": "# Private Spec Fixture\n",
        "tests/fixtures/specs/workflow_rag/ah05_rag_query_live_5427.json": '{"hits": [{"rank": 1}], "result": "HITS"}\n',
    }

    public_files: dict[str, str] = {
        "data/public/WF-01.jsonl": '{"id": "wf-pub-1"}\n',
        "docs/workflow-rag-integration-spec.md": "# Public Spec\n",
        "reports/install-manifest.json": '{"installed": true}\n',
        "tests/fixtures/specs/workflow_rag/valid_spec.md": "# Public Spec Fixture\n",
        "tests/fixtures/specs/workflow_rag/bad_ah05_wrong_lines.json": '{"hits": []}\n',
        "config/roots.json": json.dumps(
            {
                "spike06": "../private-spike-06",
                "workflow": "../workflow",
                "workflow-l0-integ": "../workflow",
                "workflow-l0-p3": "../workflow",
                "rag-harness": "../rag-harness",
                "ai-harness": "../private-ah",
                "private-module": "../private-module",
            },
            indent=2,
        )
        + "\n",
        "config/nodes.json": json.dumps(
            {
                "schema_version": 1,
                "nodes": [
                    {"id": "WF-01", "project": "workflow", "tier": "L1"},
                    {"id": "AH-04", "project": "ah_proj", "tier": "L1"},
                    {"id": "GAS-08", "project": "priv_proj", "tier": "L1"},
                ],
            },
            indent=2,
        )
        + "\n",
    }

    for rel, content in {**private_files, **public_files}.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    subprocess.run(["git", "-C", str(repo), "init"], check=True, capture_output=True, text=True)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True, text=True)
    return repo, sorted(private_files.keys())


def test_plan_copy_verify_end_to_end(repo_root: Path, tmp_path: Path) -> None:
    syn_repo, expected_sources = _create_synthetic_repo(tmp_path)
    dest_dir = syn_repo / ".private"

    # 1. --plan must list all expected files without writing anything to disk.
    plan_res = _run_migrate(repo_root, "--plan", "--repo-root", str(syn_repo), "--json")
    assert plan_res.returncode == 0, plan_res.stderr
    assert not dest_dir.exists()
    plan_data = json.loads(plan_res.stdout)
    assert plan_data["ok"] is True
    assert plan_data["mode"] == "plan"
    assert plan_data["source_count"] == len(expected_sources)
    assert plan_data["generated_count"] == 2
    planned_copied = [f["rel_path"] for f in plan_data["files"] if f["kind"] == "copied"]
    assert planned_copied == expected_sources
    assert "data/public/WF-01.jsonl" not in planned_copied
    assert "reports/install-manifest.json" not in planned_copied
    assert "tests/fixtures/specs/workflow_rag/valid_spec.md" not in planned_copied
    assert "tests/fixtures/specs/workflow_rag/bad_ah05_wrong_lines.json" not in planned_copied
    assert "tests/fixtures/specs/workflow_rag/ah05_rag_query_live_5427.json" in planned_copied
    assert "tests/fixtures/specs/gas_review_pr/valid_spec.md" in planned_copied

    source_hashes_before = {rel: _sha256(syn_repo / rel) for rel in expected_sources}

    # 2. --copy must copy non-destructively and generate overlay configs + manifests.
    copy_res = _run_migrate(repo_root, "--copy", "--repo-root", str(syn_repo), "--json")
    assert copy_res.returncode == 0, copy_res.stderr
    copy_data = json.loads(copy_res.stdout)
    assert copy_data["ok"] is True
    assert copy_data["source_count"] == len(expected_sources)
    assert copy_data["generated_count"] == 2

    # Original files must still exist with identical hashes.
    for rel, orig_hash in source_hashes_before.items():
        src_file = syn_repo / rel
        assert src_file.is_file()
        assert _sha256(src_file) == orig_hash
        dst_file = dest_dir / rel
        assert dst_file.is_file()
        assert _sha256(dst_file) == orig_hash

    # Verify MANIFEST.sha256 and MIGRATION_LIST.json.
    manifest_path = dest_dir / "MANIFEST.sha256"
    migration_list_path = dest_dir / "MIGRATION_LIST.json"
    assert manifest_path.is_file()
    assert migration_list_path.is_file()

    manifest_lines = [line for line in manifest_path.read_text(encoding="utf-8").splitlines() if line]
    assert len(manifest_lines) == len(expected_sources) + 2
    manifest_rels = [line.split("  ", 1)[1] for line in manifest_lines]
    assert manifest_rels == sorted(manifest_rels)

    migration_data = json.loads(migration_list_path.read_text(encoding="utf-8"))
    assert migration_data["source_count"] == len(expected_sources)
    assert len(migration_data["files"]) == len(expected_sources) + 2

    # Verify generated local overlay configs.
    roots_local = json.loads((dest_dir / "config" / "roots.local.json").read_text(encoding="utf-8"))
    assert set(roots_local.keys()) == {"spike06", "ai-harness", "private-module"}

    nodes_local = json.loads((dest_dir / "config" / "nodes.local.json").read_text(encoding="utf-8"))
    assert [node["id"] for node in nodes_local["nodes"]] == ["AH-04", "GAS-08"]

    # 3. --verify must pass with all repo sources matched.
    verify_res = _run_migrate(repo_root, "--verify", "--repo-root", str(syn_repo), "--json")
    assert verify_res.returncode == 0, verify_res.stderr
    verify_data = json.loads(verify_res.stdout)
    assert verify_data["ok"] is True
    assert verify_data["verified_count"] == len(expected_sources) + 2
    assert verify_data["source_matched_count"] == len(expected_sources)
    assert verify_data["source_missing_count"] == 0


def test_verify_fails_on_missing_manifest_or_tampered_backup(repo_root: Path, tmp_path: Path) -> None:
    syn_repo, expected_sources = _create_synthetic_repo(tmp_path)
    dest_dir = syn_repo / ".private"

    # Missing .private/ -> fail-closed exit 1.
    res_missing_dest = _run_migrate(repo_root, "--verify", "--repo-root", str(syn_repo))
    assert res_missing_dest.returncode == 1

    copy_res = _run_migrate(repo_root, "--copy", "--repo-root", str(syn_repo))
    assert copy_res.returncode == 0, copy_res.stderr

    # Tampered backup file -> fail-closed exit 1.
    target_rel = expected_sources[0]
    backup_file = dest_dir / target_rel
    original_bytes = backup_file.read_bytes()
    backup_file.write_bytes(original_bytes + b"# tampered\n")

    res_tampered = _run_migrate(repo_root, "--verify", "--repo-root", str(syn_repo), "--json")
    assert res_tampered.returncode == 1
    tampered_data = json.loads(res_tampered.stdout)
    assert tampered_data["ok"] is False
    assert any(target_rel in err for err in tampered_data["errors"])

    # Restore backup, then delete a backup file -> fail-closed exit 1.
    backup_file.write_bytes(original_bytes)
    backup_file.unlink()
    res_deleted = _run_migrate(repo_root, "--verify", "--repo-root", str(syn_repo), "--json")
    assert res_deleted.returncode == 1
    deleted_data = json.loads(res_deleted.stdout)
    assert deleted_data["ok"] is False
    assert any(target_rel in err for err in deleted_data["errors"])

    # Restore backup, then empty MANIFEST.sha256 -> fail-closed exit 1.
    backup_file.write_bytes(original_bytes)
    (dest_dir / "MANIFEST.sha256").write_text("", encoding="utf-8")
    res_empty_manifest = _run_migrate(repo_root, "--verify", "--repo-root", str(syn_repo))
    assert res_empty_manifest.returncode == 1


def test_verify_post_m8_source_removal_and_tamper_detection(repo_root: Path, tmp_path: Path) -> None:
    syn_repo, expected_sources = _create_synthetic_repo(tmp_path)
    dest_dir = syn_repo / ".private"

    copy_res = _run_migrate(repo_root, "--copy", "--repo-root", str(syn_repo))
    assert copy_res.returncode == 0, copy_res.stderr

    # Simulate M8 removal of all copied source files from the repo working tree.
    for rel in expected_sources:
        (syn_repo / rel).unlink()

    # --verify must still pass by verifying .private/ backup integrity against MANIFEST.sha256.
    verify_res = _run_migrate(repo_root, "--verify", "--repo-root", str(syn_repo), "--json")
    assert verify_res.returncode == 0, verify_res.stderr
    verify_data = json.loads(verify_res.stdout)
    assert verify_data["ok"] is True
    assert verify_data["verified_count"] == len(expected_sources) + 2
    assert verify_data["source_matched_count"] == 0
    assert verify_data["source_missing_count"] == len(expected_sources)

    # Even after source removal, tampering with a backup file inside .private/ must fail.
    tamper_rel = expected_sources[1]
    (dest_dir / tamper_rel).write_text('{"corrupted": true}\n', encoding="utf-8")
    verify_tamper = _run_migrate(repo_root, "--verify", "--repo-root", str(syn_repo), "--json")
    assert verify_tamper.returncode == 1
    tamper_data = json.loads(verify_tamper.stdout)
    assert tamper_data["ok"] is False
    assert any(tamper_rel in err for err in tamper_data["errors"])


def test_verify_fails_when_repo_private_source_missing_from_manifest(
    repo_root: Path, tmp_path: Path
) -> None:
    syn_repo, expected_sources = _create_synthetic_repo(tmp_path)
    dest_dir = syn_repo / ".private"

    copy_res = _run_migrate(repo_root, "--copy", "--repo-root", str(syn_repo))
    assert copy_res.returncode == 0, copy_res.stderr

    # 1. Add and track a new private file in repo after --copy -> --verify must fail-closed.
    new_priv = "data/golden/AH-05.jsonl"
    new_priv_path = syn_repo / new_priv
    new_priv_path.write_text('{"id": "ah-5"}\n', encoding="utf-8")
    subprocess.run(["git", "-C", str(syn_repo), "add", new_priv], check=True, capture_output=True)

    res_new = _run_migrate(repo_root, "--verify", "--repo-root", str(syn_repo), "--json")
    assert res_new.returncode == 1
    new_data = json.loads(res_new.stdout)
    assert new_data["ok"] is False
    assert any(new_priv in err for err in new_data["errors"])

    # Remove the untracked-in-manifest file -> --verify passes again.
    new_priv_path.unlink()
    res_clean = _run_migrate(repo_root, "--verify", "--repo-root", str(syn_repo), "--json")
    assert res_clean.returncode == 0, res_clean.stderr

    # 2. Omit an existing tracked private file from both MANIFEST.sha256 and MIGRATION_LIST.json
    #    (while keeping the two manifest files consistent with each other) -> --verify must fail.
    omitted = "tests/fixtures/specs/workflow_rag/ah05_rag_query_live_5427.json"
    assert omitted in expected_sources

    manifest_path = dest_dir / "MANIFEST.sha256"
    kept_lines = [
        line
        for line in manifest_path.read_text(encoding="utf-8").splitlines()
        if line and not line.endswith(f"  {omitted}")
    ]
    manifest_path.write_text("\n".join(kept_lines) + "\n", encoding="utf-8")

    migration_list_path = dest_dir / "MIGRATION_LIST.json"
    migration_data = json.loads(migration_list_path.read_text(encoding="utf-8"))
    migration_data["files"] = [
        item for item in migration_data["files"] if item["rel_path"] != omitted
    ]
    migration_data["source_count"] = sum(
        1 for item in migration_data["files"] if item["kind"] == "copied"
    )
    migration_data["total_count"] = len(migration_data["files"])
    migration_list_path.write_text(
        json.dumps(migration_data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    res_omitted = _run_migrate(repo_root, "--verify", "--repo-root", str(syn_repo), "--json")
    assert res_omitted.returncode == 1
    omitted_data = json.loads(res_omitted.stdout)
    assert omitted_data["ok"] is False
    assert any(omitted in err for err in omitted_data["errors"])

    # Once the omitted file is removed from the repo working tree, --verify succeeds.
    (syn_repo / omitted).unlink()
    res_after_unlink = _run_migrate(repo_root, "--verify", "--repo-root", str(syn_repo), "--json")
    assert res_after_unlink.returncode == 0, res_after_unlink.stderr
