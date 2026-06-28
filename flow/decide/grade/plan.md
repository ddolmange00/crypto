# flow/decide/grade — 등급분류→레버리지/사이징 엔진 계획

> 코드 = `engine/decide/grade/` · **이 파일 = 계획→완료보고서** · 자료조사·감사 = [research.md](research.md) · 인덱스 [flow/README](../../README.md).
> 계층: decide · 전역 phase: [[PHASE_STATUS]] · 미러 스윕 #8 · ⚠️ order-path+risk review_priority(등급→레버리지/사이징/SL·TP).

## 1. 목적
진입 analysis_score → **등급(A+/A/B/C)** 분류 → 레버리지·사이징·SL/TP 정책 구동. regime/tier/vol_state 별 등급 임계 해소.
높은 score→높은 등급→높은 레버리지/사이징의 **단조** 매핑이 핵심 불변식.

## 2. 구조 (5파일)
| 모듈 | 역할 | 소비 |
|---|---|---|
| `grade.py` | `classify_grade(score)` → A+(≥80)/A(≥70)/B(≥60)/C(<cutoff block) | executor·risk_engine |
| `threshold_resolver.py`(20KB) | regime/tier/vol_state/funding 별 등급 cutoff·ATR·임계 해소 | bot·executor·tp_policy |
| `engine_params_store.py` | per-engine 학습 파라미터 read(R10-4, default OFF) | threshold_resolver |
| `seq_thresholds.py` | SEQ RR 임계 | seq_quality |
> `decide/signal/{grade,threshold_resolver,engine_params_store}` = re-export shim(중복 아님).

## 3. 감사 결과 (2026-06-22 — researcher, 상세 [research.md](research.md))
**S0/S1 = 0 전부 clean.** 등급↔레버리지 단조성 정상(역전 없음)·사이징 부호 정확·lookahead 없음(engine_params=offline holdout+default OFF)·kill_switch 우회 불가(grade는 evaluate_order 상류 tightening). engine_params=learning_loop 인접이나 default OFF 격리.

## 4. 보완 + backlog
**✅ 코드 변경 0**: 결함 없음 + 5파일 전부 order-path/risk enforce(observe-safe 변경 대상 없음) + Codex 다운 → 변경 안 함이 정답.
**backlog(대표님+Codex 게이트)**: BL-1 `_VOL_STATE_FACTORS`/`funding_extreme` placeholder cohort 보정(default ON·/codex-quant)·BL-2 signal.*↔grade.* import 정규화(risk touch·/codex-review)·BL-3 day-row 레버리지 TBD-data(dormant)·engine_params 활성화 시 §6 검수.

## 5. 완료사항
| 항목 | 일자 | 검증 | 커밋 |
|---|---|---|---|
| 미러 스윕 #8 감사(5파일) + flow 문서 | 06-22 | S0/S1=0·단조성/부호/lookahead/kill우회 전수 clean | (이 커밋) |

## 6. 완료보고서 (2026-06-22)
**목적**: 등급→레버리지/사이징 감사 — 최우선=등급↔레버리지 단조성·사이징 부호·lookahead·kill 우회.
**결과**: **S0/S1=0 전부 clean.** score(80/70/60)→등급(A+/A/B/C)→레버리지(전 style 단조)→사이징(1.20/1.00/0.75/0.0) 일관 단조, 역전/부호오류 0. engine_params(learning_loop)=default OFF 격리, kill_switch 우회 불가.
**보완**: 코드 변경 0(결함 없음 + order-path/risk = Codex 게이트, Codex 다운 중 변경 안 함). 계약테스트(test_grade_threshold_contract·test_leverage_policy)가 단조 불변식 잠금.
**검증**: 자가검증(전수). ⚠️자급(Codex 사망) — placeholder 수치·learning_loop은 복구 시 교차 권장(현 코드 결함 0).
**다음(decide 완료)**: risk/risk(★최고 안전영역).

## 7. ⬆️ 업그레이드 계획 — graded-entry-lifecycle §a 녹이기 (2026-06-28)
> 방향=**기존 grade 엔진 업그레이드**(분리 신설 아님). 근거 deep-spec=`flow/GRADED_ENTRY_LIFECYCLE_DEEP_SPEC.md §a`.
> 동기: 봇 ON funnel 실증 — analysis_score 6~34 vs cutoff 64 = 0-fill(이진 게이트가 좌표-좋은 셋업 전멸).

**기존을 어떻게 업그레이드:**
1. `grade.py classify_grade` — 기존 binary cutoff(allow_entry=score<cutoff False) **폐기→완화**: 진입 하드차단은
   -EV 4종(RR<flr·coord·min_sl·risk/kill)만. score 는 **분위수 등급**으로 분류(절대 64 무의미=score 6~34 스케일).
2. `grade_sizing.py` — 기존 3-tier 이산(A+1.2/A1.0/B0.75/**C0.0=차단**) **확장→연속 + scout-tier**:
   C 도 0 아닌 scout 배율(0.25×, eighth-Kelly)로 진입(차단 아님). 곡선 prior A+1.0/A0.7/B0.5/scout0.25.
3. `adaptive_grade.py`(expectancy cutoff) — 분위수 등급 경계 입력으로 재사용(신설 아님).
4. 단조 불변식(기존 계약테스트 test_grade_threshold_contract) **유지** — 연속화해도 score↑→size↑ 단조 잠금.

**⭐ G1 심층해부(2026-06-29 — 단순 스케일 아님):** 진입 채점 base=`confluence.analyze_snapshot`(confluence.py:216
`score=50+multi_timeframe.weighted_score×12 + market_bias.score×0.35`, :279 "롱 기준")=**방향-편향 점수**. 강세 MTF
정렬이면 ~80, **역추세(하락장 롱/상승장 숏) 셋업은 weighted_score 음수로 50−47≈3 붕괴** → funnel 6~34. 절대 cutoff
64를 이 방향점수에 걸면 = **사실상 directional veto(도리#1 위반이 채점에 매립됨)**. 엔진별 스케일도 불일치
(confluence 50±/tier1 하드코딩 65~70). → **분위수 등급 + side-neutral 셋업품질 게이트**가 정답인 *추가* 근거:
executor `_apply_setup_quality_gate`의 `cond_sat`(IMP-255 side-neutral)을 진입 score 권위로, confluence 방향점수는
soft tilt(±)로 강등(observe 아님—진입 막지 않되 정렬되면 가산). 이래야 "지지선 반전 롱"(역추세 좋은자리) 발화.

**dormant 체크(이 pkg):** grade_sizing 이미 default ON(`CRYPTO_GRADE_SIZING_ENABLED=1`) — 떠돌이 없음.
**추가할 것:** 분위수 경계·scout 배율은 prior(문헌)로 두고 funnel 데이터 정합=Stage-2.
**안전:** order-path/사이징 → P1 구현 시 /codex-safety+/codex-quant + 2-lens REFUTE. lookahead(등급 edge가 미래 청산 누설) 주의.
**상태:** ⬜ 계획(P1 = 0-fill 즉효·매매 시작점). 구현 착수=대표님 승인.
