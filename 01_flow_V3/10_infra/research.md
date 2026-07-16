---
type: research
status: active
updated: 2026-07-16
component: 10_infra
---

# 10_infra 자료조사

## 1. 핵심 판단

인프라의 목표는 “프로세스가 떠 있음”이 아니라 **불완전한 외부 상태에서 위험을 늘리지 않고, 재시작 때마다
동일 recovery 경로를 거쳐 단 하나의 owner가 정확한 상태를 회복하는 것**이다. 특히 shadow의 공개 mainnet
데이터 사용과 mainnet 주문 금지는 hostname 문자열 하나로 구분하지 말고 client capability 자체를 분리해야 한다.

## 2. 기존 구현 검증

### 재사용할 자산

- `trade/infra/state/singleton_guard.py`: flock, stable inode, nofollow, regular-file validation.
- `trade/infra/common/atomic_io.py`: pid-unique temp + replace의 단일 파일 torn-write 방지.
- WS sequence/orderbook sync, reconnect, REST baseline 패턴.
- binance virtual constructor endpoint allowlist와 settings validation.
- position/scenario/maker/risk/kill persistence의 도메인 migration 자료.
- safety invariant scripts와 secret sentinel tests.

### 확인된 결함

1. 기존 Goal mode에 대표님이 요구한 public mainnet-data `shadow`가 없고 paper/testnet만 적혀 있다.
2. Goal은 stale을 이름만 언급하고 field max-age/coherent watermark/source disagreement와 행동 state machine이 없다.
3. 보호주문 재무장 실패를 warning+계속으로 두면 open position이 무방비인데도 READY가 될 수 있다.
4. V3 cutover에 old queue/state schema migration과 open position owner transfer가 없다.
5. JSON store가 여러 개라 reservation/order/fill/position을 한 transaction으로 바꿀 수 없다.
6. singleton/WS/reconcile correctness가 env OFF 가능한 legacy pattern을 갖고 있다.
7. 기존 WS client는 public mainnet과 testnet base를 같은 class argument로 받고 capability가 타입으로 분리되지
   않는다. V3에서는 read-only public client와 testnet account client를 별도 Protocol로 둔다.
8. state store별 revision/fencing token이 없어 stale worker write를 전역적으로 막기 어렵다.

## 3. Binance 공식 근거

- public USD-M market REST는 ticker/bookTicker 등 credential-free endpoint를 제공한다.
- market stream은 event time/sequence를 제공하지만 reconnect 후 local baseline과 gap detection이 필요하다.
- Contract Info stream은 contract status와 bracket 변화 정보를 보내므로 06 approval bracket version을
  invalidate하는 입력이다.
- WebSocket API 응답에는 request-weight limit/count가 포함되고 REST도 endpoint별 weight가 다르다.
- bookTicker 문서는 RPI order가 공개 book에 보이지 않는다고 명시한다. shadow fill model이 공개 depth를
  완전한 venue liquidity로 오인하면 안 된다.

참고:

- [Binance USD-M Symbol Price Ticker](https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Symbol-Price-Ticker-v2)
- [Binance USD-M Book Ticker](https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Symbol-Order-Book-Ticker)
- [Binance USD-M Contract Info Stream](https://developers.binance.com/docs/derivatives/usds-margined-futures/websocket-market-streams/Contract-Info-Stream)

## 4. crash-only 근거

Crash-only 설계는 정상 startup과 crash recovery를 같은 경로로 만들고, request에 TTL/idempotency context를
포함하며, state를 dedicated durable store에서 replay하도록 권한다. non-idempotent exchange effect는 blind retry가
아니라 07 reconcile로 복구한다.

- [Candea and Fox, Crash-Only Software](https://www.usenix.org/legacy/events/hotos03/tech/full_papers/candea/candea.pdf)

## 5. HealthSnapshot 설계

source별 `(sequence, event_time, received_at, baseline_id, freshness)`를 보존한다. coherent snapshot은 필요한
필드의 minimum available watermark에서 만들어 미래 field 하나가 과거 field와 섞이지 않게 한다.

hard health:

- store corruption/unavailable
- owner lease lost/fencing mismatch
- mark/index divergence bound 초과
- orderbook gap/no baseline
- account/order reconcile unknown
- protection debt
- exchange status not TRADING

soft health는 latency 상승, source disagreement, rate budget low 등이며 신규진입 tighten/halt로 연결한다.

## 6. durable transaction

SQLite WAL을 Stage-1 reference store로 사용하면 approval consume, outbox append, reservation transition을 한 local
transaction으로 묶을 수 있다. adapter effect는 DB와 원자화할 수 없으므로 SUBMITTING outbox를 먼저 commit하고
same client id reconcile한다. production scale 변경 시에도 이 semantic transaction을 보존한다.

## 7. 창의적 보완 아이디어

### 채택

1. **Fencing token everywhere**: singleton PID가 아니라 monotonic runtime epoch를 모든 mutable event에 묶는다.
2. **Recovery proof manifest**: startup 단계별 input/output digest와 pass/fail을 한 artifact로 남겨 READY 근거를
   재현한다.
3. **Priority rate budget**: protection/query/reconcile, order, public snapshot, bulk research 순으로 token bucket을
   분리한다.
4. **Shadow capability test**: public client object에 sign/submit attribute 자체가 없음을 architecture test한다.
5. **State conservation audit**: reservation+position risk, order cumulative fill, journal accounting 합을 주기적으로
   교차 검증한다.
6. **Quarantine migration**: checksum/identity가 맞지 않는 legacy row는 삭제하지 않고 quarantine table로 옮겨
   신규entry를 halt한 채 owner 검토 가능하게 한다.
7. **Progress-aware supervisor**: heartbeat가 살아도 sequence/reconcile progress가 멈추면 degraded로 전환한다.

### 기각

- mainnet data를 위해 signed mainnet client 재사용.
- protection rearm 실패 후 warning만 하고 READY.
- env OFF로 singleton/reconcile/idempotency 비활성화.
- old/new tree 동시 state write.
- corrupt JSON을 빈 상태로 덮어쓰기.
- reconnect만 되면 fresh로 간주.

## 8. 기존 파일 처분

| 자산 | 판정 | 처리 |
|---|---|---|
| singleton flock core | EXTRACT/HARDEN | mandatory runtime lease + fencing |
| atomic JSON | KEEP AS EXPORT | transaction authority는 SQLite store |
| WS market client | SPLIT/REWRITE | public read-only vs testnet account client |
| position/scenario/order stores | MIGRATE | versioned transactional aggregates |
| kill/risk persistence | MIGRATE | fail direction + monotonic epoch |
| endpoint allowlist | EXTRACT | execute adapter constructor invariant |
| env feature toggles | DELETE/CONSOLIDATE | strategy state/numeric/operational config only |
| dormant no-consumer state | REJECT | 실 consumer 없으면 이식 안 함 |

## 9. AcceptanceSpec

1. shadow public client에 credential/sign/submit surface 0.
2. execute mainnet/unknown host는 network/sign call 0 + RuntimeError.
3. every crash point restart yields before-or-after transaction, never partial.
4. singleton/fencing stale worker write rejected.
5. corrupt store with no position -> HALT_NEW; with position -> PROTECTIVE_ONLY.
6. protection debt/reconcile unknown에서 READY 불가.
7. WS reconnect without baseline remains stale.
8. rate exhaustion reserves protection/query budget and halts new entry.
9. secret sentinel absent from exception/log/export.
10. cutover old/new simultaneous submit/state owner impossible.

