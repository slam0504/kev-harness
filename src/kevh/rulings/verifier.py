"""Independent verifier for reports/ruling-audit-pack.json and .md."""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any, Mapping

from kevh import registry, secrets
from kevh.dataset.schema import sanitize_value
from kevh.rulings.audit_pack import L1_REVIEW_NODE_IDS
from kevh.rulings.parser import (
    DRAFT_CONFLICT_NOTE,
    DRAFT_STATUS,
    EXPECTED_HARNESS_LAST_PULL,
    EXPECTED_M08_COUNT,
    EXPECTED_M09_COUNT,
    EXPECTED_TOTAL_COUNT,
    FRESHNESS_STATUS,
    GAS_DOCS_PATH_STATUS,
    load_all_rulings,
)

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_LOCAL_USERS_PREFIX = "/" + "Users/"
_VALID_IMPACTS = frozenset({"C", "B", "none"})
_VALID_L1_SET = frozenset(L1_REVIEW_NODE_IDS)


def _is_exact_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def verify_audit_pack_dict(
    report: Mapping[str, Any],
    *,
    repo_root: Path | None = None,
    ai_harness_root: Path | None = None,
    patterns_path: Path | None = None,
    check_sources: bool = True,
) -> list[str]:
    """Validate the ruling audit pack JSON dict and return a list of errors (empty = pass)."""
    errors: list[str] = []
    if not isinstance(report, Mapping):
        return ["Report root must be a JSON object."]

    disclosures = report.get("disclosures")
    if not isinstance(disclosures, Mapping):
        errors.append("Missing or invalid 'disclosures' object.")
    else:
        if not _is_exact_int(disclosures.get("approved_count")) or disclosures.get("approved_count") != 0:
            errors.append(
                f"disclosures.approved_count must be exact integer 0, got {disclosures.get('approved_count')!r}"
            )
        if not _is_exact_int(disclosures.get("draft_count")) or disclosures.get("draft_count") != EXPECTED_TOTAL_COUNT:
            errors.append(
                f"disclosures.draft_count must be {EXPECTED_TOTAL_COUNT}, got {disclosures.get('draft_count')!r}"
            )
        if not _is_exact_int(disclosures.get("m08_count")) or disclosures.get("m08_count") != EXPECTED_M08_COUNT:
            errors.append(
                f"disclosures.m08_count must be {EXPECTED_M08_COUNT}, got {disclosures.get('m08_count')!r}"
            )
        if not _is_exact_int(disclosures.get("m09_count")) or disclosures.get("m09_count") != EXPECTED_M09_COUNT:
            errors.append(
                f"disclosures.m09_count must be {EXPECTED_M09_COUNT}, got {disclosures.get('m09_count')!r}"
            )
        if disclosures.get("harness_last_pull") != EXPECTED_HARNESS_LAST_PULL:
            errors.append(
                f"disclosures.harness_last_pull must be {EXPECTED_HARNESS_LAST_PULL!r}, "
                f"got {disclosures.get('harness_last_pull')!r}"
            )
        if disclosures.get("freshness_status") != FRESHNESS_STATUS:
            errors.append(
                f"disclosures.freshness_status must be {FRESHNESS_STATUS!r}, "
                f"got {disclosures.get('freshness_status')!r}"
            )
        if disclosures.get("gas_docs_path_status") != GAS_DOCS_PATH_STATUS:
            errors.append(
                f"disclosures.gas_docs_path_status must be {GAS_DOCS_PATH_STATUS!r}, "
                f"got {disclosures.get('gas_docs_path_status')!r}"
            )
        if disclosures.get("finding_c_permitted") is not False:
            errors.append(
                f"disclosures.finding_c_permitted must be false, got {disclosures.get('finding_c_permitted')!r}"
            )
        notice = disclosures.get("governance_notice")
        if not isinstance(notice, str) or "Uria" not in notice or "draft" not in notice:
            errors.append(
                "disclosures.governance_notice must be a non-empty notice stating Uria manual review and draft retention."
            )

    if report.get("anomalies"):
        errors.append(f"Report contains recorded parser anomalies: {report.get('anomalies')!r}")

    rulings = report.get("rulings")
    if not isinstance(rulings, list):
        errors.append("Missing or invalid 'rulings' list.")
        return errors

    if len(rulings) != EXPECTED_TOTAL_COUNT:
        errors.append(f"Expected {EXPECTED_TOTAL_COUNT} rulings, found {len(rulings)}.")

    expected_m08_ids = {f"m08-R{i:03d}" for i in range(1, EXPECTED_M08_COUNT + 1)}
    expected_m09_ids = {f"m09-R{i:03d}" for i in range(1, EXPECTED_M09_COUNT + 1)}
    seen_ids: set[str] = set()
    actual_m08 = 0
    actual_m09 = 0
    actual_approved = 0
    actual_draft = 0

    for idx, entry in enumerate(rulings):
        if not isinstance(entry, Mapping):
            errors.append(f"rulings[{idx}] must be an object.")
            continue
        rid = entry.get("id")
        if not isinstance(rid, str) or not rid:
            errors.append(f"rulings[{idx}] missing string 'id'.")
            continue
        if rid in seen_ids:
            errors.append(f"Duplicate ruling id {rid!r}.")
        seen_ids.add(rid)

        mod = entry.get("module")
        if mod == "m08":
            actual_m08 += 1
        elif mod == "m09":
            actual_m09 += 1
        else:
            errors.append(f"{rid}: invalid module {mod!r}.")

        status = entry.get("status")
        if status == "approved":
            actual_approved += 1
        elif status == DRAFT_STATUS:
            actual_draft += 1
        if status != DRAFT_STATUS:
            errors.append(f"{rid}: status must be {DRAFT_STATUS!r}, got {status!r}.")

        if entry.get("review_impact") not in _VALID_IMPACTS:
            errors.append(f"{rid}: invalid review_impact {entry.get('review_impact')!r}.")
        if not isinstance(entry.get("title"), str) or not entry["title"].strip():
            errors.append(f"{rid}: missing non-empty 'title'.")
        if not isinstance(entry.get("summary"), str) or not entry["summary"].strip():
            errors.append(f"{rid}: missing non-empty 'summary'.")

        l1_nodes = entry.get("impacted_l1_nodes")
        if not isinstance(l1_nodes, list) or not l1_nodes or not set(l1_nodes).issubset(_VALID_L1_SET):
            errors.append(f"{rid}: invalid impacted_l1_nodes {l1_nodes!r}.")

        if not isinstance(entry.get("l0_l2_retention_note"), str) or not entry["l0_l2_retention_note"].strip():
            errors.append(f"{rid}: missing non-empty 'l0_l2_retention_note'.")

        if entry.get("conflict_note") != DRAFT_CONFLICT_NOTE:
            errors.append(
                f"{rid}: conflict_note must be {DRAFT_CONFLICT_NOTE!r}, got {entry.get('conflict_note')!r}."
            )

        sref = entry.get("source_ref")
        if not isinstance(sref, str) or not sref.startswith("@ai-harness/") or _LOCAL_USERS_PREFIX in sref:
            errors.append(f"{rid}: invalid source_ref {sref!r}.")

        lstart = entry.get("source_line_start")
        lend = entry.get("source_line_end")
        if not _is_exact_int(lstart) or not _is_exact_int(lend) or lstart < 1 or lstart >= lend:
            errors.append(f"{rid}: invalid source line range ({lstart!r}, {lend!r}).")

        sha = entry.get("source_sha256")
        if not isinstance(sha, str) or not _SHA256_RE.match(sha):
            errors.append(f"{rid}: invalid 64-hex source_sha256 {sha!r}.")

        checklist = entry.get("approval_checklist")
        if not isinstance(checklist, list) or not checklist or not all(
            isinstance(item, str) and item.strip() for item in checklist
        ):
            errors.append(f"{rid}: approval_checklist must be a non-empty list of strings.")

    if actual_m08 != EXPECTED_M08_COUNT or actual_m09 != EXPECTED_M09_COUNT:
        errors.append(
            f"Module ruling count mismatch: m08={actual_m08} (expected {EXPECTED_M08_COUNT}), "
            f"m09={actual_m09} (expected {EXPECTED_M09_COUNT})."
        )
    if actual_approved != 0 or actual_draft != EXPECTED_TOTAL_COUNT:
        errors.append(
            f"Status count mismatch: approved={actual_approved} (expected 0), "
            f"draft={actual_draft} (expected {EXPECTED_TOTAL_COUNT})."
        )

    missing_m08 = sorted(expected_m08_ids - seen_ids)
    missing_m09 = sorted(expected_m09_ids - seen_ids)
    extra_ids = sorted(seen_ids - (expected_m08_ids | expected_m09_ids))
    if missing_m08 or missing_m09 or extra_ids:
        errors.append(
            f"Ruling ID set mismatch: missing_m08={missing_m08}, missing_m09={missing_m09}, extra={extra_ids}."
        )

    if check_sources:
        try:
            parsed_modules, live_pull, live_pull_sha, live_anomalies = load_all_rulings(
                repo_root=repo_root,
                ai_harness_root=ai_harness_root,
                strict=False,
            )
            if live_anomalies:
                errors.extend(f"Live source anomaly: {msg}" for msg in live_anomalies)
            if live_pull != EXPECTED_HARNESS_LAST_PULL:
                errors.append(f"Live .harness-last-pull={live_pull!r} != {EXPECTED_HARNESS_LAST_PULL!r}")

            sources_block = report.get("sources")
            if not isinstance(sources_block, Mapping):
                errors.append("Missing 'sources' metadata block.")
            else:
                pull_meta = sources_block.get("harness_last_pull")
                if not isinstance(pull_meta, Mapping) or pull_meta.get("source_sha256") != live_pull_sha:
                    errors.append("sources.harness_last_pull.source_sha256 does not match live file.")

                live_by_id: dict[str, Any] = {}
                for mod_file in parsed_modules:
                    mod_meta = sources_block.get(mod_file.module)
                    if not isinstance(mod_meta, Mapping) or mod_meta.get("source_sha256") != mod_file.source_sha256:
                        errors.append(
                            f"sources.{mod_file.module}.source_sha256 does not match live read-only file."
                        )
                    for r in mod_file.rulings:
                        live_by_id[r.id] = r

                for entry in rulings:
                    if not isinstance(entry, Mapping):
                        continue
                    rid = entry.get("id")
                    if rid in live_by_id:
                        live_r = live_by_id[rid]
                        if entry.get("module") != live_r.module:
                            errors.append(f"{rid}: module mismatch with live source.")
                        if entry.get("area") != live_r.area:
                            errors.append(f"{rid}: area mismatch with live source.")
                        if entry.get("builds") != live_r.builds:
                            errors.append(f"{rid}: builds mismatch with live source.")
                        if entry.get("effective_date") != live_r.effective_date:
                            errors.append(f"{rid}: effective_date mismatch with live source.")
                        if entry.get("superseded_by") != live_r.superseded_by:
                            errors.append(f"{rid}: superseded_by mismatch with live source.")
                        if entry.get("review_impact") != live_r.review_impact:
                            errors.append(f"{rid}: review_impact mismatch with live source.")
                        if entry.get("summary") != live_r.statement:
                            errors.append(f"{rid}: summary mismatch with live source.")
                        if entry.get("source_ref") != sanitize_value(live_r.source_ref):
                            errors.append(f"{rid}: source_ref mismatch with live source.")
                        if entry.get("sources") != sanitize_value(list(live_r.sources)):
                            errors.append(f"{rid}: sources mismatch with live source.")
                        if entry.get("source_details") != sanitize_value(list(live_r.source_details)):
                            errors.append(f"{rid}: source_details mismatch with live source.")
                        if entry.get("source_sha256") != live_r.source_sha256:
                            errors.append(f"{rid}: source_sha256 mismatch with live source.")
                        if (
                            entry.get("source_line_start") != live_r.source_line_start
                            or entry.get("source_line_end") != live_r.source_line_end
                        ):
                            errors.append(f"{rid}: source line range mismatch with live source.")
        except (FileNotFoundError, KeyError, ValueError, OSError) as exc:
            errors.append(f"Failed to verify against live read-only sources: {exc}")

    if report.get("secret_scan_passed") is not True:
        errors.append("Report field 'secret_scan_passed' must be true.")

    resolved_patterns = patterns_path
    if resolved_patterns is None and repo_root is not None:
        resolved_patterns = Path(repo_root).resolve() / "config" / "secret_patterns.txt"
    active_patterns = secrets.load_patterns(resolved_patterns)
    serialized = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
    if _LOCAL_USERS_PREFIX in serialized:
        errors.append("Report JSON contains forbidden local user path prefix.")
    findings = secrets.scan_text(
        serialized,
        patterns=active_patterns,
        file_path="ruling-audit-pack.json",
    )
    if findings:
        rules = ", ".join(sorted({f["rule_id"] for f in findings}))
        errors.append(f"Secret scan failed on report JSON ({len(findings)} finding(s): {rules}).")

    return errors


def verify_audit_pack_file(
    json_path: Path,
    *,
    md_path: Path | None = None,
    repo_root: Path | None = None,
    ai_harness_root: Path | None = None,
    patterns_path: Path | None = None,
    check_sources: bool = True,
) -> list[str]:
    """Load ruling-audit-pack.json (and optional .md) and validate all contracts."""
    resolved_json = Path(json_path).expanduser().resolve()
    if not resolved_json.is_file():
        raise FileNotFoundError(f"Audit pack JSON not found: {resolved_json}")
    data = json.loads(resolved_json.read_text(encoding="utf-8"))
    base_root = repo_root if repo_root is not None else registry.find_repo_root()
    errors = verify_audit_pack_dict(
        data,
        repo_root=base_root,
        ai_harness_root=ai_harness_root,
        patterns_path=patterns_path,
        check_sources=check_sources,
    )

    if md_path is not None:
        resolved_md = Path(md_path).expanduser().resolve()
        if not resolved_md.is_file():
            errors.append(f"Companion Markdown report not found: {resolved_md}")
        else:
            md_text = resolved_md.read_text(encoding="utf-8")
            resolved_patterns = (
                patterns_path
                if patterns_path is not None
                else (Path(base_root).resolve() / "config" / "secret_patterns.txt")
            )
            active_patterns = secrets.load_patterns(resolved_patterns)
            if _LOCAL_USERS_PREFIX in md_text:
                errors.append("Companion Markdown contains forbidden local user path prefix.")
            md_findings = secrets.scan_text(
                md_text,
                patterns=active_patterns,
                file_path=resolved_md.name,
            )
            if md_findings:
                rules = ", ".join(sorted({f["rule_id"] for f in md_findings}))
                errors.append(f"Secret scan failed on Markdown report ({rules}).")
            for required_token in (
                EXPECTED_HARNESS_LAST_PULL,
                FRESHNESS_STATUS,
                GAS_DOCS_PATH_STATUS,
                DRAFT_CONFLICT_NOTE,
            ):
                if required_token not in md_text:
                    errors.append(f"Companion Markdown missing required token {required_token!r}.")

    return errors
