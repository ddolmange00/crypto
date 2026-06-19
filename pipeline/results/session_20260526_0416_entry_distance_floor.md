# Session 2026-05-26 04:16 KST - Entry Distance Floor

## Priority Snapshot

- **✅ 완료/정상**: BTC 04:02 진입의 실제 원인을 확인했고, 주문 직전 deterministic SL/TP 최소 거리 가드를 추가했다.
- **⚠️ 중요 문제/리스크**: 원인은 LLM 보정 실패 자체가 아니라, LLM 타임아웃 시 `PERSONA_COUNTER_SCALP`의 좁은 ATR 기반 값이 그대로 Executor에 들어간 구조였다.
- **⛔ 차단/대표님 결정 필요**: 현재 실행 중인 bot PID 43213은 패치 전 코드로 계속 돌고 있어 재시작 전까지 새 가드가 적용되지 않는다.
- **➡️ 다음 단계**: 대표님 승인 후 `bash scripts/restart_bot.sh --force`로 런타임을 재시작하고, 다음 신규 진입 로그에 `[ENTRY-FLOOR]` 적용 여부와 trade_log SL/TP 퍼센트를 확인한다.

1. Work goal:
   BTCUSDT가 TP/SL 0.1%대 폭으로 진입한 원인을 검증하고, 엔진/페르소나/LLM 실패 조합에서도 진입 직후 SL/TP가 수수료와 슬리피지 대비 너무 좁게 남지 않도록 수정한다.

2. Changed files:
   - `engine/execute/execution/entry_distance_floor.py`
   - `bot.py`
   - `tests/test_entry_distance_floor.py`
   - `tests/test_b1_b2_b3_runtime_registration.py`
   - `pipeline/results/session_20260526_0416_entry_distance_floor.md`

3. Summary:
   - 스크린샷과 저장 상태를 대조했다. BTC 04:02 SHORT는 `data/trade_log.json`에 `price=77457.8`, `stop_loss=77508.6739`, `tp1=77325.1261`, `tp2=77246.9483`로 기록됐다.
   - `/tmp/cryptobot.out`에서 원 경로를 확인했다. `Day5m` 원신호는 `SL 77593.203187`, `TP1 77152.445219`, `TP2 76976.142032`였고, `persona_classifier`가 `COUNTER_SCALP`로 `SL 77508.673924`, `TP1 77325.126076`, `TP2 77246.948290`까지 줄였다.
   - 바로 뒤 `entry_parameter_policy`는 20초 타임아웃으로 `llm_unavailable`이었고, 따라서 LLM 보정은 적용되지 않았다.
   - 새 `entry_distance_floor`는 주문 직전 신호에 적용된다. 현재 설정 기준 `fee_rate=0.0004`, `slippage_bps=1.0`이면 왕복 비용은 0.10%이고, 기본 바닥값은 SL 0.20%, TP1 0.30%, TP2 0.45%다.
   - 동일 BTC 스크린샷 레벨을 새 가드에 통과시키면 `SL 77571.7338`, `TP1 77184.6493`, `TP2 77068.52395`로 보정되는 것을 확인했다.
   - 새 가드는 주문을 직접 제출하지 않고, 보정된 신호를 기존 `Executor`에 넘긴다. 기존 포지션 사이징, 리스크 게이트, kill switch, duplicate guard가 그대로 최종 권한을 가진다.

4. Tests run and result:
   - `python3 -m py_compile bot.py engine/execute/execution/entry_distance_floor.py tests/test_entry_distance_floor.py tests/test_b1_b2_b3_runtime_registration.py` - PASS.
   - `python3 -m pytest tests/test_entry_distance_floor.py tests/test_b1_b2_b3_runtime_registration.py tests/test_imp087_persona_router.py tests/test_ai_native_entry_parameter_policy.py -q` - PASS, 33 tests passed.
   - `python3 -m pytest tests/test_executor.py tests/test_risk_engine.py tests/test_paper_broker.py tests/test_binance_virtual_broker.py -q` - PASS, 43 tests passed.
   - `python3 scripts/safety_invariant_check.py --paths bot.py engine/execute/execution/entry_distance_floor.py tests/test_entry_distance_floor.py tests/test_b1_b2_b3_runtime_registration.py` - PASS.
   - `python3 scripts/crypto_ledger_audit.py --json` - PASS, `open_positions=1`, `position_state_records=1`, `broker_position_records=1`, all issue counts 0.
   - `python3 scripts/llm_entry_param_analytics.py --json --max-rows 5` - PASS, `total_decisions=93`, `applied_true=11`, `llm_unavailable=55`, issues empty.
   - Deterministic replay of the BTC screenshot levels through `enforce_entry_distance_floor()` - PASS, flags `sl_floor`, `tp1_floor`, `tp2_floor`.
   - Historical backtest was not run because this patch is a runtime pre-Executor guard in `bot.py`, not a simulator candidate or threshold promotion. Post-restart live/testnet evidence is the required next validation.

5. Checks before next task:
   - Do not assume the running bot is patched until it is restarted. `bash scripts/restart_bot.sh --status` reports one running bot PID 43213, uptime 38:14, and current logs do not contain `[ENTRY-FLOOR]`.
   - After restart, inspect `/tmp/cryptobot.out` for `[ENTRY-FLOOR] applied ...` before the next filled entry.
   - After the next entry, verify `data/trade_log.json` SL/TP distances are no longer below the fee/slippage floor.
   - Continue to keep Phase 3 entry-parameter outcome claims separate from this deterministic floor. The LLM policy still has `applied=true` rows unmatched to real new/add-on trade outcomes.

6. Phase impact:
   - Phase 3 remains ACTIVE/PARTIAL.
   - This is a runtime safety and evidence-quality fix for Phase 3 entry SL/TP handling. It does not promote Phase 3 and does not change Phase 4/5 promotion status.

7. Ideas found:
   - None net-new unresolved.

8. Applied now:
   - Added a final deterministic entry distance floor after persona routing and bounded LLM entry-parameter policy.
   - Added unit coverage for long/short floor application, no-change behavior, disabled behavior, and inverted-level preservation.
   - Added source-order regression coverage so scan and WS paths apply the floor before `Executor.execute_signal()`.

9. Deferred to phase:
   - Phase 3: collect post-restart entry evidence proving the runtime emits `[ENTRY-FLOOR]` and actual trade-log distances meet the floor.
   - Phase 6: tune the floor values from paired outcome data only after enough trades exist; do not relax them from intuition.

10. Blocked items requiring 대표님 decision:
   - Restart the active `binance_virtual` bot so PID 43213 is replaced by a process running this patch.

11. Roles/agents used:
   - Lead/Researcher: inspected Phase board, latest session results, bot logs, entry journal, trade log, position ledgers, persona router, LLM entry policy, and Day5m/Scalp3m raw signal formulas.
   - Lead/Coder: added the deterministic entry distance floor and bot wiring.
   - Lead/Execution-Safety Reviewer: verified no mainnet endpoint, risk gate, kill switch, duplicate guard, broker adapter, credential, or `.env` value change.
   - Lead/QA: ran compile, unit, execution/risk/broker regression tests, safety invariant, ledger audit, analytics, and deterministic BTC replay.
   - Lead/Backtester: inspected actual runtime trade outcomes and deterministic replay; no historical candidate backtest was applicable to this pre-Executor runtime guard.
   - Lead/Documentation Curator: saved this session result and will update Phase board from verified evidence.
