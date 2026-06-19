# 세션 결과 — IMP-272 Tier1 liquidation pending TTL/prune (task #18)

> 작성: 2026-05-31. 상태: **코드 완료·검증 완료**. 봉 재시작 불필요(dispatcher 휴면 — 런타임 무영향).
> 선행 인계: `pipeline/results/session_20260531_task18_handoff.md`.

## 1. 목표
task #18 Tier1 이벤트형 신호(liquidation/OBI/funding) **휴면 결함 정밀조사 완료 후 결함 선수정**.
주인님 결정(2026-05-31): **"liquidation 결함 수정만"** — 배선은 v3 `5-W WS Event Execution Sprint`로 이연.

## 2. 정밀조사 결론 (Tier1 4파일 전수)
| 파일 | 판정 |
|---|---|
| `tier1_liquidation_reentry.py` | **HIGH 결함** — TTL/prune 없음 → 누수 + stale 발화 |
| `tier1_dispatcher.py` | MED(double-consume, 사용패턴)·LOW(no-lock, 멀티스레드 시만). 휴면이라 미수정 |
| `tier1_obi_extreme.py` | **clean** — max_age 500ms + clock-skew 가드, `_last_tfi` 심볼당 단일슬롯 |
| `tier1_funding_cliff.py` | **clean** — stateless. 단 배선 시 dispatcher 쿨다운 필수(1초 markPrice마다 발화) |

→ 실코드 수정 대상은 liquidation 1건뿐. 나머지는 "배선 규율"이지 휴면 자체 버그 아님.

## 3. 변경 파일
- `engine/decide/signal/tier1_liquidation_reentry.py`
  - env 리더 2개 추가: `liquidation_pending_ttl_sec()`(default 300), `liquidation_max_pending_per_symbol()`(default 100).
  - 생성자에 `pending_ttl_sec`/`max_pending_per_symbol` 주입 파라미터 + `_ttl_ms`/`_max_pending`.
  - `_prune_expired(symbol, now_ms)`: `now > ready_ts+ttl` 폐기. `_enforce_cap(symbol)`: 초과분 oldest drop.
  - `on_event`(event.ts_ms 기준)·`poll`(now_ms 기준) 양쪽에 prune+cap 연결.
  - `__all__` 갱신.
- `tests/test_tier1_liquidation_reentry.py`: 신규 5테스트.

## 4. 단일 롤백 스위치
`CRYPTO_LIQUIDATION_PENDING_TTL_SEC` — `<=0` 시 prune·cap·expiry 전부 OFF = legacy 동작 그대로(cap env도 TTL>0 일 때만 활성). 롤백 1줄: `.env CRYPTO_LIQUIDATION_PENDING_TTL_SEC=0`.

## 5. 검증 (5종 evidence)
- **Code**: 위 6개 edit. settings.py 무변경(모듈 자체 os.getenv 컨벤션 유지 — 기존 liquidation env와 일관).
- **Test**: 신규 5테스트(stale 폐기/윈도우내 정상발화/never-poll 누수=1/cap=5/롤백 ON·OFF). 타깃 17 PASS.
- **회귀**: `python3 -m pytest tests/` → **2521 passed, rc=0** (회귀 0).
- **Import**: `import ... ; pending_ttl_sec()=300.0 / max=100` OK.
- **검증도구**: AST 교차검증(출력변조 대비) — `_last_tfi`는 AnnAssign이라 AST self_attrs 미포함이나 실재 확인.

## 6. 영향 범위
호출부: `tier1_dispatcher`(휴면, bot.py 미import) + 테스트뿐. `poll(symbol, now_ms, mark_price)` 시그니처 불변. 런타임 거동 무변화(휴면 모듈) → 봉 재시작 불필요.

## 7. 미결/다음
- 배선(Tier1Dispatcher/FastPathRunner) → v3 5-W 스프린트(Phase 5 게이트/리스크 안정 후). 배선 시 double-consume 택1 강제 + funding 쿨다운 활성 필수.
- 관측 트랙(별개): IMP-269 short rvol floor 0.8 + IMP-270 regime + IMP-271 net PnL → 2~4주 후 regime×rvol net 재분석.
