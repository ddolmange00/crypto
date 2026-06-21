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
