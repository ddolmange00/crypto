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

### Task 2.5 - R6 lookahead 봉인 (S0 — builder/health field gate) [3-part 검토 2026-07-17]

**Modify:** `observe/builder.py` · `observe/health.py` · `observe/models.py`

RED tests (`tests/auto_trade/observe/`):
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
  entry/management/risk/journal revision parity. 타깃=`tests/auto_trade/observe/test_macro_calendar.py`,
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

검증: `PYTHONPATH=00_auto_trade/src pytest -q tests/auto_trade/observe` + `rg -n '[A-Z0-9_]+_ENABLED' 00_auto_trade/src/auto_trade/observe`(env 토글 신설 0).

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
> `00_auto_trade/src/auto_trade/observe/`와 §O6 계약뿐이다.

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
