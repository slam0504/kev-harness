"""End-to-end integration tests for public/private split and scripts/verify_split.sh."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS_DIR = _REPO_ROOT / "scripts"
_SRC_DIR = _REPO_ROOT / "src"
for _extra_dir in (str(_SCRIPTS_DIR), str(_SRC_DIR)):
    if _extra_dir not in sys.path:
        sys.path.insert(0, _extra_dir)

from kevh import overlay, registry  # noqa: E402
from spec_checks import _common  # noqa: E402

EXPECTED_PUBLIC_ROOTS = frozenset(
    {
        "workflow",
        "workflow-l0-integ",
        "workflow-l0-p3",
        "rag-harness",
    }
)
EXPECTED_PUBLIC_DATASET_FILES = (
    "WF-01.jsonl",
    "WF-03.jsonl",
    "WF-08.jsonl",
    "WF-12.jsonl",
    "WF-15.jsonl",
    "all.jsonl",
    "train.jsonl",
    "val.jsonl",
    "manifest.json",
    "source_pin.json",
    "README.md",
)


def _run_cmd(
    cmd: list[str],
    *,
    cwd: Path,
    env_overrides: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    if env_overrides:
        env.update(env_overrides)
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_verify_split_script_syntax_executable_and_cli_guards(
    repo_root: Path,
    tmp_path: Path,
) -> None:
    script = repo_root / "scripts" / "verify_split.sh"
    assert script.is_file(), f"Missing script: {script}"
    assert os.access(script, os.X_OK), f"Script must be executable: {script}"

    syntax_proc = _run_cmd(["bash", "-n", str(script)], cwd=repo_root)
    assert syntax_proc.returncode == 0, syntax_proc.stderr

    help_proc = _run_cmd(["bash", str(script), "--help"], cwd=repo_root)
    assert help_proc.returncode == 0
    assert "--public-only" in help_proc.stderr
    assert "--private-dir" in help_proc.stderr

    conflict_proc = _run_cmd(
        ["bash", str(script), "--public-only", "--private-dir", str(tmp_path)],
        cwd=repo_root,
    )
    assert conflict_proc.returncode == 2

    missing_dir_proc = _run_cmd(
        ["bash", str(script), "--private-dir", str(tmp_path / "does_not_exist")],
        cwd=repo_root,
    )
    assert missing_dir_proc.returncode == 2


def test_public_mode_end_to_end_contract(
    repo_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", "")

    assert overlay.is_forced_public_mode() is True
    assert overlay.is_private_mode(repo_root) is False
    assert overlay.private_dir(repo_root) is None

    # 1. Registry: 15 WF-* nodes across L0/L1/L2 and 4 public root aliases
    nodes = registry.load_nodes(repo_root=repo_root)
    assert len(nodes) == 15
    assert all(str(node["id"]).startswith("WF-") for node in nodes)
    assert {node["tier"] for node in nodes} == {"L0", "L1", "L2"}

    roots = registry.load_roots(repo_root=repo_root)
    assert len(roots) == 4
    assert set(roots.keys()) == EXPECTED_PUBLIC_ROOTS

    # 2. Public dataset artifacts & CLI check
    public_data_dir = repo_root / "data" / "public"
    assert public_data_dir.is_dir()
    for fname in EXPECTED_PUBLIC_DATASET_FILES:
        fpath = public_data_dir / fname
        assert fpath.is_file() and fpath.stat().st_size > 0, f"Invalid public file: {fpath}"

    manifest = json.loads((public_data_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["mode"] == "public"
    assert manifest["leakage_ok"] is True

    dataset_proc = _run_cmd(
        [sys.executable, str(repo_root / "scripts" / "build_dataset.py"), "--public", "--check"],
        cwd=repo_root,
        env_overrides={"KEV_HARNESS_PRIVATE_DIR": ""},
    )
    assert dataset_proc.returncode == 0, dataset_proc.stderr

    source_pin = json.loads((public_data_dir / "source_pin.json").read_text(encoding="utf-8"))
    assert source_pin["schema_version"] == 1
    assert source_pin["mode"] == "public"
    assert source_pin["provenance_mode"] == "sanitized"
    assert source_pin["workflow_commit"] == "10e02df3b0f1a52b958e9f4756825cf8e5e51320"
    assert len(source_pin["sources"]) == 43
    assert all(ref.startswith("@workflow/") for ref in source_pin["sources"])

    # 3. Public boundary check: 0 violations
    boundary_proc = _run_cmd(
        [sys.executable, str(repo_root / "scripts" / "check_public_boundary.py"), "--json"],
        cwd=repo_root,
        env_overrides={"KEV_HARNESS_PRIVATE_DIR": ""},
    )
    assert boundary_proc.returncode == 0, boundary_proc.stderr
    boundary_payload = json.loads(boundary_proc.stdout)
    assert boundary_payload["ok"] is True
    assert boundary_payload["violations_count"] == 0

    # 4. Secret scan: 0 findings
    secret_proc = _run_cmd(
        [
            sys.executable,
            str(repo_root / "scripts" / "secret_scan.py"),
            "--root",
            ".",
            "--exclude",
            "vendor,.models,node_modules,.scratch,.venv,.agent,.remember,.private",
            "--url-allowlist",
            "config/secret_url_allowlist.json",
            "--json",
        ],
        cwd=repo_root,
        env_overrides={"KEV_HARNESS_PRIVATE_DIR": ""},
    )
    assert secret_proc.returncode == 0, secret_proc.stderr
    secret_payload = json.loads(secret_proc.stdout)
    assert secret_payload["ok"] is True
    assert secret_payload["findings_count"] == 0

    # 5. verify_specs.py rejects private-only spec in public mode and passes public specs
    priv_spec_proc = _run_cmd(
        [sys.executable, str(repo_root / "scripts" / "verify_specs.py"), "--spec", "gas-review-pr", "--json"],
        cwd=repo_root,
        env_overrides={"KEV_HARNESS_PRIVATE_DIR": ""},
    )
    assert priv_spec_proc.returncode == 2
    assert "private-only" in priv_spec_proc.stderr

    all_specs_proc = _run_cmd(
        [sys.executable, str(repo_root / "scripts" / "verify_specs.py"), "--spec", "all", "--json"],
        cwd=repo_root,
        env_overrides={"KEV_HARNESS_PRIVATE_DIR": ""},
    )
    assert all_specs_proc.returncode == 0, all_specs_proc.stderr
    all_specs_payload = json.loads(all_specs_proc.stdout)
    assert all_specs_payload["ok"] is True
    assert all_specs_payload["private_mode"] is False
    assert [item["spec"] for item in all_specs_payload["results"]] == ["workflow-rag"]
    assert {"spec": "gas-review-pr", "reason": "private-only"} in all_specs_payload["skipped"]


def test_synthetic_overlay_seamless_switch_and_restore(
    repo_root: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    synth_dir = tmp_path / "synthetic_overlay"
    (synth_dir / "config").mkdir(parents=True)
    (synth_dir / "data" / "golden").mkdir(parents=True)
    (synth_dir / "scripts" / "spec_checks").mkdir(parents=True)

    (synth_dir / "config" / "roots.local.json").write_text(
        json.dumps(
            {
                "synthetic-loop": "../workflow",
                "synthetic-mcp": "../rag-harness",
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    (synth_dir / "config" / "nodes.local.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "nodes": [
                    {
                        "id": "SYN-01",
                        "project": "synthetic-loop",
                        "tier": "L0",
                        "primitive": "deterministic_code",
                        "threshold": None,
                        "token_class": "zero_token",
                        "fallback": "none",
                    },
                    {
                        "id": "SYN-02",
                        "project": "synthetic-loop",
                        "tier": "L1",
                        "primitive": "choice",
                        "threshold": 0.85,
                        "token_class": "system1_input_only",
                        "fallback": "L2_llm",
                    },
                    {
                        "id": "SYN-03",
                        "project": "synthetic-mcp",
                        "tier": "L2",
                        "primitive": "cot_llm",
                        "threshold": None,
                        "token_class": "system2_full",
                        "fallback": "human_review",
                    },
                ],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    golden_file = synth_dir / "data" / "golden" / "all.jsonl"
    golden_file.write_text(
        json.dumps(
            {
                "id": "syn-sample-1",
                "node_id": "SYN-02",
                "primitive": "choice",
                "split": "golden",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    custom_spec_file = synth_dir / "scripts" / "spec_checks" / "custom_private.py"
    custom_spec_file.write_text(
        '''"""Synthetic private spec checker for integration testing."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from kevh import overlay, registry


def check(doc_path: Path | None = None, *, repo_root: Path | None = None) -> dict[str, Any]:
    base_root = repo_root if repo_root is not None else registry.find_repo_root()
    nodes = registry.load_nodes(repo_root=base_root)
    roots = registry.load_roots(repo_root=base_root)
    return {
        "ok": overlay.is_private_mode(base_root) and "synthetic-loop" in roots,
        "spec": "custom-private",
        "doc_path": str(doc_path) if doc_path is not None else None,
        "refs_checked": 2,
        "nodes_checked": len(nodes),
        "errors": [],
    }
''',
        encoding="utf-8",
    )

    # 1. Switch into synthetic overlay mode
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(synth_dir))

    assert overlay.is_forced_public_mode() is False
    assert overlay.is_private_mode(repo_root) is True
    assert overlay.private_dir(repo_root) == synth_dir.resolve()

    merged_roots = registry.load_roots(repo_root=repo_root)
    assert len(merged_roots) == 6
    assert EXPECTED_PUBLIC_ROOTS.issubset(merged_roots.keys())
    assert merged_roots["synthetic-loop"] == "../workflow"
    assert merged_roots["synthetic-mcp"] == "../rag-harness"

    merged_nodes = registry.load_nodes(repo_root=repo_root)
    assert len(merged_nodes) == 18
    assert registry.tier_of("SYN-01", repo_root=repo_root) == "L0"
    assert registry.tier_of("SYN-02", repo_root=repo_root) == "L1"
    assert registry.tier_of("SYN-03", repo_root=repo_root) == "L2"

    assert overlay.overlay_path("data/golden/all.jsonl", repo_root=repo_root) == golden_file.resolve()
    assert (
        overlay.overlay_path("scripts/spec_checks/custom_private.py", repo_root=repo_root)
        == custom_spec_file.resolve()
    )

    discovered = _common.discover_spec_checkers(repo_root=repo_root)
    by_name = {desc.name: desc for desc in discovered}
    assert "custom-private" in by_name
    assert by_name["custom-private"].private_only is True
    assert by_name["custom-private"].available is True
    assert by_name["custom-private"].source == "overlay"
    assert by_name["custom-private"].module_path == custom_spec_file.resolve()

    custom_proc = _run_cmd(
        [sys.executable, str(repo_root / "scripts" / "verify_specs.py"), "--spec", "custom-private", "--json"],
        cwd=repo_root,
        env_overrides={"KEV_HARNESS_PRIVATE_DIR": str(synth_dir)},
    )
    assert custom_proc.returncode == 0, custom_proc.stderr
    custom_payload = json.loads(custom_proc.stdout)
    assert custom_payload["ok"] is True
    assert custom_payload["spec"] == "custom-private"
    assert custom_payload["nodes_checked"] == 18

    all_priv_proc = _run_cmd(
        [sys.executable, str(repo_root / "scripts" / "verify_specs.py"), "--spec", "all", "--json"],
        cwd=repo_root,
        env_overrides={"KEV_HARNESS_PRIVATE_DIR": str(synth_dir)},
    )
    assert all_priv_proc.returncode in (0, 1), all_priv_proc.stderr
    all_priv_payload = json.loads(all_priv_proc.stdout)
    assert all_priv_payload["private_mode"] is True
    results_by_spec = {item["spec"]: item for item in all_priv_payload["results"]}
    assert "workflow-rag" in results_by_spec
    assert results_by_spec["workflow-rag"]["private_mode"] is True
    assert "custom-private" in results_by_spec
    assert results_by_spec["custom-private"]["ok"] is True
    assert results_by_spec["custom-private"]["nodes_checked"] == 18

    # 2. Switch back to forced public mode -> immediate full restoration
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", "")

    assert overlay.is_forced_public_mode() is True
    assert overlay.is_private_mode(repo_root) is False
    assert overlay.private_dir(repo_root) is None
    assert overlay.overlay_path("data/golden/all.jsonl", repo_root=repo_root) is None
    assert overlay.overlay_path("scripts/spec_checks/custom_private.py", repo_root=repo_root) is None

    restored_roots = registry.load_roots(repo_root=repo_root)
    assert len(restored_roots) == 4
    assert set(restored_roots.keys()) == EXPECTED_PUBLIC_ROOTS

    restored_nodes = registry.load_nodes(repo_root=repo_root)
    assert len(restored_nodes) == 15
    assert all(str(node["id"]).startswith("WF-") for node in restored_nodes)
    assert registry.node_by_id("SYN-02", repo_root=repo_root) is None

    restored_specs = {desc.name for desc in _common.discover_spec_checkers(repo_root=repo_root)}
    assert "custom-private" not in restored_specs

    rejected_proc = _run_cmd(
        [sys.executable, str(repo_root / "scripts" / "verify_specs.py"), "--spec", "custom-private", "--json"],
        cwd=repo_root,
        env_overrides={"KEV_HARNESS_PRIVATE_DIR": ""},
    )
    assert rejected_proc.returncode == 2


def test_build_dataset_default_output_root_uses_private_dir_in_private_mode(
    repo_root: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: omitting --output-root in private mode must target private_dir(), never public repo_root."""
    import importlib.util

    from kevh.dataset import pipeline

    synth_priv = tmp_path / "priv_overlay"
    synth_priv.mkdir(parents=True)

    # 1. Pipeline _resolve_output_root resolves to private_dir() in private mode, repo_root in public mode.
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(synth_priv))
    assert pipeline._resolve_output_root(repo_root, None) == synth_priv.resolve()
    explicit = tmp_path / "explicit_out"
    assert pipeline._resolve_output_root(repo_root, explicit) == explicit.resolve()

    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", "")
    assert pipeline._resolve_output_root(repo_root, None) == repo_root.resolve()

    # 2. scripts/build_dataset.py main() forwards output_root=None when --output-root is omitted.
    script_path = repo_root / "scripts" / "build_dataset.py"
    spec = importlib.util.spec_from_file_location("build_dataset_cli_test", script_path)
    assert spec is not None and spec.loader is not None
    cli_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli_mod)

    captured: dict[str, object] = {}

    def _fake_build_dataset(
        *,
        repo_root: Path | None = None,
        output_root: Path | None = None,
        cache_path: Path | None = None,
        use_cache: bool = True,
    ) -> dict[str, object]:
        captured["output_root_arg"] = output_root
        captured["resolved_out_root"] = pipeline._resolve_output_root(
            repo_root if repo_root is not None else _REPO_ROOT,
            output_root,
        )
        return {
            "ok": True,
            "cache_status": {},
            "report": {
                "totals": {"all": 0, "golden": 0, "train": 0, "val": 0},
                "leakage": {
                    "source_sha256": {"global_overlap_count": 0},
                    "scenario_group_id": {"global_overlap_count": 0},
                    "near_duplicate": {"near_duplicate_count": 0},
                    "decision_core": {"near_duplicate_count": 0},
                },
                "coverage": {},
            },
        }

    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(synth_priv))
    monkeypatch.setattr(cli_mod, "build_dataset", _fake_build_dataset)

    rc = cli_mod.main(["--json"])
    assert rc == 0
    assert captured["output_root_arg"] is None
    assert captured["resolved_out_root"] == synth_priv.resolve()
    assert captured["resolved_out_root"] != repo_root.resolve()


def test_overlay_extractors_used_only_in_private_mode(
    repo_root: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Private mode dynamically prefers <private_dir>/extractors/*.py; public mode uses public extractors."""
    from kevh.dataset import pipeline
    from kevh.dataset.schema import load_l1_nodes_by_id

    synth_priv = tmp_path / "priv_extractors_overlay"
    ext_dir = synth_priv / "extractors"
    ext_dir.mkdir(parents=True)
    pub_wf01 = (repo_root / "src" / "kevh" / "dataset" / "extractors" / "wf_01.py").read_text(
        encoding="utf-8"
    )
    ov_wf01_path = ext_dir / "wf_01.py"
    ov_wf01_path.write_text(pub_wf01 + "\nOVERLAY_MARKER = 'private-overlay-wf01'\n", encoding="utf-8")

    # Private mode loads overlay wf_01.py
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(synth_priv))
    l1_nodes = load_l1_nodes_by_id(repo_root)
    priv_mods = {
        m.NODE_ID: m for m in pipeline._resolve_active_extractor_modules(l1_nodes, repo_root=repo_root)
    }
    assert Path(priv_mods["WF-01"].__file__).resolve() == ov_wf01_path.resolve()
    assert getattr(priv_mods["WF-01"], "OVERLAY_MARKER", None) == "private-overlay-wf01"

    # Forced public mode ignores overlay and loads public src/kevh/dataset/extractors/wf_01.py
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", "")
    pub_l1_nodes = load_l1_nodes_by_id(repo_root)
    pub_mods = {
        m.NODE_ID: m for m in pipeline._resolve_active_extractor_modules(pub_l1_nodes, repo_root=repo_root)
    }
    assert Path(pub_mods["WF-01"].__file__).resolve() == (
        repo_root / "src" / "kevh" / "dataset" / "extractors" / "wf_01.py"
    ).resolve()
    assert not hasattr(pub_mods["WF-01"], "OVERLAY_MARKER")
