> ⚠️ **2026-09-23 흡수 표기(lead)**: 이 문서의 계약은 루트 `STRATEGY.md` v3·`ARCHITECTURE.md` v3에 흡수됐다. 관문형 A/B(Arm B admission)·13 crate·19무기 Rust parity는 **기각**, EventEnvelope/PIT/능력 레지스트리/증거 단계/revision/전략 패키지/섀도우 3-arm/이벤트 소싱은 **승계**. 판정 원문 = `docs/research/2026-09-23-scenario-first-v3/01_conflict_matrix_and_answers.md`·`05_weekend_gpt_artifacts.md`. 정본 권위 없음(역사 참조). 2026-09-23 대표님 승인으로 이 폴더(`docs/research/2026-09-23-scenario-first-v3/gpt/`)로 이동.

# CRYPTO FINAL DESIGN vNext — MASTER TARGET

> GPT 통합 설계본 · 2026-09-23
> 대상: C:/Users/ddolm/orca/crypto
> 최종 운용 대상: BTC / ETH / SOL / XRP / BNB 5종, 24/7 public-data paper-shadow
> 통합 근거: 기존 CRYPTO_FINAL_DESIGN_VNEXT, SCENARIO_FIRST_MASTER_SPEC, STRATEGY, ARCHITECTURE, PLAN, AGENTS, research/fast_ab, stockbot-v3 Rust 이관 설계에서 크립토에 맞는 부분
> 문서 성격: 다음 canonical merge를 위한 최종 목표 설계 후보. 이 문서만으로 STRATEGY/AGENTS의 현행 권한이나 실발주 금지선을 조용히 바꾸지 않는다.
> 절대 안전선: 이 저장소는 authenticated order/signature/private endpoint capability를 만들지 않는다. 실제 주문은 목표 범위 밖이다.

## 0. 최종 목표 — 한 문장

무료 공개 시장데이터를 기반으로 5개 핵심 자산의 Digital Twin을 24시간 유지하고, Rust가 Facts → Interpretation → Living Scenarios → Strategy Matching → staged entry → shared capital/risk → shadow execution → campaign management의 모든 매매 의미론을 단독 소유하며, backtest/replay/shadow가 같은 상태전이와 같은 버전 계약을 재사용하고, Python은 연구·통계·Golden 검증·모델 학습에만 사용하며, 어떤 입력·판단·행동·오류·복구 경로도 정의되지 않은 상태가 없도록 만든다.

수익은 플랫폼 완성의 정의가 아니다.
플랫폼 완성은 같은 입력과 같은 버전에서 같은 결정을 재현하고, 데이터 결손·거래소 장애·재시작·부분체결·late data까지 정의된 방식으로 처리하는 것이다.
경제적 목표는 STRATEGY의 M0→M1→M2→M3 측정 사다리에서 별도로 판정한다.

## 0-1. 최종적으로 끝난 모습

CRYPTO_SHADOW_COMPLETE 상태에서는 다음이 동시에 성립한다.

1. BTC/ETH/SOL/XRP/BNB 5개 AssetDigitalTwin이 24/7 동일 schema로 유지된다.
2. live public feed, historical replay, backtest가 동일 Rust domain/state transition을 사용한다.
3. 시장을 먼저 해석하고 경쟁 Living Scenario를 만든 뒤 전략을 선택한다.
4. Strategy는 versioned package이며 core source를 수정하지 않고 추가·비활성·버전업할 수 있다.
5. 포지션은 entry 당시 strategy/scenario/policy/model/config 버전에 pin된다.
6. 모든 판단은 source/provenance/freshness/revision을 역추적할 수 있다.
7. shadow execution은 maker/taker, partial fill, cancel/replace, stale quote, adverse selection을 모델링한다.
8. 재시작 후 durable event/state에서 동일 캠페인과 shadow order 상태를 복구한다.
9. Python legacy decision authority는 0이며 연구자는 canonical Rust kernel을 PyO3로 호출한다.
10. paid data가 없어도 핵심 파이프라인이 동작한다.
11. LLM이 BUY/SELL/사이징/스탑/실행 결정을 소유하지 않는다.
12. 이 저장소에는 실제 주문·서명·private endpoint capability가 없다.

## 0-2. 플랫폼 완성 vs 경제적 성공

플랫폼 배지와 알파 배지를 분리한다.

PLATFORM:
- CONTRACT_COMPLETE
- DATA_COMPLETE
- STATE_COMPLETE
- SCENARIO_COMPLETE
- LIFECYCLE_COMPLETE
- SHADOW_EXECUTION_COMPLETE
- REPLAY_COMPLETE
- RECOVERY_COMPLETE
- LEGACY_AUTHORITY_ZERO
- CRYPTO_SHADOW_COMPLETE

ECONOMIC:
- M0 측정 신뢰
- M1 untouched holdout 비용 후 edge 하한 > 0
- M2/M3/M4는 STRATEGY의 현행 측정 사다리를 따른다
- standalone → CORE combine → regime → cost stress → ablation → untouched validation 순서를 지킨다

플랫폼이 100이어도 수익성이 증명됐다는 뜻이 아니다.
수익성이 높아도 replay/recovery가 깨져 있으면 플랫폼 100이 아니다.

## 0-3. 범위 밖

- 실제 거래소 주문 제출, 서명, API key 기반 계정 접근
- 유료 API가 없으면 멈추는 설계
- LLM이 직접 매매 방향·수량·스탑·주문을 결정하는 설계
- fixed N-bar 하나로 major structure를 정의하는 설계
- Python과 Rust가 동일 매매 규칙을 장기적으로 이중 구현하는 설계
- 전략마다 별도 executor/risk path를 만드는 설계
- 임계값을 근거 없이 detector 본문에 박는 설계
- raw tick/L2를 무제한 영구 저장하는 설계
- 확률 calibration 없이 score를 probability로 부르는 설계
- 미래 liquidation print나 future bar를 과거 feature에 섞는 설계

## 0-4. 불변 설계 원칙

1. Production trading semantics의 단일 소유자는 Rust다.
2. 시장 사실과 해석과 시나리오와 전략을 분리한다.
3. 전략-first가 아니라 scenario-first다.
4. 관측값 A_DIRECT, 재구성 B_RECONSTRUCTED, 모델 C_MODELLED, 추정 D_ESTIMATED를 섞지 않는다.
5. required capability 결손과 optional capability 결손을 구분한다.
6. 동일 Event Tape + 동일 ReleaseBundle + 동일 Strategy Package set은 동일 decision hash를 낸다.
7. state mutation은 단일 경로를 거친다.
8. 리스크 증가와 감소 경로를 분리한다.
9. 미측정은 PASS가 아니다.
10. 데이터가 없으면 값 0으로 세탁하지 않고 UNKNOWN/MISSING/STALE/CONFLICTED로 남긴다.
11. hot path는 bounded state와 incremental dirty DAG를 사용한다.
12. 연구 속도를 위해 의미론을 단순화한 결과는 Golden parity 전 경제적 근거가 아니다.

---

# 1. 최종 판단 파이프라인

Public Sources
→ EventEnvelope
→ Normalize / PIT / Quality / Capability
→ AssetDigitalTwin.Facts
→ MultiScaleStructure
→ Interpretation
→ ScenarioBook
→ Strategy Matcher / Strategy Package
→ Evidence Stage
→ Capital / Risk Approval
→ OrderIntent
→ ShadowExecutionPlan
→ Fill / ExecutionEvent
→ TradeCampaign
→ Attribution / Research
→ 새 Facts로 Scenario revision

동시에 세 개의 feedback loop가 돈다.

Market Loop:
Event → Facts → Structure → Interpretation → Scenario revision

Trading Loop:
Scenario → Strategy Match → Entry/Capital/Risk → Shadow Execution → Campaign

Learning Loop:
Decision/Fill/Outcome → Replay/Attribution → research artifact → 승인된 새 package/policy/model version

중요:
Position 보유 중에도 새 데이터는 다시 Facts → Interpretation → ScenarioBook으로 들어간다.
Position manager가 별도 세계를 만들지 않고 현재 ScenarioBook과 thesis revision을 소비한다.

---

# 2. 언어와 도구

## 2-1. 언어 소유권

| 영역 | 목표 언어 | 권한 |
|---|---|---|
| public WS/REST market ingest | Rust | canonical |
| normalization / PIT / watermark | Rust | canonical |
| bars / L2 / orderflow / derivatives state | Rust | canonical |
| structure / interpretation / scenario | Rust | canonical |
| strategy package compiler/runtime | Rust | canonical |
| capital / risk / campaign / accounting | Rust | canonical |
| shadow execution / replay / backtest execution | Rust | canonical |
| historical import / ETL / research | Python 3.12 | offline |
| statistics / model training / calibration | Python 3.12 | offline |
| Golden migration oracle | 기존 Python V3 | temporary validation authority |
| LLM/text event classification | Python one-shot | context only |
| Desk UI | TypeScript + Svelte 5 | read-only projection |
| API/read model | Rust + Axum | read-only surface |

## 2-2. Rust stack

- Rust 2024 edition, pinned toolchain, Cargo.lock
- Tokio
- Serde
- Prost / Protocol Buffers
- Apache Arrow / Parquet
- DataFusion
- PyO3 + maturin
- Axum
- Reqwest
- tokio-tungstenite
- rusqlite
- tracing

## 2-3. Python stack

- Python 3.12.x
- uv lock
- PyArrow
- Polars
- DuckDB
- Pydantic
- NumPy / SciPy for research where needed
- pytest / ruff / mypy
- canonical Rust wheel via maturin

pandas는 legacy/provider compatibility에만 허용한다.
신규 core feature/decision semantics는 Python으로 재작성하지 않는다.

## 2-4. UI stack

- TypeScript
- Svelte 5
- Lightweight Charts
- Arrow IPC
- Web Worker
- 필요 시 DuckDB-WASM은 local analysis projection에만 사용

UI는 새로운 score/확률/매매판정을 만들지 않는다.
백엔드가 생산하지 않은 값은 backend contract gap이다.

## 2-5. 도구 역할

Arrow = in-memory canonical columnar boundary
Arrow IPC = process/browser bulk transfer
Parquet + ZSTD = immutable historical bulk storage
SQLite WAL = mutable operational state + decision/event ledger
DataFusion = Rust runtime/batch query
DuckDB = research/ad-hoc SQL
Polars = Python research dataframe
PyO3 = Rust canonical semantics를 Python에서 호출하는 경계
Protobuf = 작은 cross-process/versioned contract

v1에는 Kafka/Redis/NATS를 넣지 않는다.
5개 자산 집중 시스템은 in-process bounded Tokio channel + durable store로 충분하며, 실제 병목 증거가 생길 때만 외부 bus를 검토한다.

---

# 3. 프로세스 모델

## 3-1. 상시 프로세스

1. crypto-runtime.exe
- public feed ingest
- sequence/watermark
- AssetDigitalTwin
- feature dirty DAG
- structure
- interpretation
- ScenarioBook
- Strategy Package runtime
- capital/risk
- shadow execution
- TradeCampaign
- replay hook
- observability
- checkpoint/recovery

2. crypto-surface.exe
- Axum read model/API
- Svelte assets
- Arrow/WebSocket delta
- decision provenance
- scenario/campaign/execution visualization
- 매매 state mutation authority 0

## 3-2. 비상시 프로세스

Python research / ETL / model / LLM jobs는 one-shot을 기본으로 한다.
입력 manifest를 읽고 결과 artifact + lineage를 쓴 뒤 종료한다.
장기 Python trading daemon은 목표 구조에서 제거한다.

## 3-3. 실제 execution daemon을 만들지 않는 이유

현재 AGENTS는 실제 주문·서명 capability 자체를 금지한다.
따라서 stockbot처럼 별도 credential-owning execd를 만들지 않는다.
crypto-execution은 Rust crate로 존재하지만 runtime 내부 shadow-only state machine이다.
미래에 거버넌스가 바뀌더라도 이 저장소의 목표 설계에서는 live adapter를 미리 숨겨 넣지 않는다.

---

# 4. 목표 저장소 구조

rust/
- crypto-domain/
- crypto-data/
- crypto-state/
- crypto-scenario/
- crypto-strategy/
- crypto-portfolio/
- crypto-execution/
- crypto-position/
- crypto-replay/
- crypto-store/
- crypto-runtime/
- crypto-surface/
- crypto-py/

strategies/
- schema/
- packages/<STRATEGY_ID>/<VERSION>/

python/
- crypto_research/
- crypto_etl/
- crypto_models/
- crypto_semantic/

ui/
- desk/

data/
- lake/
- decisions/
- outcomes/
- model_registry/
- strategy_registry/
- archive/

legacy/
- Python V3 parity/reference only, migration 완료 뒤 trading authority 0

현재 00_auto_trade의 10단은 의미를 잃지 않고 아래로 이관한다.

| 현행 | 목표 소유 |
|---|---|
| market_data | crypto-data |
| structure | crypto-state |
| strategies | crypto-strategy |
| setup | crypto-scenario + crypto-strategy |
| entry | crypto-strategy + crypto-position |
| risk | crypto-portfolio |
| execution | crypto-execution |
| position | crypto-position |
| research/learn | crypto-replay + Python research |
| research/replay | crypto-replay |
| storage | crypto-store |
| app | crypto-runtime orchestration |

현행 계약 객체 이름은 migration adapter에서 보존할 수 있지만 새 canonical 타입은 crypto-domain이 소유한다.

---

# 5. 핵심 계약 객체

## 5-1. EventEnvelope

모든 외부 입력은 먼저 EventEnvelope가 된다.

필수:
- event_id
- venue
- symbol
- stream_type
- source_event_time
- received_at
- available_at
- venue_sequence
- ingest_sequence
- schema_version
- source_revision
- payload_hash
- provenance_class
- quality_state
- capability_id

시간 네 축을 섞지 않는다.
source_event_time = 원천 사건 시각
received_at = 우리 시스템 수신
available_at = 판단에 실제 사용 가능해진 시각
decision_at = 의사결정 시각

Replay는 wall clock이 아니라 EventEnvelope의 시간과 ordering contract를 소비한다.

## 5-2. AssetDigitalTwin

각 자산은 다음을 보유한다.

MarketFacts
MultiScaleStructureBook
TrendIntelligence
DerivativesState
OptionState
EventContext
ForecastState
ScenarioBook
ExecutionContext
DataQualityState
CapabilityState

Position/Campaign은 자산 state와 분리하되 ScenarioBook을 참조한다.

## 5-3. InterpretationState

- direction
- trend_strength
- trend_location
- trend_health
- trend_maturity
- transition_hazard
- long_room
- short_room
- liquidity_state
- crowding_state
- event_risk
- supporting_evidence
- conflicting_evidence
- coverage

Interpretation은 주문 신호가 아니다.

## 5-4. ScenarioEnvelope

- scenario_id
- scenario_policy_version
- symbol
- side
- kind
- revision
- status
- thesis
- supporting_evidence
- conflicting_evidence
- evidence_score
- calibrated_probability optional
- entry_stages
- invalidation
- targets
- compatible_strategy_families
- required_capabilities
- expiry
- transition_conditions
- created_at / revised_at

## 5-5. Lifecycle contracts

StrategyMatch
EntryIntent
CapitalRequest
RiskApproval
OrderIntent
ShadowExecutionPlan
ExecutionEvent
TradeCampaign
ManageIntent
PositionAttribution

기존 StrategyOpinion / ScenarioCandidate / EntryIntent / RiskDecision / ExecutionEvent / TradeCampaignParent는 migration map으로 대응한다.

---

# 6. Data Plane

## 6-1. 무료 공개 소스가 기본

Tier A market:
- Binance public Spot/Futures WebSocket/REST
- Kraken public WebSocket/REST
- Deribit public options/futures
- Binance public options where available

Tier B official event/macro:
- BLS
- Federal Reserve
- BEA
- Congress.gov
- SEC
- CFTC
- deterministic holiday/month-end/quarter-end/expiry calendar

유료 데이터는 optional enrichment다.
코어 required capability로 선언하지 않는다.

## 6-2. Capability Registry

예:
- TRADE
- OHLCV_1M
- ORDERBOOK_L2
- BOOK_TICKER
- FUNDING
- OPEN_INTEREST
- BASIS
- LIQUIDATION_PRINTS
- OPTIONS_CHAIN
- OPTIONS_IV
- MACRO_EVENT
- REGULATORY_EVENT
- CROSS_ASSET
- DOMINANCE

각 strategy/scenario/model package는 required / optional capability를 선언한다.

unknown_policy:
- BLOCK: 해당 package만 NOT_READY
- DEGRADE: 명시된 대체 의미론 사용
- IGNORE: 해당 축을 쓰지 않는 package

BTC/ETH 옵션 데이터가 있다고 SOL/XRP/BNB까지 OPTIONS_CHAIN required로 만들지 않는다.
하나의 optional provider 장애가 5개 자산 runtime 전체를 죽이면 설계 실패다.

## 6-3. Data quality state

각 capability는 최소 다음 상태를 가진다.

READY
MISSING
STALE
GAPPED
OUT_OF_ORDER
CONFLICTED
DEGRADED
RECOVERING

0이나 빈 문자열로 세탁하지 않는다.

## 6-4. Order book contract

- snapshot + diff sequence
- venue별 checksum 지원 시 검증
- gap 검출 시 즉시 RECOVERING
- gap 상태의 book-derived feature는 READY로 사용 금지
- resync 완료 전 전략이 required L2를 요구하면 해당 전략만 NOT_READY
- best bid/ask, spread, microprice, depth imbalance, OFI, book slope는 같은 coherent book revision을 사용

## 6-5. Bar/Timeframe SSOT

목표 TF:
1m / 3m / 5m / 15m / 30m / 1h / 2h / 4h / 6h / 12h / 1d

3m/2h/6h는 Kraken archive에서 native가 아니므로 deterministic resample을 사용한다.

원칙:
- interval closure와 timestamp label을 명시한다.
- finalized bar와 provisional bar를 구분한다.
- live aggregation과 replay resample이 같은 contract를 쓴다.
- native series와 derived series를 같은 series_id 아래 섞지 않는다.
- trial마다 bar_source_revision을 pin한다.
- late tick correction은 bar revision event로 표현한다.
- historical native TF를 쓰는 연구 arm은 DERIVED_1M arm과 별도 series identity로 비교한다.
- 1m gap을 higher-TF native bar로 몰래 메우지 않는다.

## 6-6. 데이터별 horizon

Price:
1m/5m/15m/30m/1h/4h/12h/24h/3d/7d/30d

OI:
5m/15m/1h/4h/24h + 7d/30d percentile

Funding:
latest/previous/8h cumulative/24h/3d percentile/30d z-score

Liquidation:
1m/5m/15m/1h + 24h/7d baseline

CVD/OFI:
1m/5m/15m/1h/4h + slope/acceleration/divergence

Options:
15m/1h/4h/1d + expiry/term/strike

Macro/Event:
event time + pre/post windows

구조 horizon은 bar count 하나가 아니라 elapsed time + structural scope로 정의한다.

## 6-7. 저장

HOT:
bounded RAM ring buffers / SoA

WARM:
Parquet + ZSTD partition

MUTABLE:
SQLite WAL
- active ScenarioBook
- TradeCampaign
- shadow orders/fills
- reservations
- checkpoints
- decision transitions
- holdout access ledger

COLD:
archive copy. runtime dependency가 아니다.

tick/L2 raw는 retention policy를 적용한다.
entry/exit/flash move/structure break 주변 raw slice만 장기 보존 후보로 승격할 수 있다.

---

# 7. Digital Twin / Structure / Intelligence

## 7-1. Price / Structure

- trades / OHLCV
- VWAP / Anchored VWAP
- adaptive swing high/low
- BOS / CHOCH
- support/resistance zone
- trend ray
- Fibonacci on confirmed swing pair
- Volume Profile / HVN / LVN / POC
- Donchian/ATR/ADX/RSI/MACD/Bollinger/Keltner/Ichimoku는 보조 feature

Major Structure = last 60 bars 같은 shortcut을 금지한다.

Pivot quality는:
displacement + realized volatility + subsequent reaction + elapsed time + volume/orderflow confirmation

RayScore:
anchor quality
+ temporal span
+ reaction quality
+ touch dispersion
+ cross-TF confluence
- violation penalty
- overfit penalty
- age decay

## 7-2. Microstructure

- spread
- microprice
- L2 depth
- depth imbalance
- OFI
- aggressive buy/sell
- CVD
- trade intensity
- sweep
- absorption
- replenishment
- local book slope
- liquidity vacuum
- venue divergence

## 7-3. Derivatives

- mark/index/basis
- funding
- OI level/delta/percentile
- price × OI quadrant
- liquidation prints
- perp/spot CVD divergence
- futures basis/term where public

LiquidationPressureMap은 D_ESTIMATED다.
실제 개인별 liquidation price를 안다고 표현하지 않는다.

## 7-4. Options

BTC/ETH부터 활성화하고 지원 부족 자산은 MISSING/optional로 처리한다.

- expiry
- strike/expiry OI
- ATM IV
- skew
- term structure
- mark IV change
- public Greeks
- gamma/GEX proxy는 D_ESTIMATED

## 7-5. Trend Intelligence 5상태

1. Trend State
2. Trend Location
3. Trend Health
4. Trend Maturity
5. Transition Hazard

상승추세는 LONG permission이 아니다.
하락추세는 SHORT permission이 아니다.

major resistance/support room, maturity, crowding, absorption, event/liquidity 상태가 permission을 따로 결정한다.

## 7-6. Forecast Stack

F1 Direction
F2 Continuation
F3 Transition Hazard
F4 Path
F5 Volatility
F6 Breakout/Failure
F7 Tail Risk

Forecast는 context다.
Forecast가 risk/execution을 우회하지 않는다.

score를 확률이라고 부르지 않는다.
Historical calibration + untouched OOS를 통과한 model artifact만 calibrated_probability를 낼 수 있다.

---

# 8. Scenario-first가 canonical 판단 순서다

## 8-1. 네 계층

Facts:
관측/재구성 사실

Interpretation:
현재 시장을 해석한 상태

Living Scenarios:
서로 경쟁하는 미래 경로

Strategy Matching:
Scenario를 실행할 적절한 기존 playbook/package 선택

전략 detector가 시장 전체를 다시 해석하지 않는다.
전략은 typed facts/interpretation/scenario를 소비한다.

## 8-2. 복수 Scenario

예:
A support sweep → reclaim → rebound LONG
B support acceptance break → continuation SHORT
C support hold but no impulse → RANGE/WAIT

한 시점에 하나의 narrative만 강제하지 않는다.
Scenario는 supporting/conflicting evidence를 함께 보유한다.

## 8-3. Scenario revision

새 사실이 들어오면:
- 유지
- probability/evidence revision
- transition
- invalidate
- expire
- replace

를 명시적 이벤트로 저장한다.

과거 thesis를 조용히 덮어쓰지 않는다.
revision chain이 남아야 한다.

## 8-4. 단계적 진입

SCOUT
→ CONFIRMATION
→ CONVICTION

추가 진입은 가격이 불리해졌기 때문이 아니라 새로운 증거가 늘었기 때문에만 가능하다.

예:
SCOUT = sweep + reclaim
CONFIRMATION = higher-low + spot/CVD recovery + OI stabilization
CONVICTION = higher-TF structure break + retest hold

각 단계는 별도 CapitalRequest를 만든다.
기존 캠페인의 총 위험과 청산 거리와 실행비용을 다시 계산한 뒤 승인한다.

---

# 9. Strategy Package

## 9-1. source

strategies/packages/<STRATEGY_ID>/<VERSION>/strategy.toml

## 9-2. 최소 선언

identity/version
compatible_scenarios
required_capabilities
optional_capabilities
unknown_policy
feature_refs
interpretation_constraints
entry_stages
trigger_contract
invalidation_contract
target_contract
capital_request_policy
position_policy
exit_policy
execution_requirements
validation_contract

## 9-3. compile

strategy.toml
→ schema validation
→ capability validation
→ feature/type validation
→ scenario compatibility validation
→ state-transition validation
→ invariant validation
→ freeze
→ fingerprint
→ StrategyPackageV1

산출:
strategy.spkg.pb
strategy.spkg.json
manifest.json

manifest:
package_id
strategy_id
version
compiler_version
source_hash
config_hash
feature_revision
scenario_policy_compat
engine_compatibility
created_at

## 9-4. position pin

position 개시 시 최소 다음을 pin한다.

strategy_package_id
strategy_package_hash
scenario_id/revision
scenario_policy_version
interpretation_policy_version
position_policy_version
execution_model_version
cost_model_version
config_hash
release_bundle_id

새 package가 배포되어도 열린 포지션은 자동 mutation하지 않는다.
explicit migration event가 없으면 entry 당시 pin을 유지한다.

## 9-5. 전략 확장 등급

Tier A:
기존 facts/features/policies만 사용.
core edit 0으로 package 추가 가능.

Tier B:
새 feature/provider/interpretation primitive가 필요.
stable extension contract로 추가.

Tier C:
새 execution/accounting/market semantics가 필요.
platform change로 분류하고 contract freeze를 다시 검토.

## 9-6. 기존 전략과 C-E1

C-E1은 LAB에서 직접 수정하지 않는다.
새 alpha는 독립 candidate로 만들고 standalone → CORE combine을 거친다.

기존 19 weapon / 5 family 의미론은 migration 시 Golden parity로 보존한다.
Scenario-first 실험을 위해 baseline detector를 몰래 단순화하지 않는다.

---

# 10. Portfolio / Risk / Campaign

## 10-1. Shared capital

모든 candidate가 따로 계좌를 가진 것처럼 행동하지 않는다.
한 shared capital ledger에서 경쟁한다.

입력:
- available capital
- reserved capital
- current campaign exposure
- pending shadow fills
- symbol/cross-symbol exposure
- margin/liquidation feasibility
- expected cost
- strategy/scenario quality
- evidence stage

출력:
CapitalGrant 또는 DenialReason

## 10-2. 리스크 철학

현행 STRATEGY D-8을 보존한다.

기본 correctness 계약:
- manual kill 유지
- thesis invalidation required
- data eligibility required
- liquidity eligibility required
- duplicate/idempotency guard required
- exchange precision/margin/liquidation feasibility required

고정 daily-loss / heat / cluster limit는 policy version이 enabled일 때만 발화한다.
비활성 정책을 코드 상수로 우회 부활시키지 않는다.

고정 상한이 비활성이라고 수량 무제한이 되는 것은 아니다.
가용 자본, 증거금, 청산 거리, 유동성 용량, 보호 정합, 총 비용은 항상 실행 가능성을 제한한다.

## 10-3. Campaign

하나의 거래 아이디어는 하나의 TradeCampaign이다.
SCOUT/CONFIRMATION/CONVICTION leg가 하나의 parent campaign에 귀속된다.

관리 입력:
- current ScenarioBook
- thesis revision
- structure
- transition hazard
- execution state
- realized/unrealized PnL
- funding/cost
- new event context

관리 출력:
HOLD
ADD_REQUEST
REDUCE
EXIT
TIGHTEN_PROTECTION
EXTEND_TARGET
WAIT

전략은 신규 진입기이면서 열린 campaign에 evidence를 공급하는 sensor 역할도 할 수 있다.
그러나 동일 campaign의 policy ownership은 한 곳에만 둔다.

## 10-4. 리스크 경로

Risk increasing:
EntryIntent 또는 ADD_REQUEST
→ CapitalRequest
→ RiskApproval
→ ShadowExecution

Risk reducing:
Position
→ ShadowExecution

risk-reducing action이 stale advisory 때문에 막히면 안 된다.
kill은 신규 위험만 차단하고 보호 축소/청산은 허용한다는 현행 계약을 유지한다.

---

# 11. Shadow Execution

## 11-1. 현재 범위

실제 주문이 아니다.
OrderIntent → ShadowExecutionPlan → ExecutionEvent만 존재한다.

## 11-2. maker-first는 원칙이 아니라 비교 정책

무조건 best bid maker 금지.
무조건 taker 금지.

LimitPricePolicy 입력:
- fair price
- microprice
- spread
- top-N imbalance
- short-horizon alpha
- volatility
- queue estimate D_ESTIMATED
- support/resistance room
- expected move
- urgency
- remaining setup lifetime
- event/liquidity state

## 11-3. fill model

최소 세 arm을 보존한다.

1. Simple/TOB baseline
2. L2 queue-aware
3. Pessimistic stress

공통:
- partial fill
- queue position estimate
- cancel/replace
- cooldown
- stale quote
- adverse selection
- time-to-fill
- alpha decay
- fee/funding/slippage
- post-only reject semantics
- marketable-limit/IOC/FOK는 shadow capability로만 모델링

실제 private endpoint는 만들지 않는다.

## 11-4. execution counterfactual

각 결정에서 가능하면:
maker path
taker-like shadow path
no-trade path

를 비교해 execution alpha와 strategy alpha를 분리한다.

---

# 12. Event / LLM Intelligence

## 12-1. EventCalendar

필드:
event_id
source
category
scheduled_at
released_at
expected
actual
previous
asset_scope
impact_class
surprise
provenance
stale_after

scheduled:
CPI/PCE/NFP/FOMC/expiry/holiday/month-end/quarter-end

unscheduled:
exchange/protocol/regulatory/news events

## 12-2. 숫자는 LLM 없이

CPI actual vs expected
funding
OI
ETF flow
unlock quantity
volatility
market response

같은 숫자는 deterministic code가 판단한다.

## 12-3. LLM Authority = 0

LLM은 text event를 typed context로 바꾸는 advisor다.

EVENT_IMPACT_ASSESSMENT:
affected_symbols
affected_thesis_refs
impact_type
severity
confidence
evidence_refs
contradiction_to_thesis
requires_human_review
abstain_reason

LLM output은 BUY/SELL/ADD/REDUCE/order를 반환하지 않는다.

invalid JSON / timeout / empty / low confidence:
- context를 UNKNOWN으로 남긴다.
- deterministic runtime은 계속 돈다.
- critical event context를 required로 선언한 package만 unknown_policy에 따라 NOT_READY/degrade된다.
- 무관한 package를 전체 중단시키지 않는다.

---

# 13. State / Storage / Event Sourcing

## 13-1. 결정 전이만 durable event sourcing

모든 tick을 SQLite event로 남기는 것이 아니다.
다음 전이는 durable하게 남긴다.

FactsRevision
StructureRevision
InterpretationRevision
ScenarioCreated
ScenarioRevised
ScenarioInvalidated
StrategyMatched
CapitalReserved
EntryIntent
OrderIntent
ShadowOrderCreated
FillObserved
ManageIntent
PositionClosed
CapabilityDegraded
CapabilityRecovered
HumanOverride
Checkpoint

read model은 캐시다.
authoritative history는 event/state ledger다.

## 13-2. Semantic fingerprint

판단 의미를 식별한다.

engine_version
domain_schema_hash
feature_revision
structure_policy_version
interpretation_policy_version
scenario_policy_version
strategy_package_set_hash
position_policy_version
execution_model_version
cost_model_version
config_hash
model/calibration versions

## 13-3. ReleaseBundle

실행 artifact identity를 식별한다.

git commit/tree hash
Rust toolchain
Cargo.lock hash
Python lock hash
schema hashes
binary/wheel checksum
Strategy Package set hash
config hash
model artifacts
dataset manifest refs

Semantic fingerprint는 의미 identity다.
ReleaseBundle은 build identity다.
둘을 같은 것으로 취급하지 않는다.

## 13-4. cache correctness

cache key는 최소:
input data revision
feature version
calendar/event revision
config hash
engine version

TTL만으로 correctness를 주장하지 않는다.
source correction/backfill은 dependency DAG를 따라 invalidate한다.

---

# 14. Incremental Performance Architecture

## 14-1. Dirty DAG

TradeEvent
→ price/orderflow local nodes

DepthDelta
→ book/microprice/OFI

CandleFinalized
→ 해당 TF structure

ConfirmedPivot
→ 관련 zone/ray/fib/profile

OI/Funding
→ derivatives state

OptionUpdate
→ option state

Macro/Event
→ event-risk context

StructureBreak
→ interpretation/scenario invalidation

BTC 1m trade 때문에 ETH 4h structure를 다시 계산하지 않는다.

## 14-2. hot path

- bounded ring buffer
- SoA primitive arrays
- preallocated scratch where useful
- bounded Tokio channels
- no unbounded task spawning
- no full-history dataframe recompute
- no SQLite per-tick write
- no Python call in live hot path

## 14-3. backpressure

stream별 priority를 둔다.

P0:
sequence recovery / book integrity / fill/campaign safety state

P1:
trade/depth/finalized bar/current OI/funding

P2:
options/event/cross-venue enrichment

P3:
UI/analytics projection

과부하 때 P3를 늦출 수 있어도 P0 ordering을 버리면 안 된다.

## 14-4. 성능 수치

현재 research/fast_ab의 7,958 rows 약 70ms는 feasibility evidence일 뿐 production SLO가 아니다.

성능 budget은 먼저 측정하고 잠근다.

필수 측정:
ingest lag p50/p95/p99
state-update latency
scenario-revision latency
shadow-decision latency
RSS/private commit
allocation rate
SQLite commit latency
Parquet write/compaction
disk growth/day
recovery time
replay throughput

근거 없이 임의 latency 숫자를 정본으로 박지 않는다.

---

# 15. Research / Validation Architecture

## 15-1. 두 plane

Fast Research Plane:
immutable FactSchema
→ Rust batch/hot loop
→ candidate A/B
→ shared lifecycle/accounting
→ event trace

Golden Validation Plane:
기존 Python production-semantic replay
→ PIT/fill/risk/accounting/parity oracle

원칙:
Fast Plane은 Golden parity 전 경제적 근거가 아니다.
Python Golden은 migration oracle이지 장기 production owner가 아니다.

## 15-2. 현재 fast_ab 역할

C:/Users/ddolm/orca/crypto-scenario-v1/research/fast_ab는
Rust semantics port와 parity를 검증하는 실험장이다.

A_pullback detector에서 확인한 Golden parity 작업은 canonical Rust 이관의 좋은 template이다.

하지만 research/fast_ab를 영구 두 번째 trading engine으로 남기지 않는다.
검증된 primitive/contract는 canonical rust workspace로 흡수한다.

## 15-3. 장기 연구 경로

Python researcher
→ Parquet/Arrow dataset
→ crypto-py PyO3 canonical kernel
→ experiment/report

같은 strategy/structure semantics를 Python으로 다시 쓰지 않는다.

## 15-4. 검증 순서

1. provenance/data integrity
2. Python↔Rust semantic parity
3. standalone
4. CORE combine
5. regime
6. cost/funding/slippage stress
7. ablation
8. shared-capital portfolio replay
9. untouched OOS
10. forward shadow

C-E1은 LAB에서 직접 수정하지 않는다.

## 15-5. Holdout governance

holdout_id
opened_at
opened_by
trial_id
strategy/package version
feature revision
policy versions
cost model
reason

을 append-only ledger에 남긴다.

한번 본 holdout을 untouched라고 다시 부르지 않는다.

## 15-6. Golden Decision Tape

동일 Tape + 동일 semantic fingerprint
→ 동일 Scenario revisions
→ 동일 Strategy matches
→ 동일 intents
→ 동일 shadow fills given same execution seed/model
→ 동일 terminal accounting

불일치하면 divergence axis를 기록한다.
값이 다르다는 사실만 남기지 말고 어떤 contract axis가 달랐는지 남긴다.

---

# 16. 관측 / UI

UI는 봇의 판단을 설명하는 read-only projection이다.

필수 화면 축:
1. Market / 5 Asset Digital Twin summary
2. Multi-TF Structure
3. Derivatives / Options / Microstructure
4. Interpretation
5. Living Scenario Book
6. Strategy Match / why-not
7. Capital / Risk / Reservations
8. Shadow Orders / Fill simulation
9. TradeCampaign timeline
10. Replay / Attribution / Research evidence
11. Data quality / Capability readiness
12. Runtime health / Recovery

홈 화면에서 꼭 답해야 하는 질문:
- 지금 5개 자산 각각 무슨 상태인가?
- 어떤 Scenario가 경쟁 중인가?
- 왜 거래했거나 왜 안 했는가?
- 어떤 데이터가 missing/stale인가?
- 어떤 Strategy Package와 policy version이 판단했는가?
- 포지션을 왜 추가/축소/보유했는가?
- shadow 주문은 왜 그 가격과 방식인가?
- 재시작/장애 이후 상태가 정상 복구됐는가?

UI에서 계산을 새로 만들지 않는다.

---

# 17. Fault / Recovery

반드시 정의할 failure matrix:

- WS disconnect
- REST timeout
- sequence gap
- L2 checksum fail
- duplicate event
- out-of-order event
- late event
- stale provider
- conflicting venue data
- OI/funding gap
- options source missing
- macro source missing
- clock jump
- process crash
- SQLite busy/lock
- disk low
- corrupt Parquet partition
- partial shadow fill
- cancel/replace race
- restart with pending shadow order
- restart with open campaign
- checkpoint corruption
- config/schema version mismatch
- model artifact missing
- Strategy Package incompatible

복구 원칙:
- 모르는 상태를 정상으로 가장하지 않는다.
- required capability 결손은 관련 package만 멈춘다.
- risk-reducing campaign action은 가능한 한 유지한다.
- checkpoint는 event ledger와 대사한다.
- cold boot는 마지막 durable checkpoint + 이후 events로 state를 재구성한다.
- 복구 전후 semantic fingerprint가 다르면 자동 continuation을 금지하고 explicit migration/reconciliation을 요구한다.

---

# 18. CRYPTO PLATFORM-100

## 10 — CONTRACT FREEZE

완료:
EventEnvelope
Pit/time contract
Capability Registry
DataQuality
bar/resample
AssetDigitalTwin
ScenarioEnvelope
StrategyPackageV1
lifecycle IDs
semantic fingerprint
storage schemas
version/migration rules

Acceptance:
문서와 코드 계약 trace가 존재하고 충돌 0.

## 20 — DATA PLANE

완료:
Rust public feed adapters
trade/depth/book/OI/funding/options/events
watermark/sequence/recovery
deterministic bars
Arrow/Parquet/SQLite boundaries
retention

Acceptance:
같은 raw tape → live aggregation/replay normalized facts 동일.

## 30 — DIGITAL TWIN

완료:
5 assets
multi-scale structure
microstructure
derivatives
options capability
trend intelligence 5-state
forecast context
dirty DAG

Acceptance:
fixed-N major structure shortcut 0.
required fact lineage 100% 추적.

## 40 — SCENARIO + STRATEGY PACKAGE

완료:
Facts → Interpretation → competing ScenarioBook
Scenario revisions
Strategy compiler/runtime
Tier A package core edit 0
SCOUT/CONFIRMATION/CONVICTION
Acceptance:
Golden baseline semantics parity.
uncalibrated probability label 0.

## 50 — LIFECYCLE / CAPITAL / CAMPAIGN

완료:
shared capital
reservation
risk correctness gates
entry/add/reduce/exit
campaign pinning
accounting
funding/cost
position recovery

Acceptance:
부분체결/재시작/동시 candidate에서도 capital/accounting invariant 보존.

## 60 — SHADOW EXECUTION REALISM

완료:
maker/taker policy
3 fill arms
partial
cancel/replace
adverse selection
queue estimate
stale quote
execution counterfactual

Acceptance:
실제 order/private/signature capability 0.
동일 execution model+seed에서 deterministic replay.

## 70 — VALIDATION ENGINE

완료:
Golden Decision Tape
Python↔Rust parity
Fast Research Plane
L1/L2/L3 replay
holdout ledger
ablation
cost stress
shared capital
untouched OOS

Acceptance:
NOT_RUN을 PASS로 표기하는 경로 0.

## 80 — HUMAN / OPS

완료:
Axum/Svelte read-only surface
provenance/why-not
capability/data health
supervisor
checkpoint
graceful shutdown
storage compaction
backup/restore test

Acceptance:
로그 탐정 없이 현재 판단과 원천을 화면에서 추적 가능.

## 90 — FAULT / RECOVERY / SOAK

완료:
§17 failure matrix 전수
burst/backpressure
provider degrade
process restart
restore replay
multi-day continuous shadow soak

기본 종결 증거는 최소 5일 연속 shadow soak로 둔다.
중간에 unreconciled divergence가 발생하면 soak clock을 다시 시작한다.

## 95 — LEGACY AUTHORITY ZERO

완료:
Python V3가 신규 trading decision/write를 만들지 않는다.
legacy는 fixture/oracle/archive만 담당.
구 Python daemon 자동기동 0.
동일 규칙의 Python 재구현 0.

## 100 — CRYPTO_SHADOW_COMPLETE

다음이 모두 green이어야 한다.

1. 5 AssetDigitalTwin 24/7
2. required capability READY 또는 명시적 package NOT_READY
3. 동일 Tape/Bundle/package → 동일 decision hash
4. replay/backtest/shadow canonical Rust semantics
5. Scenario-first lifecycle E2E
6. shared capital/accounting invariant
7. shadow execution realism
8. fault/recovery matrix green
9. 5일 soak green
10. Tier A Strategy Package 추가 core edit 0
11. legacy Python decision authority 0
12. actual order/signature/private capability 0

100 이후 남는 일은:
- [R] alpha/strategy research
- [T] parameter tuning
- [M] model/calibration research
- 새 Tier B/C capability가 필요할 때만 platform change

---

# 19. 현재 V3에서 이관하는 방법

Big-bang rewrite를 금지한다.

Phase A:
현행 Python V3를 Golden oracle로 동결
input/output/audit lineage 보강

Phase B:
Rust domain/data pure kernel
parity fixture

Phase C:
Digital Twin + Interpretation

Phase D:
ScenarioBook + Strategy Package

Phase E:
capital/risk/campaign/shadow execution

Phase F:
Golden Decision Tape로 bounded dual-run parity

Phase G:
Rust가 canonical shadow owner
Python은 research/oracle-only

Phase H:
legacy trading authority 제거
cold boot / soak / Platform-100

dual runtime은 parity 기간에만 허용한다.
장기간 두 시스템을 같이 상주시켜 리소스와 의미론을 이중화하지 않는다.

---

# 20. 기존 설계 흡수표

| 기존 설계 | 최종본 처리 |
|---|---|
| ARCHITECTURE 10단 | 의미 보존, Rust crate ownership으로 재배치 |
| STRATEGY §0~§23 | 매매 목표·정책·playbook·risk·검증 원칙 보존 |
| CRYPTO_FINAL_DESIGN 9/20 | Digital Twin, free data, provenance, dirty DAG, maker-first, Arrow/DataFusion 구조 보존 |
| SCENARIO_FIRST_MASTER_SPEC | 판단 순서의 canonical 상위 구조로 승격 |
| research/fast_ab | migration/parity lab로 흡수, 영구 두 번째 engine 금지 |
| Kraken historical archive | research data source, source revision과 gap 품질을 pin |
| C-E1 | LAB 직접 수정 금지, CORE baseline으로 보존 |
| Alpha Zoo | 독립 alpha factory로 유지, validation ladder 필수 |
| stockbot Rust 설계 | Rust/Python/TS 권한, Strategy Package, Arrow/Parquet/SQLite, semantic fingerprint, Platform ladder만 크립토에 맞게 채택 |
| stockbot live broker 분리 | 크립토에는 미채택. 현재 저장소는 live capability 자체가 금지 |

---

# 21. 크립토와 stockbot의 의도적 차이

1. Stockbot은 provider ingestion 일부가 Python이어도 되지만 Crypto live ingest는 Rust가 우선이다.
이유: 24/7 WS, L2 sequence, microstructure가 core state이기 때문이다.

2. Stockbot은 실제 broker dry/live 경계를 설계하지만 Crypto는 현 governance상 actual execution capability를 만들지 않는다.

3. Crypto는 5개 자산 집중이므로 거대한 distributed message bus보다 in-process bounded event architecture를 우선한다.

4. Crypto는 options capability가 자산별로 비대칭이므로 capability readiness가 필수다.

5. Crypto는 funding/OI/liquidation/book state가 first-class market facts다.

---

# 22. Claude 최종 검토 프로토콜

Claude는 이 문서를 바로 코드로 옮기지 않는다.
먼저 설계 검토를 수행한다.

읽기 순서:
1. CRYPTO_FINAL_DESIGN_VNEXT.md
2. SCENARIO_FIRST_MASTER_SPEC.md
3. STRATEGY.md
4. ARCHITECTURE.md
5. PLAN.md
6. AGENTS.md
7. research/fast_ab 실제 코드/fixtures
8. 현재 00_auto_trade call path

Claude 검토 산출물:

A. Conflict Matrix
- 이 문서 vs STRATEGY
- 이 문서 vs AGENTS
- 이 문서 vs 현행 code
- Scenario-first vs 기존 Hypothesis/ScenarioCandidate 중복

B. Missing Contract
- time/PIT
- data quality
- capability
- state transition
- campaign/accounting
- execution
- recovery
- replay
- versioning

C. Complexity Audit
- 과도하게 쪼갠 crate/process가 있는가
- 실제 hot path 병목과 무관한 기술이 있는가
- 더 단순한 구조로 같은 invariant를 지킬 수 있는가

D. Semantic Audit
- 기존 19 weapons / 5 family / C-E1 의미가 보존되는가
- Interpretation과 detector 책임이 겹치는가
- Scenario revision과 position management ownership이 겹치는가

E. Performance Audit
- allocation
- serialization
- Python boundary
- SQLite hot path
- Arrow copy
- orderbook update
- dirty DAG
- replay throughput

F. Validation Audit
- parity 표본이 candidate만 보고 abstain을 놓치지 않는가
- hidden lineage가 전부 저장되는가
- holdout contamination 가능성이 없는가
- Fast Plane이 Golden semantics를 단순화하지 않는가

G. Ops Audit
- restart
- sequence resync
- checkpoint
- backpressure
- disk growth
- corrupt data
- stale provider

심각도:
P0 = 의미론/미래누출/회계/복구/권한 위반
P1 = Platform-100 blocker
P2 = 유지보수/성능/관측 개선
R = research improvement

Claude는 단순 동의하지 말고 반증을 시도한다.
그러나 owner가 확정한 C-E1 불변, live-order 금지, public-data core, scenario-first 목표를 조용히 바꾸지 않는다.

검토 뒤에만 canonical STRATEGY / ARCHITECTURE / PLAN merge안을 제시한다.

---

# 23. 최종 판단

이 프로젝트의 최종 형태는 전략을 많이 붙인 Python 봇이 아니다.

시장 전체를 Rust가 지속적으로 관측하고,
사실과 해석을 분리하고,
여러 미래 Scenario를 동시에 유지하고,
그 Scenario에 맞는 versioned Strategy Package를 선택하고,
증거가 늘어날 때만 자본을 추가하고,
shared capital과 deterministic correctness gate를 거친 뒤,
실제 주문 capability 없이 production-shaped shadow execution을 재현하고,
그 모든 판단을 같은 engine으로 replay/backtest하며,
장애와 재시작 뒤에도 동일 의미를 복원하는
24/7 Scenario-first Crypto Trading Research Runtime이다.

완성 후 반복되는 일은 플랫폼 재설계가 아니라
새 alpha/package 연구 → 검증 → shadow promotion → 성과 추적이다.
