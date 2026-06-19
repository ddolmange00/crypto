# Session Result - BTC SL Alert Check

1. Work goal:
   - Verify the BTCUSDT stop-loss alert that fired around 2026-05-25 22:09 KST.
   - Separate hard SL trigger, LLM action, trade-log outcome, and ledger/state consistency.

2. Files inspected:
   - `/tmp/cryptobot.out`
   - `data/trade_log.json`
   - `data/positions_binance_virtual.json`
   - `data/state/position_state.json`
   - `data/ai_native_actions.jsonl`
   - `bot.py`
   - `engine/execute/execution/position_monitor.py`
   - `engine/learn/review/trade_logger.py`
   - `tests/test_trade_logger.py`
   - `tests/test_imp064a_signal_attribution.py`
   - `tests/test_executor_exit_integration.py`

3. Files changed:
   - `engine/learn/review/trade_logger.py`
   - `bot.py`
   - `tests/test_trade_logger.py`
   - `pipeline/results/session_20260525_2215_btc_sl_alert_check.md`

4. Summary of implementation:
   - Verified the alert was a real `HARD_SL_HIT` path from `PositionMonitor`.
   - The BTCUSDT long entered at 2026-05-25 22:05:58 KST, entry 77379.0, qty 0.076, initial SL 77356.8006.
   - BE-R moved SL to entry at 2026-05-25 22:07:11 KST: `SL=77379.0000`.
   - SL fired at 2026-05-25 22:09:28 KST when monitor mark was 77377.3641 and BE SL was 77379.0000.
   - Trade log close fill was 77397.7, so gross price movement was positive, but round-trip fees exceeded gross PnL.
   - Gross PnL was +1.4212 USDT, fees were 4.70521168 USDT, and net was -3.28401168 USDT (`pnl_pct=-0.0558`).
   - Latest AI-Native BTC action before the close was `HOLD` at 22:07:04 KST; no AI management action caused the close.
   - Fixed BTC and non-major-alt close records so future `exit_reason` values such as `HARD_SL_HIT` persist in `trade_log`.
   - Fixed misleading state cleanup logging so SL closes no longer also log `PositionStateStore remove (TP)`.

5. Tests run:
   - `python3 -m py_compile bot.py engine/learn/review/trade_logger.py tests/test_trade_logger.py`
   - `python3 -m pytest tests/test_trade_logger.py tests/test_imp064a_signal_attribution.py tests/test_executor_exit_integration.py -q`
   - `python3 scripts/safety_invariant_check.py --paths bot.py engine/learn/review/trade_logger.py tests/test_trade_logger.py`
   - `python3 scripts/crypto_ledger_audit.py --json`
   - `python3 scripts/prompt_drift_audit.py`
   - trailing whitespace check on changed files
   - conflict-marker check on changed files

6. Exact test results:
   - `py_compile`: PASS
   - `pytest`: `32 passed`
   - `safety_invariant_check`: PASS
   - `crypto_ledger_audit`: PASS; open_positions=0, position_state_records=0, orphan_position=0, stale_position=0, duplicate_active_position=0, mode_mismatch=0, size_mismatch=0
   - `prompt_drift_audit`: PASS
   - trailing whitespace check: PASS
   - conflict-marker check: PASS

7. Risk/safety checks:
   - No mainnet/live execution path added.
   - No `.env`, secret, credential, or API key value changed.
   - Exit behavior remains reduce-only through existing `PositionMonitor._close_full` path.
   - Historical trade log rows were not rewritten; the code fix applies to future close records.

8. Checks before next task:
   - If another BTC SL alert appears, verify the new close row now includes `exit_reason=HARD_SL_HIT`.
   - Monitor very tight scalp exits because fee drag can turn small gross wins into net losses.

9. Phase impact:
   - No Phase status advanced. This was an operational verification and traceability fix supporting Phase 3/5 evidence quality.

10. Ideas found:
   - None unresolved.

11. Applied now:
   - Persist close `exit_reason` for BTC and all non-major-alt symbols.
   - Prevent SL-triggered closes from also being logged as TP state cleanup.
   - Added BTC regression coverage for `exit_reason` persistence.

12. Deferred items and target Phase:
   - None.

13. Blocked items requiring 대표님 decision:
   - None.

## Follow-up correction - BE SL exit reason

1. Work goal:
   - Correct the misleading `HARD_SL_HIT` reason for stops that fire after SL has moved to breakeven.

2. Files inspected:
   - `engine/execute/execution/position_monitor.py`
   - `engine/execute/execution/breakeven_r.py`
   - `engine/execute/execution/base.py`
   - `tests/test_imp064a_signal_attribution.py`

3. Files changed:
   - `engine/execute/execution/position_monitor.py`
   - `tests/test_imp064a_signal_attribution.py`
   - `pipeline/results/session_20260525_2215_btc_sl_alert_check.md`

4. Summary:
   - Confirmed 대표님's point: the old behavior was mechanically valid but semantically misleading.
   - Added stop-exit classification:
     - `BREAKEVEN_SL_HIT` when stop loss is at entry.
     - `TRAILING_SL_HIT` when stop loss is beyond entry in a favorable direction.
     - `HARD_SL_HIT` only when stop loss is still on the loss side.
   - The LLM exit sanity hook and trade logger now receive the classified reason.
   - Added regression coverage for a breakeven stop close.

5. Tests run and result:
   - `python3 -m py_compile engine/execute/execution/position_monitor.py tests/test_imp064a_signal_attribution.py`: PASS
   - `python3 -m pytest tests/test_imp064a_signal_attribution.py tests/test_trade_logger.py tests/test_executor_exit_integration.py tests/test_llm_async_check.py -q`: `44 passed`
   - `python3 scripts/safety_invariant_check.py --paths engine/execute/execution/position_monitor.py tests/test_imp064a_signal_attribution.py`: PASS
   - trailing whitespace check: PASS
   - conflict-marker check: PASS

6. Phase impact:
   - No Phase status advanced. This improves Phase 3/5 exit attribution quality.
