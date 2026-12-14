"""End-to-end LoRA epoch training, val evaluation, early stopping, and val-only calibration orchestration."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import re
import select
import shutil
import struct
import subprocess
import time
from typing import Any, Callable, Mapping, Sequence
import zipfile

from kevh import redline, secrets
from kevh.bench.runner import (
    OfflineAuditError,
    STRICT_SANDBOX_PROFILE,
    _terminate_process_group,
    audit_loopback_only,
)
from kevh.lora.adapter import (
    LeakageError,
    assert_not_golden_path,
    assert_scratch_output_path,
)
from kevh.lora.calibration import (
    assert_val_records_only,
    calibrate_val_predictions,
    select_best_checkpoint_early_stopping,
)
from kevh.lora.config import (
    CheckpointArtifactError,
    LoraTrainConfig,
    assert_no_dropped_samples,
    build_kev_train_command,
    verify_checkpoint_artifacts,
)
from kevh.lora.train_wrapper import (
    build_wrapper_subprocess_env,
    sanitize_training_config_payload,
    to_safe_relative_path,
    wrap_kev_train_command,
)

STRICT_DENY_NETWORK_PROFILE: str = "".join(
    line.strip() for line in STRICT_SANDBOX_PROFILE.splitlines()
)
_VAL_EVAL_EVENT_PREFIX = "__KEVH_VAL_EVAL__ "
_EPOCH_MTIME_TOLERANCE_NS = 50_000_000
_SCANNABLE_TEXT_SUFFIXES: frozenset[str] = frozenset({".json", ".txt"})
_MAX_SCANNABLE_BINARY_BYTES = 10 * 1024 * 1024
_MAX_SAFETENSORS_HEADER_BYTES = 4 * 1024 * 1024
_ASCII_PRINTABLE_RUN_RE = re.compile(rb"[\x20-\x7e]{4,}")
_CONTROL_BYTES_SPLIT_RE = re.compile(rb"[\x00-\x08\x0b-\x1f\x7f]+")
_PYTORCH_ZIP_DATA_PKL_RE = re.compile(r"^[^/]+/data\.pkl$")
_PYTORCH_ZIP_TENSOR_BLOB_RE = re.compile(r"^[^/]+/data/[0-9]+$")
_MAX_PYTORCH_ZIP_MEMBER_BYTES = 256 * 1024 * 1024
_DEFAULT_READY_TIMEOUT_SECONDS = 60.0
_DEFAULT_INFER_TIMEOUT_SECONDS = 1800.0

TrainerFn = Callable[..., Mapping[str, Any] | subprocess.CompletedProcess[str] | int]
ValEvaluatorFn = Callable[..., Sequence[Mapping[str, Any]] | Mapping[str, Any]]
SubprocessRunFn = Callable[..., subprocess.CompletedProcess[str]]
PopenFactoryFn = Callable[..., Any]
LsofAuditorFn = Callable[..., Mapping[str, Any]]
WhichFn = Callable[[str], str | None]

_VAL_EVAL_INLINE_SCRIPT = """
import argparse
import json
from pathlib import Path
import sys

EVENT_PREFIX = "__KEVH_VAL_EVAL__ "

def _emit(payload):
    print(EVENT_PREFIX + json.dumps(payload, ensure_ascii=False), flush=True)

ap = argparse.ArgumentParser()
ap.add_argument("--checkpoint", required=True)
ap.add_argument("--kev-val", required=True)
ap.add_argument("--meta-val", required=True)
ap.add_argument("--output", required=True)
ap.add_argument("--max-state", type=int, required=True)
ap.add_argument("--device", default="auto")
a = ap.parse_args()

_emit({"event": "ready"})
go_line = sys.stdin.readline()
if go_line.strip() != "GO":
    raise SystemExit(2)

from kev.checkpoint import LoadOptions
from kev.data import load_records
from kev.device import select
from kev.model import training_context
from kev.predictors import LocalPredictor

dev = select(a.device)
ctx = training_context(a.max_state)
opts = LoadOptions(backend="auto", temperature=1.0)
predictor = LocalPredictor(a.checkpoint, dev, opts=opts, context=ctx)
reqs = load_records(a.kev_val, source="val")
metas = json.loads(Path(a.meta_val).read_text(encoding="utf-8"))
if len(reqs) != len(metas):
    raise ValueError(f"val count mismatch: {len(reqs)} vs {len(metas)}")

results = []
for req, meta in zip(reqs, metas):
    if meta.get("split") != "val":
        raise ValueError(f"Non-val split detected in val evaluator: {meta.get('split')!r}")
    pred = predictor(req)
    probs = {str(k): float(v) for k, v in pred["probabilities"]["q"].items()}
    pred_label = max(probs.keys(), key=lambda k: probs[k])
    ans_conf = round(max(probs.values()), 6)
    rec = {
        "sample_id": str(meta["sample_id"]),
        "node_id": str(meta["node_id"]),
        "primitive": str(meta["primitive"]),
        "split": "val",
        "label": str(meta["label"]),
        "pred_label": pred_label,
        "correct": pred_label == str(meta["label"]),
        "probabilities": probs,
        "answer_confidence": ans_conf,
        "raw_answer_confidence": ans_conf,
        "inference_temperature": float(pred.get("inference_temperature", 1.0)),
        "latency_ms": round(float(pred.get("latency_ms", 0.0)), 3),
    }
    if meta["primitive"] == "score":
        rec["score"] = round(sum(int(k) * v for k, v in probs.items()), 6)
    elif meta["primitive"] == "noul":
        rec["noul"] = round(float(probs.get("true", 0.0)), 6)
    results.append(rec)

Path(a.output).write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
_emit({"event": "done", "count": len(results)})
sys.stdin.readline()
""".strip()


def _write_scanned_json(
    path: Path,
    payload: Mapping[str, Any],
    *,
    display_path: str,
) -> None:
    """Serialize JSON, enforce full kevh.secrets.scan_text() check, and write only if 0 findings."""
    serialized = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    patterns = secrets.load_patterns()
    findings = secrets.scan_text(serialized, patterns=patterns, file_path=display_path)
    if findings:
        summary = ", ".join(
            f"{item['rule_id']}@L{item['line']}({item['redacted']})"
            for item in findings[:5]
        )
        raise ValueError(
            f"Refusing to write {display_path}: secret/path scan detected "
            f"{len(findings)} finding(s): {summary}"
        )
    path.write_text(serialized, encoding="utf-8")


def _safe_display_path(
    path: Path,
    *,
    repo_root: Path | None = None,
    allowed_scratch_root: Path | str | None = None,
) -> str:
    try:
        return to_safe_relative_path(
            path,
            repo_root=repo_root,
            allowed_scratch_root=allowed_scratch_root,
        )
    except ValueError:
        return path.name


def _sanitize_training_config_file(
    config_path: Path,
    *,
    allowed_scratch_root: Path | str | None = None,
    base_cwd: Path | str | None = None,
    repo_root: Path | None = None,
) -> None:
    """Defense-in-depth sanitizer for training_config.json using the shared pre-write sanitizer."""
    raw_text = config_path.read_text(encoding="utf-8")
    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise CheckpointArtifactError(
            f"Checkpoint JSON artifact {config_path.name} is malformed: {exc}"
        ) from exc
    if not isinstance(parsed, dict):
        return

    display_path = _safe_display_path(
        config_path,
        repo_root=repo_root,
        allowed_scratch_root=allowed_scratch_root,
    )
    sanitized = sanitize_training_config_payload(
        parsed,
        repo_root=repo_root,
        allowed_scratch_root=allowed_scratch_root,
        base_cwd=base_cwd,
        display_path=display_path,
    )
    _write_scanned_json(config_path, sanitized, display_path=display_path)


def _extract_scannable_text_from_bytes(raw_bytes: bytes) -> str:
    """Extract ASCII printable runs (latin-1) and UTF-8 text segments from binary/pickle bytes."""
    chunks: list[str] = []
    ascii_runs = _ASCII_PRINTABLE_RUN_RE.findall(raw_bytes)
    if ascii_runs:
        chunks.append("\n".join(run.decode("latin-1") for run in ascii_runs))
    utf8_segments: list[str] = []
    for seg in _CONTROL_BYTES_SPLIT_RE.split(raw_bytes):
        if len(seg) < 4:
            continue
        decoded = seg.decode("utf-8", errors="ignore").strip()
        if decoded:
            utf8_segments.append(decoded)
    if utf8_segments:
        chunks.append("\n".join(utf8_segments))
    return "\n".join(chunks)


def _append_scannable_bytes(parts: list[str], raw_bytes: bytes) -> None:
    """Append extracted printable/UTF-8 text from raw bytes when non-empty."""
    if not raw_bytes:
        return
    extracted = _extract_scannable_text_from_bytes(raw_bytes)
    if extracted:
        parts.append(extracted)


def _append_zip_entry_metadata(parts: list[str], info: zipfile.ZipInfo) -> None:
    """Append scannable ZIP entry header metadata (filename, comment, extra) without reading payload bytes."""
    if info.filename:
        parts.append(info.filename)
    _append_scannable_bytes(parts, info.comment)
    _append_scannable_bytes(parts, info.extra)


def _compute_zip_entry_bounds(
    raw_bytes: bytes,
    info: zipfile.ZipInfo,
) -> tuple[int, int, int] | None:
    """Return (header_start, payload_start, payload_end) for a valid local ZIP header, else None."""
    raw_len = len(raw_bytes)
    offset = info.header_offset
    if offset < 0 or offset + 30 > raw_len:
        return None
    if raw_bytes[offset : offset + 4] != b"PK\x03\x04":
        return None
    local_fname_len, local_extra_len = struct.unpack_from("<HH", raw_bytes, offset + 26)
    payload_start = offset + 30 + local_fname_len + local_extra_len
    if info.compress_size < 0:
        return None
    payload_end = payload_start + info.compress_size
    if not (0 <= payload_start <= payload_end <= raw_len):
        return None
    return (offset, payload_start, payload_end)


def _extract_pytorch_zip_non_tensor_bytes(
    raw_bytes: bytes,
    zf: zipfile.ZipFile,
    infos: Sequence[zipfile.ZipInfo],
) -> bytes:
    """Return raw ZIP bytes with only validated, non-overlapping pure tensor payloads masked out."""
    raw_len = len(raw_bytes)
    cd_start = getattr(zf, "start_dir", None)
    cd_limit = cd_start if isinstance(cd_start, int) and 0 <= cd_start <= raw_len else raw_len

    all_bounds = [_compute_zip_entry_bounds(raw_bytes, info) for info in infos]
    masked_ranges: list[tuple[int, int]] = []

    for idx, (info, bounds) in enumerate(zip(infos, all_bounds)):
        if info.is_dir() or not _PYTORCH_ZIP_TENSOR_BLOB_RE.match(info.filename):
            continue
        if bounds is None:
            continue
        header_start, payload_start, payload_end = bounds
        if payload_start >= payload_end or payload_end > cd_limit:
            continue

        # Verify local header filename matches central directory filename (fail-closed on mismatch).
        local_fname_len = struct.unpack_from("<H", raw_bytes, header_start + 26)[0]
        local_fname_bytes = raw_bytes[header_start + 30 : header_start + 30 + local_fname_len]
        encoding = "utf-8" if (info.flag_bits & 0x800) else "cp437"
        try:
            expected_fname_bytes = info.filename.encode(encoding)
        except UnicodeEncodeError:
            continue
        if local_fname_bytes != expected_fname_bytes:
            continue

        # Refuse masking if this tensor payload overlaps any other entry's local header or payload.
        has_overlap = False
        for other_idx, (other_info, other_bounds) in enumerate(zip(infos, all_bounds)):
            if other_idx == idx:
                continue
            if other_bounds is not None:
                other_start, _, other_end = other_bounds
                if payload_start < other_end and other_start < payload_end:
                    has_overlap = True
                    break
            elif payload_start <= other_info.header_offset < payload_end:
                has_overlap = True
                break
        if has_overlap:
            continue

        masked_ranges.append((payload_start, payload_end))

    if not masked_ranges:
        return raw_bytes

    masked_ranges.sort()
    segments: list[bytes] = []
    cursor = 0
    for start, end in masked_ranges:
        if start < cursor:
            return raw_bytes
        if cursor < start:
            segments.append(raw_bytes[cursor:start])
        cursor = end
    if cursor < raw_len:
        segments.append(raw_bytes[cursor:])
    return b"\n".join(segments)


def _extract_checkpoint_binary_text(path: Path) -> str:
    """Extract scannable text from `head.pt` or other binary checkpoint artifacts (including ZIP members)."""
    raw_bytes = path.read_bytes()
    if zipfile.is_zipfile(io.BytesIO(raw_bytes)):
        try:
            with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
                infos = zf.infolist()
                is_pytorch_zip = any(
                    not info.is_dir() and _PYTORCH_ZIP_DATA_PKL_RE.match(info.filename)
                    for info in infos
                )
                if is_pytorch_zip:
                    masked_container_bytes = _extract_pytorch_zip_non_tensor_bytes(
                        raw_bytes,
                        zf,
                        infos,
                    )
                    parts: list[str] = []
                    _append_scannable_bytes(parts, masked_container_bytes)
                    _append_scannable_bytes(parts, zf.comment)
                    for info in infos:
                        _append_zip_entry_metadata(parts, info)
                        if info.is_dir():
                            continue
                        if _PYTORCH_ZIP_TENSOR_BLOB_RE.match(info.filename):
                            continue
                        if info.file_size > _MAX_PYTORCH_ZIP_MEMBER_BYTES:
                            raise ValueError(
                                f"Checkpoint ZIP member {info.filename!r} exceeds maximum scannable "
                                f"size ({info.file_size} > {_MAX_PYTORCH_ZIP_MEMBER_BYTES} bytes)"
                            )
                        member_bytes = zf.read(info)
                        if len(member_bytes) > _MAX_PYTORCH_ZIP_MEMBER_BYTES:
                            raise ValueError(
                                f"Checkpoint ZIP member {info.filename!r} decompressed size exceeds "
                                f"maximum scannable size ({len(member_bytes)} > {_MAX_PYTORCH_ZIP_MEMBER_BYTES} bytes)"
                            )
                        _append_scannable_bytes(parts, member_bytes)
                    return "\n".join(parts)

                parts = [_extract_scannable_text_from_bytes(raw_bytes)]
                _append_scannable_bytes(parts, zf.comment)
                for info in infos:
                    _append_zip_entry_metadata(parts, info)
                    if info.is_dir():
                        continue
                    if info.file_size > _MAX_SCANNABLE_BINARY_BYTES:
                        continue
                    if info.compress_type != zipfile.ZIP_STORED:
                        member_bytes = zf.read(info)
                        _append_scannable_bytes(parts, member_bytes)
                return "\n".join(part for part in parts if part)
        except zipfile.BadZipFile:
            pass

    return _extract_scannable_text_from_bytes(raw_bytes)


def _extract_safetensors_header_text(path: Path) -> str:
    """Extract JSON metadata header (if valid safetensors) without loading large weight tensors."""
    with path.open("rb") as fh:
        prefix = fh.read(8)
        if len(prefix) < 8:
            return ""
        header_len = struct.unpack("<Q", prefix)[0]
        if header_len == 0 or header_len > _MAX_SAFETENSORS_HEADER_BYTES:
            return ""
        header_bytes = fh.read(header_len)
    if len(header_bytes) != header_len:
        return ""
    return header_bytes.decode("utf-8", errors="replace")


def _scan_all_checkpoint_artifacts(
    ckpt_dir: Path | str,
    *,
    allowed_scratch_root: Path | str | None = None,
    repo_root: Path | None = None,
) -> list[str]:
    """Scan `.json`/`.txt`, `head.pt`, and all non-large checkpoint files via kevh.secrets.scan_text()."""
    target_dir = Path(ckpt_dir)
    if not target_dir.is_dir():
        return []
    patterns = secrets.load_patterns()
    scanned: list[str] = []
    for item in sorted(target_dir.iterdir()):
        if item.is_symlink() or not item.is_file():
            continue
        suffix = item.suffix.lower()
        size = item.stat().st_size
        display_path = _safe_display_path(
            item,
            repo_root=repo_root,
            allowed_scratch_root=allowed_scratch_root,
        )

        if suffix in _SCANNABLE_TEXT_SUFFIXES:
            text_to_scan = item.read_text(encoding="utf-8")
        elif suffix == ".safetensors":
            if size >= _MAX_SCANNABLE_BINARY_BYTES:
                text_to_scan = _extract_safetensors_header_text(item)
            else:
                text_to_scan = _extract_checkpoint_binary_text(item)
        elif item.name == "head.pt" or size <= _MAX_SCANNABLE_BINARY_BYTES:
            text_to_scan = _extract_checkpoint_binary_text(item)
        else:
            continue

        findings = secrets.scan_text(text_to_scan, patterns=patterns, file_path=display_path)
        if findings:
            summary = ", ".join(
                f"{finding['rule_id']}@L{finding['line']}({finding['redacted']})"
                for finding in findings[:5]
            )
            raise ValueError(
                f"Checkpoint artifact {display_path} failed secret/path scan with "
                f"{len(findings)} finding(s): {summary}"
            )
        scanned.append(display_path)
    return scanned


def _scan_checkpoint_text_artifacts(
    ckpt_dir: Path | str,
    *,
    allowed_scratch_root: Path | str | None = None,
    repo_root: Path | None = None,
) -> list[str]:
    """Backwards-compatible alias delegating to `_scan_all_checkpoint_artifacts`."""
    return _scan_all_checkpoint_artifacts(
        ckpt_dir,
        allowed_scratch_root=allowed_scratch_root,
        repo_root=repo_root,
    )


def _sanitize_and_scan_checkpoint_text_artifacts(
    ckpt_dir: Path | str,
    *,
    allowed_scratch_root: Path | str | None = None,
    base_cwd: Path | str | None = None,
    repo_root: Path | None = None,
) -> list[str]:
    """Sanitize path keys in training_config.json and scan all checkpoint artifacts (including head.pt)."""
    target_dir = Path(ckpt_dir)
    if not target_dir.is_dir():
        return []
    training_config_path = target_dir / "training_config.json"
    if training_config_path.is_file() and not training_config_path.is_symlink():
        _sanitize_training_config_file(
            training_config_path,
            allowed_scratch_root=allowed_scratch_root,
            base_cwd=base_cwd,
            repo_root=repo_root,
        )
    return _scan_all_checkpoint_artifacts(
        target_dir,
        allowed_scratch_root=allowed_scratch_root,
        repo_root=repo_root,
    )


def _cleanup_failed_epoch_dir(
    epoch_dir: Path,
    *,
    allowed_scratch_root: Path | str | None = None,
) -> None:
    """Remove partial or tainted epoch artifacts inside `.scratch/` so failures never leave SEC004 files."""
    checked = assert_scratch_output_path(
        epoch_dir,
        allowed_scratch_root=allowed_scratch_root,
    )
    if checked.exists():
        shutil.rmtree(checked, ignore_errors=True)


def _probe_strict_sandbox_exec(
    *,
    subprocess_runner: SubprocessRunFn = subprocess.run,
    which_fn: WhichFn = shutil.which,
) -> tuple[str, str]:
    """Fail-closed probe requiring macOS `sandbox-exec` (strict deny network*) and `lsof`."""
    sandbox_bin = which_fn("sandbox-exec")
    if not sandbox_bin:
        raise OfflineAuditError(
            "sandbox-exec binary not found; cannot enforce strict offline val evaluation (fail-closed)."
        )
    lsof_bin = which_fn("lsof")
    if not lsof_bin:
        raise OfflineAuditError(
            "lsof binary not found; cannot enforce fail-closed offline socket auditing."
        )

    probe_cmd = [sandbox_bin, "-p", STRICT_DENY_NETWORK_PROFILE, "/usr/bin/true"]
    try:
        probe = subprocess_runner(
            probe_cmd,
            capture_output=True,
            text=True,
            check=False,
            timeout=5.0,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise OfflineAuditError(
            f"sandbox-exec strict offline probe failed to execute (fail-closed): {exc}"
        ) from exc

    if probe.returncode != 0:
        detail = (probe.stderr or probe.stdout or "").strip()
        raise OfflineAuditError(
            f"sandbox-exec strict offline probe failed (rc={probe.returncode}, fail-closed): {detail}"
        )
    return sandbox_bin, lsof_bin


def _validate_lsof_audit_result(
    result: Mapping[str, Any] | None,
    *,
    label: str,
) -> dict[str, Any]:
    if not isinstance(result, Mapping):
        raise OfflineAuditError(f"[{label}] lsof auditor returned invalid result (fail-closed).")
    if not result.get("passed", False):
        raise OfflineAuditError(f"[{label}] lsof audit did not pass (fail-closed): {dict(result)}")
    if int(result.get("outbound_sockets_detected", 0)) > 0:
        raise OfflineAuditError(
            f"[{label}] lsof audit detected outbound network socket(s) (fail-closed): {dict(result)}"
        )
    if int(result.get("ip_socket_count", 0)) > 0:
        raise OfflineAuditError(
            f"[{label}] Strict offline val evaluator opened IP socket(s) (fail-closed): {dict(result)}"
        )
    return dict(result)


def _run_fail_closed_lsof_audit(
    lsof_auditor: LsofAuditorFn,
    pid: int,
    label: str,
) -> dict[str, Any]:
    try:
        raw = lsof_auditor(pid, label, strict_zero_sockets=True)
    except OfflineAuditError:
        raise
    except Exception as exc:
        raise OfflineAuditError(
            f"[{label}] lsof audit failed with unexpected error (fail-closed): {exc}"
        ) from exc
    return _validate_lsof_audit_result(raw, label=label)


def _try_fileno(stream: Any) -> int | None:
    fn = getattr(stream, "fileno", None)
    if not callable(fn):
        return None
    try:
        fd = fn()
    except (AttributeError, OSError, io.UnsupportedOperation, ValueError):
        return None
    return int(fd) if isinstance(fd, int) and fd >= 0 else None


def _parse_val_eval_line(
    line: str,
    expected_event: str,
    stdout_logs: list[str],
) -> dict[str, Any] | None:
    stripped = line.strip()
    if stripped.startswith(_VAL_EVAL_EVENT_PREFIX):
        raw_json = stripped[len(_VAL_EVAL_EVENT_PREFIX) :]
        try:
            evt = json.loads(raw_json)
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                f"Offline val evaluator emitted malformed handshake JSON: {exc}"
            ) from exc
        if not isinstance(evt, dict) or evt.get("event") != expected_event:
            raise RuntimeError(
                f"Offline val evaluator emitted unexpected event {evt!r}, expected {expected_event!r}."
            )
        return evt
    if stripped:
        stdout_logs.append(stripped)
    return None


def _read_val_eval_event(
    stdout_stream: Any,
    expected_event: str,
    stdout_logs: list[str],
    *,
    stderr_stream: Any = None,
    stderr_chunks: list[str] | None = None,
    stdout_buffer: bytearray | None = None,
    timeout_seconds: float | None = None,
) -> dict[str, Any]:
    stdout_fd = _try_fileno(stdout_stream) if timeout_seconds is not None else None
    if stdout_fd is None:
        while True:
            line = stdout_stream.readline()
            if not line:
                raise RuntimeError(
                    f"Offline val evaluator exited before emitting '{expected_event}' event."
                )
            evt = _parse_val_eval_line(line, expected_event, stdout_logs)
            if evt is not None:
                return evt

    buf = stdout_buffer if stdout_buffer is not None else bytearray()
    stderr_fd = _try_fileno(stderr_stream) if stderr_stream is not None else None
    deadline = time.monotonic() + float(timeout_seconds)

    while True:
        nl_idx = buf.find(b"\n")
        if nl_idx != -1:
            raw_line = bytes(buf[: nl_idx + 1])
            del buf[: nl_idx + 1]
            evt = _parse_val_eval_line(
                raw_line.decode("utf-8", errors="replace"),
                expected_event,
                stdout_logs,
            )
            if evt is not None:
                return evt
            continue

        remaining = deadline - time.monotonic()
        if remaining <= 0.0:
            raise RuntimeError(
                f"Timed out after {timeout_seconds:.1f}s waiting for '{expected_event}' event "
                "from offline val evaluator."
            )

        watch_fds = [stdout_fd]
        if stderr_fd is not None:
            watch_fds.append(stderr_fd)
        readable, _, _ = select.select(watch_fds, [], [], remaining)
        if not readable:
            raise RuntimeError(
                f"Timed out after {timeout_seconds:.1f}s waiting for '{expected_event}' event "
                "from offline val evaluator."
            )

        if stderr_fd is not None and stderr_fd in readable:
            err_chunk = os.read(stderr_fd, 4096)
            if not err_chunk:
                stderr_fd = None
            elif stderr_chunks is not None:
                stderr_chunks.append(err_chunk.decode("utf-8", errors="replace"))

        if stdout_fd in readable:
            out_chunk = os.read(stdout_fd, 4096)
            if not out_chunk:
                if buf:
                    tail = bytes(buf).decode("utf-8", errors="replace")
                    buf.clear()
                    evt = _parse_val_eval_line(tail, expected_event, stdout_logs)
                    if evt is not None:
                        return evt
                raise RuntimeError(
                    f"Offline val evaluator exited before emitting '{expected_event}' event."
                )
            buf.extend(out_chunk)


def _collect_stderr_detail(
    proc: Any,
    stderr_chunks: list[str],
    *,
    terminate_first: bool = False,
) -> str:
    if terminate_first:
        _safe_terminate_proc(proc)
    stderr_stream = getattr(proc, "stderr", None)
    if stderr_stream is not None:
        fd = _try_fileno(stderr_stream)
        if fd is not None:
            while True:
                try:
                    readable, _, _ = select.select([fd], [], [], 0.2)
                except (OSError, ValueError):
                    break
                if not readable:
                    break
                chunk = os.read(fd, 4096)
                if not chunk:
                    break
                stderr_chunks.append(chunk.decode("utf-8", errors="replace"))
        else:
            try:
                tail = stderr_stream.read()
            except (OSError, ValueError):
                tail = ""
            if tail:
                stderr_chunks.append(str(tail))
    return "".join(stderr_chunks).strip()


def _safe_terminate_proc(proc: Any) -> None:
    if isinstance(proc, subprocess.Popen):
        _terminate_process_group(proc)
        return
    poll = getattr(proc, "poll", None)
    if callable(poll) and poll() is not None:
        return
    for method_name in ("terminate", "kill"):
        fn = getattr(proc, method_name, None)
        if callable(fn):
            try:
                fn()
            except OSError:
                pass


def default_subprocess_trainer(
    *,
    cmd: Sequence[str],
    env: Mapping[str, str],
    kev_dir: Path,
    allowed_scratch_root: Path | str | None = None,
    subprocess_runner: SubprocessRunFn = subprocess.run,
    **_: Any,
) -> subprocess.CompletedProcess[str]:
    """Execute `python -m kevh.lora.train_wrapper -- ...` offline inside vendor/kev."""
    wrapped_cmd = wrap_kev_train_command(cmd)
    child_env = build_wrapper_subprocess_env(
        env,
        kev_dir=kev_dir,
        allowed_scratch_root=allowed_scratch_root,
    )
    return subprocess_runner(
        wrapped_cmd,
        env=child_env,
        cwd=str(kev_dir),
        capture_output=True,
        text=True,
        check=False,
    )


def default_val_evaluator(
    *,
    checkpoint_dir: Path,
    val_records: Sequence[Mapping[str, Any]],
    val_kev_path: Path,
    kev_dir: Path,
    python_executable: str | Path,
    env: Mapping[str, str],
    max_state: int,
    device: str,
    allowed_scratch_root: Path | str | None = None,
    subprocess_runner: SubprocessRunFn = subprocess.run,
    popen_factory: PopenFactoryFn = subprocess.Popen,
    lsof_auditor: LsofAuditorFn | None = None,
    which_fn: WhichFn = shutil.which,
    ready_timeout_seconds: float = _DEFAULT_READY_TIMEOUT_SECONDS,
    infer_timeout_seconds: float = _DEFAULT_INFER_TIMEOUT_SECONDS,
    **_: Any,
) -> list[dict[str, Any]]:
    """Evaluate a LoRA checkpoint strictly offline on `val` under macOS `sandbox-exec` + fail-closed `lsof`."""
    assert_not_golden_path(val_kev_path)
    assert_val_records_only(val_records)
    verify_checkpoint_artifacts(checkpoint_dir)

    if str(env.get("HF_HUB_OFFLINE")) != "1" or str(env.get("TRANSFORMERS_OFFLINE")) != "1":
        raise ValueError("Offline flags HF_HUB_OFFLINE=1 and TRANSFORMERS_OFFLINE=1 are required for val evaluation.")

    sandbox_bin, _ = _probe_strict_sandbox_exec(
        subprocess_runner=subprocess_runner,
        which_fn=which_fn,
    )
    active_lsof_auditor = lsof_auditor or audit_loopback_only

    meta_rows: list[dict[str, Any]] = []
    for rec in val_records:
        redline.assert_l1(str(rec.get("node_id", "")))
        meta_rows.append(
            {
                "sample_id": str(rec["sample_id"]),
                "node_id": str(rec["node_id"]),
                "primitive": str(rec["primitive"]),
                "split": "val",
                "label": str(rec["label"]),
            }
        )

    meta_path = assert_scratch_output_path(
        Path(checkpoint_dir) / "val_eval_meta.json",
        allowed_scratch_root=allowed_scratch_root,
    )
    out_path = assert_scratch_output_path(
        Path(checkpoint_dir) / "val_predictions.json",
        allowed_scratch_root=allowed_scratch_root,
    )
    meta_path.write_text(json.dumps(meta_rows, ensure_ascii=False), encoding="utf-8")

    cmd = [
        sandbox_bin,
        "-p",
        STRICT_DENY_NETWORK_PROFILE,
        str(python_executable),
        "-c",
        _VAL_EVAL_INLINE_SCRIPT,
        "--checkpoint",
        str(checkpoint_dir),
        "--kev-val",
        str(val_kev_path),
        "--meta-val",
        str(meta_path),
        "--output",
        str(out_path),
        "--max-state",
        str(max_state),
        "--device",
        str(device),
    ]

    proc: Any = None
    stdout_logs: list[str] = []
    stderr_chunks: list[str] = []
    stdout_buffer = bytearray()
    try:
        proc = popen_factory(
            cmd,
            env=dict(env),
            cwd=str(kev_dir),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            start_new_session=True,
        )
        if proc.stdin is None or proc.stdout is None or proc.stderr is None:
            raise OfflineAuditError("Offline val evaluator subprocess missing stdio pipes (fail-closed).")

        # Wait for child startup handshake, then run fail-closed lsof audit before any inference.
        try:
            _read_val_eval_event(
                proc.stdout,
                "ready",
                stdout_logs,
                stderr_stream=proc.stderr,
                stderr_chunks=stderr_chunks,
                stdout_buffer=stdout_buffer,
                timeout_seconds=ready_timeout_seconds,
            )
        except RuntimeError as exc:
            err_text = _collect_stderr_detail(proc, stderr_chunks, terminate_first=True)
            detail = err_text or "\n".join(stdout_logs)
            raise RuntimeError(f"{exc} {detail}".strip()) from exc

        _run_fail_closed_lsof_audit(
            active_lsof_auditor,
            int(proc.pid),
            "lora-val-eval-pre-infer",
        )

        proc.stdin.write("GO\n")
        proc.stdin.flush()

        # Wait for inference completion handshake, then run fail-closed lsof audit before child exits.
        try:
            _read_val_eval_event(
                proc.stdout,
                "done",
                stdout_logs,
                stderr_stream=proc.stderr,
                stderr_chunks=stderr_chunks,
                stdout_buffer=stdout_buffer,
                timeout_seconds=infer_timeout_seconds,
            )
        except RuntimeError as exc:
            err_text = _collect_stderr_detail(proc, stderr_chunks, terminate_first=True)
            detail = err_text or "\n".join(stdout_logs)
            raise RuntimeError(f"{exc} {detail}".strip()) from exc

        _run_fail_closed_lsof_audit(
            active_lsof_auditor,
            int(proc.pid),
            "lora-val-eval-post-infer",
        )

        proc.stdin.write("EXIT\n")
        proc.stdin.flush()
        proc.stdin.close()

        rc = proc.wait(timeout=30.0)
        if rc != 0:
            err_text = _collect_stderr_detail(proc, stderr_chunks, terminate_first=False)
            detail = err_text or "\n".join(stdout_logs)
            raise RuntimeError(f"Offline val evaluation failed (rc={rc}): {detail}")
    finally:
        if proc is not None:
            _safe_terminate_proc(proc)
            for stream in (
                getattr(proc, "stdin", None),
                getattr(proc, "stdout", None),
                getattr(proc, "stderr", None),
            ):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass

    preds = json.loads(out_path.read_text(encoding="utf-8"))
    if not isinstance(preds, list) or len(preds) != len(val_records):
        raise ValueError(
            f"val_evaluator produced invalid prediction count: expected {len(val_records)}, "
            f"got {len(preds) if isinstance(preds, list) else type(preds).__name__}"
        )
    assert_val_records_only(preds)
    return preds


def _normalize_trainer_result(
    result: Mapping[str, Any] | subprocess.CompletedProcess[str] | int | None,
) -> tuple[int, str, str]:
    if result is None:
        return 0, "", ""
    if isinstance(result, int):
        return result, "", ""
    if isinstance(result, subprocess.CompletedProcess):
        return int(result.returncode), str(result.stdout or ""), str(result.stderr or "")
    if isinstance(result, Mapping):
        return (
            int(result.get("returncode", 0)),
            str(result.get("stdout", "") or ""),
            str(result.get("stderr", "") or ""),
        )
    raise TypeError(f"Unsupported trainer return type: {type(result).__name__}")


def _normalize_val_eval_result(
    result: Sequence[Mapping[str, Any]] | Mapping[str, Any],
    expected_count: int,
) -> list[dict[str, Any]]:
    if isinstance(result, Mapping):
        split = result.get("split")
        if split is not None and split != "val":
            raise LeakageError(
                f"Data leakage prevented: val_evaluator returned split={split!r}, expected 'val'."
            )
        raw_records = result.get("val_records")
        if not isinstance(raw_records, Sequence) or isinstance(raw_records, (str, bytes)):
            raise ValueError("val_evaluator mapping result must include non-empty 'val_records' sequence.")
        records = [dict(r) for r in raw_records]
    elif isinstance(result, Sequence) and not isinstance(result, (str, bytes)):
        records = [dict(r) for r in result]
    else:
        raise TypeError(f"Unsupported val_evaluator return type: {type(result).__name__}")

    assert_val_records_only(records)
    if len(records) != expected_count:
        raise ValueError(
            f"val_evaluator returned {len(records)} prediction(s), expected {expected_count} val records."
        )
    return records


def _promote_checkpoint_files(src_dir: Path, dst_dir: Path) -> None:
    dst_dir.mkdir(parents=True, exist_ok=True)
    for item in src_dir.iterdir():
        if item.is_file():
            shutil.copy2(item, dst_dir / item.name)


def run_epoch_training_and_calibration(
    *,
    base_config: LoraTrainConfig,
    val_source_records: Sequence[Mapping[str, Any]],
    val_kev_path: Path,
    kev_dir: Path | None,
    python_executable: str | Path,
    offline_env: Mapping[str, str],
    patience: int = 2,
    min_delta: float = 0.0,
    allowed_scratch_root: Path | str | None = None,
    trainer: TrainerFn | None = None,
    val_evaluator: ValEvaluatorFn | None = None,
    subprocess_runner: SubprocessRunFn = subprocess.run,
    popen_factory: PopenFactoryFn = subprocess.Popen,
    lsof_auditor: LsofAuditorFn | None = None,
    which_fn: WhichFn = shutil.which,
) -> dict[str, Any]:
    """Run epoch-by-epoch LoRA training, val early stopping, artifact checks, and val-only calibration."""
    if patience < 1:
        raise ValueError(f"patience must be >= 1, got {patience}")
    assert_not_golden_path(val_kev_path)
    assert_val_records_only(val_source_records)

    out_dir = assert_scratch_output_path(
        base_config.out_dir,
        allowed_scratch_root=allowed_scratch_root,
    )
    epochs_root = assert_scratch_output_path(
        out_dir / "epochs",
        allowed_scratch_root=allowed_scratch_root,
    )
    epochs_root.mkdir(parents=True, exist_ok=True)

    active_trainer = trainer or default_subprocess_trainer
    active_val_evaluator = val_evaluator or default_val_evaluator

    if (trainer is None or val_evaluator is None) and kev_dir is None:
        raise RuntimeError(
            "vendor/kev not found (checked KEVH_VENDOR_DIR, repo vendor/kev, and sibling kev-harness/vendor/kev)."
        )

    epoch_evaluations: list[dict[str, Any]] = []
    epoch_dirs_by_epoch: dict[int, Path] = {}
    val_preds_by_epoch: dict[int, list[dict[str, Any]]] = {}
    epoch_history: list[dict[str, Any]] = []
    early_stop_result: dict[str, Any] | None = None
    prev_epoch_dir: Path | None = None
    prev_epoch_safe_dir: str | None = None

    for epoch in range(1, base_config.epochs + 1):
        epoch_dir = assert_scratch_output_path(
            epochs_root / f"epoch_{epoch}",
            allowed_scratch_root=allowed_scratch_root,
        )
        # Clear any stale artifacts from prior runs before training this epoch.
        if epoch_dir.exists():
            shutil.rmtree(epoch_dir)
        epoch_start_ns = time.time_ns()
        safe_epoch_dir = to_safe_relative_path(
            epoch_dir,
            allowed_scratch_root=allowed_scratch_root,
        )

        epoch_cfg = LoraTrainConfig(
            data_path=base_config.data_path,
            out_dir=epoch_dir,
            init_from=base_config.init_from,
            base=base_config.base,
            base_revision=base_config.base_revision,
            lora=base_config.lora,
            dtype=base_config.dtype,
            weights_dtype=base_config.weights_dtype,
            device=base_config.device,
            max_state=base_config.max_state,
            epochs=1,
            lr=base_config.lr,
            head_lr=base_config.head_lr,
            accum=base_config.accum,
            batch=base_config.batch,
            max_steps=base_config.max_steps,
            seed=base_config.seed + (epoch - 1),
            warm_start_checkpoint=prev_epoch_dir,
        )
        cmd = build_kev_train_command(
            epoch_cfg,
            python_executable=python_executable,
            cwd=kev_dir,
        )

        try:
            raw_train_result = active_trainer(
                epoch=epoch,
                epoch_dir=epoch_dir,
                init_from=prev_epoch_dir or epoch_cfg.init_from,
                train_config=epoch_cfg,
                cmd=cmd,
                env=dict(offline_env),
                kev_dir=kev_dir,
                allowed_scratch_root=allowed_scratch_root,
                subprocess_runner=subprocess_runner,
            )
            rc, stdout_text, stderr_text = _normalize_trainer_result(raw_train_result)
            if rc != 0:
                raise RuntimeError(
                    f"LoRA training failed at epoch {epoch} (rc={rc}): {(stderr_text or stdout_text).strip()}"
                )

            _sanitize_and_scan_checkpoint_text_artifacts(
                epoch_dir,
                allowed_scratch_root=allowed_scratch_root,
                base_cwd=kev_dir,
            )
        except Exception:
            _cleanup_failed_epoch_dir(
                epoch_dir,
                allowed_scratch_root=allowed_scratch_root,
            )
            raise
        artifact_sizes = verify_checkpoint_artifacts(
            epoch_dir,
            min_mtime_ns=epoch_start_ns - _EPOCH_MTIME_TOLERANCE_NS,
        )
        metrics = json.loads((epoch_dir / "training_metrics.json").read_text(encoding="utf-8"))
        assert_no_dropped_samples(f"{stdout_text}\n{stderr_text}", metrics=metrics)

        raw_eval = active_val_evaluator(
            epoch=epoch,
            checkpoint_dir=epoch_dir,
            val_records=val_source_records,
            val_kev_path=val_kev_path,
            kev_dir=kev_dir,
            python_executable=python_executable,
            env=dict(offline_env),
            max_state=epoch_cfg.max_state,
            device=epoch_cfg.device,
            allowed_scratch_root=allowed_scratch_root,
            subprocess_runner=subprocess_runner,
            popen_factory=popen_factory,
            lsof_auditor=lsof_auditor,
            which_fn=which_fn,
        )
        val_preds = _normalize_val_eval_result(raw_eval, expected_count=len(val_source_records))
        val_preds_by_epoch[epoch] = val_preds
        epoch_dirs_by_epoch[epoch] = epoch_dir

        epoch_evaluations.append(
            {
                "epoch": epoch,
                "checkpoint": safe_epoch_dir,
                "split": "val",
                "val_records": val_preds,
            }
        )
        early_stop_result = select_best_checkpoint_early_stopping(
            epoch_evaluations,
            patience=patience,
            min_delta=min_delta,
        )
        epoch_nll = early_stop_result["history"][-1]["val_loss"]
        epoch_history.append(
            {
                "epoch": epoch,
                "checkpoint_dir": safe_epoch_dir,
                "init_from": prev_epoch_safe_dir if prev_epoch_safe_dir is not None else epoch_cfg.init_from,
                "val_nll": epoch_nll,
                "artifacts": artifact_sizes,
                "training_metrics": metrics,
            }
        )
        prev_epoch_dir = epoch_dir
        prev_epoch_safe_dir = safe_epoch_dir

        if early_stop_result["stopped_early"]:
            break

    if early_stop_result is None or early_stop_result["best_epoch"] is None:
        raise CheckpointArtifactError("No valid epoch checkpoint was produced.")

    best_epoch = int(early_stop_result["best_epoch"])
    best_checkpoint_dir = epoch_dirs_by_epoch[best_epoch]
    safe_best_checkpoint_dir = to_safe_relative_path(
        best_checkpoint_dir,
        allowed_scratch_root=allowed_scratch_root,
    )
    safe_out_dir = to_safe_relative_path(
        out_dir,
        allowed_scratch_root=allowed_scratch_root,
    )
    safe_train_jsonl = to_safe_relative_path(
        base_config.data_path,
        allowed_scratch_root=allowed_scratch_root,
    )
    safe_val_jsonl = to_safe_relative_path(
        val_kev_path,
        allowed_scratch_root=allowed_scratch_root,
    )
    safe_work_dir = to_safe_relative_path(
        Path(val_kev_path).parent,
        allowed_scratch_root=allowed_scratch_root,
    )

    best_artifacts = verify_checkpoint_artifacts(best_checkpoint_dir)
    _sanitize_and_scan_checkpoint_text_artifacts(
        best_checkpoint_dir,
        allowed_scratch_root=allowed_scratch_root,
        base_cwd=kev_dir,
    )
    _promote_checkpoint_files(best_checkpoint_dir, out_dir)
    _scan_all_checkpoint_artifacts(
        out_dir,
        allowed_scratch_root=allowed_scratch_root,
    )

    best_val_preds = val_preds_by_epoch[best_epoch]
    cal = calibrate_val_predictions(best_val_preds)

    cal_path = assert_scratch_output_path(
        out_dir / "lora_calibration.json",
        allowed_scratch_root=allowed_scratch_root,
    )
    safe_cal_path = to_safe_relative_path(
        cal_path,
        allowed_scratch_root=allowed_scratch_root,
    )
    calibration_report = {
        "best_epoch": best_epoch,
        "best_checkpoint_dir": safe_best_checkpoint_dir,
        "early_stopped": bool(early_stop_result["stopped_early"]),
        "stop_epoch": early_stop_result["stop_epoch"],
        "patience": patience,
        "temperature": cal["temperature"],
        "val_nll_before": cal["nll_before"],
        "val_nll_after": cal["nll_after"],
        "sample_count": cal["sample_count"],
        "fitted_split": cal["fitted_split"],
        "history": early_stop_result["history"],
    }
    _write_scanned_json(cal_path, calibration_report, display_path=safe_cal_path)

    summary_path = assert_scratch_output_path(
        out_dir / "lora_train_summary.json",
        allowed_scratch_root=allowed_scratch_root,
    )
    safe_summary_path = to_safe_relative_path(
        summary_path,
        allowed_scratch_root=allowed_scratch_root,
    )

    best_entry = next(item for item in epoch_history if item["epoch"] == best_epoch)
    result = {
        "best_epoch": best_epoch,
        "best_checkpoint_dir": safe_best_checkpoint_dir,
        "promoted_out_dir": safe_out_dir,
        "work_dir": safe_work_dir,
        "train_jsonl": safe_train_jsonl,
        "val_jsonl": safe_val_jsonl,
        "early_stopped": bool(early_stop_result["stopped_early"]),
        "stop_epoch": early_stop_result["stop_epoch"],
        "epochs_completed": len(epoch_history),
        "temperature": cal["temperature"],
        "val_nll_before": cal["nll_before"],
        "val_nll_after": cal["nll_after"],
        "sample_count": cal["sample_count"],
        "fitted_split": cal["fitted_split"],
        "calibration_path": safe_cal_path,
        "summary_path": safe_summary_path,
        "best_artifacts": best_artifacts,
        "metrics": best_entry["training_metrics"],
        "epoch_history": epoch_history,
        "golden_touched": False,
    }
    _write_scanned_json(summary_path, result, display_path=safe_summary_path)
    _scan_all_checkpoint_artifacts(
        out_dir,
        allowed_scratch_root=allowed_scratch_root,
    )
    return result
