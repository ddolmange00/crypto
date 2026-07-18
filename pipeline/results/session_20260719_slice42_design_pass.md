---
type: session_result
date: 2026-07-19
slice: 42 (설계 패스 — 08 manage 판정 전체)
component: 08_manage, 06_risk, 07_execute
tags: [crypto, flow_v3, manage, design-pass]
---

# 슬라이스 42 설계 패스 — 08 manage 판정 전체 (41b 이관) 분해 확정

## [원인/목표]
슬라이스 41이 닫힘 사이클(기계적 보호 트리거)만 완성 — 08 manage의 판정 스파인(classifier→resolve→payoff→intent→service)과 06 R4''는 미배선. researcher(opus) 전수 조사로 DONE/PARTIAL/MISSING 3분류 후 lead 분해 판정.

## [조사 결과 — 3분류 (근거 file:line은 researcher output)]
- **DONE**: `resolve_manage_action`(manage/priority.py:77, 소비자 0) · 21 Situation enum/`SituationFact`/`ManageDecision`(manage/models.py) · no-retreat clamp(stops.py) · typed LLM clamp(llm.py) · **07 X5b/X5c substrate 전부**(`prepare_management`·`build_reduce_order`(호출자 0)·action-aware claim kill-불차단 effect_store.py:2963) · 입력 리더 전부(OpenProtectedPosition·SymbolSnapshot.candles·scenario store).
- **PARTIAL**: classifier(enum만, 생산자 부재) · M4 stops(version CAS 부재) · M7 LLM(라우팅 부재).
- **MISSING**: `evaluate_management_intent`(06 R4'' — risk/engine.py는 entry-only) · partial exit/runner(payoff.py) · lifecycle/conviction/adds/secondary/intent/journal/service/ports 8파일 · manage tick · MF6 매트릭스.

## [lead 판정]
1. **분해 채택 (의존 순)**: 42a Frame+lifecycle → 42b classifier(하드 7종) → 42c MF1 봉합(SCENARIO_EXPIRED 하드코드→Goal 표 EXIT_OR_REDUCE 복원·CANCEL_RESTING 생산자·llm/priority 순서 SSOT 단일화) → 42d conviction ∥ 42e stops CAS+payoff(partial/runner) → 42f ManageDecision MF5 필드+intent 2레인 → 42g 06 R4'' → 42h service+manage tick 배선 → 42i adds(조건부 분할) → 42j MF6 충돌 매트릭스+워크스루. 크리티컬 패스=42a~42h, 42i/42j 후행.
2. **이중 청산 경합 해소 (uncertain 확정)**: armed bracket(STOP/TP)=기계적 안전 바닥으로 유지. manage발 판정 청산은 공존하되 ①manage tick=exit tick과 동일 직렬화 락 ②manage reduce는 claim 시점 residual-qty 바운드+open 재확인(X5c durable claim) ③FULL_EXIT 판정 시 기존 bracket legs supersede(취소 기록) 후 reduce. 동일 포지션에 두 생산자 동일-틱 발화 불가 = MF6 충돌쌍 #1로 테스트 고정(42h).
3. **V2 자산 = 패턴 참고만** (V3 `trade/**` import 금지 유지) — position_monitor·manage_playbook·conviction·chandelier/BE/partial 헬퍼는 재작성 대상.

## [검증 결과]
설계 패스(코드 무변경) — researcher 조사 S0/S1=0. 42a+42b 구현은 opus coder 위임(TDD·pytest 1360+ 유지 조건).

## [남은 위험 요소]
- SCENARIO_EXPIRED 정책 복원(42c) 전까지 resolver 하드코드 잔존(현 소비자 0이라 무해 — latent, 42c에서 봉합).
- 06 R4''(42g)가 전 ADD 경로의 단일 관문 — 지연 시 42i 블로킹.
