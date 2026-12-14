"""Pre-serialization metadata sanitization and runtime guards for read-only vendor/kev training.

Invoked as `python -m kevh.lora.train_wrapper -- <kev.train args>` so that vendor
`training_config.json`, `training_metrics.json`, and `head.pt` metadata are sanitized
and verified to have 0 secret/path findings BEFORE the first byte is written to disk.
"""

from __future__ import annotations

import copy
import dataclasses
import importlib
import inspect
import json
import os
from pathlib import Path
import re
import sys
from typing import Any, Callable, Mapping, Sequence

from kevh import registry, secrets
from kevh.lora.adapter import resolve_allowed_scratch_root

_WINDOWS_ABS_PATH_RE = re.compile(r"^[A-Za-z]:[\\/]")
_HF_CACHE_SNAPSHOT_RE = re.compile(
    r"(?:^|/)models--(?P<repo>[A-Za-z0-9._-]+(?:--[A-Za-z0-9._-]+)+)/snapshots/(?P<rev>[A-Za-z0-9._-]+)(?:/|$)"
)
_HF_HUB_ID_RE = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+(?:@[A-Za-z0-9._-]+)?$")

_TRAINING_CONFIG_PATH_KEYS: frozenset[str] = frozenset(
    {
        "data",
        "out",
        "init_from",
        "suite",
        "anchor",
        "snapshot_dir",
        "resume_dir",
    }
)
_INIT_SOURCE_PATH_KEYS: frozenset[str] = frozenset({"init_from", "ref", "resolved"})


def _has_sec004_finding(text: str) -> bool:
    return any(
        finding.get("rule_id") == "SEC004"
        for finding in secrets.scan_text(text, patterns=secrets.load_patterns(), file_path="<path>")
    )


def _resolve_repo_root(repo_root: Path | str | None = None) -> Path | None:
    if repo_root is not None:
        return Path(repo_root).expanduser().resolve()
    env_root = os.environ.get("KEVH_REPO_ROOT")
    if env_root:
        return Path(env_root).expanduser().resolve()
    try:
        return registry.find_repo_root().resolve()
    except FileNotFoundError:
        candidate = Path(__file__).resolve().parents[3]
        if (candidate / "config" / "secret_patterns.txt").is_file():
            return candidate
        return None


def _resolve_scratch_root_arg(
    allowed_scratch_root: Path | str | None = None,
) -> Path | str | None:
    if allowed_scratch_root is not None:
        return allowed_scratch_root
    env_scratch = os.environ.get("KEVH_ALLOWED_SCRATCH_ROOT")
    if env_scratch:
        return env_scratch
    return None


def to_safe_relative_path(
    path: Path | str,
    *,
    repo_root: Path | str | None = None,
    allowed_scratch_root: Path | str | None = None,
) -> str:
    """Convert a path into a repo-relative or `.scratch/`-relative POSIX string with no local home prefix."""
    target = Path(path).expanduser().resolve()
    resolved_repo = _resolve_repo_root(repo_root)

    rel_str: str | None = None
    if resolved_repo is not None:
        try:
            rel_str = target.relative_to(resolved_repo).as_posix()
        except ValueError:
            rel_str = None

    if rel_str is None:
        try:
            scratch_root = resolve_allowed_scratch_root(
                _resolve_scratch_root_arg(allowed_scratch_root)
            ).resolve()
            rel_from_scratch = target.relative_to(scratch_root)
            rel_str = (Path(".scratch") / rel_from_scratch).as_posix()
        except (FileNotFoundError, ValueError):
            rel_str = None

    if rel_str is None:
        sec_hint = " (SEC004)" if _has_sec004_finding(str(target)) else ""
        raise ValueError(
            f"Refusing to serialize path outside repo/scratch root{sec_hint}: {target.name!r}"
        )
    if Path(rel_str).is_absolute() or rel_str.startswith("..") or secrets.scan_text(
        rel_str,
        patterns=secrets.load_patterns(),
        file_path="<path>",
    ):
        raise ValueError(f"Refusing to serialize unsafe local path: {rel_str!r}")
    return rel_str


def _is_tensor_like(obj: Any) -> bool:
    if isinstance(
        obj,
        (str, bytes, bytearray, int, float, bool, type(None), Path, Mapping, list, tuple, set),
    ):
        return False
    return hasattr(obj, "shape") and hasattr(obj, "dtype") and (
        callable(getattr(obj, "numel", None)) or hasattr(obj, "size")
    )


def _canonicalize_hf_cache_path(raw: str, *, hub_id_hint: str | None = None) -> str | None:
    norm = raw.replace("\\", "/")
    match = _HF_CACHE_SNAPSHOT_RE.search(norm)
    if match:
        repo_id = match.group("repo").replace("--", "/")
        rev = match.group("rev")
        return f"hf-cache:{repo_id}@{rev}"
    if hub_id_hint and _HF_HUB_ID_RE.fullmatch(hub_id_hint.strip()):
        return f"hf-cache:{hub_id_hint.strip()}"
    leaf = Path(norm).name or "snapshot"
    return f"hf-cache:{leaf}"


def _looks_like_local_path(raw: str) -> bool:
    return (
        Path(raw).is_absolute()
        or bool(_WINDOWS_ABS_PATH_RE.match(raw))
        or raw.startswith("~")
        or raw.startswith("..")
        or raw.startswith("./")
        or _has_sec004_finding(raw)
    )


def _sanitize_path_value(
    value: Any,
    *,
    repo_root: Path | str | None = None,
    allowed_scratch_root: Path | str | None = None,
    base_cwd: Path | str | None = None,
    allow_external_cache_placeholder: bool = False,
    hub_id_hint: str | None = None,
) -> Any:
    if isinstance(value, Path):
        value = str(value)
    if not isinstance(value, str) or not value.strip():
        return value
    raw = value.strip()
    is_abs = Path(raw).is_absolute() or bool(_WINDOWS_ABS_PATH_RE.match(raw)) or raw.startswith("~")
    if is_abs:
        try:
            return to_safe_relative_path(
                raw,
                repo_root=repo_root,
                allowed_scratch_root=allowed_scratch_root,
            )
        except ValueError:
            if allow_external_cache_placeholder:
                canonical = _canonicalize_hf_cache_path(raw, hub_id_hint=hub_id_hint)
                if canonical and not secrets.scan_text(
                    canonical,
                    patterns=secrets.load_patterns(),
                    file_path="<init_source>",
                ):
                    return canonical
            raise
    if raw.startswith("..") or raw.startswith("./"):
        anchor = Path(base_cwd).expanduser().resolve() if base_cwd is not None else Path.cwd().resolve()
        resolved = (anchor / raw).resolve()
        try:
            return to_safe_relative_path(
                resolved,
                repo_root=repo_root,
                allowed_scratch_root=allowed_scratch_root,
            )
        except ValueError:
            if allow_external_cache_placeholder:
                canonical = _canonicalize_hf_cache_path(str(resolved), hub_id_hint=hub_id_hint)
                if canonical and not secrets.scan_text(
                    canonical,
                    patterns=secrets.load_patterns(),
                    file_path="<init_source>",
                ):
                    return canonical
            raise
    return value


def _to_scannable_projection(obj: Any) -> Any:
    if _is_tensor_like(obj):
        return "<tensor>"
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, (bytes, bytearray)):
        return bytes(obj).decode("latin-1")
    if isinstance(obj, Mapping):
        return {str(k): _to_scannable_projection(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [_to_scannable_projection(v) for v in obj]
    if isinstance(obj, (str, int, float, bool)) or obj is None:
        return obj
    return str(obj)


def assert_payload_clean_before_write(
    payload: Any,
    *,
    display_path: str = "<payload>",
) -> str:
    """Serialize non-tensor payload projection to JSON and assert 0 findings via kevh.secrets.scan_text()."""
    projection = _to_scannable_projection(payload)
    serialized = json.dumps(projection, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    patterns = secrets.load_patterns()
    findings = secrets.scan_text(serialized, patterns=patterns, file_path=display_path)
    if findings:
        summary = ", ".join(
            f"{item['rule_id']}@L{item['line']}({item['redacted']})"
            for item in findings[:5]
        )
        raise ValueError(
            f"Refusing to serialize {display_path}: secret/path scan detected "
            f"{len(findings)} finding(s): {summary}"
        )
    return serialized


def sanitize_init_source_metadata(
    meta_dict: Mapping[str, Any] | None,
    *,
    repo_root: Path | str | None = None,
    allowed_scratch_root: Path | str | None = None,
    base_cwd: Path | str | None = None,
) -> dict[str, Any] | None:
    """Sanitize `init_source` (or a container dict holding `init_source`) before serialization.

    Converts local HF cache snapshot paths to canonical `hf-cache:<repo>@<rev>` identifiers
    and local repo/`.scratch` checkpoint directories to safe relative paths, then enforces
    0 findings via `kevh.secrets.scan_text()`.
    """
    if meta_dict is None:
        return None
    if not isinstance(meta_dict, Mapping):
        raise TypeError(f"Expected mapping for init_source metadata, got {type(meta_dict).__name__}")

    sanitized: dict[str, Any] = dict(meta_dict)

    if isinstance(sanitized.get("init_source"), Mapping):
        sanitized["init_source"] = sanitize_init_source_metadata(
            sanitized["init_source"],
            repo_root=repo_root,
            allowed_scratch_root=allowed_scratch_root,
            base_cwd=base_cwd,
        )

    hub_hint: str | None = None
    for hint_key in ("init_from", "ref"):
        raw_hint = sanitized.get(hint_key)
        if isinstance(raw_hint, str) and _HF_HUB_ID_RE.fullmatch(raw_hint.strip()):
            hub_hint = raw_hint.strip()
            break

    for key in ("init_from", "ref"):
        if key in sanitized:
            sanitized[key] = _sanitize_path_value(
                sanitized[key],
                repo_root=repo_root,
                allowed_scratch_root=allowed_scratch_root,
                base_cwd=base_cwd,
                allow_external_cache_placeholder=False,
            )

    if "resolved" in sanitized:
        sanitized["resolved"] = _sanitize_path_value(
            sanitized["resolved"],
            repo_root=repo_root,
            allowed_scratch_root=allowed_scratch_root,
            base_cwd=base_cwd,
            allow_external_cache_placeholder=True,
            hub_id_hint=hub_hint,
        )

    for key, val in list(sanitized.items()):
        if key in _INIT_SOURCE_PATH_KEYS or key == "init_source":
            continue
        if isinstance(val, (str, Path)) and _looks_like_local_path(str(val)):
            sanitized[key] = _sanitize_path_value(
                val,
                repo_root=repo_root,
                allowed_scratch_root=allowed_scratch_root,
                base_cwd=base_cwd,
                allow_external_cache_placeholder=False,
            )

    assert_payload_clean_before_write(sanitized, display_path="<init_source>")
    return sanitized


def _sanitize_args_mapping(
    args_map: Mapping[str, Any],
    *,
    repo_root: Path | str | None = None,
    allowed_scratch_root: Path | str | None = None,
    base_cwd: Path | str | None = None,
) -> dict[str, Any]:
    sanitized_args: dict[str, Any] = dict(args_map)
    for key, val in list(sanitized_args.items()):
        if key in _TRAINING_CONFIG_PATH_KEYS:
            sanitized_args[key] = _sanitize_path_value(
                val,
                repo_root=repo_root,
                allowed_scratch_root=allowed_scratch_root,
                base_cwd=base_cwd,
            )
        elif isinstance(val, (str, Path)) and _looks_like_local_path(str(val)):
            sanitized_args[key] = _sanitize_path_value(
                val,
                repo_root=repo_root,
                allowed_scratch_root=allowed_scratch_root,
                base_cwd=base_cwd,
            )
    return sanitized_args


def sanitize_training_config_payload(
    payload: Mapping[str, Any],
    *,
    repo_root: Path | str | None = None,
    allowed_scratch_root: Path | str | None = None,
    base_cwd: Path | str | None = None,
    display_path: str = "training_config.json",
) -> dict[str, Any]:
    """Sanitize a training_config (or meta.extra) payload before disk serialization and scan via secrets.scan_text()."""
    if not isinstance(payload, Mapping):
        raise TypeError(f"Expected mapping payload, got {type(payload).__name__}")

    sanitized: dict[str, Any] = dict(payload)

    for key, val in list(sanitized.items()):
        if key in ("args", "init_source") or _is_tensor_like(val):
            continue
        if key in _TRAINING_CONFIG_PATH_KEYS:
            sanitized[key] = _sanitize_path_value(
                val,
                repo_root=repo_root,
                allowed_scratch_root=allowed_scratch_root,
                base_cwd=base_cwd,
            )
        elif isinstance(val, (str, Path)) and _looks_like_local_path(str(val)):
            sanitized[key] = _sanitize_path_value(
                val,
                repo_root=repo_root,
                allowed_scratch_root=allowed_scratch_root,
                base_cwd=base_cwd,
            )

    raw_args = sanitized.get("args")
    if isinstance(raw_args, Mapping):
        sanitized["args"] = _sanitize_args_mapping(
            raw_args,
            repo_root=repo_root,
            allowed_scratch_root=allowed_scratch_root,
            base_cwd=base_cwd,
        )

    raw_init_source = sanitized.get("init_source")
    if isinstance(raw_init_source, Mapping):
        sanitized["init_source"] = sanitize_init_source_metadata(
            raw_init_source,
            repo_root=repo_root,
            allowed_scratch_root=allowed_scratch_root,
            base_cwd=base_cwd,
        )

    assert_payload_clean_before_write(sanitized, display_path=display_path)
    return sanitized


def sanitize_head_meta_for_save(
    meta: Any,
    *,
    repo_root: Path | str | None = None,
    allowed_scratch_root: Path | str | None = None,
    base_cwd: Path | str | None = None,
) -> Any:
    """Sanitize `Meta` (or dict payload) before `write_meta` serializes `head.pt`, preserving head tensors."""
    if isinstance(meta, Mapping):
        sanitized_dict = sanitize_training_config_payload(
            meta,
            repo_root=repo_root,
            allowed_scratch_root=allowed_scratch_root,
            base_cwd=base_cwd,
            display_path="head.pt",
        )
        assert_payload_clean_before_write(sanitized_dict, display_path="head.pt")
        return sanitized_dict

    if hasattr(meta, "extra") and isinstance(getattr(meta, "extra"), Mapping):
        sanitized_extra = sanitize_training_config_payload(
            getattr(meta, "extra"),
            repo_root=repo_root,
            allowed_scratch_root=allowed_scratch_root,
            base_cwd=base_cwd,
            display_path="head.pt",
        )
        if dataclasses.is_dataclass(meta) and not isinstance(meta, type):
            sanitized_meta = dataclasses.replace(meta, extra=sanitized_extra)
        else:
            sanitized_meta = copy.copy(meta)
            setattr(sanitized_meta, "extra", sanitized_extra)

        to_dict_fn = getattr(sanitized_meta, "to_dict", None)
        if callable(to_dict_fn):
            full_payload = to_dict_fn()
            assert_payload_clean_before_write(full_payload, display_path="head.pt")
        else:
            assert_payload_clean_before_write(vars(sanitized_meta), display_path="head.pt")
        return sanitized_meta

    assert_payload_clean_before_write(meta, display_path="head.pt")
    return meta


def install_vendor_serialization_guards(
    kev_train_mod: Any,
    kev_checkpoint_mod: Any,
    *,
    repo_root: Path | str | None = None,
    allowed_scratch_root: Path | str | None = None,
    base_cwd: Path | str | None = None,
    kev_suite_mod: Any | None = None,
    peft_mod: Any | None = None,
) -> Callable[[], None]:
    """Patch vendor serialization entry points in-memory so first disk write is always 0 SEC004/SEC003.

    Wraps:
    - `kev_train_mod.write_json` (and `kev_suite_mod.write_json` if provided)
    - `kev_checkpoint_mod.Checkpoint.warm_start` (and `kev_train_mod.Checkpoint.warm_start` if distinct)
    - `kev_checkpoint_mod.write_meta` and `kev_train_mod.write_meta`
    - `Checkpoint.save` if defined on the checkpoint class
    - `PeftModel.create_or_update_model_card` (via `peft_mod` or importable `peft`) as a no-op so
      PEFT `save_pretrained()` does not write a template `README.md` with external URLs

    Returns a zero-argument `restore()` callback that undoes all patches cleanly.
    """
    resolved_repo = _resolve_repo_root(repo_root)
    resolved_scratch = _resolve_scratch_root_arg(allowed_scratch_root)
    resolved_cwd = Path(base_cwd).expanduser().resolve() if base_cwd is not None else Path.cwd().resolve()

    restorers: list[Callable[[], None]] = []

    def _patch_attr(target: Any, attr: str, replacement: Any) -> None:
        if target is None or not hasattr(target, attr):
            return
        original = getattr(target, attr)
        setattr(target, attr, replacement)
        restorers.append(lambda t=target, a=attr, orig=original: setattr(t, a, orig))

    # 1. Guard write_json on kev.train (and kev.suite if supplied)
    seen_write_json_targets: list[tuple[Any, Callable[..., Any]]] = []
    for mod in (kev_train_mod, kev_suite_mod):
        if mod is not None and callable(getattr(mod, "write_json", None)):
            orig_wj = getattr(mod, "write_json")
            seen_write_json_targets.append((mod, orig_wj))

    for mod, orig_wj in seen_write_json_targets:
        def _make_guarded_write_json(orig_fn: Callable[..., Any]) -> Callable[..., Any]:
            def _guarded_write_json(path: Any, obj: Any, *args: Any, **kwargs: Any) -> Any:
                display = Path(str(path)).name or "training_config.json"
                if isinstance(obj, Mapping):
                    clean_obj = sanitize_training_config_payload(
                        obj,
                        repo_root=resolved_repo,
                        allowed_scratch_root=resolved_scratch,
                        base_cwd=resolved_cwd,
                        display_path=display,
                    )
                else:
                    assert_payload_clean_before_write(obj, display_path=display)
                    clean_obj = obj
                return orig_fn(path, clean_obj, *args, **kwargs)

            return _guarded_write_json

        _patch_attr(mod, "write_json", _make_guarded_write_json(orig_wj))

    # 2. Guard Checkpoint.warm_start (and Checkpoint.save if present)
    ckpt_classes: list[Any] = []
    for mod in (kev_checkpoint_mod, kev_train_mod):
        cls = getattr(mod, "Checkpoint", None)
        if cls is not None and cls not in ckpt_classes:
            ckpt_classes.append(cls)

    for ckpt_cls in ckpt_classes:
        orig_warm_start = getattr(ckpt_cls, "warm_start", None)
        if callable(orig_warm_start):
            def _make_guarded_warm_start(orig_fn: Callable[..., Any]) -> Callable[..., Any]:
                def _guarded_warm_start(self: Any, *args: Any, **kwargs: Any) -> Any:
                    prov = orig_fn(self, *args, **kwargs)
                    if isinstance(prov, Mapping):
                        return sanitize_init_source_metadata(
                            prov,
                            repo_root=resolved_repo,
                            allowed_scratch_root=resolved_scratch,
                            base_cwd=resolved_cwd,
                        )
                    return prov

                return _guarded_warm_start

            _patch_attr(ckpt_cls, "warm_start", _make_guarded_warm_start(orig_warm_start))

        orig_save = getattr(ckpt_cls, "save", None)
        if callable(orig_save):
            def _make_guarded_save(orig_fn: Callable[..., Any]) -> Callable[..., Any]:
                def _guarded_save(self: Any, *args: Any, **kwargs: Any) -> Any:
                    if hasattr(self, "meta") and getattr(self, "meta") is not None:
                        self.meta = sanitize_head_meta_for_save(
                            self.meta,
                            repo_root=resolved_repo,
                            allowed_scratch_root=resolved_scratch,
                            base_cwd=resolved_cwd,
                        )
                    new_args = list(args)
                    if new_args and (
                        isinstance(new_args[0], Mapping)
                        or hasattr(new_args[0], "extra")
                    ):
                        new_args[0] = sanitize_head_meta_for_save(
                            new_args[0],
                            repo_root=resolved_repo,
                            allowed_scratch_root=resolved_scratch,
                            base_cwd=resolved_cwd,
                        )
                    if "meta" in kwargs and kwargs["meta"] is not None:
                        kwargs = dict(kwargs)
                        kwargs["meta"] = sanitize_head_meta_for_save(
                            kwargs["meta"],
                            repo_root=resolved_repo,
                            allowed_scratch_root=resolved_scratch,
                            base_cwd=resolved_cwd,
                        )
                    return orig_fn(self, *new_args, **kwargs)

                return _guarded_save

            _patch_attr(ckpt_cls, "save", _make_guarded_save(orig_save))

    # 3. Guard write_meta on both kev.checkpoint and kev.train (train.py imports write_meta directly)
    for mod in (kev_checkpoint_mod, kev_train_mod):
        orig_wm = getattr(mod, "write_meta", None)
        if callable(orig_wm):
            def _make_guarded_write_meta(orig_fn: Callable[..., Any]) -> Callable[..., Any]:
                def _guarded_write_meta(run: Any, meta: Any, *args: Any, **kwargs: Any) -> Any:
                    clean_meta = sanitize_head_meta_for_save(
                        meta,
                        repo_root=resolved_repo,
                        allowed_scratch_root=resolved_scratch,
                        base_cwd=resolved_cwd,
                    )
                    return orig_fn(run, clean_meta, *args, **kwargs)

                return _guarded_write_meta

            _patch_attr(mod, "write_meta", _make_guarded_write_meta(orig_wm))

    # 4. Disable PEFT create_or_update_model_card so save_pretrained() does not emit template README.md
    peft_mods: list[Any] = []
    if peft_mod is not None:
        peft_mods.append(peft_mod)
        nested_peft_model = getattr(peft_mod, "peft_model", None)
        if nested_peft_model is not None and nested_peft_model is not peft_mod:
            peft_mods.append(nested_peft_model)
    else:
        for mod_name in ("peft", "peft.peft_model"):
            try:
                mod = importlib.import_module(mod_name)
            except ImportError:
                continue
            if mod not in peft_mods:
                peft_mods.append(mod)

    peft_model_classes: list[Any] = []
    for mod in peft_mods:
        peft_cls = getattr(mod, "PeftModel", None)
        if peft_cls is not None and peft_cls not in peft_model_classes:
            peft_model_classes.append(peft_cls)

    def _noop_create_or_update_model_card(*_args: Any, **_kwargs: Any) -> None:
        return None

    for peft_cls in peft_model_classes:
        if callable(getattr(peft_cls, "create_or_update_model_card", None)):
            _patch_attr(peft_cls, "create_or_update_model_card", _noop_create_or_update_model_card)

    def _restore() -> None:
        while restorers:
            restorers.pop()()

    return _restore


def wrap_kev_train_command(cmd: Sequence[str]) -> list[str]:
    """Ensure a kev.train CLI command always invokes `kevh.lora.train_wrapper -- <args>`."""
    items = [str(part) for part in cmd]
    for idx in range(len(items) - 1):
        if items[idx] == "-m" and items[idx + 1] == "kevh.lora.train_wrapper":
            return items
        if items[idx] == "-m" and items[idx + 1] == "kev.train":
            return [*items[: idx + 1], "kevh.lora.train_wrapper", "--", *items[idx + 2 :]]
    raise ValueError(
        "Refusing to run training command without kevh.lora.train_wrapper pre-serialization guard."
    )


def build_wrapper_subprocess_env(
    env: Mapping[str, str],
    *,
    repo_root: Path | str | None = None,
    kev_dir: Path | str | None = None,
    allowed_scratch_root: Path | str | None = None,
) -> dict[str, str]:
    """Attach `src` (and optional `kev_dir`) to PYTHONPATH and pass guard roots via env."""
    child_env = dict(env)
    resolved_repo = _resolve_repo_root(repo_root)
    extra_paths: list[str] = []
    if resolved_repo is not None:
        src_dir = (resolved_repo / "src").resolve()
        if src_dir.is_dir():
            extra_paths.append(str(src_dir))
        child_env["KEVH_REPO_ROOT"] = str(resolved_repo)
    if kev_dir is not None:
        kev_path = Path(kev_dir).expanduser().resolve()
        extra_paths.append(str(kev_path))
    if allowed_scratch_root is not None:
        child_env["KEVH_ALLOWED_SCRATCH_ROOT"] = str(
            Path(allowed_scratch_root).expanduser().resolve()
        )

    existing = [p for p in child_env.get("PYTHONPATH", "").split(os.pathsep) if p]
    merged: list[str] = []
    for entry in (*extra_paths, *existing):
        if entry not in merged:
            merged.append(entry)
    if merged:
        child_env["PYTHONPATH"] = os.pathsep.join(merged)
    return child_env


def _extract_kev_args(argv: Sequence[str]) -> list[str]:
    args = list(argv)
    if args and args[0] == "--":
        return args[1:]
    return args


def main(
    argv: Sequence[str] | None = None,
    *,
    repo_root: Path | str | None = None,
    allowed_scratch_root: Path | str | None = None,
    base_cwd: Path | str | None = None,
) -> int:
    """Install pre-serialization guards on vendor `kev` and execute `kev.train.main()`."""
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    kev_args = _extract_kev_args(raw_argv)

    kev_checkpoint = importlib.import_module("kev.checkpoint")
    kev_train = importlib.import_module("kev.train")
    try:
        kev_suite: Any | None = importlib.import_module("kev.suite")
    except ImportError:
        kev_suite = None
    try:
        peft_mod: Any | None = importlib.import_module("peft")
    except ImportError:
        peft_mod = None

    restore = install_vendor_serialization_guards(
        kev_train,
        kev_checkpoint,
        repo_root=repo_root,
        allowed_scratch_root=allowed_scratch_root,
        base_cwd=base_cwd,
        kev_suite_mod=kev_suite,
        peft_mod=peft_mod,
    )
    prev_argv = sys.argv
    try:
        sys.argv = ["kev.train", *kev_args]
        sig = inspect.signature(kev_train.main)
        if len(sig.parameters) >= 1:
            rc = kev_train.main(kev_args)
        else:
            rc = kev_train.main()
    finally:
        sys.argv = prev_argv
        restore()

    return int(rc) if isinstance(rc, int) else 0


if __name__ == "__main__":
    raise SystemExit(main())
