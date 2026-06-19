# 세션 결과 — 2026-06-05 (세션 b: IMP-246 WS 이벤트형 엔진 배선)

> 봇: paper 모드 가동(PID 70131). 실거래 차단 정책 불가침. 전체 회귀 EXIT=0 유지.
> 선행 세션: `session_20260605_imp355_356_errors_safety.md` (세션 a).

## 완료 작업

### IMP-246 잔여 — WS 이벤트형 2종 fast_path 배선 ✅ gate CLEAN

**목표**: REGISTRY IMP-246 "남음" 항목 — Tier1FundingCliff(`evaluate(MarkPriceEvent)`)·Tier1LiquidationReentry(`on_event(LiquidationEvent)` + `poll`) 를 `engine/infra/ws/fast_path_runner.py` WS 경로에 배선. 신호 엔진/Tier1Dispatcher 는 이미 구현·테스트 완료 상태였고, **WS 인입 경로(파싱 + 라우팅 + poll loop)만 부재**였음.

**변경 파일**:
- `engine/infra/ws/fast_path_runner.py` (구현)
- `tests/test_imp_a1_fast_path_runner.py` (테스트 +15건)

**배선 내용**:
1. **markPrice@1s → FundingCliff** — `_client.on_mark_price` 는 이미 dispatcher 에 enqueue 중이었으나 `_handle_tier1` 라우터가 MARK_PRICE 를 무시(주석 "현 단계 미사용")했음. → `_on_mark_price()` 핸들러 추가: payload(`p`/`r`/`T`/`E`) → `MarkPriceEvent` → `Tier1FundingCliffSignal.evaluate()` → 발화 시 `signal_callback`.
2. **forceOrder → LiquidationReentry** — `_client.on_force_order(self._dispatcher.enqueue)` 등록 신규 추가(기존엔 depth/trade/mark 만). `_on_force_order()` 핸들러: payload `o`(order dict)의 `S`(side)/`ap`(avg price)/`z`(filled qty)/`T`(trade ts) → `LiquidationEvent` → `Tier1LiquidationReentrySignal.on_event()` 큐잉.
3. **liquidation poll loop** — LiquidationReentry 는 delay 후 성숙하는 pending 큐 구조라 주기 poll 필요. `_poll_liq_loop()` daemon task(start 시 생성, stop 시 cancel+await)가 `CRYPTO_LIQ_POLL_INTERVAL_SEC`(default 5s)마다 심볼별 성숙 pending 을 `mark_price` 캐시로 발화.
4. `_handle_tier1` 라우터에 MARK_PRICE/FORCE_ORDER 분기 추가.

**Binance payload 필드 검증 (0-D)**: `binance_ws_client.py:363,378` 가 combined stream 의 `data` dict 를 `StreamEvent.payload` 로 그대로 전달함을 확인. forceOrder data `{"e","E","o":{"S","ap","z","T"..}}` → `payload.get("o")` 정확. markPrice data `{"p"(mark),"r"(funding),"T"(next),"E"(event)}` 정확. `ev.symbol` 은 client 가 stream name 에서 대문자 정규화한 값.

### Codex 안전 감사 (codex-safety xhigh) — S0/S1=0 gate CLOSED

| Severity | Finding | 분류 | 처리 |
|---|---|---|---|
| S2 | callback 동기 호출(`bot.send` urlopen) 시 WS loop blocking | accepted | **defer** — 기존 `_on_depth`(OBI)와 동일 패턴. IMP-246 신규 아님. 현 notification-only. executor 연결(IMP-A1-b) 시 `asyncio.to_thread` offload 대상. |
| S2 | FundingCliff stateless → markPrice@1s 매 틱 발화(최대 600회/심볼/cliff window) | accepted | **즉시 수정** — per-symbol cooldown(`_fund_last_fire_ms`, `CRYPTO_TIER1_COOLDOWN_SEC` 300s 재사용) 추가. |
| S2 | `_last_mark_price` 가 price 만 저장 → reconnect/지연 후 stale 가격으로 liq 발화 | accepted | **즉시 수정** — `(price, ts_ms)` 튜플 캐시 + `CRYPTO_MARK_PRICE_MAX_AGE_SEC`(60s) 초과 시 poll skip. |
| S2 | FundingCliff/LiquidationReentry 신호가 risk gate+executor 미경유 | accepted(설계상 reject as bug) | bot.py:4459 주석 "executor 직결 X — paper monitoring 후 IMP-A1-b" 명시. 현 단계 notification-only 설계. |
| — | mainnet leak / kill bypass / invalid side pass-through / cache-miss KeyError / paper-mode bypass / `_liq_event_count` 오계수 / cancel deadlock | **rejected** | Codex 직접 확인 — 위반 미발견. |

신규 env(롤백/튜닝):
- `CRYPTO_LIQ_POLL_INTERVAL_SEC` (default 5) — liquidation poll 주기
- `CRYPTO_MARK_PRICE_MAX_AGE_SEC` (default 60) — stale mark_price guard
- `CRYPTO_TIER1_COOLDOWN_SEC` (기존, default 300) — FundingCliff 발화 쿨다운 재사용

### 검증
- IMP-246 테스트 **34건 PASS**(기존 19 + 신규 15: funding cliff 발화/cooldown/stale/metrics, liq queue/poll/min-notional/invalid payload).
- 전체 회귀 **3464 PASS**(회귀 0).
- import OK + `bot.py` py_compile OK.

## ⚠️ 라이브 활성화 상태 (정직 기록)

**IMP-246 배선은 코드 완료·테스트 검증됐으나 현재 운영(paper)에서 비활성**:
- `CRYPTO_WS_FAST_PATH_ENABLED` 는 `.env` 미설정 → **default OFF**.
- `bot.py:4456 if not _paper_mode and _fpr_enabled()` → 현 봇은 paper 모드라 fast_path 자체가 시작 안 됨(IMP-353: paper 는 testnet WS 소켓 완전 차단 불변식).
- 라이브 검증 = **`binance_virtual` 모드 + `CRYPTO_WS_FAST_PATH_ENABLED=1`** 필요(별도 트랙 5-W WS 스프린트).
- 활성 시에도 현 단계는 **notification-only**(텔레그램 알림 + 로그). executor 직결은 IMP-A1-b(paper monitoring 후).

**롤백**: `CRYPTO_WS_FAST_PATH_ENABLED=0`(또는 미설정 — 현 상태).

## 현재 상태 (인수인계)
- 봇: paper 모드 PID 70131, 정상. mfe_path.jsonl 누적 중(IMP-356 관측).
- paper 표본: 6 청산 — IMP-357 cohort 임계(n≥10~30) 아직 미달 → IMP-357 은 데이터 게이트로 대기.
- 전체 회귀 EXIT=0.

## 다음 작업 (우선순위)
1. **IMP-357 Low-vol 진입 게이트**(★fee-drag 근본) — paper/mfe_path cohort 표본 누적(n≥10~30) 후 `scripts/analyze_mfe_path.py` 로 임계 결정 → 구현. 그 다음 358/359/360. **데이터 게이트라 표본 대기 필요.**
2. **칩 2개**(독립): `매크로 regime dict.getattr 버그`(task_b1a545df) / `risk_engine/kill_switch 안전 강건화`(task_8435a1f7) — 둘 다 pre-existing, paper 실손 0.
3. P2 net-R 재평가(IMP-347/348/Phase3) / P4 IMP-351 아키텍처 — 안정 구간.
