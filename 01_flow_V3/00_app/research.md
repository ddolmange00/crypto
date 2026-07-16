---
type: research
status: active
updated: 2026-07-16
component: 00_app
tags: [crypto, flow_v3, app, orchestration, runtime, shadow]
authority: implementation research
goal: Goal.md
---

# 00_app - 구현 자료조사

## 0. 조사 결론

00은 비즈니스 로직을 가진 엔진이 아니라 **프로세스 수명주기와 루프 스케줄만 소유하는 조립층**이다.
따라서 00부터 시작한다는 의미를 다음 두 단계로 고정한다.

1. **지금:** 01~10이 맞춰야 할 런타임 계약, 실패 방향, 동시성, 상태 쓰기 권한, 건강 상태를 확정한다.
2. **01~10 구현 후:** 실제 public API만 주입해 00 생산 코드를 조립한다. 미구현 하위층을 대신하는 stub,
   fallback runtime, 구 `bot.py` 호출은 만들지 않는다.

이 순서가 필요한 근거는 `Goal.md:15`, `PLAN.md:123`, `PLAN.md:301-304`가 00을 마지막 조립으로
명시하기 때문이다. 00 루프를 먼저 구현하면 존재하지 않는 01~10 API를 흉내 내는 평행 경로가 필연적으로
생긴다. 반대로 런타임 계약을 먼저 고정하면 각 층을 그 계약에 맞춰 구현할 수 있다.

## 1. 확인한 현재 상태

### 1.1 V3 목표와 코드 재고

- `01_flow_V3/00_app/Goal.md`는 boot, scan, scenario watch, position, reconcile, admin/export를 정의한다.
- `00_auto_trade/00_app/`에는 현재 `README.md`만 있고 생산 코드는 없다.
- `00_auto_trade/README.md`는 존재하지 않는 전략 roster와 scenario builder를 현재형으로 기술한다.
- `tests/test_auto_trade_scenario_families.py`는 존재하지 않는 `00_auto_trade/04_scenario/*.py`를
  `sys.path`에 직접 넣어 import한다. 현재 테스트 수집 자체를 깨뜨릴 수 있는 docs-ahead-of-code 잔재다.
- Python 런타임은 3.9.6이고 `pyproject.toml`도 `>=3.9`를 지원 범위로 선언한다.

### 1.2 숫자형 디렉터리는 Python API가 될 수 없다

`importlib.import_module("00_auto_trade.00_app")`는 파일시스템 탐색으로 성공하지만,
`from 00_auto_trade.01_observe import ...` 같은 일반 import 문은 문법 오류다. 숫자형 하위 폴더를 그대로
생산 패키지로 쓰면 모든 층간 호출이 문자열 import에 의존하고 타입 검사, IDE 탐색, 리팩터링이 약해진다.

**채택 구조:** 번호 폴더는 설계/층 인덱스로 유지하고, 생산 Python은
`00_auto_trade/src/auto_trade/{app,observe,levels,strategy,scenario,entry,risk,execute,manage,learn,infra}`에 둔다.
실행점은 `PYTHONPATH=00_auto_trade/src python -m auto_trade.app`이고, 테스트는 `tests/auto_trade/`에서
정상 import를 사용한다. 최종 패키징 때 root `pyproject.toml`에 package-dir을 연결한다.

### 1.3 라이브 자산은 부품이지 호출 대상이 아니다

현재 `bot.py`는 많은 env 분기와 thread 생성, Telegram, scan, WS, reconcile을 한 진입점에서 조립한다.
`bot_app/loops.py`에는 재사용 가치가 있는 loop/supervisor 아이디어가 있지만 V3가 직접 import하면 구 런타임에
결합된다. 하베스트는 알고리즘과 테스트 벡터를 새 계약으로 옮기는 방식만 허용한다.

| 현재 자산 | 확인된 상태 | V3 처분 |
|---|---|---|
| `trade/infra/state/singleton_guard.py` | `flock` FD를 생존 동안 보유, 경합 시 exit 2. 다만 env로 guard OFF 가능 | 알고리즘 EXTRACT. V3에서는 비활성 토글 제거, lock path는 typed settings로 주입 |
| `bot_app/loops.py:815+ ThreadSupervisor` | worker 사망 재기동/경보, supervisor 자신은 미감시 | crash budget 아이디어 EXTRACT, 외부 liveness 계약 추가 |
| `bot_app/loops.py:_scan_loop` | 구 scan과 전역 `_state`에 결합 | REWRITE. V3 public port만 호출 |
| `bot_app/state.py` | 전역 mutable singleton과 다수 lock | DELETE-AT-CUTOVER 후보. V3는 typed runtime state와 store API 사용 |
| `bot_app/background_admin.py` | export 스케줄과 live 데이터 조립 결합 | display-only exporter 계약만 EXTRACT |
| `bot.py` thread/env wiring | 다수 `*_ENABLED` 경로와 구 컴포넌트 결합 | cutover 후 엔트리 교체, 직접 재사용 금지 |

## 2. 외부 자료에서 확인한 원칙

### 2.1 구조적 동시성과 Python 3.9 호환

Python 공식 문서의 `asyncio.TaskGroup`은 첫 비취소 예외에서 sibling task를 취소하고 예외를 묶는
구조적 동시성을 제공하지만 Python 3.11부터다. 현재 3.9에서는 이를 사용할 수 없다.
`asyncio.Queue(maxsize>0)`는 `put()`을 block시켜 backpressure를 제공하지만 `Queue.shutdown()`은
Python 3.13 기능이다.

**결정:** V3 00은 Python 3.9에서 동작하는 `asyncio` 단일 event loop를 사용하고 다음을 자체 계약으로 둔다.

- task registry + done callback으로 worker 종료를 즉시 감지
- cooperative `asyncio.Event` shutdown
- bounded `asyncio.Queue`
- timeout은 `asyncio.wait_for`
- cancellation cleanup 후 `CancelledError` 재전파
- queue 종료는 sentinel이 아니라 stop event + producer 종료 + `queue.join()` 순서로 처리

출처:
- Python asyncio tasks: https://docs.python.org/3/library/asyncio-task.html
- Python asyncio queues: https://docs.python.org/3/library/asyncio-queue.html

### 2.2 이벤트 기반 코어의 핵심은 event bus가 아니라 결정론과 복구성

NautilusTrader 공식 아키텍처는 DDD, ports/adapters, event-driven messaging, crash-only recovery를
사용하고 reliability를 성능보다 앞에 둔다. 중요한 부분은 거대한 event bus가 아니라 다음 불변이다.

- 동일 입력은 동일 상태 전이
- 외부 상태는 재시작 때 reconcile
- retry는 idempotent
- invalid data는 fail-fast 또는 명시적 degraded state
- producer가 publish하기 전에 cache/state를 먼저 일관되게 갱신

V3 코어6에는 전면 event bus가 과하다. 따라서 typed ports + 얇은 scheduler를 쓰되 위 불변을 계약과
테스트로 가져온다.

출처:
- NautilusTrader architecture: https://nautilustrader.io/docs/latest/concepts/architecture/
- NautilusTrader live/reconciliation: https://nautilustrader.io/docs/latest/concepts/live/

### 2.3 shadow 데이터와 주문 host는 별도 신뢰 경계다

Binance USD-M Futures 공식 문서는 공개 market stream의 mainnet WSS가
`wss://fstream.binance.com`임을 명시한다. 이는 공개 시세 입력이고 서명 주문 권한이 아니다.

**결정:**

- 01/10의 public GET/WSS adapter는 mainnet 공개 market-data host를 사용할 수 있다.
- 07의 order adapter host allowlist는 paper 내부 simulator 또는 Binance demo/testnet만 허용한다.
- market-data URL을 order client에 전달할 수 없도록 설정 타입을 분리한다.
- 00은 broker URL 문자열을 다루지 않고 이미 검증된 port만 받는다.

출처:
- Binance USD-M WebSocket market streams:
  https://developers.binance.com/docs/derivatives/usds-margined-futures/websocket-market-streams

## 3. 00 런타임 모델

### 3.1 실행 상태

```text
CREATED
  -> STARTING       singleton 획득, settings 검증
  -> RECONCILING    stores 열기, broker/state 정합
  -> RUNNING        루프 시작
  -> DEGRADED       신규 위험 증가 차단, manage/reconcile 유지
  -> STOPPING       producer 중단, queue drain, worker cancel
  -> STOPPED
  -> FAILED         boot 불변식 위반 또는 crash budget 소진
```

`DEGRADED`는 별도 매매방식이 아니라 런타임 건강 상태다. env on/off 대상이 아니다.

### 3.2 루프와 쓰기 권한

00은 raw JSON을 쓰지 않는다. store mutation은 소유층의 atomic API를 호출한다.

| 루프 | 읽기 | 변경 요청 | 금지 |
|---|---|---|---|
| scan | 01 snapshot, 02 levels | 03 evaluate, 04 enqueue | order submit |
| scenario_watch | 04 active scenarios, 01 fresh mark | 05 transition/fire | 좌표 재계산 |
| position | 07 positions, 04 inheritance | 08 decide -> 06 -> 07 | 08 action 직접 submit |
| reconcile | 07 broker snapshot, 10 state | 07 reconcile result -> 10 atomic sync | 추정 fill 생성 |
| admin/export | 01/04/09 read model | 전용 display JSON atomic replace | trading state mutation |

### 3.3 cadence는 수치보다 freshness 관계가 먼저다

고정 `scan=60s`, `manage=5s`를 이론값으로 박는 것보다 각 입력의 freshness budget과 관계를 고정해야 한다.

- fire: 필요한 mark/orderbook/confirm 필드가 모두 style별 max-age 안에 있어야 한다.
- scan overrun: 동일 scan을 겹쳐 실행하지 않고 한 번 coalesce한다.
- watch backlog: 오래된 이벤트를 순서대로 모두 실행하지 않고 scenario 최신 상태로 재평가한다.
- manage/reconcile: scan이 degraded여도 계속 돈다.
- queue는 bounded이며 overflow를 조용히 drop하지 않는다. enqueue 거부 + health/alert로 노출한다.

실제 interval 숫자는 10 typed numeric settings에서 시작값을 주고 Stage 2에서 튜닝한다. 행동 경로를 바꾸는
env toggle은 만들지 않는다.

## 4. 실패 방향 매트릭스

| 실패 | 신규 진입 | 보유 포지션 | 런타임 |
|---|---|---|---|
| observe partial | 필요한 필드가 없으면 DEFER/FLAT | 사용 가능한 안전 데이터로 관리 | scan 계속 |
| observe stale | fire 금지 | add 금지, 보호/축소만 허용 | DEGRADED |
| scenario build 예외 | 기존 active scenario 보존 | 영향 없음 | 경보 후 다음 scan |
| kill/risk state 손상 | fail-CLOSED | reduce-only/protective exit 허용 | DEGRADED |
| broker timeout/unknown | 동일 decision key 재전송 금지, reconcile 대기 | 보호 상태 확인 우선 | DEGRADED |
| reconcile snapshot stale | destructive sync 금지 | 기존 보호 유지 | 재시도/backoff |
| worker 1회 예외 | 해당 tick 실패 | 다른 필수 worker 유지 | supervisor 재기동 |
| worker crash budget 소진 | 신규 진입 정지 | manage/reconcile 생존 시 유지 | FAILED + 외부 경보 |
| supervisor 자체 정지 | 판단 불가 | 판단 불가 | 외부 watchdog이 process 실패 처리 |

`fail-soft`는 예외를 숨긴다는 뜻이 아니다. 해당 tick을 실패로 기록하고 시스템을 명시적 상태로 전이하되,
kill/unknown order/stale data 같은 위험 증가 경로는 fail-closed한다.

## 5. idempotency와 tick 원자성

00은 주문 key를 만들지 않지만 호출의 재진입 단위를 보장해야 한다.

- scan tick: `(symbol, snapshot_watermark, strategy_revision)`
- scenario decision: `(scenario_id, scenario_revision, leg_role, trigger_event_id)`
- manage decision: `(position_id, position_revision, manage_cycle_id)`
- broker intent: 05가 만든 immutable `decision_id` + 07의 persistent `client_order_id`

같은 watch tick이 재실행되어도 05는 같은 terminal leg에서 새 decision을 만들 수 없다. broker 응답이
UNKNOWN이면 local state를 REJECTED로 확정하지 않고 07 reconcile이 terminal state를 결정한다.

## 6. supervisor와 외부 liveness

현재 live `ThreadSupervisor`는 worker를 감시하지만 자기 자신은 감시하지 못한다고 코드에 명시돼 있다.
1시간 Telegram heartbeat는 관측 신호일 뿐 복구 제어가 아니다.

V3는 다음 두 층을 둔다.

1. **in-process task supervisor:** worker별 restart budget, exponential backoff, 필수/비필수 구분.
2. **out-of-process watchdog contract:** health heartbeat 파일의 monotonic timestamp를 5분 이내 검사하고,
   오래되면 프로세스를 실패로 간주한다. launchd/systemd 등록은 10 infra 배포 슬라이스가 소유한다.

자동 재시작 뒤에도 singleton/reconcile boot 경로를 반드시 다시 거치므로 crash recovery와 정상 start가 같다.

## 7. boot와 shutdown 순서

### Boot

1. typed settings parse + mode 검증 (`paper|binance_virtual` only)
2. singleton acquire exactly once (primitive=10, call site=00)
3. stores open/integrity check
4. broker adapter construct and endpoint validation
5. broker/state reconcile
6. kill/risk/data health load
7. no-risk-increase 상태에서 workers start
8. 첫 coherent snapshot 후 RUNNING

### Shutdown

1. 신규 scan/fire producer stop
2. new risk increase 차단
3. in-flight decision 상태 journal
4. reconcile 1회
5. queues join with timeout
6. worker cancel + cleanup
7. stores flush/close
8. singleton FD release

## 8. shadow 운영 경계

대표님이 원하는 장기 shadow는 `paper` 모드의 정상 운영 목적이다. `Goal.md:101`의 “Stage-2 전 장기 수집
금지”는 최신 대표님 의도와 충돌하므로 Goal 개정 대상이다. 다만 shadow 성과가 실거래 전환을 자동 승인하는
문구는 프로젝트 영구 mainnet-order 금지와 충돌한다.

- paper: mainnet 공개 시세 + 실제 book/trade 입력 + simulator fill/cost/latency
- binance_virtual: testnet 주문 수명주기 검증
- mainnet signed order: 타입/adapter/flag 자체가 존재하지 않음
- shadow와 live `bot.py` 동시 실행 시 state root를 분리하고, cutover 때만 공용 singleton으로 상호배제

## 9. 교차층 선결 계약

00을 구현하기 전에 아래가 실제 코드로 존재해야 한다.

- 01: coherent `ObservationFrame`, field freshness, `TradeabilityState`
- 02: immutable `LevelBook`
- 03: `StrategyOpinion[]`, `FLAT`, strategy roster state
- 04: `Scenario`, queue transition API, `OpportunityArbiter`
- 05: idempotent `evaluate_scenario`
- 06: immutable `RiskApproval` 또는 deny
- 07: persistent exactly-once broker intent + reconcile
- 08: same-tick single `ManageAction` priority
- 09: append-only journal/read model
- 10: typed settings, stores, singleton, health sink

## 10. 반영할 적대 검수 결과

다음 finding은 00 plan의 필수 입력으로 채택한다.

- loop x store write authority와 lock 계약 부재
- failure matrix 부재
- bounded backpressure와 overrun 정책 부재
- tick-level idempotency 부재
- singleton primitive/call-site 소유권 중복
- supervisor self-death를 1h heartbeat가 해결한다는 과장
- shadow public-data와 order-host 타입 경계 부족
- cutover 때 구/신 런타임 이중 발주 가능성

또한 전체 V3 검수에서 확인된 `TradeabilityState`, `OpportunityArbiter`, `EdgeEstimate`,
`ExecutionFeasibility`, `AcceptanceSpec`은 각 소유층 plan에 넣고 00 health/read model이 결과만 소비한다.

## 11. 기각한 아이디어

- 00 먼저 생산 stub을 만들고 나중에 갈아끼우기: 이중 경로를 만든다.
- 전면 event bus: 코어6 규모에서 디버깅/복구 복잡도가 이득보다 크다.
- worker별 env ENABLED: 하나의 시스템이라는 대표님 계약 위반.
- supervisor 무제한 재시작: crash loop로 상태를 반복 훼손한다.
- queue overflow silent drop: 기회 손실과 상태 불일치를 숨긴다.
- `except Exception: continue`만으로 fail-soft 구현: 건강 상태와 위험 방향이 사라진다.
- dashboard/Telegram command에서 trading state 직접 변경: 주문 단일경로 우회다.

## 12. 연구 산출 결정

1. 생산 package는 `00_auto_trade/src/auto_trade/`의 유효한 Python 이름을 사용한다.
2. 00은 asyncio 단일 event loop + typed ports를 사용한다.
3. 00 생산 구현은 01~10 public API가 존재한 뒤 수행한다.
4. 지금 작성하는 contract tests는 fake port를 사용하되 생산 runtime stub은 만들지 않는다.
5. 장기 shadow는 명시 기동 가능한 paper 정상 모드다.
6. mainnet 공개 market data와 signed order endpoint는 서로 다른 타입/adapter로 분리한다.
7. 운영 건강 악화는 `DEGRADED` 상태로 나타내며 env 토글로 우회하지 않는다.

