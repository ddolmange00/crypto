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

## 3. 27 상황 SSOT (21=설계 하한 · 발굴 캠페인이 확장)

> 코드가 SSOT다(`manage/models.py::Situation` / `priority.py::_POLICY`). action 열은 코드의
> `ManageAction` **base 값**을 쓴다 — 단 `X_OR_Y`(EXIT_OR_REDUCE·TIGHTEN_OR_REDUCE·REDUCE_OR_HOLD·
> HOLD_OR_ADD)는 conviction-degree seam 표기이며 `_POLICY`의 `(base action, conviction_action)` 쌍을
> 뜻한다(예: #7=FULL_EXIT base / PARTIAL_EXIT alt). 21-lattice는 하한이며 MF6가 #22를 확장했다(42j-b).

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
| 12 | `EXHAUSTION_GIVEBACK` | `TIGHTEN_STOP` | P3 |
| 13 | `TIME_BUDGET_EXHAUSTED` | `EXIT_OR_REDUCE` | P3 |
| 14 | `TREND_ALIVE` | `HOLD` | P4 |
| 15 | `HEALTHY_PULLBACK` | `HOLD` | P4 |
| 16 | `EVENT_WINDOW_APPROACHING` | `TIGHTEN_OR_REDUCE` | P3 |
| 17 | `REGIME_TRANSITION` | `REDUCE_OR_HOLD` | P3 |
| 18 | `PLANNED_LADDER_READY` | `ADD_PARTIAL` | P5 |
| 19 | `PYRAMID_PROOF_READY` | `ADD_PARTIAL` | P5 |
| 20 | `SECONDARY_SIGNAL_SUPPORTS` | `HOLD_OR_ADD` | P5 |
| 21 | `NO_MATERIAL_CHANGE` | `HOLD` | P4 |
| 22 | `SCALE_IN_INVALIDATED` | `CANCEL_RESTING` | P2 |
| 23 | `SIGNAL_DECAY` | `PARTIAL_EXIT` | P3 |
| 24 | `PROFIT_BARRIER_REJECTION` | `PARTIAL_EXIT` | P3 |
| 25 | `MACRO_FAVORABLE_HOLD` | `HOLD` | P4 |
| 26 | `TARGET_ZONE_REACHED` | `HOLD` | P4 |
| 27 | `INVALIDATION_ZONE_APPROACHED` | `HOLD` | P4 |

> 23~27 = 상황 전수 발굴 캠페인 산출(S3 신호청산·S4 barrier·MF7 zone — 2026-08-01 실물 동기화로 표 갱신,
> action/priority는 `priority.py::_POLICY` 실측값).

상황은 상호배타적일 필요가 없다. classifier는 모든 참인 fact를 내고 resolver가 하나를 선택한다.

`SCALE_IN_INVALIDATED`(#22, 42j-b MF6)는 미소비 planned add rung이 있고 이 틱에 P1/P2 무효 fact
(`STRUCTURAL_INVALIDATION`·`THESIS_DISQUALIFIER_FIRED`·`SCENARIO_EXPIRED`·`REVERSAL_EVIDENCE`)가 co-fire할
때 발화한다. 액션 `CANCEL_RESTING`은 §2 lattice P2의 CANCEL이며, 트리거가 항상 상위 랭크 exit를 co-fire하므로
resolver에서는 항상 suppressed된다 — rung 은퇴는 companion 레인(scenario-store leg CAS→INVALIDATED, 물리 주문
취소 아님)이 수행하고, 전량 flatten 틱에는 scenario reap이 rung을 정리하므로 companion은 발화하지 않는다.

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
- partial fill 뒤 residual position과 보호수량이 일치하기 전, **P2 이하(profit-protect·add·hold·partial
  reduce 등)** 다음 관리 효과를 내지 않는다. 단 **P0/P1(안전·hard 무효화)의 즉시 flatten은 예외**다(42j-c #7,
  대표님 판정): flatten은 현재 실잔량(effect-store read model) 기준 close라 회계를 스스로 수렴시키고, 재무장할
  보호수량이 없다(full-close supersede·no re-arm). 안전이 회계 정합보다 우선하므로 부분체결 residual 일치를
  기다리지 않는다 — partial/P3+와의 충돌은 리스크-감소 우선 lattice(P0/P1 > P3+)가 이미 집행한다.
  **PROTECTION_DEBT(P0 REARM) co-fire 예외 집행(42j-c batch-2, grok MAJOR)**: base 격자는 DEBT를 우선(P0
  rank)하므로 P1 FULL_EXIT(KILL·STRUCTURAL·THESIS)가 밀린다. 이때 resolver carve-out
  (`p1_full_exit_overrides_protection_debt`, service 상시 주입)이 그 flatten을 재선출한다 — **P1 flatten이
  실잔량 close로 DEBT를 동반 소거**하므로(REARM 후 다음 틱 flatten = 순수 churn + 1틱 dead-thesis 노출) 본
  §4.4 예외가 DEBT 하에서도 참이 된다. LIQUIDATION(P0 FULL_EXIT rank 0)은 자연 우선이라 carve-out 불필요.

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

> 2026-08-01 실물 동기화 감사: **10/10 전부 구현+테스트 실재 확인**(본 층이 최대 문서 드리프트였음). 증거 상세: `pipeline/results/session_20260801_flowv3_checkbox_realsync.md`. ⚠️§3 상황표(22행)는 실물(27 situation — SIGNAL_DECAY·PROFIT_BARRIER_REJECTION·MACRO_FAVORABLE_HOLD·TARGET_ZONE_REACHED·INVALIDATION_ZONE_APPROACHED 추가)보다 뒤처짐 — 표 갱신 필요.

- [x] 22 situation enum/classifier와 priority resolver — 실물 27값(`manage/models.py:16`, 22는 하한) + classifier 계열 8모듈 + `priority.py:325` + 테스트 4종
- [x] hard invalidation/kill/liquidation precedence matrix — `priority.py:43-227 _POLICY`+import-시 fail-fast + `test_conflict_matrix.py:220` 전 쌍
- [x] same-tick idempotency, hysteresis, stale version tests — decision_id 멱등·`lifecycle.py:354` fixpoint·`stops.py:52` CAS + 테스트
- [x] lifecycle/conviction single-computation core — `lifecycle.py:275` 단일 reducer(호출 1회)·`conviction.py:219` 1회 계산 후 주입
- [x] no-retreat/partial/protection debt tests — `stops.py:27`·`payoff.py`·`classifier.py:138`·`intent.py:843` + 테스트 5종
- [x] planned ladder/pyramid -> 06 reapproval tests — `adds.py:929,1002`·수량-free intent·`risk/management.py:97` + 테스트 4종
- [x] reverse EXIT_ONLY -> fresh 03-07 test — `reverse.py:111` 전 lifecycle·`reverse_store.py` + `test_reverse_lifecycle.py`·`test_manage_reverse_execution.py:815` 종단
- [x] typed LLM proposal/clamp/fallback tests — `llm.py:40,113,98` + `test_llm_clamp.py` (※production caller는 P2-M7 별건 — plan §4 참조)
- [x] append-only evidence journal/replay — `journal.py:97`·`decision_journal.py:159` durable·`attribution.py:628` replay + 테스트 3종
- [x] shadow payoff and execution-quality attribution hooks — `attribution.py`(RealizedEconomics·Markout·RegretKind)·`exit_review.py` 내구화 + 테스트 3종

