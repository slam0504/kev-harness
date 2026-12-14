# Public L1 Workflow Dataset (`data/public/`)

## Provenance & Scope Notice

- **Mode**: `public` (`synthetic_or_sanitized: true`)
- **Provenance Mode**: `sanitized`
- **Included Nodes**: `WF-01`, `WF-03`, `WF-08`, `WF-12`, `WF-15` (L1 workflow nodes only)
- **Excluded Private Nodes**: Zero `GAS-*` or `AH-*` samples; zero private business terms, local paths, or secrets.
- **Split Integrity**: `all.jsonl` merges the 5 `WF-*.jsonl` golden-split files; `train.jsonl` and `val.jsonl` contain strictly disjoint sample IDs and source hashes with zero data leakage.

## Files & Record Counts

| File | Split / Role | Count | Provenance |
|---|---|---:|---|
| `WF-01.jsonl` | golden (per-node) | 44 | `sanitized` |
| `WF-03.jsonl` | golden (per-node) | 44 | `sanitized` |
| `WF-08.jsonl` | golden (per-node) | 44 | `sanitized` |
| `WF-12.jsonl` | golden (per-node) | 44 | `sanitized` |
| `WF-15.jsonl` | golden (per-node) | 44 | `sanitized` |
| `all.jsonl` | golden (merged) | 220 | `sanitized` |
| `train.jsonl` | train | 120 | `sanitized` |
| `val.jsonl` | val | 60 | `sanitized` |

Total records across splits: golden=220, train=120, val=60 (combined=400).

## Rebuild & Verify

```bash
KEV_HARNESS_PRIVATE_DIR="" .venv/bin/python scripts/build_dataset.py --public
KEV_HARNESS_PRIVATE_DIR="" .venv/bin/python scripts/build_dataset.py --public --check
```

When external workflow sources are unavailable locally, `--public` deterministically synthesizes clean public examples and marks each record with `provenance: "synthetic"`.
