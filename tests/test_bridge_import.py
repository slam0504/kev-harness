"""BDD/TDD tests for M13 DistillBridge import, zero-leakage split, and read-only status."""

from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import uuid

import pytest

from kevh.dataset import bridge_import
from kevh.redline import RedlineViolation

_REPO_ROOT = Path(__file__).resolve().parents[1]
_FIXTURES_DIR = _REPO_ROOT / "tests" / "fixtures" / "bridge"


@pytest.fixture()
def scratch_sandbox(repo_root: Path) -> Path:
    """Create an isolated ./.scratch/m13_test_* workspace and clean it up afterwards."""
    scratch_base = repo_root / ".scratch"
    scratch_base.mkdir(parents=True, exist_ok=True)
    sandbox = scratch_base / f"m13_test_{uuid.uuid4().hex[:12]}"
    sandbox.mkdir(parents=True, exist_ok=False)
    try:
        yield sandbox
    finally:
        shutil.rmtree(sandbox, ignore_errors=True)


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _read_jsonl(path: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _run_bridge_cli(
    args: list[str],
    *,
    repo_root: Path,
    env_overrides: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    src_path = str(repo_root / "src")
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{src_path}:{existing_pp}" if existing_pp else src_path
    if env_overrides:
        env.update(env_overrides)
    return subprocess.run(
        [sys.executable, "-m", "kevh.dataset.bridge_import", *args],
        cwd=str(repo_root),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _snapshot_tree(root: Path) -> list[tuple[str, int, int, str]]:
    entries: list[tuple[str, int, int, str]] = []
    for path in sorted(root.rglob("*")):
        st = path.lstat()
        digest = (
            hashlib.sha256(path.read_bytes()).hexdigest()
            if path.is_file() and not path.is_symlink()
            else ""
        )
        entries.append((str(path.relative_to(root)), st.st_size, st.st_mtime_ns, digest))
    return entries


def _snapshot_repo_readonly_state(repo_root: Path) -> tuple[str, list[str]]:
    proc = subprocess.run(
        ["git", "status", "--porcelain=v1", "--untracked-files=all"],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=True,
    )
    top_entries = sorted(p.name for p in repo_root.iterdir())
    return proc.stdout, top_entries


def _locate_mcts_root(repo_root: Path) -> Path:
    env_override = os.environ.get("MCTS_ROOT", "").strip()
    if env_override:
        candidate = Path(env_override).expanduser().resolve()
        if (candidate / "src" / "mcts_engine" / "export_kevh.py").is_file():
            return candidate
        raise AssertionError(
            f"MCTS_ROOT={env_override!r} does not contain src/mcts_engine/export_kevh.py"
        )

    for parent in repo_root.parents:
        candidate = parent / "mcts-dual-system"
        if (candidate / "src" / "mcts_engine" / "export_kevh.py").is_file():
            return candidate.resolve()

    raise AssertionError(
        "mcts-dual-system repository not found (fail-closed; set MCTS_ROOT to override)."
    )


# ---------------------------------------------------------------------------
# 1. Valid import & deterministic group-level split
# ---------------------------------------------------------------------------


def test_import_valid_bundle_into_private_dir(
    repo_root: Path,
    scratch_sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    private_root = scratch_sandbox / ".private"
    private_root.mkdir()
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(private_root))

    valid_bundle_path = _FIXTURES_DIR / "valid_distill_bridge.json"
    out_dir = private_root / "bridge_run_01"

    outcome = bridge_import.import_bridge_bundle(
        valid_bundle_path,
        out_dir,
        eval_ratio=0.2,
        seed=42,
        repo_root=repo_root,
    )

    assert outcome["ok"] is True
    assert outcome["schema_version"] == "distill-bridge/1"
    assert outcome["shadow_only"] is True
    assert outcome["split_zero_leakage"] is True
    assert outcome["train_count"] > 0
    assert outcome["eval_count"] > 0
    assert outcome["train_count"] + outcome["eval_count"] == 10
    assert set(outcome["l1_nodes"]) == {"WF-01", "WF-03", "WF-08", "WF-12", "WF-15"}

    train_file = out_dir / "train.jsonl"
    eval_file = out_dir / "eval.jsonl"
    manifest_file = out_dir / "manifest.json"
    assert train_file.is_file()
    assert eval_file.is_file()
    assert manifest_file.is_file()

    # Zero .tmp leftover files
    assert not list(out_dir.glob("*.tmp"))
    assert not list(out_dir.glob(".*.tmp"))

    train_records = _read_jsonl(train_file)
    eval_records = _read_jsonl(eval_file)
    assert len(train_records) == outcome["train_count"]
    assert len(eval_records) == outcome["eval_count"]

    leakage_report = bridge_import.verify_split_zero_leakage(train_records, eval_records)
    assert leakage_report["split_zero_leakage"] is True
    assert leakage_report["sample_id_overlap_count"] == 0
    assert leakage_report["group_id_overlap_count"] == 0
    assert leakage_report["source_trajectory_id_overlap_count"] == 0
    assert leakage_report["prompt_action_overlap_count"] == 0

    manifest = _load_json(manifest_file)
    assert manifest["schema_version"] == "distill-bridge/1"
    assert manifest["shadow_only"] is True
    assert manifest["split_zero_leakage"] is True
    assert manifest["train_count"] == len(train_records)
    assert manifest["eval_count"] == len(eval_records)
    local_users_prefix = "/" + "Users/"
    assert local_users_prefix not in manifest_file.read_text(encoding="utf-8")


def test_split_keeps_connected_group_and_trajectory_components_together() -> None:
    # g1 and g2 are linked via shared traj-shared; g3 is independent.
    records = [
        {
            "sample_id": "s-1",
            "group_id": "g1",
            "node_id": "WF-01",
            "task_type": "triage_route",
            "input_prompt": "Prompt one",
            "target_action": "action_one",
            "target_probability": 0.9,
            "shadow_only": True,
            "source_trajectory_id": "traj-shared",
        },
        {
            "sample_id": "s-2",
            "group_id": "g2",
            "node_id": "WF-03",
            "task_type": "doc_budget_check",
            "input_prompt": "Prompt two",
            "target_action": "action_two",
            "target_probability": 0.85,
            "shadow_only": True,
            "source_trajectory_id": "traj-shared",
        },
        {
            "sample_id": "s-3",
            "group_id": "g3",
            "node_id": "WF-08",
            "task_type": "neutrality_audit",
            "input_prompt": "Prompt three",
            "target_action": "action_three",
            "target_probability": 0.92,
            "shadow_only": True,
            "source_trajectory_id": "traj-independent",
        },
    ]

    train_a, eval_a = bridge_import.split_bridge_records(records, eval_ratio=0.2, seed=42)
    train_b, eval_b = bridge_import.split_bridge_records(records, eval_ratio=0.2, seed=42)
    assert train_a == train_b
    assert eval_a == eval_b

    report = bridge_import.verify_split_zero_leakage(train_a, eval_a)
    assert report["split_zero_leakage"] is True
    # s-1 and s-2 share traj-shared so they must reside in the same split
    train_ids = {r["sample_id"] for r in train_a}
    eval_ids = {r["sample_id"] for r in eval_a}
    assert ({"s-1", "s-2"} <= train_ids and eval_ids == {"s-3"}) or (
        {"s-1", "s-2"} <= eval_ids and train_ids == {"s-3"}
    )


# ---------------------------------------------------------------------------
# 2. Leakage detection across all 4 axes + fixture
# ---------------------------------------------------------------------------


def test_overlapping_split_fixture_is_rejected() -> None:
    fixture = _load_json(_FIXTURES_DIR / "overlapping_split_fixture.json")
    report = bridge_import.verify_split_zero_leakage(fixture["train"], fixture["eval"])
    assert report["split_zero_leakage"] is False
    assert report["sample_id_overlap_count"] == 1
    assert report["group_id_overlap_count"] == 1
    assert report["source_trajectory_id_overlap_count"] == 1
    assert report["prompt_action_overlap_count"] == 1


@pytest.mark.parametrize(
    ("axis", "field", "dup_value"),
    [
        ("sample_id_overlap_count", "sample_id", "dup-sample"),
        ("group_id_overlap_count", "group_id", "dup-group"),
        ("source_trajectory_id_overlap_count", "source_trajectory_id", "dup-traj"),
    ],
)
def test_verify_split_zero_leakage_catches_single_axis_overlap(
    axis: str,
    field: str,
    dup_value: str,
) -> None:
    train = [
        {
            "sample_id": "t-1",
            "group_id": "g-train",
            "source_trajectory_id": "traj-train",
            "input_prompt": "Train unique prompt",
            "target_action": "train_action",
        }
    ]
    eval_recs = [
        {
            "sample_id": "e-1",
            "group_id": "g-eval",
            "source_trajectory_id": "traj-eval",
            "input_prompt": "Eval unique prompt",
            "target_action": "eval_action",
        }
    ]
    train[0][field] = dup_value
    eval_recs[0][field] = dup_value

    report = bridge_import.verify_split_zero_leakage(train, eval_recs)
    assert report["split_zero_leakage"] is False
    assert report[axis] == 1


def test_verify_split_zero_leakage_catches_prompt_action_overlap() -> None:
    train = [
        {
            "sample_id": "t-1",
            "group_id": "g-train",
            "source_trajectory_id": "traj-train",
            "input_prompt": "Same prompt   text",
            "target_action": "same_action",
        }
    ]
    eval_recs = [
        {
            "sample_id": "e-1",
            "group_id": "g-eval",
            "source_trajectory_id": "traj-eval",
            "input_prompt": "Same prompt text",
            "target_action": "same_action",
        }
    ]
    report = bridge_import.verify_split_zero_leakage(train, eval_recs)
    assert report["split_zero_leakage"] is False
    assert report["prompt_action_overlap_count"] == 1


def test_verify_split_zero_leakage_missing_required_fields_fails_closed() -> None:
    empty_records_report = bridge_import.verify_split_zero_leakage([{}], [{}])
    assert empty_records_report["split_zero_leakage"] is False
    assert empty_records_report["ok"] is False
    assert "missing_required_fields" in empty_records_report["reason"]

    partial_train = [
        {
            "sample_id": "t-1",
            "group_id": "g-train",
            "source_trajectory_id": "traj-train",
            "input_prompt": "Valid prompt",
            # missing target_action
        }
    ]
    valid_eval = [
        {
            "sample_id": "e-1",
            "group_id": "g-eval",
            "source_trajectory_id": "traj-eval",
            "input_prompt": "Eval prompt",
            "target_action": "eval_action",
        }
    ]
    partial_report = bridge_import.verify_split_zero_leakage(partial_train, valid_eval)
    assert partial_report["split_zero_leakage"] is False
    assert partial_report["ok"] is False
    assert "missing_required_fields" in partial_report["reason"]
    assert "target_action" in partial_report["reason"]

    whitespace_eval = [
        {
            "sample_id": "e-1",
            "group_id": "   ",
            "source_trajectory_id": "traj-eval",
            "input_prompt": "Eval prompt",
            "target_action": "eval_action",
        }
    ]
    ws_report = bridge_import.verify_split_zero_leakage(valid_eval, whitespace_eval)
    assert ws_report["split_zero_leakage"] is False
    assert ws_report["ok"] is False
    assert "missing_required_fields" in ws_report["reason"]


# ---------------------------------------------------------------------------
# 3. Empty / single-group fail-closed behavior (zero writes)
# ---------------------------------------------------------------------------


def test_empty_and_single_group_splits_fail_closed(
    repo_root: Path,
    scratch_sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    private_root = scratch_sandbox / ".private"
    private_root.mkdir()
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(private_root))

    # Empty split verification fails closed
    assert bridge_import.verify_split_zero_leakage([], [{"sample_id": "a"}])["split_zero_leakage"] is False
    assert bridge_import.verify_split_zero_leakage([{"sample_id": "a"}], [])["split_zero_leakage"] is False

    # Empty records array in bundle
    valid_bundle = _load_json(_FIXTURES_DIR / "valid_distill_bridge.json")
    empty_bundle = copy.deepcopy(valid_bundle)
    empty_bundle["records"] = []
    empty_bundle["bridge_metadata"]["record_count"] = 0
    empty_path = scratch_sandbox / "empty_bundle.json"
    empty_path.write_text(json.dumps(empty_bundle), encoding="utf-8")

    out_empty = private_root / "should_not_exist_empty"
    with pytest.raises(bridge_import.BridgeValidationError):
        bridge_import.import_bridge_bundle(empty_path, out_empty, repo_root=repo_root)
    assert not out_empty.exists()

    # Single-group bundle (cannot produce non-empty train + eval)
    single_group = copy.deepcopy(valid_bundle)
    single_group["records"] = single_group["records"][:2]  # both grp-alpha / traj-alpha-01
    single_group["bridge_metadata"]["record_count"] = 2
    single_path = scratch_sandbox / "single_group.json"
    single_path.write_text(json.dumps(single_group), encoding="utf-8")

    out_single = private_root / "should_not_exist_single"
    with pytest.raises(bridge_import.SplitLeakageError):
        bridge_import.import_bridge_bundle(single_path, out_single, repo_root=repo_root)
    assert not out_single.exists()


# ---------------------------------------------------------------------------
# 4. L1 redline & strict schema validation (fail-closed, zero writes)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_node_id", ["WF-02", "L0-GATE", "WF-09", "UNKNOWN-99"])
def test_non_l1_node_fails_closed_zero_writes(
    bad_node_id: str,
    repo_root: Path,
    scratch_sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    private_root = scratch_sandbox / ".private"
    private_root.mkdir()
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(private_root))

    bundle = _load_json(_FIXTURES_DIR / "valid_distill_bridge.json")
    bundle["records"][0]["node_id"] = bad_node_id
    bad_path = scratch_sandbox / f"bad_{bad_node_id}.json"
    bad_path.write_text(json.dumps(bundle), encoding="utf-8")

    out_dir = private_root / f"out_{bad_node_id}"
    with pytest.raises(RedlineViolation):
        bridge_import.import_bridge_bundle(bad_path, out_dir, repo_root=repo_root)
    assert not out_dir.exists()


def test_invalid_non_l1_fixture_fails_closed(
    repo_root: Path,
    scratch_sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    private_root = scratch_sandbox / ".private"
    private_root.mkdir()
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(private_root))

    out_dir = private_root / "out_fixture_nonl1"
    with pytest.raises(RedlineViolation):
        bridge_import.import_bridge_bundle(
            _FIXTURES_DIR / "invalid_non_l1_bridge.json",
            out_dir,
            repo_root=repo_root,
        )
    assert not out_dir.exists()


def test_schema_and_shadow_only_violations_fail_closed(
    repo_root: Path,
    scratch_sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    private_root = scratch_sandbox / ".private"
    private_root.mkdir()
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(private_root))

    base = _load_json(_FIXTURES_DIR / "valid_distill_bridge.json")

    # 1. bridge_metadata.shadow_only = False
    b1 = copy.deepcopy(base)
    b1["bridge_metadata"]["shadow_only"] = False
    p1 = scratch_sandbox / "shadow_meta_false.json"
    p1.write_text(json.dumps(b1), encoding="utf-8")
    with pytest.raises(bridge_import.BridgeValidationError):
        bridge_import.import_bridge_bundle(p1, private_root / "o1", repo_root=repo_root)
    assert not (private_root / "o1").exists()

    # 2. record.shadow_only = False
    b2 = copy.deepcopy(base)
    b2["records"][0]["shadow_only"] = False
    p2 = scratch_sandbox / "shadow_rec_false.json"
    p2.write_text(json.dumps(b2), encoding="utf-8")
    with pytest.raises(bridge_import.BridgeValidationError):
        bridge_import.import_bridge_bundle(p2, private_root / "o2", repo_root=repo_root)
    assert not (private_root / "o2").exists()

    # 3. Missing required field
    b3 = copy.deepcopy(base)
    del b3["records"][0]["group_id"]
    p3 = scratch_sandbox / "missing_field.json"
    p3.write_text(json.dumps(b3), encoding="utf-8")
    with pytest.raises(bridge_import.BridgeValidationError):
        bridge_import.import_bridge_bundle(p3, private_root / "o3", repo_root=repo_root)
    assert not (private_root / "o3").exists()

    # 4. Forbidden extra field
    b4 = copy.deepcopy(base)
    b4["records"][0]["unexpected_extra"] = "bad"
    p4 = scratch_sandbox / "extra_field.json"
    p4.write_text(json.dumps(b4), encoding="utf-8")
    with pytest.raises(bridge_import.BridgeValidationError):
        bridge_import.import_bridge_bundle(p4, private_root / "o4", repo_root=repo_root)
    assert not (private_root / "o4").exists()

    # 5. Local path leak inside input_prompt
    b5 = copy.deepcopy(base)
    b5["records"][0]["input_prompt"] = "Read " + "/" + "Users/alice/secret.txt"
    p5 = scratch_sandbox / "path_leak.json"
    p5.write_text(json.dumps(b5), encoding="utf-8")
    with pytest.raises(bridge_import.BridgeValidationError):
        bridge_import.import_bridge_bundle(p5, private_root / "o5", repo_root=repo_root)
    assert not (private_root / "o5").exists()


# ---------------------------------------------------------------------------
# 5. Private directory isolation (forced public, public paths, tmp, symlink)
# ---------------------------------------------------------------------------


def test_private_isolation_blocks_forced_public_public_paths_tmp_and_symlinks(
    repo_root: Path,
    scratch_sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    valid_path = _FIXTURES_DIR / "valid_distill_bridge.json"

    # 1. Forced public mode (KEV_HARNESS_PRIVATE_DIR="") via CLI -> exit 1, zero writes
    proc_pub = _run_bridge_cli(
        ["--input", str(valid_path), "--output-dir", "bridge_pub_fail"],
        repo_root=repo_root,
        env_overrides={"KEV_HARNESS_PRIVATE_DIR": ""},
    )
    assert proc_pub.returncode == 1
    assert not (repo_root / "bridge_pub_fail").exists()

    # 2. Missing .private/ (pointing repo_root to a clean dir without .private/)
    fake_repo = scratch_sandbox / "repo_no_private"
    (fake_repo / "config").mkdir(parents=True)
    shutil.copy2(repo_root / "config" / "nodes.json", fake_repo / "config" / "nodes.json")
    monkeypatch.delenv("KEV_HARNESS_PRIVATE_DIR", raising=False)
    with pytest.raises(bridge_import.PrivateIsolationError):
        bridge_import.import_bridge_bundle(valid_path, "bridge_out", repo_root=fake_repo)
    assert not (fake_repo / ".private").exists()

    # Setup real private dir inside scratch_sandbox for remaining isolation tests
    private_root = scratch_sandbox / ".private"
    private_root.mkdir()
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(private_root))

    # 3. Public repo paths rejected
    for public_rel in ("data/bridge_leak", "src/kevh/leak", "tests/leak"):
        with pytest.raises(bridge_import.PrivateIsolationError):
            bridge_import.import_bridge_bundle(valid_path, public_rel, repo_root=repo_root)
        assert not (repo_root / public_rel).exists()

    with pytest.raises(bridge_import.PrivateIsolationError):
        bridge_import.import_bridge_bundle(
            valid_path,
            repo_root / "data" / "abs_bridge_leak",
            repo_root=repo_root,
        )
    assert not (repo_root / "data" / "abs_bridge_leak").exists()

    # 4. /tmp and /private/tmp rejected
    tmp_root = "/" + "tmp"
    priv_tmp_root = "/" + "private/" + "tmp"
    for forbidden in (f"{tmp_root}/m13_forbidden", f"{priv_tmp_root}/m13_forbidden"):
        with pytest.raises(bridge_import.PrivateIsolationError):
            bridge_import.import_bridge_bundle(valid_path, forbidden, repo_root=repo_root)

    # 5. Symlink escape inside private dir rejected
    escape_target = scratch_sandbox / "outside_dir"
    escape_target.mkdir()
    symlink_out = private_root / "escape_link"
    symlink_out.symlink_to(escape_target)
    with pytest.raises(bridge_import.PrivateIsolationError):
        bridge_import.import_bridge_bundle(valid_path, symlink_out, repo_root=repo_root)
    assert not list(escape_target.iterdir())


def test_private_dir_env_rejects_repo_root_and_public_dirs(
    repo_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    valid_path = _FIXTURES_DIR / "valid_distill_bridge.json"
    src_before = _snapshot_tree(repo_root / "src")
    repo_before = _snapshot_repo_readonly_state(repo_root)

    forbidden_private_roots = [
        repo_root,
        repo_root / "src",
        repo_root / "tests",
        repo_root / "data",
        repo_root / "docs",
        repo_root / "config",
        repo_root / "scripts",
        repo_root / "reports",
        repo_root.parent,
    ]

    for bad_root in forbidden_private_roots:
        monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(bad_root))
        probe_target = bad_root / "m13_probe_never_written"

        with pytest.raises(bridge_import.PrivateIsolationError):
            bridge_import.resolve_private_output_dir(probe_target, repo_root=repo_root)
        with pytest.raises(bridge_import.PrivateIsolationError):
            bridge_import.resolve_private_output_dir(
                "m13_rel_probe_never_written",
                repo_root=repo_root,
            )
        assert not probe_target.exists()
        assert not (repo_root / "m13_rel_probe_never_written").exists()

        cli_abs = _run_bridge_cli(
            ["--input", str(valid_path), "--output-dir", str(probe_target)],
            repo_root=repo_root,
            env_overrides={"KEV_HARNESS_PRIVATE_DIR": str(bad_root)},
        )
        assert cli_abs.returncode == 1
        assert not probe_target.exists()

        cli_rel = _run_bridge_cli(
            ["--input", str(valid_path), "--output-dir", "m13_rel_probe_never_written"],
            repo_root=repo_root,
            env_overrides={"KEV_HARNESS_PRIVATE_DIR": str(bad_root)},
        )
        assert cli_rel.returncode == 1
        assert not (repo_root / "m13_rel_probe_never_written").exists()

    assert _snapshot_tree(repo_root / "src") == src_before
    assert _snapshot_repo_readonly_state(repo_root) == repo_before


# ---------------------------------------------------------------------------
# 6. --status --json (read-only, zero path leaks, platform check)
# ---------------------------------------------------------------------------


def test_status_json_readonly_no_path_leak_and_platform_check(
    repo_root: Path,
    scratch_sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo_before = _snapshot_repo_readonly_state(repo_root)
    proc = _run_bridge_cli(
        ["--status", "--json"],
        repo_root=repo_root,
        env_overrides={"KEV_HARNESS_PRIVATE_DIR": ""},
    )
    repo_after = _snapshot_repo_readonly_state(repo_root)
    assert repo_before == repo_after
    assert proc.returncode == 0, proc.stderr

    payload = json.loads(proc.stdout)
    assert payload["schema"] == "kevh-bridge-status/1"
    assert payload["shadow_only"] is True
    assert payload["private_dir_available"] is False
    assert payload["l1_nodes"] == ["WF-01", "WF-03", "WF-08", "WF-12", "WF-15"]
    assert isinstance(payload["platform"]["supported"], bool)
    assert isinstance(payload["platform"]["reason"], str)
    assert payload["platform"]["reason"]
    assert payload["split_status"]["checked"] is False
    assert payload["split_status"]["split_zero_leakage"] is None

    # Zero host path leaks
    local_users_prefix = "/" + "Users/"
    assert local_users_prefix not in proc.stdout
    home_str = str(Path.home())
    if home_str and home_str != "/":
        assert home_str not in proc.stdout

    # Simulated unsupported platform (Linux/x86_64) explicitly fails/reports unsupported with reason
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    monkeypatch.setattr(platform, "machine", lambda: "x86_64")
    sim_status = bridge_import.get_bridge_status(repo_root=repo_root)
    assert sim_status["platform"]["supported"] is False
    assert "Linux/x86_64" in sim_status["platform"]["reason"]
    assert "Darwin/arm64" in sim_status["platform"]["reason"]


def test_status_json_verifies_valid_leaky_and_missing_field_split_dirs(
    repo_root: Path,
    scratch_sandbox: Path,
) -> None:
    private_root = scratch_sandbox / ".private"
    private_root.mkdir()
    valid_split_dir = private_root / "valid_split"

    # Populate valid split via CLI
    imp = _run_bridge_cli(
        [
            "--input",
            str(_FIXTURES_DIR / "valid_distill_bridge.json"),
            "--output-dir",
            str(valid_split_dir),
            "--json",
        ],
        repo_root=repo_root,
        env_overrides={"KEV_HARNESS_PRIVATE_DIR": str(private_root)},
    )
    assert imp.returncode == 0, imp.stderr

    valid_before = _snapshot_tree(valid_split_dir)
    repo_before_valid = _snapshot_repo_readonly_state(repo_root)
    ok_status = _run_bridge_cli(
        ["--status", "--json", "--split-dir", str(valid_split_dir)],
        repo_root=repo_root,
        env_overrides={"KEV_HARNESS_PRIVATE_DIR": str(private_root)},
    )
    assert _snapshot_tree(valid_split_dir) == valid_before
    assert _snapshot_repo_readonly_state(repo_root) == repo_before_valid
    assert ok_status.returncode == 0, ok_status.stderr
    ok_payload = json.loads(ok_status.stdout)
    assert ok_payload["private_dir_available"] is True
    assert ok_payload["split_status"]["checked"] is True
    assert ok_payload["split_status"]["split_zero_leakage"] is True

    # Build leaky split dir from overlapping_split_fixture.json (strictly read-only check)
    leaky_dir = scratch_sandbox / "leaky_split"
    leaky_dir.mkdir()
    fixture = _load_json(_FIXTURES_DIR / "overlapping_split_fixture.json")
    (leaky_dir / "train.jsonl").write_text(
        "\n".join(json.dumps(r) for r in fixture["train"]) + "\n", encoding="utf-8"
    )
    (leaky_dir / "eval.jsonl").write_text(
        "\n".join(json.dumps(r) for r in fixture["eval"]) + "\n", encoding="utf-8"
    )

    leaky_before = _snapshot_tree(leaky_dir)
    repo_before_leaky = _snapshot_repo_readonly_state(repo_root)
    bad_status = _run_bridge_cli(
        ["--status", "--json", "--split-dir", str(leaky_dir)],
        repo_root=repo_root,
        env_overrides={"KEV_HARNESS_PRIVATE_DIR": ""},
    )
    assert _snapshot_tree(leaky_dir) == leaky_before
    assert _snapshot_repo_readonly_state(repo_root) == repo_before_leaky
    assert bad_status.returncode == 1
    bad_payload = json.loads(bad_status.stdout)
    assert bad_payload["split_status"]["checked"] is True
    assert bad_payload["split_status"]["split_zero_leakage"] is False
    assert ("/" + "Users/") not in bad_status.stdout

    # Build missing-required-fields split dir (must fail-closed with exit 1)
    missing_dir = scratch_sandbox / "missing_fields_split"
    missing_dir.mkdir()
    (missing_dir / "train.jsonl").write_text("{}\n", encoding="utf-8")
    (missing_dir / "eval.jsonl").write_text(
        json.dumps({"sample_id": "only-id"}) + "\n", encoding="utf-8"
    )

    missing_before = _snapshot_tree(missing_dir)
    repo_before_missing = _snapshot_repo_readonly_state(repo_root)
    missing_status = _run_bridge_cli(
        ["--status", "--json", "--split-dir", str(missing_dir)],
        repo_root=repo_root,
        env_overrides={"KEV_HARNESS_PRIVATE_DIR": ""},
    )
    assert _snapshot_tree(missing_dir) == missing_before
    assert _snapshot_repo_readonly_state(repo_root) == repo_before_missing
    assert missing_status.returncode == 1
    missing_payload = json.loads(missing_status.stdout)
    assert missing_payload["split_status"]["checked"] is True
    assert missing_payload["split_status"]["split_zero_leakage"] is False
    assert missing_payload["split_status"]["ok"] is False
    assert "missing_required_fields" in missing_payload["split_status"]["reason"]
    assert ("/" + "Users/") not in missing_status.stdout


# ---------------------------------------------------------------------------
# 7. Cross-repo integration with M12 mcts_engine.export_kevh (--require-kevh)
# ---------------------------------------------------------------------------


def _require_apple_silicon_or_skip() -> dict[str, object]:
    info = bridge_import.check_platform_support()
    if not info["supported"]:
        pytest.skip(f"kev-harness requires macOS Apple Silicon: {info['reason']}")
    return info


def test_cross_repo_integration_skips_explicitly_on_unsupported_platform(
    repo_root: Path,
    scratch_sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    monkeypatch.setattr(platform, "machine", lambda: "x86_64")

    with pytest.raises(pytest.skip.Exception) as exc_info:
        test_cross_repo_m12_export_kevh_to_m13_bridge_import(
            repo_root=repo_root,
            scratch_sandbox=scratch_sandbox,
        )

    skip_msg = str(exc_info.value)
    assert "kev-harness requires macOS Apple Silicon" in skip_msg
    assert "Linux/x86_64" in skip_msg
    assert "Darwin/arm64" in skip_msg


def test_cross_repo_m12_export_kevh_to_m13_bridge_import(
    repo_root: Path,
    scratch_sandbox: Path,
) -> None:
    _require_apple_silicon_or_skip()
    mcts_root = _locate_mcts_root(repo_root)
    private_root = scratch_sandbox / ".private"
    private_root.mkdir()

    export_rel = "m12_exported_bundle.json"
    export_env = dict(os.environ)
    export_env["PYTHONDONTWRITEBYTECODE"] = "1"
    export_env["KEV_HARNESS_PRIVATE_DIR"] = str(private_root)
    export_env["PYTHONPATH"] = f"{mcts_root / 'src'}:{repo_root / 'src'}"

    m12_proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "mcts_engine.export_kevh",
            "--input",
            str(_FIXTURES_DIR / "valid_distill_bridge.json"),
            "--output",
            export_rel,
            "--repo-root",
            str(mcts_root),
            "--require-kevh",
            "--kevh-root",
            str(repo_root),
        ],
        cwd=str(repo_root),
        env=export_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert m12_proc.returncode == 0, f"m12 export failed: {m12_proc.stderr}"
    m12_summary = json.loads(m12_proc.stdout)
    assert m12_summary["ok"] is True
    assert m12_summary["kevh_guard_enforced"] is True
    assert m12_summary["shadow_only"] is True
    assert m12_summary["schema_version"] == "distill-bridge/1"

    exported_bundle_path = private_root / export_rel
    assert exported_bundle_path.is_file()

    # Now import via M13 bridge_import CLI
    import_proc = _run_bridge_cli(
        [
            "--input",
            str(exported_bundle_path),
            "--output-dir",
            "m13_imported_split",
            "--json",
        ],
        repo_root=repo_root,
        env_overrides={"KEV_HARNESS_PRIVATE_DIR": str(private_root)},
    )
    assert import_proc.returncode == 0, f"m13 import failed: {import_proc.stderr}"
    import_payload = json.loads(import_proc.stdout)
    assert import_payload["ok"] is True
    assert import_payload["shadow_only"] is True
    assert import_payload["split_zero_leakage"] is True
    assert import_payload["train_count"] > 0
    assert import_payload["eval_count"] > 0

    status_proc = _run_bridge_cli(
        ["--status", "--json", "--split-dir", "m13_imported_split"],
        repo_root=repo_root,
        env_overrides={"KEV_HARNESS_PRIVATE_DIR": str(private_root)},
    )
    assert status_proc.returncode == 0, status_proc.stderr
    status_payload = json.loads(status_proc.stdout)
    assert status_payload["split_status"]["split_zero_leakage"] is True
