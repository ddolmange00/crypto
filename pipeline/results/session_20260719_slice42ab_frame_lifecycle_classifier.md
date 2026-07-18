---
type: session_result
date: 2026-07-19
slice: 42a+42b (ManageFrame·lifecycle reducer·하드 classifier)
component: 08_manage
tags: [crypto, flow_v3, manage, lifecycle, classifier]
---

# 슬라이스 42a+42b — ManageFrame + lifecycle 7상태 reducer + 하드 SituationFact classifier

## [원인/목표]
`resolve_manage_action`(21상황 resolver)이 소비자 0인 섬 — 팩트 생산자(classifier)와 프레임·lifecycle이 없어 08 manage 판정 스파인 미기동. 42 설계 패스 분해의 첫 두 단위.

## [수정 내용]
- `manage/ports.py` 신설: frozen `PositionSnapshot`/`ManageFrame`(읽기 전용 조립 seam, I/O 0) + side-consistent geometry 검증(기형 TP1/guard ValueError).
- `manage/lifecycle.py` 신설: `classify_lifecycle` 순수 reducer — process 상태(UNKNOWN_RECONCILE→CLOSED→EXIT_PENDING)가 payoff 코어(SEED/PROOF/TREND_ALIVE/EXHAUSTION, V2 검증값 proof_r/giveback 0.5 재사용) 지배. 멱등·fixpoint·불법전이 거부. 파라미터 오염(NaN/음수) 가드.
- `manage/classifier.py` 신설: `classify_hard_situations` — 하드 팩트 7종(LIQUIDATION_IMMINENT·KILL_EXIT_REQUIRED·STRUCTURAL_INVALIDATION·PROTECTION_DEBT·SCENARIO_EXPIRED·TP1_REACHED·TIME_BUDGET_EXHAUSTED) + guard-None 시 `EXCHANGE_DEGRADED_WITH_POSITION`(P0) + healthy 시 `NO_MATERIAL_CHANGE` 폴백(resolver empty-raise 봉합).
- `manage/__init__.py` export 봉합(기존 미export `resolve_manage_action`·`SituationFact`·`enforce_no_retreat` 포함).

## [검수 findings 판정표 — 2렌즈(grok 독립 + quant opus REFUTE)]
| # | finding | 렌즈 | 판정 | 처리 |
|---|---|---|---|---|
| 1 | prior=CLOSED+ghost 주문→ValueError 크래시(reconcile 차단) | grok S1·quant S2 수렴 | accepted | CLOSED→UNKNOWN_RECONCILE만 합법화 |
| 2 | liquidation guard None 침묵=안전 방향 비보수 | grok S1·quant S2 수렴 | accepted | EXCHANGE_DEGRADED_WITH_POSITION(P0) 발화 |
| 3 | healthy `()`→resolver empty raise(latent) | 양 렌즈 S2 수렴 | accepted | NO_MATERIAL_CHANGE 폴백 |
| 4 | peak<fav 역전 시 giveback 0 | grok S2 | accepted(의미 확정) | peak=max(peak,fav) 정규화+테스트 고정 |
| 5 | 기형 geometry(LONG tp1<entry) 무검증 | grok S2 | accepted | ports __post_init__ 검증 |
| 6 | proof_r NaN/음수 침묵 왜곡 | grok S2 | accepted | 진입부 ValueError 가드 |
| 7 | PROTECTION_DEBT tol effect_store 불일치 | grok S2 | accepted | 1e-12/1e-12 정렬(effect_store.py:248 실확인)·dust 발화 유지(안전 방향) |
| 8 | side 부호/등호 대칭 | 양 렌즈 REFUTE 시도 | rejected(정확) | 등호 경계 테스트만 추가 |
| 9 | proof_r 0.5 직관 하드코딩 의혹 | quant | rejected | V2 lifecycle_state.py:69-87 ats 검증값 실확인 |
| 10 | lookahead 유입 | 양 렌즈 | rejected(무유입) | — |
| 11 | EXIT/UNKNOWN 플래그 flicker 비래치·hysteresis | grok S1·quant S3 | **defer→42h 요건** | service가 in-flight 추적으로 래치(42h 명시 요건) |

**S0 잔존: 없음.**

## [검증 결과]
`PYTHONPATH=00_auto_trade/src python3 -m pytest tests/auto_trade -q` → **1432 passed** (42 착수 전 1360 → +72). lead 직접 재실행 EXIT=0 확인. V2 import 0·TODO 0.

## [남은 위험 요소 / 이관]
- 42h service 요건 2건: ①flicker 래치/hysteresis(TREND_ALIVE↔PROOF 진동 감쇠) ②CLOSED 포지션 re-feed 정책.
- 다음: 42c(MF1 봉합 — SCENARIO_EXPIRED 정책 복원·CANCEL_RESTING 생산자·priority/llm 순서 SSOT 단일화) ∥ 42d(conviction).
