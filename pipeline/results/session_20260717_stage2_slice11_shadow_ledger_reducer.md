---
type: session-result
status: active
updated: 2026-07-17
component: 07_execute, 10_infra, 06_risk, 00_app
tags: [crypto, flow_v3, stage2, slice11, R2, shadow-ledger, portfolio-reducer]
---

# 세션 결과 — Stage 2 슬라이스 11: 섀도우 계좌 원장 + PortfolioRiskSnapshot reducer (R2 완전 종결)

> 설계 SSOT = `01_flow_V3/07_execute/plan.md` §X-ACC 판정 1~5 + §X-ACC 검수 보완 판정 · 00_app Task 4.9
> 발단 = codex 0-A STOP: reducer가 요구하는 equity/현금/PnL의 **권위 원장 자체가 V3에 부재**(전 생산 코드 생산자 0 확인) → 구조확정 4의 페이퍼 섀도우 계좌 본체를 선행 구현.

## [수정 내용]
- **durable shadow account ledger**(effect store 동일 DB — claim/projection과 단일 트랜잭션): 시드 equity(config 다이얼)·fill 이벤트 realized PnL/수수료 회계(V2 paper_broker 참조 재작성)·가중 평단·durable equity peak+implausibility 가드(V2 P3-⑤ 계승)·UTC daily baseline.
- **effect_outbox.action 컬럼**(claimed_at 패턴 migration, ENTRY 백필) — debt reader·freq 카운트·positions fold 3소비자 합류.
- **risk/portfolio_reducer.py**: 순수 fold + store adapter — positions(action 구분)·mark(watermark 고정 주입·missing=fail-closed)·stop(보호 projection)·daily_pnl(realized+unrealized+fees UTC 리셋)·kill 필드(AuthorityVersionStore.read 기원)·KillFacts 조립(claims_in_window SSOT). `PortfolioSnapshotPort` 프로토콜(00은 손조립 금지).

## [검수] 2렌즈(quant 전주기 손계산 + grok) — **S0=0 · 회계 손계산 일치(LONG/SHORT 진입→부분청산→전량청산) · crash 원자성 pass(단일 BEGIN IMMEDIATE·event_id 멱등) · KillFacts provenance 분리 정확**
보완 6건 적용: ①stop 관통 시 stop=None 강등(스냅샷 붕괴 금지 — debt로 표현) ②**protection_debt = open 수량 기준**(phantom debt 영구 브릭 제거 — 양 렌즈 합치 S1) ③peak sanity 파라미터 실배선 ④utc_day 첫 관측 초기화 ⑤**live-only lock**(원장/fills replay·학습 재사용 금지 — 재사용 시 watermark 필터 선행, S0-uncertain 봉쇄) ⑥current()=checkpoint-on-read 계약 명시.
defer: PROTECT-after-partial 수량(08 TIGHTEN 슬라이스 — plan_protection 잔여수량 확장) · scenario_id 에피소드 유일성 · 비원자 version read · peak 가드 트레이드오프(V2 판정 계승 수용 — kill 영속 backstop).

## [검증] tests/auto_trade **569 passed** EXIT=0(슬라이스 전 550) · compileall OK · safety PASS.

## [의미] **R2 완전 종결**: kill 생산자(슬라이스 3)가 이제 실제 사실(KillFacts 실조립)로 구동 가능. 사이징(R4)·관리·학습의 사실 원천 확립. 잔여 배선 = app tick(Stage 3).
