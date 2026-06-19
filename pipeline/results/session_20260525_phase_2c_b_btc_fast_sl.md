# Session Result — Phase 2C-B BTC Fast SL / Regime Response

## Work goal

Implement Phase 2C-B so BTC has an explicit fast stop-loss tightening policy for regime-change response.

## Changed files

- `engine/execute/execution/btc_fast_sl.py`: new BTC-only fast SL policy module.
- `engine/execute/execution/position_monitor.py`: added a pre-SL-check hook that applies BTC fast SL without submitting orders.
- `tests/test_btc_fast_sl.py`: new unit tests for disabled default, long/short tightening, non-BTC ignore, and no-widen behavior.
- `tests/test_position_monitor.py`: added integration coverage for BTC fast SL inside `PositionMonitor`.
- `.env`: added default-off BTC fast SL operating comments and example toggle lines.
- `pipeline/improvements/PHASE_STATUS.md`: marked Phase 2C-B done and moved next candidate to Phase 2C-C.
- `pipeline/improvements/REGISTRY.md`: recorded implementation evidence and next work.

## Summary

Phase 2C-B is complete. BTC now has a default-off fast SL policy:

- Enable with `CRYPTO_BTC_FAST_SL_ENABLED=1`.
- Tightens only `BTCUSDT`.
- Triggers on a regime-change flag (`regime_changed`, `regime_change_detected`, `risk_regime_changed`, or `_btc_fast_regime_change`) or an early favorable R move.
- Uses `CRYPTO_BTC_FAST_SL_ATR_MULT` default `0.80`.
- Uses `CRYPTO_BTC_FAST_SL_TRIGGER_R` default `0.30`.
- Never widens SL.
- Does not submit broker orders. It only adjusts the local position SL, so actual exits still go through the existing monitor close path and risk-gated reduce-only order helpers.
- `.env` keeps this feature commented out with an explicit note that it is a rule-based safety helper, not the LLM SL manager. LLM-driven SL changes remain available through `TIGHTEN_SL` / `TRAIL_*`.

## Tests run and result

- `python3 -m py_compile engine/infra/policy/tier_policy_resolver.py engine/learn/ai_native/action_executor.py engine/execute/execution/btc_fast_sl.py engine/execute/execution/position_monitor.py` — PASS.
- `python3 -m pytest tests/test_tier_policy_resolver.py tests/test_imp203_action_executor.py tests/test_btc_fast_sl.py tests/test_position_monitor.py tests/test_executor_exit_integration.py -q` — 76 PASS.

## Remaining concerns

- This is a local SL policy. It does not yet synchronize an exchange-native protective stop on Binance Futures testnet.
- Regime-change flags are supported as position attributes, but upstream scenario/regime code does not yet supply a standard field into open positions.
- Phase 2C overall remains active.

## Checks before next task

- Start Phase 2C-C: major-alt per-symbol quality logger for `ETHUSDT`, `SOLUSDT`, `XRPUSDT`, and `BNBUSDT`.
- Inspect existing trade logger, action journal, and market snapshot fields before adding a new quality log path.
- Keep Binance mainnet blocked and runtime target `binance_virtual`.

## Phase impact

- Phase affected: Phase 2C.
- Status change: Phase 2C-B `DONE`; Phase 2C remains `ACTIVE`.
- Next candidate: Phase 2C-C.

## Ideas found

- Standardize a single regime-change flag from AI Native scenario/regime analysis into position metadata.
- Record BTC fast SL trigger events into the same quality log that Phase 2C-C will add, so MFE/MAE and post-tighten outcomes can be reviewed.
- Add exchange-native protective stop synchronization for Binance Futures testnet after local policy behavior is verified.

## Applied now

- Added default-off BTC fast SL policy.
- Added PositionMonitor hook before normal SL hit checks.
- Preserved existing broker/risk execution path by not submitting orders from the fast SL module.
- Added unit and integration tests.
- Added `.env` comments explaining default OFF behavior, the non-LLM nature of this helper, and the separate LLM SL adjustment path.

## Deferred to phase

- Deferred idea: exchange-native protective stop synchronization.
- Target Phase: later execution hardening after Phase 2C local policy verification.
- Reason: requires Binance Futures testnet order behavior, reduce-only, and reconciliation proof.

- Deferred idea: standardized regime-change metadata feed.
- Target Phase: Phase 3 or AI Native operational verification.
- Reason: upstream scenario/regime state should be normalized before wiring into positions.

- Deferred idea: fast SL event outcome analytics.
- Target Phase: Phase 2C-C.
- Reason: should share the major-alt quality logger/event schema instead of creating another log format.

## Safety confirmation

- Binance mainnet/live order path added or enabled: `no`
- Risk gate bypass added: `no`
- Stock-side behavior changed: `no`
