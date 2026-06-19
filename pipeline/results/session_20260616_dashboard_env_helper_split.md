## Work goal

Cleanup plan Task 4 second slice: split read-only dashboard env parsing and venue mode helpers out of `engine/infra/ops/crypto_dashboard_state.py` without changing dashboard contracts, `.env`, runtime, order, broker, risk, or position state.

## Files changed

- `engine/infra/ops/crypto_dashboard_env.py`: new read-only helper module for `.env` parsing, env boolean parsing, paper-broker detection, and active dashboard mode selection.
- `engine/infra/ops/crypto_dashboard_state.py`: kept `_load_crypto_env()`, `_crypto_env_flag()`, `_is_paper_broker()`, and `_active_modes()` as private compatibility wrappers delegating to the new helper module.
- `tests/test_crypto_dashboard_state.py`: expanded existing paper/virtual active-mode test to verify the new module and wrapper delegation.
- `docs/superpowers/plans/2026-06-16-system-cleanup.md`: recorded Task 4 second-slice status and verification.

## RED / GREEN evidence

- RED command:
  - `python3 -m pytest tests/test_crypto_dashboard_state.py::test_is_paper_broker_and_active_modes_from_crypto_broker -q`
- RED result:
  - failed before implementation because `engine.infra.ops.crypto_dashboard_env` did not exist.
- GREEN result:
  - passed after extraction.

## Verification

- `python3 -m pytest tests/test_b1_b2_b3_runtime_registration.py tests/test_epoch_metrics.py tests/test_crypto_dashboard_state.py -q`
  - PASS: 91 tests.
- `python3 -m py_compile engine/infra/ops/crypto_engine_taxonomy.py engine/infra/ops/crypto_optional_engines.py engine/infra/ops/crypto_dashboard_env.py engine/infra/ops/crypto_dashboard_state.py bot.py tests/test_b1_b2_b3_runtime_registration.py tests/test_epoch_metrics.py tests/test_crypto_dashboard_state.py`
  - PASS.
- `python3 scripts/safety_invariant_check.py --paths engine/infra/ops/crypto_engine_taxonomy.py engine/infra/ops/crypto_optional_engines.py engine/infra/ops/crypto_dashboard_env.py engine/infra/ops/crypto_dashboard_state.py bot.py tests/test_b1_b2_b3_runtime_registration.py tests/test_epoch_metrics.py tests/test_crypto_dashboard_state.py`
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

- Reduced `crypto_dashboard_state.py` responsibility by moving read-only env parsing and active-mode logic into a focused helper module.
- Preserved existing private function names for tests and callers.

## Still pending in Task 4

- Dashboard algorithm inventory helpers from `engine/infra/ops/crypto_dashboard_state.py`.
- Any `engine/execute/execution/binance_virtual.py` split must be a separate high-caution slice because that file owns broker/execution behavior.

## Rollback

Remove `engine/infra/ops/crypto_dashboard_env.py`, restore the previous helper bodies in `engine/infra/ops/crypto_dashboard_state.py`, revert the test additions in `tests/test_crypto_dashboard_state.py`, and revert the Task 4 notes in `docs/superpowers/plans/2026-06-16-system-cleanup.md`. No runtime, `.env`, order, broker, or risk state was changed.
