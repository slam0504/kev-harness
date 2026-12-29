"""BDD acceptance tests for SEC003 decimal false-positive exclusion (KEVS3)."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
from types import ModuleType

import pytest

from kevh import secrets
from kevh.dataset import schema

WORKTREE_ROOT = Path(__file__).resolve().parents[1]
PATTERNS_PATH = WORKTREE_ROOT / "config" / "secret_patterns.txt"
TEST_MODULE_CLASS = "tests.test_sec003_decimal_fp_bdd.TestSec003DecimalFpBdd"


def record_data_source(case_id: str, test_id: str, mode: str, detail: str) -> None:
    """Append a data-source provenance record when AC_RUN_DIR is configured."""
    run_dir = os.environ.get("AC_RUN_DIR", "").strip()
    if not run_dir:
        return
    out_path = Path(run_dir) / "data-sources.jsonl"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "case": case_id,
        "test": test_id,
        "mode": mode,
        "detail": detail,
    }
    with out_path.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _load_worktree_patterns() -> list[secrets.SecretPattern]:
    schema._cached_secret_patterns.cache_clear()
    return secrets.load_patterns(PATTERNS_PATH)


def _load_run_benchmark_module() -> ModuleType:
    script_path = WORKTREE_ROOT / "scripts" / "run_benchmark.py"
    spec = importlib.util.spec_from_file_location("kevh_run_benchmark_under_test", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run_secret_scan_cli(
    python_exe: str,
    target_path: Path,
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["KEV_HARNESS_PRIVATE_DIR"] = ""
    env["PYTHONPATH"] = str(WORKTREE_ROOT / "src")
    return subprocess.run(
        [
            python_exe,
            str(WORKTREE_ROOT / "scripts" / "secret_scan.py"),
            "--root",
            str(target_path),
            "--patterns",
            str(PATTERNS_PATH),
            "--json",
        ],
        cwd=str(WORKTREE_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


class TestSec003DecimalFpBdd:
    """Acceptance test suite covering KEVS3_S01_1 through KEVS3_S03_1."""

    def test_KEVS3_S01_1_decimal_metrics_not_flagged_or_redacted(self) -> None:
        record_data_source(
            "KEVS3_S01_1",
            f"{TEST_MODULE_CLASS}::test_KEVS3_S01_1_decimal_metrics_not_flagged_or_redacted",
            "fake",
            "In-memory dynamic positive, negative, multi-digit, and JSON-string decimal numbers",
        )
        patterns = _load_worktree_patterns()

        pos_dec = "0." + "0992" + "413725"
        neg_dec = "-0." + "0912" + "345678"
        multi_dec = "12." + "0912" + "345678"
        str_dec_field = '"confidence_sum": "' + "0." + "0992" + "413725" + '"'

        samples = {
            "positive_float": f'"ece_raw": {pos_dec}',
            "negative_float": f'"ece_delta": {neg_dec}',
            "multi_digit_float": f'"score": {multi_dec}',
            "json_string_decimal": str_dec_field,
            "combined_json": (
                "{\n"
                f'  "ece_raw": {pos_dec},\n'
                f'  "ece_delta": {neg_dec},\n'
                f'  "score": {multi_dec},\n'
                f"  {str_dec_field}\n"
                "}\n"
            ),
        }

        for label, text in samples.items():
            findings = secrets.scan_text(text, patterns=patterns, file_path=f"{label}.json")
            assert findings == [], f"{label} unexpectedly flagged: {findings}"  # AC-ASSERT: KEVS3_S01_1 正負小數、多位整數小數與 JSON 字串小數皆不得觸發 scan_text 發現
            sanitized = schema.sanitize_text(text, patterns=patterns)
            assert sanitized == text and "[REDACTED_SEC003]" not in sanitized  # AC-ASSERT: KEVS3_S01_1 sanitize_text 必須原樣保留小數數值、不得插入 [REDACTED_SEC003]

    def test_KEVS3_S01_2_mixed_decimal_sha256_and_real_leak_distinguished(self) -> None:
        record_data_source(
            "KEVS3_S01_2",
            f"{TEST_MODULE_CLASS}::test_KEVS3_S01_2_mixed_decimal_sha256_and_real_leak_distinguished",
            "fake",
            "In-memory multi-line JSON mixing decimal float, 64-char SHA-256 hex, and real mobile/email leaks",
        )
        patterns = _load_worktree_patterns()

        dec_val = "0." + "0992" + "413725"
        sha256_hex = ("a" * 10) + "09" + "12345678" + ("b" * 44)
        assert len(sha256_hex) == 64
        real_mobile = "0912" + "345678"
        real_email = "alice" + "@" + "example" + ".org"

        mixed_mobile_json = "\n".join(
            [
                "{",
                f'  "ece_raw": {dec_val},',
                f'  "source_sha256": "{sha256_hex}",',
                f'  "note": "call {real_mobile}"',
                "}",
            ]
        )
        mobile_findings = secrets.scan_text(
            mixed_mobile_json,
            patterns=patterns,
            file_path="mixed_mobile.json",
        )
        assert [(f["line"], f["rule_id"]) for f in mobile_findings] == [(4, "SEC003")]  # AC-ASSERT: KEVS3_S01_2 混合報告中僅真實 10 碼手機行觸發 SEC003，小數行與 SHA-256 行皆不誤報

        mixed_email_json = "\n".join(
            [
                "{",
                f'  "ece_raw": {dec_val},',
                f'  "source_sha256": "{sha256_hex}",',
                f'  "contact": "{real_email}"',
                "}",
            ]
        )
        email_findings = secrets.scan_text(
            mixed_email_json,
            patterns=patterns,
            file_path="mixed_email.json",
        )
        assert [(f["line"], f["rule_id"]) for f in email_findings] == [(4, "SEC003")]  # AC-ASSERT: KEVS3_S01_2 混合報告中僅真實 email 行觸發 SEC003，小數行與 SHA-256 行皆不誤報

    def test_KEVS3_S02_1_real_ten_digit_mobile_boundaries_still_flagged(self) -> None:
        record_data_source(
            "KEVS3_S02_1",
            f"{TEST_MODULE_CLASS}::test_KEVS3_S02_1_real_ten_digit_mobile_boundaries_still_flagged",
            "fake",
            "In-memory dynamic real 10-digit mobile across 5 non-decimal boundary contexts",
        )
        patterns = _load_worktree_patterns()
        mobile = "0912" + "345678"

        boundary_cases = {
            "quoted": f'"{mobile}"',
            "tel_kv": f"tel={mobile}",
            "trailing_period": f"call {mobile}.",
            "zh_period_prefix": f"電話.{mobile}",
            "ascii_period_prefix": f"note.{mobile}",
            "numbered_list_space": f"1. {mobile}",
        }

        for label, text in boundary_cases.items():
            findings = secrets.scan_text(text, patterns=patterns, file_path=f"{label}.txt")
            sec003_hits = [f for f in findings if f["rule_id"] == "SEC003"]
            assert len(sec003_hits) >= 1, f"{label} missed SEC003: {findings}"  # AC-ASSERT: KEVS3_S02_1 所有真實 10 碼手機邊界情境（引號、鍵值對、句點前後、清單空白）皆須回傳至少 1 筆 SEC003

    def test_KEVS3_S02_2_existing_sec003_formats_still_flagged(self) -> None:
        record_data_source(
            "KEVS3_S02_2",
            f"{TEST_MODULE_CLASS}::test_KEVS3_S02_2_existing_sec003_formats_still_flagged",
            "fake",
            "In-memory dynamic existing SEC003 formats: dashed mobile, landline, email, HTTP/HTTPS URLs",
        )
        patterns = _load_worktree_patterns()

        existing_cases = {
            "dashed_mobile": "tel=" + "0912" + "-" + "345" + "-" + "678",
            "short_dashed_mobile": "tel=" + "0912" + "-" + "345678",
            "landline_paren": "tel=" + "(02)" + "23456789",
            "landline_dash": "tel=" + "02-" + "23456789",
            "email": "contact=" + "alice" + "@" + "example" + ".org",
            "http_url": "ref=" + "http" + "://" + "internal.invalid/doc",
            "https_url": "ref=" + "https" + "://" + "internal.invalid/doc",
        }

        for label, text in existing_cases.items():
            findings = secrets.scan_text(text, patterns=patterns, file_path=f"{label}.txt")
            sec003_hits = [f for f in findings if f["rule_id"] == "SEC003"]
            assert len(sec003_hits) >= 1, f"{label} missed SEC003: {findings}"  # AC-ASSERT: KEVS3_S02_2 既有連字號手機、市話、email 與非白名單 HTTP/HTTPS URL 皆維持回傳 SEC003

    def test_KEVS3_S03_1_cli_and_benchmark_prewrite_gate_allow_decimal_and_block_leak(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        record_data_source(
            "KEVS3_S03_1",
            f"{TEST_MODULE_CLASS}::test_KEVS3_S03_1_cli_and_benchmark_prewrite_gate_allow_decimal_and_block_leak",
            "fake",
            "Subprocess secret_scan.py under sys.executable and system python3 plus stubbed run_benchmark.py pre-write scan in tmp_path",
        )

        dec_val = "0." + "0992" + "413725"
        cal_val = "0." + "0412" + "345678"
        real_mobile = "0912" + "345678"

        clean_json_path = tmp_path / "clean_benchmark.json"
        clean_json_path.write_text(
            json.dumps(
                {
                    "verdict": "GO",
                    "ece_raw": float(dec_val),
                    "ece_str": dec_val,
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

        leak_json_path = tmp_path / "leak_benchmark.json"
        leak_json_path.write_text(
            json.dumps(
                {
                    "verdict": "NO-GO",
                    "ece_raw": float(dec_val),
                    "note": f"call {real_mobile}",
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

        interpreters = [sys.executable]
        sys_python = Path("/usr/bin/python3")
        if sys_python.exists() and sys_python.resolve() != Path(sys.executable).resolve():
            interpreters.append(str(sys_python))

        for py_exe in interpreters:
            clean_res = _run_secret_scan_cli(py_exe, clean_json_path)
            assert clean_res.returncode == 0, clean_res.stderr or clean_res.stdout  # AC-ASSERT: KEVS3_S03_1 secret_scan.py --json 對純小數基準 JSON 必須回傳結束碼 0
            clean_payload = json.loads(clean_res.stdout)
            assert clean_payload["ok"] is True and clean_payload["findings_count"] == 0  # AC-ASSERT: KEVS3_S03_1 secret_scan.py JSON 輸出對純小數基準 JSON 必須為 ok=True 且 findings_count=0

            leak_res = _run_secret_scan_cli(py_exe, leak_json_path)
            assert leak_res.returncode == 1, leak_res.stdout  # AC-ASSERT: KEVS3_S03_1 secret_scan.py --json 對含真實手機之對照 JSON 必須回傳結束碼 1
            leak_payload = json.loads(leak_res.stdout)
            assert leak_payload["ok"] is False and any(
                f["rule_id"] == "SEC003" for f in leak_payload["findings"]
            )  # AC-ASSERT: KEVS3_S03_1 secret_scan.py JSON 輸出對含真實手機之對照 JSON 必須為 ok=False 且含 SEC003 發現

        run_benchmark = _load_run_benchmark_module()
        schema._cached_secret_patterns.cache_clear()
        orig_load_patterns = secrets.load_patterns
        monkeypatch.setenv("KEV_HARNESS_PRIVATE_DIR", "")
        monkeypatch.setattr(run_benchmark, "_REPO_ROOT", WORKTREE_ROOT)
        monkeypatch.setattr(
            run_benchmark.secrets,
            "load_patterns",
            lambda path=None: orig_load_patterns(PATTERNS_PATH if path is None else path),
        )

        def _make_stub_report(note_text: str | None) -> dict[str, object]:
            model_entry: dict[str, object] = {
                "model": "kev-4b",
                "ece_raw": float(dec_val),
                "ece_calibrated": float(cal_val),
                "temperature": 1.0,
                "latency_ms": {"p50": 10.0, "p95": 20.0},
                "peak_unified_memory_mb": 100.0,
                "abstain_rate": 0.05,
                "verdict": "GO",
                "verdict_reason": "synthetic",
            }
            if note_text is not None:
                model_entry["note"] = note_text
            return {
                "report_mode": "three_model",
                "verdict": "GO",
                "verdict_reason": "synthetic",
                "offline_proof": {
                    "mode": "offline",
                    "sandbox_loopback_kev": True,
                    "sandbox_strict_laya": True,
                    "lsof_checks_passed": True,
                    "outbound_sockets_detected": 0,
                },
                "models": [model_entry],
            }

        monkeypatch.setattr(
            run_benchmark,
            "run_offline_benchmark",
            lambda **kwargs: _make_stub_report(None),
        )
        monkeypatch.setattr(
            run_benchmark,
            "render_markdown_report",
            lambda report: f"# Synthetic Benchmark\n\n- ece_raw: {dec_val}\n",
        )
        ok_json = tmp_path / "ok.json"
        ok_md = tmp_path / "ok.md"
        rc_ok = run_benchmark.main(
            ["--offline", "--out-json", str(ok_json), "--out-md", str(ok_md)]
        )
        capsys.readouterr()
        assert rc_ok == 0  # AC-ASSERT: KEVS3_S03_1 run_benchmark.py 對僅含小數之基準報告必須回傳結束碼 0
        assert ok_json.is_file() and ok_md.is_file()  # AC-ASSERT: KEVS3_S03_1 run_benchmark.py 掃描通過後必須寫出目標 JSON 與 MD 檔案

        monkeypatch.setattr(
            run_benchmark,
            "run_offline_benchmark",
            lambda **kwargs: _make_stub_report(f"call {real_mobile}"),
        )
        monkeypatch.setattr(
            run_benchmark,
            "render_markdown_report",
            lambda report: f"# Synthetic Benchmark\n\n- note: call {real_mobile}\n",
        )
        bad_json = tmp_path / "bad.json"
        bad_md = tmp_path / "bad.md"
        rc_bad = run_benchmark.main(
            ["--offline", "--out-json", str(bad_json), "--out-md", str(bad_md)]
        )
        captured_bad = capsys.readouterr()
        assert rc_bad == 1  # AC-ASSERT: KEVS3_S03_1 run_benchmark.py 對含真實手機之報告必須回傳結束碼 1
        assert "SEC003" in captured_bad.err  # AC-ASSERT: KEVS3_S03_1 run_benchmark.py 阻擋寫出時必須於 stderr 回報 SEC003
        assert not bad_json.exists() and not bad_md.exists()  # AC-ASSERT: KEVS3_S03_1 run_benchmark.py 寫前掃描失敗時不得建立任何 JSON 或 MD 輸出檔
