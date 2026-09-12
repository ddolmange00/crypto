---
type: research
status: active
updated: 2026-08-09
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

## 2026-08-09 — 관찰탭 방향 증거·로컬 LLM 설명 계약

### 로컬 실사 결론

- 구 `방향 판독`은 OOS 정확도나 calibration이 없는 휴리스틱 표결이다. 특히 1h 체결은 4h 창에 포함되는데
  각각 1표로 더했고, 다중 TF RSI·funding sign·봇 도면까지 같은 방향 점수로 혼합했다.
- BTC 실응답에서 구 카드는 583분 전 스냅샷의 `1h +8.3%`, `4h +9.1%`, 구조 여유로 `롱 3 · 숏 0`을
  표시했지만, 같은 시점의 현재 15축 패널은 `long 0 / short 1 / neutral 14`였다. 낡은 observation에
  freshness gate가 없던 것이 직접 원인이다.
- `direction_feed` 7,730행은 약 10시간·6심볼·5분 반복축이며 event time, horizon, input digest,
  forward-return label이 없다. 행 수를 독립 표본 수나 정확도로 해석할 수 없다.
- 로컬 LLM은 기존에 raw axis 문장을 자유롭게 다시 판정해 neutral CVD 축도 매도 근거로 서술했다. LLM은
  direction producer가 아니라 결정론적 증거의 explanation consumer여야 한다.

### 채택 계약

1. 출력은 `direction_evidence.v1`: `target_horizon`, 독립 `groups`, `evidence_balance`, 신선도,
   `contradictions`, `abstain_reasons`, `invalidation`, `calibration`을 운반한다.
2. 1h·4h 수급은 중첩 창이라 `flow` 한 그룹으로 합성한다. RSI는 가격 반응·레짐 검증 전 맥락,
   funding은 rolling extreme 검증 전 crowding 맥락, 봇 도면은 비교용 의견으로 두며 방향표에서 제외한다.
3. 기존 데스크 기준과 같은 30분을 consumer freshness 상한으로 사용한다. 미래/NaN/inf time,
   `health!=healthy`, `level quality!=valid`, 레짐 미확인, 핵심 observation stale, 전환/횡보 레짐,
   근거 충돌, 같은 방향 독립 그룹 2개 미만이면 `ABSTAIN/판독 보류`다.
4. 과거검증 전에는 probability/confidence를 금지하고 `신뢰도 미산출`로 표시한다. 향후 09 Learn/11 Replay가
   horizon별 비용 포함 forward return, purged walk-forward, Brier/ECE, risk-coverage를 생산한 뒤에만
   empirical reliability를 붙인다.
5. 로컬 LLM cache key는 symbol이 아니라 evidence input digest까지 포함한다. LLM은 허용된 evidence id의
   중요도만 JSON으로 선택하고, deterministic verdict와 실제 문장은 서버가 원 evidence에서 합성한다.
   wall-clock age 문구는 identity에서 정규화하고 동일 digest 동시 요청은 single-flight로 병합한다.
   따라서 프롬프트를 무시한 모델도 방향·확률·주문 문장을 UI에 주입할 수 없다.

### 외부 근거와 한계

- Order flow는 정보가 있지만 가격 반응·예측 지평을 통제해야 하며 충격의 일시 성분과 영구 성분이 섞인다:
  https://www.sciencedirect.com/science/article/pii/S1386418126000029 · https://arxiv.org/html/2602.00776v1
- OI는 양측이 함께 존재하는 outstanding exposure라 level만으로 방향을 뜻하지 않는다:
  https://www.cmegroup.com/education/courses/introduction-to-futures/open-interest
- perpetual funding은 perp-spot tether/crowding 비용이지 raw sign 방향 oracle이 아니다:
  https://arxiv.org/abs/2212.06888
- confidence는 실제 correctness frequency와 맞는 calibration이 있어야 한다:
  https://proceedings.mlr.press/v70/guo17a.html
- abstention은 coverage를 줄여 accepted prediction risk를 관리하는 정식 출력이다:
  https://proceedings.mlr.press/v130/gangrade21a.html

구체 weight·threshold가 BTC 1h/4h 성과를 개선하는지는 **미확인**이다. Stage 2의 point-in-time replay와
untouched holdout 전에는 이번 출력을 정확도 향상이나 매매 신호로 승격하지 않는다.

## 2026-08-09 — live window clock과 RSI 전략 역할 보완

### 코드 대조로 정정한 의미

- 저장 `bar_flow_json`의 `delta_ratio`는 “최근 1시간/4시간 rolling 수급”이 아니라 각 TF의
  **마지막 확정봉 한 개**다(`build_bar_flow_facts(... bars[-1])`). snapshot age는 그 봉의
  open/close time도 아니다. 따라서 `1h +8.3% / 4h +9.1%`만 표시한 구 UI는 시간 의미가 불충분했다.
- desk 공개 `/fapi/v1/klines` 응답에는 현재 forming 봉의 closeTime과 taker buy volume이 이미 있어
  새 endpoint 없이 현재 봉 progress, taker delta, 같은 봉 가격 반응을 계산할 수 있다.
- desk RSI(14)는 forming close를 포함하는 잠정값이다. 실제 무기에서 RSI는 범용 투표가 아니라
  L4의 평균회귀 동반조건, RF1의 재진입 확인, BM2/A6의 과열 추격 방지 가드로 소비된다.

### 채택한 `direction_evidence.v2` 경계

1. 공개 현재 1h/4h 봉은 `forming|closed`, window start/end, progress, fetched age, taker delta,
   price return, 직전 확정봉 reference를 함께 운반한다. forming 값은 `provisional`이라고 표시한다.
   HTTP를 방금 받았다는 사실과 봉 사건시각을 분리해, forming은 `now∈[open,end]`, latest closed는
   `end age≤TF cadence+180s`일 때만 current다. 오래된 마지막 봉을 새로 받은 경우 unusable이다.
2. 1h/4h는 상관된 다중 지평 flow 한 그룹이다. 체결 불균형과 가격 반응이 반대면 흡수 가능성으로
   기권하며, 단순 taker sign만 방향표로 만들지 않는다.
3. 오래된 봇 snapshot은 구조 레벨·봇 전략 문맥에만 한정한다. public live flow/RSI/funding/closed-H1
   regime을 snapshot age 하나로 전부 오염시키지 않는다.
4. 현재 레짐은 봇의 과거 라벨을 재사용하지 않고, 공개 확정 H1에 기존 ADX+Hurst classifier를 적용한
   desk 현재 문맥으로 명시한다. bot coherent snapshot과 동일 identity라고 주장하지 않는다.
5. RSI는 카드 안에서 current/forming과 확정값을 분리하되 방향표로 합산하지 않는다. 후속 전수대조에서
   desk 120봉 RSI와 전략별 26/30/45/50봉 계산창이 다름을 확인했으므로, RF1/L4/BM2/A6/RF4/RF6의
   용도만 설명하고 충족/차단은 판정하지 않는다. M3도 desk에 추가했으며 정확한 상태는 detector-owned
   condition trace가 생산된 뒤에만 인용한다.

## 2026-08-09 — 활성 시간축·관측 provenance 베이스 완성

### 코드 전수 대조로 정정한 범위

- 활성 19개 weapon requirement를 실제 조립해 얻은 fetch map은 `1m=8, 3m=31, 5m=45,
  15m=105, 1h=269, 4h=155`다. M3 producer는 미구현이 아니라 L4 manifest의 26개 확정봉 요구를
  `_derive_fetch_limits()`가 +5 forming margin과 함께 자동 수집하는 **기존 wired 경로**다.
- desk만 `15m/1h/4h`로 제한되어 봇의 M1(cascade), M3(L4), M5(BM3) 시야를 숨기고 있었다.
  관찰 차트·RSI·TradingView interval을 활성 요구 집합 6TF로 맞췄다.
- desk 120봉 RSI는 각 detector의 26/30/45/50봉 Wilder seed 및 동반 setup과 다르다. 따라서
  과거 UI의 `RF1 leg 충족`, `BM2/A6 차단` 문장은 실제 전략 trace가 아니었다. 현재는 raw RSI,
  forming/closed/clock과 정적 전략 용도만 표시하며 **충족/차단을 판정하지 않는다**. 정확한 상태는
  향후 detector-owned `StrategyConditionTrace`가 생산·영속된 뒤에만 인용한다.

### `observation_provenance.v1`

- 모든 desk 관측은 `source`, `endpoint`, `event_time`, `received_at`, `window_start/end`,
  `forming|closed|point`, `progress`, `quality`, `quality_reason`, `role` 공통 형상으로 UI 검증표에 노출한다.
- 원천 timestamp가 없는 Deribit/혼합 합성값은 HTTP 수신시각을 사건시각으로 꾸미지 않고
  `received_only`로 표시한다. 누락 TF도 행을 남겨 빈 리스트가 정상값처럼 사라지지 않게 한다.
- Binance USD-M kline은 OHLCV/time invariant를 검증하고 quote volume, trade count,
  taker-buy base/quote를 보존한다. 봉 간격도 TF cadence와 정확히 이어지는지 검사해 중복·누락 봉을
  RSI/ADX/CVD 입력으로 사용하지 않는다. 공식 문서상 3m은 정식 interval이고 kline은 open/close time 및
  taker-buy base/quote volume을 제공한다:
  https://developers.binance.com/legacy-docs/derivatives/usds-margined-futures/market-data/rest-api/Kline-Candlestick-Data
- LSR와 OI history는 source `timestamp`가 집계 구간 종료시각이라는 공식 계약을 사용한다:
  https://developers.binance.com/legacy-docs/derivatives/usds-margined-futures/market-data/rest-api/Long-Short-Ratio ·
  https://developers.binance.com/legacy-docs/derivatives/usds-margined-futures/market-data/rest-api/Open-Interest-Statistics
- OI×price 4상한은 stale bot DB를 제거하고 public `openInterestHist` 13×5m와 같은 60분 확정 5m
  가격창으로 계산한다. 5분 event가 중복·누락 없이 연속인지, 55~65분 span인지, 최신 event age≤10분인지,
  OI가 유한 양수인지 통과하지 못하면 축을 발행하지 않는다.
- 방향축 원장에는 기존 write time 외에 event/receive/window, stable axis id/version, source/endpoint,
  status/quality/role 컬럼을 additive migration으로 저장한다. 기존 행은 보존한다.
- Deribit IV spread의 문서상 7~45일 만기 조건을 실제 instrument expiry 파싱으로 구현했고,
  저장 LevelBook의 거리/상하 역할은 상단 방향 카드와 하단 표 모두 live mark 기준으로 재계산한다.
- 기존에 저장만 되고 desk 소비가 없던 `range_vol_json`과 `trend_json`을 per-TF GK/RS/percentile
  표본수·baseline·window 및 EMA/slope/window 표로 노출한다. bar-flow도 z baseline/window coverage를
  보존해 null(기권)과 0(실측값), 얕은 표본을 구분한다.
- source 품질이 unusable이면 값도 소비하지 않는다. UI는 JavaScript의 `Number(null)=0` coercion을
  금지해 펀딩 null을 `0.0000%`, 계획 거리를 `Infinity%`로 위장하지 않는다. AI digest에서도 단순 HTTP
  재수신 시각은 identity에서 제외하되 event/window/value/quality 변화는 유지한다.

### 경계

- direction tile의 long/short label은 여전히 미보정 heuristic이며 품질이 `current`인 축만 개수에 포함한다.
  전략/주문 입력이 아니다. `received_only`, stale, unusable 축은 표결에서 제외한다.
- forming 봉은 관찰 preview일 뿐 확정 전략 근거가 아니다. 전략 detector의 canonical 경로는 기존처럼
  coherent watermark 이하 closed candles만 사용한다.
- 실행 중인 봇·서비스를 시작하거나 주문/서명/broker/risk path를 변경하지 않았다.

### 검증 증거

- 공개 read-only probe: BTC M3 120행, 마지막 봉 `forming 12.1%`, volume/quote/trades/taker base+quote
  모두 파싱; public OI 축은 정확히 60분 window, event age 약 4.4분, `OI -0.06% / 가격 +0.08%`.
- direction 43 + Windows 23 + crypto desk 8(기존 graduation/PIT 1건 제외) = 74,
  scan/requirements/L4 48, 관련 합계 **122 passed**.
- `py_compile`, HTML script `node --check` 통과. live collector/service 시작과 DB write probe는 하지 않았다.

## 2026-08-09 — 재귀 지표 warm-up과 TF별 수집량 정정

### 근본원인

- 종전 `3m=31`은 L4의 최소 분석창 26개에 `CLOSED_BAR_FETCH_MARGIN=5`를 더한 값이었다. +5는
  형성봉과 coherent-watermark 절단을 견디기 위한 원시행 여유이지 RSI·ATR warm-up이 아니다.
- Wilder RSI/ATR/ADX와 Supertrend는 과거 상태를 재귀적으로 이어받는다. 최소 길이만으로 값은 계산되지만
  초기 seed의 영향이 크며, 여러 detector가 `[-lookback:]`으로 다시 잘라 fetch를 늘려도 추가 이력을
  폐기했다. 반대로 전체 snapshot을 먹던 호출은 활성 weapon 조합에 따라 값이 바뀌는 roster coupling이었다.
- 실코드 전수 결과 문제는 M3 하나가 아니라 M5/M15/H1의 RSI·ATR·ADX·Supertrend 소비자와 cascade의
  M15 ATR까지 같은 클래스였다.

### 채택 계약

1. 구조·패턴·거래량의 유한 analysis suffix는 기존 의미를 유지하고, recursive indicator prefix만 분리한다.
2. RSI·ATR·ADX와 Supertrend는 공통 **10×period fixed suffix**를 소비한다. 기본 period 14는
   140 closed bars, trigger를 제외한 지표는 총 141 bars가 필요하다. Supertrend(10)는 100 bars이며
   BM3는 prior ATR까지 필요해 101 closed bars를 선언한다.
3. `wilder_lookback`, `wilder_adx_lookback`, `supertrend_lookback`을 manifest와 detector가 함께 사용한다.
   데이터가 부족하면 짧은 값으로 조용히 계산하지 않고 fail closed한다.
4. 활성 19전략을 조립한 raw fetch map은 +5 truncation margin 포함
   `1m=8, 3m=146, 5m=145, 15m=146, 1h=269, 4h=155`다. M5는 BM3 자체의
   ST10/prior-ATR10 101봉보다 공통 scenario birth ATR14 140봉이 더 길어 이를 따른다. +5를
   indicator warm-up으로 세지 않는다.
5. 원시 `wilder_*`/`supertrend` 수식은 수치 parity용으로 보존하고, 신호 소비자만 warmed wrapper를 쓴다.
   관리·주문·레벨 계산을 일괄 변경하지 않는다. replay run id에는 warm-up 계약 버전을 결합해 이전 수치
   계약의 결과와 같은 run으로 섞이지 않게 한다.

6. manage의 고정 M3 소비는 weapon이 아니므로 roster 밖 140봉 floor를 둔다. 단일전략 replay에서도 M3를
   수집하며 manage consumer에는 마지막 140봉만 전달한다. LevelBook은 별도의 pre-warm-up 구조 suffix
   (`1m 8/3m 31/5m 45/15m 105/1h 269/4h 155`)를 사용해 indicator prefix가 VPVR·swing·round geometry를
   바꾸지 않는다.
7. scenario birth ATR과 entry invalidation ATR도 warmed wrapper를 사용한다. 이 때문에 BM3 M5 요구는
   ATR14 warm-up까지 포함한다.

### 근거와 한계

- 10×period는 무한 이력 대비 출력오차를 수학적으로 보장하는 숫자가 아니라, 활성 전략 전반에 동일하게
  적용한 보수적 수렴·재현성 정책이다. 단일 Wilder seed의 초기 가중치 2% 이하 조건은 더 짧은 창에서도
  성립하지만, RSI 비선형 변환·ADX 이중 smoothing·Supertrend 상태 전이를 고려해 더 넓게 잡았다.
- 구현 중 synthetic 장기-prefix 탐색에서 140봉이 68봉보다 장기 이력 기준값에 훨씬 가까웠지만,
  그 일회성 분포·generator는 재현 자산으로 보존하지 않았으므로 정량 완료 증거로 쓰지 않는다.
  완료 증거는 repo에 남은 fixed-suffix prefix 독립성·부족 이력 기권·경계 테스트다. 시장 성과와
  적정 warm-up의 최종 경험적 평가는 Stage 2에서 한다.

---

## 2026-09-09 — S10 사전 지도: 패밀리 ③ RS vs lead-lag 분리 실험 (opus researcher, 읽기 전용 · HEAD `6990bde8`)

# S10 사전 지도 — 패밀리 ③ RS vs lead-lag 분리 실험 (read-only, 코드 변경 0)

**도구 제약 고지:** 이 세션은 Bash 비활성 → `git` 실행 불가. **HEAD `6990bde8`·브랜치 `feature/v2-rebuild` 는 미확인**(지시문 신뢰, 자체 검증 못 함). 아래 행번호는 전부 Read/Grep 실측이며, 동시 작업자 소유 경로(`P/replay/**`·`P/observe/builder.py`·`P/entry/**`·`P/weapons/**`·`P/app/{bootstrap,entry_execution,fees}.py`·`P/risk/models.py`)의 행번호는 **유동**으로 취급했다.

**권위 확인:** `PHASE.md:21`(V2 rebuild 실행 중) → `01_flow_V3/PLAN.md:29-30`(S05 ✅ · S07 ✅ · S08 ✅ · S09 ✅ · **S10 미착수**) · 계약 = `DESIGN_V2_REBUILD.md:144`(패밀리 ③ 행) · `:269`(S10 행) · `:357`(§15.4 측정 사다리·Δℓ_d·α=0.0125).

---

## 1. S07 이후의 RS 기관 — 생산자→소비자 전수

| # | 단계 | file:line | 사실 |
|---|---|---|---|
| 1 | 심볼 5 | `P/infra/config.py:14-21` | BTC/ETH/SOL/XRP/**BNB**, DOGE 제외 |
| 2 | 심볼별 추출 | `P/observe/market_view.py:253-292` `build_market_view_input` | closed H1 봉 수익(1·4봉)·`gk_vol`(H1 GK)·H1/H4 EMA20/50 구조·taker delta |
| 3 | 앵커 편향 | `:363-412` `resolve_bias` | H1∧H4 EMA 순서+기울기 일치 ∧ regime≠RANGE ∧ taker 부호 비모순 → up/down, 아니면 `neutral`+사유 |
| 4 | RS 랭킹 | `:415-505` `relative_strength` | 값 = `(own_ret − anchor_ret)/gk_vol_own`, 지평 `RS_HORIZON_BARS=(1,4)` **H1 봉**(`:95`), 지평별 독립 랭킹→**프랙셔널 랭크 평균**, **전 지평 참여 심볼만**(`:486-497`), 봉 정렬 불일치·`gk_vol` 부재는 **제외**(`:470-475`) |
| 5 | 앵커 고정 | `:81` `ANCHOR_SYMBOL="BTCUSDT"` | 다이얼 아님(주석 `:78-80`) |
| 6 | 조립 | `:540-576` `build_market_view` | `MarketView(btc_bias, rs_rank, inputs_active, reasons, revision, rs_inputs)` — **선별 표 폐기됨**(`:549-553`, 구 표는 A/B 용 `LegacyMembershipPolicy.selected` 에만) |
| 7 | durable 원장 | `rs_inputs` = `:508-537` → `market_view_json` (`P/infra/observation_snapshots.py:147,218,285,306-332`) | 심볼별 `returns{1,4}`·`gk_vol`·`h1_close_time`(ISO) + 제외 심볼도 기록 = **S10 회귀 입력의 좌표가 이미 durable** |
| 8 | 발행 seam | `:582-623` 홀더 + `SHARED_MARKET_VIEW_HOLDER` | 프로세스 1개 최신 view |
| 9 | 소비 = **μ tilt 뿐** | `P/app/opportunity_gate.py:674-717` `_resolve_market_view`(**fail-open**, `None`=tilt 없음) → `P/risk/joint_allocation.py:1579-1616` | 멤버십 배제·고정 예산 **없음**(S07 폐기) |
| 10 | 계수 | `P/risk/joint_allocation.py:1436-1500` `conditional_mu_adjustment` · 기본 0.0 (`:1571`) · 다이얼 등록 `P/infra/config.py:302`, 범위 `[-1,1]` `:521`, 주입 `P/app/bootstrap.py:1580-1581` | 방향점수 ∈[-1,+1] = rank→`1−2(rank−1)/(peers−1)` × side부호, 앵커는 bias 부호. **스케일만 미측정 → S10 지목**(주석 `:1471`) |
| 11 | Desk·리포트 소비자 | `scripts/ops/crypto_desk.py:1728-1730,1910` · `scripts/ops/desk_data.py:192` · `scripts/ops/desk/opportunity.js:391,1085` · `scripts/analysis/daily_self_review.py:961-1024,2141-2158,2460-2476`(임계 `MARKET_VIEW_INPUTS_FLOOR=0.5` `:123,133`) | tilt 계수를 0 이 아닌 값으로 바꾸면 **표시 계약은 안 깨지나**(구 defer 코드는 이미 폐기), "RS 가 배분을 움직인다"는 서술이 처음 참이 된다 |
| 12 | 관리층 | `P/manage/disqualifiers.py:91,205,509` · `P/manage/service.py:781` | `structure_direction`/`held_structure_direction` **헬퍼만** 재사용 — bias·RS 소비 0 |

---

## 2. lead-lag 기관 — 현존 부품과 부재

| 항목 | 판정 | 근거 |
|---|---|---|
| BTC→알트 **지연 교차상관** | **부재**(검사 범위: `P/**` grep `lead|lag|pearson|corr`) | 유일한 lag 코드는 매크로 전용(아래) |
| 2변량 Pearson+β+최적 lag | **존재하나 매크로↔심볼 전용** | `P/observe/macro_relation.py:130-141`(`_pearson`), `:144-195`(`_estimate`: β=cov/var, 잔차 z, `best_lag`) · 입력 = `MacroObservationRow`×crypto mark 페어(`:121-128`), 창 3일·최소표본 20·`DEFAULT_MAX_LAG_STEPS=3`(`:28-30`) |
| ⚠️ 그 lag 선택식의 결함 | **S10 이 그대로 베끼면 안 됨** | `:173-181` — `max|corr|` 로 lag 선택, **선택 보정·CI·유의성 없음**. 격자 K개에서 최대치를 고르면 편향(§15.4 다중시험) |
| 심볼 간 **동기 패널** 생성기 | **존재(재사용)** | `P/risk/joint_allocation.py:199-239` `synchronized_samples`(모든 심볼이 읽힌 좌표만, 결측 보간 0, 중복 raise) |
| **공통 beta 제거** 부품 | **부분 존재** | Σ̂ = `:423-533` `estimate_covariance`(Ledoit-Wolf 2004 원식 + PSD 투영 `:699`) → `covariance(i,BTC)/covariance(BTC,BTC)` 로 β 산출 가능. **회귀·잔차 산출기는 부재** — 매크로판(`macro_relation.py:164-171`)은 심볼쌍에 배선돼 있지 않다 |
| 표본 자기상관 할인 | **존재** | `:242-283` `effective_sample_size`(AR(1) `n(1−a)/(1+a)`) — CI 분모로 재사용 |
| 라이브 mark 패널 | **존재·PIT 정직** | `P/infra/observation_snapshots.py:417-460` `marks_by_tick`(`tick_as_of` 동일 좌표 + `captured_at ≤ until` 이중 절단) |
| 라이브 창 한계 | **3일** | `observation_snapshots.py:65` `retention_window_sec=259200.0` · 프룬 `P/app/scan.py:1846-1850,1941-1945` · 상시 Σ̂ 창 `P/app/bootstrap.py:655`(NORMAL 3d) / `:667`(STRESS 6h, **선언값·미측정** 주석 `:659-666`) |
| 리플레이 아카이브 | **적합**(§6) | 4심볼×6TF×5년 |

---

## 3. 두 가설의 조작적 정의 (기존 수량만으로)

| 축 | **H_RS** (횡단면 상대강도) | **H_LL** (BTC 선행·알트 지연) |
|---|---|---|
| 문장 | t 시점 RS 랭크가 이후 h 구간 **상대**수익(앵커·동종 대비)을 예측한다 | 공통 beta 제거 후, `r_BTC(t−k)` 가 `r_alt(t)` 를 예측한다 |
| 신호 값 | `(r_i − r_BTC)/gk_vol_i`, 지평 (1,4) H1 봉 — `market_view.py:424,477`; 랭크 = 프랙셔널 평균 `:479-505` | `r_alt,t − β_i·r_BTC,t` 의 예측식; β_i = Σ̂ 원소비(`joint_allocation.py:344-350`) 또는 창 내 OLS(신설) |
| 입력 출처 | ① 라이브 `rs_inputs` durable(`:508-537`, **3일**) ② 아카이브 klines 로 **동일 공식 재계산**(권장) | 아카이브 klines(1m~4h) — 라이브 mark 패널은 3일이라 lag 격자 검정력 부족 |
| 지원 지평/격자 | h ∈ {1,4,12,24 H1 봉} (1h/4h 아카이브 존재) · RS 계산 지평은 코드 상수 (1,4)라 **격자 확장은 재계산 필요** | k ∈ {1..60분}(1m), {1..12}(5m), {1..8}(15m) — 아카이브 interval `1m,3m,5m,15m,1h,4h`(manifest `:214081-214088`) |
| 동기화 규칙 | 봉 close_time 동일성(`market_view.py:470`)·전 지평 참여(`:486-497`) 준수 | `synchronized_samples`(`joint_allocation.py:199`) 공통 패널 + **결측 틱 건너뛴 스텝 제외**(라이브 판 계약 `bootstrap.py:638-644`) |
| 1차 채점 단위 | **신호-수익 통계**(IC/스프레드 수익, 블록 부트스트랩 + `effective_sample_size` 할인) — 거래를 만들지 않고 채점 | 동일. `macro_relation` 식은 참고만, lag 선택은 격자 전량 보고 |
| 2차(정책) 채점 | 계좌 Δℓ_d: `P/learn/paired_block.py:179`(α `:68`=0.0125, `minimum_sign_resolution_days` `:88`→7일, 파산 terminal) · W_d 생산 = `P/replay/report.py:1359-1403` `reconstruct_daily_equity`(완전 KST 일만·첫 자정 기준선) | 동일 |
| 계보 | `P/learn/trials.py:209` `append_trial`(연구) · `open_final_holdout`(1회·데이터 내용 digest `replay/universe.py:105`) | 동일 |
| ⚠️ 다중시험 보정 | **DSR/PBO 산출기 부재** — `P/learn/acceptance.py:360` 이 명시("no producer … DSR / PBO / BH-q"). trial 원장은 **분모만** 보존(`P/replay/batch.py:328`·`driver.py:1103`) → S10 은 지평×lag×심볼 격자 수를 trial 행으로 남기고 보정식은 **직접 산출하거나 INCONCLUSIVE** |

---

## 4. 경합 — ③ 의견은 어디로 들어가야 하나

| 사실 | 근거 |
|---|---|
| 패밀리 ③ **무기 0** (라벨만 존재) | `P/strategy/spec.py:79` `CROSS_SYMBOL_RELATIVE` · `P/strategy/registry.py:92`("빈 튜플은 정상") · 잠금 테스트 `T/strategy/test_weapon_manifest.py:630,948`·`T/strategy/test_registry.py:160` · `01_flow_V3/03_strategy/Goal.md:102` |
| ③ 는 현재 **배분 tilt 경로만** 존재하고 그 계수는 0 | `joint_allocation.py:1571`·`bootstrap.py:1580` |
| 무기를 만들면 즉시 **공유자본 경합**에 참여 | 06 공동 배분 `joint_allocation.solve_allocation:923` → `allocated_r` 상한, arbiter heat 차감 `P/scenario/arbiter.py`(S07 standalone 유지) |

**권고(최소 정직 설계):** S10 은 **무기를 만들지 않는다.** 순서 = ①오프라인으로 H_RS·H_LL 각각의 예측력과 **tilt 계수 CI** 측정 → ②계수가 CI 하한>0 일 때만 `allocation.conditional_tilt_r` 를 측정값으로 설정(리플레이 A/B 로 Δℓ_d 확인) → ③ H_LL 이 **RS 로 설명되지 않는 잔차 예측력**을 보일 때만 무기 승격을 S11 이후 슬라이스로 제안. 근거: 무기는 시나리오·기하·집행 계약을 전부 요구하는데(§7 S03), ③ 의 엣지는 아직 **부호도 미측정**이다. tilt 는 이미 배선·테스트 완료라 계수 하나로 즉시 소비된다(생산자만 만들고 멈추는 실패가 구조적으로 불가).

---

## 5. 현 거동을 잠그는 테스트

| 파일 | 잠그는 것 |
|---|---|
| `T/observe/test_market_view.py` | RS 정규화 `:193` · 부호 `:212` · 봉 미정렬 제외 `:223` · 부분 지평 탈락 `:239` · `gk_vol` 부재 `:257` · 중립 앵커도 전랭킹 `:278` · **폐기된 멤버십 표면 부재** `:314` · fail-open `:336,345` · digest/payload `:352` · `rs_inputs` 기록 `:500,529` |
| `T/risk/test_joint_allocation.py` | `:765` 계수 0 = tilt 0 · `:780` 랭크·side 방향성 · `:797` 앵커 bias · **`:805` 계수 주입 시 배분이 실제로 움직임** · `:825` 비활성 view = tilt 제거 |
| `T/strategy/test_weapon_manifest.py:630,948` · `T/strategy/test_registry.py:160` | ③ 무기 0 |
| `tests/test_daily_self_review.py`(§S07 지도 인용) · `scripts/analysis/daily_self_review.py:2143` | `inputs_active_rate` 임계 0.5 |
| 리플레이 | `market_view` 직접 assert **없음**(`P/replay` 내 언급 = `driver.py:1041` 주석·`report.py:657` census 뿐) |

---

## 6. 데이터 현실

| 자산 | 실측 | 함의 |
|---|---|---|
| 아카이브 데이터셋 | `data/replay/datasets/` — **BTC 2021-08-01~2026-07-30**, ETH/SOL/XRP **2021-12-01~2026-07-30**(각 `manifest.json:5,214091-214092`) + ETH 단기 3종 | 4심볼 공통창 = 2021-12-01~2026-07-30 |
| interval | `1m,3m,5m,15m,1h,4h` (BTC manifest `:214081-214088`) | H_LL lag 격자·H_RS h 격자 모두 가능 |
| 시리즈 | `klines`·`markPriceKlines`(일 파티션)·`fundingRate`(월 파티션) 존재 — BTC 매니페스트에 mark+funding 행 11,010건 · `bookTicker` **제외**(`:11-13`) | 호가·스프레드 기반 비용 실측은 아카이브로 불가(모델북) |
| **BNBUSDT** | **데이터셋 없음**(glob 0건) — 그러나 라이브 유니버스엔 포함(`config.py:19`) | 아카이브 실험은 **4심볼**, 랭크 모집단이 라이브(5)와 다르다 → 랭크→[-1,1] 사상(`joint_allocation.py:1499`)이 peers 수에 의존하므로 **계수 이식 시 명시 보정·기록 필요** |
| 라이브 관측 원장 | 3일 retention(`observation_snapshots.py:65`) | **S10 측정은 아카이브가 SSOT**, 라이브 `rs_inputs` 는 공식 일치 검증(스팟체크)용 |
| 오프라인 로더 | `P/replay/loader.py:464` `load_dataset` → `:428` `provider(SeriesKey)`(지연 파싱·sha256 이중 검증) | 드라이버 없이 klines 직독 가능 = **런타임 미기동 연구**가 가능 |
| 리플레이 정책축 | `run_replay(..., config=…)` `P/replay/driver.py:595` · `allocation_policy=` `:610` | 다이얼 A/B 는 드라이버 수준에선 **이미 가능** |
| ⚠️ 실험 러너 갭 | `P/replay/experiment.py:197-213` 자식 스크립트가 넘기는 인자 = datasets·bundle·runs_root·step·warmup·max_ticks **뿐** — `config`(numeric_tuning)·`allocation_policy` 축 **없음** | tilt 계수 A/B 를 기존 러너로 돌리려면 **arm 축 1개 추가 필요**. 그런데 `P/replay/**` 는 **S06 작성자 소유** → 직렬 통합 또는 S10 은 `run_replay` 직접 호출 러너로 우회 |

---

## 7. 권장 쓰기 집합 · 경계 · A+ 기준

**쓰기 집합(동시 작업자 목록과 비중첩):**

| 파일 | 성격 | 충돌 |
|---|---|---|
| `scripts/analysis/rs_leadlag_study.py`(신설) | 오프라인 측정 러너 — 아카이브 klines → 두 가설 격자 채점 → JSON(격자 전량·CI·n_eff·trial 행) | 없음(같은 디렉터리에 14개 선례) |
| `P/learn/cross_symbol_predictive.py`(신설) | **순수 함수**: 공통 beta 제거 잔차·지연 상관·랭크-수익 IC·블록 부트스트랩 CI. `synchronized_samples`·`effective_sample_size` 재사용(중복 신설 금지) | `P/learn/**` 는 S06/S12 목록 밖 — **다만 S05 산출물 밀집 영역**이라 신규 파일만 |
| `P/observe/market_view.py` | 지평 격자 확장이 **측정으로 정당화될 때만** `RS_HORIZON_BARS`(`:95`) 개정 | S07 종료·자유 |
| `P/risk/joint_allocation.py` | 계수 소비는 이미 완비 → **코드 변경 0 이 기본**. 측정 결과가 랭크 사상 개정을 요구할 때만 `:1499` | 자유 |
| `config/runtime_tuning.json` 예시 + `P/infra/config.py:302,521` | 측정된 계수 등재(범위 이미 `[-1,1]`) | `config.py` 는 다이얼 SSOT — 값 변경은 1줄 |
| `T/learn/test_cross_symbol_predictive.py`·`T/observe/test_market_view.py`·`T/risk/test_joint_allocation.py` | 신규·보강 | 자유 |
| (조건부) `P/replay/experiment.py` arm 축 | tilt A/B 를 기존 러너로 돌릴 때만 — **S06 소유** | 직렬 합의 필수 |

**경계(건드리지 않음):** `P/execute/**` · `P/infra/kill.py` · `P/observe/sources/**`·`P/observe/builder.py`(S06) · `P/entry/**`·`P/weapons/**`·`P/execution_costs.py`·`P/app/{fees,entry_execution,bootstrap}.py`·`P/risk/models.py`(S12) · `P/replay/**`·`P/levels/**`(S06) · 신규 무기 0 · 신규 주문 경로 0 · 운영 DB·재기동·외부 자격정보 0 · mutation 단일경로·승인 수량 불증가·PIT(`available_at`/`captured_at`) 규약.

**A+ 기준(검증 가능):**

1. **두 가설이 별개 산출로 채점된다** — H_RS(랭크→상대수익 IC, h 격자)와 H_LL(공통 beta 제거 잔차→BTC lag k 격자)이 각각 점추정·양측 CI·n_eff·표본창을 싣고, **격자 전량**(선택된 최고만이 아니라)이 산출 JSON과 trial 원장(`learn/trials.py:209`)에 남는다. `macro_relation.py:173-181` 식 `max|corr|` 단일값 복제 0.
2. **공통 beta 제거가 실증된다** — 합성 패널(알트 = β·BTC + 독립잡음, 진짜 lead-lag 0)에서 β 제거 전 유의, 제거 후 **0 을 품는 CI** 를 내는 단위 테스트 ≥1건. 반대로 인위적 k-지연을 심은 패널에서 그 k 를 회수하는 테스트 ≥1건.
3. **lookahead 0** — 모든 특징이 `close_time ≤ t` 의 마감봉만 사용하고, 시각 좌표를 하루 앞으로 밀면 결과가 달라지는(=미래를 안 썼다는) 뮤테이션 테스트가 실패로 잡는다. 라이브 대조 시 `captured_at ≤ until` 이중 절단(`observation_snapshots.py:434-436`) 유지.
4. **계수는 측정값 아니면 0 유지** — `allocation.conditional_tilt_r` 는 CI 하한>0 인 추정치에서만 설정하고, 그렇지 않으면 **0.0 유지 + INCONCLUSIVE 기록**(`acceptance.py:351-368` 부분 평가 사용, 임의 통과값 0). 설정 시 근거(창·n_eff·격자 수·보정 방식)를 세션 증거와 다이얼 주석에 결속.
5. **정책 효과는 계좌 단위로만 주장** — tilt on/off 리플레이 A/B 는 `reconstruct_daily_equity`(`report.py:1359`) → `paired_block_bootstrap`(`paired_block.py:179`, α 0.0125, 최소 7일 `:88`)로 판정하고 **7일 미만·표본 부족은 INCONCLUSIVE 로 낸다**. BNB 부재(4심볼) 사실을 산출물에 명시.

**착수 전 미확인 3건(추정 금지 항목):** ① 아카이브 4심볼의 **분 단위 결측 파티션 수**(매니페스트에 `status:"missing"` 검색 0건이나 전 4개 파일 전수 확인은 미실시) ② 5년 창에서 `synchronized_samples` 통과 표본 수·RAM(실행 필요) ③ S06 이 `replay/loader.py` 내부 계약을 바꿀지 여부(현재 `provider` 시그니처 기준으로만 설계).

END_OF_S10_PREMAP

## 2026-09-11 데이터 증분가치·소비 권한 조사
[통합 연구](../../pipeline/results/session_20260911_algorithm_research.md) §5~7. 공식 원천의 시간·revision·coverage와 화면/관리/위험/전략 소비를 구분한다. macro 연구의 상반된 결과를 고려해 고정 방향·일괄 이벤트 차단을 가정하지 않는다. TradingView는 동일 OHLCV의 중복근거 가능성으로 후순위. 현재 S12 tape/book과 기존 EventWindow/MarketContext를 재사용하며 새 수집기는 시작하지 않았다.


### 2026-09-11 연구 보강 반영

기존 `pipeline/results/session_20260911_algorithm_research.md` 보강: 계좌 대사·경제 단위, intent 이후 의미 계약, 기존 취소/재시작/OCO 및 maker MODEL 구현 대조, 데이터별 coverage·공식 문헌 정정, 발견별 증거 단계와 재현 bundle. 기존 방어 부재·maker 영구 무표본 주장은 기각. 운영/측정/연구 우선순위를 분리했으며 알고리즘 구현 상태는 변경하지 않음. root 기존 계약 테스트 276 passed.

### 2026-09-11 대표 snapshot 집계 의미 재대조

로컬 aibrain `orderflow_microstructure.md` §1.6·3.2·5와 기존 S11 mapping/witness 증거를 먼저 확인했다.
[Binance 공식 stream 계약](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/ws-streams/market#all-market-liquidation-order-streams)은 심볼별 1000ms 구간의 최신 대표 snapshot이며, `l`/`z`/`q`와 `ap`의 의미를 구별한다. 공개 필드에 안정적인 order/trade ID가 없으므로 snapshot 사이에서 주문별 증분을 복원한다는 주장은 하지 않는다.

현재 수집기는 각 delivery를 합산하고 50M 잔여 상한을 먼저 도착한 방향부터 채운다. 이는 동일 원문 반복과 도착 순서에 대한 반례 대상이다. `l * ap`도 마지막 체결 가격이 없는 상태의 추정치이며 정확한 체결액으로 해석할 수 없다. 보완 방향은 원문·첫 receipt·snapshot 식별 근거와 추정 단위를 보존하고, 중복 제외 뒤 양방향 합계에 비례 상한을 적용하는 것이다. 생략된 시장 사건과 transport 관측 범위를 계속 구분한다.

같은 공식 문서에 추가된 `st`는 UM/CM 구분이다. 기존 심볼 제한에 더해 명시적인 CM 자료를 UM 수량으로 섞지 않는 조건을 검증한다. 신규 endpoint·연결 시작은 이 작업에 포함하지 않는다. Jina 경유 공식 원문은 `s11_snapshot_semantics/official_market_jina_20260911.txt`에 보존했으며 SHA256은 `ae8a841db65d9133e7bb258e6012790e4001213fb347a9a74a4973e0d27369d8`이다. 이번 검토는 자료 의미·실행 반례 검증이며 수익 우위의 증거가 아니다.


### 2026-09-11 capture 오차와 판단 시점의 분리

실제 TEMP store→기본20표본 reader→funding_crowding에서 source가판단보다0.5초 뒤인 행이 rank0.05→1.0과 미리 발화를 만들었다. source를8hgrid로 낮춘 뒤 검사하면 원시각을 잃으므로 최신 대표값 선택 전 strict cutoff가 필요하다. OI/taker는 실제 source timestamp를 반환하고 reader에서strict필터링하므로 같은 inspected factor경로의 미래 수치 누설은 재현되지 않았다. 기존capture tolerance를지우지않고 source/availability두상한을분리했다. 엔진8011 passed/1 skipped·소비자347 passed, 663파일 각 실행 전후·실행 간 동일. [원 반례·독립 대조](../../pipeline/results/session_20260911_algorithm_continuation_bundle/s11_funding_causality/results.md).


## 2026-09-11 DX 데이터 확보와 정의 검증

대표님 제공 DOCX P085~P114/§11 및 이미지의 청산 히트맵·롱숏·고래·거래소 데이터를 조사했다.
**공식 문서 접근 확인이며 유료 API 또는 운영 수집 성공 검증은 아니다.** 조회 시각 2026-09-11.
원문 추출·검색/문서 원문·두 역할 코드 매핑은
`pipeline/results/session_20260911_desk_scenario_exposure_bundle/`에 보존한다.

| ID | 공식 근거와 확인 내용 | 적용/제한 |
|---|---|---|
| SRC-BN | [Binance 시장 데이터](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/market-data): `/futures/data/globalLongShortAccountRatio`, `/futures/data/topLongShortAccountRatio`, `/futures/data/topLongShortPositionRatio`. top 두 API는 현재 X-MBX-APIKEY 필수로 문서화 | global 계좌수/상위 계좌수/상위 포지션을 분리. 상위 포지션은 margin balance 상위20% 사용자 집단. 현재 무키 접근은 보장하지 않음 |
| SRC-BN-SDK | [Binance 공식 connector](https://github.com/binance/binance-futures-connector-python/blob/main/binance/websocket/um_futures/websocket_client.py)의 liquidation_order는 심볼별 1000ms 구간 최신 snapshot만 기술 | 실제 청산 전수로 해석하지 않음. 구 WS 문서 URL은 현재 소개 페이지로 이동하여 본문 증거가 아니었음; 운영 endpoint 현행성은 다음 단발 read에서 확인 |
| SRC-CG | [CoinGlass pair liquidation heatmap model1](https://docs.coinglass.com/reference/liquidation-heatmap): `GET https://open-api-v4.coinglass.com/api/futures/liquidation/heatmap/model1`, CG-API-KEY, Professional/Enterprise | 시장·레버리지 자료로 계산한 추정 구간. y_axis·sparse cell·candles·range/모델 출처 보존. 차트용 구독과 API 이용권을 같다고 가정하지 않음 |
| SRC-GN-API | [Glassnode API Setup](https://docs.glassnode.com/basic-api/api.md): Professional API, Advanced Light API, api_key 또는 X-Api-Key. Light는 14일 역사·일단위·하루50calls·bulk불가 | 화면상의 '최근1시간/24시간 변화'를 일별 Light값으로 가짜 생산하지 않음. metric·asset·exchange·resolution별 권한을 확인 |
| SRC-GN-PIT | [Glassnode PIT](https://docs.glassnode.com/data/point-in-time-metrics): 과거 개정 없는 PIT, computed_at과 실제 공개 사이 지연, metric별 시작 coverage | computed_at≤decision만으로 당시 수신 가능한 값이라고 간주하지 않음. 과거 PIT 없는 기간은 일반 history와 분리 |
| SRC-CQ-FLOW | [CryptoQuant exchange flows](https://userguide.cryptoquant.com/api/btc-exchange-flows): BTC netflow `/btc/exchange-flows/netflow`, 거래소 주소 분류 갱신으로 과거 변경 가능, PIT 미지원 명시 | 순유입은 inflow−outflow. 현재 다운로드 이력을 과거 투자자가 알던 값으로 주장 금지 |
| SRC-CQ-WHALE | [CryptoQuant flow indicator](https://userguide.cryptoquant.com/api/btc-flow-indicator): `/btc/flow-indicator/exchange-whale-ratio`, 상위10개 유입 거래액/전체 유입액; bearer/API 권한 필요 | 지갑 전체 잔고나 선물 롱숏비가 아님. 문서의 Professional/Premium 토큰 조건과 실제 구독을 재확인 |
| SRC-HL | [Hyperliquid Info](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint): 공개 정보 조회 경로. 기존 collector는 clearinghouseState 기반 cohort | 기존 관측 기능 재사용. 선택 지갑의 포지션/명목 변화이며 온체인 전체 순유입이 아님 |

토큰/보유 플랜/최신 비용/재배포 허용범위는 확인하지 않았다. 필요한 원천은 가격을 지어내지 않고
다음 DX00에서 **endpoint별 포함 플랜·요청량·보존기간·비용·권한 확인 결과**로 결정한다.
수동 발급·구독이 없으면 무료/기존 원천으로 진행하되 요청한 유료 원천 작업 자체는 미완료로 남긴다.

로컬 대조 핵심: top-account는 `test_binance_rest.py:1492`에서 요청 제외를 검증한다.
top-position/글로벌 producer는 `binance_rest.py:940`, Desk top raw는 `desk_data.py:5665`의
`log(global/top)`이다. `infra/market_data.py:92`와 `urllib_transport.py:225`는 credential을 거부한다.
따라서 최신 top-* 문서와 현 client의 불일치는 UI 배치만으로 해결되지 않는다.
예측 heatmap·온체인 flow/supply producer 미발견 범위는 observe/infra/scripts/ops/dashboard/tests이며,
PROJECTED_LIQUIDATION enum·stablecoin 뉴스 키워드는 수집 구현의 증거가 아니다.

**Disposition:** 기존 liquidation/flow/Hyperliquid는 재사용, 새 heatmap/온체인은 DX01 공통 원장 확장,
시점·원천 혼합/대리값을 실측값으로 표시하는 방법은 기각. Brier/수익성 주장은 DX08 평가 전 보류.
