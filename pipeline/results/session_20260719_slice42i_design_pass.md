---
type: session_result
date: 2026-07-19
slice: 42i (설계 패스 — soft facts·conviction 생산자·ADD 실행 분해)
component: 08_manage, 01_observe, 06_risk, 07_execute
tags: [crypto, flow_v3, manage, design-pass, soft-facts, conviction, add]
---

# 슬라이스 42i 설계 패스 — 증거 소스 실재 지도 → a~h 분해 확정

## [조사 결과 요약 (researcher opus — 상세는 본 문서가 요약, file:line은 researcher output 기준)]
- **SymbolSnapshot 실공급 = 8필드**(mark·funding·OI·LSR·taker·topLSR·crowd_divergence(+z)) + candles 5TF(M3/M5/M15/H1/H4) + MarketConditionSet(regime+overlay 2종 실생산). STALE 필드는 키 부재(.get 필수).
- **conviction 6그룹**: momentum/structure/volume_flow/derivatives = 원료 실재·정규화기만 부재(PARTIAL). liquidity = book_source 실재(코히런트 밖 — freshness 계약 필요). event = **피드 자체 MISSING**(O6 macro calendar 미구축 — conditions.py 자기문서화). 결측 그룹은 conviction 재정규화로 안전.
- **soft fact 12종**(과제문 14종은 오기 — classifier 기생산 9종 제외 잔여 12 확정): keystone 2개가 지배 — ①**R/MFE 고수위 추적 전역 MISSING**(favorable_r 분모 initial_risk_cash는 order fact에 영속·미노출, max_favorable는 durable 트래커 필요) ②time_budget_deadline은 소스 실재(max_holding_seconds+fill시각)인데 프레임 None 고정 = 배선만.
- **ADD 전제**: 06 게이트 DONE. MISSING = OpenPositionContext 생산자(consumed_leg_ids=execution_order_facts reader·unknown_order_count 런타임 소스)·신규 leg 식별자(현 build_add_intent가 자기 leg 재사용 → 06 자기충돌, intent.py 명문화됨). Edge/Feasibility/Portfolio/Bracket = entry 패턴 재사용 가능.
- **42h 이관 6항**: kill_exit = authority에 exit 축 부재(사유 6분류 중 drawdown/recovery가 후보) · position_version 컬럼 부재 · **targets[1] 전 14무기 부재** · repeated-TP1 = 코드 확인 실결함(frame별 decision identity → 매 틱 재-partial).

## [lead 판정]
1. **분해 채택(의존 순)**: 42i-a **R/MFE 원장**(OpenProtectedPosition에 initial_risk_cash 노출 + position 고수위 durable 트래커 + position_version 단조 카운터 + tp1_consumed 마커 — 스키마 변경 1회 동승) → 42i-b **quick-win 배선**(time_budget_deadline·REGIME_TRANSITION — 신규 생산자 불요) → 42i-c conviction 4그룹 생산자+실 LevelBook 주입 → 42i-d soft fact 1차(BREAKEVEN·EXHAUSTION·TREND_ALIVE·HEALTHY_PULLBACK) → 42i-e disqualifier evaluator(라벨→predicate registry) → 42i-f ADD 전제 조립 → 42i-g ADD 실행 배선 → 42i-h 판단 항목(kill_exit 축·REVERSAL/ADVERSE detector). **a+b 병합 1슬라이스.**
2. **runner TP = trail-STOP-only 확정** — targets[1] 부재는 설계 정합(Goal §6 "TP1 후 runner는 volatility trail 관리"). 42e `runner_trail_stop`이 출구 소유. 신규 TP 산출 기각.
3. **kill_exit 축 = 42i-h 이연** — 정책 성격(kill 사유별 자동 전량청산). 그 시점에 보수 부분집합(manual flatten·drawdown:limit) 제안 + 대표님 확인 표면화. seam dormant 유지.
4. **repeated-TP1** = 42i-a 스키마에 tp1_consumed 동승(멱등 마커 — 반복 partial·수수료 churn·attribution 왜곡 봉합).
5. **lookahead 가드 전승**: liquidity 그룹을 depth로 만들 때 feasibility `as_of=now` DOC-LOCK(entry_execution:443) 발동 — conviction journal 영속 시 재설계 조건. 42i-c 검수 체크 항목.

## [검증 결과]
설계 패스(코드 무변경). researcher 부재 주장 5건 전부 grep 전수 검증 완료(R/MFE·event 피드·position_version·OpenPositionContext 생산자·targets[1]).

## [남은 위험 요소]
- 42i-c의 conviction 정규화식 수치 = V2 `linear_norm/tanh_norm` 패턴 이식 + prior(0-A: 문헌/V2 검증값만, 직관 금지) — Stage 4 실측 보정 대상.
- event 그룹·O6 macro calendar = 별도 선행 슬라이스(01 observe 소관) — 42i에서 안 만듦(결측 재정규화로 안전).
