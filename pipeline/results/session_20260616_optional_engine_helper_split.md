## Work goal

Cleanup plan Task 4 first slice: split the already-tested optional engine helper out of `bot.py` without touching order submission, risk gates, broker state, position mutation, `.env`, or runtime process state.

## Files changed

- `engine/infra/ops/crypto_optional_engines.py`: new helper module for optional signal-engine construction and deduplicating append.
- `bot.py`: kept `_build_optional_signal_engines_from_env()` and `_append_optional_signal_engines()` as compatibility wrappers that delegate to the new helper module.
- `tests/test_b1_b2_b3_runtime_registration.py`: added RED/GREEN structure tests proving the core builder lives in `engine.infra.ops.crypto_optional_engines` and `bot.py` wrappers no longer hold importlib-based construction logic.
- `docs/superpowers/plans/2026-06-16-system-cleanup.md`: recorded Task 4 first-slice status and verification.

## RED / GREEN evidence

- RED command:
  - `python3 -m pytest tests/test_b1_b2_b3_runtime_registration.py::test_optional_engine_builder_uses_taxonomy_registry_specs tests/test_b1_b2_b3_runtime_registration.py::test_bot_optional_engine_helpers_delegate_to_ops_module -q`
- RED result:
  - failed before implementation because `engine.infra.ops.crypto_optional_engines` did not exist and `bot.py` still contained the append implementation.
- GREEN result:
  - passed after extraction: 2 tests.

## Verification

- `python3 -m pytest tests/test_b1_b2_b3_runtime_registration.py tests/test_epoch_metrics.py tests/test_crypto_dashboard_state.py -q`
  - PASS: 91 tests.
- `python3 -m py_compile engine/infra/ops/crypto_engine_taxonomy.py engine/infra/ops/crypto_optional_engines.py bot.py tests/test_b1_b2_b3_runtime_registration.py tests/test_epoch_metrics.py engine/infra/ops/crypto_dashboard_state.py`
  - PASS.
- `python3 scripts/safety_invariant_check.py --paths engine/infra/ops/crypto_engine_taxonomy.py engine/infra/ops/crypto_optional_engines.py bot.py tests/test_b1_b2_b3_runtime_registration.py tests/test_epoch_metrics.py engine/infra/ops/crypto_dashboard_state.py`
  - WARNING: 0 errors, 1 warning.
  - Warning: `engine/infra/ops/crypto_dashboard_state.py:393` contains `_MAINNET_TICKER_BASE = "https://fapi.binance.com"`.
  - Disposition: pre-existing read-only dashboard ticker base warning, not introduced by this helper split.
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

- Reduced `bot.py` size by moving optional-engine construction into a focused helper module.
- Preserved existing private wrapper names for stable call sites and tests.
- Kept optional engine registry SSOT in `engine/infra/ops/crypto_engine_taxonomy.py`.

## Still pending in Task 4

- Dashboard algorithm inventory helpers from `engine/infra/ops/crypto_dashboard_state.py`.
- Read-only dashboard env parsing helpers.
- Any split touching `engine/execute/execution/binance_virtual.py` must be scoped separately and avoid order/broker mutation paths unless explicitly approved and safety-reviewed.

## Rollback

Remove `engine/infra/ops/crypto_optional_engines.py`, restore the previous helper bodies in `bot.py`, revert the new tests in `tests/test_b1_b2_b3_runtime_registration.py`, and revert the Task 4 notes in `docs/superpowers/plans/2026-06-16-system-cleanup.md`. No runtime, `.env`, order, broker, or risk state was changed.
