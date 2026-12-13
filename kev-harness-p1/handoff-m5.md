# Handoff: M5 (Phase 1 ECE Benchmark & Verdict)

- **Branch**: `feat/kev-harness-p1-m5`
- **Reviewed-SHA**: `c5cfb143eff27c8b008052fe9cb6e21db2dd96d3`
- **Audit**: `review-m5-r7.md` (`審計結論：通過`, Round 7)
- **Deliverables**: `src/kevh/bench/**`, `scripts/{run_benchmark,verify_benchmark,lora_trigger}.py`, `reports/phase1-ece-benchmark.{json,md}`, `tests/test_bench_*.py`
- **Key Findings**:
  - 3 models (`kev-0.8b`, `kev-4b`, `laya-multilingual`) evaluated offline on 135 `val` + 497 `golden` samples under macOS `sandbox-exec` + 6 `lsof` checks (`outbound_sockets_detected=0`).
  - Calibrated ECE: `kev-4b` 0.0537, `laya-multilingual` 0.0613, `kev-0.8b` 0.0813 — all exceed `<= 0.05`; honest verdict: `TRIGGER_LORA` (`ALL_MODELS_EXCEED_ECE`, `l2_baseline_fn_rate=null`, `enables_l1_traffic=false`).
  - Exact rational `Fraction` + `confidence_sum` + `correct_count` gate checks verified across 36 pytest cases.
