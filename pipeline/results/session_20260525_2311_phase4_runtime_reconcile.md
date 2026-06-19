# Session 2026-05-25 23:11 KST - Phase 4 Enriched Validation and Runtime Reconcile

1. Work goal:
Continue remaining Phase 4 work by completing enriched historical validation for candidate algorithms, then resolve any runtime/ledger risks discovered during verification.

2. Files inspected:
- `AGENTS.md`
- `pipeline/improvements/PHASE_STATUS.md`
- `pipeline/improvements/ALGORITHM_CANDIDATES.md`
- `pipeline/results/session_20260525_2251_phase4_enriched_validation.md`
- `engine/infra/backtest/simulator.py`
- `engine/infra/backtest/enriched_data_loader.py`
- `backtest.py`
- `scripts/nightly_backtest.py`
- `scripts/algorithm_candidate_lab.py`
- `scripts/collect_enriched_history.py`
- `bot.py`
- `engine/execute/execution/binance_virtual.py`
- `engine/execute/execution/position_monitor.py`
- `engine/infra/state/position_state.py`
- `scripts/crypto_ledger_audit.py`
- `scripts/ai_native_shadow_readiness.py`
- `data/positions_binance_virtual.json`
- `data/state/position_state.json`
- `/tmp/cryptobot.out`

3. Files changed:
- `engine/infra/backtest/enriched_data_loader.py`
- `engine/infra/backtest/simulator.py`
- `backtest.py`
- `scripts/collect_enriched_history.py`
- `scripts/nightly_backtest.py`
- `scripts/algorithm_candidate_lab.py`
- `tests/test_backtest_enriched_data_loader.py`
- `tests/test_backtest_enriched_snapshot.py`
- `tests/test_nightly_backtest.py`
- `tests/test_algorithm_candidate_lab.py`
- `tests/test_crowded_squeeze_signal.py`
- `pipeline/improvements/ALGORITHM_CANDIDATES.md`
- `pipeline/improvements/PHASE_STATUS.md`
- `bot.py`
- `engine/execute/execution/binance_virtual.py`
- `scripts/crypto_ledger_audit.py`
- `tests/test_position_state_entry_upsert.py`
- `tests/test_binance_virtual_broker.py`
- `tests/test_crypto_ledger_audit.py`
- Runtime state reconciled: `data/positions_binance_virtual.json`, `data/state/position_state.json`

4. Summary of implementation:
- Added enriched OI/long-short-ratio/funding cache collection and no-lookahead simulator injection for candidate validation.
- Added `enriched_validation` reporting to `backtest.py`, nightly parser aggregation, and candidate-lab enriched-data gating.
- Collected BTCUSDT and ETHUSDT 15m enriched caches for 29 days and ran `CrowdedSqueeze` candidate checks. Both remain no-promotion: BTCUSDT had 0 trades; ETHUSDT had 1 non-core LSR trade and 0 `CrowdedSqueeze` core trades.
- Fixed WS scalp entry state persistence by sharing broker-SSOT `PositionStateStore` upsert logic with normal scan entries.
- Fixed WS scalp fill notification to use the existing `send_entry_alert()` contract instead of nonexistent `notify_fill()`.
- Fixed monitor-loop partial management drift by syncing `PositionStateStore` from broker after TP1, SL/TP, AI Native, and event reducer management actions.
- Fixed Binance virtual LOT_SIZE handling for floating-point step residue, so exact exchange quantities like `27.799999999999997` and `0.00999999999999` are snapped to their intended step.
- Fixed reduce-only dust exits so local MIN_NOTIONAL validation does not trap position-closing orders.
- Strengthened `crypto_ledger_audit.py --json` to load `data/positions_binance_virtual.json` by default and report broker positions with no open trade as `broker_without_trade`.
- Closed the leftover SOLUSDT 0.01 testnet dust position through the patched risk-gated reduce-only path, then restarted the bot cleanly.

5. Tests run:
- `python3 -m py_compile bot.py tests/test_position_state_entry_upsert.py`
- `python3 -m py_compile engine/execute/execution/binance_virtual.py tests/test_binance_virtual_broker.py scripts/crypto_ledger_audit.py tests/test_crypto_ledger_audit.py`
- `python3 -m py_compile engine/infra/backtest/enriched_data_loader.py engine/infra/backtest/simulator.py backtest.py scripts/nightly_backtest.py scripts/algorithm_candidate_lab.py scripts/collect_enriched_history.py tests/test_backtest_enriched_data_loader.py tests/test_backtest_enriched_snapshot.py tests/test_algorithm_candidate_lab.py tests/test_nightly_backtest.py tests/test_crowded_squeeze_signal.py`
- `python3 -m pytest tests/test_position_state_entry_upsert.py tests/test_imp069_reverse_exit.py tests/test_b1_b2_b3_runtime_registration.py -q`
- `python3 -m pytest tests/test_position_state_entry_upsert.py tests/test_position_monitor.py tests/test_executor_exit_integration.py -q`
- `python3 -m pytest tests/test_binance_virtual_broker.py tests/test_p0_3_binance_virtual_short_side.py tests/test_crypto_ledger_audit.py -q`
- `python3 -m pytest tests/test_backtest_enriched_data_loader.py tests/test_backtest_enriched_snapshot.py tests/test_algorithm_candidate_lab.py tests/test_nightly_backtest.py tests/test_crowded_squeeze_signal.py tests/test_backtest_alt_gate_integration.py -q`
- `python3 scripts/collect_enriched_history.py --symbol BTCUSDT --period 15m --days 29 --json`
- `python3 scripts/collect_enriched_history.py --symbol ETHUSDT --period 15m --days 29 --json`
- `python3 scripts/algorithm_candidate_lab.py --candidate crowded_squeeze --symbols BTCUSDT --timeframes 15m --years 1 --json`
- `python3 scripts/algorithm_candidate_lab.py --candidate crowded_squeeze --symbols ETHUSDT --timeframes 15m --years 1 --json`
- `python3 scripts/crypto_ledger_audit.py --json`
- `python3 scripts/ai_native_shadow_readiness.py --json`

6. Exact test results:
- Entry/state/WS targeted tests: 26 passed.
- Position monitor sync regressions: 33 passed.
- Binance virtual/audit targeted tests: 24 passed.
- Phase 4 enriched/alt-gate targeted tests: 34 passed.
- BTCUSDT enriched cache: `oi_rows=2784`, `lsr_rows=2784`, `funding_rows=87`, `points=2784`.
- ETHUSDT enriched cache: `oi_rows=2784`, `lsr_rows=2784`, `funding_rows=87`, `points=2784`.
- BTCUSDT `CrowdedSqueeze`: verdict `insufficient_data`, 0 trades, no promotion.
- ETHUSDT `CrowdedSqueeze`: verdict `insufficient_data`, 1 non-core LSR trade, 0 core candidate trades, no promotion.
- Final `crypto_ledger_audit.py --json`: `total_trades=104`, `open_positions=1`, `position_state_records=1`, `broker_position_records=1`, `orphan_position=0`, `stale_position=0`, `duplicate_active_position=0`, `mode_mismatch=0`, `size_mismatch=0`; the current SOLUSDT testnet position is broker/state/trade synced.
- Final bot restart: PID `61001`; boot audit OK; exchange returned no open positions at boot, then the restarted bot opened a synced SOLUSDT long at `2026-05-25T23:11:23+09:00`.
- Final `ai_native_shadow_readiness.py --json`: SOLUSDT open position is available; active evidence mode remains `binance_virtual_applied`; 54 non-dry-run records, 16/30 raw applied management-action records, and 3/30 regime-metadata-qualified management-action records.

7. Risk/safety checks:
- No `.env` values, secrets, API keys, or mainnet/live execution paths were added or changed.
- All runtime order cleanup used `binance_virtual` testnet, reduce-only, and risk-gated submit path.
- WS scalp path now persists broker-SSOT state after fills and no longer calls a missing Telegram method.
- Reduce-only dust close preserves LOT_SIZE and skips only local MIN_NOTIONAL trapping for exits; non-reduce entries still enforce MIN_NOTIONAL.
- Broker file, PositionStateStore, and ledger audit are clean after SOLUSDT dust cleanup and the subsequent new SOLUSDT entry.

8. Checks before next task:
- Phase 3 evidence collection can continue from the current synced SOLUSDT testnet open position.
- Phase 4 candidate promotion remains blocked until candidate core-engine backtest/shadow evidence is sufficient.
- Before any future execution change, rerun `crypto_ledger_audit.py --json`, `ai_native_shadow_readiness.py --json`, and the execution safety invariant checks.

9. Phase impact:
- Phase 4 remains `PARTIAL`: enriched historical validation infrastructure is implemented and candidate checks ran, but no candidate has enough core-engine evidence for promotion.
- Phase 5 execution hardening gained a concrete dust-close and state-sync regression fix.
- Phase 3 remains `ACTIVE/PARTIAL`: evidence floor is still unmet, but a synced SOLUSDT open position is currently available for continued action collection.

10. Roles/agents used:
- Researcher pass: inspected Phase board, candidate lab/backtest pipeline, runtime logs, state files, and Binance public data endpoints.
- Backtester pass: validated enriched BTC/ETH candidate runs and report aggregation.
- Execution/Safety reviewer pass: traced WS state persistence, partial TP1 drift, LOT_SIZE dust, reduce-only minNotional trap, and audit blind spot.
- QA pass: ran targeted unit tests, audit/readiness scripts, and bot restart validation.
- Read-only subagent Hume advised the enriched validation report shape and confirmed no execution path for backtest work.
- Read-only subagent Faraday identified that simulator snapshots lacked funding/OI/LSR context and confirmed cache-only backtests should not fetch network data.

11. Ideas found:
- None unresolved. Runtime risks found during verification were applied in this session instead of deferred.

12. Applied now:
- Enriched Phase 4 validation pipeline and BTC/ETH candidate checks.
- WS scalp entry state persistence.
- WS scalp notifier contract fix.
- Monitor-loop state sync after partial/full management actions.
- LOT_SIZE residue snapping.
- Reduce-only dust-close MIN_NOTIONAL escape.
- Broker-aware ledger audit CLI.
- SOLUSDT dust cleanup and clean bot restart.

13. Deferred items and target Phase:
- Phase 4: continue candidate promotion only after enough core-engine backtest/shadow rows exist.
- Phase 3: continue monitored `binance_virtual_applied` evidence collection from the current synced SOLUSDT open position.
- Phase 5: continue exchange-native STOP/TP reconciliation and disconnect/partial-fill recovery validation.

14. Blocked items requiring 대표님 decision:
- None.
