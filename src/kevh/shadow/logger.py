"""Pre-write secret-scanned and strictly whitelisted JSONL logger for Shadow Mode observations."""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
from pathlib import Path
from typing import Any, Mapping, Sequence

from kevh import registry, secrets
from kevh.secrets import SecretPattern
from kevh.shadow.gate import (
    ShadowComparisonReport,
    assert_shadow_node,
    project_log_record,
    scan_raw_strings,
    validate_shadow_flags,
)

_SECURITY_LOGGER = logging.getLogger("kevh.shadow.security")


@dataclass(frozen=True)
class ShadowLogWriteResult:
    """Result of attempting to write one shadow observation record."""

    written: bool
    dropped: bool
    log_path: str
    findings_count: int
    dropped_secret_count: int
    security_alert: dict[str, Any] | None = None


def _default_shadow_log_path() -> Path:
    return registry.find_repo_root() / ".scratch" / "shadow-logs" / "shadow.jsonl"


def _merge_findings(
    *finding_lists: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for items in finding_lists:
        for item in items:
            rule_id = str(item.get("rule_id", "")).strip()
            redacted = str(item.get("redacted", "***"))
            if not rule_id:
                continue
            sig = (rule_id, redacted)
            if sig not in seen:
                seen.add(sig)
                merged.append({"rule_id": rule_id, "redacted": redacted})
    return merged


class ShadowLogger:
    """Append-only JSONL logger with pre-projection secret scan, strict whitelist projection,
    and post-serialization secret scan before disk write.

    Any record triggering `kevh.secrets.scan_text` (secrets, PII, URLs, local user
    home paths, or `SEC005` forbidden phrases) is dropped without writing raw text to
    disk, increments `dropped_secret_count`, and emits a sanitized security alert.
    """

    def __init__(
        self,
        log_path: Path | str | None = None,
        *,
        patterns_path: Path | str | None = None,
    ) -> None:
        resolved = _default_shadow_log_path() if log_path is None else Path(log_path)
        if resolved.suffix != ".jsonl":
            raise ValueError(f"Shadow log path must end with '.jsonl', got {resolved.name!r}.")
        self.log_path: Path = resolved
        self._patterns: list[SecretPattern] = secrets.load_patterns(patterns_path)
        self.dropped_secret_count: int = 0
        self.written_count: int = 0
        self.stripped_source_field_count: int = 0
        self.security_alerts: list[dict[str, Any]] = []

    def _drop_for_secrets(
        self,
        node_id: str,
        findings: Sequence[Mapping[str, Any]],
    ) -> ShadowLogWriteResult:
        self.dropped_secret_count += 1
        rule_ids = sorted({str(item["rule_id"]) for item in findings})
        alert = {
            "event": "shadow_log_secret_dropped",
            "node_id": node_id,
            "rule_ids": rule_ids,
            "findings_count": len(findings),
            "dropped_secret_count": self.dropped_secret_count,
            "redacted_samples": [str(item["redacted"]) for item in findings[:5]],
        }
        self.security_alerts.append(alert)
        _SECURITY_LOGGER.warning(
            "Shadow log record dropped before write: node=%s rules=%s count=%d",
            alert["node_id"],
            ",".join(rule_ids),
            self.dropped_secret_count,
        )
        return ShadowLogWriteResult(
            written=False,
            dropped=True,
            log_path=self.log_path.name,
            findings_count=len(findings),
            dropped_secret_count=self.dropped_secret_count,
            security_alert=dict(alert),
        )

    def write_record(
        self,
        record: ShadowComparisonReport | Mapping[str, Any],
    ) -> ShadowLogWriteResult:
        """Scan raw input for secrets, project through strict whitelist, re-scan JSON, then write."""
        if isinstance(record, ShadowComparisonReport):
            payload = record.to_log_record()
            pre_findings: Sequence[Mapping[str, Any]] = record.input_secret_findings
        else:
            payload = dict(record)
            pre_findings = ()

        if "node_id" not in payload:
            raise ValueError("Shadow log record must include 'node_id'.")
        node_id = str(payload["node_id"])
        assert_shadow_node(node_id)
        validate_shadow_flags(payload)

        # Pass 1: Recursive secret scan over the full raw input before any whitelist projection.
        raw_findings = scan_raw_strings(
            payload,
            patterns=self._patterns,
            file_path=self.log_path.name,
        )
        initial_findings = _merge_findings(pre_findings, raw_findings)
        if initial_findings:
            return self._drop_for_secrets(node_id, initial_findings)

        # Strict whitelist projection: drop all unwhitelisted keys and uncontrolled free text.
        projected_payload, dropped_fields = project_log_record(payload)
        if dropped_fields > 0:
            self.stripped_source_field_count += dropped_fields
            _SECURITY_LOGGER.warning(
                "Shadow log projected away %d unwhitelisted field/value(s) before write: node=%s",
                dropped_fields,
                node_id,
            )

        # Pass 2: Second-line secret scan on the final serialized JSON line.
        serialized = json.dumps(projected_payload, ensure_ascii=False, separators=(",", ":"))
        serialized_findings = secrets.scan_text(
            serialized,
            patterns=self._patterns,
            file_path=self.log_path.name,
            allowed_url_prefixes=(),
        )
        if serialized_findings:
            return self._drop_for_secrets(node_id, _merge_findings(serialized_findings))

        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(serialized + "\n")
        self.written_count += 1
        return ShadowLogWriteResult(
            written=True,
            dropped=False,
            log_path=self.log_path.name,
            findings_count=0,
            dropped_secret_count=self.dropped_secret_count,
            security_alert=None,
        )

    def write_batch(
        self,
        records: Sequence[ShadowComparisonReport | Mapping[str, Any]],
    ) -> list[ShadowLogWriteResult]:
        """Write a sequence of shadow records with per-record secret scanning."""
        return [self.write_record(rec) for rec in records]
