---
type: implementation_plan
status: active
updated: 2026-07-16
component: 04_scenario
tags: [crypto, flow_v3, scenario, blueprint, sl-tp]
authority: detailed implementation plan
---

# 04_scenario 세부 구현계획

> Goal: `Goal.md`
> Research: `research.md`
> 구현 위치: `00_auto_trade/src/auto_trade/scenario/`
> 입력: `StrategyOpinion + LevelBook + SymbolSnapshot`
> 출력: `ScenarioCandidate|ScenarioRejection`, 이후 `ArbitrationDecision`

## 1. 완료 정의

- StrategySpec↔ScenarioBlueprint의 ID·version 전단사가 production code로 존재한다.
- unknown strategy/blueprint/archetype/anchor는 fail-closed다.
- PriceBand/Leg/Invalidation/Payoff/Allocation/ThesisPlan이 불변 typed schema다.
- 파일럿 3전략이 각각 고유 Blueprint로 long/short geometry를 만든다.
- worst-fill blended entry 기준 SL/TP/payoff가 검증된다.
- Scenario에 qty/notional/leverage/risk approval/order/fill runtime이 없다.
- `ExecutionFeasibility`와 `EdgeEstimate`가 비용·impact·capacity·provenance를 가진다.
- Arbiter가 네 결정과 portfolio conflict를 deterministic하게 처리한다.
- stale/degraded/transition/shock 정책이 명시적 DEFER/FLAT으로 닫힌다.
- same input digest replay가 byte-identical이다.

## 2. 생산 파일

```text
00_auto_trade/src/auto_trade/scenario/
  __init__.py
  models.py             # geometry, candidate, rejection, ThesisPlan
  blueprint.py          # protocol/base contract
  registry.py           # strategy↔blueprint exact lookup
  geometry.py           # side-specific invariants, blended entry
  materialize.py        # single entry point
  blueprints/
    pullback_swing.py
    breakout_day.py
    sweep_reversal.py
  feasibility.py        # typed pre-trade execution estimate
  edge.py                # net-cost LCB contract
  arbiter.py             # competing opportunity selection
  lifecycle.py          # immutable document revisions only
  thesis.py             # Scenario -> ThesisPlan
```

## 3. 구현 슬라이스

### C1. Geometry schema

1. RED: invalid/nonfinite band, fraction, timestamps, duplicate leg role/ID.
2. RED: Scenario schema에 qty/notional/leverage/order/fill fields 부재.
3. GREEN: frozen dataclass/enum + immutable collections.
4. long: `SL < leg2.low <= leg2.high <= leg1.low <= leg1.high < TP1`.
5. short: 별도 validator로 반대 구조를 명시하며 단순 sign multiply 금지.
6. leg2=0 전략은 빈 가짜 leg가 아니라 명시적 single-leg AllocationPlan.

### C2. Blueprint registry

1. `ScenarioBlueprint(blueprint_id, version, owner_strategy_id, supported_sides, AnchorContract)`.
   `all_of` mandatory kind 전체와 `one_of` alternative kind 중 하나 이상을 구분한다.
2. 03 registry의 blueprint set과 양방향 parity.
3. unknown/disabled/version mismatch hard reject.
4. fallback family, MR default, strategy 없는 scenario 금지.

### C3. Materialization

1. exact Blueprint lookup.
2. Opinion frame ID와 LevelBook frame/watermark 일치.
3. Opinion anchor hint를 LevelBook ID로 resolve.
4. LevelBook kind와 strategy-owned typed micro-anchor kind를 합쳐 anchor contract를 검사한다. 필수 anchor
   부재·quality degraded·state unsupported면 typed rejection/defer한다.
5. Blueprint가 legs/invalidation/payoff/allocation/thesis plan을 조립.
6. canonical serialization digest로 deterministic scenario ID.

### C4. 파일럿 Blueprint

- `A_PULLBACK_SWING_V1`: 얕은/깊은 confirmed support와 구조 이탈 invalidation.
- `B_BREAKOUT_DAY_V1`: break level close 확인 + retest band. chase는 비용후 edge cell이 별도 승인한 경우에만 별도 Blueprint version으로 다룬다.
- `S_SWEEP_REVERSAL_SWING_V1`: sweep extreme + reclaim, extreme 재이탈 invalidation.
- `L1_FVG_RECLAIM_DAY_V1`: causal 3봉 FVG micro-anchor exact band + midpoint reclaim, far-edge 구조 무효화,
  entry band와 완전히 분리된 다음 LevelBook target.

각 Blueprint는 long/short 별도 policy table과 별도 AcceptanceSpec cell을 갖는다.

### C5. ThesisPlan

1. claim/evidence/disqualifier/eligibility/geometry/expected path/invalidation.
2. 모든 reference가 opinion detection 또는 Level ID로 resolve.
3. one scenario = one thesis, 여러 strategy 혼합 금지.
4. 05 fire 시 현재 facts와 결합해 Thesis를 materialize하고 decision ID를 부여.

### C6. Feasibility와 EdgeEstimate

1. 고정 bps가 아니라 spread+size-conditioned impact+fill/adverse-selection 분포.
2. depth capacity, participation cap, latency/gap-through/cancel risk.
3. edge key: strategy/scenario/regime/side/liquidity/event/fill-quality.
4. `net_R_lcb = gross_R_lcb - cost_R_tail - funding_R`.
5. `n_eff`, calibration timestamp/version, source provenance 필수.
6. stale/NaN/LCB<=0/capacity<=0은 selectable=false.

### C7. OpportunityArbiter

1. stable candidate ordering과 tie-break.
2. same symbol opposite side atomic conflict.
3. same thesis/anchor duplicate collapse.
4. correlation cluster marginal heat와 shared capacity reservation.
5. `SELECT_ONE|SELECT_SET|DEFER|FLAT` reason/provenance.
6. grade는 tie-break·size authority가 아니다.

### C8. Lifecycle/replay

1. document state만 `CANDIDATE|ACTIVE|DEFERRED|INVALIDATED|EXPIRED|SUPERSEDED|REJECTED`.
2. stale revision update 거부.
3. same digest no-op.
4. 새 valid revision이 old ACTIVE를 supersede하는 원자적 전이.
5. 빈 scan이 ACTIVE를 삭제하지 않음.
6. fire/fill/manage state는 05/07/08 테스트로 이동.

## 4. 기존 파일 수정·삭제 계획

| 기존 파일 | 조치 | 선행 조건 |
|---|---|---|
| `trade/strategy/scenario/types.py` | V3 models로 교체 | C1 serialization parity |
| `strategy_builder_map.py` | exact Blueprint registry로 교체 후 삭제 | C2 |
| `zone_scenario.py`, `policy.py` | Blueprint별 geometry로 분해 | C3/C4 |
| `entry_band.py`, `invalidation.py`, confirm primitive | 검증된 수식만 typed V3로 이식 | C1/C3 |
| `queue.py`, `fire.py` | 05로 이관 | 05 runtime 완료 |
| `pipeline.py` | 04 materialize, 05 fire, 07 submit으로 분해 후 삭제 | downstream wiring |
| `lifecycle_ensure.py` | 04 document/05 runtime lifecycle로 분리 | C8/05 |
| `trade/entry/thesis_builder.py` | V3 ThesisPlan/Thesis로 교체 | C5/05 |
| legacy scenario tests | V3 exact blueprint·geometry·replay tests로 교체 | 호출부 cutover |
| `tests/test_auto_trade_scenario_families.py` | 가격 포함 Opinion/generic family 전제를 제거 | C2/C4 |

env OFF로 legacy builder로 돌아가는 경로는 만들지 않는다. 삭제는 caller 0과 state migration 검증 뒤 수행한다.

## 5. 테스트 명령

```bash
PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade/scenario
PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade/observe tests/auto_trade/levels tests/auto_trade/strategy tests/auto_trade/scenario
python3 -m compileall -q 00_auto_trade/src/auto_trade
rg -n "qty|notional|leverage|broker|submit|filled_legs|remaining_budget|os.getenv" 00_auto_trade/src/auto_trade/scenario
```

## 6. 진행 체크리스트

- [x] legacy/Goal/소비부 감사
- [x] external research 및 채택·기각
- [x] grade-size·runtime·fallback 모순 수정
- [x] 기존 파일 처분표
- [x] C1 schema/geometry RED-GREEN
- [x] C2 Blueprint registry
- [x] C3 fail-closed typed materializer (causal micro-anchor와 `all_of`/`one_of` 선행검증 포함)
- [x] C4 파일럿 3 Blueprint (A pullback, B breakout retest, S range sweep; long/short 계약)
- [x] C4a 첫 micro-anchor Blueprint L1 FVG reclaim (causal confirmation, exact band, strict target separation)
- [x] C4b dynamic micro-anchor Blueprint L3 trendline bounce (replayable log geometry, next-index retest,
  strict target separation, side-specific invalidation)
- [x] C4c L2 naked POC Blueprint (exact UTC profile identity + untouched POC target band + structural reversal
  invalidation + optional post-POC structural target; touched/unknown/expired/overlap fail-close; M15 setup
  expiry 후 stale Scenario 연장 금지와 fresh closed-reversal revision 강제)
- [x] C4d L4 native 3m S7 Blueprint (closed rejection body leg1 + finite outer-band deep-pocket leg2 +
  rejection-extreme/ATR-buffer invalidation + frozen mid-band target; fixed-R 좌표/15m fallback 없음;
  long/short 순서·overlap·6분 TTL fail-close; 05 exact evaluator registry + source 이후 새 M3 leg2 reclaim)
- [x] C4e BM1 controlled S6 Blueprint (pre-trigger origin + impulse leg + 0.25 prior-ATR buffered stop + full-leg
  measured move; 25~40% shallow retrace single leg, source 이후 새 closed M15 reclaim, gross 1R floor,
  TP1 70% + structure runner 30%; close chase/scale-in/fallback/env short lock 없음; 독립 검수·보완 완료)
- [x] C5 ThesisPlan schema
- [x] C6 Feasibility/EdgeEstimate contracts (PIT + current execution tail-cost LCB 통합)
- [x] C7 Arbiter (portfolio/cluster heat + shared liquidity capacity)
- [~] C8 lifecycle/replay — digest 결정론·byte-identical round trip·leg revision CAS·빈 scan 무해 전부 실재+테스트. **2026-08-05 보강:** 동일 setup 형제는 pristine 동일-geometry만 replay NOOP, RISK_DENIED/INVALIDATED/EXPIRED 종결 형제는 새 candidate로 교체; CANCELLED/REJECTED는 late-fill 계약 때문에 즉시 prune 제외. state reaper는 trigger `not_before|created_at + max_wait_seconds`(시나리오 expiry로 cap)를 같이 봐 snapshot 누락 시 WAITING 영구잔존을 제거. 손상 READY intent는 원문 보존 `quarantined`로 격리해 정상 주문 틱을 계속한다. 잠금=`test_same_geometry_terminal_sibling_is_replaced_not_replayed`·`test_reap_removes_watchable_state_after_its_trigger_deadline`·`test_unreadable_ready_intent_is_quarantined_without_blocking_valid_work`. 잔여: 7-state 문서 상태기계는 설계상 삭제 방식으로 대체(`status`='active' 단일 — 문구 재정의 필요).
- [x] 05 handoff — `entry/{watcher,invalidation,idempotency,models,trigger}.py`가 ScenarioCandidate/LegSpec/CellKey 소비 + `test_watcher.py`·`test_entry_execution.py:424` (실물감사 2026-08-01)
- [x] legacy caller 0/state migration/delete — V2 `5dbc104` purge, `zone_scenario|strategy_builder_map` .py 0건 (실물감사 2026-08-01)

## 검수 결과 반영 (3채널 REFUTE — 그록·safety-auditor·quant-reviewer, 2026-07-16)

> 커밋 9ef201d 순수코어 대상 모델-독립 적대검수. lead 실코드 재대조 완료. **배선 전 필수 해소.**

- [x] **S2 geometry fail-closed 거짓 — 해소**: `validate_scenario_geometry`가 모든 geometry 위반을 typed `BlueprintCannotMaterialize`로 내고 materializer가 REJECT/DEFER로 접는다. bare `ValueError` 경계 누수 회귀 잠금. (safety+quant S2-1)
- [ ] **S2 RR 바닥 부재 7/8 blueprint** (`scenario/blueprints/*` — momentum_burst만 RR 체크) — geometry는 순서만 검사, 비율 미검사 → sweep_reversal LONG RR=0.60 통과. → **처방 정정(2026-07-17 3-part)**: target-분리 필터 확산이 아니라(분리는 이미 geometry:24/33 전역 — RR=0.60은 분리를 통과함) **momentum의 worst-fill gross-RR 바닥을 geometry로 승격**(§G2). (quant S2-2, 처방 교정)
- [ ] **S2 fee 비용체인 누락 + max() 삼킴** (`scenario/feasibility.py:95-101`, `edge.py:100-107`) — `conservative_cost_tail_r`에 commission 항 없음. `edge = max(cost_r_tail, feasibility_tail)`인데 feasibility는 fee-free → 0.04R 왕복수수료 소멸(한계 트레이드 좌우). → fee를 **명시적 가산항**으로(동일 basis에서만 max). (quant S2-5)
- [x] **S2/설계 EdgeEstimate 생산자 부재 + 식별자 계약 불가능** — ✅해소(실물감사 2026-08-01): 생산자 실재 `learn/calibration.py:1349,1437 resolve_edge_estimate`, 4축 CellKey(`scenario/edge.py:18-39`) 소비 `risk/engine.py:92` + `test_calibration_store.py`·`test_calibration_edge.py` (G7과 동일 건) (quant S2-4)
- [ ] **S3 trendline tolerance drift** (`scenario/blueprints/trendline_bounce.py:207`) — log-space tolerance가 가격레벨 따라 유효 ATP tolerance 표류. → 원칙상 정정. (quant S3-3)

## 3-part 설계 반영 (2026-07-17 — A3 착지+organ 정리, lead 실코드 재검증)

> 핵심 판정: organ 11파일 전부 KEEP(+FIX 6) — 재작성 0. **★lead 결정 G8=A안**: arbiter heat는 `provisional_risk_cash`(06 provisional sizer가 arbitration 전 산출, 04 비소유) 주입 + `heat_budget_cash`(project_heat 잔여) 비교 — B안(heat 통째 06 이관)은 "admit 후 serial deny" 불일치를 재도입하므로 기각. **edge identity 체크 유지**: scenario_id는 캘리브 키가 아니라 바인딩 토큰(CalibrationStore가 lookup 후 live scenario_id를 payload에 stamp).

- [x] **G1 geometry fail-closed**: geometry 6축이 `BlueprintCannotMaterialize(code, defer=False)`를 raise하고 materializer가 typed REJECT로 수렴한다. sweep/breakout target≤entry 회귀 포함. (S2-1)
- [ ] **G2 shared gross-RR 바닥**: geometry에 worst-fill gross RR≥1.0(LONG 기저=leg1.band.high, momentum:66 관례). momentum inline 중복 제거. RED: sweep RR=0.60 → REJECT. (S2-2 교정판)
  ※2026-08-01 실물감사: 여전히 미구현(RR 체크=BM1·R_gex·RF1 인라인 3건뿐, 나머지 16무기 0) — 단 **비용 하한은 별도 이중 방어로 구현됨**(`structural_target.py`+`geometry.py:84-88`+`risk/engine.py:198-223`), 처방 범위 재판정 필요
- [ ] **G3 `scenario/sl_tp.py` 신설**: `resolve_invalidation_px`(02 L6a `invalidation_candidates` 소비 — pullback hand-roll 대체) · `apply_buffer = max(spread_pad, k_buf×ATR, **level.uncertainty**)`(현재 blueprint별 버퍼 4종 불일치 통일) · `atr_floor_ok`. k_buf∈[0.3,0.5]·atr_floor≈1.0 = config(리터럴 금지).
- [ ] **G4 canonical ATR 필드** (선행 의존): SymbolSnapshot.fields에 "atr" 0건(lead 재확인 필요 probe) → 01 O7 field registry에 atr_<tf> 등재 후 pullback/sweep/breakout atr_floor 강제 가능. G4 전까지 atr_floor는 ATR 보유 blueprint(trendline·momentum)만.
- [ ] **G5 target 사다리**: `build_target_ladder` T1(최근접 반대 HVN|POC)/T2(VAH·VAL|next HVN)/T3(measured_move∩nPOC) + **LVN-skip**(LVN 안 TP 배치 금지, 다음 HVN 연장). 8 blueprint 단일-TP → 등급 exit_frac(T1 30-50%) PayoffPlan.
- [ ] **G6 fee 2분할**: feasibility에 `commission_r` 신설 → `net_lcb = gross_lcb − max(cost_r_tail, variable_tail) − funding − commission_r`(fee는 tail-max 아닌 명시 가산). (S2-5)
- [x] **G7 EdgeEstimate 재역할 — 완료 2026-07-17(Stage2 slices10+13)**: style/graduated/calibration_band, typed 미졸업 fallback, 4축 CellKey와 durable CalibrationStore resolve를 구현했다. 항등식 검증·identity 체크 유지. (S2-4)
- [x] **G8 arbiter heat 단일화 — 구현 2026-07-17(Stage2 slice10)**: `marginal_heat[0,1]` 폐기 → 06 risk-owned `provisional_risk_cash` + `project_heat` cash `HeatBudget` 비교. 미등록 cluster fail-closed, SELECT/DEFER/FLAT 로직 유지. Runtime composition은 Stage 3 통합 소관. (06 R4′ 쌍)
- [ ] **G9 2-leg blended worst-fill RR/atr_floor 재계산**: geometry(legs+allocation 기보유). blended 관례(allocation-가중 평단 vs leg별 최악 합)는 구현 시 명세 확정.
- [ ] **G10 trendline log-tolerance drift 정정**. (S3-3)

### 미확인
CalibrationStore/CellKey = 09 E5c에서 구현·05→09→06 생산경로 배선 완료. snapshot ATR 필드 = 런타임 dict라 정적 확정 불가(probe). G9 blended 관례 명세.

## G11 — 구조 좌표의 관리 판단구역 handoff (대표님 2026-07-26, 완료)

- 04는 주문 액션을 선언하지 않는다. 기존 `ExitPolicy(thesis_kind, style, runner_fraction,
  structural_ceiling)`와 `InvalidationSpec(boundary, noise_buffer)`만 판단에 필요한 전략·좌표 계약이다.
- target 판단면은 LONG=`structural_ceiling.low`, SHORT=`structural_ceiling.high`(진입에서 가까운 면).
- invalidation 판단면은 LONG=`boundary + noise_buffer`, SHORT=`boundary - noise_buffer`; 반드시 hard
  boundary와 entry 사이에 있을 때만 08에 전달하고, malformed/결측이면 soft 판단만 abstain한다.
- hard invalidation boundary와 resting SL은 그대로 유지한다. 04에서 HOLD/PARTIAL/ADD 또는 broker 경로를
  만들지 않는다.
- 별도 전략별 zone 파일/env 토글 없이 18개 weapon의 기존 선언을 공통 계약으로 소비한다.
- [x] `materializer -> ExitPolicy.structural_ceiling`과
  `app._assemble_frame -> PositionSnapshot.invalidation_judgment_price` 생산자를 실제 배선했다.
- [x] `manage/zone_facts.py`가 LONG/SHORT 대칭·결측/malformed abstain으로 두 좌표를 사실화하며,
  주문·broker import는 없다.
- [x] 검증·적대검수 증거: [`session_20260726_tp_sl_judgment_zone_and_cost_floor.md`](../../pipeline/results/session_20260726_tp_sl_judgment_zone_and_cost_floor.md).

## 2026-09-10 — 거래 근거 보존·비용 단위 일관성

- [x] DantaRang 원천10편의 추세/자리/무효화/계획 분할을 기존 공통 계약에 대조했다. 별도 채널 전용
  전략을 만들지 않는다. `scenario_store.apply_leg_event`의 새 intent CAS에서 원래 후보·트리거
  스냅샷을 불변 보존하고, 정리·재시작 뒤 Desk 거래 ID로 조회한다. 기존 과거 원본의 사후 백필은 없다.
- [x] 조사에서 `OpportunityArbiter._rank`는 승인 R로 비용을 환산하지만 graduated 선택 판정은
  생산 R를 그대로 쓰는 불일치를 확인했다. 같은 비용 환산 메서드를 두 소비자가 사용하도록 수정한다.
  반례: 비용 quote4 / 승인 R20 = 0.2R인데 생산 R10의 0.4R로 판정하면 gross LCB0.3의 부호가 뒤집힌다.
  반대 방향과 동일 분모·분모 미기록도 검증한다. 위험 예산·시나리오 조건·주문 경로는 기존 계약이다.
  검증 = `test_edge_arbiter.py`, `test_arbiter_universe.py`, `test_opportunity_gate.py` + 작성자 외 검수.
  공통 환산 적용 후80통과, 최종 엔진 전체7298통과/1skip.
  [보존·조회·실측 통합 증거](../../pipeline/results/session_20260910_decision_evidence_desk.md).
