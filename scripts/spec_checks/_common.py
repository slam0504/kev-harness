"""Shared extraction and validation helpers for specification checkers (Python 3.9+ stdlib)."""

from __future__ import annotations

from dataclasses import dataclass
import importlib
import importlib.util
from pathlib import Path
import re
import sys
from typing import Any, Mapping, Sequence

from kevh import overlay, registry, secrets


PRIVATE_ONLY_SPECS: frozenset[str] = frozenset({"gas-review-pr"})
_SPEC_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")


@dataclass(frozen=True)
class SpecCheckDescriptor:
    """Discovered specification checker metadata."""

    name: str
    module_short: str
    module_path: Path | None
    private_only: bool
    available: bool
    source: str


@dataclass(frozen=True)
class AliasRef:
    """Parsed @alias/rel/path[:start[-end]] reference from a Markdown spec."""

    alias: str
    rel_path: str
    start_line: int | None = None
    end_line: int | None = None
    line_no: int = 0
    raw: str = ""


# Terminate path segments only on whitespace, quotes/backticks, ASCII delimiters,
# and CJK/fullwidth punctuation & brackets; preserve '.', '-', '_', '/', and Unicode/CJK.
_PATH_SEG_CHAR = (
    r"[^\s/`'\"<>()\[\]{},;:!?|\\*"
    r"\u3001\uff0c\u3002\uff1b\uff1a\uff1f\uff01"
    r"\uff08\uff09\u300c\u300d\u300e\u300f\u3010\u3011"
    r"\u300a\u300b\u3008\u3009\u3014\u3015\uff3b\uff3d\uff5b\uff5d"
    r"\uff0f\uff3c\uff5c\uff1c\uff1e\uff02\uff07"
    r"\u2018\u2019\u201c\u201d\u2014\u2013\u2026\u00b7\u2027\uff5e#]"
)

_ALIAS_REF_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])"
    r"@(?P<alias>[A-Za-z0-9][A-Za-z0-9_-]*)"
    rf"/(?P<rel_path>{_PATH_SEG_CHAR}+(?:/{_PATH_SEG_CHAR}+)*/?)"
    r"(?::(?P<start>\d+)(?:-(?P<end>\d+))?|#[Ll](?P<hstart>\d+)(?:-[Ll]?(?P<hend>\d+))?)?"
)

_NODE_ID_RE = re.compile(r"(?<![A-Za-z0-9_-])((?:WF|AH|GAS)-\d{2})(?![A-Za-z0-9_-])")
_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_WIN_USERS_RE = re.compile(r"[A-Za-z]:\\Users\\")


def _line_count(file_path: Path) -> int:
    text = file_path.read_text(encoding="utf-8", errors="replace")
    return len(text.splitlines())


def extract_alias_refs(text: str) -> list[AliasRef]:
    """Extract all @alias/rel/path[:start[-end]] references from text."""
    refs: list[AliasRef] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        for match in _ALIAS_REF_RE.finditer(line):
            alias = match.group("alias")
            rel_path = match.group("rel_path")
            start_str = match.group("start") or match.group("hstart")
            end_str = match.group("end") or match.group("hend")
            if (
                start_str is None
                and rel_path.endswith(".")
                and not rel_path.endswith("..")
                and not rel_path.endswith("/.")
            ):
                rel_path = rel_path.rstrip(".")
            if not rel_path:
                continue
            start_line = int(start_str) if start_str is not None else None
            end_line = int(end_str) if end_str is not None else None
            refs.append(
                AliasRef(
                    alias=alias,
                    rel_path=rel_path,
                    start_line=start_line,
                    end_line=end_line,
                    line_no=line_no,
                    raw=match.group(0),
                )
            )
    return refs


def validate_alias_refs(
    refs: Sequence[AliasRef],
    *,
    repo_root: Path | None = None,
) -> list[str]:
    """Validate that every @alias/rel/path exists and line numbers are in bounds."""
    base_root = repo_root if repo_root is not None else registry.find_repo_root()
    roots = registry.load_roots(repo_root=base_root)
    errors: list[str] = []
    line_count_cache: dict[Path, int] = {}

    for ref in refs:
        if ref.alias not in roots:
            errors.append(
                f"line {ref.line_no}: unknown root alias @{ref.alias} in {ref.raw!r}"
            )
            continue

        rel_parts = [p for p in ref.rel_path.split("/") if p]
        if not rel_parts or any(part == ".." for part in rel_parts):
            errors.append(
                f"line {ref.line_no}: unsafe relative path in {ref.raw!r}"
            )
            continue

        root_dir = registry.resolve_root(ref.alias, repo_root=base_root)
        if not root_dir.exists():
            errors.append(
                f"line {ref.line_no}: resolved root for @{ref.alias} does not exist: {root_dir}"
            )
            continue

        target = (root_dir / ref.rel_path).resolve()
        try:
            target.relative_to(root_dir.resolve())
        except ValueError:
            errors.append(
                f"line {ref.line_no}: path escapes root @{ref.alias}: {ref.raw!r}"
            )
            continue

        if not target.exists():
            errors.append(
                f"line {ref.line_no}: referenced path does not exist: {ref.raw!r}"
            )
            continue

        if ref.start_line is not None:
            if not target.is_file():
                errors.append(
                    f"line {ref.line_no}: line range specified for non-file path: {ref.raw!r}"
                )
                continue
            if target not in line_count_cache:
                line_count_cache[target] = _line_count(target)
            total_lines = line_count_cache[target]
            if ref.start_line < 1 or ref.start_line > total_lines:
                errors.append(
                    f"line {ref.line_no}: start line {ref.start_line} out of bounds "
                    f"(1..{total_lines}) for {ref.raw!r}"
                )
                continue
            if ref.end_line is not None:
                if ref.end_line < ref.start_line or ref.end_line > total_lines:
                    errors.append(
                        f"line {ref.line_no}: line range {ref.start_line}-{ref.end_line} "
                        f"out of bounds (1..{total_lines}) for {ref.raw!r}"
                    )

    return errors


def extract_node_ids(text: str) -> list[str]:
    """Return sorted unique (WF|AH|GAS)-NN node IDs referenced in text."""
    return sorted(set(_NODE_ID_RE.findall(text)))


def load_node_map(nodes_path: Path | None = None) -> dict[str, dict[str, Any]]:
    """Load config/nodes.json keyed by node ID."""
    return {str(node["id"]): node for node in registry.load_nodes(nodes_path)}


def validate_node_ids(
    node_ids: Sequence[str],
    *,
    nodes_path: Path | None = None,
) -> list[str]:
    """Verify that every extracted node ID exists in config/nodes.json."""
    node_map = load_node_map(nodes_path)
    errors: list[str] = []
    for nid in node_ids:
        if nid not in node_map:
            errors.append(f"Unknown node ID {nid!r}: not registered in config/nodes.json")
    return errors


def validate_node_tiers(
    expected_tiers: Mapping[str, str],
    *,
    nodes_path: Path | None = None,
) -> list[str]:
    """Verify expected L0/L1/L2 tiers for a mapping of node IDs."""
    node_map = load_node_map(nodes_path)
    errors: list[str] = []
    for nid, expected_tier in expected_tiers.items():
        node = node_map.get(nid)
        if node is None:
            errors.append(f"Required node ID {nid!r} missing from config/nodes.json")
        elif node.get("tier") != expected_tier:
            errors.append(
                f"Node {nid!r} has tier {node.get('tier')!r} in config/nodes.json, "
                f"expected {expected_tier!r}"
            )
    return errors


def extract_headings(text: str) -> list[tuple[int, str, int]]:
    """Extract (level, title, line_no) for Markdown headings outside fenced code blocks."""
    headings: list[tuple[int, str, int]] = []
    in_fence = False
    fence_char = ""
    fence_len = 0

    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        fence_match = _FENCE_RE.match(raw_line)
        if fence_match:
            marker = fence_match.group(1)
            ch = marker[0]
            mlen = len(marker)
            if not in_fence:
                in_fence = True
                fence_char = ch
                fence_len = mlen
            elif ch == fence_char and mlen >= fence_len:
                in_fence = False
                fence_char = ""
                fence_len = 0
            continue
        if in_fence:
            continue
        h_match = _HEADING_RE.match(raw_line)
        if h_match:
            headings.append((len(h_match.group(1)), h_match.group(2).strip(), line_no))
    return headings


def check_exact_headings(text: str, required_titles: Sequence[str]) -> list[str]:
    """Verify each required Markdown heading title exists verbatim (ignoring # depth)."""
    titles = {title for _lvl, title, _line in extract_headings(text)}
    errors: list[str] = []
    for title in required_titles:
        if title not in titles:
            errors.append(f"Missing required heading: {title!r}")
    return errors


def check_heading_keywords(text: str, required_keywords: Sequence[str]) -> list[str]:
    """Verify at least one Markdown heading contains each required keyword (case-insensitive)."""
    lowered_titles = [title.lower() for _lvl, title, _line in extract_headings(text)]
    errors: list[str] = []
    for kw in required_keywords:
        needle = kw.lower()
        if not any(needle in title for title in lowered_titles):
            errors.append(f"Missing required section heading containing {kw!r}")
    return errors


def check_no_secrets_or_abs_paths(
    text: str,
    *,
    file_path: str = "<spec>",
) -> list[str]:
    """Scan text using kevh.secrets and explicit local-path checks."""
    errors: list[str] = []
    findings = secrets.scan_text(text, file_path=file_path)
    for item in findings:
        errors.append(
            f"Secret/path scan hit {item['rule_id']} at line {item['line']} ({item['redacted']})"
        )

    users_prefix = "/" + "Users/"
    if not findings:
        for line_no, line in enumerate(text.splitlines(), start=1):
            if users_prefix in line or _WIN_USERS_RE.search(line):
                errors.append(
                    f"Local absolute user path detected at line {line_no}"
                )
    return errors


def resolve_alias_file(
    alias: str,
    rel_path: str,
    *,
    repo_root: Path | None = None,
) -> Path | None:
    """Resolve an @alias/rel/path safely and return it if it is an existing file."""
    base_root = repo_root if repo_root is not None else registry.find_repo_root()
    root_dir = registry.resolve_root(alias, repo_root=base_root)
    target = (root_dir / rel_path).resolve()
    target.relative_to(root_dir.resolve())
    if not target.is_file():
        return None
    return target


def source_file_contains(
    alias: str,
    rel_path: str,
    needle: str,
    *,
    repo_root: Path | None = None,
) -> bool:
    """Return True if the resolved external file contains needle."""
    target = resolve_alias_file(alias, rel_path, repo_root=repo_root)
    if target is None:
        return False
    return needle in target.read_text(encoding="utf-8", errors="replace")


def count_file_lines(
    alias: str,
    rel_path: str,
    *,
    repo_root: Path | None = None,
) -> int | None:
    """Return line count for a resolved @alias/rel/path file, or None if missing."""
    target = resolve_alias_file(alias, rel_path, repo_root=repo_root)
    if target is None:
        return None
    return _line_count(target)


def _normalize_spec_name(spec_name: str) -> tuple[str, str]:
    if not isinstance(spec_name, str):
        raise ValueError(f"Invalid --spec name: {spec_name!r}")
    canonical = spec_name.strip().lower().replace("_", "-")
    if not _SPEC_NAME_RE.match(canonical):
        raise ValueError(f"Invalid --spec name: {spec_name!r}")
    module_short = canonical.replace("-", "_")
    if module_short.startswith("_"):
        raise ValueError(f"Invalid --spec name: {spec_name!r}")
    return canonical, module_short


def _ensure_import_paths(base_root: Path) -> None:
    for extra_dir in (str(base_root / "scripts"), str(base_root / "src")):
        if extra_dir not in sys.path:
            sys.path.insert(0, extra_dir)


def discover_spec_checkers(
    repo_root: Path | str | None = None,
) -> list[SpecCheckDescriptor]:
    """Discover public and private-overlay specification checkers."""
    base_root = (
        Path(repo_root).expanduser().resolve()
        if repo_root is not None
        else registry.find_repo_root()
    )
    private_active = overlay.is_private_mode(base_root)
    descriptors: list[SpecCheckDescriptor] = []
    seen_names: set[str] = set()

    public_dir = base_root / "scripts" / "spec_checks"
    if public_dir.is_dir():
        for py_file in sorted(public_dir.glob("*.py")):
            if py_file.name.startswith("_"):
                continue
            spec_name = py_file.stem.strip().lower().replace("_", "-")
            if spec_name in PRIVATE_ONLY_SPECS:
                continue
            seen_names.add(spec_name)
            descriptors.append(
                SpecCheckDescriptor(
                    name=spec_name,
                    module_short=py_file.stem,
                    module_path=py_file.resolve(),
                    private_only=False,
                    available=True,
                    source="public",
                )
            )

    for priv_name in sorted(PRIVATE_ONLY_SPECS):
        module_short = priv_name.replace("-", "_")
        seen_names.add(priv_name)
        if not private_active:
            descriptors.append(
                SpecCheckDescriptor(
                    name=priv_name,
                    module_short=module_short,
                    module_path=None,
                    private_only=True,
                    available=False,
                    source="skipped",
                )
            )
            continue

        ov_path = overlay.overlay_path(
            f"scripts/spec_checks/{module_short}.py",
            repo_root=base_root,
        )
        repo_fallback = public_dir / f"{module_short}.py"
        if ov_path is not None and ov_path.is_file():
            descriptors.append(
                SpecCheckDescriptor(
                    name=priv_name,
                    module_short=module_short,
                    module_path=ov_path.resolve(),
                    private_only=True,
                    available=True,
                    source="overlay",
                )
            )
        elif repo_fallback.is_file():
            descriptors.append(
                SpecCheckDescriptor(
                    name=priv_name,
                    module_short=module_short,
                    module_path=repo_fallback.resolve(),
                    private_only=True,
                    available=True,
                    source="repo-private",
                )
            )
        else:
            descriptors.append(
                SpecCheckDescriptor(
                    name=priv_name,
                    module_short=module_short,
                    module_path=None,
                    private_only=True,
                    available=False,
                    source="skipped",
                )
            )

    if private_active:
        pdir = overlay.private_dir(base_root)
        ov_checks_dir = pdir / "scripts" / "spec_checks" if pdir is not None else None
        if ov_checks_dir is not None and ov_checks_dir.is_dir():
            for py_file in sorted(ov_checks_dir.glob("*.py")):
                if py_file.name.startswith("_"):
                    continue
                spec_name = py_file.stem.strip().lower().replace("_", "-")
                if spec_name in seen_names:
                    continue
                ov_file = overlay.overlay_path(
                    f"scripts/spec_checks/{py_file.name}",
                    repo_root=base_root,
                )
                if ov_file is not None and ov_file.is_file():
                    seen_names.add(spec_name)
                    descriptors.append(
                        SpecCheckDescriptor(
                            name=spec_name,
                            module_short=py_file.stem,
                            module_path=ov_file.resolve(),
                            private_only=True,
                            available=True,
                            source="overlay",
                        )
                    )

    return descriptors


def resolve_spec_checker_path(
    spec_name: str,
    *,
    repo_root: Path | str | None = None,
) -> Path:
    """Resolve the Python module path for spec_name, enforcing public/private boundaries."""
    spec_name, module_short = _normalize_spec_name(spec_name)
    base_root = (
        Path(repo_root).expanduser().resolve()
        if repo_root is not None
        else registry.find_repo_root()
    )
    private_active = overlay.is_private_mode(base_root)
    rel_module = f"scripts/spec_checks/{module_short}.py"
    repo_module = base_root / "scripts" / "spec_checks" / f"{module_short}.py"

    if spec_name in PRIVATE_ONLY_SPECS:
        if not private_active:
            raise LookupError(
                f"Spec checker {spec_name!r} is private-only and requires an active private overlay."
            )
        ov_path = overlay.overlay_path(rel_module, repo_root=base_root)
        if ov_path is not None and ov_path.is_file():
            return ov_path.resolve()
        if repo_module.is_file():
            return repo_module.resolve()
        raise LookupError(
            f"Private spec checker {spec_name!r} not found in overlay or {rel_module}."
        )

    if repo_module.is_file():
        return repo_module.resolve()

    if private_active:
        ov_path = overlay.overlay_path(rel_module, repo_root=base_root)
        if ov_path is not None and ov_path.is_file():
            return ov_path.resolve()

    raise LookupError(
        f"Unknown spec checker {spec_name!r} (expected {rel_module})"
    )


def load_spec_module(
    spec_name: str,
    *,
    repo_root: Path | str | None = None,
) -> Any:
    """Dynamically load a spec checker module via importlib.util."""
    canonical_name, module_short = _normalize_spec_name(spec_name)
    base_root = (
        Path(repo_root).expanduser().resolve()
        if repo_root is not None
        else registry.find_repo_root()
    )
    module_path = resolve_spec_checker_path(canonical_name, repo_root=base_root)
    _ensure_import_paths(base_root)

    full_name = f"spec_checks.{module_short}"
    importlib.import_module("spec_checks")
    spec = importlib.util.spec_from_file_location(full_name, str(module_path))
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not create module spec for {full_name} at {module_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[full_name] = mod
    spec.loader.exec_module(mod)

    if overlay.is_private_mode(base_root):
        default_doc_rel = getattr(mod, "DEFAULT_DOC_REL", None)
        if isinstance(default_doc_rel, (str, Path)):
            rel_obj = Path(default_doc_rel)
            if not rel_obj.is_absolute():
                resolved_doc = overlay.resolve_data_path(rel_obj, repo_root=base_root)
                if resolved_doc.is_file() and not (base_root / rel_obj).is_file():
                    setattr(mod, "DEFAULT_DOC_REL", resolved_doc)

        orig_verify_wiring_gate = getattr(mod, "verify_wiring_gate", None)
        if callable(orig_verify_wiring_gate):
            def _wrapped_verify_wiring_gate(*args: Any, **kwargs: Any) -> Any:
                if not args and kwargs.get("benchmark_path") is None:
                    eff_root = kwargs.get("repo_root") or base_root
                    resolved_bench = overlay.resolve_data_path(
                        "reports/phase1-lora-benchmark.json",
                        repo_root=eff_root,
                    )
                    if resolved_bench.is_file():
                        kwargs["benchmark_path"] = resolved_bench
                return orig_verify_wiring_gate(*args, **kwargs)

            setattr(mod, "verify_wiring_gate", _wrapped_verify_wiring_gate)

    return mod


def load_spec_checker(
    spec_name: str,
    *,
    repo_root: Path | str | None = None,
) -> Any:
    """Load and return the callable check() entrypoint for spec_name."""
    _spec_name, module_short = _normalize_spec_name(spec_name)
    mod = load_spec_module(spec_name, repo_root=repo_root)
    check_fn = getattr(mod, "check", None)
    if not callable(check_fn):
        raise LookupError(f"Spec checker module 'spec_checks.{module_short}' lacks callable check()")
    return check_fn
