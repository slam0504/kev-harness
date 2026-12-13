"""Secret, PII, URL, local-path, and forbidden-term scanner for kevh."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
from typing import Any, Mapping, Pattern, Sequence

from kevh import registry

DEFAULT_EXCLUDE_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        "__pycache__",
        ".pytest_cache",
    }
)

_URL_PATTERN_RAW = "https?://"
_URL_EXTRACT_RE = re.compile(r"https?://[^\s\"'<>)\]]+")
_BINARY_SNIFF_BYTES = 8192


@dataclass(frozen=True)
class SecretPattern:
    """Single compiled secret/PII detection pattern."""

    rule_id: str
    raw_pattern: str
    regex: Pattern[str]


def resolve_patterns_path(path: Path | str | None = None) -> Path:
    """Resolve the secret patterns definition file."""
    if path is not None:
        return Path(path).expanduser().resolve()
    return (registry.find_repo_root() / "config" / "secret_patterns.txt").resolve()


def load_patterns(path: Path | str | None = None) -> list[SecretPattern]:
    """Load and compile tab-separated <RULE_ID>\\t<REGEX> patterns."""
    patterns_file = resolve_patterns_path(path)
    if not patterns_file.is_file():
        raise FileNotFoundError(f"Secret patterns file not found: {patterns_file}")

    compiled: list[SecretPattern] = []
    seen: set[tuple[str, str]] = set()
    for line_no, raw_line in enumerate(
        patterns_file.read_text(encoding="utf-8").splitlines(),
        start=1,
    ):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = raw_line.split("\t")
        if len(parts) < 2 or not parts[0].strip() or not parts[1]:
            raise ValueError(
                f"Invalid pattern line {line_no} in {patterns_file}: expected '<RULE_ID>\\t<REGEX>'."
            )
        rule_id = parts[0].strip()
        raw_pattern = parts[1]
        key = (rule_id, raw_pattern)
        if key in seen:
            continue
        seen.add(key)
        try:
            regex = re.compile(raw_pattern)
        except re.error as exc:
            raise ValueError(
                f"Invalid regex at line {line_no} in {patterns_file}: {exc}"
            ) from exc
        compiled.append(SecretPattern(rule_id=rule_id, raw_pattern=raw_pattern, regex=regex))

    if not compiled:
        raise ValueError(f"No patterns loaded from {patterns_file}")
    return compiled


def load_url_allowlist(path: Path | str) -> dict[str, list[str]]:
    """Load a file-level URL allowlist JSON mapping rel-path (or '*') to allowed prefixes."""
    allowlist_file = Path(path).expanduser().resolve()
    if not allowlist_file.is_file():
        raise FileNotFoundError(f"URL allowlist file not found: {allowlist_file}")
    data = json.loads(allowlist_file.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("URL allowlist JSON must be an object mapping file paths to URL prefixes.")
    normalized: dict[str, list[str]] = {}
    for file_key, prefixes in data.items():
        if not isinstance(file_key, str) or not isinstance(prefixes, list):
            raise ValueError(
                f"Invalid allowlist entry for {file_key!r}: expected list of URL prefix strings."
            )
        clean_prefixes: list[str] = []
        for prefix in prefixes:
            if not isinstance(prefix, str) or not prefix:
                raise ValueError(
                    f"Invalid allowlist prefix for {file_key!r}: must be a non-empty string."
                )
            clean_prefixes.append(prefix)
        clean_key = file_key.replace("\\", "/").lstrip("./") or "*"
        normalized[clean_key] = clean_prefixes
    return normalized


def _redact(text: str) -> str:
    if len(text) <= 8:
        return "***"
    return f"{text[:4]}***{text[-2:]}"


def _allowed_prefixes_for_file(
    rel_posix: str,
    url_allowlist: Mapping[str, Sequence[str]] | None,
) -> tuple[str, ...]:
    if not url_allowlist:
        return ()
    prefixes: list[str] = []
    if "*" in url_allowlist:
        prefixes.extend(url_allowlist["*"])
    norm_rel = rel_posix.replace("\\", "/").lstrip("./")
    if norm_rel in url_allowlist:
        prefixes.extend(url_allowlist[norm_rel])
    return tuple(prefixes)


def scan_text(
    text: str,
    *,
    patterns: Sequence[SecretPattern] | None = None,
    file_path: str = "<text>",
    allowed_url_prefixes: Sequence[str] = (),
) -> list[dict[str, Any]]:
    """Scan UTF-8 text line by line and return structured findings."""
    active_patterns = load_patterns() if patterns is None else list(patterns)
    findings: list[dict[str, Any]] = []
    norm_file = file_path.replace("\\", "/")

    for line_no, line in enumerate(text.splitlines(), start=1):
        for pat in active_patterns:
            if pat.raw_pattern == _URL_PATTERN_RAW and allowed_url_prefixes:
                for url_match in _URL_EXTRACT_RE.finditer(line):
                    url_val = url_match.group(0)
                    if any(url_val.startswith(prefix) for prefix in allowed_url_prefixes):
                        continue
                    findings.append(
                        {
                            "rule_id": pat.rule_id,
                            "file": norm_file,
                            "line": line_no,
                            "start": url_match.start(),
                            "end": url_match.end(),
                            "redacted": _redact(url_val),
                        }
                    )
                continue

            for match in pat.regex.finditer(line):
                matched = match.group(0)
                findings.append(
                    {
                        "rule_id": pat.rule_id,
                        "file": norm_file,
                        "line": line_no,
                        "start": match.start(),
                        "end": match.end(),
                        "redacted": _redact(matched),
                    }
                )

    findings.sort(
        key=lambda item: (
            item["file"],
            item["line"],
            item["start"],
            item["rule_id"],
        )
    )
    return findings


def _is_binary_bytes(sample: bytes) -> bool:
    return b"\x00" in sample


def scan_file(
    file_path: Path | str,
    *,
    patterns: Sequence[SecretPattern] | None = None,
    display_path: str | None = None,
    allowed_url_prefixes: Sequence[str] = (),
) -> list[dict[str, Any]]:
    """Scan a single file on disk; skips binary files containing NUL bytes."""
    path_obj = Path(file_path)
    raw = path_obj.read_bytes()
    if _is_binary_bytes(raw[:_BINARY_SNIFF_BYTES]):
        return []
    text = raw.decode("utf-8", errors="replace")
    label = display_path if display_path is not None else str(path_obj)
    return scan_text(
        text,
        patterns=patterns,
        file_path=label,
        allowed_url_prefixes=allowed_url_prefixes,
    )


def _normalize_excludes(exclude: Sequence[str] | None) -> set[str]:
    normalized: set[str] = set()
    if not exclude:
        return normalized
    for raw in exclude:
        for item in raw.split(","):
            cleaned = item.strip().replace("\\", "/")
            while cleaned.startswith("./"):
                cleaned = cleaned[2:]
            cleaned = cleaned.rstrip("/")
            if cleaned:
                normalized.add(cleaned)
    return normalized


def _is_excluded(rel_posix: str, name: str, exclude_set: set[str], is_dir: bool) -> bool:
    if name == ".git":
        return True
    if is_dir and (name in DEFAULT_EXCLUDE_DIRS or name.endswith(".egg-info")):
        return True
    if name in exclude_set or rel_posix in exclude_set:
        return True
    for entry in exclude_set:
        if "/" in entry and (rel_posix == entry or rel_posix.startswith(entry + "/")):
            return True
    return False


def scan_directory_report(
    root: Path | str,
    *,
    patterns_path: Path | str | None = None,
    exclude: Sequence[str] | None = None,
    url_allowlist: Mapping[str, Sequence[str]] | None = None,
) -> dict[str, Any]:
    """Recursively scan root and return a structured report dict."""
    root_path = Path(root).expanduser().resolve()
    if not root_path.exists():
        raise FileNotFoundError(f"Scan root does not exist: {root_path}")

    resolved_patterns = resolve_patterns_path(patterns_path)
    patterns = load_patterns(resolved_patterns)
    exclude_set = _normalize_excludes(exclude)

    findings: list[dict[str, Any]] = []
    files_scanned = 0

    if root_path.is_file():
        if root_path.resolve() != resolved_patterns:
            rel_posix = root_path.name
            prefixes = _allowed_prefixes_for_file(rel_posix, url_allowlist)
            findings.extend(
                scan_file(
                    root_path,
                    patterns=patterns,
                    display_path=rel_posix,
                    allowed_url_prefixes=prefixes,
                )
            )
            files_scanned = 1
        return {
            "ok": len(findings) == 0,
            "files_scanned": files_scanned,
            "findings": findings,
        }

    for dirpath, dirnames, filenames in os.walk(root_path, followlinks=False):
        current_dir = Path(dirpath)
        rel_dir = current_dir.relative_to(root_path)
        rel_dir_posix = "" if str(rel_dir) == "." else rel_dir.as_posix()

        kept_dirs: list[str] = []
        for dirname in sorted(dirnames):
            child_rel = f"{rel_dir_posix}/{dirname}" if rel_dir_posix else dirname
            if not _is_excluded(child_rel, dirname, exclude_set, is_dir=True):
                kept_dirs.append(dirname)
        dirnames[:] = kept_dirs

        for filename in sorted(filenames):
            child_rel = f"{rel_dir_posix}/{filename}" if rel_dir_posix else filename
            if _is_excluded(child_rel, filename, exclude_set, is_dir=False):
                continue
            full_path = current_dir / filename
            if full_path.is_symlink() or not full_path.is_file():
                continue
            if full_path.resolve() == resolved_patterns:
                continue
            files_scanned += 1
            prefixes = _allowed_prefixes_for_file(child_rel, url_allowlist)
            findings.extend(
                scan_file(
                    full_path,
                    patterns=patterns,
                    display_path=child_rel,
                    allowed_url_prefixes=prefixes,
                )
            )

    findings.sort(
        key=lambda item: (
            item["file"],
            item["line"],
            item["start"],
            item["rule_id"],
        )
    )
    return {
        "ok": len(findings) == 0,
        "files_scanned": files_scanned,
        "findings": findings,
    }


def scan_directory(
    root: Path | str,
    *,
    patterns_path: Path | str | None = None,
    exclude: Sequence[str] | None = None,
    url_allowlist: Mapping[str, Sequence[str]] | None = None,
) -> list[dict[str, Any]]:
    """Recursively scan root and return the list of findings."""
    report = scan_directory_report(
        root,
        patterns_path=patterns_path,
        exclude=exclude,
        url_allowlist=url_allowlist,
    )
    return list(report["findings"])
