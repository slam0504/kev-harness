"""L2 baseline evaluation runner with secret-scan gate, CLI stubs, and checkpoint resume."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
from typing import Any, Callable, Mapping, Sequence

from kevh import redline, registry, secrets
from kevh.bench.abstain import (
    FN_DEFINITION_NOTE,
    is_false_negative,
    is_high_risk_positive,
)
from kevh.dataset.schema import question_valid_labels, sanitize_text
from kevh.l2.prompt import build_l2_prompt, parse_l2_response
from kevh.l2.verifier import VALID_EXECUTORS, verify_l2_report_dict

HOMEBREW_BIN = "/opt/homebrew/bin"
DEFAULT_CHECKPOINT_DIR = ".scratch/l2-run"
DEFAULT_TIMEOUT_SECONDS = 120.0

ExecutorCallable = Callable[[str, Mapping[str, Any]], str]


@dataclass(frozen=True)
class LoadedL2Input:
    """Validated L2 input dataset and provenance hash."""

    records: list[dict[str, Any]]
    input_sha256: str
    secret_scan_passed: bool
    files_scanned: int


def build_subprocess_env(base_env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Build subprocess environment ensuring /opt/homebrew/bin is on PATH."""
    env = dict(os.environ if base_env is None else base_env)
    current = env.get("PATH", "")
    parts = [segment for segment in current.split(os.pathsep) if segment]
    if HOMEBREW_BIN not in parts:
        parts.insert(0, HOMEBREW_BIN)
    env["PATH"] = os.pathsep.join(parts)
    return env


def executor_command_for(executor: str) -> list[str]:
    """Return non-interactive CLI command arguments for the L2 executor.

    - claude: `claude -p --output-format text` reads prompt from stdin in print mode,
      avoiding shell ARG_MAX limits and avoiding exposing prompts in process args.
    - codex: `codex exec -s read-only -` runs non-interactively in read-only sandbox
      mode and reads the prompt from stdin (`-`).
    """
    if executor == "claude":
        return ["claude", "-p", "--output-format", "text"]
    if executor == "codex":
        return ["codex", "exec", "-s", "read-only", "-"]
    raise ValueError(
        f"Unsupported executor {executor!r}: expected one of {sorted(VALID_EXECUTORS)!r}."
    )


def _display_input_path(input_path: Path) -> str:
    try:
        repo_root = registry.find_repo_root()
        resolved = input_path.resolve()
        if resolved.is_relative_to(repo_root):
            return resolved.relative_to(repo_root).as_posix()
    except FileNotFoundError:
        pass
    return input_path.name


def _collect_decoded_strings(value: Any, out: list[str]) -> None:
    """Recursively collect all decoded string keys and values from a JSON value."""
    if isinstance(value, str):
        out.append(value)
    elif isinstance(value, Mapping):
        for key, item in value.items():
            _collect_decoded_strings(key, out)
            _collect_decoded_strings(item, out)
    elif isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        for item in value:
            _collect_decoded_strings(item, out)


def _scan_text_or_raise(
    text: str,
    *,
    patterns: Sequence[secrets.SecretPattern],
    file_path: str,
    stage: str,
) -> None:
    """Run kevh.secrets.scan_text with empty URL allowlist and raise ValueError on any finding."""
    findings = secrets.scan_text(
        text,
        patterns=patterns,
        file_path=file_path,
        allowed_url_prefixes=(),
    )
    if findings:
        rules = sorted({str(item["rule_id"]) for item in findings})
        raise ValueError(
            f"{stage} failed secret scan ({len(findings)} findings, rules={rules})."
        )


def load_and_validate_l2_input(
    input_path: Path | str,
    *,
    patterns_path: Path | str | None = None,
) -> LoadedL2Input:
    """Load JSONL input after mandatory secret scan, SHA-256, and redline checks."""
    path_obj = Path(input_path).expanduser().resolve()
    if not path_obj.is_file():
        raise FileNotFoundError(f"Input JSONL file not found: {path_obj}")

    raw_bytes = path_obj.read_bytes()
    if b"\x00" in raw_bytes:
        raise ValueError(f"Binary NUL bytes rejected in L2 input: {path_obj.name}")

    # Mandatory pre-flight secret scan via kevh.secrets (config/secret_patterns.txt)
    scan_report = secrets.scan_directory_report(
        path_obj,
        patterns_path=patterns_path,
        url_allowlist=None,
    )
    if not scan_report.get("ok") or scan_report.get("findings"):
        rules = sorted({str(item["rule_id"]) for item in scan_report.get("findings", [])})
        raise ValueError(
            f"Input failed secret scan ({len(scan_report.get('findings', []))} findings, rules={rules})."
        )

    raw_text = raw_bytes.decode("utf-8")
    patterns = secrets.load_patterns(patterns_path)
    _scan_text_or_raise(
        raw_text,
        patterns=patterns,
        file_path=path_obj.name,
        stage="Input text",
    )

    input_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    records: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for line_no, raw_line in enumerate(raw_text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"Invalid JSON at {path_obj.name}:{line_no}: {exc}"
            ) from exc
        if not isinstance(obj, dict):
            raise ValueError(f"Expected JSON object at {path_obj.name}:{line_no}.")

        decoded_strings: list[str] = []
        _collect_decoded_strings(obj, decoded_strings)
        _scan_text_or_raise(
            "\n".join(decoded_strings),
            patterns=patterns,
            file_path=f"{path_obj.name}:{line_no}",
            stage="Decoded JSON sample",
        )

        sample_id = str(obj.get("sample_id", "")).strip()
        if not sample_id:
            raise ValueError(f"Missing sample_id at {path_obj.name}:{line_no}.")
        if sample_id in seen_ids:
            raise ValueError(f"Duplicate sample_id {sample_id!r} at {path_obj.name}:{line_no}.")
        seen_ids.add(sample_id)

        node_id = str(obj.get("node_id", ""))
        redline.assert_l1(node_id)

        if "primitive" not in obj or "label" not in obj or "questions" not in obj:
            raise ValueError(
                f"Sample {sample_id!r} missing required fields (primitive/label/questions)."
            )
        records.append(obj)

    if not records:
        raise ValueError(f"Input JSONL contains zero records: {path_obj.name}")

    return LoadedL2Input(
        records=records,
        input_sha256=input_sha256,
        secret_scan_passed=True,
        files_scanned=int(scan_report.get("files_scanned", 1)),
    )


def _checkpoint_file_path(
    checkpoint_dir: Path | str,
    *,
    executor: str,
    input_sha256: str,
) -> Path:
    return Path(checkpoint_dir) / f"{executor}-{input_sha256[:12]}.jsonl"


def _load_checkpoint(
    checkpoint_path: Path,
    *,
    expected_input_sha256: str,
    expected_executor: str,
    expected_source: str,
    expected_nodes_by_id: Mapping[str, str],
    expected_valid_labels_by_id: Mapping[str, Sequence[str]] | None = None,
) -> dict[str, dict[str, Any]]:
    completed: dict[str, dict[str, Any]] = {}
    if not checkpoint_path.is_file():
        return completed
    for line_no, raw_line in enumerate(
        checkpoint_path.read_text(encoding="utf-8").splitlines(),
        start=1,
    ):
        stripped = raw_line.strip()
        if not stripped:
            continue
        try:
            item = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"Invalid JSON in checkpoint {checkpoint_path.name}:{line_no}: {exc}"
            ) from exc
        if not isinstance(item, dict):
            raise ValueError(
                f"Checkpoint entry must be a JSON object at {checkpoint_path.name}:{line_no}."
            )

        sample_id = item.get("sample_id")
        if not isinstance(sample_id, str) or not sample_id:
            raise ValueError(
                f"Checkpoint entry missing valid sample_id at {checkpoint_path.name}:{line_no}."
            )
        if sample_id not in expected_nodes_by_id:
            raise ValueError(
                f"Checkpoint sample_id {sample_id!r} not in current input dataset "
                f"({checkpoint_path.name}:{line_no})."
            )

        ckpt_sha = item.get("input_sha256")
        if ckpt_sha != expected_input_sha256:
            raise ValueError(
                f"Checkpoint input_sha256 mismatch for {sample_id!r}: "
                f"got {ckpt_sha!r}, expected {expected_input_sha256!r}."
            )
        ckpt_executor = item.get("executor")
        if ckpt_executor != expected_executor:
            raise ValueError(
                f"Checkpoint executor mismatch for {sample_id!r}: "
                f"got {ckpt_executor!r}, expected {expected_executor!r}."
            )
        ckpt_node_id = item.get("node_id")
        expected_node_id = expected_nodes_by_id[sample_id]
        if ckpt_node_id != expected_node_id:
            raise ValueError(
                f"Checkpoint node_id mismatch for {sample_id!r}: "
                f"got {ckpt_node_id!r}, expected {expected_node_id!r}."
            )
        ckpt_source = item.get("source")
        if ckpt_source not in ("cli", "stub") or ckpt_source != expected_source:
            raise ValueError(
                f"Checkpoint source mismatch for {sample_id!r}: "
                f"got {ckpt_source!r}, expected {expected_source!r}."
            )

        parse_ok = item.get("parse_ok")
        if not isinstance(parse_ok, bool):
            raise ValueError(
                f"Checkpoint parse_ok must be boolean for {sample_id!r}, got {parse_ok!r}."
            )
        if parse_ok:
            pred_label = item.get("pred_label")
            if not isinstance(pred_label, str) or not pred_label:
                raise ValueError(
                    f"Checkpoint pred_label missing/invalid for {sample_id!r} with parse_ok=True."
                )
            if (
                expected_valid_labels_by_id is not None
                and sample_id in expected_valid_labels_by_id
                and pred_label not in expected_valid_labels_by_id[sample_id]
            ):
                raise ValueError(
                    f"Checkpoint pred_label {pred_label!r} invalid for {sample_id!r}."
                )

        completed[sample_id] = item
    return completed


def _invoke_cli_subprocess(
    executor: str,
    prompt: str,
    *,
    timeout_s: float = DEFAULT_TIMEOUT_SECONDS,
) -> str:
    cmd = executor_command_for(executor)
    env = build_subprocess_env()
    if shutil.which(cmd[0], path=env["PATH"]) is None:
        raise FileNotFoundError(
            f"L2 executor binary {cmd[0]!r} not found in PATH ({env['PATH']})."
        )
    proc = subprocess.run(
        cmd,
        input=prompt,
        capture_output=True,
        text=True,
        env=env,
        timeout=timeout_s,
        check=False,
    )
    if proc.returncode != 0:
        err_msg = (proc.stderr or proc.stdout or "").strip()[:240]
        raise RuntimeError(
            f"L2 executor {executor!r} exited with {proc.returncode}: {err_msg}"
        )
    return proc.stdout


def _execute_single_sample(
    sample: Mapping[str, Any],
    *,
    executor: str,
    stub_fn: ExecutorCallable | None,
    timeout_s: float,
    input_sha256: str = "",
    patterns: Sequence[secrets.SecretPattern] | None = None,
    patterns_path: Path | str | None = None,
) -> dict[str, Any]:
    sample_id = str(sample["sample_id"])
    node_id = str(sample["node_id"])
    primitive = str(sample["primitive"])
    source = "stub" if stub_fn is not None else "cli"
    question = sample["questions"]["q"]
    valid_labels = question_valid_labels(question)
    prompt = build_l2_prompt(sample)

    active_patterns = (
        list(patterns) if patterns is not None else secrets.load_patterns(patterns_path)
    )
    _scan_text_or_raise(
        prompt,
        patterns=active_patterns,
        file_path=f"prompt:{sample_id}",
        stage="Assembled L2 prompt",
    )

    started = time.perf_counter()
    raw_response = ""
    exec_error: str | None = None

    try:
        if stub_fn is not None:
            raw_response = str(stub_fn(prompt, sample))
        else:
            raw_response = _invoke_cli_subprocess(executor, prompt, timeout_s=timeout_s)
    except (subprocess.TimeoutExpired, RuntimeError, OSError, ValueError) as exc:
        exec_error = sanitize_text(f"{type(exc).__name__}: {exc}")[:240]

    latency_ms = round((time.perf_counter() - started) * 1000.0, 3)

    if exec_error is not None:
        return {
            "sample_id": sample_id,
            "node_id": node_id,
            "primitive": primitive,
            "executor": executor,
            "input_sha256": input_sha256,
            "source": source,
            "parse_ok": False,
            "pred_label": None,
            "reason": "",
            "error": exec_error,
            "latency_ms": latency_ms,
        }

    parsed = parse_l2_response(
        raw_response,
        primitive=primitive,
        valid_labels=valid_labels,
    )
    return {
        "sample_id": sample_id,
        "node_id": node_id,
        "primitive": primitive,
        "executor": executor,
        "input_sha256": input_sha256,
        "source": source,
        "parse_ok": parsed.ok,
        "pred_label": parsed.answer,
        "reason": parsed.reason,
        "error": parsed.error,
        "latency_ms": latency_ms,
    }


def compute_l2_report(
    records: Sequence[Mapping[str, Any]],
    outcomes_by_id: Mapping[str, Mapping[str, Any]],
    *,
    executor: str,
    input_display_path: str,
    input_sha256: str,
    secret_scan_passed: bool,
) -> dict[str, Any]:
    """Compute exact Fraction metrics, 11-node breakdown, and high-risk FN details."""
    if not records:
        raise ValueError("Cannot compute L2 report on empty records.")

    by_node_records: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for rec in records:
        nid = str(rec["node_id"])
        redline.assert_l1(nid)
        by_node_records[nid].append(rec)

    total_n = len(records)
    total_correct = 0
    total_high_risk_pos = 0
    total_fn = 0
    total_parse_failures = 0
    parse_failure_ids: list[str] = []
    high_risk_fn_details: list[dict[str, Any]] = []
    per_node: dict[str, dict[str, Any]] = {}

    for nid in sorted(by_node_records.keys()):
        node_recs = by_node_records[nid]
        node_count = len(node_recs)
        node_correct = 0
        node_pos = 0
        node_fn = 0
        node_parse_failures = 0
        primitive = str(node_recs[0]["primitive"])

        for rec in node_recs:
            sid = str(rec["sample_id"])
            outcome = outcomes_by_id[sid]
            parse_ok = bool(outcome.get("parse_ok", False))
            pred_label_raw = outcome.get("pred_label")
            pred_label = str(pred_label_raw) if (parse_ok and pred_label_raw is not None) else None

            if not parse_ok or pred_label is None:
                node_parse_failures += 1
                total_parse_failures += 1
                parse_failure_ids.append(sid)

            truth_label = str(rec["label"])
            if pred_label is not None and pred_label == truth_label:
                node_correct += 1
                total_correct += 1

            if is_high_risk_positive(rec):
                node_pos += 1
                total_high_risk_pos += 1
                # Parse failures on high-risk positives never get artificial labels;
                # passing "" causes abstain.is_false_negative() to classify as FN.
                effective_pred = "" if pred_label is None else pred_label
                if is_false_negative(rec, pred_label=effective_pred):
                    node_fn += 1
                    total_fn += 1
                    high_risk_fn_details.append(
                        {
                            "sample_id": sid,
                            "node_id": nid,
                            "primitive": str(rec["primitive"]),
                            "label": truth_label,
                            "pred_label": pred_label,
                            "parse_failed": not parse_ok,
                            "reason": sanitize_text(str(outcome.get("reason", ""))),
                            "source_ref": sanitize_text(str(rec.get("source_ref", ""))),
                        }
                    )

        per_node[nid] = {
            "count": node_count,
            "primitive": primitive,
            "correct_count": node_correct,
            "accuracy": float(Fraction(node_correct, node_count)),
            "high_risk_positive_count": node_pos,
            "fn_count": node_fn,
            "fn_rate": float(Fraction(node_fn, node_pos)) if node_pos > 0 else 0.0,
            "parse_failures": node_parse_failures,
        }

    fn_rate_frac = (
        Fraction(total_fn, total_high_risk_pos) if total_high_risk_pos > 0 else Fraction(0)
    )
    overall_acc_frac = Fraction(total_correct, total_n)

    return {
        "schema_version": 1,
        "report_type": "l2_baseline",
        "executor": executor,
        "executor_command": executor_command_for(executor),
        "input_path": sanitize_text(input_display_path),
        "input_sha256": input_sha256,
        "secret_scan_passed": bool(secret_scan_passed),
        "secret_scan_findings_count": 0,
        "n": total_n,
        "evaluated_count": total_n,
        "parse_failures": total_parse_failures,
        "parse_failure_sample_ids": parse_failure_ids,
        "correct_count": total_correct,
        "overall_accuracy": float(overall_acc_frac),
        "high_risk_positive_count": total_high_risk_pos,
        "fn_count": total_fn,
        "l2_baseline_fn_rate": float(fn_rate_frac),
        "per_node": per_node,
        "high_risk_fn_details": high_risk_fn_details,
        "disclosures": {
            "a4_l2_baseline": (
                "Empirical L2 baseline measured on secret-scanned input dataset via non-interactive CLI."
            ),
            "ruling_status": (
                "43 rulings (m08: 29, m09: 14) remain status=draft (approved=0); "
                ".harness-last-pull=2026-12-10 (possibly stale); "
                "gas_docs_path=SOURCE_UNAVAILABLE; finding_c_permitted=false."
            ),
            "fn_definition": FN_DEFINITION_NOTE,
        },
    }


def run_l2_evaluation(
    *,
    input_path: Path | str,
    executor: str = "claude",
    checkpoint_dir: Path | str = DEFAULT_CHECKPOINT_DIR,
    batch_size: int = 1,
    timeout_s: float = DEFAULT_TIMEOUT_SECONDS,
    patterns_path: Path | str | None = None,
    stub_fn: ExecutorCallable | None = None,
) -> dict[str, Any]:
    """Run full L2 baseline evaluation with pre-flight secret scan and checkpoint resume."""
    if executor not in VALID_EXECUTORS:
        raise ValueError(
            f"Unsupported executor {executor!r}: expected one of {sorted(VALID_EXECUTORS)!r}."
        )
    if batch_size < 1:
        raise ValueError(f"batch_size must be >= 1, got {batch_size!r}.")

    loaded = load_and_validate_l2_input(input_path, patterns_path=patterns_path)
    patterns = secrets.load_patterns(patterns_path)
    expected_source = "stub" if stub_fn is not None else "cli"
    expected_nodes_by_id = {
        str(rec["sample_id"]): str(rec["node_id"]) for rec in loaded.records
    }
    expected_valid_labels_by_id = {
        str(rec["sample_id"]): question_valid_labels(rec["questions"]["q"])
        for rec in loaded.records
        if isinstance(rec.get("questions"), Mapping)
        and isinstance(rec["questions"].get("q"), Mapping)
    }

    ckpt_dir = Path(checkpoint_dir)
    ckpt_dir.mkdir(parents=True, exist_ok=True)
    ckpt_file = _checkpoint_file_path(
        ckpt_dir, executor=executor, input_sha256=loaded.input_sha256
    )

    outcomes_by_id = _load_checkpoint(
        ckpt_file,
        expected_input_sha256=loaded.input_sha256,
        expected_executor=executor,
        expected_source=expected_source,
        expected_nodes_by_id=expected_nodes_by_id,
        expected_valid_labels_by_id=expected_valid_labels_by_id,
    )
    pending = [
        rec for rec in loaded.records if str(rec["sample_id"]) not in outcomes_by_id
    ]

    if pending:
        with ckpt_file.open("a", encoding="utf-8") as handle:
            for start in range(0, len(pending), batch_size):
                batch = pending[start : start + batch_size]
                for sample in batch:
                    outcome = _execute_single_sample(
                        sample,
                        executor=executor,
                        stub_fn=stub_fn,
                        timeout_s=timeout_s,
                        input_sha256=loaded.input_sha256,
                        patterns=patterns,
                    )
                    outcomes_by_id[outcome["sample_id"]] = outcome
                    handle.write(json.dumps(outcome, ensure_ascii=False) + "\n")
                handle.flush()

    return compute_l2_report(
        loaded.records,
        outcomes_by_id,
        executor=executor,
        input_display_path=_display_input_path(Path(input_path)),
        input_sha256=loaded.input_sha256,
        secret_scan_passed=loaded.secret_scan_passed,
    )


def dry_run_l2_evaluation(
    *,
    input_path: Path | str,
    executor: str = "claude",
    patterns_path: Path | str | None = None,
) -> dict[str, Any]:
    """Validate input secret scan, sha256, 11-node coverage, and stats pipeline offline."""
    if executor not in VALID_EXECUTORS:
        raise ValueError(
            f"Unsupported executor {executor!r}: expected one of {sorted(VALID_EXECUTORS)!r}."
        )

    loaded = load_and_validate_l2_input(input_path, patterns_path=patterns_path)
    patterns = secrets.load_patterns(patterns_path)
    expected_l1 = {str(node["id"]) for node in registry.l1_nodes()}
    present_nodes = {str(rec["node_id"]) for rec in loaded.records}
    missing_nodes = sorted(expected_l1 - present_nodes)
    if missing_nodes:
        raise ValueError(
            f"Dry-run failed 11-node completeness check: missing L1 node(s) {missing_nodes}."
        )

    # Verify prompt construction and synthetic statistics + verifier pipeline in memory
    synthetic_outcomes: dict[str, dict[str, Any]] = {}
    for rec in loaded.records:
        sid = str(rec["sample_id"])
        prompt = build_l2_prompt(rec)
        if not prompt.strip():
            raise ValueError(f"Empty prompt generated for sample {sid!r}.")
        _scan_text_or_raise(
            prompt,
            patterns=patterns,
            file_path=f"prompt:{sid}",
            stage="Dry-run L2 prompt",
        )
        synthetic_outcomes[sid] = {
            "sample_id": sid,
            "node_id": str(rec["node_id"]),
            "primitive": str(rec["primitive"]),
            "executor": executor,
            "parse_ok": True,
            "pred_label": str(rec["label"]),
            "reason": "dry_run_pipeline_check",
            "error": None,
        }

    simulated_report = compute_l2_report(
        loaded.records,
        synthetic_outcomes,
        executor=executor,
        input_display_path=_display_input_path(Path(input_path)),
        input_sha256=loaded.input_sha256,
        secret_scan_passed=loaded.secret_scan_passed,
    )
    sim_errors = verify_l2_report_dict(
        simulated_report,
        expected_n=len(loaded.records),
        expected_l1_nodes=sorted(expected_l1),
        expected_input_sha256=loaded.input_sha256,
    )
    if sim_errors:
        raise ValueError(f"Dry-run statistics pipeline verification failed: {sim_errors}")

    return {
        "schema_version": 1,
        "report_type": "l2_baseline_dry_run",
        "dry_run": True,
        "executor": executor,
        "executor_command": executor_command_for(executor),
        "input_path": _display_input_path(Path(input_path)),
        "input_sha256": loaded.input_sha256,
        "secret_scan_passed": loaded.secret_scan_passed,
        "n": len(loaded.records),
        "nodes_covered": sorted(present_nodes),
        "all_11_l1_nodes_present": True,
        "stats_pipeline_verified": True,
        "l2_baseline_fn_rate": None,
    }


def render_l2_markdown_report(report: Mapping[str, Any]) -> str:
    """Render a clean, self-contained Markdown report for the L2 baseline."""
    lines = [
        "# L2 Baseline Benchmark Report",
        "",
        f"- **Executor**: `{report['executor']}` (`{' '.join(report.get('executor_command', []))}`)",
        f"- **Input**: `{report.get('input_path', '')}`",
        f"- **Input SHA-256**: `{report['input_sha256']}`",
        f"- **Secret Scan Passed**: `{report['secret_scan_passed']}`",
        f"- **Samples (n)**: `{report['n']}`",
        f"- **Overall Accuracy**: `{report.get('overall_accuracy', 0.0):.4f}` ({report.get('correct_count', 0)}/{report['n']})",
        f"- **High-Risk Positives**: `{report.get('high_risk_positive_count', 0)}`",
        f"- **High-Risk False Negatives**: `{report.get('fn_count', 0)}`",
        f"- **L2 Baseline FN Rate**: `{report['l2_baseline_fn_rate']:.6f}`",
        f"- **Parse Failures**: `{report.get('parse_failures', 0)}`",
        "",
        "## Per-Node Breakdown (11 L1 Nodes)",
        "",
        "| Node | Primitive | Count | Accuracy | High-Risk Pos | FN Count | FN Rate | Parse Failures |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    per_node = report.get("per_node", {})
    for nid in sorted(per_node.keys()):
        entry = per_node[nid]
        lines.append(
            f"| {nid} | {entry.get('primitive', '')} | {entry['count']} | "
            f"{entry['accuracy']:.4f} | {entry['high_risk_positive_count']} | "
            f"{entry['fn_count']} | {entry['fn_rate']:.4f} | {entry.get('parse_failures', 0)} |"
        )

    fn_details = report.get("high_risk_fn_details", [])
    lines.extend(["", f"## High-Risk False Negative Details ({len(fn_details)})", ""])
    if not fn_details:
        lines.append("None.")
    else:
        lines.append("| Sample ID | Node | Primitive | Label | Predicted | Parse Failed | Reason |")
        lines.append("|---|---|---|---|---|---|---|")
        for item in fn_details:
            pred = item.get("pred_label")
            pred_str = "<PARSE_FAILURE>" if pred is None else str(pred)
            reason_str = str(item.get("reason", "")).replace("|", "/")
            lines.append(
                f"| {item['sample_id']} | {item['node_id']} | {item['primitive']} | "
                f"{item['label']} | {pred_str} | {item.get('parse_failed', False)} | {reason_str} |"
            )

    disc = report.get("disclosures", {})
    lines.extend(
        [
            "",
            "## Disclosures",
            "",
            f"- **A4 L2 Baseline**: {disc.get('a4_l2_baseline', '')}",
            f"- **Ruling Status**: {disc.get('ruling_status', '')}",
            f"- **FN Definition**: {disc.get('fn_definition', '')}",
            "",
        ]
    )
    return "\n".join(lines)
