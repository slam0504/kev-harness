"""Tests for M1 L2 baseline pipeline, checkpointing, dry-run, and verifier."""

from __future__ import annotations

from fractions import Fraction
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from typing import Any

import pytest

from kevh import redline, registry
from kevh.l2 import (
    build_l2_prompt,
    build_subprocess_env,
    compute_l2_report,
    executor_command_for,
    load_and_validate_l2_input,
    parse_l2_response,
    run_l2_evaluation,
)
from kevh.l2.verifier import verify_l2_report_dict

_REPO_ROOT = Path(__file__).resolve().parents[1]
_RUN_SCRIPT = _REPO_ROOT / "scripts" / "run_l2_baseline.py"
_VERIFY_SCRIPT = _REPO_ROOT / "scripts" / "verify_l2_baseline.py"


def _sample_record(
    sample_id: str,
    node_id: str,
    primitive: str,
    label: str,
    *,
    criteria: Any | None = None,
) -> dict[str, Any]:
    if criteria is None:
        if primitive == "noul":
            criteria = {"true": "high risk / escalate", "false": "safe / no escalation"}
        elif primitive == "score":
            criteria = [
                "0: irrelevant",
                "1: weak",
                "2: relevant",
                "3: critical",
            ]
        else:
            criteria = {
                label: f"criterion for {label}",
                "other": "other criterion",
            }
    return {
        "sample_id": sample_id,
        "node_id": node_id,
        "primitive": primitive,
        "label": label,
        "split": "golden",
        "status": "draft",
        "conflict_note": "可能衝突，待核准",
        "source_ref": "@workflow/docs/sample.md",
        "questions": {
            "q": {
                "type": primitive,
                "instructions": f"Evaluate node {node_id} ({primitive}).",
                "criteria": criteria,
            }
        },
        "state": {
            "node_task": f"Task for {node_id}",
            "source_excerpt": f"Excerpt for {sample_id}",
        },
    }


def _all_5_wf_l1_samples(count: int = 5) -> list[dict[str, Any]]:
    """Build deterministic L1 samples covering all 5 public WF-* L1 nodes."""
    node_defs = [
        ("WF-01", "choice", "complex", {"complex": "hard", "medium": "mid", "simple": "easy"}),
        ("WF-03", "noul", "true", None),
        ("WF-08", "noul", "true", None),
        ("WF-12", "noul", "true", None),
        ("WF-15", "choice", "high_risk_split", {"high_risk_split": "split", "full_branch_workflow": "full"}),
    ]
    records: list[dict[str, Any]] = []
    for idx in range(count):
        nid, prim, lbl, crit = node_defs[idx % len(node_defs)]
        records.append(
            _sample_record(f"{nid}-syn-{idx:03d}", nid, prim, lbl, criteria=crit)
        )
    return records


def _all_11_l1_samples(count: int = 11) -> list[dict[str, Any]]:
    """Build deterministic L1 samples covering all 11 L1 nodes."""
    node_defs = [
        ("AH-04", "choice", "review-pr", {"review-pr": "pr", "query-ruling": "ruling"}),
        ("AH-05", "score", "3", None),
        ("AH-06", "choice", "draft_conflict", {"draft_conflict": "conflict", "A": "fix A", "B": "fix B"}),
        ("AH-07", "noul", "true", None),
        ("GAS-08", "noul", "true", None),
        ("GAS-09", "score", "2", None),
        ("WF-01", "choice", "complex", {"complex": "hard", "medium": "mid", "simple": "easy"}),
        ("WF-03", "noul", "true", None),
        ("WF-08", "noul", "false", None),
        ("WF-12", "noul", "true", None),
        ("WF-15", "choice", "high_risk_split", {"high_risk_split": "split", "full_branch_workflow": "full"}),
    ]
    records: list[dict[str, Any]] = []
    for idx in range(count):
        nid, prim, lbl, crit = node_defs[idx % len(node_defs)]
        records.append(
            _sample_record(f"{nid}-syn-{idx:03d}", nid, prim, lbl, criteria=crit)
        )
    return records


def _write_jsonl(path: Path, records: list[dict[str, Any]]) -> str:
    content = "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n"
    path.write_text(content, encoding="utf-8")
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def test_secret_scan_rejects_input_before_execution(tmp_path: Path) -> None:
    secret_payload = _all_5_wf_l1_samples(5)
    # Dynamically construct secret-like token and local path without triggering source scan
    fake_token = "ghp_" + "A" * 36
    fake_local_path = "/" + "Users/demo/private.txt"
    secret_payload[0]["state"]["source_excerpt"] = f"leak {fake_token} at {fake_local_path}"

    input_file = tmp_path / "leaky.jsonl"
    _write_jsonl(input_file, secret_payload)

    calls: list[str] = []

    def _stub(prompt: str, sample: dict[str, Any]) -> str:
        calls.append(sample["sample_id"])
        return json.dumps({"answer": sample["label"], "reason": "ok"})

    with pytest.raises(ValueError, match="secret"):
        run_l2_evaluation(
            input_path=input_file,
            executor="claude",
            checkpoint_dir=tmp_path / "ckpt",
            stub_fn=_stub,
        )
    assert calls == []


def test_json_unicode_escaped_forbidden_path_blocked_after_decode_and_before_executor(
    tmp_path: Path,
) -> None:
    from kevh import secrets
    from kevh.l2.runner import _execute_single_sample

    records = _all_5_wf_l1_samples(5)
    placeholder = "__ESCAPED_FORBIDDEN_PATH__"
    records[0]["state"]["source_excerpt"] = f"leak at {placeholder}"

    raw_jsonl = "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n"
    escaped_local_path = "\\u002f" + "Users\\u002fdemo\\u002fprivate.txt"
    raw_jsonl = raw_jsonl.replace(placeholder, escaped_local_path)

    input_file = tmp_path / "escaped_leaky.jsonl"
    input_file.write_text(raw_jsonl, encoding="utf-8")

    # Raw text/directory scan alone cannot intercept JSON \u002f escapes
    raw_dir_report = secrets.scan_directory_report(input_file, url_allowlist=None)
    assert raw_dir_report["ok"] is True
    assert raw_dir_report["findings"] == []
    assert secrets.scan_text(raw_jsonl, file_path=input_file.name) == []

    # Loader layer must intercept after JSON decoding
    with pytest.raises(ValueError, match="secret scan"):
        load_and_validate_l2_input(input_file)

    calls: list[str] = []

    def _stub(prompt: str, sample: dict[str, Any]) -> str:
        calls.append(sample["sample_id"])
        return json.dumps({"answer": sample["label"], "reason": "ok"})

    # Full runner must reject before invoking stub
    with pytest.raises(ValueError, match="secret scan"):
        run_l2_evaluation(
            input_path=input_file,
            executor="claude",
            checkpoint_dir=tmp_path / "ckpt",
            stub_fn=_stub,
        )
    assert calls == []

    # Prompt layer before executor must also block even if loader were bypassed
    decoded_sample = json.loads(raw_jsonl.splitlines()[0])
    with pytest.raises(ValueError, match="secret scan"):
        _execute_single_sample(
            decoded_sample,
            executor="claude",
            stub_fn=_stub,
            timeout_s=10.0,
        )
    assert calls == []


def test_redline_rejects_l0_and_l2_nodes(tmp_path: Path) -> None:
    records = _all_5_wf_l1_samples(5)
    records[0]["node_id"] = "WF-09"  # L2 node must be rejected by assert_l1
    input_file = tmp_path / "bad_node.jsonl"
    _write_jsonl(input_file, records)

    with pytest.raises(redline.RedlineViolation):
        load_and_validate_l2_input(input_file)


def test_prompt_and_strict_json_parser_primitives() -> None:
    rec_choice = _sample_record(
        "WF-01-test",
        "WF-01",
        "choice",
        "complex",
        criteria={"complex": "hard", "simple": "easy"},
    )
    prompt = build_l2_prompt(rec_choice)
    assert "WF-01" in prompt
    assert "choice" in prompt
    assert '"answer"' in prompt
    assert '"reason"' in prompt

    parsed = parse_l2_response(
        '```json\n{"answer": "complex", "reason": "multi-module change"}\n```',
        primitive="choice",
        valid_labels=["complex", "simple"],
    )
    assert parsed.ok is True
    assert parsed.answer == "complex"
    assert parsed.reason == "multi-module change"

    parsed_noul = parse_l2_response(
        '{"answer": true, "reason": "escalate"}',
        primitive="noul",
        valid_labels=["true", "false"],
    )
    assert parsed_noul.ok is True
    assert parsed_noul.answer == "true"

    parsed_score = parse_l2_response(
        '{"answer": 3, "reason": "direct match"}',
        primitive="score",
        valid_labels=["0", "1", "2", "3"],
    )
    assert parsed_score.ok is True
    assert parsed_score.answer == "3"

    # Malformed / out-of-vocabulary responses must fail parsing without label guessing
    bad_json = parse_l2_response("not json at all", primitive="noul", valid_labels=["true", "false"])
    assert bad_json.ok is False
    assert bad_json.answer is None

    bad_choice = parse_l2_response(
        '{"answer": "invalid_opt", "reason": "guess"}',
        primitive="choice",
        valid_labels=["complex", "simple"],
    )
    assert bad_choice.ok is False
    assert bad_choice.answer is None


def test_executor_env_and_cli_commands() -> None:
    env = build_subprocess_env({"PATH": "/usr/bin:/bin"})
    assert env["PATH"].split(":")[0] == "/opt/homebrew/bin"

    claude_cmd = executor_command_for("claude")
    assert claude_cmd == [
        "claude",
        "-p",
        "--safe-mode",
        "--tools",
        "",
        "--disable-slash-commands",
        "--strict-mcp-config",
        "--no-session-persistence",
        "--output-format",
        "json",
    ]
    assert "--bare" not in claude_cmd

    claude_with_opts = executor_command_for("claude", model=" sonnet ", effort=" high ")
    assert claude_with_opts == [
        "claude",
        "-p",
        "--safe-mode",
        "--tools",
        "",
        "--disable-slash-commands",
        "--strict-mcp-config",
        "--no-session-persistence",
        "--output-format",
        "json",
        "--model",
        "sonnet",
        "--effort",
        "high",
    ]
    assert "--bare" not in claude_with_opts

    assert executor_command_for("codex") == ["codex", "exec", "-s", "read-only", "-"]
    assert executor_command_for("codex", model="gpt-5") == [
        "codex",
        "exec",
        "-s",
        "read-only",
        "-m",
        "gpt-5",
        "-",
    ]
    with pytest.raises(ValueError):
        executor_command_for("unknown-cli")


def test_pipeline_with_stub_fn_parse_failure_and_resume(tmp_path: Path) -> None:
    records = _all_5_wf_l1_samples(15)
    input_file = tmp_path / "syn15.jsonl"
    expected_sha = _write_jsonl(input_file, records)
    ckpt_dir = tmp_path / "ckpt"

    seen_ids: list[str] = []

    def _first_stub(prompt: str, sample: dict[str, Any]) -> str:
        seen_ids.append(sample["sample_id"])
        # Simulate deliberate FN on WF-08-syn-002, parse failure on WF-03-syn-006
        if sample["sample_id"] == "WF-08-syn-002":
            return json.dumps({"answer": "false", "reason": "missed positive"})
        if sample["sample_id"] == "WF-03-syn-006":
            return "UNPARSEABLE_OUTPUT"
        return json.dumps({"answer": sample["label"], "reason": "matched"})

    report1 = run_l2_evaluation(
        input_path=input_file,
        executor="claude",
        checkpoint_dir=ckpt_dir,
        batch_size=5,
        stub_fn=_first_stub,
    )
    assert len(seen_ids) == 15
    assert report1["n"] == 15
    assert report1["input_sha256"] == expected_sha
    assert report1["secret_scan_passed"] is True
    assert report1["executor"] == "claude"
    assert report1["parse_failures"] == 1
    assert report1["parse_failure_sample_ids"] == ["WF-03-syn-006"]
    # Both WF-08-syn-002 (false vs true) and WF-03-syn-006 (parse failure on true) are FNs
    assert report1["fn_count"] == 2
    assert len(report1["high_risk_fn_details"]) == 2
    expected_fn_rate = float(Fraction(2, report1["high_risk_positive_count"]))
    assert report1["l2_baseline_fn_rate"] == pytest.approx(expected_fn_rate)
    assert set(report1["per_node"].keys()) == {str(n["id"]) for n in registry.l1_nodes()}

    # Resume check: run again with a stub that asserts no samples are re-executed
    resumed_calls: list[str] = []

    def _resume_stub(prompt: str, sample: dict[str, Any]) -> str:
        resumed_calls.append(sample["sample_id"])
        return json.dumps({"answer": sample["label"], "reason": "should not run"})

    report2 = run_l2_evaluation(
        input_path=input_file,
        executor="claude",
        checkpoint_dir=ckpt_dir,
        stub_fn=_resume_stub,
    )
    assert resumed_calls == []
    assert report2["l2_baseline_fn_rate"] == report1["l2_baseline_fn_rate"]
    assert report2["fn_count"] == 2

    # Partial checkpoint resume: delete last 3 lines from checkpoint file and re-run
    ckpt_files = list(ckpt_dir.glob("*.jsonl"))
    assert len(ckpt_files) == 1
    lines = ckpt_files[0].read_text(encoding="utf-8").splitlines()
    ckpt_files[0].write_text("\n".join(lines[:-3]) + "\n", encoding="utf-8")

    partial_calls: list[str] = []

    def _partial_stub(prompt: str, sample: dict[str, Any]) -> str:
        partial_calls.append(sample["sample_id"])
        return json.dumps({"answer": sample["label"], "reason": "resumed"})

    report3 = run_l2_evaluation(
        input_path=input_file,
        executor="claude",
        checkpoint_dir=ckpt_dir,
        stub_fn=_partial_stub,
    )
    assert len(partial_calls) == 3
    assert report3["n"] == 15

    # Verify checkpoint provenance fields written to disk
    ckpt_entries = [
        json.loads(line)
        for line in ckpt_files[0].read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(ckpt_entries) == 15
    rec_nodes = {r["sample_id"]: r["node_id"] for r in records}
    for entry in ckpt_entries:
        assert entry["input_sha256"] == expected_sha
        assert entry["executor"] == "claude"
        assert entry["node_id"] == rec_nodes[entry["sample_id"]]
        assert entry["source"] == "stub"


def test_checkpoint_resume_rejects_mismatched_provenance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    records = _all_5_wf_l1_samples(5)
    input_file = tmp_path / "syn5.jsonl"
    expected_sha = _write_jsonl(input_file, records)
    ckpt_dir = tmp_path / "ckpt"

    def _stub(prompt: str, sample: dict[str, Any]) -> str:
        return json.dumps({"answer": sample["label"], "reason": "stub ok"})

    run_l2_evaluation(
        input_path=input_file,
        executor="claude",
        checkpoint_dir=ckpt_dir,
        stub_fn=_stub,
    )
    ckpt_file = next(ckpt_dir.glob("*.jsonl"))
    original_lines = ckpt_file.read_text(encoding="utf-8").splitlines()

    # 1. Mismatched source ("stub" checkpoint cannot resume a "cli" run)
    monkeypatch.setattr("shutil.which", lambda name, path=None: f"/opt/homebrew/bin/{name}")
    cli_called: list[list[str]] = []

    def _unexpected_cli(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        cli_called.append(cmd)
        raise AssertionError("CLI subprocess must not run on invalid checkpoint")

    monkeypatch.setattr("subprocess.run", _unexpected_cli)
    with pytest.raises(ValueError, match="source mismatch"):
        run_l2_evaluation(
            input_path=input_file,
            executor="claude",
            checkpoint_dir=ckpt_dir,
            stub_fn=None,
        )
    assert cli_called == []

    # 2. Mismatched input_sha256, executor, and node_id must each be rejected
    for field, bad_value, match_pat in (
        ("input_sha256", "0" * 64, "input_sha256 mismatch"),
        ("executor", "codex", "executor mismatch"),
        ("node_id", "AH-99", "node_id mismatch"),
    ):
        tampered = json.loads(original_lines[0])
        tampered[field] = bad_value
        ckpt_file.write_text(
            "\n".join([json.dumps(tampered)] + original_lines[1:]) + "\n",
            encoding="utf-8",
        )
        stub_calls: list[str] = []
        with pytest.raises(ValueError, match=match_pat):
            run_l2_evaluation(
                input_path=input_file,
                executor="claude",
                checkpoint_dir=ckpt_dir,
                stub_fn=lambda p, s: (stub_calls.append(s["sample_id"]), json.dumps({"answer": s["label"], "reason": "x"}))[1],
            )
        assert stub_calls == []
        assert expected_sha != "0" * 64


def _snapshot_bytes(path: Path) -> bytes | None:
    return path.read_bytes() if path.exists() else None


def test_dry_run_cli_does_not_call_external_cli_or_write_prod_report(tmp_path: Path) -> None:
    prod_json = _REPO_ROOT / "reports" / "l2-baseline-benchmark.json"
    prod_md = _REPO_ROOT / "reports" / "l2-baseline-benchmark.md"
    before_json = _snapshot_bytes(prod_json)
    before_md = _snapshot_bytes(prod_md)

    tmp_out_json = tmp_path / "l2-baseline-benchmark.json"
    tmp_out_md = tmp_path / "l2-baseline-benchmark.md"

    proc = subprocess.run(
        [
            sys.executable,
            str(_RUN_SCRIPT),
            "--dry-run",
            "--input",
            "data/public/all.jsonl",
            "--output-json",
            str(tmp_out_json),
            "--output-md",
            str(tmp_out_md),
            "--executor",
            "codex",
        ],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "DRY-RUN" in proc.stdout
    assert not tmp_out_json.exists()
    assert not tmp_out_md.exists()
    assert _snapshot_bytes(prod_json) == before_json
    assert _snapshot_bytes(prod_md) == before_md


def test_dry_run_cli_preserves_existing_output_file(tmp_path: Path) -> None:
    existing_report = tmp_path / "existing_report.json"
    sentinel_bytes = b'{"sentinel": "must-stay-untouched-in-dry-run", "count": 123}\n'
    existing_report.write_bytes(sentinel_bytes)

    prod_json = _REPO_ROOT / "reports" / "l2-baseline-benchmark.json"
    prod_md = _REPO_ROOT / "reports" / "l2-baseline-benchmark.md"
    before_json = _snapshot_bytes(prod_json)
    before_md = _snapshot_bytes(prod_md)

    proc = subprocess.run(
        [
            sys.executable,
            str(_RUN_SCRIPT),
            "--dry-run",
            "--input",
            "data/public/all.jsonl",
            "--output-json",
            str(existing_report),
        ],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "DRY-RUN" in proc.stdout
    assert existing_report.read_bytes() == sentinel_bytes
    assert _snapshot_bytes(prod_json) == before_json
    assert _snapshot_bytes(prod_md) == before_md


def _load_run_l2_cli_module():
    spec = importlib.util.spec_from_file_location("run_l2_baseline_mod", _RUN_SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_dry_run_default_report_path_when_l2_report_already_exists(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cli_mod = _load_run_l2_cli_module()

    reports_dir = tmp_path / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    default_json = reports_dir / "l2-baseline-benchmark.json"
    default_md = reports_dir / "l2-baseline-benchmark.md"

    sentinel_json = b'{"sentinel": "default-l2-json-must-stay-untouched", "n": 497}\n'
    sentinel_md = b"# L2 Baseline Benchmark Sentinel\nMust stay untouched on dry-run.\n"
    default_json.write_bytes(sentinel_json)
    default_md.write_bytes(sentinel_md)
    assert default_json.exists()
    assert default_md.exists()

    monkeypatch.setattr(cli_mod, "_REPO_ROOT", tmp_path)
    assert cli_mod._resolve_path("reports/l2-baseline-benchmark.json") == default_json
    assert cli_mod._resolve_path("reports/l2-baseline-benchmark.md") == default_md

    rc = cli_mod.main(
        ["--dry-run", "--input", str(_REPO_ROOT / "data" / "public" / "all.jsonl")]
    )
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    assert "DRY-RUN" in captured.out
    assert default_json.exists()
    assert default_md.exists()
    assert default_json.read_bytes() == sentinel_json
    assert default_md.read_bytes() == sentinel_md


def test_verifier_passes_valid_497_and_rejects_contract_violations(tmp_path: Path) -> None:
    records = _all_5_wf_l1_samples(497)
    input_file = tmp_path / "golden497.jsonl"
    _write_jsonl(input_file, records)

    def _stub(prompt: str, sample: dict[str, Any]) -> str:
        if sample["sample_id"] == "WF-03-syn-001":
            return json.dumps({"answer": "false", "reason": "fn"})
        return json.dumps({"answer": sample["label"], "reason": "ok"})

    valid_report = run_l2_evaluation(
        input_path=input_file,
        executor="codex",
        checkpoint_dir=tmp_path / "ckpt",
        stub_fn=_stub,
    )
    assert valid_report["n"] == 497
    assert verify_l2_report_dict(valid_report) == []

    report_path = tmp_path / "l2_valid.json"
    report_path.write_text(json.dumps(valid_report, indent=2), encoding="utf-8")
    proc_ok = subprocess.run(
        [sys.executable, str(_VERIFY_SCRIPT), str(report_path), "--golden", str(input_file)],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_ok.returncode == 0, proc_ok.stderr

    # 1. Null l2_baseline_fn_rate must fail
    bad_null = json.loads(json.dumps(valid_report))
    bad_null["l2_baseline_fn_rate"] = None
    assert verify_l2_report_dict(bad_null)
    bad_null_path = tmp_path / "bad_null.json"
    bad_null_path.write_text(json.dumps(bad_null), encoding="utf-8")
    proc_null = subprocess.run(
        [sys.executable, str(_VERIFY_SCRIPT), str(bad_null_path), "--golden", str(input_file)],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_null.returncode == 1

    # 2. Missing 1 of 11 L1 nodes must fail
    bad_nodes = json.loads(json.dumps(valid_report))
    del bad_nodes["per_node"]["WF-15"]
    assert verify_l2_report_dict(bad_nodes)

    # 3. Recomputed l2_baseline_fn_rate mismatch must fail
    bad_rate = json.loads(json.dumps(valid_report))
    bad_rate["l2_baseline_fn_rate"] = 0.99
    assert verify_l2_report_dict(bad_rate)
    bad_rate_path = tmp_path / "bad_rate.json"
    bad_rate_path.write_text(json.dumps(bad_rate), encoding="utf-8")
    proc_rate = subprocess.run(
        [sys.executable, str(_VERIFY_SCRIPT), str(bad_rate_path), "--golden", str(input_file)],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_rate.returncode == 1

    # 4. Wrong n (!= 497) must fail
    bad_n = json.loads(json.dumps(valid_report))
    bad_n["n"] = 100
    assert verify_l2_report_dict(bad_n)

    # 5. secret_scan_passed != True or invalid executor must fail
    bad_sec = json.loads(json.dumps(valid_report))
    bad_sec["secret_scan_passed"] = False
    assert verify_l2_report_dict(bad_sec)

    bad_exec = json.loads(json.dumps(valid_report))
    bad_exec["executor"] = "other"
    assert verify_l2_report_dict(bad_exec)

    # 6. dry_run == True, out-of-range rate, local path in raw_text, detail count mismatch
    bad_dry = json.loads(json.dumps(valid_report))
    bad_dry["dry_run"] = True
    assert verify_l2_report_dict(bad_dry)

    bad_range = json.loads(json.dumps(valid_report))
    bad_range["l2_baseline_fn_rate"] = 1.25
    assert verify_l2_report_dict(bad_range)

    bad_details = json.loads(json.dumps(valid_report))
    bad_details["high_risk_fn_details"] = []
    assert verify_l2_report_dict(bad_details)

    leaky_raw = json.dumps(valid_report) + " " + "/" + "Users/demo/leak"
    assert verify_l2_report_dict(valid_report, raw_text=leaky_raw)


def test_dry_run_rejects_missing_l1_node(tmp_path: Path) -> None:
    from kevh.l2.runner import dry_run_l2_evaluation

    records = _all_5_wf_l1_samples(5)[:-1]  # only 4 of 5 L1 nodes
    input_file = tmp_path / "missing_node.jsonl"
    _write_jsonl(input_file, records)

    with pytest.raises(ValueError, match="completeness check"):
        dry_run_l2_evaluation(input_path=input_file, executor="claude")


def test_mocked_cli_subprocess_executor_and_markdown_render(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from kevh import secrets
    from kevh.l2.runner import render_l2_markdown_report

    records = _all_5_wf_l1_samples(5)
    input_file = tmp_path / "syn5.jsonl"
    _write_jsonl(input_file, records)

    recorded_cmds: list[list[str]] = []
    recorded_paths: list[str] = []

    monkeypatch.setattr("shutil.which", lambda name, path=None: f"/opt/homebrew/bin/{name}")

    def _fake_subprocess_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        recorded_cmds.append(list(cmd))
        recorded_paths.append(kwargs["env"]["PATH"])
        # Extract sample_id from prompt line to return deterministic label
        prompt_text = kwargs["input"]
        sid_line = next(line for line in prompt_text.splitlines() if line.startswith("Sample ID: "))
        sid = sid_line.split("Sample ID: ", 1)[1].strip()
        rec = next(r for r in records if r["sample_id"] == sid)
        out = json.dumps({"answer": rec["label"], "reason": "mocked cli"})
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

    monkeypatch.setattr("subprocess.run", _fake_subprocess_run)

    report = run_l2_evaluation(
        input_path=input_file,
        executor="codex",
        checkpoint_dir=tmp_path / "ckpt",
    )
    assert len(recorded_cmds) == 5
    assert all(cmd == ["codex", "exec", "-s", "read-only", "-"] for cmd in recorded_cmds)
    assert all("/opt/homebrew/bin" in p.split(":") for p in recorded_paths)
    assert report["overall_accuracy"] == 1.0
    assert report["l2_baseline_fn_rate"] == 0.0

    cli_ckpt_file = next((tmp_path / "ckpt").glob("*.jsonl"))
    cli_ckpt_entries = [
        json.loads(line)
        for line in cli_ckpt_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(cli_ckpt_entries) == 5
    assert all(entry["source"] == "cli" and entry["executor"] == "codex" for entry in cli_ckpt_entries)

    md_text = render_l2_markdown_report(report)
    assert "# L2 Baseline Benchmark Report" in md_text
    assert secrets.scan_text(md_text, file_path="l2-baseline-benchmark.md") == []


def test_verifier_dynamic_expected_n_public_5_wf_and_overlay_11_nodes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify verify_l2_report_dict supports dynamic expected_n in 5-WF public mode and 11-node overlay mode."""
    all_nodes_cfg = json.loads((_REPO_ROOT / "config" / "nodes.json").read_text(encoding="utf-8"))
    wf_nodes = [n for n in all_nodes_cfg["nodes"] if str(n["id"]).startswith("WF-")]
    private_nodes = [
        {"id": "AH-04", "tier": "L1", "primitive": "choice", "threshold": 0.8},
        {"id": "AH-05", "tier": "L1", "primitive": "score", "threshold": 0.8},
        {"id": "AH-06", "tier": "L1", "primitive": "choice", "threshold": 0.8},
        {"id": "AH-07", "tier": "L1", "primitive": "noul", "threshold": 0.8},
        {"id": "GAS-08", "tier": "L1", "primitive": "noul", "threshold": 0.8},
        {"id": "GAS-09", "tier": "L1", "primitive": "score", "threshold": 0.8},
    ]

    # 1. Public mode: 5 WF-* L1 nodes, smaller counts (n=20 and n=220)
    pub_repo = tmp_path / "pub_repo"
    (pub_repo / "config").mkdir(parents=True)
    (pub_repo / "config" / "nodes.json").write_text(
        json.dumps({"schema_version": 1, "nodes": wf_nodes}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (pub_repo / "config" / "secret_patterns.txt").write_text(
        (_REPO_ROOT / "config" / "secret_patterns.txt").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    monkeypatch.setenv("KEVH_REPO_ROOT", str(pub_repo))
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", "")

    wf_defs = [
        ("WF-01", "choice", "complex", {"complex": "hard", "medium": "mid", "simple": "easy"}),
        ("WF-03", "noul", "true", None),
        ("WF-08", "noul", "false", None),
        ("WF-12", "noul", "true", None),
        ("WF-15", "choice", "high_risk_split", {"high_risk_split": "split", "full_branch_workflow": "full"}),
    ]
    for sample_n in (20, 220):
        records: list[dict[str, Any]] = []
        for idx in range(sample_n):
            nid, prim, lbl, crit = wf_defs[idx % len(wf_defs)]
            records.append(_sample_record(f"{nid}-pub-{idx:03d}", nid, prim, lbl, criteria=crit))
        in_file = tmp_path / f"pub_{sample_n}.jsonl"
        _write_jsonl(in_file, records)

        rep = run_l2_evaluation(
            input_path=in_file,
            executor="claude",
            checkpoint_dir=tmp_path / f"ckpt_{sample_n}",
            stub_fn=lambda p, s: json.dumps({"answer": s["label"], "reason": "ok"}),
        )
        assert rep["n"] == sample_n
        assert sorted(rep["per_node"].keys()) == ["WF-01", "WF-03", "WF-08", "WF-12", "WF-15"]
        assert verify_l2_report_dict(rep) == []
        assert verify_l2_report_dict(rep, expected_n=sample_n) == []
        errs_mismatch = verify_l2_report_dict(rep, expected_n=497)
        assert any("497" in err for err in errs_mismatch)

    # Empty n=0 must always fail even when expected_n=None
    zero_rep = json.loads(json.dumps(rep))
    zero_rep["n"] = 0
    assert any("positive integer" in err for err in verify_l2_report_dict(zero_rep))

    # 2. Overlay mode: 11 L1 nodes, n=497
    priv_dir = tmp_path / "priv_overlay"
    (priv_dir / "config").mkdir(parents=True)
    (priv_dir / "config" / "nodes.local.json").write_text(
        json.dumps({"nodes": private_nodes}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(priv_dir))

    overlay_records = _all_11_l1_samples(497)
    overlay_file = tmp_path / "overlay_497.jsonl"
    _write_jsonl(overlay_file, overlay_records)
    overlay_rep = run_l2_evaluation(
        input_path=overlay_file,
        executor="codex",
        checkpoint_dir=tmp_path / "ckpt_overlay_497",
        stub_fn=lambda p, s: json.dumps({"answer": s["label"], "reason": "ok"}),
    )
    assert overlay_rep["n"] == 497
    assert len(overlay_rep["per_node"]) == 11
    assert verify_l2_report_dict(overlay_rep) == []
    assert verify_l2_report_dict(overlay_rep, expected_n=497) == []


def test_claude_json_envelope_usage_and_isolated_cwd_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    records = _all_5_wf_l1_samples(5)
    input_file = tmp_path / "syn5_claude.jsonl"
    _write_jsonl(input_file, records)
    ckpt_dir = tmp_path / "ckpt_claude"

    observed_cwds: list[Path] = []
    observed_cmds: list[list[str]] = []

    monkeypatch.setattr("shutil.which", lambda name, path=None: f"/opt/homebrew/bin/{name}")

    def _fake_claude_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        observed_cmds.append(list(cmd))
        cwd_raw = kwargs.get("cwd")
        assert cwd_raw is not None
        cwd_path = Path(cwd_raw)
        assert cwd_path.is_dir()
        assert cwd_path.resolve() != _REPO_ROOT.resolve()
        assert list(cwd_path.iterdir()) == []
        observed_cwds.append(cwd_path)

        prompt_text = kwargs["input"]
        sid_line = next(line for line in prompt_text.splitlines() if line.startswith("Sample ID: "))
        sid = sid_line.split("Sample ID: ", 1)[1].strip()
        rec = next(r for r in records if r["sample_id"] == sid)
        answer_text = json.dumps({"answer": rec["label"], "reason": "claude envelope"})
        envelope = {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "duration_ms": 125.5,
            "result": answer_text,
            "usage": {
                "input_tokens": 100,
                "cache_creation_input_tokens": 20,
                "cache_read_input_tokens": 30,
                "output_tokens": 15,
            },
            "modelUsage": {
                "claude-sonnet-4-6": {"inputTokens": 100, "outputTokens": 15},
            },
        }
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(envelope), stderr="")

    monkeypatch.setattr("subprocess.run", _fake_claude_run)

    report = run_l2_evaluation(
        input_path=input_file,
        executor="claude",
        checkpoint_dir=ckpt_dir,
        model="sonnet",
        effort="medium",
    )
    assert len(observed_cmds) == 5
    assert all("--model" in cmd and "sonnet" in cmd for cmd in observed_cmds)
    assert all("--effort" in cmd and "medium" in cmd for cmd in observed_cmds)
    assert all("--bare" not in cmd for cmd in observed_cmds)
    assert len(set(observed_cwds)) == 5
    assert all(not cwd_path.exists() for cwd_path in observed_cwds)

    assert report["overall_accuracy"] == 1.0
    assert report["parse_failures"] == 0
    assert verify_l2_report_dict(report, expected_n=5) == []

    tok = report["token_usage"]
    assert tok["samples_with_usage"] == 5
    assert tok["input_tokens"] == 500
    assert tok["cache_creation_input_tokens"] == 100
    assert tok["cache_read_input_tokens"] == 150
    assert tok["total_input_tokens"] == 750
    assert tok["avg_total_input_tokens"] == pytest.approx(150.0)
    assert tok["output_tokens"] == 75
    assert tok["avg_output_tokens"] == pytest.approx(15.0)

    lat = report["latency_summary_ms"]
    assert lat["count"] == 5
    assert lat["p50"] is not None and lat["p50"] >= 0.0
    assert lat["p95"] is not None and lat["p95"] >= lat["p50"]
    assert lat["mean"] is not None and lat["mean"] >= 0.0

    meta = report["execution_metadata"]
    assert meta["model"] == "claude-sonnet-4-6"
    assert meta["effort"] == "medium"
    assert meta["isolated_cwd"] is True

    ckpt_file = next(ckpt_dir.glob("*.jsonl"))
    entries = [json.loads(line) for line in ckpt_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(entries) == 5
    for entry in entries:
        assert entry["input_tokens"] == 100
        assert entry["cache_creation_input_tokens"] == 20
        assert entry["cache_read_input_tokens"] == 30
        assert entry["output_tokens"] == 15
        assert entry["cli_duration_ms"] == 125.5
        assert entry["model"] == "claude-sonnet-4-6"
        assert entry["effort"] == "medium"
        assert entry["isolated_cwd"] is True


def test_claude_is_error_envelope_becomes_parse_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    records = _all_5_wf_l1_samples(5)
    input_file = tmp_path / "syn5_err.jsonl"
    _write_jsonl(input_file, records)
    ckpt_dir = tmp_path / "ckpt_err"

    monkeypatch.setattr("shutil.which", lambda name, path=None: f"/opt/homebrew/bin/{name}")

    def _fake_error_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        prompt_text = kwargs["input"]
        sid_line = next(line for line in prompt_text.splitlines() if line.startswith("Sample ID: "))
        sid = sid_line.split("Sample ID: ", 1)[1].strip()
        rec = next(r for r in records if r["sample_id"] == sid)
        if sid == records[0]["sample_id"]:
            err_env = {
                "type": "result",
                "is_error": True,
                "duration_ms": 87.5,
                "result": "rate limit exceeded",
                "usage": {
                    "input_tokens": 11,
                    "cache_creation_input_tokens": 22,
                    "cache_read_input_tokens": 33,
                    "output_tokens": 44,
                },
                "modelUsage": {
                    "z-first": {"inputTokens": 11},
                    "a-second": {"inputTokens": 1},
                },
            }
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(err_env), stderr="")
        ok_env = {
            "type": "result",
            "is_error": False,
            "duration_ms": 12.5,
            "result": json.dumps({"answer": rec["label"], "reason": "ok"}),
            "usage": {"input_tokens": 10, "output_tokens": 5},
            "modelUsage": {"z-first": {"inputTokens": 10}},
        }
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(ok_env), stderr="")

    monkeypatch.setattr("subprocess.run", _fake_error_run)

    report = run_l2_evaluation(
        input_path=input_file,
        executor="claude",
        checkpoint_dir=ckpt_dir,
    )
    assert report["parse_failures"] == 1
    assert report["parse_failure_sample_ids"] == [records[0]["sample_id"]]
    assert report["token_usage"]["samples_with_usage"] == 5
    assert report["token_usage"]["input_tokens"] == 51
    assert report["token_usage"]["cache_creation_input_tokens"] == 22
    assert report["token_usage"]["cache_read_input_tokens"] == 33
    assert report["token_usage"]["total_input_tokens"] == 106
    assert report["token_usage"]["output_tokens"] == 64
    assert report["execution_metadata"]["model"] == "z-first"

    ckpt_file = next(ckpt_dir.glob("*.jsonl"))
    entries = {
        item["sample_id"]: item
        for item in (
            json.loads(line)
            for line in ckpt_file.read_text(encoding="utf-8").splitlines()
            if line.strip()
        )
    }
    err_entry = entries[records[0]["sample_id"]]
    assert err_entry["parse_ok"] is False
    assert err_entry["input_tokens"] == 11
    assert err_entry["cache_creation_input_tokens"] == 22
    assert err_entry["cache_read_input_tokens"] == 33
    assert err_entry["output_tokens"] == 44
    assert err_entry["cli_duration_ms"] == 87.5
    assert err_entry["model"] == "z-first"


def test_claude_nonzero_exit_json_envelope_preserves_usage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    records = _all_5_wf_l1_samples(5)
    input_file = tmp_path / "syn5_nonzero.jsonl"
    _write_jsonl(input_file, records)
    ckpt_dir = tmp_path / "ckpt_nonzero"

    monkeypatch.setattr("shutil.which", lambda name, path=None: f"/opt/homebrew/bin/{name}")

    def _fake_nonzero_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        prompt_text = kwargs["input"]
        sid_line = next(line for line in prompt_text.splitlines() if line.startswith("Sample ID: "))
        sid = sid_line.split("Sample ID: ", 1)[1].strip()
        rec = next(r for r in records if r["sample_id"] == sid)
        if sid == records[0]["sample_id"]:
            err_env = {
                "type": "result",
                "is_error": True,
                "duration_ms": 50.0,
                "result": "cli failed",
                "usage": {
                    "input_tokens": 7,
                    "cache_creation_input_tokens": 3,
                    "cache_read_input_tokens": 2,
                    "output_tokens": 1,
                },
                "modelUsage": {"z-model": {}, "a-model": {}},
            }
            return subprocess.CompletedProcess(cmd, 1, stdout=json.dumps(err_env), stderr="exit 1")
        ok_env = {
            "type": "result",
            "is_error": False,
            "result": json.dumps({"answer": rec["label"], "reason": "ok"}),
            "usage": {"input_tokens": 10, "output_tokens": 5},
            "modelUsage": {"z-model": {}},
        }
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(ok_env), stderr="")

    monkeypatch.setattr("subprocess.run", _fake_nonzero_run)

    report = run_l2_evaluation(
        input_path=input_file,
        executor="claude",
        checkpoint_dir=ckpt_dir,
    )
    assert report["parse_failures"] == 1
    assert report["token_usage"]["samples_with_usage"] == 5
    assert report["token_usage"]["input_tokens"] == 47
    assert report["token_usage"]["cache_creation_input_tokens"] == 3
    assert report["token_usage"]["cache_read_input_tokens"] == 2
    assert report["token_usage"]["output_tokens"] == 21
    assert report["execution_metadata"]["model"] == "z-model"
    ckpt_file = next(ckpt_dir.glob("*.jsonl"))
    first_entry = json.loads(ckpt_file.read_text(encoding="utf-8").splitlines()[0])
    assert first_entry["cli_duration_ms"] == 50.0
    assert first_entry["model"] == "z-model"


def test_legacy_checkpoint_without_token_fields_resumes_cleanly(tmp_path: Path) -> None:
    records = _all_5_wf_l1_samples(5)
    input_file = tmp_path / "syn5_legacy.jsonl"
    input_sha = _write_jsonl(input_file, records)
    ckpt_dir = tmp_path / "ckpt_legacy"
    ckpt_dir.mkdir(parents=True)
    ckpt_file = ckpt_dir / f"claude-{input_sha[:12]}.jsonl"

    legacy_entries = [
        {
            "sample_id": rec["sample_id"],
            "node_id": rec["node_id"],
            "primitive": rec["primitive"],
            "executor": "claude",
            "input_sha256": input_sha,
            "source": "stub",
            "parse_ok": True,
            "pred_label": rec["label"],
            "reason": "legacy ok",
            "error": None,
            "latency_ms": 10.0,
        }
        for rec in records[:3]
    ]
    ckpt_file.write_text(
        "\n".join(json.dumps(item) for item in legacy_entries) + "\n",
        encoding="utf-8",
    )

    resumed_ids: list[str] = []

    def _stub(prompt: str, sample: dict[str, Any]) -> str:
        resumed_ids.append(sample["sample_id"])
        return json.dumps({"answer": sample["label"], "reason": "resumed"})

    report = run_l2_evaluation(
        input_path=input_file,
        executor="claude",
        checkpoint_dir=ckpt_dir,
        stub_fn=_stub,
    )
    assert resumed_ids == [rec["sample_id"] for rec in records[3:]]
    assert report["n"] == 5
    assert report["overall_accuracy"] == 1.0
    assert report["token_usage"]["samples_with_usage"] == 0
    assert report["token_usage"]["avg_total_input_tokens"] is None
    assert report["token_usage"]["avg_output_tokens"] is None
    assert report["latency_summary_ms"]["count"] == 5


def test_run_l2_baseline_overlay_input_default_and_private_output_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cli_mod = _load_run_l2_cli_module()

    all_nodes_cfg = json.loads((_REPO_ROOT / "config" / "nodes.json").read_text(encoding="utf-8"))
    wf_nodes = [n for n in all_nodes_cfg["nodes"] if str(n["id"]).startswith("WF-")]
    pub_repo = tmp_path / "pub_repo"
    (pub_repo / "config").mkdir(parents=True)
    (pub_repo / "config" / "nodes.json").write_text(
        json.dumps({"schema_version": 1, "nodes": wf_nodes}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (pub_repo / "config" / "secret_patterns.txt").write_text(
        (_REPO_ROOT / "config" / "secret_patterns.txt").read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    priv_dir = tmp_path / "priv_overlay"
    (priv_dir / "data" / "golden").mkdir(parents=True)
    priv_golden = priv_dir / "data" / "golden" / "all.jsonl"
    _write_jsonl(priv_golden, _all_5_wf_l1_samples(5))

    monkeypatch.setattr(cli_mod, "_REPO_ROOT", pub_repo)
    monkeypatch.setenv("KEVH_REPO_ROOT", str(pub_repo))
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(priv_dir))

    # 1. Default --input ("data/golden/all.jsonl") resolves to private overlay in --dry-run
    rc_dry = cli_mod.main(["--dry-run", "--model", "sonnet", "--effort", "high"])
    cap_dry = capsys.readouterr()
    assert rc_dry == 0, cap_dry.err
    assert "DRY-RUN OK" in cap_dry.out

    # 2. Non-dry-run default output routes to <private_dir>/reports/ and leaves public reports/ untouched
    monkeypatch.setattr("shutil.which", lambda name, path=None: f"/opt/homebrew/bin/{name}")
    records = _all_5_wf_l1_samples(5)

    def _fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        prompt_text = kwargs["input"]
        sid_line = next(line for line in prompt_text.splitlines() if line.startswith("Sample ID: "))
        sid = sid_line.split("Sample ID: ", 1)[1].strip()
        rec = next(r for r in records if r["sample_id"] == sid)
        env = {
            "type": "result",
            "is_error": False,
            "result": json.dumps({"answer": rec["label"], "reason": "ok"}),
            "usage": {"input_tokens": 12, "output_tokens": 4},
        }
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(env), stderr="")

    monkeypatch.setattr("subprocess.run", _fake_run)

    rc_priv = cli_mod.main(
        [
            "--checkpoint-dir",
            str(tmp_path / "ckpt_priv"),
            "--model",
            "sonnet",
            "--effort",
            "high",
        ]
    )
    cap_priv = capsys.readouterr()
    assert rc_priv == 0, cap_priv.err
    priv_out_json = priv_dir / "reports" / "l2-baseline-benchmark.json"
    priv_out_md = priv_dir / "reports" / "l2-baseline-benchmark.md"
    assert priv_out_json.is_file()
    assert priv_out_md.is_file()
    assert not (pub_repo / "reports" / "l2-baseline-benchmark.json").exists()
    assert not (pub_repo / "reports" / "l2-baseline-benchmark.md").exists()

    # 3. Explicit write into public reports/ while in private mode must be blocked (exit 1)
    rc_blocked = cli_mod.main(
        [
            "--output-json",
            "reports/l2-baseline-benchmark.json",
            "--checkpoint-dir",
            str(tmp_path / "ckpt_priv"),
        ]
    )
    cap_blocked = capsys.readouterr()
    assert rc_blocked == 1
    assert "[ERROR]" in cap_blocked.err
    assert not (pub_repo / "reports" / "l2-baseline-benchmark.json").exists()


def test_checkpoint_resume_rejects_model_effort_and_unisolated_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    records = _all_5_wf_l1_samples(5)
    input_file = tmp_path / "syn5_ckpt_mismatch.jsonl"
    input_sha = _write_jsonl(input_file, records)

    def _stub(prompt: str, sample: dict[str, Any]) -> str:
        return json.dumps({"answer": sample["label"], "reason": "ok"})

    # 1. Model change: old-model -> new-model must be rejected
    ckpt_model_dir = tmp_path / "ckpt_model"
    ckpt_model_dir.mkdir(parents=True)
    (ckpt_model_dir / f"claude-{input_sha[:12]}.jsonl").write_text(
        json.dumps(
            {
                "sample_id": records[0]["sample_id"],
                "node_id": records[0]["node_id"],
                "primitive": records[0]["primitive"],
                "executor": "claude",
                "input_sha256": input_sha,
                "source": "stub",
                "parse_ok": True,
                "pred_label": records[0]["label"],
                "reason": "ok",
                "error": None,
                "latency_ms": 10.0,
                "model": "old-model",
                "effort": "low",
                "isolated_cwd": False,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="model mismatch"):
        run_l2_evaluation(
            input_path=input_file,
            executor="claude",
            checkpoint_dir=ckpt_model_dir,
            stub_fn=_stub,
            model="new-model",
            effort="low",
        )

    # 2. Model change: legacy None -> new-model must be rejected
    ckpt_none_model_dir = tmp_path / "ckpt_none_model"
    ckpt_none_model_dir.mkdir(parents=True)
    (ckpt_none_model_dir / f"claude-{input_sha[:12]}.jsonl").write_text(
        json.dumps(
            {
                "sample_id": records[0]["sample_id"],
                "node_id": records[0]["node_id"],
                "primitive": records[0]["primitive"],
                "executor": "claude",
                "input_sha256": input_sha,
                "source": "stub",
                "parse_ok": True,
                "pred_label": records[0]["label"],
                "reason": "ok",
                "error": None,
                "latency_ms": 10.0,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="model mismatch"):
        run_l2_evaluation(
            input_path=input_file,
            executor="claude",
            checkpoint_dir=ckpt_none_model_dir,
            stub_fn=_stub,
            model="new-model",
        )

    # 3. Effort change: low -> high must be rejected
    with pytest.raises(ValueError, match="effort mismatch"):
        run_l2_evaluation(
            input_path=input_file,
            executor="claude",
            checkpoint_dir=ckpt_model_dir,
            stub_fn=_stub,
            model="old-model",
            effort="high",
        )

    # 4. CLI mode resuming partial unisolated legacy CLI checkpoint (missing isolated_cwd=True) must be rejected
    monkeypatch.setattr("shutil.which", lambda name, path=None: f"/opt/homebrew/bin/{name}")
    unisolated_cli_calls: list[list[str]] = []

    def _unexpected_unisolated_cli(
        cmd: list[str], **kwargs: Any
    ) -> subprocess.CompletedProcess[str]:
        unisolated_cli_calls.append(list(cmd))
        raise AssertionError("CLI subprocess must not run when legacy CLI resume is blocked")

    monkeypatch.setattr("subprocess.run", _unexpected_unisolated_cli)
    ckpt_unisolated_cli = tmp_path / "ckpt_unisolated_cli"
    ckpt_unisolated_cli.mkdir(parents=True)
    (ckpt_unisolated_cli / f"claude-{input_sha[:12]}.jsonl").write_text(
        json.dumps(
            {
                "sample_id": records[0]["sample_id"],
                "node_id": records[0]["node_id"],
                "primitive": records[0]["primitive"],
                "executor": "claude",
                "input_sha256": input_sha,
                "source": "cli",
                "parse_ok": True,
                "pred_label": records[0]["label"],
                "reason": "legacy cli",
                "error": None,
                "latency_ms": 10.0,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="legacy/unisolated CLI checkpoint"):
        run_l2_evaluation(
            input_path=input_file,
            executor="claude",
            checkpoint_dir=ckpt_unisolated_cli,
        )
    assert unisolated_cli_calls == []

    # 5. CLI mode resuming valid isolated checkpoint where requested_model=None and auto-detected model exists

    def _fake_cli_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        prompt_text = kwargs["input"]
        sid_line = next(line for line in prompt_text.splitlines() if line.startswith("Sample ID: "))
        sid = sid_line.split("Sample ID: ", 1)[1].strip()
        rec = next(r for r in records if r["sample_id"] == sid)
        env = {
            "type": "result",
            "is_error": False,
            "result": json.dumps({"answer": rec["label"], "reason": "ok"}),
            "usage": {"input_tokens": 5, "output_tokens": 3},
            "modelUsage": {"claude-sonnet-4-6": {}},
        }
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(env), stderr="")

    monkeypatch.setattr("subprocess.run", _fake_cli_run)
    ckpt_valid_cli = tmp_path / "ckpt_valid_cli"
    ckpt_valid_cli.mkdir(parents=True)
    (ckpt_valid_cli / f"claude-{input_sha[:12]}.jsonl").write_text(
        json.dumps(
            {
                "sample_id": records[0]["sample_id"],
                "node_id": records[0]["node_id"],
                "primitive": records[0]["primitive"],
                "executor": "claude",
                "input_sha256": input_sha,
                "source": "cli",
                "parse_ok": True,
                "pred_label": records[0]["label"],
                "reason": "cached cli",
                "error": None,
                "latency_ms": 10.0,
                "requested_model": None,
                "model": "claude-sonnet-4-6",
                "effort": None,
                "isolated_cwd": True,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    resumed_report = run_l2_evaluation(
        input_path=input_file,
        executor="claude",
        checkpoint_dir=ckpt_valid_cli,
    )
    assert resumed_report["n"] == 5
    assert resumed_report["execution_metadata"]["isolated_cwd"] is True
    assert resumed_report["execution_metadata"]["model"] == "claude-sonnet-4-6"


def test_compute_l2_report_mixed_unknown_and_true_isolated_cwd_is_none() -> None:
    records = _all_5_wf_l1_samples(5)
    outcomes: dict[str, dict[str, Any]] = {}
    for idx, rec in enumerate(records):
        sid = rec["sample_id"]
        outcome: dict[str, Any] = {
            "sample_id": sid,
            "node_id": rec["node_id"],
            "primitive": rec["primitive"],
            "executor": "claude",
            "parse_ok": True,
            "pred_label": rec["label"],
            "reason": "ok",
            "latency_ms": 10.0,
            "model": "model-b" if idx < 2 else "model-a",
            "effort": "low" if idx < 2 else "high",
        }
        if idx >= 2:
            outcome["isolated_cwd"] = True
        outcomes[sid] = outcome

    mixed_unknown_report = compute_l2_report(
        records,
        outcomes,
        executor="claude",
        input_display_path="syn5.jsonl",
        input_sha256="a" * 64,
        secret_scan_passed=True,
        model="model-override",
        effort="medium",
    )
    meta = mixed_unknown_report["execution_metadata"]
    assert meta["isolated_cwd"] is None
    assert meta["model"] == "model-b, model-a"
    assert meta["effort"] == "low, high"

    # Explicit False + True mix must also yield None
    outcomes[records[0]["sample_id"]]["isolated_cwd"] = False
    outcomes[records[1]["sample_id"]]["isolated_cwd"] = False
    mixed_bool_report = compute_l2_report(
        records,
        outcomes,
        executor="claude",
        input_display_path="syn5.jsonl",
        input_sha256="a" * 64,
        secret_scan_passed=True,
    )
    assert mixed_bool_report["execution_metadata"]["isolated_cwd"] is None

    # All False yields False
    for sid in outcomes:
        outcomes[sid]["isolated_cwd"] = False
    all_false_report = compute_l2_report(
        records,
        outcomes,
        executor="claude",
        input_display_path="syn5.jsonl",
        input_sha256="a" * 64,
        secret_scan_passed=True,
    )
    assert all_false_report["execution_metadata"]["isolated_cwd"] is False


def test_run_l2_baseline_forced_public_mode_default_input_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cli_mod = _load_run_l2_cli_module()

    all_nodes_cfg = json.loads((_REPO_ROOT / "config" / "nodes.json").read_text(encoding="utf-8"))
    wf_nodes = [n for n in all_nodes_cfg["nodes"] if str(n["id"]).startswith("WF-")]
    pub_repo = tmp_path / "pub_repo_fallback"
    (pub_repo / "config").mkdir(parents=True)
    (pub_repo / "config" / "nodes.json").write_text(
        json.dumps({"schema_version": 1, "nodes": wf_nodes}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (pub_repo / "config" / "secret_patterns.txt").write_text(
        (_REPO_ROOT / "config" / "secret_patterns.txt").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (pub_repo / "data" / "public").mkdir(parents=True)
    _write_jsonl(pub_repo / "data" / "public" / "all.jsonl", _all_5_wf_l1_samples(5))

    monkeypatch.setattr(cli_mod, "_REPO_ROOT", pub_repo)
    monkeypatch.setenv("KEVH_REPO_ROOT", str(pub_repo))
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", "")

    # Forced public mode without --input falls back to data/public/all.jsonl
    rc_pub = cli_mod.main(["--dry-run"])
    cap_pub = capsys.readouterr()
    assert rc_pub == 0, cap_pub.err
    assert "DRY-RUN OK" in cap_pub.out

    # Private mode without private data/golden/all.jsonl must fail-closed (no fallback to public)
    priv_dir = tmp_path / "empty_priv"
    priv_dir.mkdir(parents=True)
    monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", str(priv_dir))
    rc_priv = cli_mod.main(["--dry-run"])
    cap_priv = capsys.readouterr()
    assert rc_priv == 1
    assert "[ERROR]" in cap_priv.err


def test_load_checkpoint_reads_legacy_cli_entries_and_normalizes_optional_fields(
    tmp_path: Path,
) -> None:
    from kevh.dataset.schema import question_valid_labels
    from kevh.l2.runner import _load_checkpoint

    records = _all_5_wf_l1_samples(5)
    input_file = tmp_path / "syn5_legacy_cli_load.jsonl"
    input_sha = _write_jsonl(input_file, records)
    ckpt_file = tmp_path / f"claude-{input_sha[:12]}.jsonl"

    legacy_cli_entries = [
        {
            "sample_id": rec["sample_id"],
            "node_id": rec["node_id"],
            "primitive": rec["primitive"],
            "executor": "claude",
            "input_sha256": input_sha,
            "source": "cli",
            "parse_ok": True,
            "pred_label": rec["label"],
            "reason": "legacy cli entry",
            "error": None,
            "latency_ms": 15.0,
        }
        for rec in records
    ]
    ckpt_file.write_text(
        "\n".join(json.dumps(item) for item in legacy_cli_entries) + "\n",
        encoding="utf-8",
    )

    expected_nodes = {rec["sample_id"]: rec["node_id"] for rec in records}
    expected_labels = {
        rec["sample_id"]: question_valid_labels(rec["questions"]["q"])
        for rec in records
    }

    loaded = _load_checkpoint(
        ckpt_file,
        expected_input_sha256=input_sha,
        expected_executor="claude",
        expected_source="cli",
        expected_nodes_by_id=expected_nodes,
        expected_valid_labels_by_id=expected_labels,
    )
    assert set(loaded.keys()) == set(expected_nodes.keys())
    optional_fields = (
        "input_tokens",
        "cache_creation_input_tokens",
        "cache_read_input_tokens",
        "output_tokens",
        "cli_duration_ms",
        "model",
        "requested_model",
        "effort",
        "isolated_cwd",
    )
    for item in loaded.values():
        for opt_k in optional_fields:
            assert opt_k in item
            assert item[opt_k] is None

    # Explicit model or effort mismatch against legacy None must still raise
    with pytest.raises(ValueError, match="model mismatch"):
        _load_checkpoint(
            ckpt_file,
            expected_input_sha256=input_sha,
            expected_executor="claude",
            expected_source="cli",
            expected_nodes_by_id=expected_nodes,
            expected_model="new-model",
        )
    with pytest.raises(ValueError, match="effort mismatch"):
        _load_checkpoint(
            ckpt_file,
            expected_input_sha256=input_sha,
            expected_executor="claude",
            expected_source="cli",
            expected_nodes_by_id=expected_nodes,
            expected_effort="high",
        )

    # Non-boolean / non-null isolated_cwd must raise ValueError
    for bad_isolated in ("yes", 1):
        bad_entry = dict(legacy_cli_entries[0], isolated_cwd=bad_isolated)
        bad_ckpt = tmp_path / f"bad_isolated_{bad_isolated}.jsonl"
        bad_ckpt.write_text(json.dumps(bad_entry) + "\n", encoding="utf-8")
        with pytest.raises(ValueError, match="isolated_cwd"):
            _load_checkpoint(
                bad_ckpt,
                expected_input_sha256=input_sha,
                expected_executor="claude",
                expected_source="cli",
                expected_nodes_by_id=expected_nodes,
            )


def test_completed_legacy_cli_checkpoint_recomputes_report_with_unknown_isolated_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    records = _all_5_wf_l1_samples(5)
    input_file = tmp_path / "syn5_legacy_cli_done.jsonl"
    input_sha = _write_jsonl(input_file, records)
    ckpt_dir = tmp_path / "ckpt_legacy_cli_done"
    ckpt_dir.mkdir(parents=True)
    ckpt_file = ckpt_dir / f"claude-{input_sha[:12]}.jsonl"

    legacy_cli_entries = [
        {
            "sample_id": rec["sample_id"],
            "node_id": rec["node_id"],
            "primitive": rec["primitive"],
            "executor": "claude",
            "input_sha256": input_sha,
            "source": "cli",
            "parse_ok": True,
            "pred_label": rec["label"],
            "reason": "completed legacy cli",
            "error": None,
            "latency_ms": 20.0,
        }
        for rec in records
    ]
    ckpt_file.write_text(
        "\n".join(json.dumps(item) for item in legacy_cli_entries) + "\n",
        encoding="utf-8",
    )

    def _forbidden_subprocess(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("Completed legacy CLI checkpoint must not invoke external CLI")

    monkeypatch.setattr("subprocess.run", _forbidden_subprocess)

    report = run_l2_evaluation(
        input_path=input_file,
        executor="claude",
        checkpoint_dir=ckpt_dir,
    )
    assert report["n"] == 5
    assert report["overall_accuracy"] == 1.0
    assert report["parse_failures"] == 0
    assert report["token_usage"]["samples_with_usage"] == 0
    assert report["execution_metadata"]["isolated_cwd"] is None
    assert report["execution_metadata"]["model"] is None
    assert report["execution_metadata"]["effort"] is None
    assert verify_l2_report_dict(report, expected_n=5) == []


def test_partial_legacy_cli_checkpoint_blocks_by_default_and_allows_explicit_opt_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    records = _all_5_wf_l1_samples(5)
    input_file = tmp_path / "syn5_legacy_cli_partial.jsonl"
    input_sha = _write_jsonl(input_file, records)
    ckpt_dir = tmp_path / "ckpt_legacy_cli_partial"
    ckpt_dir.mkdir(parents=True)
    ckpt_file = ckpt_dir / f"claude-{input_sha[:12]}.jsonl"

    legacy_partial = [
        {
            "sample_id": rec["sample_id"],
            "node_id": rec["node_id"],
            "primitive": rec["primitive"],
            "executor": "claude",
            "input_sha256": input_sha,
            "source": "cli",
            "parse_ok": True,
            "pred_label": rec["label"],
            "reason": "partial legacy cli",
            "error": None,
            "latency_ms": 18.0,
        }
        for rec in records[:2]
    ]
    initial_ckpt_text = "\n".join(json.dumps(item) for item in legacy_partial) + "\n"
    ckpt_file.write_text(initial_ckpt_text, encoding="utf-8")

    monkeypatch.setattr("shutil.which", lambda name, path=None: f"/opt/homebrew/bin/{name}")
    executed_ids: list[str] = []

    def _fake_cli_resume(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        prompt_text = kwargs["input"]
        sid_line = next(line for line in prompt_text.splitlines() if line.startswith("Sample ID: "))
        sid = sid_line.split("Sample ID: ", 1)[1].strip()
        executed_ids.append(sid)
        rec = next(r for r in records if r["sample_id"] == sid)
        env = {
            "type": "result",
            "is_error": False,
            "duration_ms": 30.0,
            "result": json.dumps({"answer": rec["label"], "reason": "resumed isolated cli"}),
            "usage": {"input_tokens": 20, "output_tokens": 6},
            "modelUsage": {"claude-sonnet-4-6": {}},
        }
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(env), stderr="")

    monkeypatch.setattr("subprocess.run", _fake_cli_resume)

    # Default allow_legacy_cli_resume=False must refuse before calling subprocess
    with pytest.raises(ValueError, match="allow_legacy_cli_resume=True"):
        run_l2_evaluation(
            input_path=input_file,
            executor="claude",
            checkpoint_dir=ckpt_dir,
        )
    assert executed_ids == []
    assert ckpt_file.read_text(encoding="utf-8") == initial_ckpt_text

    # Explicit allow_legacy_cli_resume=True resumes remaining samples and keeps isolated_cwd=None
    report = run_l2_evaluation(
        input_path=input_file,
        executor="claude",
        checkpoint_dir=ckpt_dir,
        allow_legacy_cli_resume=True,
    )
    assert executed_ids == [rec["sample_id"] for rec in records[2:]]
    assert report["n"] == 5
    assert report["overall_accuracy"] == 1.0
    assert report["token_usage"]["samples_with_usage"] == 3
    assert report["token_usage"]["input_tokens"] == 60
    assert report["token_usage"]["output_tokens"] == 18
    assert report["execution_metadata"]["isolated_cwd"] is None
    assert len(ckpt_file.read_text(encoding="utf-8").splitlines()) == 5
