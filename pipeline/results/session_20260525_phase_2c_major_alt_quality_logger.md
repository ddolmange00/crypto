# Session Result - Phase 2-C Major-Alt Quality Logger

## Work goal

Implement Phase 2-C so `ETHUSDT`, `SOLUSDT`, `XRPUSDT`, and `BNBUSDT`
persist per-symbol quality fields for later threshold divergence review.

## Changed files

- `engine/learn/review/trade_logger.py`: added Phase 2-C major-alt quality schema fields, close outcome fields, and partial-close-safe pairing.
- `engine/execute/execution/executor.py`: extracts entry spread and volatility metadata from the execution snapshot and passes entry slippage/reason to `TradeLogger`.
- `engine/execute/execution/position_monitor.py`: updates MFE/MAE before exit checks and passes exit reason/slippage to `TradeLogger`.
- `tests/test_trade_logger.py`: added schema coverage for all four major-alt symbols and partial-close tracking.
- `tests/test_imp064a_signal_attribution.py`: verifies monitor exit reason, slippage, and pre-exit mark update.
- `pipeline/improvements/PHASE_STATUS.md`: marked Phase 2-C done and advanced the immediate next task to Phase 2-D.

## Summary

Major-alt close records now carry `quality_schema=major_alt_quality_v1`,
`quality_symbol`, `symbol_tier`, `spread_bps`, entry/exit slippage, volatility
ATR percent/zone, entry/exit reason, MFE/MAE, `pnl_pct`, `outcome`, and
`r_multiple` where available.

Partial TP1 closes no longer mark the opener as fully paired or delete open
MFE/MAE tracking. The final full close still pairs the opener and closes the
tracking state.

## Tests run and result

- Command: `python3 -m py_compile engine/learn/review/trade_logger.py engine/execute/execution/executor.py engine/execute/execution/position_monitor.py`
- Result: passed.
- Command: `python3 -m pytest tests/test_trade_logger.py tests/test_imp064a_signal_attribution.py tests/test_position_monitor.py tests/test_tier_policy_resolver.py -q`
- Result: passed, 52 tests.

## Remaining concerns

- Phase 2-D small-alt event-momentum hard gate remains pending.
- Phase 2-E small-alt promotion workflow remains pending.
- Phase 3-A same/opposite signal score cache remains pending and is outside this logger change.

## Checks before next task

- Start from `pipeline/improvements/PHASE_STATUS.md`.
- For Phase 2-D inspect existing `alt_gate` / `alt_score` code and current tests before adding a parallel gate.
- Keep Binance mainnet/live blocked and runtime target `binance_virtual`.

## Phase impact

- Phase affected: Phase 2.
- Status change: Phase 2-C moved from NEXT to DONE; Phase 2-D moved to NEXT.
- Evidence: persisted logger schema tests cover `ETHUSDT`, `SOLUSDT`, `XRPUSDT`, and `BNBUSDT`.

## Ideas found

- Monitor-side mark updates are needed before exit checks because bot-level mark updates run after the monitor loop and can miss the final SL/TP excursion.
- Partial closes need different pairing semantics from final closes or the final outcome record loses its opener.

## Applied now

- Added major-alt quality schema fields.
- Added executor snapshot metadata extraction.
- Added monitor exit reason/slippage wiring.
- Fixed partial-close pairing/tracking behavior.

## Deferred to phase

- Deferred idea: small-alt event-momentum hard gate.
- Target Phase: Phase 2-D.
- Reason for deferral: separate gate behavior with separate rejection tests.

## Safety confirmation

- Binance mainnet/live order path added or enabled: `no`
- Risk gate bypass added: `no`
- Stock-side behavior changed: `no`
