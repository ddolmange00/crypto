---
type: research
status: active
updated: 2026-07-16
component: 07_execute
---

# 07_execute 자료조사

## 1. 핵심 판단

실행층의 정확성은 HTTP 호출 성공률이 아니라 **하나의 거래 의도가 불확실한 네트워크·재시작·부분체결
환경에서도 경제적 효과를 정확히 한 번만 발생시키는가**로 평가해야 한다. 분산시스템 관점에서 외부 거래소
효과 자체를 원자 커밋할 수 없으므로, 현실적인 계약은 durable intent/effect ledger + deterministic key +
at-least-once observation + idempotent delta projection이다.

공격적 운용은 이 계약을 약화할 이유가 아니다. 중복 체결과 유령 reject는 edge를 직접 파괴한다.

## 2. 기존 구현 검증

### 재사용할 자산

- `trade/execute/base.py`의 immutable OrderRequest/OrderResult, Position 모델과 Broker Protocol 방향.
- `trade/execute/binance_virtual.py`의 testnet URL allowlist, client order id, order query, user-state reconcile.
- paper broker의 fee/slippage/position accounting과 atomic position persistence 일부.
- pending maker registry, order query normalization, native protection의 도메인 지식.

### 확인된 결함

1. `trade/execute/risk_submit.py:94-101`은 risk boolean 검사와 broker call이 분리되어 그 사이 kill/portfolio
   변경을 막지 못한다.
2. `trade/execute/base.py:29-34`의 OrderStatus에는 UNKNOWN/CANCELED/EXPIRED가 없어 transport uncertainty를
   표현할 수 없다.
3. `trade/execute/paper_broker.py:247-268`은 client_order_id를 order_id로 사용하지만 completed/inflight
   payload ledger를 조회하지 않고 체결한다. 동일 key 재호출이 position을 두 번 변경한다.
4. `trade/execute/binance_virtual.py:1695-1748`은 lost-response reconcile을 MARKET에만 제한하고 query 실패나
   NEW를 REJECTED로 반환한다. `tests/test_coid_idempotency_reconcile.py:201-225`도 이 위험한 동작을 고정한다.
5. 같은 파일의 fill 적용은 현재 executedQty를 반영하지만, 이후 reconcile에서 더 큰 exchange qty를 adopt할
   때 보호주문 수량을 항상 재무장하는 공통 invariant가 없다.
6. legacy 실행 책임이 executor, risk_submit, paper/binance broker, pending maker, leg2 placement에 분산되어
   raw request를 받는 평행 효과 경로가 많다.
7. env OFF로 lost-response reconcile과 persistence를 끄는 회귀 경로가 남아 있다. V3에서는 correctness
   invariant를 끄는 env를 만들지 않는다.

## 3. 공식 거래소 근거

Binance 공식 문서는 matching engine 응답 timeout과 5xx가 주문 실패를 뜻하지 않으며 execution status가
unknown일 수 있다고 명시한다. user data stream에 상태가 없으면 client order id로 query해야 한다. USD-M
Query Order는 `origClientOrderId`를 지원하고, user stream의 TRADE_LITE/ORDER_TRADE_UPDATE는 last fill과
cumulative order 상태를 결합할 근거를 제공한다.

- [Binance API timeout and 5xx semantics](https://github.com/binance/binance-spot-api-docs/blob/master/web-socket-api.md)
- [Binance USD-M Query Order](https://developers.binance.com/docs/derivatives/usds-margined-futures/trade/websocket-api/Query-Order)
- [Binance USD-M Query Current Open Order](https://developers.binance.com/docs/derivatives/usds-margined-futures/trade/rest-api/Query-Current-Open-Order)
- [Binance USD-M Trade Lite event](https://developers.binance.com/docs/derivatives/usds-margined-futures/user-data-streams/Event-Trade-Lite)

실무 사례에서도 timeout 뒤 user stream ACK가 도착했는데 예약된 retry가 같은 client id를 재전송해 duplicate
reject를 만든 문제가 확인됐다. 해결 방향은 timeout을 ambiguous로 유지하고 retry를 reconciliation과
조정하는 것이다.

- [NautilusTrader Binance timeout duplicate issue](https://github.com/nautechsystems/nautilus_trader/issues/4215)

## 4. Shadow 체결 연구

### passive fill

limit fill은 단순히 candle low/high가 price를 통과했는지로 결정할 수 없다. queue ahead, 같은 가격의 실제
aggressive volume, cancellation 위치, latency를 추적해야 한다. 보수적 기본은 back-of-queue이고, 취소량
전체를 내 앞 queue 감소로 인정하면 안 된다.

### adverse selection

passive 주문은 체결 직후 불리한 방향으로 가격이 움직이는 picked-off 조건과 연관된다. fill probability와
가격 경로를 독립으로 시뮬레이션하면 단기 전략 수익을 과대평가한다. 따라서 fill마다 100ms/1s/5s/30s
markout과 spread capture를 함께 기록해야 한다.

### aggressive fill

market 주문은 arrival mid 또는 last price 전량체결이 아니라 반대편 depth를 순서대로 소진한다. qty가
보이는 depth를 넘으면 partial/impact 또는 reject/defer가 되어야 하며 latency 동안 발생한 book move를
gap-through로 비용에 포함한다.

근거:

- [Market Simulation under Adverse Selection](https://arxiv.org/abs/2409.12721)
- [Deep Learning Approach to Estimating Fill Probabilities](https://business.columbia.edu/sites/default/files-efs/citation_file_upload/deep-lob-2021.pdf)
- [Bridging the Reality Gap in Limit Order Book Simulation](https://arxiv.org/abs/2603.24137)

## 5. 상태·원장 설계

### 효과 원장 row

```text
client_order_id PK
approval_id UNIQUE
payload_digest
state, state_version
cumulative_filled_qty, avg_fill_price, cumulative_fee
venue_order_id, last_venue_sequence
created_at, updated_at, terminal_at
reconcile_attempts, last_error_class
```

### 이벤트 키

venue trade id가 있으면 `(venue, symbol, order_id, trade_id)`, 없으면
`(client_order_id, cumulative_filled_qty, event_time, payload_digest)`를 보수적 fallback으로 사용한다.
projection은 새 cumulative qty와 저장값의 양의 차이만 적용한다.

### crash points

1. SUBMITTING 커밋 전 crash: adapter 미호출, 안전하게 재평가 가능.
2. SUBMITTING 커밋 후 호출 전 crash: UNKNOWN으로 취급하고 query 후 수렴.
3. venue effect 후 응답 전 crash: 동일 key query, 새 주문 금지.
4. ACK 저장 후 fill projection 전 crash: event replay가 delta 1회 적용.
5. position 적용 후 ledger event commit 전 crash: 하나의 DB transaction 또는 outbox/projector idempotency 필요.

## 6. 창의적 보완 아이디어

### 채택

1. **Execution proof bundle**: 각 주문에 approval digest, arrival book id, latency sample, model/adapter version,
   fill event ids를 묶어 09가 성과를 execution quality와 분리한다.
2. **Optimism budget**: shadow passive fill은 front/back queue 두 경계를 함께 계산하고 운영 평가는 보수적
   경계, 연구는 interval로 보고한다.
3. **Protection debt**: open qty와 protected qty 차이를 1급 위험량으로 추적해 0이 아니면 entry/add를 막고
   supervisor 우선순위를 올린다.
4. **Ambiguity budget**: UNKNOWN order 수, age, reserved risk를 집계해 한도를 넘으면 신규진입 중지한다.
5. **Counterfactual router journal**: 실제 선택 주문 외 market/limit 대안의 예상 shortfall을 기록하되
   실행 분기를 만들지 않고 09 calibration 데이터로만 사용한다.
6. **Venue filter proof**: tick/step rounding 전후 geometry와 위험 감소 여부를 evidence에 저장한다.

### 기각

- timeout을 reject로 바꾸고 새 UUID로 재주문.
- candle touch면 passive order 전량체결.
- 공개 mainnet data 사용을 mainnet order client 허용으로 확대.
- strategy별 broker/executor.
- minNotional을 맞추기 위한 quantity 반올림 증가.
- correctness invariant를 env OFF로 비활성화.

## 7. 기존 파일 처분

| 기존 자산 | 판정 | 처리 |
|---|---|---|
| base Broker/Order models | EXTRACT/REWRITE | 공통 typed events와 ApprovedOrder로 축소 |
| paper position accounting | EXTRACT | idempotent projector 뒤로 이동 |
| paper immediate fill | REWRITE | shadow depth/queue model로 교체 |
| Binance virtual allowlist/client | EXTRACT | testnet adapter 내부에 격리 |
| lost response flag path | DELETE-AT-CUTOVER | 항상 UNKNOWN/reconcile하는 상태기계로 교체 |
| pending maker registry/query | MERGE | 단일 effect ledger/order lifecycle로 통합 |
| leg2 placement direct submit | DELETE-AT-CUTOVER | 05->06->07 동일 경로 |
| executor raw broker call | DELETE-AT-CUTOVER | ApprovalConsumer 단일 진입점 |
| execution correctness env flags | DELETE/CONSOLIDATE | 모델 수치 config만 유지 |

## 8. AcceptanceSpec

1. concurrent consumer N개가 같은 approval을 받아도 adapter 호출 1회.
2. approval 뒤 kill epoch/version 변화면 adapter 호출 0.
3. same client id/same payload는 result replay, different payload는 reject.
4. 위 동작이 process restart 뒤에도 동일.
5. timeout/5xx/query fail/NEW는 UNKNOWN이며 새 key 제출 금지.
6. cumulative partial 0.005 -> late 0.010은 delta 0.005만 추가.
7. 보호수량이 open qty와 일치하기 전 entry/add 0.
8. shadow replay가 deterministic이고 stale/gapped book에서 낙관 fill 0.
9. aggressive qty가 depth capacity를 넘으면 전량 last-price fill 0.
10. mainnet order host 문자열·signer·fallback 0, testnet allowlist 위반 pre-sign raise.

