"""L2 baseline evaluation runner with secret-scan gate, CLI stubs, and checkpoint resume."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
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

_OPTIONAL_CHECKPOINT_FIELDS = (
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


def _clean_optional_str(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def _is_non_neg_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_finite_non_neg_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
        and float(value) >= 0.0
    )


def _compute_percentile(values: Sequence[float], pct: float) -> float:
    """Compute linear-interpolated percentile (0..100) using stdlib only."""
    ordered = sorted(float(v) for v in values)
    if len(ordered) == 1:
        return round(ordered[0], 3)
    rank = (pct / 100.0) * (len(ordered) - 1)
    lo = int(math.floor(rank))
    hi = int(math.ceil(rank))
    if lo == hi:
        return round(ordered[lo], 3)
    weight = rank - lo
    return round(ordered[lo] * (1.0 - weight) + ordered[hi] * weight, 3)


def executor_command_for(
    executor: str,
    *,
    model: str | None = None,
    effort: str | None = None,
) -> list[str]:
    """Return non-interactive, isolated CLI command arguments for the L2 executor.

    - claude: `claude -p --safe-mode --tools "" --disable-slash-commands
      --strict-mcp-config --no-session-persistence --output-format json`
      reads prompt from stdin in print mode with no tools, no slash commands,
      no MCP config inheritance, and no cross-sample session persistence.
    - codex: `codex exec -s read-only -` runs non-interactively in read-only sandbox
      mode and reads the prompt from stdin (`-`).
    """
    clean_model = _clean_optional_str(model)
    clean_effort = _clean_optional_str(effort)

    if executor == "claude":
        cmd = [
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
        if clean_model is not None:
            cmd.extend(["--model", clean_model])
        if clean_effort is not None:
            cmd.extend(["--effort", clean_effort])
        return cmd
    if executor == "codex":
        cmd = ["codex", "exec", "-s", "read-only"]
        if clean_model is not None:
            cmd.extend(["-m", clean_model])
        cmd.append("-")
        return cmd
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
    expected_model: str | None = None,
    expected_effort: str | None = None,
) -> dict[str, dict[str, Any]]:
    completed: dict[str, dict[str, Any]] = {}
    if not checkpoint_path.is_file():
        return completed

    clean_expected_model = _clean_optional_str(expected_model)
    norm_expected_model = (
        sanitize_text(clean_expected_model) if clean_expected_model is not None else None
    )
    clean_expected_effort = _clean_optional_str(expected_effort)
    norm_expected_effort = (
        sanitize_text(clean_expected_effort) if clean_expected_effort is not None else None
    )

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
        for str_field in ("requested_model", "model", "effort"):
            raw_str_val = item.get(str_field)
            if raw_str_val is not None and not isinstance(raw_str_val, str):
                raise ValueError(
                    f"Checkpoint {str_field} must be string or null for {sample_id!r}, "
                    f"got {raw_str_val!r}."
                )

        if "requested_model" in item:
            ckpt_model_raw = _clean_optional_str(item.get("requested_model"))
        else:
            ckpt_model_raw = _clean_optional_str(item.get("model"))
        ckpt_model = (
            sanitize_text(ckpt_model_raw) if ckpt_model_raw is not None else None
        )
        if ckpt_model != norm_expected_model:
            raise ValueError(
                f"Checkpoint model mismatch for {sample_id!r}: "
                f"got {ckpt_model!r}, expected {norm_expected_model!r}."
            )

        ckpt_effort_raw = _clean_optional_str(item.get("effort"))
        ckpt_effort = (
            sanitize_text(ckpt_effort_raw) if ckpt_effort_raw is not None else None
        )
        if ckpt_effort != norm_expected_effort:
            raise ValueError(
                f"Checkpoint effort mismatch for {sample_id!r}: "
                f"got {ckpt_effort!r}, expected {norm_expected_effort!r}."
            )

        raw_isolated_cwd = item.get("isolated_cwd")
        if raw_isolated_cwd is not None and not isinstance(raw_isolated_cwd, bool):
            raise ValueError(
                f"Checkpoint isolated_cwd must be boolean or null for {sample_id!r}, "
                f"got {raw_isolated_cwd!r}."
            )

        for tok_field in (
            "input_tokens",
            "cache_creation_input_tokens",
            "cache_read_input_tokens",
            "output_tokens",
        ):
            tok_val = item.get(tok_field)
            if tok_val is not None and not _is_non_neg_int(tok_val):
                raise ValueError(
                    f"Checkpoint {tok_field} must be non-negative integer or null "
                    f"for {sample_id!r}, got {tok_val!r}."
                )
        cli_dur = item.get("cli_duration_ms")
        if cli_dur is not None and not _is_finite_non_neg_number(cli_dur):
            raise ValueError(
                f"Checkpoint cli_duration_ms must be finite non-negative number or null "
                f"for {sample_id!r}, got {cli_dur!r}."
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

        for opt_field in _OPTIONAL_CHECKPOINT_FIELDS:
            item.setdefault(opt_field, None)

        completed[sample_id] = item
    return completed


class _SubprocessExitError(RuntimeError):
    """CLI subprocess exited with non-zero status while retaining stdout."""

    def __init__(self, message: str, *, stdout: str = "") -> None:
        super().__init__(message)
        self.stdout = stdout


def _parse_cli_output_envelope(
    raw_stdout: str,
    *,
    executor: str,
    requested_model: str | None = None,
) -> tuple[str, dict[str, Any], str | None]:
    """Extract response text, token usage, duration, model, and envelope error from CLI JSON.

    Falls back cleanly to raw stdout when output is plain text or direct answer JSON
    (without a CLI envelope containing ``result`` or ``type == "result"``).
    """
    clean_req_model = _clean_optional_str(requested_model)
    meta: dict[str, Any] = {
        "input_tokens": None,
        "cache_creation_input_tokens": None,
        "cache_read_input_tokens": None,
        "output_tokens": None,
        "cli_duration_ms": None,
        "model": sanitize_text(clean_req_model) if clean_req_model is not None else None,
    }

    try:
        payload = json.loads(raw_stdout)
    except (json.JSONDecodeError, TypeError, ValueError):
        return raw_stdout, meta, None

    if not isinstance(payload, Mapping) or (
        "result" not in payload and payload.get("type") != "result"
    ):
        return raw_stdout, meta, None

    usage = payload.get("usage")
    if isinstance(usage, Mapping):
        for field in (
            "input_tokens",
            "cache_creation_input_tokens",
            "cache_read_input_tokens",
            "output_tokens",
        ):
            val = usage.get(field)
            if _is_non_neg_int(val):
                meta[field] = int(val)

    duration_ms = payload.get("duration_ms")
    if _is_finite_non_neg_number(duration_ms):
        meta["cli_duration_ms"] = float(duration_ms)

    model_usage = payload.get("modelUsage")
    if isinstance(model_usage, Mapping) and model_usage:
        first_model_key = next(
            (str(k).strip() for k in model_usage.keys() if str(k).strip()),
            None,
        )
        if first_model_key is not None:
            meta["model"] = sanitize_text(first_model_key)

    raw_result = payload.get("result")
    response_text = "" if raw_result is None else str(raw_result)
    envelope_error_msg: str | None = None
    if payload.get("is_error") is True:
        envelope_error_msg = (
            f"L2 executor {executor!r} reported error: {response_text[:200]}"
        )

    return response_text, meta, envelope_error_msg


def _invoke_cli_subprocess(
    executor: str,
    prompt: str,
    *,
    timeout_s: float = DEFAULT_TIMEOUT_SECONDS,
    model: str | None = None,
    effort: str | None = None,
) -> str:
    cmd = executor_command_for(executor, model=model, effort=effort)
    env = build_subprocess_env()
    if shutil.which(cmd[0], path=env["PATH"]) is None:
        raise FileNotFoundError(
            f"L2 executor binary {cmd[0]!r} not found in PATH ({env['PATH']})."
        )
    with tempfile.TemporaryDirectory(prefix="kevh-l2-cwd-") as tmp_cwd:
        proc = subprocess.run(
            cmd,
            input=prompt,
            capture_output=True,
            text=True,
            env=env,
            cwd=tmp_cwd,
            timeout=timeout_s,
            check=False,
        )
    if proc.returncode != 0:
        err_msg = (proc.stderr or proc.stdout or "").strip()[:240]
        raise _SubprocessExitError(
            f"L2 executor {executor!r} exited with {proc.returncode}: {err_msg}",
            stdout=proc.stdout or "",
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
    model: str | None = None,
    effort: str | None = None,
) -> dict[str, Any]:
    sample_id = str(sample["sample_id"])
    node_id = str(sample["node_id"])
    primitive = str(sample["primitive"])
    source = "stub" if stub_fn is not None else "cli"
    isolated_cwd = source == "cli"
    clean_model = _clean_optional_str(model)
    clean_effort = _clean_optional_str(effort)
    sanitized_model = sanitize_text(clean_model) if clean_model is not None else None
    sanitized_effort = sanitize_text(clean_effort) if clean_effort is not None else None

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
    usage_meta: dict[str, Any] = {
        "input_tokens": None,
        "cache_creation_input_tokens": None,
        "cache_read_input_tokens": None,
        "output_tokens": None,
        "cli_duration_ms": None,
        "model": sanitized_model,
    }

    try:
        if stub_fn is not None:
            raw_response = str(stub_fn(prompt, sample))
        else:
            raw_stdout = _invoke_cli_subprocess(
                executor,
                prompt,
                timeout_s=timeout_s,
                model=clean_model,
                effort=clean_effort,
            )
            raw_response, usage_meta, envelope_error_msg = _parse_cli_output_envelope(
                raw_stdout,
                executor=executor,
                requested_model=clean_model,
            )
            if envelope_error_msg is not None:
                exec_error = sanitize_text(envelope_error_msg)[:240]
    except _SubprocessExitError as exc:
        if exc.stdout:
            _, usage_meta, _ = _parse_cli_output_envelope(
                exc.stdout,
                executor=executor,
                requested_model=clean_model,
            )
        exec_error = sanitize_text(f"{type(exc).__name__}: {exc}")[:240]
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
            "input_tokens": usage_meta["input_tokens"],
            "cache_creation_input_tokens": usage_meta["cache_creation_input_tokens"],
            "cache_read_input_tokens": usage_meta["cache_read_input_tokens"],
            "output_tokens": usage_meta["output_tokens"],
            "cli_duration_ms": usage_meta["cli_duration_ms"],
            "model": usage_meta["model"],
            "requested_model": sanitized_model,
            "effort": sanitized_effort,
            "isolated_cwd": isolated_cwd,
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
        "input_tokens": usage_meta["input_tokens"],
        "cache_creation_input_tokens": usage_meta["cache_creation_input_tokens"],
        "cache_read_input_tokens": usage_meta["cache_read_input_tokens"],
        "output_tokens": usage_meta["output_tokens"],
        "cli_duration_ms": usage_meta["cli_duration_ms"],
        "model": usage_meta["model"],
        "requested_model": sanitized_model,
        "effort": sanitized_effort,
        "isolated_cwd": isolated_cwd,
    }


def _summarize_execution_outcomes(
    records: Sequence[Mapping[str, Any]],
    outcomes_by_id: Mapping[str, Mapping[str, Any]],
    *,
    model: str | None = None,
    effort: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Aggregate token_usage, latency_summary_ms, and execution_metadata from outcomes."""
    samples_with_usage = 0
    sum_input = 0
    sum_cache_create = 0
    sum_cache_read = 0
    sum_output = 0
    latencies: list[float] = []
    observed_models: list[str] = []
    observed_efforts: list[str] = []
    observed_isolated_raw: list[Any] = []

    for rec in records:
        outcome = outcomes_by_id[str(rec["sample_id"])]
        in_tok = outcome.get("input_tokens")
        cc_tok = outcome.get("cache_creation_input_tokens")
        cr_tok = outcome.get("cache_read_input_tokens")
        out_tok = outcome.get("output_tokens")

        has_any_tok = any(_is_non_neg_int(v) for v in (in_tok, cc_tok, cr_tok, out_tok))
        if has_any_tok:
            samples_with_usage += 1
            if _is_non_neg_int(in_tok):
                sum_input += int(in_tok)
            if _is_non_neg_int(cc_tok):
                sum_cache_create += int(cc_tok)
            if _is_non_neg_int(cr_tok):
                sum_cache_read += int(cr_tok)
            if _is_non_neg_int(out_tok):
                sum_output += int(out_tok)

        lat_val = outcome.get("latency_ms")
        if _is_finite_non_neg_number(lat_val):
            latencies.append(float(lat_val))

        m_val = _clean_optional_str(outcome.get("model"))
        if m_val is not None and m_val not in observed_models:
            observed_models.append(m_val)
        e_val = _clean_optional_str(outcome.get("effort"))
        if e_val is not None and e_val not in observed_efforts:
            observed_efforts.append(e_val)
        observed_isolated_raw.append(outcome.get("isolated_cwd"))

    total_input = sum_input + sum_cache_create + sum_cache_read
    token_usage = {
        "samples_with_usage": samples_with_usage,
        "input_tokens": sum_input,
        "cache_creation_input_tokens": sum_cache_create,
        "cache_read_input_tokens": sum_cache_read,
        "total_input_tokens": total_input,
        "avg_total_input_tokens": (
            total_input / samples_with_usage if samples_with_usage > 0 else None
        ),
        "output_tokens": sum_output,
        "avg_output_tokens": (
            sum_output / samples_with_usage if samples_with_usage > 0 else None
        ),
    }

    if latencies:
        latency_summary_ms: dict[str, Any] = {
            "count": len(latencies),
            "p50": _compute_percentile(latencies, 50.0),
            "p95": _compute_percentile(latencies, 95.0),
            "mean": round(sum(latencies) / len(latencies), 3),
        }
    else:
        latency_summary_ms = {
            "count": 0,
            "p50": None,
            "p95": None,
            "mean": None,
        }

    clean_model = _clean_optional_str(model)
    clean_effort = _clean_optional_str(effort)
    resolved_model = ", ".join(observed_models) if observed_models else clean_model
    resolved_effort = ", ".join(observed_efforts) if observed_efforts else clean_effort
    resolved_isolated: bool | None
    if observed_isolated_raw and all(val is True for val in observed_isolated_raw):
        resolved_isolated = True
    elif observed_isolated_raw and all(val is False for val in observed_isolated_raw):
        resolved_isolated = False
    else:
        resolved_isolated = None

    execution_metadata = {
        "model": sanitize_text(resolved_model) if resolved_model is not None else None,
        "effort": sanitize_text(resolved_effort) if resolved_effort is not None else None,
        "isolated_cwd": resolved_isolated,
    }
    return token_usage, latency_summary_ms, execution_metadata


def compute_l2_report(
    records: Sequence[Mapping[str, Any]],
    outcomes_by_id: Mapping[str, Mapping[str, Any]],
    *,
    executor: str,
    input_display_path: str,
    input_sha256: str,
    secret_scan_passed: bool,
    model: str | None = None,
    effort: str | None = None,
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
    token_usage, latency_summary_ms, execution_metadata = _summarize_execution_outcomes(
        records,
        outcomes_by_id,
        model=model,
        effort=effort,
    )

    return {
        "schema_version": 1,
        "report_type": "l2_baseline",
        "executor": executor,
        "executor_command": executor_command_for(executor, model=model, effort=effort),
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
        "token_usage": token_usage,
        "latency_summary_ms": latency_summary_ms,
        "execution_metadata": execution_metadata,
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
    model: str | None = None,
    effort: str | None = None,
    allow_legacy_cli_resume: bool = False,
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

    clean_model = _clean_optional_str(model)
    clean_effort = _clean_optional_str(effort)
    sanitized_model = sanitize_text(clean_model) if clean_model is not None else None
    sanitized_effort = sanitize_text(clean_effort) if clean_effort is not None else None

    ckpt_dir = Path(checkpoint_dir)
    if not ckpt_dir.is_dir():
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
        expected_model=sanitized_model,
        expected_effort=sanitized_effort,
    )
    pending = [
        rec for rec in loaded.records if str(rec["sample_id"]) not in outcomes_by_id
    ]

    if (
        expected_source == "cli"
        and outcomes_by_id
        and pending
        and not allow_legacy_cli_resume
        and any(item.get("isolated_cwd") is not True for item in outcomes_by_id.values())
    ):
        raise ValueError(
            "Cannot resume isolated CLI execution onto legacy/unisolated CLI checkpoint "
            "entries without allow_legacy_cli_resume=True (use a fresh --checkpoint-dir)."
        )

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
                        model=model,
                        effort=effort,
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
        model=model,
        effort=effort,
    )


def dry_run_l2_evaluation(
    *,
    input_path: Path | str,
    executor: str = "claude",
    patterns_path: Path | str | None = None,
    model: str | None = None,
    effort: str | None = None,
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
        model=model,
        effort=effort,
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
        "executor_command": executor_command_for(executor, model=model, effort=effort),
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
    ]
    exec_meta = report.get("execution_metadata")
    if isinstance(exec_meta, Mapping):
        lines.append(
            f"- **Execution Metadata**: model=`{exec_meta.get('model')}`, "
            f"effort=`{exec_meta.get('effort')}`, isolated_cwd=`{exec_meta.get('isolated_cwd')}`"
        )
    tok = report.get("token_usage")
    if isinstance(tok, Mapping):
        lines.extend(
            [
                "",
                "## Token Usage & Latency",
                "",
                f"- **Samples with Usage**: `{tok.get('samples_with_usage', 0)}`",
                f"- **Input / Cache Creation / Cache Read**: "
                f"`{tok.get('input_tokens', 0)}` / `{tok.get('cache_creation_input_tokens', 0)}` / "
                f"`{tok.get('cache_read_input_tokens', 0)}` (total=`{tok.get('total_input_tokens', 0)}`, "
                f"avg=`{tok.get('avg_total_input_tokens')}`)",
                f"- **Output Tokens**: `{tok.get('output_tokens', 0)}` (avg=`{tok.get('avg_output_tokens')}`)",
            ]
        )
    lat = report.get("latency_summary_ms")
    if isinstance(lat, Mapping):
        lines.append(
            f"- **Latency (ms)**: count=`{lat.get('count', 0)}`, "
            f"p50=`{lat.get('p50')}`, p95=`{lat.get('p95')}`, mean=`{lat.get('mean')}`"
        )
    lines.extend(
        [
            "",
            "## Per-Node Breakdown (11 L1 Nodes)",
            "",
            "| Node | Primitive | Count | Accuracy | High-Risk Pos | FN Count | FN Rate | Parse Failures |",
            "|---|---|---:|---:|---:|---:|---:|---:|",
        ]
    )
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
