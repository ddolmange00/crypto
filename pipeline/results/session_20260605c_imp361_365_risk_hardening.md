# Session Result — IMP-361~365 risk_engine/kill_switch 강건화

> 2026-06-05 · Codex 안전감사 후속 · gate CLEAN (S0/S1=0)

## 목표

전 총괄 Codex 안전감사에서 발견된 pre-existing risk_engine/kill_switch 결함 5건(S0×1, S1×4)을
실거래 차단(paper/testnet) 환경의 로직 정합성 + 정직한 net-R 관측(청산 갇힘=데이터 오염) 위해 처리.
전부 단일 플래그(default ON, 버그/정합성 수정), self-contained, OFF=기존동작.

## 변경 파일

- `engine/risk/risk/kill_switch.py` — IMP-361
- `engine/risk/risk/risk_engine.py` — IMP-362/363/364/365 + Codex F1/G1/G2/G3/H1
- `engine/execute/execution/paper_broker.py`, `engine/execute/execution/binance_virtual.py` — IMP-363 broker preflight (F5: settings SSOT)
- `config/settings.py` — 플래그 4종 + _env_bool 오버라이드
- `bot.py` — scan/WS 진입 컨텍스트 producer mark 보강 + WS daily_pnl(F1) + `_build_entry_mark_prices`/`_entry_mark_cache`(H2) + risk_engine.enable_persistence 배선(IMP-365)
- `main.py` — IMP-365 enable_persistence 배선 + 실패 경고(F6)
- `tests/test_imp361_365_risk_hardening.py` — 신규 28 테스트(ON/OFF 양방향)

## 5건 + Codex 라운드 요약

| ID | Sev | 결함 | 수정 | 플래그 |
|---|---|---|---|---|
| IMP-361 | S0 | kill 파일 손상 시 진입 fail-OPEN | 손상=불확실→진입 fail-CLOSED, 청산 무영향, 복구=reset_kill | `CRYPTO_KILL_FAIL_CLOSED_ENABLED` |
| IMP-362 | S1 | equity≤0 가 reduce_only 청산 차단 | reduce_only 면제(진입은 유지) | `CRYPTO_REDUCE_ONLY_EQUITY_EXEMPT_ENABLED` |
| IMP-363 | S1 | universe 밖 reduce_only 청산 차단(risk+broker 3곳) | reduce_only 면제, broker는 settings SSOT(F5) | `CRYPTO_REDUCE_ONLY_SYMBOL_EXEMPT_ENABLED` |
| IMP-364 | S1 | heat 후보 mark만→기존 포지션 누락→cap 우회 | producer fresh-mark(mono TTL+epoch) 보강 + side-aware 보수결합 + fail-closed | `CRYPTO_PORTFOLIO_HEAT_FAILCLOSED_ENABLED` |
| IMP-365 | S1 | daily/연속손실 재시작 0 초기화 우회 | KST 디스크 영속(RLock+unique tmp+손상 fail-closed) + loss-gate 내부 SSOT 병합 | `CRYPTO_RISK_STATE_PERSIST_ENABLED` |

### Codex 적대검증 3라운드(전부 accepted·해소)
- R1 F1(WS/stale loss-gate 우회)·F2(KST)·F3(lock/tmp race)·F4(heat entry_price 과소계산)·F5(broker env vs settings)·F6(main silent pass)
- R2 G1(손상 risk_state fail-open)·G2(loss-gate 락밖 읽기)·G3(stale mark > extreme)
- R3 H1(저장 미확인 복구)·H2(fresh-mark age 미검증)·H3(0-PnL 복구 미트리거=S2 defer)
- R4 H2-2(_monitor_last_good_price 무 timestamp) → timestamped 캐시
- R5 epoch 재사용(같은 심볼 재오픈)·monotonic TTL → opened_at epoch + time.monotonic
- R6 **"S0/S1 잔존 없음"** + S2(epoch 예외 fail-closed) 적용

## 검증 (v3 evidence)

1. Code: 위 파일. 2. Test: 신규 28 + 전체 **3476 passed / 0 fail**.
3. Validation tool: `python3 scripts/safety_invariant_check.py` → PASS.
4. 독립 2차: Codex(gpt-5.5, xhigh) /codex-safety 6라운드 → **S0/S1 잔존 없음**.
5. Operational: ⚠️ **봇 재시작 필요**(bot.py 변경 — 현 실행 PID 미반영). 재시작 후 관측 항목 아래.

## Defer / 잔존

- **H3 [S2]**: risk_state 손상 상태에서 정확히 realized_pnl==0.0 인 reduce_only 청산은 corrupt 복구를 트리거하지 않음(caller가 non-zero일 때만 record_trade_result 호출). 발생조건 복합 희소 + non-zero 체결 1건/재시작-후-valid-rewrite로 복구. 별도 추적.
- IMP-364 대안(recent_high 를 매 cycle 추적)은 chandelier SL 거동 변경(stop_loss_logic)이라 의도적 보류 — 별도 IMP 후보(백테 동반).

## 재시작 후 관측

- 부팅 로그: `[IMP-365] risk state 복원 ...`(영속 동작) / kill 손상 시 `진입 FAIL-CLOSED`.
- portfolio heat(0.15) 가 이제 전 오픈 포지션 포함 → 다포지션 진입 차단 빈도 변화 관측(정상 — 기존 우회 수정).
- reduce_only 청산이 equity≤0/universe밖/손상상황에서 막히지 않는지(net-R 오염 방지).

## 롤백

각 플래그 `.env`에 `=0` 후 재시작. (예: `CRYPTO_KILL_FAIL_CLOSED_ENABLED=0`)
