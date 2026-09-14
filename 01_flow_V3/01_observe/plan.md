---
type: implementation_plan
status: active
updated: 2026-07-26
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
- `data_health.state==HEALTHY` ⇒ 스냅샷의 **모든 field**가 `event_time <= captured_at` (미래 관측 0 — R6 봉인). *(정정 2026-07-17: watermark=min(captured_at,*required_times)이라 "모든 field ≤ watermark"는 수학적 불가 — 신선한 required field가 항상 위반. no-lookahead 경계 = captured_at이 정확. candle은 기존대로 watermark 절단.)*
- 미선언(unknown) field가 `SymbolSnapshot.fields`에 present → fail-closed(UNUSABLE). (field-use registry)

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

- `code_target: 00_auto_trade/src/auto_trade/market_data/`
- `00_auto_trade/01_observe/README.md`를 research/plan 상태와 public API로 갱신

## 2. Slice O1 - leaf quality/domain types

### Task 2.1 - RED tests

**Create**

- `tests/auto_trade/market_data/test_quality.py`
- `tests/auto_trade/market_data/test_models.py`
- `tests/auto_trade/market_data/test_health.py`
- `tests/auto_trade/market_data/test_architecture.py`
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
PYTHONPATH=00_auto_trade/src pytest -q tests/auto_trade/market_data/test_quality.py
```

### Task 2.2 - GREEN quality model

**Create:** `00_auto_trade/src/auto_trade/market_data/quality.py`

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

**Create:** `00_auto_trade/src/auto_trade/market_data/models.py`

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

- `00_auto_trade/src/auto_trade/market_data/health.py`
- `00_auto_trade/src/auto_trade/market_data/requirements.py`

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

### Task 2.5 - R6 lookahead 봉인 (S0 — builder/health field gate) [3-part 검토 2026-07-17]

**Modify:** `observe/builder.py` · `observe/health.py` · `observe/models.py`

RED tests (`tests/auto_trade/market_data/`):
- `test_future_field_rejected` — requirements=(), fields={mark: event_time=captured_at+1h} → 현재 HEALTHY(버그 재현) → 기대 UNUSABLE + 위반 field 기록.
- `test_unrequired_present_field_is_assessed` — requirement 없는 present field가 평가되어 stale/미래면 health 반영.
- `test_unknown_field_fails_closed` — 미선언 field present → UNUSABLE.
- `test_healthy_implies_all_fields_within_watermark` — §0 불변식 직접 검증.

GREEN:
1. builder 무결성 guard: 모든 field `event_time<=captured_at` 검증, 위반=UNUSABLE+invalid_fields 기록 (`builder.py:94` fields 무-gate 봉합).
2. health 전수 평가: `assess_fields`가 **present fields 전체** 순회 — requirement 없는 field도 default freshness policy로 판정 (`health.py:58` requirements-only 봉합).
3. `SymbolSnapshot.__post_init__`에 fields watermark 정합 검증 확장 (`models.py:210-211` candles-only 봉합).

경계: candle gate(정상)·risk/execute/strategy 코어·production FieldRequirement 배선(별도) 불변. 검수: S0 — writer≠reviewer, codex(발견자)+safety-auditor REFUTE.

## 3. Slice O2 - Binance public adapters

### Task 3.1 - transport contract tests

**Create**

- `tests/auto_trade/market_data/test_binance_rest.py`
- `tests/auto_trade/market_data/test_binance_ws_messages.py`
- `tests/auto_trade/market_data/fixtures/binance/*.json`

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

- `00_auto_trade/src/auto_trade/market_data/sources/__init__.py`
- `00_auto_trade/src/auto_trade/market_data/sources/base.py`
- `00_auto_trade/src/auto_trade/market_data/sources/binance_rest.py`

초기 지원:

- klines history/bootstrap
- premium index: mark/index/funding
- open interest/current history
- positioning ratios
- exchange info/precision은 10과 공유하는 read-only metadata

기존 `urllib` 구현을 복사하지 않고 parse 함수와 transport를 분리한다.

### Task 3.3 - WS message parser

**Create:** `00_auto_trade/src/auto_trade/market_data/sources/binance_ws.py`

stream:

- mark price
- aggTrade
- closed kline
- diff depth
- forceOrder

parser는 network loop와 순수 payload parse를 분리해 recorded fixture/replay에서 동일하게 사용한다.

## 4. Slice O3 - synchronized local orderbook

### Task 4.1 - RED sequence tests

**Create:** `tests/auto_trade/market_data/test_orderbook_sync.py`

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

**Create:** `00_auto_trade/src/auto_trade/market_data/orderbook.py`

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

**Create:** `00_auto_trade/src/auto_trade/market_data/cache.py`

- bounded key count
- original FieldMeta 보존
- single-flight source fetch
- source-specific numeric TTL
- cache miss/fetch failure distinction

### Task 5.2 - builder

**Create:** `00_auto_trade/src/auto_trade/market_data/builder.py`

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

- `00_auto_trade/src/auto_trade/market_data/replay.py`
- `tests/auto_trade/market_data/test_replay_determinism.py`

같은 event log + same clock에서 byte-equivalent domain snapshot을 만든다. lookahead 방지를 위해 event_time보다
미래 event를 current watermark에 적용하지 않는다.

## 6. Slice O5 - market condition facts

### Task 6.1 - 상태 타입/히스테리시스

**Create**

- `00_auto_trade/src/auto_trade/market_data/conditions.py`
- `tests/auto_trade/market_data/test_conditions.py`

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

숫자는 `auto_trade.storage.settings`에 typed numeric dial로 둔다. conditions 자체는 항상 계산한다.

### Task 6.2 - no-policy boundary

architecture test로 01에 `ALLOW`, `HALT_NEW`, `REDUCE`, `position`, `order`, `kill_switch` 정책 구현이 없음을
검사한다. condition -> action map은 06/08 plan에서 구현한다.

### O5 정정 — 2축 합의규칙: 중립은 반대표가 아니다 (2026-09-04)

**증상.** 라이브 24h 관측(`data/auto_trade_runtime/observation_snapshots.sqlite3`, 9,149행·6심볼)에서
`regime = transition` **100%**. TREND 전용 무기(A_pullback_swing·BM1·C2)와 RANGE 전용 무기(L4·RF1)가
`strategy/requirements.py::requirement_disqualifiers` 의 `regime_not_allowed` 로 24h 전량 사망.

**근본원인 (2단).**

1. **합의규칙 결함(진짜 원인).** 구 `_classify_regime` 은 밴드 *안*(중립) 읽기를 `"transition"` 문자열로
   라벨한 뒤 그것을 다른 축과 **한 표로 비교**했다. 그래서 한 축이 상시 중립이면 다른 축이 아무리
   결정적이어도 "불일치 → transition" 이 됐다. ADX 가 판정한 **64.2%(trend 24.4% + range 39.8%)가
   전량 폐기**된 경로가 이것이다.
2. **Hurst 축은 밴드가 틀린 게 아니라 원래 침묵한다(측정).** 라이브 1h Hurst = 0.469~0.544 이고
   귀무 밴드 `[0.4241, 0.5759]` 밖으로 나간 표본이 **0 / 9,149**. 심볼별 산포 sd 0.007~0.011 은 추정량
   자신의 오차막대(σ=0.04615)보다 **4~6배 작다** — 즉 H1·20일 창에서 크립토는 랜덤워크와 통계적으로
   구별되지 않는다는 정직한 답이며, 0.5 근방 어떤 임계도 신호를 잡음에서 분리할 수 없다. 창이 유일한
   레버인데 σ=0.010 을 만들려면 H1 약 10,000봉(14개월)이 필요해 500봉 fetch 티어 밖이다.

**수정.** 축 판정을 4값(`trend`/`range` = 결정적, `neutral` = 밴드 안·의견 없음, `abstain` = 계산 불능)으로
쪼개고, 합의는 **결정적 의견만 센다**: 결정적 1개 → 그 라벨 · 결정적 2개 동의 → 그 라벨 · 결정적 2개 충돌 →
TRANSITION · 결정적 0개 → TRANSITION · 양축 계산 불능 → UNKNOWN. evidence 줄에 `adx_axis=`/`hurst_axis=`
를 실어 침묵한 축이 **감사 가능**하게 했다(구 포맷은 중립과 진짜 충돌이 동일하게 찍혀 진단 불가였다).

**백필 실측(read-only, 저장된 9,149 (adx,hurst) 쌍을 실배포 primitive 로 재판정).**

| symbol | n | trend | range | transition | 라벨링률 |
|---|---:|---:|---:|---:|---:|
| BNBUSDT | 1,525 | 24.1% | 65.4% | 10.5% | 89.5% |
| BTCUSDT | 1,526 | 3.1% | 57.7% | 39.2% | 60.8% |
| DOGEUSDT | 1,522 | 44.3% | 21.0% | 34.6% | 65.4% |
| ETHUSDT | 1,526 | 34.5% | 5.2% | 60.2% | 39.8% |
| SOLUSDT | 1,525 | 34.5% | 42.0% | 23.5% | 76.5% |
| XRPUSDT | 1,525 | 6.0% | 47.2% | 46.8% | 53.2% |
| **ALL** | **9,149** | **24.4%** | **39.8%** | **35.8%** | **0% → 64.2%** |

**기각한 대안 — Hurst 롤링 분위수 밴드(심볼별 p25/p75).** 실측 결과 **잡음에서 결정성을 제조**한다:
같은 9,149행에서 경험 밴드로 양축이 결정적이 된 경우 Hurst 는 ADX 와 **266회 동의 / 264회 반대**
(50.2% ± 2.2pp = 독립). 합의규칙이 결정적 축에 거부권을 주므로, 배선하면 ADX 라벨을 만들어내는 만큼
무작위로 파괴한다. 시도한 모든 (창, 분위수) 조합에서 라벨링률은 64.8% → 62.1~67.8% 로만 움직였다.
따라서 **롤링 밴드는 배선하지 않는다**(근거 없는 거부권 신설 금지). 근거 주석 SSOT =
`observe/conditions.py` `_HURST_NULL_SIGMA` 위 블록.

**미확인.** Hurst/ADX 축의 *전방 예측력* 비교(15/30/60분 부호일치)는 24h·표본 n=25~187·SE ±4~9pp 로
**검정력 부족 — 판정 불가**. 표본 축적 후 재측정 대상이며, 현재 어느 축도 "예측력 있다/없다"로 단정하지 않는다.

## 7. Slice O6 - MarketContext

### Task 7.1 - 느린 source contract

**Create:** `00_auto_trade/src/auto_trade/market_data/context.py`

- US indices
- macro calendar/event window
- stablecoin dislocation
- exchange system incident
- optional news facts

각 source를 독립 Observed 필드로 유지하며 전체 context fetch 실패로 symbol facts를 버리지 않는다.

### Task 7.2 - context revision

context는 immutable revision object로 캐시하고 SymbolSnapshot은 revision id를 참조한다. 스캔마다 동일한 큰
context를 복사하지 않는다.

### O6 현행 감사와 구현 계약 (2026-07-26)

**현행 판정 = 부분 구현.** `macro_calendar.py`의 FOMC/CPI/NFP resolver, entry RELEASE 구간 0.5 sizing,
entry/manage 공용 `LatestMarketContext` 소비는 존재한다. 그러나 로컬 일정까지 Finnhub/FRED credential 조건에
묶여 keyless runtime에는 producer가 없고, `conditions.py`의 `EVENT_WINDOW`는 여전히
`no_feed(o6_macro_calendar_unbuilt)`다. risk approval/journal에도 event revision·multiplier·fallback이 없다.

- [x] `observe/macro_calendar.py`의 네트워크 불필요 일정 판정을 credential-free publisher로 분리하고
  `app/bootstrap.py`·`app/worker_group.py`에서 항상 조립한다. Finnhub/FRED numeric field 수집만 credential 조건부다.
  ✅실물감사 2026-08-01: `observe/event_window.py:346-417` + `bootstrap.py:530-539` 무조건 조립 + `test_event_window.py`·`test_macro_calendar.py`
- [x] Desk 관측 plane에서 BLS ICS 공식 일정을 `event_id`/발표시각/publisher로 로컬 hazard와 대조하고
  `MATCHED|SCHEDULE_MISMATCH`를 표시한다(2026-08-21). 이 영수증은 관측·수동검토 입력일 뿐
  `EventWindowPublisher` 권위가 아니며 `scheduled_at_utc`를 덮지 않는다. 실제 판단 승격은 아래 O6
  revision parity/replay receipt가 끝난 뒤 별도 수행한다. 증거=`session_20260821_crypto_desk_data_update.md`.
- [x] versioned `EventWindowFact(event_kind, window, scheduled_at, resolved_at, available_at,
  context_revision, source_status, schedule_digest, schedule_exhausted)`를 단일 사실 계약으로 만든다.
  ✅실물감사 2026-08-01: `observe/event_window.py:135-204` + 6-way source_status + `test_event_window.py`
- [~] `observe/latest_context.py`에 monotonic revision/CAS를 두어 older publication을 거부하고 restart 뒤에도
  revision·nested timestamp coherence를 검증한다. — older 거부·CAS 실재(`latest_context.py:98-116`+테스트), revision은 in-process 전용으로 설계 변경(restart 동일성은 schedule_digest로 대체)
- [~] `observe/conditions.py`는 EVENT_WINDOW 상태를 evidence/overlay로 snapshot/scenario에 싣는다. typed
  `EventWindowFact` 자체와 revision은 아직 `SymbolSnapshot`·journal 종단에 결속되지 않았다. 전략별 hard disqualifier와
  risk size-only 정책은 분리하며, overlay 활성화가 기존 0.5 sizing을 전면 진입거부로 바꾸지 못한다.
  ✅실물감사 2026-08-01: `conditions.py:57-67`("never an entry veto") + `test_conditions_event_window.py:175,184,195`·`test_entry_event_axis.py:387`
- [ ] `app/entry_execution.py`·`manage/service.py`·06 approval·09 journal이 동일 context revision을 소비하고
  `NONE/missing/stale/future/error/schedule_exhausted`, baseline/applied multiplier, fallback reason을 보존한다.
- [ ] 테스트: keyless calendar publication, event 경계·일정 소진, stale/future/error 구분, out-of-order reject,
  entry/management/risk/journal revision parity. 타깃=`tests/auto_trade/market_data/test_macro_calendar.py`,
  `test_conditions.py`, `test_latest_context.py`, `tests/auto_trade/app/test_entry_event_axis.py`,
  `test_hazard_sizing_wiring.py`.

## 7.5 Slice O7 - split-9 raw fact 수용 스키마 + field-use registry [3-part 검토 2026-07-17]

> A1(03 research §엔진분배)이 split 9엔진의 raw fetch를 observe 생산자로 이전 확정 → 01이 **선언된 스키마 + 필드별 신선도 + WS sequence-gap 계약**으로 수용해야 lookahead 없이 착지. 현 코드는 이 계약 전무(generic `fields` bag만, 5개 약속 타입 grep 0 — lead 검증).

### Task 7.5.1 - 필드-스키마 registry
**Create:** `observe/field_registry.py` — split-9 필드명 SSOT(gex·max_pain·spot_perp_taker_div·obi·tfi·funding_to_settle·liq_notional·orderbook_gap + 코어 필드) + 필드별 default FreshnessPolicy(초 단위: orderbook_gap·obi·tfi / 분~시: gex·max_pain·funding_to_settle·spot_perp_taker_div). 미선언 present → fail-closed(Task 2.5 item-3와 동일 구조 = via-negativa).

### Task 7.5.2 - liquidation coverage + 타입 착지
**Modify:** `observe/models.py` — `LiquidationObservation(coverage, source_kind=THROTTLED_SNAPSHOT,…)` 신설(단독 절대 notional gate 금지 — research §3.3, generic Observed로 coverage 메타 못 실음). `PositioningSnapshot`/`FlowSnapshot`은 generic 유지 vs 타입드 = 구현 시 결정(liquidation만 타입 필수 판정).

### Task 7.5.3 - WS fact sequence-gap + 재현성
WS-유래 field: sequence 불연속 → `FieldQuality.GAPPED` (어댑터 stamp 계약 강제). SpotPerpCVD/CrowdFade "record 전 read(과거만)" 순서를 versioned causal fact로 보존 — replay에서 forming-bucket 미사용(Goal §7.3 fail-CLOSED) 회귀 테스트.

### Task 7.5.4 - MarketContext / ObservationFrame 타입 실체화
Goal §1.1 output 계약(`ObservationFrame = MarketContext + SymbolSnapshot[]`)이 타입으로 부재(grep 0) → `observe/models.py`+`builder.py`에 실체화, O6 context와 연결.

⚠️ S2 latent (실측 probe 대상): watermark=`min(required event_times)`에 신선도 등급이 크게 다른 fact 혼합 시(초 단위 obi + 시 단위 gex 동시 required) 오래된 fact가 watermark를 당겨 candle 과도 truncate 위험 — required 집합 설계 시 등급 분리, Stage 2 실측.

검증: `PYTHONPATH=00_auto_trade/src pytest -q tests/auto_trade/market_data` + `rg -n '[A-Z0-9_]+_ENABLED' 00_auto_trade/src/auto_trade/market_data`(env 토글 신설 0).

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

> **역사 이관 기준(비활성):** 아래 `trade/` 경로는 V3 설계 당시 migration source였다. V2 코드는
> 2026-07-20 `5dbc104`로 purge됐으므로 현재 실행 큐나 수정 대상이 아니다. 현행 구현 대상은
> `00_auto_trade/src/auto_trade/market_data/`와 §O6 계약뿐이다.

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
| split-9 raw fetch 원본(GEX/max-pain/spot-perp/OBI/TFI/funding-to-settle/liq/orderbook-gap) | EXTRACT parse→observe producer | detector는 값 read만, raw fetch 0 (03 §S7-0 item-7 강제) |

당시 보존 조건은 cutover와 `5dbc104` purge로 종료됐다. 남은 일은 실재 V3 파일과 문서의 stale 참조 정리뿐이다.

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
PYTHONPATH=00_auto_trade/src pytest -q tests/auto_trade/market_data
python3 -m compileall -q 00_auto_trade/src/auto_trade/market_data
rg -n 'trade\.(strategy|risk|execute)|bot_app|broker\.submit' 00_auto_trade/src/auto_trade/market_data
rg -n 'API_KEY|SECRET|signature|new_order|order endpoint' 00_auto_trade/src/auto_trade/market_data
rg -n '[A-Z0-9_]+_ENABLED' 00_auto_trade/src/auto_trade/market_data
```

## 12. 실행 체크리스트

- [x] Goal/current plan 충돌 확인
- [x] live producer/consumer와 재사용 자산 조사
- [x] Binance 공식 depth protocol 조사
- [x] microstructure/regime 자료 조사
- [x] Goal/PLAN detector 소유권 정정 (2026-07-16)
- [x] O1 tests RED (2026-07-16, missing module collection failure 확인)
- [x] O1 quality/models/health GREEN (2026-07-16, observe 20 tests pass)
- [x] O2 REST/WS adapter (2026-07-17 슬라이스19 — public-only transport, rate/reconnect,
  closed-bar capture와 builder 배선 및 credential/signing parameter rejection 완료)
- [x] O3 local orderbook sync (2026-07-16, official snapshot/diff/pu protocol 6 tests)
- [x] O4 coherent builder/replay (required-field provenance watermark, freshness health,
  post-watermark exclusion, deterministic frame identity와 durable capture/replay integration 완료)
- [x] O5 market condition facts (2026-07-18 슬라이스31 — 2축 regime, overlays,
  hysteresis, PIT/lookahead guards와 scan consumer 배선 완료)
- [~] O6 context — credential-free producer·단일 EventWindowFact·entry/manage sizing은 착지 완료.
  **잔여 = typed fact를 snapshot→scenario→risk→manage→09 journal의 한 revision으로 결속하고 독립 holder
  재읽기를 제거하는 것**이다.
- [x] core6 public-data shadow smoke (Stage 3 I5 public-data shadow E2E)
- [x] 02/03 consumer architecture tests — ✅2026-08-01 잠금 완료: `strategy/test_architecture.py::test_levels_strategy_weapons_never_import_observe_transport` + `observe/source_fields.py` 상수 분리(같은 날 강등→재승격)

## 검수 결과 반영 (codex 4번째 채널 — 2026-07-16)

> 커밋 9ef201d, codex 모델-독립 재검수. lead 실코드 재대조 **CONFIRMED**. **Grok·Claude(quant/safety)가 둘 다 놓친 lookahead** — candle 닫힘만 확인하고 field 우회를 못 봄.

- [x] **S0 미래 필드 lookahead (watermark가 candle만 게이트, field 미게이트)** ✅ 봉합 2026-07-17 (Task 2.5 구현 — 2렌즈(grok+codex) 검수 2라운드, skew 공유 상수·unassessed_fields 가시화·HEALTHY 불변식(None-time 포함)·중복 requirement ValueError. 408 passed EXIT=0. ⚠️신규 소비자 규칙: **data_health 무시하고 snapshot.fields raw 소비 금지** — HEALTHY 게이트 필수, arch test 후보) (`observe/builder.py:35-46,94`, `health.py:58-90`) — watermark = `min(captured_at, *required_times)`인데 `required_times`는 `requirement.required` field만 수집. `closed_candles`는 `close_time<=watermark`로 거르지만 **`fields=copied_fields`는 그대로**(watermark 무시). requirements 비거나 field가 requirement에 없으면 `assess_fields`가 평가 안 함 → `event_time>watermark`인 미래 field가 `HEALTHY`로 잔존 → LevelBook/detector가 미래값 소비. 현재 production `FieldRequirement` 생성자 미배선이라 잠재(배선 시 발현). → **필수 field-use registry + 모든 field `event_time<=watermark` 검증 강제** + field도 watermark로 게이트. (codex S0, lead CONFIRMED) ★배선 전 필수
- 상세 = [`pipeline/results/session_20260716_codex_4th_channel_review.md`](../../pipeline/results/session_20260716_codex_4th_channel_review.md)

## F축 — 수집→판단 살 붙이기 (2026-08-18)

- [x] **F-1/D4 요청 경제성:** parameterless `fundingInfo`를 source 인스턴스 공용 5분
  singleflight/cache로 수렴했다. 실패는 15초 negative-cache 뒤 재시도하며 cooldown은 그대로 전파한다.
  replay는 역사 cadence를 측정한 척하지 않고 `[]`를 `replay_static_default_8h` provenance로 서빙한다.
  소비자를 찾지 못한 raw top-LSR `limit=1` capture만 제거하고 divergence `limit=288` history는 유지한다.
- [x] **F-1/D3 basis 계측 기반:** 같은 `premiumIndex` 응답의 valid `index_price` 원값을
  `observation_snapshots` nullable REAL 열에 append-only 저장한다. basis 판단·임계·weapon은 추가하지 않는다.
- [x] **F-3/D6 OBI 계측:** 10bp symmetric-mid notional fact를 매 scan의 독립 depth census로 생산하고,
  band truncation·429 cooldown·future/stale/provenance·numeric invariant를 fail-closed 처리해 observation
  plane에 저장한다. 임계/방향 판단은 추가하지 않는다.
- [x] **F-5/D8 freshness:** 전 Binance scalar field의 기본 정책 registry, cadence-derived mark ceiling,
  OI source event-time PIT, strict-causal FlowReader anchor, secret-free macro capability와 fetch-completion
  availability를 typed surface로 확장했다.

검증: source TTL/negative-cache/concurrency, capture request shape, 신규·legacy DB migration,
scan persistence, replay provenance를 관련 테스트로 잠근다.

## 2026-09-10 재기동 경계 — forceOrder 지식 시점

- [x] 현재 연결과 직전 닫힌 분의 coverage 교집합, 분별 receipt cutoff, future-read 거부,
  부분 관측의 우세 방향 abstain, 유지 중인 빈 분의 late print 삽입, 보관 밖 과거 분의 MISSING을
  source→cascade→capture 단일 경로에 반영했다. v3 계산 버전으로 구분한다.
- [x] cold-start6red/보관 경계2red 재현 후 cascade+capture61passed, observe+bootstrap+scan1103passed.
  실제 capture 경합과 동일 bucket 두 번 수신도 이전 커밋/현행 함수 대조로 확인했다.
- 검수·재기동·최종 전체 회귀 근거는 [S12 통합 세션 §15](../../pipeline/results/session_20260909_s12_total_cost_execution.md)에 둔다.

## 2026-09-11 S11 연결 종료 계약 보완

- [x] 실제 stream 종료를 알게 된 시점에 연결 epoch를 즉시 닫는다. 정상 종료·예외·취소 뒤
  socket cleanup/backoff의 await 중 과거 epoch로 새 닫힌 분을 NO_EVENT로 판정하지 않는다.
  기존 하나의 collector·locked read·cold-start·partial abstain·전략 임계는 유지한다.
- [x] 기존 `_loop`를 fake async connection/clock으로 실행해 분 경계·종료·재연결을 재현한다.
  수정 전 반례와 수정 후 cascade/capture/연결 소비 경계 검증을 같은 증거 묶음에 보존한다.
- scope = `observe/sources/binance_ws.py`, `tests/auto_trade/market_data/test_cascade.py`.
  실제 collector·운영 DB를 사용하지 않는다. fullengine7669/1skip 이후 변경으로 별도 식별한다.
- 당시 후속으로 남긴 typed coverage witness·동일 watermark revision·재시작 폐기 경계 보존은
  아래 관측 개정 계약에서 구현·검증했다. 이 연결 종료 검증만으로 전체 패밀리 완료를 주장하지 않는다.
  [S11 조사 근거](../../pipeline/results/session_20260911_algorithm_continuation_bundle/s11_contract_mapping.md).
- 결과: red7→green0, lead 관측·부팅·스캔1,140 passed, 659파일 검증 중 변경0. sol 독립3/122 및
  watcher 취소 경합 검수 accepted 결함0. 이전 전체 회귀와 별도인 두 파일 변경이다.
  [반례·변경·검증](../../pipeline/results/session_20260911_algorithm_continuation_bundle/s11_disconnect/results.md).

## 2026-09-11 S11 관측 개정·영속 근거 계약 (구현·검증 완료, 패밀리 잔여)

- 목적: 같은 coherent watermark에서 바뀐 외부 관측을 잃지 않고 당시 판정과 함께 보존한다.
  `ForceOrderRead`와 `LiquidationCascadeFact`를 기존 leaf model로 이동(기존 import 경로 alias 유지)하고
  `MarketConditionSet`에 typed fact를 연결한다. 대표 snapshot/비전수·원 집계 양쪽·receipt·연결 epoch·
  폐기 경계를 기록한다. 집계 수식, threshold, 전략 roster는 이 작업에서 바꾸지 않는다.
- identity: builder는 존재하는 typed 외부 witness를 frame identity에 포함한다. 관측 revision은
  scenario geometry/semantic revision과 별개이며 신규 주문 경로 또는 대기창 초기화 계약이 아니다.
- store: `observation_snapshots`의 기존 행/seq/열 값을 보존하는 원자적 schema migration으로
  UNIQUE를 `(symbol, observed_at, frame_id)`로 확장한다. 동일 frame 재기록은 no-op, 같은 watermark의
  새 frame은 append한다. nullable `condition_witnesses_json`, `written_at`, `visible_at`를 추가한다.
  새 행은 source COMMIT 이후 seal하고, 중간 장애 행은 재시작 당시 clock으로 seal한다. legacy의
  unknown physical clock을 조작하지 않는다. actual runtime/replay의 exchange clock을 주입한다.
- reads: latest는 watermark→captured_at→seq 순서다. observed/captured/written/visible cutoff를 먼저
  적용하고 개정을 선택하며 최신 NULL 가격은 과거 값을 되살리지 않는다. schema probe와 SELECT를
  같은 read snapshot에 묶어 migration 경합도 차단했다. Desk/Telegram·replay/일일 리포트까지 연결했고
  일일 census는 frame revision과 고유 관측 수를 구분한다. 저장 실패는 기존 fail-soft이다.
- covariance: 정확한 가격 panel과 stress 표본 구성을 cache key에 반영해 동일 watermark 가격 수정과
  기간 만료가 과거 추정값에 가려지지 않도록 보완했다.
- restart: 보관 기간(기본3일)의 최신 유효 raw read를 스트리밍으로 찾아 cutoff/폐기 경계/identity만
  복구한다. 새 오류·NULL·손상 witness가 이전 복구 근거를 지우지 않으며 전체 행 수 제한은 없다.
  과거 bucket·coverage는 되살리지 않는다. 신규 연결은 신규 epoch이며 downtime은 NO_EVENT가 아니다.
- 검증: TEMP SQLite에서 legacy migration 원본 보존, 동일 frame 중복/동시 append, 같은 watermark
  두 판정, 과거 cutoff, COMMIT/seal 장애·재시작, empty/full/partial/future/discarded read를 검증한다.
  `tests/auto_trade/market_data`, observation store, scan/bootstrap, markout/covariance 소비 경계를 실행한다.
  운영 collector/DB/봇은 사용하지 않는다. 증거는 기존 continuation bundle의 `s11_witness/`에 둔다.

- 최종 검증: **엔진7740 passed/1 skipped + 소비자347 passed**, 663파일 각 실행 전후·실행 간 동일.
  skip은 Windows symlink 권한 부족이다. raw-less 미래 시각·schema 경합·복구/신선도 반례를 보완하고
  작성자 외 맥락 독립 검수로 재확인했다. S11 패밀리 전체·집계 의미·수익 우위는 완료 범위가 아니다.
  [검증·검수 종결](../../pipeline/results/session_20260911_algorithm_continuation_bundle/s11_witness/results.md).

## 2026-09-11 S11 대표 snapshot 원문·중복·집계 의미 (해당 계약 검증 완료)

- 목적: forceOrder 수신 원문에서 판정·저장까지 자료의 경제 단위와 중복 의미를 보존한다.
  기존 수집기 → `ForceOrderRead` → cascade → frame → observation store 경로를 확장한다.
  S12 고정 역사 A/B 소스·입력은 별도 동결되어 있으며 이 작업으로 교체하지 않는다.
- 공식 원문에서 `l`은 마지막 체결 수량, `z`는 누적 체결 수량, `ap`는 주문 평균가,
  `q`는 원주문 수량임을 재확인했다. `l * ap`는 관측용 추정치이며 실제 개별 체결액이나
  전수 청산액의 하한으로 주장하지 않는다. 원주문 수량·지정가 fallback으로 결측을 채우지 않는다.
- 기존 v3 witness는 그대로 해석하고 새 계산 버전을 분리한다. 고유 snapshot 원문·첫 수신 시각,
  중복 횟수·집계 전 양방향 추정치를 typed witness에 결속한다. 식별자는 전체 snapshot 내용과
  사건 시각에 근거하며, 공개되지 않은 order/trade ID 또는 snapshot 사이 누적 차액을 추정하지 않는다.
- 양방향 집계 뒤 기존 50M 상한을 같은 비율로 적용해 수신 순서로 우세 방향이 뒤집히지 않게 한다.
  누락·오류·미래 수신·보관 밖 자료·재연결의 불확실성은 기존 abstain/폐기 경계에 전달한다.
  새 collector·주문 경로·env 토글·전략 임계·로스터 변경은 없다.
- 작성 = Sartre(collector/model 및 해당 observe 테스트), 검수 = Einstein(실행 반례),
  Euclid(산술·식별 가능성), lead(저장·복구·통합). 사용 가능한 동일 Astra 계열의 맥락 독립 검수이며
  Sol/Terra/Luna 또는 서로 다른 모델 계열 검수를 수행했다고 주장하지 않는다.
- 검증: 보존된 7926/1skip 소스에서 red, 수정 소스에서 observe/capture/store 및 관련 소비 경계;
  TEMP SQLite에서 원문 round-trip·동일 watermark 개정·과거 cutoff·재시작을 실행한다.
  최종 전체 회귀·소비자 검증은 소스 동결 후 실행한다. 실제 실행 결과 전 완료로 표시하지 않는다.
  근거 경로: `pipeline/results/session_20260911_algorithm_continuation_bundle/s11_snapshot_semantics/`.


실행 결과: 작성자 최종129 passed·독립 QA 최종6그룹·저장/실제 부팅 재시작 경계와 **엔진7991 passed/1 skipped·소비자347 passed, 663파일 각 실행 전후·실행 간 동일**. 기반7926 소스의 실제 중복5.2M 반례를2.6M으로 교정했고, v3 고정 evidence ID를 보존했다. 초기 검수의 두 malformed read 예외도 별도 red→green→독립 재검증으로 종결했다. [증거](../../pipeline/results/session_20260911_algorithm_continuation_bundle/s11_snapshot_semantics/results.md).

다음 S11 교정 계약: capture의1초 허용 오차는 보존하되 판단은 실제 source event_time<=as_of인 표본만 쓴다. 현재 funding grid의 최신행 선택 전에 미래 source를 제외하여 같은 grid의 유효한 이전 표본을 유지한다. 실제 TEMP store→reader(default min-n20)→funding_crowding에서 +0.5초 표본이 rank0.05→1.0, not_fired→fired를 만들었다. 아직 교정 완료가 아니며 S12 frozen 입력의 도달성도 별도 확인한다. 실제 현금 FundingSettlementFact 경로와 8시간 표본의 의미 보강은 이 시점 결함과 구분한다. [원 재현](../../pipeline/results/session_20260911_algorithm_continuation_bundle/s11_funding_causality/initial_probe.json).


### 09-11 펀딩 source 시점 S0 — 해당 결함 검증 완료

capture의1초 허용 오차는 보존하며 두 funding query의 실제 source cutoff를 GROUP BY/최신행 선택 전에 적용했다. 같은 grid의 과거 causal 표본·물리 availability를 유지하며 reader도 미래 최신 raw clock/대표값을 통계·증거에서 제외한다. 기반14fail/36pass→관련97pass, 독립 raw-row oracle·엔진8011 passed/1 skipped·소비자347 passed, 663파일 각 실행 전후·실행 간 동일. 실제 정산 cash 경로·임계·로스터·운영 runtime은 바꾸지 않았다. 이로써 위 진행 중 S0 표기를 종결하며 펀딩 표본의8시간 grid 의미 정리는 후속으로 남긴다. [근거](../../pipeline/results/session_20260911_algorithm_continuation_bundle/s11_funding_causality/results.md).


<a id="dx01"></a>
## 2026-09-11 DX01 실데이터 공급·시점·coverage 계약

> 명시 GOAL 구현 진행 중. 원천 타입/store·공급자 parser/transport·native response sink→catalog→scan과 읽기 전용 Desk를 연결했다.
> 실운영 coverage/권한과 동일 point raw receipt 개정 보완은 진행 중이다. [실행 근거](../../pipeline/results/session_20260911_desk_exposure_execution.md).
> Goal: 이미지와 DOCX §4/§11에 필요한 실제 데이터를 같은 관측 원장으로 연결한다. 현재 운영 수집 성공은 미확인이다.

### 읽을 코드와 변경 소유권

- 기존 생산자: `00_auto_trade/src/auto_trade/market_data/sources/binance_rest.py:940` positioning_fields,
  `binance_ws.py:173` ForceOrderCollector, `observe/capture.py:326`, `observe/hyperliquid_collector.py:41`.
- 기존 저장/소비: `infra/flow_observations.py`, `infra/observation_snapshots.py`,
  `infra/hyperliquid_observations.py`, `app/scan.py:1831`, `app/flow_reader.py`,
  `scripts/ops/desk_data.py:5665` _lsr_axes / :6240 record_direction_feed,
  `dashboard/crypto_reader.py:2777` hyperliquid_history. 위 경로의 `infra/`와 `app/`는 `00_auto_trade/src/auto_trade/` 아래다.
- 공통형 확장: `observe/models.py`, `observe/source_fields.py`. 새 공급자는 기존 sources 디렉터리에
  `coinglass_source.py`, `onchain_source.py`를 추가할 수 있다(신규 계획 경로). vendor transport는 `infra/market_data.py`의
  무인증 Binance 경로와 섞지 않고 명시된 데이터 host/path/header만 가진 요청형으로 같은 관측 기반에 흡수한다.
  사용자 키는 fixture·브라우저·로그·query URL에 담지 않는다. 기존 Binance credential 거부 테스트는 그대로 통과시킨다.

### 공급 및 정규화 계약

| 요구 | 현재 확인된 기반 | 구현할 차이·외부 의존성 |
|---|---|---|
| 전체 롱숏 계좌비 | global-account producer·Desk 축 존재 | 계좌수 기준 비율·분모·period·timestamp를 저장하고 최신값/변화를 나눔 |
| 상위 계좌비 / 상위 포지션비 | top-position 배선, top-account 요청 제외 assertion 존재 | 둘을 별도 metric으로 수집. 최신 Binance 문서의 top-* 키 요구와 무인증 transport 충돌 해결 필요. 무키 가능하다고 가정하지 않음 |
| 실제 청산 | representative snapshot·witness·연결 coverage·raw 보존 | 가격/시간별 관측 시계열·velocity. `exhaustive=False`와 cap 전후 의미를 유지; 관측 안 됨과 0 구분 |
| 추정 청산 히트맵 | 해당 producer/store/renderer는 조사 범위에서 미발견 | CoinGlass v4 pair model1, Professional/Enterprise+키 필요. 가격×시간 cell, 모델버전·range·exchange·단위를 보존 |
| OI·funding·basis | 기존 flow store/reader·mark/index·정산 producer | OI 물량/USDT를 분리; basis `(mark-index)/index`; 8h grid 관측 rate와 실제 settlement를 다른 metric으로 보존 |
| CVD·aggressor·spot/perp | 기존 확정봉 delta/CVD·호가 기반 | 현물/선물, base qty/quote notional/비중/기울기를 분리. ±10bp OBI와 top10 depth를 혼합하지 않음 |
| Hyperliquid 고래·트레이더 | cohort collector/store/Desk history 존재 | 기존 15분·stale30분 표본과 시점별 cohort membership 재사용. 포지션 명목 변화≠순유입; venue와 표본수 표시 |
| 거래소 netflow·reserves·온체인 whale | 수치 producer는 조사 범위에서 미발견 | Glassnode PIT 또는 CryptoQuant. chain/asset/exchange/주소집합 revision·확정 시점·단위를 저장. 최신 주소 라벨로 과거 거래를 재분류하지 않음 |
| stablecoin 흐름 | 뉴스 키워드가 수치 공급 계약은 아님 | supply/mint/burn와 거래소 netflow 별도. USDT/USDC·체인·중복 bridge·issuer treasury 이동을 분리; 관련 지표가 없는 심볼은 unsupported |

온체인 provider는 보유 권한 내에서 하나의 metric에 하나를 선택한다. vendor 간 정의가 같다는 증거 없이
일별 값을 서로 이어 붙이지 않는다. 최신 공식 근거·정확 경로는 이 계층 research의 DX 절을 사용한다.
`CoinGlass 문서의 real-time`은 SLA·실제 수신 지연의 증거가 아니다. 토큰·구독 보유는 아직 미확인이다.
가정: 응답 없는 유료 선호 질문은 기존 구독 우선·추가 구매 미승인으로 처리한다.

**신규 schema 제안(실제 구현 전 dataclass/serializer로 고정):**

```python
# observe/models.py; 명칭은 기존 fact를 감싸는 공통 메타데이터이며 중복 계산 엔진이 아니다.
@dataclass(frozen=True)
class SourceMetricIdentity:
    provider: str
    metric: str
    asset: str
    chain: str | None
    venue: str | None
    population: str
    population_version: str
    period: str  # 표본 해상도; 5m/15m을 다른 series로 구분
    query_definition_digest: str  # 모델 range 등 값 정의를 바꾸는 인자; 단순 pagination은 제외
    unit: str
    method_version: str

@dataclass(frozen=True)
class SourceAvailability:
    identity: SourceMetricIdentity
    observation_key: str  # series + 관측 대상 창/좌표; receipt와 독립
    evidence_kind: str  # observation/proxy/model
    measurement_start: datetime | None
    measurement_end: datetime | None
    model_issued_at: datetime | None
    forecast_target_start: datetime | None
    forecast_target_end: datetime | None
    computed_at: datetime | None
    published_at: datetime | None
    received_at: datetime
    available_at: datetime
    revision_id: str
    supersedes_revision_id: str | None
    revision_order: int | None  # vendor 정의로 증명할 때만; 문자열 정렬/수신순서로 발명하지 않음
    receipt_id: str
    raw_digest: str
    status: str  # current/stale/missing/unsupported/auth_required/rate_limited/invalid
    coverage_basis: str  # wallets/connected_time/expected_bars/model_cells 등
    coverage_domain_digest: str  # 모집단·기간·가격영역 및 누락 interval/cell 목록의 저장 참조
    coverage_numerator: int | None
    coverage_denominator: int | None
    exhaustive: bool
    proxy_definition_digest: str | None  # 산식·cap·집계 전후 버전
    computation_admissibility: str  # usable/partial/unusable/unknown; freshness와 독립
    admissibility_reason: str
```

- Consumes: 공급자의 원문과 호출 시작/수신/영속 완료 시각; 관측 또는 추정 metric의 identity.
- Produces: 기존 snapshot/flow 원장이 참조하는 metadata+raw digest, Desk `data_catalog`/시계열.
- 관측/발행 timestamp 없으면 received_only 사실로 남긴다. 과거 event timestamp만으로 available_at을 소급하지 않는다.
  Glassnode computed_at도 API 공개 시각과 같다고 가정하지 않는다. DX08의 historical 가시성 등급을 함께 저장한다.
- raw response append→정규화 검증→capture 완료→가시화 순서. 동일 응답 digest는 중복 fact/증거 점수를 늘리지 않으며,
  수정값은 revision으로 추가한다. 관측 창 종료 후 공개되는 값은 당시 창에 선반영하지 않는다.
- measurement는 이미 발생한 입력의 관측창이고 forecast target은 모델이 설명하는 미래 대상창이다.
  observation/proxy의 실제 관측 종료가 decision_at 이후이면 제외한다. model은 확인된 issued/published/available
  시각이 cutoff 이내일 때 미래 forecast target을 가질 수 있다. 미래 target을 실제 미래 관측으로 간주하거나
  반대로 실제 미래 관측을 모델로 바꿔 허용하지 않는다. 모델 입력창이 미공개이면 그 한계도 metadata로 보존한다.
- series(정의·period·모집단/모델 version) → observation(대상 창/좌표) → revision(개정 계보) → receipt(수신 사건)를
  구분한다. 같은 구판을 재수신해도 새 fact나 새 개정이 아니다. cutoff에서 먼저 `available_at<=cutoff`인
  revision만 고르고 그 안에서 증명된 revision_order/supersedes 관계로 최신 개정을 택한다.
  새 개정 다음 구판을 늦게 받았다는 이유로 되돌아가지 않는다. 공급자가 개정 순서를 제공하지 않으면
  비교 불가 상태를 보존하고 마지막으로 증명된 값 또는 unknown을 반환하는 policy_version을 고정한다.
  수신 순서를 공급자 개정 순서로 가장하지 않는다. append-only receipt와 최초 가시성은 재시작 후에도 유지한다.
- coverage는 비율 하나가 아니다. 지갑8/10, 연결8/10분, 모델cell8/10의 basis/domain을 표시하고
  누락 interval/cell·미지원 가격대·실제 관측0·모델 추정치를 구분한다. fresh라도 계산창에 공백이 있으면
  velocity/CVD 연속 차분의 usable 여부를 별도로 판정한다. snapshot proxy의 산식·cap 전/후 값을 보존하고,
  clipping 경계의 증감을 실제 청산 velocity로 해석하지 않는다. sparse heatmap의 빈 cell은0으로 메우지 않는다.

### 실행 단계와 검증

- [ ] 1. 위 9행을 `(provider,metric,asset,venue,period)` 단위 inventory로 고정한다. 현 계약/실응답/권한 확인을 따로 기록하고,
  expected·available·usable 표본 수와 실패 이유를 저장한다. 새 credential 없이 실행 가능한 공개 단발 검증은 격리 경로에서 수행한다.
- [ ] 2. 테스트에 원문 fixture와 수신 시각을 넣어 성공·실패·오래됨·미래 source·단위 오류·권한 오류·429·부분 응답을 구분한다.
  heatmap malformed sparse index, 비정렬/중복 시각, NaN/Inf/음수 amount는 명시 거절; 합법 0은 보존한다.
- [ ] 3. 기존 producer→원장→frame→Desk를 확장한다. 현재 `log(global/top)` raw를 상위 포지션 비율로 라벨링하지 않는다.
  8h funding 표본 의미를 정정하고 기존 settled-cash 경로는 그대로 참조한다.
- [ ] 4. 권한 있는 유료 공급자는 sanitized 실제 응답·최초/최종 event·표본 수·지연·hash를 저장한다.
  없으면 parser/원장/UI fixture 검증까지 마치고 그 원천만 blocked_external로 남긴다. 모형 heatmap을 생성해 유료 원천 성공으로 대체하지 않는다.
- [ ] 5. 미래값이 현재 cutoff에 안 보이는지 임시 DB close/reopen과 revision 재수신으로 증명한다. 전체 expected symbol/metric coverage를 보고한다.
  5m/15m identity, 구판→개정→구판 재수신, future-target model 허용/미래 실제 관측 거절,
  같은80%지만 누락 위치가 다른 입력, proxy cap 경계·sparse 미관측의 반례를 포함한다.

추가 테스트 위치(신규): `tests/auto_trade/market_data/test_market_data_providers.py`,
`tests/auto_trade/storage/test_source_availability.py`. 아래는 구현할 시간 계약의 필수 assertion이다.

```python
# tmp_path + fixture만 사용; 공급자 과거값을 오늘 받았을 때 과거 decision에서 접근 불가.
assert measurement_end < decision_at < received_at <= available_at
assert eligible_for_decision(observation, decision_at) is False
assert eligible_for_decision(observation, available_at) is True
# eligible_for_decision(observation: SourceAvailability, decision_at: datetime) -> bool
# 는 evidence_kind별 관측/발행 시각·available_at·계산 admissibility를 검증하는 신규 순수 함수다.
# observe/models.py에 두며 forecast_target_end가 미래라는 이유만으로 model을 거부하지 않는다.
```

기존 회귀 명령:
```powershell
.venv/Scripts/python.exe -m pytest -q tests/auto_trade/market_data/test_binance_rest.py tests/auto_trade/market_data/test_cascade.py tests/auto_trade/market_data/test_capture.py tests/auto_trade/market_data/test_urllib_transport.py tests/auto_trade/storage/test_market_data.py tests/auto_trade/storage/test_flow_observations.py tests/auto_trade/storage/test_observation_snapshots.py tests/auto_trade/app/test_flow_reader.py tests/auto_trade/storage/test_hyperliquid_observations.py tests/test_hyperliquid_dashboard.py tests/test_desk_historical_series.py tests/test_desk_direction_axes.py
```
Expected: 기존 보호 assertion 유지, 새 반례는 교정 전 실패/후 성공. 실행 수는 실제 출력만 기록한다.

<a id="dx02"></a>
## 2026-09-11 DX02 근거·반증·추세와 전환 상태

**Files:** `observe/models.py`, `observe/market_view.py:540`, `observe/conditions.py`, `observe/indicators.py`,
`observe/builder.py`, `app/scan.py`, `infra/observation_snapshots.py`; 표시는 `scripts/ops/desk_data.py`와
`dashboard/desk_interpretation.py`. 테스트는 기존 `tests/auto_trade/market_data/test_market_view.py`, `test_conditions.py`,
`test_builder.py`, `tests/test_desk_interpretation.py`에 확장하고 신규 `tests/auto_trade/market_data/test_market_evidence.py`를 추가한다.

- Consumes: DX01 SourceAvailability를 통과한 기존 TrendFacts/BarFlowFacts/OBI/MarketConditionSet, 구조 anchor,
  이벤트 원문/발표/수신시각, 이전에 저장한 MarketState.
- Produces: `MarketEvidenceState`(신규 observe/models.py): symbol, as_of, horizon,
  trend_strength, reversal_pressure, regime, evidence_refs, counter_evidence_refs, unavailable_refs,
  previous_state_digest, policy_version, transition_reason. 두 강도는 유한 [-1,1] 또는 None이다.
- `build_market_evidence_state(snapshot: SymbolSnapshot, previous: MarketEvidenceState | None, *, decision_at: datetime) -> MarketEvidenceState`
  (신규 observe/market_view.py)로 기존 사실을 종합한다. 현재 4H/1H 구조 역할, 15m setup, 5m trigger,
  tick execution은 역할이며 4개 TF 다수결이 아니다. 더 짧은 전략 TF도 기존 선언을 존중한다.
- 그룹별 기여는 같은 raw digest·동일 파생 입력을 중복 투표하지 않는다. 산식·정규화 창·분모·quality·가용성은
  policy_version으로 재현한다. 기존 direction.evidence_balance/calibration.note를 계속 제공하고 확률 필드는 null로 둔다.
- TRANSITION은 이전 추세 약화와 반대 구조 확인을 별도 기록한다. 이벤트 위험은 상태 overlay이므로 EVENT가
  구조 방향을 덮어쓰지 않는다. 구조 무효화는 점수 hysteresis보다 우선한다.

- [ ] 1. 4H 하락/15m 반등, failed breakdown, spot/perp 반대 수급, sparse/stale, 동일 사실 반복 fixture를 만든다.
- [ ] 2. 두 축과 4TF 역할·독립 그룹·반증·data missing을 기존 snapshot에 저장한다.
- [ ] 3. source 개정 사건의 dedup과 시간 경과로 생기는 파생 상태 전이를 분리한다.
  새 revision뿐 아니라 source silence·freshness 만료 경계를 explicit decision_at으로 평가하고
  old→new와 `source_revised/freshness_expired` 이유를 Timeline에 남긴다.
  전이 ID는 기존 상태 digest·다음 상태 digest·만료 원인/경계에 결속한다. 같은 입력+같은 평가 시각은
  멱등이며 만료 이후 폴링마다 같은 전이를 반복하지 않는다. 만료 사건은 confirmation 횟수를 늘리지 않는다.
  새 응답 없이 만료 직전→정확 경계→직후·DB 재시작을 검증한다. 새벽/KST 전환도 UTC event identity를 바꾸지 않는다.
  scenario TTL은 DX03이 저장된 hypothesis ID/만료시각으로 판정해 `scenario_expired`를 생산한다.
  00 app/Desk read model이 이 사건을 같은 Timeline에 합치며 Observe가 Scenario를 역으로 읽지 않는다.
- [ ] 4. engine과 Desk가 동일 digest를 소비하는지 확인하고 LLM 설명은 그 digest의 근거 ID만 인용하도록 묶는다.
  생성 지연·다른 시점·invalid 수치는 기존 failure receipt와 함께 노출한다.

```python
# 신규 helper의 예상 동작; fixture snapshot은 기존 builder fixture로 만든다.
a = build_market_evidence_state(snapshot, previous=None, decision_at=decision_at)
b = build_market_evidence_state(snapshot, previous=a, decision_at=decision_at)
assert b.evidence_refs == a.evidence_refs
assert b.trend_strength == a.trend_strength
assert b.reversal_pressure == a.reversal_pressure
# DB writer는 같은 입력·평가 시각의 반복에는 이력을 추가하지 않는다.
# 같은 snapshot이라도 freshness 경계가 지난 평가에서는 전이1건을 추가하며 재처리 때는0건이다.
```
```powershell
.venv/Scripts/python.exe -m pytest -q tests/auto_trade/market_data/test_market_view.py tests/auto_trade/market_data/test_conditions.py tests/auto_trade/market_data/test_builder.py tests/auto_trade/market_data/test_indicators.py tests/test_desk_direction_axes.py tests/test_desk_interpretation.py
```
Expected: 입력의 인과성·부호·독립 표본 수 보존. 예시 -0.74/+0.58이나 0.60/0.48/0.40을 production 기본값으로 복사하지 않는다.

<a id="u9-horizons"></a>
## 2026-09-13 U9 — TF 시간지평 정책 SSOT · 캔들 이력 저장소 · 하드코딩 봉수 전수 교정 (대표님 09:3x 지시)

**지시(원문 요지):** "빗각이 TF 별로 14봉 하드코딩 = 최종 아님. 1분봉 14개로 빗각을 그릴 수 없다. 빗각 의미를 조사해 TF 별 봉 수를 다르게
책정하고, 그딴 식으로 하드코딩된 로직을 전수조사해 뜯어고쳐라. 봉 수집도 수백·수천 개."
**문제 클래스(§3-K):** 예시 = 빗각(`observe/indicators.py:573 normalized_slope`, lookback = `TREND_ATR_PERIOD=14`, 모든 TF 동일).
클래스 = **TF 와 무관하게 봉 개수로 고정된 시간지평 파라미터**(H 클래스). 전수 인벤토리 = 세션 번들 `maps/horizon_census.md`(researcher, 클래스 H/P/S/F/K).
**근거:** [R3 리서치](../../pipeline/results/session_20260913_upgrade_bundle/research/R3_horizons_gpt_luna.md)(GPT luna+웹, 2026-09-13) — 14 는 ATR 관례이지
추세각 기간이 아님 · ATR 정규화는 가격 스케일만 제거, 시간 스케일은 `β_log × bars_per_hour` 로 별도 정규화 · 알고리즘 값 = log-price OLS slope + ATR 정규화 slope +
t-stat/R²(HAC) · N 하한 30, 운영 50, 100 권장 · 지표 관례(RSI/ATR/ADX 14, EMA, BB 20, Donchian 20/55, Supertrend 10/3)는 per-bar 유지(warm-up 10×/3–5×) ·
피벗 k = 1m/3m 2, 5m/15m 3, 1h/4h 4, 1d 5 · VPVR = 1D 세션 + 3D/7D/30D · Hurst ≥512(1024 권장) · RV 기준선 1/7/30d · z/percentile ≥100(250 권장) ·
보관 = 1m 1–3d, 3m 3–7d, 5m 1–2w, 15m 1mo, 1h 3mo, 4h 1y, 1d 3y+ · 동기화 = closed 봉만, open_time upsert, 최근 1–2봉 revision 재조회, gap 은 기록(합성 채움 금지).

### 설계 (단일 SSOT)
1. **`observe/horizons.py`** — 모든 H 클래스 창을 **초 단위**로 선언하는 정책 테이블.
   `HorizonSpec(role, seconds, min_bars, preferred_bars)`; `Horizon(tf, spec) -> bars = seconds // tf_seconds` (반올림 없음, 정수 나눗셈, `min_bars` 미만이면 `insufficient_history`).
   분석별 지평(TF × S/M/L): `TREND_ANGLE`(1m 2h/12h/2d · 3m 4h/24h/5d · 5m 8h/2d/7d · 15m 16h/3d/3w · 1h 3d/10d/2mo · 4h 6d/3w/60d · 1d 45d/135d/1.5y —
   R3 표 범위의 중앙값, `# unverified initial`), `STRUCTURE`(50/100/200 bars → 초 환산해 선언), `CVD_DIVERGENCE`(20/50/100 bars 등가 지평), `RV_BASELINE`(1d/7d/30d),
   `Z_BASELINE`(100/250 samples → 표본수 S 클래스는 봉이 아닌 samples 로 선언), `HURST`(512/1024 returns), `VPVR`(1D 세션, 3D/7D/30D 롤링), `PIVOT_K`(TF 별 2/2/3/3/4/4/5).
   P 클래스(RSI/ATR/ADX/EMA/BB/ST 기간)는 정책에서 **per-bar 기간 + warm-up 배수**로 등록만 하고 값은 유지한다(전략 결정은 별건).
2. **빗각 재정의** — `observe/regression.py`(순수): `trend_angle(closed_bars, horizon) -> TrendAngle(beta_log_per_bar, beta_log_per_hour, slope_atr_per_bar, t_stat_hac, r2, n, window_seconds, basis="log_close", degrees_ui=atan(k·slope_atr) with fixed k)`; x 축 = **실제 timestamp**(gap 시 봉수≠시간); N<30 → t-stat None; S/M/L 3지평 동시 산출. 기존 `normalized_slope` 는 수치 parity 용으로 보존하되 소비자(`build_trend_facts`·market_view slopes·desk drawings)는 새 함수로 이동.
3. **캔들 이력 저장소** — `infra/candle_history.py`: sqlite `candle_history_v1(symbol, tf, open_time_ms PK, close_time_ms, o,h,l,c,v, quote_v, trades, taker_buy_v, taker_buy_qv, closed=1, received_at, available_at, revision, source_receipt_id)` + `candle_gaps_v1`.
   증분 동기화: 부팅 시 보관 목표(R3 표)만큼 `klines_range` 페이지 백필(1000/페이지, 페이지 상한 정책에서 파생), 틱마다 마지막 close 이후 신규 closed 봉 + 최근 2봉 revision 재조회, gap = `Δopen_time ≠ tf` 기록.
   PIT: `available_at ≤ decision` 만 조회. 엔진 `capture.build_symbol_frame` 은 이력 저장소에서 창을 읽고(REST 는 증분만), Desk 차트도 같은 저장소를 읽어 **엔진과 동일 cutoff/revision**(A1-13 해소).
4. **파생 fetch/보관** — `app/scan.py::_derive_fetch_limits` 는 정책 `required_bars(tf) = max(H 지평 L bars, P warm-up, 무기 요구, LevelBook suffix) + margin` 으로 파생; `levels/book.py` structural suffix 도 정책에서 파생.
5. **정체성 분리(A1-9)** — `frame_id` 는 "결정에 실제 사용된 창(지평별 마지막 N봉) revision" 과 "새 종결봉 사건 id" 를 분리 해시; `market_view.py:149` 전체 봉 해시 → 사용 창 revision 해시; `scenario/materializer.py:138` 은 종결봉 사건 id 로 새 episode 판정(U6 와 정합).
6. **replay** — `replay/dataset.py` 요구 세트 버전 bump(정책 버전 결합), 과거 번들과 run_id 섞이지 않게.
7. **Desk** — 차트 `drawings` = S/M/L 3개 회귀 빗각(라벨 `4h 빗각 · 3주/126봉 · +0.42 ATR/봉 · t 3.1`), 확정 피벗 추세선은 TF 별 k, 캔들 창 = 이력 저장소.

### 완료 기준
- 인벤토리 H 행 전부가 `horizons.py` 참조로 교체(잔여 봉수 리터럴 0 — grep 게이트 테스트) · P/S/F/K 행은 분류 근거와 함께 등록.
- 이력 저장소: 백필·증분·revision·gap·PIT 테스트, 5심볼 × 7TF 보관 목표 도달 실측(행수·디스크·부팅 시간).
- 빗각: 합성 데이터 t-stat/R² 검증, 1m 14봉 vs 240봉 대조 테스트, gap 있는 시계열에서 timestamp 회귀 정확성.
- 엔진 회귀 green + replay 요구 세트 버전 테스트 + 실화면(차트 라벨 지평 표기).
