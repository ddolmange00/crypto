# Session Result: Grade Gate into Initial Entry Pipeline

Date: 2026-06-17 KST

## Scope

- Moved grade classification ownership into the initial entry pipeline result.
- Preserved the existing order:
  `setup_quality -> grade -> duplicate/maker guard -> entry_reprice -> SEQ`.
- Did not change broker, risk, sizing, `.env`, runtime process, mainnet policy, or order submit paths.

## Files Changed

- `engine/execute/execution/entry_pipeline.py`
- `engine/execute/execution/executor.py`
- `tests/test_entry_pipeline_facade.py`
- `tests/test_executor_entry_pipeline.py`
- `tests/test_imp254_regime_side_gate.py`
- `tests/test_imp255_setup_quality_gate.py`
- `docs/superpowers/plans/2026-06-16-system-cleanup.md`

## Implementation

- Added `grade_decision` to `InitialEntryGateState` and `InitialEntryGateResult`.
- `Executor._run_initial_entry_gates(...)` now accepts `grade_style` and `grade_regime`.
- `_run_initial_entry_gates(...)` now calls `classify_grade(...)` after setup-quality supplies `gate_score` and `q_cutoff`.
- `_execute_signal_locked(...)` now consumes `initial_gates.grade_decision`.
- Added fail-closed handling for a missing pipeline grade: `initial_entry_grade_missing`.

## Tests Added or Updated

- Added/updated facade contract coverage for `grade_decision`.
- Added pipeline-grade handoff coverage so `_execute_signal_locked(...)` does not classify grade directly.
- Added missing-grade fail-closed coverage before downstream gates.
- Added grade-C short-circuit coverage before downstream gates.
- Added order-spy coverage for `initial_pipeline -> entry_guards -> entry_reprice -> seq`.
- Updated source-pin tests for regime-side and setup-quality to inspect the stage builder and pipeline runner.

## Verification

Passed:

- `python3 -m pytest tests/test_executor_entry_pipeline.py::test_executor_blocks_missing_initial_entry_grade_before_downstream_gates tests/test_executor_entry_pipeline.py::test_executor_grade_c_from_initial_pipeline_blocks_before_downstream_gates tests/test_executor_entry_pipeline.py::test_executor_preserves_downstream_order_after_initial_pipeline_grade -q`
- `python3 -m pytest tests/test_executor.py tests/test_executor_entry_pipeline.py tests/test_entry_pipeline_facade.py tests/test_regime_engine_gate.py tests/test_reversal_entry_gate.py tests/test_support_resistance_gate.py tests/test_imp254_regime_side_gate.py tests/test_imp255_setup_quality_gate.py tests/test_path_gate_coverage_pin.py -q`
- `python3 -m py_compile engine/execute/execution/executor.py engine/execute/execution/entry_pipeline.py tests/test_executor_entry_pipeline.py tests/test_entry_pipeline_facade.py tests/test_imp254_regime_side_gate.py tests/test_imp255_setup_quality_gate.py`
- `python3 scripts/safety_invariant_check.py --paths engine/execute/execution/executor.py engine/execute/execution/entry_pipeline.py tests/test_executor_entry_pipeline.py tests/test_entry_pipeline_facade.py tests/test_imp254_regime_side_gate.py tests/test_imp255_setup_quality_gate.py`
- `python3 scripts/aibrain_validate_state.py && python3 scripts/aibrain_manifest.py --verify`
- `git diff --check -- engine/execute/execution/executor.py engine/execute/execution/entry_pipeline.py tests/test_executor_entry_pipeline.py tests/test_entry_pipeline_facade.py tests/test_imp254_regime_side_gate.py tests/test_imp255_setup_quality_gate.py docs/superpowers/plans/2026-06-16-system-cleanup.md`

Runtime validator:

- `python3 scripts/phase_3r_validate.py --json` completed with verdict `partial`.
- Confirmed facts from the validator: one bot process, post-patch process, clean ledger, controls ready, entry-floor evidence present.
- Missing runtime evidence from the validator: entry-link, secured-BE, and trail-ratchet evidence were not present.

## Safety Review

- Sub-agent: Execution/Safety reviewer.
- S0/S1 findings: none.
- Accepted S2: `engine/execute/execution/entry_pipeline.py` is a runtime import target and must be included with `executor.py` in any commit/deployment bundle.
- Accepted S3: plan documentation had stopped at Task 24; fixed by adding Task 25 and this session result.

## Rollback

- This is a behavior-preserving refactor of initial entry decision ownership. To rollback, revert this session's changes to `engine/execute/execution/executor.py`, `engine/execute/execution/entry_pipeline.py`, the related tests, and this documentation/result file. No `.env`, order route, risk rule, or broker route was changed.
