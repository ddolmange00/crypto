# Session 2026-05-26 14:23 KST - Dynamic TP/SL Management Patch

## Priority Snapshot

- **✅ 완료/정상**: TP1 본절 이동, entry-parameter 링크, TRAIL ATR 소비, add-on/partial-fill 상태 의미를 실제 runtime 경로 기준으로 패치했다. 전체 테스트, safety invariant, prompt drift, ledger audit 모두 PASS.
- **⚠️ 중요 문제/리스크**: 기존 `data/ai_native_entry_params*.jsonl`의 과거 unmatched 결정은 소급 복구되지 않는다. 새 체결부터 `trade_log_id + explicit decision_ts` 링크로 검증해야 한다.
- **⛔ 차단/대표님 결정 필요**: 없음.
- **➡️ 다음 단계**: runtime reload 후 새 entry/add-on/TP1/TRAIL 이벤트에서 로그와 analytics가 실제로 개선되는지 확인한다.

---

1. Work goal:
외부 AI 패치 검수에서 확인된 동적 TP/SL, 본절, trailing, add-on, entry-parameter linking 결함을 실제 코드 구현과 runtime 소비 경로까지 패치한다. 동시에 추가 결함/아이디어를 계속 점검하여 작은 보강은 같은 세션에서 적용한다.

2. Changed files:
- `engine/execute/execution/base.py`
- `engine/execute/execution/breakeven_r.py`
- `engine/execute/execution/partial_exit.py`
- `engine/execute/execution/position_monitor.py`
- `engine/execute/execution/executor.py`
- `engine/execute/execution/pyramiding_engine.py`
- `engine/execute/execution/binance_virtual.py`
- `engine/infra/state/position_state.py`
- `engine/learn/ai_native/action_executor.py`
- `engine/learn/ai_native/orchestrator.py`
- `engine/learn/ai_native/entry_parameter_policy.py`
- `bot.py`
- `main.py`
- `tests/test_imp061_breakeven_r.py`
- `tests/test_position_monitor.py`
- `tests/test_partial_exit.py`
- `tests/test_executor.py`
- `tests/test_imp203_action_executor.py`
- `tests/test_imp100_position_reconcile.py`
- `tests/test_imp119_to_123_p0_patch.py`
- `pipeline/improvements/PHASE_STATUS.md`
- `pipeline/results/session_20260526_1423_dynamic_management_patch.md`

3. Summary:
- TP1 partial close now uses `ratchet_breakeven_stop()` instead of exact `entry_price`, so fee-aware secured BE and no-retreat behavior are shared by BE-R, standalone partial TP1 helper, and `PositionMonitor`.
- `should_move_to_breakeven()` now can upgrade old exact-entry BE state to fee-aware secured BE when `CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED=1` and the current stop is still worse than the secured BE target.
- `ExecutionReport` carries `trade_log_id`, `executed_qty`, and `partial_fill`. `Executor` treats `NEW` without fill as not filled and `PARTIALLY_FILLED` with fill as an actual executed result.
- `bot.py` scan and WS entry links now require both `trade_log_id` and the exact LLM entry-parameter decision timestamp. This removes broker-order-id vs trade-log-id namespace mismatch and avoids linking to the latest same-symbol decision by guess when an explicit decision timestamp is missing.
- `PositionMonitor` and `ActionExecutor` use common fill-state helpers. `NEW + fill=None` no longer mutates TP1 flags, pyramid legs, trade logs, or position state. `PARTIALLY_FILLED + fill` is treated as executed for the actual fill quantity.
- `bot.py` and `main.py` now build `atr_by_symbol` from cached scanner snapshots and pass it into `PositionMonitor.check_and_act()`, so Chandelier/LLM TRAIL multiplier can be consumed in the real monitor loop.
- `trail_atr_mult` is now a real `Position` field and persists through Binance virtual metadata and `PositionStateStore`, so LLM TRAIL mode is not lost on restart/reconcile.
- AI Native `ADD_PARTIAL` is now gated by `CRYPTO_ADDON_ENABLED`, blocks SL retreat, records partial-fill metadata, increments legs only on fill, and can merge add-on fills into `TradeLogger` when the orchestrator receives the trade logger.
- Sub-agent use: read-only QA sub-agent `Kepler` independently inspected the same P0/P1 paths. Its findings were applied or converted into tests in this patch.

4. Tests run and result:
- `python3 -m py_compile engine/execute/execution/base.py engine/execute/execution/breakeven_r.py engine/execute/execution/partial_exit.py engine/execute/execution/position_monitor.py engine/execute/execution/executor.py engine/execute/execution/pyramiding_engine.py engine/execute/execution/binance_virtual.py engine/infra/state/position_state.py engine/learn/ai_native/action_executor.py engine/learn/ai_native/orchestrator.py engine/learn/ai_native/entry_parameter_policy.py bot.py main.py tests/test_imp061_breakeven_r.py tests/test_position_monitor.py tests/test_partial_exit.py tests/test_executor.py tests/test_imp203_action_executor.py tests/test_imp100_position_reconcile.py tests/test_imp119_to_123_p0_patch.py` — PASS.
- `python3 -m pytest tests/test_imp061_breakeven_r.py tests/test_position_monitor.py tests/test_partial_exit.py tests/test_executor.py tests/test_imp203_action_executor.py tests/test_imp100_position_reconcile.py tests/test_chandelier_stop.py tests/test_imp088_pyramiding.py -q` — PASS.
- `python3 -m pytest tests/test_imp119_to_123_p0_patch.py tests/test_ai_native_entry_parameter_policy.py tests/test_imp208_orchestrator.py -q` — PASS.
- `python3 -m pytest tests/ -q --disable-warnings` — PASS.
- `python3 scripts/safety_invariant_check.py --paths engine/execute/execution/base.py engine/execute/execution/breakeven_r.py engine/execute/execution/partial_exit.py engine/execute/execution/position_monitor.py engine/execute/execution/executor.py engine/execute/execution/pyramiding_engine.py engine/execute/execution/binance_virtual.py engine/infra/state/position_state.py engine/learn/ai_native/action_executor.py engine/learn/ai_native/orchestrator.py engine/learn/ai_native/entry_parameter_policy.py bot.py main.py` — PASS.
- `python3 scripts/prompt_drift_audit.py` — PASS.
- `python3 scripts/crypto_ledger_audit.py --json` — PASS: total_trades=134, open_positions=1, position_state_records=1, broker_position_records=1, all issue counts=0.
- `python3 scripts/llm_entry_param_analytics.py --json --max-rows 5` — PASS execution; current historical data still has 788 unmatched applied rows because old decisions/links were recorded before this patch.

5. Checks before next task:
- Runtime process must be reloaded before expecting these code changes in live `binance_virtual` behavior.
- After reload, verify the next new entry writes `trade_log_id`-based entry-param link with `match_type=explicit_decision_ts`.
- On the next TP1 hit, verify monitor log/notifier shows secured BE target instead of exact entry.
- On the next AI Native `TRAIL_*`, verify `atr_by_symbol` exists and Chandelier ratchets SL when dynamic mult is enabled.
- On the next add-on/partial fill, verify `NEW` does not mutate local state and `PARTIALLY_FILLED` merges only actual fill quantity.

6. Phase impact:
- Phase 3 improves materially: entry-parameter linking, runtime TRAIL consumption, and LLM/action outcome evidence quality now have real producer-to-consumer wiring.
- Phase 5 improves: partial-fill and pending-order semantics are more consistent across executor, monitor, bot add-on, and ActionExecutor.
- No promotion status changed. Runtime evidence is still required after reload before Phase 3 action behavior can be treated as proven.

7. Ideas found:
- Historical unmatched entry-parameter rows need a separate read-only migration/annotation analysis if 대표님 wants old reports cleaned. This should not be mixed with the runtime patch because old broker-order-id links cannot be safely converted without an explicit order-id-to-trade-log mapping source.

8. Applied now:
- TP1 fee-aware no-retreat BE patch.
- Exact-entry BE upgrade patch.
- Common fill-state semantics in executor/monitor/add-on/action paths.
- `trade_log_id + decision_ts` entry-parameter explicit linking.
- Runtime ATR plumbing for monitor Chandelier/TRAIL consumption.
- Persistent `trail_atr_mult` metadata.
- AI Native add-on env gate, no-retreat SL check, partial-fill metadata, and optional trade_logger merge.
- Focused regression tests plus full test/safety verification.

9. Deferred to phase:
- Phase 3: post-reload runtime evidence collection for new entry links, TP1 secured BE, TRAIL ratchet, and ADD_PARTIAL partial-fill behavior.
- Phase 3 analytics: optional historical unmatched-row annotation if needed for report readability.
- Phase 5: deeper exchange-history-backed reconciliation for broker/testnet partial-fill recovery and native protective order sync.

10. Blocked items requiring 대표님 decision:
- 없음.
