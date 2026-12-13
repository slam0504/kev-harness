"""M4 dataset extraction, leakage detection, and validation package for kevh."""

from __future__ import annotations

from kevh.dataset.leakage import (
    DEFAULT_NEAR_DUP_THRESHOLD,
    DEFAULT_SHINGLE_K,
    check_all_leakage,
    check_near_duplicate_leakage,
    check_source_hash_leakage,
)
from kevh.dataset.pipeline import (
    EXPECTED_L1_NODE_COUNT,
    MIN_GOLDEN_PER_NODE,
    build_dataset,
    build_validation_report,
    check_dataset,
)
from kevh.dataset.schema import (
    ASSUMPTION_A3_DISCLOSURE,
    DRAFT_CONFLICT_NOTE,
    DRAFT_STATUS,
    REQUIRED_SAMPLE_FIELDS,
    VALID_SPLITS,
    build_sample,
    sanitize_text,
    sha256_file,
    validate_sample,
)

__all__ = [
    "ASSUMPTION_A3_DISCLOSURE",
    "DEFAULT_NEAR_DUP_THRESHOLD",
    "DEFAULT_SHINGLE_K",
    "DRAFT_CONFLICT_NOTE",
    "DRAFT_STATUS",
    "EXPECTED_L1_NODE_COUNT",
    "MIN_GOLDEN_PER_NODE",
    "REQUIRED_SAMPLE_FIELDS",
    "VALID_SPLITS",
    "build_dataset",
    "build_sample",
    "build_validation_report",
    "check_all_leakage",
    "check_dataset",
    "check_near_duplicate_leakage",
    "check_source_hash_leakage",
    "sanitize_text",
    "sha256_file",
    "validate_sample",
]
