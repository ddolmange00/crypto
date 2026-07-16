---
type: implementation_plan
status: active
updated: 2026-07-16
component: 01_observe
tags: [crypto, flow_v3, observe, tdd, market-data]
authority: detailed implementation plan
goal: Goal.md
research: research.md
---

# 01_observe - 세부 구현 계획

## 0. 완료 정의

- 모든 관측값이 값+출처+event/receive time+quality를 운반한다.
- timestamp unknown, NaN/inf, sequence gap이 fresh로 통과하지 않는다.
- public candles는 closed only다.
- Binance L2 book이 공식 snapshot+diff+`pu` protocol로 동기화된다.
- 코어6 snapshot이 동일 schema로 생성되며 한 source 실패가 다른 필드를 가짜값으로 대체하지 않는다.
- `DataHealth`와 중첩 `MarketConditionSet`이 생성된다.
- 02/03/04/08은 01 public API만 읽고 collector/client를 직접 호출하지 않는다.
- 01 production package가 `trade.strategy`, `trade.risk`, `trade.execute`, `bot_app`을 import하지 않는다.
- mainnet public market data만 사용하며 API key/signature/order method가 없다.

## 1. 문서 계약 정정

### Task 1.1 - detector 소유권 단일화

**Modify**

- `01_flow_V3/01_observe/Goal.md`
- `01_flow_V3/03_strategy/Goal.md`
- `01_flow_V3/PLAN.md`

변경:

- `SignalDetectionFeed` 생산자를 03으로 이동한다.
- 01 output은 `ObservationFrame = MarketContext + SymbolSnapshot[]`이다.
- 00 call graph는 `01 capture -> 02 levels -> 03 detectors/opinions -> 04`다.
- 01이 engine registry callback을 실행하는 문구를 삭제한다.

**엔진 분배 규칙 (SSOT = `03_strategy/plan.md §S7-0`, 대표님 2026-07-16 "전략=무기"):** 57 엔진 중 **방향 주장 없는 순수 관측/파생 사실**(funding·OI·LSR·CVD 값·RSI·ATR·VWAP 등)은 `01_observe` producer로 분배한다 — "값"은 observe, "판정(방향)"은 03 detector. observe는 사실만 내고 롱/숏을 말하지 않는다. 착지 체크리스트 = §S7-0.

### Task 1.2 - code target 정정

- `code_target: 00_auto_trade/src/auto_trade/observe/`
- `00_auto_trade/01_observe/README.md`를 research/plan 상태와 public API로 갱신

## 2. Slice O1 - leaf quality/domain types

### Task 2.1 - RED tests

**Create**

- `tests/auto_trade/observe/test_quality.py`
- `tests/auto_trade/observe/test_models.py`
- `tests/auto_trade/observe/test_health.py`
- `tests/auto_trade/observe/test_architecture.py`
- `tests/auto_trade/conftest.py`

테스트 목록:

- `test_valid_field_requires_value_and_aware_event_time`
- `test_unknown_timestamp_is_unknown_time_not_fresh`
- `test_nan_and_infinity_are_invalid`
- `test_future_clock_skew_is_invalid`
- `test_transport_age_and_cache_age_are_both_enforced`
- `test_closed_candle_must_end_before_watermark`
- `test_candle_series_is_strictly_increasing`
- `test_orderbook_rejects_crossed_quotes`
- `test_snapshot_never_replaces_missing_mark_with_zero_or_candle_close`
- `test_required_stale_field_makes_health_unusable`
- `test_optional_missing_field_makes_health_partial`
- `test_observe_imports_no_strategy_risk_execute_or_bot_app`

실행:

```bash
PYTHONPATH=00_auto_trade/src pytest -q tests/auto_trade/observe/test_quality.py
```

### Task 2.2 - GREEN quality model

**Create:** `00_auto_trade/src/auto_trade/observe/quality.py`

```python
class FieldQuality(str, Enum):
    VALID = "valid"
    STALE = "stale"
    MISSING = "missing"
    INVALID = "invalid"
    GAPPED = "gapped"
    UNKNOWN_TIME = "unknown_time"
    UNAVAILABLE = "unavailable"

@dataclass(frozen=True)
class FieldMeta:
    source: str
    event_time: Optional[datetime]
    received_time: datetime
    received_monotonic: float
    sequence: Optional[int]
    quality: FieldQuality
    errors: Tuple[str, ...] = ()

@dataclass(frozen=True)
class Observed(Generic[T]):
    value: Optional[T]
    meta: FieldMeta
```

함수:

- `classify_quality(value, meta, policy, now, monotonic_now) -> FieldQuality`
- `is_usable(observed, policy) -> bool`
- `missing(source, received_time, monotonic_now, code) -> Observed`

### Task 2.3 - GREEN domain models

**Create:** `00_auto_trade/src/auto_trade/observe/models.py`

주요 타입:

- `Timeframe`
- `CandleBar(open_time, close_time, open, high, low, close, volume)`
- `PricePoint`
- `BookLevel`
- `OrderBookSnapshot(last_update_id, bids, asks)`
- `PositioningSnapshot`
- `FlowSnapshot`
- `LiquidationObservation`
- `DataHealth`
- `MarketRegime`, `MarketOverlay`, `MarketConditionSet`
- `SymbolSnapshot`
- `MarketContext`
- `ObservationFrame`

모든 collection은 immutable tuple/mapping proxy를 사용한다.

### Task 2.4 - health/requirements

**Create**

- `00_auto_trade/src/auto_trade/observe/health.py`
- `00_auto_trade/src/auto_trade/observe/requirements.py`

```python
@dataclass(frozen=True)
class FieldRequirement:
    path: str
    max_transport_age_seconds: float
    max_cache_age_seconds: float
    required: bool = True

def assess_health(snapshot, requirements, now, monotonic_now) -> DataHealth: ...
```

01은 requirement를 평가하지만 어떤 strategy가 활성인지 해석하지 않는다.

## 3. Slice O2 - Binance public adapters

### Task 3.1 - transport contract tests

**Create**

- `tests/auto_trade/observe/test_binance_rest.py`
- `tests/auto_trade/observe/test_binance_ws_messages.py`
- `tests/auto_trade/observe/fixtures/binance/*.json`

테스트:

- endpoint base가 `https://fapi.binance.com` public GET만 허용
- adapter constructor에 credential/signature/order method 없음
- malformed/NaN payload -> INVALID
- HTTP 429/418 -> shared cooldown event
- Retry-After parse
- source response timestamp와 local receive timestamp 둘 다 보존
- empty response -> MISSING, 0.0 아님

### Task 3.2 - REST adapter

**Create**

- `00_auto_trade/src/auto_trade/observe/sources/__init__.py`
- `00_auto_trade/src/auto_trade/observe/sources/base.py`
- `00_auto_trade/src/auto_trade/observe/sources/binance_rest.py`

초기 지원:

- klines history/bootstrap
- premium index: mark/index/funding
- open interest/current history
- positioning ratios
- exchange info/precision은 10과 공유하는 read-only metadata

기존 `urllib` 구현을 복사하지 않고 parse 함수와 transport를 분리한다.

### Task 3.3 - WS message parser

**Create:** `00_auto_trade/src/auto_trade/observe/sources/binance_ws.py`

stream:

- mark price
- aggTrade
- closed kline
- diff depth
- forceOrder

parser는 network loop와 순수 payload parse를 분리해 recorded fixture/replay에서 동일하게 사용한다.

## 4. Slice O3 - synchronized local orderbook

### Task 4.1 - RED sequence tests

**Create:** `tests/auto_trade/observe/test_orderbook_sync.py`

- diff를 snapshot 전 buffer
- old event drop
- first event `U <= lastUpdateId <= u`
- `pu == previous_u`
- gap -> GAPPED + resync request
- zero qty level remove
- absolute qty replace
- duplicate/out-of-order event idempotent ignore
- crossed book -> INVALID + resync
- resync 중 stale old book을 VALID로 publish하지 않음

### Task 4.2 - GREEN synchronizer

**Create:** `00_auto_trade/src/auto_trade/observe/orderbook.py`

```python
class BookSyncState(Enum):
    EMPTY = "empty"
    BUFFERING = "buffering"
    SYNCED = "synced"
    GAPPED = "gapped"
    RESYNCING = "resyncing"

class LocalOrderBook:
    def buffer(self, event: DepthEvent) -> None: ...
    def apply_snapshot(self, snapshot: DepthSnapshot) -> None: ...
    def apply(self, event: DepthEvent) -> None: ...
    def view(self, depth: int) -> Observed[OrderBookSnapshot]: ...
```

## 5. Slice O4 - coherent snapshot builder/cache

### Task 5.1 - cache

**Create:** `00_auto_trade/src/auto_trade/observe/cache.py`

- bounded key count
- original FieldMeta 보존
- single-flight source fetch
- source-specific numeric TTL
- cache miss/fetch failure distinction

### Task 5.2 - builder

**Create:** `00_auto_trade/src/auto_trade/observe/builder.py`

```python
class SnapshotBuilder:
    async def build_symbol(self, symbol: str, *, watermark: datetime) -> SymbolSnapshot: ...
    async def build_context(self, *, watermark: datetime) -> MarketContext: ...
    async def capture(self, symbols: Sequence[str]) -> ObservationFrame: ...
```

- frame watermark는 capture 시작 시 고정
- symbol concurrency bounded
- field source failure isolation
- mark fallback 금지
- closed candles only
- health를 build 마지막에 계산

### Task 5.3 - replay determinism

**Create**

- `00_auto_trade/src/auto_trade/observe/replay.py`
- `tests/auto_trade/observe/test_replay_determinism.py`

같은 event log + same clock에서 byte-equivalent domain snapshot을 만든다. lookahead 방지를 위해 event_time보다
미래 event를 current watermark에 적용하지 않는다.

## 6. Slice O5 - market condition facts

### Task 6.1 - 상태 타입/히스테리시스

**Create**

- `00_auto_trade/src/auto_trade/observe/conditions.py`
- `tests/auto_trade/observe/test_conditions.py`

초기 조건:

- primary: TREND/RANGE/TRANSITION/UNKNOWN
- overlays: VOL_SHOCK, LIQUIDITY_DROUGHT, LIQUIDATION_CASCADE,
  DERIVATIVE_DISLOCATION, CONTAGION, EVENT_WINDOW, DATA_DEGRADED, EXCHANGE_DEGRADED

각 condition spec:

- required facts
- enter threshold/duration
- exit threshold/duration
- minimum evidence count
- missing-data result
- revision increment rule

숫자는 `auto_trade.infra.settings`에 typed numeric dial로 둔다. conditions 자체는 항상 계산한다.

### Task 6.2 - no-policy boundary

architecture test로 01에 `ALLOW`, `HALT_NEW`, `REDUCE`, `position`, `order`, `kill_switch` 정책 구현이 없음을
검사한다. condition -> action map은 06/08 plan에서 구현한다.

## 7. Slice O6 - MarketContext

### Task 7.1 - 느린 source contract

**Create:** `00_auto_trade/src/auto_trade/observe/context.py`

- US indices
- macro calendar/event window
- stablecoin dislocation
- exchange system incident
- optional news facts

각 source를 독립 Observed 필드로 유지하며 전체 context fetch 실패로 symbol facts를 버리지 않는다.

### Task 7.2 - context revision

context는 immutable revision object로 캐시하고 SymbolSnapshot은 revision id를 참조한다. 스캔마다 동일한 큰
context를 복사하지 않는다.

## 8. 02/03 consumer 계약

### 02_levels

- candles/volume profile input은 `SymbolSnapshot.candles`
- raw synchronized orderbook은 동적 overlay 참고만, major horizontal Level SSOT는 02
- 02가 Binance client를 직접 import하면 architecture test fail

### 03_strategy

- `StrategyInputSpec`이 required field paths/max-age를 선언
- 03이 detector를 실행
- unusable requirement -> detection 없음 + structured reason
- 03이 snapshot 값을 0/neutral로 대체하지 않음

## 9. 기존 파일 처분 계획

| 현재 파일/경로 | 작업 | 삭제/종료 조건 |
|---|---|---|
| `trade/observe/scanner/market_types.py` | REPLACE | V3 consumers 이관 + schema parity test |
| `trade/observe/scanner/market_data.py` | REWRITE then RETIRE | V3 builder/core6 shadow smoke |
| `trade/observe/scanner/binance_live_client.py` | EXTRACT parsers/governor then RETIRE | REST/WS fixture+rate tests |
| `trade/infra/ws/candle_buffer.py` | EXTRACT closed-bar tests | V3 WS replay parity |
| `trade/observe/analysis/orderbook.py` | SPLIT | raw sync=01, interpreted detector=03 |
| `trade/observe/analysis/approach_character.py` | MOVE logic to 03 | detector equivalence tests |
| `trade/observe/analysis/tradeability.py` | REPLACE | condition facts + 06/08 policy tests |
| `trade/execute/support_resistance_gate.py` capitulation | MOVE to 03 | execute import 0 |

cutover 전 기존 파일은 삭제하지 않는다. user dirty changes를 보존하고 V3는 새 package에서 독립 테스트한다.

## 10. env 정리 계획

V3에 이식 금지:

- `CRYPTO_LOW_TF_CANDLES_ENABLED`
- `CRYPTO_HTF_CANDLES_ENABLED`
- `CRYPTO_BASIS_WIRING_ENABLED`
- `CRYPTO_LSR_PERCENTILE_ENABLED`
- `CRYPTO_A5_POSITIONING_ENABLED`
- `CRYPTO_MICROSTRUCTURE_ENABLED`
- `CRYPTO_LIQUIDATION_ESTIMATE_ENABLED`
- `CRYPTO_NEWS_FEED_ENABLED`
- `CRYPTO_SCAN_PARALLEL_ENABLED`
- `CRYPTO_DROP_FORMING_BAR`
- `CRYPTO_RATE_GOVERNOR_ENABLED`

유지 가능한 숫자 dial:

- source timeout/cache TTL/rate cooldown
- timeframe history count
- orderbook depth/buffer capacity
- field max-age/clock-skew
- condition hysteresis windows/thresholds
- bounded concurrency

## 11. 검증 명령

```bash
PYTHONPATH=00_auto_trade/src pytest -q tests/auto_trade/observe
python3 -m compileall -q 00_auto_trade/src/auto_trade/observe
rg -n 'trade\.(strategy|risk|execute)|bot_app|broker\.submit' 00_auto_trade/src/auto_trade/observe
rg -n 'API_KEY|SECRET|signature|new_order|order endpoint' 00_auto_trade/src/auto_trade/observe
rg -n '[A-Z0-9_]+_ENABLED' 00_auto_trade/src/auto_trade/observe
```

## 12. 실행 체크리스트

- [x] Goal/current plan 충돌 확인
- [x] live producer/consumer와 재사용 자산 조사
- [x] Binance 공식 depth protocol 조사
- [x] microstructure/regime 자료 조사
- [x] Goal/PLAN detector 소유권 정정 (2026-07-16)
- [x] O1 tests RED (2026-07-16, missing module collection failure 확인)
- [x] O1 quality/models/health GREEN (2026-07-16, observe 20 tests pass)
- [~] O2 REST/WS adapter (2026-07-16, public allowlisted GET/WS request builder와
  credential/signing parameter rejection 완료; transport/rate/reconnect/builder 배선 잔여)
- [x] O3 local orderbook sync (2026-07-16, official snapshot/diff/pu protocol 6 tests)
- [~] O4 coherent builder/replay (required-field provenance watermark, freshness health,
  post-watermark candle exclusion, deterministic frame identity 구현; durable replay/transport integration 잔여)
- [ ] O5 market condition facts
- [ ] O6 context
- [ ] core6 public-data shadow smoke
- [ ] 02/03 consumer architecture tests

## 검수 결과 반영 (codex 4번째 채널 — 2026-07-16)

> 커밋 9ef201d, codex 모델-독립 재검수. lead 실코드 재대조 **CONFIRMED**. **Grok·Claude(quant/safety)가 둘 다 놓친 lookahead** — candle 닫힘만 확인하고 field 우회를 못 봄.

- [ ] **S0 미래 필드 lookahead (watermark가 candle만 게이트, field 미게이트)** (`observe/builder.py:35-46,94`, `health.py:58-90`) — watermark = `min(captured_at, *required_times)`인데 `required_times`는 `requirement.required` field만 수집. `closed_candles`는 `close_time<=watermark`로 거르지만 **`fields=copied_fields`는 그대로**(watermark 무시). requirements 비거나 field가 requirement에 없으면 `assess_fields`가 평가 안 함 → `event_time>watermark`인 미래 field가 `HEALTHY`로 잔존 → LevelBook/detector가 미래값 소비. 현재 production `FieldRequirement` 생성자 미배선이라 잠재(배선 시 발현). → **필수 field-use registry + 모든 field `event_time<=watermark` 검증 강제** + field도 watermark로 게이트. (codex S0, lead CONFIRMED) ★배선 전 필수
- 상세 = [`pipeline/results/session_20260716_codex_4th_channel_review.md`](../../pipeline/results/session_20260716_codex_4th_channel_review.md)
