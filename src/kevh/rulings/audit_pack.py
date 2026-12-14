"""Audit pack builder and Markdown renderer for M7 43 draft rulings."""

from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
from typing import Any, Mapping

from kevh import registry, secrets
from kevh.dataset.schema import sanitize_text, sanitize_value
from kevh.rulings.parser import (
    DRAFT_CONFLICT_NOTE,
    DRAFT_STATUS,
    FRESHNESS_STATUS,
    GAS_DOCS_PATH_STATUS,
    GOVERNANCE_NOTICE,
    ParsedRuling,
    load_all_rulings,
)

L1_REVIEW_NODE_IDS: tuple[str, ...] = (
    "AH-04",
    "AH-05",
    "AH-06",
    "AH-07",
    "GAS-08",
    "GAS-09",
)

# Areas in m09/m08 that directly touch GAS-08 (busy-retry / write-lock / degrade / sync)
_GAS08_AREAS: frozenset[str] = frozenset(
    {
        "claim-write",
        "concurrent-edit",
        "degrade",
        "draft-resend",
        "local-cache",
        "local-first-save",
        "manual-refresh",
        "manual-submit",
        "read-path",
        "rollback",
        "save-dedup",
        "submit-guard",
        "trigger-quota",
        "write-fence",
        "write-semantics",
    }
)

# Areas in m08/m09 that touch GAS-09 (print snapshot / projection / BDD alignment / calculation)
_GAS09_AREAS: frozenset[str] = frozenset(
    {
        "acceptance",
        "amount-input",
        "authority-layers",
        "background-sync",
        "budget-link",
        "budget-reconcile",
        "contract-number",
        "ghost-projection",
        "half-month",
        "half-month-example",
        "half-month-input",
        "half-month-schedule",
        "local-first-save",
        "m10-relay",
        "payment-date",
        "projection-propagation",
        "read-path",
        "server-role",
        "tax-exempt",
        "weekly-report",
    }
)

# Areas tied to permanent L0 deterministic code redlines (permission/payment/state/lock/hash)
_L0_DOMAIN_GUARDS: dict[str, tuple[str, str]] = {
    "permissions": ("GAS-01", "權限控管（enforceActionPermission_）屬永久 L0 紅線，不得下放 L1"),
    "claim-write": ("GAS-02", "請款寫入守門與撞票保護屬永久 L0 寫入鎖紅線"),
    "write-fence": ("GAS-02", "請款寫入 fence 開關屬永久 L0 寫入鎖紅線"),
    "concurrent-edit": ("GAS-03", "併發寫入與版本狀態轉移屬永久 L0 state 紅線"),
    "local-cache": ("GAS-05", "IndexedDB 禁刪不變量屬永久 L0 靜態安全紅線"),
    "tax-exempt": ("GAS-06", "稅額與免稅計算口徑屬永久 L0 payment/金額紅線"),
    "amount-input": ("GAS-06", "金額千分位與未稅連動屬永久 L0 payment/金額紅線"),
    "payment-date": ("GAS-06", "撥款日期換算屬永久 L0 payment 紅線"),
    "half-month": ("GAS-06", "免合約半月結邊界屬永久 L0 payment 紅線"),
    "half-month-schedule": ("GAS-06", "半月結排程日期規則屬永久 L0 payment 紅線"),
    "half-month-input": ("GAS-06", "半月結付款條件鎖定屬永久 L0 state/payment 紅線"),
    "save-dedup": ("GAS-03", "防重複寫入與 operationId 狀態屬永久 L0 state 紅線"),
    "draft-resend": ("GAS-03", "草稿恢復三次上限與移除條件屬永久 L0 state 紅線"),
    "contract-number": ("GAS-03", "合約取號與佔位字防線屬永久 L0 state 紅線"),
}

# Rulings whose evidence chain or cross-version semantics require permanent L2 AH-10 retention
_L2_COMPLEX_CHAIN_IDS: frozenset[str] = frozenset(
    {
        "m08-R015",
        "m08-R019",
        "m08-R025",
        "m08-R029",
        "m09-R002",
        "m09-R003",
        "m09-R008",
        "m09-R009",
        "m09-R013",
        "m09-R014",
    }
)


def _registered_l1_node_ids(repo_root: Path | None = None) -> set[str]:
    try:
        base = registry.find_repo_root() if repo_root is None else Path(repo_root).resolve()
        nodes = registry.load_nodes(base / "config" / "nodes.json")
        return {str(n["id"]) for n in registry.l1_nodes(nodes)}
    except FileNotFoundError:
        return set(L1_REVIEW_NODE_IDS)


def _derive_node_mapping(
    ruling: ParsedRuling,
    valid_l1_ids: set[str],
) -> tuple[list[str], list[str], str]:
    """Map a ruling to impacted L1 nodes (AH-04..07, GAS-08..09) and L0/L2 retention."""
    l1_nodes: list[str] = ["AH-04", "AH-05"]
    if ruling.review_impact in ("C", "B"):
        l1_nodes.append("AH-06")
    l1_nodes.append("AH-07")

    if ruling.area in _GAS08_AREAS and ruling.review_impact != "none":
        l1_nodes.append("GAS-08")
    if ruling.area in _GAS09_AREAS and ruling.review_impact != "none":
        l1_nodes.append("GAS-09")

    # Preserve canonical order and assert subset of registered L1 nodes
    ordered_l1 = [nid for nid in L1_REVIEW_NODE_IDS if nid in l1_nodes and nid in valid_l1_ids]

    retained_l0_l2: list[str] = ["AH-01"]
    notes: list[str] = [
        "L0 AH-01：永久鎖定 status == draft，嚴禁輸出 Finding C，僅可標註「可能衝突，待核准」。"
    ]

    if ruling.area in _L0_DOMAIN_GUARDS:
        l0_id, l0_reason = _L0_DOMAIN_GUARDS[ruling.area]
        if l0_id not in retained_l0_l2:
            retained_l0_l2.append(l0_id)
        notes.append(f"L0 {l0_id}：{l0_reason}。")

    if ruling.review_impact == "none":
        retained_l0_l2.append("AH-10")
        notes.append("L2 AH-10：review_impact=none（協作分工／資料分層說明），不作 Finding B/C 依據。")
    elif ruling.id in _L2_COMPLEX_CHAIN_IDS or ruling.builds is not None:
        retained_l0_l2.append("AH-10")
        notes.append("L2 AH-10：涉及跨版 builds／取代脈絡或低信心退回，最終裁決永久留駐 L2。")
    else:
        retained_l0_l2.append("AH-10")
        notes.append("L2 AH-10：L1 僅預篩並於信心不足或衝突時退回 L2 深度推理定稿。")

    return ordered_l1, retained_l0_l2, " ".join(notes)


def _make_title(ruling: ParsedRuling) -> str:
    head = ruling.statement
    for sep in ("；", "。", "：", ":"):
        if sep in head:
            head = head.split(sep, 1)[0]
            break
    head = head.strip()
    if len(head) > 64:
        head = head[:61].rstrip() + "..."
    return sanitize_text(f"[{ruling.id}] ({ruling.area}) {head}")


def _build_approval_checklist(ruling: ParsedRuling) -> list[str]:
    has_local_doc = any(d.get("kind") == "local_owner_doc" for d in ruling.source_details)
    has_log_only = bool(ruling.source_details) and all(
        d.get("role") == "log" for d in ruling.source_details
    )
    items: list[str] = [
        (
            f"[ ] 1. 原文核對：檢查 {ruling.source_ref}:{ruling.source_line_start}-{ruling.source_line_end} "
            f"所引來源（{', '.join(ruling.sources)}）之行號與 sha256 一致性"
            + (
                "（含 local_owner_doc，目前 gas_docs_path 為 SOURCE_UNAVAILABLE，須掛載本機文件庫後方可核對）"
                if has_local_doc
                else ""
            )
            + "。"
        ),
        (
            f"[ ] 2. 規格與影響確認：確認 scope.area={ruling.area!r}、"
            f"builds={ruling.builds or 'all'!r}、effective_date={ruling.effective_date!r} "
            f"與 review_impact={ruling.review_impact!r} 準確，且取代／候選關係無遺漏。"
        ),
    ]
    if has_log_only:
        items.append(
            "[ ] 3. 證據層級確認（RUL008 / UNVERIFIED）：現行來源僅含 role=log，"
            "升級 approved 前須補齊 confirmed-decision 或由 Uria 直接於 PR 確認。"
        )
        step_num = 4
    else:
        step_num = 3
    items.append(
        f"[ ] {step_num}. Uria 人工升級授權：確認無誤後由 Uria 於受保護 PR 將 status 由 draft 升為 approved，"
        "並補齊 approved_by、approved_at 與 approval_ref（本工具絕不代為核准）。"
    )
    return [sanitize_text(item) for item in items]


def build_ruling_audit_pack(
    *,
    repo_root: Path | None = None,
    ai_harness_root: Path | None = None,
    strict: bool = True,
    patterns_path: Path | None = None,
) -> dict[str, Any]:
    """Parse all 43 draft rulings read-only and construct a sanitized audit pack dict."""
    parsed_modules, harness_last_pull, last_pull_sha256, anomalies = load_all_rulings(
        repo_root=repo_root,
        ai_harness_root=ai_harness_root,
        strict=strict,
    )
    valid_l1_ids = _registered_l1_node_ids(repo_root=repo_root)

    all_entries: list[dict[str, Any]] = []
    l1_counter: Counter[str] = Counter({nid: 0 for nid in L1_REVIEW_NODE_IDS})
    impact_counter: Counter[str] = Counter()
    approved_count = 0
    draft_count = 0
    module_counts: dict[str, int] = {}
    sources_meta: dict[str, dict[str, Any]] = {}

    for mod_file in parsed_modules:
        module_counts[mod_file.module] = len(mod_file.rulings)
        sources_meta[mod_file.module] = {
            "source_ref": mod_file.source_ref,
            "source_sha256": mod_file.source_sha256,
            "line_count": mod_file.line_count,
            "ruling_count": len(mod_file.rulings),
        }
        for ruling in mod_file.rulings:
            if ruling.status == "approved":
                approved_count += 1
            elif ruling.status == DRAFT_STATUS:
                draft_count += 1

            impacted_l1, retained_l0_l2, retention_note = _derive_node_mapping(
                ruling, valid_l1_ids
            )
            for nid in impacted_l1:
                l1_counter[nid] += 1
            impact_counter[ruling.review_impact] += 1

            entry = {
                "id": ruling.id,
                "module": ruling.module,
                "area": ruling.area,
                "builds": ruling.builds,
                "effective_date": ruling.effective_date,
                "status": ruling.status,
                "superseded_by": ruling.superseded_by,
                "review_impact": ruling.review_impact,
                "title": _make_title(ruling),
                "summary": ruling.statement,
                "impacted_l1_nodes": impacted_l1,
                "retained_l0_l2_nodes": retained_l0_l2,
                "l0_l2_retention_note": retention_note,
                "conflict_note": DRAFT_CONFLICT_NOTE,
                "source_ref": ruling.source_ref,
                "source_line_start": ruling.source_line_start,
                "source_line_end": ruling.source_line_end,
                "source_sha256": ruling.source_sha256,
                "sources": list(ruling.sources),
                "source_details": list(ruling.source_details),
                "approval_checklist": _build_approval_checklist(ruling),
            }
            all_entries.append(entry)

    sources_meta["harness_last_pull"] = {
        "source_ref": "@ai-harness/.harness-last-pull",
        "source_sha256": last_pull_sha256,
        "value": harness_last_pull,
    }

    report: dict[str, Any] = {
        "schema_version": 1,
        "disclosures": {
            "approved_count": approved_count,
            "draft_count": draft_count,
            "m08_count": module_counts.get("m08", 0),
            "m09_count": module_counts.get("m09", 0),
            "harness_last_pull": harness_last_pull,
            "freshness_status": FRESHNESS_STATUS,
            "gas_docs_path_status": GAS_DOCS_PATH_STATUS,
            "finding_c_permitted": False,
            "governance_notice": GOVERNANCE_NOTICE,
        },
        "anomalies": anomalies,
        "sources": sources_meta,
        "node_impact_summary": {
            "l1_node_counts": {nid: l1_counter[nid] for nid in L1_REVIEW_NODE_IDS},
            "review_impact_counts": {
                "C": impact_counter.get("C", 0),
                "B": impact_counter.get("B", 0),
                "none": impact_counter.get("none", 0),
            },
            "l0_l2_retention_summary": {
                "L0": (
                    "AH-01（draft 隔離與禁 Finding C 硬鎖）、AH-08／GAS-01..07（權限、寫入鎖、金額稅額、IndexedDB 禁刪、狀態機確定性紅線）永久留駐 L0。"
                ),
                "L2": (
                    "AH-10（跨版部分取代鏈、多跳語意合讀、role=log／UNVERIFIED 證據鏈與 L1 低信心退回裁決）永久留駐 L2。"
                ),
            },
        },
        "rulings": all_entries,
        "secret_scan_passed": True,
    }

    sanitized_report = sanitize_value(report)
    resolved_patterns = (
        patterns_path
        if patterns_path is not None
        else (
            (Path(repo_root).resolve() / "config" / "secret_patterns.txt")
            if repo_root is not None
            else None
        )
    )
    active_patterns = secrets.load_patterns(resolved_patterns)
    serialized = json.dumps(sanitized_report, ensure_ascii=False, indent=2, sort_keys=True)
    findings = secrets.scan_text(
        serialized,
        patterns=active_patterns,
        file_path="reports/ruling-audit-pack.json",
    )
    if findings or ("/" + "Users/") in serialized:
        raise ValueError(
            f"Secret scan failed on sanitized audit pack JSON: {len(findings)} finding(s)."
        )
    return sanitized_report


def render_audit_pack_markdown(
    report: Mapping[str, Any],
    *,
    patterns_path: Path | None = None,
) -> str:
    """Render the 43 draft ruling audit pack as sanitized Markdown for Uria review."""
    d = report["disclosures"]
    sources = report["sources"]
    summary = report["node_impact_summary"]
    rulings = report["rulings"]

    lines: list[str] = [
        "# 43 條 Draft Ruling 人工審核包（M7）",
        "",
        f"> **治理聲明**：{d['governance_notice']}",
        "",
        "## 1. 誠實揭露與治理狀態（Hard Locks）",
        "",
        "| 揭露項目 | 現況值 | 治理約束說明 |",
        "|---|---|---|",
        f"| `approved_count` | `{d['approved_count']}` | 目前全庫已核准 ruling 數為 0，不得作正式 C 類依據 |",
        f"| `draft_count` | `{d['draft_count']}` | 全數維持 `status: draft`（`m08`: {d['m08_count']}、`m09`: {d['m09_count']}） |",
        f"| `harness_last_pull` | `{d['harness_last_pull']}` | 新鮮度狀態：`{d['freshness_status']}`（快照可能過期，不得宣稱即時最新） |",
        f"| `gas_docs_path_status` | `{d['gas_docs_path_status']}` | 本機文件庫未掛載，`local_owner_doc` 須先核對來源雜湊後方可採信 |",
        f"| `finding_c_permitted` | `{str(d['finding_c_permitted']).lower()}` | 嚴禁輸出 Finding `C`，所有疑慮固定標註 `{DRAFT_CONFLICT_NOTE}` |",
        "",
        "## 2. 唯讀來源檔案 SHA-256 指紋",
        "",
        "| 來源 | 相對別名 | 行數 / 值 | SHA-256 |",
        "|---|---|---:|---|",
        (
            f"| `m08` | `{sources['m08']['source_ref']}` | {sources['m08']['line_count']} 行（{sources['m08']['ruling_count']} 條） | "
            f"`{sources['m08']['source_sha256']}` |"
        ),
        (
            f"| `m09` | `{sources['m09']['source_ref']}` | {sources['m09']['line_count']} 行（{sources['m09']['ruling_count']} 條） | "
            f"`{sources['m09']['source_sha256']}` |"
        ),
        (
            f"| `.harness-last-pull` | `{sources['harness_last_pull']['source_ref']}` | `{sources['harness_last_pull']['value']}` | "
            f"`{sources['harness_last_pull']['source_sha256']}` |"
        ),
        "",
        "## 3. L1 預篩節點（AH-04..07、GAS-08..09）與 L0／L2 留駐對照摘要",
        "",
        f"- **L0 永久留駐**：{summary['l0_l2_retention_summary']['L0']}",
        f"- **L2 永久留駐**：{summary['l0_l2_retention_summary']['L2']}",
        (
            f"- **`review_impact` 分布**：`C` = {summary['review_impact_counts']['C']} 條、"
            f"`B` = {summary['review_impact_counts']['B']} 條、"
            f"`none` = {summary['review_impact_counts']['none']} 條"
        ),
        "",
        "| L1 節點 | 關聯 ruling 條數 | 節點職責（審核期間邊界） |",
        "|---|---:|---|",
        f"| `AH-04` | {summary['l1_node_counts']['AH-04']} | 技能路由（`query-ruling` / `review-pr`） |",
        f"| `AH-05` | {summary['l1_node_counts']['AH-05']} | RAG 片段相關度裁剪（`score` 與 `answer_confidence` 分離） |",
        f"| `AH-06` | {summary['l1_node_counts']['AH-06']} | 發現預分類（遇 draft 一律判 `draft_conflict`／`{DRAFT_CONFLICT_NOTE}`，禁判 `C`） |",
        f"| `AH-07` | {summary['l1_node_counts']['AH-07']} | 問 Uria 四條件門檻（draft 不得充當已定案免問依據） |",
        f"| `GAS-08` | {summary['l1_node_counts']['GAS-08']} | M09 前端撞票重試與寫入鎖遮罩風險預篩 |",
        f"| `GAS-09` | {summary['l1_node_counts']['GAS-09']} | 列印快照退化與 BDD 相關度初篩 |",
        "",
        "## 4. 43 條 Draft Ruling 差異對照總表",
        "",
        "| ID | 模組 | Area | 狀態 | Impact | 日期 | Builds | L1 影響節點 | 衝突註記 | 來源行號 |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]

    for r in rulings:
        l1_str = ", ".join(r["impacted_l1_nodes"])
        builds_str = r["builds"] or "all"
        loc = f"`{r['source_ref']}:{r['source_line_start']}-{r['source_line_end']}`"
        lines.append(
            f"| `{r['id']}` | `{r['module']}` | `{r['area']}` | `{r['status']}` | "
            f"`{r['review_impact']}` | `{r['effective_date']}` | `{builds_str}` | "
            f"{l1_str} | {r['conflict_note']} | {loc} |"
        )

    lines.extend(["", "## 5. 逐條核准檢核清單（供 Uria 人工審核）", ""])
    for r in rulings:
        builds_str = r["builds"] or "all"
        lines.extend(
            [
                f"### {r['title']}",
                "",
                (
                    f"- **基本屬性**：`id={r['id']}` ｜ `module={r['module']}` ｜ `status={r['status']}` ｜ "
                    f"`review_impact={r['review_impact']}` ｜ `effective_date={r['effective_date']}` ｜ `builds={builds_str}`"
                ),
                f"- **裁示摘要**：{r['summary']}",
                f"- **影響 L1 節點**：{', '.join(r['impacted_l1_nodes'])}",
                f"- **L0／L2 留駐註記**：{r['l0_l2_retention_note']}",
                f"- **衝突標記**：{r['conflict_note']}",
                (
                    f"- **唯讀出處**：`{r['source_ref']}:{r['source_line_start']}-{r['source_line_end']}` "
                    f"（`sha256: {r['source_sha256']}`；`sources: {', '.join(r['sources'])}`）"
                ),
                "- **人工核准檢核項**：",
            ]
        )
        for item in r["approval_checklist"]:
            lines.append(f"  - {item}")
        lines.append("")

    raw_md = "\n".join(lines).rstrip() + "\n"
    cleaned_md = sanitize_text(raw_md)
    active_patterns = secrets.load_patterns(patterns_path)
    findings = secrets.scan_text(
        cleaned_md,
        patterns=active_patterns,
        file_path="reports/ruling-audit-pack.md",
    )
    if findings or ("/" + "Users/") in cleaned_md:
        raise ValueError(
            f"Secret scan failed on sanitized audit pack Markdown: {len(findings)} finding(s)."
        )
    return cleaned_md


def write_ruling_audit_pack(
    *,
    repo_root: Path | None = None,
    ai_harness_root: Path | None = None,
    json_out: Path | None = None,
    md_out: Path | None = None,
    strict: bool = True,
) -> tuple[Path, Path, dict[str, Any]]:
    """Build and write ruling-audit-pack.json and ruling-audit-pack.md."""
    base = registry.find_repo_root() if repo_root is None else Path(repo_root).resolve()
    patterns_path = base / "config" / "secret_patterns.txt"
    report = build_ruling_audit_pack(
        repo_root=base,
        ai_harness_root=ai_harness_root,
        strict=strict,
        patterns_path=patterns_path,
    )
    md_text = render_audit_pack_markdown(report, patterns_path=patterns_path)

    target_json = (base / "reports" / "ruling-audit-pack.json") if json_out is None else Path(json_out)
    target_md = (base / "reports" / "ruling-audit-pack.md") if md_out is None else Path(md_out)
    target_json.parent.mkdir(parents=True, exist_ok=True)
    target_md.parent.mkdir(parents=True, exist_ok=True)

    target_json.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    target_md.write_text(md_text, encoding="utf-8")
    return target_json, target_md, report
