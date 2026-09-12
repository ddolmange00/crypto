---
type: research
status: active
updated: 2026-07-16
component: 04_scenario
tags: [crypto, flow_v3, scenario, blueprint, sl-tp]
authority: implementation research
---

# 04_scenario 자료조사

> 조사일: 2026-07-16
> 범위: V3 00~04 계약, `trade/strategy/scenario/**`, `trade/entry/thesis_builder.py`, 관련 테스트, execution/labeling/portfolio 연구.
> 목표: 전략별 고유 Blueprint가 02 구조 좌표와 03 Opinion을 하나의 불변 매매 도면으로 materialize하고, 비용후 edge와 portfolio 충돌까지 평가한 뒤 명시적으로 선택 또는 flat한다.

## 1. 결론

04는 generic scenario factory가 아니다. 정확한 구조는 다음과 같다.

```text
StrategySpec 1:1 ScenarioBlueprint
  -> materialize(Opinion, LevelBook, Snapshot)
  -> immutable ScenarioCandidate
  -> ExecutionFeasibility(cost distribution + capacity)
  -> EdgeEstimate(net_R distribution + LCB)
  -> OpportunityArbiter
       SELECT_ONE | SELECT_SET | DEFER | FLAT
  -> structured ThesisPlan
  -> 05 event matching
```

Scenario는 “주문하라”가 아니라 “이 구조 사건이 발생하면 어떤 진입 band와 무효화·payoff가 논리적으로 일관되는가”를 기록한다. 공격성은 grade에 큰 leverage를 붙이는 것이 아니라, worst-fill에서도 비용후 edge LCB가 양수이고 capacity가 충분한 후보를 portfolio 제약 안에서 집중 선택하는 데서 나온다.

## 2. 로컬 구현에서 확인한 사실

### 2.1 하베스트 가능한 자산

- legacy `ZoneScenario`에는 identity, 일부 band/SL/TP/invalidation, 상태 필드가 있다.
- `entry_band.py`, `invalidation.py`, confirm 관련 코드에는 band 방향 검증과 구조 조건 primitive가 일부 존재한다.
- queue/fire 테스트에는 scenario ID, TTL, leg 예약, 실제 signal 소유권 관련 회귀 사례가 축적돼 있다.
- `trade/entry/thesis_builder.py`에는 evidence/disqualifier/eligibility를 묶는 구조화 Thesis 아이디어가 있다.

### 2.2 확인된 핵심 결함

- `strategy_builder_map.py`는 1:1이 아니라 여러 allowed family를 허용하고 unknown을 fail-open한다.
- 알 수 없는 scenario type을 mean-reversion으로 보내는 fallback이 있다.
- strategy_id가 없어도 scenario를 만드는 legacy 테스트가 존재한다.
- Goal과 legacy 모델이 불변 plan과 `ENTER_1/filled_legs/remaining_budget` 같은 mutable runtime을 섞는다.
- leg2 fraction을 계산한 뒤 전역 clamp가 다시 크게 만드는 상충 경로가 있다.
- 04 Goal의 문자열 thesis는 evidence와 disqualifier provenance를 보존하지 못한다.
- `EdgeEstimate`, `ExecutionFeasibility`, `OpportunityArbiter`는 inspected production scope에 구현이 없다.
- 03 grade가 04/06 size·leverage로 직접 연결돼, 경제적 edge가 아닌 다중 신호 강도가 큰 위험의 키가 된다.
- long/short를 단순 mirror하는 조항과 일부 long-only lock이 공존한다.
- Observe/LevelBook의 degraded/transition/shock 상태가 scenario 행동으로 닫히지 않는다.

## 3. 외부 자료에서 채택한 원리

### 3.1 비용·impact는 사후 차감이 아니다

Almgren-Chriss 계열 execution 연구는 거래 규모와 속도가 impact·risk와 결합된다고 본다. 고정 5bps처럼 비용을 사후에 빼는 방식은 공격적 notional에서 capacity를 과대평가한다. 04의 후보 비교 전 `ExecutionFeasibility`가 spread, depth, participation, impact, latency, fill distribution을 조건부 분포로 제공해야 한다.

- Almgren and Chriss, Optimal Execution of Portfolio Transactions.
- 최신 path-dependent execution 연구는 신호 경로와 impact/inventory를 함께 다루지만, 현재 V3에는 복잡한 최적제어 모델이 아니라 interface와 replayable cost model만 채택한다.

### 3.2 path가 결과를 결정한다

Triple-barrier 계열 방법의 유용한 핵심은 endpoint return이 아니라 TP/SL/time 중 무엇이 먼저 발생했는지를 분리하는 것이다. 이를 prediction 알고리즘으로 가져오지 않고, scenario의 payoff/invalidation/TTL과 09 outcome attribution이 같은 사건 정의를 공유하는 데 사용한다.

### 3.3 competing opportunity는 portfolio 문제다

동일 symbol 반대 방향, 상관된 여러 alt, 같은 liquidity pool을 먹는 후보는 각각 양의 edge여도 동시에 선택할 수 없다. Arbiter는 개별 score 정렬기가 아니라 marginal heat, correlation cluster, capacity reservation, thesis duplication을 원자적으로 비교해야 한다.

### 3.4 공개 코드·소셜 처분

GitHub 검색에서 scenario ID와 order ID를 연결하는 예시는 있었지만 검증된 geometry/edge/arbiter 표준은 찾지 못했다. 최신 AI trading 자료의 높은 성과 주장은 재현·multiple-testing 근거가 부족해 수치나 모델을 채택하지 않는다.

## 4. 타입 계약

### 4.1 ScenarioBlueprint

```text
ScenarioBlueprint
  blueprint_id, version, owner_strategy_id
  supported_sides
  anchor_contract(all_of, one_of)
  allowed_market_conditions
  geometry_policy_id
  invalidation_policy_id
  payoff_policy_id
  allocation_policy_id
```

- StrategySpec과 exact 1:1.
- long/short policy는 같은 함수의 부호 반전이 아니라 side별 명시 계약.
- unknown strategy/blueprint/archetype/anchor는 `ScenarioRejection`; generic fallback 금지.
- `all_of`는 mandatory anchor 전체, `one_of`는 alternative anchor 중 하나 이상을 요구한다. 02 LevelBook의
  구조 level kind와 03 strategy-owned typed micro-anchor kind를 같은 availability set에서 검사하되, 실제
  geometry는 Blueprint가 exact anchor ID/owner/role/band를 다시 resolve해야 한다.

#### 구현 상태 (2026-07-16)

`AnchorContract`와 materializer 선행 검증은 구현됐다. FVG, pattern neckline처럼 LevelBook 밖 좌표도 causal
`MicroAnchor`로 contract를 충족할 수 있고, stale/conflicting anchor는 03에서 abstain한다. 파일럿 3개는 기존
swing Level ID를 exact consume하며, 첫 후속 `L1_FVG_RECLAIM_DAY_V1`은 exact FVG micro-anchor band를 entry와
invalidation provenance로 사용한다. long target은 `target.lo > entry.high`, short target은
`target.hi < entry.low`인 LevelBook 구조만 선택해 band overlap을 fail-closed한다. 다른 micro-anchor 전략의 실제
Blueprint는 아직 구현되지 않았으므로 L1 완료를 전체 anchor family 완성으로 간주하지 않는다.

L1 detector가 이미 폐쇄봉 midpoint reclaim을 증명하므로 Blueprint가 같은 reclaim을 미래 사건으로 다시
기다리지 않는다. `fvg_reclaim_entry_window`에서 05가 anchor freshness와 현재 mark의 FVG band 내 잔존을
재검증하는 immediate-after-close intent다. 05는 동일 decision/leg에 exactly-once intent만 내야 하며 가격이
band를 이탈했거나 anchor가 stale이면 fire하지 않는다. 이 watcher/idempotency 테스트는 05 handoff 잔여다.

L3는 detector의 bounce close를 즉시 추격하지 않는다. `TrendlineGeometry.value_at(projected_index + 1)`로
다음 봉의 동적 좌표를 계산하고 tolerance band 재접촉 후 방향성 closed rejection을 요구한다. 손절은 그 다음
projection의 반대편 `ATR × invalidation_buffer`이며 target은 entry band와 완전히 분리된 다음 수평 구조만
선택한다. Scenario digest는 anchor ID뿐 아니라 next index/projected value/target/buffer를 묶는다. 05는 매
봉마다 저장된 slope/intercept로 새 projection을 임의 연장해서는 안 되고, Blueprint revision이 명시한
projection/window 안에서만 fire해야 한다. 더 긴 대기에는 새 Scenario revision이 필요하다.

L2는 reversal entry band와 untouched POC target band를 분리한다. long은 entry 전체가 POC band 아래,
short은 위여야 하며 TP1은 exact profile POC band다. SL은 M15 reversal 구조 extreme 또는 기존 LevelBook
구조 뒤에만 둘 수 있고 legacy `ATR*0.6`을 복사하지 않는다. TP2는 POC 너머 실제 다음 구조가 있을 때만
생성하며 `entry±2R` 좌표를 만들지 않는다. candidate digest는 profile ID/config/session/touch watermark를
묶고, POC가 touched/unknown/expired 또는 entry와 overlap이면 typed reject한다.

Blueprint TTL은 NPOC fact 만료가 아니라 그 NPOC를 향한 **현재 M15 반전 setup TTL**을 따른다. 따라서 15분이
지난 Scenario를 같은 profile ID라는 이유로 연장하지 않는다. NPOC가 여전히 untouched여도 이후 진입은 03이
새 폐쇄 반전봉에서 새 detection을 만들고 04가 새 digest/revision을 materialize한 경우에만 가능하다.

POC target anchor의 `LevelRole.NODE`는 방향 편향이 아니라 중립 auction 좌표라는 뜻이다. entry
`AnchorBand.mid`는 closed reversal의 confirmation close이며 Blueprint는 low/high의 실제 body 범위와 이
reference를 그대로 보존한다.

L4 S7는 동결된 pre-trigger Bollinger envelope를 target/극단 구조로 사용한다. 1차는 closed rejection body,
2차는 outer band와 rejection extreme 사이의 유한 deeper pocket만 허용한다. long 손절은 rejection low 아래
prior ATR buffer, short는 high 위 mirror이며, TP1은 exact frozen mid-band다. 고정 `entry±1.5R/2.5R` TP는
만들지 않는다. entry/leg2/target 순서가 뒤집히거나 pocket 폭이 0이면 typed reject한다. 6분 setup TTL이
끝나면 Scenario를 연장하지 않고 새 M3 rejection에서 새 revision을 요구한다. spread/depth/impact가 mean까지
남은 gross distance를 먹으면 04 `ExecutionFeasibility + EdgeEstimate`가 FLAT으로 보내야 한다.

BM1 S6는 발화 종가에서 market chase하지 않는다. `IMPULSE_ORIGIN`은 trigger 직전 폐쇄 3봉의 base,
`IMPULSE_LEG`는 side별 origin boundary에서 confirmation close까지의 확장, `PRIOR_STOP`은 origin extreme 뒤
0.25 prior-ATR buffer, `MEASURED_MOVE`는 origin extreme부터 confirmation close까지의 full impulse를 한 번 연장한
좌표다. Blueprint는 impulse leg의 25~40% shallow retrace band 하나만 만들고 source 이후 새 closed M15가
touch 후 유리한 방향으로 reclaim해야 05가 arm한다. same source bar 재사용은 금지한다.

allocation은 leg1 100%, add reserve 0%다. 이는 큰 시장가 추격이 아니라 단일 bounded retrace에 집중한다는
뜻이며 size authority는 여전히 06이다. TP1에서 70%를 정리하고 30%는 impulse structure와 trend가 유지될 때만
runner로 남긴다. origin-buffer invalidation과 measured target 사이 gross geometry가 1R 미만이면 reject한다.
이 1R은 비용후 edge 판정이 아니라 명백히 열악한 도면을 거르는 초기 geometry floor다. spread/impact/fill/
funding을 반영한 `net_R_lcb > 0` 없이는 이후 arbiter가 FLAT으로 보내야 한다.

legacy `_build_impulse`의 MR fallback, default-off env, short lock, mark 기반 shallow limit, generic scale-in은
이식하지 않는다. BM1은 `BM1_MOMENTUM_BURST_SCALP_V1` 외 어떤 builder도 선택할 수 없고, origin/leg/stop/
projection 중 하나라도 없거나 stale/overlay이면 typed reject/defer한다.

### 4.2 Immutable geometry

```text
PriceBand(low, high, reference)
TriggerSpec(event, confirmation, max_wait)
LegSpec(role, anchor_id, band, trigger, allocation_frac, on_fail)
InvalidationSpec(anchor_id, boundary, observation_rule, noise_buffer)
PayoffPlan(targets, runner_policy, time_exit)
AllocationPlan(leg fractions, add reserve, reason)
ScenarioCandidate(identity, inputs, legs, invalidation, payoff, thesis_plan)
```

금지 필드: risk_cash, qty, notional, leverage, broker, order ID, fill state, remaining budget.

### 4.3 Structured ThesisPlan

```text
ThesisPlan
  thesis_id, decision_id
  claim
  evidence_refs
  disqualifiers
  eligibility_conditions
  geometry_refs
  expected_path
  invalidation_ref
```

05가 실제 fire 시점 facts와 결합해 immutable Thesis를 만들며 06은 그 Thesis/decision ID에 approval을 바인딩한다.

### 4.4 ExecutionFeasibility

```text
ExecutionFeasibility
  scenario_id, as_of, liquidity_state
  spread_R
  expected_impact_R, impact_tail_R
  fill_probability, adverse_selection_R
  participation_cap
  depth_capacity_notional
  latency_budget_ms
  gap_through_R, cancel_risk
  quality, provenance
```

### 4.5 EdgeEstimate

```text
EdgeEstimate
  strategy_id, scenario_id, regime, side, liquidity_state
  n_eff
  gross_R_mean
  cost_R
  funding_R
  net_R_mean
  net_R_lcb
  capacity_notional
  calibrated_at, model_version, provenance
```

`net_R_lcb <= 0`, stale/NaN/insufficient evidence는 SELECT 불가. 어떤 결과도 mainnet 승격 근거가 아니다.

### 4.6 OpportunityArbiter

입력 후보 전체를 한 snapshot revision에서 원자적으로 평가한다.

- 같은 symbol 반대 방향: 둘 다 선택 금지.
- 같은 thesis/anchor 중복: 가장 보수적인 net edge/capacity 후보만 선택.
- correlation cluster와 portfolio heat: 06 reservation 전에 provisional reservation.
- shared depth/capacity: SELECT_SET의 총 participation이 capacity를 넘지 않음.
- stable tie-break: `net_lcb`, capacity-adjusted utility, scenario ID.
- 출력: `SELECT_ONE`, `SELECT_SET`, `DEFER`, `FLAT`.

`FLAT`은 신규 노출 없음이며 기존 position 청산이나 ACTIVE plan 삭제를 뜻하지 않는다.

## 5. 상태와 idempotency

ScenarioCandidate는 불변이다. 04의 lifecycle은 후보 문서 상태만 가진다.

```text
CANDIDATE -> ACTIVE | DEFERRED | REJECTED
ACTIVE -> INVALIDATED | EXPIRED | SUPERSEDED
```

`ENTER_1/FILLED/MANAGE`는 05/07/08 상태다. 같은 input digest는 같은 scenario ID와 byte-identical 결과를 낸다. stale revision은 거부하고, 빈 scan은 기존 ACTIVE scenario를 지우지 않는다.

## 6. 시장상태 정책

| 상태 | 04 행동 |
|---|---|
| DATA_DEGRADED / EXCHANGE_DEGRADED | 신규 materialize 또는 activation DEFER |
| UNKNOWN regime + 필수 evidence 결측 | DEFER/REJECT, fallback 없음 |
| TRANSITION | transition을 명시 지원하는 Blueprint만 candidate |
| VOL_SHOCK | shock Blueprint 또는 protective-only 경로 외 신규 도면 DEFER |
| LIQUIDITY_DROUGHT | feasibility capacity가 0이면 FLAT |
| LIQUIDATION_CASCADE | observed evidence만 사용, projected cluster 단독 anchor 금지 |
| CONTAGION / EVENT_WINDOW | Blueprint 허용 정책과 edge cell 없으면 DEFER |

진입 전 상태 정책과 보유 position 관리 정책은 분리한다.

## 7. 기존 파일 처분

| 자산 | V3 조치 |
|---|---|
| `scenario/types.py` | identity/enum 참고, 불변 V3 model로 교체 |
| `strategy_builder_map.py` | exact Blueprint registry로 교체 후 삭제 |
| `zone_scenario.py` | family generic geometry 폐기, 검증 primitive만 이식 |
| `entry_band.py` | PriceBand validator로 하베스트 |
| `invalidation.py` | typed InvalidationSpec primitive로 하베스트 |
| `policy.py` | Blueprint별 정책으로 분해 |
| `queue.py`, `fire.py` | 05 runtime/fire로 이관 |
| `pipeline.py` | materialize/05/07로 분해 후 삭제 |
| `lifecycle_ensure.py` | 04 document lifecycle과 05 runtime lifecycle로 분리 |
| `entry/thesis_builder.py` | ThesisPlan/Thesis boundary로 교체 후 삭제 |
| `tests/test_auto_trade_scenario_families.py` | 03 Opinion에 가격을 넣고 generic family builder를 요구하므로 V3 계약 테스트로 교체 |

## 8. 검증 질문

1. exact Blueprint 외 다른 builder로 우회할 수 있는가?
2. 모든 좌표가 02 Level ID 또는 명시된 strategy-owned micro anchor를 추적하는가?
3. worst-fill blended entry에서도 SL/TP 순서와 planned net RR이 유효한가?
4. 같은 input digest가 동일 output을 만드는가?
5. cost/impact로 후보 순위가 역전되는 테스트가 있는가?
6. opposite-side·same-thesis·shared-capacity 충돌이 원자적으로 해결되는가?
7. Scenario/Thesis가 risk approval이나 order request를 포함하지 않는가?

---

## SL/TP 산출 설계 — 외부 이론 조사 (Stage 0 A3, 2026-07-16 · Grok 다출처)

> 근거 검증(§7-2): 구조 SL·VP 분류·측정이동 = **다출처 합의(높음)**. nPOC 자석·벤더 성능수치(HVN false-stop −22% 류) = **가설(RCT 없음, 교육/벤더 2차)** — load-bearing 미채택. 버퍼·RR floor 상수 = **캘리브레이션 시작점**(Stage 2 실측). 1차 뿌리 = Steidlmayer/Dalton Auction Market Theory. 전문 = grok A3 out.

### SL 3자 소유 계약 (설계 확정 방향)
| 층 | 역할 | 규칙 |
|---|---|---|
| **① 전략(03)** | 무효화의 **의미** | "이 스윙/OB/매물대 이탈 = 셋업 폐기" 한 문장. **ATR·% 무효화 금지.** |
| **② 레벨(02)** | **좌표** | 우선순위: (a) 스윙 H/L·구조선 → (b) **HVN outer edge** → (c) VAL/VAH(range 페이드) → POC는 *중간 TP/트레일 앵커* 우선. **LVN 안쪽에 SL 금지.** nPOC = TP/자석 우선(hard SL 앵커는 신중). |
| **③ 시나리오(04)** | 버퍼 + 조립 | `hard_SL = invalidation_coord ∓ buffer`. **buffer = max(틱·스프레드 패딩, 0.3–0.5×ATR)** — ATR은 좌표 대체 아니라 노이즈 필터. 구조거리 < ~1×ATR → **진입 자격 박탈 or TF 상향**(타이트 SL 환영 ≠ 노이즈 안 SL). |

### SL/TP 산출 알고리즘 방향 (근거 있는 것만)
```
1) invalidation_px = 레벨층 최우선 구조 좌표 (제네릭 k×ATR 폴백 금지)
2) buffer = max(spread_slip_pad, k_buf×ATR)  # k_buf∈[0.3,0.5] 시작점
   hard_sl = invalidation_px ∓ buffer
3) if |entry−hard_sl| < atr_floor×ATR: REJECT   # atr_floor≈1.0, 구조가 노이즈보다 얕음
4) targets[] 순서: T1=최근접 반대편 HVN|POC · T2=VAH/VAL|next HVN · T3=measured_move(prior swing)∩nPOC
   (LVN=통과 기대, 단독 최종 TP 비권장)
5) rr_net_i = |Ti−entry|/|entry−hard_sl| − cost_in_R(fee,slip,funding)
   GATE: max(rr_net) ≥ RR_floor  (net 1.5–2.0 관례, 코인은 펀딩 때문에 gross 상향)
6) size = risk$ / (notional_unit × |entry−hard_sl|)   # 타이트 SL → 자동 사이즈↑ = 공격 무기
7) manage: partial @ T1(30–50%), 잔여 = 구조/HVN 트레일(조기 BE 금지)
8) approach 라우팅: vol↓&range↓&HTF정합 → HOLD_FADE · vol↑ climax&종가 밖 → BREAK(종가 전 역베팅 금지)
```
- **2-leg**: 모든 RR·청산버퍼는 평단 E_avg 재계산. leg2 전 net RR/청산 제약 깨지면 leg2 취소.
- **SL을 줄여 RR을 "만드는" 것 금지** — RR은 구조 좌표에서 나온 결과.

### 미검증·상충 (Stage 2 / 정책 선택)
- "구조 SL 항상 > ATR" = **반증 가능**(레짐 급변 시 ATR 적응 우월 가능).
- nPOC 자석 성공률·유효기간 = 공개 통계 약함. 코인 24/7 → 세션 정의 필요.
- **종가확인 vs 하드스탑**: 코인 레버·청산 환경 = **하드 SL 유지 + 진입/돌파 판정만 종가**가 안전 쪽(권고).
- 펀딩 반영 RR = 심볼·레짐별 cost_model 필수, 단일 상수 금지.
- 접근성격만으로 자동 숏/롱 확정 불가(패닉=클라이맥스 반전과 충돌).

## 2026-09-11 — 동일 geometry의 의미 변경 반례

[연구 보강판](../../pipeline/results/session_20260911_algorithm_research.md) §4.5와 실제
`scenario_store.write_candidate`를 대조했다. 가격 지문만 같으면 typed thesis의 조건 변경도 pristine
보존에 묻힐 수 있어 별도 의미 지문을 기존 트랜잭션 안에서 양쪽 후보로부터 계산한다. 관측·문구·생성 시각은
배제해 매 스캔 대기창 초기화를 방지하고, 진행 상태/READY intent는 보존한다. 의미 변경을 주문 승인에
원자적으로 전달하는 계약까지 완성된 것은 아니다. [구현·검수 증거](../../pipeline/results/session_20260911_algorithm_improvements.md).


## 2026-09-11 DOCX 시나리오·익스포저 설계의 흡수 판정

소스: `pipeline/results/session_20260911_desk_scenario_exposure_bundle/source_extract.md` P035~P385.
문서는 성능 미검증 개념 제안이며 기존 구현 부재의 증거가 아니다.

| 원문 제안 | 기존 근거 | 판정·소유 |
|---|---|---|
| Trend/Reversal·동시가설·반증 | market_view/TrendFacts, StrategyOpinion→materializer→ThesisPlan 존재 | 확장 채택 DX02/DX03. HTF 단순 방향 금지·중복 투표는 기각 |
| Campaign/Layer가 직접 주문 | EntryIntent→RiskApproval/Reservation→ApprovedOrder→prepare/claim 단일 경로 | 목적은 채택, 직접 발주 권한은 기각. 관계·계획을 기존 경로로 전달 DX04 |
| 20/30/50 scout/confirm/conviction | LEG1/LEG2/ADD·AllocationPlan·SEED/PROOF stage 존재 | 역할을 별도 메타데이터로 추가. 세 단계/배분 수치를 고정 복사하지 않음 |
| target−current로 주문 | S07 binding·pending reservation·partial maker·R4 sizing 존재 | 증가/축소 대기·취소 경합 분리, 심볼→캠페인/부모 목표 배분, None/0·명목/선호도 분리 DX05 |
| 양방향 hedge | 일반 04 arbiter/06 LEG1 반대 포지션 거부, ADD same-side 단일부모 가정 | DX06 명시 관계·부모 검증·gross/margin·한쪽 fill 보호로 일반화; 기존 guard 단순 삭제 기각 |
| 평균단가 CampaignRR·ECV | economic_geometry·position attribution·cash path 존재 | 단방향 공통stop 닫힌식만 사용, 다방향 cash/비용 분리 DX05/DX08 |
| score 임계·ECV threshold로 추가 진입 | 무보정 score hard gate 금지, S10 계수0·S14 승격 계약 | 구조적 evidence·무효화·risk budget을 쓰고 score는 연구/배분 의견으로 보존 |
| 보정·OOS·MC·shadow-live | 기존 replay/trials/holdout/effective_n/paired block | 검증 순서 확장 DX08, 미래 label 및 현재 개정값의 과거 유입 금지 |

설계 대안: (1) 별도 Campaign executor는 책임이 간단해 보이나 risk/kill/원자 체결이 분기되어 기각.
(2) UI에서만 가설/캠페인을 합성하면 빠르지만 엔진과 원장 근거가 불일치하여 기각.
(3) 기존 position ID를 campaign ID로 교체하면 조회가 단순하지만 과거 귀속/보호 identity를 깨므로 기각.
채택안은 기존 관계 ID를 보존하는 추가 ledger+동일 risk/execute 경로다. 상세 구현은 같은 디렉터리 plan의 DX03/DX04.
