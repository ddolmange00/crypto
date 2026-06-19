# Session Result: Env Governance Parser and Flag Semantics SSOT

Date: 2026-06-17 KST

## Scope

- Continued env-surface consolidation without editing `.env` values.
- Moved `.env` parsing and boolean flag interpretation into `engine.infra.ops.crypto_env_governance`.
- Tightened classification so generic `_ENABLED` keys are not hidden as fixed numeric parameters only because their value is `0` or `1`.

## Files Changed

- `engine/infra/ops/crypto_env_governance.py`
- `engine/infra/ops/crypto_dashboard_env.py`
- `tests/test_crypto_env_governance.py`
- `docs/superpowers/plans/2026-06-16-system-cleanup.md`

## Implementation

- Added governance-owned `load_crypto_env(...)`.
- Added governance-owned `crypto_env_flag(...)` with runtime `os.environ` override semantics.
- Changed `engine.infra.ops.crypto_dashboard_env` to import and re-export those governance helpers.
- Reordered key classification so app/gate markers are evaluated before scalar fixed-parameter markers.
- Added app markers for AI/LLM/news/feed-owned env keys.
- Added gate/system markers for filter, promotion, scheduler, and evolution-owned env keys.

## Evidence

- Before implementation, the RED test failed with `ImportError` because `crypto_env_flag` was not exported by `engine.infra.ops.crypto_env_governance`.
- Active `.env` after implementation: 191 parsed keys, 0 disallowed.
- Reclassified examples:
  - `CRYPTO_BREAKEVEN_R_ENABLED` -> `gate`
  - `CRYPTO_RSI_TIER_FILTER_ENABLED` -> `gate`
  - `CRYPTO_NEWS_FEED_ENABLED` -> `app`
  - `CRYPTO_AINC_NEWS_CONTEXT_ENABLED` -> `app`

## Verification

Passed:

- `python3 -m pytest tests/test_crypto_env_governance.py::test_env_governance_does_not_hide_enabled_flags_as_fixed_parameters tests/test_crypto_env_governance.py::test_env_governance_owns_env_parser_and_flag_semantics -q`
- `python3 -m pytest tests/test_crypto_env_governance.py tests/test_crypto_dashboard_state.py::test_is_paper_broker_and_active_modes_from_crypto_broker -q`
- `python3 -m pytest tests/test_crypto_env_governance.py tests/test_crypto_dashboard_state.py -q`
- `python3 -m py_compile engine/infra/ops/crypto_env_governance.py engine/infra/ops/crypto_dashboard_env.py engine/infra/ops/crypto_dashboard_state.py engine/infra/ops/crypto_dashboard_algorithms.py tests/test_crypto_env_governance.py tests/test_crypto_dashboard_state.py`

Invalid command note:

- `python3 -m pytest tests/test_crypto_dashboard_state.py tests/test_crypto_env_governance.py tests/test_crypto_dashboard_algorithms.py -q` failed because `tests/test_crypto_dashboard_algorithms.py` does not exist. It was replaced with the existing dashboard/env test set above.

## Safety

- No `.env` value changed.
- No broker, risk, order submit, mainnet policy, or runtime process changed.
- This is an Ops/dashboard/governance refactor.

## Rollback

- Revert this session's changes to `engine/infra/ops/crypto_env_governance.py`, `engine/infra/ops/crypto_dashboard_env.py`, `tests/test_crypto_env_governance.py`, and the documentation/result files. No `.env` rollback is required.
