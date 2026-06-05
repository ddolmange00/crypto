# Session Result — B1/B2/B3 Runtime Registration

1. Work goal:
- Register IMP-B1 KeltnerRSI, IMP-B2 Scalp1mAlma, and IMP-B3 LiquidityGap signal engines in runtime while preserving default-OFF behavior and existing preset filtering.

2. Changed files:
- `bot.py`
- `utils/llm_async_check.py`
- `tests/test_b1_b2_b3_runtime_registration.py`
- `tests/test_llm_async_check.py`
- `tests/test_llm_executor_integration.py`
- `pipeline/results/session_20260525_1022_b1_b2_b3_runtime_registration.md`

3. Summary:
- Added `bot._build_optional_signal_engines_from_env()` to instantiate B1/B2/B3 engines only when their independent env flags are enabled.
- Added `bot._append_optional_signal_engines()` so optional IMP-B engines are appended after `ACTIVE_PRESET` / per-symbol preset filtering without changing default preset behavior.
- Registered optional IMP-B engines in `_run_scan_once()` and preserved second-entry meta-engine attachment for optional runtime engines.
- Registered `Scalp1mAlmaSignalEngine` in the WS kline scalp consumer; it remains inert unless `CRYPTO_ALMA_STOCH_ENABLED=1`.
- During full regression, found and fixed a pre-existing LLM test-order risk: `utils.llm_async_check` cached entry/exit env flags at import time, so tests or runtime code importing under disabled env could keep blocking exit sanity disabled even after env re-enable. Entry/exit helper checks now read env dynamically through `is_entry_post_check_enabled()` / `is_exit_sanity_enabled()`.

4. Tests run and result:
- `python3 -m py_compile bot.py tests/test_b1_b2_b3_runtime_registration.py` — PASS
- `python3 -m pytest tests/test_b1_b2_b3_runtime_registration.py tests/test_imp_b1_keltner_rsi_signal.py tests/test_imp_b2_alma_stoch_signal.py tests/test_imp_b3_liquidity_gap_signal.py -q` — 37 PASS
- `python3 -m pytest tests/test_command_smoke_2026_05_18.py tests/test_engine_presets.py tests/test_multi_tf_confluence.py -q` — 29 PASS
- `python3 scripts/safety_invariant_check.py --paths bot.py tests/test_b1_b2_b3_runtime_registration.py` — PASS
- Initial full regression: `python3 -m pytest tests/ --ignore=tests/test_bot_multi_symbol_cycle.py -q` — FAILED in `tests/test_llm_exit_sanity_integration.py` due `utils.llm_async_check` import-time env cache.
- After cache fix: `python3 -m py_compile bot.py utils/llm_async_check.py tests/test_b1_b2_b3_runtime_registration.py tests/test_llm_async_check.py tests/test_llm_executor_integration.py tests/test_llm_exit_sanity_integration.py` — PASS
- `python3 -m pytest tests/test_b1_b2_b3_runtime_registration.py tests/test_imp_b1_keltner_rsi_signal.py tests/test_imp_b2_alma_stoch_signal.py tests/test_imp_b3_liquidity_gap_signal.py tests/test_llm_async_check.py tests/test_llm_executor_integration.py tests/test_llm_exit_sanity_integration.py -q` — 61 PASS
- `python3 scripts/safety_invariant_check.py --paths bot.py utils/llm_async_check.py tests/test_b1_b2_b3_runtime_registration.py tests/test_llm_async_check.py tests/test_llm_executor_integration.py` — PASS
- Final full regression: `python3 -m pytest tests/ --ignore=tests/test_bot_multi_symbol_cycle.py -q` — exit 0; collected runnable test count under this filter: 1913.

5. Checks before next task:
- B1/B2/B3 are now runtime-registered, but still default OFF. Enable only through:
  - `CRYPTO_KELTNER_RSI_ENABLED=1`
  - `CRYPTO_ALMA_STOCH_ENABLED=1`
  - `CRYPTO_LIQUIDITY_GAP_ENABLED=1`
- `tests/test_bot_multi_symbol_cycle.py` remains excluded from the full regression command, matching the prior review baseline.
- A2 tick-size normalization, Phase 2-D liquidation hard check, and C2/C3 wording/runtime connection are still separate follow-up items.

6. Phase impact:
- No `PHASE_STATUS.md` status was changed. This session fixes a verified runtime registration gap for already default-OFF IMP-B1/B2/B3 code.
- Runtime target boundary remains `binance_virtual`; no mainnet/live order path was added.

7. Ideas found:
- None net-new.

8. Applied now:
- Optional IMP-B runtime registration after preset filtering.
- WS kline consumer registration for ALMA 1m scalp path.
- Dynamic env evaluation for LLM async entry/exit helpers to remove import-order dependent behavior.

9. Deferred to phase:
- A2 tick-size normalization for exchange-native STOP/TP.
- Phase 2-D explicit liquidation hard check.
- C2/C3 wording or actual runtime connection correction.

10. Blocked items requiring 대표님 decision:
- None.
