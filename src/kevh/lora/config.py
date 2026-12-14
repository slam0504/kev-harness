"""Training configuration, pinned hyperparameters, offline env, and zero-drop/threshold guards."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
from typing import Any, Callable, Mapping, Sequence

from kevh import registry
from kevh.lora.adapter import assert_not_golden_path

PINNED_INIT_FROM = "jaredpalmer/kev-4b@6cfce5c2fa4b4bd64026336ab649c5ca78857d52"
PINNED_BASE_MODEL = "Qwen/Qwen3.5-4B-Base"
PINNED_BASE_REVISION = "1001bb4d826a52d1f399e183466143f4da7b741b"
PINNED_LORA_RANK = 16
DEFAULT_MAX_STATE = 8192
MIN_KEV_MAX_STATE = 384
MAX_KEV_MAX_STATE = 65536
BASE_MAX_BRANCH = 1024
BASE_MAX_PACKED = 2048

REQUIRED_CHECKPOINT_ARTIFACTS: tuple[str, ...] = (
    "adapter_config.json",
    "adapter_model.safetensors",
    "head.pt",
    "training_metrics.json",
)

EXPECTED_THRESHOLDS: dict[str, Any] = {
    "ece_max": 0.05,
    "abstain_rate_max": 0.35,
    "abstain_threshold_range": [0.75, 0.85],
}

OFFLINE_ENV_VARS: dict[str, str] = {
    "HF_HUB_OFFLINE": "1",
    "TRANSFORMERS_OFFLINE": "1",
}

_DROPPED_LOG_RE = re.compile(r"\bdropped\s+(\d+)\s+of\s+(\d+)\s+records\b", re.IGNORECASE)
_DROPPED_POS_RE = re.compile(r"\bdropped\s+([1-9]\d*)\b", re.IGNORECASE)


class ThresholdViolation(ValueError):
    """Raised when config/thresholds.json deviates from locked acceptance thresholds."""


class ContextDropError(ValueError):
    """Raised when any record exceeds max_state/branch/packed or logs report dropped records."""


class CheckpointArtifactError(ValueError):
    """Raised when required LoRA checkpoint artifacts or training metrics are missing or empty."""


def verify_thresholds_unchanged(thresholds_path: Path | str | None = None) -> dict[str, Any]:
    """Verify config/thresholds.json has not been relaxed from locked Phase 1/2 bounds."""
    actual = registry.load_thresholds(thresholds_path)
    for key, expected_val in EXPECTED_THRESHOLDS.items():
        if key not in actual:
            raise ThresholdViolation(f"thresholds.json missing required key {key!r}")
        if actual[key] != expected_val:
            raise ThresholdViolation(
                f"thresholds.json relaxation detected for {key!r}: "
                f"expected {expected_val!r}, got {actual[key]!r}"
            )
    return actual


@dataclass(frozen=True)
class LoraTrainConfig:
    """Validated configuration for offline kev-4b rank-16 LoRA fine-tuning."""

    data_path: Path | str
    out_dir: Path | str
    init_from: str = PINNED_INIT_FROM
    base: str = PINNED_BASE_MODEL
    base_revision: str = PINNED_BASE_REVISION
    lora: int = PINNED_LORA_RANK
    dtype: str = "fp32"
    weights_dtype: str = "fp32"
    device: str = "auto"
    max_state: int = DEFAULT_MAX_STATE
    epochs: int = 3
    lr: float = 2e-5
    head_lr: float = 0.0
    accum: int = 8
    batch: int = 1
    max_steps: int = 0
    seed: int = 42
    warm_start_checkpoint: Path | str | None = None

    def validate(self) -> None:
        assert_not_golden_path(self.data_path)
        if self.warm_start_checkpoint is not None:
            assert_not_golden_path(self.warm_start_checkpoint)
        if self.init_from != PINNED_INIT_FROM:
            raise ValueError(f"init_from must be pinned to {PINNED_INIT_FROM!r}, got {self.init_from!r}")
        if self.base != PINNED_BASE_MODEL:
            raise ValueError(f"base must be pinned to {PINNED_BASE_MODEL!r}, got {self.base!r}")
        if self.base_revision != PINNED_BASE_REVISION:
            raise ValueError(
                f"base_revision must be pinned to {PINNED_BASE_REVISION!r}, got {self.base_revision!r}"
            )
        if self.lora != PINNED_LORA_RANK:
            raise ValueError(f"lora rank must be pinned to {PINNED_LORA_RANK}, got {self.lora!r}")
        if self.device not in {"auto", "mps", "cpu", "cuda"}:
            raise ValueError(f"Unsupported device {self.device!r}")
        if self.dtype not in {"fp32", "bf16"} or self.weights_dtype not in {"fp32", "bf16"}:
            raise ValueError(f"Unsupported dtype={self.dtype!r} / weights_dtype={self.weights_dtype!r}")
        if self.device != "cuda" and (self.dtype == "bf16" or self.weights_dtype == "bf16"):
            raise ValueError(
                f"bf16 is strictly forbidden on non-CUDA device {self.device!r}; must use fp32."
            )
        if not MIN_KEV_MAX_STATE <= self.max_state <= MAX_KEV_MAX_STATE:
            raise ValueError(
                f"max_state must be in [{MIN_KEV_MAX_STATE}, {MAX_KEV_MAX_STATE}], got {self.max_state}"
            )
        if self.epochs < 1 or self.accum < 1 or self.batch < 1 or self.max_steps < 0:
            raise ValueError("epochs, accum, batch must be >= 1 and max_steps >= 0")
        if self.lr <= 0.0 or self.head_lr < 0.0:
            raise ValueError("lr must be > 0 and head_lr >= 0")

    def to_dict(self) -> dict[str, Any]:
        return {
            "data_path": str(self.data_path),
            "out_dir": str(self.out_dir),
            "init_from": self.init_from,
            "warm_start_checkpoint": (
                str(self.warm_start_checkpoint) if self.warm_start_checkpoint is not None else None
            ),
            "base": self.base,
            "base_revision": self.base_revision,
            "lora": self.lora,
            "dtype": self.dtype,
            "weights_dtype": self.weights_dtype,
            "device": self.device,
            "max_state": self.max_state,
            "epochs": self.epochs,
            "lr": self.lr,
            "head_lr": self.head_lr,
            "accum": self.accum,
            "batch": self.batch,
            "max_steps": self.max_steps,
            "seed": self.seed,
        }


def build_offline_env(base_env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return environment dictionary with offline Hugging Face flags forcibly enabled."""
    env = dict(os.environ if base_env is None else base_env)
    env.update(OFFLINE_ENV_VARS)
    if env.get("KEVH_HF_HOME"):
        env["HF_HOME"] = env["KEVH_HF_HOME"]
    return env


def _format_cli_path(path: Path | str, cwd: Path | str | None) -> str:
    """Return a relative CLI path from `cwd` when it resolves to the exact same physical target."""
    if cwd is None:
        return str(path)
    target = Path(path).expanduser().resolve()
    base = Path(cwd).expanduser().resolve()
    try:
        rel = os.path.relpath(str(target), str(base))
    except ValueError:
        return str(path)
    if (base / rel).resolve() == target:
        return rel
    return str(path)


def build_kev_train_command(
    config: LoraTrainConfig,
    *,
    python_executable: str | Path = "python",
    cwd: Path | str | None = None,
) -> list[str]:
    """Validate config and construct the guarded `python -m kevh.lora.train_wrapper -- ...` command."""
    config.validate()
    data_arg = _format_cli_path(config.data_path, cwd)
    out_arg = _format_cli_path(config.out_dir, cwd)
    init_arg = (
        _format_cli_path(config.warm_start_checkpoint, cwd)
        if config.warm_start_checkpoint is not None
        else config.init_from
    )
    cmd = [
        str(python_executable),
        "-m",
        "kevh.lora.train_wrapper",
        "--",
        "--data",
        data_arg,
        "--out",
        out_arg,
        "--init_from",
        init_arg,
        "--base",
        config.base,
        "--base_revision",
        config.base_revision,
        "--lora",
        str(config.lora),
        "--dtype",
        config.dtype,
        "--weights_dtype",
        config.weights_dtype,
        "--device",
        config.device,
        "--max_state",
        str(config.max_state),
        "--epochs",
        str(config.epochs),
        "--lr",
        str(config.lr),
        "--accum",
        str(config.accum),
        "--batch",
        str(config.batch),
        "--seed",
        str(config.seed),
    ]
    if config.head_lr > 0.0:
        cmd.extend(["--head_lr", str(config.head_lr)])
    if config.max_steps > 0:
        cmd.extend(["--max_steps", str(config.max_steps)])
    return cmd


def resolve_kev_vendor_dir(
    repo_root: Path | None = None,
    *,
    vendor_dir_override: Path | str | None = None,
) -> Path | None:
    """Locate `vendor/kev` supporting KEVH_VENDOR_DIR and sibling-repo worktree fallback."""
    candidates: list[Path] = []
    if vendor_dir_override is not None:
        base = Path(vendor_dir_override).expanduser().resolve()
        candidates.extend([base / "kev", base])
    env_vendor = os.environ.get("KEVH_VENDOR_DIR")
    if env_vendor:
        base = Path(env_vendor).expanduser().resolve()
        candidates.extend([base / "kev", base])

    root = repo_root if repo_root is not None else registry.find_repo_root()
    candidates.append(root / "vendor" / "kev")
    candidates.append(root.parent / "kev-harness" / "vendor" / "kev")

    for cand in candidates:
        if (cand / "kev" / "train.py").is_file():
            return cand
    return None


def _render_state_like_kev(value: Any, indent: int = 0) -> str:
    pad = "  " * indent
    if value is None:
        return ""
    if isinstance(value, (str, int, float, bool)):
        return str(value)
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            rendered = item if isinstance(item, str) else _render_state_like_kev(item, indent + 1).lstrip()
            parts.append(f"{pad}- {rendered}")
        return "\n".join(parts)
    if isinstance(value, Mapping):
        parts = []
        for k, v in value.items():
            if isinstance(v, (Mapping, list)):
                parts.append(f"{pad}{k}:\n{_render_state_like_kev(v, indent + 1)}")
            else:
                parts.append(f"{pad}{k}: {v}")
        return "\n".join(parts)
    return str(value)


def training_context_limits(max_state: int) -> dict[str, int]:
    """Return kev.model.training_context limits (max_state, max_branch, max_packed)."""
    if not MIN_KEV_MAX_STATE <= max_state <= MAX_KEV_MAX_STATE:
        raise ContextDropError(
            f"max_state={max_state} outside valid kev.train bounds [{MIN_KEV_MAX_STATE}, {MAX_KEV_MAX_STATE}]"
        )
    extra = max_state - MIN_KEV_MAX_STATE
    return {
        "max_state": max_state,
        "max_branch": BASE_MAX_BRANCH + extra,
        "max_packed": BASE_MAX_PACKED + extra,
    }


def _count_text_tokens(text: str, token_counter: Callable[[str], int] | None) -> int:
    if token_counter is not None:
        return int(token_counter(text))
    return len(text.encode("utf-8"))


def estimate_state_tokens(
    state: Any,
    *,
    token_counter: Callable[[str], int] | None = None,
) -> int:
    """Upper-bound token estimate for byte-level BPE (+1 for `<state>` delimiter)."""
    rendered = _render_state_like_kev(state)
    return _count_text_tokens(rendered, token_counter) + 1


def _option_texts_like_kev(question: Mapping[str, Any]) -> list[str]:
    qtype = question.get("type")
    criteria = question.get("criteria")
    if qtype == "noul":
        crit_map = criteria if isinstance(criteria, Mapping) else {}
        opts: list[str] = []
        for label_word, key in (("no", "false"), ("yes", "true")):
            desc = crit_map.get(key)
            opts.append(
                label_word if desc is None or desc == "" else f"{label_word}: {_render_state_like_kev(desc)}"
            )
        return opts
    if qtype == "choice" and isinstance(criteria, Mapping):
        return [
            str(k) if v is None or v == "" else f"{k}: {_render_state_like_kev(v)}"
            for k, v in criteria.items()
        ]
    if qtype == "score" and isinstance(criteria, Sequence) and not isinstance(criteria, (str, bytes)):
        return [_render_state_like_kev(item) for item in criteria]
    return []


def estimate_record_tokens(
    record: Mapping[str, Any],
    *,
    token_counter: Callable[[str], int] | None = None,
) -> dict[str, int]:
    """Estimate state, per-question branch/row, and packed token counts matching kev.model.encode."""
    state_tokens = estimate_state_tokens(record.get("state"), token_counter=token_counter)
    questions = record.get("questions")
    q_list = (
        list(questions.values())
        if isinstance(questions, Mapping)
        else list(questions)
        if isinstance(questions, Sequence) and not isinstance(questions, (str, bytes))
        else []
    )
    branch_lengths: list[int] = []
    for q in q_list:
        if not isinstance(q, Mapping):
            continue
        instr_text = _render_state_like_kev(q.get("instructions"))
        instr_tokens = 1 + _count_text_tokens(instr_text, token_counter)
        opt_tokens = sum(
            2 + _count_text_tokens(opt_text, token_counter)
            for opt_text in _option_texts_like_kev(q)
        )
        branch_lengths.append(instr_tokens + opt_tokens + 1)

    max_branch_tokens = max(branch_lengths, default=0)
    total_branch_tokens = sum(branch_lengths)
    return {
        "state_tokens": state_tokens,
        "max_branch_tokens": max_branch_tokens,
        "max_row_tokens": state_tokens + max_branch_tokens,
        "packed_tokens": state_tokens + total_branch_tokens,
    }


def check_zero_drops_preflight(
    records: Sequence[Mapping[str, Any]],
    *,
    max_state: int,
    token_counter: Callable[[str], int] | None = None,
) -> dict[str, Any]:
    """Assert every record fits within state, branch, and packed limits so kev.train drops zero records."""
    limits = training_context_limits(max_state)
    if not records:
        raise ContextDropError("Cannot check zero-drops on empty record list.")

    max_observed_state = 0
    max_observed_row = 0
    max_observed_packed = 0
    overflows: list[str] = []

    for idx, rec in enumerate(records):
        counts = estimate_record_tokens(rec, token_counter=token_counter)
        s_tok = counts["state_tokens"]
        r_tok = counts["max_row_tokens"]
        p_tok = counts["packed_tokens"]
        max_observed_state = max(max_observed_state, s_tok)
        max_observed_row = max(max_observed_row, r_tok)
        max_observed_packed = max(max_observed_packed, p_tok)

        if s_tok > limits["max_state"]:
            overflows.append(f"idx={idx}(state={s_tok}>{limits['max_state']})")
        elif r_tok > limits["max_branch"]:
            overflows.append(f"idx={idx}(row={r_tok}>{limits['max_branch']})")
        elif p_tok > limits["max_packed"]:
            overflows.append(f"idx={idx}(packed={p_tok}>{limits['max_packed']})")

    if overflows:
        sample_info = ", ".join(overflows[:5])
        raise ContextDropError(
            f"Zero-drop assertion failed: {len(overflows)} record(s) exceed training context "
            f"(max_state={limits['max_state']}, max_branch={limits['max_branch']}, "
            f"max_packed={limits['max_packed']}): {sample_info}"
        )

    return {
        "ok": True,
        "checked": len(records),
        "max_observed_tokens": max_observed_state,
        "max_observed_state_tokens": max_observed_state,
        "max_observed_row_tokens": max_observed_row,
        "max_observed_packed_tokens": max_observed_packed,
        "max_state": limits["max_state"],
        "max_branch": limits["max_branch"],
        "max_packed": limits["max_packed"],
    }


def verify_checkpoint_artifacts(
    checkpoint_dir: Path | str,
    *,
    min_mtime_ns: int | None = None,
) -> dict[str, int]:
    """Verify all required LoRA checkpoint artifacts and training_metrics.json exist, are non-empty, and are fresh."""
    ckpt = Path(checkpoint_dir)
    if not ckpt.is_dir():
        raise CheckpointArtifactError(f"Checkpoint directory does not exist: {ckpt}")

    sizes: dict[str, int] = {}
    for filename in REQUIRED_CHECKPOINT_ARTIFACTS:
        artifact = ckpt / filename
        if not artifact.is_file():
            raise CheckpointArtifactError(f"Missing required checkpoint artifact: {artifact}")
        stat_info = artifact.stat()
        size = stat_info.st_size
        if size <= 0:
            raise CheckpointArtifactError(f"Checkpoint artifact is empty (0 bytes): {artifact}")
        if min_mtime_ns is not None and stat_info.st_mtime_ns < min_mtime_ns:
            raise CheckpointArtifactError(
                f"Checkpoint artifact is stale (mtime_ns={stat_info.st_mtime_ns} < {min_mtime_ns}): {artifact}"
            )
        if filename.endswith(".json"):
            try:
                parsed = json.loads(artifact.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                raise CheckpointArtifactError(
                    f"Checkpoint JSON artifact {artifact} is malformed: {exc}"
                ) from exc
            if not isinstance(parsed, dict) or not parsed:
                raise CheckpointArtifactError(
                    f"Checkpoint JSON artifact {artifact} must be a non-empty JSON object."
                )
        sizes[filename] = size
    return sizes


def assert_no_dropped_samples(
    log_text: str,
    metrics: Mapping[str, Any] | None = None,
) -> None:
    """Fail loud if kev.train logs or training_metrics.json report any dropped/truncated/rejected records."""
    text = log_text or ""
    match = _DROPPED_LOG_RE.search(text)
    if match:
        dropped_n = int(match.group(1))
        total_n = int(match.group(2))
        if dropped_n > 0:
            raise ContextDropError(
                f"Training log reported {dropped_n} of {total_n} records dropped due to context limit."
            )
    elif _DROPPED_POS_RE.search(text) or "dropped " in text.lower():
        raise ContextDropError("Training log reported dropped records ('dropped ').")

    if "exceed the training context" in text.lower():
        raise ContextDropError("Training log reported records exceeding training context.")

    if metrics is not None:
        truncated = int(metrics.get("truncated_records", 0) or 0)
        rejected = int(metrics.get("rejected_records", 0) or 0)
        if truncated > 0 or rejected > 0:
            raise ContextDropError(
                f"training_metrics.json reported truncated_records={truncated}, rejected_records={rejected}"
            )
