"""Offline unit tests for KevClient, laya_runner.mjs, and health_check.sh.

These tests do not require downloaded Kev or Laya model weights.
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any
import urllib.error

import pytest

from kevh.clients import (
    HYBRID_ISOLATION_NOTE,
    KevClient,
    KevConnectionError,
    KevHTTPError,
    KevResponseError,
    compute_answer_confidence,
    compute_entropy_confidence,
    normalize_answer,
    requires_row_isolation,
)
from kevh.clients import kev_client as kev_client_mod


def _sample_questions() -> dict[str, dict[str, Any]]:
    return {
        "q_choice": {
            "type": "choice",
            "instructions": "Classify task complexity.",
            "criteria": {
                "simple": "Single file tweak",
                "medium": "Multi-file feature",
                "complex": "Cross-module architecture change",
            },
        },
        "q_score": {
            "type": "score",
            "instructions": "Rate chunk relevance.",
            "criteria": ["irrelevant", "weak", "relevant", "highly_relevant"],
        },
        "q_noul": {
            "type": "noul",
            "instructions": "Does this change alter user-visible behavior?",
        },
    }


def _stub_kev_response(questions: dict[str, Any]) -> dict[str, Any]:
    answers: dict[str, Any] = {}
    for qid, qspec in questions.items():
        qtype = qspec["type"]
        if qtype == "choice":
            answers[qid] = {
                "type": "choice",
                "choice": "simple",
                "confidence": 0.85,
                "probabilities": {"simple": 0.9, "medium": 0.07, "complex": 0.03},
            }
        elif qtype == "score":
            # Deliberately give a low relevance score (0.15) with high confidence (0.90)
            answers[qid] = {
                "type": "score",
                "score": 0.15,
                "legend": {"0": "irrelevant", "1": "weak", "2": "relevant", "3": "highly_relevant"},
                "probabilities": {"0": 0.9, "1": 0.05, "2": 0.05, "3": 0.0},
                "confidence": 0.85,
            }
        elif qtype == "noul":
            answers[qid] = {
                "type": "noul",
                "noul": 0.12,
            }
    return {
        "model": "kev-latest",
        "answers": answers,
        "usage": {"input_tokens": 42, "output_tokens": 12},
        "latency_ms": 9.5,
    }


def test_kev_client_defaults_to_one_question_per_request_isolation() -> None:
    recorded: list[tuple[str, str, dict[str, Any] | None]] = []

    def stub_transport(
        method: str,
        path: str,
        payload: dict[str, Any] | None,
        timeout: float,
    ) -> dict[str, Any]:
        recorded.append((method, path, payload))
        assert payload is not None
        return _stub_kev_response(payload["questions"])

    client = KevClient(transport=stub_transport)
    state = {"diff": "Update README wording only"}
    result = client.system_one(state, _sample_questions())

    assert client.one_question_per_request is True
    assert result["isolation_mode"] == "one_question_per_request"
    assert result["request_count"] == 3
    assert len(recorded) == 3

    seen_qids: list[str] = []
    for method, path, payload in recorded:
        assert method == "POST"
        assert path == "/v1/systemone"
        assert payload is not None
        assert payload["state"] == state
        assert len(payload["questions"]) == 1
        seen_qids.extend(payload["questions"].keys())
    assert seen_qids == ["q_choice", "q_score", "q_noul"]
    assert set(result["answers"].keys()) == {"q_choice", "q_score", "q_noul"}
    assert result["usage"]["input_tokens"] == 42 * 3


def test_kev_client_packed_mode_sends_single_request_when_opted_in() -> None:
    recorded: list[dict[str, Any]] = []

    def stub_transport(
        method: str,
        path: str,
        payload: dict[str, Any] | None,
        timeout: float,
    ) -> dict[str, Any]:
        assert payload is not None
        recorded.append(payload)
        return _stub_kev_response(payload["questions"])

    client = KevClient(one_question_per_request=False, transport=stub_transport)
    result = client.system_one({"x": 1}, _sample_questions())

    assert result["isolation_mode"] == "server_packed_rows_batch"
    assert result["request_count"] == 1
    assert len(recorded) == 1
    assert set(recorded[0]["questions"].keys()) == {"q_choice", "q_score", "q_noul"}


def test_hybrid_isolation_note_and_detection() -> None:
    assert "is_hybrid()" in HYBRID_ISOLATION_NOTE
    assert "forward_rows_batch()" in HYBRID_ISOLATION_NOTE
    assert "DeltaNet" in HYBRID_ISOLATION_NOTE

    assert requires_row_isolation({"base": "Qwen/Qwen3.5-4B", "run": "jaredpalmer/kev-4b"}) is True
    assert requires_row_isolation({"base": "Qwen/Qwen3.5-0.8B", "run": "jaredpalmer/kev-0.8b"}) is True
    assert requires_row_isolation({"is_hybrid": True}) is True
    assert requires_row_isolation(None) is True
    assert requires_row_isolation({"is_hybrid": False, "base": "pure-attn"}) is False


def test_score_and_answer_confidence_are_strictly_separated() -> None:
    # Case 1: Low relevance score (0.15) with very high certainty (p0=0.90)
    low_score_high_conf = normalize_answer(
        "ah05_irrelevant",
        {
            "type": "score",
            "score": 0.15,
            "legend": {"0": "irrelevant", "1": "weak", "2": "relevant", "3": "high"},
            "probabilities": {"0": 0.90, "1": 0.05, "2": 0.05, "3": 0.00},
            "confidence": 0.85,
        },
    ).to_dict()

    assert low_score_high_conf["score"] == pytest.approx(0.15)
    assert low_score_high_conf["answer_confidence"] == pytest.approx(0.90)
    assert low_score_high_conf["score"] != low_score_high_conf["answer_confidence"]
    assert 0.0 <= low_score_high_conf["entropy_confidence"] <= 1.0
    assert low_score_high_conf["raw_confidence"] == pytest.approx(0.85)
    assert "choice" not in low_score_high_conf
    assert "noul" not in low_score_high_conf

    # Case 2: Mid/high expected score (1.5) with completely uniform (zero-confidence) distribution
    mid_score_low_conf = normalize_answer(
        "gas09_ambiguous",
        {
            "type": "score",
            "score": 1.5,
            "legend": {"0": "l0", "1": "l1", "2": "l2", "3": "l3"},
            "probabilities": {"0": 0.25, "1": 0.25, "2": 0.25, "3": 0.25},
            "confidence": 0.0,
        },
    ).to_dict()

    assert mid_score_low_conf["score"] == pytest.approx(1.5)
    assert mid_score_low_conf["answer_confidence"] == pytest.approx(0.25)
    assert mid_score_low_conf["entropy_confidence"] == pytest.approx(0.0)


def test_noul_and_choice_normalization_and_entropy_bounds() -> None:
    noul_ans = normalize_answer("wf12", {"type": "noul", "noul": 0.12}).to_dict()
    assert noul_ans["noul"] == pytest.approx(0.12)
    assert noul_ans["probabilities"]["true"] == pytest.approx(0.12)
    assert noul_ans["probabilities"]["false"] == pytest.approx(0.88)
    assert noul_ans["answer_confidence"] == pytest.approx(0.88)
    assert 0.0 < noul_ans["entropy_confidence"] < 1.0
    assert "score" not in noul_ans
    assert "choice" not in noul_ans

    assert compute_answer_confidence([0.25, 0.75]) == pytest.approx(0.75)
    assert compute_entropy_confidence([0.5, 0.5]) == pytest.approx(0.0)
    assert compute_entropy_confidence([1.0, 0.0]) == pytest.approx(1.0)


def test_kev_client_validation_and_error_handling() -> None:
    def bad_transport(method: str, path: str, payload: dict[str, Any] | None, timeout: float) -> dict[str, Any]:
        return {"answers": {}}

    client = KevClient(transport=bad_transport)

    with pytest.raises(ValueError):
        client.system_one("s", {})
    with pytest.raises(ValueError):
        client.system_one("s", {"q": {"type": "invalid"}})
    with pytest.raises(ValueError):
        client.system_one("s", {"q": {"type": "choice", "criteria": {}}})
    with pytest.raises(ValueError):
        client.system_one("s", {"q": {"type": "score", "criteria": []}})
    with pytest.raises(KevResponseError):
        client.system_one("s", {"q": {"type": "noul", "instructions": "yes?"}})
    with pytest.raises(KevResponseError):
        normalize_answer("q", {"type": "score", "probabilities": {"0": 1.0}})


class _FakeHTTPResponse:
    def __init__(self, body: bytes, status: int = 200) -> None:
        self._body = body
        self.status = status

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_FakeHTTPResponse":
        return self

    def __exit__(self, *args: Any) -> None:
        return None


def test_kev_client_default_transport_http_and_error_codes(monkeypatch: pytest.MonkeyPatch) -> None:
    received_bodies: list[dict[str, Any]] = []

    def fake_open(req: Any, timeout: float = 0.0) -> _FakeHTTPResponse:
        if req.get_method() == "GET" and req.full_url.endswith("/v1/models"):
            return _FakeHTTPResponse(
                json.dumps(
                    {
                        "models": [
                            {
                                "name": "kev-latest",
                                "run": "jaredpalmer/kev-0.8b",
                                "base": "Qwen/Qwen3.5-0.8B-Base",
                                "backend": "mlx",
                                "device": "mps",
                                "dtype": "bfloat16",
                                "temperature": 1.12,
                            }
                        ]
                    }
                ).encode("utf-8")
            )
        if req.get_method() == "POST" and req.full_url.endswith("/v1/systemone"):
            payload = json.loads(req.data.decode("utf-8"))
            received_bodies.append(payload)
            if payload.get("state") == "TRIGGER_422":
                raise urllib.error.HTTPError(
                    req.full_url,
                    422,
                    "Unprocessable Entity",
                    hdrs={},  # type: ignore[arg-type]
                    fp=io.BytesIO(json.dumps({"detail": "state too long"}).encode("utf-8")),
                )
            if payload.get("state") == "TRIGGER_CONN":
                raise urllib.error.URLError("connection refused")
            if payload.get("state") == "TRIGGER_BAD_JSON":
                return _FakeHTTPResponse(b"not-valid-json")
            return _FakeHTTPResponse(
                json.dumps(_stub_kev_response(payload["questions"])).encode("utf-8")
            )
        raise AssertionError(f"Unexpected request: {req.get_method()} {req.full_url}")

    client = KevClient(host="127.0.0.1", port=18008, timeout=5.0)
    monkeypatch.setattr(client._opener, "open", fake_open)

    health = client.health()
    assert health["status"] == "ok"
    assert health["backend"] == "mlx"
    assert health["requires_row_isolation"] is True

    res = client.system_one({"item": "test"}, _sample_questions())
    assert res["request_count"] == 3
    assert len(received_bodies) == 3

    with pytest.raises(KevHTTPError) as exc_info:
        client.system_one("TRIGGER_422", {"q": {"type": "noul", "instructions": "?"}})
    assert exc_info.value.status == 422
    assert "state too long" in exc_info.value.detail

    with pytest.raises(KevConnectionError):
        client.system_one("TRIGGER_CONN", {"q": {"type": "noul", "instructions": "?"}})

    with pytest.raises(KevResponseError):
        client.system_one("TRIGGER_BAD_JSON", {"q": {"type": "noul", "instructions": "?"}})


def test_kev_client_cli_main_with_mocked_transport(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    def stub_transport(
        self: KevClient,
        method: str,
        path: str,
        payload: dict[str, Any] | None,
        timeout: float,
    ) -> dict[str, Any]:
        assert method == "POST" and path == "/v1/systemone" and payload is not None
        return _stub_kev_response(payload["questions"])

    monkeypatch.setattr(KevClient, "_default_transport", stub_transport)
    inp = tmp_path / "req.json"
    inp.write_text(json.dumps({"state": {"item": "cli"}, "questions": _sample_questions()}), encoding="utf-8")

    rc = kev_client_mod.main(["--port", "18008", "--input", str(inp)])
    assert rc == 0
    cli_out = json.loads(capsys.readouterr().out)
    assert cli_out["request_count"] == 3
    assert cli_out["answers"]["q_score"]["score"] != cli_out["answers"]["q_score"]["answer_confidence"]

    # Invalid input JSON returns exit code 2
    bad_inp = tmp_path / "bad.json"
    bad_inp.write_text("{broken", encoding="utf-8")
    assert kev_client_mod.main(["--input", str(bad_inp)]) == 2


def _node_bin() -> str:
    if Path("/opt/homebrew/bin/node").is_file():
        return "/opt/homebrew/bin/node"
    found = shutil.which("node")
    assert found, "node binary required to test laya_runner.mjs"
    return found


def test_laya_runner_cli_validation_and_error_codes(repo_root: Path, tmp_path: Path) -> None:
    runner = repo_root / "src" / "kevh" / "clients" / "laya_runner.mjs"
    node = _node_bin()

    # 1. --help returns 0
    help_proc = subprocess.run([node, str(runner), "--help"], text=True, capture_output=True, check=False)
    assert help_proc.returncode == 0

    # 2. Unknown argument returns 2
    bad_arg = subprocess.run([node, str(runner), "--unknown-flag"], text=True, capture_output=True, check=False)
    assert bad_arg.returncode == 2

    # 3. Invalid JSON returns 2
    bad_json = subprocess.run(
        [node, str(runner), "--validate-only", "--json", "{not-json"],
        text=True,
        capture_output=True,
        check=False,
    )
    assert bad_json.returncode == 2

    # 4. Missing questions returns 2
    bad_schema = subprocess.run(
        [node, str(runner), "--validate-only", "--json", json.dumps({"state": "hello", "questions": {}})],
        text=True,
        capture_output=True,
        check=False,
    )
    assert bad_schema.returncode == 2

    # 5. Valid payload with --validate-only returns 0 without touching ONNX model
    valid_payload = json.dumps({"state": {"msg": "test"}, "questions": _sample_questions()})
    ok_val = subprocess.run(
        [node, str(runner), "--validate-only", "--json", valid_payload],
        text=True,
        capture_output=True,
        check=False,
    )
    assert ok_val.returncode == 0, ok_val.stderr
    parsed = json.loads(ok_val.stdout)
    assert parsed["status"] == "valid"
    assert parsed["question_ids"] == ["q_choice", "q_score", "q_noul"]

    # 6. Missing offline bundle returns 1 (never attempts network download)
    empty_dir = tmp_path / "missing-laya"
    empty_dir.mkdir()
    missing_bundle = subprocess.run(
        [node, str(runner), "--model-dir", str(empty_dir), "--json", valid_payload],
        text=True,
        capture_output=True,
        check=False,
    )
    assert missing_bundle.returncode == 1
    assert "Offline ONNX bundle incomplete" in missing_bundle.stderr


def test_health_check_script_usage_and_timeout(repo_root: Path) -> None:
    script = repo_root / "scripts" / "health_check.sh"
    env = dict(os.environ)
    env["PATH"] = f"/opt/homebrew/bin:{env.get('PATH', '')}"

    # Invalid port -> exit 2
    bad_port = subprocess.run(
        ["bash", str(script), "not-a-port", "1"],
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert bad_port.returncode == 2

    # Unbound port with 1s timeout -> exit 1
    timeout_proc = subprocess.run(
        ["bash", str(script), "59997", "1"],
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert timeout_proc.returncode == 1
    assert "timed out" in timeout_proc.stderr


def _run_smoke_fn(
    repo_root: Path,
    bash_body: str,
    path_prefix: str | None = None,
    base_path: str = "/usr/bin:/bin",
) -> subprocess.CompletedProcess[str]:
    smoke_script = repo_root / "scripts" / "smoke_test.sh"
    env = dict(os.environ)
    env["PATH"] = f"{path_prefix}:{base_path}" if path_prefix else base_path
    cmd = f"source '{smoke_script}'\n{bash_body}"
    return subprocess.run(["bash", "-c", cmd], env=env, text=True, capture_output=True, check=False)


def _write_fake_lsof(bin_dir: Path, body: str) -> Path:
    bin_dir.mkdir(parents=True, exist_ok=True)
    lsof_path = bin_dir / "lsof"
    lsof_path.write_text(f"#!/usr/bin/env bash\n{body}\n", encoding="utf-8")
    lsof_path.chmod(0o755)
    return lsof_path


def test_smoke_audit_loopback_only_fails_closed_on_lsof_errors(repo_root: Path, tmp_path: Path) -> None:
    # 1. Missing lsof binary on PATH -> fail-closed (exit != 0)
    missing_res = _run_smoke_fn(repo_root, 'audit_loopback_only "$$" "test-missing-lsof"')
    assert missing_res.returncode != 0
    assert "lsof unavailable" in missing_res.stderr

    # 2. lsof emits stderr even with exit 0 -> fail-closed
    err_bin = tmp_path / "err_bin"
    _write_fake_lsof(err_bin, 'echo "lsof: permission denied" >&2\nexit 0')
    stderr_res = _run_smoke_fn(repo_root, 'audit_loopback_only "$$" "test-stderr"', path_prefix=str(err_bin))
    assert stderr_res.returncode != 0
    assert "lsof emitted stderr" in stderr_res.stderr

    # 3. lsof exits 2 -> fail-closed
    rc2_bin = tmp_path / "rc2_bin"
    _write_fake_lsof(rc2_bin, "exit 2")
    rc2_res = _run_smoke_fn(repo_root, 'audit_loopback_only "$$" "test-rc2"', path_prefix=str(rc2_bin))
    assert rc2_res.returncode != 0
    assert "exit code 2" in rc2_res.stderr

    # 4. Empty PID -> fail-closed (exit 1)
    ok_bin = tmp_path / "ok_bin"
    _write_fake_lsof(ok_bin, "exit 1")
    unset_res = _run_smoke_fn(repo_root, 'audit_loopback_only "" "test-unset-pid"', path_prefix=str(ok_bin))
    assert unset_res.returncode == 1
    assert "unset" in unset_res.stderr

    # 5. Non-existent PID before lsof -> exit 3 (process already exited, distinct from violation exit 1)
    dead_res = _run_smoke_fn(repo_root, 'audit_loopback_only "999999999" "test-dead-pid"', path_prefix=str(ok_bin))
    assert dead_res.returncode == 3
    assert "not running" in dead_res.stderr


def test_smoke_audit_loopback_only_rejects_non_loopback_remote_and_wildcard(
    repo_root: Path, tmp_path: Path
) -> None:
    # Local is 127.0.0.1, remote is external 93.184.216.34:443 -> must fail-closed
    ext_bin = tmp_path / "ext_bin"
    _write_fake_lsof(
        ext_bin,
        """cat <<'OUT'
COMMAND   PID  USER   FD   TYPE             DEVICE SIZE/OFF NODE NAME
Python  12345 user    4u  IPv4 0x1234567890abcdef      0t0  TCP 127.0.0.1:54321->93.184.216.34:443 (ESTABLISHED)
OUT
exit 0""",
    )
    ext_res = _run_smoke_fn(repo_root, 'audit_loopback_only "$$" "test-ext-remote"', path_prefix=str(ext_bin))
    assert ext_res.returncode == 1
    assert "non-loopback" in ext_res.stderr

    # Wildcard listen *:* -> must fail-closed (exit 1)
    wild_bin = tmp_path / "wild_bin"
    _write_fake_lsof(
        wild_bin,
        """cat <<'OUT'
COMMAND   PID  USER   FD   TYPE             DEVICE SIZE/OFF NODE NAME
node    12345 user    4u  IPv4 0x1234567890abcdef      0t0  UDP *:*
OUT
exit 0""",
    )
    wild_res = _run_smoke_fn(repo_root, 'audit_loopback_only "$$" "test-wildcard"', path_prefix=str(wild_bin))
    assert wild_res.returncode == 1
    assert "non-loopback" in wild_res.stderr

    # Violation detected by lsof when target process exits during/after lsof -> MUST still return 1 (never 3)
    race_bin = tmp_path / "race_bin"
    _write_fake_lsof(
        race_bin,
        """if [ -n "${RACE_TARGET_PID:-}" ]; then
  kill -TERM "${RACE_TARGET_PID}" 2>/dev/null || true
fi
cat <<'OUT'
COMMAND   PID  USER   FD   TYPE             DEVICE SIZE/OFF NODE NAME
node    12345 user    4u  IPv4 0x1234567890abcdef      0t0  TCP 127.0.0.1:54321->93.184.216.34:443 (ESTABLISHED)
OUT
exit 0""",
    )
    race_body = """
sleep 10 &
target_pid=$!
export RACE_TARGET_PID="${target_pid}"
rc=0
audit_loopback_only "${target_pid}" "test-violation-after-exit" || rc=$?
wait "${target_pid}" 2>/dev/null || true
exit "${rc}"
"""
    race_res = _run_smoke_fn(repo_root, race_body, path_prefix=str(race_bin))
    assert race_res.returncode == 1
    assert "non-loopback" in race_res.stderr


def test_smoke_audit_loopback_only_allows_strictly_loopback_and_zero_sockets(
    repo_root: Path, tmp_path: Path
) -> None:
    # Valid loopback LISTEN + ESTABLISHED (both IPv4 and IPv6) -> exit 0
    loop_bin = tmp_path / "loop_bin"
    _write_fake_lsof(
        loop_bin,
        """cat <<'OUT'
COMMAND   PID  USER   FD   TYPE             DEVICE SIZE/OFF NODE NAME
Python  12345 user    3u  IPv4 0x1234567890abcdef      0t0  TCP 127.0.0.1:18008 (LISTEN)
Python  12345 user    4u  IPv4 0x1234567890abcdef      0t0  TCP 127.0.0.1:54321->127.0.0.1:18008 (ESTABLISHED)
Python  12345 user    5u  IPv6 0x1234567890abcdef      0t0  TCP [::1]:18008 (LISTEN)
Python  12345 user    6u  IPv6 0x1234567890abcdef      0t0  TCP [::1]:54321->[::1]:18008 (ESTABLISHED)
OUT
exit 0""",
    )
    loop_res = _run_smoke_fn(repo_root, 'audit_loopback_only "$$" "test-loopback"', path_prefix=str(loop_bin))
    assert loop_res.returncode == 0, loop_res.stderr
    assert "strictly loopback" in loop_res.stderr

    # Alive process with 0 open IP sockets (lsof exits 1, stdout & stderr empty) -> exit 0
    zero_bin = tmp_path / "zero_bin"
    _write_fake_lsof(zero_bin, "exit 1")
    zero_res = _run_smoke_fn(repo_root, 'audit_loopback_only "$$" "test-zero"', path_prefix=str(zero_bin))
    assert zero_res.returncode == 0, zero_res.stderr
    assert "0 open IP sockets" in zero_res.stderr


def test_laya_fallback_without_sandbox_and_without_lsof_fails_closed(repo_root: Path) -> None:
    res = _run_smoke_fn(repo_root, "SANDBOX_STRICT_OK=0\nrun_laya_smoke")
    assert res.returncode != 0
    assert "fail-closed" in res.stderr


def test_laya_fallback_audit_failure_after_target_exit_fails_closed(
    repo_root: Path, tmp_path: Path
) -> None:
    """B1 regression: check 1 returns 0, check 2 returns 1 after target exits -> MUST fail-closed."""
    fake_bin = tmp_path / "bin"
    _write_fake_lsof(fake_bin, "exit 1")

    payload_file = tmp_path / "payload.json"
    payload_file.write_text("{}", encoding="utf-8")

    # Scenario A: 1st audit passes (0), 2nd audit detects violation (1) after target exits cleanly (exit 0).
    # Must fail-closed (rc == 1), must NOT report passed, and must NOT enter validate_smoke_response.
    release_fail = tmp_path / "release_fail"
    count_fail = tmp_path / "count_fail"
    count_fail.write_text("0\n", encoding="utf-8")
    exited_marker = tmp_path / "target_exited_before_return"
    fail_body = f"""
SANDBOX_STRICT_OK=0
SCRATCH_DIR='{tmp_path}'
PAYLOAD_FILE='{payload_file}'
node() {{
  while [ ! -f '{release_fail}' ]; do
    sleep 0.01
  done
  echo '{{}}'
  return 0
}}
audit_loopback_only() {{
  local pid="$1"
  local c
  c="$(cat '{count_fail}')"
  c=$((c + 1))
  echo "${{c}}" > '{count_fail}'
  if [ "${{c}}" -eq 1 ]; then
    return 0
  fi
  : > '{release_fail}'
  local i=0
  while [ "$i" -lt 100 ] && kill -0 "${{pid}}" 2>/dev/null; do
    sleep 0.01
    i=$((i + 1))
  done
  if ! kill -0 "${{pid}}" 2>/dev/null; then
    echo "exited" > '{exited_marker}'
  fi
  echo "AUDIT: external socket detected; returning 1 after target exit" >&2
  return 1
}}
validate_smoke_response() {{
  echo "VALIDATOR_REACHED"
}}
run_laya_smoke
"""
    fail_res = _run_smoke_fn(repo_root, fail_body, path_prefix=str(fake_bin))
    assert fail_res.returncode == 1, f"expected fail-closed exit 1, got {fail_res.returncode}\nstdout={fail_res.stdout}\nstderr={fail_res.stderr}"
    assert count_fail.read_text(encoding="utf-8").strip() == "2"
    assert exited_marker.is_file(), "target process should have exited before audit_loopback_only returned 1"
    assert "AUDIT: external socket detected" in fail_res.stderr
    assert "Fallback live network audit passed" not in fail_res.stderr
    assert "VALIDATOR_REACHED" not in fail_res.stdout

    # Scenario B: 1st audit passes (0), 2nd audit observes natural process exit before lsof (3).
    # Must pass and reach validate_smoke_response.
    release_ok = tmp_path / "release_ok"
    count_ok = tmp_path / "count_ok"
    count_ok.write_text("0\n", encoding="utf-8")
    ok_body = f"""
SANDBOX_STRICT_OK=0
SCRATCH_DIR='{tmp_path}'
PAYLOAD_FILE='{payload_file}'
node() {{
  while [ ! -f '{release_ok}' ]; do
    sleep 0.01
  done
  echo '{{}}'
  return 0
}}
audit_loopback_only() {{
  local pid="$1"
  local c
  c="$(cat '{count_ok}')"
  c=$((c + 1))
  echo "${{c}}" > '{count_ok}'
  if [ "${{c}}" -eq 1 ]; then
    return 0
  fi
  : > '{release_ok}'
  return 3
}}
validate_smoke_response() {{
  echo "VALIDATOR_REACHED"
}}
run_laya_smoke
"""
    ok_res = _run_smoke_fn(repo_root, ok_body, path_prefix=str(fake_bin))
    assert ok_res.returncode == 0, f"expected exit 0 on natural exit (rc=3), got {ok_res.returncode}\nstderr={ok_res.stderr}"
    assert count_ok.read_text(encoding="utf-8").strip() == "2"
    assert "Fallback live network audit passed (1 checks)." in ok_res.stderr
    assert "VALIDATOR_REACHED" in ok_res.stdout


def test_kev_checkpoint_revisions_pinned_and_shared(repo_root: Path) -> None:
    serve_script = repo_root / "scripts" / "serve_kev.sh"
    install_script = repo_root / "scripts" / "install_kev.sh"
    res = subprocess.run(
        [
            "bash",
            "-c",
            f"source '{serve_script}'\necho \"$KEV_08B_RUN\"\necho \"$KEV_4B_RUN\"\nkevh_kev_run_for_size 0.8b\nkevh_kev_run_for_size 4b",
        ],
        text=True,
        capture_output=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    lines = res.stdout.strip().splitlines()
    assert len(lines) == 4
    assert lines[0] == lines[2] and lines[0].startswith("jaredpalmer/kev-0.8b@")
    assert lines[1] == lines[3] and lines[1].startswith("jaredpalmer/kev-4b@")
    rev_08b = lines[0].split("@", 1)[1]
    rev_4b = lines[1].split("@", 1)[1]
    assert len(rev_08b) == 40 and all(c in "0123456789abcdef" for c in rev_08b)
    assert len(rev_4b) == 40 and all(c in "0123456789abcdef" for c in rev_4b)
    assert 'source "${SCRIPT_DIR}/serve_kev.sh"' in install_script.read_text(encoding="utf-8")


def test_serve_kev_script_run_override_and_bash32_compat(repo_root: Path, tmp_path: Path) -> None:
    serve_script = repo_root / "scripts" / "serve_kev.sh"

    # 1. Bash syntax check
    syntax = subprocess.run(
        ["bash", "-n", str(serve_script)],
        text=True,
        capture_output=True,
        check=False,
    )
    assert syntax.returncode == 0, syntax.stderr

    # Prepare fake vendor/kev and fake uv binary to capture exact invocation args & env
    fake_vendor = tmp_path / "vendor"
    fake_py = fake_vendor / "kev" / ".venv" / "bin" / "python"
    fake_py.parent.mkdir(parents=True, exist_ok=True)
    fake_py.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    fake_py.chmod(0o755)

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir(parents=True, exist_ok=True)
    capture_file = tmp_path / "uv_capture.txt"
    fake_uv = fake_bin / "uv"
    fake_uv.write_text(
        "#!/usr/bin/env bash\n"
        f'printf "HF_HUB_OFFLINE=%s\\nTRANSFORMERS_OFFLINE=%s\\nARGS=%s\\n" '
        '"${HF_HUB_OFFLINE:-}" "${TRANSFORMERS_OFFLINE:-}" "$*" > '
        f"'{capture_file}'\n"
        "exit 0\n",
        encoding="utf-8",
    )
    fake_uv.chmod(0o755)

    ckpt_dir = tmp_path / "lora-ckpt-r16"
    ckpt_dir.mkdir(parents=True, exist_ok=True)
    (ckpt_dir / "head.pt").write_text("dummy", encoding="utf-8")

    base_env = dict(os.environ)
    base_env["PATH"] = f"{fake_bin}:/usr/bin:/bin"
    base_env["KEVH_VENDOR_DIR"] = str(fake_vendor)
    base_env.pop("KEVH_KEV_RUN", None)

    # 2. Default behavior unchanged: serve_kev.sh 4b 18109
    default_res = subprocess.run(
        ["bash", str(serve_script), "4b", "18109"],
        env=base_env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert default_res.returncode == 0, default_res.stderr
    cap_default = capture_file.read_text(encoding="utf-8")
    assert "HF_HUB_OFFLINE=1" in cap_default
    assert "TRANSFORMERS_OFFLINE=1" in cap_default
    assert "--run jaredpalmer/kev-4b@" in cap_default
    assert "--host 127.0.0.1 --port 18109" in cap_default

    # 3. Explicit --run <local_dir> overrides pinned HF ref
    override_res = subprocess.run(
        ["bash", str(serve_script), "4b", "18110", "--run", str(ckpt_dir)],
        env=base_env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert override_res.returncode == 0, override_res.stderr
    cap_override = capture_file.read_text(encoding="utf-8")
    assert "HF_HUB_OFFLINE=1" in cap_override
    assert "TRANSFORMERS_OFFLINE=1" in cap_override
    assert f"--run {ckpt_dir.resolve()}" in cap_override
    assert "--host 127.0.0.1 --port 18110" in cap_override

    # 4. KEVH_KEV_RUN env override works, and --run= flag takes precedence
    env_override = dict(base_env)
    env_override["KEVH_KEV_RUN"] = str(ckpt_dir)
    env_res = subprocess.run(
        ["bash", str(serve_script), "4b", "18111"],
        env=env_override,
        text=True,
        capture_output=True,
        check=False,
    )
    assert env_res.returncode == 0, env_res.stderr
    assert f"--run {ckpt_dir.resolve()}" in capture_file.read_text(encoding="utf-8")

    # 5. Non-existent local checkpoint dir fails closed with exit 2
    missing_dir = tmp_path / "does-not-exist-ckpt"
    missing_res = subprocess.run(
        ["bash", str(serve_script), "4b", "18112", "--run", str(missing_dir)],
        env=base_env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert missing_res.returncode == 2
    assert "not found" in missing_res.stderr.lower() or "directory" in missing_res.stderr.lower()


def test_serve_kev_resolve_kev_temperature_and_export(
    repo_root: Path,
    tmp_path: Path,
) -> None:
    serve_script = repo_root / "scripts" / "serve_kev.sh"

    fake_repo = tmp_path / "repo"
    ckpt_dir = fake_repo / ".scratch" / "lora" / "checkpoints" / "kev-4b-r16"
    ckpt_dir.mkdir(parents=True, exist_ok=True)
    (ckpt_dir / "head.pt").write_text("dummy", encoding="utf-8")
    (ckpt_dir / "lora_calibration.json").write_text(
        json.dumps({"temperature": 1.145855, "fitted_split": "val"}, indent=2),
        encoding="utf-8",
    )

    # Wire real verification dependencies into fake_repo so verify_report_dict() runs end-to-end
    (fake_repo / "src").symlink_to(repo_root / "src")
    (fake_repo / "config").symlink_to(repo_root / "config")
    (fake_repo / "data").symlink_to(repo_root / "data")
    fake_scripts = fake_repo / "scripts"
    fake_scripts.mkdir(parents=True, exist_ok=True)
    (fake_scripts / "verify_benchmark.py").symlink_to(repo_root / "scripts" / "verify_benchmark.py")

    reports_dir = fake_repo / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    (reports_dir / "l2-baseline-benchmark.json").symlink_to(
        repo_root / "reports" / "l2-baseline-benchmark.json"
    )
    real_go_bench = json.loads(
        (repo_root / "reports" / "phase1-lora-benchmark.json").read_text(encoding="utf-8")
    )
    (reports_dir / "phase1-lora-benchmark.json").write_text(
        json.dumps(real_go_bench, indent=2), encoding="utf-8"
    )

    def _run_resolve(model_run_arg: str, root_arg: str, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ)
        env.pop("KEV_TEMPERATURE", None)
        if extra_env:
            env.update(extra_env)
        cmd = f"source '{serve_script}'\nkevh_resolve_kev_temperature '{model_run_arg}' '{root_arg}'"
        return subprocess.run(
            ["bash", "-c", cmd],
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )

    # 1. Verified GO phase1-lora-benchmark.json (passing real verify_report_dict) takes precedence over lora_calibration.json
    res_go = _run_resolve(str(ckpt_dir), str(fake_repo))
    assert res_go.returncode == 0, res_go.stderr
    assert float(res_go.stdout.strip()) == pytest.approx(1.14605)

    # 1b. Failed-gate or verify_report_dict-rejected report claiming verdict=GO must fall back to lora_calibration.json
    for bad_case, mutate in (
        ("ece_exceeded", lambda d: d.__setitem__("ece_calibrated", 0.9)),
        ("abstain_exceeded", lambda d: d.__setitem__("abstain_rate", 0.8)),
        ("fn_exceeded", lambda d: d.__setitem__("fn_rate", 0.5)),
        ("l2_fn_null", lambda d: d.__setitem__("l2_baseline_fn_rate", None)),
        (
            "relaxed_threshold_range",
            lambda d: d["thresholds_used"].__setitem__("abstain_threshold_range", [0.0, 1.0]),
        ),
        (
            "model_sample_count_mismatch",
            lambda d: d["models"]["kev-4b"].__setitem__("sample_count", 1),
        ),
        (
            "model_false_negative_rate_exceeded",
            lambda d: d["models"]["kev-4b"].__setitem__("false_negative_rate", 0.9),
        ),
    ):
        tampered = json.loads(json.dumps(real_go_bench))
        mutate(tampered)
        tampered["models"]["kev-4b"]["temperature"] = 1.8
        (reports_dir / "phase1-lora-benchmark.json").write_text(
            json.dumps(tampered, indent=2), encoding="utf-8"
        )
        res_tampered = _run_resolve(str(ckpt_dir), str(fake_repo))
        assert res_tampered.returncode == 0, res_tampered.stderr
        assert float(res_tampered.stdout.strip()) == pytest.approx(1.145855), (
            f"Expected fallback to lora_calibration.json for {bad_case}, "
            f"got {res_tampered.stdout.strip()!r}"
        )

    # 1c. Missing verification dependencies (e.g., verify_benchmark.py absent) must fail closed and fall back
    incomplete_repo = tmp_path / "incomplete_repo"
    inc_ckpt = incomplete_repo / ".scratch" / "lora" / "checkpoints" / "kev-4b-r16"
    inc_ckpt.mkdir(parents=True, exist_ok=True)
    (inc_ckpt / "lora_calibration.json").write_text(
        json.dumps({"temperature": 1.145855}, indent=2), encoding="utf-8"
    )
    (incomplete_repo / "config").symlink_to(repo_root / "config")
    inc_reports = incomplete_repo / "reports"
    inc_reports.mkdir(parents=True, exist_ok=True)
    tampered_inc = json.loads(json.dumps(real_go_bench))
    tampered_inc["models"]["kev-4b"]["sample_count"] = 1
    tampered_inc["models"]["kev-4b"]["temperature"] = 1.8
    (inc_reports / "phase1-lora-benchmark.json").write_text(
        json.dumps(tampered_inc, indent=2), encoding="utf-8"
    )
    res_inc = _run_resolve(str(inc_ckpt), str(incomplete_repo))
    assert res_inc.returncode == 0, res_inc.stderr
    assert float(res_inc.stdout.strip()) == pytest.approx(1.145855)

    # Restore valid GO benchmark report
    (reports_dir / "phase1-lora-benchmark.json").write_text(
        json.dumps(real_go_bench, indent=2), encoding="utf-8"
    )

    # 2. Unmatched temporary checkpoint dir with lora_calibration.json falls back to calibration JSON
    other_ckpt = tmp_path / "other-lora-ckpt"
    other_ckpt.mkdir(parents=True, exist_ok=True)
    (other_ckpt / "lora_calibration.json").write_text(
        json.dumps({"temperature": 1.145855}, indent=2), encoding="utf-8"
    )
    res_cal = _run_resolve(str(other_ckpt), str(fake_repo))
    assert res_cal.returncode == 0, res_cal.stderr
    assert float(res_cal.stdout.strip()) == pytest.approx(1.145855)

    # 3. Explicit KEV_TEMPERATURE=1.0 is preserved without overwriting (protects bench/runner.py)
    res_explicit = _run_resolve(str(ckpt_dir), str(fake_repo), {"KEV_TEMPERATURE": "1.0"})
    assert res_explicit.returncode == 0, res_explicit.stderr
    assert res_explicit.stdout.strip() == "1.0"

    # 3b. Invalid explicit KEV_TEMPERATURE fails closed with exit code 2
    for bad_t in ("not-a-number", "0", "-1.5", "nan", "inf"):
        res_bad = _run_resolve(str(ckpt_dir), str(fake_repo), {"KEV_TEMPERATURE": bad_t})
        assert res_bad.returncode == 2, f"expected exit 2 for KEV_TEMPERATURE={bad_t!r}"

    # 4. Zero-shot HF repo ref returns empty string without forcing KEV_TEMPERATURE
    res_hf = _run_resolve("jaredpalmer/kev-4b@6cfce5c2fa4b4bd64026336ab649c5ca78857d52", str(fake_repo))
    assert res_hf.returncode == 0, res_hf.stderr
    assert res_hf.stdout.strip() == ""

    # 5. End-to-end serve_kev.sh exports KEV_TEMPERATURE when --run has lora_calibration.json
    fake_vendor = tmp_path / "vendor"
    fake_py = fake_vendor / "kev" / ".venv" / "bin" / "python"
    fake_py.parent.mkdir(parents=True, exist_ok=True)
    fake_py.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    fake_py.chmod(0o755)

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir(parents=True, exist_ok=True)
    cap_file = tmp_path / "uv_temp_capture.txt"
    fake_uv = fake_bin / "uv"
    fake_uv.write_text(
        "#!/usr/bin/env bash\n"
        f'printf "KEV_TEMPERATURE=%s\\nARGS=%s\\n" "${{KEV_TEMPERATURE:-<UNSET>}}" "$*" > \'{cap_file}\'\n'
        "exit 0\n",
        encoding="utf-8",
    )
    fake_uv.chmod(0o755)

    run_env = dict(os.environ)
    run_env["PATH"] = f"{fake_bin}:/usr/bin:/bin"
    run_env["KEVH_VENDOR_DIR"] = str(fake_vendor)
    run_env.pop("KEVH_KEV_RUN", None)
    run_env.pop("KEV_TEMPERATURE", None)

    e2e_cal = subprocess.run(
        ["bash", str(serve_script), "4b", "18113", "--run", str(other_ckpt)],
        env=run_env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert e2e_cal.returncode == 0, e2e_cal.stderr
    assert "KEV_TEMPERATURE=1.145855" in cap_file.read_text(encoding="utf-8")
    assert "Using calibrated temperature KEV_TEMPERATURE=1.145855" in e2e_cal.stderr

    # Explicit KEV_TEMPERATURE=1.0 is respected by serve_kev.sh end-to-end
    run_env_raw = dict(run_env)
    run_env_raw["KEV_TEMPERATURE"] = "1.0"
    e2e_raw = subprocess.run(
        ["bash", str(serve_script), "4b", "18114", "--run", str(other_ckpt)],
        env=run_env_raw,
        text=True,
        capture_output=True,
        check=False,
    )
    assert e2e_raw.returncode == 0, e2e_raw.stderr
    assert "KEV_TEMPERATURE=1.0" in cap_file.read_text(encoding="utf-8")

    # Zero-shot HF ref leaves KEV_TEMPERATURE unset
    e2e_hf = subprocess.run(
        ["bash", str(serve_script), "4b", "18115"],
        env=run_env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert e2e_hf.returncode == 0, e2e_hf.stderr
    assert "KEV_TEMPERATURE=<UNSET>" in cap_file.read_text(encoding="utf-8")
