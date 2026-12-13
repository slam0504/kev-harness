#!/usr/bin/env python3
"""CLI builder and verifier for the 11 L1 node golden/train/val datasets (Python 3.9+ stdlib)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Sequence

_REPO_ROOT = Path(__file__).resolve().parents[1]
_SRC_DIR = _REPO_ROOT / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from kevh.dataset.pipeline import build_dataset, check_dataset  # noqa: E402


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="build_dataset.py",
        description=(
            "Extract and validate the 11 L1 node golden evaluation and LoRA train/val datasets "
            "from read-only sources with incremental source_sha256 caching."
        ),
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify existing data/golden, data/lora, and reports/dataset-validation.json without overwriting.",
    )
    parser.add_argument(
        "--no-cache",
        action="store_true",
        help="Disable incremental cache and recompute all 11 nodes from read-only sources.",
    )
    parser.add_argument(
        "--output-root",
        default=None,
        help="Optional output directory root (defaults to repository root).",
    )
    parser.add_argument(
        "--cache-path",
        default=None,
        help="Optional incremental cache JSON path (defaults to <output-root>/.scratch/dataset_cache.json).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON summary.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    out_root = Path(args.output_root).expanduser().resolve() if args.output_root else _REPO_ROOT
    cache_path = Path(args.cache_path).expanduser().resolve() if args.cache_path else None

    try:
        if args.check:
            result = check_dataset(repo_root=_REPO_ROOT, output_root=out_root)
            if args.as_json:
                print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
            elif result["ok"]:
                totals = result["report"]["totals"]
                leak = result["report"]["leakage"]
                print(
                    "[OK] Dataset check passed: "
                    f"11 L1 nodes, total={totals['all']} "
                    f"(golden={totals['golden']}, train={totals['train']}, val={totals['val']}), "
                    f"hash_overlaps={leak['source_sha256']['global_overlap_count']}, "
                    f"group_overlaps={leak['scenario_group_id']['global_overlap_count']}, "
                    f"near_dups={leak['near_duplicate']['near_duplicate_count']}, "
                    f"core_dups={leak['decision_core']['near_duplicate_count']}."
                )
            else:
                for err in result.get("errors", []):
                    print(f"[FAIL] {err}", file=sys.stderr)
                print(
                    f"[ERROR] Dataset check failed with {len(result.get('errors', []))} error(s).",
                    file=sys.stderr,
                )
            return 0 if result["ok"] else 1

        result = build_dataset(
            repo_root=_REPO_ROOT,
            output_root=out_root,
            cache_path=cache_path,
            use_cache=not args.no_cache,
        )
    except (FileNotFoundError, KeyError, ValueError, RuntimeError, OSError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    report = result["report"]
    totals = report["totals"]
    cache_status = result["cache_status"]
    cached_n = sum(1 for v in cache_status.values() if v == "cached")
    recomputed_n = sum(1 for v in cache_status.values() if v == "recomputed")

    if args.as_json:
        print(
            json.dumps(
                {
                    "ok": result["ok"],
                    "cache_status": cache_status,
                    "totals": totals,
                    "leakage": report["leakage"],
                    "coverage": report["coverage"],
                },
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
        )
    else:
        print(
            "[OK] Dataset built: "
            f"11 L1 nodes, total={totals['all']} "
            f"(golden={totals['golden']}, train={totals['train']}, val={totals['val']}), "
            f"recomputed={recomputed_n}, cached={cached_n}, "
            f"hash_overlaps={report['leakage']['source_sha256']['global_overlap_count']}, "
            f"group_overlaps={report['leakage']['scenario_group_id']['global_overlap_count']}, "
            f"near_dups={report['leakage']['near_duplicate']['near_duplicate_count']}, "
            f"core_dups={report['leakage']['decision_core']['near_duplicate_count']}."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
