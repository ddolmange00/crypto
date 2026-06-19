# Session Result - Reduce-Only Loss Gate Fix

1. Work goal:
   - Heartbeat watchdog check for CRYPTO_PROJECT Phase progress while 대표님 is away.
   - Investigate and fix the runtime-observed safety issue where BTCUSDT `close_partial` attempts were repeatedly rejected by the entry loss-limit risk gate.

2. Files inspected:
   - `AGENTS.md`
   - `pipeline/improvements/PHASE_STATUS.md`
   - `pipeline/improvements/PROJECT_FILE_INDEX.md`
   - `pipeline/results/session_20260525_1513_phase_watchdog_no_change.md`
   - `data/ai_native_actions.jsonl`
   - `data/positions_binance_virtual.json`
   - `/tmp/cryptobot.out`
   - `engine/risk/risk/risk_engine.py`
   - `engine/execute/execution/risk_submit.py`
   - `engine/execute/execution/position_monitor.py`
   - `tests/test_risk_engine.py`
   - `tests/test_position_monitor.py`

3. Files changed:
   - `engine/risk/risk/risk_engine.py`
   - `tests/test_risk_engine.py`
   - `tests/test_position_monitor.py`
   - `pipeline/improvements/PHASE_STATUS.md`
   - `pipeline/results/session_20260525_1531_reduce_only_loss_gate_fix.md`

4. Summary of implementation:
   - Found a new BTCUSDT short in `data/positions_binance_virtual.json`, opened at `2026-05-25T15:20:00.326993+09:00`.
   - Runtime logs showed repeated `close_partial blocked/rejected BTCUSDT: risk_gate: Consecutive loss limit reached`.
   - Root cause: `RiskEngine.evaluate_order()` applied daily loss and consecutive-loss limits to every request, including `reduce_only=True` exits/partial exits.
   - Fixed the risk gate so daily loss and consecutive-loss checks remain entry brakes only. `reduce_only=True` exits still pass through the rest of the risk gate: symbol approval, positive equity, kill-switch/all-block checks, position existence, side validation, and close quantity validation.
   - Added regression tests proving:
     - reduce-only exits are allowed after daily/consecutive loss limits trip.
     - new entries are still blocked by consecutive-loss limits.
     - PositionMonitor TP1 partial reduce-only exit is not blocked by the consecutive-loss entry gate.

5. Tests run:
   - `python3 -m py_compile engine/risk/risk/risk_engine.py engine/execute/execution/position_monitor.py`
   - `python3 -m pytest tests/test_risk_engine.py tests/test_position_monitor.py -q`
   - `python3 scripts/safety_invariant_check.py --paths engine/risk/risk/risk_engine.py tests/test_risk_engine.py tests/test_position_monitor.py`
   - `python3 -m pytest tests/test_executor_exit_integration.py tests/test_imp203_action_executor.py tests/test_llm_exit_sanity_integration.py -q`
   - `python3 scripts/prompt_drift_audit.py`
   - `python3 scripts/llm_action_ledger.py --path data/ai_native_actions.jsonl --paper-shadow --min-dry-run-records 30 --max-dry-run-age-hours 24 --json`
   - `pgrep -fl 'python3.*bot.py|python.*bot.py|CRYPTO_AINC|ai_native'`
   - `stat -f '%Sm %z %N' data/ai_native_actions.jsonl`
   - `stat -f '%Sm %z %N' data/positions_binance_virtual.json`
   - `sed -n '1,200p' data/positions_binance_virtual.json`
   - `tail -180 /tmp/cryptobot.out`
   - `rg -n 'PositionStateStore add|PositionStateStore remove|Position monitor:|ai_native|scenario_analyzer|LLM fail|dry_run|orchestrator' /tmp/cryptobot.out`
   - `python3 scripts/prompt_drift_audit.py` after `PHASE_STATUS.md` update
   - `python3 scripts/safety_invariant_check.py --paths engine/risk/risk/risk_engine.py tests/test_risk_engine.py tests/test_position_monitor.py pipeline/improvements/PHASE_STATUS.md` after `PHASE_STATUS.md` update
   - `python3 -m py_compile engine/risk/risk/risk_engine.py engine/execute/execution/position_monitor.py` after `PHASE_STATUS.md` update
   - `python3 -m pytest tests/test_risk_engine.py tests/test_position_monitor.py -q` after `PHASE_STATUS.md` update

6. Exact test results:
   - `py_compile`: PASS.
   - `tests/test_risk_engine.py tests/test_position_monitor.py`: PASS, `47 passed`.
   - `safety_invariant_check.py`: PASS.
   - `tests/test_executor_exit_integration.py tests/test_imp203_action_executor.py tests/test_llm_exit_sanity_integration.py`: PASS, `47 passed`.
   - `prompt_drift_audit.py`: PASS.
   - `prompt_drift_audit.py` after `PHASE_STATUS.md` update: PASS.
   - Final `safety_invariant_check.py` including `PHASE_STATUS.md`: PASS.
   - Final `py_compile`: PASS.
   - Final `tests/test_risk_engine.py tests/test_position_monitor.py`: PASS, `47 passed`.
   - `llm_action_ledger.py`: PASS as a diagnostic command, but Phase 3 evidence issue still remains:
     - `total=46`
     - `executed=38`
     - `skipped=8`
     - `fallback=8`
     - `dry_run=8`
     - `non_dry_run=38`
     - `latest_ts=2026-05-24T22:34:53+00:00`
     - `latest_dry_run_ts=2026-05-24T10:45:30+00:00`
     - `dry_run_actions={"HOLD": 8}`
     - issue: `paper_shadow_min_records_not_met`, `dry_run_records=8`, `min_required=30`
   - Runtime process check: existing `SCREEN -dmS cryptobot ... python3 -u bot.py` process is still present.
   - Position state check: BTCUSDT short is open in `data/positions_binance_virtual.json`.
   - Runtime log check: repeated `close_partial blocked/rejected BTCUSDT: risk_gate: Consecutive loss limit reached` warnings are still visible from the already-running bot process.

7. Risk/safety checks:
   - Did not modify `.env`, secrets, credentials, API keys, or machine-specific config.
   - Did not start, stop, restart, or reconfigure the running bot.
   - Did not create synthetic AI Native journal evidence.
   - Did not add or touch any live/mainnet endpoint or flag.
   - The change preserves risk-gate routing and only narrows loss-limit checks to new-risk orders.
   - Reduce-only orders still require an existing opposite position and cannot exceed position quantity.
   - Current running process will not load the patched Python code until it is restarted or naturally replaced; no restart was performed because that requires 대표님 approval.

8. Checks before next task:
   - Inspect whether the current BTCUSDT position is still open and whether the running process is still logging reduce-only close rejections.
   - If 대표님 approves, restart/reconfigure the current monitored `bot.py` process so it loads the patched risk gate.
   - Continue Phase 3 evidence checks with `data/ai_native_actions.jsonl` and `llm_action_ledger.py --paper-shadow`.

9. Phase impact:
   - Phase 3 remains ACTIVE/PARTIAL.
   - Phase 3 paper-shadow evidence did not advance; the AI Native journal is still 8/30 dry-run records.
   - This session fixed a safety regression that affected execution hardening behavior, but it does not complete Phase 5-A because monitored restart/reconciliation evidence is still missing.
   - `PHASE_STATUS.md` was updated to record this evidence under Phase 5 as a strengthened but still PARTIAL execution-hardening item.

10. Net-new unresolved ideas found:
   - None.

11. Applied now:
   - Fixed reduce-only exit/partial-exit loss-gate behavior.
   - Added direct risk-engine and PositionMonitor regression tests.

12. Deferred items and target Phase:
   - Phase 3: paper-shadow evidence collection remains blocked at 8/30 dry-run records.
   - Phase 5: monitored runtime validation is still needed to prove reduce-only exits, partial exits, and reconciliation work correctly after process reload.

13. Blocked items requiring 대표님 decision:
   - The currently running `bot.py` process is still using the old loaded code and still has an open BTCUSDT short in the observed state. Restarting or reconfiguring that runtime requires 대표님 approval.
