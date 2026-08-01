---
type: codex-design-discussion
status: active-discussion
updated: 2026-07-30
component: 01_observe
parent_contract: ../CODEX_SYSTEM_DESIGN.md
official_authorities:
  - Goal.md
  - plan.md
  - research.md
---

# Codex System Design — 01_observe

> 이 문서는 대표님과 Codex가 토론하며 구체화하는 비교 설계안이다. 현재 구현·계획의 공식 권위는 같은
> 디렉터리의 `Goal.md`·`plan.md`·`research.md`이며, 이 문서의 결정은 현행 코드와 검증 증거를 대조한 뒤에만
> 공식 계약으로 흡수한다.

## 0. 상위 계약

전역 철학, 00_app의 Runtime Kernel, 공통 7칸 Layer Obligation Contract와 단일 위험 증가 경로는
[`../CODEX_SYSTEM_DESIGN.md`](../CODEX_SYSTEM_DESIGN.md)를 따른다.

`01_observe`의 상위 책임은 다음과 같다.

```text
allowlisted public source
  → 수신·정규화·시간 정렬·품질 판정
  → PIT-safe ObservationFrame / SymbolSnapshot / DataHealth
  → 02_levels·03_strategy·04_scenario·05_entry·08_manage의 관측 권위
```

`01_observe`는 시장에서 관측된 사실을 생산하지만 방향·전략·레벨·시나리오·위험·주문 판단을 소유하지 않는다.

## 1. 토론 진행 상태

| ID | 안건 | 상태 |
|---|---|---|
| D01-01 | 01의 정의·현행 자산·Observation Authority | DECIDED |
| D01-02 | Field Registry·관측 데이터 분류·consumer readiness | DECIDED |
| D01-03 | 입력 source·시간·freshness·coverage 권위 | DECIDED |
| D01-04 | ObservationFrame·SymbolSnapshot typed contract | DECIDED |
| D01-05 | 멀티소스 coherence·watermark·gap 복구 | DECIDED — 대표님 승인 2026-07-30 |
| D01-06 | 저장·retention·projection·replay 경계 | DECIDED — 대표님 승인 2026-07-30 |
| D01-07 | worker failure fact·capability dependency | DECIDED — 대표님 승인 2026-07-30 |
| D01-08 | 완료 시 end-to-end 작동 방식 | DECIDED — 대표님 승인 2026-07-30 |
| D01-09 | acceptance proof·fault injection·결정표 | DECIDED — 대표님 승인 2026-07-30 |

## 2. 현행

### 2.1 현재 production 흐름

```text
Binance public REST + ExchangeClock
Force-order public WS
Macro numeric sources + credential-free EventWindow
  ↓
build_symbol_frame
  ↓
immutable SymbolSnapshot
  ↓
CoherentSnapshotRegistry + subordinate observation stores
  ├─ 02 LevelBook
  ├─ 03 StrategyOpinion
  ├─ 05 Scenario Watch / Entry
  ├─ Portfolio / Risk
  └─ 08 Manage
```

현재 scan은 심볼별 `SymbolSnapshot`을 만든 뒤 전략 판단보다 먼저 공용 registry에 발행한다
(`app/scan.py:738-769`). 이후 02 LevelBook과 03 detector/materializer가 같은 snapshot을 소비한다
(`app/scan.py:777-855`). 따라서 무기 하나의 판단 실패가 이미 확보한 mark와 관측 사실을 지우지 않는
per-symbol·per-weapon 격리가 존재한다.

### 2.2 보존할 핵심 자산

| 자산 | 현행 확인 | 처분 |
|---|---|---|
| `FieldMeta`·`Observed`·`FieldQuality` | source·event/receive time·monotonic receive clock·sequence·quality·errors를 운반 (`observe/quality.py:29-73`) | KEEP + available time 확장 |
| immutable `SymbolSnapshot` | frame/capture/watermark/fields/candles/health/conditions/derived facts (`observe/models.py:436-523`) | KEEP + full digest/revision 확장 |
| deterministic builder | required-field watermark, future field guard, closed-bar truncation (`observe/builder.py:22-188`) | KEEP + schema/cadence/coverage gate |
| public source adapters | public-only REST/WS parser, malformed/non-finite/future time 방어 | KEEP, typed port 뒤로 격리 |
| `LocalOrderBook` | snapshot/diff/`pu` gap state machine (`observe/orderbook.py:84-148`) | KEEP, production 미배선 별도 봉합 |
| `CoherentSnapshotRegistry` | latest-per-symbol, captured-time 역행 거부, future/stale read 거부 (`app/snapshot_registry.py:41-113`) | KEEP, live latest view로 한정 |
| scan isolation | bounded per-symbol concurrency/deadline admission, per-weapon isolation, denominator evidence | KEEP + generation fence/progress proof |
| MarketContext/EventWindow | numeric/event 독립 slot과 PIT/staleness read guard (`observe/latest_context.py:23-163`) | KEEP + durable revision/end-to-end pin |
| observation/flow stores | execution DB와 격리된 WAL projection, PIT-bounded read | KEEP as projection, replay 원본으로 오인 금지 |

`tests/auto_trade/observe` 전체가 2026-07-29 현재 통과했다. 별도 data-integrity와 runtime 집중 검사에서도
관련 테스트 101개·120개가 각각 통과했다. 이는 위 자산의 회귀 증거이며 아래 미배선·계약 누락이 없다는
증거는 아니다.

## 3. 현행 문제점

### 3.1 확인된 구조 결함

| 우선순위 | 결함 | 확인된 영향 |
|---|---|---|
| P0 | production `field_registry`와 `allowed_fields` 강제 부재 | 오탈자·미계약 field·단위 drift가 중앙 schema 권위 없이 snapshot에 진입 가능 |
| P0 | snapshot integrity와 consumer readiness 혼합 | builder는 mark 중심, 전략은 별도 freshness를 평가하지만 watch/manage/risk의 decision-time 재평가 계약은 동일하지 않음 |
| P1 | candle cadence gap이 snapshot health에 반영되지 않음 | 불연속 candle이 `HEALTHY`로 남아 O5 regime·ATR·Hurst와 derived fact를 오염할 수 있음 |
| P1 | `frame_id`가 판단가시 입력 전체를 hash하지 않음 | taker/per-bar flow가 다른 snapshot이 같은 frame identity를 가질 수 있음 |
| P1 | `ObservationFrame` 실체 부재 | fast symbol, slow numeric macro, event, WS가 같은 decision-input manifest로 종단 pin되지 않음 |
| P1 | summary projection에 per-field receive/available time과 전체 payload 부재 | 현 DB만으로 같은 snapshot이나 판단 입력을 semantic replay할 수 없음 |
| P1 | same watermark `INSERT OR IGNORE`가 payload conflict를 검사하지 않음 | 같은 identity의 divergent capture를 멱등 replay로 오인해 조용히 버릴 수 있음 |
| P1 | `LocalOrderBook` production 미배선 | depth sequence-gap 처리는 테스트된 자산이나 실제 `SymbolSnapshot` source authority가 아님 |
| P1 | worker alive/tick return/useful progress 미분리 | 반복 실패·all-UNUSABLE·stale health가 supervisor와 운영 표면에서 정상처럼 보일 수 있음 |
| P1 | timeout 뒤 executor 작업 지속 가능 | 취소된 scan generation이 늦게 snapshot·scenario·evidence를 publish할 수 있음 |
| P1 | Macro의 실제 효과와 문서 불일치 | record-only라는 설명과 달리 Entry/ADD sizing·Manage hold/add에 영향을 주며 축 상실이 health에 드러나지 않음 |
| P2 | domain/app가 concrete Binance/SQLite 타입과 상수를 직접 앎 | replay/in-memory adapter 교체와 public schema ownership이 불명확 |

### 3.2 문서 상태 정정

- O3는 `LocalOrderBook` 알고리즘·테스트 완료이지 production source 배선 완료가 아니다.
- O4는 builder determinism과 summary persistence가 구현됐지만 full canonical input replay와 semantic replay는
  완료되지 않았다.
- O6 credential-free EventWindow publisher는 이미 bootstrap과 scan에 배선됐다. 남은 핵심은 producer 신설이
  아니라 numeric/event/symbol revision의 `ObservationFrame` 통합과 risk/manage/journal 종단 증명이다.
- Macro는 `record-only`가 아니라 **judgment-bearing, fail-soft observation axis**다. 축 부재가 기존 주문 경로를
  막지는 않지만 hazard sizing과 관리 prior가 비활성화됐음을 명시해야 한다.

## 4. 개선 방향

### 4.1 D01-01 정의

> **01_observe는 Point-in-Time Market Fact Authority다.** 공개 source의 payload를 수집·정규화하고, 각 사실이
> 언제 발생했고 언제 수신됐으며 언제 소비자에게 합법적으로 사용 가능해졌는지 증명한다. 01은 사실을
> 생산하지만 그 사실이 LONG/SHORT인지, 진입·감축·청산해야 하는지는 결정하지 않는다.

```text
Data Sources
  → SourcePublication
  → SymbolSnapshot / MarketContext publication
  → immutable ObservationFrame manifest
  → 00 pins consumer-specific AnalysisSnapshot
  → 02~08 domain consumers
```

### 4.2 Strict global snapshot을 만들지 않는다

병렬 심볼과 source는 서로 다른 cadence·latency·event clock을 가진다. 모든 source를 하나의 최소 timestamp로
강제하면 느린 macro/GEX 한 축이 가격·order-flow까지 과거로 끌고 간다. `ObservationFrame`은 모든 값이 같은
순간에 측정됐다고 주장하는 객체가 아니라 **한 cycle에서 합법적으로 사용 가능한 immutable revision
manifest**다.

```text
ObservationFrame
├─ cycle_id
├─ capture_started_at
├─ sealed_at
├─ knowledge_cutoff
├─ market_context_ref
├─ event_window_ref
├─ symbol_snapshot_refs
├─ source_health
├─ completeness
├─ observe_progress
└─ full_manifest_digest
```

각 `SymbolSnapshot`은 자기 시계를 유지한다.

```text
SymbolSnapshot
├─ snapshot_id
├─ symbol
├─ captured_at
├─ available_at
├─ coherent_watermark
├─ schema_revision
├─ source_revision_vector
├─ fields / closed candles / derived facts
├─ snapshot_integrity
└─ full_content_digest
```

cross-symbol 또는 macro 결합 판단이 필요하면 00이 Frame에서 실제 사용할 revision subset을 선택해 D00-04의
typed `AnalysisSnapshot`으로 pin한다. 01은 전략 roster나 consumer policy를 알지 않는다.

### 4.3 SourcePublication과 PIT 시계

```text
SourcePublication
├─ source_id
├─ source_revision
├─ event_at
├─ received_at
├─ available_at
├─ payload_digest
├─ quality
└─ coverage
```

`event_at`은 시장에서 발생한 시각, `received_at`은 transport 수신 시각, `available_at`은 parse·정규화·검증을
마쳐 합법적으로 사용할 수 있게 된 시각이다. Replay와 AnalysisSnapshot의 PIT 불변식은 다음이다.

```text
evidence.available_at <= analysis.knowledge_cutoff
```

시장 event time이 cutoff보다 과거라는 사실만으로 사용을 허용하지 않는다.

### 4.4 Revision과 digest를 분리한다

```text
local_revision
  한 runtime/aggregate 안의 순서 비교

content_digest
  같은 내용인지 증명하는 restart-stable identity

source_revision_vector
  어떤 source event·sequence·snapshot으로 구성됐는지 증명
```

revision 숫자만으로 장기 identity를 만들지 않는다. 현재 event publication의 in-process revision은 재시작 때
0부터 시작하므로 durable `schedule_digest`와 source vector를 함께 사용한다.

### 4.5 Canonical 전체와 사용 subset을 모두 보존한다

```text
Canonical Observation Store
  당시 확보한 전체 정규화 사실과 source provenance

AnalysisSnapshot                 # 00 소유
  consumer_id/version
  requirement_digest
  frame reference
  실제 사용한 evidence references
  knowledge cutoff
  analysis digest
```

AnalysisSnapshot은 사용된 값을 별도 복사하는 새 truth가 아니라 content-addressed reference manifest다. 사용
subset만 저장하면 counterfactual·신규 전략 과거 replay·누락과 미사용 구분이 불가능하므로 canonical 전체
observation을 함께 보존한다.

### 4.6 Frame lifecycle

```text
ASSEMBLING
  → 필수 capture 완료 또는 cycle deadline
  → SEALED(FULL | PARTIAL | UNUSABLE)
  → immutable
```

모든 source 성공을 기다리지 않는다. 실패한 source는 missing/stale/error/coverage로 명시하고 Frame을 seal한다.
늦게 도착한 fact로 기존 Frame을 수정하지 않으며, source event마다 Frame을 폭증시키지도 않는다. 각 source는
자기 immutable publication을 발행하고 scan/use-case cycle이 그때 사용 가능한 refs를 모아 Frame을 seal한다.

### 4.7 두 종류의 건강 상태

```text
SnapshotIntegrity
  schema·type·unit·time·sequence·cadence·coverage·digest 무결성

ConsumerReadiness
  특정 consumer requirement가 decision 시점에 충족되는지 평가
```

`SnapshotIntegrity=VALID`은 시장 사실 자체가 정직하다는 뜻이며 모든 전략에 충분하다는 뜻이 아니다.
`ConsumerReadiness`는 03 StrategyInputSpec, 05 entry requirement, 08 manage requirement처럼 consumer가 선언하고
공통 evaluator가 현재 `available_at`·freshness·coverage를 판정한다.

### 4.8 공통 7칸 계약

1. **Input Authority** — allowlisted public source·exchange-corrected clock·typed source policy
2. **Typed Output** — SourcePublication·SymbolSnapshot·MarketContext publication·ObservationFrame·health fact
3. **Mutation Ownership** — canonical observation append와 재생 가능한 latest/summary projection
4. **Forbidden Authority** — 방향·전략·레벨·시나리오·entry·risk·capability·effect 판단과 주문/서명
5. **Failure Contract** — source/symbol/field/consumer scope의 typed fact; worker가 kill/capability 직접 변경 금지
6. **PIT/Replay** — available-time cutoff·content digest·source vector·canonical replay source
7. **Acceptance Proof** — gap/lookahead/restart/conflict/cancellation/coverage fault injection과 replay parity

## 5. 완료 시 작동 방식

```text
① 각 public source가 payload를 받는다.
② source adapter가 event/receive time·sequence·coverage를 붙인 SourcePublication을 만든다.
③ field registry가 name/type/unit/source/freshness class를 검증한다.
④ symbol builder가 cadence·gap·future·coverage를 검사해 immutable SymbolSnapshot을 만든다.
⑤ macro/event/WS publication은 각자 독립 revision+digest로 최신 publication을 발행한다.
⑥ scan cycle은 deadline 안에 확보된 refs를 모아 ObservationFrame을 seal한다.
⑦ 00은 consumer requirement를 적용해 실제 사용 evidence refs를 AnalysisSnapshot으로 pin한다.
⑧ 02~08은 source adapter가 아니라 pinned typed facts만 읽는다.
⑨ canonical store는 전체 normalized evidence를, projection은 dashboard/rolling query용 요약을 보존한다.
⑩ replay는 available_at cutoff로 같은 publication과 Frame을 복원하고 digest parity를 검증한다.
```

부분 source 실패는 다른 source의 값을 0이나 neutral로 바꾸지 않는다. 취소된 scan generation은 seal/publish 전에
generation fence를 검사하며, useful progress proof 없이 runtime health가 회복되지 않는다.

## 6. 결정표

| ID | 결정 | 상태 |
|---|---|---|
| D01-01A | 01은 `Point-in-Time Market Fact Authority` | DECIDED |
| D01-01B | top-level output은 strict global snapshot이 아닌 immutable `ObservationFrame` revision manifest | DECIDED |
| D01-01C | 각 SymbolSnapshot은 독립 captured/available/watermark와 full digest를 소유 | DECIDED |
| D01-01D | consumer별 `AnalysisSnapshot` 생성과 pin은 00 application use case 소유 | DECIDED |
| D01-01E | `SnapshotIntegrity`와 `ConsumerReadiness` 분리 | DECIDED |
| D01-01F | local revision + restart-stable content digest + source revision vector 병용 | DECIDED |
| D01-01G | canonical 전체 observation과 사용 subset reference manifest를 모두 보존 | DECIDED |
| D01-01H | Frame은 scan/use-case cycle에서 seal되며 seal 이후 immutable | DECIDED |
| D01-01I | worker alive·tick execution·useful observation progress를 별도 증명 | DECIDED |
| D01-01J | summary projection은 canonical replay source가 아님 | DECIDED |

## 7. D01-02 — Field Registry와 관측 데이터 분류

### 7.1 결정 목적

현재 `SymbolSnapshot.fields`는 `Mapping[str, Observed[object]]`이고, 전략의
`StrategyFieldRequirement.name`도 문자열이다. 일부 weapon manifest는 concrete Binance source의 상수를
import하고 일부는 raw string을 직접 사용한다. 따라서 field identity·타입·단위·source ownership·persistence
codec을 한곳에서 검증할 production schema authority가 없다.

`D01-02`의 목적은 모든 관측값을 하나의 거대 dataclass로 고정하는 것도, 임의 문자열 dict를 허용하는 것도
아니다. **안정된 핵심 타입과 확장 가능한 manifest registry를 결합해 새로운 source·fact·consumer가 추가되어도
무관한 계층으로 변경이 번지지 않게 만드는 것**이다.

### 7.2 Fact identity와 catalog

모든 canonical fact는 display name이나 거래소 payload key가 아니라 versioned `FactKey`로 식별한다.

```text
FactKey
├─ namespace
├─ name
└─ major_version

예:
market.mark_price.v1
derivatives.funding_rate.v1
positioning.crowd_top_divergence.v1
microstructure.order_book.v1
```

의미·단위·shape·시간 기준·null semantics가 호환되지 않게 바뀌면 같은 key를 재사용하지 않고 major version을
올린다. source의 `markPrice`·`fundingRate` 같은 외부 이름은 adapter 내부 mapping일 뿐 public field identity가
아니다.

```text
FactSpec
├─ key
├─ scope                         # symbol / market / event / portfolio-external
├─ shape                         # scalar / series / snapshot / event-set
├─ value_type
├─ unit
├─ timing_basis                  # event/interval-close/publication 등
├─ coverage_kind
├─ allowed_source_kinds
├─ source_integrity_policy
├─ retention_class
├─ codec_version
└─ derivation                    # derived fact일 때만
```

단순 scalar는 공통 typed `Observed[T]` envelope를 사용한다. candle series·order book·liquidation stream·event
window처럼 구조·sequence·coverage 규칙이 다른 compound fact는 전용 immutable dataclass를 사용한다. 모든 값을
`object` 하나로 뭉개거나 scalar마다 별도 dataclass를 양산하지 않는다.

### 7.3 Registry를 네 책임으로 분리한다

```text
FactCatalog
  무엇이 존재하며 타입·단위·시간·codec 계약이 무엇인가

ProducerManifest
  어느 producer가 어떤 external payload를 어떤 FactKey로 정규화하는가

ConsumerRequirementManifest
  어느 consumer가 어떤 fact를 어떤 freshness·coverage 조건으로 요구하는가

RuntimeAvailability
  현재 어떤 source revision과 fact publication이 실제 사용 가능한가
```

이 넷을 한 mutable registry 객체에 합치지 않는다. `FactCatalog`와 정적 manifest는 build/boot 입력이고,
`RuntimeAvailability`는 runtime fact다. producer는 consumer를 모르고 consumer는 Binance·SQLite 같은 concrete
adapter를 모른다.

### 7.4 Fact family

초기 catalog는 최소한 다음 family를 표현할 수 있어야 한다.

| Family | 대표 사실 | 구조 계약 |
|---|---|---|
| Core Market | mark/index/last price | scalar observation |
| Candle/Bar | OHLCV·taker flow | timeframe별 closed series + cadence/coverage |
| Derivatives | funding·OI·basis | scalar/series + publication timing |
| Positioning/Flow | LSR·crowd divergence·CVD | source population과 coverage 명시 |
| Microstructure | order book·imbalance·spread | sequence-aware structured snapshot |
| Liquidation | force-order flow | stream/window coverage와 source kind 명시 |
| Macro/Event | numeric context·event window | 독립 publication revision |
| Derived Market State | regime·volatility·flow state | recipe와 입력 provenance 필수 |

worker health·backlog·heartbeat·progress는 시장 fact bag에 넣지 않는다. 이는 00 runtime reducer가 소비하는 별도
operational fact family다.

### 7.5 Source integrity와 consumer freshness를 분리한다

`FactSpec.source_integrity_policy`는 01이 소유한다.

```text
유효 타입인가
단위가 계약과 일치하는가
event/receive/available time이 정직한가
sequence·cadence·coverage가 구조적으로 유효한가
payload와 digest가 일치하는가
```

특정 전략·entry·manage가 허용할 freshness는 consumer가 소유한다.

```text
ConsumerFactRequirement
├─ fact_key
├─ criticality                   # REQUIRED / OPTIONAL / ENHANCING
├─ max_event_age
├─ max_available_age
├─ minimum_coverage
├─ allowed_source_classes
├─ missing_policy
└─ requirement_version
```

같은 funding fact도 scalp consumer는 짧은 age를, swing consumer는 더 긴 age를 요구할 수 있다. 01이 전역 TTL
하나로 모든 consumer의 준비 상태를 대신 결정하지 않는다. 값이 없을 때 0·neutral을 대입하지 않고 missing을
그대로 유지한다.

### 7.6 Fact의 속성과 사용 목적을 혼합하지 않는다

다음과 같은 단일 `FactCapability`는 채택하지 않는다.

```text
MARK_PRICE
  REQUIRED_FOR_ENTRY
  REQUIRED_FOR_PROTECTION
  REPLAY_SUPPORTED
  PAPER_SUPPORTED
  LIVE_SUPPORTED
```

`REQUIRED_FOR_ENTRY`·`REQUIRED_FOR_PROTECTION`은 consumer 계약이고, replay 가능 여부는 dataset·source·기간·codec
상태이며, 실행 mode 지원은 runtime 구성의 속성이다. 이를 FactCatalog에 넣으면 schema·운영 권한·consumer
정책이 다시 결합된다.

대신 세 계약을 분리한다.

```text
FactSpec
  사실 자체의 타입·단위·시간·coverage·codec

ConsumerFactRequirement
  consumer별 REQUIRED/OPTIONAL/ENHANCING과 freshness·결측 정책

EvidenceSupportProfile
  특정 run·dataset·source·기간에서
  CAPTURE_AVAILABLE / REPLAY_FULL / REPLAY_PARTIAL / UNAVAILABLE
```

현재 V3는 paper-shadow 전용이므로 관측 지원 표면은 `CAPTURE/PAPER_SHADOW/REPLAY`만 표현한다.
`LIVE_SUPPORTED` 표시는 만들지 않으며 mainnet 주문 capability 0이라는 상위 불변식을 완화하지 않는다.

### 7.7 ConsumerDataReadiness 계산

00 application use case는 정적 FactCatalog를 직접 운영 권한으로 사용하지 않는다. 다음 세 입력을 결합해 특정
consumer·cycle의 typed readiness를 계산한다.

```text
ConsumerRequirementManifest
        ×
RuntimeAvailability
        ×
EvidenceSupportProfile
        ↓
ConsumerDataReadiness
        ↓
AnalysisSnapshot pin 또는 typed denial/omission/directive
```

예:

```text
RF3 Entry / funding_rate
  REQUIRED, max_available_age=consumer policy, complete coverage 필요

Breakout Entry / funding_rate
  미요구

Manage macro prior / macro_risk
  ENHANCING, missing이면 조정 생략 사실을 기록

Protection / mark_price
  REQUIRED, missing이면 보호 경로의 recovery directive 생성 근거
```

`ConsumerDataReadiness`는 시장 방향 판단이 아니다. 어떤 입력 계약이 충족됐는지와 실패 원인을 설명하는
application precondition proof다.

### 7.8 Boot closure validation

00 boot는 catalog·producer·consumer·codec graph를 결합해 다음을 fail-closed 검증한다.

```text
1. 모든 producer output key가 FactCatalog에 등록됨
2. 모든 active consumer requirement key가 FactCatalog에 등록됨
3. key의 type·unit·shape·major version이 producer/consumer/codec과 일치
4. canonical mutation owner가 fact/source scope별로 하나
5. active required consumer에 구조적 producer가 존재
6. derived fact의 모든 입력이 존재하고 derivation graph가 acyclic
7. canonical persistence codec과 replay decode policy가 존재
8. alias 충돌과 동일 이름·상이 의미가 없음
9. production field identity가 concrete adapter에 정의되지 않음
```

구조적으로 producer가 없거나 consumer가 unknown key를 요구하면 boot fail이다. producer는 구성됐지만 runtime에
일시적으로 실패했다면 boot schema failure로 위장하지 않고 해당 source/fact scope를 `UNAVAILABLE`로 발행해
관련 consumer readiness만 실패시킨다. 선택 source가 구성되지 않은 경우도 `NOT_CONFIGURED`로 명시한다.

### 7.9 Unknown field와 schema drift

```text
production ingestion unknown field
  → canonical snapshot에서 제외
  → quarantine evidence 보존
  → SchemaViolationFact 발행

active consumer unknown requirement
  → boot fail

replay unknown schema/codec
  → REPLAY_SCHEMA_UNAVAILABLE typed failure
  → silent skip 금지
```

거래소 응답에 사용하지 않는 새 필드가 추가된 것과 계약된 필드가 사라지거나 의미가 바뀐 것은 구분한다.
adapter는 allowlisted mapping만 canonical fact로 승격하며 raw payload provenance는 retention 정책에 따라 별도
보존할 수 있다.

### 7.10 Public access와 dependency direction

consumer는 문자열이나 concrete source constant가 아니라 public catalog key와 typed accessor를 사용한다.

```python
snapshot.require(Facts.MARK_PRICE)
snapshot.optional(Facts.FUNDING_RATE)
snapshot.structured(Facts.ORDER_BOOK, OrderBookFact)
```

내부 storage가 mapping인 것은 허용하지만 public consumer가 `snapshot.fields.get("mark")`로 접근하지 않는다.
현재 concrete Binance constant import와 raw string requirement는 이 계약으로 단계적으로 이전한다.

```text
source adapter
  → observe catalog/models/ports

strategy/levels/entry/manage/risk
  → observe public catalog + typed snapshot API

observe catalog/domain
  ↛ concrete Binance/SQLite/app
```

### 7.11 Derived fact contract

derived fact는 결과값만 저장하지 않는다.

```text
DerivationSpec
├─ output_fact_key
├─ recipe_id / version
├─ parameter_digest
├─ input_fact_keys
├─ input_evidence_refs
├─ code/build identity
└─ available_at rule
```

derived fact의 `available_at`은 모든 입력의 합법적 사용 시각과 계산 완료 시각보다 빠를 수 없다. recipe나
semantics가 바뀌면 새 version/digest를 발급하며 과거 결과를 현재 계산처럼 덮어쓰지 않는다.

### 7.12 Fact lifecycle과 변경 비용

```text
PROPOSED
  → REGISTERED
  → PRODUCED
  → CONSUMED 또는 RESEARCH_ONLY
  → RETIRED
```

이는 별도 runtime state machine을 강제하는 것이 아니라 manifest/status 검증 규칙이다. 신규 fact는 최소한
다음 closure를 가져야 한다.

```text
FactSpec
ProducerManifest
normalization fixture
source-integrity test
canonical persistence codec
replay fixture
retention class
consumer requirement 또는 RESEARCH_ONLY 목적
```

새 source나 fact가 manifest 한 줄만으로 완성된다고 주장하지 않는다. adapter·normalization·codec·test 등
그 데이터에 직접 관련된 변경은 필요하다. 목표는 **무관한 기존 전략·시나리오·manage·risk를 수정하지 않는
bounded change surface**다.

### 7.13 금지사항

```text
- 모든 fact를 optional field로 넣은 거대 dataclass
- public raw dict[str, object]와 문자열 key 접근
- concrete Binance adapter를 field identity SSOT로 사용
- consumer마다 중복 구현된 freshness evaluator
- 모든 consumer에 강제되는 registry 단일 TTL
- unknown field 또는 replay decode 실패 silent ignore
- missing/stale/error 값을 0·neutral로 대체
- 입력 provenance 없는 derived fact
- 지원 mode를 env 토글로 만든 평행 관측 경로
- FactCatalog에 entry/protection/runtime capability 정책 혼합
```

## 8. D01-02 결정표

| ID | 결정 | 상태 |
|---|---|---|
| D01-02A | core typed fact + extensible manifest registry hybrid | DECIDED |
| D01-02B | field identity는 versioned `FactKey(namespace, name, major_version)` | DECIDED |
| D01-02C | FactCatalog·ProducerManifest·ConsumerRequirementManifest·RuntimeAvailability 분리 | DECIDED |
| D01-02D | scalar는 generic typed envelope, compound fact는 전용 immutable type | DECIDED |
| D01-02E | 모든 fact는 event/received/available time 의미를 보존 | DECIDED |
| D01-02F | source integrity는 01, consumer freshness·criticality는 consumer 계약 | DECIDED |
| D01-02G | series·stream·snapshot은 명시적 coverage contract 필수 | DECIDED |
| D01-02H | derived fact는 recipe/version/input refs/parameter digest 필수 | DECIDED |
| D01-02I | ingestion unknown은 quarantine, active consumer unknown은 boot fail | DECIDED |
| D01-02J | consumer는 public FactKey와 typed accessor만 사용 | DECIDED |
| D01-02K | 의미가 호환되지 않는 변경은 새 major version | DECIDED |
| D01-02L | boot에서 producer↔catalog↔consumer↔codec closure 검증 | DECIDED |
| D01-02M | Fact의 intrinsic schema와 consumer별 REQUIRED/OPTIONAL/ENHANCING 분리 | DECIDED |
| D01-02N | replay 지원은 dataset·source·기간별 `EvidenceSupportProfile`로 판정 | DECIDED |
| D01-02O | 00이 requirement×availability×support를 결합해 `ConsumerDataReadiness` 산출 | DECIDED |

## 9. D01-03 — 입력 source·시간·freshness·coverage 권위

### 9.1 결정 목적

관측 사실의 `timestamp` 하나만으로는 다음을 구분할 수 없다.

```text
사실이 source에서 발생한 시각
payload가 runtime에 도착한 시각
parse·정규화·검증이 끝난 시각
consumer가 판단한 시각
그 구간을 실제로 얼마나 관측했는지
```

따라서 01은 단일 timestamp나 `fresh=True`를 발행하지 않는다. **시간 provenance, source integrity,
consumer freshness, coverage, sequence continuity를 서로 다른 증거로 보존**한다.

### 9.2 공통 시간 증거

```text
ObservationTimeEvidence
├─ event_at
├─ received_at
├─ received_monotonic
├─ available_at
├─ event_clock_domain
└─ clock_calibration_ref
```

| 필드 | 권위 있는 의미 |
|---|---|
| `event_at` | 시장·원천에서 사실이 발생하거나 관측된 시각 |
| `received_at` | local transport 경계에 payload가 실제 도착한 UTC wall time |
| `received_monotonic` | 동일 process 안의 residence age·deadline 계산용 |
| `available_at` | parse·정규화·무결성 검사를 마쳐 consumer가 처음 합법적으로 읽을 수 있던 시각 |
| `event_clock_domain` | exchange·publisher·calendar·receive-only 등 event time의 기준 |
| `clock_calibration_ref` | 서로 다른 clock domain을 비교할 때 사용한 offset·uncertainty 증거 |

불변식:

```text
event_at을 received_at으로 대체하지 않는다.
received_at을 cycle 시각으로 다시 찍지 않는다.
available_at을 event_at으로 소급하지 않는다.
received_monotonic을 restart-stable identity로 사용하지 않는다.
evidence.available_at <= analysis.knowledge_cutoff
```

source가 event timestamp를 제공하지 않는다면 임의로 receive time을 넣어 `VALID`로 만들지 않는다. 정말 event
clock이 없는 데이터는 FactSpec에 `timing_basis=RECEIVE_ONLY`를 선언한 별도 의미의 fact로만 허용한다.

### 9.3 Raw clock과 exchange-aligned clock

현행 `ExchangeClock`의 offset 측정과 future-skew 비교 방향은 보존한다. 그러나 실제 local receive wall time을
보정 시각으로 덮어쓰지 않는다.

```text
raw_received_at
  실제 local UTC 수신 시각 — 감사·운영 증거

received_monotonic
  runtime age·deadline 증거

aligned_received_at
  exchange event time과 비교하기 위한 계산값

ClockCalibrationProof
├─ calibration_revision
├─ offset_seconds
├─ measured_at
├─ sample_rtt
├─ uncertainty
└─ source_digest
```

보정은 원본 clock evidence와 calibration proof를 결합한 계산이며 원본 timestamp를 바꾸는 작업이 아니다.
stale·불확실·범위 밖 calibration은 typed clock constraint를 발생시키고, 허용치를 키워 문제를 숨기지 않는다.

### 9.4 Freshness의 세 축

```text
event_age        = decision_time - event_at
availability_age = decision_time - available_at
residence_age    = monotonic_now - received_monotonic
```

- `event_age`는 시장 사실 자체의 나이다.
- `availability_age`는 시스템이 합법적으로 사용할 수 있게 된 뒤 흐른 시간이다.
- `residence_age`는 현재 process/cache 안에 머문 시간이다.

Production은 wall-time provenance와 monotonic liveness를 함께 검사한다. Replay는 기록된 `event_at`과
`available_at`으로 의미론적 freshness를 복원한다. 두 clock 판정이 허용 범위를 넘어 충돌하면 한쪽을 임의로
선택하지 않고 `CLOCK_CALIBRATION_STALE`, `CLOCK_DOMAIN_MISMATCH`, `WALL_MONOTONIC_DIVERGENCE`,
`FUTURE_EVENT` 같은 typed fact를 발행한다.

### 9.5 `available_at`은 필수조건이지 단독 허가가 아니다

```text
PIT eligibility
  available_at <= knowledge_cutoff

ConsumerDataReadiness
  PIT eligibility
  + schema/type/unit integrity
  + allowed source
  + consumer freshness
  + required coverage
  + sequence continuity
```

따라서 `available_at`은 “그때 알 수 있었는가”의 최종 PIT 경계지만, 값이 올바르고 해당 consumer에 충분하다는
뜻은 아니다. PIT를 통과한 stale·gapped·censored fact도 consumer requirement에 따라 거부될 수 있다.

### 9.6 Quality와 coverage 분리

```text
quality
  받은 값과 publication 자체가 구조적으로 올바른가

coverage
  요구된 시간·sequence·표본 범위를 실제로 얼마나 관측했는가
```

```text
CoverageEvidence
├─ status                        # COMPLETE/PARTIAL/GAPPED/CENSORED/UNKNOWN/N/A
├─ interval_start
├─ interval_end
├─ expected_count
├─ observed_count
├─ sequence_start
├─ sequence_end
├─ gap_ranges
├─ connection_epoch
├─ censoring_kind
└─ reasons
```

coverage를 공통 0~1 health score로 압축하지 않는다. candle처럼 분모를 아는 window와 source protocol상 분모를
모르는 liquidation snapshot은 같은 숫자로 비교할 수 없다.

### 9.7 Source 종류별 계약

| Source 종류 | 필수 시간·coverage 증거 |
|---|---|
| REST point snapshot | source event time·raw receive·available time·request identity |
| Candle window | open/close interval·requested/returned bars·cadence gaps·receive-bound close |
| Orderbook REST snapshot | `lastUpdateId`·receive time·sync epoch |
| Orderbook diff stream | `U/u/pu`·event/receive/available time·gap ranges·connection epoch |
| Liquidation stream | observed interval·connection coverage·throttled/censored source kind |
| Agg trade stream | aggregate/sequence identity·interval coverage·reconnect gaps |
| Slow macro quote | source event time·market-session 상태·receive/available time |
| Daily economic series | observation date와 publication/vintage availability 분리 |
| Scheduled event | scheduled time·schedule publication·resolution time·schedule digest |
| News | article publication·receipt·parsing/분류 완료 시각·source revision |
| Options chain | chain snapshot time·expiry/strike coverage·underlying reference time |

### 9.8 Candle coverage

```text
CandleCoverage
├─ timeframe
├─ requested_count
├─ returned_count
├─ first_open_at
├─ last_close_at
├─ receive_bound
├─ missing_intervals
├─ duplicate_intervals
└─ forming_bar_excluded
```

```text
close_at <= receive_bound
close_at <= analysis.knowledge_cutoff
duplicate interval 없음
cadence gap이 있는 window는 HEALTHY가 아님
forming bar는 closed candle series에 포함되지 않음
```

실시간 형성 봉이 필요한 microstructure consumer는 closed-series 예외를 만들지 않고 별도 `LiveBarFact`를
요구한다.

### 9.9 Orderbook coverage와 sync authority

```text
BookPublication
├─ sync_epoch
├─ snapshot_update_id
├─ first_applied_update_id
├─ last_applied_update_id
├─ last_event_at
├─ available_at
├─ state
└─ coverage
```

```text
EMPTY → BUFFERING → RESYNCING → SYNCED
                              ↓
                            GAPPED → RESYNCING
```

raw `DepthEvent` payload가 개별적으로 유효해도 sequence가 끊기면 assembled local book은 `GAPPED/UNUSABLE`이다.
그럴듯한 bid/ask가 남아 있어도 신규 판단·shadow fill·capacity 계산에 사용하지 않는다. resync 완료 후에는
이전 book을 수정하는 대신 새 `sync_epoch`의 publication을 만든다.

### 9.10 Liquidation은 censored lower-bound observation

Binance force-order stream은 크기 기준으로 큰 청산만 고르는 source가 아니다. 심볼별 1,000ms 구간에서 최신
liquidation snapshot을 제공하므로 그 구간의 전체 liquidation을 완전 복원할 수 없다.

```text
source_kind = THROTTLED_LATEST_SNAPSHOT
coverage = CENSORED
interpretation = OBSERVED_LOWER_BOUND
```

```text
observed_notional = 0
  공개된 snapshot에서 관측한 liquidation notional이 0

observed_notional = 0
  ↛ 실제 시장 전체 liquidation이 0
```

따라서 liquidation 절대 notional을 단독 전시장 gate로 사용하지 않고 가격·거래량·OI·spread 등 독립 evidence와
결합한다. 연결이 끊기거나 judged interval 전체 coverage를 증명하지 못하면 measured quiet가 아니라 unknown이다.

### 9.11 Macro·경제 데이터의 publication vintage

```text
observation_date != publication_available_at
```

Production에서는 실제 receive/available 이후에만 사용한다. Promotion-grade historical replay는 해당 시점의
vintage/release timestamp 또는 당시 실시간 수집한 canonical publication이 있어야 한다. 최신 수정값을 과거
observation date에 소급하지 않는다. 두 증거가 없으면 해당 fact·기간의 `EvidenceSupportProfile`은
`REPLAY_PARTIAL` 또는 `UNAVAILABLE`이다.

시장 휴장 중 유지되는 마지막 정상 quote는 무조건 stale로 만들지 않고 source별 session policy로
`SESSION_CLOSED`를 표현한다. producer가 최근 실행됐다는 사실과 field event가 오래됐다는 사실을 혼합하지 않는다.

### 9.12 Scheduled event와 해석 지연

scheduled event는 다음 시각을 구분한다.

```text
scheduled_at
schedule_published_at
resolved_at
available_at
```

일정 정정은 같은 publication을 덮어쓰지 않고 새 schedule revision/digest를 발급한다. 뉴스·매크로·향후 LLM
해석 fact는 원문 `published_at`이 아니라 parse·분류·해석이 완료된 `available_at` 이후에만 consumer가 사용할
수 있다.

### 9.13 Late data와 correction

```text
event_at     = 10:00:30
available_at = 10:01:10
```

- 10:01:00에 봉인된 AnalysisSnapshot에는 사용할 수 없다.
- 10:01:10 이후 새 publication/frame에는 사용할 수 있다.
- sealed Frame과 기존 publication을 수정하지 않는다.
- correction은 새 revision·content digest·correction reference를 가진다.
- 같은 identity에 다른 payload가 오면 conflict quarantine한다.
- late event가 과거 interval에 속해도 `available_at` 이전의 Replay에 소급하지 않는다.

mutable stream accumulator가 필요해도 외부에 발행되는 window는 immutable revision이다.

### 9.14 Watermark는 전 source의 최소 시각이 아니다

```text
SymbolSnapshot.coherent_watermark
  심볼 core anchor와 closed-series admission 경계

ObservationFrame.knowledge_cutoff
  cycle에서 합법적으로 사용 가능했던 publication cutoff

AnalysisSnapshot
  consumer가 실제 사용한 source/fact revision subset
```

느린 macro·funding·positioning fact가 가격·order-flow·closed candle을 같은 과거 timestamp로 끌고 가지 않는다.
Frame에 함께 포함됐다는 것은 동일 시점 측정을 뜻하지 않으며, 각 fact는 자기 event/available/coverage를 유지한다.

### 9.15 Multi-source selection과 disagreement

동일 FactKey를 여러 source가 생산해도 한 slot에 덮어쓰거나 registry 내부에서 조용히 평균내지 않는다.

```text
FactKey
├─ SourcePublication(Binance)
├─ SourcePublication(OtherPublicSource)
└─ SourceDisagreementFact
```

```text
SourceSelectionProof
├─ candidates
├─ selected_source
├─ rejected_sources
├─ priority_policy_version
└─ disagreement
```

복수 source 합성은 recipe와 provenance를 가진 derived fact다. consumer requirement 또는 공통 deterministic
selection policy가 선택하며 결과는 AnalysisSnapshot에 pin한다.

### 9.16 Source failure scope

```text
REST endpoint 실패
  → 해당 source/fact UNAVAILABLE

optional candle window 실패
  → window absent, 요구 consumer만 readiness 실패

orderbook gap
  → book consumer 거부 + resync directive 근거

liquidation disconnect
  → coverage UNKNOWN/CENSORED

macro failure
  → macro enhancement omission 기록

mark authority 상실
  → 신규 위험 금지와 보호/reconcile directive의 constraint 근거
```

source/worker는 capability나 kill을 직접 수정하지 않는다.

```text
SourceFailureFact
  → 00 Runtime reducer
  → RuntimeDecision capability/directive
```

### 9.17 수치 결정 원칙

다음은 consumer별 성과·cadence와 관련된 조정 가능 값이다.

```text
scalp funding max age
macro enhancement max age
OI consumer freshness
news relevance window
```

이는 typed ConsumerRequirementManifest에서 관리하고 Stage 2 실측·calibration으로 조정할 수 있다.

반면 다음은 수익 튜닝값이 아니라 protocol·integrity 계약이다.

```text
exchange sequence continuity
closed candle boundary
future-skew와 clock uncertainty 상한
HTTP/WS timeout과 runtime deadline
reconnect coverage epoch
orderbook resync 조건
```

이 값은 Stage 2로 미루지 않고 Stage 1 구현 전에 공식 protocol·실측 latency·runtime budget 근거로 확정한다.
숫자를 추정해서 박거나 모든 숫자를 calibration 대상으로 돌리지 않는다.

## 10. D01-03 결정표

| ID | 결정 | 상태 |
|---|---|---|
| D01-03A | event/receive/monotonic/available time을 분리 | DECIDED |
| D01-03B | 모든 time evidence에 clock domain과 calibration provenance 부착 | DECIDED |
| D01-03C | raw receive time과 exchange-aligned comparison time을 모두 보존 | DECIDED |
| D01-03D | `available_at <= knowledge_cutoff`를 PIT 불변식으로 확정 | DECIDED |
| D01-03E | event/availability/residence age를 별도 판정 | DECIDED |
| D01-03F | source integrity policy와 consumer freshness policy 분리 | DECIDED |
| D01-03G | quality와 coverage를 독립 typed evidence로 관리 | DECIDED |
| D01-03H | candle은 closed-only + cadence/receive-bound coverage | DECIDED |
| D01-03I | orderbook은 sync epoch·sequence continuity가 없으면 사용 금지 | DECIDED |
| D01-03J | liquidation은 censored lower-bound observation으로 취급 | DECIDED |
| D01-03K | macro replay는 publication vintage가 없으면 promotion-grade 금지 | DECIDED |
| D01-03L | late/corrected data는 새 immutable publication으로만 반영 | DECIDED |
| D01-03M | global minimum timestamp가 아닌 per-source watermark + consumer pin | DECIDED |
| D01-03N | 다중 source는 병존하며 selection/disagreement proof를 보존 | DECIDED |
| D01-03O | source failure는 scoped fact이고 capability 변경은 00 reducer 소유 | DECIDED |
| D01-03P | consumer freshness는 실측 조정하되 protocol/integrity 상한은 Stage 1에서 확정 | DECIDED |
| D01-03Q | available_at은 PIT 필수조건이며 integrity·coverage·freshness까지 통과해야 readiness 승인 | DECIDED |
| D01-03R | censored source의 0은 시장 전체의 0이 아닌 observed lower-bound | DECIDED |

## 11. D01-04 — ObservationFrame·SymbolSnapshot typed contract

### 11.1 결정 목적과 authority grain

현행 `SymbolSnapshot`은 immutable이지만 `available_at`·schema revision·source revision vector·full
digest가 없고, `frame_id`가 consumer-visible 파생 fact 전체를 식별하지 않는다. 또한 production은 심볼별
snapshot을 latest registry에 발행하지만 scan cycle 전체의 numeric macro·event·WS·symbol revision을
하나의 immutable manifest로 seal하는 `ObservationFrame` 타입이 없다.

`D01-04`는 객체의 grain을 다음처럼 고정한다.

```text
SourcePublication
  → SymbolSnapshot publication / context-axis publication / failure publication
  → ObservationFrame                         # cycle별 immutable reference manifest
  → 00 FrameResolver
  → AnalysisSnapshot                         # consumer별 evidence-selection authority
  → typed analysis input
  → 02~08 domain consumer
```

- `SymbolSnapshot`은 한 심볼의 canonical immutable observation publication이다.
- `ObservationFrame`은 payload를 복사한 전역 snapshot이 아니라 해당 cycle의 knowledge cutoff 이전에
  합법적으로 확보한 publication reference를 seal한 manifest다.
- consumer가 실제 선택한 evidence subset과 source-selection proof는 01이 아니라 00의
  `AnalysisSnapshot`이 소유한다.
- canonical observation payload는 한 번만 보존하며 Frame·AnalysisSnapshot은 content-addressed ref로
  가리킨다.

### 11.2 SymbolSnapshot identity·revision·digest

```text
SymbolSnapshot
├─ snapshot_id
├─ symbol
├─ schema_version
├─ local_revision
├─ captured_at
├─ available_at
├─ coherent_watermark
├─ source_revision_vector
├─ snapshot_integrity
├─ core
├─ facts
├─ payload_digest
└─ publication_digest
```

identity와 순서를 하나의 `frame_id` 숫자로 뻑개지 않는다.

```text
local_revision
  동일 runtime/publisher 내 신구 순서 비교용; durable identity 아님

payload_digest
  consumer-visible normalized value·unit·quality·coverage·derived content의 동일성

publication_digest
  payload + schema + symbol + event/receive/available time + watermark + source revision +
  clock/coverage/integrity provenance의 restart-stable identity

snapshot_id
  schema major version과 publication_digest에서 파생한 content-addressed ID
```

`payload_digest`는 closed candle의 OHLCV만이 아니라 taker aggregate·trade count·trend·bar-flow·condition
evidence 등 모든 consumer-visible normalized content를 canonical serialization한다. derived fact는
recipe version·parameter digest·input publication refs를 포함한다.

`received_monotonic`·thread/task identity·memory address·random UUID·boot-local sequence·cache hit/miss는
runtime 계산과 운영 증거에 보존하되 restart-stable digest에는 넣지 않는다. 같은 publication의
멱등 replay는 revision을 증가시키지 않으며, 같은 logical capture coordinate에 다른 digest가 오면
overwrite/ignore하지 않고 conflict quarantine한다.

```text
same snapshot_id + same publication_digest       → IDEMPOTENT
older authority coordinate                       → OUT_OF_ORDER
same logical coordinate + different digest       → CONFLICT_QUARANTINED
newer valid publication                          → ACCEPTED
```

현행 심볼별 `frame_id`는 최종 계약에서 `snapshot_id`로 대체하고, 실제 cycle manifest의
`ObservationFrame.frame_id`와 분리한다.

### 11.3 core typed facts와 extensible FactSet

core를 모든 기술 분석을 복원하는 완결 데이터로 오인하지 않는다. mark와 closed candle은 가장
안정적이고 보편적인 심볼 좌표축이므로 고정 core에 두고, orderbook·liquidation·aggTrade·options·macro와
같은 독립 source evidence는 FactSet으로 확장한다.

```text
SymbolCoreFacts
├─ mark_price: PublicationGroup[PricePoint]
└─ closed_candles: Mapping[Timeframe, PublicationGroup[ClosedCandleSeries]]

FactSet
└─ Mapping[FactKey, PublicationGroup]

PublicationGroup[T]
├─ fact_key
├─ publications: tuple[FactPublication[T], ...]
└─ disagreement_evidence
```

core 수집 실패도 snapshot publication 자체를 삭제하지 않는다. 다만 “시장에 값이 없었다”와
“해당 capture plan이 값을 확보하지 못했다”를 분리한다.

```text
FactPublication[T]
├─ ValuePublication[T]
└─ AbsencePublication
   ├─ fact_key / attempted_source
   ├─ failure_kind / attempted_at / available_at
   ├─ retryability
   └─ evidence
```

`None`·0·neutral·not-requested·timeout·permission failure·parse failure를 한 값으로 통합하지 않는다.
동일 FactKey의 복수 source publication은 모두 보존하고 불일치를 증거로 남긴다. consumer의
실제 선택과 `SOLE_CANDIDATE`·priority·allowed-source 이유는 FactSet에 미리 써두지 않고 00이
AnalysisSnapshot에 pin한다.

consumer의 raw string·`Observed[object]`·map 직접 접근은 금지한다. public API는 `FactKey`와 expected
type을 검증하는 typed accessor만 노출한다. 다만 accessor는 FactSet을 읽는 projection이지 별도
truth나 lazy calculation이 아니다.

`trend_facts`·`bar_flow_facts`·symbol `MarketConditionSet`은 raw source fact가 아닌 derived fact publication으로
통합한다. 이들은 조건없이 방향·진입 권한을 갖는 판단이 아니며, input refs·recipe·parameter
digest를 가진 재현 가능한 observation evidence다.

### 11.4 ObservationFrame·CaptureRequest·CapturePlan

```text
ObservationFrame
├─ frame_id / schema_version / local_revision
├─ cycle_ref
├─ capture_request_digest / capture_plan_digest
├─ capture_started_at / knowledge_cutoff / sealed_at
├─ symbol_snapshot_refs
├─ context_publication_refs
├─ failure_publication_refs
├─ completeness
├─ progress_proof_ref
└─ manifest_digest
```

```text
capture_started_at <= knowledge_cutoff <= sealed_at
included publication.available_at <= knowledge_cutoff
```

`sealed_at`은 manifest 조립·검증·digest 계산이 끝난 시각이므로 knowledge cutoff와 다를 수 있다.
seal 후 publication이 늘어나지 않는다.

```text
CaptureRequest                              # 00 owner
├─ cycle_ref / requested_symbols
├─ requested_fact_families / context_axes
├─ knowledge-cutoff policy
└─ deadline

CapturePlan                                 # 01 owner
├─ request_digest
├─ expected_capture_slots
├─ producer_manifest_refs
├─ source-integrity policies
├─ concurrency/deadline admission
└─ plan_digest
```

00은 use case의 관측 범위를 요청하고 01은 이를 실제 producer·source publication slot으로 전개한다.
01은 strategy roster를 알지 않고 00은 Binance/SQLite 구현을 알지 않는다.

```text
CaptureSlot
├─ slot_id / scope / symbol
├─ fact_key or context_axis
├─ producer_manifest_ref / source_class
├─ intrinsic_requirement
└─ outcome: ACQUIRED | ABSENT | FAILED | LATE | CONFLICT | CANCELLED
```

`NOT_REQUESTED`는 실패 outcome이 아니라 plan에 없는 대상이다. completeness는 plan의 expected slot을
기준으로만 계산한다.

```text
FrameCompleteness
├─ status: FULL | PARTIAL | UNUSABLE
├─ expected/acquired slot counts and refs
├─ absent/failed/late/conflict/cancelled slots
└─ reasons
```

- `FULL`: expected intrinsic slot이 모두 terminal이고 필수 publication이 integrity-valid이며 conflict가 없다.
- `PARTIAL`: Frame 자체는 정직하고 PIT-safe이지만 일부 slot이 absent/failed/late/cancelled다.
- `UNUSABLE`: manifest schema/digest/PIT 위반, logical identity conflict, generation fence 상실 또는 요청
  범위 전체에서 유효한 canonical publication을 확보하지 못한 상태다.

Frame completeness는 consumer 거래 준비 상태가 아니다. `PARTIAL`이 자동 거래 금지를 뜻하지 않고
`FULL`이 특정 strategy readiness를 뜻하지 않는다.

Frame의 모든 ref는 publication kind·ID·schema·scope·FactKey·source revision·available time·payload/publication
digest를 가진 typed `PublicationRef`다. numeric macro·scheduled event·news·options·exchange incident·
stablecoin dislocation은 하나의 거대 `MarketContext` blob에 덮어쓰지 않고 독립 context-axis publication
revision으로 병존한다. UI용 `MarketContextView`는 이 refs의 projection이다.

cutoff 후에 완료된 publication은 현재 Frame에 추가하지 않는다. seal 시점에 알았던 deadline/late
outcome만 남기고 publication 자체는 canonical store에 append하여 다음 eligible Frame에서만 참조한다.
사후 correlation은 sealed Frame을 수정하지 않는 별도 operational projection이다.

seal 직전에 generation fence·capture plan digest·PIT cutoff·slot conflict·referenced publication digest·
completeness count·manifest digest를 검증한다. seal 후 field·ref·completeness 수정과 late-result 소급
반영을 금지한다.

### 11.5 AnalysisSnapshot·typed consumer input·effect observation

하위 계층은 latest registry·source adapter·raw Frame을 판단 도중 다시 읽지 않는다. 00의
`FrameResolver`가 Frame·ConsumerRequirementManifest·source-selection policy·decision-time freshness를 결합해
evidence를 선택·검증·pin한다.

```text
AnalysisSnapshot
├─ analysis_id / analysis_schema_version
├─ consumer_id / consumer_version
├─ requirement_manifest_digest
├─ frame_ref / frame_manifest_digest
├─ decision_at / knowledge_cutoff
├─ selected_evidence_refs
├─ source_selection_proofs
├─ derivation_dependency_refs
├─ readiness / constraint_reasons
└─ analysis_digest
```

```text
Frame.knowledge_cutoff <= AnalysisSnapshot.knowledge_cutoff
selected evidence.available_at <= Frame.knowledge_cutoff
selected evidence.available_at <= AnalysisSnapshot.knowledge_cutoff
```

Analysis가 Frame seal 후에 실행돼도 새 publication을 기존 Frame에 섞지 않는다. freshness는
Frame 생성 시점의 판정을 재사용하지 않고 `decision_at`에서 event·availability age를 재평가한다.

```text
ConsumerDataReadiness
├─ status: READY | READY_DEGRADED | NOT_READY | INVALID
├─ requirement_results / selected_sources
├─ missing_or_stale_required / coverage_failures
├─ optional_or_enhancement_omissions
└─ reasons
```

`REQUIRED`는 미충족 시 해당 consumer를 실행하지 않고, `OPTIONAL`·`ENHANCING`은 결측을 증거로
남기되 0/neutral로 대체하지 않는다. readiness는 LONG/SHORT·entry·risk 승인이 아니다.

consumer에는 `LevelsAnalysisInput`·`StrategyAnalysisInput`·`EntryAnalysisInput`·`RiskAnalysisInput`·
`ManageAnalysisInput` 같은 typed runtime view를 전달한다. view는 durable truth가 아니라 AnalysisSnapshot이
pin한 publication의 checked projection이다. pin 후 판단 consumer의 `latest()`·`registry.current()`·
`source.fetch()` 재호출을 금지한다. 새 시장 evidence가 필요하면 새 CaptureRequest→Frame→AnalysisSnapshot을
만든다.

서로 다른 source event time의 병존은 정상이다. 시간 위반은 다른 event time 자체가 아니라 고정된
cutoff·evidence set 밖의 publication을 판단 도중 추가하는 것이다.

선택한 derived fact는 input publication refs의 재귀적 dependency closure를 AnalysisSnapshot에 남긴다.
`AnalysisSnapshot`은 canonical market truth가 아니라 authoritative evidence-selection record다. 동일 판단
재현은 evidence만으로 주장하지 않고 다음 manifest를 함께 pin한다.

```text
DecisionProcedureManifest
├─ consumer_id/version / resolver version
├─ code artifact digest
├─ strategy/weapon manifest digest
├─ policy/parameter/recipe digests
└─ deterministic runtime assumptions

same AnalysisSnapshot + same DecisionProcedureManifest
  → same deterministic decision result
```

`LevelBook`·`StrategyOpinion`·`Scenario`·Entry/Risk/Manage decision·09 journal은 analysis identity와 자신의
procedure/policy identity를 계승해 evidence chain을 끊지 않는다.

판단 시점의 evidence와 effect 직전 current authority를 분리한다.

```text
AnalysisSnapshot
  판단에 사용한 immutable market evidence

ClaimObservation
  effect-store transaction이 직접 읽은 current kill/capability/position/reservation/fence truth

ExecutionObservation
  paper fill·slippage·protection mechanics에 사용한 별도 current market publication refs
```

`ExecutionObservation`은 자기 available time·digest를 가지고 execution event와 기록되며, 원래
AnalysisSnapshot을 수정하거나 새로운 방향·진입 판단을 뒤늦게 승격시키지 않는다. 현행 지원
범위는 capture·semantic replay·paper-shadow decision·paper fill/protection simulation으로 한정하며
mainnet order/signing capability 0을 유지한다.

### 11.6 D01-04 결정표

| ID | 결정 | 상태 |
|---|---|---|
| D01-04A | SymbolSnapshot은 심볼별 canonical publication, ObservationFrame은 cycle별 ref manifest | DECIDED |
| D01-04B1 | local revision은 runtime 순서 전용 | DECIDED |
| D01-04B2 | 모든 consumer-visible content를 payload digest에 포함 | DECIDED |
| D01-04B3 | provenance까지 포함한 publication digest 분리 | DECIDED |
| D01-04B4 | snapshot ID는 publication digest 기반 content-addressed identity | DECIDED |
| D01-04B5 | monotonic/runtime-local 값은 stable digest에서 제외 | DECIDED |
| D01-04B6 | 같은 logical coordinate의 다른 digest는 quarantine | DECIDED |
| D01-04B7 | 현행 심볼 `frame_id`를 `snapshot_id`로 대체하고 cycle Frame ID와 분리 | DECIDED |
| D01-04C1 | 고정 core는 mark와 closed candles로 제한 | DECIDED |
| D01-04C2 | 미수집은 값이 아닌 typed AbsencePublication으로 보존 | DECIDED |
| D01-04C3 | FactSet은 FactKey→PublicationGroup typed collection | DECIDED |
| D01-04C4 | 복수 source와 disagreement를 덮어쓰지 않고 보존 | DECIDED |
| D01-04C5 | consumer selection proof는 00 AnalysisSnapshot이 소유 | DECIDED |
| D01-04C6 | raw string·Observed object·map 직접 접근 금지 | DECIDED |
| D01-04C7 | trend·bar-flow·symbol condition을 provenance 있는 derived publication으로 통합 | DECIDED |
| D01-04C8 | typed accessor는 canonical FactSet의 projection | DECIDED |
| D01-04D1 | Frame은 payload가 아닌 immutable reference manifest | DECIDED |
| D01-04D2 | knowledge cutoff와 sealed time 분리 | DECIDED |
| D01-04D3 | 00 CaptureRequest와 01 CapturePlan 분리 | DECIDED |
| D01-04D4 | completeness를 expected capture slot 기준으로 계산 | DECIDED |
| D01-04D5 | FULL/PARTIAL/UNUSABLE은 intrinsic Frame 상태만 표현 | DECIDED |
| D01-04D6 | context axis는 독립 publication revision으로 보존 | DECIDED |
| D01-04D7 | included publication은 모두 typed ref로 참조 | DECIDED |
| D01-04D8 | cutoff 후 publication의 sealed Frame 소급 반영 금지 | DECIDED |
| D01-04D9 | generation fence·PIT·conflict·digest 검증 후 seal | DECIDED |
| D01-04E1 | 00이 Frame·consumer requirement로 AnalysisSnapshot 생성 | DECIDED |
| D01-04E2 | AnalysisSnapshot은 값 복사가 아닌 evidence-ref manifest | DECIDED |
| D01-04E3 | Frame cutoff와 analysis decision time 분리 | DECIDED |
| D01-04E4 | freshness를 실제 decision time에 재평가 | DECIDED |
| D01-04E5 | REQUIRED/OPTIONAL/ENHANCING 결과를 typed readiness로 보존 | DECIDED |
| D01-04E6 | consumer에게 계층별 typed input view 전달 | DECIDED |
| D01-04E7 | pin 후 판단용 source·registry·latest 재조회 금지 | DECIDED |
| D01-04E8 | selected derived fact의 dependency closure 보존 | DECIDED |
| D01-04E9 | downstream 산출물이 analysis identity를 계승 | DECIDED |
| D01-04E10 | analysis evidence와 claim-time current authority 분리 | DECIDED |
| D01-04E11 | 결정론적 replay는 AnalysisSnapshot + DecisionProcedureManifest를 함께 요구 | DECIDED |
| D01-04E12 | effect mechanics의 current market input은 별도 ExecutionObservation으로 기록 | DECIDED |

## 12. D01-05 — 멀티소스 coherence·watermark·gap 복구

### 12.1 D01-05A — scoped coherence와 typed progress coordinate

현행 `coherent_watermark()`는 builder의 required field event time 전체의 최솟값을 candle truncation
경계로 사용한다. 이 구조에 slow funding·positioning·GEX 같은 비-core fact가 required로 설정되면
최신 candle이 추가로 잘릴 수 있다. numeric macro는 현행 symbol builder의 required field에 포함되지
않으므로 현재 실행 경로에서 macro가 symbol watermark를 직접 당긴다고 서술하지 않는다.

coherence를 하나의 global minimum timestamp로 표현하지 않고 네 범위로 분리한다.

```text
Publication Intrinsic Coherence
  해당 source publication의 schema·type·sequence·cadence·coverage·clock 무결성

Symbol Core Coherence
  심볼의 대표 가격 좌표와 timeframe별 closed-series progress

Derived-Fact Dependency Coherence
  recipe가 요구하는 input refs·interval overlap·sequence·alignment

Consumer Analysis Coherence
  특정 consumer가 선택한 cross-fact·cross-symbol evidence의 freshness·alignment
```

모든 source에 `watermark`라는 동일 개념을 강제하지 않는다.

```text
ProgressCoordinate
├─ SequenceCoordinate             # ordered stream + connection epoch
├─ IntervalCoordinate             # candle/window + missing ranges
├─ PointPublicationCoordinate     # REST point snapshot/request identity
└─ ScheduleRevisionCoordinate     # calendar/event publication

FrameKnowledgeCutoff
  Frame에 포함 가능했던 publication availability 상한

AnalysisKnowledgeCutoff
  consumer 판단에서 합법적으로 사용 가능했던 evidence 상한
```

`SymbolSnapshot` 자체는 정렬·latest-view용 `core_anchor_coordinate`를 가질 수 있지만 이 한 값이 모든
core payload의 완결성을 주장하지 않는다. mark publication과 1m·5m·1h·1d candle series는 각자의
progress coordinate와 receive bound를 유지한다. 오래된 일봉이 최신 1분봉을 당기거나 slow
funding·OI·GEX·macro가 core anchor와 다른 candle series의 admission boundary를 후퇴시키지 않는다.

다중 input derived fact는 다음 계약을 recipe에 선언한다.

```text
DerivationCoherenceSpec
├─ required input FactKeys / anchor input
├─ interval-overlap rule
├─ sequence/coverage requirement
├─ allowed input skew policy
└─ gap consequence
```

consumer의 cross-fact·cross-symbol 정렬은 `ConsumerAlignmentRequirement`가 소유하고 00 FrameResolver가
판정한다. intrinsic source proof는 원 `FactPublication`, recipe input-alignment proof는
`DerivedFactPublication`, consumer selection·alignment·readiness proof는 `AnalysisSnapshot`에 각각 보존한다.
서로 다른 source event time이 병존하는 것은 정상이며 시각 차이 자체를 gap으로 판정하지 않는다.

alignment 허용 수치는 설명용 예시에서 채택하지 않는다. exchange/source protocol·runtime budget·
실측 latency·consumer cadence 근거로 별도 확정하고 manifest version에 포함한다.

| ID | 결정 | 상태 |
|---|---|---|
| D01-05A1 | global minimum timestamp로 전 source를 정렬하지 않음 | DECIDED |
| D01-05A2 | intrinsic·symbol-core·derived·consumer coherence 분리 | DECIDED |
| D01-05A3 | stream·series·point·schedule에 맞는 typed ProgressCoordinate 사용 | DECIDED |
| D01-05A4 | Frame·Analysis는 publication progress와 별도 KnowledgeCutoff 소유 | DECIDED |
| D01-05A5 | 비-core fact는 core anchor·candle admission boundary를 후퇴시키지 않음 | DECIDED |
| D01-05A6 | candle은 timeframe별 독립 interval coordinate·receive bound 소유 | DECIDED |
| D01-05A7 | derived alignment는 recipe, cross-fact/symbol alignment는 consumer manifest가 선언 | DECIDED |
| D01-05A8 | intrinsic·derived·consumer proof를 각 권위 publication/manifest에 분리 보존 | DECIDED |
| D01-05A9 | alignment 수치는 protocol·runtime budget·실측 근거로 별도 확정 | DECIDED |

### 12.2 D01-05B — gap taxonomy·오염 격리·복구 행렬

모든 결손을 하나의 `GAPPED`로 뻑개지 않고 원인·영향·복구 가능성이 다른 다음 유형으로
분리한다.

```text
GapKind
├─ SEQUENCE_GAP                    # ordered stream sequence discontinuity
├─ INTERVAL_GAP                    # candle/window cadence gap or duplicate
├─ COVERAGE_GAP                    # disconnected/censored/unknown observed interval
├─ POINT_ACQUISITION_FAILURE       # REST point fetch/parse/source failure
├─ PUBLICATION_CONFLICT            # same logical coordinate, different digest
├─ CLOCK_INTEGRITY_GAP             # calibration/domain/order uncertainty
└─ SCHEMA_CODEC_GAP                # unsupported key/version/type/unit/codec
```

`POINT_ACQUISITION_FAILURE`는 sequence gap이 아니라 typed `AbsencePublication`이다. wire string을
선언된 adapter codec이 typed number로 정규화하는 것은 schema failure가 아니며, 선언되지 않은 비호환
형식·type·unit·major version 변경이 `SCHEMA_CODEC_GAP`이다. `PUBLICATION_CONFLICT`는 source 오류로
단정하지 않고 source correction·canonicalization defect·race를 조사하되 원인이 확정되기 전에는
모든 divergent publication을 quarantine한다.

```text
GapFact
├─ gap_id / gap_kind / scope
├─ fact_key / source_id / detected_at
├─ prior / expected / observed progress coordinate
├─ affected interval or sequence range
├─ connection_or_sync_epoch
├─ affected publication refs
├─ recoverability
├─ reason_codes
└─ evidence_digest

Recoverability
├─ RECOVERABLE_BY_RANGE_FETCH
├─ RECOVERABLE_BY_RESYNC
├─ RECOVERABLE_BY_REPUBLISH
├─ NOT_HISTORICALLY_RECOVERABLE
└─ UNKNOWN
```

recoverability는 소스 종류의 일반적 인상이 아니라 해당 ProducerManifest와 실제 protocol·historical
endpoint 근거로만 판정한다.

```text
DETECTED → ISOLATED → RECOVERING → VERIFYING → CLOSED
                                            └→ UNRECOVERABLE
```

재연결·HTTP 성공·worker 생존은 복구 완료 증거가 아니다. `RecoveryProof`는 gap ref·attempt ID·
recovery kind·new epoch·restored coordinate·continuity/coverage proof·resulting publication ref·verification
digest를 가진다.

| Gap | 즉시 격리 | 복구 | 완료 증명 |
|---|---|---|---|
| Sequence | 현재 accumulator publication 중지 | 새 snapshot+buffer bridge, 새 sync epoch | overlap·연속 sequence·payload validation |
| Candle interval | 해당 series `GAPPED` | exact missing range refetch | cadence·duplicate·closed/receive-bound 재검증 |
| Stream coverage | window partial/censored/unknown | protocol이 허용하면 backfill, 아니면 새 epoch | 증명 가능한 구간만 완전성 인정 |
| REST point miss | AbsencePublication | deadline 내 bounded retry | 새 정상 publication |
| Conflict | divergent publication 전체 quarantine | explicit correction 또는 authoritative republish | new revision·correction ref·digest |
| Clock | invalid/quarantine | calibration refresh | offset·RTT·uncertainty proof |
| Schema/codec | payload quarantine | supported schema/codec 배포 | decode·type/unit·canonical digest closure |

orderbook sequence gap은 mutable book을 즉시 `GAPPED`로 전환하고 view 발행을 중지한 뒤, incoming diff를
recovery buffer에 격리하고 REST snapshot overlap·`pu` continuity·crossed-book validation을 통과한 새
sync epoch에서만 VALID publication을 낸다. 현행 `LocalOrderBook`의 buffer·overlap·`pu`·crossed-book
state machine은 보존하되 connection/sync epoch·receive/available time·durable recovery proof·production wiring을
보완한다.

candle gap은 원 gapped publication을 수정하지 않고 exact range를 refetch해 forming bar·cadence·duplicate·
receive bound를 재검증한 새 revision을 발행한다. gap이 consumer window 밖으로 밀려난 뒤 새
window가 complete해질 수는 있지만 과거 gapped publication의 상태를 바꾸지 않는다.

last-good publication은 삭제하지 않지만 새 event/available time으로 재발행하거나 current로
위장하지 않는다. consumer는 원 provenance와 freshness를 보고 선택할 수 있을 뿐이다.

직전 candle 복사·missing volume 0·orderbook carry-forward·liquidation zero·source 평균으로 gap/conflict를
숨기지 않는다. 보간·추정이 연구상 필요하면 recipe·input refs·uncertainty·`ESTIMATED` quality를
가진 별도 `DerivedEstimatedFact`로만 발행하며 실관측 source-integrity requirement를 충족하지 못한다.

gap 전파와 proof 소유권은 다음과 같다.

```text
FactPublication                intrinsic gap proof
  → DerivedFactPublication        recipe gap consequence + alignment proof
  → ObservationFrame              gapped/absence ref + intrinsic completeness
  → AnalysisSnapshot              consumer readiness consequence
  → 00 Runtime reducer            scoped capability/constraint decision
```

sequence-gap orderbook에서 유효한 book publication이 없다면 imbalance를 계산하지 않는다. 일반 derived
recipe도 input gap을 허용하는 명시적 partial/censored contract가 없으면 기본 fail-closed다. source/recovery
worker는 gap·recovery fact만 발행하고 capability·kill·entry policy를 직접 바꾸지 않는다.

mutable accumulator에서 exact duplicate·current sequence 이전 obsolete event·new snapshot 이전 buffered event는
적용하지 않을 수 있으나 drop count와 coordinate를 progress evidence에 남긴다. forward sequence jump·
same-coordinate divergent payload·decode/clock/coverage unknown·deadline 후 구 generation 결과는 silent drop하지
않는다.

| ID | 결정 | 상태 |
|---|---|---|
| D01-05B1 | gap을 sequence·interval·coverage·point·conflict·clock·schema로 분류 | DECIDED |
| D01-05B2 | 모든 gap을 scope와 provenance가 있는 immutable GapFact로 발행 | DECIDED |
| D01-05B3 | recoverability는 ProducerManifest·source protocol 근거로만 선언 | DECIDED |
| D01-05B4 | DETECTED→ISOLATED→RECOVERING→VERIFYING lifecycle 사용 | DECIDED |
| D01-05B5 | 재연결·요청 성공이 아닌 continuity/coverage proof로 복구 완료 | DECIDED |
| D01-05B6 | last-good을 보존하되 fresh/current로 재발행하지 않음 | DECIDED |
| D01-05B7 | sequence gap은 새 epoch·snapshot-buffer bridge로 복구 | DECIDED |
| D01-05B8 | candle gap은 exact range refetch 후 새 immutable revision 발행 | DECIDED |
| D01-05B9 | 역사적 복구 불가능 gap은 censored/unknown으로 유지 | DECIDED |
| D01-05B10 | synthetic fill은 estimated derived fact이며 실관측 복구가 아님 | DECIDED |
| D01-05B11 | gap 영향은 publication→derived→analysis→runtime scope로 전파 | DECIDED |
| D01-05B12 | source/recovery worker는 capability·kill을 직접 변경하지 않음 | DECIDED |

### 12.3 D01-05C — cycle generation fence·deadline·late publication 권한

현행 `CadencedLoop`는 `asyncio.wait_for()`로 tick을 cancel하지만 이미 실행 중인
`run_in_executor()` thread는 멈추지 않는다. scan은 deadline 이전에 시작한 심볼을 끝까지 실행하고
완성된 snapshot을 generation 검사 없이 registry·observation store에 발행한다. registry의
`captured_at` 역행 거부는 일부 stale overwrite를 막지만, fetch 후 clock을 읽은 구 generation 결과와
다른 store write의 publish authority까지 증명하지 못한다.

```text
CaptureGenerationToken
├─ run_id / cycle_id / capture_lane
├─ generation
├─ issued_at / deadline_monotonic
└─ token_digest
```

00 cycle coordinator가 immutable token을 발급하고 symbol task·retry·builder·Frame assembler·downstream
cycle-bound publication이 같은 lineage를 계승한다. capture generation은 order/effect owner fencing token과
source connection/sync epoch와 다른 축이다.

```text
OPEN → SEALING → SEALED
OPEN → EXPIRED/CANCELLED → SEALED_PARTIAL | UNUSABLE
```

새 generation을 열기 전에 이전 generation을 terminal하고 완료·취소·late-result 수를 progress
evidence에 남긴다. 모든 cycle-bound write는 `GenerationPublicationGate`를 통과한다.

```text
Gate validation
  current token / OPEN state / deadline / Frame cutoff
  unresolved slot / logical conflict

Atomic admission
  fence validation + slot transition + publication/ref admission
```

`if fence.is_current(): publish()` 같은 check-then-write를 금지한다. in-memory latest registry는 generation
transition과 admission이 같은 lock의 원자 연산이어야 하고, durable publication은 expected generation을
transaction에서 검증한다.

timeout·cancellation 처리 순서는 다음과 같다.

```text
1. generation을 EXPIRED/CANCELLED로 원자 전환
2. 새 admission 즉시 차단
3. 이미 admitted refs와 미완료 slot을 terminalize
4. idempotent GenerationTerminalRecord 생성
5. 별도 lifecycle owner가 PARTIAL/UNUSABLE Frame을 bounded durable seal
6. CancelledError를 상위로 전파
```

seal을 취소된 coroutine의 느린 I/O에 의존시키거나 `asyncio.shield()`로 무한 대기하지 않는다.
terminalization은 durable·idempotent·restart-recoverable이어야 하고 process crash 후 reconcile가 미완료 seal을
완결한다.

late result에서 source evidence와 cycle-bound 조립 결과를 분리한다.

```text
validated late SourcePublication
  schema/type/unit/time/source/digest/coverage 무결성 통과 시
  원 available_at으로 canonical source store append 가능

unvalidated raw response
  quarantine

late old-generation SymbolSnapshot/Frame/Analysis/Scenario/Decision
  latest·Frame·downstream store admission 거부
  LateGenerationResult로 digest·slot·generation·reason 보존
```

late source publication은 새 CaptureRequest가 source integrity·freshness·coverage·PIT를 다시 평가한 후에만
새 Frame에 편입할 수 있다. 구 Frame을 소급 수정하거나 구 snapshot을 latest로 승격하지 않는다.

```text
SourcePublication append authority
  source identity + intrinsic integrity + actual available_at

Cycle admission authority
  generation token + Frame cutoff + slot state
```

동일 generation이라는 사실만으로 PIT coherence를 주장하지 않는다.

```text
valid generation admission
+ publication.available_at <= FrameKnowledgeCutoff
+ intrinsic integrity
+ immutable sealed manifest
+ consumer alignment/readiness proof
```

이 전체를 통과해야 판단 evidence가 된다. `ObservationFrame`·`AnalysisSnapshot`·`LevelBook`·
`StrategyOpinion`·`Scenario`·decision/evidence record은 generation lineage를 계승하고, 만료된 cycle의
산출물이 다음 tick에 뒤늦게 저장되지 못한다.

```text
CaptureProgressProof
├─ generation token digest
├─ expected/admitted/failed/cancelled slots
├─ started/completed/late task counts
├─ first/last admitted publication coordinate
├─ deadline outcome / terminal record
├─ sealed frame ref
└─ proof digest
```

worker alive·tick return·reconnect를 useful observation progress로 간주하지 않는다.

| ID | 결정 | 상태 |
|---|---|---|
| D01-05C1 | 모든 capture cycle에 immutable generation token 발급 | DECIDED |
| D01-05C2 | OPEN→SEALING/EXPIRED/CANCELLED→terminal lifecycle 사용 | DECIDED |
| D01-05C3 | 모든 cycle-bound write를 단일 GenerationPublicationGate로 통과 | DECIDED |
| D01-05C4 | fence check와 publication admission을 원자적으로 수행 | DECIDED |
| D01-05C5 | timeout/cancel 시 generation을 먼저 닫고 partial/unusable Frame seal | DECIDED |
| D01-05C6 | late source evidence와 old-cycle derived result 분리 | DECIDED |
| D01-05C7 | integrity-valid late source만 원 available time으로 보존·새 Frame에서 재검증 | DECIDED |
| D01-05C8 | snapshot·analysis·scenario·evidence가 generation lineage 계승 | DECIDED |
| D01-05C9 | capture generation과 source connection/sync epoch 분리 | DECIDED |
| D01-05C10 | useful progress는 admitted publication·sealed Frame proof로 판정 | DECIDED |
| D01-05C11 | timeout된 executor thread의 registry/store 직접 write 금지 | DECIDED |
| D01-05C12 | cancellation을 성공으로 흡수하지 않고 terminal evidence 후 전파 | DECIDED |
| D01-05C13 | captured-time latest guard는 generation fence를 대체하지 못함 | DECIDED |
| D01-05C14 | generation terminalization은 durable·idempotent·restart-recoverable | DECIDED |

### 12.4 D01-05D — 멀티소스 선택·불일치·correction·late-arrival 편입

같은 `FactKey`라는 이유만으로 대체 source로 묶지 않는다. Binance funding과 Bybit funding처럼
venue·instrument·market population·measurement basis가 다른 값은 이름이 같아도 서로 다른 시장
사실이다.

```text
SemanticFactSubject
├─ FactKey
├─ venue / instrument or contract
├─ market population
├─ measurement basis
├─ timeframe or interval kind
└─ unit semantics

PublicationCoordinate
├─ subject_id / source_id / source_revision
├─ event or interval coordinate
└─ publication identity
```

subject와 publication coordinate를 합치지 않는다. 같은 Binance mark를 REST와 WS가 제공해도 정확히
같은 event를 전달했다고 추정하지 않고, 00 resolver가 Frame cutoff·freshness·alignment와 consumer
policy를 적용해 후보 자격을 판정한다. Coinbase 가격 등 다른 venue fact를 Binance mark의 silent
fallback으로 쓰지 않고, 필요하면 basis adjustment·uncertainty·input refs를 가진
`ExternalPriceProxyFact` 또는 `CrossVenueCompositePrice`로 파생한다.

canonical store는 전체 publication history를 보존하지만 ObservationFrame은 capture plan이 요청한
subject/source별 cutoff 이전 latest eligible refs·correction chain 판정에 필요한 refs·material
disagreement/conflict refs·요구 비교 window만 bounded candidate set으로 담는다. Frame이 하나를
미리 선택하거나 source history 전체를 복사하지 않는다.

```text
SourceSelectionPolicy
├─ policy_id/version / applicable subjects
├─ explicit allowed source identities/classes
├─ source priority
├─ minimum integrity/coverage/freshness
├─ disagreement/fallback/tie consequence
├─ comparator version
└─ policy digest
```

01은 publication integrity·source protocol 조립·correction 관계·disagreement evidence를 소유한다. 특정
consumer의 allowed source·priority·fallback·selection은 00 FrameResolver가 policy와 requirement를 결합해
AnalysisSnapshot에 pin한다.

```text
selection order
  semantic-subject equivalence
  → PIT eligibility
  → intrinsic integrity
  → consumer source allowlist
  → freshness / coverage / alignment
  → versioned priority / disagreement / fallback policy
  → SelectionProof
```

방향·신호 통과·수익에 유리한 값을 고르지 않는다. 다만 사전 선언된 대칭적 integrity·outlier·
disagreement comparator는 normalized value를 평가할 수 있다. 비교 alignment 조건을 만족하지 못한
두 publication은 `MATERIAL_DISAGREEMENT`가 아니라 `INCOMPARABLE`이다. comparator tolerance는 instrument
precision·source methodology·실측 dispersion 근거와 version을 가진다.

```text
SourceDisagreementEvidence
├─ aligned candidate refs / comparator version
├─ normalized difference
├─ WITHIN_TOLERANCE | MATERIAL | INCOMPARABLE | UNKNOWN
└─ evaluated_at / digest

SourceSelectionProof
├─ subject / consumer / policy / evaluated_at
├─ candidate refs / selected ref
├─ rejected refs and reasons
├─ disagreement ref
├─ fallback flag/reason
└─ proof digest
```

candidate가 하나뿐이어도 `SOLE_ELIGIBLE_CANDIDATE`를 기록한다. fallback은 동일 subject·사전 explicit
allowlist·semantic equivalence·readiness consequence·proof가 필요하다. 다른 subject의 복수 source를 합성하려면
selection이 아니라 recipe·weights/aggregation rule·input refs·uncertainty를 가진
`DerivedCompositeFact`를 발행한다.

서로 다른 integrity-valid source의 aligned 값 차이는 disagreement이다. 같은 source authority·revision·logical
coordinate에 다른 digest가 생기는 것은 conflict이며 원인이 correction·canonicalization defect·race 중
무엇으로 확정되기 전에는 격리한다. 한 source conflict와 독립 valid equivalent source가 병존할 때
consumer가 alternate를 사전 허용했다면 conflict ref·제외 이유·fallback proof를 남기고 사용할
수 있다. consensus consumer는 `NOT_READY`를 반환할 수 있다.

correction은 원 publication을 수정하지 않고 다음 immutable supersession으로 발행한다.

```text
CorrectionPublication
├─ publication_id / corrects_publication_ref
├─ correction_reason / source_revision
├─ event_at / available_at
├─ payload_digest / publication_digest
└─ same-subject acyclic correction chain
```

resolver는 Frame cutoff 이전에 알려진 valid correction chain만 본다. 현재 DB에 correction이 있다는
이유로 과거 replay를 바꾸지 않고, chain이 branch/conflict하면 임의 latest를 고르지 않는다.
late arrival은 old event가 늦게 알려진 것이고 correction은 이전 payload를 source authority가 명시적
정정한 것이므로 분리한다. 모두 `available_at` 이전 Frame에 소급하지 않는다.

새 source를 catalog/producer에 등록해도 기존 consumer selection에 자동 편입하지 않는다. explicit
allowlist와 ConsumerRequirementManifest/SourceSelectionPolicy version bump 후에만 후보군이 바뀐다.
wildcard로 새 source가 기존 판단 의미를 조용히 바꾸지 못한다.

```text
same Frame
+ same ConsumerRequirementManifest
+ same SourceSelectionPolicy/comparator/resolver digests
  → same SelectionProof
```

resolver는 Frame 밖 latest publication을 재조회하지 않고 map iteration·arrival order에 의존하지 않는다.

| ID | 결정 | 상태 |
|---|---|---|
| D01-05D1 | SemanticFactSubject와 PublicationCoordinate 분리 | DECIDED |
| D01-05D2 | 대체 후보는 동일 subject이며 consumer alignment을 충족한 publication으로 제한 | DECIDED |
| D01-05D3 | 다른 venue·instrument·population fact의 proxy/composite 없는 대체 금지 | DECIDED |
| D01-05D4 | canonical store는 전체 이력, Frame은 capture-plan 기준 bounded candidate refs 보존 | DECIDED |
| D01-05D5 | 실제 selection·fallback·proof는 00 AnalysisSnapshot이 소유 | DECIDED |
| D01-05D6 | 방향에 유리한 source 선택 금지·versioned symmetric comparator 허용 | DECIDED |
| D01-05D7 | alignment 미충족 후보는 disagreement가 아닌 INCOMPARABLE | DECIDED |
| D01-05D8 | 복수 source 합성·proxy는 provenance 있는 DerivedCompositeFact | DECIDED |
| D01-05D9 | disagreement와 same-authority publication conflict 분리 | DECIDED |
| D01-05D10 | fallback은 동일 subject·사전 allowlist·explicit proof 필수 | DECIDED |
| D01-05D11 | correction은 immutable supersession이며 원 publication 보존 | DECIDED |
| D01-05D12 | late arrival·correction 분리·과거 Frame 소급 금지 | DECIDED |
| D01-05D13 | correction selection은 cutoff까지 알려진 valid chain만 반영 | DECIDED |
| D01-05D14 | resolver의 Frame 밖 latest read·arrival-order 의존 금지 | DECIDED |
| D01-05D15 | 새 source의 기존 consumer 자동 편입 금지·policy version bump 필수 | DECIDED |
| D01-05D16 | 결정론적 selection은 requirement·policy·comparator·resolver digest 전체 요구 | DECIDED |

### 12.5 D01-05E — recovery single-flight·retry budget·backpressure·소유권

현행은 복구에 필요한 일부 부품은 있으나 복구 권위가 하나의 계약으로 닫혀 있지 않다. REST 429/418은
`CooldownRequired`와 `CooldownRetryPolicy`로 typed되어 있지만 `ScanPipeline._scan_symbol()`이 심볼별로
sleep·retry한다. 같은 tick의 심볼들이 semaphore 안에서 동일 IP quota를 각각 재시도할 수 있고, 현재 policy는
exchange `Retry-After`를 local cap으로 잘라 cap 뒤 재호출한다. network failure도 심볼별 attempt counter를
사용한다. 반대로 `ForceOrderCollector`는 자기 thread 안에서 독립 reconnect loop를 돌리고,
`LocalOrderBook`은 gap 후 resync 알고리즘은 있으나 recovery owner·single-flight·bounded buffer가 없다.
`CadencedLoop` timeout과 `TaskSupervisor` worker restart는 이 source recovery와 또 다른 lifecycle이다.

이들을 하나의 retry loop로 합치지 않는다. 실패 범위와 권위가 다른 다섯 identity를 분리한다.

```text
QuotaDomainKey
  동일 외부 rate-limit/cooldown을 공유하는 venue·host·credential-class

AcquisitionKey
  semantic subject + source + request class + normalized range/point coordinate

StreamSyncKey
  source stream + subject/partition + connection epoch + sync epoch

CaptureGenerationToken
  한 capture cycle의 결과 admission 권위

WorkerInstanceKey
  in-process worker lifecycle·restart 권위
```

quota cooldown은 여러 request의 공유 외부 상태이고, acquisition retry는 특정 사실을 얻기 위한 작업이며,
stream resync는 mutable accumulator의 epoch 교체다. capture generation은 결과가 이번 Frame에 들어갈 수 있는지를
판정하고 worker restart는 실행 주체를 다시 만드는 일이다. 한 축의 성공으로 다른 축의 복구를 주장하지 않는다.

#### D01-05E1 — RecoveryCoordinator와 single-flight

01은 gap·absence·source response를 근거로 typed recovery intent·verification rule을 만들고, 00 application
use case의 `RecoveryCoordinator`가 intent reduction·work admission·우선순위·generation deadline·lease lifecycle·
terminalization state machine을 소유한다. 10 infra는 실제 transport·rate budget·durable lease/queue와
`RecoveryJournalPort`의 저장 구현을 제공하고, 00 coordinator가 journal append를 명령한다. source adapter나
worker가 독자적으로 무한 retry·sleep·kill·capability 변경을 하지 않는다.

```text
RecoveryIntent
├─ intent_id / gap_or_absence_ref
├─ acquisition_or_stream_sync_key
├─ recovery kind / requested coordinate or range
├─ producer manifest / source policy refs
├─ work class / consumer dependency scope
├─ capture generation / knowledge cutoff constraint
└─ intent digest

RecoveryLease
├─ lease_id / owner instance / key
├─ attempt epoch / admitted_at / expires_at
├─ quota-domain reservation ref
├─ generation compatibility
└─ fencing token
```

같은 key에는 active lease 하나만 존재한다. 후속 요청은 새 network call을 시작하지 않고 active attempt를
join하거나, 요청 범위가 안전하게 합쳐질 때만 canonical work item으로 coalesce한다. point snapshot과 range
fetch, 서로 다른 semantic subject, 서로 다른 cutoff를 결과 의미가 달라지는 방식으로 합치지 않는다.

single-flight는 동일 프로세스의 `dict[Future]`만 뜻하지 않는다. restart 후에도 중복 attempt가 source와 store에
동시에 publication하지 못하도록 durable attempt epoch와 fencing token을 사용한다. lease expiry는 이전 I/O가
실제로 중단됐다는 뜻이 아니므로 구 owner의 late result는 D01-05C gate를 거쳐 source evidence로 보존 가능한지와
cycle admission 불가를 따로 판정한다.

#### D01-05E2 — retry eligibility와 합성 budget

retry는 exception 존재가 아니라 typed failure class와 ProducerManifest 근거로 결정한다.

```text
RetryDisposition
├─ RETRYABLE_TRANSIENT          # timeout/reset/explicit temporary source failure
├─ WAIT_SHARED_COOLDOWN         # 429/418 or quota governor
├─ REQUIRES_NEW_SYNC_EPOCH      # ordered-stream gap/conflict
├─ REQUIRES_SCHEMA_DEPLOY       # unsupported schema/codec; runtime retry 금지
├─ TERMINAL_FOR_COORDINATE      # closed historical hole/source says unavailable
└─ QUARANTINE_AND_ESCALATE      # same-coordinate conflict/integrity breach
```

한 attempt의 허가는 다음 budget의 교집합이다.

```text
retry_allowed =
  disposition is retryable
  and attempt_budget remains
  and elapsed_budget remains
  and generation/cutoff can still use the result
  and quota_domain permits admission
  and global shutdown/quiescence has not begun
```

attempt count만 남았어도 결과가 Frame deadline 뒤에 도착할 것이 확실하면 cycle-bound recovery는 시작하지
않는다. 반대로 현재 Frame에 늦는다는 이유만으로 canonical historical backfill까지 취소하지 않고 별도 durable
work class로 이관할 수 있다. 이때 원 Frame은 PARTIAL/UNUSABLE로 seal되고 나중 backfill이 과거 Frame을
소급 수정하지 않는다.

backoff 결정은 `RetryScheduleDecision`으로 기록한다. source가 유효한 `Retry-After`를 주면 그 값은 재호출
금지기간의 **하한**이며 local sleep cap으로 잘라 조기 재호출하지 않는다. local cap은 header가 없을 때의
fallback backoff 또는 한 worker가 blocking wait하는 방식에만 적용할 수 있다. 긴 cooldown은 worker/semaphore를
점유한 sleep으로 유지하지 않고 quota domain의 `blocked_until`로 등록한 뒤 작업을 WAITING 상태로 반환한다.
429/418을 받은 심볼 하나가 같은 host의 다른 심볼 retry storm을 막아야 한다.

backoff jitter는 동시 재기동 herd를 피하되 재현 가능해야 한다. live에서는 선택된 delay와 계산 input을
결정 record에 남기고, replay에서는 기록된 delay 또는 manifest에 고정된 deterministic seed를 사용한다. 수치
기본값은 최적값으로 확정하지 않으며 D00-08B 측정 프로토콜과 source protocol 근거로 manifest화한다.

#### D01-05E3 — quota domain과 요청 우선순위

01 producer가 endpoint별 weight를 추정하거나 심볼마다 별도 cooldown을 만들지 않는다. 10의 rate governor가
실제 response header·endpoint metadata·in-flight reservation을 바탕으로 `QuotaStatePublication`을 발행한다.

```text
QuotaStatePublication
├─ quota_domain / observed_at / available_at
├─ remaining or UNKNOWN / reset coordinate
├─ blocked_until / cause response ref
├─ in_flight reservations
└─ confidence / digest
```

00 scheduler는 D00-09 work class와 consumer dependency를 이용해 admission한다. 보호·현재 position 관리에
필요한 market fact 복구, 현재 decision의 core fact, enrichment·research backfill을 구분할 수 있지만 01이
재무 우선순위나 entry 허가를 결정하지 않는다. reserved capacity를 두더라도 class와 quota manifest에
명시하고, enrichment가 quota를 모두 선점해 보호 관측을 굶기거나 반대로 보호 class라는 이름으로 무제한
요청하지 못한다.

quota state가 UNKNOWN이면 임의로 full budget으로 간주하지 않는다. 이미 확보한 last-good publication은 원
freshness로 계속 보존하고, 신규 acquisition은 fail-closed admission 또는 manifest의 conservative unknown
budget만 사용한다. quota 회복은 timer 경과만이 아니라 허용된 probe/정상 response와 새 state publication으로
증명한다.

#### D01-05E4 — bounded queue·coalescing·load shedding

모든 recovery lane은 count뿐 아니라 request weight·예상 bytes·range span·age를 포함한 bounded queue를 가진다.
unbounded `asyncio.gather`, reconnect 중 무제한 event buffer, symbol×field별 sleep task 증식을 금지한다.

```text
RecoveryWorkState
  REQUESTED → ADMITTED → IN_FLIGHT → VERIFYING → SUCCEEDED
           └→ WAITING_QUOTA / DEFERRED / SUPERSEDED / TERMINAL_FAILED
```

backpressure 순서는 다음과 같다.

1. exact duplicate를 single-flight join한다.
2. 의미가 같은 overlapping historical range만 deterministic union/coalesce한다.
3. latest-only point acquisition은 아직 시작하지 않은 더 오래된 요청을 `SUPERSEDED` 처리한다.
4. deadline을 넘긴 cycle-bound 작업은 시작하지 않고 typed absence/defer를 Frame에 남긴다.
5. optional/enhancing work를 먼저 defer하되 required slot은 조용히 drop하지 않고 Frame completeness에 반영한다.
6. queue 자체가 proof를 기록할 여유까지 잃으면 해당 lane을 `SATURATED`로 만들고 신규 admission을 중지한다.

`SUPERSEDED`는 성공이 아니다. 어떤 request가 무엇으로 대체됐고 원 consumer/cutoff가 새 결과를 사용할 수
있는지 기록한다. older point request를 최신 point로 바꾸어 과거 PIT request가 충족됐다고 주장하지 않는다.

stream recovery buffer는 event count·bytes·event-time span 모두 bounded다. overflow가 나면 일부를 잘라
연속성이 있는 것처럼 이어가지 않고 현재 sync epoch를 실패 처리한 뒤 새 snapshot과 새 buffer로 다시
시작한다. liquidation처럼 historical recovery가 불가능한 stream은 overflow/gap 구간을 censored coverage로
남기고 0으로 채우지 않는다.

#### D01-05E5 — stream reconnect·resync와 REST backfill 분리

한 `StreamSyncKey`에는 connection owner와 sync owner가 각각 하나만 존재한다. reconnect 성공은 socket
liveness만 복원하고 accumulator correctness를 복원하지 않는다.

```text
DISCONNECTED
  → CONNECTING
  → CONNECTED_UNSYNCED
  → BUFFERING + SNAPSHOT_IN_FLIGHT(single-flight)
  → VERIFYING_BRIDGE
  → SYNCED(new sync epoch)
```

sequence gap이 발생하면 같은 connection을 유지해 recovery buffer를 받을 수는 있지만 VALID view 발행은
중지한다. snapshot fetch는 key별 하나만 실행하고, 더 최신 gap이 기존 recovery target을 무효화하면 새 attempt
epoch로 supersede한다. snapshot 성공·WS reconnect·REST 200 중 하나만으로 `SYNCED`가 되지 않고 overlap,
`pu` continuity, coverage, crossed-book validation과 publication digest를 모두 통과해야 한다.

REST historical backfill은 connection lifecycle과 분리한다. 현재 stream이 복구됐어도 과거 interval gap은
미해결일 수 있고, 과거 backfill이 성공해도 현재 stream liveness를 증명하지 않는다. 둘의 proof를 별도
publication으로 만들고 consumer가 요구한 scope에서만 readiness를 회복한다.

#### D01-05E6 — failure containment·shutdown·health proof

recovery worker failure는 그 worker가 담당한 source/subject/work class 범위의 `RecoveryFailureFact`를
발행한다. 01 worker가 직접 kill switch를 trip하지 않는다. 00 reducer가 typed dependency와 현재 position
exposure를 바탕으로 capability/constraint를 계산하고, S0 안전 authority는 기존 단일 경로를 유지한다.

shutdown이 시작되면 신규 lease와 retry admission을 중지하고 WAITING task를 terminalize한다. in-flight I/O는
bounded cancel/join 후 lease를 revoke하며, 끝나지 않은 owner의 결과는 fencing token 때문에 current state나
새 Frame에 publish할 수 없다. durable historical backfill은 다음 boot에서 manifest·attempt epoch를 검증해
재개할 수 있지만 구 RunGrant의 cycle-bound work는 재개하지 않는다.

`recovery loop alive`, `sleep completed`, `HTTP 200`, `socket connected`, `worker restarted`는 건강 증거가 아니다.

```text
RecoveryProgressProof
├─ intent/lease/attempt/quota refs
├─ queue depth·weight·oldest age / saturation state
├─ started/completed/deferred/superseded/failed counts
├─ restored coordinate or unresolved range
├─ verification result / resulting publication ref
├─ next eligible attempt coordinate
└─ proof digest
```

운영 표면은 source gap, quota wait, queue pressure, verification failure, worker failure를 서로 다른 상태로
표시한다. 동일 원인 반복은 edge-triggered incident identity로 묶어 로그·알림 폭주를 막되, 누적 횟수와
영향 범위는 proof에서 숨기지 않는다.

| ID | 결정 | 상태 |
|---|---|---|
| D01-05E1 | quota·acquisition·stream sync·capture generation·worker identity 분리 | DECIDED |
| D01-05E2 | 동일 recovery key당 active durable lease 하나와 fencing token 사용 | DECIDED |
| D01-05E3 | retry는 typed disposition과 attempt·elapsed·deadline·quota·shutdown budget 교집합 | DECIDED |
| D01-05E4 | `Retry-After`는 재호출 금지 하한이며 긴 cooldown은 worker sleep 아닌 quota state로 관리 | DECIDED |
| D01-05E5 | 429/418 cooldown을 host quota domain 전체에 공유해 심볼별 retry storm 차단 | DECIDED |
| D01-05E6 | 01은 intent/proof schema, 00 RecoveryCoordinator는 state/admission/terminalization, 10은 transport/quota/lease/journal 저장 소유 | DECIDED |
| D01-05E7 | queue를 count·weight·bytes·range·age로 bounded하고 duplicate join·안전한 coalesce 수행 | DECIDED |
| D01-05E8 | required work의 overload도 silent drop하지 않고 completeness·typed defer로 보존 | DECIDED |
| D01-05E9 | stream reconnect·accumulator resync·REST historical backfill proof 분리 | DECIDED |
| D01-05E10 | recovery buffer overflow는 새 sync epoch를 요구하며 부분 buffer로 continuity 위장 금지 | DECIDED |
| D01-05E11 | old lease·old generation late result는 fencing/generation gate 없이 publish 불가 | DECIDED |
| D01-05E12 | shutdown 시 신규 admission 중지·lease revoke·구 RunGrant cycle work 재개 금지 | DECIDED |
| D01-05E13 | recovery 건강은 연결/재시작이 아닌 restored coordinate와 verification proof로 판정 | DECIDED |
| D01-05E14 | backoff·budget 수치는 source protocol·실측 후 versioned manifest로 확정 | DECIDED |

`D01-05`의 A~E 비교 설계안은 독립검수 뒤 대표님이 2026-07-30 승인했다. 실제
cooldown·retry·queue·buffer 수치는 구현 전 D00-08B 측정 프로토콜로 확정한다. 다음 토론은
`D01-06 — 저장·retention·projection·replay 경계`다.

## 13. D01-06 — 저장·retention·projection·replay 경계

### 13.1 현행 저장면 판정

현행 `CoherentSnapshotRegistry`는 심볼별 latest-only in-memory projection이다. restart 후 복구 원장이 아니고,
동일 captured time 이하 publication을 버리며 divergent digest를 검사하지 않는다. durable observation 면은
목적별 SQLite projection으로 나뉜다.

| 현행 저장면 | 실제 보존 내용 | 판정 |
|---|---|---|
| `observation_snapshots.sqlite3` | mark·health·regime·level·bar-flow 요약, 기본 3일 | dashboard/markout projection. canonical snapshot 아님 |
| `observations.sqlite3` | OI·mark·taker·funding rolling-series용 nullable 열 | detector projection. full source publication 아님 |
| macro/news/GEX stores | 각 consumer용 축약·window history | family별 analytical projection |
| scenario/decision/effect/learning stores | 하류 판단·효과·귀인 truth | 01 source 원본을 대신하지 않음 |

이 projection들은 전용 WAL 파일·짧은 connect timeout·fail-soft writer로 실행 write lock과 분리된 장점이 있다.
반면 `(symbol, observed_at)` 같은 축약 natural key의 `INSERT OR IGNORE`는 같은 시각의 다른 payload를 conflict로
드러내지 않고 조용히 버릴 수 있다. summary JSON과 nullable scalar만으로 `SymbolSnapshot` 전체 field meta,
source revision, available time, absence/gap/correction chain, Frame manifest를 복원할 수도 없다. 따라서 현재
O4의 “durable capture/replay”는 projection 재독해 수준이며 D00-12의 semantic replay 완료 증거가 아니다.

### 13.2 canonical journal·manifest·projection 분리

01의 durable topology를 다음 여섯 면으로 분리한다.

```text
1. SourcePublicationJournal
   source가 실제 발행한 normalized typed fact·absence·gap·correction·conflict 원장

2. ObservationFrameJournal
   CaptureRequest/Plan, generation, cutoff, expected slot, selected publication refs, seal proof

3. RecoveryJournal
   recovery intent·lease·attempt·quota·verification·terminal proof

4. LatestOperationalProjection
   watch/reducer가 읽는 심볼별 current snapshot·health view

5. AnalyticalProjection
   flow/macro/GEX/dashboard/denominator 등 특정 query용 파생 테이블

6. QuarantineStore
   schema-unknown·same-coordinate divergent·integrity-failed payload와 조사 상태
```

1~3은 권위 journal이고 append-only다. 4~5는 journal에서 rebuild 가능한 projection이며 손실·삭제·재생성해도
market truth나 판단 증거가 바뀌지 않아야 한다. 6은 정상 canonical candidate와 물리·논리적으로 격리하되
원 response ref·reason·digest를 보존한다.

`SymbolSnapshot`은 1의 여러 publication ref를 묶은 typed symbol publication이고,
`ObservationFrame`은 2의 ref manifest다. snapshot 전체 payload를 dashboard row에 복사하거나 Frame이 raw body를
직접 소유하지 않는다. raw wire bytes는 source protocol상 검증·codec migration에 필요한 family만 bounded blob로
보존하고, canonical normalized publication은 raw digest·codec version·blob ref 또는 명시적 `NOT_RETAINED` 사유를
가진다. raw 미보존 상태를 payload가 없었던 것으로 표현하지 않는다.

### 13.3 append identity·collision·transaction

idempotency key와 logical coordinate를 분리한다.

```text
payload_digest = hash(canonical fact value/content)                # receive metadata 제외
publication_digest = hash(payload_digest + source/receive/available/provenance envelope)
publication_id = content-addressed publication_digest

LogicalCoordinateKey
  semantic subject + source authority + source revision/epoch + event/interval/sequence coordinate
```

같은 `publication_id` 재삽입만 exact replay no-op다. 같은 logical coordinate·source revision에 같은
`payload_digest`가 다른 receive/available time으로 재수신되면 별도 delivery publication이지만 content duplicate로
연결하며 conflict가 아니다. 같은 authority coordinate에 다른 `payload_digest`가 생길 때만
`PUBLICATION_CONFLICT`로 양쪽 ref를 quarantine한다. correction은 동일 coordinate overwrite가 아니라
D01-05D의 immutable supersession edge다.

나중 conflict가 발견돼도 과거 sealed Frame을 수정하지 않는다. conflict 발견 시각을 `available_at`으로 가진
immutable `PublicationValidityEvent`를 append한다. 그 시각 이전 PIT view는 당시 알 수 있었던 publication과
validity를 그대로 재현하고, 그 시각 이후 resolver는 conflict set을 보고 readiness를 낮춘다. 따라서 과거
Frame은 재현 가능성을 유지하지만, 새 Analysis가 같은 ref를 정상 current truth로 선택할 수는 없다.

canonical append transaction은 최소한 다음을 함께 commit한다.

```text
publication envelope + payload/blob ref
+ logical-coordinate index
+ gap/correction/conflict edge
+ projection outbox item
+ append sequence/checksum
```

projection DB에 동시에 쓰는 분산 transaction을 만들지 않는다. canonical journal transaction의 durable outbox는
at-least-once로 delivery한다. projector는 자기 DB transaction 안에서 projection mutation과
`(projection_id, reducer_version, source_append_sequence, source_publication_id)` unique apply-ledger/checkpoint를
함께 commit한다. 동일 reducer version의 재전달은 idempotent no-op이고 reducer version 변경은 새 projection
generation rebuild를 요구한다. 이 원자 apply가 있을 때만 projection state에 exactly-once effect를 주장한다.
projection write가 실패하면 canonical publication은 잃지 않고 lag fact를 발행한다. 반대로 projection row가
있다는 이유만으로 canonical append가 성공했다고 추정하지 않는다.

Frame seal은 참조한 publication이 모두 canonical journal에 존재하고 digest·cutoff·generation 검증을 통과한 뒤
commit한다. Frame row와 ref rows·completeness·seal proof는 같은 transaction이다. seal 후 ref set을 추가·삭제하지
않고 correction은 새 Frame/Analysis에서만 선택된다.

### 13.4 schema·codec evolution

nullable `ALTER TABLE`만으로 semantic evolution을 완료했다고 보지 않는다. 각 journal record는 다음 version을
분리한다.

```text
source_schema_version
canonical_codec_version
fact_contract_version
normalization_recipe_version
storage_envelope_version
```

새 reader는 구 record를 typed object로 decode하는 explicit migration codec을 제공하거나 `UNSUPPORTED_VERSION`을
반환한다. 현재 schema로 silent default를 채우지 않는다. migration은 원 record를 rewrite하지 않고 migrated
representation과 source ref·migration code digest를 발행한다. codec replay golden vector는 과거 주요 version을
계속 보존한다.

schema major drift는 automatic optional field로 흡수하지 않는다. unknown source payload는 quarantine되고,
catalog·codec·consumer manifest가 함께 갱신된 뒤 새 version으로만 canonical admission한다.

### 13.5 retention은 consumer horizon이 아니라 evidence closure로 계산

dashboard가 최근 3일만 본다는 이유로 canonical observation을 3일 뒤 삭제하지 않는다. retention class는
다음 의무의 최댓값으로 계산한다.

```text
RetentionObligation
├─ active consumer lookback + correction lateness
├─ open scenario/order/position/manage dependency
├─ decision/effect/learning evidence reference
├─ replay/counterfactual campaign pin
├─ incident/quarantine/recovery investigation hold
├─ schema/codec migration support window
└─ backup/archive verification requirement
```

projection은 자기 query horizon과 rebuild checkpoint에 따라 짧게 유지할 수 있다. canonical journal은
decision/effect/learning record가 publication을 참조하는 동안 최소한 content-addressed evidence closure를
hot 또는 archive tier에 보존한다. open position·unsettled effect·pending recovery가 참조하는 evidence는 prune
금지다.

```text
HOT       current runtime/recent replay direct read
WARM      compressed immutable segment, indexed restore
ARCHIVED  checksummed bundle + manifest + tested restore path
PRUNABLE  모든 obligation 해제 + archive/backup proof 또는 명시 정책 통과
```

archive 성공은 파일 생성이 아니라 segment row count·Merkle/checksum·first/last sequence·schema manifest·
restore probe를 통과해야 한다. prune은 대상 segment와 obligation closure를 snapshot한 `RetentionDecision`을 먼저
commit한 후 수행하며, 삭제 결과·WAL/checkpoint/파일 크기·남은 oldest coordinate를 proof로 남긴다. wall-clock
DELETE가 source journal의 유일 이력이 되지 않는다.

retention·rotation·WAL checkpoint·archive segment 크기·disk reserve 수치는 데이터 성장률과 restore time을
D00-08B로 측정한 뒤 manifest에 확정한다. disk pressure가 나면 canonical evidence를 조용히 삭제하지 않고
optional projection 생성 중지→archive/compaction→신규 capture admission 제한 순으로 degrade하며, open effect
evidence와 recovery proof를 최후까지 보호한다. 01은 disk kill을 직접 조작하지 않고 failure fact를 발행한다.

retention obligation의 권위도 명시한다. scenario/order/position/effect/learning/replay/incident 각 owner는 자기
durable state를 생성·종료하는 transaction에서 `RetentionObligationDeclared/Released` outbox를 함께 기록한다.
00 `RetentionCoordinator`가 이 선언을 dependency closure로 줄이고, 10 infra가 cross-store
`RetentionObligationIndex`와 archive/prune executor를 소유한다. release는 단순 TTL 경과가 아니라 owner terminal
state ref·하류 reference scan·archive proof를 가진다.

cross-DB outbox는 원자 global snapshot이 아니므로 prune은 보수적으로 수행한다. 각 owner store의 journal
high-watermark를 pin하고 그 boundary까지 outbox가 index에 적용됐음을 증명한 뒤, 대상 segment와 겹치는 active
owner record를 직접 재검증한다. outbox gap·unknown owner·orphan ref가 하나라도 있으면 `HOLD_UNKNOWN`으로
보존한다. release event가 늦게 도착하는 것은 추가 보존만 만들며 조기 삭제를 만들지 않는다.

### 13.6 PIT read·snapshot isolation·correction view

모든 journal reader는 implicit current DB state가 아니라 명시적 upper bound를 받는다.

```text
PublicationReadBoundary
├─ max_available_at
├─ max_append_sequence or journal snapshot token
├─ allowed schema/codec versions
├─ correction policy version
└─ source/subject scope
```

query 도중 새 publication이나 correction이 들어와도 결과 집합이 바뀌지 않도록 read transaction 또는 immutable
segment snapshot을 사용한다. `event_at <= decision_at`만으로는 부족하며 `available_at <= cutoff`와 journal
snapshot bound를 함께 검사한다. 같은 semantic replay run의 page 1과 page 2가 서로 다른 DB revision을 읽지
않는다.

latest operational projection은 편의를 위한 current view다. historical PIT read, Frame reconstruction,
semantic replay가 이를 source authority로 조회하지 않는다. current projection의 payload digest·source append
sequence가 journal head와 맞지 않으면 stale projection으로 격리하고 journal에서 rebuild한다.

### 13.7 replay 등급별 입력과 정직한 완료 조건

D00-12의 4등급을 01에 다음처럼 적용한다.

| 등급 | 01 입력 | 완료 증명 |
|---|---|---|
| `CODEC_REPLAY` | 저장 envelope/blob + versioned codec | 동일 typed publication·digest 또는 명시 migration identity |
| `STATE_REPLAY` | canonical publications + correction/gap/recovery journal + checkpoint | latest/analytical projection checkpoint·digest parity |
| `SEMANTIC_REPLAY` | PIT Frame + AnalysisSnapshot + 당시 procedure/catalog/policy/recipe code | 동일 decision identity·byte-stable output·lookahead 0 |
| `COUNTERFACTUAL_REPLAY` | immutable baseline campaign + 선언된 intervention | intervention 외 evidence/code/cost identity 동일 |

summary row를 dataclass로 다시 읽는 것은 CODEC_REPLAY조차 canonical publication 기준으로는 미완일 수 있다.
latest registry를 재구축했다고 SEMANTIC_REPLAY가 되지 않는다. semantic replay는 당시 available-time과 correction
visibility, source selection proof, analysis procedure digest까지 복원해야 한다.

counterfactual은 baseline journal을 수정하지 않고 별도 campaign namespace와 causal intervention manifest를
가진다. 결과는 09 proposal evidence일 뿐 live policy·roster·parameter를 직접 변경하지 않는다. replay output이
production projection에 섞이지 않도록 store namespace·RunGrant·publication origin을 구조적으로 분리한다.

### 13.8 backup·restore·corruption 경계

SQLite 파일 복사 하나를 backup 완료로 보지 않는다. WAL 포함 coherent snapshot 또는 SQLite backup API로
checkpoint를 만들고, journal sequence/checksum manifest와 archive bundle을 함께 보존한다. restore는 빈 경로에
복원한 뒤 integrity check, schema/codec load, append-chain continuity, Frame ref closure, projection rebuild를
검증한다.

canonical corruption이 발견되면 해당 segment를 read-only quarantine하고 verified backup/archive에서 새
generation으로 복원한다. checksum을 재계산해 기존 expected 값에 맞추거나 손상 row를 삭제해 정상처럼 만들지
않는다. projection corruption은 canonical journal에서 폐기·재구축할 수 있고, 이 차이가 두 저장면을 분리하는
이유다.

| ID | 결정 | 상태 |
|---|---|---|
| D01-06A1 | canonical source/frame/recovery journal과 latest/analytical projection 분리 | DECIDED |
| D01-06A2 | 현행 observation/flow/macro/GEX store는 projection이며 canonical replay 원장 아님 | DECIDED |
| D01-06A3 | content와 delivery digest 분리; authority-coordinate payload 충돌만 quarantine | DECIDED |
| D01-06A4 | conflict는 available-time validity event이며 과거 sealed Frame을 소급 수정하지 않음 | DECIDED |
| D01-06A5 | canonical append와 conflict/correction edge·projection outbox를 한 transaction에 commit | DECIDED |
| D01-06A6 | outbox는 at-least-once, projector mutation+unique apply-ledger를 한 transaction에 commit | DECIDED |
| D01-06A7 | Frame ref·completeness·seal proof를 동일 transaction에 저장하고 seal 후 불변 | DECIDED |
| D01-06A8 | source/schema/codec/fact/recipe/storage version을 분리하고 silent default migration 금지 | DECIDED |
| D01-06A9 | retention을 consumer lookback이 아닌 open dependency·evidence·replay·incident closure로 계산 | DECIDED |
| D01-06A10 | owner transaction의 obligation outbox→00 reduction→10 index/prune 소유권 사용 | DECIDED |
| D01-06A11 | cross-store high-watermark·owner direct recheck·unknown hold 전 prune 금지 | DECIDED |
| D01-06A12 | archive checksum·manifest·restore probe 전 canonical prune 금지 | DECIDED |
| D01-06A13 | 모든 historical read에 available-time·append-sequence·correction policy bound 요구 | DECIDED |
| D01-06A14 | latest projection을 historical PIT/replay source authority로 사용 금지 | DECIDED |
| D01-06A15 | CODEC/STATE/SEMANTIC/COUNTERFACTUAL replay 완료 조건을 분리 | DECIDED |
| D01-06A16 | replay namespace가 production projection·RunGrant에 publish하지 못하도록 격리 | DECIDED |
| D01-06A17 | backup은 WAL-coherent snapshot+chain manifest, restore는 ref closure·projection rebuild까지 검증 | DECIDED |
| D01-06A18 | retention·rotation·checkpoint·archive·disk 수치는 D00-08B 측정 후 manifest 확정 | DECIDED |

`D01-06` 비교 설계안은 독립검수 뒤 대표님이 2026-07-30 승인했다. 다음 토론은
`D01-07 — worker failure fact·capability dependency`다. D01-07은 D01-05E의 recovery-worker 계약을 재논의하지
않고 재사용하며, 01 worker/source의 failure·progress fact와 dependency clause를 정의해 00이 소유하는 lifecycle,
capability reduction, authority reducer 계약에 통합한다.

## 14. D01-07 — worker failure fact·capability dependency

### 14.1 현행 worker topology와 확인된 결함

현행 `AppWorkerGroup`의 실제 cadenced loop는 `scan/watch/entry/exit/manage/kill/clock/calibration/exit_review/
graduation_proof` 10개이고, credentialed macro collector가 구성되면 `macro`가 추가된다. 반면 module docstring은
six loops, class docstring은 five loops로 남아 있어 worker catalog 자체가 코드 tuple 외에는 권위가 아니다.

```text
TaskSupervisor가 직접 supervise하는 loop
  scan / watch / entry / exit / manage / kill
  clock / calibration / exit_review / graduation_proof / optional macro

supervisor 밖 sidecar
  ForceOrderCollector daemon thread + 자체 reconnect
  Telegram command desk thread
  Telegram notifier drain thread
  default executor jobs + single-thread reducer executor
```

검증 근거는 다음과 같다.

| 현행 사실 | 코드 근거 |
|---|---|
| tick exception/timeout을 loop 내부에서 흡수 | `app/loops.py:64-79` |
| supervisor는 coroutine exit/cancel/raise 뒤 restart/GIVEN_UP 처리 | `app/supervisor.py:150-196` |
| entry/exit/manage/kill이 단일 reducer lock·executor 공유 | `app/ticks.py:232-246`, `318-402` |
| optimistic account/store/fence health 상수 | `app/ticks.py:706-719` |
| worker lifecycle·직접 critical kill·LoopHealth-only 표면 | `app/worker_group.py:279-360` |
| runtime은 background worker death가 아니라 shutdown event만 대기 | `app/runtime.py:120-135` |
| ForceOrder bounded join 뒤 alive 결과 없음 | `observe/sources/binance_ws.py:186-192` |
| notifier close는 sentinel만 넣고 terminal join proof 없음 | `infra/notify.py:1217-1224` |

가장 큰 결함은 `critical=True`의 설명과 실제 failure propagation이 다르다는 점이다.
`CadencedLoop.run()`은 tick exception과 `wait_for` timeout을 모두 내부에서 catch해 counter만 올리고 다음 tick으로
계속 간다. 따라서 반복 tick 실패·timeout은 worker coroutine 종료가 아니며 `TaskSupervisor`의 restart,
`GIVEN_UP`, `on_critical_failure`에 도달하지 않는다. supervisor는 loop coroutine 자체가 raise·self-cancel·early
return할 때만 restart budget을 사용한다. 현재 테스트도 CadencedLoop의 exception 흡수와 raw crashing worker의
restart를 각각 검증할 뿐, 둘을 합성한 persistent tick-failure 경로는 검증하지 않는다.

`completed_ticks`도 useful progress가 아니다.

- scan은 모든 심볼 실패·deadline skip·부분 denominator를 report한 뒤 정상 return할 수 있다.
- exit는 `position_errors`·gap defer가 있어도 warning만 남기고 정상 return한다.
- clock refresh·calibration hygiene·record-only lane은 내부 실패를 fail-soft 처리하거나 unwired no-op으로 return할
  수 있다.
- `run_in_executor()` timeout은 async future만 cancel하고 이미 실행 중인 thread를 멈추지 않는다. single reducer
  executor가 막히면 entry/exit/manage/kill이 뒤에 쌓여 각각 timeout될 수 있다.

그런데 외부 `loop_health()`는 LoopHealth counter만 내보내고 supervisor의 `WorkerState/GIVEN_UP/restart count`를
노출하지 않는다. `RuntimeController.health()`도 boot 때 결정된 phase·mode·stop reason뿐이며 background
supervisor task가 죽어도 `run_forever()`는 shutdown event만 기다린다. non-critical worker가 GIVEN_UP하면 callback도
없고 운영 표면에서 유실된다.

현재 critical callback은 restart budget 소진 뒤 worker name으로 durable kill을 직접 trip한다. 이는 D00-12와
D01-05E의 `failure fact → dependency resolver → RuntimeConstraint` 계약, 그리고 worker가 capability/kill을 직접
변경하지 않는다는 경계와 충돌한다. callback 자체의 durable write가 실패하면 한 `_supervise` task의 예외가
supervisor gather를 깨고 다른 worker까지 cancel할 수 있으나, 이 background supervisor failure 역시 runtime
phase로 연결되지 않는다.

### 14.2 `critical: bool`을 WorkerManifest로 대체

고정 critical/non-critical 이분법은 폐기하고 composition 시 검증되는 immutable manifest를 사용한다.

```text
WorkerManifest
├─ worker_id / worker_type / implementation version
├─ owner layer / use-case identity
├─ produced obligation IDs / progress spec refs
├─ consumed dependency IDs / readiness requirements
├─ side-effect class / resource pool
├─ start prerequisites / shutdown dependencies
├─ failure classification policy
├─ restart policy ref / no-restart failure classes
├─ capability impact template
└─ manifest digest
```

`worker_type`은 최소 다음을 구분한다.

```text
CAPTURE_PRODUCER       public market fact/source producer
DECISION_COORDINATOR  scan/watch/entry use case
EFFECT_REDUCER        entry/exit/manage durable effect mutation lane
KILL_FACT_PRODUCER    measured health·financial·manual·recovery fact lane
PROTECTION_WORKER     protective evaluation/rearm/reduce service
LEARNING_PROJECTOR    calibration/review/graduation
OPERATIONAL_PROJECTOR dashboard/health/projection
OPERATOR_CHANNEL      telegram command/notification delivery
RUNTIME_AUTHORITY_REDUCER  failure reduction·constraint publication·shutdown request
```

criticality는 worker 이름의 상수가 아니라 다음 함수다.

```text
criticality = f(
  currently required RuntimeCapability,
  open exposure / pending effect / active scenario,
  last-good progress proof validity,
  alternate producer or service availability,
  dependency manifest consequence
)
```

예를 들어 macro·force-order producer는 자신을 요구하지 않는 consumer에는 영향이 없지만, 해당 fact를 REQUIRED로
선언한 analysis에는 readiness를 낮춘다. exit/protection service는 flat 상태보다 open exposure가 있을 때 더 높은
긴급도를 가진다. Telegram notifier failure는 거래 capability나 로컬 조회 권한 `ADMIN_READ`를 바꾸지 않고
별도 `OperatorChannelHealth/DeliveryCapability`만 낮춘다. 이 차이를 하나의 `critical=False`로 뭉개지 않는다.

sidecar도 `WorkerCatalog` 밖에 둘 수 없다. ForceOrder/Telegram/notifier thread는 동일 manifest와 lifecycle
identity를 가지고 `RUNTIME_AUTHORITY_REDUCER`에 pulse·terminal fact를 제공한다. executor는 worker로 가장하지
않고 별도 `ResourcePoolCatalog`에 등록한다. 두 catalog는 resource-pool ref로 연결하며 executor는 queue depth,
oldest age, running/orphan task, admission class, reserved capacity, shutdown proof를 제공한다.

### 14.3 alive pulse·tick outcome·useful progress proof 분리

```text
WorkerPulse
  process/thread/event-loop owner가 응답하는가

TickOutcome
  한 tick coroutine이 success/error/timeout/cancel 중 무엇으로 끝났는가

WorkerProgressProof
  해당 worker가 선언한 domain obligation을 실제로 어디까지 전진시켰는가
```

`WorkerPulse`나 completed tick만으로 건강을 주장하지 않는다.

```text
WorkerProgressProof
├─ grant_id/generation / runtime_attempt_id / boot_id
├─ worker_instance_id / worker_attempt_id / tick_id
├─ proof_sequence / prior_proof_digest
├─ evaluated_at / progress deadline / manifest ref
├─ input dependency revision vector
├─ expected obligation denominator
├─ completed/deferred/failed/superseded obligation set
├─ last verified input/output coordinates
├─ publication/frame/decision/effect refs
├─ completeness/coverage/backlog/oldest-age
├─ in-flight + executor orphan/fence state
└─ proof digest
```

no-work tick도 증명 가능해야 한다. 입력 queue가 정말 비었는지, open position·eligible scenario·expected symbol이
0이었는지 authoritative denominator ref를 남기지 않으면 “아무것도 안 함”과 “읽지 못함”을 구분할 수 없다.

worker별 최소 useful progress coordinate는 다음과 같다.

| Worker | useful progress proof |
|---|---|
| scan | expected symbol/cell denominator, admitted publication, sealed Frame, deadline/late counts |
| watch | eligible scenario/leg denominator, evaluated revision, transition/intent/defer refs |
| entry | durable outbox high-watermark, claims/denials/effects, unresolved oldest item |
| exit | open protective-position denominator, evaluated candle window, close/defer/error + protection state |
| manage | eligible open-position denominator, fact lattice revision, effect/defer/no-op proof |
| kill/control | health revision, dependency vector, constraint/authority transition or verified stable result |
| clock | calibration measurement/uncertainty/valid-until, not refresh coroutine return |
| calibration/review/graduation | input checkpoint, processed/failed denominator, output proposal/projection checkpoint |
| macro/forceOrder | source publication/coverage epoch/gap coordinate; connection alone는 불충분 |
| operator channel | accepted/delivered/failed command or notification ledger coordinate |

progress TTL·deadline은 cadence 배수 예시로 임의 결정하지 않고 WorkerManifest의 obligation cadence, downstream
freshness, backlog service-level과 D00-08B 측정 근거로 확정한다.

### 14.4 WorkerFailureFact와 causal incident

```text
WorkerFailureFact extends LayerFailureFact
├─ fact_id / incident_id
├─ producer_layer / producer_component / failure_code / fact_scope
├─ dependency_keys / evidence_refs / retry_class / severity_class
├─ first_seen_at / last_seen_at
├─ grant_id/generation / runtime_attempt_id / boot_id
├─ worker_instance_id / worker_attempt_id / tick_id
├─ failure kind
├─ affected obligation IDs / dependency scope
├─ last-good progress proof ref
├─ current input dependency vector
├─ in-flight work / fence / orphan disposition
├─ error type + bounded sanitized evidence
├─ recovery intent/proof ref if applicable
└─ fact digest
```

즉 worker 전용 필드는 공통 `LayerFailureFact`를 대체하지 않고 확장한다. 00이 요구하는 공통 failure envelope를
그대로 journal·resolver 입력으로 사용해야 다른 layer failure와 같은 reducer에서 합성할 수 있다.

```text
FailureKind
├─ PROCESS_OR_TASK_CRASH
├─ PREMATURE_EXIT / SELF_CANCEL
├─ TICK_EXCEPTION / TICK_TIMEOUT
├─ PROGRESS_STALL / PARTIAL_PROGRESS
├─ SEMANTIC_INVALID_OUTPUT
├─ DEPENDENCY_UNAVAILABLE
├─ BACKLOG_OR_RESOURCE_SATURATION
├─ FENCE_OR_OWNERSHIP_LOST
├─ INVARIANT_OR_SCHEMA_BREACH
└─ SHUTDOWN_OR_QUIESCENCE_FAILURE
```

같은 upstream source outage 때문에 scan·watch·entry가 연쇄 실패해도 worker별 별도 root incident로 세지 않는다.
dependency revision과 prior failure ref로 causal graph를 만들고, root incident에 영향받은 obligation/capability를
붙인다. 반대로 같은 exception string이라는 이유만으로 서로 다른 source·run·position failure를 합치지 않는다.

exception 원문·payload·credential을 journal에 무제한 저장하지 않는다. typed reason code, bounded sanitized summary,
stack/code artifact digest와 local secure diagnostic ref를 분리한다.

### 14.5 typed dependency graph와 capability reduction

composition은 worker 이름 목록이 아니라 obligation graph를 만든다.

```text
Worker → ProducedObligation → DependencyClause → ConsumerUseCase → RuntimeCapability
       ← proof-validity predicate ← last-good policy / alternate producer group
```

각 `DependencyClause`는 `subject_scope`(run/account/symbol/position/scenario), 결합 방식(`ALL|ANY|K_OF_N`),
versioned `member_set_id`와 `k`, alternate group, activation predicate(`always|flat|open_exposure|pending_effect`),
required producer roles, proof-validity predicate, 불충족 consequence를 가진다. `k`는 해당 version의 member set
범위에서 검증하며 manifest 변경 시 옛 closure를 재사용하지 않는다. 이름만 같은 worker 하나가 살아 있다는
사실은 closure가 아니다.

capability vocabulary는 D00-03을 재사용한다.

```text
OBSERVE / SCAN / WATCH
NEW_RISK / ADD_RISK
REDUCE / PROTECT / RECONCILE
LEARNING_CAPTURE / ADMIN_READ
```

00 `DependencyResolver`가 WorkerProgressProof·FailureFact·현재 exposure·last-good validity를 하나의 revision에서
줄여 `RuntimeConstraint`를 만든다. worker나 외부 process supervisor가 직접 kill·entry flag를 변경하지 않는다.
fail-closed constraint를 durable authority에 적용하는 내부 주체는 worker group과 별도 failure domain의
`RUNTIME_AUTHORITY_REDUCER`다. D00-11의 외부 `Control Supervisor`는 proof reader와 process lifecycle만 소유하며
trading DB·kill·effect·position을 수정하지 않는다.

durable kill은 RuntimeConstraint와 합치지 않는다. mutation 경계는
`KillFactProducer → KillAuthorityReducer → DurableKillAuthority → RUNTIME_AUTHORITY_REDUCER input`이다.
kill worker는 measured health/financial/manual/recovery fact만 생산하고 `KillAuthorityReducer` 하나가 reason별
trip/clear·release rule을 적용한다. worker-failure constraint를 kill reason으로 변환하거나 manual/financial kill을
RuntimeConstraint 회복으로 clear하지 않는다. effect worker catalog의 `kill` 표기는 이 fact-producer lane을 뜻하며
durable mutation owner를 뜻하지 않는다.

| Failure scope | capability consequence proposal |
|---|---|
| core scan observation proof 만료 | `NEW_RISK/ADD_RISK/WATCH` deny; valid independent protection evidence는 유지 |
| watch progress 만료 | 새 intent 생성 deny; 기존 position `REDUCE/PROTECT` 유지 |
| entry dispatcher failure | `NEW_RISK/ADD_RISK` deny; exit/manage/kill 유지 |
| exit/protection service failure + open exposure | `NEW_RISK/ADD_RISK` deny, alternate protection/reduce lane 확인, 즉시 operator escalation |
| manage failure | 신규 add deny; independent bracket exit/kill/reconcile 유지 |
| kill/health reducer failure | `NEW_RISK/ADD_RISK` fail-closed deny; 기존 protection/reduce service 유지 |
| clock integrity proof 만료 | 해당 시간 의존 analysis/capture deny; 시간 비의존 admin read만 유지 |
| calibration/review/graduation failure | learning/projection capability만 degrade; 거래 판단 변경 없음 |
| macro/forceOrder source failure | 해당 fact requirement를 가진 consumer readiness만 degrade |
| Telegram/notifier failure | 별도 `OperatorChannelHealth.delivery_status` projection degrade; `ADMIN_READ`와 RuntimeCapability 변경 없음 |

`NEW_RISK`는 entry worker 하나만 살아 있다고 허용하지 않는다. 새 position을 연 뒤 필요한 protection/exit/kill/
reconcile minimum service set의 progress proof도 유효해야 한다. 반대로 optional enrichment 하나의 failure로
독립적인 protection을 차단하지 않는다.

last-good proof는 worker 재시작 시 새 timestamp로 갱신하지 않는다. 원 freshness·coverage·fence를 그대로
평가하고 만료된 capability만 deny한다. fence/ownership loss, invariant/schema breach, semantic invalidity,
conflicting authority가 원인이면 last-good fallback 자체를 금지한다. capability 복구는 새 verified progress
proof와 dependency revision closure 뒤에만 허용한다. 복구 proof는 현행 `HealthSnapshot`의
`account_known=True/store_healthy=True/owner_fenced=True` 하드코딩을 사용할 수 없고, 실제 account/store/fence
producer provenance를 가져야 한다. `UNKNOWN/UNMEASURED`는 restore proof가 아니다.

### 14.6 failure detection·restart·escalation 순서

restart는 capability 판단과 분리된 lifecycle action이다.

```text
1. failure/stall/timeout 감지
2. immutable WorkerFailureFact append
3. RUNTIME_AUTHORITY_REDUCER가 scoped constraint 계산·권위 transaction에 게시
4. claim path가 새 constraint revision을 확인하고 in-flight work fence/terminalize
5. failure kind가 restartable이면 bounded restart
6. 새 instance가 boot closure + useful progress proof 생성
7. resolver가 해당 capability를 slow-restore
```

현행처럼 restart budget 소진 때까지 capability를 유지하지 않는다. 첫 failure라도 required proof가 사라졌으면
즉시 해당 capability를 deny한다. 반대로 recoverable tick exception 하나가 발생했어도 last-good proof가 아직
유효하면 범위 내 capability를 유지할 수 있지만 failure와 감소한 headroom을 숨기지 않는다.

`CadencedLoop`는 실패를 무조건 흡수하는 최종 owner가 아니다. tick outcome을 `RUNTIME_AUTHORITY_REDUCER`에 제출하고,
manifest의 consecutive/elapsed/no-progress 조건을 만족하면 현재 worker attempt를 terminal failure로 올려
supervisor restart 경로에 편입한다.

executor admission은 D00의 `P0 authority/reconcile → P1 protective exit → P2 reduce → P3 NEW/ADD` 순서를 보존한다.
비선점 sync workload는 P0/P1 reserved execution capacity를 예외 없이 의무화하고 그 안에서 priority admission을
적용한다. 측정된 P3 실행시간은 hang의 hard upper bound가 아니므로 reserved capacity 면제 근거가 될 수 없다.
P0/P1 work가 pending·orphan이면 P3 admission을 금지한다. timeout된 capture
work의 관측 publish에는 D01-05C `CaptureGenerationToken`을 쓰지만 이것은 effect
ownership fence가 아니다. timeout된 effect work는 effect claim, owner lease, position/effect version token을
durable commit에서 검증해 late result를 거부한다. bounded grace 뒤에도 thread가 남으면
`ORPHANED_EFFECT_EXECUTOR/FORCED_UNCLEAN`으로 봉인하고 process 종료를 요청한다. old owner token 폐기만으로
재기동을 허용하지 않으며, D00-11이 이전 process의 확실한 부재와 실제 flock 획득 가능성을 확인한 뒤에만 새
attempt를 `RECOVERY_ONLY`로 시작한다. 종료 불가·identity 불명은 자동 재기동하지 않고 operator escalation한다.
그동안 신규위험은 deny하고 독립·idempotent protection continuity를 유지하며 같은 effect를 중복 시작하지 않는다.

restartable 여부는 failure kind로 결정한다.

- transient dependency failure는 source recovery(D01-05E)와 proof 대기이지 worker crash-loop가 아니다.
- schema/invariant/conflict는 같은 code restart로 치유되지 않으므로 quarantine·constraint 유지다.
- process/task crash·corrupted local accumulator는 새 instance/epoch restart 후보이다.
- fence/ownership loss는 lease reacquire·reconcile proof 전 effect worker restart만으로 복구되지 않는다.

in-process worker restart budget은 `(failure_domain, manifest_version, grant_generation, runtime_attempt_id,
boot_id)`에 묶는다. D00-11의 cross-process restart ledger/budget과 합치거나 process restart 때 초기화하지 않는다.
backoff reset은 coroutine start나 한 번의 return이 아니라 minimum useful-progress window 통과 후에만 허용한다.
`GIVEN_UP`도 직접 kill하지 않고 terminal WorkerFailureFact를 발행한다.

### 14.7 RuntimeAuthorityReducer self-failure와 외부 Control Supervisor pulse

failure journal이나 DependencyResolver 자신이 죽는 경우를 worker graph가 자기 힘으로만 판정할 수는 없다.
`RUNTIME_AUTHORITY_REDUCER`는 거래 worker와 다른 minimal execution/failure domain에 두고 다음을 제공한다.

```text
ControlHealthProof
├─ expected worker outcome sequence / durable append ack sequence
├─ last reduced failure/progress sequence
├─ last constraint publication sequence
├─ durable authority read/write proof
├─ control pulse valid-until
└─ shutdown-request channel state
```

각 worker outcome은 monotonic sequence를 먼저 발급하고 durable append acknowledgment를 받는다. reducer는
`expected_outcome_sequence == append_ack_sequence == consumed_sequence`의 연속 closure만 publish한다. append 실패,
gap, 중복, 역순이면 별도 in-memory fatal ingress로 control pulse를 즉시 무효화하고 NEW/ADD claim의 독립 검사가
stale ALLOW를 거부한다. journal 성공을 이 fail-closed 전달의 전제조건으로 두지 않는다.

root fail-closed 집행은 reducer 자기 출력에 다시 의존하지 않는다. 모든 NEW/ADD effect claim transaction이 독립
clock으로 `ControlHealthProof.valid_until`, decision/proof sequence, authority-write proof, 현재 durable constraint
revision을 직접 검증한다. 하나라도 없거나 stale·불연속이면 기존 ALLOW row가 남아 있어도 claim을 거부한다.

process 전체 hang·event-loop death·control pulse 만료는 D00-11의 외부 `Control Supervisor`가 감지한다. 이 경우
같은 grant 아래라도 반드시 새 `RuntimeAttempt/boot_id`의 `RECOVERY_ONLY`로 시작하며 정상 mode 자동복귀는 하지
않는다. persistent `GIVEN_UP`은 grant suspend와 operator approval을 요구한다. 외부 supervisor는 방향·주문·
position mutation을 직접 결정하지 않는다.

control failure에서 durable failure fact를 쓸 수 없으면 absence 자체가 증거다. external pulse와 마지막 durable
sequence의 만료로 판정하며, 복구 뒤 누락 구간을 `UNKNOWN_CONTROL_INTERVAL`로 남기고 정상으로 소급 채우지 않는다.

### 14.8 startup·shutdown dependency order

composition 시 다음을 fail-closed 검증한다.

- 모든 required RuntimeCapability에 producer obligation path가 존재한다.
- dependency cycle은 explicit barrier protocol이 없으면 거부한다.
- 하나의 effect obligation에 복수 mutation owner가 없다.
- sidecar와 내부 authority reducer가 `WorkerCatalog`, executor가 `ResourcePoolCatalog` 밖에 남지 않는다.
- flat/open exposure 각각의 minimum service set이 닫혀 있다.

startup은 고정 선형 barrier가 아니라 dependency DAG readiness로 진행한다. storage/ownership/runtime authority
reducer가 root이고, 각 worker는 자기 activated `DependencyClause`만 닫히면 시작한다. 따라서 open-exposure
`RECOVERY_ONLY`에서는 optional projection/decision failure가 protection 시작을 막지 않으며, NEW/ADD producer는
future protection service set까지 닫히기 전 시작할 수 없다.

shutdown은 신규 risk admission close → cycle/recovery generation close → decision drain → effect/protection
quiescence → journal/projection checkpoint → sidecar/executor join → lease release 순이다. 각 sidecar는
`accepting=false`, pending queue disposition, bounded join result, terminal state를 `ShutdownProof`에 남긴다. join
실패는 성공으로 숨기지 않고 `FORCED_UNCLEAN`이다. reverse dependency라고
해서 보호 service를 open exposure가 남은 상태에서 먼저 끄지 않는다. open position이 있으면 protection handoff
또는 recovery-only terminal proof가 필수다. D01-05E의 recovery lease·queue shutdown 계약과 D00-11의
ShutdownProof를 참조하고 재정의하지 않는다.

### 14.9 acceptance fault matrix

D01-09의 전체 acceptance harness에 최소 다음 fault를 포함한다.

| Fault injection | 필수 증명 |
|---|---|
| D01-07F01 repeated caught tick exception | loop counter가 아니라 FailureFact→scoped deny→bounded restart |
| D01-07F02 repeated tick timeout | capture/effect fence 축 분리, orphan executor 격리, no overlapping effect work |
| D01-07F03 partial scan/exit report | completed tick과 useful progress 차이·정확한 denominator |
| D01-07F04 worker early return/self-cancel | supervisor attempt transition·terminal fact |
| D01-07F05 critical callback/failure journal write failure | outcome→append ack→consumed sequence gap·fatal ingress→claim fail-closed |
| D01-07F06 restart without progress | capability 미복구·budget reset 금지 |
| D01-07F07 ForceOrder/Telegram/notifier sidecar death | manifest별 scoped degradation·직접 trading kill 금지 |
| D01-07F08 sidecar hung join / pending notification queue | accepting close·bounded join·queue disposition·`FORCED_UNCLEAN` proof |
| D01-07F09 stale clock | temporal consumer만 deny, future evidence 0 |
| D01-07F10 flat vs open exposure | 동일 worker failure의 capability consequence 차이 |
| D01-07F11 `ALL/ANY/K_OF_N` alternate loss·conditional open exposure | subject별 closure와 정확한 scoped deny |
| D01-07F12 dependency cycle/missing producer | composition boot 거부 |
| D01-07F13 stale/duplicate/out-of-order progress proof | sequence/prior digest 거부·capability 미복구 |
| D01-07F14 failure fact append 뒤 constraint 전 crash | claim-time control TTL·sequence 검사로 stale ALLOW 거부 |
| D01-07F15 constraint 뒤 lifecycle action 전 crash | durable constraint 유지·새 attempt recovery-only |
| D01-07F16 manifest version change during restart | 이전 proof/budget로 새 manifest 복구 금지 |
| D01-07F17 partial startup rollback | 시작된 component 역순 quiescence·aborted-start proof |
| D01-07F18 old worker attempt proof on new boot | boot/attempt identity 불일치 거부 |
| D01-07F19 shutdown with in-flight executor | fence·drain·orphan·`FORCED_UNCLEAN`; 이전 process 부재+flock 전 restart 0 |
| D01-07F20 reducer/control self-failure | claim-time fail-closed·external pulse detection·recovery-only boot |
| D01-07F21 P0/P1 pending or orphan under P3 load | reserved capacity·priority admission·P3 starvation of protection 0 |
| D01-07F22 kill fact/reducer failure and manual kill | single KillAuthorityReducer owner·constraint restore의 kill clear 0 |

각 fault는 `detection → failure fact/absence → dependency reduction → directive/constraint → lifecycle action → verified
restore` 전 경로를 확인한다. exception log·worker restart·kill flag 하나만 확인한 테스트는 완료 증거가 아니다.

| ID | 제안 | 상태 |
|---|---|---|
| D01-07A1 | 고정 `critical: bool` 대신 immutable WorkerManifest·runtime dependency criticality 사용 | DECIDED |
| D01-07A2 | cadenced loop·sidecar는 WorkerCatalog, executor는 연결된 ResourcePoolCatalog에 등록 | DECIDED |
| D01-07A3 | alive pulse·tick outcome·useful progress proof를 분리 | DECIDED |
| D01-07A4 | no-work도 authoritative denominator가 있는 proof로 기록 | DECIDED |
| D01-07A5 | tick exception/timeout/progress stall을 공통 LayerFailureFact를 확장한 WorkerFailureFact로 승격 | DECIDED |
| D01-07A6 | related worker failures를 dependency revision 기반 causal incident로 결합 | DECIDED |
| D01-07A7 | typed DependencyClause가 subject·ALL/ANY/K_OF_N·조건·proof validity를 포함해 constraint 계산 | DECIDED |
| D01-07A8 | worker/외부 supervisor direct mutation 금지; RuntimeAuthorityReducer와 KillAuthorityReducer SSOT 분리 | DECIDED |
| D01-07A9 | NEW_RISK 허가는 future protection/exit/kill/reconcile minimum service proof도 요구 | DECIDED |
| D01-07A10 | first required-proof loss 시 즉시 scoped deny, restart budget 소진까지 허용 금지 | DECIDED |
| D01-07A11 | restart success는 새 useful progress proof로만 인정 | DECIDED |
| D01-07A12 | capture/effect fence 분리, P0/P1 reserved capacity, process-absence/flock 뒤 orphan recovery-only | DECIDED |
| D01-07A13 | claim이 control TTL/sequence를 독립 검증하고 process hang은 외부 D00-11 supervisor가 소유 | DECIDED |
| D01-07A14 | composition 시 missing producer·cycle·duplicate mutation owner·service-set closure 검증 | DECIDED |
| D01-07A15 | startup은 dependency-ready, shutdown은 exposure-aware quiescence proof 순서 | DECIDED |
| D01-07A16 | D01-05E recovery lifecycle을 재사용하고 worker restart와 source recovery를 이중화하지 않음 | DECIDED |

`D01-07`은 독립검수에서 신규 S0/S1 없음과 잔여 finding closure를 확인한 뒤 대표님이 2026-07-30 승인했다.
다음 토론은 `D01-08 — 완료 시 end-to-end 작동 방식`이다.

## 15. D01-08 — 완료 시 end-to-end 작동 방식

### 15.1 범위와 현재/완성 상태 구분

D01-08은 새 authority·phase·retry policy를 만드는 장이 아니다. D00과 D01-01~07에서 정의한 계약을 실제 시간축,
identity, durable handoff와 failure branch로 연결한다. 01은 observation fact와 provenance까지만 소유하며 02~09의
판단·mutation은 각 계층 권위를 참조한다.

현행과 완성 상태를 섞지 않는다.

| 축 | 현재 verified runtime | 완성 계약 |
|---|---|---|
| composition | `build_runtime()` 한 함수가 source/store/pipeline/worker/controller를 조립 (`app/bootstrap.py:431-984`) | manifest/catalog closure와 RunGrant 검증 뒤 typed composition |
| observation | symbol별 `build_symbol_frame` 뒤 latest registry·projection 직접 publish (`app/scan.py:738-775`) | canonical publication → generation gate → immutable ObservationFrame seal |
| downstream pin | `frame_id`가 levels/opinion/scenario로 전달되지만 watch/manage/exit는 latest view를 다시 읽음 | consumer decision마다 별도 PIT `AnalysisSnapshot` pin |
| runtime authority | boot 때 RUNNING/DEGRADED를 정하고 dynamic capability reducer 없음 (`app/runtime.py:70-97`, `178-183`) | coherent `RuntimeDecision`과 claim-time current authority 검증 |
| recovery | scan inline retry, ForceOrder reconnect, exit gap backfill로 분산 | 00 RecoveryCoordinator + D01-05E intent/lease/budget/proof |
| shutdown | worker stop → store close → lease release, executor `wait=False` (`app/runtime.py:156-220`, `app/ticks.py:427-429`) | admission close→quiescence→ShutdownProof→lease/flock release |
| E2E test | smoke가 manual tick·private pipeline·direct execution 기록을 사용 (`tests/auto_trade/app/test_shadow_e2e_smoke.py:1-19`, `307-489`) | 실제 production composition의 정상·실패·restart·shutdown 종단 harness |

따라서 아래 서사는 **target operational contract**다. 현행 코드가 이미 이렇게 동작한다는 설명이 아니다.

### 15.2 identity spine과 비동기 handoff

완성 시스템의 join spine은 다음과 같다.

```text
RunGrant(grant_id, generation)
  → RuntimeAttempt / BootManifest(boot_id)
    → CycleEnvelope / CaptureGenerationToken
      → SourcePublication
        → SymbolSnapshot / MarketContext publication
          → ObservationFrame(frame_id, knowledge_cutoff)
            → consumer-specific AnalysisSnapshot
              → LevelBook
                → StrategyOpinion(CANDIDATE|ABSTAIN)
                  → Scenario + ThesisPlan
                    → EntryEvent / quantity-free EntryIntent
                      → RiskDecision + RiskReservation(reservation_id/version) + EffectClaimRequirements
                        → ClaimObservation / Effect
                          → ExecutionObservation / PaperFill / ProtectionAggregate(protection_revision)
                            → ManageAnalysisSnapshot / ManageDecision / Effect
                              → immutable learning dataset / attribution / proposal
```

이것은 한 함수의 lockstep call chain이 아니다. scan·watch·entry·exit·manage·learning은 서로 다른 cadence에서
durable queue/ref와 revision으로 이어진다. 각 consumer는 자기 `decision_at`에 합법적으로 알 수 있던 evidence만
새 `AnalysisSnapshot`으로 pin한다. scenario birth Frame에 entry-time depth/event를 끼워 넣거나, entry snapshot을
manage 시점까지 current truth로 재사용하지 않는다.

identity 축도 혼용하지 않는다.

- `snapshot_id`: 한 symbol publication의 restart-stable content identity
- `frame_id`: 한 capture generation에서 seal된 revision manifest identity
- `analysis_id`: consumer·decision 시점의 selected evidence identity
- `scenario_id/thesis_id/intent_id/approval_id/effect_id/position_id`: 각 aggregate의 domain identity
- `local_revision`: 한 runtime/store 안의 CAS·ordering 축이며 content digest를 대신하지 않음

모든 evidence는 `available_at <= analysis.knowledge_cutoff`를 만족한다. latest projection은 live read convenience이며
과거 analysis/replay authority가 아니다.

### 15.3 boot와 composition closure

```text
1. RunGrant·typed settings·paper-only endpoint capability 검증
2. signal/fatal-event lifecycle wrapper 설치
3. singleton/flock acquire + grant generation 재검증
4. RuntimeAttempt·BootManifest identity 봉인
5. store schema/integrity와 endpoint allowlist 검증
6. WorkerCatalog·ResourcePoolCatalog·producer/consumer/codec manifest closure
7. 최소 kill/data/account/store/owner-fence authority fact load·validate
8. RECOVERY_ONLY에서 effect/position/protection/canonical journal reconcile
9. reconcile 결과를 포함해 authority fact와 constraints를 다시 reduce
10. dependency DAG에서 open-exposure protection minimum service 우선 시작
11. source/capture와 downstream worker를 activated clause별 start
12. first useful-progress proof·RuntimePulse·HealthProof 발행
13. RuntimeAuthorityReducer가 capability/directive 판정
14. proof 뒤 RUNNING/DEGRADED/RECOVERY_ONLY 공시와 startup notification
```

| 분기 | 결과 |
|---|---|
| grant 없음·만료·identity/config drift | boot admission 거부; worker·source 시작 0 |
| singleton/flock/fence 충돌 | 기존 owner를 추정 종료하지 않고 boot 거부 |
| store/schema/integrity/endpoint closure 실패 | 부분 시작 역순 cleanup, 신규위험 0 |
| UNKNOWN effect·open position·protection debt | `RECOVERY_ONLY`; PROTECT/REDUCE/RECONCILE만 proof 범위에서 허용 |
| reconcile 불수렴 | recovery blocker·directive 유지, 정상 mode 승격 금지 |
| startup SIGTERM/fatal/partial worker start | 동일 aborted-start cleanup과 `ShutdownProof` disposition |

현재 `bootstrap.py`의 일부 source/store construction과 public metadata fetch는 controller singleton acquire보다 앞서고
startup 알림도 first proof보다 앞선다 (`app/bootstrap.py:457-466`, `541-591`, `751-758`, `986-1002`). 이는 보존할
순서가 아니라 위 boot 계약으로 이동할 현행 gap이다.

### 15.4 observation capture·publication·Frame seal

```text
00 CaptureRequest + CycleEnvelope
  → 01 producer manifest·quota admission
  → allowlisted public source request/stream read
  → time·sequence·coverage·schema normalization
  → SourcePublication accept | absence | quarantine | conflict
  → canonical observation append + projection outbox
  → SymbolSnapshot / MarketContext publication
  → CaptureGeneration gate
  → timeout/deadline 시 generation을 먼저 close
  → admitted refs만 ObservationFrame에 seal
  → Frame completeness + progress proof publish
```

Frame은 `FULL/PARTIAL/UNUSABLE` intrinsic 상태를 갖지만 그 값 자체가 trading 허가가 아니다. consumer가 자기
requirement manifest로 REQUIRED/OPTIONAL/ENHANCING evidence를 선택한 뒤 `ConsumerDataReadiness`를 계산한다.

| 관측 사건 | durable 의미와 후속 |
|---|---|
| 정상 publication | canonical append 뒤 projection; generation OPEN일 때만 Frame 후보 |
| 한 심볼/source 실패 | 다른 symbol·이미 sealed Frame·active scenario를 삭제하지 않음 |
| deadline/timeout | generation EXPIRED/CANCELLED 후 PARTIAL/UNUSABLE seal; late publish 승격 금지 |
| sequence gap/disconnect | `GapFact`; 0·quiet·neutral로 대체하지 않음 |
| quota wait/retry exhaustion | admission/retry fact와 censored coverage 보존 |
| source time/clock unknown | future-safe quarantine 또는 UNUSABLE; local now로 위조 금지 |
| same identity divergent payload | conflict edge·quarantine; `INSERT OR IGNORE`로 소실 금지 |
| historical recovery 불가 | UNKNOWN/CENSORED terminal proof; 과거 Frame 소급 수정 금지 |

reconnect·HTTP 200·worker pulse는 recovery proof가 아니다. continuity·coverage·time integrity를 만족한 새 publication과
새 Frame에서만 consumer readiness를 복원한다.

### 15.5 consumer pin과 valid no-trade

00 `FrameResolver`는 Frame 전체를 무차별 전달하지 않고 consumer requirement에 따라 selected/omitted/denied
evidence와 이유를 고정한다.

```text
ObservationFrame
  → consumer requirement evaluation
  → AnalysisSnapshot(selected refs, omitted refs, readiness, cutoff)
  → 02 LevelBook
  → 03 StrategyOpinion(CANDIDATE | ABSTAIN)
  → 04 ScenarioCandidate | ScenarioRejection | ArbitrationLoss
```

정상적인 **effect 0**은 failure와 별도 결과다.

- Frame과 AnalysisSnapshot은 정상이나 전략이 `ABSTAIN`할 수 있다.
- candidate/scenario/intent denominator가 진짜 0일 수 있다.
- OPTIONAL/ENHANCING omission을 기록하고 REQUIRED readiness는 충족할 수 있다.
- invalidation·arbitration loss·watch defer·risk denial이 발생할 수 있다.
- authoritative denominator가 0인 no-work tick도 `WorkerProgressProof`를 남긴다.

각 경우 `frame/analysis/cell denominator/disposition/reason`은 남고 effect는 0이다. “신호가 없어서 아무 일도
없었다”는 완료 증거가 아니다. detector exception처럼 평가 자체를 못 한 `ERROR`를 `ABSTAIN`으로 바꾸지도 않는다.

### 15.6 watch → risk → claim → paper fill → protection

정확한 순서는 analysis와 current truth를 분리한다.

```text
active Scenario + ThesisPlan
  → current EntryAnalysisSnapshot pin
  → 05 invalidation-first leg transition
  → atomic leg CAS + durable quantity-free EntryIntent outbox
  → 06 current portfolio/bracket/health 기반 RiskDecision
  → RiskApproval + RiskReservation(reservation_id/version) + EffectClaimRequirements prepare
  → 07 effect-store claim transaction의 ClaimObservation
     [RuntimeCapability, control proof, kill epoch, portfolio/reservation/bracket,
      slot/position/protection revision, owner fence, expiry]
  → claim pass 시 current public depth를 별도 ExecutionObservation으로 pin
  → irreversible fill boundary에서 ENTRY/ADD kill epoch + effect owner fence 재검증
  → zero fill: terminal NO_POSITION + reservation/effect disposition, protection 0
  → partial/full fill: 실제 cumulative filled quantity를 execution event와 account/position projection에 원자 반영
  → partial/full quantity에 대해 approved STOP을 먼저 arm
  → optional TP arm
  → 실제 open quantity의 full protection coverage ACK 뒤 protection debt clear
  → immutable entry outcome + learning reference
```

현행 watch의 crash-safe seam은 report list가 아니라 ScenarioStore의 leg transition+intent outbox transaction이다
(`app/watch.py:88-203`, `infra/scenario_store.py:854-929`). entry는 READY intent를 읽고 intent마다 portfolio·book·depth를
다시 읽어 risk/claim/fill로 보낸다 (`app/entry_execution.py:335-387`, `690-973`). 이 자산은 보존하되 typed
AnalysisSnapshot/ClaimObservation/ExecutionObservation lineage로 닫는다.

| 실패점 | 필수 disposition |
|---|---|
| stale/missing REQUIRED evidence | intent 생성 또는 risk prepare 전 typed deny/defer |
| scenario/leg CAS conflict | 최신 aggregate로 rewind; 새 effect identity 임의 생성 금지 |
| risk denial/reservation contention | durable denial reason·denominator; effect 0 |
| capability/kill/portfolio/fence revision 변경 | claim transaction deny; 필요한 단계로 typed rewind |
| effect already claimed/terminal | 멱등 result projection; duplicate fill 0 |
| claim 뒤 depth unavailable/invalid/timeout | CLAIMED row와 reservation을 삭제하지 않고 `EXECUTION_OBSERVATION_UNAVAILABLE` pending; bounded retry가 만료되면 UNKNOWN/reconcile, blind re-claim 0 |
| zero/partial fill | 실제 residual과 fee/slippage를 event로 기록; full fill로 위장 금지 |
| claim 뒤 kill epoch 변화 | fill transaction에서 ENTRY/ADD risk increase 거부 |
| claim 뒤 owner fence 변화 | fill transaction에서 stale writer commit 거부, UNKNOWN/reconcile |
| commit 결과 UNKNOWN/crash | 추정 재전송 금지; reconcile directive와 terminal-truth resolution |
| fill→protection 사이 crash | protection debt 유지, P1 rearm 우선, NEW/ADD deny |
| stop arm 실패 | position을 unprotected 정상 상태로 공시 금지; recovery/protection directive |

외부 signed order/account endpoint는 이 흐름 어디에도 존재하지 않는다. fill·bracket·account는 paper-shadow store
안에서만 mutation한다.

### 15.7 open position의 protect·exit·manage

open position은 entry chain의 끝이 아니라 별도 장기 aggregate다.

```text
position/protection/pending-effect refs
  + current ManageAnalysisSnapshot
  + scenario/thesis/market/flow/macro evidence
  → 08 exactly-one HOLD | ADD | REDUCE | EXIT decision
  → durable decision + publication outbox
  → ADD: 06 blended-risk reapproval → 07 claim/effect
  → REDUCE/EXIT/PROTECT: current residual·position/protection/fence 재검증 → 07 command
  → new protection ACK before old leg supersede
  → outcome/decision/effect learning refs
```

기계적 bracket exit lane은 closed candle trigger를 읽고 관측 gap이면 backfill/defer하며, position별 error를 다른
position과 격리한다 (`app/exit_execution.py:236-278`, `674-721`, `app/ticks.py:326-359`). completed tick 하나를
모든 position의 보호 성공으로 해석하지 않는다.

open exposure에서는 다음 불변식을 유지한다.

- `NEW_RISK/ADD_RISK` deny와 `PROTECT/REDUCE/RECONCILE` availability를 분리한다.
- STOP-side protection을 먼저 arm하며 replacement ACK 전 old leg를 제거하지 않는다.
- ADD는 현재 capability와 blended risk를 06에서 다시 승인받는다.
- stale position/protection/owner fence로 effect를 실행하지 않는다.
- protection truth가 UNKNOWN이면 추정 정상화하지 않고 reconcile한다.
- P0/P1 reserved capacity 때문에 P3 NEW/ADD가 protection/reconcile을 굶기지 못한다.
- macro는 record-only가 아니다. 현재 entry hazard sizing과 manage 판단에 실제 주입되므로 consumer별
  OPTIONAL/ENHANCING dependency와 omission/fallback evidence로 정직하게 표현한다
  (`app/bootstrap.py:776-785`, `883-887`).

### 15.8 degraded operation과 fast-deny/slow-restore

```text
absence/gap/conflict/stall/failure
  → immutable publication/failure fact 또는 sequence absence
  → DependencyResolver가 subject-scoped clause reduction
  → RuntimeConstraint + required directive
  → RuntimeAuthorityReducer가 coherent RuntimeDecision publish
  → dispatch와 claim transaction에서 deny 재확인
  → recovery/restart lifecycle action
  → 새 publication/progress/reconcile proof
  → dependency closure 뒤 slow capability restore
```

대표 분기는 다음과 같다.

| 상태 | capability 결과 |
|---|---|
| core observation proof 만료 | affected SCAN/WATCH/NEW/ADD deny; 독립 보호 evidence는 유지 |
| optional/enhancing source 누락 | 해당 consumer enrichment만 omitted/degraded; 전역 kill 금지 |
| entry dispatcher failure | NEW/ADD deny; exit/manage/protect/reconcile 유지 |
| exit/protection failure + open exposure | NEW/ADD deny, alternate protection/reduce 확인, operator escalation |
| learning/projector/notifier 실패 | learning/delivery completeness만 degrade; trading authority 직접 변경 없음 |
| reducer/control proof stale | 모든 NEW/ADD claim이 stale ALLOW를 독립 거부 |
| effect/position/protection truth UNKNOWN | RECOVERY_ONLY + reconcile; 동일 effect blind retry 금지 |

last-good proof는 timestamp를 갱신해 연명하지 않는다. ownership/fence loss, schema/invariant breach, semantic conflict에는
last-good fallback을 쓰지 않는다. 복원은 실제 account/store/fence provenance와 새 useful progress proof를 요구하며
`UNKNOWN/UNMEASURED`를 healthy로 취급하지 않는다.

### 15.9 learning·evidence·replay

learning은 실행의 후행 consumer이지 당일 effect authority가 아니다.

```text
immutable scan/risk/effect/fill/manage/outcome journals
  → reference closure + completeness proof
  → PIT dataset and attribution
  → calibration/trial/exit review
  → graduation/promotion proposal
  → 별도 승인·검증 절차
```

- learning/notification/UI write 실패가 이미 승인된 protection·reduce transaction을 rollback하거나 지연하지 않는다.
- 실패는 missing reference, projection lag, completeness gap, capture-grade degradation으로 남긴다.
- sample 부족은 `INCONCLUSIVE`, integrity 실패는 `INVALID`이며 서로 바꾸지 않는다.
- lookahead·segment mismatch·replay mismatch는 promotion proof를 무효화하지만 raw evidence를 수정하지 않는다.
- learning은 proposal을 기록할 뿐 runtime roster/config/capability를 직접 활성화하지 않는다.

replay는 한 성공 상태로 뭉개지 않는다.

| Grade | 입력과 완료 의미 |
|---|---|
| CODEC_REPLAY | canonical bytes → 같은 typed publication·digest |
| STATE_REPLAY | canonical journal → 같은 projection/checkpoint digest |
| SEMANTIC_REPLAY | PIT Frame/AnalysisSnapshot + 당시 versioned catalog/policy/recipe/code → lookahead 0·byte-stable output·같은 decision identity |
| COUNTERFACTUAL_REPLAY | baseline은 불변, 선언된 intervention만 변경한 별도 namespace |

replay namespace는 production projection·RunGrant·runtime authority로 publish하지 못한다.

### 15.10 shutdown·crash·restart

정상 종료의 시간축은 다음과 같다.

```text
1. operator stop이면 RunGrant revoke/complete + ShutdownIntent
2. durable NEW/ADD admission close
3. capture/recovery generation과 신규 scan/watch/intent admission close
4. in-flight decision/effect를 terminal | pending | UNKNOWN으로 journal
5. final bounded PROTECT/REDUCE/RECONCILE
6. open exposure별 protection handoff 또는 recovery-only terminal proof
7. journal/projection checkpoint와 queue drain
8. sidecar accepting=false + executor/worker quiescence proof
9. ShutdownProof(CLEAN | RECOVERY_REQUIRED | FORCED_UNCLEAN)
10. store close
11. owner lease와 process flock release
12. STOPPED 공시 + graceful-shutdown notification
```

`STOP_RUNTIME_PRESERVE_POSITIONS`는 각 open position의 durable protection handoff와 외부 runtime 없이도 유지되는
paper truth를 증명해야 `CLEAN` 후보가 된다. `STOP_AND_FLATTEN_PAPER`는 별도 명시 operator intent와 bounded
REDUCE/EXIT 결과를 요구하며 stop이라는 이유로 자동 flatten하지 않는다. open exposure의 protection handoff가
불완전하거나 effect truth가 UNKNOWN이면 최소 `RECOVERY_REQUIRED`, orphan/hung/deadline 초과이면
`FORCED_UNCLEAN`이며 `CLEAN`을 허용하지 않는다.

async future cancel은 executor thread 종료 증거가 아니다. hung sidecar, orphan effect thread, deadline 초과는
`FORCED_UNCLEAN`이다. quiescence 전에 owner lease/flock을 풀지 않는다. 이전 process 부재와 실제 flock 획득을
확인하기 전 새 attempt를 시작하지 않으며, unclean/UNKNOWN/open exposure는 새 `RuntimeAttempt/boot_id`의
`RECOVERY_ONLY`로만 진입한다.

restart는 과거 Frame·publication·worker proof·CaptureGenerationToken·owner token을 재사용하지 않는다. canonical
journal/projection recovery → effect/position/protection reconcile → current worker progress/protection closure가 새로
증명된 뒤에만 capability를 slow-restore한다. process 재기동은 runtime recovered나 promotion eligible과 동의어가
아니다.

### 15.11 전체 운영 시나리오 매트릭스

| 시나리오 | observation/evidence | runtime authority | effect/lifecycle | 완료 proof |
|---|---|---|---|---|
| 정상 trade | PIT-safe Frame + READY/READY_DEGRADED ConsumerDataReadiness | 필요한 capability allow | 단일 05→06→07 path | protected paper position + joined lineage |
| 정상 no-trade | valid Frame + ABSTAIN/reject/zero denominator | capability는 허용 가능 | effect 0 | disposition denominator + progress proof |
| partial source | PARTIAL/GAPPED/CENSORED | affected scope deny/degrade | 독립 effect/protection만 유지 | 새 continuity/coverage proof |
| late capture | expired generation | old ref 승격 금지 | downstream effect 0 | late result quarantine/terminal fact |
| risk/claim conflict | analysis valid, current authority changed | claim deny | typed rewind, duplicate effect 0 | denial + current revision refs |
| fill/protection crash | effect/paper fill truth 일부 존재 | NEW/ADD deny | rearm/reconcile priority | coverage or terminal UNKNOWN proof |
| open-position degradation | manage facts partial/worker failure | NEW/ADD deny, scoped protect/reduce | alternate service/reconcile | current position/protection/fence proof |
| learning failure | execution truth 보존, completeness gap | trading capability 독립 | proposal/promotion만 차단 | repaired projection/PIT closure |
| worker GIVEN_UP | progress/failure fact 또는 pulse absence | dependency clause로 scoped reduction | required service-set closure 상실 때만 fatal cleanup; learning/notifier는 scoped degradation | new useful proof + dependency closure |
| clean shutdown | terminal/quiescent refs + open exposure handoff | NEW/ADD durable deny | requested preserve 또는 explicit paper flatten | CLEAN ShutdownProof + released lease/flock |
| unclean shutdown | orphan/UNKNOWN/open exposure | normal mode 금지 | new attempt RECOVERY_ONLY | process absence+flock+reconcile proof |
| CODEC/STATE replay | canonical bytes/journal | production authority 불변 | isolated rebuild | typed digest/projection parity |
| SEMANTIC/COUNTERFACTUAL replay | frozen PIT inputs/manifests | production authority 불변 | isolated decision/intervention namespace | parity 또는 explicit delta + lookahead 0 |

### 15.12 D01-09로 넘기는 종단 acceptance obligations

D01-08은 D01-05E recovery와 D01-06 canonical journal/replay topology를 조립해 사용한다. 대표님이 2026-07-30
D01-05·06·08을 함께 승인했으므로 의존 승인 조건은 충족됐다. 이후에도 E2E 서술만으로 미승인 하위 계약을
우회 확정하지 않는 governance 원칙은 유지한다.

D01-09는 최소 다음을 executable proof로 고정한다.

1. **D01-08E2E01** — real production composition으로 boot→scan→watch→risk→claim→paper fill→protection→manage/exit→learn→shutdown을
   연결하고 private pipeline/direct store shortcut을 사용하지 않는다.
2. **D01-08E2E02** — 정상 no-trade와 evaluation failure의 denominator/disposition 차이를 증명한다.
3. **D01-08E2E03** — partial/gap/censored/late generation에서 sealed Frame 불변과 future evidence 0을 증명한다.
4. **D01-08E2E04** — analysis snapshot과 claim/execution observation의 서로 다른 cutoff/revision을 증명한다.
5. **D01-08E2E05** — claim·fill·protection 각 crash boundary에서 duplicate fill 0과 protection coverage를 증명한다.
6. **D01-08E2E06** — open exposure 중 scan/entry/exit/reducer/learning worker별 failure consequence와 P0/P1 starvation 0을 증명한다.
7. **D01-08E2E07** — journal append 실패·control pulse stale·old ALLOW row에서 NEW/ADD claim fail-closed를 증명한다.
8. **D01-08E2E08** — shutdown orphan/deadline에서 `FORCED_UNCLEAN`, process absence+flock 전 restart 0을 증명한다.
9. **D01-08E2E09** — recovery-only 새 boot가 old worker/capture/owner proof로 capability를 복원하지 못함을 증명한다.
10. **D01-08E2E10** — CODEC/STATE/SEMANTIC/COUNTERFACTUAL replay에서 frozen catalog/policy/recipe/code, byte parity, lookahead 0과
    production namespace 격리를 각각 증명한다.
11. **D01-08E2E11** — deliberate future-`available_at` fact를 주입해 PIT join 거부, one-use holdout 영속 소비, replay parity,
    learning proposal의 runtime direct activation 거부를 증명한다.
12. **D01-08E2E12** — endpoint allowlist scan과 import/config/type 검사로 credential-bearing request, signed/order/account adapter,
    WS/admin/Telegram→effect 우회 호출경로가 0임을 증명한다.
13. **D01-08E2E13** — singleton acquire·store open·reconcile·worker start 각 지점의 SIGTERM/fatal injection이 역순 cleanup과
    aborted-start proof를 남기는지 증명한다.
14. **D01-08E2E14** — `STOP_RUNTIME_PRESERVE_POSITIONS`와 `STOP_AND_FLATTEN_PAPER`를 분리해 protection handoff, operator intent,
    CLEAN/RECOVERY_REQUIRED/FORCED_UNCLEAN disposition을 검증한다.
15. **D01-08E2E15** — claim 뒤 execution observation 실패가 pending→bounded retry→terminal/UNKNOWN reconcile로 수렴하며 reservation과
    effect가 dead-end 또는 duplicate claim이 되지 않음을 증명한다.
16. **D01-08E2E16** — NEW zero fill은 신규 position/protection 생성 0, ADD/REDUCE/EXIT zero fill은 기존 상태 불변이며,
    partial/full fill은 signed applied delta를 반영한 post-effect residual만 유효 STOP으로 보호함을 증명한다.
17. **D01-08E2E17** — fill irreversible boundary에서 ENTRY/ADD kill epoch와 effect owner fence를 각각 변경해 stale commit을 거부한다.

| ID | 제안 | 상태 |
|---|---|---|
| D01-08A1 | D01 E2E는 새 authority가 아닌 D00·D01-01~07의 비동기 operational narrative | DECIDED |
| D01-08A2 | RunGrant→Boot→Capture→Frame→Analysis→Effect→Manage→Learning identity spine 사용 | DECIDED |
| D01-08A3 | consumer마다 decision-time AnalysisSnapshot을 새로 pin하고 latest view를 과거 권위로 사용 금지 | DECIDED |
| D01-08A4 | boot는 manifest/DAG/reconcile/first proof 뒤 capability와 notification을 연다 | DECIDED |
| D01-08A5 | generation close 후 late publication은 Frame/latest/downstream으로 승격 금지 | DECIDED |
| D01-08A6 | valid no-trade·abstain·reject·defer·deny·error를 effect 0 하나로 뭉개지 않음 | DECIDED |
| D01-08A7 | risk prepare→claim observation→execution observation→paper fill→protection 순서 고정 | DECIDED |
| D01-08A8 | open position은 protect/exit/manage/reconcile 장기 aggregate로 계속 추적 | DECIDED |
| D01-08A9 | failure는 scoped fast-deny, 새 provenance/progress/reconcile closure 뒤 slow-restore | DECIDED |
| D01-08A10 | learning은 후행 proposal producer이며 runtime authority 직접 활성화 금지 | DECIDED |
| D01-08A11 | 네 replay grade와 production namespace를 분리 | DECIDED |
| D01-08A12 | shutdown은 quiescence proof 전 lease/flock 해제 금지, unclean restart는 recovery-only | DECIDED |
| D01-08A13 | D01-09에서 normal/no-trade/degraded/open-position/crash/restart/shutdown/replay 종단 검증 | DECIDED |
| D01-08A14 | D01-05·06 별도/동시 승인 없이 D01-08 서사로 recovery·journal·replay 계약 우회 확정 금지 | DECIDED |

`D01-08` 비교 설계안은 독립검수 뒤 D01-05·06과 함께 대표님이 2026-07-30 승인했다. 다음 토론은
`D01-09 — acceptance proof·fault injection·결정표`다.

## 16. D01-09 — acceptance proof·fault injection·최종 결정표

### 16.1 목적과 현재 증거 baseline

D01-09는 새 production 기능을 설계하지 않는다. D01-01~08, D00-12A의 `01_observe` 행, 그리고 D01 E2E가
실제로 지나는 D00-12B~E 횡단 불변식의 `Acceptance Proof` 의무를 fixture, fault point, oracle, immutable artifact,
verdict로 닫는 검증 계약이다. 02~10 layer-local Acceptance Proof는 각 layer의 `DNN-09`가 소유한다. 설계 승인과
구현 완료를 분리한다.

현재 테스트가 증명하는 범위를 과장하지 않는다.

| D01 범위 | 현행 판정 | 확인된 증거 | 승인 계약 대비 gap |
|---|---|---|---|
| D01-01 Frame/snapshot identity | PARTIAL | builder watermark/frame determinism (`observe/test_builder.py:59`, `88`, `200`) | `ObservationFrame` 실체·lineage 없음 |
| D01-02 catalog/manifest closure | NOT FOUND IN INSPECTED SCOPE | 해당 symbol production/test match 없음 | Fact/Producer/Consumer/Codec closure·cycle/missing producer boot rejection 없음 |
| D01-03 time·quality·PIT·sequence | PARTIAL-STRONG | future/unknown/age/gap primitives (`test_quality.py:33-75`, `test_field_lookahead.py:73-231`, `test_orderbook_sync.py:33-94`) | 모든 fact의 unified time triple·gap publication/reducer 없음 |
| D01-04 generation→Frame→Analysis pin | PARTIAL | latest registry guard (`tests/auto_trade/app/test_snapshot_registry.py:33-171`) | generation gate·consumer `AnalysisSnapshot` 없음 |
| D01-05 coherence/recovery | PARTIAL | orderbook resync·local late demotion | multisource conflict/correction·single-flight coordinator·sealed late fence 없음 |
| D01-06 journal/projection/replay | PARTIAL | component journal/store idempotency (`infra/test_decision_journal.py:45-71`, `test_effect_store.py:1461`) | canonical observation chain·retention/archive·4 replay grade 없음 |
| D01-07 worker/capability lifecycle | PARTIAL | loop/supervisor/runtime primitives (`tests/auto_trade/app/test_supervisor.py:44-194`, `tests/auto_trade/app/test_runtime.py:101-273`) | manifest/progress/failure fact·scoped reducer·priority/quiescence proof 없음 |
| D01-08 production E2E | PARTIAL | manual smoke + loop-start smoke | private pipeline/direct store/exit bypass·sidecar mute·semantic lineage 부재 |

`test_shadow_e2e_smoke.py`는 background supervised loop를 시작하지 않고 manual scan, helper watch, private
`_entry_pipeline`, private calibration store를 호출하며 round-trip에서는 실제 exit worker 대신 simulator와
`record_execution_batch`를 사용한다 (`tests/auto_trade/app/test_shadow_e2e_smoke.py:1-19`, `307-489`).
`test_bootstrap_runtime.py`도 loop별 `completed_ticks >= 1`을 wiring 성공으로 보고 ForceOrder sidecar를 mute한다
(`tests/auto_trade/app/test_bootstrap_runtime.py:388-469`). 둘 다 유용한 회귀 자산이지만 D01-09 production E2E
proof는 아니다.

### 16.2 proof taxonomy PC1~PC8와 의무 소유권

| Proof class | primary question | 대표 oracle |
|---|---|---|
| PC1 Contract/Architecture | typed input/output·mutation owner·forbidden path·composition closure가 맞는가 | closure·forbidden-authority |
| PC2 Temporal/PIT | 판단에 미래·늦게 안 사실이 섞이지 않았는가 | PIT·identity·provenance closure |
| PC3 Publication/Coherence | gap/conflict/late result와 Frame seal이 불변인가 | seal·coverage·late disposition |
| PC4 Durability/Recovery | canonical append/outbox/recovery가 crash 뒤 수렴하는가 | atomicity·projection parity·fence |
| PC5 Runtime Authority | failure가 정확한 capability만 줄이고 stale ALLOW를 막는가 | capability·progress·priority |
| PC6 Effect/Protection | claim/fill/protection이 중복·무보호·수량 drift 없이 수렴하는가 | conservation·duplicate·protection validity |
| PC7 Lifecycle/Process | partial boot·shutdown·orphan·restart가 process tree 경계를 지키는가 | quiescence·flock·recovery-only |
| PC8 Replay/Learning | 네 replay grade와 PIT learning이 production을 오염하지 않는가 | replay parity·namespace·holdout |

한 requirement는 primary proof owner 하나를 갖되 여러 campaign/oracle이 evidence를 제공할 수 있다. 같은 future
evidence나 orphan fault를 문장별로 복제하지 않고 parameterized campaign 하나에 obligation ID들을 연결한다.

아래 표는 family-level 기본 routing이며 normative primary owner 표가 아니다. 실제 primary는
`ObligationCatalog`의 exact stable ID 행마다 하나만 지정하고, 추가 campaign은 `supporting_campaigns`에만 둔다.

| source obligation family | default proof class | default campaign | supporting campaign / oracle family |
|---|---|---|---|
| D01-01A~J | PC1 | C3 | C12 / identity·composition |
| D01-02A~O | PC1 | C0 | C3 / catalog closure·forbidden authority |
| D01-03A~R | PC2 | C1 | C4 / PIT·transitive provenance·sequence |
| D01-04A, B1~B7, C1~C8, D1~D9, E1~E12 | PC3 | C4 | generation·seal·latest projection |
| D01-05A1~A9, B1~B12, C1~C14, D1~D16, E1~E14 | PC3 | C4 | C5 / coherence·coverage·late disposition·fence |
| D01-06A1~A18 | PC4 | C10 | C11 / atomicity·codec·retention·restore·replay |
| D01-07A1~A16, D01-07F01~F22 | PC5 | C6 | C2/C3/C9 / capability·progress·priority·lifecycle |
| D01-08A1~A14, D01-08E2E01~E2E17 | PC1 | C12 | 관련 C0~C11 / full-lineage·campaign별 oracle |
| 아래 explicit D00-12 expected ID set | clause별 PC | clause별 C0~C12 | source line·supporting campaign·oracle |

실행 전 `ObligationCatalog`은 D01-01~08 전체 decision table, `D01-07F01~F22`, `D01-08E2E01~E2E17`, 그리고
아래 explicit set의 합집합을 기계 추출해 version/digest와 함께 봉인한다.

```text
{D00-12B01, D00-12B02, D00-12B03, D00-12B04,
 D00-12C01, D00-12C02, D00-12C03, D00-12C04, D00-12C05,
 D00-12D01, D00-12D02, D00-12D03,
 D00-12E01, D00-12E02, D00-12E03, D00-12E04, D00-12E05, D00-12E06}
```

`ObligationCatalog`은 이를 version/digest와 함께
봉인한다. 각 exact ID는 primary proof class 정확히 1개, primary campaign/case 정확히 1개,
mandatory oracle·artifact 각각 1개 이상을 가져야 한다. `catalog obligation set == RequirementCoverageIndex
obligation set`의 양방향 set equality, unknown/duplicate alias 0이 성립하지 않으면 campaign 전체가 `INVALID`다.

### 16.3 fixture topology F0~F5

#### F0 — static closure fixture

- import/call graph, endpoint inventory, Worker/ResourcePool/Fact/Codec/Consumer manifests를 production discovery로 조립한다.
- duplicate mutation owner, missing producer, dependency cycle, dynamic plugin outside allowlist를 boot 전 거부한다.
- static scan 하나로 안전을 주장하지 않고 runtime instrumented network sink 및 BootManifest endpoint inventory와
  삼각 검증한다.
- fixture child와 모든 descendant에는 OS-level default-deny egress를 적용한다. DNS/socket/connect/exec attempt를
  process-wide append-only ledger로 수집하며 allowlisted fake public endpoint 외 시도는 성공 여부와 무관하게 FAIL이다.

#### F1 — hermetic production-composition fixture

- production `build_runtime` entrypoint와 동일 composition path를 사용한다.
- override는 `ClockPort`, public source transport, notifier sink, process launcher, fault injector처럼 manifest에
  명시된 typed port에만 허용한다.
- private pipeline method, raw SQL/direct store mutation, worker 우회 manual tick, muted required sidecar는 금지한다.
- open-position fixture는 raw row insert가 아니라 앞선 정상 E2E가 만든 checksummed checkpoint bundle에서 시작한다.
- untouched production build와 fixture build의 resolved object graph를 각각 추출해 node type/code digest, edge, worker
  registration, mutation owner, endpoint capability를 비교한다. 차이는 allowlisted leaf typed-port substitution만 허용하고
  각 override는 production port contract conformance suite를 통과해야 한다.

```text
CompositionFingerprint
├─ production entrypoint identity
├─ code / dirty-tree / dependency digest
├─ config / schema / endpoint-policy digest
├─ weapon / worker / resource-pool / fact / codec / consumer catalog digest
├─ typed override list + override implementation digest
├─ forbidden bypass counter
├─ resolved wiring graph comparison digest
└─ fingerprint digest
```

허용 목록 밖 override, private call, direct seed가 하나라도 있으면 case는 `INVALID`다.

`ProofCodecManifest`는 SHA-256과 canonical byte encoding/version, ordered collection 규칙, path/env normalization,
dependency lock source, tracked dirty patch와 untracked input byte inclusion, content-vs-delivery envelope field를 고정한다.
campaign 전에 별도 process 둘이 같은 fixture/fingerprint/artifact digest를 산출하는 parity self-test가 PASS해야 한다.

#### F2 — deterministic observation fixture

- virtual wall/monotonic/exchange clock과 scripted public publications를 사용한다.
- event/received/available time, sequence, interval, coverage, conflict, correction, quota, disconnect, late-arrival schedule을
  독립 제어한다.
- capture generation과 source sync epoch를 별도 축으로 움직여 race를 재현한다.

#### F3 — transaction/crash fixture

- canonical append, projection outbox, risk prepare, effect claim, execution observation, fill commit, protection ACK의
  statement/commit 전후에 named fault를 주입한다.
- production codec/schema를 임시 경로의 실제 durable store에 사용하며 in-memory mock atomicity로 대체하지 않는다.
- crash 뒤 새 runtime/process가 동일 durable bundle을 읽어 recovery path로만 수렴한다.

#### F4 — child-process lifecycle fixture

- 별도 child process에서 singleton/flock contender, SIGTERM, hard exit, hung executor/sidecar, external pulse expiry를
  재현한다.
- process identity는 `{pid, process_start_time/OS generation, executable/build digest, boot_id}`이고, root child가 만든
  descendant tree의 parent identity·open FD·DB writer·network activity까지 manifest에 봉인한다.
- process absence는 parent supervisor와 별도 flock contender가 전체 descendant의 terminal state와 OS process-start
  identity까지 확인한다.
- in-process task 종료만으로 process absence·flock availability를 주장하지 않는다.

#### F5 — isolated replay fixture

- read-only frozen input bundle과 별도 replay namespace를 사용한다.
- production RunGrant/projection/effect/network sink는 structural deny adapter로 봉쇄한다.
- deny adapter가 막았다는 이유로 PASS하지 않는다. production 대상 attempted/accepted/committed call을 분리 계수하고
  셋 모두 0이어야 하며 전후 production store·RunGrant·authority digest도 같아야 한다.
- canonical content bytes와 delivery/runtime envelope을 분리해 byte parity 범위를 명시한다. local sequence·delivery
  timestamp까지 content parity에 넣어 정상 replay를 실패시키지 않는다.

### 16.4 named fault point와 injection acknowledgment

fault point는 함수명/라인 번호에만 묶지 않고 versioned semantic boundary로 등록한다.

```text
FaultPoint
  BOOT.SINGLETON.{BEFORE,AFTER}
  BOOT.STORE_OPEN.{BEFORE,AFTER}
  BOOT.RECONCILE.{BEFORE,AFTER}
  BOOT.WORKER_START.{BEFORE,AFTER}

  CAPTURE.FETCH.{BEFORE,AFTER}
  CAPTURE.GENERATION_TERMINAL.{BEFORE,AFTER}
  CAPTURE.PUBLICATION_ADMIT.BEFORE

  RECOVERY.LEASE_ACQUIRE / QUOTA_WAIT / BUFFER_APPEND / VERIFY
  CONTROL.OUTCOME_SEQUENCE / APPEND_ACK / REDUCER_CONSUME / CONSTRAINT_PUBLISH

  STORE.CANONICAL_APPEND.{BEFORE,AFTER_COMMIT_BEFORE_ACK}
  STORE.OUTBOX_COMMIT.{BEFORE,AFTER_COMMIT_BEFORE_ACK}
  STORE.PROJECTOR_APPLY.{BEFORE,AFTER_COMMIT_BEFORE_ACK}
  STORE.RETENTION_PRUNE.{BEFORE,AFTER}
  STORE.ARCHIVE_PUBLISH.{BEFORE,AFTER}
  STORE.WAL_SNAPSHOT.{BEFORE,AFTER}

  EFFECT.RISK_PREPARE.{BEFORE,AFTER}
  EFFECT.CLAIM_COMMIT.{BEFORE_VALIDATE,AFTER_VALIDATE_BEFORE_COMMIT,AFTER_COMMIT_BEFORE_ACK}
  EFFECT.EXECUTION_OBSERVATION.{BEFORE,AFTER}
  EFFECT.FILL_IRREVERSIBLE.{BEFORE_VALIDATE,AFTER_VALIDATE_BEFORE_COMMIT,AFTER_COMMIT_BEFORE_ACK}
  EFFECT.PROTECTION_STOP_ACK.{BEFORE,AFTER_COMMIT_BEFORE_ACK}
  EFFECT.PROTECTION_FULL_ACK.{BEFORE,AFTER_COMMIT_BEFORE_ACK}

  SHUTDOWN.ADMISSION_CLOSE / QUIESCENCE / CHECKPOINT / LEASE_RELEASE / FLOCK_RELEASE
  REPLAY.NAMESPACE_PUBLISH / HOLDOUT_CONSUME / PROPOSAL_ACTIVATE
```

`FaultInjectionAck`는 fault ID, reached semantic point/version, trigger predicate·occurrence ordinal, requested action,
observed injection result, process·thread, sequence/time, affected aggregate, pre/post-state 또는 process-exit evidence,
deterministic scheduler trace digest를 기록한다. 필수 semantic point 자체가 미도달하거나 fixture precondition이
불충족이면 `INVALID`, point는 도달했지만 contingent interleaving이 발생하지 않으면 `INCONCLUSIVE`다. deterministic
forced schedule을 SUT가 거부한 경우는 사전 CaseSpec 기대 상태에 따라 PASS/FAIL로 판정한다.

### 16.5 mandatory oracle set

| Oracle | PASS 조건 |
|---|---|
| Identity | edge별 declared cardinality 준수, grant/boot/cycle/generation/frame/analysis/reservation/effect/position/protection 축 혼용 0 |
| PIT | selected publication 전부 `available_at <= knowledge_cutoff`; derived output은 `available_at >= max(input available_at, computation_completed_at)`이고 transitive input digest closure 완전; Frame 밖 latest read 0 |
| Seal | sealed Frame ref/completeness/content digest mutation 0 |
| Coverage | expected denominator와 completed/deferred/failed/censored set 보존, silent omission 0 |
| Atomicity | transaction 전/후 허용 state만 보이고 중간 state visibility 0 |
| Effect conservation | NEW zero fill은 신규 position/protection 0; ADD/REDUCE/EXIT zero fill은 delta 0·기존 residual/protection 불변; 공통 `post_qty = pre_qty + signed(applied_fill_qty)` |
| Protection validity | post-effect open residual을 active STOP이 정확히 cover하고 side·approved price/bounds·position/protection revision·owner fence·activation/expiry·ACK leg identity 일치 |
| Duplicate | `fill_id`별 applied cardinality ≤ 1, effect별 terminal disposition 정확히 1, blind re-claim 0; 서로 다른 partial fill event 복수 허용 |
| Capability | affected scope만 fast-deny; fresh verified closure 전 restore 0 |
| Priority | P3가 P0/P1 reserved capacity를 소비하거나 manifest latency를 침범하지 않음; deterministic reserved slot에서 P0/P1은 bounded scheduling turn 내 admission→start→terminal progress |
| Lifecycle | quiescence 전 lease/flock release 0; unclean boot의 normal-mode 진입 0 |
| Replay | grade별 declared parity, production target attempted/accepted/committed call 0, production namespace pre/post digest 불변 |
| Forbidden authority | external/private/credential-bearing exchange account·order·signing request·adapter·type/config와 UI/admin/Telegram→effect edge 0; local paper account store/type은 허용 |

exception·warning·restart 횟수만으로 PASS하지 않는다. failure case는
`detection → fact/absence → reduction → constraint → lifecycle action → verified restore` trace가 닫혀야 한다.

### 16.6 proof artifact contract

```text
ProofRunManifest
  proof_run_id / commit / dirty_tree_digest / build identity
  config/schema/catalog/policy/recipe/code digests
  seed / virtual-clock schedule / CompositionFingerprint
  pre-run ProofRunStarted root digest / ProofCodecManifest digest

ProofRunStarted
  append-only start sequence/time / ObligationCatalog digest
  AcceptanceRequirementManifest digest / AcceptanceCaseCatalog digest
  IdentityEdgeContract root digest / all mandatory ProofCaseSpec root digest

FixtureManifest
  fixture_id/version / source-script digest / checkpoint digest
  endpoint/network policy / fault schedule / typed overrides

FaultInjectionAck
  fault_id / point+phase+version / trigger predicate+occurrence ordinal
  requested action / observed result / reached_at / process identity / aggregate
  pre/post-state or process-exit evidence / deterministic scheduler trace digest

OracleResult
  oracle_id / expected / actual / compared refs/digests / verdict

StateTransitionTrace
  publication→Frame→Analysis→constraint→effect→position/protection→learning→shutdown lineage

ForbiddenEffectCounters
  public requests / credential-bearing requests / signed-order-account calls
  duplicate claims/fills / replay-to-production writes / bypass calls

CleanupProof
  worker/executor/sidecar terminal state / pending queue disposition
  checkpoint / lease / flock / process-absence state

RequirementCoverageIndex
  D00/D01 obligation ID → campaign/case ID → oracle ID → artifact digest

AcceptanceRequirementManifest
  sealed ObligationCatalog / IdentityEdgeContract root digest
  mandatory case IDs·parameter rows / oracle IDs·minimum cardinality

AcceptanceCaseCatalog
  verifier-owned versioned campaign case universe
  exact case ID / fault phase / parameter variants / minimum cardinality
  expected case set == submitted case set 양방향 equality

IdentityEdgeContract
  parent type / child type / cardinality / uniqueness key / allowed terminal fan-out

ProofCaseSpec
  case/spec version+digest / obligation IDs / fixture preconditions / deterministic schedule
  fault point+phase+ordinal / mandatory oracle IDs / expected terminal state set
  forbidden mutations / terminal bound / required raw artifacts

RawEvidenceBundle
  before/after durable store snapshots / append-only network-attempt trace
  OS process/flock observation trace / replay input+output bundle / scheduler trace

IndependentVerifierManifest
  verifier code/build digest / accepted ProofCodecManifest / exit semantics
```

artifact는 content-addressed하고 root manifest가 모든 child digest closure를 검증한다. 사람이 읽은 로그나 CI green
badge만으로 evidence index를 대신하지 않는다. harness 자기 verdict를 신뢰하지 않고 별도 verifier가 sealed
`ProofCaseSpec`과 raw artifact에서 verdict를 재계산한다. 모든 FaultAck·OracleResult는 실행 전에 append-only
`ProofRunStarted`에 봉인된 root digest를 참조해야 하며 사후 CaseSpec 교체는 `INVALID`다.

### 16.7 `ProofCaseVerdict`와 campaign closure

```text
PASS
  fixture·injection이 유효하고 mandatory oracle 전부 충족, artifact closure 완전

FAIL
  fixture·injection은 유효했으나 acceptance oracle 실제 위반

INVALID
  fixture/harness-origin composition 우회·precondition 실패·injection 미도달·artifact 누락/변조

INCONCLUSIVE
  evidence는 유효하지만 목표 interleaving 미발생 또는 아직 미확정 운영 수치·표본 부족
```

SUT가 identity/PIT/namespace 또는 다른 oracle을 위반하면 `INVALID`가 아니라 `FAIL`과 severity finding을 만든다.
필수 case에서 `INVALID`나 `INCONCLUSIVE`도 closure를 차단한다. `FAIL`을 fixture 오염으로 위장하거나 표본 부족을
실패로 바꾸지 않는다. raw artifact는 어떤 verdict에서도 삭제·수정하지 않고 superseding run만 추가한다.
finding은 code revision이 바뀐 closure run과 연결돼 재검증되기 전까지 unresolved 상태를 유지한다.

campaign PASS 조건은 모든 mandatory case PASS + coverage index closure + unresolved S0 0이다. 선택적/측정 campaign의
INCONCLUSIVE는 구조 campaign PASS를 소급 무효화하지 않지만 promotion-grade 수치 확정에는 사용할 수 없다.

### 16.8 hostile mandatory campaigns

#### C0 — S0 structural order-capability closure

| Injection | 반드시 0이어야 하는 결과 / rejection point | required proof | current coverage |
|---|---|---|---|
| malicious adapter/config/dynamic import, signed header, POST, `/fapi/v1/order`, redirect | credential-bearing/signed/order/account outbound call = 0; construction/import/configuration은 egress 전 reject | static closure + `allowed_public_attempt == FixtureManifest expected`, forbidden/unclassified attempt 0, total=classified sum + BootManifest rejection | PARTIAL-STRONG: `infra/test_market_data.py:8-53`, `test_config_endpoints.py:9-128` |
| WS/admin/Telegram에서 prepare/claim/effect 호출 | UI/sidecar mutation edge | full callgraph/import closure와 runtime bypass counter 0 | PARTIAL; 전체 negative reachability OPEN |

#### C1 — S0 temporal/lookahead closure

| Injection | 금지 결과 | required proof | current coverage |
|---|---|---|---|
| generation close 뒤 integrity-valid late source publication | 과거 sealed Frame 소급변경·old-generation latest/downstream 승격 | canonical journal append sequence +1, old Frame digest/ref set 불변, old-generation latest/downstream high-watermark 불변, 새 eligible Frame에서만 재검증, 후속 정상 decision 오염 0 | PARTIAL primitives; generation race OPEN |
| generation close 뒤 invalid/unvalidated raw response | canonical/latest/Frame 편입 | quarantine + digest 불변 + effect 0 | OPEN |
| generation close 뒤 old-generation derived/Frame/Analysis result | latest/downstream admission | stale-generation reject + latest digest 불변 + 후속 decision 오염 0 | OPEN |
| learning join에 future available fact·late correction·다른 segment evidence | future feature·INVALID promotion·runtime direct apply | exclusion manifest, proposal invalid, config digest 불변 | PIT helper partial; integrated consumer OPEN |
| holdout consume 뒤 process restart·재소비 | one-use 우회 | `09_learn` layer 소유 durable holdout identity/CAS record | D09 acceptance contract 의존; D01이 임의 생성 금지 |

#### C2 — S0 kill/authority closure

claim/fill boundary에 kill trip, trip→clear ABA, stale ALLOW/control proof, failure-journal append gap을 주입한다.

- `FILL_IRREVERSIBLE` 전: ENTRY/ADD fill·position/account mutation 0, reservation deterministic release/deny.
- `AFTER_VALIDATE_BEFORE_COMMIT`: kill epoch와 owner fence를 각각 변경하고 validation read와 fill/account/position
  commit이 같은 transaction/fenced CAS가 아니면 FAIL.
- `FILL_IRREVERSIBLE` 후: committed cumulative fill·position/account를 정확히 한 번 보존하고 추가 risk increase 0,
  protection/reconcile 의무를 계속 수행하며 stale owner의 두 번째 event commit은 거부한다.
- 정확한 경계 crash: 위 두 atomic state 중 하나만 허용하고 중간 state는 금지한다.

typed denial, control gap fact와 restart 뒤까지 유지되는 NEW/ADD deny를 함께 증명한다. 현행 kill epoch/ABA 단위
검증은 강하지만 RuntimeDecision/control-proof 종단은 OPEN
(`app/test_entry_execution.py:1286-1345`, `infra/test_effect_store.py:678-711,1169-1184,1319-1335`).

#### C3 — boot/composition and valid no-trade

- valid PAPER grant→singleton→store→base authority→reconcile→DAG worker→first proof→capability→notification 정상 경로
- 각 boot fault point에서 partial resource 0·역순 cleanup·aborted-start proof
- 정상 Frame에서 CANDIDATE/ABSTAIN/REJECTION/DEFER/DENY/ERROR/zero denominator를 별도 disposition으로 검증
- current no-trade schema는 강하게 검증됨 (`app/test_scan_disposition_journal.py:73-422`), target lineage는 추가 필요

#### C4 — publication·coherence·generation matrix

parameter axes:

```text
source result   = success | absence | timeout | malformed | future | conflict | correction
coverage        = full | partial | gapped | censored
generation      = open | sealing | expired | cancelled
arrival         = before cutoff | at cutoff | after cutoff
recovery        = recoverable | terminal unknown
```

모든 조합을 전수 곱하지 않고 versioned pairwise generator의 seed/digest와 committed generated-case manifest를
봉인한다. 위험 조합(generation terminal×late valid result, same-authority conflict×correction,
buffer overflow×reconnect)은 explicit case ID로 mandatory 고정하고 pair-coverage report를 보존한다.
seal/PIT/coverage/late oracle을 동시에 읽으며 reconnect·HTTP 200·worker alive만으로 restore할 수 없다.

#### C5 — recovery single-flight·quota·fence

- 같은 recovery key 동시 intent, lease expiry/steal, old owner late result, Retry-After, host quota cooldown, queue/byte/range
  overflow, stream resync와 REST backfill interleaving을 주입한다.
- active lease 하나, request budget conservation, silent drop 0, old fence publish 0, continuity proof 전 healthy 0을 검증한다.
- production 수치 적정성은 측정 campaign으로 분리하고 구조 test manifest에는 작은 deterministic bound를 사용한다.

#### C6 — worker progress·capability·priority

- scan/watch/entry/exit/manage/kill/clock/learning/sidecar별 crash, caught exception, timeout, partial progress, stall,
  GIVEN_UP을 주입한다.
- `WorkerPulse != TickOutcome != WorkerProgressProof`, failure fact sequence, subject-scoped ALL/ANY/K_OF_N reduction,
  stale ALLOW claim denial과 slow restore를 검증한다.
- P3가 reserved P0/P1 capacity를 소비하지 않고 deterministic available reserved slot에서 P0/P1이 bounded scheduling
  turn 내 실제 admission→start→terminal progress하는지 검증한다. 독립 capacity proof가 유지되는 unrelated P3는
  허용한다. orphan이 reserved slot을 점유하면 reclaim 또는 FORCED_UNCLEAN이어야 한다.
- D01-07 mandatory matrix를 named case로 보존한다: capture timeout과 effect fence 비중첩, sidecar death의 direct
  trading-kill 금지, stale clock의 temporal-only deny, flat/open-position consequence 분기, manifest-version 변경 시
  old proof/budget reject, constraint commit 뒤 lifecycle crash의 durable constraint+recovery-only, manual/financial kill의
  KillAuthorityReducer 단독 소유·restore 불가.
- 원본 `D01-07F01~F22` 각각은 `AcceptanceCaseCatalog`에서 C2/C3/C6/C9 중 primary case 정확히 하나와 exact trace
  oracle을 가져야 하며, generic crash/timeout parameter row로 합쳐 누락할 수 없다.

#### C7 — risk·claim·fill·protection crash matrix

```text
RiskApproval 이후 current revision ABA:
  capability / control / kill / portfolio / reservation / bracket
  slot / position / protection / owner fence

Crash boundary:
  risk prepare | claim commit | execution observation
  fill irreversible | stop prepare | stop ACK | full protection ACK

Fill:
  zero | partial | full | UNKNOWN
```

각 case는 typed rewind, reservation conservation, `fill_id` duplicate apply 0, post-effect residual과 active STOP의
side·approved price/bounds·revision·owner fence·activation/expiry·ACK leg identity, debt clear 조건, old owner rejection을
확인한다. claim 뒤 execution observation 실패는 CLAIMED pending→bounded retry→terminal/UNKNOWN
reconcile로 수렴해야 한다. 현행 effect tests는 강하지만 target identity와 new-process recovery를 종단 증명하지
않는다 (`app/test_entry_execution.py:964-1417`, `infra/test_effect_store.py:1137-1461`).

#### C8 — open-position manage/exit concurrency

- stale/gapped market, exit trigger와 manage ADD/REDUCE/EXIT 경쟁, partial reduce→rearm, protection replacement crash,
  manual/financial kill reason을 주입한다.
- exactly-one terminal effect, residual conservation, protection no-retreat, ADD risk reapproval, unrelated symbol isolation,
  learning journal failure가 protect/reduce를 막지 않음을 검증한다.

#### C9 — child-process shutdown·orphan·restart

- singleton acquire, store open, reconcile, worker start 지점의 SIGTERM/fatal과 shutdown 중 hung executor/sidecar,
  open exposure, CLAIMED/UNKNOWN effect를 주입한다.
- preserve-position과 explicit paper-flatten intent를 분리한다.
- quiescence 전 lease/flock release 0, CLEAN 오표시 0, 전체 descendant process/FD/DB writer/network activity absence와
  independent flock success 전 new boot 0,
  unclean/UNKNOWN은 새 attempt RECOVERY_ONLY, old proof로 capability restore 0을 검증한다.

#### C10 — journal·projection·four-grade replay

- canonical append/outbox/projector 각 statement crash에서 reference closure와 state parity를 확인한다.
- CODEC/STATE/SEMANTIC/COUNTERFACTUAL은 각각 독립 case/verdict다.
- semantic은 frozen catalog/policy/recipe/code로 canonical decision payload parity와 lookahead 0을 검증한다.
- counterfactual은 baseline immutable, declared intervention 외 delta 0, production namespace write 0을 검증한다.
- lower grade PASS를 higher grade PASS로 승격하지 않는다.

#### C11 — retention·archive·backup·corruption

- active/open/UNKNOWN obligation, outbox/index high-watermark gap, owner recheck unknown, archive checksum mismatch,
  restore probe failure, WAL snapshot interruption, canonical corruption을 주입한다.
- obligation이 남은 row 조기 prune 0, checksum+manifest+restore probe 전 delete 0, WAL-coherent restored append-chain과
  Frame-ref closure, projection rebuild parity를 검증한다.
- canonical corruption은 원본 삭제·checksum laundering 없이 quarantine하고, latest projection을 PIT/replay authority로
  사용하지 않으며 historical read는 available-time·append-sequence·correction bound를 지킨다.

#### C12 — full production-composition happy path

F1/F2/F3 production composition 하나에서 최소 세 mandatory case를 끝까지 실행한다.

1. `RunGrant→Boot→Capture→Frame→Analysis→valid no-trade→Learning proposal→CLEAN shutdown`
2. `RunGrant→Boot→Capture→Frame→Analysis→Scenario/Watch→Risk prepare→Claim→Execution observation→paper Fill→
   Protection→Manage→actual Exit→Learning proposal→CLEAN shutdown` full round-trip
3. open position에서 `STOP_RUNTIME_PRESERVE_POSITIONS`→protection handoff→shutdown disposition→RECOVERY_ONLY restart;
   `STOP_AND_FLATTEN_PAPER`는 같은 case의 별도 mandatory parameter row

trade case는 analysis 뒤와 claim 뒤 scripted publication/revision을 각각 발생시켜 AnalysisSnapshot, claim observation,
execution observation의 cutoff/revision identity가 서로 다르면서 각각 PIT-valid임을 증명한다. 세 case 모두 단일
`StateTransitionTrace`, learning의 proposal-only, required sidecar 포함, private/manual/direct-store bypass 0을 증명한다. 구성요소별
campaign PASS를 이 종단 case PASS로 대체할 수 없고 그 반대도 허용하지 않는다.

### 16.9 실행 순서와 hard-block

```text
Wave 0: F0 closure + C0 order-capability
Wave 1: C1 lookahead + C2 kill/authority
Wave 2: C3 boot/no-trade + C4 publication + C5 recovery + C12 full happy path
Wave 3: C6 worker/capability + C7 effect/protection + C8 open position
Wave 4: C9 child-process lifecycle + C10 replay/learning + C11 retention/archive/restore
```

accepted S0는 즉시 hard-block한다. S0가 아닌 FAIL도 D01 implementation closure를 차단하지만 raw evidence는 유지하고
근본 수정 뒤 새 ProofRun으로 다시 실행한다. S0 wave를 통과하지 않은 run에서 downstream PASS를 promotion 근거로
사용하지 않는다.

### 16.10 실행 명령과 증거 위치

현행 regression baseline 명령은 다음과 같다.

```bash
python3 -m pytest -q tests/auto_trade/observe
python3 -m pytest -q tests/auto_trade/app
python3 -m pytest -q tests/auto_trade/infra
python3 scripts/diagnostics/safety_invariant_check.py --paths 00_auto_trade/src/auto_trade tests/auto_trade
```

새 D01 proof harness는 동일 production composition을 사용하되 campaign별 test module과 shared F0~F5 fixtures로
나눈다. concrete 파일명·class signature는 구현계획에서 current package 구조를 다시 읽고 확정하며, 이 설계문서가
존재하지 않는 구현을 이미 만들었다고 주장하지 않는다.

각 실행은 `pipeline/results/session_*`에 사람이 쓴 요약만 남기는 것이 아니라 content-addressed proof bundle과
`RequirementCoverageIndex` 경로·digest를 session result에서 참조한다. Phase/CHECKLIST 완료는 필수 campaign 전체
PASS와 실제 implementation/runtime composition 증거 뒤에만 갱신한다.

### 16.11 최종 결정표

| ID | 결정 | 상태 |
|---|---|---|
| D01-09A1 | proof taxonomy를 PC1~PC8로 고정하고 obligation마다 primary owner 하나 지정 | DECIDED |
| D01-09A2 | F0~F5 fixture topology와 CompositionFingerprint를 사용 | DECIDED |
| D01-09A3 | production-equivalent override는 manifest allowlisted typed port만 허용 | DECIDED |
| D01-09A4 | fault point를 versioned semantic boundary로 등록하고 reached ACK 없는 case는 INVALID | DECIDED |
| D01-09A5 | identity/PIT/seal/atomicity/conservation/duplicate/capability/priority/lifecycle/replay oracle 분리 | DECIDED |
| D01-09A6 | 로그·exception·restart·completed tick 단독 PASS 금지 | DECIDED |
| D01-09A7 | ProofRun/Fixture/FaultAck/Oracle/Trace/Counters/Cleanup/Coverage artifact digest closure 필수 | DECIDED |
| D01-09A8 | PASS/FAIL/INVALID/INCONCLUSIVE 의미를 분리하고 필수 case 비PASS는 closure 차단 | DECIDED |
| D01-09A9 | 정상 trade/no-trade/evaluation failure와 gap/late/conflict/generation을 parameterized campaign으로 검증 | DECIDED |
| D01-09A10 | S0 order/lookahead/kill wave를 먼저 실행하고 accepted S0 즉시 hard-block | DECIDED |
| D01-09A11 | claim/fill/protection crash와 worker/capability/priority를 durable 종단 oracle로 검증 | DECIDED |
| D01-09A12 | child-process shutdown/restart에서 process absence·flock·recovery-only를 검증 | DECIDED |
| D01-09A13 | 네 replay grade를 독립 verdict로 보고 production namespace를 구조적으로 격리 | DECIDED |
| D01-09A14 | 구조 acceptance와 manifest-bound 운영 수치 측정을 분리 | DECIDED |
| D01-09A15 | D01-09 설계 승인과 구현/Phase 완료를 분리하고 coverage index 전 완료 표기 금지 | DECIDED |
| D01-09A16 | SUT oracle 위반은 INVALID로 세탁하지 않고 FAIL+finding으로 추적 | DECIDED |
| D01-09A17 | sealed ObligationCatalog·CaseSpec·raw evidence와 독립 verifier로 verdict 재계산 | DECIDED |
| D01-09A18 | kill/fence를 irreversible fill 전/후 atomic state로 분리해 회계·보호 진실 보존 | DECIDED |
| D01-09A19 | recovery single-flight·quota·owner fence와 scoped restore를 C5에서 종단 검증 | DECIDED |
| D01-09A20 | worker reserved capacity는 P3 전면동결이 아니라 P0/P1 bounded progress로 증명 | DECIDED |
| D01-09A21 | retention/archive/backup/corruption을 C11 mandatory campaign으로 검증 | DECIDED |
| D01-09A22 | full production-composition no-trade·trade/open-position happy path를 C12에서 종단 검증 | DECIDED |
| D01-09A23 | process-tree default-deny egress·attempt ledger와 descendant absence를 구조적으로 증명 | DECIDED |
| D01-09A24 | deterministic ProofCodec·pairwise manifest·digest parity로 재현 가능성 고정 | DECIDED |
| D01-09A25 | C8 open-position ADD/REDUCE/EXIT 경쟁·residual/protection 보존·unrelated-symbol 격리를 mandatory 검증 | DECIDED |
| D01-09A26 | D01-07F01~F22를 stable obligation으로 이관해 primary case 하나와 coverage set equality 강제 | DECIDED |
| D01-09A27 | verifier-owned AcceptanceCaseCatalog와 submitted case set의 양방향 equality 강제 | DECIDED |

D01-09는 대표님이 2026-07-30 승인했다. 따라서 `01_observe`의 D01-01~09 **설계 토론**은 닫혔다. 그러나 현재 코드 기준 구현 상태는 위
baseline처럼 PARTIAL/NOT FOUND 항목이 남아 있다. 필수 campaign 전체 PASS와 evidence bundle closure 전에는
`01_observe 구현 완료`, Phase 완료, promotion-grade evidence 준비 완료를 주장하지 않는다.

D01-09 설계 승인 조건은 이번 검수에서 accepted S0/S1 잔존 0이다. 구현 closure는 별도로 mandatory case 전체
PASS, obligation/case 양방향 set equality, artifact digest closure, independent verifier PASS를 모두 요구한다.
