# flow/observe/regime — 시장 레짐 엔진 계획

> 코드 = `engine/observe/regime/` · **이 파일 = 계획→완료보고서** · 자료조사·감사 = [research.md](research.md) · 인덱스 [flow/README](../../README.md).
> 계층: Observe · 전역 phase: [[PHASE_STATUS]] · 미러 스윕 #4 · ⚠️ review_priority 인접(risk/execution 게이트 소비).

## 1. 목적
시장 상태(추세/횡보/변동성/momentum)를 **소프트 prior**로 산출 — 방향은 setup 주도(지지롱/저항숏)이고 regime 은
방향을 *막지 않는다*(도리#1). regime.score 는 confluence 숫자 score 에 미가중(reasons/표시 전용 — confluence.py
:373 score 확정 *이후* :376 classify_regime 호출). 방향영향은 MTF/market_bias 채널로만(도리#1).

## 2. 구조 (5파일 — 3개 'regime' 어휘 직교, 중복 아님)
| 모듈 | 산출 | 소비 |
|---|---|---|
| `regime.py classify_regime`(1d) | bull/range/bear `RegimeReport` | confluence 표시 reasons 전용(숫자 score 미가중; 방향 veto 아님) |
| `regime_cell.py tag_regime`(1h, 히스테리시스) | up_chop/down_trend/… 학습 셀 라벨 | regime_classifier 입력·학습 키 |
| `regime_classifier.py`(다요인 momentum) | allow/block/neutral verdict + `classify_trend_range`(ADX+Hurst+**VR+ER**) | observe(journal)·engine_eligibility·profile SSOT |
| `regime_policy.py` | on/neutral/off | executor/backtest grade 임계(entry_score_min) parity |

## 3. 감사 결과 (2026-06-22 — researcher + SOTA, 상세 [research.md](research.md))
**S0/S1 = 0. ⭐regime = 소프트 prior 도리 준수 확인**(5소비처 방향 hard-veto 0). lookahead 없음(forming-drop ON). 발견: dead 방향-veto 프로퍼티(→F-clean)·_BLOCK_REGIME_LABELS OQ·docstring 오타.

## 4. 보완 + backlog
**✅ 적용(2026-06-22):**
- **F-clean** `regime.py` — `allow_long/allow_short/short_tp_mode` dead 방향-veto 프로퍼티 3개 제거(prod 소비 0) + docstring "bull 숏차단/bear 롱차단"→소프트 prior 명시 + test_regime 정리. **도리#1 회귀 방지**(미래 세션의 방향-veto 재도입 함정 제거).
- **M-1** `regime_classifier.py` — **Variance Ratio + Efficiency Ratio record-only 축**(SOTA T1). `efficiency_ratio`/`variance_ratio` 순수함수(폐형식·lookahead-safe·fail-soft) + classify_trend_range 에 `vr/er/vr_state/er_state/trend_range_4ax`(4축 strict-majority) 추가. **2축 `trend_range` byte-identical**(기존 소비자 무영향). Hurst 단기윈도우 불안정 보완. cohort 가 2축 vs 4축 변별력 비교.

**backlog (Stage1 — observe 계층 모듈, learning-adjacent는 독립검수)**: T2 MSM 또는 HAR-RV vol forecast(`vol_state` 현재값뿐 → 별도 vol_forecast 모듈, learning-adjacent codex) · T3 Regime Transition Matrix(MI-002, RegimeStateStore 위 observe) · TIER2 BOCD/HMM filtered(lookahead 주의 S0)/Signature-MMD(R4+) · _BLOCK_REGIME_LABELS down_chop 확장(cohort 후) · docstring 경로 오타 정정.

## 5. 완료사항
| 항목 | 일자 | 검증 | 커밋 |
|---|---|---|---|
| 미러 스윕 #4 감사(5파일) + SOTA(CLI gh+jina) + flow 문서 | 06-22 | S0/S1=0·regime=소프트 prior 확인 | (이 커밋) |
| F-clean dead 방향-veto 프로퍼티 제거(도리#1 보호) + M-1 VR/ER record-only 축 | 06-22 | 5597 PASS(+9 VR/ER 단위), 자급검증(Codex 다운, observe S2/S3) | (이 커밋) |

## 6. 완료보고서 (2026-06-22)
**목적**: 레짐 5파일 감사(소프트 prior 불변식 최우선) + 보완.
**결과**: S0/S1=0. ⭐**regime 이 방향을 hard-veto 하지 않음**(도리#1) 을 5소비처 전수로 확인. 잔존 dead 방향-veto
프로퍼티(미래 함정)를 제거해 불변식을 코드로 보호(F-clean). trend-range 판별을 ADX-Hurst 2축 → +VR+ER 4축
record-only 로 보강(M-1, Hurst 단기불안정 직격, byte-identical 안전).
**안전**: 둘 다 observe — F-clean=dead 제거(행동 무변경), M-1=record-only 신규필드(2축 verdict 불변). order/risk/사이징 무관.
**검증**: 5597 PASS(+9 단위). ⚠️자급검증(Codex 프로세스 사망 — observe S2/S3라 S0위험 없음, 모델-독립 아님).
**다음**: vol forecast(MSM/HAR-RV)·transition matrix(MI-002)는 데이터/codex 게이트 후속.

## ⬆️ 업그레이드 계획 — graded-entry-lifecycle §d phase-fit (2026-06-28)
> 방향=**기존 regime_classifier 소비 업그레이드**(분리 신설 아님). deep-spec §d.
- regime phase(accumulation/expansion) → **style room soft 모듈레이션**: scalp×expansion=size down(fade 자멸 회피), swing×accumulation=선별 강화(churn 회피). [Upper Hand Lab phase-specific rules]
- ⚠️ 도리#1: 방향 veto 아님 — *size/선별* soft 만(기존 2축 verdict 불변). regime 은 이미 entry_decisions context 기록 중(재계산 X).
- **dormant 체크:** regime pkg 떠돌이 없음(observe). **안전:** size soft 모듈레이션은 사이징 영향 → P4 시 /codex-quant. **상태:** ⬜ P4(style×regime, soft).
