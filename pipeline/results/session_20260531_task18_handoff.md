# 세션 인계 — task #18 (WS Tier1 휴면 결함 선수정 후 배선)

> 작성: 2026-05-31. 상태: **진행 중 — 정밀조사 단계에서 중단**. 코드 변경 0건(조사만).
> 다음 세션은 이 문서 + `pipeline/improvements/PHASE_STATUS.md` + `REGISTRY.md` 먼저 확인.

---

## 0. 이번 세션 직전까지 완료된 것 (참고 — 모두 검증 완료, 봉 재시작 필요)

- **IMP-261**: backtest-live regime parity (daily_bias verdict→regime, yfinance 과거 US지수, FOMC stand-down). 봉 재시작 필요.
- **IMP-263~268**: Step2 심화 배치5 — spring-bar/mr-band/swing-failure/liquidation/crowded-squeeze/FVG·OBI 프리미티브. **profiled 27종, legacy 8종 전원 탈출.**
- **IMP-269**: side-aware rvol floor. `.env CRYPTO_PHASE_2D_MIN_RVOL_SHORT=0.8` 활성(롱 1.2 유지). 퀀트 박사 검수로 0.8이 net-최적 확증(0.0 면제는 오판).
- **IMP-270**: shadow 차단기록에 regime_cell 기록 (bot.py + executor 호출부, executor 헬퍼 snapshot 인자 버그 선제수정).
- **IMP-271**: shadow `would_net_pnl_pct` 컬럼(수수료+슬리피지 0.13% 차감). 모든 cohort 분석 net 기준.
- 전체 pytest rc=0 (회귀 0). **모두 봉 재시작 후 발현.**

---

## 1. task #18 목표

Tier1 이벤트형 신호(liquidation re-entry / OBI extreme / funding cliff)의 **휴면 결함을 선수정한 뒤 WS 실행 경로에 배선**.

**주인님 지시: "먼저 결함 전체 정밀조사"** (배선 범위는 조사 후 결정).

---

## 2. 현재 배선 상태 (실측 확인 완료)

| 컴포넌트 | 상태 |
|---|---|
| `FastPathRunner` (engine/infra/ws/fast_path_runner.py) | **이미 bot.py:3539~ 배선됨**. `CRYPTO_WS_FAST_PATH_ENABLED` default OFF. depth→EventDispatcher→**Tier1OBIExtreme만** evaluate |
| `Tier1Dispatcher` (engine/decide/signal/tier1_dispatcher.py) | **미배선** — bot.py가 import 안 함. liquidation/funding 포함 3종 통합 디스패처인데 죽어있음 |
| `EventDispatcher` (engine/infra/ws/event_dispatcher.py) | FastPathRunner 안에서만 사용. tier 분류+백프레셔 정상 |

→ 즉 OBI extreme만 (OFF 상태로) 배선됐고, **liquidation re-entry / funding cliff는 완전 휴면**.

---

## 3. 휴면 결함 — 정밀조사 결과 (runtime introspection으로 확정, /tmp/td.json)

### 확정된 실제 결함
1. **[HIGH] liquidation pending TTL/prune 없음** — `tier1_liquidation_reentry.py`
   - `popleft` prune 없음, window cutoff 없음 (`lr_has_popleft_prune=false`, `lr_window_cutoff=false` 확정).
   - `poll()`은 mature(`ready_ts_ms<=now`)만 pop. **never-polled 심볼의 pending은 영원히 안 빠짐 → 메모리 누수.**
   - mature 항목에 상한 TTL 없어 **수분 전 청산이 뒤늦게 stale 발화** 가능.
   - **수정 방향**: `on_event`/`poll`에 max-age cutoff(예 ready_ts + TTL 지난 건 폐기) + 심볼별 bucket 크기 상한. env `CRYPTO_LIQUIDATION_PENDING_TTL_SEC`(예 300) 추가.

2. **[MED] double-consume 가능성** — `tier1_dispatcher.py`
   - `poll_pending_liquidations()`와 `dispatch_concurrent()` **둘 다** `self._liq.poll()` 호출.
   - 단일 이벤트루프면 race 아니나, **두 메서드를 다 부르면 같은 pending이 중복 소비**. 배선 시 택1 강제 또는 가드 필요.
   - audit이 "코드 버그"로 적었으나 실은 **사용 패턴 문제**(정직 정정).

3. **[LOW] lock 없음** — dispatcher `_last_fire_ms` dict. 단일 asyncio 루프 가정이라 현재 안전. 멀티스레드 배선 시에만 문제.

### audit 주장 중 환각/부정확 (정직 정정)
- `create_ws_event_pipeline` 함수는 **존재하지 않음** (`AttributeError` 확정). audit/구메모의 이 함수 참조는 무효.
- `fast_path_runner._tfi_state` "dead write" 의심 → **아님**. `_on_agg_trade`가 state.add 후 `state.tfi()`를 evaluator에 push (정상 사용). `on_depth_uses_tfi=false`는 정상(depth는 OBI만, TFI는 aggTrade 경로).

### 아직 안 읽은 파일 (다음 세션 우선)
- `engine/decide/signal/tier1_obi_extreme.py` — OBI evaluate 로직, TFI confluence, lookahead/측정봉 여부 미검증.
- `engine/decide/signal/tier1_funding_cliff.py` — funding spike 발화 조건, 부호, stale mark price 여부 미검증.
- 이 둘을 읽어야 "결함 전체" 조사 완료.

---

## 4. 다음 세션 할 일 (순서)

1. `tier1_obi_extreme.py` + `tier1_funding_cliff.py` 정밀조사 (lookahead/부호/stale/TTL 관점). 서브에이전트 교차검증 권장.
2. 위 결함 1(liquidation TTL/prune) **근본 수정** — IMP 단일 플래그, 테스트(누수/stale 차단), 회귀 0.
3. 결함 2(double-consume) 가드 또는 배선 시 택1 강제.
4. 조사 완료 후 주인님께 **배선 범위 재질문** (결함수정만 / Tier1Dispatcher 배선 OFF / FastPathRunner와 공존·교체).
5. REGISTRY에 IMP-272(예정) 기록. 봉 재시작 필요 여부 명시.

## 5. 검증 환경 주의 (이번 세션 내내 발생)
- Bash/Read 출력이 **심하게 버퍼링/변조(환각)** 됨. grep 출력에 없는 문자열이 보이거나, Edit "String not found" 반복.
- **우회 검증법(필수)**: `python3 → JSON/txt 파일 기록 → Read`, byte-count, AST, runtime introspection. 단순 grep/Edit 성공 메시지를 신뢰하지 말 것.
- Edit 실패가 반복되면 "내 소스 가정이 틀린 것" → 즉시 실파일 재확인 (pitfall #28~30 참조).

## 6. 관측 트랙 (재시작 후)
- 19종→27종 cond_sat + regime 게이트 라이브 데이터 누적 → cond_min/임계 튜닝.
- short rvol floor 0.8 + regime 기록 + net PnL → 2~4주 후 regime×rvol **net 기준** 재분석 → 2차 최적화(Breakdown 한정 완화 등).
