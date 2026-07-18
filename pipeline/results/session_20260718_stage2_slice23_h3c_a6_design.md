---
type: session_result
date: 2026-07-18
slice: stage2-23 (H3c 설계 패스)
component: 03_strategy
tags: [crypto, flow_v3, stage2, A6, design-pass, H3c]
---

# Stage 2 슬라이스 23 — H3c: A6_breakdown_short_swing 설계 패스 (스코프 컷 판정)

## [원인/목표]
A6는 H3 조사에서 갭 최다(H4/D1 최초·organ 3종·YAML 의존·funding 독트린) — 구현 전 별도 설계 패스로 판정. targeted researcher 실측(approach_character 수식·organ 2종 내부·YAML 라이브 값·score 역할) 기반.

## [lead 판정 10건]
| # | 판정 | 근거(실측) |
|---|---|---|
| 1 | **score 시스템 이식 제외** | score는 순수 가산·기록 경로(breakdown_signal.py:198-222 — 어떤 값이어도 return None 없음). 발화 차단은 별개 하드게이트뿐. V3 grade/사이징=08 conviction·09 calibration 소관 |
| 2 | **D1 선언 불필요·find_divergence 이식 제외** | 1d(−2)·div(±20/15/−5)는 score 기여만 → 발화 집합 불변. 점수-차단-금지(구조확정 5) 정합 |
| 3 | **4h 강상승 차단 = 명시 detector 게이트 이식 → H4 CandleRequirement 최초 선언** | :162-171 독립 하드게이트(price>EMA20 ∧ EMA20>EMA50 → 무발화). producer 실공급=Stage 3 이관(M5 패턴) |
| 4 | **analyze_volume strong_buy 차단 이식 제외** | 차단 도달=3요소 전부 양(+)일 때만 score≥12(극히 드묾 — 발화 영향 미미). 내부가 점수 합성층(−20..+20 clamp)이라 V3 원칙과 충돌 소지, 축소 이식은 왜곡. via-negativa. 발화 소폭 확대는 페이퍼 관찰 |
| 5 | **eval_short_setup_quality 부분 이식**: candles축=`directional_reversal_pattern`(SHORT) 재사용(도지·인사이드바 제외로 legacy보다 좁음=fail-closed 수용), healthy축=소형 organ 신설(avg5/avg20 vol-decay ≤−10% while bouncing(>min(close[-10:])×1.02), not-bouncing→healthy — reversal_candle.py:196-226 수식 그대로) | 게이트 semantics: "healthy OR 약세패턴≥1"이면 통과 |
| 6 | **approach_character orderly 게이트 이식**(신설 organ): RSI14+6봉 speed(±3%)+vol_ratio(20봉 prior mean). 차단=panic-저항-접근 ∧ thesis_aligned is False만(`approach_character.py:88-121`) — ambiguous/None은 통과(legacy `is False` 검사 계승) | 프로젝트 검증 연구(지지 반등 vs 붕괴=접근의 성격) 기반 판별자. 좁은 수술 게이트라 과차단 아님 |
| 7 | **funding 게이트 = legacy 방향 유지**(f>+0.0005 차단), field_requirements(funding_rate — RF4 선례) | 독트린 역방향 인지 주석(기왕 판정: 백테 미입증 blanket flip 금지, memory `project_breakdown_funding_gate`). 페이퍼 실측 후 교정 후보 |
| 8 | **임계값 = YAML 라이브 셀 계승**(엔진 fallback 상수는 dead-path — 이식 금지): pullback 1.00%(btc.scalp.neutral — entry는 scalp 셀 단일 lookup이 legacy 사실), rsi_low 30, **SL 1.50×ATR**(btc.swing.neutral 실측 — ⚠정정 2026-07-18 슬라이스 24: 본 판정 초안의 1.80은 researcher 표 오류(=fallback 상수 오기 주석·"off" 셀 값)를 계승한 것. coder escalate → lead가 YAML `:105` 직접 확인해 1.50 확정). major_alt 값(0.80)은 주석 병기, 심볼 분화=캘리브레이션 소관 | threshold_resolver 우선순위 실측: env 0건·engine_params 부재 → YAML 셀이 라이브 |
| 9 | **style=swing 고정**(로스터 라벨). legacy의 score≥60 swing 승격 로직은 score 비이식과 함께 제거 — E-TC patience는 C1/C2 swing 선례(4500s) 미러 | :229-235는 raw score 사용 latent 불일치(researcher S2)도 함께 소멸 |
| 10 | **SHORT 단방향**(legacy `side="short"` 고정 :298 — C1 선례). detector 1개(STRUCTURE), reliability=C2 bear 가족 미러 다이얼 | 방향 확장은 별도 전략(대칭 롱은 A5/A_pullback이 커버) |

**구현 스코프(슬라이스 24)**: 무기 1(A6) + organ 2(approach_character 분류·vol-decay healthy) + H4 CandleRequirement 최초 선언. 게이트 체인 = funding(field)→1h close≤EMA20→15m 데드캣 pullback(1.00%)→RSI≥30→4h 강상승 차단(H4)→setup quality(healthy OR 패턴)→orderly(panic-저항만 차단).

## [researcher 실측 요지] (원문=태스크 로그)
- approach_character: 21봉 미달→None(V3 캔들 하한이 더 높아 도달 불가), vol_ratio 분모=prior-20 mean(0 포함 — `prior_window_mean_volume`의 0-drop과 차이, organ 재사용 시 문서화).
- eval_short_setup_quality <10봉 default가 소비부에서 조용한 차단(fail-closed 미문서 — V3 이식 시 명시).
- V3 MarketOverlay 전수(8종)에 panic/orderly류 없음 — 등가물 부재 확정.
- YAML 폴백 체인·vol_state 곱연산 층은 V3 config 정책과 충돌 — 값만 계승, 층 구조 비이식.

## [남은 위험 요소]
- H4 producer 실공급 = Stage 3 이관(M5와 동일 — 계약 선언·fail-closed).
- strong_buy 게이트 제외(#4)·도지/인사이드바 제외(#5)의 발화 집합 변화 = 페이퍼 관찰.
- funding 방향(#7) = 페이퍼 실측 후 재판정.
- classify_symbol_tier의 ETH/SOL/XRP 매핑 미확인(researcher) — V3 단일 다이얼 채택으로 무영향.
