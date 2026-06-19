## Work goal

Cleanup plan Task 4 third slice: split read-only dashboard algorithm inventory and preset helpers out of `engine/infra/ops/crypto_dashboard_state.py` while leaving paired trade / net-R statistics in place.

## Files changed

- `engine/infra/ops/crypto_dashboard_algorithms.py`: new helper module for engine preset loading, preset-per-symbol parsing, preset engine resolution, and dashboard entry algorithm inventory generation.
- `engine/infra/ops/crypto_dashboard_state.py`: kept `_load_crypto_engine_presets()`, `_crypto_parse_preset_per_symbol()`, `_crypto_preset_engines()`, and `_crypto_entry_algorithm_inventory()` as compatibility wrappers delegating to the new helper module.
- `tests/test_crypto_dashboard_state.py`: added RED/GREEN test proving the algorithm inventory wrapper delegates to `engine.infra.ops.crypto_dashboard_algorithms`.
- `docs/superpowers/plans/2026-06-16-system-cleanup.md`: marked Task 4 low-risk helper split complete and recorded verification.

## Boundaries

- Moved: read-only inventory/preset helpers.
- Not moved: `_crypto_entry_algorithm_stats()`, paired trade classification, net-R average attribution, reconstructor-dependent statistics, order-log parsing, balance/ticker fetching, broker/execution paths.
- Reason: stats and reconstructor logic are broader dashboard contract behavior and should be moved only in a separate parity-focused slice if still desired.

## RED / GREEN evidence

- RED command:
  - `python3 -m pytest tests/test_crypto_dashboard_state.py::test_entry_algorithm_inventory_delegates_to_ops_module -q`
- RED result:
  - failed before implementation because `engine.infra.ops.crypto_dashboard_algorithms` did not exist.
- GREEN result:
  - passed after extraction.

## Verification

- `python3 -m pytest tests/test_b1_b2_b3_runtime_registration.py tests/test_epoch_metrics.py tests/test_crypto_dashboard_state.py -q`
  - PASS: 92 tests.
- `python3 -m py_compile engine/infra/ops/crypto_engine_taxonomy.py engine/infra/ops/crypto_optional_engines.py engine/infra/ops/crypto_dashboard_env.py engine/infra/ops/crypto_dashboard_algorithms.py engine/infra/ops/crypto_dashboard_state.py bot.py tests/test_b1_b2_b3_runtime_registration.py tests/test_epoch_metrics.py tests/test_crypto_dashboard_state.py`
  - PASS.
- `python3 scripts/safety_invariant_check.py --paths engine/infra/ops/crypto_engine_taxonomy.py engine/infra/ops/crypto_optional_engines.py engine/infra/ops/crypto_dashboard_env.py engine/infra/ops/crypto_dashboard_algorithms.py engine/infra/ops/crypto_dashboard_state.py bot.py tests/test_b1_b2_b3_runtime_registration.py tests/test_epoch_metrics.py tests/test_crypto_dashboard_state.py`
  - WARNING: 0 errors, 3 warnings.
  - Warnings: pre-existing read-only dashboard ticker URL strings in `engine/infra/ops/crypto_dashboard_state.py` and `tests/test_crypto_dashboard_state.py`.
- `python3 scripts/safety_invariant_check.py --json`
  - PASS: `[]`.
- `python3 scripts/prompt_drift_audit.py`
  - PASS.
- `python3 scripts/aibrain_manifest.py --verify`
  - PASS: engine manifest OK.

## Safety review

- Order submission changed: no.
- Risk gate changed: no.
- Broker/executor changed: no.
- Position mutation changed: no.
- `.env` values changed: no.
- Runtime process started/restarted: no.
- Dependencies installed: no.

## Applied now

- Reduced `crypto_dashboard_state.py` responsibility by moving algorithm inventory and preset interpretation into `crypto_dashboard_algorithms.py`.
- Preserved existing private helper names for tests and callers.
- Kept optional-engine taxonomy SSOT in `engine/infra/ops/crypto_engine_taxonomy.py`.

## Task 4 disposition

The planned low-risk helper splits are complete:

- optional engine builder / append helper
- dashboard env parsing / active mode helper
- dashboard algorithm inventory / preset helper

`engine/execute/execution/binance_virtual.py` was not split in this task because it owns broker/execution behavior and should be handled only as a separate high-caution task with execution/safety review.

## Rollback

Remove `engine/infra/ops/crypto_dashboard_algorithms.py`, restore the previous helper bodies in `engine/infra/ops/crypto_dashboard_state.py`, revert the test additions in `tests/test_crypto_dashboard_state.py`, and revert Task 4 notes in `docs/superpowers/plans/2026-06-16-system-cleanup.md`. No runtime, `.env`, order, broker, or risk state was changed.
