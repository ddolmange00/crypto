# Session 2026-06-30 — 전 컴포넌트 design-vs-구현 갭 종합감사

방법: Workflow 멀티에이전트(9 컴포넌트 감사 → 갭별 적대검증). 봇 paper 가동 중. 실거래 차단 불변.
**rate-limit 주의**: verify 단계 일부가 Anthropic 서버측 일시 throttle(쿼터 아님)로 실패 → 28갭 미검증(아래 ⬜).

## 결론 한 줄
**"미완 0"은 아니다 — 48갭 발굴. 단 ⭐S0(실거래누수/kill우회/lookahead)=0 (안전 토대 클린).** 전부 S2/S3
(구조 완성도). 대부분 doc-drift·dead-code·Stage-2 의도보류이며, 진짜 손볼 behavior 갭은 소수(~7).

## 검증된 real_gap (11) — 우선 처리 대상
| # | 컴포넌트 | 갭 | sev | 비고 |
|---|---|---|---|---|
| 1 | observe_regime | regime.score가 confluence 숫자 score에 미반영(cosmetic, plan은 'score 가중' 주장) | S2 | doc 정정 or score前 이동 |
| 2 | observe_regime | micro_score funding dead-store(funding_weight no-op) | S2 | wire or remove |
| 3 | observe_regime | 이동모듈 docstring 옛 방향-veto 재기술(veto 재도입 함정) | S3 | doc |
| 4 | observe_regime | 모듈헤더 경로 오타(analysis→regime) | S3 | doc |
| 5 | observe_regime | classify_regime 4h fallback이 1d-보정 상수 무조정 적용 | S3 | logic |
| 6 | decide_scenario | blended-RR 테이퍼 0.6/0.4가 ladder_weights SSOT 미참조로 2곳 하드코딩 | S3 | SSOT 통일 |
| 7 | risk | §a Kelly confidence_frac + James-Stein shrinkage 미구현(hard min_sample만) | S3 | graded §a(Stage-1 prior) |
| 8 | risk | adaptive_grade.py(risk) re-export shim+테스트만, live 미배선 | S3 | dead/cleanup |
| 9 | learn | action-proxy 자가발전(run_evolution+derive_*) dead | S3 | dead/cleanup |
| 10 | learn | threshold_auto_apply 전체 runtime-dead | S3 | dead/cleanup |
| 11 | **learn** | **LLM ADD_PARTIAL 물타기에 §b 규율 미완**(thesis-alive·총위험≤예산·총qty≤2× 없음) | **S2** | ⭐P3는 사전계획 ladder만, LLM ADD 경로는 별개 — anti-martingale 미적용 |

## 리드 직접 확인 추가 (미검증 None 중 spot-check)
- ⭐ **pyramiding 이중경로**(manage S2): `evaluate_addon`(R-기반, scan) vs `check_pyramid`(%-기반, monitor) =
  "불타기" 트리거 2벌 불일치. **real** — 통일 필요.
- ⭐ **LLM ADD_PARTIAL §b 규율 미완**(learn S2): 위 #11 확인 — ADD_PARTIAL은 SL write-back 가드만, P3 thesis-bound
  anti-martingale 없음. **real, 중요**(LLM이 규율 없이 물타기 가능).
- leg2 duplicate_guard carve-out(decide_scenario S2): 추가 확인 필요(leg2 별도 submit 경로 우회 여부).

## deferred_by_design (7) — 갭 아님(의도 보류/Stage-2)
- graded §a 분위수 등급·연속 size 곡선·Kelly shrinkage = **Stage-1 prior 의도**(구조는 있고 수치는 Stage-2).
- A' D1 수동가산 라이브 교체(AUC>0.55 게이트 대기)·SR step4 강도피처·G6 ADX축·grade_zones validator =
  forward-validation staging(정직 추적 중).
- §c 헷지 = 대표님 보류.

## not-gap (2): bayesian_threshold(misread), vol_target/Kelly WS(already_handled).

## ⬜ 미검증 28 (rate-limit) — 재검증 필요
decide_signal 6·decide_scenario 4·execute 7·manage 6·infra_policy 3·observe_analysis 1·execute 1. 대부분
doc-drift/dead-code/하드코딩(graded §a 절대문턱 80/70/60·grade_sizing 이산 4-tier·ladder 2-leg 고정·총qty≤2×
미강제·leg2 coid uuid·dormant state 3모듈·tier_policy style-blind 등). file:line 근거 보유 → 리드 직접/재소환 검증.

## 카테고리 종합 (48갭)
- **doc-drift(~14)**: plan.md/docstring이 코드와 불일치(stale path·옛 동작·완료주장). 저위험, batch 정정.
- **dead-code(~10)**: 미배선 모듈(bayesian_threshold·adaptive_grade·threshold_auto_apply·run_evolution·
  dormant state 3·tier_risk_multiplier·triple_barrier 합성함수). cleanup.
- **미완_unimplemented(~12)**: 대부분 graded §a 연속화/Kelly-shrinkage(Stage-1 prior 의도) + 소수 real.
- **하드코딩(~4)**: 절대문턱·테이퍼 SSOT 미참조·tier_policy style-blind.
- **설계미흡(~5)**·**contract_drift(~10)**: 소수 real behavior(pyramiding dual-path·LLM ADD §b·S5 default).

## 우선순위 권고
1. **behavior 갭(7) 먼저**: LLM ADD_PARTIAL §b 규율(#11, 최우선=anti-martingale)·pyramiding 이중경로 통일·
   leg2 dup-guard carve-out 확인·setup_quality_gate vs scout·S5 default-observe drift·테이퍼 SSOT·regime.score.
2. **doc-drift batch 정정**(저위험, 일괄).
3. **dead-code cleanup**(미배선 모듈 제거/문서화).
4. **graded §a 연속화·Kelly shrinkage** = Stage-1 prior로 두되 "미완" 명시(Stage-2 데이터정합).
5. 미검증 28 재검증(rate-limit 해소 후 workflow resume 또는 리드 직접).
