---
type: session_result
date: 2026-07-19
slice: 42c+42d (MF1 resolver/LLM 봉합 · conviction 엔진)
component: 08_manage
tags: [crypto, flow_v3, manage, conviction, priority]
---

# 슬라이스 42c+42d — MF1 resolver 봉합 + conviction 6그룹 엔진 (병렬 구현)

## [수정 내용]
- **42c**: `_PolicyEntry(priority, action, conviction_action)` — Goal 표 X_OR_Y 액션 degree를 타입으로 표현. SCENARIO_EXPIRED FULL_EXIT 하드코드 → 보수 base+conviction seam. ACTION_RISK_ORDER를 models.py 단일 SSOT로(priority/llm byte-중복 제거). CANCEL_RESTING orphan 사유·42j 소비 예정 docstring.
- **42d**: `conviction.py` 신설 — 6 직교 그룹 soft 종합기, `synthesize_conviction`→`delta∈[-1,+1]`, missingness 가중 재정규화·half-life 감쇠·odd 대칭·NaN/inf drop. 하드 팩트는 타입 구조로 배제(soft가 하드 불가침).

## [검수 findings 판정표 — 2렌즈(grok 독립 + quant opus REFUTE)]
| # | finding | 렌즈 | 판정 | 처리 |
|---|---|---|---|---|
| 1 | rank-후-soften이 동순위 suppressed 최강 액션(EXIT_ONLY) 역전 | grok S1·quant S2 수렴 | accepted | 완화 하한=동순위 suppressed 최강 risk-rank, 미달 시 완화 포기 |
| 2 | age=0+half_life=None → 신선 증거 통째 drop | grok S2 | accepted | age==0=fresh(음수=corrupt drop 유지) |
| 3 | reduce_action⇒P2+ 불변식 부재(latent) | grok S2·quant 수렴 | accepted | import-시 _validate_policy fail-fast + 위험증가 대체=P4/P5만 |
| 4 | X_OR_Y seam 반쪽(#13/#16/#17/#20 — #20 ADD 고정=위험증가 collapse) | grok S3·quant S2 | accepted(§6 일괄) | 전수 seam + #20 base HOLD 교정 + `conviction_action` rename |
| 5 | liquidity 0.3 앵커 라벨(V2 approach=0.2 불일치) | quant S3 | accepted(라벨만) | forward-reweight prior로 정직화, 값 불변 |
| 6 | Goal §5 문구 vs P2 degree 구현 긴장 | grok S3 | accepted(문서) | Goal §5에 degree 규칙 2문장 추가 |
| 7 | soft가 P0/P1 하드를 뒤집는 경로 | 양 렌즈 REFUTE 시도 | rejected(불가) | 불변식 가드로 추가 강화 |
| 8 | conviction 수학(재정규화·감쇠·클램프·odd) | 양 렌즈 수기 재계산 | rejected(정확) | — |
| 9 | ACTION_RISK_ORDER 이동 잔여 참조 | 양 렌즈 | rejected(0건) | — |

**S0 잔존: 없음.**

## [검증 결과]
`PYTHONPATH=00_auto_trade/src python3 -m pytest tests/auto_trade -q` → **1474 passed** (42a/b 후 1432 → +42). lead 직접 재실행 EXIT=0. rename(`conviction_action`/`conviction_permits_alternate`) 전 참조 일괄 갱신·잔존 0.

## [남은 위험 요소 / 이관]
- conviction seam·synthesize_conviction 소비자 아직 0 — 42e(payoff)·42h(service)에서 배선.
- soft fact(REVERSAL_EVIDENCE 등) classifier 미발화 — soft 슬라이스에서 emit 시작 시 #1 하한 규칙이 실발화 경로가 됨(테스트 이미 고정).
- 다음: 42e(stops version CAS + payoff partial/runner).
