# Session 2026-05-25 23:16 KST - Orphan Reconcile Guard

1. Work goal:
Clarify why orphan auto-close/adoption was enabled, prevent trade-log overwrite by guesswork, keep current Binance-held positions manageable after bot restart, and add explicit Telegram status messages for startup reconciliation issues.

2. Files inspected:
- `pipeline/improvements/PHASE_STATUS.md`
- `engine/execute/execution/binance_virtual.py`
- `engine/execute/execution/position_adopter.py`
- `engine/execute/execution/position_monitor.py`
- `engine/learn/review/orphan_closer.py`
- `engine/learn/review/boot_audit_hook.py`
- `config/trading_modes.py`
- `bot.py`
- `tests/test_imp101_position_adoption.py`
- `tests/test_singleton_guard_and_orphan_closer.py`
- `tests/test_boot_audit_hook.py`
- `tests/test_crypto_ledger_audit.py`
- `tests/test_trading_modes.py`
- `tests/test_position_monitor.py`
- `tests/conftest.py`
- `.env` non-secret control names only

3. Files changed:
- `.env`
- `pipeline/improvements/PHASE_STATUS.md`
- `bot.py`
- `config/trading_modes.py`
- `engine/execute/execution/binance_virtual.py`
- `engine/execute/execution/position_adopter.py`
- `engine/execute/execution/position_monitor.py`
- `engine/learn/review/orphan_closer.py`
- `tests/conftest.py`
- `tests/test_imp101_position_adoption.py`
- `tests/test_position_monitor.py`
- `tests/test_singleton_guard_and_orphan_closer.py`
- `tests/test_trading_modes.py`
- `pipeline/results/session_20260525_2316_orphan_autoclose_guard.md`

4. Implementation summary:
- Confirmed `CRYPTO_ORPHAN_AUTO_CLOSE=1` was a post-reconcile trade-log cleanup switch, not an order execution switch.
- Confirmed it could still mutate `trade_log` by adding `orphan_auto_close` close records during startup/reconcile.
- Changed orphan auto-close to advisory-only unless a separate manual repair approval is present.
- Actual ledger mutation now requires all of:
  - `CRYPTO_ORPHAN_AUTO_CLOSE=1`
  - `CRYPTO_ORPHAN_AUTO_CLOSE_APPLY=1`
  - `CRYPTO_ORPHAN_AUTO_CLOSE_CONFIRM=manual-reconciliation-approved`
- Added tests proving `CRYPTO_ORPHAN_AUTO_CLOSE=1` alone detects but does not write close records.
- With explicit approval, changed `.env` `CRYPTO_ORPHAN_AUTO_CLOSE=0`.
- Confirmed `config/trading_modes.py` forced `CRYPTO_ADOPTION_ENABLED=1` in every mode and `bot.py` called `adopt_orphan_positions()` from the scan loop.
- Kept `CRYPTO_ADOPTION_ENABLED=1` for current Binance-held positions, because positions opened while the bot was offline should be brought under bot protection when the bot starts.
- Clarified position adoption semantics: it may add SL/TP/persona metadata only to positions already present in `broker.positions`; it must not write guessed trade-log open/close records.
- Kept `.env` `CRYPTO_ADOPTION_ENABLED=1` and changed `.env` `CRYPTO_ORPHAN_AUTO_CLOSE=0`.
- Changed `bot.py` so current Binance-held positions missing SL/signal metadata are adopted first. If adoption cannot create protective metadata because snapshot context is insufficient, the scan loop blocks new entries until the position is managed.
- Changed `PositionMonitor` so positions that still lack `stop_loss` are not automatically TP/SL managed.
- Changed `boot_audit_hook` Telegram behavior for startup reconciliation issues:
  - First message: `부팅 정합성 확인중` with `Binance 서버 현재 포지션과 로컬 장부를 비교중입니다. 사실 확인중.`
  - Final resolved message: `부팅 정합성 해결완료` when auto-fix verification leaves zero issues.
  - Final confirmed message: `부팅 정합성 확인완료` when the issue is a current Binance-held position lacking local trade history; the bot will protect-adopt it without guessed trade-log writes.
  - Final error message: `부팅 정합성 에러발생` when server comparison still leaves unfixable ledger mismatches.

5. Tests run and exact results:
- `python3 -m py_compile config/trading_modes.py engine/execute/execution/position_adopter.py engine/execute/execution/position_monitor.py engine/execute/execution/binance_virtual.py engine/learn/review/boot_audit_hook.py bot.py engine/learn/review/orphan_closer.py tests/test_imp101_position_adoption.py tests/test_trading_modes.py tests/test_position_monitor.py tests/test_singleton_guard_and_orphan_closer.py tests/test_boot_audit_hook.py tests/conftest.py` - PASS.
- `python3 -m pytest tests/test_imp101_position_adoption.py tests/test_trading_modes.py tests/test_position_monitor.py tests/test_singleton_guard_and_orphan_closer.py tests/test_boot_audit_hook.py tests/test_crypto_ledger_audit.py -q --disable-warnings` - PASS, 112 tests collected, exit code 0.
- `python3 -m pytest tests/test_imp101_position_adoption.py tests/test_trading_modes.py tests/test_position_monitor.py tests/test_singleton_guard_and_orphan_closer.py tests/test_boot_audit_hook.py tests/test_crypto_ledger_audit.py --collect-only -q` - PASS, 112 tests collected.
- `python3 scripts/crypto_ledger_audit.py --json` - PASS, `orphan_position=0`, `stale_position=0`, `duplicate_active_position=0`, `mode_mismatch=0`, `size_mismatch=0`; latest snapshot had `open_positions=1`, `position_state_records=1`, `broker_position_records=1`.
- `python3 scripts/safety_invariant_check.py --paths .env config/trading_modes.py engine/execute/execution/position_adopter.py engine/execute/execution/position_monitor.py engine/execute/execution/binance_virtual.py engine/learn/review/boot_audit_hook.py bot.py engine/learn/review/orphan_closer.py tests/test_imp101_position_adoption.py tests/test_trading_modes.py tests/test_position_monitor.py tests/test_singleton_guard_and_orphan_closer.py tests/test_boot_audit_hook.py tests/conftest.py` - PASS.
- `python3 scripts/prompt_drift_audit.py` - PASS.
- `bash scripts/restart_bot.sh --status` - PASS, current status reports a running bot as PID 71140. This session did not issue a stop/restart command.

6. Risk/safety checks:
- `.env` non-secret control values were changed only after explicit representative approval.
- No Binance endpoint, broker submit, risk gate, kill switch, order quantity, or mainnet/live path was changed.
- The changed paths separate trade-log reconciliation from current-position protection.
- Startup reconciliation messages now distinguish checking, resolved/confirmed, and unrecoverable error states.
- `CRYPTO_ORPHAN_AUTO_CLOSE=1` is now insufficient by itself to alter `trade_log`.
- `CRYPTO_ADOPTION_ENABLED=1` can add SL/TP/persona metadata only to current positions already present in `broker.positions`; it does not write guessed trade-log records.
- Binance server position reconcile and current-position adoption remain enabled in trading-mode profiles; guessed trade-log cleanup remains disabled.
- This session did not issue a stop/restart command; latest status reports running bot PID 71140.

7. Checks before next task:
- If orphan trade-log cleanup is ever needed, get explicit representative approval and run it as a named manual reconciliation session.
- Prefer exchange/order-history-backed reconciliation before writing any close record.
- Current Binance-held positions missing metadata should be adopted into protective management when snapshots allow SL/TP derivation.
- On startup mismatch, Telegram should now show the checking message first, then either resolved/confirmed or error.
- Continue using `python3 scripts/crypto_ledger_audit.py --json` after runtime restarts.
- If applying this guard to the active runtime immediately, explicitly decide whether to restart the currently running bot while current testnet positions are open.

8. Phase impact:
- Phase 5 safety posture improved, but Phase 5 remains PARTIAL.
- This does not advance Phase 3 evidence collection and does not promote any runtime strategy.

9. Ideas found:
- Add a dedicated manual reconciliation CLI that previews orphan records, requires an approval reason, writes a before/after report, and refuses to run during active bot execution.

10. Applied now:
- Orphan auto-close is advisory-only unless a second explicit apply flag and fixed confirmation token are present.
- Current Binance-held positions missing metadata are adopted into protective management without trade-log guesswork.
- Runtime scan loop blocks new entries only if current positions still lack protective metadata after adoption is attempted.
- PositionMonitor skips automatic management for positions without a stop loss.
- `.env` and trading-mode defaults keep current-position adoption enabled while disabling orphan auto-close.
- Boot audit Telegram reporting now separates `확인중`, `해결완료/확인완료`, and `에러발생`.

11. Deferred to phase:
- Phase 5: build a proper exchange-history-backed reconciliation workflow for cases where the bot was offline during exchange-side fills.

12. Blocked items requiring 대표님 decision:
- Whether to restart the active bot now if the currently running process predates any of these code/env changes and has open testnet positions.
