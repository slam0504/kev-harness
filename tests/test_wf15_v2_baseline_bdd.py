"""BDD acceptance tests for WF-15 code-window fix and public v2 baseline (KEVV2)."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from kevh import registry
from kevh.dataset.extractors import wf_01, wf_03, wf_08, wf_12, wf_15
from kevh.dataset.schema import SourceDoc
from kevh.dataset.sources import extract_code_units

TARGET_WORKFLOW_COMMIT = "10e02df3b0f1a52b958e9f4756825cf8e5e51320"
PUBLIC_WF_MODULES = (wf_01, wf_03, wf_08, wf_12, wf_15)
TEST_MODULE_CLASS = "tests.test_wf15_v2_baseline_bdd.TestWf15V2BaselineBdd"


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


def _make_source_doc(rel_path: str, lines: list[str], *, split: str = "train") -> SourceDoc:
    return SourceDoc(
        alias="workflow",
        rel_path=rel_path,
        source_ref=f"@workflow/{rel_path}",
        source_sha256="a" * 64,
        split=split,
        text="\n".join(lines),
        lines=tuple(lines),
    )


def _read_jsonl(path: Path) -> list[dict[str, object]]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


_REPO_SURFACE_EXCLUDED_TOP_DIRS = frozenset(
    {".git", ".venv", "node_modules", "vendor", ".models", ".private"}
)


def _snapshot_tree_sha256(root: Path) -> dict[str, str]:
    snapshot: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        if path.is_dir():
            snapshot[f"{rel}/"] = "<dir>"
        elif path.is_file():
            snapshot[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
        else:
            snapshot[rel] = "<other>"
    return snapshot


def _snapshot_repo_surface(repo_root: Path) -> tuple[dict[str, str], list[str]]:
    surface: dict[str, str] = {}

    def _walk(directory: Path) -> None:
        for entry in sorted(directory.iterdir(), key=lambda p: p.name):
            if directory == repo_root and entry.name in _REPO_SURFACE_EXCLUDED_TOP_DIRS:
                continue
            rel = entry.relative_to(repo_root).as_posix()
            if entry.is_symlink():
                surface[rel] = f"<symlink:{os.readlink(entry)}>"
            elif entry.is_dir():
                surface[f"{rel}/"] = "<dir>"
                _walk(entry)
            elif entry.is_file():
                surface[rel] = hashlib.sha256(entry.read_bytes()).hexdigest()
            else:
                surface[rel] = "<other>"

    _walk(repo_root)
    parent_entries = sorted(p.name for p in repo_root.parent.iterdir())
    return surface, parent_entries


def _run_public_cli(
    repo_root: Path,
    *args: str,
    env_overrides: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["KEV_HARNESS_PRIVATE_DIR"] = ""
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if env_overrides:
        env.update(env_overrides)
    return subprocess.run(
        [sys.executable, "-B", str(repo_root / "scripts" / "build_dataset.py"), "--public", *args],
        cwd=str(repo_root),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _build_workflow_git_fixture(wf_real: Path, wf_dir: Path, rev: str) -> str:
    wf_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", str(wf_dir)], capture_output=True, check=True)
    subprocess.run(["git", "-C", str(wf_dir), "config", "user.name", "fixture"], capture_output=True, check=True)
    subprocess.run(
        ["git", "-C", str(wf_dir), "config", "user.email", "fixture-local"],
        capture_output=True,
        check=True,
    )
    unique_rel_paths = sorted(
        {rel_path for mod in PUBLIC_WF_MODULES for _alias, rel_path, _split in mod.SOURCE_SPECS}
    )
    for rel_path in unique_rel_paths:
        blob = subprocess.run(
            ["git", "-C", str(wf_real), "--no-optional-locks", "show", f"{rev}:{rel_path}"],
            capture_output=True,
            check=True,
        )
        dest = wf_dir / rel_path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(blob.stdout)
    subprocess.run(["git", "-C", str(wf_dir), "add", "-A"], capture_output=True, check=True)
    subprocess.run(
        ["git", "-C", str(wf_dir), "commit", "--no-verify", "-m", "fixture at target commit"],
        capture_output=True,
        check=True,
    )
    head = subprocess.run(
        ["git", "-C", str(wf_dir), "--no-optional-locks", "rev-parse", "--verify", "HEAD^{commit}"],
        capture_output=True,
        text=True,
        check=True,
    )
    return head.stdout.strip()


class TestWf15V2BaselineBdd:
    """BDD acceptance scenarios for KEVV2."""

    def test_KEVV2_S01_1_dense_code_window_advances_without_losing_tail_line(self) -> None:
        record_data_source(
            "KEVV2_S01_1",
            f"{TEST_MODULE_CLASS}::test_KEVV2_S01_1_dense_code_window_advances_without_losing_tail_line",
            "fake",
            "In-memory 16-line dense SourceDoc without function anchors (>400 chars in L1-L15, sentinel at L16)",
        )
        lines = [f"step_{idx:02d}_value = 'payload_{'x' * 10}'" for idx in range(1, 16)]
        assert len("\n".join(lines)) > 400
        lines.append("tail_marker = 'TAIL_SENTINEL_L16_" + ("z" * 95) + "'")
        doc = _make_source_doc("scripts/dense_block.py", lines)

        units = extract_code_units(doc, window_lines=16, max_chars=400, min_chars=110)

        assert len(units) >= 2  # AC-ASSERT: KEVV2_S01_1 超過字元預算應拆分出至少兩個視窗而非單一截斷視窗
        assert all(len(u.text) <= 400 for u in units)  # AC-ASSERT: KEVV2_S01_1 所有輸出 unit 長度不得超過 max_chars=400
        assert units[0].end_line < 16  # AC-ASSERT: KEVV2_S01_1 第一個視窗必須在整行邊界停止且小於第 16 行
        assert units[1].start_line == units[0].end_line + 1  # AC-ASSERT: KEVV2_S01_1 第二個視窗必須緊接前一視窗實際消耗行號後展開
        assert any("TAIL_SENTINEL_L16" in u.text for u in units)  # AC-ASSERT: KEVV2_S01_1 第 16 行關鍵字必須完整保留於輸出 units 中
        assert units[0].text == "\n".join(lines[: units[0].end_line]).strip()  # AC-ASSERT: KEVV2_S01_1 第一個視窗內容必須與其行號範圍完全一致
        assert lines[15] in units[1].text  # AC-ASSERT: KEVV2_S01_1 第二個視窗必須直接包含完整第 16 尾行

        short_tail_lines = ["x" * 25 for _ in range(15)] + ["echo 聚焦權限邊界檢查"]
        units_short = extract_code_units(
            _make_source_doc("scripts/dense_short_tail.sh", short_tail_lines),
            window_lines=16,
            max_chars=400,
            min_chars=110,
        )
        assert len(units_short) == 2  # AC-ASSERT: KEVV2_S01_1 無填充短尾行反例應產出 2 個視窗，不得因 min_chars 丟棄第 16 行
        assert units_short[0].end_line == 15  # AC-ASSERT: KEVV2_S01_1 無填充反例第一個視窗應停於第 15 行
        assert units_short[1].start_line == 16  # AC-ASSERT: KEVV2_S01_1 無填充反例第二個視窗起始行必須為第 16 行
        assert units_short[1].end_line == 16  # AC-ASSERT: KEVV2_S01_1 無填充反例第二個視窗結束行必須為第 16 行
        assert units_short[1].text == "echo 聚焦權限邊界檢查"  # AC-ASSERT: KEVV2_S01_1 無填充短尾行內容必須完整保留

        lines_r2a = ["x" * 5] * 14 + ["echo 聚焦權限邊界檢查", "y" * 395]
        units_r2a = extract_code_units(
            _make_source_doc("scripts/r2_counterexample_a.sh", lines_r2a),
            window_lines=16,
            max_chars=400,
            min_chars=110,
        )
        assert len(units_r2a) == 2  # AC-ASSERT: KEVV2_S01_1 Codex R2 反例 A 應產出 2 個視窗，不得因首窗未達 min_chars 丟棄第 1-15 行
        assert units_r2a[0].start_line == 1  # AC-ASSERT: KEVV2_S01_1 Codex R2 反例 A 第一視窗起始行必須為第 1 行
        assert units_r2a[0].end_line == 15  # AC-ASSERT: KEVV2_S01_1 Codex R2 反例 A 第一視窗結束行必須為第 15 行
        assert units_r2a[1].start_line == 16  # AC-ASSERT: KEVV2_S01_1 Codex R2 反例 A 第二視窗起始行必須為第 16 行
        assert units_r2a[1].end_line == 16  # AC-ASSERT: KEVV2_S01_1 Codex R2 反例 A 第二視窗結束行必須為第 16 行
        assert "echo 聚焦權限邊界檢查" in units_r2a[0].text  # AC-ASSERT: KEVV2_S01_1 Codex R2 反例 A 第一視窗必須保留第 15 行權限訊號
        assert len(units_r2a[0].text) <= 400  # AC-ASSERT: KEVV2_S01_1 Codex R2 反例 A 第一視窗長度不得超過 max_chars=400
        assert len(units_r2a[1].text) <= 400  # AC-ASSERT: KEVV2_S01_1 Codex R2 反例 A 第二視窗長度不得超過 max_chars=400
        cand_r2a = wf_15.build_candidate(units_r2a[0], "train")
        assert cand_r2a is not None and cand_r2a.label == "high_risk_split"  # AC-ASSERT: KEVV2_S01_1 Codex R2 反例 A 第一視窗經 WF-15 分類必須為 high_risk_split
        assert "權限" in cand_r2a.state["l0_high_risk_signals"]  # AC-ASSERT: KEVV2_S01_1 Codex R2 反例 A 分類結果必須包含「權限」高風險訊號

        def _anchor_lines(last: str) -> list[str]:
            return (
                ["true"] * 15
                + [
                    "echo 聚焦權限邊界檢查",
                    "#" + "a" * 349,
                    "# b",
                    "f0() {",
                    "echo ok",
                    "}",
                ]
                + [f"f{i}() {{ :; }}" for i in range(1, 7)]
                + [last]
            )

        for anchor_label, last_line in (("7_anchors", "#7() { :; }"), ("8_anchors", "f7() { :; }")):
            units_anchor = extract_code_units(
                _make_source_doc(f"scripts/anchor_boundary_{anchor_label}.sh", _anchor_lines(last_line)),
                window_lines=16,
                max_chars=400,
                min_chars=110,
            )
            assert any(u.start_line == 1 and u.end_line == 16 for u in units_anchor)  # AC-ASSERT: KEVV2_S01_1 Codex R3 7/8 錨點對照組均須完整覆蓋 L1-L16 視窗
            assert any("echo 聚焦權限邊界檢查" in u.text for u in units_anchor)  # AC-ASSERT: KEVV2_S01_1 Codex R3 7/8 錨點對照組均須完整保留第 16 行權限訊號
            assert all(len(u.text) <= 400 for u in units_anchor)  # AC-ASSERT: KEVV2_S01_1 Codex R3 7/8 錨點對照組所有視窗長度不得超過 max_chars=400
            anchor_cands = [
                c
                for u in units_anchor
                for c in [wf_15.build_candidate(u, "train")]
                if c is not None and c.label == "high_risk_split"
            ]
            assert len(anchor_cands) >= 1  # AC-ASSERT: KEVV2_S01_1 Codex R3 7/8 錨點對照組經 WF-15 分類均須產出至少 1 筆 high_risk_split
            assert any("權限" in c.state["l0_high_risk_signals"] for c in anchor_cands)  # AC-ASSERT: KEVV2_S01_1 Codex R3 7/8 錨點對照組均須保留「權限」高風險訊號

        lines_anchor_trunc = [
            "f0() {",
            ": #" + ("a" * 95),
            ": #" + ("b" * 95),
            ": #" + ("c" * 95),
            ": #" + ("d" * 92),
            "echo 聚焦權限邊界檢查",
            "}",
        ] + [f"f{i}() {{ :; }}" for i in range(1, 8)]
        assert len("\n".join(lines_anchor_trunc[:5])) > 395
        units_anchor_trunc = extract_code_units(
            _make_source_doc("scripts/anchor_truncated_tail_8.sh", lines_anchor_trunc),
            window_lines=16,
            max_chars=400,
            min_chars=110,
        )
        assert all(len(u.text) <= 400 for u in units_anchor_trunc)  # AC-ASSERT: KEVV2_S01_1 8 錨點截斷尾行防回歸測試所有視窗不得超過 max_chars=400
        assert any(u.start_line == 6 and "echo 聚焦權限邊界檢查" in u.text for u in units_anchor_trunc)  # AC-ASSERT: KEVV2_S01_1 8 錨點單一函式截斷尾行必須由第 6 行起始之補充視窗補回
        trunc_cands = [
            c
            for u in units_anchor_trunc
            for c in [wf_15.build_candidate(u, "train")]
            if c is not None and c.label == "high_risk_split"
        ]
        assert len(trunc_cands) >= 1  # AC-ASSERT: KEVV2_S01_1 8 錨點截斷尾行補回後經 WF-15 分類必須產出 high_risk_split
        assert any("權限" in c.state["l0_high_risk_signals"] for c in trunc_cands)  # AC-ASSERT: KEVV2_S01_1 8 錨點截斷尾行補回分類結果必須包含「權限」高風險訊號

    def test_KEVV2_S01_2_long_single_line_empty_and_long_file_boundaries(self) -> None:
        record_data_source(
            "KEVV2_S01_2",
            f"{TEST_MODULE_CLASS}::test_KEVV2_S01_2_long_single_line_empty_and_long_file_boundaries",
            "fake",
            "In-memory SourceDoc fixtures for 520-char single line, empty file, and 1100-line file",
        )
        # (a) Single line > max_chars (520 chars) followed by NEXT_LINE_AFTER_LONG
        long_first = "single_long = '" + ("A" * 504) + "'"
        assert len(long_first) == 520
        lines_a = [
            long_first,
            "next_marker = 'NEXT_LINE_AFTER_LONG'",
            "pad_line_03 = 'boundary_padding_" + ("B" * 20) + "'",
            "pad_line_04 = 'boundary_padding_" + ("C" * 20) + "'",
            "pad_line_05 = 'boundary_padding_" + ("D" * 20) + "'",
            "pad_line_06 = 'boundary_padding_" + ("E" * 20) + "'",
        ]
        units_a = extract_code_units(
            _make_source_doc("scripts/long_single_line.py", lines_a),
            window_lines=16,
            max_chars=400,
            min_chars=110,
        )
        assert len(units_a) >= 2  # AC-ASSERT: KEVV2_S01_2 單行超長後應正常推進並產出後續視窗
        assert units_a[0].start_line == 1 and units_a[0].end_line == 1  # AC-ASSERT: KEVV2_S01_2 超長首行應獨立成單行視窗並推進至少 1 行
        assert len(units_a[0].text) <= 400  # AC-ASSERT: KEVV2_S01_2 超長單行視窗文字長度不得超過 max_chars=400
        assert any("NEXT_LINE_AFTER_LONG" in u.text for u in units_a[1:])  # AC-ASSERT: KEVV2_S01_2 緊接在超長行後的第 2 行不可被跳過遺失

        units_a_short = extract_code_units(
            _make_source_doc(
                "scripts/long_single_line_short_tail.sh",
                [long_first, "echo 聚焦權限邊界檢查"],
            ),
            window_lines=16,
            max_chars=400,
            min_chars=110,
        )
        assert len(units_a_short) == 2  # AC-ASSERT: KEVV2_S01_2 無填充兩行反例應保留超長首行與短第二行共 2 個視窗
        assert (
            units_a_short[0].start_line == 1
            and units_a_short[0].end_line == 1
            and len(units_a_short[0].text) <= 400
        )  # AC-ASSERT: KEVV2_S01_2 無填充兩行反例首行視窗應為 L1-L1 且不超過 400 字元
        assert (
            units_a_short[1].start_line == 2
            and units_a_short[1].end_line == 2
            and units_a_short[1].text == "echo 聚焦權限邊界檢查"
        )  # AC-ASSERT: KEVV2_S01_2 無填充兩行反例第 2 行短訊號必須完整保留為 L2-L2

        # (b) Empty file returns []
        units_b = extract_code_units(
            _make_source_doc("scripts/empty_file.py", []),
            window_lines=16,
            max_chars=400,
            min_chars=110,
        )
        assert units_b == []  # AC-ASSERT: KEVV2_S01_2 空白檔案應回傳空清單

        # (c) File > window_lines * 60 (1100 lines) finishes cleanly with strictly increasing start_line and zero gaps
        lines_c = [
            "echo 聚焦權限邊界檢查"
            if idx == 4
            else f"item_{idx:04d} = 'long_file_payload_{'k' * 87}'"
            for idx in range(1, 1101)
        ]
        units_c = extract_code_units(
            _make_source_doc("scripts/very_long_file.py", lines_c),
            window_lines=16,
            max_chars=400,
            min_chars=110,
        )
        assert len(units_c) > 0  # AC-ASSERT: KEVV2_S01_2 超過 window_lines*60 行的長檔應正常產出視窗不超時
        assert all(len(u.text) <= 400 for u in units_c)  # AC-ASSERT: KEVV2_S01_2 長檔所有視窗長度不得超過 max_chars=400
        assert all(
            units_c[i].start_line < units_c[i + 1].start_line for i in range(len(units_c) - 1)
        )  # AC-ASSERT: KEVV2_S01_2 長檔視窗 start_line 必須嚴格遞增
        assert units_c[0].start_line == 1  # AC-ASSERT: KEVV2_S01_2 長檔首個視窗必須從第 1 行開始
        assert units_c[-1].end_line == 1100  # AC-ASSERT: KEVV2_S01_2 長檔最後視窗必須完整涵蓋至第 1100 行
        assert all(
            units_c[i + 1].start_line == units_c[i].end_line + 1 for i in range(len(units_c) - 1)
        )  # AC-ASSERT: KEVV2_S01_2 長檔相鄰視窗必須零跳行缺口
        assert any(
            u.start_line <= 4 <= u.end_line and "聚焦權限邊界檢查" in u.text for u in units_c
        )  # AC-ASSERT: KEVV2_S01_2 長檔第 4 行權限訊號必須完整保留於對應視窗

        lines_r2b = ["x" * 15] * 16 + ["echo 聚焦權限邊界檢查", "y" * 395] + ["z" * 120] * 1082
        units_r2b = extract_code_units(
            _make_source_doc("scripts/r2_counterexample_b.sh", lines_r2b),
            window_lines=16,
            max_chars=400,
            min_chars=110,
        )
        assert units_r2b[0].start_line == 1  # AC-ASSERT: KEVV2_S01_2 Codex R2 反例 B 首視窗必須從第 1 行開始
        assert units_r2b[-1].end_line == 1100  # AC-ASSERT: KEVV2_S01_2 Codex R2 反例 B 末視窗必須涵蓋至第 1100 行
        assert all(
            units_r2b[i + 1].start_line == units_r2b[i].end_line + 1 for i in range(len(units_r2b) - 1)
        )  # AC-ASSERT: KEVV2_S01_2 Codex R2 反例 B 全體相鄰視窗必須零缺口
        assert (
            units_r2b[1].start_line == 17
            and units_r2b[1].end_line == 17
            and units_r2b[1].text == "echo 聚焦權限邊界檢查"
        )  # AC-ASSERT: KEVV2_S01_2 Codex R2 反例 B 第 17 行短訊號必須完整保留為 L17-L17
        assert all(len(u.text) <= 400 for u in units_r2b)  # AC-ASSERT: KEVV2_S01_2 Codex R2 反例 B 所有視窗長度不得超過 max_chars=400
        cand_r2b = wf_15.build_candidate(units_r2b[1], "train")
        assert cand_r2b is not None and cand_r2b.label == "high_risk_split"  # AC-ASSERT: KEVV2_S01_2 Codex R2 反例 B 第 17 行經 WF-15 分類必須為 high_risk_split
        assert "權限" in cand_r2b.state["l0_high_risk_signals"]  # AC-ASSERT: KEVV2_S01_2 Codex R2 反例 B 分類結果必須包含「權限」高風險訊號

        lines_tail17 = ["x" * 15] * 16 + ["echo 聚焦權限邊界檢查"]
        units_tail17 = extract_code_units(
            _make_source_doc("scripts/short_tail_17.sh", lines_tail17),
            window_lines=16,
            max_chars=400,
            min_chars=110,
        )
        assert units_tail17[-1].end_line == 17  # AC-ASSERT: KEVV2_S01_2 17 行短檔尾不得遺失第 17 行
        assert "echo 聚焦權限邊界檢查" in units_tail17[-1].text  # AC-ASSERT: KEVV2_S01_2 17 行短檔尾必須完整保留第 17 行權限訊號

    def test_KEVV2_S01_3_high_risk_signals_at_l416_and_l436_preserved(self) -> None:
        record_data_source(
            "KEVV2_S01_3",
            f"{TEST_MODULE_CLASS}::test_KEVV2_S01_3_high_risk_signals_at_l416_and_l436_preserved",
            "fake",
            "In-memory 450-line simulated tests/test-reviewer-adapter.sh with signals at L416 and L436",
        )
        lines: list[str] = []
        for idx in range(1, 451):
            if idx == 416:
                lines.append('run_adapter --extra-instruction "聚焦權限邊界檢查" --id 416')
            elif idx == 436:
                lines.append('run_adapter --extra-instruction "聚焦權限邊界檢查" --id 436')
            else:
                lines.append(f"echo 'step_{idx:03d}_adapter_ok!'")
        assert len(lines[400]) == 27
        assert sum(len(ln) for ln in lines[400:415]) == 405

        doc = _make_source_doc("tests/test-reviewer-adapter.sh", lines, split="train")
        units = extract_code_units(doc, max_chars=400)
        high_risk_pairs = []
        for unit in units:
            cand = wf_15.build_candidate(unit, "train")
            if cand is not None and cand.label == "high_risk_split":
                high_risk_pairs.append((unit, cand))

        distinct_starts = {unit.start_line for unit, _cand in high_risk_pairs}
        assert len(distinct_starts) >= 2  # AC-ASSERT: KEVV2_S01_3 須產出至少 2 筆不同 start_line 的 high_risk_split 候選
        assert any(
            unit.start_line <= 416 <= unit.end_line
            and "聚焦權限邊界檢查" in unit.text
            and "權限" in cand.state["l0_high_risk_signals"]
            for unit, cand in high_risk_pairs
        )  # AC-ASSERT: KEVV2_S01_3 第 416 行高風險指令必須被覆蓋並標出「權限」訊號
        assert any(
            unit.start_line <= 436 <= unit.end_line
            and "聚焦權限邊界檢查" in unit.text
            and "權限" in cand.state["l0_high_risk_signals"]
            for unit, cand in high_risk_pairs
        )  # AC-ASSERT: KEVV2_S01_3 第 436 行高風險指令必須被覆蓋並標出「權限」訊號

    def test_KEVV2_S02_1_public_dataset_and_source_pin_locked_to_10e02df3(self, repo_root: Path) -> None:
        record_data_source(
            "KEVV2_S02_1",
            f"{TEST_MODULE_CLASS}::test_KEVV2_S02_1_public_dataset_and_source_pin_locked_to_10e02df3",
            "sandbox",
            "Read-only comparison of data/public/* against @workflow commit 10e02df3b0f1a52b958e9f4756825cf8e5e51320",
        )
        wf_root = registry.resolve_root("workflow", repo_root=repo_root)
        cat_proc = subprocess.run(
            [
                "git",
                "-C",
                str(wf_root),
                "--no-optional-locks",
                "cat-file",
                "-t",
                f"{TARGET_WORKFLOW_COMMIT}^{{commit}}",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert cat_proc.returncode == 0 and cat_proc.stdout.strip() == "commit"  # AC-ASSERT: KEVV2_S02_1 唯讀 @workflow 倉庫必須存在目標提交 10e02df3

        pub_dir = repo_root / "data" / "public"
        source_pin = json.loads((pub_dir / "source_pin.json").read_text(encoding="utf-8"))
        manifest = json.loads((pub_dir / "manifest.json").read_text(encoding="utf-8"))
        all_rows = _read_jsonl(pub_dir / "all.jsonl")
        train_rows = _read_jsonl(pub_dir / "train.jsonl")
        val_rows = _read_jsonl(pub_dir / "val.jsonl")

        assert source_pin["workflow_commit"] == TARGET_WORKFLOW_COMMIT  # AC-ASSERT: KEVV2_S02_1 source_pin.json 必須鎖定至 10e02df3b0f1a52b958e9f4756825cf8e5e51320
        assert len(source_pin["sources"]) == 43  # AC-ASSERT: KEVV2_S02_1 source_pin.json 必須包含全部 43 份來源雜湊
        assert manifest["leakage_ok"] is True  # AC-ASSERT: KEVV2_S02_1 manifest.json 必須維持 leakage_ok=true
        assert len(all_rows) == 220  # AC-ASSERT: KEVV2_S02_1 all.jsonl 筆數必須為 220
        assert len(train_rows) == 120  # AC-ASSERT: KEVV2_S02_1 train.jsonl 筆數必須為 120
        assert len(val_rows) == 60  # AC-ASSERT: KEVV2_S02_1 val.jsonl 筆數必須為 60

        wf15_train_high_risk = [
            row
            for row in train_rows
            if row.get("node_id") == "WF-15" and row.get("expected_label") == "high_risk_split"
        ]
        assert len(wf15_train_high_risk) == 4  # AC-ASSERT: KEVV2_S02_1 train.jsonl 中 WF-15 的 high_risk_split 必須恰好為 4 筆

    def test_KEVV2_S02_2_missing_or_tampered_source_pin_and_jsonl_fail_closed(
        self, repo_root: Path, tmp_path: Path
    ) -> None:
        record_data_source(
            "KEVV2_S02_2",
            f"{TEST_MODULE_CLASS}::test_KEVV2_S02_2_missing_or_tampered_source_pin_and_jsonl_fail_closed",
            "fake",
            "Isolated copies of data/public in tmp_path with deleted pin, tampered sha256, and truncated WF-01.jsonl",
        )
        pub_dir = repo_root / "data" / "public"

        # (a) Missing source_pin.json -> exit 1 and zero file changes
        no_pin_dir = tmp_path / "no_pin"
        shutil.copytree(pub_dir, no_pin_dir)
        (no_pin_dir / "source_pin.json").unlink()
        before_no_pin = _snapshot_tree_sha256(no_pin_dir)
        res_no_pin = _run_public_cli(repo_root, "--check", "--out-dir", str(no_pin_dir))
        assert res_no_pin.returncode == 1  # AC-ASSERT: KEVV2_S02_2 刪除 source_pin.json 時必須回傳結束碼 1 fail-closed
        assert _snapshot_tree_sha256(no_pin_dir) == before_no_pin  # AC-ASSERT: KEVV2_S02_2 缺少 pin 驗證失敗時不得新增、刪除或修改受測目錄內任何檔案

        # (b) Tampered first source hash -> exit 1 and zero file changes
        bad_hash_dir = tmp_path / "bad_hash"
        shutil.copytree(pub_dir, bad_hash_dir)
        pin_data = json.loads((bad_hash_dir / "source_pin.json").read_text(encoding="utf-8"))
        first_ref = sorted(pin_data["sources"])[0]
        pin_data["sources"][first_ref] = "f" * 64
        (bad_hash_dir / "source_pin.json").write_text(
            json.dumps(pin_data, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        before_bad_hash = _snapshot_tree_sha256(bad_hash_dir)
        res_bad_hash = _run_public_cli(repo_root, "--check", "--out-dir", str(bad_hash_dir))
        assert res_bad_hash.returncode == 1  # AC-ASSERT: KEVV2_S02_2 竄改 source_pin.json 雜湊時必須回傳結束碼 1 fail-closed
        assert _snapshot_tree_sha256(bad_hash_dir) == before_bad_hash  # AC-ASSERT: KEVV2_S02_2 竄改雜湊驗證失敗時不得新增、刪除或修改受測目錄內任何檔案

        # (c) Tampered WF-01.jsonl (first line only) -> exit 1 and zero file changes
        tampered_dir = tmp_path / "tampered_wf01"
        shutil.copytree(pub_dir, tampered_dir)
        wf01_path = tampered_dir / "WF-01.jsonl"
        first_line_only = wf01_path.read_text(encoding="utf-8").splitlines()[0] + "\n"
        wf01_path.write_text(first_line_only, encoding="utf-8")
        before_tampered = _snapshot_tree_sha256(tampered_dir)
        res_tampered = _run_public_cli(repo_root, "--check", "--out-dir", str(tampered_dir))
        assert res_tampered.returncode == 1  # AC-ASSERT: KEVV2_S02_2 竄改 WF-01.jsonl 僅留首行時必須回傳結束碼 1 fail-closed
        assert wf01_path.read_text(encoding="utf-8") == first_line_only  # AC-ASSERT: KEVV2_S02_2 截短 WF-01.jsonl 驗證失敗時不得覆寫該檔案
        assert _snapshot_tree_sha256(tampered_dir) == before_tampered  # AC-ASSERT: KEVV2_S02_2 截短 JSONL 驗證失敗時不得新增、刪除或修改受測目錄內任何檔案

    def test_KEVV2_S03_1_public_cli_check_and_zero_upstream_drift_at_10e02df3(
        self, repo_root: Path, tmp_path: Path
    ) -> None:
        record_data_source(
            "KEVV2_S03_1",
            f"{TEST_MODULE_CLASS}::test_KEVV2_S03_1_public_cli_check_and_zero_upstream_drift_at_10e02df3",
            "sandbox",
            "Isolated git fixture built from read-only @workflow commit 10e02df3b0f1a52b958e9f4756825cf8e5e51320",
        )
        wf_real = registry.resolve_root("workflow", repo_root=repo_root)
        wf_fixture = tmp_path / "wf_fixture_10e02df3"
        _build_workflow_git_fixture(wf_real, wf_fixture, TARGET_WORKFLOW_COMMIT)

        # (a) --public --check against pinned @workflow history
        check_proc = _run_public_cli(
            repo_root,
            "--check",
            env_overrides={"KEVH_ROOT_WORKFLOW": str(wf_real)},
        )
        assert check_proc.returncode == 0  # AC-ASSERT: KEVV2_S03_1 真實 CLI --public --check 必須回傳結束碼 0

        # (b) --public --check-upstream-drift --json against isolated 43-file fixture at 10e02df3
        drift_proc = _run_public_cli(
            repo_root,
            "--check-upstream-drift",
            "--json",
            env_overrides={"KEVH_ROOT_WORKFLOW": str(wf_fixture)},
        )
        assert drift_proc.returncode == 0  # AC-ASSERT: KEVV2_S03_1 --check-upstream-drift --json 對照 10e02df3 fixture 必須回傳結束碼 0
        payload = json.loads(drift_proc.stdout)
        assert payload["drift_detected"] is False  # AC-ASSERT: KEVV2_S03_1 drift_detected 必須為 false
        assert payload["public_clean"] is True  # AC-ASSERT: KEVV2_S03_1 public_clean 必須為 true
        assert payload["leakage_ok"] is True  # AC-ASSERT: KEVV2_S03_1 leakage_ok 必須為 true
        assert payload["files_modified"] == []  # AC-ASSERT: KEVV2_S03_1 files_modified 必須為空清單
        for split_key in ("all", "train", "val"):
            assert payload["splits"][split_key]["expected_label_diff_count"] == 0  # AC-ASSERT: KEVV2_S03_1 各 split 之 expected_label_diff_count 必須為 0
            assert payload["splits"][split_key]["content_diff_count"] == 0  # AC-ASSERT: KEVV2_S03_1 各 split 之 content_diff_count 必須為 0

    def test_KEVV2_S03_2_invalid_cli_flags_and_path_traversal_rejected(self, repo_root: Path) -> None:
        record_data_source(
            "KEVV2_S03_2",
            f"{TEST_MODULE_CLASS}::test_KEVV2_S03_2_invalid_cli_flags_and_path_traversal_rejected",
            "fake",
            "Subprocess CLI calls with mutually exclusive flags and ../escape.json path traversal",
        )
        escape_target = repo_root.parent / "escape.json"
        assert not escape_target.exists()
        pub_dir = repo_root / "data" / "public"
        scratch_dir = repo_root / ".scratch"
        pub_before = _snapshot_tree_sha256(pub_dir)
        scratch_before = _snapshot_tree_sha256(scratch_dir) if scratch_dir.exists() else None
        parent_entries_before = sorted(p.name for p in repo_root.parent.iterdir())

        before_1 = _snapshot_repo_surface(repo_root)
        res_conflict = _run_public_cli(repo_root, "--check", "--check-upstream-drift")
        assert res_conflict.returncode == 2  # AC-ASSERT: KEVV2_S03_2 互斥旗標 --check 與 --check-upstream-drift 必須回傳結束碼 2
        after_1 = _snapshot_repo_surface(repo_root)
        assert after_1 == before_1  # AC-ASSERT: KEVV2_S03_2 第一次拒絕執行（互斥旗標）前後快照一致（repo 排除 6 個頂層目錄、父目錄比對頂層項目名稱，且前後快照不監測執行中暫存後自刪）

        before_2 = _snapshot_repo_surface(repo_root)
        res_escape = _run_public_cli(repo_root, "--check-upstream-drift", "--review-out", "../escape.json")
        assert res_escape.returncode == 2  # AC-ASSERT: KEVV2_S03_2 路徑穿越 --review-out ../escape.json 必須回傳結束碼 2
        assert not escape_target.exists()  # AC-ASSERT: KEVV2_S03_2 拒絕路徑穿越後不得寫出 ../escape.json
        after_2 = _snapshot_repo_surface(repo_root)
        assert after_2 == before_2  # AC-ASSERT: KEVV2_S03_2 第二次拒絕執行（路徑穿越）前後快照一致（repo 排除 6 個頂層目錄、父目錄比對頂層項目名稱，且前後快照不監測執行中暫存後自刪）
        assert _snapshot_tree_sha256(pub_dir) == pub_before  # AC-ASSERT: KEVV2_S03_2 無效參數與路徑穿越拒絕後不得寫動 data/public
        if scratch_before is None:
            assert not scratch_dir.exists()  # AC-ASSERT: KEVV2_S03_2 無效參數與路徑穿越拒絕後不得新建 .scratch 目錄
        else:
            assert scratch_dir.exists() and _snapshot_tree_sha256(scratch_dir) == scratch_before  # AC-ASSERT: KEVV2_S03_2 無效參數與路徑穿越拒絕後不得寫動 .scratch 目錄內任何檔案
        assert sorted(p.name for p in repo_root.parent.iterdir()) == parent_entries_before  # AC-ASSERT: KEVV2_S03_2 無效參數與路徑穿越拒絕後不得於父目錄新增或改動任何項目
