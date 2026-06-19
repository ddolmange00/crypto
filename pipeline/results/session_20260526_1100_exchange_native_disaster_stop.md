# Session 2026-05-26 11:00 KST - Exchange-Native Disaster Stop

## Priority Snapshot

- **✅ 완료/정상**: `binance_virtual` broker에 default-off exchange-native disaster STOP_MARKET fail-safe를 추가했다.
- **✅ 완료/정상**: disaster stop은 기존 전략/LLM `position.stop_loss`를 덮어쓰지 않고, Binance 서버에 reduce-only STOP 전용 주문만 더 넓게 둔다.
- **✅ 완료/정상**: 기존 default-off STOP/TP protective path가 켜져 있으면 disaster stop을 추가로 중복 발주하지 않는다.
- **⚠️ 중요 문제/리스크**: 이 작업은 네트워크 없이 fake client로 검증한 코드/테스트 보강이다. 현재 runtime kill switch `all_block` 상태는 별도 문제이며, 이 세션에서 해제하지 않았다.
- **⛔ 차단/대표님 결정 필요**: 실제 runtime 적용은 `.env`에서 `CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_ENABLED=1` 같은 값 변경과 kill-switch/reset 운영 판단이 필요하므로 별도 승인 없이는 수행하지 않았다.
- **➡️ 다음 단계**: 네트워크/runtime 문제가 안정되면 monitored `binance_virtual`에서 실제 testnet entry fill 후 disaster STOP 주문 생성, open-order 확인, reconnect reconciliation까지 검증한다.

1. Work goal:
   - 네트워크 단절 시 로컬 close 가정이 아니라 Binance 서버에 남는 reduce-only disaster SL을 준비하는 Phase 5 안전장치를 보강한다.
   - 기존 dynamic/local SL 관리값은 유지하고, 서버측 fail-safe stop만 기존 SL보다 바깥쪽으로 둘 수 있게 한다.

2. Changed files:
   - `engine/execute/execution/binance_virtual.py`
   - `tests/test_imp_a2_limit_and_native_protection.py`
   - `pipeline/results/session_20260526_1100_exchange_native_disaster_stop.md`
   - `pipeline/improvements/PHASE_STATUS.md`

3. Summary:
   - `engine/execute/execution/binance_virtual.py`에 default-off disaster stop 설정을 추가했다:
     - `CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_ENABLED`
     - `CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_BUFFER_BPS`
   - buffer는 기존 strategy SL에서 더 바깥쪽으로 적용된다:
     - LONG: stop price lower
     - SHORT: stop price higher
   - buffer typo로 의미 없는 과대 stop이 만들어지지 않도록 extra buffer는 500 bps로 clamp 한다.
   - `BinanceFuturesVirtualBroker.place_disaster_stop_order()`를 추가했다.
     - 현재 포지션이 있어야만 동작한다.
     - `STOP_MARKET`, reverse side, `reduceOnly=True`, `client_order_id` prefix `dsl-`만 사용한다.
     - invalid/missing stop price는 주문하지 않고 warning 후 empty result를 반환한다.
     - `position.stop_loss`를 overwrite 하지 않는다. 로컬/LLM dynamic SL과 서버측 disaster SL을 분리하기 위한 의도적 설계다.
   - entry fill 후 자동 hook은 다음 우선순위로 동작한다:
     - `CRYPTO_EXCHANGE_NATIVE_PROTECTION_ENABLED=1`: 기존 STOP+TP protective path 사용.
     - 그 외 `CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_ENABLED=1`: STOP 전용 disaster path 사용.
     - 둘 다 켜진 경우 STOP 중복 발주를 피하기 위해 기존 STOP+TP protective path가 우선한다.
   - 실제 Binance 호출은 수행하지 않았다. 모든 broker 검증은 fake client 기반으로 진행했다.
   - 현재 `data/kill_switch.json`의 `all_block` 문제는 이 작업 범위 밖이며 해제하지 않았다.

4. Tests run and result:
   - `python3 scripts/task_packet.py --goal "Phase 5 exchange-native disaster stop hardening" --paths engine/execute/execution/binance_virtual.py engine/execute/execution/paper_broker.py tests/test_imp_a2_limit_and_native_protection.py pipeline/improvements/PHASE_STATUS.md`
     - Result: passed; active Phase 3, runtime baseline `binance_virtual`, execution/safety review required.
   - `python3 -m py_compile engine/execute/execution/binance_virtual.py engine/execute/execution/paper_broker.py tests/test_imp_a2_limit_and_native_protection.py`
     - Result: passed.
   - `python3 -m pytest tests/test_imp_a2_limit_and_native_protection.py -q`
     - Result: passed, 33 tests.
   - `python3 -m pytest tests/test_imp_a2_limit_and_native_protection.py tests/test_binance_virtual_broker.py tests/test_p0_3_binance_virtual_short_side.py tests/test_executor.py tests/test_executor_exit_integration.py -q`
     - Result: passed, 59 tests.
   - `python3 scripts/safety_invariant_check.py --paths engine/execute/execution/binance_virtual.py engine/execute/execution/paper_broker.py tests/test_imp_a2_limit_and_native_protection.py pipeline/improvements/PHASE_STATUS.md`
     - Result: PASS.
   - `python3 scripts/prompt_drift_audit.py`
     - Result: PASS.
   - `python3 scripts/safety_invariant_check.py --paths engine/execute/execution/binance_virtual.py engine/execute/execution/paper_broker.py tests/test_imp_a2_limit_and_native_protection.py pipeline/improvements/PHASE_STATUS.md pipeline/results/session_20260526_1100_exchange_native_disaster_stop.md`
     - Result: PASS.
   - Session result required-field check with `rg`
     - Result: passed.
   - Trailing whitespace check with `rg -n "[ \t]+$" ...`
     - Result: no matches.
   - `python3 - <<'PY' ... get_kill_info() ...`
     - Result: current kill switch still `active=True`, `mode=all_block`, `reason=binance_outage_consecutive_fails_5`, `should_block_entry=True`, `should_block_exit=True`.
   - `python3 scripts/crypto_ledger_audit.py --json`
     - Result: passed; `open_positions=0`, `position_state_records=0`, `broker_position_records=0`, all issue counts 0.
   - `bash scripts/restart_bot.sh --status`
     - Result: one running bot, `PID=24712`.

5. Checks before next task:
   - Do not claim native disaster stop is operationally proven on Binance testnet yet. This session verified code paths and payload behavior with fake client only.
   - Do not enable the new env flag or reset kill switch without 대표님 approval.
   - When network/runtime is usable, verify the next testnet entry fill creates the expected reduce-only STOP_MARKET and that it remains present if the bot process is stopped.
   - After reconnect, verify local position metadata, exchange open orders, and trade log remain consistent.

6. Phase impact:
   - Phase 5 remains PARTIAL.
   - Phase 5-A evidence is strengthened: default-off STOP/TP already existed; this session adds a STOP-only disaster SL path for network-outage backstop and tests no-local-SL-overwrite behavior.
   - Phase 3 remains ACTIVE/PARTIAL and is unchanged. Current action-evidence collection is still blocked by the prior `all_block` kill switch state.

7. Ideas found:
   - None.

8. Applied now:
   - Added default-off disaster SL env controls and bounded buffer parsing.
   - Added `place_disaster_stop_order()` with reduce-only STOP_MARKET payload, direction-safe tick normalization, invalid-stop skip behavior, and local strategy SL preservation.
   - Added automatic entry-fill hook that uses disaster STOP only when full STOP+TP native protection is not enabled.
   - Added tests for default-off/env-on, long/short widened stop placement, invalid stop skip, auto hook, and duplicate-prevention precedence.

9. Deferred to phase:
   - Phase 5: monitored `binance_virtual` testnet validation of actual disaster STOP order creation after an entry fill.
   - Phase 5: reconnect/open-order reconciliation and exchange-history-backed SL/TP/trade-log consistency evidence.
   - Phase 5: decide whether failed disaster STOP placement should trigger a new entry-only kill switch or entry policy block after fill.

10. Blocked items requiring 대표님 decision:
   - Runtime activation requires explicit approval to change environment values such as `CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_ENABLED=1`.
   - Current `all_block` kill switch reset remains a separate safety decision and was not performed in this session.

11. Roles/agents used:
   - Lead/Researcher: inspected Phase board, broker implementation, and native protection tests.
   - Lead/Execution-Safety Reviewer: verified reduce-only payload behavior, duplicate STOP avoidance, no local close assumption, and safety invariant pass.
   - Lead/Coder: implemented the disaster stop path and tests.
   - Lead/Documentation Curator: recorded this result and updated the Phase board.
