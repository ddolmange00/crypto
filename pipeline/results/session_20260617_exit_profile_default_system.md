# Session Result: Exit Profile Default-System Absorption

Date: 2026-06-17 KST

## Scope

- Promoted `exit_profile` from dormant opt-in behavior to default trading-system behavior.
- Did not edit `.env` values in this task.
- Did not change broker routes, risk bypasses, order submit, mainnet policy, or runtime process.

## Files Changed

- `engine/execute/execution/exit_profile.py`
- `tests/test_exit_profile.py`
- `docs/superpowers/plans/2026-06-16-system-cleanup.md`
- `pipeline/results/session_20260617_exit_profile_default_system.md`

## Implementation

- Added a RED test proving that `CRYPTO_EXIT_PROFILE_ENABLED` absent should still apply the engine/style profile.
- Changed `is_exit_profile_enabled()` to default ON.
- Kept explicit env OFF as rollback/diagnostic behavior only.
- Updated module wording from opt-in to default-system behavior.

## Evidence

- RED command:
  - `python3 -m pytest tests/test_exit_profile.py::test_profile_default_on_without_env -q`
  - Failed before implementation: `resolve_chandelier_mult("Scalp1m", "scalp", 3.0)` returned `3.0` instead of `1.75`.
- After implementation, env surface report classifies `CRYPTO_EXIT_PROFILE_ENABLED` as:
  - bucket: `system_default`
  - in env: `False`
  - default state: `true`
  - usage count: 1

## Verification

Passed:

- `python3 -m pytest tests/test_exit_profile.py tests/test_extend_horizon_trade_style_enum.py -q`
- `python3 -m py_compile engine/execute/execution/exit_profile.py tests/test_exit_profile.py`
- `python3 -m pytest tests/test_exit_profile.py tests/test_extend_horizon_trade_style_enum.py tests/test_crypto_env_governance.py -q`
- `python3 -m py_compile engine/execute/execution/exit_profile.py tests/test_exit_profile.py engine/infra/ops/crypto_env_governance.py tests/test_crypto_env_governance.py`
- `python3 scripts/safety_invariant_check.py --paths engine/execute/execution/exit_profile.py tests/test_exit_profile.py engine/infra/ops/crypto_env_governance.py tests/test_crypto_env_governance.py docs/superpowers/plans/2026-06-16-system-cleanup.md pipeline/results/session_20260617_exit_profile_default_system.md`
- `python3 scripts/aibrain_validate_state.py`
- `python3 scripts/aibrain_manifest.py --verify`
- `git diff --check -- engine/execute/execution/exit_profile.py tests/test_exit_profile.py docs/superpowers/plans/2026-06-16-system-cleanup.md pipeline/results/session_20260617_exit_profile_default_system.md`

## Deferred

- `CRYPTO_SLIPPAGE_WALK_ENABLED` was inspected but not changed in this slice because current search found no runtime
  consumer outside its own module/tests. Defaulting it ON now would not integrate it into the trading system.

## Rollback

- Set `CRYPTO_EXIT_PROFILE_ENABLED=0` in `.env` and restart the bot, or revert this session's code/test/doc changes.
