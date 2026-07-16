---
type: research
status: active
updated: 2026-07-16
component: 01_observe
tags: [crypto, flow_v3, observe, market-data, freshness, microstructure]
authority: implementation research
goal: Goal.md
---

# 01_observe - 구현 자료조사

## 0. 조사 결론

01의 핵심은 데이터 종류를 많이 모으는 것이 아니라 **서로 다른 속도의 시장 사실을 시점·출처·품질과 함께
운반하는 것**이다. 현재 `MarketSnapshot`처럼 값만 큰 객체에 붙이면 오래된 호가, 새 마크가격, 캐시된 OI,
마감 전 봉이 같은 시점의 사실처럼 보인다. 공격적 사이징은 이 오류를 증폭하므로 V3는 다음을 먼저 만든다.

1. 모든 관측값에 `event_time`, `received_time`, `source`, `sequence`, `quality`를 붙인다.
2. 한 scan의 `coherent_watermark`와 필드별 max-age를 함께 운반한다.
3. 데이터 상태와 시장 상태를 분리한다.
4. 01은 사실·파생사실만 만들고 전략 detector 실행은 03이 소유한다.
5. 값이 없거나 timestamp를 모르면 중립값을 만들어내지 않고 `MISSING/UNKNOWN_TIME`으로 표시한다.

## 1. Goal/plan 소유권 충돌

현재 `Goal.md:44-50`은 01이 detector를 실행해 `SignalDetectionFeed`를 만든다고 하지만 기존
`plan.md:11-14,29-30,117-126`은 01이 data-only이고 03이 snapshot을 평가한다고 적는다. 두 설계를 동시에
구현할 수 없다.

**채택 결정:**

- 01: source adapter, normalization, coherent snapshot, data/market-state facts
- 03: detector definition + detector evaluation + `SignalDetection[]` + `StrategyOpinion[]`
- 00: scan 순서만 조립

01이 detector callback을 실행하면 01이 전략 registry와 engine lifecycle을 알아야 하고 순환 의존이 생긴다.
또한 detector 실패를 data quality 실패와 구분하기 어렵다. 03이 실행을 소유하면 전략 ON/OFF와 필요한 필드
선언을 한곳에서 관리하면서 01은 어떤 전략이 꺼져도 동일한 시장 사실을 공급할 수 있다.

## 2. 현재 구현에서 확인한 자산과 결함

### 2.1 `MarketSnapshot`은 거대한 optional bag이다

`trade/observe/scanner/market_types.py:30-109`의 `MarketSnapshot`은 candles, mark, funding, OI, LSR,
orderbook, macro, microstructure, regime, news를 한 dataclass에 넣는다. 그러나 다음이 없다.

- snapshot 생성시각과 coherent watermark
- field별 event/receive timestamp
- source와 cache age
- invalid/missing/stale/gapped 구분
- orderbook sequence continuity
- source disagreement

`mark_price`와 `funding_rate`는 Optional도 아니어서 fetch 실패 시 `market_data.py:336-340,404-408`에서
15m 종가 또는 `0.0`으로 바뀐다. 이 fallback은 “현재 mark”와 “과거 closed candle”을 같은 필드에 섞고
실패를 숨긴다.

### 2.2 timestamp unknown이 fresh로 취급된다

`binance_live_client.py:70-110`의 `compute_staleness_meta`는 응답 timestamp가 없거나 parse 실패하면
`age=None`, `is_stale=False`, `is_blocked=False`를 반환한다. timestamp가 없는 값은 신선함을 증명하지
못하므로 risk-increasing consumer에는 fail-open이다.

V3는 `UNKNOWN_TIME`을 별도 quality로 만들고 신규 진입에 필요한 필드라면 사용할 수 없게 한다.

### 2.3 cache TTL과 market age가 섞여 있다

현재 client cache는 local fetch monotonic age를 관리하지만 exchange event age를 값 타입에 보존하지 않는다.
TTL 안의 캐시라는 사실은 market fact가 fresh라는 뜻이 아니다. V3는 다음 두 나이를 분리한다.

- `transport_age = received_now - event_time`
- `cache_age = read_now - received_time`

둘 중 하나라도 field policy를 넘으면 `STALE`이다.

### 2.4 forming bar 처리도 기능 토글이다

`market_data.py:162-181,237-248`은 forming bar drop을 env로 끌 수 있다. V3에서 closed-bar-only는
lookahead/repaint 방지 불변이며 방식 토글이 아니다. collector가 closed candle만 public snapshot에 내보내고,
forming candle이 필요한 microstructure consumer는 별도 `LiveBar` 타입을 사용해야 한다.

### 2.5 데이터 기능이 env 방식 스위치로 분산돼 있다

`market_data.py:258-333,348-370,388-402,439-458`에는 low-TF, HTF, basis, LSR percentile,
positioning, microstructure, liquidation estimate, news, parallel scan을 켜고 끄는 env 분기가 있다.
V3는 전략 ON/OFF 외 시스템 기능 토글을 두지 않는다.

- 코어 source는 항상 등록한다.
- credential이 필요한 선택 source는 capability가 없으면 `UNAVAILABLE`로 표시한다.
- 수집 주기·TTL·window·depth 같은 숫자만 typed settings로 둔다.
- parallelism은 00/10 runtime resource policy이며 01의 매매방식이 아니다.

### 2.6 재사용 가치가 있는 자산

| 자산 | 판정 | V3 사용 |
|---|---|---|
| `Candle` leaf type 분리 | EXTRACT | 타입 leaf 원칙은 유지, timestamp 의미를 open/close로 명확화 |
| public unauthenticated REST client | REWRITE | endpoint mapping/parse 벡터 재사용, typed result와 rate governor 적용 |
| shared rate governor | EXTRACT | 429/418 공유 cooldown, Retry-After. feature toggle 제거 |
| closed-bar fetch | EXTRACT | 불변으로 승격, env OFF 제거 |
| `approach_character.py` | MOVE-TO-03 | detector/evidence 계산이므로 03 소유, raw candle만 01 제공 |
| `orderbook.py` analyzer | MOVE-TO-03 또는 02 | raw normalized L2는 01, 해석 신호는 전략/evidence 소유 |
| `tradeability.py` | REWRITE | kill 포함/observe-only인 현재 read model을 data facts와 policy로 분리 |
| `market_state_score.py` | RESEARCH-ASSET | 6그룹 아이디어만 보존, 임의 score를 grade/size에 직접 연결 금지 |
| capitulation detector in execute | MOVE-TO-03 | execute 계층 import 제거, detector registry에서 평가 |

## 3. 공식 Binance 데이터 계약

### 3.1 로컬 order book

Binance USD-M 공식 문서는 다음 순서를 요구한다.

1. diff depth stream을 열고 이벤트를 buffer한다.
2. REST depth snapshot을 받는다.
3. snapshot `lastUpdateId`보다 오래된 event를 버린다.
4. 첫 event가 `U <= lastUpdateId <= u`를 만족해야 한다.
5. 이후 event의 `pu`가 이전 event `u`와 같아야 한다.
6. 수량은 delta가 아니라 해당 price level의 absolute quantity다.
7. 수량 0은 level 제거다.

`pu != previous_u`이면 book을 계속 쓰지 말고 resync해야 한다. sequence gap을 로그만 남기고 진행하면
spread/depth/imbalance/capacity가 모두 틀린다.

출처:
https://developers.binance.com/docs/derivatives/usds-margined-futures/websocket-market-streams/How-to-manage-a-local-order-book-correctly

### 3.2 공개 mainnet 데이터 경계

공식 public Futures market stream과 public REST depth는 인증 주문이 아니다. V3 shadow는 실제 시장의
호가·체결·마크·파생 데이터를 이 경로로 읽는다. 단, 01 adapter는 API key/secret/signature 인자를 받지
않고, 07 order adapter와 base URL 타입을 공유하지 않는다.

### 3.3 liquidation stream의 한계

Binance liquidation snapshot stream은 심볼별 1000ms 구간에서 최신 이벤트만 제공한다. 따라서 관측된
force-order 합을 “전체 청산량”으로 해석하면 undercount다. V3는 `LiquidationObservation.coverage`와
`source_kind=THROTTLED_SNAPSHOT`을 운반하고 단독 절대 notional gate로 쓰지 않는다.

## 4. 시장 미시구조 연구에서 가져올 것

최근 crypto futures L2 연구는 spread, top-N depth, imbalance로 먼저 liquidity state를 만들고 order flow는
그 상태 위에 incremental overlay로 평가하는 state-first 접근을 제시한다. 심볼별/상태별 효과가 달라 범용
방향 신호로 단정할 수 없고, 현실 비용을 넣으면 통계적 예측력이 수익으로 남지 않을 수 있다는 결과도 있다.

V3 반영:

- L2 fact: spread, depth, imbalance, slope, concentration, replenishment/resilience
- flow fact: aggressive buy/sell, CVD, trade intensity, toxicity proxy
- 방향 예측보다 먼저 `LIQUIDITY_DROUGHT`, `VOL_SHOCK`, `CASCADE` 상태를 탐지
- L2/flow 효과를 심볼·regime별 09 AcceptanceSpec으로 검증
- raw imbalance가 높다는 이유만으로 long/short를 정하지 않음

참고:
- https://arxiv.org/html/2607.09230
- https://arxiv.org/pdf/2602.00776
- https://www.frontiersin.org/journals/blockchain/articles/10.3389/fbloc.2026.1811716/full

## 5. V3 관측 도메인 모델

### 5.1 공통 metadata

```text
FieldMeta
  source                 BINANCE_FUTURES_PUBLIC | BINANCE_SPOT_PUBLIC | ...
  event_time             exchange/source event time
  received_time          local UTC receive time
  monotonic_received     local age 계산용
  sequence               stream sequence/update id, 없으면 None
  quality                VALID | STALE | MISSING | INVALID | GAPPED | UNKNOWN_TIME | UNAVAILABLE
  errors[]               구조화 error code, secret/원문 payload 금지
```

```text
Observed[T]
  value: Optional[T]
  meta: FieldMeta
```

불변:

- `VALID`이면 value가 있고 timestamp가 timezone-aware이며 future skew 허용치 안이다.
- value가 NaN/inf이면 `INVALID`.
- timestamp가 없으면 `UNKNOWN_TIME`, 절대 `VALID` 아님.
- `GAPPED` orderbook은 value를 보관할 수 있어도 신규 decision에는 사용 불가.

### 5.2 SymbolSnapshot

```text
SymbolSnapshot
  symbol
  captured_at
  coherent_watermark
  candles: Mapping[Timeframe, tuple[CandleBar, ...]]
  mark, last, index, funding, open_interest
  positioning
  order_book
  trades_flow
  liquidations
  basis
  data_health
  market_conditions
```

`coherent_watermark`는 “모든 필드가 같은 exchange transaction”이라는 뜻이 아니다. 각 field meta가 이
watermark 기준 max-age를 통과했는지 평가한 scan 기준점이다.

### 5.3 MarketContext

시장 전체/느린 데이터는 SymbolSnapshot과 분리한다.

- indices, stablecoin state, macro calendar, exchange status, news facts
- source별 as-of/quality
- 심볼 snapshot을 만들 때 참조 revision만 넣고 거대한 객체를 매번 복제하지 않음

### 5.4 DataHealth와 MarketConditionSet

```text
DataHealth
  state: HEALTHY | PARTIAL | DEGRADED | UNUSABLE
  required_missing[]
  stale_fields[]
  gapped_streams[]
  source_disagreements[]
  clock_skew_ms
```

```text
MarketConditionSet
  primary_regime: TREND | RANGE | TRANSITION | UNKNOWN
  overlays: VOL_SHOCK | LIQUIDITY_DROUGHT | LIQUIDATION_CASCADE |
            DERIVATIVE_DISLOCATION | CONTAGION | EVENT_WINDOW |
            DATA_DEGRADED | EXCHANGE_DEGRADED
  evidence[]
  entered_at, revision
```

시장 condition은 중첩 가능해야 한다. 예를 들어 `TREND + VOL_SHOCK + LIQUIDITY_DROUGHT`를 단일 enum으로
압축하면 중요한 상태가 사라진다. 01은 상태와 evidence를 산출하고 `ALLOW/TIGHTEN/HALT_NEW/...` 행동은
05/06/08 횡단 정책이 소유한다.

## 6. 공격적 수익 관점의 관측 우선순위

### P0 - 가격/체결 가능성

- closed multi-TF candles
- mark/index/last divergence
- synchronized L2 book
- spread, top-N depth, impact curve 입력
- agg trades/taker flow
- funding/OI/basis

### P1 - 상태 전환 조기 탐지

- spread/depth percentile과 변화속도
- orderbook replenishment/resilience
- OI-price-volume 사분면
- liquidation burst는 throttled coverage 표시
- spot-perp price/CVD divergence
- cross-symbol correlation jump/contagion

### P2 - 느린 prior

- macro event windows and realized surprise facts
- stablecoin dislocation
- exchange incident/system status
- news headline facts

“더 많은 센서” 자체가 수익이 아니다. P0의 정확한 timestamp와 비용/용량 입력이 P2의 약한 sentiment보다
우선이다.

## 7. Source adapter 계약

```python
class MarketDataSource(Protocol):
    async def fetch(self, request: SourceRequest) -> SourceBatch: ...
```

- adapter는 raw payload를 domain object로 parse하고 metadata를 붙인다.
- network failure는 empty 값이 아니라 structured SourceError를 반환한다.
- retry/rate-limit은 10 transport primitive가 제공한다.
- collector는 strategy 이름을 모른다.
- endpoint host allowlist는 constructor에서 검증한다.

초기 adapter:

1. Binance public REST: bootstrap/history/slow derivatives
2. Binance public WS: mark, agg trade, kline, depth, liquidation
3. macro/context adapters: 별도 느린 cadence
4. deterministic replay source: 동일 raw event로 동일 snapshot 재현

## 8. 캐시와 snapshot 조립

- cache key = `(source, symbol, channel, parameters)`
- cache entry는 value와 event/receive time을 함께 보존
- cache hit도 새 `FieldMeta`를 만들지 않고 원 meta를 유지
- snapshot builder가 policy별 max-age를 적용
- source disagreement는 값을 임의 평균하지 않고 양쪽과 차이를 기록
- required field set은 03 `StrategyInputSpec`이 선언하지만, 01은 전략 ON/OFF를 해석하지 않고 generic
  `validate_requirements(snapshot, requirements)` API만 제공

## 9. lookahead/repaint 방지

- public `CandleBar`는 closed candle only
- `close_time <= coherent_watermark`
- 동일 timeframe timestamp strictly increasing
- 중복 open_time은 latest sequence 하나로 정규화 후 provenance 기록
- replay 시 event_time 순서로만 상태 전이
- local receive time으로 과거 event를 미래에 소급 삽입하지 않음

forming bar가 필요한 전략은 03에서 `LiveBarObservation`을 명시 요구하며 closed candle과 타입이 다르다.

## 10. 01에서 하지 않을 일

- detector 실행/등급/StrategyOpinion
- Level 확정
- long/short 결정
- tradeability action policy
- kill-switch 상태 합성
- entry/risk/broker 호출
- feature별 env enable/disable

## 11. 첫 구현 슬라이스

네트워크 collector보다 먼저 아래 leaf를 구현한다.

1. `quality.py`: quality enum, FieldMeta, Observed, freshness policy
2. `models.py`: CandleBar, PricePoint, OrderBook, SymbolSnapshot, MarketContext
3. `health.py`: coherent snapshot health 평가
4. `requirements.py`: downstream required-field validation
5. orderbook sequence synchronizer는 다음 slice

이 순서는 실제 source가 없어도 consumer 계약을 확정하며 production stub이 아니다. 이후 모든 adapter가 같은
타입을 생산하므로 현재 optional bag과 silent fallback을 재발시키지 않는다.

