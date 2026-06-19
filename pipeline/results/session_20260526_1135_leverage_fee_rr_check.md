# Session Result - Leverage Fee and RR Check

## Priority Snapshot

- **✅ 완료/정상:** Verified execution accounting charges futures fees on notional only, without multiplying quantity/PnL by leverage.
- **⚠️ 중요 문제/리스크:** Runtime and trade-log R calculations are gross price-distance R. They do not deduct fee/slippage and do not expose the leverage-scaled cost burden when results are read as margin/ROE performance.
- **확인된 한계와 개선방안:** The current code is exchange-fee correct, but decision/reporting metrics are not leverage-cost-aware. Phase 3 should add a shared fee/slippage-aware R and BE buffer utility; Phase 4/6 analytics should label both notional-return and margin-return metrics before any tuning or promotion.
- **⛔ 차단/대표님 결정 필요:** None for this read-only check. Changing runtime thresholds or BE behavior remains a separate implementation task.
- **➡️ 다음 단계:** Patch BE/TP1-after-BE and outcome analytics to use net R or margin-cost-aware companion metrics, then test 3x/10x examples explicitly.

1. Work goal:
   - Check whether RR and related cost calculations account for leverage-dependent fee burden, especially 3x versus 10x positions.

2. Files inspected:
   - `pipeline/improvements/PHASE_STATUS.md`
   - `config/settings.py`
   - `engine/execute/execution/binance_virtual.py`
   - `engine/execute/execution/executor.py`
   - `engine/risk/risk/risk_engine.py`
   - `engine/execute/execution/entry_distance_floor.py`
   - `engine/execute/execution/breakeven_r.py`
   - `engine/learn/review/trade_logger.py`
   - `engine/infra/backtest/simulator.py`
   - `engine/learn/review/shadow_runner.py`
   - `scripts/llm_entry_param_analytics.py`
   - `tests/test_entry_distance_floor.py`
   - `tests/test_imp061_breakeven_r.py`
   - `tests/test_trade_logger.py`

3. Files changed:
   - `pipeline/results/session_20260526_1135_leverage_fee_rr_check.md`

4. Summary:
   - `BinanceFuturesVirtualBroker._build_fill()` computes fee as `quantity * price * fee_rate`. This is correct for exchange notional fee accounting; leverage should not be multiplied into the order fee formula.
   - Local cash balance updates subtract actual absolute fee on entry and exit, so cash accounting is not ignoring fees.
   - `Executor._position_size()` and `RiskEngine` scale notional caps by leverage and use margin (`notional/leverage`) for single-symbol concentration checks.
   - `entry_distance_floor` computes round-trip cost as `2 * fee_rate + 2 * slippage_pct`. With defaults this is 0.10% of notional/price, then SL/TP floors are derived from that price-distance cost.
   - `entry_distance_floor` does not read signal/request leverage and does not convert that 0.10% notional cost into margin/ROE cost. At 3x, default fee+slippage cost is 0.30% of margin; at 10x it is 1.00% of margin.
   - `breakeven_r.compute_r_multiple()` is gross price-distance R only. It ignores fees, slippage, leverage, and margin denominator.
   - `trade_logger._compute_r_multiple()` is also gross price-distance R only. It ignores fees/slippage, even though `_compute_pnl_pct()` deducts absolute fees.
   - `trade_logger._compute_pnl_pct()` returns net PnL divided by entry notional, not by margin. Therefore current `pnl_pct` is notional-return percent, not leveraged ROE/margin-return percent.
   - Backtest simulator `ClosedTrade.pnl_r` deducts fees in the numerator (`pnl_usdt / initial_risk_usdt`), so backtest R is more fee-aware than runtime trade-log R. It still uses notional fee accounting, not margin-return labeling.
   - Shadow runner `would_pnl_pct` ignores fees, slippage, and leverage.

5. Concrete default-cost comparison:
   - `fee_rate=0.0004`, `slippage_bps=1.0`.
   - Round-trip fee only: 0.08% of notional.
   - Round-trip fee plus two-sided slippage model: 0.10% of notional.
   - Equivalent margin cost:
     - 3x: 0.24% fee-only, 0.30% fee+slippage.
     - 10x: 0.80% fee-only, 1.00% fee+slippage.

6. Tests and commands run:
   - `rg` scans across `engine`, `scripts`, `tests`, `bot.py`, and Phase docs for fee/leverage/R/RR paths - PASS.
   - `sed`/`nl` inspections for the files listed above - PASS.
   - Custom read-only cost calculation for 3x and 10x default fee/slippage - PASS.

7. Risk/safety checks:
   - No runtime process was started, stopped, restarted, or unblocked.
   - No `.env`, credential, API key, endpoint, broker URL, order path, risk gate, or kill switch value was changed.
   - No Binance network/API call was required.
   - Mainnet/live execution remains blocked.

8. Phase impact:
   - Phase 3 remains ACTIVE/PARTIAL.
   - This check adds a Phase 3 implementation target: fee/slippage-aware BE and runtime outcome R.
   - Phase 4/6 strategy evaluation should avoid using current gross `r_multiple` as promotion evidence without a net-R or cost-aware companion metric.

9. Ideas found:
   - Add a shared cost utility that returns:
     - notional round-trip cost percent,
     - margin round-trip cost percent for a given leverage,
     - fee/slippage buffer price distance,
     - net R after fee/slippage.
   - Add analytics output fields such as `gross_r_multiple`, `net_r_multiple`, `pnl_pct_notional`, and `pnl_pct_margin`.

10. Applied now:
   - Completed read-only verification and saved this session result.

11. Deferred to phase:
   - Phase 3: use the shared cost utility in BE-R and TP1-after-BE so SL moves to fee/slippage-protected profit, not exact entry.
   - Phase 3: update runtime trade outcome logging/analytics so cost-aware R is available.
   - Phase 4/6: use net R and explicit notional-vs-margin return labels in candidate/backtest/policy reports before promotion or tuning.

12. Blocked items requiring 대표님 decision:
   - None for this check.
