# ② 차트패턴/방향 (Signal/Scenario) A→A' 재설계 — 이론 종합 SSOT

> 작성 2026-06-20. **5컴포넌트 중 ②차트패턴/방향(decide/signal·scenario·thesis·grade)을 A→A'으로 업그레이드.**
> 대표님 지시(2026-06-20): ①시장분석 완료 후 ② 착수("모든 엔진 살 다 붙히고 나서 데이터"). 데이터 수집은
> 전 엔진 완성 후(도리#2). 뼈대별 설계문서 먼저([[feedback_per_component_design_doc]]).
> 전제: ①시장분석 A' 완료([[MARKET_ANALYSIS_OBSERVE_REDESIGN]] — effective_breadth/IC 결합 툴킷 보유), 봇 OFF.
>
> **권위**: 본 문서 = ② 컴포넌트 업그레이드 설계 SSOT. 상위=[[UPGRADE_MASTER_PLAN]]·PHASE_STATUS. 재사용 설계=
> [[DIRECTION_LOGIC_REDESIGN]](locked)·[[STEP4_NAMED_SCENARIOS_DESIGN]]·ANTICIPATORY_ENTRY·SIGNAL_ENGINE_REDESIGN.
> 연구 근거 = 2-패널(내부 signal-layer 지도 + 외부 TA/quant 이론) 2026-06-20, 인용 §8.

---

## 0. 한 줄 요약

> **②의 결함은 ①과 동형이다: "어떤 신호냐"가 아니라 "신호를 어떻게 합치고 등급매기나".**
> ~50 시그널 엔진은 각자 발화하지만 점수가 **수동 보너스**(`trend_pullback +3`)·**가산 MTF boost**(+5/+12/+20/+30)로
> 합쳐져, 상관 엔진을 이중카운트하고(ρ̄0.5에 34엔진=N_eff~1.9) 등급이 무변별(conviction AUC 0.49).
> A'은 **①의 effective_breadth/IC 결합을 엔진 합의에 적용**(가산 boost 제거→IC-weight·√N_eff) + **패턴은
> 기하 아닌 *확인조건*으로 채점**(folklore 차단) + **시나리오 분류기**(geometry+volume+approach→thesis_type 라우팅) +
> **order-flow 진입게이트**(absorption→anticipatory / exhaustion→suppress = 1m −EV 치료).
> **핵심 이론(Lo-Mamaysky-Wang): 차트패턴은 정보를 운반하나 정보≠수익 — edge는 확인조건에 있다.**

---

## 1. A의 결함 (실코드 file:line, 내부 패널)

| # | 결함 | 실코드 | 진단 |
|---|---|---|---|
| S1 | **수동 점수 보너스** — 엔진별 hand-assigned score(+3 등)·MTF 가산 boost +5/+12/+20/+30 | `multi_tf_confluence.py:49-61`·`trend_pullback.py:298`·`bot_app/scan.py:853` | ①의 D1(수동 가산상수)과 동형 — 상관 엔진 이중카운트, IC 무가중 |
| S2 | **cross-engine 합의 observe만** — 직교그룹 합의(slice A √N_eff) 측정만, 점수 미반영 | `bot_app/scan.py:626-647`(cross_engine_confluence observe) | 합의가 등급으로 안 들어감 → selectivity 미작동 |
| S3 | **패턴 = 기하 trigger** — 11 chart_patterns가 확인조건 없이 fail_soft 발화 | `crypto_engine_taxonomy.py:173-185` | folklore(대칭삼각/페넌트/표준플래그) 차단 안 됨; 기하≠수익(Lo 2000) |
| S4 | **시나리오 = MR 기하 강제** — momentum 엔진도 born_pct 풀백/tight-SL로 환원 | `zone_scenario.py:76-148`·[[project_step4_named_scenarios]] | breakout/sweep 의 close-기반 state 미추적(7-state 미빌드) |
| S5 | **anticipatory/exhaustion 미분리** — 1m momentum=움직임 끝물 추격(−EV) | over_extension_gate observe·dormant(thesis D7) | absorption(시작) vs exhaustion(끝) order-flow 판별 부재 |
| S6 | **EngineRegistry 미통합** — core 18 하드코딩 + plugin 32 taxonomy 이중경로 | `bot_app/scan.py:184-211`·`crypto_engine_taxonomy.py:154` | 등록 drift·신규엔진 마찰. `@register_engine` self-declared 미완(`engine_registry.py:13`) |

**이미 완료(재-gap 금지)**: 방향=setup SSOT(3 hard-veto site 전부 전환, [[DIRECTION_LOGIC_REDESIGN]] locked)·thesis_builder fire-veto 배선·grade/style 직교·engine lifecycle·STEP4 S1/S2/S3 기하·scenario fire 파이프라인.

---

## 2. A' 아키텍처 — 신호 결합·등급 (①툴킷 재사용)

```
시그널 엔진 ~50 (각자 evaluate→TradeSignal, 방향=setup)
  → 패턴/신호 품질 채점 (6 de-correlated 그룹, §3 — 기하 아닌 확인조건)
  → order-flow 진입 state 게이트 (§5 — absorption→anticip / exhaustion→suppress / ambiguous→confirm)
  → 시나리오 분류기 (§4 — geometry+volume+approach → thesis_type 라우팅)
  → 다엔진 합의 결합 (§6 — IC-weight·√N_eff, ①effective_breadth 재사용, 가산 boost 교체)
  → 등급 (§7 — percentile + 단조 net-R + AUC>0.55 → fractional Kelly size)
🔒 방향=setup 불변(regime/MTF=soft prior, veto 금지 — [[DIRECTION_LOGIC_REDESIGN]])
```

척추 = **IR = IC·√N_eff**(Grinold) — ①과 동일. 34 상관엔진(ρ̄0.5)=N_eff~1.9(√1.9≈1.4 boost, √34≈5.8 아님). 다양성(직교 엔진)이 단일 강신호 이김(Condorcet).

---

## 3. 패턴/신호 품질 채점 (기하 아닌 확인조건)

> **이론(외부 패널): 기하 인식 ≠ 수익(Lo-Mamaysky-Wang 2000 peer-reviewed, CNN 97%인식→무수익 다수 확인). edge=확인조건.**

### 3.1 패턴 신뢰도 등급 (folklore 차단)
| Tier | 패턴 | 조치 |
|---|---|---|
| **A 구현** | Cup-handle·Inv-H&S·H&S(confirmed)·Double-bottom/top(neckline)·Ascending-triangle(up) | 빌드, 단 확인조건 게이트 |
| **B strict** | Descending-triangle(down)·Rectangle(confirmed)·High-tight-flag | confluence 게이트시만 |
| **C FOLKLORE 차단** | 대칭삼각·페넌트·표준 bull-flag(44% fail)·rising/falling wedge standalone | **방향 trigger 금지** — 변동성압축 *context*만 |

### 3.2 신호 품질 점수 (6 de-correlated 그룹 — ①effective_breadth 통과, 가산합 금지)
```
QualityScore: 각 component [0,1] × weight (확인조건 강도순, 직교화 후 결합)
  HTF 추세정렬   25   (최대 필터 — 손실 ~1/3 제거)
  Location(S/R)  20   (multi-touch HTF zone vs mid-range)
  Volume/CVD     20   (RVOL≥1.5 + spot/perp CVD 정렬; RVOL>5=climax cap 0.5)
  Momentum       15   (RSI·MACD 합의, divergence 없음)
  패턴 기하      10   (Tier-A confirmed만; 단독 약함)
  Volatility/ctx 10   (ATR band·session·news blackout)
HARD VETO(→reject): HTF 역행(continuation)·CVD divergence 역행·mid-range 무 invalidation·RVOL<1.0·news blackout
```
⚠️ 6 component는 상관그룹(HTF↔momentum·volume↔CVD) → **raw 가중합 금지, ①effective_breadth 통과**(conviction AUC0.49 실패가 정확히 raw 합).

## 4. 시나리오 분류기 (geometry+volume+approach → thesis_type)

> 통일이론: Wyckoff effort-vs-result = AMT acceptance-vs-failed-auction = order-flow in-control-vs-absorbed.
> level은 ACCEPTED(돌파지속) or REJECTED/ABSORBED(반전). tell = 공격성이 follow-through 내나 흡수되나.

| 시나리오 | 캔들 기하 | volume/flow | approach | thesis_type |
|---|---|---|---|---|
| BOUNCE | 반전바, 종가 far-third | 흡수(CVD↑ 가격유지) | orderly(grind, Wyckoff LPS) | SUPPORT_BOUNCE |
| REJECTION | long wick, 종가 inside(pin) | 저vol poke(failed auction) | 빠른 poke→snap | RANGE_REVERSAL |
| BREAKOUT-RETEST | 강돌파 body→얕은 retest hold | 확장vol+CVD정렬, retest 저vol=acceptance | impulse→retest orderly | BREAKOUT |
| SWEEP-RECLAIM | wick 1~2% 관통→**종가 reclaim** | climax vol sweep+저vol reclaim(spring) | steep/panic→snap | LIQUIDITY_SWEEP |
| BREAKDOWN | body 종가 beyond, follow-through, **no reclaim** | vol확장+CVD정렬 지속 | acceptance beyond | (신규 BREAKDOWN type) |

**Spring vs Breakdown 판별자(load-bearing)**: 둘 다 support 하향이탈 시작 — fork=reclaim. Spring 3조건: ①구조레벨 1~2% 관통 ②prior 15-20봉 대비 abnormal vol ③다음봉 종가 reclaim(body>wick). 하나라도 결여→win-rate ~50%. Breakdown=종가 beyond+follow-through+no reclaim("여기서 hold 기대=실패모드"). [[project_step4_named_scenarios]] 의 born_pct MR 강제 해소.

## 5. Order-flow 진입 게이트 (1m −EV 치료)

```
level 에서 order-flow state 분류:
1. ABSORPTION/accumulation → 움직임 시작 → ANTICIPATORY 유효(limit at level, tight stop)
   (CVD↑ 가격 flat/dip at support; CVD 정렬+fresh break+강vol; footprint imbalance ≥3:1)
2. EXHAUSTION/climax/over-ext → 움직임 끝 → **추격금지(fade VWAP/POC or skip)** ← 1m momentum 실패 치료
   (CVD divergence: 가격 신고가, delta 낮음/반전; 저vol; z≥|2| from VWAP; >1.5-2 ATR from mean)
3. AMBIGUOUS/clean break → CONFIRMATION 요구(종가 break + retest hold)
```
임계(practitioner prior): over-ext z≥|2|(20봉)·outer 1.5-2.2 ATR·footprint 3:1·climax vol(15-20봉)·sweep 1~2%·funding crowding. ⚠️CVD divergence 단독 reversal trigger 금지 — 항상 price structure 확인.

## 6. 다엔진 합의 결합 (①effective_breadth 재사용, 가산 boost 교체)

```
realized_edge ≈ TC · IC̄_shrunk · √N_eff   (Clarke-deSilva-Thorley)
  N_eff = N/(1+(N−1)ρ̄)   (engine_corr_map ρ̂, 또는 cross_engine_confluence _group_of 직교그룹)
  IC̄    = shrunk_ic (측정 전 IC₀=0.03, ①과 동일)
  w_i   = ic_weight(IC_i) (또는 등가중 robust 폴백)
  TC    = forecast↔order corr (gate/cap/RR이 낮춤 ~0.33)
```
구현: ①의 `effective_breadth`(br_eff/n_eff_from_corr/conviction)·`cross_engine_confluence`(√N_eff, slice A) 그대로 재사용. 가산 MTF boost(+5/+12/+20/+30) → IC-weight·√N_eff 결합으로 교체. **이게 ② 최우선 슬라이스**(①툴킷 직접 적용).

## 7. 등급 → 사이징 (percentile + 단조 net-R + AUC)

```
combined_score → quantile bucket(Q1..Q5) → grade A+/A/B/C (절대cutoff 아닌 percentile, 레짐 self-normalize)
유효성(둘 다): 단조성 Spearman(grade,net-R)>0 · 변별 AUC>0.55(현 conviction 0.49=무변별)
grade→size: f_grade=μ̂/σ̂² (각 grade OWN OOS edge) × c(0.25-0.5 fractional Kelly) + cap. A+ = 최상 percentile=
  직교엔진 高 N_eff 합의 + 최고 net-R bucket(OOS 단조·AUC 확인). **높은 등급=측정 edge 큰 것이지 fiat 아님.**
```
검증 게이트: forward/shadow cohort 에서 A>B>C OOD 유지(reliability diagram+bucket net-R+Spearman+AUC). 봇 ON 후.

---

## 8. 빌드 순서 (위험도·의존도순)

- **C-1**(최우선, ①툴킷 직접적용): 다엔진 합의 결합 = 가산 MTF boost → IC-weight·√N_eff(`effective_breadth`·
  `cross_engine_confluence` 재사용). observe 신규 score 우선(라이브 analysis_score 불변, AUC>0.55 전 enforce 금지).
  **codex_required**(gate_policy — analysis_score→grade→leverage).
- **C-2**: 신호 품질 점수(6 de-correlated 그룹, §3.2) — 패턴/신호 quality observe. codex_optional.
- **C-3**: 시나리오 분류기(§4 — geometry+volume+approach→thesis_type, BREAKDOWN type 추가). zone_scenario 라우팅. codex_required(scenario/lookahead).
- **C-4**: order-flow 진입 state 게이트(§5 — exhaustion suppress = 1m −EV). over_extension_gate 승격. codex_required(진입게이트).
- **C-5**: 패턴 folklore 차단(§3.1 — Tier-C 방향 trigger 제거) + thesis_type med-conflict 해소(CVDDiv/Day5m/MaxPainPin).
- **C-6**: EngineRegistry `@register_engine` 통합(core+plugin 단일 SSOT). codex_optional(구조).
- **C-7**: 등급 percentile + AUC 검증(§7) — forward 데이터 후(봇 ON).

수치 전부 문헌 prior(0-A, IC-reweightable). observe-first(라이브 analysis_score/grade/leverage 불변, AUC>0.55 전 enforce 금지). 방향=setup 불변(veto 금지). codex_required 영역 완료 전 Codex/deep-review S0/S1=0.

---

## 9. 인용 (연구 패널 2026-06-20)
**외부 TA/quant:** Lo-Mamaysky-Wang(2000) 패턴 정보≠수익 · Sullivan-Timmermann-White(1999) data-snooping 붕괴 ·
Grinold/Clarke-deSilva-Thorley IR=TC·IC·√BR · Thorp/Kelly fractional · Bulkowski 패턴 실패율·RVOL 1.5-2.0 · Wyckoff
spring/effort-result · AMT acceptance.
**내부 종합:** [[DIRECTION_LOGIC_REDESIGN]](방향=setup locked) · [[STEP4_NAMED_SCENARIOS_DESIGN]] · ANTICIPATORY_ENTRY ·
SIGNAL_ENGINE_REDESIGN(weapon-set) · IMP-075(per-cell threshold) · [[MARKET_ANALYSIS_OBSERVE_REDESIGN]](①툴킷 template).
