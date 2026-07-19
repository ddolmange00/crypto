---
type: session_result
date: 2026-07-19
slice: 42i-a+b (R/MFE 원장 keystone + quick-win 배선)
component: 08_manage, 07_execute(원장 스키마), 00_app
tags: [crypto, flow_v3, manage, mfe, r-multiple, position-version, tp1-idempotency]
---

# 슬라이스 42i-a+b — R/MFE 원장 keystone (soft fact·lifecycle·PYRAMID의 전제)

## [원인/목표]
42i 설계 패스가 확정한 keystone: R/MFE 고수위 추적이 전역 부재라 soft fact 4종·lifecycle 실입력·PYRAMID proof가 전부 막혀 있었고, position_version 스텁 0으로 42e~42g의 stop CAS가 사문, repeated-TP1(매 틱 재-partial)은 코드 확인된 실결함이었다.

## [수정 내용]
- `effect_store`: shadow_account_positions 3컬럼(position_version 단조 카운터·peak_favorable_price·tp1_consumed_at) + PRAGMA 기반 ALTER 마이그레이션(레거시 데이터 보존 테스트 lock) · OpenProtectedPosition에 initial_risk_cash·initial_quantity·first_fill_at·신규 3필드 reader join 노출 · `note_position_mark(position_id, mark)` 단조 고수위(LONG max/SHORT min) · **generic `PositionMarker`** — `record_execution_batch(position_markers=)`로 fill과 단일 트랜잭션 기록(kind→컬럼 고정표).
- `manage_execution`: **favorable_r = sign×(mark−평단)/초기 stop거리**(initial_risk_cash/initial_quantity — 가격 기반 R-multiple, partial 불변·수량 오염 제거) · position_version 실값(CAS 실효화) · tp1_consumed면 TP1 프레임 abstain(classifier 무수정) · TP1 마커를 reduce fill 배치에 원자 동봉 · time_budget_deadline = 최초 체결 관측 + max_holding_seconds.
- `service`: classify_lifecycle에 favorable_r/max_favorable_r 실전달(None 고정 제거).

## [영향 범위]
스키마 마이그레이션 1회(보수 기본값 — 레거시 v0 CAS 공백은 첫 fill까지, 양 렌즈 accepted 문서화). classifier·conviction·intent 무수정. V2 무접촉.

## [검증 결과]
- lead 직접: `pytest tests/auto_trade` → **1713 passed in 23.23s**(1696 → +12 → 봉합 net +5, 회귀 0) · safety_invariant(manage+infra+app) **PASS**.
- 2렌즈 REFUTE: **S0=0**(time_budget 결함도 지연 방향 — lookahead 아님). 정확 판정(교차): R 부호 손계산·peak 단조 방향·version bump 지점 전수·ALTER probe. 봉합 4건: ①TP1 마커 원자화(grok 실행 재현 이중 partial → PositionMarker 원자 트랜잭션, crash 직전/직후 테스트 lock) ②favorable_r 가격 기반 교정(grok: partial 후 R 반토막·lifecycle 역행 / quant: 소비자 0 inert 확인 — load-bearing 되기 전 최저비용 시점에 교정, partial 불변 테스트 lock) ③peak position_id 스코프(symbol-wide 오염 봉합) ④time_budget 최초 체결 시각(멀티-fill 지연 봉합 — shadow_account_fills MIN(observed_at)이 유일 per-fill 시각 소스 확인).
- 렌즈 상충 판정: TP1 crash창(grok S1 vs quant S3) — 존재 교차 확정·클래스 제거 비용 낮아 즉시 봉합 / R 수량 오염(grok S1 vs quant inert) — 표준 R-multiple(Turtle 단위)은 가격 기반이 정답, 42i-d 전 교정.

## [남은 위험 요소]
- ADD 후 blended R 분모 재정의 = **42i-f 판정 항목**(docstring 명시 — ADD re-arm이 parent를 blended approval로 재지정하면 자연 해소되는지 그때 확정).
- 레거시 v0 포지션의 CAS 공백은 첫 mutation까지(문서화 보수 기본값).
- 다음: 42i-c(conviction 4그룹 생산자 — momentum/structure/volume_flow/derivatives + manage frame 실 LevelBook + V2 linear/tanh 정규화 패턴 이식·수치는 V2 검증값/문헌 prior만).
