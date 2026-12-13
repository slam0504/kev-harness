"""Registry of the 11 independent L1 node extractors."""

from __future__ import annotations

from types import ModuleType

from kevh.dataset.extractors import (
    ah_04,
    ah_05,
    ah_06,
    ah_07,
    gas_08,
    gas_09,
    wf_01,
    wf_03,
    wf_08,
    wf_12,
    wf_15,
)

L1_EXTRACTOR_MODULES: tuple[ModuleType, ...] = (
    wf_01,
    wf_03,
    wf_08,
    wf_12,
    wf_15,
    ah_04,
    ah_05,
    ah_06,
    ah_07,
    gas_08,
    gas_09,
)

EXTRACTORS_BY_NODE_ID: dict[str, ModuleType] = {
    module.NODE_ID: module for module in L1_EXTRACTOR_MODULES
}

__all__ = ["L1_EXTRACTOR_MODULES", "EXTRACTORS_BY_NODE_ID"]
