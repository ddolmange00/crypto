# Session Result — A2 Tick Size Normalization

1. Work goal:
- Normalize IMP-A2 Binance virtual LIMIT and exchange-native protective STOP/TP prices to Binance `PRICE_FILTER.tickSize` without adding any live/mainnet order path.

2. Changed files:
- `engine/execute/execution/binance_virtual.py`
- `engine/execute/execution/binance_filters.py`
- `engine/observe/scanner/binance_live_client.py`
- `tests/test_imp_a2_limit_and_native_protection.py`
- `tests/test_binance_stale_meta.py`
- `pipeline/results/session_20260525_1031_a2_tick_size_normalization.md`

3. Summary:
- Researcher pass inspected `PHASE_STATUS.md`, A2 registry/test evidence, `binance_virtual.py`, `binance_filters.py`, `BinanceLiveClient.get_symbol_filters()`, and A2 tests.
- Coder pass added `PRICE_FILTER.tickSize` parsing to `BinanceLiveClient.get_symbol_filters()`.
- Coder pass added `BinanceFuturesVirtualBroker._get_symbol_filter_values()` so execution uses live filter values when available and static `config.universe` fallback for `step_size`, `tick_size`, and `min_notional`.
- LIMIT order price now normalizes to tick size before submission: BUY floors to avoid paying above requested price; SELL ceils to avoid selling below requested price.
- Native protective `STOP_MARKET` / `TAKE_PROFIT_MARKET` stopPrice now normalizes directionally:
  - LONG SL: ceil, so risk is not widened.
  - LONG TP: floor, so TP is not made more ambitious.
  - SHORT SL: floor, so risk is not widened.
  - SHORT TP: ceil, so TP is not made more ambitious.
- Successful native protective order placement now syncs local `position.stop_loss` / `position.take_profit_1` to the normalized exchange price and persists metadata.
- Execution/Safety pass removed the mainnet default from `engine/execute/execution/binance_filters.py` by switching its default base URL to `BINANCE_VIRTUAL_BASE_URL`.

4. Tests run and result:
- `python3 -m py_compile engine/execute/execution/binance_virtual.py engine/execute/execution/binance_filters.py engine/observe/scanner/binance_live_client.py tests/test_imp_a2_limit_and_native_protection.py tests/test_binance_stale_meta.py` — PASS
- `python3 -m pytest tests/test_imp_a2_limit_and_native_protection.py tests/test_binance_stale_meta.py -q` — 36 PASS
- `python3 -m pytest tests/test_imp_a2_limit_and_native_protection.py tests/test_binance_stale_meta.py tests/test_settings.py -q` — 58 PASS
- `python3 -m pytest tests/test_command_smoke_2026_05_18.py tests/test_settings.py tests/test_executor_exit_integration.py tests/test_imp100_position_reconcile.py tests/test_imp_a2_limit_and_native_protection.py -q` — 80 PASS
- `python3 scripts/safety_invariant_check.py --paths engine/execute/execution/binance_virtual.py engine/execute/execution/binance_filters.py tests/test_imp_a2_limit_and_native_protection.py` — PASS
- `python3 scripts/safety_invariant_check.py --paths engine/execute/execution/binance_virtual.py engine/execute/execution/binance_filters.py engine/observe/scanner/binance_live_client.py tests/test_imp_a2_limit_and_native_protection.py tests/test_binance_stale_meta.py` — WARNING only: existing public market-data URL in `engine/observe/scanner/binance_live_client.py`; 0 errors.
- `python3 -m pytest tests/ --ignore=tests/test_bot_multi_symbol_cycle.py -q` — exit 0; collected runnable test count under this filter: 1917.

5. Checks before next task:
- Scanner public data still contains `https://fapi.binance.com`; this is not an order/signing path and pre-existed, but the safety script flags the string as a warning when that file is included.
- A2 native protection remains default OFF behind `CRYPTO_EXCHANGE_NATIVE_PROTECTION_ENABLED=0`; LIMIT remains default OFF behind `CRYPTO_LIMIT_ORDER_ENABLED=0`.
- `tests/test_bot_multi_symbol_cycle.py` remains excluded from the full regression command, matching the current project baseline.

6. Phase impact:
- No `PHASE_STATUS.md` status was changed. This strengthens Phase 5 exchange-native protective order sync evidence but does not complete Phase 5-A by itself.
- Runtime target remains `binance_virtual`; Binance mainnet order endpoints remain blocked by `ALLOWED_BINANCE_VIRTUAL_BASE_URLS`.

7. Ideas found:
- None net-new.

8. Applied now:
- Direction-safe tick-size normalization for LIMIT and native protective order prices.
- Local metadata sync to normalized native protective order prices after successful protective placement.
- Execution filter default base URL aligned to `BINANCE_VIRTUAL_BASE_URL`.

9. Deferred to phase:
- Phase 2-D liquidation hard check.
- C2/C3 wording or actual runtime connection correction.
- Broader scanner public-data endpoint policy cleanup, if 대표님 wants safety script warnings reduced beyond execution/order paths.

10. Blocked items requiring 대표님 decision:
- None.
