# Session 2026-05-26 13:58 KST - External AI Patch Review

## Priority Snapshot

- **✅ 완료/정상**: 외부 AI 적용분(IMP-118/119/120/121/122/122-B/123)을 실제 코드, runtime log, analytics output, tests로 검수했다. py_compile, focused tests, full tests, safety invariant, prompt drift, ledger audit 모두 PASS.
- **⚠️ 중요 문제/리스크**: 보고서의 "완료" 표현은 과하다. TP1 BE runtime 경로, TRAIL ATR plumbing, entry_params link ID, add-on env/partial handling은 목적을 아직 달성하지 못했다.
- **⛔ 차단/대표님 결정 필요**: 없음. 수정 가능한 코드 결함이며 다음 패치 대상으로 처리하면 된다.
- **➡️ 다음 단계**: P0 순서로 (1) TP1 BE fee-aware ratchet, (2) entry_params link ID 정합, (3) monitor ATR plumbing for trail, (4) add-on common execution/partial semantics를 패치한다.

---

1. Work goal:
외부 AI가 완료했다는 Phase 3/4 동적 TP/SL, BE, trailing, add-on, entry-parameter linking 관련 변경이 보고서 목적에 맞게 적용됐는지, 누락/코드 결함/알고리즘 구현 방식 문제가 없는지 검수한다.

2. Changed files:
- `pipeline/results/session_20260526_1358_external_ai_patch_review.md` (본 검수 결과 기록)

3. Summary:
- BE-R 자체(`engine/execute/execution/breakeven_r.py`)는 fee-aware ON에서 LONG `entry+offset`, SHORT `entry-offset`으로 수익 방향 이동한다.
- 그러나 runtime TP1 partial path(`engine/execute/execution/position_monitor.py`)는 여전히 `position.stop_loss = position.entry_price`를 직접 대입한다. 같은 루프에서 BE-R이 먼저 보호 SL을 올려도 TP1이 정확 entry로 후퇴시킬 수 있다.
- Simulator TP1 path는 `compute_be_offset_raw()`를 쓰지만 runtime TP1 path와 다르므로 "simulator/runtime 일관성 완료" 주장은 아직 성립하지 않는다.
- TRAIL action은 `position.trail_atr_mult`를 저장하고 Chandelier consumer도 생겼지만, 실제 `bot.py`/`main.py` monitor call이 `atr_by_symbol`을 넘기지 않아 runtime Chandelier가 실행되지 않는다.
- entry_params link는 실제 `links_loaded=1`까지 생성됐지만 `trade_id=cpv-edfd7c31d060`이 `trade_log.json` internal id와 매칭되지 않아 analytics에서 `linked_trade_id_not_found`로 떨어졌다. broker order id와 trade_log id namespace mismatch다.
- monitor/add-on/AI-native add-on 경로가 `CRYPTO_ADDON_ENABLED`, `new`, `partially_filled`, merge/leg increment 기준을 서로 다르게 처리한다.
- Persona MTF ATR blend는 env ON + router ON + 1h candles 충분 조건에서 실제 SL/TP 산출에 반영된다. 다만 테스트가 helper-level이라 lift 효과를 통합 경로에서 강하게 증명하지는 못한다.
- Runtime PID 보고는 최신 상태와 다르다. session 13:27은 PID 56467이라고 적었지만 검수 시점 현재 살아있는 봇은 `SCREEN` 하위 `bot.py` PID 81849였다.

4. Tests run and result:
- `python3 -m py_compile engine/execute/execution/breakeven_r.py engine/infra/backtest/simulator.py engine/execute/execution/position_monitor.py engine/execute/execution/chandelier_stop.py engine/learn/ai_native/action_executor.py engine/learn/ai_native/entry_parameter_policy.py engine/execute/execution/persona_classifier.py scripts/llm_entry_param_analytics.py bot.py` — PASS.
- `python3 -m pytest tests/test_imp061_breakeven_r.py tests/test_imp119_to_123_p0_patch.py tests/test_position_monitor.py tests/test_imp203_action_executor.py tests/test_chandelier_stop.py tests/test_imp088_pyramiding.py -q` — PASS (157 tests).
- `python3 -m pytest tests/ -q --disable-warnings` — PASS (exit code 0).
- `python3 scripts/safety_invariant_check.py --paths bot.py engine/learn/ai_native/action_executor.py engine/learn/ai_native/entry_parameter_policy.py engine/infra/backtest/simulator.py engine/execute/execution/breakeven_r.py engine/execute/execution/chandelier_stop.py engine/execute/execution/persona_classifier.py engine/execute/execution/position_monitor.py scripts/llm_entry_param_analytics.py` — PASS.
- `python3 scripts/prompt_drift_audit.py` — PASS.
- `python3 scripts/crypto_ledger_audit.py --json` — PASS: total_trades=132, open_positions=1, position_state_records=1, broker_position_records=1, all issue counts=0.
- `python3 scripts/llm_entry_param_analytics.py --json --max-rows 5` — PASS execution; report showed `links_loaded=1`, `matched_closed=1`, `matched_open=2`, `unmatched=757`, and one linked row had `linked_trade_id_not_found`.

5. Checks before next task:
- Patch TP1 runtime BE to use side-aware fee-aware candidate and no-retreat ratchet. Add LONG/SHORT tests plus "BE-R fired before TP1 must not be downgraded" regression.
- Patch entry_params link so `ExecutionReport` carries `trade_log_id` from `TradeLogger.log_trade()` or trade_log stores broker_order_id and analytics matches both namespaces.
- Pass ATR from latest snapshots to `PositionMonitor.check_and_act(..., atr_by_symbol=...)` in bot/main monitor paths. Add integration test where TRAIL action sets mult and next monitor cycle ratchets SL.
- Normalize add-on execution semantics into a shared helper: env gate, tier gate, risk gate, filled/partially_filled qty merge, no state mutation on `new`, consistent trade_logger merge.
- Add persona router OFF/ON integration test proving SL distance widens when MTF blend is active.

6. Phase impact:
- Phase 3 remains ACTIVE/PARTIAL. IMP-121 and IMP-122 are not yet promotion evidence because runtime trail and link outcome mapping are still broken.
- Phase 4 remains PARTIAL. Simulator net/backtest consistency improved but not complete until runtime TP1 BE matches simulator and BE-R event order is modeled.
- Phase 5 remains PARTIAL. Add-on/partial-fill semantics and monitor execution path still need hardening.

7. Ideas found:
- Add `trade_log_id` to `ExecutionReport` as a durable analytics bridge. This is better than relying on broker order ids because current analytics outcome windows are built from trade_log opener ids.
- Add a small `filled_like(result)` helper returning `(has_fill, status, executed_qty, is_partial, is_new_without_fill)` to remove status-string drift across Executor, PositionMonitor, ActionExecutor, and bot add-on paths.

8. Applied now:
- Read-only verification plus session result record.
- Multi-agent read-only QA roles used:
  - BE/TP1/Simulator QA found runtime TP1 exact-entry defect and simulator/runtime mismatch.
  - TRAIL/Add-on/Entry-link/Persona QA found ATR plumbing, ID namespace, add-on semantic drift, and weak persona test coverage.

9. Deferred to phase:
- Phase 3 P0: TP1 BE fee-aware ratchet, entry_params link ID fix, TRAIL ATR runtime plumbing.
- Phase 5 P0/P1: add-on common execution semantics and partial fill state handling.
- Phase 4 P1: simulator BE-R event order / runtime parity and parameter sensitivity evidence after fixes.

10. Blocked items requiring 대표님 decision:
- 없음.

