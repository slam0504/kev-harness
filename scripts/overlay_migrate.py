#!/usr/bin/env python3
"""Non-destructive private file migration, sha256 manifest generation, and verification."""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any, Pattern, Sequence

_REPO_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_DEST_NAME = ".private"
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_MANIFEST_LINE_RE = re.compile(r"^([0-9a-f]{64})  (.+)$")

PRIVATE_FILE_GLOBS: tuple[str, ...] = (
    "data/golden/*.jsonl",
    "data/lora/*.jsonl",
    "reports/ruling-audit-pack.json",
    "reports/ruling-audit-pack.md",
    "reports/human-audit-sheet.csv",
    "reports/dataset-validation.json",
    "reports/l2-baseline-benchmark.json",
    "reports/l2-baseline-benchmark.md",
    "reports/phase1-ece-benchmark.json",
    "reports/phase1-ece-benchmark.md",
    "reports/phase1-lora-benchmark.json",
    "reports/phase1-lora-benchmark.md",
    "docs/architecture.png",
    "docs/gas-review-pr-kev-spec.md",
    "scripts/spec_checks/gas_review_pr.py",
    "tests/fixtures/specs/gas_review_pr/*.md",
    "tests/fixtures/specs/workflow_rag/ah05_rag_query_live_5427.json",
)

PUBLIC_ROOT_KEYS: frozenset[str] = frozenset(
    {
        "workflow",
        "workflow-l0-integ",
        "workflow-l0-p3",
        "rag-harness",
        "ai-agent-loop",
        "agent-context-mcp-server",
    }
)

PRIVATE_NODE_PREFIXES: tuple[str, ...] = ("AH-", "GAS-")
VALID_KINDS: frozenset[str] = frozenset({"copied", "generated_overlay_config"})
PRIVATE_EXTRACTOR_MODULES: tuple[str, ...] = (
    "_common.py",
    "wf_01.py",
    "wf_03.py",
    "wf_08.py",
    "wf_12.py",
    "wf_15.py",
    "ah_04.py",
    "ah_05.py",
    "ah_06.py",
    "ah_07.py",
    "gas_08.py",
    "gas_09.py",
)


def _glob_to_regex(pattern: str) -> Pattern[str]:
    """Compile a POSIX glob pattern ('*', '**', '?') into a full-match regex."""
    norm = pattern.replace("\\", "/").strip()
    while norm.startswith("./"):
        norm = norm[2:]
    parts: list[str] = ["^"]
    idx = 0
    length = len(norm)
    while idx < length:
        ch = norm[idx]
        if ch == "*":
            if idx + 1 < length and norm[idx + 1] == "*":
                if idx + 2 < length and norm[idx + 2] == "/":
                    parts.append("(?:.*/)?")
                    idx += 3
                else:
                    parts.append(".*")
                    idx += 2
            else:
                parts.append("[^/]*")
                idx += 1
        elif ch == "?":
            parts.append("[^/]")
            idx += 1
        else:
            parts.append(re.escape(ch))
            idx += 1
    parts.append("$")
    return re.compile("".join(parts))


_COMPILED_PRIVATE_GLOBS: tuple[Pattern[str], ...] = tuple(
    _glob_to_regex(glob_pat) for glob_pat in PRIVATE_FILE_GLOBS
)


def _sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _sha256_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _validate_rel_path(rel_path: str) -> Path:
    if not isinstance(rel_path, str) or not rel_path.strip():
        raise ValueError(f"Invalid empty relative path: {rel_path!r}")
    if "\\" in rel_path or rel_path.startswith(("/", "~")):
        raise ValueError(f"Path must be POSIX relative: {rel_path!r}")
    candidate = Path(rel_path)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise ValueError(f"Unsafe relative path: {rel_path!r}")
    return candidate


def _collect_git_tracked_paths(repo_root: Path) -> list[str]:
    proc = subprocess.run(
        ["git", "-C", str(repo_root), "ls-files", "-z"],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        stderr = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(
            f"git ls-files failed for {repo_root}: {stderr or f'exit {proc.returncode}'}"
        )
    entries = [
        chunk.decode("utf-8", errors="surrogateescape")
        for chunk in proc.stdout.split(b"\x00")
        if chunk
    ]
    return sorted(set(entries))


def collect_private_source_paths(repo_root: Path) -> list[str]:
    """Return sorted git-tracked relative POSIX paths matching private migration rules."""
    tracked = _collect_git_tracked_paths(repo_root)
    matched: list[str] = []
    for rel in tracked:
        if any(regex.match(rel) for regex in _COMPILED_PRIVATE_GLOBS):
            matched.append(rel)
    return sorted(matched)


def _load_forbidden_terms(repo_root: Path) -> tuple[str, ...]:
    boundary_path = repo_root / "config" / "public_boundary.json"
    if not boundary_path.is_file():
        return ()
    data = json.loads(boundary_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        return ()
    terms = data.get("forbidden_terms", [])
    if not isinstance(terms, list):
        return ()
    return tuple(item for item in terms if isinstance(item, str) and item)


def _parse_l0_term_rules_from_source(source: str) -> list[dict[str, Any]]:
    """Extract _L0TermRule(category, term, pattern) entries from redline.py source via AST."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []

    rules: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        func_name = func.id if isinstance(func, ast.Name) else (func.attr if isinstance(func, ast.Attribute) else "")
        if func_name != "_L0TermRule" or len(node.args) < 3:
            continue
        cat_arg, term_arg, pat_arg = node.args[0], node.args[1], node.args[2]
        if not (isinstance(cat_arg, ast.Constant) and isinstance(cat_arg.value, str)):
            continue
        if not (isinstance(term_arg, ast.Constant) and isinstance(term_arg.value, str)):
            continue
        cat = cat_arg.value
        term = term_arg.value
        key = (cat, term)
        if key in seen:
            continue
        seen.add(key)

        pat_segment = ast.get_source_segment(source, pat_arg) or ""
        entry: dict[str, Any] = {"category": cat, "term": term}
        if "[A-Za-z0-9_]*" in pat_segment:
            entry["prefix"] = True
        rules.append(entry)
    return rules


def _git_show_bytes(repo_root: Path, ref: str, rel_path: str) -> bytes | None:
    proc = subprocess.run(
        ["git", "-C", str(repo_root), "show", f"{ref}:{rel_path}"],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    return proc.stdout


def _git_show_file(repo_root: Path, ref: str, rel_path: str) -> str | None:
    raw = _git_show_bytes(repo_root, ref, rel_path)
    if raw is None:
        return None
    return raw.decode("utf-8", errors="replace")


def _extract_private_extractors(
    repo_root: Path,
    *,
    dest: Path | None = None,
) -> dict[str, bytes]:
    """Backup pre-split extractor modules from baseline git tag into <dest>/extractors/."""
    payloads: dict[str, bytes] = {}
    for mod_name in PRIVATE_EXTRACTOR_MODULES:
        rel_src = f"src/kevh/dataset/extractors/{mod_name}"
        raw: bytes | None = None
        for ref in ("public-private-split-base", "pre-private-removal"):
            raw = _git_show_bytes(repo_root, ref, rel_src)
            if raw is not None:
                break
        if raw is None and dest is not None:
            existing = dest / "extractors" / mod_name
            if existing.is_file():
                raw = existing.read_bytes()
        if raw is not None:
            payloads[f"extractors/{mod_name}"] = raw
    return payloads


def _extract_private_redline_rules(repo_root: Path) -> list[dict[str, Any]]:
    """Diff baseline redline.py against current public redline.py to extract private L0 rules."""
    current_path = repo_root / "src" / "kevh" / "redline.py"
    if not current_path.is_file():
        return []
    current_source = current_path.read_text(encoding="utf-8")
    current_rules = _parse_l0_term_rules_from_source(current_source)
    current_keys = {(r["category"], r["term"]) for r in current_rules}

    for ref in ("pre-private-removal", "public-private-split-base"):
        ref_source = _git_show_file(repo_root, ref, "src/kevh/redline.py")
        if ref_source is None:
            continue
        ref_rules = _parse_l0_term_rules_from_source(ref_source)
        diff = [r for r in ref_rules if (r["category"], r["term"]) not in current_keys]
        if diff:
            return diff

    forbidden_terms = _load_forbidden_terms(repo_root)
    if forbidden_terms:
        matched = [
            r for r in current_rules if any(term in r["term"] for term in forbidden_terms)
        ]
        if matched:
            return matched
    return []


def build_private_overlay_configs(
    repo_root: Path,
    *,
    dest: Path | None = None,
) -> dict[str, bytes]:
    """Extract private roots, nodes, and redline entries into serialized local overlay JSON payloads."""
    roots_path = repo_root / "config" / "roots.json"
    nodes_path = repo_root / "config" / "nodes.json"
    if not roots_path.is_file():
        raise FileNotFoundError(f"Missing config file: {roots_path}")
    if not nodes_path.is_file():
        raise FileNotFoundError(f"Missing config file: {nodes_path}")

    roots_data = json.loads(roots_path.read_text(encoding="utf-8"))
    if not isinstance(roots_data, dict):
        raise ValueError(f"config/roots.json must be a JSON object: {roots_path}")

    forbidden_terms = _load_forbidden_terms(repo_root)
    private_roots: dict[str, str] = {}
    for key, val in roots_data.items():
        if not isinstance(key, str) or not isinstance(val, str):
            raise ValueError(f"Invalid root entry in {roots_path}: {key!r}={val!r}")
        has_forbidden = any(term in key or term in val for term in forbidden_terms)
        if key not in PUBLIC_ROOT_KEYS or has_forbidden:
            private_roots[key] = val

    nodes_raw = json.loads(nodes_path.read_text(encoding="utf-8"))
    if isinstance(nodes_raw, dict) and isinstance(nodes_raw.get("nodes"), list):
        node_list = nodes_raw["nodes"]
    elif isinstance(nodes_raw, list):
        node_list = nodes_raw
    else:
        raise ValueError(f"config/nodes.json must contain a 'nodes' list: {nodes_path}")

    private_nodes: list[dict[str, Any]] = []
    for item in node_list:
        if not isinstance(item, dict):
            raise ValueError(f"Invalid node entry in {nodes_path}: {item!r}")
        node_id = item.get("id", "")
        if isinstance(node_id, str) and node_id.startswith(PRIVATE_NODE_PREFIXES):
            private_nodes.append(dict(item))

    if not private_roots and dest is not None:
        existing_roots = dest / "config" / "roots.local.json"
        if existing_roots.is_file():
            loaded_roots = json.loads(existing_roots.read_text(encoding="utf-8"))
            if isinstance(loaded_roots, dict) and loaded_roots:
                private_roots = {str(k): str(v) for k, v in loaded_roots.items()}

    if not private_nodes and dest is not None:
        existing_nodes = dest / "config" / "nodes.local.json"
        if existing_nodes.is_file():
            loaded_nodes = json.loads(existing_nodes.read_text(encoding="utf-8"))
            if isinstance(loaded_nodes, dict) and isinstance(loaded_nodes.get("nodes"), list) and loaded_nodes["nodes"]:
                private_nodes = [dict(item) for item in loaded_nodes["nodes"] if isinstance(item, dict)]

    roots_payload = (json.dumps(private_roots, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    nodes_payload = (
        json.dumps({"schema_version": 1, "nodes": private_nodes}, ensure_ascii=False, indent=2) + "\n"
    ).encode("utf-8")

    payloads: dict[str, bytes] = {
        "config/roots.local.json": roots_payload,
        "config/nodes.local.json": nodes_payload,
    }

    private_redline_rules = _extract_private_redline_rules(repo_root)
    if private_redline_rules:
        redline_payload = (
            json.dumps(
                {
                    "schema_version": 1,
                    "description": "Local private L0 redline rules migrated from baseline src/kevh/redline.py.",
                    "l0_identifiers": private_redline_rules,
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n"
        ).encode("utf-8")
        payloads["config/redline.local.json"] = redline_payload
    elif dest is not None:
        existing_redline = dest / "config" / "redline.local.json"
        if existing_redline.is_file():
            payloads["config/redline.local.json"] = existing_redline.read_bytes()

    payloads.update(_extract_private_extractors(repo_root, dest=dest))
    return payloads


def _load_existing_copied_entries(dest: Path | None) -> list[dict[str, Any]]:
    """Return previously backed-up 'copied' entries still present in dest."""
    if dest is None or not dest.is_dir():
        return []
    migration_list_path = dest / "MIGRATION_LIST.json"
    if not migration_list_path.is_file():
        return []
    try:
        _, existing = _parse_migration_list(migration_list_path)
    except ValueError:
        return []
    kept: list[dict[str, Any]] = []
    dest_resolved = dest.resolve()
    for item in existing:
        if item.get("kind") != "copied":
            continue
        rel_path = item["rel_path"]
        rel_obj = _validate_rel_path(rel_path)
        backup_file = (dest_resolved / rel_obj).resolve()
        if not backup_file.is_relative_to(dest_resolved) or not backup_file.is_file():
            continue
        sha256, size_bytes = _sha256_file(backup_file)
        kept.append(
            {
                "rel_path": rel_path,
                "size_bytes": size_bytes,
                "sha256": sha256,
                "kind": "copied",
            }
        )
    return kept


def _build_plan_entries(
    repo_root: Path,
    *,
    dest: Path | None = None,
) -> tuple[list[dict[str, Any]], dict[str, bytes]]:
    source_paths = collect_private_source_paths(repo_root)
    entries_by_rel: dict[str, dict[str, Any]] = {}

    for existing_entry in _load_existing_copied_entries(dest):
        entries_by_rel[existing_entry["rel_path"]] = existing_entry

    for rel in source_paths:
        src = repo_root / rel
        if not src.is_file():
            raise FileNotFoundError(f"Tracked migration source missing on disk: {src}")
        sha256, size_bytes = _sha256_file(src)
        entries_by_rel[rel] = {
            "rel_path": rel,
            "size_bytes": size_bytes,
            "sha256": sha256,
            "kind": "copied",
        }

    overlay_payloads = build_private_overlay_configs(repo_root, dest=dest)
    for rel, raw in sorted(overlay_payloads.items()):
        entries_by_rel[rel] = {
            "rel_path": rel,
            "size_bytes": len(raw),
            "sha256": _sha256_bytes(raw),
            "kind": "generated_overlay_config",
        }

    entries = sorted(entries_by_rel.values(), key=lambda item: item["rel_path"])
    return entries, overlay_payloads


def run_plan(repo_root: Path, dest: Path) -> dict[str, Any]:
    """Compute migration plan without modifying the filesystem."""
    entries, _ = _build_plan_entries(repo_root, dest=dest)
    copied = [item for item in entries if item["kind"] == "copied"]
    generated = [item for item in entries if item["kind"] == "generated_overlay_config"]
    return {
        "ok": True,
        "mode": "plan",
        "repo_root": str(repo_root),
        "dest": str(dest),
        "source_count": len(copied),
        "generated_count": len(generated),
        "total_count": len(entries),
        "total_bytes": sum(item["size_bytes"] for item in entries),
        "files": entries,
    }


def run_copy(repo_root: Path, dest: Path) -> dict[str, Any]:
    """Non-destructively copy private files and generated overlay configs into dest."""
    entries, overlay_payloads = _build_plan_entries(repo_root, dest=dest)
    dest.mkdir(parents=True, exist_ok=True)
    dest_resolved = dest.resolve()

    for entry in entries:
        rel_path = entry["rel_path"]
        rel_obj = _validate_rel_path(rel_path)
        target = (dest_resolved / rel_obj).resolve()
        if not target.is_relative_to(dest_resolved):
            raise ValueError(f"Destination escapes dest directory: {target}")
        target.parent.mkdir(parents=True, exist_ok=True)

        if entry["kind"] == "copied":
            src = repo_root / rel_obj
            if src.is_file():
                shutil.copy2(src, target)
            elif not target.is_file():
                raise FileNotFoundError(f"Migration source missing in both repo and dest: {rel_path}")
        else:
            target.write_bytes(overlay_payloads[rel_path])

        actual_sha, actual_size = _sha256_file(target)
        if actual_sha != entry["sha256"] or actual_size != entry["size_bytes"]:
            raise RuntimeError(
                f"Post-copy checksum mismatch for {rel_path}: "
                f"expected {entry['sha256']} ({entry['size_bytes']}B), "
                f"got {actual_sha} ({actual_size}B)"
            )

    manifest_lines = [f"{entry['sha256']}  {entry['rel_path']}" for entry in entries]
    manifest_path = dest_resolved / "MANIFEST.sha256"
    manifest_path.write_text("\n".join(manifest_lines) + "\n", encoding="utf-8")

    copied_count = sum(1 for item in entries if item["kind"] == "copied")
    generated_count = sum(1 for item in entries if item["kind"] == "generated_overlay_config")
    migration_payload = {
        "schema_version": 1,
        "source_count": copied_count,
        "generated_count": generated_count,
        "total_count": len(entries),
        "files": entries,
    }
    migration_list_path = dest_resolved / "MIGRATION_LIST.json"
    migration_list_path.write_text(
        json.dumps(migration_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    return {
        "ok": True,
        "mode": "copy",
        "repo_root": str(repo_root),
        "dest": str(dest_resolved),
        "source_count": copied_count,
        "generated_count": generated_count,
        "total_count": len(entries),
        "total_bytes": sum(item["size_bytes"] for item in entries),
        "manifest_path": str(manifest_path),
        "migration_list_path": str(migration_list_path),
        "files": entries,
    }


def _parse_manifest_sha256(manifest_path: Path) -> dict[str, str]:
    if not manifest_path.is_file():
        raise ValueError(f"Missing MANIFEST.sha256: {manifest_path}")
    raw = manifest_path.read_text(encoding="utf-8")
    if not raw.strip():
        raise ValueError(f"Empty MANIFEST.sha256: {manifest_path}")

    mapping: dict[str, str] = {}
    for line_no, line in enumerate(raw.splitlines(), start=1):
        if not line:
            continue
        match = _MANIFEST_LINE_RE.match(line)
        if not match:
            raise ValueError(f"Malformed MANIFEST.sha256 line {line_no}: {line!r}")
        digest, rel_path = match.group(1), match.group(2)
        _validate_rel_path(rel_path)
        if rel_path in mapping:
            raise ValueError(f"Duplicate entry in MANIFEST.sha256: {rel_path!r}")
        mapping[rel_path] = digest

    if not mapping:
        raise ValueError(f"No entries found in MANIFEST.sha256: {manifest_path}")
    return mapping


def _parse_migration_list(migration_list_path: Path) -> tuple[int, list[dict[str, Any]]]:
    if not migration_list_path.is_file():
        raise ValueError(f"Missing MIGRATION_LIST.json: {migration_list_path}")
    raw = migration_list_path.read_text(encoding="utf-8")
    if not raw.strip():
        raise ValueError(f"Empty MIGRATION_LIST.json: {migration_list_path}")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in MIGRATION_LIST.json: {exc}") from exc

    if not isinstance(data, dict):
        raise ValueError("MIGRATION_LIST.json must be a JSON object.")
    files = data.get("files")
    if not isinstance(files, list) or not files:
        raise ValueError("MIGRATION_LIST.json must contain a non-empty 'files' list.")

    source_count = data.get("source_count")
    if not isinstance(source_count, int) or isinstance(source_count, bool):
        raise ValueError("MIGRATION_LIST.json must contain integer 'source_count'.")

    seen: set[str] = set()
    parsed: list[dict[str, Any]] = []
    copied_seen = 0
    for idx, entry in enumerate(files):
        if not isinstance(entry, dict):
            raise ValueError(f"MIGRATION_LIST.json entry at index {idx} must be an object.")
        rel_path = entry.get("rel_path")
        sha256 = entry.get("sha256")
        size_bytes = entry.get("size_bytes")
        kind = entry.get("kind")
        if not isinstance(rel_path, str):
            raise ValueError(f"MIGRATION_LIST.json entry {idx} missing string 'rel_path'.")
        _validate_rel_path(rel_path)
        if rel_path in seen:
            raise ValueError(f"Duplicate 'rel_path' in MIGRATION_LIST.json: {rel_path!r}")
        if not isinstance(sha256, str) or not _SHA256_RE.match(sha256):
            raise ValueError(f"Invalid sha256 for {rel_path!r} in MIGRATION_LIST.json.")
        if not isinstance(size_bytes, int) or isinstance(size_bytes, bool) or size_bytes < 0:
            raise ValueError(f"Invalid size_bytes for {rel_path!r} in MIGRATION_LIST.json.")
        if kind not in VALID_KINDS:
            raise ValueError(f"Invalid kind {kind!r} for {rel_path!r} in MIGRATION_LIST.json.")
        seen.add(rel_path)
        if kind == "copied":
            copied_seen += 1
        parsed.append(dict(entry))

    if copied_seen != source_count:
        raise ValueError(
            f"MIGRATION_LIST.json source_count mismatch: header={source_count}, actual={copied_seen}"
        )
    return source_count, parsed


def run_verify(repo_root: Path, dest: Path) -> dict[str, Any]:
    """Verify backup integrity in dest against MANIFEST.sha256, MIGRATION_LIST.json, and existing repo sources."""
    errors: list[str] = []
    if not dest.is_dir():
        errors.append(f"Destination directory does not exist: {dest}")
        return {
            "ok": False,
            "mode": "verify",
            "repo_root": str(repo_root),
            "dest": str(dest),
            "verified_count": 0,
            "source_matched_count": 0,
            "source_missing_count": 0,
            "errors": errors,
        }

    dest_resolved = dest.resolve()
    manifest_path = dest_resolved / "MANIFEST.sha256"
    migration_list_path = dest_resolved / "MIGRATION_LIST.json"

    try:
        manifest_map = _parse_manifest_sha256(manifest_path)
        _, migration_entries = _parse_migration_list(migration_list_path)
    except ValueError as exc:
        errors.append(str(exc))
        return {
            "ok": False,
            "mode": "verify",
            "repo_root": str(repo_root),
            "dest": str(dest_resolved),
            "verified_count": 0,
            "source_matched_count": 0,
            "source_missing_count": 0,
            "errors": errors,
        }

    migration_map = {item["rel_path"]: item for item in migration_entries}
    if set(manifest_map.keys()) != set(migration_map.keys()):
        only_manifest = sorted(set(manifest_map.keys()) - set(migration_map.keys()))
        only_list = sorted(set(migration_map.keys()) - set(manifest_map.keys()))
        errors.append(
            f"MANIFEST.sha256 and MIGRATION_LIST.json path mismatch: "
            f"only_in_manifest={only_manifest}, only_in_migration_list={only_list}"
        )

    existing_repo_sources = {
        rel
        for rel in collect_private_source_paths(repo_root)
        if (repo_root / rel).exists()
    }
    missing_from_manifest = sorted(existing_repo_sources - set(manifest_map.keys()))
    if missing_from_manifest:
        errors.append(
            f"Existing repo private source(s) missing from MANIFEST.sha256: {missing_from_manifest}"
        )
    missing_from_migration_list = sorted(existing_repo_sources - set(migration_map.keys()))
    if missing_from_migration_list:
        errors.append(
            f"Existing repo private source(s) missing from MIGRATION_LIST.json: {missing_from_migration_list}"
        )

    verified_count = 0
    source_matched_count = 0
    source_missing_count = 0

    for rel_path, expected_sha in sorted(manifest_map.items()):
        meta = migration_map.get(rel_path)
        if meta is not None and meta["sha256"] != expected_sha:
            errors.append(
                f"Checksum mismatch between MANIFEST.sha256 and MIGRATION_LIST.json for {rel_path}: "
                f"{expected_sha} != {meta['sha256']}"
            )
            continue

        rel_obj = _validate_rel_path(rel_path)
        backup_file = (dest_resolved / rel_obj).resolve()
        if not backup_file.is_relative_to(dest_resolved):
            errors.append(f"Backup path escapes dest directory: {rel_path}")
            continue
        if not backup_file.is_file():
            errors.append(f"Missing backup file in dest: {rel_path}")
            continue

        actual_sha, actual_size = _sha256_file(backup_file)
        if actual_sha != expected_sha:
            errors.append(
                f"Backup sha256 mismatch for {rel_path}: expected {expected_sha}, got {actual_sha}"
            )
            continue
        if meta is not None and actual_size != meta["size_bytes"]:
            errors.append(
                f"Backup size mismatch for {rel_path}: expected {meta['size_bytes']}, got {actual_size}"
            )
            continue

        if meta is not None and rel_path in existing_repo_sources and meta["kind"] != "copied":
            errors.append(
                f"Existing repo private source {rel_path!r} must have kind 'copied' in MIGRATION_LIST.json, "
                f"got {meta['kind']!r}"
            )
            continue

        if meta is not None and meta["kind"] == "copied":
            repo_src = repo_root / rel_obj
            if repo_src.exists():
                if not repo_src.is_file():
                    errors.append(f"Repo source exists but is not a file: {rel_path}")
                    continue
                src_sha, _ = _sha256_file(repo_src)
                if src_sha != expected_sha:
                    errors.append(
                        f"Repo source sha256 differs from backup for {rel_path}: "
                        f"repo={src_sha}, backup={expected_sha}"
                    )
                    continue
                source_matched_count += 1
            else:
                source_missing_count += 1

        verified_count += 1

    return {
        "ok": len(errors) == 0,
        "mode": "verify",
        "repo_root": str(repo_root),
        "dest": str(dest_resolved),
        "verified_count": verified_count,
        "expected_count": len(manifest_map),
        "source_matched_count": source_matched_count,
        "source_missing_count": source_missing_count,
        "errors": errors,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="overlay_migrate.py",
        description="Non-destructively back up private files into .private/ and verify sha256 manifests.",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--plan",
        action="store_true",
        help="List all files to be backed up with sizes and sha256 without writing to disk.",
    )
    mode.add_argument(
        "--copy",
        action="store_true",
        help="Copy private files, generate local overlay configs, and write MANIFEST.sha256.",
    )
    mode.add_argument(
        "--verify",
        action="store_true",
        help="Verify destination backup integrity against MANIFEST.sha256 and MIGRATION_LIST.json.",
    )
    parser.add_argument(
        "--repo-root",
        default=None,
        help="Repository root directory (defaults to script parent's parent).",
    )
    parser.add_argument(
        "--dest",
        default=None,
        help="Destination private overlay directory (defaults to <repo-root>/.private).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON output.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    repo_root = (
        Path(args.repo_root).expanduser().resolve()
        if args.repo_root is not None
        else _REPO_ROOT
    )
    dest = (
        Path(args.dest).expanduser().resolve()
        if args.dest is not None
        else (repo_root / _DEFAULT_DEST_NAME).resolve()
    )

    try:
        if args.plan:
            report = run_plan(repo_root, dest)
        elif args.copy:
            report = run_copy(repo_root, dest)
        else:
            report = run_verify(repo_root, dest)
    except (FileNotFoundError, ValueError, RuntimeError, json.JSONDecodeError, OSError) as exc:
        if args.as_json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    elif args.plan:
        print(
            f"PLAN: {report['source_count']} source file(s), "
            f"{report['generated_count']} generated overlay config(s), "
            f"{report['total_bytes']} bytes -> {report['dest']}"
        )
        for item in report["files"]:
            print(
                f"  [{item['kind']}] {item['sha256']}  {item['size_bytes']:>10}  {item['rel_path']}"
            )
    elif args.copy:
        print(
            f"OK: copied {report['source_count']} source file(s) and wrote "
            f"{report['generated_count']} overlay config(s) to {report['dest']} "
            f"({report['total_bytes']} bytes)."
        )
        print(f"Manifest: {report['manifest_path']}")
        print(f"Migration list: {report['migration_list_path']}")
    else:
        if report["ok"]:
            print(
                f"OK: verified {report['verified_count']}/{report['expected_count']} backup file(s) "
                f"in {report['dest']} "
                f"(repo_matched={report['source_matched_count']}, "
                f"repo_removed={report['source_missing_count']})."
            )
        else:
            for err in report["errors"]:
                print(f"[FAIL] {err}", file=sys.stderr)
            print(
                f"[ERROR] Verification failed with {len(report['errors'])} error(s).",
                file=sys.stderr,
            )

    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
