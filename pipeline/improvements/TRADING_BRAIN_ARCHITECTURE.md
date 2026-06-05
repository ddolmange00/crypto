# 매매 두뇌 아키텍처 — 수학 학습 메타포 (Trading Brain v1 설계)

> 작성 2026-05-30. 주인님 비전: **매매를 "수학 공부"처럼.** 단원(큰그림/게이트) → 유형학습(세부 진입엔진)
> → 문제풀이(실전매매) → 채점/복습(맞은 이유 강화 / 틀린 이유 분석: 계산실수 vs 잘못된 매칭).
> 하나의 진입에 여러 근거 → 확신도 → 비중/배율. 다양한 유형(엔진)을 자유자재로 다뤄야 잘한다.
> 본 문서는 이 비전을 코드 검증 기반 아키텍처로 옮긴 블루프린트다. 자가발전 3-loop 가 "복습 엔진"으로 들어간다.

---

## 0. 메타포 → 시스템 매핑

| 수학 학습 | 매매 시스템 | 역할 |
|---|---|---|
| **단원명** (큰그림) | **Layer 0 — Context/Regime Scoper** | 시장상황·차트배열·추세로 *적용할 유형 범위(엔진 서브셋)* 를 좁힌다 |
| **단원 유형** | **Layer 1 — Type Library (엔진 + 조건 프로필)** | 각 엔진 = 한 "유형". 어떤 조건이 중요한지(근거 조건) 선언 |
| **문제풀이** | **Layer 2 — Multi-Basis Solver (실전 진입)** | 실시간 봉/거래량/이평/VWAP/청산맵 관찰 → 여러 근거 수집 → 확신도 → 비중·배율 |
| **채점** | **Layer 3 — Attribution (귀속)** | 맞음/틀림 판정 + 틀린 이유 2분류: **계산실수(파라미터)** vs **잘못된 매칭(조건↔유형)** |
| **복습** | **Self-Evolution 3-loop** | 맞은 유형 강화 / 계산실수→Loop B 파라미터 교정 / 잘못된매칭→조건↔유형 가중 재학습 |

> 핵심 원칙(수학과 동일): **한 가지 방법만 고집하면 못 푼다.** 다양한 유형(엔진 라이브러리) + 배경지식(조건/regime)
> + 여러 근거의 교차검증 + 유형별 숙달(자가발전). 이게 갖춰져야 비로소 "잘 푼다".

---

## 1. Layer 0 — Context Scoper (단원: 적용 유형 범위 좁히기)

**목적**: 큰그림(regime·차트구조·추세·변동성·세션)으로 *지금 풀 만한 유형(엔진)* 의 후보 범위를 좁힌다.
아무 유형이나 다 적용하지 않는다 — 단원이 정해지면 그 단원 유형만 푼다.

**입력 신호** (다축 큰그림):
- 매크로 regime: `macro_bias.compute_macro_bias` (risk ON/NEUTRAL/OFF), `classify_regime`(1d bull/range/bear)
- 학습 regime 셀: `regime_cell`(1h trend×vol ADX) — 이미 구현(IMP-231)
- 차트 구조: 추세/횡보/돌파/되돌림 (HTF EMA 정배열·ADX·BB 폭) — **부분(엔진 내부에 산재, 통합 분류기 없음)**
- 세션/유동성: `session_risk_schedule`

**출력**: `eligible_engines` (적용 가능 유형 서브셋) + 각 유형의 *기대 적합도*(regime-affinity prior).

**현 코드**: `RegimePresetSelector`(risk_regime→preset swap, 거침) + `engine_presets`(weapon-set 명명 그룹).
**갭**: (a) 차트구조 분류기 부재(추세/횡보/돌파를 명시 분류) (b) regime→엔진 affinity 가 거친 3-preset 뿐, 엔진별
세밀한 "이 유형은 이런 큰그림에서 잘 맞음" 프로필 없음.

---

## 2. Layer 1 — Type Library (유형: 엔진 + 조건 프로필)

**목적**: 각 엔진 = 한 "유형". 24+ 종 보유(이번에 6종 추가 ON). 다양성이 무기([feedback_signal_diversity]).
주인님이 분봉/스캘핑/스윙 전략을 주면 → 해당 엔진 구현 → 라이브러리에 등록 → 시스템이 "유형학습".

**유형이 선언해야 할 메타 (신규 — 조건 프로필)**:
```
EngineProfile {
  name, tf(scalp/day/swing), side_bias,
  regime_affinity: {up_trend: .., range: .., ...},   # 어떤 큰그림에서 잘 맞나
  key_conditions: [                                   # 이 유형의 "근거 조건"
    {name: "1h_downtrend", weight: .., extractor: fn},
    {name: "volume_surge", weight: .., extractor: fn}, ...
  ]
}
```
→ 진입 시 각 조건의 *강도*를 기록 → Layer 3 가 "중요한 조건이 약했는데 적용했다(잘못된 매칭)"를 판정 가능.

**현 코드**: 엔진들은 `evaluate(snapshot)→TradeSignal` 만 제공. condition-profile 없음.
**갭**: `EngineProfile`(조건 프로필 + regime-affinity) 신설 + 각 엔진이 선언. 진입 시 조건강도 로깅.

---

## 3. Layer 2 — Multi-Basis Solver (문제풀이: 여러 근거 → 확신 → 비중·배율)

**목적**: 실시간 세부 관찰(봉/거래량/이평/VWAP/OI/펀딩/청산맵/오더북)에서 **여러 엔진이 같은 타이밍을
지지** → 근거가 많을수록 확신↑ → **비중/배율↑**. (수학: 한 문제, 여러 풀이 근거가 받쳐주면 확신.)

**흐름**:
1. Layer 0 eligible 엔진들이 현재 봉 평가 → 발화한 엔진 = "근거(basis)".
2. 근거 수집 → **Conviction = Σ(basis 독립성 × 조건강도 × regime-affinity)**. 단순 개수 아님(독립적·강한·맞는 근거일수록 가중).
3. **Conviction → size/leverage 스케일** (확신 클수록 비중·배율↑), 단 리스크 상한 내.
4. 진입 기록: 모든 근거 + 각 조건강도 + conviction + 사용 파라미터 → `EntryDecision` (Layer 3 귀속용).

**현 코드**:
- `multi_tf_confluence`: TF 동의 수 → grade D/B/A/S → **score_boost(선택용 점수)만**. 확신→사이즈 아님.
- `weighted_aggregator`: weapon_weight×tier → 점수.
- `cross_engine_filter`: min_confirms 동의 → 진입 허용/차단(게이트, 사이즈 아님).
- `kelly_sizing`: 과거 승률 기반 risk% — **confluence 미참조**.

**갭(핵심)**: **확신도(여러 근거) → 사이즈/배율 매핑이 없다.** confluence 는 점수만 올림.
→ `ConvictionSizer` 신설: conviction → size_mult(bounded). **직교 조합 규칙**:
`eligibility(L0) → 엔진발화 → weapon_weight(선택순위) → conviction(사이즈배수) → Kelly(기본risk%·상한)`.
(weapon_weight=어느 유형, conviction=얼마나 크게, Kelly=리스크 바닥/천장 — 곱이 아니라 역할 분리.)

---

## 4. Layer 3 — Attribution (채점: 맞은/틀린 이유)

**목적**: 청산 후 결과를 "왜"까지 귀속. 이게 복습(자가발전)의 입력.

**맞음(win)** → 그 유형+조건 조합 강화: "이 큰그림·이 조건강도에서 이 유형이 통했다" → 유사 유형 정교화.

**틀림(loss)** → 2분류:
| 실패 유형 | 정의 | 학습 경로 |
|---|---|---|
| **계산실수** | 유형 매칭은 맞았는데 세부 수치(SL/TP/사이즈/타이밍)가 빗나감 | **Loop B 파라미터 교정**(param_optimizer, 이미 구현) |
| **잘못된 매칭** | 그 유형의 *중요 조건이 약했는데* 적용함 (배경 오판) | **조건↔유형 가중 재학습**: "이 조건 비중 높을 때만 이 유형 적용" |

판정 방법: `EntryDecision` 의 조건강도 로그를 본다. 핵심 조건이 강했는데 졌으면 계산실수(파라미터 의심).
핵심 조건이 약했는데(낮은데) 적용해서 졌으면 잘못된 매칭(매칭 규칙 의심).

**현 코드**: Loop A(엔진 가중)·Loop B(파라미터)·regime 셀. **갭**: (a) 조건강도 로깅(EntryDecision) (b)
2분류 귀속기 (c) 조건↔유형 매칭 학습(P(유형 성공 | 조건 프로필)).

---

## 5. 복습 엔진 = 자가발전 3-loop (이미 구축, 이 프레임에 재배치)

| Loop | 메타포 | 상태 |
|---|---|---|
| **Loop A** weapon_weight | 어느 유형을 더 신뢰 (유형 숙달도) | ✅ + 상대중심화 가드 |
| **Loop B** param_optimizer | **계산실수 교정** (세부 수치 grid+holdout) | ✅ 폐회로 |
| **Loop C** LLM 소견 | 맞은/틀린 이유 정성 분석 → 주간 문서 → 사람 승인 | ⏳ |
| **신규 Loop D** 조건↔유형 매칭 | **잘못된 매칭 교정** (조건 프로필 학습) | ⏳ 본 비전의 신규 핵심 |

---

## 6. 새 유형(엔진) 추가 계약 — 주인님이 전략 줄 때

분봉/스캘핑/스윙 전략 → 엔진 1개 구현 시 다음만 채우면 4레이어+학습에 자동 편입:
1. `evaluate(snapshot)→TradeSignal` (기존 계약).
2. `EngineProfile`: tf·side_bias·regime_affinity·key_conditions(근거 조건+추출기).
3. `engine_name` 등록(_KNOWN_ENGINES — drift 테스트가 강제) + optional 플래그(또는 base).
→ 자동으로: L0 regime-scoping, L2 confluence/conviction, L3 조건로깅, Loop A/B/D 학습 대상이 됨.

---

## 7. 데이터 현실 제약 (이번 세션 검증 — 설계가 반드시 반영)

- **수수료 지배**: 왕복 0.08% > 단타 gross 엣지. → L2 conviction→size 는 *fee 넘기는 엣지*가 전제.
  scalp(작은 이동)은 fee-killed, **swing/trend(큰 이동)이 fee 를 넘긴다**(shadow: SWING_TREND +0.37% gross).
  → L0/L1 이 **fee 넘길 유형(큰 이동·높은 R:R·고확신)을 우선 scoping**해야 함.
- **monocultural 데이터**: 현 학습데이터 98.8% 가 단일 패턴(Breakdown 숏 small-alt 저rvol). → 다양성 ON(이번 6엔진)
  으로 유형별 데이터 수집이 *선행 필수*. 안 켜면 유형학습 불가(주인님 지적 정확).
- **게이트는 대체로 옳음**: 막힌 진입 net 음수(fee). → 게이트 완화가 아니라 *엣지 큰 유형 + fee 절감(maker)*.

---

## 8. 로드맵 (증분 — 기존 R10 위에)

| 순서 | 작업 | 레이어 | 상태/의존 |
|---|---|---|---|
| 0 | 다양성 ON(6엔진) + 봇 재시작 → 유형 데이터 수집 | L1 | ✅ env / 재시작 대기 |
| 1 | **EngineProfile + 조건강도 로깅(EntryDecision)** | L1·L3 | 모든 학습의 토대 |
| 2 | **ConvictionSizer** (여러 근거→size/leverage, Kelly 직교) | L2 | feedback_high_return 정합 |
| 3 | **차트구조 분류기 + regime→엔진 affinity scoping** | L0 | regime_preset_selector 확장 |
| 4 | **Loop D — 조건↔유형 매칭 학습**(잘못된 매칭 교정) | L3 | EntryDecision 로그 누적 후 |
| 5 | Loop C(LLM 소견 주간문서) + fee(maker) | 복습·구조 | 병행 |
| 6 | 데이터 누적 후 승자-유형 분석 → 신규 유형 설계 | L1 | paper N주 후 |

### 아이디어 백로그 (0-E — 완성도/수익성, 계속 추가)
- **[IDEA] fee-aware 진입 게이트**: 진입은 *기대 gross 이동 ≥ 2×fee(0.16%)* 일 때만. 근거: 막힌/실행 진입 모두
  gross 엣지<fee 라 net 적자(shadow 검증). 방향: EngineProfile 에 `min_expected_move_pct` 추가 → 횡보·소이동 셋업
  scoping 제외. 기대효과: 구조적 fee-bleed 직접 차단. Phase L0/L1.
- **[IDEA] conviction→leverage 차등**: 근거 많고 강할수록 배율↑ ([feedback_high_return] A+/A/B 차등). L2.
- **[IDEA] decision_id 링크**: `EntryDecision`↔`trade_log` 연결 → 승/패에 어떤 조건이 강/약했는지 정확 귀속
  → Loop D(잘못된 매칭) 학습 데이터. L3.
- **[IDEA] 독립성 가중 conviction**: 같은 TF/상관 엔진 중복 근거는 할인, 독립 근거는 가산(현 단순 강도합 개선). L2.

> 각 단계 단일 IMP·플래그·테스트·REGISTRY. "한 가지 방법 고집 금지" = 다양성·교차근거·유형숙달을 코드로 구현.
