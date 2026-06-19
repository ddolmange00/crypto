# 세션 결과 — engine_profile 증거품질 (conviction generic-59% 축소)

- 일자: 2026-06-08 KST
- 분류: learning_loop (conviction/attribution 증거 측정). codex_delegation §6 적용.
- 동기: conviction 변별≈0(AUC 0.49)의 상류 근본 = 동의 bases 의 59% 가 DEFAULT-generic strength
  (=가짜 증거). [[project_conviction_uninformative]]. conviction sizing OFF → **관측-안전**.

## 1. 데이터 스코핑 (0-D — 직관 뒤집힘)
91,484 entry_decisions 분석: 현행 non-verified 발화엔진은 **CrowdFade(354)·MTFConfluenceSwing(127)·
SpotPerpCVD(98)** + MaxPainPin(신규 임박). historical Breakdown 21393 등은 profile_verified 필드
도입 전 stale(지금은 verified). → bounded work-list 4엔진.

## 2. 아키텍처 — 측정/게이팅 디커플
근본 장애: `_PROFILES` 멤버십이 (a) conviction 측정 key_conditions 와 (b) setup_quality_gate
entry 게이팅(`has_verified_profile`)을 **겸직** → 프로필 추가 = entry 행동 변경(백테 필요).
**해결**: 측정-전용 레지스트리 분리.
- `engine/decide/signal/engine_profile.py`: `_MEASUREMENT_PROFILES` + `register_measurement_profile` +
  `get_measurement_profile`(=_PROFILES ∪ _MEASUREMENT_PROFILES ∪ DEFAULT) + `has_measurement_profile`.
- 측정 소비처(extract_condition_evidence·weighted_condition_strength·build_entry_decision tf·
  profile_verified)를 `get_measurement_profile`/`has_measurement_profile`로 전환.
- **`has_verified_profile`(게이팅)은 `get_profile`(=_PROFILES)만 참조 = 디커플** → entry 행동 byte-identical.
- 빈 registry 에서 byte-identical 검증 후 4 프로필 채움.

## 3. 엔진별 매핑 (Workflow → codex 검증 → 구현)
- **Workflow**(8 에이전트, 699k tok): 4엔진 evaluate() 코드-그라운디드 정독 → key_conditions +
  emission 제안 → 독립 verify. verify 가 MTFConfluenceSwing 4번째 dim(htf_trend_separation) 의
  "이미 계산됨" 규칙위반(엔진은 EMA 부호만, graded gap 미계산) 적발 → DROP(3-key).
- **Codex xhigh 2패스**: ①사양(dims/정규화/부호) — fade 부호 뒤집힘 0, S0/S1 0 ②배선(emit 위치·변수
  매핑·키 일치·디커플 무결성) — wiring defect S0/S1/S2 0.
- **구현**: `setup_primitives.py` 에 4 helper(crowd_fade/spot_perp_cvd/max_pain_pin/mtf_confluence
  _conditions, _clamp01·denom 가드·side-aware) + 4엔진 evaluate() 에 `setup_conditions=` emit +
  `_MEASUREMENT_PROFILES` 4 등록(모두 `_PROFILE_EXEMPT` 유지 = 게이팅 불변).

### 채택 key_conditions
| 엔진 | dims (정규화 앵커) |
|---|---|
| CrowdFade | div_zscore_extreme(\|z\|/2thr), div_magnitude(\|div\|/0.5), taker_aggression(side-aware/0.3) |
| SpotPerpCVD | cvd_div_zscore(.5), spot_perp_div_magnitude(.25, \|div\|/0.2), perp_chase_imbalance(.25, side opposing) |
| MaxPainPin | pin_distance(\|dist\|/4), expiry_proximity(1−d/3), oi_conviction(oi/2·min_oi) — 앵커 전부 엔진 게이트 내부 |
| MTFConfluenceSwing | pullback_tightness(1−prox/tol), rvol_expansion(rvol/2·min), rs_leadership(side-aware pct) |

## 4. 검증
- 스모크: 4엔진 profile_verified(has_measurement)=True ∧ gating(has_verified)=False(디커플 입증),
  emit 키==프로필 키(0.5 fallback 없음), strength real(≠0.5), fade 부호 정합.
- 신규 테스트 4 + test_imp318 갱신(디커플 의미 반영 — 측정프로필 有+게이팅 無 → verified 직접 검증).
- **회귀: 4211 passed**, 실패 0.

## 5. 롤백 / 잔여
- 롤백 = `_MEASUREMENT_PROFILES` 4 entry + 4 emit 줄 revert(관측-only·env flag 불요, _PROFILES 패턴과 동일).
- 앵커 일부(CrowdFade 0.5/0.3, SpotPerpCVD 0.20/0.50)는 scale 선택(엔진상수 아님) — observe-only 라
  단조·부호 정상이면 무해, 라이브 baseline 샘플로 추후 캘리브 가능(S3, blocker 아님).
- MaxPainPin/MTF 4번째 dim(graded EMA gap)은 evaluate 에 계산 추가 필요 = 별도 IMP.

## 잔여 S0/S1: 없음.
