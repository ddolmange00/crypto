---
type: research
status: active
updated: 2026-07-16
component: 05_entry
scope: fire watcher, leg lifecycle, immutable entry intent, reservation handoff
---

# 05_entry 자료조사

## 1. 조사 질문

1. 04의 완성된 좌표를 바꾸지 않고 현재 발화 가능 여부를 어떻게 판정할 것인가?
2. leg1/leg2/add가 동시에 또는 재시작 뒤 중복 발화하지 않게 할 최소 상태는 무엇인가?
3. 05와 06/07의 사이징·주문·체결 상태 권한을 어디서 나눌 것인가?
4. stale snapshot, 무효화, TTL, 부분체결, cancel/fill 경합에서 무엇이 우선하는가?
5. 기존 `trade`에서 가져올 프리미티브와 폐기할 결합은 무엇인가?

## 2. 결론

05는 주문 실행기가 아니다. **ScenarioCandidate의 사건을 최신 coherent snapshot에서 평가하고, 발화가
확정되면 가격 제약과 상대 배분만 담은 불변 `EntryIntent`를 06에 전달하는 단일 writer 상태기계**다.

```text
ScenarioCandidate + SymbolSnapshot + LegRuntime
                    │
                    ▼
             pure event evaluator
                    │
         ┌──────────┴──────────┐
         │                     │
   no state change      append EntryEvent
                              │
                              ▼
                      project LegRuntime
                              │
                    EntryIntent / CancelIntent
                              │
                              ▼
                  06 RiskApproval/Denial event
                              │
                              ▼
                  07 OrderLifecycle event stream
```

핵심은 명령과 사실을 분리하는 것이다. `ARM`은 시장사건 사실이고 `EntryIntent`는 위험승인을 요청하는
명령이다. 주문 `FILLED`는 07에서 돌아온 사실이다. 05가 브로커를 호출하거나 체결을 추정하지 않는다.

## 3. 기존 구현에서 확인한 사실

### 3.1 현재 scenario 층이 실행 의존성을 소유한다

- `trade/strategy/scenario/pipeline.py:26-47`의 `ScenarioFireContext`가 executor, broker, risk_engine,
  position_store, notifier를 모두 보유한다.
- 같은 파일 `:294-338`은 risk context를 만들고 `executor.execute_entry_plan` 또는
  `executor.execute_signal`을 직접 호출한다. 분석/시나리오 층의 실행 역의존이다.
- `:356-383`은 부분·완전체결 뒤 kill 빈도, position state, alert까지 처리한다. leg watcher와 체결 후
  bookkeeping이 한 경로에 섞였다.

### 3.2 현재 queue는 유용한 상태 개념과 위험한 동적 dict를 함께 가진다

- `trade/strategy/scenario/queue.py:8-22`는 scan/watcher 2-pass와 WATCH→APPROACH→ENTER_1→ENTER_2
  흐름을 설명한다. 비동기 진입의 유용한 선례다.
- `:13-15`의 cross-process lock, atomic save, TTL, decision_id join은 추출할 가치가 있다.
- 반면 `:35-45`부터 dict/JSON, os/env, Settings, 파일 I/O가 상태전이와 결합되어 있다.
- `:197-211`의 leg2 validity가 default-OFF env와 글로벌 volume knob를 사용한다. 대표님이 금지한
  방식 토글이며 blueprint별 confirmation 의미를 파괴한다.
- `:1002-1014`는 leg2 직전 재검증 의도는 옳지만, 기능 토글과 dynamic record에 묶여 있다.

### 3.3 현재 Executor가 05·06·07 권한을 동시에 행사한다

- `trade/entry/executor.py:946-987`은 grade·leverage를 신호에 다시 주입한 뒤 quantity가 있는
  `OrderRequest`를 만든다.
- `:988-1010`은 시나리오 좌표 상속 실패 시 새 zone scenario를 다시 만드는 fail-soft 경로를 가진다.
  V3에서는 시나리오 없는 진입으로 이어질 수 있어 금지한다.
- `:1011-1029`에서 risk 평가 후 broker submit까지 같은 함수가 수행된다.
- `:1419-1593`은 leg2의 부모 포지션 조회, 잔여 risk, notional cap, lot filter, TTL env, risk submit,
  broker query를 한 메서드가 담당한다. 이 계산은 05가 아니라 06/07 소유다.
- `:1538`의 UUID client order id는 동일 의도 재시도에서 같은 키를 보장하지 못한다.
- `trade/strategy/scenario/queue.py:1050-1098`은 fired marker를 먼저 저장하는 crash-safe 의도를 가지지만,
  외부 fire 호출을 queue file lock 안에서 수행한다. executor와 paper broker의 lock은 별개라 원자적 제출
  경계를 만들지 못한다.
- queue ENTER_2 경로와 `executor.py:1419-1575`의 별도 resting leg2 제출이 공존한다. 동일 2차 계획이
  두 실행 경로에서 발화할 수 있으므로 V3에서는 07 child-order 제출 하나로 합쳐야 한다.

### 3.4 재사용 가능한 자산

| 기존 자산 | 판정 | V3 흡수 방식 |
|---|---|---|
| queue의 scan/watcher 2-pass | EXTRACT | pure reducer + append-only event store로 재작성 |
| lock + atomic persistence | EXTRACT | 10 저장소 adapter/CAS 구현으로 이동 |
| scenario confirm 프리미티브 | EXTRACT | typed TriggerEvaluator registry로 옮기고 env 제거 |
| deterministic scenario COID 주석 | REWRITE | `scenario_id/leg_id/attempt` content hash로 계약화 |
| SetupValidity 재판정 | REWRITE | 모든 risk-increasing leg에 필수, blueprint trigger 의미 사용 |
| `ScenarioFireContext` | DELETE-AT-CUTOVER | dependency inversion 위반 |
| `execute_scenario_fire_order` | DELETE-AT-CUTOVER | 05→06 intent port로 대체 |
| executor 내부 ladder 발주 | DELETE-AT-CUTOVER | 05 reservation + 06 approval + 07 submit으로 분해 |
| 좌표 fail-soft 재생성 | DELETE | 04 candidate 없으면 발화 자체를 거부 |

## 4. 외부 자료 교차검증

### 4.1 이벤트 기반 결정 상태기계

- FIX 계열 OMS의 안정적인 원칙은 명령을 검증한 뒤 이벤트로 기록하고, 현재 상태는 이벤트 fold로
  재생 가능하게 만드는 것이다. 중복 execution report와 cancel/fill 경합을 정상 입력으로 취급한다.
- Paul Lam의 분산 트레이딩 FSM 사례는 여러 비동기 신호를 각 호출부의 flag로 흩뜨리지 않고 중앙
  transition relation으로 모으는 장점을 보여준다.
- 오픈소스 검색에서 state machine 구현은 많았지만 품질 편차가 커서 코드 권위로 채택하지 않았다.
  GitHub 결과는 필요한 테스트 벡터 탐색에만 사용한다.

참고:
- [Event-driven finite state machine for a distributed trading system](https://www.quantisan.com/event-driven-finite-state-machine-for-a-distributed-trading-system/)
- [Martin Fowler - Event Sourcing](https://martinfowler.com/eaaDev/EventSourcing.html)
- [FIX Trading Community - Order State Change Matrices](https://www.fixtrading.org/online-specification/order-state-changes/)

### 4.2 주문 idempotency와 체결 진실

- client-assigned ID는 재시도마다 새 UUID를 만드는 용도가 아니다. 동일 논리 의도는 동일 키와 동일
  payload digest를 가져야 하고, 같은 키의 다른 payload는 충돌로 거부해야 한다.
- ACK 유실은 REJECTED가 아니다. 제출 결과가 불명확하면 `UNKNOWN/PENDING_RECONCILE`로 유지하고 새
  intent를 막아야 한다.
- 부분체결은 최종체결의 실패가 아니라 독립 상태다. 05 leg runtime은 체결량을 만들지 않고 07의
  monotonic cumulative fill event를 투영한다.

공식 Binance 문서는 주문 이벤트의 execution/order status를 venue 사실로 취급한다. 새 API 문서 전환
중 일부 Jina 경로가 일반 인덱스로 반환되어, 필드명은 기존 로컬 adapter와 공식 응답 schema를 함께
대조한 뒤 07에서 확정한다. 05는 거래소 payload를 직접 해석하지 않는다.

### 4.3 지정가 체결 현실성

- 가격-시간 우선순위 때문에 zone 안에 지정가가 있다는 사실만으로 fill을 가정할 수 없다.
- 05의 `ARMED`는 경제적 체결 가능성을 뜻하지 않는다. 04 `ExecutionFeasibility`와 07의 queue/fill
  모델이 별도로 통과해야 한다.
- Twitter 검색 결과는 price-time priority 논점을 확인하는 수준이었고 검증 가능한 기술 권위가 없어
  설계 근거로 채택하지 않았다.

## 5. 권위 분리

| 관심사 | 유일 소유층 | 05가 하는 일 |
|---|---|---|
| entry/SL/TP 좌표·trigger 의미 | 04 | 읽기만 함 |
| 시장 사실·freshness·condition | 01 | 동일 frame 검사 |
| leg 상대 배분 | 04 | intent에 그대로 전달 |
| 총 risk cash·qty·notional·leverage·예약 금액 | 06 | reservation group과 상대 요구만 전달 |
| 거래소 필터·order type 최종화·submit·reconcile | 07 | 승인된 주문 결과 이벤트 소비 |
| leg workflow 상태 | 05 | 단일 writer |
| position 관리 | 08 | fill 이후 인계 |

## 6. 목표 계약

### 6.1 `EntryIntent`

필수 필드:

```text
intent_id, payload_digest, scenario_id, thesis_id, strategy_id,
blueprint_id/version, frame_id, symbol, side, leg_id, leg_role,
entry_band, trigger_evidence, allocation_frac, reservation_group_id,
invalidation, payoff, created_at, expires_at, decision_id
```

금지 필드: `qty`, `notional`, `leverage`, `risk_cash`, `broker`, `order_id`, `grade_size_mult`.

### 6.2 leg 상태

```text
WAITING -> APPROACHING -> ARMED -> INTENT_EMITTED
INTENT_EMITTED -> RISK_DENIED | APPROVED
APPROVED -> SUBMISSION_PENDING -> WORKING | PARTIALLY_FILLED | FILLED
WORKING/PARTIALLY_FILLED -> CANCEL_PENDING -> CANCELLED
any nonterminal -> INVALIDATED | EXPIRED
```

`INVALIDATED/EXPIRED` 뒤 늦은 fill event는 버리지 않는다. 새 risk 증가를 금지하고 08/07에
`PROTECTIVE_RECONCILE_REQUIRED`를 발행한다. 이미 일어난 체결 사실을 되돌리는 상태전이는 없다.

### 6.3 우선순위 lattice

동일 tick에서:

```text
exchange/position safety event
committed submission ACK/fill reconciliation
> exchange/position safety event
> structural invalidation
> expiry
> cancel acknowledgement/fill reconciliation
> setup validity
> trigger confirmation
> approach
> wait
```

이미 venue에서 발생한 ACK/fill 사실은 먼저 반영한다. 그 뒤 무효화와 trigger가 동시에 참이면 무효화가
이긴다. confirmation score로 상쇄할 수 없다.

### 6.4 snapshot 계약

- scenario/opinion/level/snapshot `frame_id`가 일치해야 최초 발화 가능.
- 이후 watcher snapshot은 더 최신 revision만 허용하며 event time 역행을 거부한다.
- `DATA_DEGRADED`, `EXCHANGE_DEGRADED`, `VOL_SHOCK`, `LIQUIDITY_DROUGHT` 등 blueprint가 허용하지 않은
  overlay에서는 새 intent를 발행하지 않는다.
- mark/candle/trigger 필드가 stale·missing이면 fail-closed `DEFER`; 무효화 판정에 필요한 데이터가
  없으면 신규 risk는 정지하고 resting cancel 의도를 우선한다.

## 7. reservation 의미

05는 금액을 예약하지 않는다. 첫 risk-increasing leg가 발화할 때 모든 예정 leg의 상대 fraction과
동일 `reservation_group_id`를 06에 전달한다. 06이 당시 equity, stop geometry, heat, capacity로 실제
`RiskReservation`을 원자적으로 생성한다.

- leg1 승인과 reservation 생성은 하나의 06 transaction이다.
- leg2는 fresh position/blended entry/SL/MMR/capacity로 재승인한다.
- 미체결 leg2의 reserved risk도 aggregate heat에 포함한다.
- invalid/expiry/cancel terminal event만 reservation release를 요청한다.
- min notional을 맞추기 위해 크기를 올리지 않는다.

## 8. 아이디어

### 채택

1. **Trigger evidence packet**: 단순 bool 대신 사용한 field provenance와 bar close id를 보존한다.
2. **Counterfactual miss journal**: trigger 직후 발화하지 않은 이유와 이후 경로를 기록해 threshold 튜닝에
   사용하되 런타임 결정을 바꾸지 않는다.
3. **Intent payload collision guard**: 동일 intent id의 payload digest가 다르면 hard reject.
4. **Late-fill compensator event**: invalid/cancel 뒤 fill이 오면 숨기지 않고 보호·감축 workflow를 요구한다.
5. **Single-tick one-action**: 한 reducer 호출은 최대 하나의 외부 command만 산출한다.
6. **Commit then call outside lock**: `SUBMISSION_PENDING` event와 intent digest를 durable commit한 뒤
   store lock을 해제하고 07을 호출한다. ACK는 expected revision CAS로 반영한다.

### 보류

- queue position 예측을 05에 넣는 것: 07 ExecutionFeasibility/fill model 소유라서 보류.
- LLM이 fire 시점을 직접 결정하는 것: 재현성·staleness·risk 우회 위험으로 05에는 넣지 않는다.

### 기각

- grade에 따라 fire 또는 size를 바꾸기.
- snapshot 결손 시 frozen 좌표로 진행하기.
- leg2 validity env default-OFF.
- 05에서 broker/risk engine을 직접 import하기.
- 무효화 뒤 같은 scenario id를 재무장하기.

## 9. AcceptanceSpec

1. 같은 상태+같은 이벤트의 반복 적용은 byte-identical 결과다.
2. 동일 scenario/leg에서 동시 watcher 2개가 평가해도 intent는 하나만 commit된다.
3. invalidation과 trigger 동시 입력은 intent 0, terminal invalidation 1개다.

## 9. L4에서 발견된 Blueprint→watcher 실행가능성 계약 (2026-07-16)

L4 첫 구현 검수에서 Scenario는 materialize됐지만 새 `TriggerSpec.event+confirmation` pair와
`InvalidationSpec.observation_rule`을 05 registry가 몰라 모든 leg가 `DEFER`되는 S1이 확인됐다. schema에
문자열을 넣는 것만으로 watcher 구현이 생기지 않는다. 이후 모든 Blueprint 완료 조건은 다음을 포함한다.

1. trigger pair는 `TriggerEvaluatorRegistry`의 exact key에 등록한다. unknown은 계속 fail-closed한다.
2. invalidation observation rule은 watcher의 immutable evaluator registry에 등록한다. generic fallback은 없다.
3. source detection 봉 이후 새 확인이 필요한 trigger는 `TriggerSpec.not_before`를 운반하며 evaluator가
   `close_time > not_before`인 closed candle만 사용한다.
4. L4 leg1은 closed rejection 이후 body 안의 현재 mark를 확인할 수 있지만, leg2 deeper pocket은 source
   rejection 봉으로 재확인할 수 없다. 이후 새 native M3가 pocket을 touch하고 mean 방향으로 reclaim해야 한다.
5. `evaluate -> materialize -> WAITING -> APPROACHING -> ARMED` 종단 테스트에서 unavailable DEFER가 없고,
   같은 source 봉 leg2는 arm되지 않으며 다음 closed M3에서만 arm되는 것을 증명한다.

동시에 strategy requirement는 key 이름만 `M3`인지 보는 것이 아니라 candle duration=180초와 UTC 3분 bucket
alignment를 확인한다. 이 검사가 없으면 contiguous 1분봉을 `Timeframe.M3`에 넣는 조용한 timeframe 대체가
가능했다. 실제 Binance closed kline producer 배선은 01/10의 남은 통합 작업이며, 이 parser/collector가
완성되기 전 L4를 runtime-operational이라고 부르지 않는다.
4. stale/missing snapshot은 신규 risk intent 0이다.
5. 동일 intent id + 동일 digest 재시도는 기존 결과, 다른 digest는 collision reject다.
6. leg2/add는 fresh 06 재승인 없이는 `APPROVED`로 전이할 수 없다.
7. 05 package는 risk/execute/broker/env를 import하지 않는다.
8. replay 후 projection이 저장 snapshot과 동일하다.
9. mainnet 주문 endpoint 문자열과 submit 호출이 05 scope에 0개다.
10. store lock을 보유한 채 06/07/notifier 외부 port를 호출하는 코드가 0개다.
