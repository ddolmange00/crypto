# 2026-06-16 — Market/Entry Env Cleanup

## Scope

- Target: 시장 파악 및 진입 시스템의 env 토글 잔재, 잘못된 참조, record-only 관측 배선 정리.
- System path inspected: `MarketSnapshot -> signal/entry context -> scenario/pullback watcher -> Executor -> RiskGate -> broker`.
- Safety boundary: no mainnet/live order path added; no risk/kill/duplicate bypass; `.env` secret values not reported.

## Applied Now

1. `CRYPTO_PULLBACK_QUEUE_ENABLED` absorbed into system default.
   - `engine/execute/execution/pullback_queue.py` now defaults ON for journal-only queue observation.
   - Explicit rollback remains `CRYPTO_PULLBACK_QUEUE_ENABLED=0`.
   - No order path exists in `pullback_queue.evaluate_pass`; it returns outcomes only.

2. `CRYPTO_SCENARIO_COORD_OBSERVE` absorbed into system default.
   - `engine/execute/execution/base.py` now defaults ON for structure-coordinate transport.
   - The coordinates are metadata on `OrderRequest`/`Position`; no SL/TP/order/risk consumer was found in the inspected paths.
   - Explicit rollback remains `CRYPTO_SCENARIO_COORD_OBSERVE=0`.

3. Active `.env` market/entry surface pruned.
   - Removed active lines:
     - `CRYPTO_PULLBACK_QUEUE_ENABLED`
     - `CRYPTO_SCENARIO_COORD_OBSERVE`
     - `CRYPTO_SCENARIO_PROB_OBSERVE_ENABLED`
   - Backup: `/Users/ljm/CRYPTO_PROJECT_PRIVATE_ARCHIVE/env_market_entry_prune_20260616_135929/.env.before_market_entry_prune`
   - Backup sha256: `625415f27606d1c393d8be5a59d7af6624f8237dd8bf5d945b472137f7587111`

4. Env governance strengthened.
   - `engine/infra/ops/crypto_env_governance.py` now rejects the removed system-default observe keys if they reappear in active `.env`.
   - `tests/test_crypto_env_governance.py` covers `CRYPTO_MFE_PATH_OBSERVER_ENABLED`, `CRYPTO_PULLBACK_QUEUE_ENABLED`, `CRYPTO_SCENARIO_COORD_OBSERVE`, and `CRYPTO_SCENARIO_PROB_OBSERVE_ENABLED` as disallowed env-surface keys.

5. Stale references corrected.
   - `bot.py` `_maybe_scenario_pass` docstring now states the real B5 contract: live bot provides `fire_fn`, so ENTER paths call `executor.execute_signal` through full gates.
   - `scripts/analyze_mfe_path.py` no longer tells operators to enable `CRYPTO_MFE_PATH_OBSERVER_ENABLED=1`; observer is default ON.
   - Tests no longer set removed scenario entry/execute env toggles just to exercise the single zone-entry algorithm.

## Independent Review

- Sub-agent: `Descartes` read-only Execution/Safety review.
- S0: none found.
- S1 accepted: `scenario_queue` is not record-only in live bot despite stale docstring language. Fixed `bot.py` docstring to match real code.
- Confirmed record-only:
  - `pullback_queue`
  - `scenario_coord_observe`
- Confirmed gated execution:
  - `scenario_queue` fires only through `executor.execute_signal`, then duplicate/risk/kill gates and configured paper/binance_virtual broker.

## Verification

- RED observed before code change:
  - `tests/test_scenario_coord_transport.py::test_flag_default_on_with_explicit_opt_out`
  - `tests/test_pullback_queue.py::test_default_on_observes_without_orders`
  - `tests/test_crypto_env_governance.py::test_env_governance_rejects_system_default_observe_toggles`
- GREEN:
  - `python3 -m pytest tests/test_scenario_coord_transport.py tests/test_pullback_queue.py tests/test_crypto_env_governance.py tests/test_scenario_queue.py tests/test_scenario_cohort.py tests/test_bot_scenario_pass.py tests/test_zone_scenario.py tests/test_analyze_mfe_path.py -q`
  - Result: 131 passed.
- Compile:
  - `python3 -m py_compile bot.py engine/execute/execution/base.py engine/execute/execution/pullback_queue.py engine/execute/execution/executor.py engine/execute/execution/scenario_queue.py engine/infra/ops/crypto_env_governance.py scripts/analyze_mfe_path.py tests/test_scenario_coord_transport.py tests/test_pullback_queue.py tests/test_crypto_env_governance.py tests/test_scenario_queue.py tests/test_scenario_cohort.py tests/test_bot_scenario_pass.py tests/test_zone_scenario.py`
  - Result: exit 0.
- Safety:
  - `python3 scripts/safety_invariant_check.py --json`
  - Result: `[]`.
- Prompt:
  - `python3 scripts/prompt_drift_audit.py`
  - Result: `prompt drift audit: PASS`.
- Whitespace:
  - `git diff --check -- .env bot.py engine/execute/execution/base.py engine/execute/execution/pullback_queue.py engine/execute/execution/executor.py engine/execute/execution/scenario_queue.py engine/infra/ops/crypto_env_governance.py scripts/analyze_mfe_path.py tests/test_scenario_coord_transport.py tests/test_pullback_queue.py tests/test_crypto_env_governance.py tests/test_scenario_queue.py tests/test_scenario_cohort.py tests/test_bot_scenario_pass.py tests/test_zone_scenario.py`
  - Result: exit 0.
- Env governance:
  - Active `.env` CRYPTO key count: 154.
  - `find_disallowed_crypto_env_keys(.env)`: `[]`.

## Pre-existing Issues

- `python3 scripts/aibrain_validate_state.py` still fails with 12 backlog/status invariant issues in `AB-0006`, `AB-0025`, `AB-0032`, `AB-0033`, and generated `STATUS` drift.
- `python3 scripts/aibrain_manifest.py --verify` passes.
- These failures existed before this market/entry cleanup in the current session and were not mixed into this execution-path change.

## Rollback

- Code/test/docs rollback: revert this session diff.
- `.env` rollback: restore `/Users/ljm/CRYPTO_PROJECT_PRIVATE_ARCHIVE/env_market_entry_prune_20260616_135929/.env.before_market_entry_prune`.
- Targeted behavior rollback without full restore:
  - set `CRYPTO_PULLBACK_QUEUE_ENABLED=0` to disable pullback queue observation.
  - set `CRYPTO_SCENARIO_COORD_OBSERVE=0` to disable structural-coordinate metadata transport.
