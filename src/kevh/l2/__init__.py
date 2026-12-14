"""L2 baseline evaluation pipeline, prompt/parser, and Contract 3 verifier."""

from kevh.l2.prompt import ParsedL2Response, build_l2_prompt, parse_l2_response
from kevh.l2.runner import (
    DEFAULT_CHECKPOINT_DIR,
    HOMEBREW_BIN,
    LoadedL2Input,
    build_subprocess_env,
    compute_l2_report,
    dry_run_l2_evaluation,
    executor_command_for,
    load_and_validate_l2_input,
    render_l2_markdown_report,
    run_l2_evaluation,
)
from kevh.l2.verifier import VALID_EXECUTORS, verify_l2_report_dict

__all__ = [
    "DEFAULT_CHECKPOINT_DIR",
    "HOMEBREW_BIN",
    "LoadedL2Input",
    "ParsedL2Response",
    "VALID_EXECUTORS",
    "build_l2_prompt",
    "build_subprocess_env",
    "compute_l2_report",
    "dry_run_l2_evaluation",
    "executor_command_for",
    "load_and_validate_l2_input",
    "parse_l2_response",
    "render_l2_markdown_report",
    "run_l2_evaluation",
    "verify_l2_report_dict",
]
