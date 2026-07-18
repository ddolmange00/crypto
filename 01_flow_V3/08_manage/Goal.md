---
type: design
status: active
updated: 2026-07-16
component: 08_manage
tags: [crypto, flow_v3, goal, manage, lifecycle, payoff]
authority: final-form Goal
code_target: 00_auto_trade/src/auto_trade/manage/
---

# 08_manage - Goal

## 0. 한 줄

**열린 포지션과 원 시나리오를 coherent tick마다 재평가해, hard safety와 thesis invalidation을 절대 우선하고
승자의 유효 추세는 충분히 보유하는 단 하나의 관리 결정을 생성한다.**

08은 payoff 형상을 관리하지만 손익을 보장하지 않는다. 주문을 직접 만들거나 broker를 호출하지 않는다.

## 1. 고정 경로

```text
PositionSnapshot + Original Scenario/Thesis + ManageFrame
                         |
                  SituationClassifier
                 (0..N concurrent facts)
                         |
                  PriorityResolver
                 (exactly one decision)
                         |
       Deterministic clamps <- optional typed LLM proposal
                         |
                    ManageDecision
          / no effect               \ order effect
     HOLD/DEFER journal      ManageIntent -> 06 -> 07
```

REVERSE는 원자 action이 아니다. `EXIT_ONLY`가 종결된 뒤 반대 후보는 새 frame에서 반드시
03 Strategy -> 04 Scenario/Thesis -> 05 Fire -> 06 Risk -> 07 Execute를 다시 통과한다.

## 2. 우선순위 lattice

동일 tick에 여러 상황이 참이어도 action은 하나다.

```text
P0 LIQUIDATION / EXCHANGE SAFETY / PROTECTION DEBT
 > P1 KILL / HARD INVALIDATION
 > P2 FORCED REDUCE / FULL EXIT / CANCEL RESTING
 > P3 PROFIT PROTECT / PARTIAL EXIT / TIGHTEN
 > P4 HOLD / DEFER / EXTEND
 > P5 PLANNED ADD
```

- 상위 priority는 하위 conviction, LLM confidence, 예상 수익으로 상쇄되지 않는다.
- 같은 priority는 `FULL_EXIT > PARTIAL_EXIT > CANCEL > TIGHTEN > HOLD > ADD`의 위험 감소 순서로 결정한다.
- 한 tick의 `decision_id=(position_id, frame_id, state_version)`은 결정적이고 재처리해도 효과가 하나다.
- 상태 진입/해제에는 hysteresis/cooldown을 적용하지만 P0/P1 hard event는 debounce하지 않는다.

## 3. 21 상황 SSOT

| # | Situation | 기본 action | priority |
|---|---|---|---|
| 1 | `LIQUIDATION_IMMINENT` | `FULL_EXIT` | P0 |
| 2 | `EXCHANGE_DEGRADED_WITH_POSITION` | `PROTECT_OR_EXIT` | P0 |
| 3 | `PROTECTION_DEBT` | `REARM_PROTECTION` | P0 |
| 4 | `KILL_EXIT_REQUIRED` | `FULL_EXIT` | P1 |
| 5 | `STRUCTURAL_INVALIDATION` | `FULL_EXIT` | P1 |
| 6 | `THESIS_DISQUALIFIER_FIRED` | `FULL_EXIT` | P1 |
| 7 | `SCENARIO_EXPIRED` | `EXIT_OR_REDUCE` | P2 |
| 8 | `ADVERSE_LIQUIDITY_SHIFT` | `PARTIAL_EXIT` | P2 |
| 9 | `REVERSAL_EVIDENCE` | `EXIT_ONLY` | P2 |
| 10 | `TP1_REACHED` | `PARTIAL_EXIT` | P3 |
| 11 | `BREAKEVEN_EARNED` | `TIGHTEN_STOP` | P3 |
| 12 | `EXHAUSTION_GIVEBACK` | `PROTECT_PROFIT` | P3 |
| 13 | `TIME_BUDGET_EXHAUSTED` | `EXIT_OR_REDUCE` | P3 |
| 14 | `TREND_ALIVE` | `HOLD_RUNNER` | P4 |
| 15 | `HEALTHY_PULLBACK` | `HOLD` | P4 |
| 16 | `EVENT_WINDOW_APPROACHING` | `TIGHTEN_OR_REDUCE` | P3 |
| 17 | `REGIME_TRANSITION` | `REDUCE_OR_HOLD` | P3 |
| 18 | `PLANNED_LADDER_READY` | `ADD_PARTIAL` | P5 |
| 19 | `PYRAMID_PROOF_READY` | `ADD_PARTIAL` | P5 |
| 20 | `SECONDARY_SIGNAL_SUPPORTS` | `HOLD_OR_ADD` | P5 |
| 21 | `NO_MATERIAL_CHANGE` | `HOLD` | P4 |

상황은 상호배타적일 필요가 없다. classifier는 모든 참인 fact를 내고 resolver가 하나를 선택한다.

## 4. 하드 계약

### 4.1 구조 무효

04의 invalidation boundary/observation rule이 충족되면 `FULL_EXIT`다. structure factor나 LLM이 다시 높은
conviction을 줘도 취소할 수 없다. 데이터가 불완전해 판정 불가하면 신규 add를 막고 보호상태를 유지한다.

### 4.2 stop no-retreat

- long: `new_stop >= current_stop`, short: `new_stop <= current_stop`.
- 현재 stop이 없거나 side/mark가 불명확하면 risk increase는 중단하고 보호 재무장 우선.
- stop tightening도 06 policy approval과 07 effect ledger를 거친다.
- position version을 CAS해 stale manager가 최신 stop을 덮지 못한다.

### 4.3 add

다음을 모두 만족할 때만 P5 후보가 된다.

1. 원 Scenario에 leg/add 계획이 존재하고 아직 미소비
2. thesis intact, hard invalidation 없음
3. ladder면 계획된 pullback event, pyramid면 winner+momentum proof
4. current protection debt 0, UNKNOWN order 0
5. 06이 blended position 전체에 대해 새 RiskApproval 발급

`ADD_PARTIAL`은 수량을 포함하지 않는 ManageIntent다. 수량·leverage는 06만 결정한다. 손실 만회를 위한
unplanned averaging은 영구 금지다.

### 4.4 partial/exit

- exit intent도 06 action policy와 07 exactly-once ledger를 통과한다.
- risk-reducing exit는 entry kill/unknown correlation 때문에 막히지 않지만 symbol/position identity와
  quantity upper bound는 검증한다.
- partial fill 뒤 residual position과 보호수량이 일치하기 전 다음 관리 효과를 내지 않는다.

## 5. Lifecycle과 연속 conviction

Lifecycle은 `SEED | PROOF | TREND_ALIVE | EXHAUSTION | EXIT_PENDING | CLOSED | UNKNOWN_RECONCILE`다.
state는 한번만 분류해 모든 소비자에 주입한다.

conviction은 hard gate가 아니라 P3-P5 안에서 거리·시간·부분비율의 soft preference를 정하는 evidence다.
동일하게, **P2+의 `EXIT_OR_REDUCE`류 액션은 conviction이 degree를 고른다** — 보수 base(예: `FULL_EXIT`)가 기본이고
conviction이 허용할 때만 더 약한 대체 액션(`PARTIAL_EXIT` 등)으로 완화하되, 그 완화의 **하한 = 같은 priority 밴드에서
동시 발화한 suppressed fact가 요구하는 최강 risk-reduction rank**다(하한 미달이면 완화를 포기하고 base 유지 — §2 lattice 정합).
momentum, structure, volume/order flow, derivatives, liquidity, event/macro, execution quality를 서로 다른
factor group으로 정규화하고 missingness와 freshness를 함께 기록한다. invalidation과 liquidation은 conviction
구성요소가 아니라 별도 hard fact다.

## 6. Winner/loser 비대칭

- loser: hard invalidation 즉시 exit. 조기컷은 사전 정의된 thesis disqualifier와 after-cost 검증 근거가 있을
  때만 사용하며 단순 미실현 손실만으로 자르지 않는다.
- winner: TP1 scale-out 후 residual runner를 regime/momentum/structure에 맞는 volatility trail로 관리한다.
- trailing은 risk를 줄일 수 있지만 평균수익을 항상 높이지 않는다. tight trail 남발과 bar-0 BE 이동을 피하고
  거래비용·stop-out 후 markout을 09에서 별도 측정한다.
- time stop은 style horizon과 thesis path가 지연됐는지 판단하며, hard invalidation을 연장하지 않는다.

## 7. Typed LLMManagementProposal

LLM은 다음만 제안한다.

```text
proposal_id, position_id, frame_id, position_version
action, target_stop, target_tp, partial_fraction, review_after
evidence_refs, disqualifiers, confidence, model/prompt/schema version, expires_at
```

- schema/identity/version/freshness/confidence 실패 -> deterministic decision.
- P0/P1을 완화하거나 stop을 후퇴하거나 add 수량·leverage를 지정할 수 없다.
- deterministic candidate보다 위험을 키우는 action은 clamp한다.
- 유효 제안도 최종 `ManageDecision` evidence 중 하나일 뿐이다.
- prompt/raw response/parsed proposal/clamp reasons/final decision을 replay 가능하게 저널링한다.

## 8. 입력·출력

### 입력

- immutable PositionSnapshot과 position/state version
- original ScenarioCandidate/ThesisPlan/remaining leg budget
- coherent ManageFrame: marks, bars, orderbook, OI/funding, events, health
- open/unknown orders, protected quantity, reservation state
- optional LLMManagementProposal

### 출력

`ManageDecision`은 decision/situation/action/priority, evidence, lifecycle before/after, proposed geometry,
required downstream route, idempotency key, policy/model versions를 가진다. 주문 효과는 별도 `ManageIntent`로
06에 전달한다.

## 9. 불변식

1. hard invalidation을 conviction/LLM이 상쇄하지 못한다.
2. 한 position/frame/version당 action 최대 1개.
3. stop retreat 0, stale stop write 0.
4. add/exit/protection 모두 06->07 단일 효과 경로.
5. REVERSE 직접 주문 0.
6. scenario 없는 add/new entry 0.
7. UNKNOWN/protection debt 동안 risk increase 0.
8. LLM malformed/stale failure가 action bypass를 만들지 않는다.
9. mainnet order path 0.
10. 전략별 manager 또는 env rollback manager 0.

## 10. 완성 조건

- [ ] 21 situation enum/classifier와 priority resolver
- [ ] hard invalidation/kill/liquidation precedence matrix
- [ ] same-tick idempotency, hysteresis, stale version tests
- [ ] lifecycle/conviction single-computation core
- [ ] no-retreat/partial/protection debt tests
- [ ] planned ladder/pyramid -> 06 reapproval tests
- [ ] reverse EXIT_ONLY -> fresh 03-07 test
- [ ] typed LLM proposal/clamp/fallback tests
- [ ] append-only evidence journal/replay
- [ ] shadow/testnet payoff and execution-quality attribution hooks

