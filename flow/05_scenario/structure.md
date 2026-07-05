---
type: design
status: active
updated: 2026-07-04
component: scenario
tags: [crypto, scenario, zone, queue, thesis, signal-engines, restructure]
---

# 05_scenario — 구조도

> 언제·어디서 들어가는가 — 전략(04)의 재료를 받아 **계획형 진입 시나리오**를 조립하는 층. zone 좌표 + 큐 + 생애주기 상태기계. 10-컴포넌트 재편(마스터맵 = `pipeline/board/FLOW_RESTRUCTURE_MAP.md`)의 05번. 이 파일 = 최종 형태 권위(plan=계획, research=근거).

## 1. 역할 (답하는 유일 질문)
"이 전략·레벨·심볼상태에서 *언제(생애주기 상태)·어디(zone 좌표)* 진입 시나리오를 세우는가?" — **시나리오 조립·큐잉·fire 재검증만.** 방향(setup 소유)·좌표 계산(03)·최종 발주/사이징(07)·리스크 게이트(08)는 하지 않는다. 계획형 진입(즉발 반응은 06_reactive)의 사전 시나리오를 짠다.

## 2. 입출력 계약
- 입력: 전략 번들(04, strategy_id·engines·entry_condition) + 레벨 좌표(03, SR zone/fib/stop_floor/tp) + 심볼 상태(02) + 신호 엔진 후보(side·engine_name).
- 출력: `ZoneScenario`(enter1/enter2/structural_sl/tp + scenario_type + born_pct 불변식 + state) → 큐 → fire 시 `TradeSignal`(engine_name="ZoneScenario" 격리) → 07_entry.
- 생산자→소비자: `zone_scenario.build_zone_scenario(snapshot, side, engine)` → `pipeline.maybe_enqueue_scenario` → `scenario_queue`(WATCH→APPROACH→ENTER_1→ENTER_2→MANAGE/ABORT) → `pipeline._fire`(thesis 재검증) → `scenario_fire.build_scenario_signal` → executor(07).

## 3. 결정 기준
- **born_pct 불변식(S0 최고위험)**: enter1<mark(long)/enter1>mark(short) + structural_sl<enter1<tp — 풀백 강제(끝물 FOMO 재진입 −18.5R 근본 차단). 되돌림 강제는 **스윙에만**.
- 시나리오 라우팅: `_route_scenario_type(engine, side)` → ST_* 4종(breakout_retest_long·support_breakdown_short·sweep_reclaim_long/short) + 미등록·AlBrooks/MaxPain carve-out → MR 폴백. 6-named-scenario 전부 구현, 7-상태머신 불요 확정(엔진 firing이 이벤트 검출 수행).
- fire 재검증(thesis=fire 게이트로 축소): D1 좌표·D2 RR·D6 panic만 active veto(전부 방향무관 — 방향 hard-veto ZERO, 도리#1). fresh-recompute(lookahead 없음).
- 전략×국면이 시나리오 생성 유도(04 상류화 목표).

## 4. 하위 모듈 (최종 형태)
- 시나리오 코어 — pipeline(enqueue·fire 배선) · scenario_queue(lock/dedup/cooldown/orphan/TTL 상태기계) · scenario_fire(rec→TradeSignal adapter) · policy · types(ST_* 어휘 SSOT)
- zone 조립 — zone_scenario(build_zone_scenario geometry) · trend_reversal(반전 keystone)
- fire 재검증 — thesis_builder(D1~D7 veto/RR, fire-time fresh) · thesis_type(engine→ThesisType 라우팅)
- **계획형 신호엔진 무기군(`engines/` 서브그룹, ~34종 — 7 성격군)** — 시나리오의 재료. 각 setup 기반 방향 발화(지지→롱/저항→숏).

## 5. 현재 구현 파일 매핑 (조사 근거 = 마스터맵 §2 05, engine 59파일 = 코어 + 신호엔진 무기군)
### 시나리오 코어 (decide/scenario 6파일)
| 파일 | 역할 | 태그 |
|---|---|---|
| `engine/decide/scenario/pipeline.py` | maybe_enqueue_scenario · fire prechecks(build_thesis 배선 :187) · `_fire`(fresh recompute·전략 재판정) | [걸침 04_strategy] fire 재판정 |
| `engine/decide/scenario/scenario_queue.py` | 큐 백본(lock/dedup/cooldown/orphan 불변식/TTL) + `_next_state`(MR + named 폴백) | |
| `engine/decide/scenario/scenario_fire.py` | rec→TradeSignal adapter(SL/TP 좌표무결성, engine_name="ZoneScenario" 학습격리) | |
| `engine/decide/scenario/policy.py` · `types.py` | 큐 정책 + ST_* scenario_type 어휘 SSOT(ST_MEAN_REVERSION="" 등 4+1) | |
| `engine/observe/analysis/zone_scenario.py` | build_zone_scenario(enter1/2/sl/tp geometry + born_pct 불변식 + _route_scenario_type) | [걸침 03_levels·02_observe 거주] |
| `engine/observe/analysis/trend_reversal.py` | 추세전환 감지 keystone(reversal-aware 시나리오) | [걸침 02_observe 거주] |
### fire 재검증 (thesis — 마스터맵 결정 C: 05 귀속)
| 파일 | 역할 | 태그 |
|---|---|---|
| `engine/decide/thesis/thesis_builder.py` | build_thesis D1~D7 veto/RR fire-time fresh recompute → Thesis(is_valid) | [걸침 07_entry] fire 게이트 |
| `engine/decide/thesis/thesis_type.py` | engine_name→ThesisType enum(observe 품질 라우팅) | |
| `engine/decide/signal/thesis_builder.py`·`thesis_type.py` | thin legacy re-export wrapper(동일 객체) | [shim] |
### 계획형 신호엔진 무기군 (`engines/` 서브그룹 — ~34종, 7 성격군)
| 성격군 | 대표 엔진(logical) | 파일 예 |
|---|---|---|
| 순추세 눌림/돌파 | TrendPullback · Breakdown · DonchianVolumeBreakout · SessionRangeBreakout | `trend_pullback.py`·`breakdown_signal.py`·`donchian_volume_breakout_signal.py`·`session_range_breakout_signal.py` |
| 구조 스윕/반전 | WyckoffSpring · WyckoffUTAD · HTFSwingFailure · AlBrooksSecondEntry | `wyckoff_spring_signal.py`·`wyckoff_utad_signal.py`·`htf_swing_failure_signal.py`·`al_brooks_second_entry_signal.py` |
| 청산/유동성 | LiquidationRecover · LiquidityGap · Tier1LiquidationReentry · NakedPOC | `liquidation_recover.py`·`liquidity_gap_signal.py`·`naked_poc_revisit_signal.py` |
| 펀딩/포지셔닝 fade | FundingContrarian · FundingFlow · LongShortRatioExtreme · CrowdFade · CrowdedSqueeze | `funding_contrarian_signal.py`·`funding_flow.py`·`long_short_ratio_signal.py`·`crowd_fade_signal.py` |
| CVD/basis | CVDDivergence · SpotPerpCVD · BasisExtremeFade | `cvd_divergence_signal.py`·`spot_perp_cvd_signal.py`·`basis_extreme_fade_signal.py` |
| 지지/피보/VWAP/밴드 | SupportDipLong · FibonacciPullback · VWAPReclaim · VWAPBandReversion · KeltnerRSI | `support_dip_long_signal.py`·`fibonacci_pullback_signal.py`·`vwap_reclaim_signal.py`·`keltner_rsi_signal.py` |
| 극단/자석/패턴 | FearGreedExtreme · MaxPainPin · Elliott · FVG · MomentumBurst + chart_patterns(5종) | `fear_greed_signal.py`·`max_pain_pin_signal.py`·`fvg_signal.py`·`chart_patterns/` |
> multi_tf 하위(scalp_1m/3m·day_5m/15m·mtf_confluence_swing)는 계획형/반응형 걸침 — day_5m/15m=[걸침 06_reactive], scalp=06 주. 정리 = `engines/` 서브그룹 7 성격군 → 전략(04) 대응.

## 6. 개편 방향
- **신호엔진=`engines/` 서브그룹으로 정리(7 성격군 → 전략 대응).** 현재 66+ 파일 flat → 성격군 서브패키지로 재배치, 전략(04)의 engines 필드가 이 성격군을 소유.
- **전략×국면이 시나리오 생성 유도**: born_pct 되돌림 강제는 스윙에만(스캘프/반응형은 06 즉발). 전략 상류화 시 04가 활성 엔진셋 → 05 조립.
- named-scenario 좌표 정밀화: reclaim/sweep wick 깊이·retest 깊이 = 데이터 결정(0-A, 직관 하드코딩 금지) = Stage-2.
- 진입 게이트 = veto-chain → score-ensemble(Stage-1 완료): 활성 fill-path 동전던지기 veto(zone_aux 품질/adx·thesis soft·regime_engine)를 단일 classify_grade로 합류(곱붕괴 해소). 안전만 hard cascade.

## 7. 연결
- 상류: 04_strategy(전략 번들·엔진셋) · 03_levels(zone/sl/tp 좌표) · 02_observe_symbol(심볼 상태) · 01_observe_market(국면 soft prior)
- 하류: 07_entry(fire→OrderRequest) · 09_manage(ENTER 후 MANAGE 인계) · 10_learn(scenario_transitions cohort)
- **⚠️ latent_coupling 주의(PRINCIPLES §3-J):**
  - **thesis 05 귀속의 경계**: thesis_builder 실체는 fire 경로(`pipeline.py:187`)라 05(시나리오 생애주기의 fire 재검증)로 귀속(마스터맵 결정 C). 단 veto가 방향 hard-veto로 회귀하면 도리#1 위반 = 최우선 감사축 — active veto는 D1/D2/D6(방향무관)만, D3 regime veto는 폐기 confirmed. `decide/signal/thesis_builder`는 thin re-export wrapper(중복 아님, [shim]).
  - **zone_scenario·trend_reversal 물리 거주 = observe/analysis** → 소유 경계 문서화(좌표 조립=05 시나리오 로직, 좌표 계산 원료=03/02). born_pct 부호 = enqueue↔fire tp 앵커 동일계산 필수(과거 tp_room center-routing 불일치 사고).
  - **전략 상류화 미완(04 latent_coupling 미러)**: 현재 신호엔진이 사실상 단독 발화(엔진 firing이 시나리오 생성 유도) — 전략(04)이 engines 실소유하기 전까지 05는 엔진 신호를 받아 사후 조립. "엔진 최하류 발화 → 전략 상류 소유" 방향 역전이 04·05 공동 미완.
  - 신호엔진 34종 = SIGNAL_SCENARIO_REDESIGN(합의 결합 IR=IC√N_eff, 아카이브 git `e67614a^:flow/decide/signal/SIGNAL_SCENARIO_REDESIGN.md`) + DIRECTION_LOGIC(방향=setup, 아카이브 git `e67614a^:flow/decide/signal/DIRECTION_LOGIC_REDESIGN.md`) 도리 상속. 엔진 로스터/lifecycle 소유는 04.
