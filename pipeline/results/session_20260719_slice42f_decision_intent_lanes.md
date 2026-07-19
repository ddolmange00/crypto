---
type: session_result
date: 2026-07-19
slice: 42f (ManageDecision MF5 필드 + intent 2레인 조립기)
component: 08_manage, 07_execute(models 매트릭스 확장)
tags: [crypto, flow_v3, manage, intent, routing, flatten, mf5]
---

# 슬라이스 42f — ManageDecision 라우팅 확장 + intent 2레인 (판정→집행요청 typed 다리)

## [원인/목표]
`ManageDecision`이 소비자 0인 섬 — Goal §8 필수 필드 5종 부재로 06/07 mutation 단일경로에 실릴 수 없었다(구조확정 2 착지의 계약 절반). researcher 조사로 07 X5b/X5c substrate 완비·`build_reduce_order` 프로덕션 호출자 0·부분 REDUCE↔bracket 수량 불일치=exit tick 무한 fail-closed(실코드 입증)를 확인 후 착수.

## [수정 내용]
- `manage/models.py`: `DownstreamRoute`(NONE/RISK_INCREASE/RISK_REDUCE)·`ACTION_ROUTE` 전수 매핑표(import-시 `_validate_route_totality` fail-fast)·`ProposedGeometry`·ManageDecision +6필드(route·geometry·idempotency_key·policy_version·lifecycle before/after).
- `manage/priority.py`: resolver가 route 유도·`idempotency_key=mng-sha256(decision_id|action|route|**geometry_digest**)` 채움 — geometry-blind 키가 fraction 변경을 같은 approval id로 삼키던 결함(grok 실증) 봉합. decision_id 불변(Goal §2).
- `manage/intent.py` 신설 — 레인 조립기:
  - **ADD**: `ManageIntent` 수량-free(Goal §4.3 "수량·leverage는 06만" — 필드 부재를 테스트로 lock), cell_key 필수(06 `edge.cell_key` 교차검증), add_band 단일소스=proposed_geometry.
  - **REARM 전용 레인**: same-stop 재무장 진행(no_improvement여도 재배치 — 보호 부채는 "개선"이 아니라 "재배치", 두 렌즈 교차 적중한 P0 삼킴 봉합), geometry 없으면 current_stop 재배치, 둘 다 없으면 `no_stop_source`(42h P0 escalation). version CAS·no-retreat만 유지.
  - **TIGHTEN**: `apply_stop_update` CAS 깔때기 강제(stale/no_improvement=조립 불가), 신규 stop loss-side sanity.
  - **즉시 flatten**: FULL_EXIT/EXIT_ONLY = `REDUCE+close_position=True` 전량 시장가 — **execute/models.py 매트릭스 확장**(lead 판정: 42 설계패스 "supersede 후 reduce"가 X5b 기판정 "full close=PROTECT"보다 최신·우선. PROTECT=조건부 브래킷 전용으로 존치). 기존엔 구조무효·KILL 판정이 resting STOP/TP 대기주문으로 치환돼 미청산 잔존(양 렌즈 적중).
  - **PROTECT_OR_EXIT**(P0): stop 소스 존재→REARM / 부재→flatten 결정 분기(EXCHANGE_DEGRADED 의미).
  - `BracketSupersede.scope`(STOP_LEG_ONLY/ALL_PROTECTIVE_LEGS) — TP 유실·이중 브래킷 클래스 타입 봉쇄. `ReduceDirective/TightenDirective` = approval+supersede **타입 동반 강제**(approval 단독 획득 API 없음 — 부분청산 후 bracket 수량 불일치→exit tick 무한 재시도 클래스 원천 봉쇄). `DirectiveOutcome(directive, reason)` — silent None 제거(P0 무효화 관측 가능). PARTIAL dust 가드(residual/open<1e-4 거부).

## [영향 범위]
08 순수 계약·조립 층 + execute/models.py 데이터 매트릭스만(effect_store 무변경 — fill-time REDUCE delta≤current 가드가 전량 통과·drift 시 fail-closed 자기치유 확인). 06 evaluator=42g, service tick·supersede 실행=42h, CANCEL_RESTING 3번째 빌더=42j. resolver base 로직·classifier·conviction·payoff 불변.

## [검증 결과]
- lead 직접 재실행: `pytest tests/auto_trade` → **1635 passed in 14.28s**(1558→1차 +60→봉합 +17, 회귀 0). X5b 소비자(execute+infra+app) 459 passed 무회귀. manage arch grep 0건.
- 2렌즈 REFUTE(grok 모델-독립 + quant opus): **S0=0**. 실질 적발 = REARM same-stop 삼킴(양 렌즈 S1)·즉시청산 부재(grok S1/quant uncertain→lead 확정)·geometry-blind idempotency(grok S1)·PROTECT_OR_EXIT 조립 공백(양 렌즈)·TP supersede 미지정(양 렌즈 latent)·cell_key 누락(quant latent)·first-install loss-side 지연·dust·동어반복 테스트 — **전부 봉합**(F1~F11). rejected: residual 등식·XOR 매트릭스·route totality·tick별 키 변화(Goal §2 정합)는 반증 실패(정확).
- 매트릭스 확장 전후 조합표 = coder 보고 원문(REDUCE partial 규칙·PROTECT XOR 불변, REDUCE+close+MARKET만 신설 허용·LIMIT 거부 가드 추가).

## [남은 위험 요소]
- **42h 배선 계약 3항**(intent.py docstring 명시): ①supersede.residual은 스냅샷 유도 — 42h가 실 fill 기준 재계산 후 re-arm ②claim-time residual-qty 바운드+open 재확인 신설 ③manage tick=exit tick 동일 직렬화 락 합류(설계패스 판정 ①).
- 42g: `evaluate_management_intent`(06 R4'') 신설 시 ManageIntent cell_key·blended open 컨텍스트 소비 계약 확정 필요.
- CANCEL_RESTING = RISK_REDUCE 라우팅 유지하되 빌더는 42j(orphan 명시 유지).
- 검수 실효 기록: 이번 슬라이스는 2렌즈가 조립기 **의미론**(대기주문 vs 즉시청산·재무장 vs 개선)을 교정한 사례 — 형식 계약(X5b 매트릭스 통과)만으론 못 잡는 클래스.
