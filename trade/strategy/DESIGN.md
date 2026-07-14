---
type: design
status: active
updated: 2026-07-11
component: strategy
campaign: trade-rebuild Wave 2
tags: [crypto, strategy, engines, mixing, registry, scenario, single-order-path, ssot]
basis: [whitepaper/03_strategy_scenario.md, flow_V2/03_strategy_scenario/research.md, flow_V2/03_strategy_scenario/plan.md]
---

# trade/strategy — 살아있는 설계 (living map)

> **이 폴더가 답하는 유일 질문:** "지금 이 심볼에서 **언제·어디서·어떤 근거로 진입 후보를 만드나**?"
> 엔진(의견 생산자) → 결합(상관 할인) → 전략(소유권) → 시나리오(2-pass 큐) 로 후보를 조립해 **executor 로 넘긴다**.
> 발주·리스크·broker 는 여기서 소비만 한다(주문 단일경로 — 전략은 opinion producer, 불변식 I3).
>
> 이 문서 = **현재 코드의 지도**(이론·문헌 근거 = `whitepaper/03_strategy_scenario.md`, 조사·판정 =
> `flow_V2/03_strategy_scenario/{research,plan,result}.md` 로 위임 — 여기서 재복사하지 않는다). 코드가 바뀌면 이 지도를 갱신한다.

## 데이터 흐름 (실코드 file:line 기준)

```
engines/  (56 로스터 논리명 — 각 evaluate(snapshot) → TradeSignal 후보; side="long"/"short")
   scan.py → scan_helpers → EntryEngine facade
        adapters → registry.EngineRegistry.safe_evaluate(engine, snapshot, logger)   ← F-1 엔진별 예외 격리(fail-soft)
   → engine/decide/signal/engine_profile.py build_entry_decision(:1322, scan-time 조립):
        · mixing.consensus_size_mult(candidates, chosen, corr_lookup)  → √N_eff 사이징 배수(레버 #2, :1424)
        · strategies.resolve_signal_owner(engine, regime_ctx, entry_ctx) → (strategy_id, "E"|"R") 소속 태깅
   → scenario/pipeline.py maybe_enqueue_scenario(:736)
        → scenario/zone_scenario.py build_zone_scenario(:77)  enter1/enter2/sl/tp/tp2 (born_pct I-1·tp=enter1 앵커 I-16)
   → scenario/queue.py enqueue_scenario(:293, dedup I-4) → evaluate_scenario_pass(:477, 2-pass 상태기계 I-1~I-18)
   → scenario/pipeline.py _fire(:428, fire-time 재판정 I-18 + refresh_fire_coords 재앵커 I-16)
        → scenario/fire.py build_scenario_signal(:78)  결정론 coid(I-11) · TP2=ZoneScenario.tp2(enter1 앵커, H-7)
   → executor 인계 → risk evaluate_order(단일 chokepoint) → broker.submit_order(유일 발주 seam)
```

- 이 계층은 이미 `trade/levels/`(Wave 1) 위에 얹힌다 — zone_scenario 가 좌표를 `trade.levels.api` 에서만 가져온다(로컬 재계산 금지).
- 조립층(`engine_profile`·`entry_evidence`·`thesis_builder`·`grade`·`threshold_resolver`·`trade_style_policy`)은
  `engine/` 에 잔류 — executor/risk/gate_policy 공유 소비라 Wave 3+ 이주(전략층은 이들을 소비만).

## 구성 표 (5 서브파트 — 실코드 기준)

| 서브파트 | 파일 | ①무엇을 소유하나 | ②핵심 계약·상수 | ③누가 쓰나(배선) |
|---|---|---|---|---|
| **engines/** | `engines/*.py`(40 — 신호 엔진 + 전용 공용 `base`·`engine_lifecycle`·`setup_primitives`; `tier1_*` top-level) + `chart_patterns/`·`multi_tf/` 서브패키지 | 개별 신호 엔진(의견 생산자) — `evaluate()`→`TradeSignal`. 신설 `trendline_bounce_signal`(빗각)·`range_bundle_signal`(레인지 번들) | 로스터 = **56 논리명**(registry `ALL_LIVE_ENGINE_CLASSES`: main-scan 53 + WS fast-path 3, dedup). 라벨맵 53(+`ADOPTED`) | scan → safe_evaluate → engine_profile |
| **mixing** | `mixing.py` | 다엔진 동시발화 = 개수 아닌 **effective breadth**(상관 할인 후 독립 베팅). EWMA(λ=0.97)→LW constant-corr shrinkage(δ̂ 닫힌형)→`N_eff=N/(1+(N−1)ρ̄)` | `consensus_size_mult` 연속 배수 **[MIN 0.7, MAX 1.5]**(SCALE 2.0·RHO_PRIOR 0.8) — 하드 발화게이트 금지(breadth 보존) | engine_profile(:1424 scan-time)→carry(I-10)→executor combined_mult ×1(:2357) |
| **strategies** | `strategies.py` | 전략 = {엔진셋 + 국면조건 + 진입/사이징/관리 정책} 번들. **default ACTIVE**(OFF=정비용 일시) | 7 전략(아래). `resolve_signal_owner`=priority 최상위 소유(E-fire)/전멸→catchall(R-fire scout 0.25×). `validate_registry` 무결성 강제 | engine_profile(태깅)·pipeline(fire 재판정)·executor(seam :406/:428/:518/:663/:1013) |
| **registry** | `registry.py` | 엔진 taxonomy(§1) + plug-in registry(§2 `active_subset`/`partition_shadow`/`safe_evaluate`) + 라이브 roster(§3 `live_engine_logical_names`) 통합 SSOT | 5-SSOT 등재 계약(아래 온보딩) · `EntryPluginSpec`(flag·class·module·default_enabled) · irregular override(FVG/AlBrooks) | bot.py·main.py 스캔·test_engine_roster coverage lock |
| **scenario/** | `scenario/{pipeline,queue,fire,zone_scenario,types,policy}.py` | 계획형 시나리오 큐 — born_pct 후보 생성 → 2-pass 상태기계(대기/발화) → 결정론 발화 | 불변식 **I-1~I-18**(아래) · scenario_type 라우팅(`_route_scenario_type`) · TP2 좌표 소유(`compute_tp2`, `_TP2_EXTENSION=0.5`) | executor 인계 seam(pipeline._fire) |

### 7 전략 (priority 내림차순 — strategies.py `STRATEGIES`)

| strategy_id | style | engines | 국면조건 | priority | 상태 |
|---|---|---|---|---|---|
| `A_pullback_swing` | swing | TrendPullback·FibonacciPullback·SupportDipLong·VWAPReclaim | trend_phase_alignment(역국면 dip 차단) · seq QUEUE_PULLBACK · min_rr 1.3 | 60 | ACTIVE |
| `S_sweep_reversal_swing` | swing | WyckoffSpring·WyckoffUTAD·HTFSwingFailure | 무(거짓돌파 fade 본질) · scenario sweep_reclaim_* | 58 | ACTIVE |
| `S_sweep_reversal_scalp` | scalp | LiquidationRecover·Tier1LiquidationReentry | 무 · scenario sweep_reclaim_* | 58 | ACTIVE |
| `B_breakout_day` | day | `_BREAKOUT_RETEST_ENGINES`(zone_scenario SSOT) | trend_phase_alignment + stages{markup·bottoming·markdown_early/mid} · scenario breakout_retest_long/support_breakdown_short | 55 | ACTIVE |
| `R_range_scalp` | scalp | RangeBundle | 무(ARM 게이트 엔진 내장) | 45 | ACTIVE |
| `Z_counter_extreme_fade` | scalp | FearGreedExtreme·LongShortRatioExtreme·MaxPainPin | (paper −12R) | 40 | **DISABLED_MAINTENANCE** |
| `R_research` | scalp | ∅ (catchall — 동적 여집합) | — · scout_only 0.25×·max_concurrent 1 | 10 | ACTIVE·catchall |

- 엔진셋 사본 폐기 — `A`/`B` 는 `zone_scenario._BREAKOUT_RETEST_ENGINES`, `S(swing∪scalp)` 는 `_SWEEP_RECLAIM_ENGINES` 를 **import**(단방향, 순환 없음). drift 는 `tests/test_strategy_registry.py` 가 원본 identity 대조로 차단.
- 스윕반전을 style 로 2분할한 이유 = **§3-J**(엔진이 style 소유 → 미래 manage_policy 주입 시 swing 관리가 scalp 엔진에 걸리는 꼬임 사전 제거).

### 시나리오 보존 불변식 I-1~I-18 (research A-2 승계 — 유실=회귀)

| 그룹 | 불변식 | 소유 파일(scenario/) |
|---|---|---|
| 후보 생성 | I-1 born_pct(long enter1<mark) · I-16 tp=enter1 앵커(재앵커 동일) | zone_scenario.py |
| 멱등·중복 | I-2 fire-after-save · I-3 fired_legs · I-11 결정론 coid(scenario_id 단독 앵커) | queue.py · fire.py |
| 큐 위생 | I-4 dedup(symbol,side,style) · I-5 replace 보존필드 · I-6 zone cooldown · I-17 corrupt per-entry 격리 | queue.py |
| 관리 인계 | I-7 진입후 SL=MANAGE(abort-evict 금지) · I-8 leg2 만료 우선 · I-9 fire-block 3연속 분기 | queue.py |
| fail 정책 | I-13 fail-CLOSED(thesis/gate 예외=차단) · I-14 fail-SOFT(enqueue/refresh 예외 비차단) · I-15 상태전이 순서 | pipeline.py · queue.py |
| 귀속·재판정 | I-10 carry 관통 · I-12 engine="ZoneScenario"+source 보존(학습 격리) · I-18 fire-time 증거한정(무증거 E 복권 금지) | pipeline.py · zone_scenario.py |

> per-invariant 정확한 file:line = research A-2(구 engine/ 경로 기준 — S1 이주 후 라인 shift, 이 표는 소유 파일만 유지).

## 정직 기록 (반증·미검증 prior·병존 — load-bearing 금지분)

- **S7 TP2 방향 반증**(4ecc717): research A-7 의 방향예측("enqueue 앵커 이주 → TP2 체계적으로 넓어짐")은 라이브 **505 fire 오프라인 실측으로 반증** — 실제는 좁아짐 441/넓어짐 18/동일 46(long fire=touch-return 이라 fire-mark≤enter1 → 구 fire-mark 앵커가 과확장). 신 **enter1 앵커** = 보수 방향 + 구 앵커 불변식 위반 9건 제거 + sim/라이브 앵커 통일(F2 정합). (research A-7 정정 §7-8④ 실증.)
- **S8 레버 #1 STOP**(b2501b2): "momentum 즉시진입 라우팅"(born_pct 계약 개정)은 오프라인 게이트에서 **즉시진입 신호 2,214건이 −EV 실측** → **배선 기각**(게이트 정상 작동). born_pct(I-1)는 무차별 불변식 그대로 유지. momentum 신호 질 개선 후 재판정 = **알파 팩토리** 국면 항목.
- **RangeBundle ALPHA_Z = corrected-α 스케일(미검증 prior)**: 발화 임계 `CRYPTO_RANGE_ALPHA_Z`(기본 1.0)는 **상관-보정 α 의 1σ**(N_eff 할인 *후* 값 기준, `_SCORE_ALPHA_K=8.0`) — 문헌 표준 부재, load-bearing 금지. 페이퍼 섀도우 성적표로 자체 확정.
- **mixing prior 초기 보수화**: 배수 범위·SCALE·RHO_PRIOR 0.8 은 **미검증 prior**(env 노출, 데이터 재보정 마지막). ρ̂ 미측정 페어 → RHO_PRIOR 0.8(높은 상관 가정 → N_eff↓ → 배수 ≈중립, 정확히 1.0 은 아님) = 상관 불명 시 과대 부스트 금지. *방법*(EWMA·LW δ̂·N_eff)만 established.
- **count-ladder 3채널 병존(역할 분리)**: 동시발화 동의정보는 3채널에 유계 반영 — ① score boost(`consensus_boost_v2`/`engine_consensus`, record-only)=**선별/등급**, ② conviction tilt(`analysis_score`)=**진입 결정값**, ③ `consensus_size_mult`(√N_eff 배수)=**사이징(load-bearing)**. 역할 분리라 이중카운트 아님. sizing 채널만 실측 breadth 로 전환, 선별/등급 count-ladder 대체 여부는 **페이퍼 성적 확정 후 판정**(현재 병존, engine_profile.py:1417-1421).

## 온보딩 절차 — 새 알파 1개 추가하는 법 (알파 팩토리 국면 대비)

새 엔진을 라이브 배선하려면 아래 5-SSOT 를 모두 등재해야 한다(`tests/test_engine_roster.py` 가 thesis·sl_basis 누락을 강제 검출).

1. **산출기/엔진 파일** → `trade/strategy/engines/<name>_signal.py` — 기존 엔진 `evaluate(snapshot)→TradeSignal` 시그니처 모방(side="long"/"short").
2. **taxonomy 등재** → `trade/strategy/registry.py`: `_CRYPTO_ENTRY_PLUGIN_SPECS` **끝에 append**(`EntryPluginSpec(flag, class, module_path, ...)`; 앞 인덱스 삽입은 순서 핀 파손) + `_CRYPTO_ENGINE_LABELS`. → `live_engine_logical_names()` 56→57.
3. **sl_basis** → `trade/levels/basis.py` `resolve_sl_basis` 에 논리명→SL 라벨(학습귀속). 4. **thesis** → `engine/decide/thesis/thesis_type.py` `ENGINE_THESIS`(UNKNOWN 금지).
5. **scenario 라우팅** → `trade/strategy/scenario/zone_scenario.py` `_route_scenario_type`(engine+side→scenario_type 기하; 미등록=MR 폴백) — non-MR 기하 필요 시 `_BREAKOUT_RETEST_ENGINES`/`_SWEEP_RECLAIM_ENGINES`/`_BREAKDOWN_SHORT_ENGINES` 편입. **profile 그룹** → `engine/observe/analysis/cross_engine_confluence.py` `_ENGINE_GROUP`(직교 정보원 그룹 — 합의/귀속 N_eff).
6. **roster pin 갱신** → `tests/test_engine_roster.py`(union count) + `tests/test_strategy_registry.py`(엔진셋 대조).
7. **전략 소속** → `strategies.py STRATEGIES` 의 전략 engines 에 추가하거나 미소속 시 **R_research(catchall)** 가 scout 0.25× 로 자동 흡수(온보딩 기본).
8. **페이퍼 성적표** → `data/learning/` 귀속 축적 → 전략 단위 on/off·suppression·승격 판정.

## 잔여 게이트 (Wave 2 범위 밖·미해소 — 대기)

| 게이트 | 무엇 | 상태 | 해제 조건 |
|---|---|---|---|
| **style 3엔진** | Spring·UTAD·Elliott 의 scalp↔swing resolver 임계 실차이(거동 변경) | S4 STOP 게이트 적발 → 미수정 | 오프라인 검증 슬라이스(정합 방향·net-R) |
| **count-ladder 판정** | 선별/등급 채널(①②)을 √N_eff 로 대체할지 | 병존 | 페이퍼 성적 확정 |
| **S-fire K-of-N** | 하드 합성 발화 경로 | **A-D2 폐기(2026-07-14)** — `k_of_n` 선언 금지(`validate_registry` 에러) · 합의 의도=`mixing.consensus_size_mult` | 재오픈 금지(연속 배수로 승계) |
| **manage_policy** | `ManageCond`(tp/trail profile) = **dead 계약**(소비자 0 — 선언만) | dead | S4 gate/sizing/manage 주입 재개 |
| **D4-b** | zstr strength tilt(order-path ±5) 유지/de-wire | 대기 | M3 오프라인 AUC 게이트 선행(levels DESIGN §후속) |
| **RangeBundle 발화빈도** | ALPHA_Z 1.0 임계의 실발화율 | 관측 대기 | 페이퍼 섀도우 로그 축적 |
| **F-2' 신선도·venue** | 혼합 신선도 창 발화율·venue 공유 태깅 | 관측 대기(R-5) | 데이터 축적 |

> 상세 이론·문헌 = `whitepaper/03_strategy_scenario.md` · 조사·판정·완료기록 = `flow_V2/03_strategy_scenario/{research,plan,result}.md`.
> 구 `flow/04_strategy`·`05_scenario`·`06_reactive` 는 2026-07-11 tombstone(이 문서 + flow_V2/03_strategy_scenario/ 로 승계).
