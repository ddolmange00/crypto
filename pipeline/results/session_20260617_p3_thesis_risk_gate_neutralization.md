# Session Result: P3 Thesis/Risk-Gate Neutralization

Date: 2026-06-17 KST

## Scope

- Executed P3 from `docs/architecture/ARCHITECTURE_MAP_2026-06-17.md`.
- Goal: create the missing Thesis layer and move signal-owned risk gates into `engine.risk.risk`, while keeping legacy `engine.decide.signal` imports working.
- Runtime boundary unchanged: no broker route, mainnet, order submit, kill switch, `.env`, or position-management path changes.

## Implementation

- Added Thesis ownership modules:
  - `engine/decide/thesis/__init__.py`
  - `engine/decide/thesis/thesis_builder.py`
  - `engine/decide/thesis/thesis_type.py`
- Added Risk gate ownership modules:
  - `engine/risk/risk/seq_quality.py`
  - `engine/risk/risk/direction_block.py`
  - `engine/risk/risk/regime_engine_gate.py`
  - `engine/risk/risk/adaptive_grade.py`
- Converted legacy signal modules into wrappers:
  - `engine/decide/signal/thesis_builder.py`
  - `engine/decide/signal/thesis_type.py`
  - `engine/decide/signal/seq_quality.py`
  - `engine/decide/signal/direction_block.py`
  - `engine/decide/signal/regime_engine_gate.py`
  - `engine/decide/signal/adaptive_grade.py`
- Updated P3 production imports:
  - `engine/execute/execution/executor.py`
  - `engine/decide/scenario/pipeline.py`
  - `engine/decide/signal/support_dip_long_signal.py`
  - `engine/decide/signal/wyckoff_spring_signal.py`
  - `engine/decide/signal/liquidation_recover.py`
- Added `tests/test_p3_thesis_risk_contract.py` for Thesis/Risk ownership, legacy wrapper parity, and production import direction.
- Updated existing thesis tests to patch/import the new owner module `engine.decide.thesis.thesis_builder`; legacy wrappers re-export the same callable objects but do not own those callables' globals.

## Verification

Passed:

- `python3 -m pytest tests/test_p3_thesis_risk_contract.py -q`
- `python3 -m pytest tests/test_p3_thesis_risk_contract.py tests/test_thesis_builder.py tests/test_thesis_type.py tests/test_direction_block.py tests/test_regime_engine_gate.py tests/test_adaptive_grade.py tests/test_seq_quality.py tests/test_seq_health_candle_derive.py tests/test_entry_quality_score.py tests/test_zone_scenario.py tests/test_executor_entry_pipeline.py -q`
- `python3 -m pytest tests/test_p3_thesis_risk_contract.py tests/test_thesis_builder.py tests/test_thesis_type.py tests/test_direction_block.py tests/test_regime_engine_gate.py tests/test_adaptive_grade.py tests/test_seq_quality.py tests/test_seq_health_candle_derive.py tests/test_entry_quality_score.py tests/test_zone_scenario.py tests/test_executor_entry_pipeline.py tests/test_scenario_pipeline.py tests/test_scenario_contract_boundary.py tests/test_entry_pipeline_facade.py tests/test_executor_exit_integration.py -q`
- `python3 -m py_compile engine/decide/thesis/__init__.py engine/decide/thesis/thesis_builder.py engine/decide/thesis/thesis_type.py engine/risk/risk/seq_quality.py engine/risk/risk/direction_block.py engine/risk/risk/regime_engine_gate.py engine/risk/risk/adaptive_grade.py engine/decide/signal/thesis_builder.py engine/decide/signal/thesis_type.py engine/decide/signal/seq_quality.py engine/decide/signal/direction_block.py engine/decide/signal/regime_engine_gate.py engine/decide/signal/adaptive_grade.py engine/execute/execution/executor.py engine/decide/scenario/pipeline.py engine/decide/signal/support_dip_long_signal.py engine/decide/signal/wyckoff_spring_signal.py engine/decide/signal/liquidation_recover.py tests/test_p3_thesis_risk_contract.py tests/test_thesis_builder.py tests/test_zone_scenario.py`
- `python3 scripts/safety_invariant_check.py --paths engine/decide/thesis/__init__.py engine/decide/thesis/thesis_builder.py engine/decide/thesis/thesis_type.py engine/risk/risk/seq_quality.py engine/risk/risk/direction_block.py engine/risk/risk/regime_engine_gate.py engine/risk/risk/adaptive_grade.py engine/decide/signal/thesis_builder.py engine/decide/signal/thesis_type.py engine/decide/signal/seq_quality.py engine/decide/signal/direction_block.py engine/decide/signal/regime_engine_gate.py engine/decide/signal/adaptive_grade.py engine/execute/execution/executor.py engine/decide/scenario/pipeline.py engine/decide/signal/support_dip_long_signal.py engine/decide/signal/wyckoff_spring_signal.py engine/decide/signal/liquidation_recover.py tests/test_p3_thesis_risk_contract.py tests/test_thesis_builder.py tests/test_zone_scenario.py`
- `rg -n "from engine\\.signal\\.(thesis_builder|thesis_type|seq_quality|direction_block|regime_engine_gate|adaptive_grade)|import engine\\.signal\\.(thesis_builder|thesis_type|seq_quality|direction_block|regime_engine_gate|adaptive_grade)" engine scripts bot.py -g '*.py'` returned no matches.
- `rg -n "engine\\.signal\\.(thesis_builder|thesis_type|seq_quality|direction_block|regime_engine_gate|adaptive_grade)" engine/decide/thesis engine/risk/risk -g '*.py'` returned no matches.
- `python3 -m pytest tests/ -q`

## Codex Review

- Codex reviewed the P3 movement patch in read-only mode.
- Result: S0 count 0, S1 count 0, accepted findings none, uncertain S0/S1 findings none.
- Checked and rejected as S0/S1 risks: legacy wrapper import/circular crash, risk gate inversion, and production import movement regressions.
- Codex confirmed `RegimeFitDecision.should_block` remains enforce-only; observe suppress remains logging/journal behavior, not execution block behavior.

## Notes

- P3 moved only the specified Thesis modules and Risk gate modules. It does not claim all remaining `engine.decide.signal` ownership cleanup is complete.
- The worktree already contained unrelated changes before P3; P3 did not revert or normalize those unrelated diffs.
- Rollback: revert this P3 diff; legacy wrappers are thin pass-throughs and do not require `.env` changes.
