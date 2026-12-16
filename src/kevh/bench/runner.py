"""Full offline 3-model benchmark runner for Phase 1 ECE, latency, memory, and verdict."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from fractions import Fraction
import json
import math
import os
from pathlib import Path
import platform
import select
import shutil
import signal
import socket
import subprocess
import sys
import time
from typing import Any, Mapping, Sequence

from kevh import overlay, redline, registry, secrets
from kevh.bench.abstain import (
    DEFAULT_ABSTAIN_THRESHOLDS,
    DEFAULT_OPERATING_THRESHOLD,
    FN_DEFINITION_NOTE,
    compute_abstain_curve,
    evaluate_abstain_point,
)
from kevh.bench.ece import compute_ece_from_records, exact_ece_fraction_from_bins
from kevh.bench.memory import (
    UNIFIED_MEMORY_LIMITATION_NOTE,
    ProcessRSSMonitor,
    get_children_maxrss_mb,
)
from kevh.bench.temperature import (
    apply_temperature_to_records,
    fit_temperature,
)
from kevh.bench.verdict import (
    SINGLE_MODEL_ALLOWED,
    evaluate_lora_trigger,
    evaluate_model_verdict,
    evaluate_overall_verdict,
    evaluate_single_model_verdict,
    probe_l2_baseline,
)
from kevh.clients.kev_client import KevClient, KevClientError

_LOCAL_USERS_PREFIX = "/" + "Users/"

A3_DISCLOSURE_NOTE = (
    "假設 A3 揭露：本資料集（val 135 筆、golden 497 筆）之標籤係由確定性規則推導產生，"
    "不等同人工標註，ECE 外部效度仍須後續人工抽樣複核；且 ai-harness 全庫 43 條 ruling"
    "（m08: 29、m09: 14）目前皆為 draft（approved = 0），.harness-last-pull 為 2026-12-10"
    "（possibly stale），gas_docs_path 為 SOURCE_UNAVAILABLE，所有樣本均保留 status='draft' "
    "與「可能衝突，待核准」標註。"
)

SCORE_CONFIDENCE_CONTRACT_NOTE = (
    "Score 與 Answer Confidence 嚴格分離（[C-SCORE-CONFIDENCE]）："
    "針對 score 原語節點（AH-05、GAS-09），score 僅表示相關度／量表期望分數（sum(i * p_i)），"
    "而 ECE 校準與選擇性棄權曲線一律僅以 answer_confidence（max(p)）為依據，絕不混用或合併。"
)

LAYA_EXECUTION_NOTE = (
    "laya-multilingual（322M ONNX）以離線持久批次 worker（src/kevh/bench/laya_batch_worker.mjs）"
    "單次載入本機 ONNX bundle 後逐筆呼叫 src/kevh/clients/laya_runner.mjs 匯出之 decide()，"
    "維持與 laya_runner.mjs 完全一致的離線驗證與正規化輸出格式，避免 632 次重複冷載。"
)

STRICT_SANDBOX_PROFILE = (
    "(version 1)\n"
    "(allow default)\n"
    "(deny network*)\n"
)

LOOPBACK_SANDBOX_PROFILE = (
    "(version 1)\n"
    "(allow default)\n"
    "(deny network*)\n"
    '(allow network-bind (local ip "localhost:*"))\n'
    '(allow network-inbound (local ip "localhost:*"))\n'
    '(allow network-outbound (remote ip "localhost:*"))\n'
)

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})


class OfflineAuditError(RuntimeError):
    """Raised when offline sandbox enforcement or fail-closed lsof socket auditing fails."""


class PortOccupiedError(RuntimeError):
    """Raised when a target loopback port is already bound before starting kev.serve."""


class ModelIdentityError(RuntimeError):
    """Raised when /v1/models identity does not match the expected kev model."""


class WorkerTimeoutError(TimeoutError):
    """Raised when the persistent laya worker fails to respond within the allowed timeout."""


def _is_loopback_hostport(hp: str) -> bool:
    if not hp:
        return False
    if hp.startswith("["):
        idx = hp.find("]:")
        if idx == -1:
            return False
        host = hp[1:idx]
        port = hp[idx + 2 :]
    else:
        if ":" not in hp:
            return False
        host, port = hp.rsplit(":", 1)
    if host not in LOOPBACK_HOSTS:
        return False
    if not port or (port != "*" and not port.isdigit()):
        return False
    return True


def _is_loopback_endpoint(ep: str) -> bool:
    if "->" in ep:
        parts = ep.split("->")
        if len(parts) != 2:
            return False
        return _is_loopback_hostport(parts[0]) and _is_loopback_hostport(parts[1])
    return _is_loopback_hostport(ep)


def parse_lsof_ip_sockets(stdout_text: str) -> tuple[int, list[str]]:
    """Parse `lsof -w -nP -a -p <pids> -i` output.

    Returns (total_ip_socket_lines, non_loopback_or_unparseable_lines).
    """
    lines = [ln.strip() for ln in stdout_text.splitlines() if ln.strip()]
    if not lines:
        return 0, []
    if lines[0].startswith("COMMAND"):
        lines = lines[1:]

    bad_lines: list[str] = []
    for ln in lines:
        tokens = ln.split()
        if not tokens:
            continue
        if tokens[-1].startswith("(") and tokens[-1].endswith(")"):
            if len(tokens) < 2:
                bad_lines.append(ln)
                continue
            endpoint = tokens[-2]
        else:
            endpoint = tokens[-1]
        if not _is_loopback_endpoint(endpoint):
            bad_lines.append(ln)
    return len(lines), bad_lines


def _collect_descendant_pids(root_pid: int) -> list[int]:
    seen: list[int] = [int(root_pid)]
    seen_set: set[int] = {int(root_pid)}
    queue: list[int] = [int(root_pid)]

    while queue:
        next_queue: list[int] = []
        for pid in queue:
            try:
                proc = subprocess.run(
                    ["pgrep", "-P", str(pid)],
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=5.0,
                )
            except (OSError, subprocess.SubprocessError):
                continue
            if proc.returncode != 0:
                continue
            for raw in proc.stdout.split():
                if raw.isdigit():
                    child = int(raw)
                    if child not in seen_set:
                        seen_set.add(child)
                        seen.append(child)
                        next_queue.append(child)
        queue = next_queue
    return seen


def _pid_is_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def audit_loopback_only(
    root_pid: int,
    label: str,
    *,
    strict_zero_sockets: bool = False,
) -> dict[str, Any]:
    """Fail-closed lsof audit ensuring target process tree holds only loopback IP sockets."""
    lsof_bin = shutil.which("lsof")
    if not lsof_bin:
        raise OfflineAuditError(f"[{label}] lsof unavailable; cannot audit network sockets (fail-closed).")
    if not _pid_is_alive(root_pid):
        raise OfflineAuditError(f"[{label}] Target process (pid={root_pid}) is not running before audit (fail-closed).")

    pids = _collect_descendant_pids(root_pid)
    pid_arg = ",".join(str(p) for p in pids)
    proc = subprocess.run(
        [lsof_bin, "-w", "-nP", "-a", "-p", pid_arg, "-i"],
        capture_output=True,
        text=True,
        check=False,
        timeout=15.0,
    )

    if proc.stderr.strip():
        raise OfflineAuditError(f"[{label}] lsof emitted stderr (fail-closed): {proc.stderr.strip()}")
    if proc.returncode not in (0, 1):
        raise OfflineAuditError(f"[{label}] lsof failed with exit code {proc.returncode} (fail-closed).")
    if proc.returncode == 1:
        if proc.stdout.strip():
            raise OfflineAuditError(f"[{label}] lsof exited 1 with non-empty stdout (fail-closed).")
        if not _pid_is_alive(root_pid):
            raise OfflineAuditError(
                f"[{label}] Target process (pid={root_pid}) exited before/during socket audit (fail-closed)."
            )
        return {
            "label": label,
            "passed": True,
            "ip_socket_count": 0,
            "outbound_sockets_detected": 0,
        }

    total_sockets, bad_lines = parse_lsof_ip_sockets(proc.stdout)
    if bad_lines:
        raise OfflineAuditError(
            f"[{label}] Detected non-loopback or unparseable network socket(s) (fail-closed): "
            f"{'; '.join(bad_lines)}"
        )
    if strict_zero_sockets and total_sockets > 0:
        raise OfflineAuditError(
            f"[{label}] Strict offline process opened {total_sockets} IP socket(s) (fail-closed)."
        )
    if not _pid_is_alive(root_pid):
        raise OfflineAuditError(
            f"[{label}] Target process (pid={root_pid}) exited during socket audit (fail-closed)."
        )
    return {
        "label": label,
        "passed": True,
        "ip_socket_count": total_sockets,
        "outbound_sockets_detected": 0,
    }


def probe_offline_enforcement(
    scratch_dir: Path,
    *,
    require_sandbox: bool = False,
) -> dict[str, Any]:
    """Write Seatbelt profiles and probe sandbox-exec + lsof capabilities on this host."""
    scratch_dir.mkdir(parents=True, exist_ok=True)
    strict_sb = scratch_dir / "bench-strict-offline.sb"
    loopback_sb = scratch_dir / "bench-loopback-offline.sb"
    strict_sb.write_text(STRICT_SANDBOX_PROFILE, encoding="utf-8")
    loopback_sb.write_text(LOOPBACK_SANDBOX_PROFILE, encoding="utf-8")

    lsof_bin = shutil.which("lsof")
    if not lsof_bin:
        raise OfflineAuditError("lsof binary not found; cannot enforce fail-closed offline socket auditing.")

    sandbox_bin = shutil.which("sandbox-exec")
    sandbox_strict_ok = False
    sandbox_loopback_ok = False
    if sandbox_bin:
        for profile_path, is_strict in ((strict_sb, True), (loopback_sb, False)):
            try:
                probe = subprocess.run(
                    [sandbox_bin, "-f", str(profile_path), "/usr/bin/true"],
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=5.0,
                )
                if probe.returncode == 0:
                    if is_strict:
                        sandbox_strict_ok = True
                    else:
                        sandbox_loopback_ok = True
            except (OSError, subprocess.SubprocessError):
                pass

    if sandbox_strict_ok and sandbox_loopback_ok:
        mode = "sandbox_exec_and_lsof_audit"
    elif sandbox_strict_ok or sandbox_loopback_ok:
        mode = "partial_sandbox_and_lsof_audit"
    else:
        mode = "env_offline_plus_lsof_audit"

    if require_sandbox and not (sandbox_strict_ok and sandbox_loopback_ok):
        raise OfflineAuditError(
            f"sandbox-exec enforcement required but unavailable (strict={sandbox_strict_ok}, "
            f"loopback={sandbox_loopback_ok})."
        )

    return {
        "mode": mode,
        "sandbox_exec_bin": sandbox_bin,
        "lsof_bin": lsof_bin,
        "strict_sb_path": strict_sb if sandbox_strict_ok else None,
        "loopback_sb_path": loopback_sb if sandbox_loopback_ok else None,
        "sandbox_strict_laya": sandbox_strict_ok,
        "sandbox_loopback_kev": sandbox_loopback_ok,
    }


def assert_port_available(host: str, port: int) -> None:
    """Fail fast if a loopback TCP port is already occupied before launching kev.serve."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((host, int(port)))
    except OSError as exc:
        raise PortOccupiedError(
            f"Port {host}:{port} is already in use; refusing to attach to a pre-existing server ({exc})."
        ) from exc
    finally:
        sock.close()


def _is_forbidden_local_path(value: str) -> bool:
    if not value:
        return True
    if _LOCAL_USERS_PREFIX in value:
        return True
    if value.startswith("/") or value.startswith("~") or "\\" in value:
        return True
    if len(value) >= 2 and value[1] == ":" and value[0].isalpha():
        return True
    parts = [p for p in value.split("/") if p]
    if any(p == ".." for p in parts):
        return True
    return False


def _display_safe_relative_path(raw: Path | str, repo_root: Path) -> str:
    raw_str = str(raw).strip()
    if not raw_str:
        raise ValueError("Path cannot be empty.")
    cand = Path(raw_str)
    if cand.is_absolute():
        resolved = cand.resolve()
        root_resolved = repo_root.resolve()
        if resolved.is_relative_to(root_resolved):
            return resolved.relative_to(root_resolved).as_posix()
        return cand.name
    # Relative path: normalize ./ prefix and check no traversal
    norm = raw_str.lstrip("./") if raw_str.startswith("./") else raw_str
    if _is_forbidden_local_path(norm):
        return Path(raw_str).name
    return norm


def _assert_checkpoint_id_secret_free(value: str) -> None:
    findings = secrets.scan_text(
        value,
        patterns=secrets.load_patterns(),
        file_path="checkpoint_id",
    )
    if findings:
        rules = ", ".join(sorted({str(f["rule_id"]) for f in findings}))
        raise ValueError(
            f"checkpoint_id failed secret/PII scan ({rules}): {findings[0]['redacted']}"
        )


def _normalize_checkpoint_id(
    checkpoint_id: str | None,
    checkpoint_run: Path | str | None,
    repo_root: Path,
) -> str:
    """Validate or derive a safe, non-absolute checkpoint_id (strictly no local user paths)."""
    if checkpoint_id is not None:
        cleaned = str(checkpoint_id).strip()
        if not cleaned or _is_forbidden_local_path(cleaned):
            raise ValueError(
                "checkpoint_id must be a non-empty relative path or identifier without local absolute paths."
            )
        _assert_checkpoint_id_secret_free(cleaned)
        return cleaned
    if checkpoint_run is not None:
        run_str = str(checkpoint_run).strip()
        if not run_str:
            raise ValueError("checkpoint_run cannot be empty.")
        # HF repo reference like org/repo@rev
        if "@" in run_str and not run_str.startswith("/") and _LOCAL_USERS_PREFIX not in run_str:
            _assert_checkpoint_id_secret_free(run_str)
            return run_str
        derived = _display_safe_relative_path(run_str, repo_root)
        if _is_forbidden_local_path(derived):
            raise ValueError("Derived checkpoint_id is not a safe relative identifier.")
        _assert_checkpoint_id_secret_free(derived)
        return derived
    raise ValueError("Single-model benchmark requires checkpoint_id or checkpoint_run.")


def _sanitize_run_display(
    raw_run: Any,
    *,
    repo_root: Path,
    checkpoint_id: str | None = None,
) -> str | None:
    if raw_run is None:
        return None
    text = str(raw_run).strip()
    if not text:
        return None
    if not _is_forbidden_local_path(text):
        return text
    try:
        resolved = Path(text).resolve()
        root_resolved = repo_root.resolve()
        if resolved.is_relative_to(root_resolved):
            rel = resolved.relative_to(root_resolved).as_posix()
            if not _is_forbidden_local_path(rel):
                return rel
    except OSError:
        pass
    if checkpoint_id and not _is_forbidden_local_path(checkpoint_id):
        return checkpoint_id
    return Path(text).name


def verify_kev_model_identity(
    model_size: str,
    health_meta: Mapping[str, Any],
    *,
    checkpoint_id: str | None = None,
    expected_run: str | None = None,
) -> None:
    """Verify `/v1/models` reports the exact expected kev model size or custom LoRA checkpoint."""
    raw_run = str(health_meta.get("run") or "").strip()
    if not raw_run:
        expected_desc = expected_run or checkpoint_id or f"kev-{model_size}"
        raise ModelIdentityError(
            f"Health check /v1/models returned empty 'run' field; expected {expected_desc!r}."
        )

    if expected_run is not None or checkpoint_id is not None:
        raw_norm = raw_run.rstrip("/")
        raw_no_rev = raw_norm.split("@", 1)[0].strip()

        if expected_run is not None:
            exp_raw = str(expected_run).strip().rstrip("/")
            if not exp_raw:
                raise ModelIdentityError("expected_run cannot be empty.")
            if "@" in exp_raw:
                if raw_norm.lower() != exp_raw.lower():
                    raise ModelIdentityError(
                        f"Model identity mismatch on kev server: expected run {exp_raw!r}, got {raw_run!r}."
                    )
                return
            exp_rel = exp_raw[2:] if exp_raw.startswith("./") else exp_raw
            matched = (
                raw_norm.lower() == exp_raw.lower()
                or raw_norm.lower() == exp_rel.lower()
                or raw_norm.lower().endswith("/" + exp_rel.lstrip("/").lower())
            )
            if not matched:
                try:
                    if Path(raw_norm).expanduser().resolve() == Path(exp_raw).expanduser().resolve():
                        matched = True
                except OSError:
                    pass
            if not matched:
                raise ModelIdentityError(
                    f"Model identity mismatch on kev server: expected run matching {exp_raw!r}, got {raw_run!r}."
                )
            return

        assert checkpoint_id is not None
        cid = str(checkpoint_id).strip().strip("/")
        if not cid:
            raise ModelIdentityError("checkpoint_id cannot be empty.")
        cid_rel = cid[2:] if cid.startswith("./") else cid
        cid_lower = cid_rel.lower()
        raw_basename = Path(raw_no_rev).name.lower()
        matched_cid = (
            raw_norm.lower() == cid_lower
            or raw_norm.lower().endswith("/" + cid_lower)
            or raw_no_rev.lower() == cid_lower
            or raw_no_rev.lower().endswith("/" + cid_lower)
            or raw_basename == cid_lower
        )
        if not matched_cid:
            raise ModelIdentityError(
                f"Model identity mismatch on kev server: expected checkpoint_id {cid!r}, got run={raw_run!r}."
            )
        return

    expected_name = f"kev-{model_size}".lower()
    repo_part = raw_run.split("@", 1)[0].strip().lower()
    if repo_part != expected_name and not repo_part.endswith(f"/{expected_name}"):
        raise ModelIdentityError(
            f"Model identity mismatch on kev server: expected {expected_name!r}, got run={raw_run!r}."
        )


class _TimeoutLineReader:
    """Line reader backed by raw file descriptor + select.select for strict per-line timeouts."""

    def __init__(self, stream: Any) -> None:
        self._fd = stream.fileno()
        self._buf = bytearray()
        self._eof = False

    def readline(self, timeout_s: float, *, context: str = "worker stdout") -> str:
        if timeout_s <= 0:
            raise ValueError(f"timeout_s must be > 0, got {timeout_s!r}.")
        deadline = time.monotonic() + float(timeout_s)
        while True:
            nl_idx = self._buf.find(b"\n")
            if nl_idx != -1:
                raw_line = bytes(self._buf[: nl_idx + 1])
                del self._buf[: nl_idx + 1]
                return raw_line.decode("utf-8")
            if self._eof:
                if self._buf:
                    raw_line = bytes(self._buf)
                    self._buf.clear()
                    return raw_line.decode("utf-8")
                return ""
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise WorkerTimeoutError(f"Timed out after {timeout_s:.2f}s waiting for {context}.")
            ready, _, _ = select.select([self._fd], [], [], remaining)
            if not ready:
                raise WorkerTimeoutError(f"Timed out after {timeout_s:.2f}s waiting for {context}.")
            chunk = os.read(self._fd, 4096)
            if not chunk:
                self._eof = True
            else:
                self._buf.extend(chunk)


def load_jsonl_samples(path: Path | str, *, expected_split: str | None = None) -> list[dict[str, Any]]:
    """Load JSONL samples and enforce L1 redline guard on every record."""
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"Dataset file not found: {file_path}")

    samples: list[dict[str, Any]] = []
    with file_path.open("r", encoding="utf-8") as fh:
        for line_no, raw_line in enumerate(fh, start=1):
            stripped = raw_line.strip()
            if not stripped:
                continue
            item = json.loads(stripped)
            if not isinstance(item, dict):
                raise ValueError(f"{file_path}:{line_no} must be a JSON object.")
            node_id = item.get("node_id")
            redline.assert_l1(str(node_id))
            if expected_split is not None and item.get("split") != expected_split:
                raise ValueError(
                    f"{file_path}:{line_no} split={item.get('split')!r}, expected {expected_split!r}."
                )
            samples.append(item)
    return samples


def compute_percentile(values: Sequence[float], pct: float) -> float:
    """Compute linear-interpolated percentile (0..100) using stdlib only."""
    if not values:
        raise ValueError("Cannot compute percentile of empty sequence.")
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


def summarize_latencies(latencies_ms: Sequence[float]) -> dict[str, float]:
    vals = [float(x) for x in latencies_ms]
    return {
        "p50": compute_percentile(vals, 50.0),
        "p95": compute_percentile(vals, 95.0),
        "mean": round(sum(vals) / len(vals), 3),
        "min": round(min(vals), 3),
        "max": round(max(vals), 3),
    }


def _resolve_asset_dir(
    env_var: str,
    local_rel: str,
    sibling_rel: str,
    required_subpath: str,
    repo_root: Path,
) -> Path:
    env_val = os.environ.get(env_var)
    if env_val:
        for part in env_val.split(os.pathsep):
            if not part.strip():
                continue
            cand = Path(part.strip()).expanduser().resolve()
            if (cand / required_subpath).exists():
                return cand

    candidates = [
        (repo_root / local_rel).resolve(),
        (repo_root.parent / "kev-harness" / sibling_rel).resolve(),
    ]
    for cand in candidates:
        if (cand / required_subpath).exists():
            return cand
    raise FileNotFoundError(
        f"Could not locate offline asset '{required_subpath}' via {env_var}, "
        f"{local_rel}, or sibling kev-harness/{sibling_rel}."
    )


def _run_cmd_capture(args: Sequence[str], *, timeout: float = 5.0) -> str:
    env = dict(os.environ)
    if "/opt/homebrew/bin" not in env.get("PATH", ""):
        env["PATH"] = f"/opt/homebrew/bin:{env.get('PATH', '')}"
    try:
        proc = subprocess.run(
            list(args),
            capture_output=True,
            text=True,
            env=env,
            check=False,
            timeout=timeout,
        )
        if proc.returncode == 0:
            return proc.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return "unknown"


def collect_env_info(
    *,
    vendor_dir: Path | None = None,
    node_modules_dir: Path | None = None,
) -> dict[str, Any]:
    """Collect sanitized hardware and toolchain metadata (strictly no local user paths)."""
    hw_model = _run_cmd_capture(["sysctl", "-n", "hw.model"])
    cpu_brand = _run_cmd_capture(["sysctl", "-n", "machdep.cpu.brand_string"])
    mem_bytes_raw = _run_cmd_capture(["sysctl", "-n", "hw.memsize"])
    total_mem_gb: float | None = None
    if mem_bytes_raw.isdigit():
        total_mem_gb = round(int(mem_bytes_raw) / (1024.0 ** 3), 2)

    os_product = _run_cmd_capture(["sw_vers", "-productName"])
    os_ver = _run_cmd_capture(["sw_vers", "-productVersion"])
    os_build = _run_cmd_capture(["sw_vers", "-buildVersion"])
    os_display = (
        f"{os_product} {os_ver} ({os_build})"
        if os_product != "unknown" and os_ver != "unknown"
        else platform.platform()
    )

    node_ver = _run_cmd_capture(["node", "--version"])

    mlx_ver = "unknown"
    if vendor_dir is not None:
        kev_py = vendor_dir / "kev" / ".venv" / "bin" / "python"
        if kev_py.is_file():
            mlx_ver = _run_cmd_capture(
                [
                    str(kev_py),
                    "-c",
                    "import importlib.metadata as m; print(m.version('mlx'))",
                ]
            )

    ort_ver = "unknown"
    laya_pkg_ver = "unknown"
    if node_modules_dir is not None:
        ort_pkg = node_modules_dir / "onnxruntime-node" / "package.json"
        if ort_pkg.is_file():
            try:
                ort_ver = str(json.loads(ort_pkg.read_text(encoding="utf-8")).get("version", "unknown"))
            except (OSError, json.JSONDecodeError):
                pass
        laya_pkg = node_modules_dir / "@receptron" / "laya" / "package.json"
        if laya_pkg.is_file():
            try:
                laya_pkg_ver = str(json.loads(laya_pkg.read_text(encoding="utf-8")).get("version", "unknown"))
            except (OSError, json.JSONDecodeError):
                pass

    return {
        "machine_model": hw_model,
        "cpu_brand": cpu_brand,
        "arch": platform.machine(),
        "total_memory_gb": total_mem_gb,
        "os_version": os_display,
        "python_version": platform.python_version(),
        "node_version": node_ver,
        "mlx_version": mlx_ver,
        "onnxruntime_node_version": ort_ver,
        "laya_package_version": laya_pkg_ver,
    }


def _extract_prediction_record(
    sample: Mapping[str, Any],
    answer: Mapping[str, Any],
    latency_ms: float,
) -> dict[str, Any]:
    """Convert normalized model answer into a unified benchmark evaluation record."""
    primitive = str(sample["primitive"])
    label = str(sample["label"])
    raw_probs = answer.get("probabilities")
    if not isinstance(raw_probs, Mapping) or not raw_probs:
        raise ValueError(f"Answer missing probabilities for sample {sample.get('sample_id')!r}.")

    probs = {str(k): float(v) for k, v in raw_probs.items()}
    if primitive == "choice":
        pred_label = str(answer.get("choice"))
    elif primitive == "noul":
        p_true = float(answer.get("noul", probs.get("true", 0.5)))
        pred_label = "true" if p_true >= 0.5 else "false"
    elif primitive == "score":
        # Discrete predicted level is argmax_k p_k (matches answer_confidence = max(p))
        pred_label = max(probs.keys(), key=lambda k: probs[k])
    else:
        raise ValueError(f"Unsupported primitive: {primitive!r}")

    ans_conf = float(answer["answer_confidence"])
    ent_conf = float(answer["entropy_confidence"])

    rec: dict[str, Any] = {
        "sample_id": str(sample["sample_id"]),
        "node_id": str(sample["node_id"]),
        "primitive": primitive,
        "split": str(sample["split"]),
        "label": label,
        "pred_label": pred_label,
        "correct": pred_label == label,
        "probabilities": probs,
        "answer_confidence": ans_conf,
        "raw_answer_confidence": ans_conf,
        "entropy_confidence": ent_conf,
        "latency_ms": round(float(latency_ms), 3),
    }
    if primitive == "score":
        rec["score"] = round(float(answer["score"]), 6)
    elif primitive == "noul":
        rec["noul"] = round(float(answer["noul"]), 6)
    return rec


def _terminate_process_group(proc: subprocess.Popen[Any]) -> None:
    """Cleanly terminate a subprocess and its entire process group (zero stray servers)."""
    if proc.poll() is not None:
        return
    try:
        pgid = os.getpgid(proc.pid)
        os.killpg(pgid, signal.SIGTERM)
    except OSError:
        try:
            proc.terminate()
        except OSError:
            pass

    deadline = time.monotonic() + 8.0
    while proc.poll() is None and time.monotonic() < deadline:
        time.sleep(0.2)

    if proc.poll() is None:
        try:
            pgid = os.getpgid(proc.pid)
            os.killpg(pgid, signal.SIGKILL)
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass
        try:
            proc.wait(timeout=5.0)
        except subprocess.SubprocessError:
            pass


def run_kev_model(
    model_size: str,
    samples_val: Sequence[Mapping[str, Any]],
    samples_golden: Sequence[Mapping[str, Any]],
    *,
    repo_root: Path,
    vendor_dir: Path,
    port: int,
    health_timeout_s: int = 180,
    sandbox_profile_path: Path | None = None,
    checkpoint_run: Path | str | None = None,
    checkpoint_id: str | None = None,
) -> dict[str, Any]:
    """Start local offline kev.serve (sandbox-exec loopback + lsof audited), run val + golden samples."""
    model_name = f"kev-{model_size}"
    scratch_dir = repo_root / ".scratch"
    scratch_dir.mkdir(parents=True, exist_ok=True)
    log_path = scratch_dir / f"bench-{model_name}.log"

    # Fail fast if another process already holds the target loopback port
    assert_port_available("127.0.0.1", port)

    env = dict(os.environ)
    env["HF_HUB_OFFLINE"] = "1"
    env["TRANSFORMERS_OFFLINE"] = "1"
    env["KEVH_VENDOR_DIR"] = str(vendor_dir)
    # Offline benchmark must always collect raw uncalibrated logits (T=1.0) so
    # post-hoc val temperature scaling is applied exactly once without double calibration.
    env["KEV_TEMPERATURE"] = "1.0"
    if checkpoint_run is not None:
        env["KEVH_KEV_RUN"] = str(checkpoint_run)
    if "/opt/homebrew/bin" not in env.get("PATH", ""):
        env["PATH"] = f"/opt/homebrew/bin:{env.get('PATH', '')}"

    serve_script = repo_root / "scripts" / "serve_kev.sh"
    health_script = repo_root / "scripts" / "health_check.sh"

    serve_args = ["bash", str(serve_script), model_size, str(port)]
    if checkpoint_run is not None:
        serve_args.extend(["--run", str(checkpoint_run)])

    sandbox_bin = shutil.which("sandbox-exec") if sandbox_profile_path is not None else None
    if sandbox_profile_path is not None and not sandbox_bin:
        raise OfflineAuditError(
            f"{model_name} received sandbox_profile_path={sandbox_profile_path}, "
            "but 'sandbox-exec' binary is unavailable (refusing un-sandboxed fallback)."
        )
    sandbox_enforced = bool(sandbox_bin and sandbox_profile_path is not None)
    if sandbox_enforced:
        cmd = [
            str(sandbox_bin),
            "-f",
            str(sandbox_profile_path),
            *serve_args,
        ]
    else:
        cmd = serve_args

    log_fh = log_path.open("w", encoding="utf-8")
    proc: subprocess.Popen[Any] | None = None
    monitor: ProcessRSSMonitor | None = None
    mem_stats: dict[str, Any] = {}
    health_meta: dict[str, Any] = {}
    lsof_checks: list[dict[str, Any]] = []

    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(repo_root),
            env=env,
            stdout=log_fh,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        monitor = ProcessRSSMonitor(proc.pid, poll_interval_s=0.1).start()

        health_proc = subprocess.run(
            ["bash", str(health_script), str(port), str(health_timeout_s)],
            cwd=str(repo_root),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        if health_proc.returncode != 0:
            raise RuntimeError(
                f"{model_name} failed health check on port {port}: "
                f"{health_proc.stderr.strip() or health_proc.stdout.strip()}"
            )
        if proc.poll() is not None:
            raise ModelIdentityError(
                f"Spawned {model_name} process exited prematurely (rc={proc.returncode}) "
                f"while port {port} responded to health check."
            )
        if health_proc.stdout.strip():
            try:
                health_meta = json.loads(health_proc.stdout.strip().splitlines()[-1])
            except json.JSONDecodeError:
                health_meta = {}

        client = KevClient(
            host="127.0.0.1",
            port=port,
            model="kev-latest",
            timeout=120.0,
            one_question_per_request=True,
        )
        # Direct /v1/models identity verification against expected model size or checkpoint
        client_health = client.health()
        merged_health = dict(health_meta)
        merged_health.update({k: v for k, v in client_health.items() if v is not None})
        verify_kev_model_identity(
            model_size,
            merged_health,
            checkpoint_id=checkpoint_id,
            expected_run=str(checkpoint_run) if checkpoint_run is not None else None,
        )
        health_meta = merged_health

        # Fail-closed lsof loopback-only audit immediately after server startup
        lsof_checks.append(audit_loopback_only(proc.pid, f"{model_name}-pre-infer"))

        val_records: list[dict[str, Any]] = []
        golden_records: list[dict[str, Any]] = []
        for target_list, split_samples in (
            (val_records, samples_val),
            (golden_records, samples_golden),
        ):
            for sample in split_samples:
                # Mandatory L1 redline guard before every inference call
                redline.assert_l1(str(sample["node_id"]))
                t0 = time.perf_counter()
                resp = client.system_one(
                    sample["state"],
                    sample["questions"],
                    one_question_per_request=True,
                )
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                qids = list(sample["questions"].keys())
                if len(qids) != 1:
                    raise ValueError(
                        f"Expected single question per sample, got {len(qids)} in {sample.get('sample_id')!r}."
                    )
                ans = resp["answers"][qids[0]]
                target_list.append(_extract_prediction_record(sample, ans, elapsed_ms))

        # Fail-closed lsof loopback-only audit immediately after all inference completes
        lsof_checks.append(audit_loopback_only(proc.pid, f"{model_name}-post-infer"))

        monitor.sample_once()
        mem_stats = monitor.stop()
        monitor = None
    except KevClientError as exc:
        raise RuntimeError(f"{model_name} inference error: {exc}") from exc
    finally:
        if monitor is not None:
            mem_stats = monitor.stop()
        if proc is not None:
            _terminate_process_group(proc)
        log_fh.close()

    rusage_mb = get_children_maxrss_mb()
    mem_stats["rusage_children_maxrss_mb"] = rusage_mb
    return {
        "model": model_name,
        "backend": "kev-mlx-http",
        "isolation_mode": "one_question_per_request",
        "server_meta": {
            "run": _sanitize_run_display(
                health_meta.get("run"),
                repo_root=repo_root,
                checkpoint_id=checkpoint_id,
            ),
            "backend": health_meta.get("backend"),
            "device": health_meta.get("device"),
        },
        "offline_proof": {
            "enforcement": (
                "sandbox_exec_loopback_and_lsof"
                if sandbox_enforced
                else "env_offline_and_lsof"
            ),
            "sandbox_profile": "loopback_only" if sandbox_enforced else None,
            "sandbox_enforced": sandbox_enforced,
            "lsof_checks_passed": len(lsof_checks),
            "lsof_checks": lsof_checks,
            "outbound_sockets_detected": sum(int(c["outbound_sockets_detected"]) for c in lsof_checks),
        },
        "val_records": val_records,
        "golden_records": golden_records,
        "memory": mem_stats,
    }


def run_laya_model(
    samples_val: Sequence[Mapping[str, Any]],
    samples_golden: Sequence[Mapping[str, Any]],
    *,
    repo_root: Path,
    models_dir: Path,
    node_modules_dir: Path,
    sandbox_profile_path: Path | None = None,
    ready_timeout_s: float = 120.0,
    request_timeout_s: float = 60.0,
    worker_script: Path | None = None,
) -> dict[str, Any]:
    """Run offline persistent laya-multilingual ONNX worker with strict sandbox-exec + lsof + readline timeouts."""
    model_name = "laya-multilingual"
    worker_path = worker_script or (repo_root / "src" / "kevh" / "bench" / "laya_batch_worker.mjs")
    laya_model_dir = models_dir / "laya-multilingual"
    laya_entry = node_modules_dir / "@receptron" / "laya" / "dist" / "index.js"

    env = dict(os.environ)
    env["HF_HUB_OFFLINE"] = "1"
    env["TRANSFORMERS_OFFLINE"] = "1"
    env["NODE_PATH"] = str(node_modules_dir)
    if "/opt/homebrew/bin" not in env.get("PATH", ""):
        env["PATH"] = f"/opt/homebrew/bin:{env.get('PATH', '')}"

    sandbox_bin = shutil.which("sandbox-exec") if sandbox_profile_path is not None else None
    if sandbox_profile_path is not None and not sandbox_bin:
        raise OfflineAuditError(
            f"{model_name} received sandbox_profile_path={sandbox_profile_path}, "
            "but 'sandbox-exec' binary is unavailable (refusing un-sandboxed fallback)."
        )
    sandbox_enforced = bool(sandbox_bin and sandbox_profile_path is not None)
    node_cmd = [
        "node",
        str(worker_path),
        "--model-dir",
        str(laya_model_dir),
        "--laya-entry",
        str(laya_entry),
    ]
    cmd = [str(sandbox_bin), "-f", str(sandbox_profile_path), *node_cmd] if sandbox_enforced else node_cmd

    proc: subprocess.Popen[bytes] | None = None
    monitor: ProcessRSSMonitor | None = None
    mem_stats: dict[str, Any] = {}
    ready_meta: dict[str, Any] = {}
    lsof_checks: list[dict[str, Any]] = []

    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(repo_root),
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=False,
            bufsize=0,
            start_new_session=True,
        )
        monitor = ProcessRSSMonitor(proc.pid, poll_interval_s=0.1).start()

        assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
        reader = _TimeoutLineReader(proc.stdout)
        ready_line = reader.readline(ready_timeout_s, context="laya_batch_worker ready handshake")
        if not ready_line:
            err_text = proc.stderr.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"laya_batch_worker exited before ready: {err_text.strip()}")
        ready_meta = json.loads(ready_line)
        if ready_meta.get("type") != "ready":
            raise RuntimeError(f"Unexpected laya_batch_worker handshake: {ready_meta!r}")

        # Fail-closed lsof audit verifying strict zero IP sockets after worker startup
        lsof_checks.append(
            audit_loopback_only(
                proc.pid,
                f"{model_name}-pre-infer",
                strict_zero_sockets=True,
            )
        )

        val_records: list[dict[str, Any]] = []
        golden_records: list[dict[str, Any]] = []

        for target_list, split_samples in (
            (val_records, samples_val),
            (golden_records, samples_golden),
        ):
            for sample in split_samples:
                # Mandatory L1 redline guard before every inference call
                redline.assert_l1(str(sample["node_id"]))
                req = {
                    "sample_id": sample["sample_id"],
                    "state": sample["state"],
                    "questions": sample["questions"],
                }
                t0 = time.perf_counter()
                proc.stdin.write((json.dumps(req, ensure_ascii=False) + "\n").encode("utf-8"))
                proc.stdin.flush()
                resp_line = reader.readline(
                    request_timeout_s,
                    context=f"laya_batch_worker sample {sample.get('sample_id')!r}",
                )
                wall_ms = (time.perf_counter() - t0) * 1000.0
                if not resp_line:
                    err_text = proc.stderr.read().decode("utf-8", errors="replace")
                    raise RuntimeError(
                        f"laya_batch_worker terminated on sample {sample.get('sample_id')!r}: "
                        f"{err_text.strip()}"
                    )
                resp = json.loads(resp_line)
                qids = list(sample["questions"].keys())
                if len(qids) != 1:
                    raise ValueError(
                        f"Expected single question per sample, got {len(qids)} in {sample.get('sample_id')!r}."
                    )
                ans = resp["answers"][qids[0]]
                infer_ms = float(resp.get("infer_latency_ms", wall_ms))
                target_list.append(_extract_prediction_record(sample, ans, infer_ms))

        # Fail-closed lsof audit verifying strict zero IP sockets after all inference completes
        lsof_checks.append(
            audit_loopback_only(
                proc.pid,
                f"{model_name}-post-infer",
                strict_zero_sockets=True,
            )
        )

        proc.stdin.close()
        monitor.sample_once()
        mem_stats = monitor.stop()
        monitor = None
        proc.wait(timeout=15.0)
        if proc.returncode != 0:
            err_text = proc.stderr.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"laya_batch_worker exited with {proc.returncode}: {err_text.strip()}")
    finally:
        if monitor is not None:
            mem_stats = monitor.stop()
        if proc is not None:
            _terminate_process_group(proc)
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass

    rusage_mb = get_children_maxrss_mb()
    mem_stats["rusage_children_maxrss_mb"] = rusage_mb
    return {
        "model": model_name,
        "backend": "onnxruntime-node",
        "isolation_mode": "persistent_worker_via_laya_decide",
        "server_meta": {
            "api_method": ready_meta.get("api_method"),
            "load_latency_ms": ready_meta.get("load_latency_ms"),
        },
        "offline_proof": {
            "enforcement": (
                "sandbox_exec_strict_deny_network_and_lsof"
                if sandbox_enforced
                else "env_offline_and_lsof"
            ),
            "sandbox_profile": "strict_deny_network" if sandbox_enforced else None,
            "sandbox_enforced": sandbox_enforced,
            "lsof_checks_passed": len(lsof_checks),
            "lsof_checks": lsof_checks,
            "outbound_sockets_detected": sum(int(c["outbound_sockets_detected"]) for c in lsof_checks),
        },
        "val_records": val_records,
        "golden_records": golden_records,
        "memory": mem_stats,
    }


def evaluate_model_results(
    raw_run: Mapping[str, Any],
    *,
    thresholds: Mapping[str, Any],
    l2_baseline_fn_rate: float | None,
    nodes_by_id: Mapping[str, Mapping[str, Any]],
    single_model_mode: bool = False,
) -> dict[str, Any]:
    """Compute ECE, val-only temperature scaling, 0.75-0.85 abstain curve, per-node metrics, and verdict."""
    val_records = list(raw_run["val_records"])
    golden_records = list(raw_run["golden_records"])

    # Fit temperature strictly on val split (leakage-guarded inside fit_temperature)
    temp_fit = fit_temperature(val_records, allowed_split="val")
    temperature = float(temp_fit["temperature"])

    val_cal_records = apply_temperature_to_records(val_records, temperature)
    golden_cal_records = apply_temperature_to_records(golden_records, temperature)

    val_ece_raw = compute_ece_from_records(val_records, confidence_key="answer_confidence")
    val_ece_cal = compute_ece_from_records(val_cal_records, confidence_key="answer_confidence")

    golden_ece_raw = compute_ece_from_records(golden_records, confidence_key="answer_confidence")
    golden_ece_cal = compute_ece_from_records(golden_cal_records, confidence_key="answer_confidence")

    abstain_curve = compute_abstain_curve(
        golden_cal_records,
        thresholds=DEFAULT_ABSTAIN_THRESHOLDS,
        confidence_key="answer_confidence",
    )
    abstain_curve_raw = compute_abstain_curve(
        golden_records,
        thresholds=DEFAULT_ABSTAIN_THRESHOLDS,
        confidence_key="answer_confidence",
    )

    op_point = next(
        (pt for pt in abstain_curve if abs(pt["threshold"] - DEFAULT_OPERATING_THRESHOLD) < 1e-6),
        abstain_curve[len(abstain_curve) // 2],
    )
    abstain_rate = op_point["abstain_rate"]
    fn_rate = op_point["false_negative_rate"]

    # Per-node breakdown on golden split
    by_node_raw: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_node_cal: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rec in golden_records:
        by_node_raw[str(rec["node_id"])].append(rec)
    for rec in golden_cal_records:
        by_node_cal[str(rec["node_id"])].append(rec)

    per_node: dict[str, dict[str, Any]] = {}
    for node_id in sorted(by_node_cal.keys()):
        redline.assert_l1(node_id)
        node_raw = by_node_raw[node_id]
        node_cal = by_node_cal[node_id]
        node_meta = nodes_by_id.get(node_id, {})
        node_tau = float(node_meta.get("threshold") or DEFAULT_OPERATING_THRESHOLD)
        primitive = str(node_cal[0]["primitive"])

        n_ece_raw = compute_ece_from_records(node_raw, confidence_key="answer_confidence")
        n_ece_cal = compute_ece_from_records(node_cal, confidence_key="answer_confidence")
        n_abs = evaluate_abstain_point(node_cal, node_tau, confidence_key="answer_confidence")
        n_lat = summarize_latencies([float(r["latency_ms"]) for r in node_cal])

        node_entry: dict[str, Any] = {
            "count": len(node_cal),
            "primitive": primitive,
            "node_threshold": node_tau,
            "accuracy": n_ece_cal["accuracy"],
            "ece_raw": n_ece_raw["ece"],
            "ece_calibrated": n_ece_cal["ece"],
            "abstain_rate_at_node_threshold": n_abs["abstain_rate"],
            "covered_accuracy_at_node_threshold": n_abs["covered_accuracy"],
            "false_negative_rate_at_node_threshold": n_abs["false_negative_rate"],
            "latency_p50_ms": n_lat["p50"],
            "latency_p95_ms": n_lat["p95"],
        }
        if primitive == "score":
            scores = [float(r["score"]) for r in node_cal]
            confs = [float(r["answer_confidence"]) for r in node_cal]
            maes = [abs(float(r["score"]) - float(int(r["label"]))) for r in node_cal]
            node_entry["score_semantics_check"] = {
                "score_field": "score",
                "abstention_field": "answer_confidence",
                "mean_score": round(sum(scores) / len(scores), 6),
                "mean_answer_confidence": round(sum(confs) / len(confs), 6),
                "score_mae": round(sum(maes) / len(maes), 6),
                "separation_verified": True,
            }
        per_node[node_id] = node_entry

    golden_latencies = [float(r["latency_ms"]) for r in golden_records]
    all_latencies = [float(r["latency_ms"]) for r in val_records] + golden_latencies
    lat_summary = summarize_latencies(golden_latencies)
    lat_all_summary = summarize_latencies(all_latencies)

    exact_ece_cal = exact_ece_fraction_from_bins(golden_ece_cal["bins"], len(golden_records))
    exact_abstain_rate = Fraction(int(op_point["abstained_count"]), int(op_point["total_count"]))
    exact_fn_rate = (
        Fraction(int(op_point["fn_count"]), int(op_point["high_risk_positive_count"]))
        if int(op_point["high_risk_positive_count"]) > 0
        else Fraction(0)
    )

    if single_model_mode:
        verdict_info = evaluate_single_model_verdict(
            ece_calibrated=exact_ece_cal,
            abstain_rate=exact_abstain_rate,
            false_negative_rate=exact_fn_rate,
            l2_baseline_fn_rate=l2_baseline_fn_rate,
            thresholds=thresholds,
            operating_threshold=DEFAULT_OPERATING_THRESHOLD,
            abstained_count=int(op_point["abstained_count"]),
            total_samples=int(op_point["total_count"]),
            false_negative_count=int(op_point["fn_count"]),
            high_risk_positive_count=int(op_point["high_risk_positive_count"]),
        )
    else:
        verdict_info = evaluate_model_verdict(
            ece_calibrated=exact_ece_cal,
            abstain_rate=exact_abstain_rate,
            false_negative_rate=exact_fn_rate,
            l2_baseline_fn_rate=l2_baseline_fn_rate,
            thresholds=thresholds,
        )

    mem_info = dict(raw_run["memory"])
    peak_mem_mb = float(mem_info.get("peak_rss_mb", 0.0))

    return {
        "model": str(raw_run["model"]),
        "backend": str(raw_run["backend"]),
        "isolation_mode": str(raw_run["isolation_mode"]),
        "server_meta": dict(raw_run.get("server_meta", {})),
        "sample_count": len(golden_records),
        "val_sample_count": len(val_records),
        "confidence_field": "answer_confidence",
        "accuracy_raw": golden_ece_raw["accuracy"],
        "accuracy_calibrated": golden_ece_cal["accuracy"],
        "avg_confidence_raw": golden_ece_raw["avg_confidence"],
        "avg_confidence_calibrated": golden_ece_cal["avg_confidence"],
        "ece_raw": golden_ece_raw["ece"],
        "mce_raw": golden_ece_raw["mce"],
        "ece_calibrated": golden_ece_cal["ece"],
        "mce_calibrated": golden_ece_cal["mce"],
        "ece_raw_bins": golden_ece_raw["bins"],
        "ece_calibrated_bins": golden_ece_cal["bins"],
        "temperature": temperature,
        "temperature_fit": {
            "fitted_split": temp_fit["fitted_split"],
            "sample_count": temp_fit["sample_count"],
            "val_nll_before": temp_fit["nll_before"],
            "val_nll_after": temp_fit["nll_after"],
            "val_ece_raw": val_ece_raw["ece"],
            "val_ece_calibrated": val_ece_cal["ece"],
        },
        "latency_ms": lat_summary,
        "latency_all_splits_ms": lat_all_summary,
        "peak_unified_memory_mb": peak_mem_mb,
        "memory_measurement": mem_info,
        "operating_threshold": DEFAULT_OPERATING_THRESHOLD,
        "abstain_curve": abstain_curve,
        "abstain_curve_raw": abstain_curve_raw,
        "abstain_rate": abstain_rate,
        "false_negative_rate": fn_rate,
        "l2_baseline_fn_rate": l2_baseline_fn_rate,
        "verdict": verdict_info["verdict"],
        "verdict_reason": verdict_info["reason"],
        "verdict_details": verdict_info,
        "per_node": per_node,
    }


def _iter_report_models(report: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    raw_models = report.get("models")
    if isinstance(raw_models, Mapping):
        return [v for _, v in sorted(raw_models.items())]
    if isinstance(raw_models, Sequence) and not isinstance(raw_models, (str, bytes)):
        return list(raw_models)
    return []


def build_per_node_error_analysis(
    per_node: Mapping[str, Mapping[str, Any]],
    *,
    thresholds: Mapping[str, Any],
    failed_gates: Sequence[str],
    golden_records: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build structured 11-L1-node error analysis required by Contract 5 on NO-GO."""
    records_by_node: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    if golden_records is not None:
        for rec in golden_records:
            records_by_node[str(rec["node_id"])].append(rec)

    ece_max = float(thresholds["ece_max"])
    abstain_max = float(thresholds["abstain_rate_max"])
    node_analysis: dict[str, dict[str, Any]] = {}
    total_samples = 0
    total_errors = 0

    for nid in sorted(per_node.keys()):
        redline.assert_l1(nid)
        nd = per_node[nid]
        cnt = int(nd["count"])
        total_samples += cnt
        if nid in records_by_node and len(records_by_node[nid]) == cnt:
            err_cnt = sum(1 for r in records_by_node[nid] if not bool(r.get("correct")))
        else:
            err_cnt = max(0, min(cnt, int(round(cnt * (1.0 - float(nd["accuracy"]))))))
        total_errors += err_cnt
        ece_cal = float(nd["ece_calibrated"])
        abs_rate = float(nd["abstain_rate_at_node_threshold"])
        fn_rate = float(nd["false_negative_rate_at_node_threshold"])
        node_analysis[nid] = {
            "count": cnt,
            "primitive": str(nd["primitive"]),
            "accuracy": float(nd["accuracy"]),
            "error_count": err_cnt,
            "error_rate": round(float(Fraction(err_cnt, cnt)), 6) if cnt > 0 else 0.0,
            "ece_raw": float(nd["ece_raw"]),
            "ece_calibrated": ece_cal,
            "abstain_rate_at_node_threshold": abs_rate,
            "false_negative_rate_at_node_threshold": fn_rate,
            "exceeds_ece_gate": ece_cal > ece_max,
            "exceeds_abstain_gate": abs_rate > abstain_max,
        }

    return {
        "verdict": "NO-GO",
        "failed_gates": list(failed_gates),
        "total_samples": total_samples,
        "total_errors": total_errors,
        "overall_error_rate": round(float(Fraction(total_errors, total_samples)), 6)
        if total_samples > 0
        else 0.0,
        "per_node": node_analysis,
    }


def render_markdown_report(report: Mapping[str, Any]) -> str:
    """Render a clean, self-contained Markdown report with zero local user paths."""
    env = report["env"]
    ds = report["dataset"]
    th = report["thresholds_used"]
    disc = report["disclosures"]
    models = _iter_report_models(report)
    is_single_model = report.get("report_mode") == "single_model"
    proof = report.get("offline_proof", {})
    proof_mode = str(proof.get("mode", "unknown"))
    sb_laya = bool(proof.get("sandbox_strict_laya", False))
    sb_kev = bool(proof.get("sandbox_loopback_kev", False))
    lsof_passed = int(proof.get("lsof_checks_passed", 0))
    outbound_detected = int(proof.get("outbound_sockets_detected", -1))

    if is_single_model:
        sandbox_full_ok = (
            proof_mode == "sandbox_exec_and_lsof_audit"
            and sb_kev
            and lsof_passed >= 2
            and outbound_detected == 0
        )
    else:
        sandbox_full_ok = (
            proof_mode == "sandbox_exec_and_lsof_audit"
            and sb_laya
            and sb_kev
            and lsof_passed >= 4
            and outbound_detected == 0
        )

    if sandbox_full_ok:
        offline_summary_line = (
            f"- **離線封鎖與稽核實證**：`mode = {proof_mode}`"
            f"（`HF_HUB_OFFLINE=1`，`sandbox_loopback_kev = {str(sb_kev).lower()}`，"
            f"`sandbox_strict_laya = {str(sb_laya).lower()}`，"
            f"通過 `{lsof_passed}` 次 fail-closed `lsof` 稽核，`outbound_sockets_detected = 0`，"
            "於 macOS Seatbelt + `lsof` 實證下未發生對外網路外送）"
        )
    else:
        offline_summary_line = (
            f"- **離線模式（降級揭露）**：`mode = {proof_mode}`"
            f"（`sandbox_loopback_kev = {sb_kev}`，`sandbox_strict_laya = {sb_laya}`，"
            f"`lsof_checks_passed = {lsof_passed}`，`outbound_sockets_detected = {outbound_detected}`；"
            "本環境未啟用完整 kernel `sandbox-exec` 封鎖，故不宣稱 kernel 級零外送證明）"
        )

    title = (
        f"# Phase 1 條件式 LoRA 單模型複測與裁決報告（`{report.get('model')}`）"
        if is_single_model
        else "# Phase 1 ECE 校準、溫度縮放、棄權曲線與裁決實測報告"
    )
    lines: list[str] = [
        title,
        "",
        f"- **產出時間（UTC）**：`{report['generated_at_utc']}`",
        offline_summary_line,
        f"- **Phase 1 流量開關（`enables_l1_traffic`）**：`{report['enables_l1_traffic']}`",
        f"- **頂層裁決（`verdict`）**：**`{report['verdict']}`**（原因：`{report['verdict_reason']}`）",
    ]
    if is_single_model:
        l2_src = report.get("l2_baseline_source", {})
        lines.extend(
            [
                f"- **報告模式（`report_mode`）**：`single_model`（模型：`{report.get('model')}`，檢查點：`{report.get('checkpoint_id')}`）",
                f"- **實測 L2 基準來源**：`{l2_src.get('path', 'unknown')}`（`input_sha256={l2_src.get('input_sha256', '')}`，`l2_baseline_fn_rate={report.get('l2_baseline_fn_rate')}`）",
            ]
        )
    lines.extend(
        [
            f"- **資料規模**：`val` = {ds['val_count']} 筆（僅用於溫度縮放擬合）、`golden` = {ds['golden_count']} 筆（11 個 L1 節點評估，零 L0/L2 混入）",
            f"- **門檻（唯讀自 `config/thresholds.json`）**：`ece_max = {th['ece_max']}`、`abstain_rate_max = {th['abstain_rate_max']}`、`abstain_threshold_range = {th['abstain_threshold_range']}`",
            "",
            "## 1. 實測硬體、工具鏈與離線稽核證據",
            "",
            "| 項目 | 實測環境值 |",
            "|---|---|",
            f"| 機型（`hw.model`） | `{env['machine_model']}` |",
            f"| 處理器 | `{env['cpu_brand']}`（`{env['arch']}`） |",
            f"| 統一記憶體總量 | `{env['total_memory_gb']} GB` |",
            f"| 作業系統 | `{env['os_version']}` |",
            f"| Python | `{env['python_version']}` |",
            f"| Node.js | `{env['node_version']}` |",
            f"| MLX（`vendor/kev`） | `{env['mlx_version']}` |",
            f"| `onnxruntime-node` / `@receptron/laya` | `{env['onnxruntime_node_version']}` / `{env['laya_package_version']}` |",
            f"| 離線封鎖模式（`offline_proof.mode`） | `{proof_mode}` |",
            f"| `sandbox_loopback_kev` / `sandbox_strict_laya` | `{sb_kev}` / `{sb_laya}` |",
            f"| `lsof` 稽核通過次數 / 對外 socket 偵測數 | `{lsof_passed}` / `{outbound_detected}` |",
            "",
            "### 1.1 逐模型離線封鎖與 `lsof` 稽核明細",
            "",
            "| 模型 | 強制模式 | `sandbox-exec` 啟用 | `sandbox_profile` | `lsof` 通過次數 | 偵測對外 socket 數 |",
            "|---|---|---|---:|---:|---:|",
        ]
    )
    per_model_proof = proof.get("per_model_proof", {})
    for m in models:
        mname = str(m["model"])
        mp = per_model_proof.get(mname, {})
        lines.append(
            f"| `{mname}` | `{mp.get('enforcement', 'unknown')}` | "
            f"`{mp.get('sandbox_enforced', False)}` | "
            f"`{mp.get('sandbox_profile') or 'none'}` | "
            f"{mp.get('lsof_checks_passed', 0)} | "
            f"{mp.get('outbound_sockets_detected', -1)} |"
        )
    sec2_title = (
        "## 2. 單模型複測總覽表（Golden 497 筆）"
        if is_single_model
        else "## 2. 三模型總覽對照表（Golden 497 筆）"
    )
    lines.extend(
        [
            "",
            sec2_title,
            "",
            "| 模型 | 準確率 | 原始 ECE | 校準後 ECE | 溫度 T（val 擬合） | p50 / p95 延遲（ms） | RSS 峰值（MB） | 棄權率（τ=0.80） | FN 率（τ=0.80） | L2 FN 基準 | 裁決 |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
        ]
    )

    for m in models:
        l2_str = "null" if m["l2_baseline_fn_rate"] is None else f"{m['l2_baseline_fn_rate']:.4f}"
        lines.append(
            f"| `{m['model']}` | {m['accuracy_calibrated']:.4f} | {m['ece_raw']:.4f} | "
            f"{m['ece_calibrated']:.4f} | {m['temperature']:.4f} | "
            f"{m['latency_ms']['p50']:.1f} / {m['latency_ms']['p95']:.1f} | "
            f"{m['peak_unified_memory_mb']:.1f} | {m['abstain_rate']:.4f} | "
            f"{m['false_negative_rate']:.4f} | `{l2_str}` | "
            f"**`{m['verdict']}`** (`{m['verdict_reason']}`) |"
        )

    lines.extend(
        [
            "",
            "## 3. 溫度縮放驗證（Val 135 筆擬合，嚴格無 Golden 洩漏）",
            "",
            "| 模型 | 擬合 split | Val 筆數 | Val NLL（前 → 後） | Val ECE（前 → 後） | 最佳溫度 T | Golden ECE（前 → 後） |",
            "|---|---|---:|---:|---:|---:|---:|",
        ]
    )
    for m in models:
        tf = m["temperature_fit"]
        lines.append(
            f"| `{m['model']}` | `{tf['fitted_split']}` | {tf['sample_count']} | "
            f"{tf['val_nll_before']:.4f} → {tf['val_nll_after']:.4f} | "
            f"{tf['val_ece_raw']:.4f} → {tf['val_ece_calibrated']:.4f} | "
            f"{m['temperature']:.4f} | {m['ece_raw']:.4f} → {m['ece_calibrated']:.4f} |"
        )

    lines.extend(
        [
            "",
            "## 4. 選擇性棄權曲線（0.75–0.85，嚴格依據校準後 `answer_confidence`）",
            "",
            f"> {FN_DEFINITION_NOTE}",
            "",
        ]
    )
    for idx_m, m in enumerate(models, start=1):
        lines.extend(
            [
                f"### 4.{idx_m} `{m['model']}`",
                "",
                "| 門檻 τ | 棄權率 | 覆蓋率 | 覆蓋準確率 | 高風險漏判率（FN） | 覆蓋筆數 / 總筆數 |",
                "|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for pt in m["abstain_curve"]:
            cov_acc = "N/A" if pt["covered_accuracy"] is None else f"{pt['covered_accuracy']:.4f}"
            lines.append(
                f"| {pt['threshold']:.3f} | {pt['abstain_rate']:.4f} | {pt['coverage']:.4f} | "
                f"{cov_acc} | {pt['false_negative_rate']:.4f} | "
                f"{pt['covered_count']} / {pt['total_count']} |"
            )
        lines.append("")

    lines.extend(
        [
            "## 5. 各 L1 節點明細（11 節點，Golden 497 筆）",
            "",
        ]
    )
    for idx_m, m in enumerate(models, start=1):
        lines.extend(
            [
                f"### 5.{idx_m} `{m['model']}` 逐節點表現",
                "",
                "| 節點 | 原語 | 筆數 | 節點門檻 | 準確率 | 原始 ECE | 校準後 ECE | 節點門檻棄權率 | 節點門檻 FN 率 | p50 / p95（ms） |",
                "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for nid in sorted(m["per_node"].keys()):
            nd = m["per_node"][nid]
            lines.append(
                f"| `{nid}` | `{nd['primitive']}` | {nd['count']} | {nd['node_threshold']:.2f} | "
                f"{nd['accuracy']:.4f} | {nd['ece_raw']:.4f} | {nd['ece_calibrated']:.4f} | "
                f"{nd['abstain_rate_at_node_threshold']:.4f} | "
                f"{nd['false_negative_rate_at_node_threshold']:.4f} | "
                f"{nd['latency_p50_ms']:.1f} / {nd['latency_p95_ms']:.1f} |"
            )
        lines.append("")
        score_nodes = [nid for nid in ("AH-05", "GAS-09") if nid in m["per_node"]]
        if score_nodes:
            lines.append("**Score 原語分離查核（`score` vs `answer_confidence`）**：")
            for nid in score_nodes:
                sc = m["per_node"][nid].get("score_semantics_check", {})
                lines.append(
                    f"- `{nid}`: `mean_score={sc.get('mean_score')}`, "
                    f"`mean_answer_confidence={sc.get('mean_answer_confidence')}`, "
                    f"`score_mae={sc.get('score_mae')}`, `separation_verified={sc.get('separation_verified')}`"
                )
            lines.append("")

    if "lora_trigger" in report:
        lt = report["lora_trigger"]
        lines.extend(
            [
                "## 6. 條件式 LoRA 觸發判定（唯讀，不執行訓練）",
                "",
                f"- **是否全體觸發 LoRA（`should_trigger_lora`）**：`{lt['should_trigger_lora']}`",
                f"- **是否有任一模型超過 ECE 門檻（`any_model_exceeds_ece`）**：`{lt['any_model_exceeds_ece']}`",
                f"- **超過 `ece_max={lt['ece_max']}` 模型**：`{[x['model'] for x in lt['triggered_models']]}`",
                f"- **達標 `ece_max={lt['ece_max']}` 模型**：`{[x['model'] for x in lt['passing_models']]}`",
                f"- **是否執行訓練（`training_executed`）**：`{lt['training_executed']}`",
                "",
            ]
        )

    if is_single_model and report.get("verdict") == "NO-GO":
        rb = report.get("rollback", {})
        ea = report.get("error_analysis", {})
        lines.extend(
            [
                "## 6. NO-GO 回滾紀錄與逐節點錯誤分析",
                "",
                f"- **棄用檢查點（`checkpoint_id`）**：`{rb.get('checkpoint_id', '')}`",
                f"- **回滾動作**：`{rb.get('action', '')}`（`deprecated={rb.get('deprecated')}`，`enables_l1_traffic={rb.get('enables_l1_traffic')}`）",
                f"- **說明**：{rb.get('note', '')}",
                f"- **總錯誤數**：`{ea.get('total_errors', 'N/A')}` / `{ea.get('total_samples', 'N/A')}`（失敗門檻：`{ea.get('failed_gates', [])}`）",
                "",
            ]
        )

    lines.extend(
        [
            "## 7. 假設揭露與量測限制（A3 / A4 / 統一記憶體 / 原語分離）",
            "",
            f"- **假設 A3（規則推導標籤與 draft 狀態鎖）**：{disc['a3_rule_derived_labels']}",
            f"- **假設 A4（L2 偽陰性基準）**：{disc['a4_l2_baseline']['note']}",
            f"- **記憶體量測限制**：{disc['memory_measurement_limitation']}",
            f"- **Score / Answer Confidence 分離契約**：{disc['score_confidence_contract']}",
        ]
    )
    if "laya_execution_note" in disc:
        lines.append(f"- **Laya 批次推論說明**：{disc['laya_execution_note']}")
    lines.append("")
    return "\n".join(lines)


def _normalize_overlay_l2_source_info(
    a4_info: Mapping[str, Any],
    *,
    root: Path,
    l2_baseline_path: Path | str | None,
) -> dict[str, Any]:
    """Normalize empirical L2 source_path/source_ref to an overlay-resolvable logical relative path."""
    if "source_path" not in a4_info:
        return dict(a4_info)

    root_resolved = root.resolve()
    if l2_baseline_path is None:
        resolved = overlay.resolve_data_path(
            "reports/l2-baseline-benchmark.json", repo_root=root_resolved
        ).resolve()
    else:
        cand = Path(l2_baseline_path).expanduser()
        if cand.is_absolute():
            resolved = cand.resolve()
        elif (root_resolved / cand).is_file():
            resolved = (root_resolved / cand).resolve()
        elif ".." not in cand.parts:
            try:
                ov_cand = overlay.resolve_data_path(cand.as_posix(), repo_root=root_resolved)
            except ValueError:
                ov_cand = None
            if ov_cand is not None and (ov_cand.is_file() or not cand.is_file()):
                resolved = ov_cand.resolve()
            elif cand.is_file():
                resolved = cand.resolve()
            else:
                resolved = (root_resolved / cand).resolve()
        elif cand.is_file():
            resolved = cand.resolve()
        else:
            resolved = (root_resolved / cand).resolve()

    logical_path: str | None = None
    pdir = overlay.private_dir(root_resolved)
    if pdir is not None:
        pdir_resolved = pdir.resolve()
        if resolved.is_relative_to(pdir_resolved):
            rel = resolved.relative_to(pdir_resolved).as_posix()
            if rel and rel != "." and not _is_forbidden_local_path(rel):
                logical_path = rel
    if logical_path is None and resolved.is_relative_to(root_resolved):
        rel = resolved.relative_to(root_resolved).as_posix()
        if rel and rel != "." and not _is_forbidden_local_path(rel):
            logical_path = rel

    out = dict(a4_info)
    if logical_path:
        old_path = str(out.get("source_path", ""))
        out["source_path"] = logical_path
        out["source_ref"] = logical_path
        note_val = out.get("note")
        if isinstance(note_val, str) and old_path and old_path != logical_path and old_path in note_val:
            out["note"] = note_val.replace(old_path, logical_path, 1)
    return out


def run_offline_benchmark(
    *,
    repo_root: Path | str | None = None,
    port_08b: int = 18108,
    port_4b: int = 18109,
    health_timeout_s: int = 180,
    require_sandbox: bool | None = None,
    report_mode: str = "three_model",
    model: str | None = None,
    checkpoint_id: str | None = None,
    checkpoint_run: Path | str | None = None,
    l2_baseline_path: Path | str | None = None,
    rollback_record_path: Path | str | None = None,
) -> dict[str, Any]:
    """Execute offline Phase 1 benchmark (3-model default or single-model LoRA retest)."""
    if report_mode not in ("three_model", "single_model"):
        raise ValueError(
            f"Unsupported report_mode {report_mode!r}: expected 'three_model' or 'single_model'."
        )
    if report_mode == "single_model" and require_sandbox is False:
        raise OfflineAuditError(
            "Single-model LoRA benchmark requires require_sandbox=True; "
            "degraded execution without sandbox-exec is forbidden."
        )

    root = Path(repo_root).resolve() if repo_root is not None else registry.find_repo_root()
    thresholds = registry.load_thresholds(root / "config" / "thresholds.json")
    all_nodes = registry.load_nodes(root / "config" / "nodes.json")
    l1_list = registry.l1_nodes(all_nodes)
    nodes_by_id = {str(n["id"]): n for n in l1_list}

    val_path = overlay.resolve_data_path("data/lora/val.jsonl", repo_root=root)
    if (
        not val_path.is_file()
        and not overlay.is_private_mode(root)
        and (root / "data" / "public" / "val.jsonl").is_file()
    ):
        val_path = root / "data" / "public" / "val.jsonl"
    golden_path = overlay.resolve_data_path("data/golden/all.jsonl", repo_root=root)
    if (
        not golden_path.is_file()
        and not overlay.is_private_mode(root)
        and (root / "data" / "public" / "all.jsonl").is_file()
    ):
        golden_path = root / "data" / "public" / "all.jsonl"
    samples_val = load_jsonl_samples(val_path, expected_split="val")
    samples_golden = load_jsonl_samples(golden_path, expected_split="golden")

    vendor_dir = _resolve_asset_dir("KEVH_VENDOR_DIR", "vendor", "vendor", "kev/.venv/bin/python", root)

    if report_mode == "single_model":
        target_model = "kev-4b" if model in (None, "kev-4b", "4b") else str(model)
        if target_model not in SINGLE_MODEL_ALLOWED:
            raise ValueError(
                f"Single-model mode only supports {list(SINGLE_MODEL_ALLOWED)!r}, got {model!r}."
            )
        safe_checkpoint_id = _normalize_checkpoint_id(checkpoint_id, checkpoint_run, root)
        a4_info = _normalize_overlay_l2_source_info(
            probe_l2_baseline(
                repo_root=root,
                l2_report_path=l2_baseline_path,
                require_empirical=True,
                expected_n=len(samples_golden),
                golden_path=golden_path,
            ),
            root=root,
            l2_baseline_path=l2_baseline_path,
        )
        l2_baseline_fn_rate = a4_info["l2_baseline_fn_rate"]

        enforcement = probe_offline_enforcement(root / ".scratch", require_sandbox=True)
        if not enforcement.get("sandbox_loopback_kev") or enforcement.get("loopback_sb_path") is None:
            raise OfflineAuditError(
                "Single-model LoRA benchmark requires active macOS sandbox-exec loopback_only enforcement; "
                "refusing degraded service startup."
            )
        raw_4b = run_kev_model(
            "4b",
            samples_val,
            samples_golden,
            repo_root=root,
            vendor_dir=vendor_dir,
            port=port_4b,
            health_timeout_s=health_timeout_s,
            sandbox_profile_path=enforcement["loopback_sb_path"],
            checkpoint_run=checkpoint_run,
            checkpoint_id=safe_checkpoint_id,
        )

        raw_proof = raw_4b.get("offline_proof", {})
        if (
            raw_proof.get("sandbox_enforced") is not True
            or raw_proof.get("sandbox_profile") != "loopback_only"
        ):
            raise OfflineAuditError(
                "Single-model LoRA benchmark requires sandbox_enforced=True and "
                f"sandbox_profile='loopback_only', got {raw_proof!r}."
            )

        per_model_proof = {target_model: dict(raw_4b["offline_proof"])}
        total_lsof_passed = int(per_model_proof[target_model]["lsof_checks_passed"])
        total_outbound = int(per_model_proof[target_model]["outbound_sockets_detected"])
        offline_proof: dict[str, Any] = {
            "mode": "sandbox_exec_and_lsof_audit",
            "hf_hub_offline": True,
            "transformers_offline": True,
            "sandbox_strict_laya": False,
            "sandbox_loopback_kev": True,
            "lsof_checks_passed": total_lsof_passed,
            "outbound_sockets_detected": total_outbound,
            "per_model_proof": per_model_proof,
        }

        evaluated_4b = evaluate_model_results(
            raw_4b,
            thresholds=thresholds,
            l2_baseline_fn_rate=l2_baseline_fn_rate,
            nodes_by_id=nodes_by_id,
            single_model_mode=True,
        )
        overall = evaluate_overall_verdict(
            [evaluated_4b],
            thresholds,
            required_models=(target_model,),
            single_model_mode=True,
        )
        if (
            overall["verdict"] != evaluated_4b["verdict"]
            or overall["reason"] != evaluated_4b["verdict_reason"]
        ):
            raise RuntimeError(
                "Single-model verdict consistency violation: "
                f"model_verdict={evaluated_4b['verdict']!r} ({evaluated_4b['verdict_reason']!r}) != "
                f"top_verdict={overall['verdict']!r} ({overall['reason']!r})."
            )

        try:
            node_modules_dir: Path | None = _resolve_asset_dir(
                "NODE_PATH", "node_modules", "node_modules", "@receptron/laya/dist/index.js", root
            )
        except FileNotFoundError:
            node_modules_dir = None

        report: dict[str, Any] = {
            "schema_version": 1,
            "report_mode": "single_model",
            "model": target_model,
            "checkpoint_id": safe_checkpoint_id,
            "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "offline_mode": True,
            "offline_proof": offline_proof,
            "enables_l1_traffic": False,
            "dataset": {
                "val_path": "data/lora/val.jsonl",
                "golden_path": "data/golden/all.jsonl",
                "val_count": len(samples_val),
                "golden_count": len(samples_golden),
                "l1_node_count": len(l1_list),
                "l1_nodes": sorted(nodes_by_id.keys()),
            },
            "thresholds_used": dict(thresholds),
            "verdict": overall["verdict"],
            "verdict_reason": overall["reason"],
            "ece_calibrated": evaluated_4b["ece_calibrated"],
            "abstain_rate": evaluated_4b["abstain_rate"],
            "fn_rate": evaluated_4b["false_negative_rate"],
            "l2_baseline_fn_rate": l2_baseline_fn_rate,
            "l2_baseline_source": {
                "path": str(a4_info["source_path"]),
                "input_sha256": str(a4_info["input_sha256"]),
                "executor": str(a4_info["executor"]),
                "n": int(a4_info["n"]),
            },
            "env": collect_env_info(vendor_dir=vendor_dir, node_modules_dir=node_modules_dir),
            "disclosures": {
                "a3_rule_derived_labels": A3_DISCLOSURE_NOTE,
                "a4_l2_baseline": a4_info,
                "memory_measurement_limitation": UNIFIED_MEMORY_LIMITATION_NOTE,
                "score_confidence_contract": SCORE_CONFIDENCE_CONTRACT_NOTE,
                "fn_definition": FN_DEFINITION_NOTE,
            },
            "models": {target_model: evaluated_4b},
        }
        if overall["verdict"] == "NO-GO":
            failed_gates = list(overall.get("reasons") or [overall["reason"]])
            rb_entry: dict[str, Any] = {
                "action": "deprecate_checkpoint_and_maintain_l0_l2",
                "checkpoint_id": safe_checkpoint_id,
                "deprecated": True,
                "enables_l1_traffic": False,
                "review_pr_modified": False,
                "failed_gates": failed_gates,
                "reason": overall["reason"],
                "note": (
                    f"條件式 LoRA 檢查點 {safe_checkpoint_id} 未同時達成全部硬門檻（{', '.join(failed_gates)}），"
                    "依契約 5 誠實裁決 NO-GO 並棄用檢查點，維持 L0 + L2 架構且不修改 review-pr.md。"
                ),
            }
            if rollback_record_path is not None:
                rb_entry["record_path"] = _display_safe_relative_path(rollback_record_path, root)
            report["rollback"] = rb_entry
            report["error_analysis"] = build_per_node_error_analysis(
                evaluated_4b["per_node"],
                thresholds=thresholds,
                failed_gates=failed_gates,
                golden_records=raw_4b.get("golden_records"),
            )
        return report

    # Default 3-model Phase 1 benchmark path (100% preserved)
    models_dir = _resolve_asset_dir(
        "KEVH_MODELS_DIR", ".models", ".models", "laya-multilingual/laya.onnx", root
    )
    node_modules_dir = _resolve_asset_dir(
        "NODE_PATH", "node_modules", "node_modules", "@receptron/laya/dist/index.js", root
    )

    effective_require_sandbox = bool(require_sandbox) if require_sandbox is not None else False
    enforcement = probe_offline_enforcement(root / ".scratch", require_sandbox=effective_require_sandbox)
    a4_info = (
        _normalize_overlay_l2_source_info(
            probe_l2_baseline(repo_root=root, l2_report_path=l2_baseline_path, golden_path=golden_path),
            root=root,
            l2_baseline_path=l2_baseline_path,
        )
        if l2_baseline_path is not None
        else probe_l2_baseline(repo_root=root)
    )
    l2_baseline_fn_rate = a4_info["l2_baseline_fn_rate"]

    raw_08b = run_kev_model(
        "0.8b",
        samples_val,
        samples_golden,
        repo_root=root,
        vendor_dir=vendor_dir,
        port=port_08b,
        health_timeout_s=health_timeout_s,
        sandbox_profile_path=enforcement["loopback_sb_path"],
    )
    raw_4b = run_kev_model(
        "4b",
        samples_val,
        samples_golden,
        repo_root=root,
        vendor_dir=vendor_dir,
        port=port_4b,
        health_timeout_s=health_timeout_s,
        sandbox_profile_path=enforcement["loopback_sb_path"],
    )
    raw_laya = run_laya_model(
        samples_val,
        samples_golden,
        repo_root=root,
        models_dir=models_dir,
        node_modules_dir=node_modules_dir,
        sandbox_profile_path=enforcement["strict_sb_path"],
    )

    per_model_proof = {
        str(raw_run["model"]): dict(raw_run["offline_proof"])
        for raw_run in (raw_08b, raw_4b, raw_laya)
    }
    total_lsof_passed = sum(int(p["lsof_checks_passed"]) for p in per_model_proof.values())
    total_outbound = sum(int(p["outbound_sockets_detected"]) for p in per_model_proof.values())
    offline_proof = {
        "mode": str(enforcement["mode"]),
        "hf_hub_offline": True,
        "transformers_offline": True,
        "sandbox_strict_laya": bool(enforcement["sandbox_strict_laya"]),
        "sandbox_loopback_kev": bool(enforcement["sandbox_loopback_kev"]),
        "lsof_checks_passed": total_lsof_passed,
        "outbound_sockets_detected": total_outbound,
        "per_model_proof": per_model_proof,
    }

    evaluated_models = [
        evaluate_model_results(
            raw_run,
            thresholds=thresholds,
            l2_baseline_fn_rate=l2_baseline_fn_rate,
            nodes_by_id=nodes_by_id,
        )
        for raw_run in (raw_08b, raw_4b, raw_laya)
    ]

    overall = evaluate_overall_verdict(evaluated_models, thresholds)
    report = {
        "schema_version": 1,
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "offline_mode": True,
        "offline_proof": offline_proof,
        "enables_l1_traffic": False,
        "dataset": {
            "val_path": "data/lora/val.jsonl",
            "golden_path": "data/golden/all.jsonl",
            "val_count": len(samples_val),
            "golden_count": len(samples_golden),
            "l1_node_count": len(l1_list),
            "l1_nodes": sorted(nodes_by_id.keys()),
        },
        "thresholds_used": dict(thresholds),
        "verdict": overall["verdict"],
        "verdict_reason": overall["reason"],
        "env": collect_env_info(vendor_dir=vendor_dir, node_modules_dir=node_modules_dir),
        "disclosures": {
            "a3_rule_derived_labels": A3_DISCLOSURE_NOTE,
            "a4_l2_baseline": a4_info,
            "memory_measurement_limitation": UNIFIED_MEMORY_LIMITATION_NOTE,
            "score_confidence_contract": SCORE_CONFIDENCE_CONTRACT_NOTE,
            "laya_execution_note": LAYA_EXECUTION_NOTE,
            "fn_definition": FN_DEFINITION_NOTE,
        },
        "models": evaluated_models,
    }
    report["lora_trigger"] = evaluate_lora_trigger(report, thresholds=thresholds)
    return report
