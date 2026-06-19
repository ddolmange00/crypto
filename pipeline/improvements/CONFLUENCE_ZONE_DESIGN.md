# Confluence Zone System — 설계 정식화 (주인님 아이디어, 2026-06-11)

> 출처: 2026-06-11 주인님↔Claude 토론. 주인님이 "막 떠오른 아이디어"를 단계적으로 정리.
> 목적: **기존 Phase 방향과 대조**해 "이미 계획된 것 vs 부분 구현 vs 완전 새 아이디어"를 가른다.
> ⚠️ 본 문서는 **설계 정식화 + 토론 로그**다. 기존 Phase(`PHASE_STATUS.md`)는 수정하지 않는다.
> 구현 착수 시점·IMP 등록은 주인님 승인 후. 현재 상태 = **토론/설계 단계 (코드 0)**.
> 규율: [[feedback_trading_algo_vetting]] (observe-first → cohort → Codex → enforce), 0-A(직관 가중치 금지).

---

## 0. 한 줄 요약

각 의미있는 TF(4h/1h/15m/5m)마다 **여러 근거가 겹치는 가격대 = 지지/저항 zone**을 미리 산출해두고,
가격이 그 zone에 닿기 *전·후* 에 "지지하나 / 뚫리나"를 판단해 롱/숏 방향을 정한 뒤,
zone 구간에 사다리(분할)로 진입한다. **regime은 방향을 강제하지 않고, zone이 방향을 정한다.**

핵심 효과(주인님 지적): 급락 시 "무조건 숏 추격"(끝자락 FOMO)을 구조적으로 차단하고,
하락장에서도 큰 지지선 반등(=추세 전환)을 데이터로 포착한다.

---

## 1. 아키텍처 — 2 레이어 분리 (주인님 핵심 통찰)

주인님이 토론 중 재료를 두 종류로 정확히 갈랐다. 이게 시스템의 뼈대다.

```
┌─ Layer 1: ZONE GEOMETRY  ("어디서" — 가격축 재료 겹침) ──────────────┐
│  각 TF(4h/1h/15m/5m) × {피보·청산맵·스윙고저점·이평선·VPVR}          │
│  → 같은 가격대에 몇 개가 겹치나 = 겹침 카운트(confluence count)      │
│  → 지지 zone / 저항 zone (점 아닌 band=구간) + 강도(겹친 개수)        │
└──────────────────────────────────────────────────────────────────────┘
                              ↓
┌─ Layer 2: HOLD / BREAK BIAS  ("지지냐 돌파냐" — 맥락축 재료 투표) ───┐
│  접근의 성격(RSI·속도·거래량 = ✅ support_bounce_study 데이터)        │
│  + 펀비/CVD + regime 재사용 + [뉴스는 observe만, 맨 끝]               │
│  → 각 신호는 "지지 유리(+) / 돌파 유리(−)" 방향 투표 (가중치 직관 금지)│
│  → 롱(지지 예상) / 숏(돌파 예상) / 회피                                │
└──────────────────────────────────────────────────────────────────────┘
                              ↓
   reversal_candle 트리거(닿는 순간 확인) → ladder_plan 분할진입
   (zone 상단=1차 진입, 하단=2차 진입 — 구조 강하면 2차 비중↑)
```

### 1-A. 재료 분류 (주인님 구분 그대로)

| 종류 | 성질 | 재료 | 코드 위치(이미 있음) |
|---|---|---|---|
| **가격축 (Geometry)** | 각 TF의 *정해진 가격 숫자* → zone에 포함 | 피보나치 | `engine/observe/analysis/fibonacci.py`, `leg2_placement.py` |
| | | 청산맵 | `setup_primitives.py`, `liquidation_recover.py` |
| | | 스윙 고저점/PDH·PDL | `engine/observe/analysis/key_levels.py` ⭐ 씨앗 |
| | | 이평선/VWAP | `ma_alignment.py`, `vwap_*` |
| | | 거래량 밀집(VPVR) | `engine/observe/analysis/volume_profile.py` |
| **맥락축 (Bias)** | 가격선 아닌 *상태 수치* → hold/break 판단 | 접근의 성격(RSI·속도·vol) | `support_bounce_study.py` ✅ 데이터 |
| | | 펀비/CVD | `positioning.py`, `cvd_divergence_signal.py` |
| | | regime(나스닥·매크로 포함) | `macro_regime_provider`, `events.py` |
| | | 뉴스 | `news_force_refresh.py` (⚠️ 도먼트) |

---

## 2. ⭐ 기존 Phase 방향 대조표 (핵심 — 주인님 요청)

> 각 구성요소가 **(A) 이미 계획·구현됨 / (B) 부분 씨앗만 / (C) 완전 새 아이디어** 중 무엇인지.

| 구성요소 | 기존 Phase/문서 위치 | 분류 | 비고 |
|---|---|---|---|
| **롱·숏 엔진 동시 가동** | 라이브 (trend_pullback + breakdown + ~40엔진) | **A 완료** | 양방향 평가는 이미 함 |
| **멀티 TF confluence 점수** | `multi_tf_confluence.py` 라이브 | **A 완료** | 단 *점수*지 *가격 zone* 아님 |
| **사다리 분할진입 (1차/2차)** | IMP-284 / AB-0024 / R3④ | **A 완료(OFF)** | 빌드 완료, `CRYPTO_LADDER_*=0` 휴면 |
| **2차 레그 비중 동적화** | `ladder_weights.py` | **A 완료** | 구조강도 기반(직관 아님). "먼쪽 더받기"의 올바른 버전 |
| **접근의 성격으로 지지/붕괴 판별** | `support_bounce_study.py` ✅ 5y 데이터 | **A 완료(연구)** | Layer 2의 데이터 백본 |
| **닿는 순간 반전 트리거** | `reversal_candle.py` | **A 완료** | |
| **하락장 롱 차단 완화 (regime≠방향강제)** | `regime_side_gate` (VETTING ⏳) + R4③④⑤ | **A 계획됨(미착수)** | 주인님 "숏만 치면 안된다"=정확히 이 게이트 |
| **단일 regime 스냅샷 소비 계약** | Roadmap **R4①** | **A 계획됨** | Layer 2 regime 부분과 동일. 현재 이중피드(B등급) |
| **support/resistance 진입 게이트** | `support_resistance_gate` (VETTING ✅enforce) | **A 부분완료** | capitulation 예외=flow 조건. zone과 연결 가능 |
| **추세전환 분류기** | `trend_reversal.py` / AB-0020(G-REVERSAL observe) | **A 부분완료** | 큰 지지선 반등=transition 포착 |
| **이벤트→시나리오 재분석** | AB-0021/0025 (force-refresh) | **A 부분완료** | |
| **풀백 도달 시 재평가 큐** | Roadmap **R3②** (QUEUE_PULLBACK 실큐, observe) | **A 부분완료** | zone 도달 대기와 직결 |
| **🔴 멀티소스×멀티TF Zone Geometry 산출기** | **없음** (`key_levels.py`가 씨앗만) | **C 완전 새것** | ⭐ 본 설계의 핵심 빈자리 |
| **🔴 가격축 재료를 가격대로 투영+겹침 카운트** | **없음** | **C 완전 새것** | confluence.py는 *진입점수*지 *가격지도* 아님 |
| **🔴 zone band → ladder 1·2차 자동 매핑** | 부분 (`leg2_placement` 구조 선택) | **B 씨앗** | zone 산출기 있으면 연결 자명 |
| **🔴 Layer1+Layer2 통합 "zone 중심" 아키텍처** | **없음** | **C 새 종합 관점** | 흩어진 게이트를 zone 하나로 묶는 프레이밍 |

### 대조 결론 (3줄)

1. **Layer 2 (방향 판단)는 대부분 이미 계획·부분구현됨** — regime_side_gate·support_resistance_gate·trend_reversal·R4 레짐 트랙·support_bounce_study. 주인님 아이디어는 이들을 **하나의 일관된 목적("zone이 방향 결정")으로 묶는** 가치가 큼.
2. **Layer 1 (Zone Geometry 산출기)는 완전히 새 영역** — 어디에도 "멀티소스를 가격대로 투영해 겹침으로 zone을 그리는" 엔진이 없다. `key_levels.py`는 PDH/PDL/스윙만 다루는 씨앗. **이게 본 설계의 진짜 신규 기여.**
3. 따라서 **이 아이디어 = 기존 흩어진 Layer 2 재료들을 위한 "공통 좌표계(Layer 1 zone)"를 새로 만드는 것**. 통합 프레이밍이 새롭고, 그 뼈대(zone geometry)가 새 구현 대상.

---

## 3. 설계 원칙 (불가침)

1. **겹침 카운트 우선, 가중치 직관 박기 금지 (0-A)** — Layer 1은 "몇 개 겹치나"만 센다. 재료별 중요도 가중치는 cohort 데이터로 *측정*한 뒤에만. 지금 `청산맵 0.3, 피보 0.25` 식으로 박으면 과적합 + 학습 오염.
2. **regime = soft prior(임계조정), zone = 방향 결정자** — 하락장은 롱을 *금지*하지 않고 "롱 기준을 더 엄격히"(더 강한 confluence + 더 확실한 반등 캔들 요구). 데이터 근거: `support_bounce_study`("지지 60% 유지는 추세 무관").
3. **TF 계층 역할 분리** — 4h=WHERE(큰 구조), 1h/30m=BIAS(추세 정렬), 15m/5m=WHEN(트리거). 4h zone 안에서 15m 트리거 시에만 진입(5m만 보면 현 FOMO 추격 재현).
4. **맥락축은 검증된 것부터 단계적** — 접근성격(✅) → 펀비/CVD → regime 재사용 → 뉴스(맨 끝, observe만). 나스닥/경제지표는 regime에 이미 반영되므로 **이중 카운트 금지**.
5. **observe-first** — Layer 1은 zone을 `entry_decisions` context에 *기록만*. 행동 무변경 → cohort → Codex(/codex-quant+/codex-safety) → enforce. 한 번에 하나(격리).

---

## 4. 착수 계획 (제안 — 승인 후)

| 단계 | 내용 | 게이트 |
|---|---|---|
| **S1** | `ConfluenceZoneMap` observe 엔진 — 가격축 5재료를 TF별 가격대로 투영, 겹침 카운트로 zone band 산출. context에 기록만(행동 0) | codex_required(signal). observe |
| **S2** | Layer 2 배선 — 기존 support_bounce_study 접근성격 + regime을 zone hold/break bias로 연결(여전히 기록만) | learning 무관(판단 라벨) |
| **S3** | cohort 누적(zone 강도 × net-R) → 겹침 강도가 실제로 hold율과 상관있는지 검증 | n≥30, /codex-quant |
| **S4** | enforce — zone 기반 진입/회피 + ladder(R3④) ON 연결 | Codex S0/S1=0 + 주인님 승인 |

선행 의존: R4①(단일 regime 계약)이 Layer 2 regime 부분과 겹치므로 **R4와 보조를 맞추면 이중작업 회피**.

---

## 5. 토론 로그 / 아이디어 적재 (주인님 계속 추가)

> 주인님이 토론하며 내는 추가 아이디어를 여기 append. 정리되면 위 섹션에 반영.

- **(2026-06-11)** 출발 아이디어: TF별 양방향 시나리오 + zone 진입(롱 10→4 / 숏 4→10) + 뒤 레그 비중↑.
- **(2026-06-11)** 발전 ①: 미리 레벨 깔면 급락 FOMO 숏 추격 차단. 진입 직전 "깨지나 지지하나" 판단.
- **(2026-06-11)** 발전 ②: 재료 = 가격축(피보·청산맵=정해진 숫자 → zone 포함) vs 맥락축(펀비·거래량·뉴스·나스닥·경제지표 → 지지/돌파 가중 판단).
- **(2026-06-11)** 발전 ③: regime이 방향 강제하면 "하락장=숏만"의 불상사 → zone으로 추세 전환 타이밍도 포착해야. regime=soft prior.
- **(2026-06-11)** 진단 전환: 손실>이익 원인 = **진입 타이밍(압도적) > 관리**. 진입 정교화로 방향 확정 → §7.
- **(2026-06-11)** 엔진 라우팅(§10) → TF 역할(§11) → 분할/청산 철학(§12) → 털기/트랩(§13)으로 토론 확장.
- _(다음 아이디어 여기에…)_

---

## 10. 엔진 라우팅 — "어디서/언제 어떤 엔진" (2026-06-11)

**현황**: 봇은 **score-and-max** — 40개 엔진 전부 평가 → regime/weapon 가중치 곱 → `max()` 선택(bot.py:2536). 보조 게이트 `regime_engine_gate`(ADX×vol로 부적합 억제, **observe**), `weapon_weights`(학습 boost). → "상황 맞는 엔진 고르기"가 아니라 "다 켜고 점수로 거르기".

**진단 연결**: 손실 다수 = 상황 부적합 엔진 발화(LSR/FearGreed 가 가격구조 무시, Breakdown 이 지지선 위 숏). score-and-max 가 부적합 엔진을 못 거름.

**정답 = 2D 라우팅 매트릭스** `regime(장세) × zone-context(가격이 구조상 어디)`:

| | 지지 zone | 저항 zone | 중립 | 돌파 |
|---|---|---|---|---|
| 레인지장 | MR 롱(SupportDip·VWAP·Keltner) | MR 숏(ResistReject·CrowdFade) | 관망 | — |
| 추세장(상승) | 눌림 롱(TrendPullback·Fib) | 익절/관망(역추세숏 금지) | 추세추종 | 돌파 롱(Donchian) |
| 추세장(하락) | 반등 후 숏(Breakdown retest) | 숏(저항 거부) | 추세추종 숏 | 돌파 숏 |
| 전환장 | Wyckoff Spring | Wyckoff UTAD | reversal | — |

**zone = 매트릭스의 가로축(WHERE)** — 우리 작업이 `regime_engine_gate`의 빠진 축을 채움. 게이트는 score-max 를 *대체*가 아니라 *앞단 필터*. 주의: 오분류 false-block(R4 히스테리시스), 칸 과세분(표본부족), score-max 장점(놓침0) 보존.

---

## 11. TF 역할 — 점수화 대신 제약+트리거 (2026-06-11)

**주인님 직관(둘 다 옳음)**: ① TF 점수화 거부(4h+15m 한 숫자로 합치면 맥락 소실 — GPT 상관피처 합산 맹점과 동일) ② **단타의 본질 = 추세 추종 아닌 "단기 zone 짧게 왕복"**.

- **점수 대신 제약+트리거**: HTF/zone=제약("단기지지 있으니 숏 조심"), LTF 엔진=트리거. if-then(곱/합 X). = §1 "regime soft-prior, zone 방향결정" 재확인.
- **단타=시간 스케일 분리**: "4h 숏+15m 롱"은 모순 아님(다른 시간 게임). 단타 TP=다음 단기 zone(가까움→짧음), 스윙 TP=큰 4h zone(멀음→김).
- **"단기지지니 숏 조심" = room_R**(GPT). 점수 깎기 아니라 "다음 지지까지 공간이 fee+SL 대비 충분한가" 거리 판정.
- ⚠️ HTF 무시 X — 강추세 역행 단타는 쓸림. HTF=단타 *크기·속도 제약*(4h 강하락→15m 롱 단타는 더 작게·빠르게·TP 가깝게). 짧게 먹으니 승률 받쳐야(zone+접근성격).

| TF | 역할 |
|---|---|
| 4h zone | 큰 구조 = bias/제약 |
| 1h | 중기 정렬 = context |
| 15m/5m zone | 단타 무대 = trigger (TP=다음 단기 zone) |

**차트 패턴(H&S·컵앤핸들)**: 현재 **미구현(0건)**. 단 패턴도 결국 zone의 형태(H&S 넥라인=지지, 컵앤핸들 림=저항) → zone 이 80% 포착. 패턴은 후순위 보강재.

---

## 12. 분할진입 + 청산 철학 (주인님 5년 실전, 2026-06-11)

> [[feedback_trading_philosophy_5yr]] 참조. 우리 데이터 진단과 다수 일치.

- **2차 진입선 = 단기 저항/지지** — 진입 *전에* 1차/2차/손절 다 짜둠(무지성 물타기 X). = `leg2_placement.py`(구조 레벨 2차) 정확히 일치. 단 봇은 `CRYPTO_LADDER_ENTRY_ENABLED=0` **OFF**.
- **경험=데이터 일치**: "코인 단기 1~3% 무빙 드물다, 길게 5~10%"(주인님) = "MFE<0.3R 짧게 안 감"(우리 진단). **단타로 짧게 먹기 어려움 → 대다수 2차+시간 들인 스윙化**.
- ⚠️ **봇 청산 ↔ 주인님 철학 충돌**: 봇=`trade_style=SCALP`+**60분 TIME_STOP**(시간 컷) vs 주인님=**전조증상 캐치 시 컷, 없으면 들고감**. 진단의 TIME_STOP 손실 = 봇이 큰 무빙 전에 시간으로 잘라버림. **전조 기반 청산 재설계가 근본 처방 후보**.
- **분할 안전장치**: 2차는 구조에서만 / 손절은 2차 위(무효화) / `leg_risk_budget` 총위험 고정.
- **비중**: 저배율(5~10배, 20배 X) + 고비중 단계진입(시드 10→20→50%). = Kelly + leg 비중.

**핵심 미해결 질문(주인님께)**: "큰 무빙 전조증상"의 구체 신호? (거래량 급증/특정 캔들/호가 변화) — 시간 청산 대체의 핵심.

---

## 13. 털기/트랩 — stop-hunt·liquidation cascade (2026-06-11, 시드)

> 주인님: "롱털기/숏털기 무빙 심함. 팍 빠져 롱청산+숏유도→바로 반대로 급등(불트랩). 안 당하게 + 기회로."

- 현상 = stop-hunt / liquidation cascade / bull-bear trap. **안 당하기**: 손절을 명백한 지지/저항 *바로 밑/위*에 두지 말 것(거기가 털기 타겟) → 구조적 무효화 지점에 여유.
- **기회로**: 털기 후 반전 포착 = **Wyckoff Spring(지지 아래 털고 반등)/UTAD(저항 위 털고 하락)** — 이미 엔진 존재(확인 필요). + liquidation_recover/tier1_liquidation_reentry.
- ⚠️ 난제: 패닉 캐피출(74% 진짜 붕괴) vs 털기(반등) **구분**. = §9 "접근의 성격" + liquidation map + CVD divergence(가격 신저점인데 CVD 안 빠짐=털기 신호). → §13 별도 심층 토론 예정.

---

## 14. ⭐ 검증 로드맵 — "측정 먼저, 설계는 그 위에" (2026-06-11, 주인님 지시)

> 주인님: "Wyckoff 하나 켜는 band-aid 말고, **데이터 가설 검증 → 첫 단계부터 제대로 설계**." 꼬이지 않게.
> 원칙: 모든 설계 결정은 측정된 가설 위에만. 미측정 가설로 코드 박기 금지(0-A). observe-first.

### 14-1. 가설 검증 현황표

| # | 가설 | 상태 | 근거/측정법 |
|---|---|---|---|
| H1 | 손실>이익 = **진입 타이밍**(관리 아님) | ✅ **검증됨** | 손실 MFE<0.3R 40~78%, 관리(MFE≥0.7) ~0% (`diag_entry_vs_management.py`) |
| H2 | 지지선 롱·저항선 숏 **양방향 +EV** | ✅ **검증됨** | +0.344% / +0.307% (support_bounce·resistance_reject, 각 5000+) |
| H3 | **접근의 성격**(RSI+vol+approach)이 hold/break 판별 | ✅ **검증됨** | cell 변별 20~82%, 양방향 대칭 |
| H4 | Wyckoff 0건 = **block_long 자기차단** | 🟡 **유력·미확정** | 패턴 7000+회 발생 vs 라이브 0건. **측정 남음**: 라이브 패턴순간 block_long 빈도 |
| H5 | **라우팅 실패** — 좋은 무기 잠자고 나쁜 무기 손실 | 🟡 부분 | Wyckoff/SupportDip/LiqRecover 0건 vs LSR/FearGreed 활발+손실. **측정**: 엔진별 발화×적합상황×net-R |
| H6 | **시간청산(60min)이 큰 무빙 전에 자름** (전조청산이 나음) | 🔴 미측정 | **측정**: TIME_STOP 청산 후 가격경로 — "더 들고 있었으면 net-R 어땠나"(이미 mfe_path+청산후 추세 일부 있음) |
| H7 | **2차 진입선=단기구조** 분할이 평단 개선(물타기 아님) | 🔴 미측정 | **측정**: 캐시로 1차+2차(구조레벨) vs 1차만 — 최종 net-R·MDD 비교 |
| H8 | **털기(stop-hunt) 후 반전** 빈도·수익성 | 🔴 미측정 | **측정**: 캐시로 swing 침범+반전 빈도 + 그 후 net-R (Wyckoff 패턴=이미 7000회 확인, 수익성 미측정) |
| H9 | **room_R/expected_net_R 이 MFE 예측** (GPT 핵심) | 🔴 미측정 | **측정**: 진입 시 다음 반대 zone 거리 ↔ 실제 MFE 상관/단조성 |

### 14-2. 설계의 3대 기둥 (이게 통과해야 설계 확정)

1. **진입 단위 = expected_net_R** (H9) — "강한 zone이냐"가 아니라 "기대 net-R 양수냐". zone room_R 이 실제 MFE 를 예측하면 전체 진입 설계의 기반.
2. **청산 단위 = 전조 기반** (H6) — 시간(60min)이 아니라 "큰 무빙 전조". TIME_STOP 손실의 근본 처방.
3. **라우팅 = 좋은 무기 깨우기** (H4·H5) — regime×zone 매트릭스로 상황 맞는 엔진. block_long 자기차단 해소 포함.

### 14-3. 측정 우선순위 (의존순·임팩트순)

| 순서 | 측정 | 왜 먼저 | 산출물 |
|---|---|---|---|
| **M1** | H9 room_R↔MFE 예측력 | 진입 설계의 기반 단위 | room_R bucket × MFE_R 단조성 |
| **M2** | H6 시간청산 기회손실 | 청산 설계 기반 + 주인님 철학 핵심 | TIME_STOP 후 가격경로 net-R |
| **M3** | H4 Wyckoff block_long 확정 | 라우팅 처방 확정 | 라이브 패턴순간 block_long 빈도 |
| **M4** | H5 라우팅 전수 | 엔진별 적합도 맵 | 엔진×상황×net-R |
| **M5** | H7·H8 분할·털기 | 부수(핵심 3기둥 후) | 분할 vs 단발, 털기 후 net-R |

> 각 측정 = read-only 스크립트, 행동 무변경. 통과 기준(예 M1: room_R 상위버킷 MFE_R 이 하위의 1.5x+ & 단조)을 측정 *전에* 고정(과적합 방지, PBO 정신). 통과한 가설만 설계에 반영.

### 14-4. 다음 액션

**M1(room_R↔MFE 예측력)부터 측정** — 진입 설계의 기반이라 1순위. 통과하면 expected_net_R 프레임 확정 → Zone-as-Gate observe 설계. 미통과면 room_R 가정 폐기(zone 거리가 MFE 예측 못함 = 다른 진입 단위 필요).

### 14-5. ⭐ 측정 결과 종합 (M1~M8 완료, 2026-06-11)

캐시 전수(BTC/ETH/SOL, 1h/15m, 5000+건/측정). 스크립트 `scripts/m1~m8_*.py`, diag `diag_entry_vs_management.py`.

| 측정 | 가설 | 결과 |
|---|---|---|
| M1 | room_R 단독이 MFE 예측 | **FAIL** — 단독은 무작위 baseline(전구간 음수). room 1-2R sweet spot. expected_net_R **곱셈구조** 확정 |
| M1.6 | 지지선+접근성격이 +EV | **PASS(조건부)** — 지지선 단독 −0.018(엣지 아님), +좋은접근성격 1-2R **+0.047R** |
| M2 | 60분 청산이 조기절단 | **PASS** — time_1(60분) 최저, 구조청산 **median +0.43R**(최대 레버). H6 확정 |
| M3 | force 조기손절이 −1R 꼬리 줄임 | **FAIL** — ±0.002R 노이즈(false-cut) |
| M4 | 구조SL(wick면제)이 개선 | **조건부** — 승률 +9%p(53→62%)지만 손절손실↑(−1.5R), buffer 민감 |
| M5 | 분할진입이 EV 개선 | **FAIL** — 승률 +16%p(53→70%)지만 mean 그대로(물타기 상쇄) |
| M6 | 반등확인이 falling knife 제거 | **엇갈림** — 승률↑이나 진입가 불리(room↓) 상쇄. 1h FAIL/15m 약PASS |
| M7 | 동적 트레일이 평균회귀에 도움 | **FAIL** — 평균회귀는 저항서 익절이 맞음(추세지속 3.4%). **청산↔진입유형 매칭** |
| M8 | 추세 눌림목+트레일 | **FAIL** — 단순 정의(ema터치) 조잡(27% 승률). 트레일 p99 +5.77 잠재력만 |

**⭐⭐⭐ 메타 결론**: ① **단순 기술적 진입(지지선/추세눌림)은 raw edge 얇거나 음수** — 코인 시장은 단순 패턴엔 효율적. ② **fee가 생사** — raw +0.026R 인데 taker fee(−0.08R)가 음수로 뒤집음, maker면 양수. ③ **구조 청산(60분X)이 최대 레버**(median +0.43R). ④ **청산은 진입유형에 매칭**(평균회귀=익절, 추세=트레일). ⑤ 진입 곱셈구조 = 위치 × 접근성격 × room 1-2R.

> 가장 확실한 +EV = **평균회귀(지지/저항+접근성격) + 구조청산 + maker = +0.026R**(얇지만 양수, 5000+건). 추세 큰수익은 진입 정교화 필요(단순 ema 정의로는 −EV).

---

## 15. 최고 매매방식 Spec + Shadow 구현 (2026-06-11, 주인님 결정)

> 주인님: "백테는 실전과 다를 수 있으니, 우리가 생각한 최고 매매방식을 구현해 **shadow 모드로 직접 테스트** 후 결정." → 메모리 [[feedback_backtest_vs_testnet]] [[feedback_trading_algo_vetting]] 정합.

### 15-1. Spec (8측정 + 토론 종합)

| 요소 | 사양 | 근거 |
|---|---|---|
| **진입 위치** | 지지/저항 zone(겹침=density, source 다양성) + room 1-2R sweet spot | M1, GPT §8 |
| **방향 엣지** | 접근의 성격(RSI/vol/approach) — 지지선 단독 아님. regime=soft prior, zone=방향결정 | M1.6, §1·§9 |
| **진입 확인** | 닿는 순간 반등확인(약함 — 가격대가 trade-off, observe로 양쪽 기록) | M6 |
| **청산(레인지)** | 구조(반대 zone)까지 익절. **60분 시간컷 폐기** | M2, M7 |
| **청산(추세)** | 트레일(샹들리에). regime이 레인지/추세 구분 | M7, §10 |
| **SL** | 구조 기반(지지선 아래+종가확인, wick 면제) | M4 |
| **분할** | 1차/2차 구조 레벨(승률↑, EV중립 — observe로 검증) | M5, [[feedback_trading_philosophy_5yr]] |
| **fee** | maker 지향(taker면 −EV) | fee 격리측정 |
| **라우팅** | regime × zone-context 2D 매트릭스로 엔진 클래스 선택 | §10 |

### 15-2. Shadow 구현 로드맵 (observe-first, codex_required)

| 단계 | 내용 | 게이트 |
|---|---|---|
| **S1** | `ConfluenceZoneMap` 산출기 — 가격축 재료 겹침 zone + 접근성격 라벨 + room. context 기록(행동 0) | signal, observe |
| **S2** | Zone 진입 신호 → `shadow_runner` 새 kind(`zone_strategy`)로 would_entry + 동적관리(구조청산/트레일) 시뮬 기록 | 기존 shadow 인프라 재사용 |
| **S3** | 라이브 누적 → cohort 분석(실전 mfe/mae/would_pnl) → **백테(+0.026R)와 실전 비교** | n≥30, /codex-quant |
| **S4** | 실전 +EV 확인 시 → enforce(testnet 실주문, maker) | Codex S0/S1=0 + 주인님 승인 |

### 15-3. 자산 (이 세션 산출)

- 연구 스크립트: `support_bounce_study.py`(지지 롱), `resistance_reject_study.py`(저항 숏), `diag_entry_vs_management.py`(진단), `m1~m8_*.py`(측정)
- 본 문서(§1~15) = 설계 SSOT. 구현 시 참조.

### 15-4. ⭐ Codex 설계 감사 (2026-06-11, xhigh, 구현 전) — findings 반영

> 독립 2차 감사. **active S0(실거래 누수)=없음**(observe 안전). 전 finding 실코드/문서 라인 대조 후 accepted(환각 없음). 아래 로드맵에 반영 완료.

**A. ⚠️S1 — 통계 타당성 (로드맵 핵심 수정)**: **n≥30 shadow로 +0.026R edge 판별은 불가능.** σ≈1R 가정 시 +0.026R 유의(95%/power80%) 판별에 **~11,600건** 필요(σ=0.5R도 ~2,900건). → **S3의 "n≥30 edge 비교" 폐기.** edge SSOT = 백테(5000+건). **shadow의 역할 = edge 검증이 아니라 배관·라벨·체결품질 sanity check.** 진짜 검증축 = **microstructure 분해**(maker fill률·post-only reject율·실현 fee·queue adverse selection·미체결 기회비용·fill 후 net_R). +0.026R이면 fee/체결오차가 edge보다 큼.

**B. S2 — 학습 오염 격리(요건 명시)**: 직접 학습 경로(weapon/self_evolution)는 `trade_log`/`ai_native_actions`만 소비 → shadow 직접 오염 없음. 단 `data_rollup.aggregate_shadow()`가 **kind 무구분 집계**(data_rollup.py:125) = 리포트 혼입 위험. **격리 요건**: ①`shadow_kind="zone_strategy"` 고정, `preset_name` `blocked_` prefix 금지 ②`trade_log`/`weapon_weights`/`engine_params`/실행 `TradeSignal` 필드 미사용 ③`data_rollup`에서 zone_strategy 제외(또는 typed rollup) ④전용 analyzer ⑤회귀: zone_strategy가 policy_lab·gate_opportunity·paired_challenger·self_evolution weapon delta에 영향 0.

**C. S4 enforce 선결 7개(maker, codex_required)**: ①submit은 `submit_order_with_risk_gate()` 단일 choke point(risk_submit.py:44) ②**MARKET fallback 금지** — base.py:84 default MARKET·executor.py:1347 ladder실패 full MARKET fallback → S4 실패=skip/fail-closed ③delayed maker fill 후 SL/TP/protective 원자연결(pending_maker_finalizer 순수판정=미연결) ④maker_entry stale cancel 확장(zone invalidation·stale signal·event risk·spread·opposite — 현재 TTL/kill만, pending_maker_cancel.py:46) ⑤**WS path 우회 차단** — zone gate는 scan/WS 공통경로(bot.py:3501 WS는 execute_signal만) ⑥pending maker lifecycle healthy preflight(default OFF) ⑦S4 primary gate fail-closed(기존 additive gate executor.py:453/492/1110 fail-open=observe엔 OK enforce엔 부적합).

**D. 우선순위(확정)**: **S1부터 맞음** — 단 "새 엔진" 아닌 **모든 후보 신호에 metadata observe**(room_R/zone_density/freshness/expected_net_R, §8-5 일치). Wyckoff block_long 확정 = **S1에 포함할 빠른 진단**(선결 아님, 방향 block만 분리·hard safety 유지). §10 regime×zone 라우팅 = **S1 이후**(zone evidence 없이 먼저 = hardcoded matrix 과최적화). 순서: **S1 metadata observe + Wyckoff 진단 병행 → zone cohort + microstructure 검증 → regime×zone routing observe**.

### 15-5. 로드맵 (Codex 반영 최종본)

| 단계 | 내용 | 게이트 |
|---|---|---|
| **S1** | 후보 신호에 zone metadata observe(room_R/density/freshness/expected_net_R) + Wyckoff block_long 라이브 진단 병행 | signal, 행동 0 (metadata-only) |
| **S2** | `shadow_kind="zone_strategy"` 전용 기록(§15-4 B 격리 요건 전부) + 동적관리 시뮬 | shadow 격리 + 회귀(학습 영향 0) |
| **S3** | **microstructure sanity check**(fill률·fee·체결품질·라벨 정합) — ⚠️edge 검증 아님(백테가 edge SSOT) | 배관/라벨 검증 |
| **S4** | enforce(testnet maker) — **§15-4 C 선결 7개 전부 + Codex S0/S1=0 + 주인님 승인** | codex_required, fail-closed |

---

## 7. 진입 정교화 — 진단 + 엔진 분석 + 아이디어 (2026-06-11)

### 7-1. 진단: 손실>이익은 진입 타이밍 문제 (데이터 확정)

`scripts/diag_entry_vs_management.py` (paper, reconstructor net-R SSOT):

| 측정 | 결과 | 해석 |
|---|---|---|
| 손실 숏의 MFE_R<0.3 비율 | **5심볼 40~78%** | 진입 직후 역행 = **진입 문제** |
| 손실 숏의 MFE_R≥0.7 비율 | **거의 0%** | 관리(본절 조기절단)는 주범 아님 |
| 숏 expectancy | −0.155R (n=65, 승43%) | |
| 롱 expectancy | −0.363R (n=15, 승47%) | 양방향 공통 |
| 본절/트레일 조기청산 | ETH 12건 중 TIME_STOP 11 / TRAILING 1 | "본절에 걸린" 게 아니라 **"안 갔다"** |

⚠️ 표본 작음(심볼당 10~18, 롱 15) → 통계 약하나 5심볼 동일 방향. **관리 손대기 전에 진입이 1차 병목.**

### 7-2. 근본 원인: 엔진이 "WHY는 보지만 WHERE를 안 본다"

손실 주범 엔진의 **가격구조(지지/저항) 인지 = 전부 0** (grep 확증):

| 엔진 | n | expR | MFE_R med | 진입 근거 | 가격구조 인지 |
|---|---|---|---|---|---|
| FearGreedExtreme | 15 | −0.363 | 0.475 | 공포/탐욕 지수 극단 | **0** |
| LongShortRatioExtreme | 20 | −0.264 | 0.266 | 군중 LSR 극단 | **0** |
| Breakdown | 21 | −0.104 | 0.364 | EMA 이탈+전저점 깨짐(이미 깨진 후) | **0** |
| DonchianVolumeBreakout | 5 | −0.217 | 0.167 | 채널 돌파 추격 | **0** |

- **모멘텀/돌파형**(Breakdown·Donchian): "이미 움직인 후" 진입 = 끝자락 추격. Breakdown은 "전저점 이탈"에서 숏 → **그 전저점이 큰 4h 지지선이면 곧 반등** = 주인님 ETH 패턴 정확히 일치.
- **지표 극단형**(FearGreed·LSR): "왜 역전될까"(sentiment)는 있지만 "어느 가격에서"가 없음 → 강한 지지 위에서도 숏, 저항 아래에서도 롱.
- 공통 = **WHERE(가격이 구조상 어디에 있나)가 진입 판단에 없다.** → 진단의 "MFE<0.3R"(갈 공간 없는 자리)와 직결.

### 7-3. 아이디어 (우선순위순) — 주인님 Zone 아이디어가 정확한 처방

| # | 아이디어 | 진단 직격 | 방식 | 비고 |
|---|---|---|---|---|
| **A** | **Zone-as-Gate** — 기존 엔진 신호 위에 Confluence Zone 게이트. "숏 신호 + 바로 아래 강한 지지 zone → 차단/보류" | 끝자락 진입 차단 | 신규 엔진 X, **게이트만**(over_extension_gate 패턴) | 모든 엔진 동시 개선·최소 침습 |
| **B** | **Zone-Distance = MFE 잠재력 사전추정** — 다음 반대 구조까지 거리를 R로 환산. "숏인데 다음 지지까지 0.3R = 갈 공간 없음 → 진입가치 낮음" | MFE<0.3R 직격 | 진입 품질 점수에 거리 R | 진단이 가리키는 *공간 부족*을 사전 차단 |
| **C** | **모멘텀 엔진 → 풀백 대기** — Breakdown이 "이탈 순간" 대신 "이탈 후 retest"에서 진입 | 끝자락→되돌림 | QUEUE_PULLBACK(R3②) 인프라 재사용 + zone | 진입 타이밍 정밀화(2차) |
| **D** | **지표 극단 엔진에 구조 필수화** — LSR/FearGreed = "지표 극단 AND 가격이 구조 지지/저항 도달" 둘 다 요구 | 지표≠위치 | A의 특수 케이스(WHY+WHERE) | LSR/FearGreed 손실 1·2위 직격 |

**핵심 판단**: 신규 엔진을 더 만들지 말고(발화원 추가 = 진단 역행), **기존 발화를 Zone으로 정제**(A·B)하는 게 진단("진입 정제")에 정확. C·D는 후속.

**검증 경로**: A·B를 observe로 깔고 → "Zone이 차단했을 신호들의 실제 MFE가 정말 작았나" 회고 검증 → 맞으면 enforce. (observe-first, cohort, Codex S0/S1 게이트.)

---

## 8. GPT(독립 2차) 자료조사 + 새 관점 (2026-06-11, xhigh)

> 우리 진단+설계(§1~7)를 GPT-5.5 에 주고 "사고 밖의 관점·검증된 기법·맹점" 요청. 핵심만 채택(0-A: 실코드/데이터 대조 후).

### 8-1. ⭐ 우리 설계의 진짜 맹점 (채택)

- **겹침 카운트는 독립 증거가 아니다** — 피보·스윙·VPVR·이평이 **같은 과거 OHLC에서 파생** → 4개 겹쳐도 "독립 4표"가 아니다. 단순 count 는 신뢰도를 과대평가. → **count 대신 source-family 다양성 + 밀도(density)로 가중**해야. (우리 §3 원칙 "겹침 카운트"의 보강 — count 는 1차 근사일 뿐.)
- **zone 은 벽이 아니라 자석** — 가격은 zone 까지 *끌려간 뒤* 반응. "근접"만으로 진입하면 진입 직후 adverse excursion(MAE)이 크다. → 진입은 "닿는 순간"이 아니라 **"반응 확인 후"**(Layer2 reversal 트리거 필수). 주인님 "닿기 전 판단 + 닿는 순간 확인" 2단계와 합치.
- **hold 55~60% 승률도 불충분** — break 손실 꼬리가 크면 기대값 음수. → hold/break 는 *승률*이 아니라 **expected net-R** 로 판정.

### 8-2. ⭐⭐ 핵심 프레임 전환: count → "first-passage / expected net-R" (채택, 최고 임팩트)

> GPT 핵심: **"강한 zone 인가?"보다 "이 진입이 SL 전에 목표(0.5R/1R/다음 zone)까지 실제로 갈 확률이 있는가?"** 를 계산하라.

- 우리 아이디어 B(Zone-Distance)를 `room_R` 거리로 끝내지 말고 **first-passage 확률**로:
  - favorable barrier = `min(TP1, 다음 반대 zone, +1R)` / adverse = `SL 또는 invalidation zone` / vertical = N bars
  - `p_hit = P(favorable 먼저 도달)`, baseline = drift/vol Brownian first-passage, 실판단 = 과거 event 라벨 calibration
  - → **expected_net_R** 산출. "가까운 지지라 숏 금지"(차단)가 아니라 **"이 숏은 기대 이동공간이 수수료/SL 대비 음수"**(정량 판정).
- **우리 진단(MFE<0.3R = 갈 공간 없음)을 가장 직접 측정.** 이미 인프라 절반 보유: `engine/execute/execution/triple_barrier.py`(barrier 라벨) + `reports/mfe_path.jsonl`(calibration 데이터).

### 8-3. 새 피처 3종 (우리 2-layer 에 없던 것 — 검증 후 채택)

| 피처 | 정의 | 우리 진단 직격 | 검증 |
|---|---|---|---|
| **Expansion Phase Clock** | `compression=ATR_pct_15m≤20%` 탈출 후 `expansion_age_bars`. Breakdown/Donchian 이 age>2~3 + retest 없음 = 추격 후보 | late-entry(끝자락) 직접 측정 | age별 MFE_R·net_R·0.5R reach |
| **Variance Ratio** (Lo/MacKinlay) | `VR(q)=Var(Σq r)/(q·Var r)`. VR>1=추세지속, VR<1=평균회귀 | 숏 Breakdown 이 support 근처 VR<1 이면 관망/풀백 | VR bucket × continuation rate |
| **Zone freshness/consumption** | touch_count, last_touch_reaction_R, role(fresh/active/consumed/flipped) | 소비된 지지선을 강한 zone 으로 오판 방지 | role별 hold rate |

### 8-4. 함정·제약 (GPT, 검증 인프라에 반영)

- **OI/LSR 백테 기간 제약** — Binance 공개 API: global LSR=최근 30일, OI history=최근 1개월. → **장기검증은 klines 피처만**, OI/LSR 은 live/shadow 짧은 코호트로 분리(메모리 [[feedback_backtest_vs_testnet]]와 합치).
- **CVD 한계** — kline `taker_buy_volume` 으로 closed-bar taker delta 구현 가능하나 진짜 orderbook/tick CVD 와 동일 취급 금지.
- **파라미터 폭발** — zone 폭·TF·kernel bandwidth·touch·barrier horizon 동시 튜닝 = 과최적화. → **PBO / Deflated Sharpe** 다중검정 방어 필수.
- **외부 근거** — NY Fed(Osler): FX intraday 에서 S/R 레벨이 trend-interruption 예측력 보유(단 시장/제공자별 상이). → S/R 방향은 맞으나 **count gate 아닌 density+first-barrier+OOS**.

### 8-5. GPT 우선순위 (우리 A/B/C/D 재배열)

1. **A+B 통합 observe** — `ConfluenceZoneMap` 을 만들되 enforce 안 함. 모든 후보 신호에 `nearest_zone_distance_R / room_R / zone_density / freshness / role / barrier_p_hit / expected_net_R` **기록만**. 손실 원인(MFE 공간 없음)을 가장 직접 측정.
2. **Zone-target 풀백(C)** — `pullback_queue.py`(현재 0.5R geometry target)를 **retest zone boundary** target 으로 shadow 추가.
3. **D 흡수** — FearGreed/LSR 전용 규칙 X. "지표 극단 + WHERE 없음"은 `expected_net_R≤0` 공통 차단으로.

### 8-6. 종합 — 설계 갱신점

§3 원칙 "겹침 카운트"는 **1차 근사로 강등**, 진짜 산출 = **density + first-passage expected_net_R**. 진입 판정의 단위가 "zone 강도"가 아니라 **"기대 net-R"** 로 바뀜 — 우리 진단(공간 부족)과 정확히 같은 단위. 최우선 착수 = **A+B 통합 observe(metadata 전수 기록)** → 어느 피처가 실제 변별력 있는지 데이터로 선별.

---

## 9. Layer2 심층 연구 — hold/break 판별 (2026-06-11, 왕복 전략 생사)

> 왕복 전략(zone 사이 롱↔숏)의 생사 = "저항/지지에서 뚫릴지 버틸지" 판별. `support_bounce_study.py`(지지선=롱) + 신규 `resistance_reject_study.py`(저항선=숏, 대칭 미러).
> 각 5000+ 이벤트(캐시 candle, lookahead 없음: 피처=과거, 라벨=미래봉). EV=고정 RR2(TP+1%/SL−0.5%/fee 0.08%) 시뮬.

### 9-1. ⭐ 결과: 양방향 왕복 둘 다 +EV (현재 봇 −0.15R 과 정반대)

| 방향 | 연구 | base P | net/trade | DOWNTREND | BEST cell |
|---|---|---|---|---|---|
| **지지선 롱** | support_bounce (n=5009) | bounce 61.6% | **+0.344%** | +0.315% (하락장도 +EV) | +0.566% (RSI≥45·완만·저vol) |
| **저항선 숏** | resistance_reject (n=5189) | reject 59.1% | **+0.307%** | +0.368% | +0.462% (RSI≤55·완만·저vol) |

### 9-2. ⭐⭐ "접근의 성격" 판별자가 양방향 대칭으로 작동 (핵심)

| 지지선(롱) 최악 cell | 저항선(숏) 최악 cell |
|---|---|
| RSI<30 & vol≥2x & 급락 → **74.6% 붕괴** | RSI≥70 & vol≥2x & 급등 → **82.0% 돌파** |
| (패닉 캐피출 = 롱 회피) | (패닉 FOMO = 숏 회피) |

**→ 주인님 "접근의 성격" 가설이 양방향에서 데이터 확정:** *급격한 접근(패닉/FOMO)은 양쪽 다 뚫린다. 완만한 접근은 양쪽 다 거부/반등.* 판별자 = `RSI + vol_ratio + approach_speed` 3축(이미 전부 코드 보유).

### 9-3. 결론 + 정직한 caveat

- **양방향 왕복 +EV 데이터 입증** → 주인님 왕복 비전의 발판 확인. 현재 봇 진입(−0.15R)을 zone 진입(+0.3%~)으로 바꾸면 turn 근거.
- ⚠️ **EV 시뮬은 고정 RR2** — 봇 실제 ATR-SL 과 다름. 봇 배선 시 재검증 필수.
- ⚠️ **고정 SL 이 꼬리 위험을 가림** — 특히 UPTREND 숏(+0.27%, 약함). 상승장 저항 돌파는 크게 터질 수 있음 → regime soft-prior 로 UPTREND 숏 기준 강화.
- ⚠️ GPT 경고(§8-4): 봇 배선 = OOS + PBO/Deflated Sharpe 다중검정 방어. Codex /codex-quant 게이트.
- **다음**: ① 두 연구를 Zone-as-Gate observe 로 봇 배선(would-block 기록) ② GPT 새 피처(Variance Ratio·Expansion Clock·CVD)로 변별력 추가 측정 ③ expected_net_R(first-passage) 프레임으로 고정 RR2 대체.

---

## 6. 관련 문서

- `pipeline/improvements/SCENARIO_VETTING_PROGRAM.md` — 게이트별 정교화 프로그램(Layer 2 게이트들의 vetting 트랙).
- `pipeline/improvements/PHASE_STATUS.md` §Roadmap v4 R3(진입 타이밍)·R4(레짐) — 본 설계와 겹치는 계획 트랙.
- `pipeline/improvements/ideas/IMP-375_dynamic_trading_scenario_catalog.md` — 동적 시나리오 카탈로그.
- 메모리: [[project_support_bounce_study]](접근성격 판별), [[project_anticipatory_entry]](선행진입), [[project_ladder_entry_imp284]](사다리), [[project_low_freq_root_cause]](FOMO 근본원인).

---

## 16. ⭐ 7-파트 전문가 감사 → 통합 마스터 플랜 (2026-06-11, 업데이트 SSOT)

> 주인님 지시: "그대로 수용 말고 참고해서 완벽한 매매방식 + 기존방식·계획 업데이트. 각 파트별 전문
> 에이전트로 자료조사·아이디어·구현계획·방향. 빵꾸 많아 제대로 다지고 가자."
> 7-파트 read-only 감사(워크플로 wzyu0a1a6, 8에이전트, file:line grounding) + synthesis. 독립 전문가
> 패널([[project_expert_panel_pivot]])과 정합. 본 §16 = 현 시점 설계·로드맵 SSOT.

### 16-1. 🔴 키스톤 발견 = regime이 방향을 HARD-BLOCK (100% 숏의 코드근본)

`engine/observe/analysis/confluence.py:300-303`: `REGIME_BULL→block_short=True`, `REGIME_BEAR→block_long=True`
(comment: feedback_high_return "장세 정책"). **이게 모든 zone/approach 게이트보다 *상류*에서 방향을
강제** → bear에서 롱 전면차단 = ~100% 숏 제조. **본 문서 설계철학("regime=soft prior, zone+approach가
방향결정")과 코드가 정반대.** 데이터 반증: support-long은 **하락장에서도 +0.315% +EV**(§9) → blanket
bear→block_long은 입증된 EV 누수. ⛔ AB-0029 교훈: 100%숏 대응으로 숏엔진 추가=오처방. **demote(soft
prior화)가 정답.**

### 16-2. 빵꾸 인벤토리 (severity순, file:line 검증)

**A. MUST-FIX (완벽-매매 차단):**
| # | 빵꾸 | Sev | 근거 |
|---|---|---|---|
| G1 | **regime HARD-BLOCK 방향**→100%숏 제조 | **CRIT** | confluence.py:301,303 |
| G2 | **primary-entry maker 경로 부재**(전부 taker MARKET, fee=sign 레버 무집행처) | **CRIT** | executor.py:638·1362, maker_entry.py:31 |
| G3 | **paper가 fill 종류 무관 단일 taker fee 부과**→+0.026R maker 엣지 측정 불가(−EV 측정한 venue서) | **CRIT** | paper_broker.py:200,327 |
| G4 | **expected_net_R/first-passage/room_R 런타임 산출 0**(#1 레버, offline script만). over_extension은 room항 없음 | **CRIT** | grep=0 engine/; executor.py:1078 |
| G5 | **ConfluenceZoneMap 부재**(4 레벨소스 siloed, 가격축 투영 0)=신규 L1 100% 미구현 | HIGH | key_levels:55·fib:77·vp:37·liqmap:44 |
| G6 | **구조청산 라이브 부재**(structural_stop=진입측 widen만; 보유중 "구조깨짐?" 재평가 0)=+0.43R 레버 offline만 | HIGH | structural_stop.py:9; executor.py:884 |
| G7 | **ATS가 −EV북에 unproven ENFORCE**(M2 반대로 60분컷 INTO extend) | HIGH | adaptive_time_stop.py:27 default enforce |
| G8 | **approach-character 양성셀 도먼트**(capitulation 음성슬라이스만 배선) | HIGH | grep approach_speed engine/=0 |
| G9 | **reversal 엔진 bear서 self-block**(Wyckoff block_long; LiqRecover bypass無)=reversal셀 깨어있는 엔진 0 | HIGH | wyckoff_spring:93; support_dip:77 |
| G10 | **fee_edge_gate가 taker 2×0.0004 하드와이어**(maker 진입 착지해도 잘못된 cost로 +EV maker 차단) | HIGH | fee_edge_gate.py:110 |
| G11 | **청산 style이 entry-type 미매칭**(MR/추세 동일 ATR-trail; M7=MR은 TP@저항) | HIGH | exit_profile.py:19; position_monitor:589 |

**B. SHOULD-FIX:** G12 maker_shadow 메타맹목(57행 engine=None·side=sell만, ⚠️stale아님 라이브) · G13 suppression.py 0소비자(−EV북서 배선=전엔진 정지 footgun) · G14 weapon board↔code 드리프트(board OFF vs code default True) · G15 dual/triple regime feed · G16 SR게이트 비대칭(숏-into-support enforce/롱-into-resistance observe=숏편중 가중) · G17 reversal_entry_gate observe · G18 ALL_BLOCK이 paper 로컬SL 가둠(생존갭) · G19 동적slippage/depth OFF · G20 correlation_guard 2025 static ρ.

**C. PARK/DEBT:** G21 key_levels 라운드넘버 sub-$1 취약 · G22 liqmap 날조(G5 family down-wt로 처리) · G23 engine_params dead(백테엣지 게이트) · G24 conviction dead+AUC0.49(배선금지) · G25 confluence 4모듈 네이밍충돌 · G26 ladder M5 FAIL park · G27 signal_cooldown defer · G28 p4 n≈8.

### 16-3. 완벽-매매 SPEC (통합)
4개가 독립적으로 합의할 때만 진입, 매 노드 *측정*(주장 아님):
①**WHERE**=멀티소스 confluence *band*(swing+VPVR+fib+MA 가격축 투영, source-*family* density로 가중,
날조 liqmap/라운드넘버 down-wt) ②**DIRECTION**=band의 approach character(RSI+vol+속도: orderly vs panic)
가 hold/break→롱/숏 결정; **regime=soft prior(점수 nudge), hard block 아님** ③**QUALITY**=`expected_net_R
=p_hit·R_fav−(1−p_hit)·R_adv−fee>0`, p_hit=다음 반대band까지 first-passage, **곱셈**(position×approach×
room 1-2R; M1: room 단독 FAIL) ④**EXECUTION**=maker/post_only LIMIT(fee leg 2bps; fee=sign). 관리=
**구조청산**(구조 intact면 보유·invalidation시 청산, +0.43R 최대레버; 60분컷 폐기) + **style을 entry-type
매칭**(MR=TP@저항·추세=trail). **학습은 −EV 동안 FROZEN**(weapon/suppression/conviction no-op; attribution
=read-only 진단). 사이징=Half-Kelly(유일 검증채널).

### 16-4. 업데이트 로드맵 (observe-first·한번에 하나·codex-gated) — PHASE_STATUS R-트랙 재우선순위

- **STOP**: ①−EV북에 observe→enforce 승격(R2 enforce 프로그램 defer, 백테 엣지입증 전) ②weapon/
  suppression/conviction/engine_params 배선(학습 freeze) ③ladder(M5 FAIL park) ④**신규 observe 게이트
  one-in-one-out**(새 게이트는 기존 게이트 enforce도달/제거 시에만).
- **FIX(빵꾸)**: **F1**[now·codex_safety] ATS `=observe` pin(unproven enforce 복귀, G7) **F2**[now] weapon
  board↔code 단일화(default False로) + `orphan_module` lint(suppression/signal_cooldown/conviction 자동
  플래그, G13/24/27) **F3**[next·codex_safety] ALL_BLOCK 로컬SL carve-out(보호SL reduce_only는 발화·신규진입만
  차단, G18).
- **BUILD(신규, 전부 observe-first metadata)**: **B1**[now·키스톤] regime hard-block 계측
  `CRYPTO_REGIME_DIRECTION_SOFT=observe`(confluence.py:300-303, 행동불변+`regime_direction_would_block`
  저널=100%숏 근본 측정) **B2**[now] `confluence_zone_map.py`(기존 레벨리포트 가격축 클러스터→band+
  source_families+density, 하드코딩 가중 0) **B3**[now·#1레버] `entry_quality_observer.py`(m1 room_R 포팅+
  first-passage p_hit→다음 반대band+expected_net_R 곱셈, 전 후보신호 저널+context) **B4**[next] `structural_
  exit_observer.py`(m2 barrier 미러, "held-to-structure vs timed-out" net-R 측정) **B5**[next] `approach_
  character.py`(support_bounce 공식 포팅)+reversal bear-bypass shadow **B6**[later·백테엣지 후] maker fee
  회계분리→primary post_only LIMIT→maker-aware fee_edge.
- **ANALYZERS**: A1 analyze_entry_quality(room×approach×expnetR×net-R) · A2 reversal/sr gate join · A3
  attribution(EXACT) 오프라인 loss_mode×engine×regime stratify(routing 근거).
- **의존순(critical path)**: F1,F2 ∥ → **B1(키스톤)** ; **B2→B3**(expnetR은 "다음 반대band" 필요) ;
  B2→B4 ; B3,B4+A1,A2→cohort→**백테 엣지입증**→B6(maker)→enforce 사다리(한번에 하나).

### 16-5. ⭐ 정직한 평결
**"완벽한 매매방식 구현"은 지금 틀린 프레임. 정직한 다음 = MEASUREMENT INSTRUMENT 구축 + 학습 freeze +
2개 enforce/contract 실수 수정 + 엣지는 live/shadow 아닌 BACKTEST가 소유.** 근거: ①엣지 +0.026R은 이
빈도서 통계적 입증불가(~11,600건 필요; §15-4) — 지금 만드는 건 측정장치지 돈벌이 아님. 팀은 *잘못된
corpus* 축적중(over_extension은 ext_score 기록, room_R 아님)=11k행이 중심가설 답 못함→B3가 교정. ②**단일
최대레버=B1**(regime hard-block 계측+demote): 나머지는 한쪽북 광택. support-long은 하락장도 +EV인데
blanket bear→block_long=입증된 EV누수. ③과적합 함정: §9 +0.3%는 fixed-RR2 낙관(꼬리 가림); p_hit는
모델가정(미보정시 게이트금지); **source-family 가중 하드코딩 절대금지(0-A)**=density raw emit·cohort가 결정;
maker +0.026R은 얇은수 sign-flip(shadow fill 낙관, strict_fill=false). ④L1+L3+exit 동시구축=디버그불가
결합계 위험→**observe-first·one-flag-rollback·한번에 하나-enforce 불가침.** ⑤**안전게이트는 진짜 S급(건들지
마)**: fee_edge·kill_switch·dup_guard·no-retreat SL·atomic TP1. 주인님 "빵꾸 많다" 불안은 *학습루프·엣지층엔
정확, 안전엔 틀림*. 학습루프 solidify法 = **배선 안 하는 것**(suppression=전매매정지, conviction=노이즈 확대).

**다음 첫 2스텝**: ①**F1+B1 동시**(ATS observe pin + regime hard-block 계측) — 가장 싸고 정보량 큰 2수,
행동불변, /codex-review(키스톤 방향경로). ②**B2→B3**(zone map→entry_quality_observer) = 시스템이 진입시점에
"움직일 room 있나"를 *드디어 보게* 하는 계측(−EV 근본 MFE 0.31R=room 없음 직접 측정).

### 16-6. 구현 진척 (2026-06-11, B1→B3 라이브)
- **F1(ATS observe pin) = REJECT**: ATS 는 runner 시간연장(M2 정합=winner 보호)이라 revert 가 오히려
  악화. 감사 권고 ground-truth 반증(audit≠gospel). ATS enforce 유지.
- ✅**B1 키스톤(커밋 c8254cf, observe)**: confluence.py:300-305 regime hard-block 계측. Codex S0/S1=0.
  **라이브 첫 스캔: 롱차단 41 / 숏차단 0(전부 bear|long)** = 100%숏 코드근본 데이터 확정.
  analyzer=analyze_regime_direction_block.py.
- ✅**B2 ConfluenceZoneMap(커밋 7a319d8, observe)**: 다중소스(key_levels·fib·vpvr) 가격축 투영→ATR-tol
  band. density=family 다양성(0-A, 가중치 하드코딩 0). 실데이터 검증 BTC 81019 band=round+swing+vpvr
  density3. entry_decisions context 에 zone_support/resist_dist_atr·density·families 기록.
- ✅**B3 expected_net_R(커밋 4a79f00·aec6de3, observe·#1레버)**: room_fav_r(다음 반대 zone 거리)·fee_r·
  driftless null. Codex /codex-quant S0/S1=0(driftless≡−fee 검증·lookahead無·byte-identical). S2/S3
  교정(room-gate suff 필수·fill-guard SSOT). 라이브 BNB long room_fav_r=1.76(sweet spot)·density3·fee_r=0.17.
  analyzer=analyze_entry_quality.py(net-R by room_sufficient → 'room 없는 진입=−EV' 게이트).
- ✅**B5 approach character(observe·§16 ②DIRECTION, 2026-06-11)**: `engine/observe/analysis/approach_character.py`
  — 진입 시점 *접근의 성격*(RSI14·vol배수·6봉 속도)을 orderly/panic → hold/break → **thesis_aligned**(예측
  방향이 진입 side 와 일치?)로 분류. support_bounce/resistance_reject **양측 실증공식 정확 포팅**(경계 포함성
  까지: support panic<30·orderly≥45 / resistance panic≥70·orderly≤55 / sharp|speed|≥3%·vol panic≥2.0/
  orderly<1.3). 순수 read-only·B2 와 독립(접근성격=price-action). engine_profile `_build_decision_context`
  배선(`appr_*` 키, env `CRYPTO_APPROACH_CHAR_OBSERVE_ENABLED` default ON, byte-identical rollback).
  진입 instrument **3층 완성**(WHERE B2 + QUALITY B3 + **DIRECTION B5**). **Codex /codex-quant xhigh
  3패스 → S0/S1/S2=0**(lookahead clean·byte-identical observe·formula fidelity·cohort SSOT 전부 accepted;
  2 S2[resistance panic 경계>→≥, gate vacuous-pass]+1 S3 발견·전부 해소). 회귀 4559(B5 테스트 17).
  analyzer=`scripts/analyze_approach_character.py`(net-R by thesis_aligned/character + **§16 곱셈 cell
  aligned×room+** → `multiplicative_gate_ready` 가 enforce 후보의 진짜 조건; `direction_gate_ready`=단독
  필요조건). 라이브 데이터는 봇이 B5 코드 픽업 후 누적(현재 0행, netr_avail=83).
- ✅**B4 structural-exit(홀딩시간 cohort·§16 관리층, 2026-06-11)**: `scripts/analyze_structural_exit.py`
  — m2_exit_timing barrier 미러를 **라이브 종료 트레이드**에 적용. 봇 SCALP **60분 TIME_STOP 지배**
  (trade_log exit_reason: TIME_STOP 101·HARD_SL 67·TRAILING 45) → "구조(=B3 eqr_room_fav_r 다음 반대
  zone)에 *도달 전* 시간컷으로 잘렸나" 측정. **pure-offline**(position_monitor 무변경 — 틱당 캔들 없어
  zone 산출 불가 + 구조목표는 진입시 B3 가 이미 포착; codex_required 런타임 위험 0). 조인=reconstructor
  (net-R SSOT)·entry_decisions(B3 room)·mfe_path(peak_r)·trade_log(exit_reason). 분류=reached_structure/
  invalidated/**premature_cut**(timeout & peak<room & 미붕괴=winner 조기절단)/other. **Codex /codex-quant
  xhigh 2패스 → S0/S1/S2=0**(2 S1[exit_reason join: decision_id=open行·exit_reason=close行 → opener_id/
  final_close_id bridge / peak None→premature 오분류]+S2[BREAKEVEN_SL_HIT overmatch]+S3 발견·전부 해소).
  실데이터 join 84/84·premature_cut 1건(room 1.74R 남기고 TIME_STOP 컷=§16 신호). 회귀 4571(B4 테스트 12).
  ⚠️ **정직 한계**: hold *내* 실현만 측정(청산 후 지속=held-to-structure 가 정말 더 벌었을지는 라이브 미추적)
  → backtest(m2)/shadow 가 입증. 게이트=premature net-R<reached(빈도/room/giveback 보고), enforce 아님.
- ✅**B5 후반 reversal bear-bypass shadow(observe·G9, 2026-06-12)**: reversal *롱* 엔진이 bear regime
  block_long 으로 self-block 되어 라이브 0건인 걸 계측("reversal 셀 깨어있는 엔진 0", §16-5 EV누수 의심).
  SupportDipLong 은 이미 directional bypass 실발화(검증 +EV)지만 **Wyckoff Spring·LiqRecover 는 하드
  self-block** → 둘에 shadow 경로 배선: *방향성* bear block(has_safety_block False)만 면제해 패턴검출
  계속 → would-fire 시 **shadow 기록 후 return None(실발화 X = real path byte-identical)**. 비방향 *안전*
  하드블록(volatility/event/stand_down/**tier1 event**)은 절대 면제 안 함. 신규 `engine/decide/signal/
  direction_block.py`(has_safety_block SSOT — support_dip 리팩터 통합, confluence `hard_block` 노출로
  tier1 event 커버) + `engine/learn/review/reversal_bypass_shadow.py`(기존 `shadow_runner.log_blocked_opportunity`
  재사용 → forward net-R 은 라이브 `refresh_open_shadow_signals` 자동청산, 별도 배관 0). env
  `CRYPTO_REVERSAL_BEAR_BYPASS_SHADOW` default ON·byte-identical rollback. **Codex /codex-review xhigh
  2패스 S0/S1=0**(real-path byte-identical·실발화 누수 0·liq>0/<0 상호배타 fall-through 안전·안전블록
  불가침 확인; S2[has_safety_block tier1 gap→hard_block 노출]+S3[preset_name] 해소). 회귀 4591(테스트
  +20: direction_block 9·shadow 4·wyckoff 4·liq 3). **진입 instrument 진짜 완결**(WHERE+QUALITY+
  DIRECTION + reversal 셀 계측). enforce(실발화 bypass)는 shadow net-R cohort + /codex-quant 후에만.
- ✅**청산 깊이 observe(§16-3 관리층 'MR=TP@저항', 2026-06-12)**: `engine/observe/analysis/exit_depth.py`
  — 신호엔진 TP1/TP2 는 **고정 RR geometry**(Wyckoff +1.5R/+3R 등, 구조 무지) → MR 진입 TP 가 다음 구조
  너머면 도달난망→시간컷(B4 premature_cut 진입측 원인). tp_vs_structure=beyond(tp1_r>room·1.2)/at(±tol)/
  short_of 분류(room=B3 eqr_room_fav_r 동일소스). engine_profile 배선(`tp1_r`·`tp_room_ratio`·
  `tp_vs_structure`, take_profit_1 인자 추가, env `CRYPTO_EXIT_DEPTH_OBSERVE_ENABLED` default ON byte-
  identical). analyzer=`scripts/analyze_exit_depth.py`(net-R by tp_vs_structure × **MR/추세**
  (is_tp_extend_denied SSOT) → "MR×beyond < MR×at = MR 은 TP@구조" 게이트, 양 cohort n≥30). **Codex
  /codex-quant xhigh 2패스 S0/S1/S2=0**(room_fav_r=B3 동일소스·divergence無·lookahead無·byte-identical·
  vacuous-comparator 차단). 회귀 4604(테스트 +13). ⚠️ enforce(MR TP→구조 당김)는 cohort + /codex-quant +
  **backtest**(B4 post-exit drift=조기익절 승자컷 위험) 후에만. **라이브 첫 cohort: 진입 TP 전부
  beyond_structure**(tp1_r 1~2R 이 구조 너머) = 고정 RR TP 가 구조 무시 = §16-3 의심 직접 확인.
- ✅**동적 TP 보정 analyzer(모멘텀축, 2026-06-12)**: `scripts/analyze_dynamic_tp.py` — dynamic_tp 공백①
  (TP 고정 RR=모멘텀 무시). 진입 rvol 버킷(dry<1.0/normal/surge≥2.0)별 **도달가능 TP 깊이**(peak_r=mfe_path
  MFE) 분위수 측정. **0-A: TP 깊이 인자 하드코딩 0 — 분포가 보정 SSOT.** join=entry_decisions(rvol)+
  mfe_path(peak)+reconstructor(net_r). Codex /codex-quant xhigh 2패스 S0/S1/S2=0(lookahead無·인자 무하드코딩
  ·survivorship[SL-out 제외] 투명화·edge 핀). 회귀 4613(테스트 +10). **라이브 실데이터 71건: dry p50=0.29R
  (net −0.06)·normal 0.47R(net +0.07)·surge 0.31R(net −0.08)** = 도달깊이·net-R 모두 normal-rvol 최고,
  양극단(dry/surge) 열위(surge=chasing) = 모멘텀이 깊이·품질 좌우 확인(surge n=7 누적 대기). enforce(모멘텀별
  TP 깊이)=분포 보정 + backtest + codex 후. ⚠️ peak_r=도달 상한(post-exit drift 편향)·생존조건부.
- ✅**청산 precedence SSOT observe(adaptive_exit Slice 5, 2026-06-12)**: `engine/execute/execution/position_state.py`
  `classify_runner_state→RUNNER/EXHAUSTION/NEUTRAL`. 근본: adaptive_time_stop(RUNNER→연장)·tp_downward
  (EXHAUSTION→TP하향)·pre_tp_giveback(SL ratchet)이 같은 입력(trend·fav·giveback)으로 *각자* 판정 →
  임계 env 분리(ATS_GIVEBACK_R vs TP_DOWN_GIVEBACK_R) drift 시 **한 cycle RUNNER∧EXHAUSTION 모순**(연장
  하며 익절컷). SSOT 상태정의 = ats RUNNER 와 *정확히 동일*(fav≥proof0.5∧trend∧giveback≤cap0.5, peak
  미상→non-runner). observe: position_monitor 가 매 틱 runner_state 를 mfe_path 에 기록(기존 ats_runner
  와 나란히=drift 측정, 행동 무변경). **Codex /codex-review xhigh 2패스 S0/S1/S2=0**(observe 무변경·
  lookahead無·SSOT≡ats 상태정의·additive schema). 회귀 4623(테스트 +10). ⚠️ runner_state=순수 *상태*,
  ats_runner 는 *행동자격*(cap≤native) 추가 게이트=알려진 차(노이즈 X). enforce(3로직이 *상태*만 SSOT 로
  통일, *행동* 경계 lock_min/trigger 는 유지) = drift cohort + codex 후. precedence: RUNNER→익절컷 보류·
  연장허용 / EXHAUSTION→연장금지·익절확보 / 한 cycle TP 상↔하향 동시 금지.
- **다음**: cohort 누적(봇 B3/B5 픽업 후 종료 트레이드 + reversal shadow + tp_vs_structure) → empirical
  p_hit → **DEMOTE**(regime soft-prior, 100%숏 직접 처방, cohort+Codex+enforce) → backtest 로 구조청산/
  style-매칭 청산(MR=TP@저항) 입증 → enforce 사다리(주인님 시퀀스).
