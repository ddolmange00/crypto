---
type: research
status: active
updated: 2026-09-13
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

## 2026-09-11 연구 보강판 구현 대조

[보강 연구](../../pipeline/results/session_20260911_algorithm_research.md) §4.2~4.5의 공통 문제는 출생
사실·지속 사건·현재 관측·실행 의미 개정을 같은 것으로 취급하는 경계다. 기존 watcher와 registry에서
종가 기반 무효화만 출생 이후 terminal 사건으로 접고, 일반 callback의 현재 프레임 계약은 보존했다.
L2의 candle-only 합성 조건은 실제 registry에 명시 선언했다. L1은 출생 freshness와 현재 mark 검사를
다른 사실로 기록한다. geometry와 실행 의미 지문은 분리하되 진행 레그/READY intent를 보존한다.

전달된 봉 밖의 누락·퇴출 이력, 영속 coverage cursor, intent→fill 의미 개정 토큰, 지속 FVG lifecycle은
이번 반영의 증명 범위 밖이다. [실행·검수 결과](../../pipeline/results/session_20260911_algorithm_improvements.md)에 반례와 잔여 계약을 연결한다.

---

## 2026-09-13 — 진입 게이트 인벤토리 → 스케일러 판정표 (G1)

> **왜**: aibrain `domains/invest/stocks/README.md` §"필터 대신 스케일러 — 레짐 필터의 √n 함정".
> 이진 필터의 두 결함 = ①임계 과적합(19.9=전진입 / 20.1=전정지 절벽은 어떤 시장도 갖지 않음)
> ②**표본 축소 → 통계적 확신 손실**(신뢰도 ∝ √n). 그리고 PRINCIPLES §3-O④ — **소프트 사이징
> 다이얼을 이진 차단 게이트로 이식해 봇이 정지한 실사고의 현장이 이 프로젝트다.**
> **원칙: 게이트는 안전 불변식(kill switch·리스크 캡·실거래 차단·거래소 제약)에만, 품질·방향
> 판단은 스케일러로.** 안전 불변식은 via-negativa 제거 대상이 아니다(PRINCIPLES §7-3 예외).
>
> **이 문서는 판정표이지 변경이 아니다 — 코드 변경 0건.** 전환은 별도 슬라이스로 §7-9② 전면
> 교체 절차(오프라인 검증 완료 후 교체)를 따른다.

### 0. 읽는 법 — 필요 엣지 증가분 공식

게이트가 거래의 비율 `d` 를 버리면 유지율 `r = 1 − d`, 표본이 `r` 배로 줄어 t-stat 은 `√r` 배가
된다. **같은 통계적 확신을 유지하려면 남은 거래의 엣지가 `1/√r − 1` 만큼 커져야 한다.**
검산(백과 인용값과 일치): r=0.8 → +11.8% · r=0.6 → +29.1% · r=0.4 → +58.1% · r=0.2 → +123.6%.

### 1. 실측 — 진입 퍼널 (읽기 전용, 라이브 상태 미접근)

측정원 = `logs/v3_runtime.log` 의 `auto_trade.app.scan` 요약 줄 **1,037 틱**
(2026-09-12T05:18:16Z ~ 18:15:22Z = 12h57m; 46,626s / 1,037 = **45.0s/틱** →
`DEFAULT_SCAN_INTERVAL_SECONDS = 45.0`(`app/types.py:25`)와 일치 = 구간 연속성 확인).
분모 = 셀-관측(`expected` = 활성 무기 × 양방향 × 심볼), **거래 수가 아니다.**

| 단계 | 건수 | 직전 단계 대비 |
|---|---:|---:|
| 셀-관측(`expected`) | 197,030 | — |
| ABSTAIN(의견 기권) | 195,350 | 99.15% 탈락 |
| CANDIDATE 의견 | 1,680 | 0.85% 통과 |
| → MATERIALIZED | 428 | 25.48% |
| → REJECT | 1,011 | 60.18% |
| → DEFER | 241 | 14.35% |
| → 시나리오 저장(`stored`) | 110 | (중복 제거 후) |

동일 구간 로그에 **실제 진입 체결 기록 없음** — 저장 110건은 시나리오이지 주문이 아니다. 즉
**이 표의 하류(06 리스크 게이트 이하)는 이 구간 로그만으로 관측 불가**(아래 §2 측정 경로).

**ABSTAIN 사유별 실측**(사유는 배타적이지 않다 — 한 셀이 복수 사유를 가진다. 합 296,093 >
195,350):

| 사유 코드 | file:line | 버린 셀-관측 | 버리는 비율 d | 유지율 r | 필요 엣지 증가분 1/√r−1 |
|---|---|---:|---:|---:|---:|
| `missing_required_evidence` | `strategy/confluence.py:190` | 103,288 | 52.42% | 0.4758 | **+44.98%** |
| `no_usable_detection` | `strategy/confluence.py:192` | 100,743 | 51.13% | 0.4887 | **+43.05%** |
| `regime_not_allowed` | `strategy/requirements.py:126` | 92,062 | 46.72% | 0.5328 | **+37.01%** |

**물질화 사유별 실측**(분모 = CANDIDATE 의견 1,680):

| 코드 | file:line | 건수 | d | r | 1/√r−1 |
|---|---|---:|---:|---:|---:|
| `reject:passive_observe` | `scenario/materializer.py:482-483` | 985 | 58.63% | 0.4137 | **+55.48%** |
| `defer:fvg_anchor_width_below_noise` | 무기 blueprint(`BlueprintCannotMaterialize`) | 221 | 13.15% | 0.8685 | +7.31% |
| `defer:scenario_geometry_incomplete` | 동 | 20 | 1.19% | 0.9881 | +0.60% |
| `reject:opinion_anchor_not_broken` | 동 | 6 | 0.36% | 0.9964 | +0.18% |

**프로젝트 자체 선행 실측(코드 주석의 자기보고 — 본 세션 미대조, `미확인` 취급)**:
`strategy/confluence.py:145` — 24h 349,638 셀-관측 중 91,574 건이 `regime_not_allowed` 를 달고도
`missing_required_evidence` 로 분류(2026-09-03 `scan_dispositions.sqlite3` 읽기).
`strategy/detector.py:31-33` — 2026-09-06 24h 읽기에서 **19개 무기 중 14개가 후보 0건**,
그 셀의 63~100% 가 위 두 코드.
`infra/kill.py:399` 주석 — 관측된 진입 거부 524건 **전부** `symbol_position_exists`.

### 2. 미측정 구간의 측정 경로 (실행 안 함 — 라이브 접근 금지)

`버리는 비율`이 `미측정`인 행의 유일한 정직한 분모는
**`data/auto_trade_runtime/scan_dispositions.sqlite3`**
(`app/bootstrap.py:221` `_SCAN_DISPOSITIONS_DB_FILENAME`)이다 — `learn/scan_disposition.py` 모듈
docstring: *"every durable trace the bot left about a scan tick was CONDITIONAL ON FIRING … This
module is the missing denominator"*. 셀별 5분류(`candidate`/`abstain`/`defer`/`reject`/`error`)와
전체 사유 목록을 런-압축으로 보존한다.
**읽는 절차(safe-probe)**: 봇이 라이브로 쓰는 중이므로 원본에 붙지 않는다 — `.sqlite3`+`-wal`+`-shm`
3파일을 임시 디렉터리로 복사한 뒤 read-only 로 집계한다. 06 리스크 레인의 거부 분모는
`learn/risk_decisions.py`(`reasons_json` 컬럼 `:467`, `record()` `:528` — 2026-09-13 03:29 재확인. **주의: 동시 작업 세션이 같은 시각 이 파일을 편집 중이라 줄번호는 드리프트한다 — 인용 전 재확인**), 배선 판정은
`app/entry_service.py:148` binding_telemetry 다.
**관측 자체가 없는 구간(카운터 빈칸)** = hazard 축 H1~H6(`logger.debug` 뿐, `SizingTrace.bindings` 는
의도적으로 **unscaled** 승자만 기록 — `risk/sizing.py:604-606`) · `_deduct_outstanding_heat`
(`app/opportunity_gate.py:1595`, 무로그) · 점유 게이트(`app/opportunity_gate.py:554-558,1532-1588`,
래치 INFO + DEBUG만).

### 3. 판정표 — 03 전략 · 04 실체화/중재 레인

| id | file:line | 게이트 | 조건(코드) | 유형 | 버리는 비율 | 필요 엣지↑ | 안전 불변식 | 연속 스케일러 대체안 |
|---|---|---|---|---|---|---|---|---|
| T1 | `strategy/evaluator.py:44-45` | 로스터 미실행 | `if not spec.state.runs_detectors: return ()` | hard-block | 미측정 | — | 제외(불변식: 권한·로스터) | 없음 — 로스터 권한은 게이트가 맞다 |
| T2 | `strategy/evaluator.py:46-53` | 요구조건 실패 → 디텍터 전체 스킵 | `for detector_id in (() if requirement_failures else spec.detector_ids)` | hard-block | 미측정 | — | **제외(불변식)** — fail-closed 입력 검증 | 없음 |
| T3 | `strategy/requirements.py:126` | **`regime_not_allowed`** | `snapshot.market_conditions.primary_regime not in spec.allowed_regimes` | hard-block | **46.72%** | **+37.0%** | **NO — 전환 2순위** | 레짐 적합도를 0~1 연속 점수로: membership 대신 현 레짐이 허용 집합에 얼마나 가까운지를 사이즈 곱수로. 합성기는 이미 존재(`risk/hazard_sizing_policy.py:231` 4축 곱) |
| T4 | `strategy/requirements.py:127-176` | 필드 결측·품질·연령 | `required_field_missing/quality/stale:<name>` 등 | hard-block/threshold | 미측정(일부는 T5 `missing_required_evidence` 로 흡수) | — | **제외(불변식)** — 무-룩어헤드·PIT | 없음(데이터 부재는 스케일 대상이 아니다) |
| T5 | `strategy/confluence.py:178-196` | **의견 기권 판정** — `disposition = ABSTAIN if disqualifiers else CANDIDATE` | 실격 사유 **1개라도** 있으면 ABSTAIN | hard-block | **99.15%**(전체) · 코드별 52.4% / 51.1% | **+45.0% / +43.1%** | NO — **구조적 1순위** | 실격 사유의 **논리합 → 가중 감점**: 사유별 감점으로 신뢰도 `c∈[0,1]` 를 만들고 `c>0` 이면 CANDIDATE 로 통과시키되 사이즈에 `c` 를 곱한다. `strategy/detector.py:28` `DetectionTrace` 가 **사유별 near-miss margin**(`_margins`)을 이미 수집 중이므로 감점 함수의 입력이 존재한다 |
| P1 | `scenario/materializer.py:470-471` | REJECT `opinion_abstained` | `opinion.disposition is not CANDIDATE` | hard-block | (T5 파생) | — | NO | T5 를 고치면 자동 해소 |
| P2 | `scenario/materializer.py:472-475` | `symbol_mismatch`·`frame_mismatch` | 3자 집합 크기 검사 | hard-block | 미측정 | — | **제외(불변식)** — 정합 위반 | 없음 |
| P3 | `scenario/materializer.py:482-483` | **REJECT `passive_observe`** | `not strategy_state.may_materialize` | hard-block | **58.63%**(후보 대비) | **+55.5%** | NO(권한·로스터) | **스케일러 부적합** — "믿음의 정도"가 아니라 무기 승격 상태다. 대신 **로스터 정책 신호**로 읽는다: 후보의 58.6%가 승격 안 된 무기에서 나온다는 사실이 승격 파이프의 병목을 가리킨다 |
| P4 | `scenario/materializer.py:509-510` | DEFER `data_unusable` | `snapshot.data_health.state is UNUSABLE` | hard-block | 미측정 | — | **제외(불변식)** — 무-룩어헤드 | 없음 |
| P5~P10 | `scenario/materializer.py:511-560` | `level_book_degraded`·`strategy_blueprint_mismatch`·`side_unsupported`·`market_state_unsupported`·`required_anchor_missing`·blueprint 선언오류 | 각 분기 | hard-block | `fvg_anchor_width_below_noise` 13.15% 외 미측정 | +7.3% | NO(선언 정합) | **부분 적합** — 앵커 폭·노이즈 비는 연속량이다. `below_noise` 절벽 대신 **폭/노이즈 비를 사이즈 곱수**로 |
| A1 | `scenario/arbiter.py:142-157` | heat 예산 미상 → 배치 전량 DEFER | `heat_budget.unknown_reason is not None` | hard-block | 미측정 | — | **제외(불변식)** — 리스크 진실 부재 | 없음 |
| A2 | `scenario/arbiter.py:161-175` | feasibility 품질·TTL | `quality is not VALID or not (as_of <= now <= expires_at)` | hard-block | 미측정 | — | **제외(불변식)** — PIT | 없음 |
| A3 | `scenario/arbiter.py:176-196` | `no_positive_net_edge` | `not edge.economically_selectable(...)` | threshold(0 하한) | 미측정 | — | NO | 0 하한 자체는 유지 타당(음의 기대값을 스케일해 태울 이유 없음) — 경계 근처만 `net_r` 비례 사이즈로 |
| A4 | `scenario/arbiter.py:212-234` | 배치 예산 탈락 | `provisional_risk_cash > portfolio_remaining_cash or > cluster_remaining or next_pool_claim > 1.0` | threshold | 미측정 | — | **제외(불변식)** — heat·클러스터 캡(`max_portfolio_heat_fraction=0.06`·`max_cluster_heat_fraction=0.04`, `risk/models.py:43-44`) | 없음(캡은 캡이다) |

### 4. 판정표 — 05 진입 레인(watch → intent → 집행)

`entry/` 7파일에는 로깅·메트릭이 **0건**이고, 사유는 반환코드(`WatchResult.code`)로만 존재하며
집계는 `app/watch.py`(`defer_codes`, `:409`·`:502`)가 한다.

| id | file:line | 게이트 | 조건 | 유형 | 버리는 비율 | 필요 엣지↑ | 안전 불변식 | 연속 스케일러 대체안 |
|---|---|---|---|---|---|---|---|---|
| W-A | `entry/watcher.py:219-220` | `data_unusable` | `snapshot.data_health.state is UNUSABLE` | hard-block | 미측정 | — | **제외(불변식)** | 없음 |
| W-B | `entry/watcher.py:240-271` | 무효화 이력 불완전 / 무효화 발화 | `invalidation_history_incomplete` / `scenario_invalidated` | hard-block | 미측정 | — | **제외(불변식)** — 증거 없으면 진입 금지 / 논지 사망 | 없음 |
| W-C | `entry/watcher.py:295-322` | mark 가용·신선도 재등급 | `mark_unavailable` / `mark_{quality}` | threshold | 미측정 | — | **제외(불변식)** — 낡은 mark 로 신규 리스크 무장 금지 | 없음 |
| W-D | `entry/watcher.py:373-378` | **분기 경계 쿨오프** | `_seconds_into_quarter(now) < quarter_cooloff_seconds` (`QUARTER_COOLOFF_SECONDS = 10.0`, `entry/watcher.py:39`; 다이얼 `entry.quarter_cooloff_seconds` bounds `(0.0,60.0)`) | threshold | 미측정 | — | NO(집행 타이밍 규율) | 전환 가능(경계 근접도 감쇠)하나 **우선순위 낮음** — 이 게이트는 *지연*이지 *폐기*가 아니어서(다음 틱 재시도) 표본 손실이 작다 |
| W-E | `entry/watcher.py:330-348` | 접근/확정 미충족 | `waiting_for_approach` / `waiting_for_confirmation` | hard-block | 미측정 | — | NO | **부적합** — 트리거 미도달은 "믿음의 정도"가 아니라 아직 사건이 없는 것 |
| W-F | `entry/trigger.py:116,163-168` | 밴드 포함·reclaim 확정 | `leg.band.low <= mark <= leg.band.high` / `candle.close > leg.band.high` | hard-block | 미측정 | — | NO | 동 W-E |
| G-04 | `app/opportunity_gate.py:554-558` | **심볼 outbox 점유** | `if symbol in outstanding_symbols: deferred[...] = DEFER_OUTBOX_CONFLICT` | hard-block | 미측정(래치 INFO 로그만) | — | **제외(불변식)** — 1심볼 1 in-flight = 중복주문 방지 | 없음 |
| G-05 | `app/opportunity_gate.py:1532-1588` | 점유 판정(`_occupies_symbol`) | 판독 불가 시 `return True`(fail-closed) | threshold | 미측정 | — | **제외(불변식)** | 없음 |
| G-08 | `app/opportunity_gate.py:560-566` | 강등 무기 로스터 | `items[0].intent.strategy_id in self._demoted_strategy_ids` | hard-block | 미측정 | — | NO(권한) | P3 과 동일 판정 — 로스터 정책 문제 |
| G-14 | `app/opportunity_gate.py:657-661` | 공동배분 가중 0 | `refusal = allocation.refusals.get(scenario_id)` | **이미 soft-score** | 미측정 | — | NO | **전환 불필요 — 이미 연속**(`max μᵀr − ½rᵀMr` 의 해가 0일 때만 탈락). 코드 주석 `:352` *"it is never 'ineligible'"* |
| G-17 | `app/opportunity_gate.py:735-740` | **arbiter 미선정** | `if item.scenario_id not in selected: deferred[...] = DEFER_ARBITER` | hard-block(랭킹 선발) | 미측정 | — | NO | **부분 적합** — 자본이 유한하므로 경쟁 선발 자체는 자연스럽다. "탈락=0" 대신 **랭크 비례 배분**이 G-14 배분 솔버와 이미 정합 |
| G-02/03/06/16/18 | `app/opportunity_gate.py:445-457,498-520,538-545,714-731,742-748` | 판독불가 fail-closed 전량 보류 | `except Exception → DEFER_GATE_ERROR` 등 | hard-block | 미측정 | — | **제외(불변식)** — 리스크 진실 부재 시 신규 위험 발행 금지 | 없음 |
| X-D1 | `app/entry_execution.py:1076-1083` | **밴드 이탈 보류**(`band_drifted`) | `if not region.acceptable` (`entry_region_verdict`, `region_span_mult = reclaim_region_span_mult = 1.8`, `risk/economic_geometry.py:157`) | threshold | 미측정 | — | NO | **전환 후보** — 1.8 절벽 대신 영역 중심으로부터의 거리로 사이즈 감쇠. 단 아래 X-D12 와 반드시 함께 |
| X-D2 | `app/entry_execution.py:714-728` | 연속 보류 상한 은퇴 | `holds < self._band_drift_max_holds`(`DEFAULT_BAND_DRIFT_MAX_HOLDS: int = 3`, `:258`) | threshold | 미측정 | — | NO | 3회 절벽 대신 보류 횟수 감쇠 — TTL 성격이라 우선순위 낮음 |
| X-D12 | `app/entry_execution.py:1856-1867` | **체결 시점 영역 fence** | 동일 `entry_region_verdict` → `entry_band_departed_at_fill` | threshold | 미측정 | — | NO | **비대칭 주의(latent coupling, §3-J)**: X-D1 과 **같은 임계인데 결과가 다르다**(D1=보류·재시도, D12=레그 소비·종료). 한쪽만 연속화하면 절벽이 이동할 뿐이다 |
| X-D20/21 | `app/entry_execution.py:2714-2743,2810-2820` | 수동 대기손실 예산 | `realized_drift > wait_loss_budget_quote` | threshold | 미측정 | — | NO(비용 게이트) | **적합** — 예산 초과를 이진 거부 대신 초과분 비례 사이즈 축소 또는 taker 전환 비용과의 연속 비교로 |

### 5. 판정표 — 06 리스크 레인 (`evaluate_entry_intent` = 누적형 hard-block)

`risk/engine.py:324` — `reasons` 리스트에 **하나라도** 차면 `RiskDecision(False, …)`.
정합·정체·TTL 계열(E3~E8·E10·E13·E16·E20·E22·E25)은 전부 **제외(불변식: 정합·PIT)** 이므로 묶어
적고, 아래는 **임계 상수를 가진 행(= 전환 판정 대상)** 중심이다.

| id | file:line | 게이트 | 조건·임계 | 유형 | 버리는 비율 | 필요 엣지↑ | 안전 불변식 | 연속 스케일러 대체안 |
|---|---|---|---|---|---|---|---|---|
| R-E14 | `risk/engine.py:255` | `portfolio_snapshot_stale` | `(now - portfolio.as_of) > max_portfolio_age_seconds`(`10.0`, `risk/models.py:176`) | threshold | 미측정 | — | **제외(불변식)** — 낡은 포트폴리오 진실로 위험 발행 금지 | 없음 |
| R-E15 | `risk/engine.py:257` | `protection_debt` | `portfolio.protection_debt_quantity > 0` | hard-block | 미측정 | — | **제외(불변식)** — 보호주문 부채 | 없음 |
| R-E17 | `risk/engine.py:289-304` | **`symbol_position_exists`** | LEG1: `same_symbol_position or foreign_group_reservation` | hard-block | `미확인` — 코드 주석(`infra/kill.py:399`)이 "관측된 진입 거부 524건 전부 이 사유"라 적고 있으나 **본 세션 미대조** | — | **제외(불변식)** — 셋업 중복·유령 포지션 방지 | 없음. 다만 그 주석이 사실이면 **진입 0의 지배 원인이 여기**이므로 §2 실측 1순위 |
| R-E18 | `risk/engine.py:305` | `kill_entries` | `portfolio.kill_entries` | hard-block | 미측정 | — | **제외(불변식 — kill switch)** | 없음(절대) |
| R-E19 | `risk/engine.py:307` | `symbol_not_allowed` | `intent.symbol not in portfolio.allowed_symbols` | hard-block | 미측정 | — | **제외(불변식)** — 심볼 제한 | 없음(절대) |
| R-E21 | `risk/engine.py:312` | `daily_loss_limit` | `daily_pnl <= -(equity * max_daily_loss_fraction)`(`0.05`, `risk/models.py:75`) | threshold | 미측정 | — | **제외(불변식 — 리스크 캡)** | 없음 |
| R-E23 | `risk/engine.py:319` | heat 미상 | `heat.unknown_reason`(`risk/heat.py:74,80`) | hard-block | 미측정 | — | **제외(불변식)** — 스톱 없는 포지션 = 미상 위험 | 없음 |
| R-E24 | `risk/engine.py:369` | `passive_limit_outside_entry_region` | `entry_region_verdict(...)` (동 1.8) | threshold | 미측정 | — | NO | X-D1·X-D12 와 **같은 임계의 세 번째 소비자** — 연속화는 반드시 `entry_region_verdict` 한 곳에서 |
| R-G3 | `risk/economic_geometry.py:836` | `target_cannot_pay_round_trip` | `net_reward <= 0`(`round_trip_fee_fraction=0.0010`·`latency_leg_cost_fraction=0.0001`, `risk/models.py:164,174`) | threshold(0) | 미측정 | — | NO | 0 하한 유지 타당(음수 기대값). 경계 완화만 |
| R-G5 | `risk/economic_geometry.py:1029-1079` | `would_deny` 5종(`reward_to_risk_below_floor` 등) | **판정 미참여 — 기록 전용**(S03 강등) | **관측 전용** | — | — | — | **이미 게이트가 아니다.** 인벤토리 소비 시 "게이트 있음"으로 오독 금지. 되살릴 때는 게이트가 아니라 스케일러로 되살리는 것이 이 표의 결론 |
| R-S6 | `risk/sizing.py:576` | `margin_capacity_exhausted` | `margin_basis <= 0`(`max_total_margin_fraction=0.50`) | threshold(0) | 미측정 | — | **제외(불변식 — 증거금 캡)** | 없음 |
| R-S7/S8/S14 | `risk/sizing.py:585,593,670` | 청산버퍼·레버리지 | `safe_leverage < 1` / `forced_leverage > safe_leverage`(`liquidation_buffer_fraction=0.01`·`max_leverage=10`) | hard-block | 미측정 | — | **제외(불변식 — 청산거리·레버리지 캡)** | 없음 |
| R-S9 | `risk/sizing.py:597-599` | `risk_capacity_exhausted` | `min(candidates.values()) <= 0` (trade_risk·group_budget·heat·cluster·명목·bracket…) | threshold(0) | 미측정 | — | **제외(불변식 — 캡의 min-combine)** | **이미 연속** — min-combine 은 0 이 될 때만 거부하는 *상한 결합*이지 필터가 아니다 |
| R-S13 | `risk/sizing.py:644-650` | **`size_below_economic_floor`** | `risk_from_quantity(...) < min_size_fraction_of_intent * intended_risk_cash`(`0.25`, `risk/models.py:208`; `0.0`이면 off) | threshold | 미측정 | — | NO — **§3-O④ 재발 지점** | **이 행이 그 실사고의 형태다**: 연속 축소(hazard 다이얼)의 결과가 0.25 절벽에 닿는 순간 *거부*가 된다. 대체안 = 바닥을 거부가 아니라 **거래소 최소단위(R-S12)까지 허용**하고, 수수료 비중이 나쁜 구간은 사이즈가 아니라 **기대값에서 비용을 빼는 방식**으로 흡수. 진입 레인은 이미 이 사유만 *보류*(비소비)로 특별 취급한다(`app/entry_execution.py:1166` `_ECONOMIC_FLOOR_DENY_REASON`) — **절반만 연속화된 상태** |
| R-S10 | `risk/sizing.py:608` | `hazard_shrunk_to_dust` | 배수 적용 후 리스크 비중 `<= 0` | threshold(0) | 미측정 | — | NO | R-S13 과 같은 축(다이얼 → 바닥 충돌). 함께 처리 |
| R-S12 | `risk/sizing.py:634` | `below_venue_minimum` | `not bracket.meets_venue_minimums(...)` | hard-block | 미측정 | — | **제외(불변식 — 거래소 제약)** | 없음(물리적 하한) |
| R-M9/M10 | `risk/management.py:370-375,477-479` | ADD `reward_under_fee_floor`·`add_below_min_unit` | `min_add_fraction_of_open=0.25`(`risk/models.py:188`) | threshold | 미측정 | — | NO | R-S13 과 동형(ADD 판) — 같은 설계로 함께 전환 |
| R-M2/M3/M4/M7/M8/M11 | `risk/management.py:251,255,266-281,293,299-301,502-508` | `unknown_orders`·`kill_entries`·`position_context_mismatch`·`unprotected_position_add`·`add_band_crosses_stop`·청산버퍼 | 각 분기 | hard-block | 미측정 | — | **제외(불변식)** — kill·무방비 포지션 증량 금지·청산거리 | 없음 |
| R-K1~K8 | `infra/kill.py:504,507,528,533,1419,74,33,35` | kill 권위 전축(`authority_facts_invalid`·`daily_loss`·`entry_rate`·`add_rate`·`recovery`·`reducer:unavailable`·`authority_uninitialized`·`manual`) | 각 분기 | hard-block/threshold | 미측정 | — | **제외(불변식 — kill switch)** | 없음(절대). `drawdown:` 축은 2026-08-04 은퇴(`infra/kill.py:512-516`) |

### 6. 이미 연속인 것 — 건드리지 않는다

`risk/hazard_sizing_policy.py` 는 **이 표가 요구하는 설계를 이미 구현한 축**이다(4축 곱 →
`min(1.0, max(1e-6, m))`, `:231-269`): 이벤트 창 `0.5/1.0`(`:110-113`) · 뉴스 severity
`{CRITICAL:0.5, ELEVATED:0.75}`(`:117-120`) · 변동성 백분위 **연속**(`1.0 - above_median*2*0.5`,
`:181-205`) · GK 실현변동성 **연속**(`:208-228`).
같은 파일 `:19-21` 이 §3-O④ 의 교훈을 코드에 못 박아 두었다:

> *"There is deliberately no hard-block counterpart: a size dial and a veto must not share a switch,
> and a veto capability with zero declared consumers is how a 'trade smaller' dial silently becomes
> 'do not trade' (the failure this audit called out)."*

**단 간접 거부 경로는 남아 있다**(`:64-71` 자체 기술): 축소된 크기가 R-S10/R-S13/R-S12 바닥에 닿으면
결국 hard-block 이 된다. **즉 이 프로젝트에서 §3-O④ 의 잔재는 다이얼 자체가 아니라 다이얼의 착지점
(경제 바닥)에 있다.** 다른 연속 축 = 공동배분 G-14(`risk/joint_allocation.py`) · `allocation_cap`
(`risk/engine.py:406-412`) · 시장뷰 tilt(`app/opportunity_gate.py:1173-1201`, fail-**open**) ·
공분산 부재(`:1226-1259`, fail-open).

### 7. 결론 — 전환 우선순위 (판정만, 변경 없음)

1. **T5 의견 기권(`strategy/confluence.py:194-196`)** — 실격 사유 논리합 → 가중 감점 + 신뢰도
   사이즈 곱수. 버리는 비율 99.15%로 단일 변경 중 표본 회복이 가장 크다. 입력(사유별 near-miss
   margin)은 `strategy/detector.py` `DetectionTrace._margins` 에 **이미 수집 중**.
2. **T3 `regime_not_allowed`** — 46.7% / +37.0%. 레짐 membership → 연속 적합도. hazard 곱수
   합성기에 그대로 얹힌다.
3. **R-S13 + R-S10 경제 바닥** — §3-O④ 재발 지점. 다이얼의 착지점을 거부에서 흡수로.
4. **`entry_region_verdict` 3소비자 동시**(X-D1·X-D12·R-E24) — 한 함수를 연속화하되 세 소비자의
   결과 비대칭(보류 vs 소비)을 **먼저** 정렬한다. 분리 전 착수 금지(§3-J latent coupling).
5. 나머지 hard-block 은 **제외(불변식)** 이거나(kill·캡·거래소·PIT·정합) 스케일러 부적합
   (사건 미발생·권한).

**착수 전 필수**: 위 우선순위 중 **실측 뒷받침이 있는 것은 1·2 뿐**이고 3~5 는 `미측정`이다.
전환 슬라이스 착수 시 §2 의 `scan_dispositions` / `risk_decisions` 복사본 집계를 먼저 돌려 분모를
확정한다 — **측정 없이 임계를 만지는 것이 이 표가 막으려는 바로 그 실수다.**

**검수 경로**: 이 표를 근거로 한 전환은 전략 변경이므로 `pipeline/prompts/CHECKLIST_quant_backtest.md`
§0.5(유죄 추정 4단)·§2(홀드아웃 3요소)·§6(모델-독립 감사 ×2)과
`.claude/agents/strategy-reviewer.md` 11·12번을 통과해야 한다(2026-09-13 G2 에서 보강).

### 8. 전수 보강 — 묶음으로 적었던 사유 코드를 전부 명시

§3~§5 가 "정합·정체·TTL 계열은 묶어 적는다"로 처리한 코드들을 **한 줄도 빼지 않고** 이름·좌표로
편다(검증 = `reasons.append("…")` / `_traced(trace, "…")` / `_defer|_noop("…")` grep 결과와 1:1).
**아래 전부 판정 = 제외(불변식·구조 정합) 또는 스케일러 부적합**이며, 그 근거를 묶음 단위로 한 줄씩
붙인다 — 개별 대체안이 없는 이유는 "조건이 참/거짓 둘뿐이고 중간 상태가 존재하지 않기 때문"이다.

| 묶음 | 사유 코드 → `file:line` | 유형 | 버리는 비율 | 판정 |
|---|---|---|---|---|
| **06 정체·다이제스트 정합** | `intent_payload_digest_mismatch`→`risk/engine.py:221` · `edge_not_selectable`→`:230`,`:242` · `edge_style_mismatch`→`:232` · `edge_cell_key_mismatch`→`:234` | hard-block | 미측정 | **제외(불변식)** — 서명·정체 불일치는 연속량이 아니다 |
| **06 PIT·TTL** | `intent_stale`→`risk/engine.py:224` · `portfolio_snapshot_from_future`→`:254` · `execution_not_feasible`→`:246` | hard-block | 미측정 | **제외(불변식)** — 미래 증거·만료 증거 사용 금지 |
| **06 엣지 경제성 0 하한** | `edge_not_selectable_after_current_cost`→`risk/engine.py:250` · `edge_capacity_unavailable`→`:252` | threshold(0) | 미측정 | NO 이나 **0 하한 유지 타당** — 음의 기대값·0 용량은 스케일 대상이 아니다(경계 근처만 §3 A3 처럼 비례) |
| **06 설정·등록 결손** | `risk_style_unconfigured`→`risk/engine.py:244` · `correlation_cluster_unknown`→`:311` | hard-block | 미측정 | **제외(불변식)** — 미등록 스타일·클러스터는 리스크 캡을 계산할 수 없다 |
| **06 중복·거래소** | `intent_already_reserved`→`risk/engine.py:265` · `venue_bracket_unusable`→`:317` | hard-block | 미측정 | **제외(불변식)** — 중복주문 방지·거래소 제약 |
| **사이징 캠페인 정합/예산** | `campaign_root_unavailable`→`risk/sizing.py:376` · `campaign_root_mismatch`→`:380` · `campaign_evaluation_time_unavailable`→`:382` · `campaign_portfolio_version_mismatch`→`:387` · `campaign_capacity_from_future`→`:389` · `campaign_risk_unavailable`→`:539`,`:542` · `campaign_budget_exhausted`→`:545` · `campaign_budget_exceeded`→`:632` | hard-block / threshold(0) | 미측정 | **제외(불변식)** — 앞 5개는 정합·PIT, 뒤 3개는 **캠페인 리스크 캡**(캡은 캡이다) |
| **사이징 엣지 0** | `edge_not_selectable`→`risk/sizing.py:413` (`edge_sizing` 이 `EdgeSizing(0.0,"armed_gated")` 반환, `risk/edge_policy.py:61-62`) | threshold(0) | 미측정 | NO — **이미 연속의 0 끝점**: `edge_sizing` 자체가 연속 배수이고 0 일 때만 거부로 귀결 |
| **사이징 청산·레버리지** | `liquidation_buffer_unavailable`→`risk/sizing.py:586`,`:670`,`:673` · `position_leverage_exceeds_safe`→`:593` | hard-block | 미측정 | **제외(불변식 — 청산거리·레버리지 캡)** |
| **08 ADD 정체·정합** | `manage_intent_payload_digest_mismatch`→`risk/management.py:204` · `intent_stale`→`:206` · `position_identity_mismatch`→`:208` · `position_symbol_mismatch`→`:210` · `position_side_mismatch`→`:212` · `edge_cell_key_mismatch`→`:214` · `leg_already_consumed`→`:288` · `stale_position_version`→`:290` | hard-block | 미측정 | **제외(불변식)** — 정체·버전·소비 정합 |
| **08 ADD 공통 재사용(06 동형)** | `edge_not_selectable`→`risk/management.py:222` · `edge_not_selectable_after_current_cost`→`:235` · `edge_capacity_unavailable`→`:237` · `execution_not_feasible`→`:239` · `risk_style_unconfigured`→`:241` · `portfolio_snapshot_from_future`→`:245` · `correlation_cluster_unknown`→`:260` · `venue_bracket_unusable`→`:264` | hard-block/threshold | 미측정 | 06 과 **동일 판정** — 전환 시 두 레인을 함께 고치지 않으면 ADD 쪽에 절벽이 남는다(§3-J) |
| **08 ADD 수수료 바닥** | `add_rung_reward_under_fee_floor`→`risk/management.py:375` | threshold | 미측정 | NO — **R-S13 과 동형**(§5 R-M9). 경제 바닥 전환 시 함께 |
| **05 watcher 정합·가용성** | `snapshot_symbol_mismatch`→`entry/watcher.py:161` · `snapshot_precedes_scenario`→`:163` · `leg_not_watchable`→`:165` · `leg_not_triggerable`→`:283` · `decision_clock_unavailable`→`:287` · `trigger_unavailable`→`:328` · `mark_freshness_unavailable`→`:314` | hard-block | 미측정 | **제외(불변식)** — 정합·시계·증거 가용성 |
| **05 watcher 타이밍(사건 미발생)** | `trigger_not_before_pending`→`entry/watcher.py:293` · `confirmation_no_longer_valid`→`:348` | hard-block | 미측정 | NO 이나 **스케일러 부적합** — 아직 사건이 없는 것이지 믿음이 약한 것이 아니다(§4 W-E 와 동일) |
| **05 watcher 쿨오프** | `quarter_boundary_cooloff`→`entry/watcher.py:378` | threshold | 미측정 | §4 W-D 와 동일 행(전환 가능·우선순위 낮음 — 지연이지 폐기가 아니다) |

**이 절의 검증 명령**(재현 가능):
`grep -nE 'reasons\.append\(\s*"' risk/engine.py risk/management.py` ·
`grep -nE '_traced\(trace,\s*"' risk/sizing.py` ·
`grep -nE '_(defer|noop)\(\s*"' entry/watcher.py` —
2026-09-13 실행 시 각각 19·26·15·14 개의 **distinct** 사유 코드가 나오며, §3~§5 와 본 절을 합쳐
**전부 표에 등재**된다(미등재 0).
