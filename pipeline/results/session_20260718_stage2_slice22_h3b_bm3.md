---
type: session_result
date: 2026-07-18
slice: stage2-22 (H3b)
component: 03_strategy, 04_scenario, weapons
tags: [crypto, flow_v3, stage2, BM3, supertrend, M5, H3b]
---

# Stage 2 슬라이스 22 — H3b: BM3_day5m_transition_day (SuperTrend organ + M5 최초 선언)

## [원인/목표]
H3 분할(슬라이스 21 판정)의 두 번째 묶음 — SuperTrend organ 신설과 M5 CandleRequirement 최초 선언이 선행 갭이던 BM3.

## [수정 내용]
- organ 가산(`pattern_primitives.py` — git diff 111 insertions·삭제 0): `_wilder_atr_series`·`SuperTrendPoint`·`supertrend`(legacy `day_5m_signal.py:59-153` final band lock 포함 이식).
- `weapons/BM3_day5m_transition_day/`: ST(10, 3.0) flip 트리거 + HTF EMA20/50 정렬(fail-closed) + chop 게이트(|ema20−ema50|<0.5×ATR14 — legacy env 토글은 도리에 따라 상시 다이얼로) + vol 1.2×prior-10-mean(기존 organ 재사용). BOTH. regime={TREND,TRANSITION}.
- **M5 CandleRequirement 최초 선언**(freshness 300s=1봉) — legacy 15m silent fallback 이식 금지, M5 부재→`required_candles_insufficient:5m` fail-closed 테스트 증명. producer 실공급 = Stage 3 배선 이관.
- entry = IMPULSE_LEG **상반부** 레그(midpoint(ST,close)→close) — SL(대개 ST line)이 전체-레그 하단과 겹치는 구조 회피. SL<entry 강보장은 양 렌즈 수학 증명으로 확정.
- SL = min/max(ST line, entry∓0.5×ATR)(legacy :249/:258 계승). target = LevelBook fail-closed. 로스터 **15 ACTIVE**.
- 검수 보완 3건: ①H1 52봉 절단 제거(chop 게이트 약화 버그 — full 시리즈, A5 동형) + H1 lookback_parameter 배선 ②docstring legacy 인용 오류 정정(volume baseline은 parity — ATR만 trigger-folded 차이) ③AnchorKind.IMPULSE_LEG 절단 규칙 무기-소유 계약 주석.

## [영향 범위]
V3 트리 한정: organ 가산 + 무기 1패키지 + 로스터 테스트 4파일 + 신규 테스트 1파일(+models.py 주석). execute/risk/infra/기존 무기 무접촉.

## [검증 결과]
- 2렌즈: grok(random 20시드 organ↔legacy **byte 대조 0 mismatch** — SuperTrend parity FULL) + quant(5봉/40봉 픽스처 손계산 전항 일치·4방향 SL·REFUTE 8건 기각). **S0=0·S1=0 양 렌즈 일치.**
- pytest tests/auto_trade / compileall / safety — 보완 포함 최종 수치는 커밋 메시지 참조.

## [검수 findings 판정표]
| # | finding | 렌즈 | 판정 | 처리 |
|---|---|---|---|---|
| 1 | **H1 52봉 절단 → EMA50 미수렴 → chop 게이트 약화**(legacy/A5 비일치) | quant S2 | **accepted(버그)** | 절단 제거+lookback_parameter 배선(보완 1) |
| 2 | IMPULSE_LEG 절단 규칙 무기별 상이(BM3만 상반부) | grok S2·quant S2 수렴 | accepted latent | kind 선언부 계약 주석(보완 3) + 세션결과 기록. 현 소비자 전부 owner-scoped라 라이브 영향 0 |
| 3 | 상반부 entry: SL<entry 불성립 주장 | 양 렌즈 REFUTE 시도 | **REJECTED(증명 성립)** | Case A/B + short 미러 수학 증명, 극단은 :167-170 fail-closed |
| 4 | docstring legacy 인용 오류(volume baseline trigger-folded 주장) | quant S3(0-A A-2) | accepted | 정정(보완 2) — 실제 volume은 parity, ATR만 차이 |
| 5 | SL-ATR trigger 제외 → 급변동 flip에서 legacy보다 타이트 | grok S2·quant S2/S3 | accepted-as-intended | closed-bar 규율 문서화, ST line이 대개 binding이라 영향 한정 |
| 6 | HTF flat fail-open(legacy)→fail-closed | grok S2 | accepted-as-intended | 브리프 판정 3 — CandleRequirement 선행 차단으로 도달 불가 경로 |
| 7 | prior_window_mean_volume 0-vol drop vs legacy 0 포함 | grok S2 | accepted-as-intended | 0-vol 봉=데이터 결함 방어. 전 양수면 동일 |
| 8 | reliability 0.60/0.62 | grok NIT·quant 확인 | accepted | BM2 가족 계승(발명 아님) — 페이퍼 튜닝 대상 |
| 9 | SuperTrendPoint line 양수 미강제 | grok NIT | defer | BM3가 st_line>0 가드. organ 단독 재사용 시점에 강화 |
| 10 | manifest 라인 인용 드리프트 | quant S3 | accepted | 정정(보완 2) |

**S0 잔존: 없음.**

## [남은 위험 요소 / 이관]
- M5 producer 실공급(WS kline_5m→snapshot) = Stage 3 배선 이관(계약 선언·fail-closed 완료).
- IMPULSE_LEG 공유 소비자 신설 시 BM3 반레그 스팬 고려(#2 — kind 주석이 가드).
- 페이퍼 관찰: chop 게이트 실발동률(수정 후)·M5 flip 빈도.
- SuperTrendPoint 양수 강제(#9)·TP LevelBook 대체의 R:R 특성 변화 = 후속.
