# Session Result — TP1 Price Path Investigation

## Work goal

Investigate the BTCUSDT short TP1/partial-close anomaly reported on 2026-06-02 KST:

- Telegram showed TP1 trigger around `71100.0000` with `TP1=71101.1636`.
- Dashboard showed partial close fill around `71192.10`.
- A 06:10 add-on appeared as a loss.

## Files inspected

- `pipeline/improvements/PHASE_STATUS.md`
- `/tmp/cryptobot.out`
- `data/trade_log.json`
- `data/positions_binance_virtual.json`
- `reports/binance_virtual_orders.jsonl`
- `engine/execute/execution/binance_virtual.py`
- `engine/execute/execution/position_monitor.py`
- `engine/learn/review/trade_logger.py`
- `engine/execute/execution/trigger_price.py`
- `bot.py`
- `tests/test_binance_virtual_broker.py`
- `tests/test_exit_attribution.py`
- `tests/test_log_trade_signature_guard.py`
- `tests/test_trade_logger.py`

## Runtime evidence

- Pre-patch process status: one bot process, PID `89484`.
- BTCUSDT relevant log lines:
  - `2026-06-02 06:10:57 [INFO] bot: [IMP-088] ADD-ON BTCUSDT leg=1 qty=0.015500 persona=SCALP_BURST reason=R=2.12≥1.00 SL_raised=71450.9864`
  - `2026-06-02 06:11:03 [INFO] bot: Position monitor: 🛡️ BE-R 발동: BTCUSDT 숏 @ 71157.6000 → SL=71444.5187 (entry)`
  - `2026-06-02 06:17:45 [INFO] bot: Position monitor: ✅ TP1 집행 [SCALP] (50% + SL→BE): BTCUSDT 숏 @ 71100.0000 (TP1=71101.1636)`
  - `2026-06-02 06:23:45 [INFO] bot: Position monitor: ⏰ TIME_STOP 집행 [SCALP]: BTCUSDT 숏 @ 71165.0000 (보유 60min ≥ 60min)`
- `reports/binance_virtual_orders.jsonl` showed the TP1 close request was reduce-only BUY MARKET and Binance testnet response `avgPrice=71192.100000`, which is the dashboard/trade_log fill price.
- `reports/binance_virtual_orders.jsonl` showed the 06:10 add-on was non-reduce SELL but its fill carried negative `realized_pnl`, caused by `_build_fill()` treating SELL against an existing position as a long close without checking `reduce_only`.

## Files changed

- `engine/execute/execution/binance_virtual.py`
  - Changed realized PnL calculation so SELL realizes PnL only on reduce-only long closes.
  - Non-reduce SELL short entries/add-ons now keep `fill.realized_pnl=0.0`.
- `engine/execute/execution/position_monitor.py`
  - Passes the monitor trigger price into close logging.
  - Computes signed `fill_vs_trigger_bps` from actual fill price vs trigger price.
- `engine/learn/review/trade_logger.py`
  - Accepts and persists `trigger_price` and `fill_vs_trigger_bps` on close records.
- `tests/test_binance_virtual_broker.py`
  - Added regression test for short add-on not reporting realized loss.
- `tests/test_exit_attribution.py`
  - Added regression test for partial close trigger/fill gap logging.
- `tests/test_log_trade_signature_guard.py`
  - Extended signature guard for new close attribution parameters.
- `tests/test_trade_logger.py`
  - Added regression test for close records storing trigger and fill gap fields.

## Tests run

- `python3 -m py_compile engine/execute/execution/binance_virtual.py engine/execute/execution/position_monitor.py engine/learn/review/trade_logger.py`
  - Result: pass.
- `python3 -m pytest tests/test_binance_virtual_broker.py tests/test_exit_attribution.py tests/test_log_trade_signature_guard.py tests/test_trade_logger.py -q`
  - Result: `33 passed`.
- `python3 scripts/safety_invariant_check.py --paths engine/execute/execution/binance_virtual.py engine/execute/execution/position_monitor.py engine/learn/review/trade_logger.py`
  - Result: `safety invariant check: PASS`.
- `codex exec --skip-git-repo-check -C /Users/ljm/CRYPTO_PROJECT -s read-only -c approval_policy="never" ...`
  - Result: Codex review found no S0/S1 findings in the scoped files.

## Operational checks

- Entry-only kill switch was set during investigation:
  - `active=true`
  - `mode=entry_only`
  - `reason=tp1_price_path_investigation`
  - Exits remain allowed.
- Bot was restarted after patch:
  - Old PID `89484` stopped.
  - New PID `4551` started at `2026-06-02T06:29:15+09:00`.
- Post-restart ledger audit:
  - `open_positions=0`
  - `position_state_records=0`
  - `broker_position_records=0`
  - all issue counters `0`.
- Post-restart Phase 3-R validation:
  - Verdict `partial`.
  - `single_bot_process=true`
  - `post_patch_process=true`
  - `ledger_clean=true`
  - `readiness_controls_ready=true`
  - `entry_floor_seen=false`, `entry_link_seen=false`, `secured_be_seen=false`, `trail_ratchet_seen=false` because no open position/new post-restart management evidence existed after the restart.

## Findings

### Accepted

- The dashboard `71192.10` was not the TP trigger price. It was the Binance testnet market order `avgPrice` persisted as the close fill price.
- The TP1 decision used the monitor trigger price `71100.0000`, but the old trade log did not persist the raw trigger/fill split, making later verification ambiguous.
- The 06:10 add-on negative realized PnL in the virtual order log was a real bug in fill attribution, not a true realized loss. Non-reduce short add-ons are position increases and must not record realized PnL.

### Rejected

- Mainnet/live order leakage was not found in the changed path. Binance virtual signed order client remains allowlist-restricted to the configured demo/testnet URL.

### Uncertain

- Whether Binance lastPrice actually printed `71100.0000` on the external chart at `06:17:45` cannot be proven from the old saved data alone because the pre-patch trade log did not persist raw `last_price`, `mark_price`, source, or trigger metadata. The patch fixes future close records by saving trigger/fill attribution.

## Phase impact

- No Phase completion status was changed.
- This is a runtime bugfix and auditability improvement inside the active binance_virtual execution/monitoring path.

## Applied now

- Fixed add-on false realized PnL attribution.
- Added close trigger/fill attribution fields.
- Restarted bot onto patched code.
- Preserved entry-only kill switch while investigation output is reviewed.

## Ideas found

- None net-new. The unresolved proof gap is handled by the applied trigger/fill attribution patch rather than a separate backlog item.

## Deferred to phase

- None.

## Rollback

- Code rollback: revert the changed files listed above and restart the bot.
- Runtime brake rollback: clear the entry-only kill switch only after 대표님 confirms new entries may resume.
