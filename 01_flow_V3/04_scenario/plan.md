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
> 구현 위치: `00_auto_trade/src/auto_trade/setup/`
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
00_auto_trade/src/auto_trade/setup/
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
PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade/setup
PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade/market_data tests/auto_trade/structure tests/auto_trade/strategies tests/auto_trade/setup
python3 -m compileall -q 00_auto_trade/src/auto_trade
rg -n "qty|notional|leverage|broker|submit|filled_legs|remaining_budget|os.getenv" 00_auto_trade/src/auto_trade/setup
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

## 2026-09-11 — 가격 도면과 실행 의미 동일성

- [x] `scenario_store`가 geometry와 별도로 blueprint 버전·typed thesis 조건·leg 실패 정책·배분 선언의 의미 지문을 비교한다. pristine 형제의 의미 변경은 기존 supersede 경로에 연결하며, 같은 ID의 의미 충돌은 거부한다. 참고 문구·관측 갱신은 대기창을 초기화하지 않는다.
- [x] 진행 레그·부분체결 상태·READY intent·손상된 형제 보존을 기존 write transaction에서 검증했다. 저장소100통과 및 작성자 외 안전 검수; 전체 통합 결과는 [1차 구현 결과](../../pipeline/results/session_20260911_algorithm_improvements.md)가 소유한다.
- [x] 이 지문 자체를 새 intent 토큰으로 승격하는 초기 제안은 대체했다. 아래 원 episode 최초 철회와 기존 identity를 재사용해 발행·집행 권한을 결속했다. 전 전략 지속 전제·FVG/coverage 재평가 완성은 잔여다.

### 09-11 후속 — 실행 선언 철회를 기존 진입 episode에 결속 (구현·검증 완료)

같은 owner·side·v4 geometry에서 실행 선언이 바뀌면, 진행 중 원본 candidate/intent를 보존하면서
그 episode의 **미체결 ENTRY 권한**을 철회한다. 참고 문구·관측 frame·cursor 전진은 철회가 아니다.
기존 `scenario_id → intent.payload_digest → approval → execution_order_facts`가 원본을 식별하므로
새 intent/approval 토큰이나 평행 주문 경로를 만들지 않는다. 최초 철회 사실은 기존 main_db에
원본·제시된 후보 JSON과 의미 지문·물리 지식 시각을 보존한다. 동일 episode는 원래 선언이 다시
제시돼도 권한을 복원하지 않으며, 별도의 새 episode와 이미 체결된 부분의 관리 정책은 유지한다.

- 생산: `write_candidate`의 READY/progress 보호 분기에서 실제 같은 geometry 선언 변경을 기록한다.
  원본보다 오래된 후보·같은 blueprint의 낮은 버전은 새 철회 근거로 삼지 않는다. 불변 원본은 덮지 않는다.
- 시점: source COMMIT 후 write fence로 seal한다. 중간 실패는 unsealed로 남기고 재시작 시 현재
  knowledge clock으로 복구한다. guard는 현재 주문 행동의 권한 검사이며 역사/학습 분석 소비를
  새로 연결한 것이 아니다. 철회 row가 있는데 미봉인이면 unsealed, decision clock이 recorded/visible
  이전이면 clock-stale로 신규 권한을 거절한다. 미래 row를 cutoff로 숨겨 과거 주문을 허용하지 않는다.
- 소비: 최초 철회→intent CAS/prepare/claim/passive accept/taker-fill을 같은 DB의 각 write transaction에
  결속했다. pre-intent는 `RISK_DENIED`로 종결하고 구조 무효화 사실을 만들지 않는다. accepted maker는
  durable acceptance 복구·부분체결 대사·STOP 보호를 먼저 수행한 뒤 현재 취소 cutoff를 고정하며,
  그 시각까지 tape coverage가 확인된 뒤 잔여만 정산한다. 손상 metadata도 신규 권한을 허용하지 않는다.
- 검증: TEMP SQLite·fake clock/book/tape로 이전 선언의 prepare/claim/accept/fill 경합, 부분체결과
  늦은 tape·취소 cutoff·재시작·ABA·새 episode 격리·관측만 변경·legacy 원본 보존을 검사한다.
  기존 `tests/auto_trade/storage/test_scenario_store.py`, `app/test_entry_execution.py`,
  `app/test_passive_entry_lifecycle.py` 및 효과 저장소·위험·집행 회귀의 실제 출력으로 판정한다.

최종 **엔진7830 passed/1 skipped·소비자347 passed**, 663파일 각 실행 전후·실행 간 동일이다.
accept→NEW 크래시와 철회 metadata 손상의 두 S1은 R2 반례 보완·독립 재검수로 종결했다.
[구현·검수·검증](../../pipeline/results/session_20260911_algorithm_continuation_bundle/semantic_execution/results.md).
초기 [코드 지도](../../pipeline/results/session_20260911_algorithm_continuation_bundle/semantic_execution_mapping.md)의
토큰·카운터 제안은 [설계 반증](../../pipeline/results/session_20260911_algorithm_continuation_bundle/semantic_execution_design_refute.md)으로
대체됐다. ADD·기체결 관리 정책은 유지하며 전 술어/FVG 지속 유효성이나 전체 목표의 완료는 아니다.


<a id="dx03"></a>
## 2026-09-11 DX03 동시 시나리오와 전략 의견

09-13 leg 사건의 물리적 가시성 보완 착수: `scenario_store.py`의 birth, `apply_leg_event`,
intent outcome/expiry CAS는 runtime/revision을 저장하지만 no-intent 사건의 원 write/seal 증명이 없다.
U1 reader는 이 경우 terminal rung 재개를 거부하고 origin을 보존한다. 실제 `last_occurred_at`은 사건 시각이므로
이를 receipt로 소급 사용하지 않는다. 같은 기존 store/transaction에 exact scenario·leg·revision별 원 runtime
및 물리 write/seal 근거를 기록하고, 모든 runtime writer와 복구를 같은 계약으로 연결한다.
기존 과거 행에는 새 receipt를 채우지 않으며 legacy/unsealed/future/corrupt는 미확인으로 남긴다.
validation-only cursor CAS는 runtime의 새 사건을 만들지 않는다. W가 source/tests, B가 U1 소비자를 소유한다.
birth/no-intent 무효화/expiry, CAS 패배·중복, seal 실패·재기동, 시계 역행·legacy·원문 변경을 임시 DB로 검증한다.
근거는 [U1 인수](../../pipeline/results/session_20260911_desk_exposure_execution_bundle/campaign_dispatch_results.md)의
terminal rung 경계이며, 전 전략 전제 검토 전체 완료와 구분한다.

> 구현 진행 중. scan/store/Desk 연결·동시3가설·원 TTL·신규 closed setup·수신 실패 중 expiry를 검증했다.
> 지속 전략 전제와 실제 물리 상태 번역은 잔여다. [증거](../../pipeline/results/session_20260911_desk_exposure_execution.md).
> DOCX §5~6/부록 A를 기존 시나리오 생애에 흡수하며 별도 전략/주문 엔진을 만들지 않는다.

**Files:** `00_auto_trade/src/auto_trade/setup/models.py`, `scenario/materializer.py:329`,
`scenario/arbiter.py`, `strategy/models.py:207`, `app/scan.py:1314`, `infra/scenario_store.py`.
기존 `StrategyOpinion → ScenarioCandidate → ThesisPlan` 및 `LegSpec/AllocationPlan`을 재사용한다.
검증: `tests/auto_trade/setup/test_materializer.py`, `test_models_geometry.py`,
`test_arbiter_universe.py`, `tests/auto_trade/entry/test_watcher.py`, 신규 `tests/auto_trade/setup/test_hypothesis_set.py`.

**Interface proposal:** 기존 `scenario/models.py`에 `ScenarioHypothesis`(id, kind, side, horizon,
weight, state, created_at, expires_at, invalidation_refs, evidence_refs, source_state_digest,
policy_version)를 추가한다. kind는 continuation/countertrend/reversal/range, state는
watching/active/triggerable/completed/invalid/expired다. 기존 물리 leg의 runtime state와 별개이며
동일 의미를 번역하는 표를 `infra/scenario_store.py` serializer 옆 테스트에 고정한다.

신규 순수 함수 signature는 `build_hypothesis_set(state: MarketEvidenceState, opinions: tuple[StrategyOpinion, ...], *, previous: tuple[ScenarioHypothesis, ...], decision_at: datetime) -> tuple[ScenarioHypothesis, ...]`이며 `scenario/materializer.py`가 소유한다.
app 조립이 기존 scenario store의 previous를 전달한다(최초는 빈 tuple). 동일 episode의 생성·만료시각을
매 호출마다 새로 만들지 않는다. 04가 `decision_at>=expires_at`인 가설을 expired로 바꾸고,
`hypothesis_id/expires_at/decision_at/previous_digest/next_digest/reason=scenario_expired` 사건을 저장한다.
사건 정체성은 hypothesis·원 만료경계·상태 전이로 고정하며 수신/폴링 횟수로 늘리지 않는다.
00 app/Desk가 DX02 source 변화와 이 시나리오 사건을 합친다. Observe 함수에 시나리오 입력을 역주입하지 않는다.
이 가설 TTL 계약은 기존 물리 leg/outbox의 취소·철회·체결 유효시각 계약을 변경하지 않는다.
유효 의견의 기존 독립 evidence 그룹별 support를 합산하되 같은 그룹을 중복 제거한 뒤
`weight_i = nonnegative_support_i / sum(nonnegative_support)`로 정규화한다.
총 support=0 또는 필수 근거 미확인은 weight=None이며 균등확률을 발명하지 않는다.
점수의 인과적 정규화는 DX02 정책 버전을
그대로 소비한다. 다중 라벨 가설은 상호배타 확률이 아니며 range에도 명확한 기간·구조 정의를 둔다.
시나리오별 발화 가능성은 정의된 구조/필수 근거/TTL로 판단한다. 문서 예시처럼 낮은 연속 점수로
새로운 enable/disable membership gate를 만들지 않는다. HTF bias는 이미 S07이 조건부 배분 입력으로
사용하므로 과거 '하락이면 롱 금지' 경로를 복구하지 않는다.

- [ ] 1. 동시에 숏 continuation·롱 countertrend·롱 reversal 후보가 존재하는 fixture를 작성한다.
  4H 하락/15m 반등을 다수결로 숏 하나에 축약하면 실패해야 한다.
- [ ] 2. 가설과 원본 candidate/strategy ID를 연결하고 ThesisPlan.evidence_refs·disqualifiers로 배선한다.
  매번 새 시나리오 ID를 발급하지 말고 현재 episode/digest/revision 계약을 따른다.
- [ ] 3. activation/maintain/transition 판단은 구조 사건과 서로 다른 evidence revision을 소비한다.
  무효화/expiry는 hysteresis와 무관하게 처리하고 종료된 episode를 자동 부활시키지 않는다.
- [ ] 4. 지속 FVG/L1/L2 및 전 전략의 계속 유효한 전제 검사를 기존 watcher/invalidation 경로에서 수행한다.
  새로운 가설 분류가 기존 전략별 broker 호출이나 전용 env 분기를 만들지 않았는지 호출 그래프로 확인한다.
- [ ] 5. source state digest·가설 이동 원인·TTL·현재 도면과 최초 선언을 원장/Desk에 함께 제공한다.

필수 assertion: 유효 weight 총합≈1(미확인 집합은 None), 동일 입력·decision 시각의 재생 결과 동일,
만료 직전/정확/직후, 늦은 반대 근거, 동일 source 반복, 생성 후 FVG 침범, 선행 declaration 철회.

```powershell
.venv/Scripts/python.exe -m pytest -q tests/auto_trade/setup tests/auto_trade/entry tests/auto_trade/app/test_watch.py tests/auto_trade/strategies/weapons/test_l1_fvg_evaluators.py tests/auto_trade/strategies/weapons/test_l2_naked_poc_evaluators.py
```

<a id="dx04"></a>
## 2026-09-11 DX04 TradeCampaign과 레이어 관계

진행: 기존 effect prepare/fill transaction·campaign/layer 관계·실제 평단 선택청산·재시작을 검증했다.
관련147검증과 후속 exact-parent/version 소비자 테스트 근거는 [실행 결과](../../pipeline/results/session_20260911_desk_exposure_execution.md).
DX05의 B/L 영속·승인 상한 및 목표 소비 통합은 아직 잔여다.

**Problem:** 현재 LEG1/LEG2/ADD·포지션·관리 생애는 존재한다. DOCX의 캠페인은 이를 묶는 지속 목표와
손익 귀속 단위다. 기존 `learn/trials.py:132 Campaign`은 연구 holdout campaign이므로 재사용/개명하지 않는다.

**Files:** `scenario/models.py`, `infra/scenario_store.py:385` candidate serializer,
`entry/models.py:84`, `execute/models.py:170` PositionRef/:255 ApprovedOrder,
`infra/effect_store.py:621` position identity, `manage/models.py` 및 `manage/journal.py`.
공용 model/store 수정은 lead 단일 작성자. Entry·Execute 소비 변경은 각각 소유 plan의 DX04 절을 따른다.

**신규 공통 관계:**

```python
@dataclass(frozen=True)
class TradeCampaignSpec:  # scenario/models.py
    trade_campaign_id: str
    symbol: str
    thesis_root_id: str
    opened_at: datetime
    initial_risk_budget_cash: float
    budget_policy_version: str
    source_state_digest: str

@dataclass(frozen=True)
class InventoryLayerRef:  # scenario/models.py
    trade_campaign_id: str
    layer_id: str
    planned_leg_id: str
    parent_position_id: str | None
    entry_role: str  # scout/confirmation/conviction; LEG1/LEG2/ADD와 독립 역할
    evidence_digest: str
```

- campaign ID는 최초 thesis root+생성 사건에 결속하며 refresh/partial fill/restart 때 유지한다.
  같은 심볼이라는 이유로 다른 전략·thesis·기간의 포지션을 합치지 않는다. 하나의 primary campaign은
  해당 thesis 생애를 소유하고 hedge는 상대 campaign/position에 대한 명시 관계로 보존한다.
- 기존 position/order/intent ID는 바꾸지 않는다. ADD는 지정 부모의 수량을 늘리는 실제 행동을 유지하고,
  레이어는 그 체결의 귀속 slice로 기록한다. 새 3개 position을 임의로 만들어 ADD 전제를 깨지 않는다.
- 이미 존재하는 여러 LEG 포지션은 각 parent_position_id로 구분한다. `risk/management.py:260`의
  `len(same_symbol_side)==1` 전제는 단순 삭제하지 않고 **position_id 일치·수량·버전·방향 검증**으로
  일반화한다(DX05). 부모를 증명할 수 없는 legacy 요청은 fail-closed로 유지한다.
- 기본 부분청산 귀속은 동일 부모의 살아 있는 레이어 수량 비례, rounding 잔여는 고정 layer_id 순으로
  처리한다. 역할 선택 청산은 별도 요청에 `layer_id`가 명시될 때만 해당 수량 안에서 가능하다.
  선택은 수량 귀속이며 물리 원장의 평단 회계를 바꾸지 않는다. 실제 realized pnl/fee/funding/초기위험
  증분은 부모 fill 원장이 산출한 금액을 닫힌 수량 귀속대로 배분하고 rounding 잔차도 함께 보존한다.
  예: 1@100+1@200의 부모 평단150에서180에1을 닫으면 실제 gross pnl은30이다.
  첫 레이어를 선택했다고80으로 기록하지 않는다. 원 진입가 기준80은 별도 `analytical_origin_pnl`로만
  비교할 수 있으며 실제 cash/net_R 합계에 포함하지 않는다. 남은 레이어의 실제 회계 원가는 부모 잔여
  blended basis와 대사하고 최초 체결가 기록은 변경하지 않는다.
  위험 분모·진입비용·funding은 기존 `effect_store.py:10028`의 잔여량 비례 배분을 그대로 소비한다.
  layer 선택과 별개로 이미 실현분에 배분된 초기위험+아직 미배분된 초기위험=실제 증가 fill의 초기위험합이다.
- 20/30/50·3레이어 고정은 예시다. 기존 AllocationPlan과 risk 승인 수량을 따른다.
  ENTRY role, lifecycle stage(SEED/PROOF 등), confidence를 동일 enum으로 합치지 않는다.
- 미이관 legacy 행은 `trade_campaign_id=None, provenance=legacy_unattributed`로 표시한다.
  소급 grouping은 원래 관계를 증명할 때만 별도 migration receipt로 남긴다.

- [ ] 1. 첫 부분체결·추가체결·ADD·부분청산·재시작 fixture에서 기존 position identity 불변을 잠근다.
- [ ] 2. `infra/effect_store.py`의 기존 체결 transaction에 append-only campaign/layer fill 관계를 추가한다.
  fill ID unique + raw digest 충돌 검사; 같은 체결 재처리는 수량/예산을 다시 가산하지 않는다.
- [ ] 3. scenario→intent→approval→order→fill→journal에 동일 관계를 전달한다.
  `infra/scenario_store.py`에서 구 schema를 읽고 새 schema로 왕복하며 의미 digest 변경을 version으로 명시한다.
- [ ] 4. fresh DB 및 기존 fixture 복사 DB에서 migration/close/reopen/crash recovery를 검증한다.
  prepare만 성공·fill 실패인 경우 레이어를 체결 완료로 만들지 않는다.
- [ ] 5. 부모별·캠페인별 수량/실현손익/수수료/펀딩/위험원금 합을 기존 원장과 대사한다.

```python
# 신규 테스트 fixture의 보존식(각 항은 저장된 실제 체결로 산출).
assert sum(layer.open_qty for layer in parent_layers) == parent.open_qty
assert sum(layer.fee_cash for layer in campaign_layers) == campaign.actual_fee_cash
assert len({fill.fill_id for fill in recorded_fills}) == len(recorded_fills)
```

신규 테스트: `tests/auto_trade/storage/test_trade_campaign_ledger.py`.
```powershell
.venv/Scripts/python.exe -m pytest -q tests/auto_trade/storage/test_scenario_store.py tests/auto_trade/storage/test_effect_store.py tests/auto_trade/app/test_manage_add_execution.py tests/auto_trade/research/learn/test_attribution.py tests/auto_trade/research/learn/test_attribution_isolation.py
```
Expected: 기존 거래·연구 campaign의 의미 보존, 중복 체결/교차 부모 귀속 반례 차단. production migration 실행은 DX09에서 처리한다.
