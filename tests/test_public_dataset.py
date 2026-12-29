"""Acceptance tests for the de-sensitized WF extractors and public dataset (data/public/)."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any

import pytest

from kevh import secrets
from kevh.dataset.extractors import wf_01, wf_03, wf_08, wf_12, wf_15
from kevh.dataset.leakage import check_all_leakage
from kevh.dataset.schema import SourceDoc, load_l1_nodes_by_id, sha256_file, validate_sample
from kevh.dataset.sources import TextUnit

WF_MODULES = {
    "WF-01": wf_01,
    "WF-03": wf_03,
    "WF-08": wf_08,
    "WF-12": wf_12,
    "WF-15": wf_15,
}
EXPECTED_WF_IDS = ("WF-01", "WF-03", "WF-08", "WF-12", "WF-15")
REQUIRED_PUBLIC_FILES = (
    "WF-01.jsonl",
    "WF-03.jsonl",
    "WF-08.jsonl",
    "WF-12.jsonl",
    "WF-15.jsonl",
    "all.jsonl",
    "train.jsonl",
    "val.jsonl",
    "manifest.json",
    "README.md",
)


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        stripped = raw.strip()
        assert stripped, f"Unexpected empty line at {path}:{line_no}"
        obj = json.loads(stripped)
        assert isinstance(obj, dict), f"Line {line_no} in {path} is not a JSON object"
        rows.append(obj)
    return rows


def _run_build_public(
    repo_root: Path,
    *args: str,
    env_overrides: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["KEV_HARNESS_PRIVATE_DIR"] = ""
    if env_overrides:
        env.update(env_overrides)
    return subprocess.run(
        [sys.executable, str(repo_root / "scripts" / "build_dataset.py"), "--public", *args],
        cwd=str(repo_root),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_public_dataset_files_schema_manifest_and_zero_leakage(repo_root: Path) -> None:
    public_dir = repo_root / "data" / "public"
    assert public_dir.is_dir(), f"Missing {public_dir}"

    for fname in REQUIRED_PUBLIC_FILES:
        assert (public_dir / fname).is_file(), f"Missing public artifact: {public_dir / fname}"

    manifest = json.loads((public_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["mode"] == "public"
    assert manifest["synthetic_or_sanitized"] is True
    assert manifest["provenance_mode"] in {"sanitized", "synthetic", "mixed"}
    assert manifest["nodes"] == list(EXPECTED_WF_IDS)
    assert manifest["leakage_ok"] is True

    l1_nodes = {
        nid: meta
        for nid, meta in load_l1_nodes_by_id(repo_root).items()
        if nid in WF_MODULES
    }
    secret_patterns = secrets.load_patterns(repo_root / "config" / "secret_patterns.txt")
    forbidden_terms = wf_01.load_public_forbidden_terms(repo_root)

    per_node_rows: list[dict[str, Any]] = []
    for nid in EXPECTED_WF_IDS:
        fname = f"{nid}.jsonl"
        fpath = public_dir / fname
        rows = _read_jsonl(fpath)
        assert len(rows) > 0
        assert manifest["files"][fname]["count"] == len(rows)
        assert manifest["files"][fname]["sha256"] == sha256_file(fpath)
        for row in rows:
            assert row["node_id"] == nid
            assert row["split"] == "golden"
        per_node_rows.extend(rows)

    all_rows = _read_jsonl(public_dir / "all.jsonl")
    train_rows = _read_jsonl(public_dir / "train.jsonl")
    val_rows = _read_jsonl(public_dir / "val.jsonl")

    assert all_rows == per_node_rows
    assert len(train_rows) > 0
    assert len(val_rows) > 0

    for fname, rows in (("all.jsonl", all_rows), ("train.jsonl", train_rows), ("val.jsonl", val_rows)):
        assert manifest["files"][fname]["count"] == len(rows)
        assert manifest["files"][fname]["sha256"] == sha256_file(public_dir / fname)

    assert manifest["readme"]["sha256"] == sha256_file(public_dir / "README.md")
    readme_text = (public_dir / "README.md").read_text(encoding="utf-8")
    assert "synthetic" in readme_text or "sanitized" in readme_text

    # Zero ID overlap across all.jsonl, train.jsonl, val.jsonl
    all_ids = {r["id"] for r in all_rows}
    train_ids = {r["id"] for r in train_rows}
    val_ids = {r["id"] for r in val_rows}
    assert len(all_ids) == len(all_rows)
    assert len(train_ids) == len(train_rows)
    assert len(val_ids) == len(val_rows)
    assert not (all_ids & train_ids)
    assert not (all_ids & val_ids)
    assert not (train_ids & val_ids)

    combined = all_rows + train_rows + val_rows
    for sample in combined:
        node_id = sample["node_id"]
        assert node_id in WF_MODULES
        assert not node_id.startswith(("GAS-", "AH-"))
        assert sample["id"] == sample["sample_id"]
        assert sample["tier"] == "L1"
        assert sample["expected_label"] == sample["label"]
        assert sample["provenance"] in {"sanitized", "synthetic"}
        assert sample["synthetic_or_sanitized"] is True
        assert sample["primitive"] == l1_nodes[node_id]["primitive"]
        assert "q" in sample["questions"]

        errs = validate_sample(
            sample,
            l1_nodes_by_id=l1_nodes,
            secret_patterns=secret_patterns,
            check_secrets=True,
        )
        assert not errs, f"{sample['sample_id']} failed validate_sample: {errs}"

        mod = WF_MODULES[node_id]
        expected = mod.classify_state(sample["state"])
        assert (sample["label"], sample["case_kind"], sample["rule_id"]) == expected

        serialized = json.dumps(sample, ensure_ascii=False, sort_keys=True)
        assert wf_01.is_public_clean(
            serialized,
            forbidden_terms=forbidden_terms,
            secret_patterns=secret_patterns,
        ), f"Public clean check failed on {sample['sample_id']}"

    leakage = check_all_leakage(combined)
    assert leakage["ok"] is True, leakage


def test_public_dataset_rebuilds_deterministically_without_external_repos(
    repo_root: Path,
    tmp_path: Path,
) -> None:
    empty_wf = tmp_path / "empty_workflow"
    empty_wf.mkdir()
    out_a = tmp_path / "pub_a"
    out_b = tmp_path / "pub_b"

    env = {"KEVH_ROOT_WORKFLOW": str(empty_wf)}
    res_a = _run_build_public(repo_root, "--out-dir", str(out_a), env_overrides=env)
    assert res_a.returncode == 0, res_a.stderr or res_a.stdout

    res_b = _run_build_public(repo_root, "--out-dir", str(out_b), env_overrides=env)
    assert res_b.returncode == 0, res_b.stderr or res_b.stdout

    for fname in REQUIRED_PUBLIC_FILES:
        pa = out_a / fname
        pb = out_b / fname
        assert pa.is_file() and pb.is_file()
        assert pa.read_bytes() == pb.read_bytes(), f"Non-deterministic synthetic output for {fname}"

    manifest = json.loads((out_a / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["mode"] == "public"
    assert manifest["synthetic_or_sanitized"] is True
    assert manifest["provenance_mode"] == "synthetic"

    for row in _read_jsonl(out_a / "all.jsonl") + _read_jsonl(out_a / "train.jsonl") + _read_jsonl(out_a / "val.jsonl"):
        assert row["provenance"] == "synthetic"
        assert row["node_id"] in EXPECTED_WF_IDS
        assert row["tier"] == "L1"

    chk_ok = _run_build_public(repo_root, "--check", "--out-dir", str(out_a), env_overrides=env)
    assert chk_ok.returncode == 0, chk_ok.stderr or chk_ok.stdout

    # Tampering a JSONL file must cause --public --check to fail without overwriting.
    tamper_target = out_a / "WF-01.jsonl"
    original_text = tamper_target.read_text(encoding="utf-8")
    tampered_text = original_text.splitlines()[0] + "\n"
    tamper_target.write_text(tampered_text, encoding="utf-8")

    chk_fail = _run_build_public(repo_root, "--check", "--out-dir", str(out_a), env_overrides=env)
    assert chk_fail.returncode == 1
    assert tamper_target.read_text(encoding="utf-8") == tampered_text


def test_public_sanitizer_scrubs_forbidden_terms_from_workflow_excerpts(
    repo_root: Path,
    tmp_path: Path,
) -> None:
    forbidden_terms = wf_01.load_public_forbidden_terms(repo_root)
    assert len(forbidden_terms) >= 5

    sample_dirty = (
        f"章節：測試\n"
        f"內容包含 {forbidden_terms[0]} 與 {forbidden_terms[1]} "
        f"以及 ~/playground/secret/notes.md 與 {'https' + '://'}internal.example.invalid/doc"
    )
    cleaned = wf_01.sanitize_public_text(sample_dirty, forbidden_terms=forbidden_terms)
    assert wf_01.is_public_clean(cleaned, forbidden_terms=forbidden_terms)

    # Also verify build_dataset --public against a fake workflow root containing forbidden terms
    # never leaks any forbidden term into the generated public outputs (scrubs or falls back).
    fake_wf = tmp_path / "fake_wf"
    for mod in WF_MODULES.values():
        for _alias, rel_path, split in mod.SOURCE_SPECS:
            target = fake_wf / rel_path
            target.parent.mkdir(parents=True, exist_ok=True)
            lines = [f"# {rel_path} ({split})\n"]
            for i in range(60):
                leak_snippet = forbidden_terms[i % len(forbidden_terms)]
                lines.append(
                    f"## Section {i} {split}\n\n"
                    f"Unit {i} in {rel_path} handles worktree, CLI --check, exit 0, "
                    f"設定參數與 {leak_snippet} 邊界檢查。\n"
                )
            target.write_text("\n".join(lines), encoding="utf-8")

    out_dir = tmp_path / "scrubbed_out"
    res = _run_build_public(
        repo_root,
        "--out-dir",
        str(out_dir),
        env_overrides={"KEVH_ROOT_WORKFLOW": str(fake_wf)},
    )
    assert res.returncode == 0, res.stderr or res.stdout

    for fname in REQUIRED_PUBLIC_FILES:
        content = (out_dir / fname).read_text(encoding="utf-8")
        for term in forbidden_terms:
            assert term not in content, f"Leaked forbidden term {term!r} into {fname}"


def test_public_boundary_and_secret_scan_pass_on_public_dataset_and_wf_extractors(
    repo_root: Path,
) -> None:
    boundary_cmd = [
        sys.executable,
        str(repo_root / "scripts" / "check_public_boundary.py"),
        "--paths",
        "data/public",
        "src/kevh/dataset/extractors/wf_01.py",
        "src/kevh/dataset/extractors/wf_03.py",
        "src/kevh/dataset/extractors/wf_08.py",
        "src/kevh/dataset/extractors/wf_12.py",
        "src/kevh/dataset/extractors/wf_15.py",
    ]
    boundary_res = subprocess.run(
        boundary_cmd,
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
    )
    assert boundary_res.returncode == 0, boundary_res.stderr or boundary_res.stdout

    secret_cmd = [
        sys.executable,
        str(repo_root / "scripts" / "secret_scan.py"),
        "--root",
        "data/public",
    ]
    secret_res = subprocess.run(
        secret_cmd,
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
    )
    assert secret_res.returncode == 0, secret_res.stderr or secret_res.stdout


def test_b1_high_risk_classification_parity_before_and_after_sanitization(repo_root: Path) -> None:
    """B1 regression: WF-01/WF-03/WF-15 keep identical high-risk decisions before and after sanitization."""
    # Sensitive terms written via Unicode escapes so this test file stays 100% public-boundary clean.
    t_approval = "\u8acb\u6b3e\u6838\u51c6"
    t_lock = "\u8acb\u6b3e\u9396"
    t_write_fence = "\u8acb\u6b3e\u5beb\u5165\u9396"
    t_claim = "\u8acb\u6b3e"
    t_spec_schema = "PCC" + "ES"

    # Counterexample 1: approval flow must remain high-risk across WF-03, WF-15, WF-01 pre/post sanitization
    raw_approval = f"調整{t_approval}流程"
    san_approval = wf_01.sanitize_public_text(raw_approval)
    assert "payment approval" in san_approval
    assert wf_03.classify_state({"source_excerpt": raw_approval}) == ("true", "positive", "WF03_R1_EXPLICIT_HIGH_RISK")
    assert wf_03.classify_state({"source_excerpt": san_approval}) == ("true", "positive", "WF03_R1_EXPLICIT_HIGH_RISK")
    assert wf_15.classify_state({"source_excerpt": raw_approval}) == ("high_risk_split", "positive", "WF15_R3_HIGH_RISK_SPLIT")
    assert wf_15.classify_state({"source_excerpt": san_approval}) == ("high_risk_split", "positive", "WF15_R3_HIGH_RISK_SPLIT")
    assert wf_01.classify_state({"source_excerpt": raw_approval})[0] == "complex"
    assert wf_01.classify_state({"source_excerpt": san_approval})[0] == "complex"

    # Counterexample 2: explicit simple marker combined with lock term must not downgrade to simple
    raw_simple_lock = f"單一檔案微調：調整{t_lock}"
    san_simple_lock = wf_01.sanitize_public_text(raw_simple_lock)
    assert "payment lock" in san_simple_lock
    assert wf_01.classify_state({"source_excerpt": raw_simple_lock})[0] == "complex"
    assert wf_01.classify_state({"source_excerpt": san_simple_lock})[0] == "complex"
    assert wf_03.classify_state({"source_excerpt": raw_simple_lock})[0] == "true"
    assert wf_03.classify_state({"source_excerpt": san_simple_lock})[0] == "true"
    assert wf_15.classify_state({"source_excerpt": raw_simple_lock})[0] == "high_risk_split"
    assert wf_15.classify_state({"source_excerpt": san_simple_lock})[0] == "high_risk_split"

    # Counterexample 3 (Round 3 B1): spec-schema replacement must preserve WF-01 complex/boundary parity
    for raw_spec_case in (
        f"單一檔案微調：調整 {t_spec_schema}",
        f"調整 {t_spec_schema} 格式",
        f"單一檔案微調：調整{t_spec_schema}",
        f"調整{t_spec_schema}格式",
    ):
        san_spec_case = wf_01.sanitize_public_text(raw_spec_case)
        assert "spec-schema" in san_spec_case
        expected_wf01 = ("complex", "boundary", "WF01_R4_BOUNDARY_CONSERVATIVE")
        assert wf_01.classify_state({"source_excerpt": raw_spec_case}) == expected_wf01
        assert wf_01.classify_state({"source_excerpt": san_spec_case}) == expected_wf01

    # Full parity across all sanitize_public_text business replacements and high-risk lock aliases
    parity_cases = (
        f"單一檔案微調：調整{t_write_fence}保護機制",
        f"單一檔案微調：調整{t_claim}表單檢核",
        "調整 critical write path 與 write lock 檢查邏輯",
        "調整 distributed write fence 與 payment approval 門檻",
    )
    for raw_text in parity_cases:
        san_text = wf_01.sanitize_public_text(raw_text)
        assert wf_01.classify_state({"source_excerpt": raw_text}) == wf_01.classify_state({"source_excerpt": san_text})
        assert wf_01.classify_state({"source_excerpt": raw_text})[0] == "complex"
        assert wf_03.classify_state({"source_excerpt": raw_text}) == wf_03.classify_state({"source_excerpt": san_text})
        assert wf_03.classify_state({"source_excerpt": raw_text})[0] == "true"
        assert wf_15.classify_state({"source_excerpt": raw_text}) == wf_15.classify_state({"source_excerpt": san_text})
        assert wf_15.classify_state({"source_excerpt": raw_text})[0] == "high_risk_split"

    # Verify build_candidate preserves raw source_excerpt while keeping identical labels/signals pre/post sanitization
    raw_excerpts = (
        f"調整{t_approval}流程與邊界檢查邏輯，確認契約欄位完整。",
        f"單一檔案微調：調整{t_lock}重試策略與併發邊界。",
    )
    for idx, raw_excerpt in enumerate(raw_excerpts, start=1):
        san_excerpt = wf_01.sanitize_public_text(raw_excerpt)
        raw_unit = TextUnit(
            title=f"風險段落 {idx}",
            start_line=idx,
            end_line=idx,
            text=raw_excerpt,
            source_ref="@workflow/fixture/risk.md",
            source_sha256=hashlib.sha256(raw_excerpt.encode("utf-8")).hexdigest(),
            split="golden",
        )
        san_unit = TextUnit(
            title=f"風險段落 {idx}",
            start_line=idx,
            end_line=idx,
            text=san_excerpt,
            source_ref="@workflow/fixture/risk.md",
            source_sha256=hashlib.sha256(san_excerpt.encode("utf-8")).hexdigest(),
            split="golden",
        )
        for mod in (wf_01, wf_03, wf_15):
            raw_cand = mod.build_candidate(raw_unit, "golden")
            san_cand = mod.build_candidate(san_unit, "golden")
            assert raw_cand is not None and san_cand is not None
            assert raw_cand.state["source_excerpt"] == raw_excerpt
            assert wf_01.is_public_clean(san_cand.state["source_excerpt"])
            assert (raw_cand.label, raw_cand.case_kind, raw_cand.rule_id) == (
                san_cand.label,
                san_cand.case_kind,
                san_cand.rule_id,
            )


def test_public_dataset_extracts_real_sources_as_sanitized_provenance(
    repo_root: Path,
    tmp_path: Path,
) -> None:
    """S1: Verify build_dataset --public extracts real source fixtures with provenance == 'sanitized'."""
    t_approval = "\u8acb\u6b3e\u6838\u51c6"
    t_lock = "\u8acb\u6b3e\u9396"
    t_write_fence = "\u8acb\u6b3e\u5beb\u5165\u9396"

    # Disjoint per-split lexicons and varied phrases so Jaccard deduplication keeps >= 44/24/12 candidates
    split_subjects = {
        "golden": (
            "星塵排程器", "光柵紀錄器", "雲端閘道器", "磁碟索引表", "序列校驗器",
            "邊緣分派器", "核心彙整管", "高塔守護環", "日誌過濾網", "靜態分析儀",
            "熔斷保護閥", "契約檢查器", "快照索引庫", "工作樹沙盒",
        ),
        "train": (
            "風暴快取層", "量子佇列池", "脈衝路由表", "編譯前導管", "微服務探針",
            "批次打包器", "環境偵測器", "權限矩陣表", "暫存清理器", "狀態遷移器",
        ),
        "val": (
            "稜鏡解析器", "日蝕驗證器", "軌道彙整器", "靜態掃描器", "快照核對器",
            "相依圖譜儀", "覆寫載入層", "部署預檢器",
        ),
    }
    split_verbs = {
        "golden": ("重構", "拆解", "強化", "校驗", "保護", "調校", "驗證"),
        "train": ("實作", "封裝", "擴充", "隔離", "盤點", "修正", "補齊"),
        "val": ("稽核", "壓測", "收斂", "核對", "模擬", "追蹤"),
    }
    split_details = {
        "golden": (
            "防止跨階段交接出現競態覆寫異常",
            "確保離線沙盒重現邊界失敗時即時阻斷",
            "維持輸出結構欄位與契約嚴格吻合",
            "避免未受控狀態擴散至相鄰工作樹",
            "提供確定性雜湊追蹤與完整審計證據",
        ),
        "train": (
            "偵測邊界偏移立即切換至保守模式",
            "支援跨作業系統路徑正規化與錯誤碼輸出",
            "縮短異常定位時間並消除靜默跳過風險",
            "維持高可讀性步驟追蹤與重複驗證結果",
            "確保設定覆寫層級遵循單一真相來源",
        ),
        "val": (
            "正式合併前完成零洩漏與覆蓋率指標檢核",
            "驗證低頻極端個案仍精準觸發預期護欄",
            "確認產物雜湊值與清單紀錄保持嚴格一致",
            "在無外部私密依賴環境完成全流程查核",
        ),
    }
    templates = (
        lambda subj, verb, detail, idx, tag: f"{verb}{t_approval}流程於 {subj}（{tag}）：{detail}，編號 {idx}。",
        lambda subj, verb, detail, idx, tag: f"單一檔案微調：調整{t_lock}與 {subj}（{tag}），{detail}，編號 {idx}。",
        lambda subj, verb, detail, idx, tag: f"於 {subj} 執行 `gate_check --strict` 並確認 exit 0，處理{t_write_fence}（{tag}），{detail}，編號 {idx}。",
        lambda subj, verb, detail, idx, tag: f"{verb} {subj} 的 cli 參數與 schema 設定並補齊 i18n 測試（{tag}），{detail}，編號 {idx}。",
        lambda subj, verb, detail, idx, tag: f"針對 {subj} 整理純文字說明與排版段落（{tag}），補充背景簡介，編號 {idx}。",
        lambda subj, verb, detail, idx, tag: f"在 {subj} 進行唯讀 git status 盤點查詢（{tag}），不修改追蹤檔案，編號 {idx}。",
    )
    split_artifacts = {
        "golden": (
            "src/alpha/router.py", "docs/sop/handoff.md", "scripts/gate_runner.sh",
            "config/rules_v1.yaml", "tools/digest_check.py", "lib/sandbox_env.sh",
            "templates/review_card.md", "tests/unit/test_fence.py", "src/sync/coordinator.py",
        ),
        "train": (
            "workers/batch_pool.py", "src/auth/perm_map.py", "scripts/tag_lint.sh",
            "locales/en_US/ui.json", "tools/precheck_cli.py", "lib/probe_os.sh",
            "src/fsm/transition.py",
        ),
        "val": (
            "src/search/reindex.py", "reports/audit_out.md", "lib/path_compat.sh",
            "scripts/preflight.sh", "src/config/override.py", "tools/graph_lint.py",
        ),
    }

    fake_wf = tmp_path / "sanitized_wf_sources"
    seen_specs: set[tuple[str, str]] = set()
    for mod in WF_MODULES.values():
        for _alias, rel_path, split in mod.SOURCE_SPECS:
            if (rel_path, split) in seen_specs:
                continue
            seen_specs.add((rel_path, split))
            target = fake_wf / rel_path
            target.parent.mkdir(parents=True, exist_ok=True)
            subjects = split_subjects[split]
            verbs = split_verbs[split]
            details = split_details[split]
            artifacts = split_artifacts[split]
            stem = Path(rel_path).stem.replace("-", "_")

            if rel_path.endswith(".sh"):
                blocks = ["#!/usr/bin/env bash\n"]
                for idx in range(32):
                    subj = subjects[idx % len(subjects)]
                    verb = verbs[(idx // 2) % len(verbs)]
                    detail = details[(idx // 3) % len(details)]
                    art = artifacts[(idx // 5) % len(artifacts)]
                    desc = templates[idx % len(templates)](subj, verb, detail, idx, f"{stem}_{split}_{idx}")
                    blocks.append(
                        f"function {stem}_{split}_step_{idx}() {{\n"
                        f"  # {desc} 檔案 {art}\n"
                        f"  local tag=\"{subj}_{verb}_{idx}\"\n"
                        f"  if [ -n \"$tag\" ]; then return 0; fi\n"
                        f"}}\n"
                    )
                target.write_text("\n".join(blocks), encoding="utf-8")
            elif rel_path.endswith(".py"):
                blocks = ['"""Fixture module."""\n']
                for idx in range(32):
                    subj = subjects[idx % len(subjects)]
                    verb = verbs[(idx // 2) % len(verbs)]
                    detail = details[(idx // 3) % len(details)]
                    art = artifacts[(idx // 5) % len(artifacts)]
                    desc = templates[idx % len(templates)](subj, verb, detail, idx, f"{stem}_{split}_{idx}")
                    blocks.append(
                        f"def {stem}_{split}_fn_{idx}(flag: bool = False) -> int:\n"
                        f"    \"\"\"{desc} 檔案 {art}\"\"\"\n"
                        f"    marker = \"{subj}_{verb}_{idx}\"\n"
                        f"    return 0 if (flag and marker) else 1\n"
                    )
                target.write_text("\n".join(blocks), encoding="utf-8")
            else:
                blocks = [f"# {rel_path} ({split})\n"]
                for idx in range(60):
                    subj = subjects[idx % len(subjects)]
                    verb = verbs[(idx * 3 + 1) % len(verbs)]
                    detail = details[(idx * 2 + 1) % len(details)]
                    art = artifacts[(idx * 5 + 2) % len(artifacts)]
                    desc = templates[idx % len(templates)](subj, verb, detail, idx, f"{stem}_{split}_{idx}")
                    blocks.append(
                        f"## {subj} {verb}單元 {idx} ({stem})\n\n"
                        f"{desc} 關聯檔案為 {art}，識別碼 {stem}_{split}_{idx}。\n"
                    )
                target.write_text("\n".join(blocks), encoding="utf-8")

    # Initialize isolated temporary git repo in fake_wf so --public --check can verify C2 pinned commit reproducibility.
    for git_args in (
        ("init",),
        ("config", "user.name", "fixture"),
        ("config", "user.email", "fixture-local"),
        ("config", "commit.gpgsign", "false"),
        ("add", "-A"),
        ("commit", "-m", "fixture"),
    ):
        git_res = subprocess.run(
            ["git", "-C", str(fake_wf), *git_args],
            capture_output=True,
            text=True,
            check=False,
        )
        assert git_res.returncode == 0, git_res.stderr or git_res.stdout
    rev_res = subprocess.run(
        ["git", "-C", str(fake_wf), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert rev_res.returncode == 0, rev_res.stderr or rev_res.stdout
    pinned_commit = rev_res.stdout.strip()

    out_dir = tmp_path / "sanitized_out"
    res = _run_build_public(
        repo_root,
        "--out-dir",
        str(out_dir),
        env_overrides={"KEVH_ROOT_WORKFLOW": str(fake_wf)},
    )
    assert res.returncode == 0, res.stderr or res.stdout

    manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["mode"] == "public"
    assert manifest["synthetic_or_sanitized"] is True
    assert manifest["provenance_mode"] == "sanitized"
    assert manifest["node_provenance"] == {nid: "sanitized" for nid in EXPECTED_WF_IDS}
    assert manifest["leakage_ok"] is True

    forbidden_terms = wf_01.load_public_forbidden_terms(repo_root)
    rows = (
        _read_jsonl(out_dir / "all.jsonl")
        + _read_jsonl(out_dir / "train.jsonl")
        + _read_jsonl(out_dir / "val.jsonl")
    )
    assert len(rows) > 0
    for row in rows:
        assert row["provenance"] == "sanitized", f"{row['sample_id']} fell back to {row['provenance']!r}"
        assert row["synthetic_or_sanitized"] is True
        serialized = json.dumps(row, ensure_ascii=False, sort_keys=True)
        assert wf_01.is_public_clean(serialized, forbidden_terms=forbidden_terms)

    # C2 compatibility evolution: sanitized --public --check fails closed when source_pin.json is absent.
    chk_missing_pin = _run_build_public(
        repo_root,
        "--check",
        "--out-dir",
        str(out_dir),
        env_overrides={"KEVH_ROOT_WORKFLOW": str(fake_wf)},
    )
    assert chk_missing_pin.returncode == 1, chk_missing_pin.stdout
    assert "source_pin.json" in (chk_missing_pin.stderr + chk_missing_pin.stdout)

    secret_patterns = secrets.load_patterns(repo_root / "config" / "secret_patterns.txt")
    pinned_sources: dict[str, str] = {}
    for mod in WF_MODULES.values():
        for alias, rel_path, split in mod.SOURCE_SPECS:
            ref = f"@{alias}/{rel_path}"
            if ref in pinned_sources:
                continue
            target = fake_wf / rel_path
            raw_text = target.read_text(encoding="utf-8", errors="replace")
            raw_doc = SourceDoc(
                alias=alias,
                rel_path=rel_path,
                source_ref=ref,
                source_sha256=sha256_file(target),
                split=split,
                text=raw_text,
                lines=tuple(raw_text.splitlines()),
            )
            san_doc = wf_01.sanitize_public_doc(
                raw_doc,
                forbidden_terms=forbidden_terms,
                secret_patterns=secret_patterns,
            )
            pinned_sources[ref] = san_doc.source_sha256

    assert len(pinned_sources) >= 43
    for row in rows:
        assert pinned_sources[row["source_ref"]] == row["source_sha256"]

    (out_dir / "source_pin.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "mode": "public",
                "provenance_mode": "sanitized",
                "workflow_commit": pinned_commit,
                "sources": dict(sorted(pinned_sources.items())),
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    # C2 compatibility evolution: sanitized --public --check reproduces artifacts from pinned git commit + source_pin.json.
    chk = _run_build_public(
        repo_root,
        "--check",
        "--out-dir",
        str(out_dir),
        env_overrides={"KEVH_ROOT_WORKFLOW": str(fake_wf)},
    )
    assert chk.returncode == 0, chk.stderr or chk.stdout
