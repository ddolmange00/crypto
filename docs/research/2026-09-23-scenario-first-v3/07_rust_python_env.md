---
type: research
status: active
owner_id: product-lead
updated: 2026-09-23
tags: [crypto, v3.1, design-evidence]
---

> **정본 아님.** 정본 = 루트 `STRATEGY.md`·`ARCHITECTURE.md`·`PLAN.md`·`plan/scenario_first_v3.md`(2026-09-23 v3.1 반영). 이 파일은 Rust/Python 환경 설계 원문 보존(D-6).

# v3 Rust·Python 환경 상세 설계

작성 기준: independent-review / architecture-reviewer 슬롯, 2026-09-23 12:14 KST, 읽기 전용.

## 결론

1. **분담 원칙 후보는 유지하고 세 곳을 고칩니다.** 유지하는 부분은 "Rust = 결정을 만들거나 재생하는 모든 것, Python = 오프라인, Python 원장 쓰기 0"입니다. 고치는 곳은 다음 셋입니다.
   - ① Python은 원장에 쓰지 않지만 결정의 **입력 후보** 4종(레이크 native 파티션, ModelArtifact, LLM outbox, 운영자 명령 inbox)을 씁니다. 4종 모두 Rust 관문이 검증해야 커널 입력이 됩니다.
   - ② Python↔Rust 주 경계는 PyO3가 아니라 **프로세스와 파일**입니다(`crypto-runtime replay` CLI → Parquet / Arrow IPC / 정준 JSONL). PyO3는 소형 순수 함수 호출에만 씁니다.
   - ③ Arm A Python은 golden oracle로만 씁니다. `.venv-win`에서 읽기 전용으로 실행합니다.
2. **crate는 10개를 유지하고 의존을 재배치합니다.**
   - `crypto-data`는 IO가 없는 순수 crate로 바꿉니다.
   - 네트워크 코드는 `crypto-runtime`의 feature `live`로 옮깁니다.
   - Parquet·SQLite는 `crypto-store`만 다룹니다.
   - DataFusion은 `crypto-store`의 비기본 feature `sql`로 격리합니다(소비자 0).
   - `rand`는 제거합니다.
   - `crypto-surface`는 store에 의존하지 않고 readmodel 파일만 읽습니다.
   - `crypto-py`는 runtime에 의존하지 않습니다.
3. **결정론 헌장.**
   - 수치: 가격 i64 1e-8, 수량 i64 1e-8, 거래량 i128 1e-8, 금액 i128 1e-16(px×qty 정확 곱), 비율 i64 1e-8, 시각 i64 µs UTC.
   - 봉: 반개구간 `[open, open+interval)`, 라벨 = open.
   - 실행: 커널은 단일 스레드 step, 1m 경계마다 barrier, BTreeMap과 안정 정렬만 씁니다.
   - 부동소수: 통계에만 쓰고 연산은 `+ − × ÷ sqrt`로 제한합니다.
   - 해시: SHA-256 + 정준 JSON 부분집합(float 금지).
   - 식별자: RunKey와 DecisionHash 체인을 분리합니다. 난수는 쓰지 않습니다.
4. **진행률 0~100은 PLAN ID와 1:1인 사다리로 둡니다.** "실행 증거가 green인 마지막 지점"만 셉니다. 현재 위치는 **0% 미달**입니다. 동결 조건 4개 중 skeleton `cargo check` PASS 1개만 충족했습니다(세션 기록 기준, 재실행하지 않음).
5. **착수 차단 요인 2개.**
   - 디스크: C: 여유 **14.2GB**(11:46 KST 실측), G: 13.5GB입니다. target을 옮길 드라이브가 없습니다. 빌드 게이트(여유 ≥ 30GB, `# unverified initial`)는 FAIL입니다.
   - 봇 가동: lead 실측으로 PID 31784가 가동 중입니다. '봇 가동 중 무거운 빌드·테스트 금지' 게이트도 FAIL입니다.
   - C: 감소 원인은 Arm A 주 DB가 아닙니다. 11:46 KST 실측 크기가 lead 수치와 같습니다(runtime.sqlite3 23,227,363,328B, mtime 08:45). 원인은 미확인입니다.
6. **finding 41건(RP-01~21, SAF-01~20)을 전부 반영했습니다.** 반영 위치는 §10에 있습니다. 새로 발견한 7건(NEW-01~07)은 §10-2에 따로 적었습니다.

---

## §0. 확인한 범위와 실측

| 항목 | 실측·근거 |
|---|---|
| 워크스페이스 | `rust/Cargo.toml:16` default-members에 crypto-py 제외 · `:36-39` release `codegen-units=1, lto="thin", debug=1` · `:41-42` dev `opt-level=0` |
| 현재 의존 | `crypto-data/Cargo.toml:11-20`(arrow·crypto-store·parquet·reqwest·tokio rt-multi-thread·tokio-tungstenite) · `crypto-map:12`(crypto-data) · `crypto-store:13`(datafusion 55.1.0)·`:15`(rusqlite bundled) · `crypto-shadow:15`(rand 0.10.3) · `crypto-surface:13`(crypto-store) · `crypto-py:19`(crypto-runtime) · `crypto-runtime:18`(tokio full) |
| Cargo.lock | 패키지 406개. sha2 0.11.0 · blake3 1.8.7 · ring 0.17.14 · aws-lc-rs 1.18.1 · rand 0.9.5와 0.10.3 두 벌 · arrow/arrow-ipc/parquet 59.3.0 · pyo3 0.29.2. `hmac`·`ed25519*`·`signature`·`rsa`·`jsonwebtoken` crate 0개 |
| 빌드 산출 | `rust/target` 5.8G. arrow 기본 feature에 `ipc` 포함. arrow-ipc의 `zstd` feature는 datafusion 경유 빌드에서만 켜짐. pyo3 fingerprint 0개 = 한 번도 빌드되지 않음 (`target/debug/.fingerprint/*/lib-*.json`) |
| Python | uv 0.12.2. 전역 3.12.10: pyarrow 25.0.1 · duckdb 1.5.5 · polars 1.44.2 · pydantic 2.13.4 · numpy 2.5.2 · scipy 1.18.1 · pytest 9.1.1 · maturin 1.15.0 · hypothesis 없음. `.venv-win` 3.12.10: pytest 9.1.1 · hypothesis 6.165.2 · numpy 2.5.1 · pandas 3.0.5, duckdb·pyarrow 없음 |
| 없는 경로 | `python/` · `uv.lock` · `tests/v3` · `config/v3` · `strategies/` · `data/lake` 모두 없음 |
| Arm A primitive | `risk/models.py:715` `_STEP_SNAP_FRACTION = Decimal("1e-9")` · `:778` `quantize_quantity`("NEVER rounded up") · `:800` `meets_venue_minimums`(`_VENUE_MINIMUM_TOLERANCE = 1e-9`) · RiskApproval에 `kill_epoch` 필드 존재 |
| Arm A 지도 | `structure/profile.py:105-106` `int(...)` 절단 + `min(bins-1, max(0,…))` · `:234` 내장 `sum` · `:248` `max(range(...), key=...)` |
| 랩 시각 단위 | `research/lab/backtest/target_playbooks_v1/models.py:1` "timestamps are UTC epoch seconds" · `research/lab/strategy_campaign_bt/data/kraken_resample.py:18` "open timestamp, UTC seconds" |
| 랩 golden 선례 | `target_playbooks_v1/export_golden_rust.py`: pickle → struct `<qddddq` f64로 저장, 레포 밖 `C:\Users\ddolm\orca\DDOL-X\...golden_events.bin`에 씀 → v3 golden 형식으로 재사용 금지(NEW-07) |
| 디스크 | C: 사용 938.3GB, 여유 14.2GB · G: 여유 13.5GB (11:46 KST, `Get-PSDrive`) |
| 실행하지 않은 것 | cargo(check/test/clippy/build), pytest, 봇 제어 전부. 금지 규칙에 따름 |

---

## §1. 분담 원칙과 판단표

### 1-1. 원칙(수정본)

| # | 원칙 | 근거 |
|---|---|---|
| P-1 | Rust가 소유하는 것: 결정을 만들거나 재생하는 코드 전부, **커널 입력의 순서를 정하는 코드**(라이브 ingest·barrier·tape 기록), 원장·체크포인트·holdout 원장의 **유일 writer** | 라이브 ingest를 Python으로 두면 커널이 소비한 순서를 같은 프로세스에서 기록할 수 없음(RP-07·SAF-10). 단일 writer(SAF-16) |
| P-2 | Python은 오프라인 one-shot만 맡음: 원천 적재(native만), 통계·절제·보정·리포트, LLM 텍스트 분류, Arm A golden 생성 | ARCH:91 |
| P-3 | Python이 쓰는 파일은 4종이고 전부 "후보"임: ① 레이크 native 파티션+매니페스트 ② ModelArtifact ③ ClassificationEnvelope outbox ④ 운영자 명령 inbox(ctl). Rust 관문(`lake verify` 봉인, artifact 로더, outbox 재검증, inbox 수집)이 받아들여야 커널이 봄 | RP-04·RP-15·SAF-15·SAF-01 |
| P-4 | 주 경계 = 프로세스와 파일. PyO3는 순수 함수만 노출하고 live·원장 경로는 없음 | RP-14 보정안(GIL·패닉·Windows 휠 위험 제거) · SAF-16 |
| P-5 | 같은 의미를 두 언어로 구현하지 않음. 예외 2개: ⓐ parity 참조(Arm A oracle, 동결) ⓑ 정준 인코딩(양쪽 필수, 교차 golden으로 바이트 동일 강제) | RP-06·RP-11·RP-15 |
| P-6 | SQL 엔진은 결정 경로에 들어가지 않음. 연구 SQL = DuckDB, Tape 조립 = Rust k-way merge | RP-10 |

### 1-2. 판단표 (구성요소 × 언어 × 이유 × 경계 객체)

| 구성요소 | 언어·위치 | 이유(그 언어의 장점) | 경계 객체 (입력 → 출력) |
|---|---|---|---|
| 공개 WS/REST 라이브 ingest | Rust `crypto-runtime::live` (feature `live`) | tokio 비동기 IO. 소비 순서를 같은 프로세스에서 tape에 기록 | 원시 프레임 → `EventEnvelope` → live tape |
| 과거 원천 적재(Kraken zip CSV, Binance 공개 아카이브) | Python `crypto_etl` | 벤더 포맷 파싱이 일회성이고, pyarrow 쓰기가 편함 | 원천 → lake native Parquet + `_manifest.json` |
| 레이크 검증·봉인·content hash | Rust `crypto-store::lake` | 결정 identity를 한 곳에서 계산 | manifest → `LakeSeal{content_hash}` |
| 파생 TF 리샘플·W1/MO1 재집계 | Rust `crypto-data::bars` | 봉 SSOT 단일 구현(RP-15). 메모리에서만 만들고 영속하지 않음 | native `Bar` → derived `Bar` |
| Tape 조립(k-way merge·가용성 모형·capability 마스크·합성 barrier) | Rust `crypto-store::tape` | 전순서 키 강제. DataFusion 불필요 | lake → Tape(Arrow IPC) |
| 지도·LSM·추세·정렬 | Rust `crypto-map` | 결정론, 5심볼×5년 재생 속도 | `Bar` → `MapRevision`/`LevelEvent` |
| 카드·트리거·레시피 컴파일 | Rust `crypto-scenario` | `ScenarioRevision` 단일 writer | → `ScenarioRevision`/`EntryIntent` |
| 사이징·승인·관리·회계 | Rust `crypto-campaign` | 정수 금액. 비공개 생성자로 승인을 타입 수준에서 강제 | → `ApprovedOrderIntent`/`ManageIntent` |
| 섀도우 체결·보호 | Rust `crypto-shadow` | 결정적 3-arm, 보호는 순수 함수 | → `ShadowFill`/`ProtectionFill` |
| 원장·체크포인트·holdout 원장 | Rust `crypto-store` | lockfile + `BEGIN EXCLUSIVE` 단일 writer | `DurableTransition` → SQLite |
| 재생·DecisionHash·퍼널·attribution | Rust `crypto-runtime replay` | 라이브와 같은 커널 | Tape + RunManifest → run 산출 Parquet |
| 절제 6축·레짐·비용 스트레스·공유자본 집계·리포트 | Python `crypto_research` | DuckDB/Polars 집계 | run 산출 → `session_*.md` |
| 보정(R05) | Python `crypto_models` | numpy/scipy | RESEARCH 창 run 산출 → ModelArtifact(정준 JSON) |
| LLM 텍스트 분류 | Python `crypto_semantic` (runtime이 subprocess로 실행) | 로컬 Ollama HTTP, pydantic enum 스키마 | TEXT manifest → `ClassificationEnvelopeV1` outbox → Rust 재검증 |
| 거시 달력·vintage | Python `crypto_etl.macro` | 원천 형식이 다양함 | → lake macro stream(`vintage_policy`) |
| Arm A golden·지도 참조 | Python `scripts/research/golden_export_*.py` (`.venv-win`) | 동결된 Arm A 함수를 수정 없이 import | fixture JSONL → golden JSONL |
| 레이크 compaction·카탈로그 | Python `crypto_etl.compact` (DuckDB) | DuckDB COPY 성능 | lake → lake. Rust가 재봉인한 뒤 원본 삭제는 별도 호출 |
| 연구 ad-hoc SQL | DuckDB `data/lake/_catalog.duckdb`(뷰만) | — | 판단 코드는 읽지 않음 |
| readmodel 투영 | Rust `crypto-runtime::projection` | — | → `readmodel/gen-<n>.arrow` |
| 데스크 API | Rust `crypto-surface` (Axum) | — | readmodel → HTTP/WS |
| 운영 CLI | Python `scripts/ops/crypto_ctl.py` | AGENTS §13 단일 진입점 | → control inbox, 프로세스 기동 |
| 대화형 호출 | `crypto-py` (PyO3) | 노트북 편의 | Arrow IPC bytes ↔ Arrow IPC bytes |

---

## §2. Rust workspace 상세

### 2-1. 의존: 현재 → 목표 (변경은 전부 승인 필요)

| crate | 현재(실측) | 목표 | 사유 |
|---|---|---|---|
| crypto-domain | chrono, serde, serde_json, thiserror | + **sha2 0.11.0**(lock에 있음) | RP-06 해시 |
| crypto-data | arrow, **crypto-store**, parquet, **reqwest, tokio, tokio-tungstenite, tracing**, serde, serde_json, thiserror | domain, serde, thiserror | IO 0 순수 crate(RP-09·SAF-09) |
| crypto-map | domain, data, serde, thiserror | 유지 | data가 순수해지므로 전이 IO 0 |
| crypto-scenario | domain, map, serde, serde_json, thiserror, toml | 유지 | toml은 문자열 입력 파싱만 |
| crypto-campaign | domain, scenario, serde, thiserror | 유지 | — |
| crypto-shadow | domain, campaign, serde, thiserror, **rand** | rand 제거 | RP-08 |
| crypto-store | arrow, domain, **datafusion**, parquet, rusqlite, serde_json, thiserror | datafusion `optional = true` + feature `sql`(기본 off, 켜는 crate 0) · arrow feature `ipc_compression` | RP-10: 빌드 비용 0, 등록은 보존 |
| crypto-runtime | 전 커널 + store, tokio full, … | 전 커널 + store, **toml**(직접), tracing · feature `live` = tokio·reqwest·tokio-tungstenite (optional) | RP-09 보정안: 어댑터는 runtime `live`로 |
| crypto-surface | axum, domain, **crypto-store**, tokio, … | domain, **arrow**(IPC 읽기), axum, tokio, serde | RP-17·SAF-16: ledger writer에 도달 불가 |
| crypto-py | domain, map, scenario, campaign, **crypto-runtime**, pyo3 | domain, data, map, scenario, campaign, **arrow**, pyo3 | RP-14·SAF-16 |

목표 그래프:

```
crypto-domain ← crypto-data ← crypto-map ← crypto-scenario ← crypto-campaign ← crypto-shadow
       ↑                                                                            ↑
crypto-store(domain; arrow·parquet·rusqlite; [sql]=datafusion)                      │
       ↑                                                                            │
crypto-runtime(전 커널 + store; [live]=tokio·reqwest·tungstenite) ───────────────────┘
crypto-surface(domain·arrow·axum·tokio)           crypto-py(domain·data·map·scenario·campaign·arrow·pyo3)
```

ARCH:38 정정문: "`store`는 domain에만 의존한다. 커널 crate(data~shadow)는 store에 의존하지 않는다. surface·py는 store·runtime에 의존하지 않는다."

### 2-2. crate별 모듈·핵심 타입·공개 API

모든 커널 crate는 같은 패턴을 씁니다.

- `fn reduce(&State, &Input, &Policy) -> Result<Vec<DurableTransition>, E>`: 순수 함수이고 상태를 바꾸지 않습니다.
- `fn apply(&mut State, &DurableTransition)`: 실패하지 않습니다.
- 복구 = 체크포인트 + transition apply. 재생 = reduce 다음 apply.
- reduce 안에서 패닉이 나도 상태가 바뀌지 않으므로 격리할 수 있습니다(SAF-17).

**crypto-domain** (IO 0, 선언 파일은 크기 경고선 예외)

| 파일 | 내용 |
|---|---|
| `num.rs` | `Px(i64)`·`Qty(i64)`·`Vol(i128)`·`Money(i128)`·`Rate(i64)`, `Rounding{Floor,Ceil,HalfEven}`, checked 연산, `parse_decimal`, `from_stat`, `to_stat_f64` |
| `time.rs` | `Ts(i64 µs)`·`Dur(i64 µs)`, `Tf{M1,M3,M5,M15,M30,H1,H4,D1,W1,MO1}`, `bar_open`, `next_open`, `rank`, 달력 계산(civil-from-days 산술, chrono 불필요) |
| `ids.rs` | **`enum Symbol{BTC,ETH,SOL,XRP,BNB}`**, `CORE_SYMBOLS`, `symbol_rank`, `enum Venue`, `Instrument{venue,symbol,native_code}`, `Digest32`, 각종 id |
| `instrument.rs` | `InstrumentSpec`, `InstrumentHistory::spec_at`, 양자화 함수 |
| `envelope.rs` | `EventEnvelope`, `Stream`, `Provenance{A_OFFICIAL,B_RECONSTRUCTED,C_MODELLED,D_…}`, `OrderKey`(Ord) |
| `bar.rs` · `level.rs` · `trend.rs` · `scenario.rs` · `capital.rs` · `campaign.rs` · `shadow.rs` | ARCH §2 계약 객체 전부(필드 타입은 §3 규칙). `ScenarioCard.pin`에 `emergency_px`와 `calibration_artifact_id` 추가 |
| `authority.rs` | `KillMode{Clear,Entries,Flatten}`, `AuthorityState`, `OperatorCommand` |
| `capability.rs` · `artifact.rs` · `holdout.rs` | `CapabilityMask`, `ModelArtifact`, `HoldoutWindow{class}` |
| `transition.rs` | `DurableTransition` enum(ARCH §6 목록 + `AuthorityChanged`·`EventQuarantined`·`ProtectionTriggered`), `kind_rank` |
| `canon.rs` | 정준 JSON 인코더(float → Err), `tagged_sha256` |
| `fingerprint.rs` | `SemanticFingerprint`, `RunKey`, `DecisionChain`, `ReleaseBundle`(기록 전용) |
| `config.rs` | 정책 섹션 타입, `FORBIDDEN_CONFIG_PREFIXES`, `validate_config_keys` |
| `readmodel.rs` · `error.rs` | 투영 레코드, 오류 |

```rust
pub struct Px(pub i64);  pub struct Qty(pub i64);  pub struct Vol(pub i128);
pub struct Money(pub i128);  pub struct Rate(pub i64);  pub struct Ts(pub i64);
pub fn notional(px: Px, q: Qty) -> Money;                    // i128 정확 곱(e16)
pub fn apply_rate(m: Money, r: Rate, rd: Rounding) -> Result<Money, NumError>;
impl Px { pub fn from_stat(x: f64, rd: Rounding) -> Result<Px, NumError>; pub fn to_stat_f64(self) -> f64 }
impl InstrumentSpec {
  pub fn floor_to_tick(&self, p: Px) -> Px; pub fn ceil_to_tick(&self, p: Px) -> Px;
  pub fn stop_outward(&self, p: Px, side: Side) -> Px;       // 롱 floor · 숏 ceil
  pub fn floor_qty(&self, q: Qty) -> Qty; pub fn meets_minimums(&self, q: Qty, ref_px: Px) -> bool;
}
impl InstrumentHistory { pub fn spec_at(&self, v: Venue, s: Symbol, at: Ts) -> Result<&InstrumentSpec, SpecError>; }
pub const CORE_SYMBOLS: [Symbol; 5] = [Symbol::BTC, Symbol::ETH, Symbol::SOL, Symbol::XRP, Symbol::BNB];
pub const FORBIDDEN_CONFIG_PREFIXES: &[&str] =
  &["manual_kill","thesis_invalidation","data_eligibility","liquidity_eligibility","duplicate_guard"];
pub fn canonical_bytes<T: serde::Serialize>(v: &T) -> Result<Vec<u8>, CanonError>;
pub fn tagged_sha256(tag: &str, bytes: &[u8]) -> Digest32;   // SHA256(tag ‖ 0x00 ‖ bytes)
impl DecisionChain { pub fn genesis(rk: &RunKey) -> Self; pub fn push(&mut self, t: &DurableTransition) -> Result<Digest32, CanonError>; }
```

**crypto-data** (IO 0)

| 파일 | 내용 |
|---|---|
| `envelope_check.rs` | 봉투 불변식: `available_at ≥ open+interval`, 단위·스키마 버전 확인 |
| `bars/series.rs` | `BarRing`: SoA 형식, 용량 상한 |
| `bars/aggregate.rs` | 1m→N 집계, `EmptyIntervalRule{NoTrade,Gap}` |
| `bars/calendar.rs` | W1 = 월요일 00:00 UTC(가정: Binance 주봉 규칙, 구현 시 확인), MO1 = D1 재집계 |
| `bars/revision.rs` | late correction → `BarRevised` |
| `pit.rs` | `FactStore<T>::as_of(decision_at)`: 정렬된 Vec + 이분 탐색 |
| `book.rs` | top-N 호가(snapshot+diff, 순번 갭 → `NeedResync`) |
| `deriv.rs` | OI·펀딩·basis·청산 프린트 상태 |
| `capability.rs` | 스트림 census → READY/DEGRADED/MISSING |
| `mark.rs` | mark 1m 시리즈, `price_basis` 태그 |
| `barrier.rs` | 봉 경계 barrier 상태기계. 시계는 `ClockTick` 입력으로만 받음 |

```rust
impl BarRing { pub fn push_finalized(&mut self, b: Bar) -> Result<(), BarError>; pub fn last_n(&self, n: usize) -> BarView<'_>; }
pub fn aggregate(src: &[Bar], to: Tf, rule: EmptyIntervalRule) -> Result<Vec<Bar>, BarError>;
impl<T> FactStore<T> { pub fn as_of(&self, decision_at: Ts) -> Option<&T>; }
impl Barrier { pub fn offer(&mut self, e: EventEnvelope) -> Option<StepBatch>; pub fn on_clock(&mut self, t: ClockTick) -> Option<StepBatch>; }
```

**crypto-map**

| 파일 | 내용 |
|---|---|
| `config.rs` | `MapPolicy`: k_zone, min_history, major_rule, **vp_window_{4H,1H}, pivot_k_{TF}, reaction_window**(SAF-11) |
| `atr.rs` · `pivots.rs` | 피벗 k 확정. `available_at` = 확정봉 마감 |
| `cluster.rs` · `profile.rs` | profile.rs는 Arm A `profile.py` 의미를 복제(RP-12) |
| `pycompat.rs` | CPython 3.12 float `sum` 보정 합 복제, `max(key)` 첫 원소 유지(엄격히 클 때만 교체), `int()` 절단 |
| `period_levels.rs` · `naked_poc.rs` · `round_levels.rs` | naked POC는 세션 마감 뒤에만 공개 |
| `zone.rs` | 폭·병합·강도 튜플·grade. 값이 바뀔 때마다 **revision 발행**(`available_at` = 해당 봉 마감, SAF-11) |
| `lsm.rs` | 9 전이. **전이별 가격원 표**와 ACCEPT·ε 규칙을 코드 상수로 둠(SAF-12). `HARD_INVALIDATION` 판정자(SAF-04) |
| `approach.rs` | ORDERLY/PANIC. R05 전에는 **기록만**(SAF-19) |
| `trend.rs` · `alignment.rs` | 추세 5상태, `map_bias`·`flow`·`AlignmentTag`, BTC 컨텍스트 |
| `kernel.rs` | `MapKernel::reduce(&MapState, &SymbolBatch, &MapPolicy)` |

**crypto-scenario**

| 파일 | 내용 |
|---|---|
| `book.rs` | ScenarioBook reducer(`ScenarioRevision` 단일 writer). SCR은 같은 step에서 1회까지 재실행, 넘으면 `ORDER_AMBIGUOUS` |
| `select.rs` · `pairing.rs` · `ttl.rs` · `tags.rs` | — |
| `risk_geometry.rs` | **`emergency_px` 고정식**: 롱 `min(zone_lo − k_em·ATR_sTF, sweep_low − ε)`, 숏은 대칭, 결과는 `stop_outward` 정렬. **`risk_value = (entry → emergency_px) + slip_allow`**(SAF-05). room gate와 campaign sizing이 이 한 함수를 공유 |
| `room_gate.rs` | `net_room_r` 분모 = `risk_value` |
| `cards.rs` | 카드 4종. thesis = `HARD_INVALIDATION` 한 정의만 참조 |
| `trigger/{engine,consume}.rs` | 13 사건, ε, 소비 키 |
| `recipe/{schema,compile,runtime}.rs` | TOML → 검증 → 정준 JSON `.spkg.json`(protobuf 없음, RP-20) → fingerprint |
| `evidence.rs` · `intent.rs` | — |

**crypto-campaign**

| 파일 | 내용 |
|---|---|
| `approval.rs` | `RiskApproval`·`ApprovedOrderIntent`는 **`pub(crate)` 생성자, Deserialize 미구현**(SAF-16). symbol ∈ CORE, kill_epoch, expiry, reservation 확인 |
| `sizing.rs` | 정수 계산: `qty_e8 = floor(apply_rate(apply_rate(R, mult, Floor), stage, Floor) / risk_value_px)` → `floor_qty` → 최소수량 미달이면 DENY |
| `reservation.rs` | BUILD 40/35/25 예약, 총위험 불변 |
| `feasibility.rs` | 증거금, 청산 거리 k, 유동성, 최소수량·명목, 보호 정합, 비용 예산 |
| `campaign.rs` | 캠페인 수명 |
| `thesis_health.rs` | 4층. HARD = `ACCEPT_against` |
| `manage.rs` | MGMT-06 우선순위, T1 사건, 승자 불타기 |
| `ratchet.rs` | 구조 ratchet, **no-retreat = 정렬된 정수 Px 비교 + revision CAS** |
| `promotion.rs` | ScenarioChangeRequest |
| `accounting.rs` | Money e16 항등식을 정확 정수로 검사 |
| `protection_debt.rs` | — |

**crypto-shadow**

| 파일 | 내용 |
|---|---|
| `limit_policy.rs` | post-only, 매수 floor·매도 ceil, 추격 상한, 시간 상자(봉 기준) |
| `queue.rs` | arm② 큐 모형. aggTrades가 READY인 구간에서만 씀 |
| `arms.rs` | 3-arm 결정적 모형 |
| `fills.rs` | 부분체결, cancel/replace 경합 |
| `costs.rs` | 지불은 ceil, 수취는 floor |
| **`protection.rs`** | `(ProtectionState, &[MarkBar1m]) -> Option<ProtectionFill>` 순수 함수. **거래소에 상주하는 STOP_MARKET(reduce-only, MARK 기준) 모형**(SAF-06). map·scenario·campaign import 금지(아키텍처 테스트) |
| `effect_gate.rs` | 효과 직전 `approval.kill_epoch == current`를 확인하고 승인을 소진. 위험 축소·보호는 면제 |
| `counterfactual.rs` | 역사실 경로 |

**crypto-store**

| 파일 | 내용 |
|---|---|
| `lake/registry.rs` | 스키마 JSON 로드, Arrow 스키마 대조 |
| `lake/reader.rs` | Int64 시각 열 거부, tz ∈ {"UTC","+00:00"}만 허용·정규화, 매니페스트 sha256 확인 |
| `lake/writer.rs` | 라이브 포착 일 파티션 쓰기 |
| `lake/manifest.rs` · `lake/content_hash.rs` | content hash = 정준 행 인코딩 해시(파일 바이트와 무관) |
| `tape/build.rs` | k-way merge + 가용성 모형 + 마스크 + 합성 barrier |
| `tape/ipc.rs` · `tape/jsonl.rs` | 운영 Tape = Arrow IPC stream, golden Tape = 정준 JSONL |
| `ledger/writer.rs` | **lockfile(pid·boot_id) + `BEGIN EXCLUSIVE`**, step당 트랜잭션 1개, 체인 해시 기록 |
| `ledger/reader.rs` · `ledger/schema.rs` | reader = `SQLITE_OPEN_READ_ONLY` |
| `checkpoint.rs` · `holdout.rs` · `control_inbox.rs` | control_inbox는 읽기 전용 |
| `readmodel.rs` | 세대 번호 파일 `gen-<n>.arrow`, 최근 2세대 보존 |
| `wal.rs` | WAL 정책 |
| `retention.rs` | `gc --dry-run` 계획 산출. 실제 삭제는 별도 호출 |

**crypto-runtime** (lib + `src/bin/crypto-runtime.rs`, CLI 파서는 std 수작업)

| 파일 | 내용 |
|---|---|
| `kernel.rs` | `Kernel::step(&mut self, &StepBatch) -> StepOutput`: 단일 스레드, 심볼 reducer별 `catch_unwind` |
| `chain.rs` · `replay.rs` · `run_manifest.rs` · `funnel.rs` · `attribution.rs` | — |
| `config.rs` | TOML → 금지 키 → float 거부 → 섹션별 해시 |
| `control.rs` | inbox → `AuthorityChanged`, epoch 증가는 여기서만 |
| `semantic.rs` | LLM subprocess, outbox 수용, 재검증 |
| `projection.rs` · `supervisor.rs` · `recovery.rs` | — |
| `live/{endpoints,rest,ws,census,clock,tape_writer}.rs` | `#[cfg(feature="live")]`. 이 모듈에서만 wall clock을 읽음 |
| `perf.rs` | release 전용 |

CLI 서브커맨드: `replay` · `tape build` · `lake verify` · `holdout {seed,open,list}` · `schema check` · `gc {--dry-run|--apply <plan>}` · `perf <case>` · `live`(feature). 코드에는 PLAN ID를 쓰지 않습니다.

```rust
pub struct StepBatch { pub decision_at: Ts, pub boundary: Option<Ts>, pub events: Vec<EventEnvelope>, pub barrier: Option<BarrierClosed> }
pub struct StepOutput { pub transitions: Vec<DurableTransition>, pub chain_head: Digest32, pub alerts: Vec<Alert> }
impl Kernel { pub fn new(pins: Pins, cp: Option<Checkpoint>) -> Result<Self, KernelError>; pub fn step(&mut self, b: &StepBatch) -> StepOutput; }
pub fn replay(tape: impl Iterator<Item = StepBatch>, k: &mut Kernel, sink: &mut dyn RunSink) -> Result<RunResult, ReplayError>;
```

**crypto-surface**: `readmodel_reader.rs`(최신 gen 파일 읽기) · `routes.rs` · `ws.rs` · `bin/crypto-surface.rs`. ledger 경로는 열지 않습니다.

**crypto-py**:
- 파일: `lib.rs` · `conv.rs`(IPC bytes ↔ RecordBatch) · `api_num.rs`(quantize) · `api_canon.rs`(정준 해시) · `api_map.rs`(bar batch → map snapshot) · `errors.rs`(Result → ValueError/RuntimeError).
- 장시간 함수는 GIL을 풀고 실행합니다. PyO3 0.29의 API 이름은 미확인입니다.
- `panic = "abort"`는 금지합니다.

### 2-3. 금지 import와 강제 수단

| 금지 | 강제 수단 |
|---|---|
| 커널 crate(domain~shadow) → store·runtime·surface·py·tokio·reqwest·tungstenite·arrow·parquet·rusqlite·datafusion | `rust/crypto-runtime/tests/arch_deps.rs`: `cargo metadata --no-deps`로 멤버별 직접 의존 대조 |
| surface → store·campaign·shadow·runtime | 같음 |
| py → runtime | 같음 |
| reqwest·tokio-tungstenite는 runtime(optional `live`)에만 | 같음 |
| 직접 의존 금지: hmac·ed25519-dalek·rsa·ring·aws-lc-rs·jsonwebtoken·rand | 같음. ring·aws-lc-rs는 rustls 전이 의존으로 lock에 있으므로 직접 의존만 금지(RP-16 보정안) |
| Cargo.lock에 hmac·ed25519-dalek·ed25519·rsa·jsonwebtoken·signature crate가 새로 나타남 | `arch_deps.rs`의 lock 스캔(현재 0건) |
| `crypto-shadow/src/protection.rs`에서 `crypto_campaign`·`crypto_scenario`·`crypto_map` 사용 | `arch_kernel_purity.rs` 소스 스캔 |
| 커널 crate에서 `SystemTime::now`·`Instant::now`·`chrono::Utc::now`·`thread::spawn`·`std::fs`·`std::net`·`HashMap`·`HashSet`·`sort_unstable*`·`f64::{ln,exp,powf,powi,log*,sin,cos,tan,mul_add}` | crate별 `clippy.toml` disallowed-methods/types + `arch_kernel_purity.rs` 소스 스캔 이중화(clippy의 원시 타입 메서드 경로 표기는 미확인) |

---

## §3. 결정론 계약

### 3-1. 수치 타입

| 타입 | Rust | 스케일 | 용도 | Arrow/레이크 표현 | 범위 |
|---|---|---|---|---|---|
| 가격 | `Px(i64)` | 1e-8 quote | 호가·손절·구역·지정가 | Int64, 열 이름 `*_e8` | 한도 9.22e10 quote. BTC 1e6 USD = 1e14로 여유 |
| 수량 | `Qty(i64)` | 1e-8 base | 주문·레이어 수량 | Int64 `*_e8` | 9.22e10 base |
| 거래량·집계 | `Vol(i128)` | 1e-8 base | 봉 거래량·OI 명목 | Decimal128(38,8) | i64 e8이면 XRP 월봉 거래량이 넘칠 수 있음(가정, NEW-02) |
| 금액 | `Money(i128)` | **1e-16 quote** | 명목·PnL·수수료·R_cash | 원장은 정준 JSON 문자열 | px_e8 × qty_e8 = e16 정확 곱이라 회계 항등식이 정확히 성립 |
| 비율 | `Rate(i64)` | 1e-8 | r_fraction·정렬 배수·단계 비율·수수료율·펀딩률 | Int64 `*_e8` | — |
| 시각 | `Ts(i64)`·`Dur(i64)` | µs UTC | 4축 전부 | **Timestamp(Microsecond,"UTC")** | — |
| 통계 | `f64` | — | ATR·EMA·VP·ER·z·evidence_score | Float64, 열 이름 `*_f64`(연구 산출만) | 결정 경계에서 §3-2 규칙으로 변환 |

틱·스텝 수 newtype은 쓰지 않습니다. tickSize가 시기·venue마다 바뀌기 때문입니다(RP-01 보정안). 양자화는 `CapitalGrant/OrderIntent` 경계 한 곳에서만 합니다.

### 3-2. 경계 변환·반올림 규칙 (RP-01)

| 값 | 규칙 |
|---|---|
| 매수 진입 지정가 / 매도 진입 지정가 | `floor_to_tick` / `ceil_to_tick` (post-only 쪽) |
| 손절·비상선 | **바깥쪽**: 롱 floor, 숏 ceil (구조 무효선 + ε 완충을 1틱도 깎지 않음) |
| 익절 지정가·여지 게이트 목표가 | 진입 쪽: 롱 floor, 숏 ceil (보수적) |
| `LevelZone` lo / hi (stat → Px) | lo floor / hi ceil |
| ε·버퍼(stat → Px) | ceil (넓게) |
| 수량 | 정렬된 스톱으로 재계산 → `floor_qty`. 올림 금지. 최소 미달 = DENY (STRATEGY:730) |
| float 기원 수량(연구·golden 입력) | `quantize_from_f64_snap`: Arm A `_STEP_SNAP_FRACTION = 1e-9` 의미를 복제하고 golden으로 고정. 커널 안 정수 경로에는 snap이 없음 |
| no-retreat | 정렬된 정수 Px끼리 비교. 롱 `new ≥ old`, 숏 `new ≤ old` + revision CAS |
| 수수료·펀딩 | 지불 ceil, 수취 floor. 슬리피지는 불리한 방향 |
| stat → 해시 입력 | `(x*1e8).round_ties_even()`. Python `round(x*1e8)`과 같은 값 |
| e8 정수 → f64 | 정확 반올림 `n/1e8`. \|n\| < 2^53이면 `(n as f64)/1e8`, 그 이상은 i128 정확 나눗셈 함수. Python `n / 100_000_000`(int/int 정확 반올림)과 일치 |
| 원천 문자열 → e8 | Decimal 파싱 → 정수. float를 거치지 않음 |
| 공식 과거 규격 부재 | aggTrades 가격 해상도로 추정한 규격을 `B_RECONSTRUCTED`로 표기 |

### 3-3. 시간 헌장 (RP-03 · SAF-10)

| 규칙 | 내용 |
|---|---|
| 단위 | 모든 시각 = i64 epoch µs UTC. Arrow는 `Timestamp(Microsecond,"UTC")`로 고정. **Int64 시각 열은 로더가 거부** |
| 봉 구간 | 반개구간 `[open_time, open_time+interval)`, 라벨 = open_time. ARCH:83·STRATEGY:203의 "폐구간"을 정정 |
| 라벨 의미 | 레지스트리 필드 `label_semantics ∈ {START, END, INSTANT}` 필수, 누락 시 적재 거부. Kraken OHLCVT = START·초 단위(`kraken_resample.py:18`), Binance kline openTime = START·ms |
| available_at | 역사: `open + interval + publish_lag(venue, stream)`. lag는 `# unverified initial`로 매니페스트에 기록하고 모형 버전은 fingerprint에 넣음. 라이브: `available_at = received_at` |
| 불변식 | 로더 assert `available_at ≥ open_time + interval`. Binance closeTime(open+interval−1ms)을 available_at으로 쓰는 것 금지 |
| decision_at | = barrier가 닫힌 시각. 커널 안 시간 비교(TTL·만료·시간 상자)는 전부 이 값 기준, wall clock 0 |
| 보정 | 라이브 received_at을 기록하고 합성식과 비교해 publish_lag를 실측 교정 |
| 반례 | T01에 초↔ms 오해석 fixture 추가(1726963200초를 ms로 읽으면 1970-01-20) |

### 3-4. 부동소수 허용 범위

- 허용: 통계 특징에서 `+ − × ÷ sqrt abs min max floor ceil round_ties_even`만 씁니다. 모두 IEEE 정확 반올림입니다.
- 금지: 초월 함수. 플랫폼 libm에 따라 머신마다 결과가 다를 수 있습니다(NEW-05).
- 금지: `mul_add`. Rust는 FMA를 자동 축약하지 않으므로 연산 순서가 같으면 비트가 같습니다(가정).
- 비교는 `total_cmp`, `==`는 clippy `float_cmp` deny. 가격·수량·금액·시각·해시 입력에는 f64를 쓰지 않습니다.

### 3-5. 전순서 키·barrier·step 내 적용 순서 (RP-07 · SAF-09)

| 항목 | 규칙 |
|---|---|
| Tape 전순서 키 | `(available_at_us, class_rank, tf_rank, symbol_rank, venue_rank, venue_seq, ingest_seq)`. class_rank 순서: `AuthorityChanged < Capability < Bar(MO1>W1>D1>4H>1H>15m>5m>1m) < Mark < Book < Deriv < Text < ClockTick`. symbol_rank = BTC, ETH, SOL, XRP, BNB. 역사 아카이브에 없는 seq는 null이고 앞 키로 유일성을 보장(유일하지 않으면 적재 거부) |
| barrier | 1m 격자 경계 B마다 5심볼의 해당 경계 확정봉이 모두 오거나 timeout τ(`step.barrier_timeout`, `# unverified initial`, I34 실측 p99로 잠금)가 지나면 닫힘. 미도착 심볼은 MISSING으로 두고 해당 카드는 NOT_READY. `BarrierClosed{boundary, present_mask, closed_at}`를 Tape에 기록하고, 재생은 기록된 결과를 그대로 소비 |
| step 내 적용 순서 | ① AuthorityChanged ② Capability ③ **보호 평가**(mark 1m, BTC 먼저) ④ 봉 적용(TF 높은 순 × symbol_rank) ⑤ 전 심볼 map ⑥ BTC 컨텍스트 ⑦ scenario ⑧ SCR 재실행 ≤ 1 ⑨ campaign ⑩ shadow effect gate ⑪ 체인 갱신 |
| 보호 선행 이유 | 거래소 상주 stop은 봉 중간에 발동하므로, 종가 기반 결정보다 먼저 평가해야 모형이 실거래와 같아짐 |
| 봉 사이 사건 | 1m 이하 트리거, L2 top-N, kill: `(available_at, ingest_seq)` 순서 |
| 늦게 온 봉 | 다음 barrier에서 `late=true`로 적용 |
| 라이브 소비 기록 | 커널 스레드가 dequeue 순서로 ingest_seq를 붙이고 **적용 전에 Tape에 기록**(write-ahead). Tape 쓰기 실패 → `CapabilityDegraded(TAPE)` → 신규 위험 0, 보호 유지 |

### 3-6. 정준 인코딩·해시 (RP-06)

- **정준 JSON 부분집합**:
  - 키는 ASCII, 사전순, 구분자 `,` `:`, 공백 없음, UTF-8.
  - 값은 i64 정수·문자열·bool·null·배열·객체만 허용합니다. i128은 `{"i128":"<10진>"}`, f64 비트(golden 전용)는 `{"f64b":"<16 hex>"}`로 씁니다.
  - float 발견 시 오류입니다.
  - Python 구현: `json.dumps(sort_keys=True, separators=(',',':'), ensure_ascii=False, allow_nan=False)`에 float 선검사를 붙입니다.
  - Rust 구현: `serde_json::Value`를 순회해 `Number::is_f64`면 거부하고 맵은 BTreeMap을 씁니다.
- **해시**: `SHA-256(tag ‖ 0x00 ‖ bytes)`, tag 예: `crypto.v3.LevelZone.v1`. blake3는 Python 표준 라이브러리에 없으므로 기각합니다.
- **config_hash**: TOML 파일 바이트가 아니라 파싱된 값의 정준 해시를 섹션별로 계산합니다. 주석을 바꿔도 불변입니다. **TOML float는 금지**하고 정수+단위 접미 또는 10진 문자열(`"0.25"`)만 허용합니다.
- **파일 바이트 해시와 의미 해시를 분리합니다**:
  - Parquet/IPC 파일 sha256 = 무결성(pyarrow·ZSTD 버전에 따라 바뀜).
  - `content_hash`·`tape_hash` = 정준 행 인코딩 해시 = 결정 identity.

### 3-7. 식별자와 해시 체인 (RP-05)

| 식별자 | 정의 |
|---|---|
| SemanticFingerprint | 현행 12항목(ARCH:100) + `numeric_contract_version` · `time_contract_version` · `ordering_contract_version` · `latency_model_version` · `capability_mask_hash` · `calibration_set_hash` · 섹션별 `config_hash` |
| **RunKey** | `H(tape_hash, fingerprint, package_set_hash, capability_mask_hash)`. **release_bundle_id는 넣지 않습니다**(NEW-03). 넣으면 커밋마다 RunKey가 바뀌어 "출력은 바뀌었는데 fingerprint는 같음 → bump 강제" 장치가 무력해집니다. ReleaseBundle은 RunManifest에 따로 기록 |
| **DecisionHash 체인** | `h_0 = H("crypto.v3.chain.genesis" ‖ RunKey)`, `h_n = H("crypto.v3.chain" ‖ h_{n-1} ‖ seq_n(u64 BE) ‖ H(canonical(transition_n)))`. 입력 = ARCH §6 durable 전이 전부 + `AuthorityChanged`·`EventQuarantined`·`ProtectionTriggered`, 원장 순서대로. Checkpoint는 체인에서 빼고 체인 값만 저장 |
| 부분 체인 | 체크포인트마다 `(seq, h)`를 원장에 남기고, 불일치 시 이분 탐색으로 첫 분기 전이를 찾아 divergence axis로 기록 |
| bump 강제 | Golden Decision Tape에 `(RunKey, 기대 DecisionHash, fingerprint)`를 커밋. 출력이 바뀌었는데 fingerprint가 같으면 테스트 실패 |
| T38 | 같은 RunKey로 2회 실행, 스레드 수를 달리한 재생 병렬 설정, **debug vs release 빌드**에서 DecisionHash 동일. 두 번째 머신 확보 여부는 미확인 |

### 3-8. 난수 (RP-08)

- 3-arm은 결정적 모형으로 확정하고 RunKey에서 seed를 뺍니다. `rand` 직접 의존은 제거합니다(승인 필요).
- 확률 arm이 등록되면 그때만 키 기반 `u = SHA256(seed ‖ order_intent_hash ‖ attempt_no) → [0,1)`을 씁니다.
- SAF-09안의 ChaCha 스트림은 기각합니다. 소비 순서에 의존하므로 절제 arm 간 표본이 밀립니다.
- `StdRng`·`thread_rng`·`rand::rng`는 금지합니다.

### 3-9. 병렬·패닉·격리 (SAF-17 · RP-14)

- **커널 step은 단일 스레드 동기 함수**입니다. tokio는 live IO에만 씁니다.
- 병렬은 **run 단위**로만 합니다(③ 심볼별 격리 재생 등). 각 run은 단일 스레드이고 결과는 RunKey 순으로 병합합니다. 공유 자본 run ⑦은 단일입니다.
- 패닉 처리:
  - reducer 호출은 심볼 단위 `catch_unwind`로 감쌉니다.
  - 같은 event_id에서 패닉이 N회 나면 `EventQuarantined{event_id, symbol, panic_hash}`를 원장에 기록합니다.
  - 격리된 심볼은 scenario·campaign reducer만 동결하고 **보호 평가(③)·알림은 계속** 돌립니다.
  - 재생에서도 같은 격리가 재현되고, 격리 사실은 체인에 들어갑니다.
- **SAF-17 보정안의 "별도 task"는 기각합니다.** 다른 스레드에서 보호를 돌리면 전순서가 깨지므로, 같은 스레드 안에서 fault domain만 분리합니다.
- 프로세스 전체가 죽으면 supervisor가 마지막 체크포인트에서 보호 전용 커널(같은 `protection.rs`)을 띄웁니다.
- `[profile.release] overflow-checks = true`: 오버플로를 조용히 wrap하지 않고 격리로 보냅니다. debug와 release의 의미도 같아집니다.
- `panic = "abort"`는 금지합니다.

### 3-10. 권한(kill)·심볼 계약 (SAF-01 · SAF-02 · SAF-03 · RP-02)

| 항목 | 규칙 |
|---|---|
| 상태 | `AuthorityState{kill_epoch: u64, mode: Clear\|Entries\|Flatten, reason, tripped_at, available_at}`는 crypto-domain에 정의. **epoch 증가는 runtime `control.rs` 단일 writer**만 |
| 입력 경로 | `./ctl` 함수 하나(`append_operator_command`)만 inbox에 append. 텔레그램 desk도 이 함수를 호출. P6 dual-run 동안은 Arm A `kill.py` → v3 inbox 순서로 fan-out하고, `ctl status`에 두 epoch를 나란히 표시, 불일치면 알림 |
| 의미 | `KILL_ENTRIES` = 신규·BUILD·PYRAMID 0, 증가 방향 미체결 취소, 보호·축소 허용. `KILL_FLATTEN` = 위 + 전 캠페인에 reduce-only EXIT. **텔레그램 /kill 기본 매핑 = KILL_FLATTEN**(현행 `kill.py:148` manual: = flatten 보존). 변경은 대표님 결정 |
| 효과 경계 | `effect_gate`에서 epoch 불일치 승인은 폐기. 위험 축소·보호는 면제 |
| 심볼 | `enum Symbol`이 5개뿐이라 비핵심 심볼은 커널 타입으로 **표현 자체가 불가능**. 봉투 적재 단계에서 거부(T45). 구독 목록도 `CORE_SYMBOLS`에서 파생 |
| 설정 | `FORBIDDEN_CONFIG_PREFIXES` 키가 보이면 부팅 실패(SAF-03). A군(daily_loss·heat·cluster)만 정책 플래그(기본 false, 측정 전용) |
| 반례 | T43(BUILD 대기 중 kill) · T44(승인 뒤 epoch 증가) · T45(비핵심 심볼) · STRATEGY:730 "kill 재가동 세대" golden |

---

## §4. Python 환경

### 4-1. 구조

단일 uv 프로젝트 하나, lock 하나, venv 하나로 둡니다. 패키지 수는 ARCH의 4개에 공유 계약 패키지 1개를 더합니다(ARCH:91 변경 제안). 정준 인코딩·고정소수·레지스트리를 4개 패키지에 중복 구현하면 RP-06 실패가 재현되기 때문입니다.

```
python/
  pyproject.toml   requires-python = "==3.12.*" · .python-version = 3.12.10
  uv.lock          (커밋)        .venv/  (gitignore: .gitignore:30 `.venv/`가 모든 깊이에 매칭)
  src/crypto_contracts/  canonical.py · fixed.py · time.py · registry.py · manifest.py   ← stdlib만 사용
  src/crypto_etl/        sources/kraken_ohlcvt.py · sources/binance_vision.py · sources/binance_rest_gap.py(공개 GET)
                         macro.py(vintage) · write.py(레지스트리 검증 writer) · manifest_build.py · capability_matrix.py
                         holdout_seed.py · export_fixture.py(lake→golden 입력 JSONL) · compact.py(DuckDB) · catalog.py · __main__.py
  src/crypto_research/   ladder.py(`crypto-runtime replay` subprocess 조율) · ablation.py · regime.py · cost_stress.py
                         shared_capital.py · funnel_report.py · attribution_report.py · report.py(session_*.md)
  src/crypto_models/     calibration.py(reliability·Brier·PAV) · walk_forward.py · artifact.py(정준 JSON, pickle 금지) · holdout_precheck.py
  src/crypto_semantic/   __main__.py(classify --input --out) · schema.py(pydantic enum) · ollama_client.py(stdlib urllib, localhost) · quote_check.py
  tests/                 test_canonical.py · test_fixed.py · test_registry.py · test_etl_kraken.py · test_artifact.py · test_semantic_schema.py
```

- **plan I23 경로 변경**: 지도 참조 `python/crypto_research/map_reference.py` → `scripts/research/golden_export_map.py`. Arm A import에 필요한 의존이 `.venv-win`에만 있을 수 있어서입니다(Arm A 전이 import 목록은 미확인).

### 4-2. 버전 고정 (전역 실측값, 설치는 승인 필요)

| 이름 | 버전 | 용도 |
|---|---|---|
| Python | 3.12.10 | `.venv-win`과 같음 |
| pyarrow | 25.0.1 | 레이크 쓰기·읽기 |
| duckdb | 1.5.5 | 카탈로그·compaction·연구 SQL |
| polars | 1.44.2 | 연구 데이터프레임 |
| pydantic | 2.13.4 | LLM 스키마 |
| numpy / scipy | 2.5.2 / 1.18.1 | 통계·보정 |
| pytest / hypothesis (dev) | 9.1.1 / 6.165.2 | 테스트, golden 생성 |
| maturin (dev) | 1.15.0 | crypto-py |

- **제외**: pandas(쓰기 경로 금지, ns 기본값), requests·httpx(stdlib urllib로 충분), scikit-learn(PAV 자체 구현).
- 전역 인터프리터는 v3 코드가 쓰지 않습니다. 잠금이 없어서 RP-13 재현성을 보장하지 못합니다.

### 4-3. 인터프리터 역할

| 인터프리터 | 역할 | 금지 |
|---|---|---|
| `.venv-win` | Arm A 봇 + **golden 생성기 실행(읽기 전용 사용)** + ctl | 설치·변경 0(동결), maturin develop 금지 |
| `python/.venv` | v3 오프라인 전부 + `maturin develop` | Arm A 경로 import 금지 |
| 전역 Python312 | 사용 안 함 | — |

### 4-4. crypto-py 표면·빌드

- 표면: `canonical_hash(json: str)` · `quantize_qty(qty_e8, step_e8)` · `quantize_from_f64_snap(x, step_e8)` · `map_snapshot(bars_ipc: bytes, policy_toml: str) -> bytes` · `evaluate_trigger(...)`.
- 입출력은 Arrow IPC 스트림 바이트입니다. pyo3-arrow는 추가하지 않습니다.
- 빌드: `uv run --project python maturin develop --release -m rust/crypto-py/Cargo.toml`. python/.venv에서만, 80% 지점에서 Windows cp312-abi3 휠 1회 + import 스모크(승인 후).
- `extension-module` feature 때문에 crypto-py의 `cargo test`는 링크가 되지 않을 수 있습니다(미확인). 검증은 pytest로 합니다.
- `#![forbid(unsafe_code)]`는 crypto-py에서 빠져 있습니다(`crypto-py/src/lib.rs:1-6`). PyO3 매크로와의 호환은 미확인이므로 workspace lints에서 예외로 둡니다.

### 4-5. Python이 절대 하지 않는 것

1. 원장·체크포인트·holdout 원장·readmodel 쓰기.
2. 파생 TF·레벨·카드·사이징 산출을 커널 입력으로 공급.
3. 레이크에 float 가격·수량 쓰기, pandas로 쓰기.
4. 24/7 상주.
5. 매매 방향·수량·주문 결정(LLM 포함).
6. private/서명 endpoint.
7. pickle·joblib 산출물.
8. `.venv-win` 변경.
9. 봇 가동 중 무거운 실행.
10. crypto_py로 live·원장 경로 호출(API가 존재하지 않음).

---

## §5. 경계 계약

### 5-1. 파일 교환 디렉터리

| 경로 | writer | reader | 비고 |
|---|---|---|---|
| `rust/crypto-domain/schemas/{lake,replay_out,readmodel,artifact,classification,control}/*.v<N>.json` | 사람(커밋, SSOT) | Rust·Python | 새 루트 디렉터리를 만들지 않음 |
| `data/lake/<venue>/<instrument>/<stream>/year=/month=/part-*.parquet` + `data/lake/_manifests/<dataset_id>.json` | crypto_etl(native), runtime(live 포착) | store | 파생 시리즈는 저장 안 함 |
| `data/lake/_catalog.duckdb` | crypto_etl.catalog | 연구 | **VIEW만**, CTAS 금지 |
| `data/runtime_v3/{ledger.sqlite3, control_inbox.sqlite3, readmodel/gen-<n>.arrow, tape/live-<yyyymmdd>.arrows, ledger.lock}` | runtime(inbox만 ctl) | runtime·surface(readmodel) | — |
| `data/replay_v3/runs/<runkey16>/{run_manifest.json, ledger.sqlite3, chain.jsonl, out/*.parquet}` | `crypto-runtime replay` | crypto_research | run마다 별도 writer |
| `data/research_v3/{holdout_ledger.sqlite3, artifacts/<id>/{artifact.json, model.json}, studies/<name>/}` | holdout = Rust CLI · artifacts·studies = Python | Rust 로더·연구 | — |
| `data/exchange_v3/semantic/{inbox,outbox}/` | runtime / crypto_semantic | crypto_semantic / runtime | — |
| `tests/v3/golden/{canon,numeric,time,inputs,primitive/<name>,map_parity,tapes/<name>,arrow_compat}/` · `tests/v3/holdout/seed.v1.jsonl` | 생성 스크립트(커밋) | cargo test·pytest | Rust 테스트는 `CARGO_MANIFEST_DIR/../../tests/v3`로 읽음(자동 발견 문제 회피, RP-19) |

### 5-2. 스키마 레지스트리 (RP-15)

예시(`lake/bar_ohlcv.v1.json`):

```json
{"name":"lake.bar_ohlcv","version":1,"label_semantics":"START","interval_rule":"HALF_OPEN",
 "empty_interval_semantics":"NO_TRADE","source_time_unit":"s","sort_key":["open_time"],
 "partition":["year","month"],"compression":"zstd","row_group_rows":1048576,
 "fields":[{"name":"open_time","type":"timestamp_us_utc","nullable":false},
           {"name":"open_e8","type":"int64"},{"name":"high_e8","type":"int64"},
           {"name":"low_e8","type":"int64"},{"name":"close_e8","type":"int64"},
           {"name":"volume_e8","type":"decimal128_38_8"},{"name":"trades","type":"int64","nullable":true}]}
```

- `row_group_rows`는 `# unverified initial`입니다.
- 버전 규칙: 필드 추가·타입 변경·의미 변경은 전부 새 `v<N>` 파일로 만듭니다. 기존 버전은 수정하지 않습니다. 레지스트리 파일 sha256을 매니페스트와 fingerprint(`domain_schema_hash`)에 넣습니다.
- `empty_interval_semantics`: Kraken 1m 결측 = `NO_TRADE`(상위 봉에서 채우지 않음), Binance kline 결측 = `GAP`.
- series 선택: TF별로 map이 소비할 `series_id`를 config에 **하나만** 선언합니다(native 우선). 다른 쪽은 교차 검증 리포트에만 씁니다. W1·MO1은 D1에서 Rust가 재집계합니다. research/lab 리샘플은 fixture로 강등합니다.

### 5-3. Arrow 타입 규칙 (pyarrow 25.0.1 ↔ arrow-rs 59.3.0)

- **허용**: Int8/16/32/64 · Boolean · Utf8 · Binary · FixedSizeBinary(32)(해시) · Timestamp(µs,"UTC") · Decimal128(38,8) · Float64(`*_f64` 연구 산출만).
- **금지**:
  - LargeUtf8, Utf8View/BinaryView. Polars의 string_view 내보내기는 명시적으로 캐스트합니다.
  - Float16/32, tz 없는 Timestamp, Date, Duration(→ Int64 `*_us`), Map, Union, List/Struct(레이크 한정).
  - Dictionary. Parquet 사전 인코딩은 저장 계층에서 자동이고, DuckDB 재작성 시 Arrow Dictionary가 소실됩니다.
- tz 문자열: writer는 "UTC"로 씁니다. reader는 "UTC"·"+00:00"을 같은 값으로 정규화합니다. arrow-rs가 ARROW:schema 없이 읽을 때 내는 tz 문자열은 미확인입니다.
- **호환 게이트** `tests/v3/golden/arrow_compat/`: pyarrow가 쓴 Parquet·IPC를 Rust가 읽고, Rust가 쓴 파일을 pyarrow가 읽는 왕복 골든입니다. 어느 쪽이든 버전을 올릴 때 필수 통과입니다.
- DuckDB compaction 산출물: TIMESTAMPTZ가 µs로 기록되는지는 가정이고 W05에서 확인합니다. compaction 전후 Rust `content_hash`가 같아야 원본 삭제 계획을 만듭니다.

### 5-4. 골든 벡터 포맷 (RP-11 · RP-12)

primitive golden 한 줄(정준 JSON):

```json
{"schema":"golden.v1","primitive":"quantize_quantity","case_id":"q-0001",
 "legacy_symbol":"auto_trade.risk.models.VenueBracket.quantize_quantity","legacy_git_sha":"<40hex>",
 "input":{"qty":{"f64b":"3fd28f5c28f5c28f"},"step_e8":1000000},"expected":{"qty_e8":29000000},"compare":"exact"}
```

- `legacy_git_sha`는 P7 legacy 이동 전에 고정합니다. 동결 뒤 Arm A 코드 변경은 금지합니다.
- 생성 절차는 2단계입니다.
  1. `python/.venv`: `crypto_etl export-fixture` → `tests/v3/golden/inputs/*.jsonl`(e8 정수).
  2. `.venv-win`: `scripts/research/golden_export_<p>.py`(stdlib json + `crypto_contracts` 경로 주입) → expected.
- 생성 대상은 import 부작용(DB·네트워크)이 없는 순수 함수만입니다. float 출력은 `Decimal(repr(x))` 기준 e8 정수 또는 f64 비트로 변환해 exact 비교합니다.
- **지도 parity 규칙(RP-12)**: 비교 대상은 bin 인덱스·HVN 후보 인덱스 exact, 좌표는 e8 변환 뒤 exact입니다. Rust가 Python 의미를 복제합니다: CPython 3.12 float `sum` 보정 합, `max(key)`의 첫 원소, `int()` 절단과 클램프를 `profile.py:105~` 순서 그대로 따릅니다. CPython `sum` 구현 세부는 소스 대조가 필요합니다(미확인). 불일치 보고 = 심볼·TF·창·첫 불일치 레벨.
- **revision 대조(SAF-11)**: 지도 parity에 "revision 시계열 재생 결과 = 일괄 계산 결과"를 추가합니다.
- **Golden Decision Tape**: `tapes/<name>/{tape.jsonl, runkey.json, fingerprint.json, expected.json{decision_hash, checkpoint_hashes[], transition_count}}`.
- **hypothesis 활용(RP-19 대안)**: Python이 속성 기반 사례를 생성해 golden JSONL로 고정하고 Rust는 재생만 합니다. proptest를 추가하지 않습니다.

### 5-5. ModelArtifact (RP-04)

- 필드: `artifact.json = {artifact_id, kind, schema_version, trained_window[], excluded_windows[], trained_through, available_at, embargo_us, input_manifest_hash, code_hash, sha256}`. `model.json`은 정준 JSON이고 확률은 `Rate` e8입니다.
- Rust 로더 규칙:
  - `available_at ≤ decision_at`이 아니면 로드를 거부합니다.
  - holdout 원장과 대조해 `trained_window ∩ FINAL_UNTOUCHED ≠ ∅`이면 실패합니다.
  - 재생 사다리 ③~⑦의 기본은 `calibrated_probability = null`(배수 1.0)입니다.
  - 보정 배수는 별도 절제 arm으로만 쓰고, walk-forward 시퀀스(각 `trained_through < 적용 창 시작 − embargo`)만 허용합니다.
  - FINAL·forward 판정에는 holdout 시작 전 `trained_through`를 가진 artifact 1개를 고정합니다.
  - `ScenarioCard.pin.calibration_artifact_id`를 기록합니다.

### 5-6. LLM·운영자·holdout 경계 (SAF-15 · SAF-13)

| 경계 | 계약 |
|---|---|
| LLM | runtime이 TEXT 사건을 받으면 `python -m crypto_semantic classify --input <m> --out <outbox>`를 동시성 1~2, timeout `llm.timeout_s`(§12)로 실행 → outbox 파일 → Rust가 스키마·enum·인용 hash를 재검증 → `EventEnvelope(stream=TEXT_CLASSIFICATION, provenance=C_MODELLED, available_at=수신 ClockTick)`로 Tape에 기록. 재생은 기록을 재사용하고 LLM을 재호출하지 않음 |
| LLM 폴백 | 입력 instrument_ids ∩ CORE_SYMBOLS에 한정(비었으면 알림만). `llm.fallback_block_s` 동안 SCOUT·신규 카드만 보류, 보호·축소는 영향 없음. 역사 재생은 TEXT=MISSING(차단 아님)으로 두고 dual-run 축에 기록 |
| 운영자 inbox | `control_inbox.sqlite3`: `operator_command(seq INTEGER PRIMARY KEY AUTOINCREMENT, nonce TEXT UNIQUE, command TEXT CHECK(command IN ('KILL_ENTRIES','KILL_FLATTEN','KILL_CLEAR')), reason TEXT NOT NULL, requested_by TEXT, requested_at_us INTEGER)`. writer = ctl, reader = runtime(RO). 적용 시 `AuthorityChanged{inbox_seq}`를 원장에 기록(멱등) |
| holdout | 원장 파일 = `data/research_v3/holdout_ledger.sqlite3`, writer = `crypto-runtime holdout` CLI 하나(lockfile) |
| holdout 시드 | `tests/v3/holdout/seed.v1.jsonl`(git 이력이 append-only 증거). BURNED: BTC 2020-01-01~2024-12-31(LAB) · BTC/ETH/SOL 1h PDL/PWL 5년(support_bounce) · BTC 2026-09-18 · Arm A 운영 구간(2026-09-18 08:07Z ~ 2026-09-23T01:10:04Z, 22:40:44Z~22:49:36Z 결손 포함) · CORE_BO50 TEST 창. 2025-01-01~12-31은 세션 기록으로 열람 여부를 확인한 뒤 분류 |
| holdout 집행 | 재생은 열리지 않은 FINAL 창을 읽지 않음. P5 산출값 3종 = PASS / FAIL / `INCONCLUSIVE_NO_UNTOUCHED`. 권장 해소 = holdout lock 이후 one-shot ETL로 적재한 공개 봉의 **전방 재생** |

---

## §6. 빌드·테스트·품질 게이트

### 6-1. 선행 게이트 (모든 무거운 빌드·테스트·재생 공통)

| 게이트 | 기준 | 현재 |
|---|---|---|
| 디스크 | C: 여유 ≥ 30GB (`# unverified initial`) | **FAIL**: 14.2GB (11:46 KST) |
| 봇 | `./ctl bot status` 미가동 + 동결 시각 이후 `crypto_ctl start` 마커 0 | **FAIL**: lead 실측 PID 31784 가동, 재기동 주체 미확인(SAF-20) |
| 동시 부하 | pytest·빌드·재생은 한 번에 하나 | — |

### 6-2. 명령 (Windows, `rust/` 기준, 실행은 승인 후)

| 단계 | 명령 |
|---|---|
| ⑤ 해당 테스트 1회 | `cargo test -p <crate> --test <name>` |
| ⑦ 전체 회귀 1회 | `cargo fmt --all -- --check` → `cargo clippy --all-targets -- -D warnings` → `cargo test` (default-members가 crypto-py 제외, `Cargo.toml:16`) |
| 안전 트립와이어(모든 v3 변경) | `cargo test -p crypto-shadow --test no_private_capability` · `cargo test -p crypto-runtime --test arch_deps --test arch_kernel_purity` |
| Python ⑤ | `python/.venv/Scripts/python.exe -m pytest -o addopts= -q python/tests/<x>.py --basetemp=C:/pt/<짧은이름>` |
| golden 생성 | `.venv-win/Scripts/python.exe scripts/research/golden_export_<p>.py --out tests/v3/golden/primitive/<p>/cases.jsonl` |
| crypto-py | `uv run --project python maturin develop --release -m rust/crypto-py/Cargo.toml` → `pytest python/tests/test_crypto_py_smoke.py` |

### 6-3. 아키텍처 테스트

| 테스트 | 내용 |
|---|---|
| `crypto-shadow/tests/no_private_capability.rs`(확장) | 범위 = rust/(target 제외) + ../python + ../strategies + ../config/v3 + ../ui/desk(node_modules 제외), 확장자 .rs/.toml/.json/.py/.ts/.svelte/.js. **읽기 실패 = FAIL**(`:62` `unwrap_or_default` 제거). 토큰 추가(대소문자 무시 표기 = ci): `ws-fapi` `ws-api.binance` `order.place` `order.cancel` `order.modify` `session.logon` `/fapi/v3/` `/sapi/` `/dapi/` `/papi/` `listenkey`(ci) `recvwindow`(ci) `x-mbx-apikey`(ci) `signature=`(ci) `"signature"` `Hmac<` `hmac::` `ring::hmac` `aws_lc_rs::hmac` `ring::signature` `ed25519`(ci) `testnet`(ci) |
| `crypto-runtime/tests/arch_deps.rs` | `std::env::var("CARGO")`로 `cargo metadata --no-deps`를 실행해 §2-3 금지 의존 대조 + Cargo.lock 신규 서명 crate 검사. 네트워크 없음 |
| `crypto-runtime/tests/arch_kernel_purity.rs` | 커널 crate 소스에서 금지 심볼 스캔, protection.rs import 금지, surface가 ledger 경로 문자열·READ_WRITE 플래그를 쓰지 않는지 |
| `crypto-domain/tests/config_forbidden_keys.rs` | 금지 키 TOML 파싱 거부, TOML float 거부 |
| `crypto-runtime/tests/live_endpoints.rs` | `PublicEndpoint` enum = GET 전용 허용목록. Arm A `test_binance_rest.py:125` allowlist를 KEEP-AS-IS로 이관 |
| ARCH:5·PLAN:90 문구 정정 | "컴파일 타임" → "cargo test 트립와이어(소스 스캔) + 의존 그래프 테스트" |

### 6-4. lints·clippy·profile 설정안 (파일 변경은 승인 필요)

```toml
# rust/Cargo.toml
[workspace.lints.rust]
unsafe_code = "forbid"                 # crypto-py는 [lints] 미상속
[workspace.lints.clippy]
disallowed_methods = "deny"
disallowed_types = "deny"
unwrap_used = "deny"
expect_used = "deny"
panic = "deny"
float_cmp = "deny"
[profile.dev]
opt-level = 0
debug = "line-tables-only"
[profile.dev.package."*"]
debug = false
[profile.release]
codegen-units = 1
lto = "thin"
debug = 1
overflow-checks = true
```

- 커널 crate(domain·data·map·scenario·campaign·shadow) 디렉터리마다 `clippy.toml`을 둡니다.
  - `allow-unwrap-in-tests = true`.
  - `disallowed-methods`: §2-3 목록.
  - `disallowed-types`: `std::collections::HashMap`, `std::collections::HashSet`, `std::net::TcpStream`, `std::net::UdpSocket`.
  - clippy가 설정 파일을 crate 디렉터리부터 찾는다는 것은 가정입니다. 원시 타입 메서드 경로 표기가 안 되면 purity 스캔이 대신합니다.
- runtime은 `live/clock.rs`·`perf.rs`에만 `#[allow(clippy::disallowed_methods)]`와 사유 주석을 둡니다.

### 6-5. 경로·target·디스크

- **target**: 현재 위치(`rust/target`)를 유지합니다. G: 여유 13.5GB라 이전할 곳이 없습니다.
  - 상한 8GB(`# unverified initial`). 넘으면 `cargo clean`을 별도 호출로 합니다.
  - DataFusion을 비기본 feature로 빼면 debug 산출 77%(RP-10 실측 4,539,664,900B / 5,874,764,423B)가 기본 빌드에서 빠집니다. 효과는 측정 전이므로 단정하지 않습니다.
- **MAX_PATH**: 레포 루트가 26자로 짧습니다. pytest `--basetemp=C:/pt/<짧은이름>` 규칙을 유지합니다.
- **uv 캐시**: 기본 위치가 C:(`%LOCALAPPDATA%\uv\cache`)입니다. `uv sync` 뒤 `uv cache prune`을 별도 호출로 합니다.

### 6-6. DataFusion 판단

- **판정**: 결정 경로 사용 금지(불변). `crypto-store`에 `optional = true` + feature `sql`(기본 off, 켜는 crate 0)로 둡니다.
- 근거:
  - 소비자가 없습니다. Tape는 Rust k-way merge로, 연구 SQL은 DuckDB로 합니다.
  - 다중 파티션 집계는 행 순서가 비결정적입니다.
  - arrow 버전을 DataFusion 릴리스에 묶습니다(세션:62 60.0.0 이중 arrow 사례).
- 이 방식은 대표님이 승인한 등록을 보존하므로 "제거" 논쟁이 필요 없습니다.
- 재도입 조건: surface 대화형 질의가 필요해지면 `crypto-surface`의 feature로 켜되, ORDER BY 전순서 키 필수, target_partitions=1, 산출물을 결정 입력으로 쓰지 않습니다.

### 6-7. 저장 예산·보존 (대표님 'DB 무한 증가 방지')

원칙:
1. SQLite에는 변경 가능 상태와 결정 전이만 둡니다. per-tick 쓰기는 0입니다(ARCH:73).
2. 시계열 대량 자료는 Parquet 파티션으로 둡니다. 불변이고 압축되며 파티션 단위로 지울 수 있습니다.
3. 저장소마다 바이트 상한, 보존 규칙, 소유자, 알림을 둡니다.
4. 원장(증거)은 삭제하지 않습니다.
5. `gc`는 dry-run 계획만 만들고, 삭제는 별도 호출로 합니다.

상한은 전부 `# unverified initial`이고 I34 실측으로 잠급니다.

| 저장소 | 형식·writer | 상한 | 보존 | 초과 시 |
|---|---|---|---|---|
| 레이크 H1 native 봉 | Parquet ZSTD · crypto_etl | 측정 후 잠금 | 영구(불변) | — |
| 레이크 H2 aggTrades·OI·펀딩 | Parquet · crypto_etl | 20GB | coverage 구간만 | 적재 중단 + 보고 |
| 라이브 호가 top-N | Parquet 일 파티션 · runtime | 30일 롤링 + 캠페인 사건 ±N분 슬라이스 | depth diff 전량 저장 0(분당 약 84,000 프레임 실측, SAF-10) | `CapabilityDegraded(STORAGE)` 알림 |
| 라이브 결정 입력 Tape | Arrow IPC ZSTD · runtime | 2GB · 30일 롤링 + 사건 슬라이스 | soak 창 이상 | 알림, 신규 위험 0 없음 |
| ledger.sqlite3 | SQLite WAL · runtime 단일 | append-only, 일 증가량 경보 | 영구 | 경보 |
| WAL | 〃 | `journal_size_limit` 64MB, `wal_autocheckpoint` 1000, 체크포인트 사건마다 `wal_checkpoint(TRUNCATE)`, `synchronous=FULL` | — | — |
| 체크포인트 스냅샷 | 원장 테이블 | 최근 3개 | 이벤트는 영구 | 오래된 스냅샷만 정리 |
| readmodel | Arrow IPC 세대 파일 | 최근 2세대 | — | — |
| 재생 run | Parquet + run 원장 | 전체 20GB LRU(golden·표시 run 제외) | 요약·체인은 영구 | `gc` 계획 |
| 연구 study | Parquet | study당 5GB | — | 보고 |
| DuckDB 카탈로그 | VIEW만 | 50MB 미만 | — | — |
| rust/target · python/.venv · uv cache | — | 8GB · 측정 · prune | — | clean 별도 호출 |
| Arm A 저장소 | 동결 | 증가 0(진짜 정지 후) | 보존. 압축·보관은 대표님 결정 | — |

readmodel을 세대 파일로 두는 이유(NEW-06): Windows에서는 열린 파일 위로 rename 교체가 막힐 수 있습니다(가정).

### 6-8. 지침 변경 제안 (대표님 지시 사안, SAF-18 · RP-16)

- AGENTS §10에 §6-2 명령 4줄을 추가합니다.
- AGENTS §11 표와 `review_stack.md` §1을 확장합니다.
  - S0 구역 추가: `rust/crypto-campaign/` `rust/crypto-shadow/` `rust/crypto-runtime/` `rust/crypto-data/` `config/v3/`.
  - 전략 구역 추가: `rust/crypto-map/` `rust/crypto-scenario/` `strategies/packages/`.
- PreToolUse 훅 확장:
  - `CODE_SCOPE_PREFIXES`에 `rust/`·`python/`·`00_auto_trade/` 추가.
  - `.rs`·`Cargo.toml` 검사 추가.
  - "Use the testnet endpoint only" 문구 삭제(AGENTS §2와 충돌).
  - `safety_invariant_check.py`의 `V3_TREE` 확장.

---

## §7. 성능 예산 측정 계획 (RP-18)

**측정 규약**
- release 프로필(`overflow-checks = true` 포함)로만 측정합니다. `perf` 서브커맨드는 `cfg!(debug_assertions)`이면 거부합니다.
- 봇 정지 창에서만 하고, 동시 빌드·pytest는 0입니다.
- 입력 매니페스트 해시를 고정합니다.
- 워밍업 1회 + 측정 5회. 중앙값·p95·max를 기록하고 warm과 cold를 분리합니다.
- 함께 기록할 것: CPU(`Get-CimInstance Win32_Processor`), 전원 계획(`powercfg /getactivescheme`), 동시 프로세스 목록.
- 결과는 `pipeline/results/session_<date>_perf_budget.md`와 JSON으로 남깁니다.
- 잠금값 = p95 × 1.5(`# unverified initial`). 기록 위치는 `config/v3/ops/perf_budget.toml`입니다. `ops/` 하위는 fingerprint에서 제외합니다.

**도구**: runtime 내부 `Instant` 계측(runtime에서만 허용), RSS는 하니스가 PowerShell `PeakWorkingSet64`를 샘플링, 디스크는 전후 파일 크기. criterion·windows-sys는 추가하지 않습니다.

| 지표 | 명령 | 잠금 지점 |
|---|---|---|
| 빌드 시간·target 크기 | `cargo build` 전후 크기 | 0%·20% |
| 레이크 읽기·리샘플 처리량(행/s) | `perf bars` | 20% |
| 지도 5심볼×5년 전체 시간·RSS | `perf map` | 30% |
| LSM·추세 step 지연 p50/95/99 | `perf step --stage map` | 40% |
| 시나리오·트리거 step 지연 | `perf step --stage scenario` | 50% |
| 캠페인·회계 step 지연 | `perf step --stage campaign` | 70% |
| 재생 end-to-end(steps/s, 총 시간, RSS, write 바이트), 체인 오버헤드, run 원장 commit p99·WAL 최대 | `perf replay` | 80% |
| ingest lag(received − source) p50/95/99, barrier 닫힘 지연, 결정 지연, 복구 시간, 디스크/일(tape·원장·top-N) | live soak 계측 | 100% |

---

## §8. 추가·변경 의존성 (전부 승인 필요)

| 이름 | 대상 | 용도 | 대안(권장 여부) |
|---|---|---|---|
| sha2 0.11.0 | domain(직접) | SHA-256 | blake3는 Python 비표준이라 기각 |
| arrow 59 (+`ipc_compression`) | store(feature), surface·py(직접) | IPC zstd, IPC 읽기 | — |
| toml 1.1.6 | runtime(직접) | 설정 로더 | scenario 재수출(비권장) |
| **제거** rand | shadow | — | 키 기반 SHA-256(필요 시) |
| **optional화** datafusion | store `sql` | — | 완전 제거(측정 후) |
| **이동** reqwest·tokio-tungstenite·tokio | data → runtime `live` | — | — |
| **이동** arrow·parquet | data → store | — | — |
| **제거** crypto-store | data·surface에서 | — | — |
| **제거/추가** crypto-runtime / crypto-data | py | — | — |
| 보류: proptest·insta | — | 속성·스냅샷 | **hypothesis 생성 golden + 정준 JSONL(권장)** |
| 보류: criterion·windows-sys | — | 벤치·RSS | **perf CLI + PowerShell(권장)** |
| 보류: libm | — | 초월 함수 결정론 | **커널 초월 함수 금지(권장)** |
| 보류: clap · cargo-deny | — | CLI · bans | **수작업 파서 · `arch_deps.rs`(권장)** |
| Python 설치 | python/.venv | §4-2 표 9종 | 전역 사용 금지 |

---

## §9. 첫 구현 순서와 진행률 0~100 (RP-21)

### 9-1. 진행률 사다리

- 진행률 = **실행 증거가 green인 마지막 지점**입니다. 가중치·부분 점수는 없습니다.
- M1이 FAIL·INCONCLUSIVE이면 해당 지점에서 멈추고 failure attribution owner를 표시합니다.
- `build_cryptoplan.py:1459`의 "완료÷전체" 계산은 이 표를 읽도록 바꿉니다.

| % | PLAN ID | 플랫폼 증거(Rust/Python) | 전략·관리 증거(반례) | 판정 명령 1개 |
|---|---|---|---|---|
| **0** 설계 동결 | D08 | 결정론 헌장(§3)이 ARCH §2·§3·§5·§7에 반영됨 · 의존 재배치 승인 · W01 green | STRATEGY 정정(SAF-02·03·04·05·07·11·12·19) 승인 | `cargo clippy --all-targets -- -D warnings` |
| **10** 기준선·자료 | I20·I21 | I20 진짜 정지(마커 0, 기준선 종료 01:10:04Z) · python/.venv + uv.lock · 레지스트리 v1 · Kraken H1 native lake + 매니페스트 · holdout seed 커밋 · 디스크 게이트 PASS | T04·T05 | `python -m crypto_etl verify --manifest …` |
| **20** 계약·봉 SSOT | I22 | domain 타입 · 정준 인코딩 교차 golden 바이트 동일 · store lake reader가 I21 레이크 봉인 · bars·PIT · 아키텍처 테스트 3종 | T01(초↔ms) · T02 · 봉 시리즈 해시 2회 동일 | `cargo test -p crypto-domain --test canon_golden` |
| **30** 지도 생산자 | I23 | profile·pivots·cluster exact parity · zone revision PIT · release 성능 측정(map) | T41 · T49 | `cargo test -p crypto-map --test map_parity_profile` |
| **40** LSM·추세 | I24·I25 | barrier·전순서(셔플 → 동일 해시) · 전이별 가격원 표 · HARD_INVALIDATION 상수 | T09 T29 T30 T33 T34 | `cargo test -p crypto-map --test lsm_transitions` |
| **50** 시나리오 | I26~I28 | 카드 4종 · emergency 기반 room gate · 트리거 13 · 레시피 9 컴파일 · 미세구조 · 09-18 fixture 1회 실행 **보고**(게이트 아님, 사전 등록 config_hash, SAF-14) | T03 T06 T10 T11 T18 T37 T40 T42 | `cargo test -p crypto-scenario --test cards` |
| **60** 자본·이관 동결 | I29·I30-a | 정수 사이징·예약·feasibility · 승인 비공개 생성자 · kill epoch·심볼 · I30-a 동결표 · primitive golden 전량 PASS | T14 T16 T19 T21 T23 T36 T43 T44 T45 T46 | `cargo test -p crypto-campaign --test primitive_golden` |
| **70** 관리 문법·회계 | I30 | 관리·ratchet·승격·회계 항등식(Money e16 exact) | T12 T13 T15 T17 T24 T31 T32 T35 | `cargo test -p crypto-campaign --test manage_grammar` |
| **80** 섀도우·재생 | I31·I32 | 보호 상주 stop 모형 · 3-arm · 재생 하니스 · DecisionHash 2회·스레드·debug/release 동일 · Golden Tape 커밋 · 독소 사건 격리 · crypto_py 휠 스모크 | T19 T20 T27 T38 T39(결정적 독소) T47 | `cargo test -p crypto-runtime --test golden_decision_tape` |
| **90** 검증 게이트 | I33·R05 | 사다리 9단 PASS/FAIL/INCONCLUSIVE(_NO_UNTOUCHED) 산출 · walk-forward artifact만 · attribution(결과 무관) | M0·M1 판정 산출 | `crypto-runtime replay --run-manifest …`(+ ladder 리포트) |
| **100** 24/7·인수 | I34~I37 | live feature · 라이브 Tape 재생 = 라이브 원장 체인 24h 일치 · failure matrix · 5일 soak · 저장 상한 5일 유지 · legacy zero | T25 T26 T39 | soak 리포트 |

- **경제성 축(별도)**: M0 측정 신뢰 → M1 holdout 비용 후 엣지 하한 > 0(P5 게이트) → M2 월 로그수익 하한 ≥ log 1.5 → M3 일 기하평균 하한 ≥ 10%(PLAN:13).
- **현재 위치**: 0% 미달입니다. 0% 조건 중 "cargo check PASS"만 세션 기록상 충족했습니다(재실행 안 함). D08·헌장 반영·의존 재배치 승인·W01은 미충족입니다.

### 9-2. 작업 단위 (crate·파일·테스트)

| W | 지점 | crate/위치 | 파일 | 테스트(⑤ 1회) |
|---|---|---|---|---|
| W01 | 0 | 워크스페이스 | `rust/Cargo.toml`(lints·profile) · 6개 crate `Cargo.toml` 재배치 · 커널 crate `clippy.toml` ×6 | `cargo clippy --all-targets -- -D warnings` |
| W02 | 0→10 | shadow·runtime | `crypto-shadow/tests/no_private_capability.rs`(확장) · `crypto-runtime/tests/{arch_deps,arch_kernel_purity}.rs` | 3개 `--test` |
| W03 | 10 | python | `python/pyproject.toml` · `uv.lock` · `src/crypto_contracts/*` | `python/tests/test_canonical.py` |
| W04 | 10 | domain/schemas | `schemas/lake/{bar_ohlcv,instrument_spec,mark_1m}.v1.json` | `test_registry.py` |
| W05 | 10 | crypto_etl | `sources/kraken_ohlcvt.py` · `write.py` · `manifest_build.py` · `holdout_seed.py` · `tests/v3/holdout/seed.v1.jsonl` | `test_etl_kraken.py`(zip 일부 fixture) |
| W06 | 20 | domain | `num.rs time.rs ids.rs instrument.rs canon.rs fingerprint.rs` · `tests/v3/golden/{canon,numeric,time}` | `canon_golden` · `num_quantize` · `time_calendar` |
| W07 | 20 | domain | `envelope bar level trend scenario capital campaign shadow authority capability artifact holdout transition config readmodel .rs` | `config_forbidden_keys` · `transition_roundtrip` |
| W08 | 20 | store | `lake/{registry,reader,manifest,content_hash}.rs` · `arrow_compat` golden | `lake_reader_rejects`(Int64 시각·tz 없음·s 단위) |
| W09 | 20 | data | `bars/{series,aggregate,calendar,revision}.rs` · `pit.rs` · `envelope_check.rs` | `bars_resample` · `pit_asof`(T01) · `bar_series_hash` |
| W10 | 30 | map + scripts | `pycompat profile pivots cluster period_levels naked_poc round_levels zone atr config .rs` · `scripts/research/golden_export_{profile,pivots,quantize}.py` | `map_parity_profile` · `zone_revision_pit`(T49) · T41 |
| W11 | 40 | map·data | `lsm approach trend alignment kernel .rs` · `data/barrier.rs` | `lsm_transitions`(T30 T33 T34) · `trend_states`(T09 T29) · `barrier_order` |
| W12 | 50 | scenario | `book select risk_geometry room_gate cards pairing ttl tags .rs` | `cards`(T29 T30 T37 T40 T42) · `risk_geometry_emergency` |
| W13 | 50 | scenario + strategies | `trigger/* recipe/* evidence intent .rs` · `strategies/schema/strategy_package.v1.json` · 패키지 9 | `triggers`(T06 T10 T11 T18 T33) · `microstructure`(T03) |
| W14 | 60 | 문서 + scripts | STRATEGY §14 I30-a 동결표 · `golden_export_{minimums,no_retreat,add_cap,protection_debt}.py` | golden 생성 1회 |
| W15 | 60 | campaign | `approval sizing reservation feasibility protection_debt .rs` | `primitive_golden` · `capital`(T14 T16 T19 T21 T23 T36 T43 T44 T45 T46) |
| W16 | 70 | campaign | `campaign thesis_health manage ratchet promotion accounting .rs` | `manage_grammar`(T12 T13 T15 T17 T24 T31 T32 T35) |
| W17 | 80 | shadow | `limit_policy queue arms fills costs protection effect_gate counterfactual .rs` | `shadow_fills`(T19 T20) · `protection_resting_stop`(T47) |
| W18 | 80 | store·runtime | `ledger/* checkpoint holdout tape/* wal .rs` · `kernel chain replay run_manifest funnel attribution config .rs` · CLI | `golden_decision_tape`(T38) · `quarantine`(T39 결정적) · `holdout_refusal` · T27 |
| W19 | 80 | py | `crypto-py/src/*` | `test_crypto_py_smoke.py` |
| W20 | 90 | python | `crypto_research/*` · `crypto_models/*` | `test_artifact.py`(walk-forward·holdout 교집합 거부) |
| W21 | 100 | runtime `live` | `live/*` · `control semantic supervisor recovery projection .rs` | T26 · T39 · `live_endpoints` |
| W22 | 100 | surface · ui | `crypto-surface/src/*` · `ui/desk` | T25 · 화면 재계산 0 |
| W23 | 100 | ctl | `scripts/ops/crypto_ctl.py` v3 명령·fan-out | dual-run 비교표(I36) |
| W24 | 100 | 전체 | failure matrix · soak · legacy 이동 | I37 |

---

## §10. 반영한 finding

### 10-1. finding별 반영 위치

| id | 반영 위치 |
|---|---|
| RP-01 | §3-1·§3-2 · §2-2 domain `instrument.rs` · W06·W15 |
| RP-02 | §3-10 · §5-6 inbox · T43·T44 |
| RP-03 | §3-3 · §5-2 `label_semantics` · W08 |
| RP-04 | §5-5 · §3-7 `calibration_set_hash` · W20 |
| RP-05 | §3-7(RunKey 보정: release_bundle 제외) · W18 |
| RP-06 | §3-6 · W06 교차 golden |
| RP-07 | §3-5 · §6-7 Tape 상한 |
| RP-08 | §3-8 · §8 rand 제거 |
| RP-09 | §2-1(10 crate 유지, `live` feature) · §2-3 |
| RP-10 | §6-6 · §6-4 profile · §6-1 게이트 |
| RP-11 | §5-4 · §9 60% 게이트(primitive golden 전량 PASS) |
| RP-12 | §5-4 parity 규칙 · `pycompat.rs` |
| RP-13 | §4 전체 |
| RP-14 | §1-1 P-4 · §4-4 |
| RP-15 | §5-2 · §5-3 · §1-2(파생은 Rust만) |
| RP-16 | §6-3 · §6-8 |
| RP-17 | §2-1 surface 비의존 · §6-7 WAL · readmodel 세대 파일 |
| RP-18 | §7 |
| RP-19 | §6-2 · §5-1(`CARGO_MANIFEST_DIR/../../tests/v3`) · hypothesis golden |
| RP-20 | §2-1 ARCH:38 정정 · `.spkg.json` 단일 · §6-3 ARCH:5 · SAF-20 연동 |
| RP-21 | §9-1 |
| SAF-01 | §3-10 · `enum Symbol` · T45 |
| SAF-02 | §3-10 KillMode · /kill = FLATTEN 기본 |
| SAF-03 | §3-10 · `FORBIDDEN_CONFIG_PREFIXES` · W07 테스트 |
| SAF-04 | §2-2 map `lsm.rs` HARD_INVALIDATION 단일 정의 · 카드·thesis_health 참조 · T32 |
| SAF-05 | §2-2 `risk_geometry.rs` · T46 · `room_min_r` 재시드는 R07 |
| SAF-06 | §2-2 `protection.rs` 상주 stop 모형 · §3-5 보호 선행 · T47 |
| SAF-07 | §1-2 `crypto_etl.macro` vintage_policy · T48은 R06 |
| SAF-08 | §2-3 · §6-3 |
| SAF-09 | §3-5 · §2-3 |
| SAF-10 | §3-3 · §3-5 write-ahead Tape · §6-7 |
| SAF-11 | §2-2 map `config.rs`·`zone.rs` · §5-4 revision 대조 · T49 |
| SAF-12 | §2-2 `lsm.rs` 전이별 가격원 표 |
| SAF-13 | §5-6 holdout 시드·3값 · 전방 재생 |
| SAF-14 | §9-1 50% 행(보고, 게이트 아님) |
| SAF-15 | §5-6 LLM 경계 |
| SAF-16 | §2-2 `approval.rs` · `ledger/writer.rs` · §2-1 py·surface |
| SAF-17 | §3-9(같은 스레드 fault domain으로 보정) |
| SAF-18 | §6-8 |
| SAF-19 | §2-2 `approach.rs` 기록 전용 · 문서 정정(STRATEGY:297·plan:120)은 lead |
| SAF-20 | §6-1 봇 게이트 · §5-6 기준선 종료 01:10:04Z |

### 10-2. 새로 발견한 것 (검증 전, lead 판정 필요)

| id | 심각도(제안) | 내용 · 근거 |
|---|---|---|
| NEW-01 | S2 | **지도 원천 venue와 집행 venue의 가격 좌표 계약이 없음.** ARCH:72·plan:31은 Kraken 현물 USD와 Binance klines를 같이 쓰는데, venue 변환 규칙이 STRATEGY·ARCH에서 검색되지 않음(`grep Kraken STRATEGY.md` 0건). 권장: 한 run 안에서 지도와 체결 모의는 같은 venue 시리즈만 씀. H1은 Binance USDⓈ-M 공개 kline을 주 시리즈로(5심볼 모두 5년 coverage라는 것은 가정), Kraken은 장기 보강과 교차검증에만 |
| NEW-02 | S2 | 거래량 i64 e8 한도 9.22e10 base를 XRP 월봉·주봉 거래량이 넘을 수 있음(가정). 조치: `Vol(i128)` / Decimal128(38,8) |
| NEW-03 | S2 | RP-05 수정안의 RunKey에 release_bundle_id를 넣으면 커밋마다 RunKey가 바뀌어 bump 강제 장치가 무력해짐. 조치: RunManifest로 분리 |
| NEW-04 | S1(운영) | C: 여유 14.2GB(11:46 KST)로 lead 측정(09:50경 17GB)보다 줄었음. 주 DB 크기는 lead 수치와 같아 원인이 아님(runtime.sqlite3 23,227,363,328B). G:도 13.5GB라 target·lake를 옮길 곳이 없음. 빌드 게이트 FAIL. 원인 식별이 모든 구현의 선행 조건 |
| NEW-05 | S2 | 초월 함수(ln·exp·pow)는 플랫폼 libm에 따라 머신 간 결과가 달라질 수 있어 T38 "다른 머신"을 깨뜨림. 조치: 커널에서 금지 |
| NEW-06 | S3 | Windows에서 열린 readmodel 파일 위로 rename 교체가 실패할 수 있음(가정). 조치: 세대 파일 |
| NEW-07 | S3 | 랩 `export_golden_rust.py`는 pickle → f64 바이너리를 레포 밖(DDOL-X)에 씀. v3 golden의 형식이나 선례로 쓰지 않음 |

**미확인으로 남은 것**
- PyO3 0.29의 GIL 해제 API 이름.
- clippy 설정 탐색 순서와 원시 타입 메서드 경로 표기.
- arrow-rs Parquet tz 문자열.
- DuckDB TIMESTAMPTZ Parquet 단위.
- Binance 주봉 시작 요일, data.binance.vision의 mark 1m 아카이브 존재.
- CPython 3.12 `sum` 구현 세부.
- Arm A 모듈의 전이 import가 서드파티 패키지를 요구하는지.
- 2번째 머신 확보 여부.
- 봇 재기동 주체.