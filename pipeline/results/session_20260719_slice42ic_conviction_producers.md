---
type: session_result
date: 2026-07-19
slice: 42i-c (conviction 4그룹 증거 생산자 + 실 LevelBook)
component: 08_manage, 00_app
tags: [crypto, flow_v3, manage, conviction, evidence, log-symmetric, learning-loop]
---

# 슬라이스 42i-c — conviction이 중립 상수에서 실측 soft-band로

## [원인/목표]
42d conviction 종합기·42e conviction-scaled payoff·42c EXIT_OR_REDUCE 완화 seam이 전부 `_NEUTRAL_CONVICTION`(delta 0) 고정으로 사문 상태 + manage frame의 LevelBook이 UNUSABLE 플레이스홀더라 구조 트레일 앵커도 사문.

## [수정 내용]
- `manage/evidence.py` 신설 — 순수 4그룹 생산자(**anchor 전 수치 출처 명시** — 0-A): momentum(EMA9/21 기울기/ATR tanh × quality(ADX 25=Wilder 추세경계·Hurst 0.55=indicators docstring)) · structure(swing HL/LH tanh(Δ/3ATR=V2)+VPVR major closer·strength+invalidation room(R-단위 self-anchor)) · volume_flow(taker+crowd_z contrarian 2σ) · derivatives(funding 0.003=V2 극단값·LSR contrarian). liquidity/event = 결측(재정규화 안전 — 42i 후속). OI 변화 성분 = 단일 스냅샷이라 제외(추정 금지).
- 실 LevelBook: `build_level_book(snapshot, LevelConfig())` — scan 기본 config와 fingerprint byte-identical(재사용 불가 사유: scan은 book 미발행·snapshot만 발행 — 순수함수 재빌드가 이원화 0).
- **검수 봉합 5건**: ①**ratio 로그 대칭**(양 렌즈 교차 실증 — `tanh(r−1)`은 매수 2배 +0.76 vs 매도 2배 −0.46 비대칭·가산 미러 테스트가 은폐) → `tanh(log r/log 2)`(r=2 등가 보정 byte-identical·r↔1/r 홀함수) + 1/r 미러 테스트 교체. §3-K 전수 grep: V3 동류 0(V2 palette에 동류 존재 — 스코프 밖 보고) ②candle 그룹 실 age(H1 10시간 stale에도 full weight이던 구멍 → 마지막 확정봉 기준 age·half_life 7200s=TF×2) ③quality 부재 시 중립 prior 0.5(fail-open 1.0 봉합 — 프로덕션 H1 268봉에선 미발동) ④편측 VPVR 거리 감쇠(1틱과 수십 ATR 동일값 봉합 — 3·ATR 스케일 재사용·ATR 부재 abstain) ⑤trail 테스트 실경로(M3 `_closed_candles`) 고정 + UNUSABLE→DEGRADED 내러티브 정정.

## [영향 범위]
soft 경로만(conviction은 하드게이트 불가 — 구조확정 5). classifier/priority/conviction 종합기 무수정. 하드 fact 루프 회귀 0.

## [검증 결과]
- lead 직접: `pytest tests/auto_trade` → **1740 passed in 20.54s**(1713→+22→봉합 +5, 회귀 0) · safety_invariant PASS.
- 2렌즈 REFUTE: **S0=0·lookahead 0**(quant가 전 TF closed-bar 검증·field VALID+event_time 게이트 추적으로 확정). 정확 판정(교차): thesis-orientation 부호 5성분 전수·room 식·VPVR /mark 상쇄 대칭·H<0.5 클립(반전 아님)·fingerprint. 봉합 5건 전부 처리. quant 지적 volume_flow 극성 희석(taker 추세 × divergence contrarian 자기상쇄)은 42d 그룹 분류 소관 — docstring 명시+42i-d 판정 이관.

## [남은 위험 요소]
- **forward-tuning 다이얼**(09 IC 확정 대상 — 코드 주석 명기): contrarian 부호(V2 미확정)·ratio_log_scale·candle_half_life·quality_floor·field_half_life. 가중 prior과 동급 "final 아님".
- volume_flow 극성 분리 여부 = 42i-d 판정 · M3/H1 교차 lane(M3 미fetch 시 trail 침묵 abstain) latent 문서화.
- 다음: 42i-d(soft fact 1차 4종 + REGIME_TRANSITION — 이제 R/MFE·conviction 재료 완비).
