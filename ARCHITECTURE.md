# ARCHITECTURE.md — 구조·프로세스·경계·데이터 계층 (v3.1 · 2026-09-23)

> 코드 미러. 목표 구조(v3 Rust 커널)와 현행 구조(Python V3 = Arm A, 라이브 영구 정지)를 한 문서에 둔다. 매매 목표·판단 의미는 [`STRATEGY.md`](STRATEGY.md), 작업 순서는 [`PLAN.md`](PLAN.md)·[`plan/scenario_first_v3.md`](plan/scenario_first_v3.md), 안전선은 [`AGENTS.md`](AGENTS.md)가 소유한다. 역사 서술은 넣지 않는다(구판 = git 이력). 설계 원문 = `docs/research/2026-09-23-scenario-first-v3/06~12`(근거이지 권위가 아니다).
> **판단 순서 = 생성형 시나리오 우선**(STRATEGY D-13): `지도 → 흐름 → 레벨 시나리오 → 발화 → 집행 → 다음 레벨 관리`. 이 문서는 그 순서를 어떤 crate·프로세스·저장소·시간 계약이 담는지만 적는다. 매매 의미는 STRATEGY 절 번호로만 가리킨다(부록 S-01).
> **절대 안전선**: 이 저장소는 authenticated order / signature / private endpoint capability를 만들지 않는다. `crypto-shadow`는 섀도우 전용 상태기계다. 부재는 **cargo test 트립와이어(소스 스캔) + 의존 그래프 테스트**가 강제한다(§7-3).
> **데이터 무한 증가 금지(대표님 지시 2026-09-23)**: 모든 저장 경로는 **소유 writer 1개 · 활성 보존 기간 · GB 상한 · 기간 경과 압축 보관 규칙 · 디스크 워터마크 가드**를 계약으로 가진다. 하나라도 없는 저장 경로는 설계 미완이며, `crypto-store`는 그 경로의 핸들을 만들지 않는다(§3).
> **상태 표기**: §1~§7·§9·§10은 목표 계약(설계 동결 대상)이다. 구현 실재(2026-09-23): `rust/` = workspace 골격(crate 10개, 본문 약 70줄, 의존 등록만), `python/`·`ui/desk/`·`strategies/` 없음. 실재 대조 규칙 = §11.

---

## §0. 두 세계와 권한

| 세계 | 위치 | 언어 | 권한 | 언제까지 |
|---|---|---|---|---|
| **v3 커널**(목표) | `rust/` workspace + `strategies/packages/` + `python/`(오프라인) + `ui/desk/` | Rust 2024 · Python 3.12 · TypeScript/Svelte 5 | 재생·백테스트·라이브 섀도우의 **단일 매매 의미론 소유자** | 영구 |
| **현행 Python V3**(Arm A) | `00_auto_trade/src/auto_trade/` · `tests/auto_trade/` | Python 3.12 | v3의 **기준선 자산**(봉인 원장·scan disposition·golden primitive·실패 사례). **라이브는 영구 정지**(D-36). 비교는 봉인 원장 대 v3 재생으로만 한다(I36, 비게이트). 코드는 golden oracle로만 읽기 전용 실행 | P7 legacy authority zero(C100-10)까지 |
| 연구 랩 | `research/lab/`(백테스트 v1·Kraken 적재 R2) · `crypto-scenario-v1/research/fast_ab`(Rust 실험) | Python · Rust | 참고·자료 적재. 두 번째 트레이딩 엔진이 아니다 | v3 커널이 흡수하면 fixture로 강등 |

**Arm A 현재 상태(실측)**

| 항목 | 값 |
|---|---|
| 봇 | 2026-09-23 14:24:01 KST 정지. 14:24~14:51 `./ctl bot status` 미가동, 자동매매 토글 OFF |
| 07:49·13:15 재가동 원인 | 데스크 자동기동(`_ensure_observe_mode_bot`)이 kill 래치를 이유로 `ctl bot start`를 불러 토글을 ON으로 덮어쓴 결함. 커밋 `b70d00fa`로 제거(자동기동은 토글 ON일 때 `ctl bot keepalive`만). 효과 판정 = 24h start 마커 0 |
| kill 래치 · 포지션 | ON(`manual:telegram:/kill`, epoch 103) 유지 · 0 |
| 기준선 창(비교 증거, 닫힘) | 2026-09-18T08:07Z ~ 2026-09-22T22:40:29Z |
| BURNED 창(노출, 열림) | 2026-09-18T08:07Z ~ 최종 정지 후보 2026-09-23T05:24:01Z(= 14:24:01 KST). 이후 24h `crypto_ctl start` 마커 0 확인 전까지 열린 구간(S-09). 전체 BURNED 목록 = holdout 원장·STRATEGY EVID-00 |
| 저장소 증가 | 정지 뒤 `data/auto_trade_runtime/*.sqlite3*` 크기 합 변화 0B가 C10-02 조건(S-10) |

두 세계는 같은 자료(Parquet 레이크)를 읽을 수 있으나 서로의 상태를 쓰지 않는다. Arm A 라이브와 v3 라이브의 이중 상주는 없다(D-36).

---

## §1. v3 파이프라인과 crate 지도

```
공개 WS/REST ─▶ crypto-runtime::live ─▶ Tape(write-ahead) ─▶ Kernel::step(단일 스레드)
                 (수신·ingest_seq)                              │
   crypto-data(봉투 검증·봉 SSOT·PIT·호가·mark·barrier) ─▶ crypto-map(뷰·LSM·추세·정렬)
   ─▶ crypto-scenario(카드·여지 게이트·트리거·레시피) ─▶ crypto-campaign(승인·사이징·관리)
   ─▶ crypto-shadow(지정가·체결·보호) ─▶ DurableTransition ─▶ crypto-store(원장·레이크·보관)
                                                        └─▶ projection ─▶ readmodel ─▶ crypto-surface ─▶ ui/desk
재생 = 같은 Kernel::step에 봉인 Tape를 공급(crypto-runtime replay)
```

### §1-1. crate 10개

| # | crate | 책임(매매 의미의 정본 = STRATEGY 절) | 의존(목표) |
|---|---|---|---|
| 1 | `crypto-domain` | 타입·enum·수치/시간 newtype·정준 인코딩·SHA-256·fingerprint·**스트림 레지스트리 const**·**보존 클래스 enum**·config 금지 키. IO 0. 선언 파일은 크기 경고선 예외 | serde, serde_json, thiserror, **sha2 0.11.0**(추가) |
| 2 | `crypto-data` | **IO 없음.** EventEnvelope 검증 · PIT FactStore · 봉 SSOT(집계·리샘플·확정/잠정·revision) · 호가 상태(snapshot+diff 적용·resync 판정) · 파생 상태 · 능력 판정 · mark 시리즈 · barrier 상태기계 · `BarRing` 구조(인스턴스 소유 = runtime kernel) | domain |
| 3 | `crypto-map` | 레벨 생산자·sTF 뷰·blocking·등급·T1(STRATEGY §3 OBS-03·04) · LSM 21행(OBS-05) · 추세·정렬·BTC 컨텍스트(§4 STATE-01~04) · 접근 성격(R05 전 기록만) | domain, data |
| 4 | `crypto-scenario` | 카드 수명·짝 카드·TTL·태그(§5) · **ScenarioRevision 단일 writer**(campaign의 PROMOTE/REPLAN 요청도 reducer가 revision으로 만든다) · 위험 기하 u(P)·여지 게이트(§5·§8 RISK-00·§9 EXEC-00) · 결정적 키·심볼 안 충돌(§8 RISK-03·§5) · 논지 신호(§5·§6 MGMT-00) · 트리거 문법·레시피 컴파일러(§5) · rank(§4 STATE-03) | domain, map |
| 5 | `crypto-campaign` | 승인·배분·사이징·예약·feasibility·레버리지 규칙(§8 RISK-00~06) · thesis health·관리 결정·T 매트릭스·PYRAMID·체크포인트·ratchet·승격(§6 MGMT-00~07) · 회계 항등식·protection debt. Scenario를 직접 수정하지 않고 `ScenarioChangeRequest`만 낸다 | domain, scenario |
| 6 | `crypto-shadow` | 지정가 정책·큐 모형·3-arm 결정적 체결·부분체결·비용·역사실(§9 EXEC-00~04) · **보호 판정 순수 함수**(§6 MGMT-05·§9 EXEC-01·04) · effect gate(§8 RISK-06). private endpoint 0 | domain, campaign |
| 7 | `crypto-store` | 레이크 Parquet **유일 writer**(과거 적재·Tape 봉인·compaction·보관 계층)·reader·content hash · SQLite 원장 writer(lockfile + `BEGIN EXCLUSIVE`)/reader(RO) · 체크포인트 파일 · holdout 원장 검증 · readmodel 세대 파일 · **보존 레지스트리 강제·StorageBudget preflight**. DataFusion = 비기본 feature `sql`(소비자 0) | domain(+arrow, parquet, rusqlite; `[sql]` = datafusion optional) |
| 8 | `crypto-runtime` | 조립 유일 지점. `Kernel::step` · 체인 · 재생·attribution · config 로더 · 권한(`control`, epoch 증가 단일 writer) · LLM subprocess · projection · supervisor · recovery · scheduler(시계·timeout 공급) · **정비 태스크**(§4-2) · feature `live`: 공개 WS/REST 수신(Binance USDⓈ-M, `PublicEndpoint` 허용목록) · census · Tape write-ahead. 실제 주문 capability 없음 | 전 커널 + store, toml, tracing · `[live]` = tokio·reqwest·tokio-tungstenite |
| 9 | `crypto-surface` | Axum read model(readmodel 세대 파일 읽기) · WebSocket 델타 · why-not · provenance · **`ui/desk/dist` 정적 서빙** · 명령 경계 = `operator_command` 1개. 매매 state mutation 0 | domain, arrow(IPC 읽기), axum, tokio, serde |
| 10 | `crypto-py` | PyO3 순수 함수만(`canonical_hash`·`quantize_qty`·`quantize_from_f64_snap`·`map_snapshot`·`evaluate_trigger`). 입출력 = Arrow IPC bytes. live·원장 경로 없음. workspace default-members 제외 | domain, data, map, scenario, campaign, arrow, pyo3 |

Kraken·Deribit 라이브 어댑터는 커널 입력 레지스트리(§3-3)에 소비자가 없으므로 두지 않는다. Kraken 과거 자료는 `crypto_etl` 다운로드 + store ingest로만 들어온다(S-19).

### §1-2. 의존 방향(불변)

```
crypto-domain ← crypto-data ← crypto-map ← crypto-scenario ← crypto-campaign ← crypto-shadow
       ↑                                                                            ↑
crypto-store(domain; arrow·parquet·rusqlite; [sql]=datafusion)                      │
       ↑                                                                            │
crypto-runtime(전 커널 + store; [live]=tokio·reqwest·tungstenite) ───────────────────┘
crypto-surface(domain·arrow·axum·tokio)           crypto-py(domain·data·map·scenario·campaign·arrow·pyo3)
```

- 커널 체인 = `domain ← data ← map ← scenario ← campaign ← shadow ← runtime`. 뒤 crate는 앞 crate의 계약 객체만 보고 구현 내부를 모른다. 순환은 cargo workspace 구조로 불가능하다.
- **store는 domain에만 의존한다. 커널 crate(data~shadow)는 store에 의존하지 않고 runtime만 store를 쓴다. surface·py는 store·runtime에 의존하지 않는다.**
- **scenario는 `CampaignView`(domain 계약 객체, 직전 step 종료 상태)를 runtime에게서 입력으로만 받는다.** scenario → campaign 의존 0(T137).

### §1-3. 모듈 소유(함수 단위, 부록 S-01·S-02)

| 함수·모듈 | 소유 | 호출자 | 의미 정본 |
|---|---|---|---|
| `collect_members`·`fatigue_filter`·`build_views`·`classify_blocking`·`select_t1` | crypto-map::{producers, views, blocking} | map kernel | STRATEGY §3 OBS-03·04 |
| `lsm_on_1m`·`lsm_on_stf_close`(21행 L01~L21) · `lsm_pinned_step`(핀 기하 전용) | crypto-map::lsm | map kernel · scenario::thesis | §3 OBS-05 |
| 추세 5상태·정렬·BTC 컨텍스트 | crypto-map::{trend, alignment} | map kernel | §4 STATE-01~04 |
| rank(first-match 전함수) | crypto-scenario::rank | scenario::book | §4 STATE-03 |
| `emergency_line`·`u_cost`·`entry_cost`·`room_gate`·`room_limit_price` | crypto-scenario::risk_geometry | scenario::book(CREATED/REVISED/단계 재검사) · campaign::sizing(import) | §5(I·E 식) · §8 RISK-00(u(P)) · §9 EXEC-00(cost·p*) |
| `admission_key(card)` | crypto-scenario::arbitrate(순수) | campaign::approval | §8 RISK-03 |
| `arbitrate_symbol`(심볼 안 충돌) | crypto-scenario::arbitrate | scenario::book(입력 `CampaignView`) | §5 |
| 논지 = 짝 발화 → `ThesisSignal` | crypto-scenario::thesis | campaign::thesis_health | §5 · §6 MGMT-00 |
| `allocate`(증거금 합산 탐욕 배분, `CAPACITY_RANKED_OUT`) | **crypto-campaign::approval** | runtime step ⑨ | §8 RISK-03 |
| `size_stage` · `liq_feasible` · `leverage_rule` | crypto-campaign::{sizing, feasibility} | approval | §8 RISK-00·05 |
| `thesis_health`(4층) | crypto-campaign::thesis_health | manage | §6 MGMT-00 |
| `manage_decide`(first-match, 결정 묶음 1개) | crypto-campaign::manage | runtime step ⑨ | §6 MGMT-01·02 |
| `pyramid_check` · `checkpoint_decide` | crypto-campaign::{pyramid, checkpoint} | manage | §6 MGMT-03·07 · §8 RISK-04 |
| ratchet(no-retreat = 정수 Px 비교 + revision CAS) · 승격 요청 | crypto-campaign::{ratchet, promotion} | manage | §6 MGMT-05·06 |
| `protection_eval` | **crypto-shadow::protection** | runtime step ③ | §6 MGMT-05 · §9 EXEC-01·04 |
| `effect_gate`(kill_epoch 대조, 위험 축소·보호 면제) | crypto-shadow::effect_gate | runtime step ⑩ | §8 RISK-06 |
| barrier 상태기계 / 시계·timeout 공급 | crypto-data::barrier / crypto-runtime::scheduler | kernel | 이 문서 §5-5 |
| 재기동 복구 | crypto-runtime::recovery | supervisor | §9 EXEC-05 · 이 문서 §6-4 |

Rust 문서·코드 주석에는 매매 의미(식·임계·전이 조건)를 다시 쓰지 않고 위 STRATEGY 절 번호만 적는다. 두 벌 정의가 생기면 STRATEGY가 이긴다.

### §1-4. 금지 import와 강제 수단

| 금지 | 강제 수단 |
|---|---|
| 커널 crate(domain~shadow) → store·runtime·surface·py·tokio·reqwest·tungstenite·arrow·parquet·rusqlite·datafusion | `rust/crypto-runtime/tests/arch_deps.rs`(`cargo metadata --no-deps`로 멤버별 직접 의존 대조) |
| surface → store·campaign·shadow·runtime · py → runtime | 같음 |
| reqwest·tokio-tungstenite는 runtime(optional `live`)에만 | 같음 |
| 직접 의존 금지: hmac·ed25519-dalek·rsa·ring·aws-lc-rs·jsonwebtoken·rand | 같음(ring·aws-lc-rs는 rustls 전이 의존이라 직접만 금지) |
| Cargo.lock에 hmac·ed25519-dalek·ed25519·rsa·jsonwebtoken·signature 신규 등장 | `arch_deps.rs` lock 스캔(현재 0건) |
| `crypto-shadow/src/protection.rs`에서 `crypto_campaign`·`crypto_scenario`·`crypto_map` 사용 | `arch_kernel_purity.rs` 소스 스캔 |
| 커널 crate에서 `SystemTime::now`·`Instant::now`·`chrono::Utc::now`·`thread::spawn`·`std::fs`·`std::net`·`HashMap`·`HashSet`·`sort_unstable*`·`f64::{ln,exp,powf,powi,log*,sin,cos,tan,mul_add}` | crate별 `clippy.toml` disallowed-methods/types + `arch_kernel_purity.rs` 소스 스캔 이중화 |
| surface가 원장 경로 문자열·SQLite READ_WRITE 플래그 사용 | `arch_kernel_purity.rs` |
| 레지스트리(§3-3)에 없는 스트림의 store 핸들 생성 | crypto-store 핸들 생성자 + T111 |
| **강화(2026-09-24 검수 반영)**: 커널 외부 의존 = 허용 목록(crypto-* · serde · serde_json · sha2 · thiserror · chrono · toml · tracing), store의 멤버 의존 = domain만, 예상 밖 새 멤버 금지, 다른 멤버의 optional feature(`sql`·`live`) 켜기 금지, 서명 계열에 openssl·p256·k256·ecdsa 추가, 초월 함수 = f32·f64 std 전체(§5-4 허용 목록 밖), 커널 std::process·std::env·별칭 그룹 import 금지, private 능력 토큰에 Python·JS 서명 관용구·주문 라이브러리·USER_DATA 경로 추가 | `arch_deps.rs` · `arch_kernel_purity.rs` · 커널 `clippy.toml` · `no_private_capability.rs`(음성 사례 포함) |

---

## §2. 계약 객체 (v3, `crypto-domain` 소유)

필드 타입은 §5-1 수치 규칙을 따른다(가격·수량 = e8 정수, 금액 = e16, 시각 = µs UTC).

| 객체 | 핵심 필드 | 생산 → 소비 |
|---|---|---|
| `EventEnvelope` | event_id · venue · symbol(`enum Symbol{BTC,ETH,SOL,XRP,BNB}`) · stream · source_event_time · received_at · **available_at** · venue_seq · ingest_seq · schema_version · source_revision · payload_hash · provenance(A_DIRECT/B_RECONSTRUCTED/C_MODELLED/D_ESTIMATED — STRATEGY OBS-01) · quality · capability_id | runtime::live·store::tape → data → 전부 |
| `Bar` | series_id(native/derived) · tf(`M1…MO1`) · open_time · 반개구간 `[open, open+interval)` · OHLC(e8) · volume(`Vol` i128 e8) · finalized · bar_source_revision · late | data → map·scenario·campaign |
| `InstrumentSpec` / `InstrumentHistory` | venue · symbol · tick · step · min_qty · min_notional · **mmr(Rate) · mmr_cum(Money) · mmr_table_version** · provenance · `spec_at(venue, symbol, at)` | domain → scenario·campaign·shadow |
| `LevelZone`(1층 지도) | level_id(가격과 무관) · revision · producer · 대표 TF · lo/hi/mid · formed/confirmed/available_at · touches[] · reactions[] · **structural_role(SUPPORT/RESISTANCE)** · role_history[] · strength(tuple) · blocking · grade | map → scenario·campaign·surface |
| `ZoneView`(2층 sTF 뷰) | view_id = (부모 level_id, sub_index = 앵커 멤버 digest) · sTF · lo/hi/mid · A_s · grade · blocking · **relative_position(ABOVE/INSIDE/BELOW)** | map → LSM·카드(카드가 보는 유일한 기하) |
| `EpisodeGeom` | {lo, hi, mid, ε, A} — TOUCH에서 동결, 체크포인트에 저장 | map::lsm → scenario::thesis·campaign |
| `LsmState` | track_id(생성 시 view_id·sTF·생성 마감 digest, 뷰 re-key에도 불변) · (level_id#sub, sTF) · phase{IDLE, APPROACHING, TESTING, HELD, BROKEN_PROV, EXPIRED} · a{ABOVE,BELOW} · episode_id · geom · break_id · accept_count · dwell · retest_count · fail_count · departure_ok · pending_expire · role_uncertain · role_history · touch_id(TOUCH 행이 설정, 에피소드 사슬 유지, IDLE/APPROACHING에서 해제) | map 내부 → 체크포인트 |
| `LevelEvent` | track_id · view_id · sTF · 종류(정본 = STRATEGY OBS-05 L01~L21: LEVEL_APPROACH · TOUCH · CLOSE_BREAK[GAPPED] · LEVEL_HELD{REJECT·SWEEP·DEPART} · TEST_TIMEOUT · ACCEPT(RETEST_HOLD) · ROLE_FLIP · RETEST_PENDING · BREAK_VOID · BREAK_FAIL · LEVEL_LEAVE · LEVEL_EXPIRE · CAPABILITY_GAP · ROLE_UNCERTAIN) · episode_id · touch_id(행 뒤 상태, 종료 행은 해소한 touch) · bar_ref · available_at · 멱등 키(track_id, sTF, episode_id, transition, bar_close_time) | map → scenario·campaign (durable) |
| `TrendContext` | tf · direction · location(room_up/down, near_major) · health · maturity · hazard · map_bias(+source) · flow | map → scenario |
| `ScenarioCard` | card_id · revision · scenario_tf · view_id · track_id · touch_id?(T60 소비 키, TOUCH 전 null) · side · kind(SB/SX/RB/RF, 변형) · alignment · rank · evidence_score · calibrated_probability? · anchor_zone · stages[] · 논지선 I · 비상선 E · targets[T1(뷰 \| 접근 기원 밴드), T1_near, T2 \| BLUE_SKY] · allowed_recipes[] · supporting_evidence[] · conflicting_evidence[](출처·판정·provenance·available_at, 크기·확률 미사용 I14) · tags[] · ttl · pin{**package: full PackagePin**, map_revision, recipe versions, config_hash, **emergency_px, calibration_artifact_id**} | scenario → campaign·surface |
| `ScenarioRevision` | card_id · from → to · kind(CREATED/REVISED/PROMOTED/INVALIDATED/EXPIRED/REPLACED) · cause(LevelEvent/TriggerEvent/ScenarioChangeRequest ref) | **scenario reducer → 원장** |
| `ScenarioChangeRequest` | campaign_id · entry_card_pin · current_revision · action(PROMOTE/REPLAN) · cause · requested_policy_delta | campaign → runtime → scenario reducer |
| `TriggerEvent` | card_id · recipe_id · event · trigger_tf · bar_ref · price_basis · available_at · consume_key · ambiguity | scenario → campaign |
| `EntryIntent` | full PackagePin · card_id · stage(닫힌 enum = STRATEGY §5 단계표) · side · zone band · limit policy · expiry · intent_hash | scenario → campaign |
| `ThesisSignal` | campaign_id · kind{PAIR_FIRED \| RISK \| RISK_CLEARED} · LevelEvent ref · 핀 기하 ref | scenario::thesis → campaign::thesis_health |
| `CampaignView` | 직전 step 종료 시점의 캠페인 요약(심볼·방향·상태·핀·레이어 요약) | runtime → scenario::arbitrate(입력 전용) |
| `CapitalRequest / Grant / Denial` · `RiskApproval` | campaign_id · layer_id · risk_fraction · multipliers · qty · feasibility checks · reservation_id · **kill_epoch · intent_hash · expiry** · DenialReason(닫힌 enum). `RiskApproval`·`ApprovedOrderIntent`는 **`crypto-campaign` 소유**(`approval.rs`, C60-07 — 비공개 생성자가 의미를 가지려면 생성하는 crate에 있어야 한다, 2026-09-24 결정), `pub(crate)` 생성자, Deserialize 미구현. domain은 Request/Grant/Denial만 | campaign 내부 → shadow |
| `Campaign` / `Layer` | campaign_id · **entry_card_pin(불변)** · current_management_scenario_revision(명시 revision만 변경) · R0_plan · R_filled · build_state · layers[] · realized/unrealized(Money) · protection · cost budget · promotion history | campaign → shadow·surface |
| `ManageIntent` / `DecisionBundle` | campaign_id · action(닫힌 enum = STRATEGY §6 MGMT-01 결정 목록) · cause · sizes · ExitReason(닫힌 enum, MGMT-06). 평가마다 결정 묶음 1개 | campaign → shadow |
| `OrderIntent` / `ShadowOrder` / `ShadowFill` | OrderIntent full PackagePin · intent_hash · approval_id · limit policy · queue estimate(D) · fills[] · fees · funding · counterfactual paths | campaign → shadow → 원장 |
| `ProtectionState` | campaign_id · **close_stop(S_close) · realtime_stop(E_rt)**, 필드마다 no-retreat version + CAS · reduce-only · 보호 상태 PROTECTED/PENDING/DEGRADED(STRATEGY MGMT-00 이름) · mark_source{MARK_WS, MARK_SAMPLED, MARK_OFFICIAL, LAST_1M} | shadow ↔ campaign |
| `AuthorityState` / `OperatorCommand` | {kill_epoch: u64, mode: Clear\|Entries\|Flatten, reason, tripped_at, available_at} / {seq, nonce, command ∈ KILL_ENTRIES\|KILL_FLATTEN\|KILL_CLEAR, reason, requested_by, requested_at_us} | inbox → runtime::control → 전 커널 |
| `CapabilityMask` | 스트림별 READY/DEGRADED/MISSING · **H1 tier** = {BOOK: MISSING, aggTrades 수신시각: MISSING, TEXT: MISSING, mark: A_DIRECT 아카이브 또는 B_RECONSTRUCTED}(provenance 이름 = STRATEGY OBS-01 A_DIRECT/B_RECONSTRUCTED/C_MODELLED/D_ESTIMATED) | data → 전부 · RunKey 입력 |
| `StepBatch` / `BarrierClosed` | decision_at · boundary · events[] · barrier{boundary, present_mask, closed_at} | data::barrier·runtime → kernel(Tape 기록) |
| `DurableTransition` | §6-1 목록 · kind_rank | 전 커널 → 원장·체인 |
| `FundingSource` | run_key·symbol·정산/선택 시각·요율/관측 또는 가정·실제 admission/interval·선택 OHLC/원천·canonical source_id. 노출0도 선택, 당시 가격 결손은 None | domain 검증 → runtime 선택 → campaign 단일 회계 → P1 원장 |
| `RetentionPolicy` / 보존 클래스 | stream_id · class(§3-5) · active_ttl · rollup · cap_bytes(구역) · budget_bytes_per_day · consumers[] · archive_rule | domain(const) → store(강제) |
| `StreamRegistry` | R1~R19(§3-3) const 표. 레지스트리 밖 스트림은 표현 불가 | domain → store·runtime::live |
| `ModelArtifact` | artifact_id · kind · schema_version · trained_window[] · excluded_windows[] · trained_through · available_at · embargo_us · input_manifest_hash · code_hash · sha256. 확률 = Rate e8 | Python → Rust 로더(§10-6) |
| `ClassificationEnvelopeV1` | TEXT 분류 enum · 인용 hash · instrument_ids | crypto_semantic → runtime 재검증 → Tape |
| `SemanticFingerprint` / `RunKey` / `DecisionChain` / `ReleaseBundle` | §5-7 | runtime |

**I43 과거 가격 시점 인수(v37/참조 A·B0.29.0, 2026-10-02 11:30 KST).** read_mark_close_at는 기존 decision barrier에 admitted된 원천 중 경제 시각 at까지 마감된 mark minute만 선택한다. confirmed fallback은 ordered feed의 available_at에 partition_point를 적용하며 이후 봉이나 GAP으로 제거된 과거 자료를 최신 가격으로 메우지 않는다. official/last 우선순위와 늦게 도착한 과거 가격의 경제 시각은 보존한다. 실제100 대신 이후200 실패 재현·보완, actual mark 보존 제거/폴백·GAP 결손·Kernel 정산100.2 및 관련 관리/핀/교체 회귀를 격리 인수했다. 최초 정산 원천 projection·기정산 correction·terminal source와 full-state/상주는 후속이며 신규 증가 guard를 유지한다. 증거=`pipeline/results/session_20261002_i43_funding_source.md`.

**I43 시간별 재고 소비(v36, 부분 인수·보존 배분 회귀/자산 마감 완료).** CampaignLedger의 경제 시각별 누계는 정산 직전 수량을 제공하고 현재 surviving cohort 누계는 해당 분봉 마감까지 진입한 미감축 재고만 보호에 제공한다. ProtectionInput은 명시 history/qty_step이 필수이며 미래/역행/결손·actual 불일치를 거부한다. 과거 stop은 Through(fill.filled_at)의 레이어/수량만 감축하고 instrument step으로 내림한다. 양의 eligible 수량이 한 step 미만이면 fill/fee를 만들지 않고 ProtectionTriggered(fill_e8 없음)와 현재 actual inventory의 공통 Emergency reduce로 전달한다. 실제 stop/미체결 breach의 사건은 당시 판정 stop 가격/version을 기록하며 현재 보호를 과거 선으로 되돌리지 않는다. 레이어 내부 cohort 감축은 누적 비례량의 올림/인접 prefix 차이로 배분해 접기 전후 현재/후속 보호 수량을 유지한다. 기존 레이어 간 pro-rata/identity 잔여·평균 원가·cash 항등식과 이미 감축된 물량/이후 진입분의 과거 가격 청산 금지는 유지한다. 일부만 감축되면 사용한 보호 version을 재사용하지 않고 동일 가격의 다음 경계 보호 신원과 공통 Emergency reduce로 잔여를 관리한다. 이미 더 새 보호선이 있으면 그 선을 보존한다. 의무 전량 감축은 선택 TACTICAL/부분 exit보다 우선하고 frozen에도 공통 effect gate를 사용한다. funding은 현재 잔량/OPEN 여부 대신 정산 직전 노출을 읽고 CLOSED 합계에는 새 funding delta만 더한다. 보호 미확정 경계와 funding watermark까지 memory를 보존/접으며 영속 증거 변경/삭제·틱별 snapshot append는 없다. 기정산 구간의 native/stop funding 보정과 terminal/orphan/closed 증가·takeover·I44/전체 I43 인수는 후속이다. 증거=`pipeline/results/session_20261002_i43_inventory_history.md`.

**직전 I43 native runtime 소비(v35).** WorkingOrder의 native fills는 공통 native_fills→booking 소비자 하나로 기장하며 consumed_fills는 주문 DecisionHash에 들어간다. 자본 certificate의 경제 intent와 봉인 order hash를 구분해 원래 승인/receipt를 연결한다. 열린 예약/해제된 grant는 각각 기존 record_fill/cumulative 정산 경로를 사용한다. 실제 inventory의 보호 debt는 선택 관리와 별개로 공통 effect gate의 의무 rearm에 전달한다(실제 frozen 장애·debt0·원래 pin/재고 유지 인수 통과). 감축 admission은 체결이 아니므로 rearm 상한은 actual exposure다. 예정 잔량은 reduce 요청 공유/한도용이며 실제 재고가 줄기 전에 보호 수량을 줄이지 않는다. native/effect_gate의 active 기장·예정 감축 보호 인수73215/54325e는 통과했다. 새 raw receipt ingress·executor·writer/loop는 없다. 시간별 inventory가 없으면 과거 보호/S3·기정산 funding의 추가 기장을 거부한다. package activation 경계의 기존 회귀1건이 이 거부에서 실패했다(56860/625927). 정상 연속 partial도 이 경계에서 막힐 수 있으며, 그 거부를 보호전용 takeover나 완전한 정합으로 세지 않는다. source가 남아 있는 active-order 범위이며 terminal archive/도착·orphan/closed 복원 및 전체 I43/I44는 후속이다. 증거=`pipeline/results/session_20261002_i43_native_booking.md`.

**I43 늦은 체결 reducer/정산 인수(2026-10-02 07:16 KST, v34).** native shadow producer는 주문당 한 봉 마감의 booked fill을 만든다. WorkingOrder는 원래 intent/filled_at 신원의 기존 fill을 먼저 비교하며 동일 경제 payload 재전달은 terminal 전후 모두 no-op이고 late annotation은 별도 경제 효과를 만들지 않는다. 같은 신원의 내용 변경은 명시 충돌이다. CampaignBudget은 기존 예약 신원당 승인 intent/target 수량·체결 누계·최초 Released를 보존한다. closed grant의 cumulative 정산은 새 risk만 반영하고 최초 해제 근거/닫힌 stage/미사용 budget은 다시 열지 않는다. native 생성 receipt와 budget/debt·CampaignLedger 항등식의 순수 인수이며 runtime의 post-terminal 원본 보존·전달·캠페인 기장/보호·원장/복구 인수는 후속이다. Bar.late의 소급 증가 체결 금지·공통 단일 executor·원래 pin·terminal 보존을 유지한다. 증거=`pipeline/results/session_20261002_i43_late_settlement.md`.

**I43 원장 실패 인수 이력(2026-10-02 06:28 KST, v33; v34에도 유지).** LedgerTask의 hard writer failure는 해당 instance에 bounded 원인 하나로 고정한다. 다음 step·submit·checkpoint는 기록/판단 전에 거부하며 sink 교체·thin restore로 해제하지 않는다. 실패 뒤 thin restore 입력은 반영하지 않아 state/chain/미commit queue를 덮어쓰지 않는다. partial commit과 미commit queue를 보존하고 실제 report를 갱신한다. 기존 verified recovery가 만드는 새 Kernel에서 재개해야 한다. 일시 Lagging은 기존 queue/flush 계약으로 유지한다. 실제 native ACCEPT/revision에 hard failure를 주입해 sink 교체 뒤8개 기록을 반환하던 v32 결함을 재현했고, v33에서 후속 barrier 거부·state/chain/원래 예약 보존을 인수했다. 빈 주문/캠페인·genesis chain·None 시각의 복원 입력도 같은 보존 경계를 인수했다. 실제 checkpoint 파일의 pointer write failure도 후속 거부, P2 지연은 보호/예약 유지 뒤 revision/취소 단일 flush로 인수했다. 신규 위험의 지연 중 적격·full-state/suffix/상주 보호전용 takeover·post-terminal 새 체결·정상 신규 거래/desk는 전체 후속 인수다. 실주문/서명 adapter는 없다. 증거=`pipeline/results/session_20261002_i43_ledger_failure.md`.

**I43 관리 revision 구현 이력(2026-10-02 04:47 KST, v32; v33에도 유지).** runtime common 관리 제안 뒤 bounded 요청 pass가 기존 campaign 요청 API와 scenario/book/change 단일 writer를 연결하고 새 위험 배분 전에 답변을 소비한다. 원래 entry pin과 별도 current_management_scenario_revision을 state/summary/payload에 두며 명시 revision으로 갱신한다. PROMOTE floor는 ACCEPT 시점의 확정 target view와 common epsilon/stop 계산을 사용해 writer와 일치시킨다. strict writer 검사와 common no-retreat는 유지한다. 성공은 기존 CancelIncreases 경로, 실패는 명시 사유/증가 차단과 보호·감축 유지다. 실제 native 사건/추세와 합성 이력·주입 지도/진입 정렬·승인 주문 복원 경계에서 PROMOTE+REPLAN 한 요청/한 revision, 현재 관리 revision, 원래 pin/기하/E/R0, P2 roundtrip 및 BLUE_SKY 결손 거부를 인수했다. 정상 신규 거래·목표의 ⑧/⑨ 전체 순서·취소 중 late fill·full-state/suffix 복구·실제 desk 인수는 남는다. 증거=`pipeline/results/session_20261002_i43_scenario_revision.md`.

### §2-1. 전체 전략패키지 계약 (D-39·D-40, I40 계약/IR·I41 핀 경계 구현, 조건/관리 소비 예정)

**현재와 목표를 구분한다.** I40은 BundleDeclaration → BundleIr 컴파일과 전체 봉인 본문 로더를 구현했고, I41은 명시 startup registry와 카드/intent/campaign/order full pin 전달을 연결 중이다. 기존 9 RecipePackage는 명시 하위 primitive로 재사용한다. REFERENCE_A/B 0.1.0은 v9 과거 자산으로 보존하고 0.2.0은 v10 기술 인수용 DRAFT·UNMEASURED 자산이다. 후속 I42는 v11/참조 A/B 0.3.0에서 실제 국면/create와 생성 room/TTL 소비를 격리 검증했다. 후속 수명 소비는 v12/참조 A/B 0.4.0으로 구분하고 pinned invalidate·재가격 floor·체결 카드 보존을 격리 검증했다. recipe/단계 진입(I42)과 관리/revision(I43)은 남아 있으며, 미연결 상태의 신규 위험 증가는 PACKAGE_PROGRAMS_UNBOUND로 거부한다. 이를 전체 패키지 실행 또는 경제성 승격으로 표시하지 않는다. full pin은 신규 runtime 증가의 필수 신원이며 과거/primitive 기록의 None 디코딩은 이 권한을 부여하지 않는다. 상세 실행 증거 = `pipeline/results/session_20261001_i41_card_order_pins.md`.

| 묶음 | 패키지 선언·산출 | 실행 소유자·불변 경계 |
|---|---|---|
| 식별·적격 | ID·version·내용 해시·schema/engine 호환·lifecycle·지원 심볼/TF·필수 capability·primitive 버전 | domain 계약, scenario 컴파일, runtime 레지스트리. 동일 ID/version 내용 변경 거부 |
| 국면·시나리오 | 공통 관측/지도 해석 규칙·카드 생성/순위/무효화·진입/관리용 시나리오 정책 | map은 사실 산출, scenario는 패키지별 평가. 사후 데이터 접근 금지 |
| 진입·구축 | 레시피 참조·조건식·구역·단계·취소/만료·재진입 정책 | scenario가 EntryIntent 생성, campaign의 단일 위험/자본 승인을 통과 |
| 진입 후 관리 | BUILD/PYRAMID·익절·러너·SL·PROMOTE/REPLAN·종료의 조건과 제안 | campaign에서 공통 결정적 clamp·닫힌 action enum 적용. ScenarioChangeRequest는 scenario reducer가 revision으로 확정 |
| 검증·계보 | 참조 fixture·실험 원장 ref·경제성 판정·입력 manifest·코드/정책 fingerprint | 기술 호환과 경제성 승격 상태 별도. 연구용/FAIL을 승격된 패키지로 표시 금지 |

선언은 기존 TOML → 정준 JSON 컴파일 경로를 확장해 **형식 있는 평가 IR**로 변환한다. 실행 중 임의 Python/JS·문자열 eval·외부 주문 플러그인은 없다. 기존 trigger recipe는 새 묶음에서 참조하는 하위 primitive로 유지하고, 이전 schema는 명시적 어댑터로만 읽는다. I40 schema는 `crypto.v3.strategy_bundle.v1`(TOML `bundle.toml`)와 `crypto.v3.strategy_bundle_ir.v1`(`bundle.spkir.json`)이다. manifest는 `bundle_manifest.json`이며 ID/version·lifecycle·content/IR/source hash를 고정하고, 전체 호환/범위/검증 계보는 해시가 고정된 IR의 declaration에 보존한다. 기존 공개 타입은 교체하지 않는다.

**I40 호환·검증 범위.** engine은 v9, MAP/LSM/TREND/SCENARIO/ENTRY/MANAGEMENT는 `<owner>:v3_initial:crypto-runtime.kernel.v9`, RECIPE_ADAPTER는 `crypto.v3.recipe_adapter.v1`과 정확히 일치해야 한다. 정준 declaration hash와 별도로 IR hash가 임베드된 레시피 본문·조건 인덱스·공통 scenario/campaign 정책 hash·engine을 묶는다. 숫자는 정수/DecimalText만 허용하며 공통 room/TTL 및 레시피 상한은 강화 방향만 허용한다. All/Any/Not·닫힌 Fact·레시피 조건 참조를 postfix IR로 컴파일한다. 카드 전 조건 참조와 다른 레시피 소유 조건, 미선언 capability는 거부한다. raw Evidence Fact는 I14의 기록 전용 경계 때문에 컴파일을 거부하고, 검증된 레시피 관리 축은 보존한다. 공통 승인/kill/보호/취소/재진입 소유자는 닫힌 enum으로 고정한다.

**I40 산출물과 로딩.** `crypto-runtime bundle compile/verify --root strategies`는 오프라인 파일 작업이다. 동일 ID/version의 다른 산출물은 덮어쓰지 않고 실패한다. `load_bundle_catalog`는 봉인 IR와 manifest를 읽어 임베드된 선언/레시피를 다시 컴파일한 바이트·해시까지 대조한다. 원본 TOML/레시피 파일이 없어도 봉인 본문을 읽지만 변조 IR를 원본으로 폴백하지 않는다. 경제성 PASS의 증거 ref는 선언 형태만 검사하므로 실제 승격 증거의 확인은 I41/R12에 남는다. 이 로더는 현재 커널 판단 경로에 연결하지 않았다. 근거 = `pipeline/results/session_20261001_i40_full_bundle_ir.md`.

**I41 구현 진행(2026-10-01).** `PackageRegistry`는 전체 `BundleCatalog`와 journal을 Arc로 공유하고, ID/version·content/IR hash·명시 priority·심볼/TF 범위가 있는 활성 집합을 세대별로 보존한다. typed `PackageActivation`은 R11 process 범위 Tape 이벤트이며, 기존 kill 명령과 별개다. 커널은 authority → capability 적용 뒤 step 경계에서 generation/kill epoch·genesis/PIT·중복 ID/nonce·scope/lifecycle/필수 입력·engine/primitive/common policy를 검사한다. 적용/거부 receipt는 P0 `PackageActivation` 원장 전이로 기록하며 journal에 등록된 동일 명령의 재전송은 같은 receipt로 무효과다. ID/nonce를 다른 내용으로 재사용하거나 집합 일부가 잘못되면 부분 적용하지 않는다. selector는 priority 내림차순·불변 key 순으로 후보 pin을 산출하며 디렉터리 순서를 읽지 않는다. `PackagePin`은 내용/IR·engine/primitive/common policy·policy/config·registry generation을 보존하고, 비활성화 뒤에도 원래 세대에 속한 본문을 조회한다. activation 적격과 경제성 승격은 구분하며 Research/FrameworkQualification admission은 승격을 주장하지 않는다. PromotedPaper의 실제 증거 admission은 R12까지 거부한다.

**I41 초기 경계 세션의 확인 범위.** 아래는 startup/full pin 연결 이전의 역사적 상태다. 후속 상태는 I41 card_order_pins 및 I42 card_programs 세션과 §2-1을 따른다. 당시 격리 실제 커널의 command→ledger→checkpoint→Tape 복구를 검증했다. 당시 표준 `replay::kernel_run::build_kernel_config`는 빈 registry를 만들고, 기존 카드·entry·campaign·주문은 새 pin/selector를 아직 읽지 않는다. 새 typed 명령 경계를 기존 operator inbox/Desk writer에 연결한 상태도 아니다. startup 명시 활성 파일/RunKey identity, 카드→intent→campaign/order pin 소비·충돌 arbitration, 비활성화 대기 증가 주문 정합·부분체결·config/engine 호환 복구는 I41/I42~I44의 열린 인수다. pin 조회 오류가 실제 PROTECT_ONLY management로 소비된다고 주장하지 않는다. catalog 버전 수·frozen 바이트·활성 수·receipt 수·request 바이트 상한은 assembly의 `RegistryLimits`에 필수 선언하고, 소진 시 신규 변경을 거부하며 nonce 이력을 자동 삭제하지 않는다. 값은 아직 상주 측정으로 확정하지 않았다. 상한 소진 뒤 새 거부 요청은 journal에 추가하지 않으므로 무기한 거부 응답 보관/조회는 I34-b 저장 인덱스 계약에 남는다. 근거 = `pipeline/results/session_20261001_i41_registry_boundary.md`.

**I42 단계 계획 소비(v14/참조 A·B 0.6.0, 카드/primitive 격리 검증).** scenario의 `bundle/stages`는 exact pinned recipe version의 feeds/skipped·사전 등록 build_zones를 common 구조적 적격과 합쳐 card.stages 및 book.stage_plan을 산출한다. runtime registry는 생성/재가격에 동일 봉인 본문을 공급한다. CONVICTION의 실제 후보는 자기 recipe 폭과 common 폭의 min을 qualification/intent cap에 공통으로 전달한다. BUILD 예산과 campaign.planned는 해당 카드 계획을 읽으며 stage_share·R0_plan은 바꾸거나 재배분하지 않는다. 적격 단계가 없는 미체결 카드는 명시 거부/무효화하고 과거 pin 본문을 다른 활성 버전으로 대신하지 않는다. 같은 use의 중복 band는 컴파일 거부다. 첫 구조적 적격 후보 뒤의 모든 trigger/조건 후보 중재·관리 소비·전체 신규 거래 인수는 남으며 PACKAGE_PROGRAMS_UNBOUND를 유지한다. 실행 증거는 `pipeline/results/session_20261001_i42_stage_plan.md`에 기록한다.

**I42 recipe 후보 소비(v15/참조 A·B 0.7.0).** `bundle/candidates`는 카드의 exact recipe versions와 entry 선언 순서에서 자기 구역·common qualification·setup/조건/when를 평가한다. False/Unknown·미발화 뒤 다음 후보를 평가하고 첫 적격에서 멈춘다. runtime은 카드당 실제 feed/ATR·이벤트/사실을 공유하며 후보의 recipe/policy/hit를 기존 intent 경로에 전달한다. qualified 평가는 기존 entry receipt, 미발화/소비/구역 거부는 `crypto.v3.package_candidate_rejection.v1`의 full pin/card/revision/recipe/stage/원인으로 P2에 남긴다. 기존 recipe-independent consume key/intent Post·Skipped 소비를 재사용하며 별도 소비 저장을 만들지 않는다. 새 순수 후보/intent 4건·작은 qualified/거부 원장 roundtrip·선택 회귀는 부분 증거다. 정상 warm-history 신규 진입→체결/관리·여러 패키지 중재·큰 trace/CAS·full-state 복구·상주/desk 인수와 PACKAGE_PROGRAMS_UNBOUND는 남는다. 증거 = `pipeline/results/session_20261001_i42_candidates.md`.

**활성화와 핀.** runtime은 명시적 활성 집합을 immutable registry generation으로 검증·기록한 뒤 step 경계에서 적용한다. 필수 입력/호환성/심볼 실패 시 원인과 함께 거부한다. 여러 적격 후보는 선언된 우선순위·기존 arbitration으로 결정하며 디렉터리 순서나 `first()`를 전략 선택 정책으로 쓰지 않는다. 충돌·중복·공유 자본 승인은 campaign에서 한 번만 한다.

**I43 관리 소유 신원(v16/참조 A·B 0.8.0).** 허용 recipe_versions와 실제 선택을 구분한다. runtime은 candidate의 선택 recipe를 정확한 허용 버전/봉인 본문에 bind한 뒤 PostedStage→EntryCandidate→OrderIntentBody.recipe로 전달한다. CampaignPin.entry_recipe는 첫 승인 진입에서 고정하며 후속 BUILD의 다른 허용 recipe가 이를 덮어쓰지 않는다. PYRAMID는 원래 entry owner를 사용한다. 기존 캠페인의 owner/허용 집합·단계/버전 정합은 예약 전에 검사하고 effect 경계에서 반복한다. 선택은 최종 order hash·OrderIntent/ShadowOrderCreated 및 CampaignOpened/Closed payload에 남는다. 과거 optional None은 읽되 관리 owner를 추측하거나 신규 증가 권한을 부여하지 않는다. 이는 실제 management axes/program·revision 소비와 전체 신규 거래/복구 인수의 선행 연결이며 PACKAGE_PROGRAMS_UNBOUND는 유지한다. 구현/시험 범위 = `pipeline/results/session_20261001_i43_recipe_owner.md`.

**I43 선택 관리 프로그램 소비(v17/참조 A·B 0.9.0).** 원래 entry_recipe의 build/pyramid/promote/replan 프로그램을 실제 확정 cache/관측 frame으로 평가하고 True만 공통 ManageInput의 선택 행동을 허용한다. recipe의 declared PYRAMID event도 함께 제한한다. R11 ACCEPT와 R14~R17에 같은 필터를 적용하며 선택 행동 거부는 의무 보호선 조정·취소·감축·재무장·비상 종료를 억제하지 않는다. 본문/owner 오류는 DENIED 및 기존 R10 UNKNOWN_UNSUPPORTED이고 실제 fingerprint 불일치로 가장하지 않는다. STF/BAR ENTRY_ZONE의 pullback resume/선행 swing은 공통 확인봉 참조로 소비하며 다른 관리 조건은 아직 Unsupported다. 최초/허용·거부 변화/sTF close의 P2 기록과 마지막 허용·거부의 campaign memory를 사용해 동일 분 trace 누적을 피한다. 나머지 관리 axes/구역/익절/러너·revision·전체 신규 거래/복구는 열린 인수이며 PACKAGE_PROGRAMS_UNBOUND는 유지한다. 근거 = `pipeline/results/session_20261001_i43_management_programs.md`.

**I43 관리 축의 실제 근거 연결(v18/참조 A·B 0.10.0).** 원래 owner의 hard/emergency/soft/add/continuation 축을 3값으로 평가한다. pinned thesis의 실제 CloseBreak 선행 사건·PairFired/death, 확정 sTF BarRef/track/기하, 공통 보호 selector의 실제 source/역사적 E_rt/breach와 기존 book-step RF 결과를 전달한다. CloseBreak/death는 각각 한 건을 보존해 청산 체결 대기 중 무효화 근거를 잊지 않는다. RF는 구성된 sTF별 최대 6건 cache이며 H1이 H4의 확정 근거를 덮어쓰지 않는다. 선택 evidence 결손과 필수 Unknown을 구분하고 명시 soft/add RF conflict는 증가 제한으로만 소비한다. 축은 새 주문을 승인하지 않으며 공통 보호·취소·감축·SL ratchet을 막지 않는다. 이미 발화한 stop의 package emergency는 진단이며 owner 오류로 공통 효과를 거부하지 않는다. P2 management.v2는 프로그램 허용/축/최종 허용/ref를 구분하고 emergency.v1은 기존 fill ref를 연결한다. LAST_1M/PROT_UNION 재구성을 실제 raw mark로 표시하지 않는다. 관리 when의 일반 condition adapter, B BreakVoid/reset·target ACCEPT/RETEST/카드별 hard union, 구역/익절/러너·revision·첫 정상 신규 거래 및 복구는 별도 잔여다. Unsupported를 False로 바꾸거나 PACKAGE_PROGRAMS_UNBOUND를 해제하지 않는다. 실제 시험/검증 범위 = `pipeline/results/session_20261001_i43_management_axes.md`.

**I43 실제 사건 조건 후속(v19/참조 A·B 0.11.0).** 일반 when과 축은 같은 typed pinned/target source를 읽는다. hard union은 실제 카드 kind에 적용되는 predicate와 비적용/Unsupported를 구분하고 L14의 바로 전 episode·동일 Touch lineage를 보존한다. 실제 확정 hard는 CampaignClose, 실제 L13 BreakVoid+CloseBreak는 NewEpisode까지 유지하며 새 봉/GAP만으로 잊지 않는다. target은 exact view/zone/track의 실제 LSM 사건과 common orientation을 재사용한다. 관측 결손은 observed_at=None으로 표시하고 같은 target의 선행 근거는 보존한다. target/track 교체에는 근거를 이식하지 않는다. 확정 사건의 predecessor 한 건과 live chain을 구분하여 분봉 Touch가 NextStfClose까지 유효한 Accept를 덮어쓰지 않으며 과거 Accept가 새 close의 참으로 남지 않는다. STF swing과 M15 runner swing의 producer를 구분하고 raw RF RecordOnly 권한을 유지한다. 실제 BreakVoid/Accept/Touch/GAP·reset 및 공통 checkpoint/runner 종료를 격리 검증했다. 정상 신규 거래·전체 허용 조건/분 사이 STF 근거·구역/익절/러너·revision·복구는 남고 PACKAGE_PROGRAMS_UNBOUND는 유지한다. 증거 = `pipeline/results/session_20261001_i43_management_conditions.md`.

카드·캠페인·대기 intent·주문은 생성 시 **전체 패키지 ID/version/content hash·IR/primitive 버전·policy/config·registry generation·engine/schema**를 핀한다. 새 활성 집합은 새 판단에만 적용한다. 비활성화 패키지는 신규 진입을 차단하고, 대기 위험 증가 intent는 핀 상태와 공통 승인으로 정합시킨다. 기존 캠페인에 필요한 불변 패키지와 평가기는 종료까지 보존한다. 복구할 수 없거나 엔진 호환이 깨진 경우 새 정책을 몰래 적용하지 않고 PROTECT_ONLY 및 원인 기록으로 닫는다. 기존 캠페인 정책 migration은 이 계획의 자동 교체 범위 밖이다.

**관측과 명령.** store projection은 패키지 핀·기술 적격/경제성 상태·국면/시나리오/진입/관리 사유·capability·authority epoch·증거 ref를 제공한다. surface/desk는 이를 읽고 재계산하지 않는다. 패키지 활성 명령은 authority·멱등·감사 경계를 통해 runtime에 전달한다. kill-clear·full-exit·프로세스 기동의 기존 권한을 패키지 명령으로 대체하지 않는다.

현행 Python 계약 객체(`SymbolSnapshot`·`LevelBook`·`StrategyOpinion`·`ScenarioCandidate`·`EntryIntent`·`RiskDecision`·`ExecutionEvent`·`TradeCampaignParent`·`PositionAttribution`)는 §8 표에 대응시킨다. 이름이 같은 `EntryIntent`는 다른 타입이며 golden 어댑터에서만 만난다.

**Level 역할 불변식**: `relative_position`(ZoneView)은 가격이 구역 위/안/아래로 움직일 때 바뀔 수 있다. `structural_role`(LevelZone)은 그 자체로 바뀌지 않는다. BROKEN_PROV 동안에는 역할을 유지하고, **ACCEPT → ROLE_FLIP**(LSM L10·L11)이 확정된 뒤에만 revision한다. 결손 경로로 가격이 기록된 a의 반대편에서 발견되면(L21) `role_uncertain=true`만 세우고 역할을 뒤집지 않는다. 현재가 위치로 structural role을 재라벨링하지 않는다.

---

**I43 STF 근거 수명 후속(v20/참조 A·B 0.12.0).** 캠페인별 PackageStfProof 한 건은 실제 STF 마감 봉·new STF swing·기존 pullback producer 결과를 담는다. 일반 when과 continuation 축은 마감 이후 분에서 이를 재사용하며 다음 STF 마감에 만료/교체한다. missing/gapped close로 이전 근거를 연장하지 않는다. STF swing 부재가 관측된 false와 STF 관측 자체의 결손을 구분하며, pullback 선행 근거 부재는 Unknown이다. 공통 continuation과 패키지 proof는 EvalMemo에 전달한 한 producer 결과를 재사용한다. M15 runner 결과는 package의 STF swing으로 이식하지 않는다. 공통 fresh trigger/보호/감축·단일 증가 승인·immutable pin을 유지한다. 최종 actual/pure를 포함한 관련 10 target 회귀·clippy/safety·fresh CLI 자산 검증과 과거 불변 대사 통과. 확인 창 연속성/source 지원 범위·신규 거래·전체 조건·full-state 복구 인수는 남는다. 증거 = `pipeline/results/session_20261001_i43_stf_proof_lifetime.md`.

**I43 STF 확인 창 후속(v21/참조 A·B 0.13.0).** public compute_confirmed_pivots는 동일 series/TF의 finalized 봉이 시간상 인접한 구간 안에서만 2k+1 확인 창을 만든다. compacted FINALIZED 목록의 hole을 이웃 봉으로 대체하지 않으며 원래 인덱스/확정 시각을 보존한다. PackageStfProof.swing_observed는 EvalMemo→ManagementAxisFrame로 전달돼 창 결손 Unknown·관측된 비발화 False·actual swing True를 구분한다. pullback 첫 beyond close도 실제 직전 STF 봉과 인접해야 한다. bounded cache 수명·M15 분리·원래 owner/공통 보호/감축·증가 guard는 유지한다. actual GAP 창/연속 봉 회복 및 관련 11 target 실행·clippy/safety·26 bundle 검증은 선택 범위의 증거다. swing 직후 missing next close의 공통 continuation clock 갱신 여부는 추가 11H 입력으로 확인 중이며 전체 조건·신규 거래·복구 인수는 남는다. 증거 = `pipeline/results/session_20261001_i43_stf_confirmation_windows.md`.

**I43 공통 fresh swing 시점 후속(v22/참조 A·B 0.14.0).** missing STF 마감은 closed_stfs에 포함되므로, compacted 목록의 마지막 pivot index만으로 새 swing을 판정하면 이전 실제 확인 근거를 재발화할 수 있다. actual 11H 입력에서 이 문제가 common continuation의 last_proof_at을 갱신하는 실패로 확인됐다. new STF swing은 stf_swing_observed(실제 현재 close와 연속 finalized 확인 창)일 때만 공급한다. 이전에 확정된 latest swing 보존·M15 실제 확인·공통 보호/감축·패키지 수명은 유지한다. 수정 후 actual 11H/관련 7 target 동작·clippy/safety·28 bundle 검증 및 과거 78파일 불변을 인수했다. 전체 조건/정상 신규 거래·I43 완료 증거는 아니다. 증거 = 같은 확인 창 세션 결과.

**I43 owner PYRAMID 제한 후속(v23/참조 A·B 0.15.0).** 실제 후보는 exact entry owner의 declared event/disable/max_pyramid_adds와 해당 event의 유일한 build zone을 읽는다. retest offset과 pullback cap/offset은 owner 폭과 common 정책의 min이며 시간 상자·공통 pricing/room/size/R0/예약·risk approval·shadow 경로를 유지한다. 체결 횟수는 CampaignBudget의 durable adds_filled로 읽고 미체결 요청을 세지 않는다. package 거부는 기존 drop 사유로 기록하며 전역 신규 증가 guard·보호/감축을 유지한다. 초기 fixture의 RETEST 지속 근거 누락은 실제 B 근거를 재사용해 보완했다. common/package pyramid 10건 동작·관련11target clippy/safety와 새 CLI 30 bundle/과거84파일 불변은 통과했다. 실제7target 통과와 이전 engine fixture 네 곳의 수정 후 기존 회귀 통과를 확인했다. 추가 actual RETEST 시험에서 package FALSE 결함을 재현하여 별도 후속으로 보완한다. 직접 adapter와 공통 가격/예약 시험의 범위이며 정상 신규 거래·실제 RETEST producer·전체 I43 인수가 아니다. 증거 = `pipeline/results/session_20261001_i43_pyramid_owner_limits.md`.

**I43 실제 목표 RETEST 후속(v24/참조 A·B 0.16.0).** actual ACCEPT 후 L06 LEVEL_HELD를 package RETEST close 해석으로 소비한다. actual ACCEPT predecessor는 required_sequence 생략 때도 필요하며 기존 시각/track/view/episode/side/관측 검사를 유지한다. common 목표 REJECT/runner/protection 경로는 변경하지 않는다. 실제 H4 producer 시험의 기존 FALSE 실패를 확인하고 관련10target clippy/manual safety 및 최종 package_binding27건62665 exit0·다른9target/32자산/과거90파일 불변을 통과했다. actual RETEST TRUE/ACCEPT 선행·H4 pending exit→다음 분 T1RejectRunner 종료/재고0/신규 주문0을 확인했다. 복원 campaign/주입 target의 조건 소비 시험이며 정상 신규 거래·전체 readiness 인수가 아니다. 근거 = `pipeline/results/session_20261001_i43_target_retest.md`.

**I43 첫 체결 선행 근거 후속(v25/참조 A·B0.17.0).** 원래 승인 card/package/recipe pin·geometry와 첫 체결 live LSM 상태를 구분한다. 관리 논지는 첫 체결 live track을 복사하므로 HELD 뒤 새 TOUCH의 episode가 원래 카드와 다를 수 있다. 실제 주문 복원→체결 시험에서 논지는 새 episode2, seed TOUCH는 원래 card episode1인 불일치를 재현했다. seed는 retained actual 사건 중 pinned first-fill track의 episode/touch를 사용하며 future·gap·STF/view 검사와 missing을 유지한다. 별도 사건/체결 경로나 핀 덮어쓰기는 없다. 최종 실제10target72519 exit0(package_binding28건/동작20.37s)·clippy/manual safety·fresh CLI34자산/과거96파일 불변 통과. 마감 직전/경계의 actual first-fill TOUCH/pinned episode 일치·원래 pin/geometry·초기 보호·fill queue 및 FillObserved/Opened 중복0을 확인했다. CLOSE_BREAK 초기 위험·L14/보존 결손의 first-fill·정상 신규 승인·전체 readiness는 남는다. PACKAGE_PROGRAMS_UNBOUND 유지. 근거 = `pipeline/results/session_20261001_i43_first_fill.md`.

**I43 첫 체결 초기 위험 후속(v26/참조 A·B0.18.0).** actual first-fill live BROKEN_PROV/CloseBreak는 상태에 복사되지만 일반 close_time>opened_at 검사가 같은 마감의 초기 risk를 UNKNOWN으로 만들었다. 실제 retained CloseBreak의 track/view/episode/symbol/STF/gap·bar/available_at과 pinned observation을 검증한 초기 위험에 한해 같은 마감을 허용한다. 일반 swing/pullback/hard의 post-fill 제한과 Hard UNKNOWN은 보존한다. 실제 초기 위험 Add TRUE·증가 거부·보호/보유 및 기존 회귀를 관련10target 동작/clippy/safety로 확인했고36자산/과거102파일 불변도 통과했다. 첫 체결과 L14가 겹치는 경우·보존 구간 결손, 정상 신규 승인·TP/runner·revision·전체 readiness는 남는다. PACKAGE_PROGRAMS_UNBOUND 유지. 근거=`pipeline/results/session_20261001_i43_first_fill_risk.md`.

**I43 첫 체결 L14 후속(v27/참조 A·B0.19.0).** 실제 first-fill live TESTING 상태만 복사하면 같은 마감의 L14 PairFired를 놓친다. retained actual CLOSE_BREAK와 현재 L14의 동일 track/view/STF/Touch·인접 episode, 두 확정봉·핀 밴드/종가·available_at을 검증해 기존 SC-CORE reader에 전달한다. 이미 적용한 LSM/봉을 재실행하거나 사건을 만들지 않는다. 확정봉의 late는 historical materialization 표시이며 future 여부는 실제 사건/봉 시각으로 판단한다. 검증된 death 한 건은 기존 campaign bounded memory에서 종료까지 보존하고 공통 R4 재무장 뒤 R5에도 전달한다. 이미 pending exit가 있으면 재전달하지 않는다. 실제 same-close Hard TRUE·재무장→전량 요청→두 빈 barrier의 동일 pending 유지→입력 복귀 단일 THESIS{BREAK_FAIL} 종료, 기존 회귀/관련11target·clippy/safety·38자산/과거108파일 불변을 확인했다. synthetic history·주입 지도/국면·승인 주문 복원 범위이며 정상 신규 승인·HELD/보존 결손·TP/runner·revision·전체 readiness는 남는다. PACKAGE_PROGRAMS_UNBOUND 유지. 근거=`pipeline/results/session_20261001_i43_first_fill_l14.md`.

**I43 첫 체결 HELD 후속(v28/참조 A·B0.20.0).** 실제 first-fill live HELD 상태를 복사할 때 같은 마감의 L06 pair fire를 놓치는 결함을 확인했다. actual same-close L06·정확한 pin/track/view/STF/episode/Touch와 확정봉/available_at·native band를 검증하고 정본 evaluate_held_shape를 pinned 기하/LSM 정책으로 재검사해 기존 SC-CORE reader에 전달한다. LSM/봉 재적용이나 사건 생성 없이 기존 death memory·R4 재무장→R5 전량 청산·pending exit 중복 guard를 쓴다. package의 required TOUCH가 보존되지 않았다면 Hard는 Missing/Unknown이며, 이 조건 결손이 실제 current HELD로 검증된 공통 의무 청산을 veto하지 않는다. actual Hard TRUE·원래 pin/Touch/보호·단일 THESIS{PAIR_HELD} 종료 및 관련11target/clippy/safety·40자산/과거114파일 불변을 인수했다. A/B26조건의 정적 경로 대응표는 전체 readiness 판정이 아니다. 실제 보존 결손·TP/runner·revision/late fill·정상 신규 승인·full-state/상주/desk는 남고 PACKAGE_PROGRAMS_UNBOUND 유지. 근거=`pipeline/results/session_20261002_i43_first_fill_held.md`.

**I43 native 사건 보존 후속(v29/참조 A·B0.21.0).** native driver→SymbolLane recent_events→reader의6일 논리 만료가 물리 prefix 정리에 의존하는 결함을 actual LSM 입력으로 재현했다. private logical start로 read_track_events/find_event의 가시 범위를 제한하고 기존 amortized drain을 유지한다. 사건 없는 barrier도 만료 경계를 갱신하며 물리 drain 뒤 시작 index를 재설정한다. actual 직전/정각 유지·직후 제외·다른 track 새 사건 보존·공백 만료·동일 track의 아직 유효한 사건/회복 사건 조회·old 사건 부활0을 확인했다. 기존 pinned TOUCH/CloseBreak/death 메모리와 공통 의무 보호/감축은 변경하지 않았다. 선택 회귀/관련clippy/safety·42bundle verify/과거120자산 불변을 확인했다. synthetic 지도/국면의 실제 producer/reader 범위이며 필수 선언 적격·TP/runner·revision/정상 신규 거래/readiness·full-state/상주/desk는 남는다. 근거=`pipeline/results/session_20261002_i43_event_retention.md`.

**I43 TP 선언 소비 후속(v30/참조 A·B0.22.0).** `bundle/take_profit.rs::bind_take_profit_contract`가 원래 entry recipe의 exact body에서 공통 의무 TP 사건을 검증하고 `ManagementProgramEvaluation.take_profit`으로 전달한다. 사건 누락/ACCEPT 추가는 명시 비호환→선택 행동 DENIED이며 기존 common matrix의 의무 감축/보호를 veto하지 않는다. runner 비율·가격·수량은 기존 common policy 소유다. receipt `crypto.v3.package_management.v3`에 exact owner/사건을 기록한다. 실제 A/B의 세 정렬 TACTICAL 체결·잔량·손익/비용·P2 저장, 비호환 선언의 의무 감축과 잔여 runner 보호 체결을 격리 검증했다. engine bump·44 bundle verify·과거126자산 불변을 확인했다. 복원 inventory 범위이며 필수 선언 전체 적격·정상 신규 거래/readiness·durable revision/복구·상주/desk는 남고 PACKAGE_PROGRAMS_UNBOUND 유지. 근거=`pipeline/results/session_20261002_i43_take_profit_contract.md`.

## §3. 데이터 플레인과 저장 계층

### §3-0. 원칙

| # | 원칙 | 강제 |
|---|---|---|
| DP-1 | **writer 1개**. 레이크·보관 계층 Parquet = crypto-store, 원장 = runtime 원장 태스크, Tape(활성) = 커널 스레드, inbox = `operator_command()`. Python·DuckDB는 레이크·보관 계층에 쓰지 않는다(Python은 staging까지) | 경로별 lockfile · §1-4 |
| DP-2 | **선언 먼저**. 첫 바이트 전에 `RetentionPolicy{class, active_ttl, cap, consumers}`를 레지스트리에 둔다. 소비자 0이면 저장 0 | 핸들 생성 불가(T111) |
| DP-3 | **SQLite에는 결정 전이만**. per-tick 쓰기 0, update-in-place 테이블 0, 전체 상태 스냅샷을 틱·스캔마다 쓰지 않는다 | 원장 행 ≤ 16KB(T116) |
| DP-4 | **시계열 대량 자료 = Parquet 파티션**. 불변 파일, 파티션 파일 단위로만 지운다(행 DELETE·전체 스캔 정리 0) | crypto-store |
| DP-5 | **보존 기간과 GB 상한을 둘 다 둔다**. 먼저 닿는 쪽이 발동한다 | StorageBudget preflight(C20-12) |
| DP-6 | **기간 경과 = 자동 압축 보관**. 사람이 치우지 않는다. 정비 태스크가 실행하고 `RetentionApplied`를 원장에 남긴다. 거래 증거는 삭제 없이 압축 보관한다 | §3-6 |
| DP-7 | **해시는 논리 해시**. 파일 바이트(무결성)와 정준 행 인코딩(identity)을 분리한다. 재압축·병합해도 논리 해시는 불변 | T114 |
| DP-8 | **정리는 결정 루프와 독립**. 정비는 별도 스케줄·P3 레인이며 결정 루프가 멈춰도 돌고, 정비가 P0 쓰기를 막지 않는다 | §4-2 · T117 |
| DP-9 | **재취득 가능 원천은 로컬 원본을 두지 않는다**. 받아서 적재·롤업하고 원본은 매니페스트(URL·sha256·크기·source_revision) + 보관/COLD로 보낸다 | §3-9 LG4 |

### §3-1. 저장 계층

| 계층 | 도구 | 위치 | 내용 |
|---|---|---|---|
| HOT | Rust SoA 링(`crypto-data::bars::BarRing`, 인스턴스 = runtime kernel) | 프로세스 메모리 | 심볼·TF별 봉·호가·파생 상태. 용량 상한 있음, 5심볼 합 ≤ 256MB RSS(`# unverified initial`), 초과 = `RESOURCE_DEGRADED`. 체크포인트에 넣지 않고 cold boot 때 레이크 + Tape 꼬리로 재구성 |
| 레이크 | Parquet + ZSTD | `data/lake/` | 봉·롤업·mark·funding·OI·premiumIndex·거시·봉인 Tape·사건 슬라이스·trace. 매니페스트·논리 해시 |
| Tape(활성) | Arrow IPC stream | `data/runtime_v3/tape/` | 커널이 소비한 전순서 입력(write-ahead). 시간 마감 뒤 봉인 |
| 원장 | SQLite WAL | `data/runtime_v3/ledger.sqlite3` | §6-1 durable 전이만(순수 append) |
| 체크포인트 | Arrow IPC + zstd | `data/runtime_v3/checkpoints/` | 도메인 상태만. 원장에는 포인터 1행 |
| readmodel | Arrow IPC 세대 파일 | `data/runtime_v3/readmodel/` | 화면 투영(캐시) |
| 보관(로컬) | Parquet + ZSTD 고압축 | `data/archive/` | 기간 경과 SOR·체결 슬라이스·outbox·trace 롤업 |
| COLD | 봉인 파일 복제 | 외장/NAS — **매체 지정 = 대표님 결정 대기(B7, OWN-G)** | 런타임 의존 없음 |
| 카탈로그 | DuckDB VIEW | `data/lake/_catalog/gen-<n>.duckdb` + `CURRENT` | 연구 조회 전용 |
| 선언 | TOML → 정준 JSON | `strategies/packages/<ID>/<VER>/`, `config/v3/*.toml` | 레시피 패키지·정책 값(`config_hash`) |

### §3-2. 저장 계약표 (유일 정본, 부록 S-04 확장)

"구역"은 §3-7 예산표의 Z번호다. 보관 계층분은 원 구역 상한에 합산한다. 수치는 모두 `# unverified initial`이며 I34 실측으로 잠근다.

| # | 저장소 | 위치 · 형식 | writer(1) | reader | 클래스 | 활성 보존 | GB 상한(구역) | 기간 경과 처리(§3-6) | 상한 도달 시 | 시험 |
|---|---|---|---|---|---|---|---|---|---|---|
| a | 원장 | `data/runtime_v3/ledger.sqlite3` **단일 파일**, 순수 append, 행 ≤ 16KB(초과 = content-addressed 파일 + digest 행) | runtime 원장 태스크(`crypto-store::ledger::writer`, lockfile(pid·boot_id) + `BEGIN EXCLUSIVE`) | runtime · 감사 도구(RO) | SOR_PERMANENT | 영구 | 1GB 경보(Z5) | **회전 조건**: I34-a 뒤 30일 실측 성장 × 365 ≥ 1GB이면 I34-b에서 UTC 월 세그먼트 회전 구현 의무, 미만이면 회전 구현 0. 회전 시 봉인 세그먼트 → Parquet+ZSTD 사본 → 보관 → 체인 재계산 일치 → SQLite 원본은 COLD 해시 일치 뒤에만 로컬 제거 | 경보·워터마크만. 삭제 0 | T116·T117·T121 |
| b | 체크포인트 | `data/runtime_v3/checkpoints/<sha256>.arrow.zst`(원장 밖) + 원장 포인터 1행 | runtime | runtime | DERIVED(월 1개 = SOR) | 최신 2개 + 그 basis(대표님 2026-10-11: 복구는 최신 1개만 읽고 증거는 원장·Tape) | ≤ 8MB/개(초과 경보), Z5 | 상주가 새 체크포인트 저장 직후 나머지를 `retired.jsonl`에 기록하고 삭제(`original/` 입력·basis 제외). 월 보관 없음 | 경보 | T122 |
| c | readmodel | `data/runtime_v3/readmodel/<axis>/gen-<n>.arrow`(새 이름으로만 생성, 덮어쓰기 0) | runtime::projection | surface | EPHEMERAL | 최근 2세대 | 합 ≤ 50MB(Z6) | 새 세대 생성 뒤 3번째 세대 삭제 | 투영 중지 + 경보(매매 영향 0) | — |
| d | holdout 원장 | `config/v3/holdout_ledger.jsonl`(git 추적, 행마다 `prev_sha256`). config_hash 입력 아님 | 시드 = `crypto_etl holdout seed` 1회(I21-a) → 이후 `crypto-runtime holdout {open,freeze,declare-forward}` 단일 writer(lockfile) | crypto-store::holdout(로더 거부) · Python RO | SOR_PERMANENT | 영구(git) | ≤ 1MB(`# unverified initial`) | 없음(git 이력이 보관) | — | T123 |
| e | 운영자 inbox | `data/runtime_v3/control_inbox.sqlite3` + WAL/SHM/rollback journal/소유 lock | `crypto_contracts.operator_inbox` 공유 단일 local writer(§4-3) | runtime RO | SOR_PERMANENT | 영구 | DB·WAL·SHM·rollback journal·lock 및 쓰기 peak 합 ≤ 50MB(native reader 기존 상한), 64KB 경보(Z5) | 없음 | 기존 Z5·preflight·총 물리 상한으로 쓰기 전 거부. 기존 행 삭제·한도 완화 0 | T127·T128 |
| f | 레이크 H1·롤업 | `data/lake/<venue>/<symbol>/<stream>/year=/month=/part-<gen>-<seq>.parquet` + `data/lake/_manifests/<venue>.json`(계약 `rust/crypto-domain/schemas/lake/*.v1.json`) | crypto-store(`crypto-runtime lake {ingest,seal,compact}`, `data/lake/.writer.lock`) | store · DuckDB VIEW · Python RO | ROLLUP_PERMANENT | 영구 | Z1 10GB | UTC 월 파티션(`year=/month=`) 안의 파일을 1개로 compaction(ZSTD 3 → 9). **병합 대상 = 닫힌 파티션 안 파일 2개 이상**(Iceberg rewrite의 '최소 입력 파일' 원리 — 8MB 미만 비율은 건강 지표로만 본다, 저빈도 스트림 월 파일이 영구 병합 후보가 되는 것을 막음). 병합으로 대체된 구 파일은 새 파일 논리 해시 일치 + 24h 유예 뒤 삭제(같은 계층 안 대체라 COLD 규칙 비적용) | 신규 ingest 거부 + 경보 | T114·T115·T125 |
| g | 레이크 staging | `data/lake/_staging/<job_id>/*.arrows` · `data/archive/_staging/<job_id>/` | ingest/보관 job(Python은 다운로드·CHECKSUM 뒤 여기까지만 씀) | crypto-store | EPHEMERAL | job 수명 | Z7 5GB | job 완료 즉시 삭제(job 소유), 고아 GC = 마커 있는 staging(crypto-store job) 24h · 마커 없는 staging(Python export 등, Rust 잠금 밖) 3일 | 새 job 거부 | T113 |
| h | Tape(활성) | `data/runtime_v3/tape/<yyyymmdd>/<HH>-<seg>.arrows`(**단일 전순서 스트림**, 전 심볼·전 stream) | 커널 스레드(write-ahead) | replay · 봉인 job | RAW_ROLLING | 해당 시간 | Z2 | 시간 마감 +2분 원본 segment 범위별 봉인 → `data/lake/tape/date=/hour=HH-part=seg.parquet`(ZSTD) → 원본 seq/prefix·논리 해시 대조. 원본 제거는 보호 구간·유예·승인 조건을 갖춘 retirement에 위임 | 쓰기 실패 = `CapabilityDegraded(TAPE)` → 신규 위험 0, 보호 유지 | T114 |
| i | 봉인 Tape | `data/lake/tape/date=/hour=HH.parquet`(기존 단일 시간) · `data/lake/tape/date=/hour=HH-part=seg.parquet`(원본 segment 범위) | crypto-store | replay | RAW_ROLLING(30일) | 30일 | Z2 9GB(두 형식·활성 원본 합산) | 30일 경과: 사건 슬라이스·soak 보류·열린 캠페인 구간을 먼저 추출 → 나머지는 COLD 지정 전 = 정책 삭제, 지정 뒤 = COLD 복제·해시 일치 뒤 로컬 제거 | 가장 오래된 시간 파일부터 같은 처리(기간·GB 중 먼저) | T110 |
| j | soak Tape 보류 | 봉인 Tape 중 soak 5일분(EVALUATION_WINDOW 표시) | crypto-store | I36 · T38 | EVALUATION_WINDOW | M 판정 + 90일 | Z3 1.5GB | 기한 뒤 RAW_ROLLING으로 강등(`RetentionApplied`) | 새 평가 창 선언 거부 | — |
| k | 사건 슬라이스 | `data/lake/slices/<event_id>/`(진입·청산·급변·레벨 사건 주변 원천 부분집합) | crypto-store(runtime 요청) | 복기·검수·재생 | EVENT_SLICE | 체결 = 영구 · 비체결 = 1년 | Z4 3GB/년 | 1년 경과: 체결분 → 보관 계층(영구), 비체결분 → COLD(지정 전에는 보관 계층 유지) | W2 비체결 신규 중지 · W3 전부 중지 | — |
| l | trace(퍼널·why-not) | `data/lake/trace/date=/` 일 1파일(run-length) | crypto-store(runtime::funnel 산출) | surface · research | EPHEMERAL → 롤업 = ROLLUP | 90일 | Z6 | 90일 경과: 일·월 롤업 생성·해시 확인 → 원본 일 파일 삭제 | W2 상세 중지 | — |
| m | 로그 | `data/runtime_v3/logs/<process>.log` | 각 프로세스(자체 크기 회전 writer — tracing-appender 0.2는 시간 회전만 지원해 50MB 기준 회전 불가, 새 의존 없이 `tracing_subscriber` Layer 1개) | 사람 · surface(파일 끝만) | EPHEMERAL | 50MB × 5세대 | 합 ≤ 350MB(Z6) | 회전분 zstd 압축 → 7일 경과 삭제. 같은 예외 시그니처는 N분(`# unverified initial`)에 전체 trace 1회 + 카운터 | 가장 오래된 세대 삭제 | — |
| n | LLM outbox | `data/exchange_v3/semantic/outbox/` 월 JSONL | crypto_semantic | runtime(재검증) | SOR_PERMANENT(감사) | 당월 | Z5 | 월 경과 봉인 → Parquet+ZSTD 보관 → 해시 일치 → COLD 사본 해시 일치 뒤 원본 삭제(COLD 지정 전 로컬 유지, §3-5) | 경보 | T25 |
| o | LLM inbox | `data/exchange_v3/semantic/inbox/` | runtime | crypto_semantic | EPHEMERAL | 처리 완료까지 | ≤ 64MB(`# unverified initial`) | 처리 뒤 삭제 | — | — |
| p | 재생 run | `data/replay_v3/runs/<runkey16>/{run_manifest.json, ledger.sqlite3, chain.jsonl, out/*.parquet}` | `crypto-runtime replay`(run마다 lease·heartbeat) | crypto_research | DERIVED_REBUILDABLE | LRU | Z9 20GB | **실패·중단 run(lease 만료)** = run_manifest·chain·오류 요약만 남기고 자동 회수. 정상 run = golden·보고서 인용 run 제외 LRU | **신규 replay 시작 거부** + `gc` 계획 산출(apply는 대표님 승인) | — |
| q | 연구 study · artifact | `data/research_v3/{studies/<name>/, artifacts/<id>/}` | Python | Python · Rust artifact 로더 | study = DERIVED · artifact = SOR | study 수명 | Z10 10GB(study당 5GB) | study 종료 → 요약은 `pipeline/results/session_*`, 원본은 gc 계획. artifact 영구(수 MB) | 초과 쓰기 거부 | — |
| r | DuckDB 카탈로그 | `data/lake/_catalog/gen-<n:06>.duckdb` + `data/lake/_catalog/CURRENT`(VIEW만, FINAL_LOCK 창 제외 술어) | `crypto_etl catalog rebuild`(새 세대 파일 → `CURRENT` 원자 교체 → 읽는 중이 아닌 구 세대 삭제. Windows는 열린 DuckDB 파일 위 rename 불가) | 연구(`read_only=True`) | DERIVED_REBUILDABLE | 최신 1개 | ≤ 50MB(Z1) | 매니페스트 세대가 바뀌면 재생성 | — | T124 |
| s | 보관 계층(로컬) | `data/archive/<class>/<store>/year=/month=/part-<gen>.parquet` + `data/archive/_manifest/<store>.json` | crypto-store(`crypto-runtime archive seal`) | 감사·재생·연구(RO) | 원 클래스 유지 | COLD 복제 전까지 로컬 | 원 구역에 합산 | COLD 지정 뒤 COLD 복제·해시 일치 → SOR 원본 제거 허가 | 원 구역 규칙 | T122 |
| t | ballast | `data/runtime_v3/.reserve` | runtime(부팅 시 생성) | — | — | 상주 | Z8 2GB | — | W5에서 해제 | T120 |
| u | Rust 빌드 산출 | `rust/target` | cargo | — | BUILD_ARTIFACT | 다음 빌드 재사용 여부로 판단 | Z11 8GB 계획 기준(강제 중단선 아님) | — | 당장 재생성하지 않을 소유 산출물만 선별 정리 | — |
| v | 도구체인 캐시 | `python/.venv` · uv cache · `ui/desk/node_modules` · pnpm store | uv · pnpm | — | BUILD_ARTIFACT | — | Z12 3GB(Node 몫 ≤ 1GB, `# unverified initial`) | `uv cache prune`·`pnpm store prune` 별도 호출 | 경보 | — |
| w | pytest basetemp(저장소 밖) | `C:/pt/<고정 이름>`(§10-7) | pytest | — | BUILD_ARTIFACT | 직전 실행 1회분 | B_v3 밖, 5GB 상한(`# unverified initial`) | 같은 이름 재사용 → pytest가 실행 시작에 삭제 | 세션 종료 시 정리 | — |
| x | Arm A 레거시 증거 export | `data/archive/_legacy_staging/evidence/<job_id>/*.arrows`(Arrow IPC staging, SQLite 원본에서 다시 만들 수 있는 사본) | `crypto_etl legacy-export`(Python, staging까지만 — DP-1) | crypto-store `archive seal` | SOR_PERMANENT(보관 사본) | staging = job 수명 · 보관 사본 영구 | B_v3 밖, staging ≤ 10GB(`# unverified initial`) | 원천 역할 staging_export: 3중 검증 + 유예 24h 뒤 staging `.arrows` 제거(클래스 무관) → 보관 사본 `data/archive/SOR_PERMANENT/x/`는 COLD 해시 일치 전까지 로컬 영구 | 새 export 거부 | — |
| y | 레거시 진단 export | `data/archive/_legacy_staging/diagnostic/<job_id>/*.arrows`(Arrow IPC staging, SQLite 원본에서 다시 만들 수 있는 사본) | `crypto_etl legacy-export`(Python, staging까지만 — DP-1) | crypto-store `archive seal` | RAW_ROLLING(보관 사본) | staging = job 수명 · 보관 사본 365일(`# unverified initial`) | B_v3 밖, staging ≤ 10GB(`# unverified initial`) | 원천 역할 staging_export: 3중 검증 + 유예 24h 뒤 staging `.arrows` 제거 → 보관 사본 `data/archive/RAW_ROLLING/y/` 365일 경과 = 정책 삭제(요약 1행만) | 새 export 거부 | — |
| z | 데스크 피드 | `data/runtime_v3/deskfeed/{market.json, sym/<SYM>.json, book/<SYM>.json, liq_prints/<SYM>.json, liq_prints/_ring.json, liq/<SYM>.json, hl_whales.json, _cache/hl_leaderboard_slim.json, news.json, forecast/<SYM>.json, signals/<SYM>.json, signals/catalog.json, terdien_v2/<SYM>.json, terdien_v2/model.json, breakout_v3/<SYM>.json, breakout_v3/model.json, zone3_sp/<SYM>.json, zone3_sp/{model,book,commander,on}.json, shadow_mix/{book,model,commander,on}.json, backtests.json, bt/<id>.json}`(스냅샷 덮어쓰기, tmp→replace 원자 교체, 추가 0) | `scripts/ops/crypto_desk_feed.py`(커맨더 job `crypto-desk-feed` 5분) · `crypto_book_relay.py`(호가, 데스크 서버와 함께 상주) · `crypto_liq_relay.py`(청산 체결 — OKX 공개 REST, 데스크 서버와 함께 상주, `_ring.json` 24h·심볼당 ≤ 12,000건 ≈ ≤ 3MB) · `crypto_desk_feed.py`가 부르는 곁가지(10-21): `crypto_hl_whales.py`(하이퍼리퀴드 상위 40 지갑, 15분) · `crypto_liq_heatmap.py`(레이크 청산지도 14일 히트맵, 60분) · `crypto_news_feed.py`(RSS 수집·분류 → news.json 48h·60건, 15분) · `crypto_signal_marks.py`(검증 신호 표시 — `data/research_v3/signal_catalog.json` 포함 신호의 최근 4H 180일·1D 540일 발생·결과, 15분, 심볼당 ≈ 55KB) · `crypto_terdien_v2.py`(TERDIEN V2 섀도우 엔진의 데스크 문서 — 메이저 12종 신호 표식·손익 박스·A/B 집계, 4H 마감마다, 행 ad · 10-26 A안 점수 피드 `crypto_terdien.py` 삭제) · `crypto_breakout_v3.py`(10-26 V2 대체 — TERDIEN V3 돌파 엔진 데스크 문서 `breakout_v3/<SYM>.json · model.json`, 메이저 4종 표식·상자·추적선 경로·불타기, 5분마다, 행 ae) · `crypto_backtest.py`(백테스트 목록 · 실행별 차트 파일 bt/<id>.json, 결과와 함께 최근 50개) | crypto-surface `/api/v1/feed/{name}`(읽기 전용) | DERIVED_REBUILDABLE | 최신 1개 | 합 ≤ 40MB(파일당 ≤ 10MB, 실측 약 6MB) | 없음(덮어쓰기) | 상한 초과 스냅샷은 쓰지 않고 이전 것 유지 + 경보 출력 | — |
| ac | 데스크 예측 기록 | `data/runtime_v3/forecast/<YYYY-MM>.jsonl`(추가 전용, 예측 1건 = 1줄) | `scripts/ops/crypto_forecast.py`(데스크 피드 곁가지 15분) | 같은 스크립트 채점 → `deskfeed/forecast/<SYM>.json` | DERIVED_REBUILDABLE(재생성 불가지만 매매 증거 아님) | 월별 파일 6개(`# unverified initial`) | ≤ 50MB(`# unverified initial`) | 7번째 달이 생기면 가장 오래된 달 삭제 | 상한 초과 = 새 기록 중단 + 경보 | — |
| ab | 데스크 백테스트 | `data/runtime_v3/desk_backtests/{requests/<id>.json, runs/<id>.json, registries/<id>.toml}`(요청 = 원자 생성, 결과 = 실행당 1개, 요청 심볼로 좁힌 레지스트리 사본) | crypto-surface `POST /api/v1/requests/backtest`(요청 1건 쓰기 — surface의 유일한 쓰기, 검증·대기열 3개) · `scripts/ops/crypto_backtest.py`(결과·목록, 커맨더 job `crypto-backtest-runner` 1분) | 데스크(`deskfeed/backtests.json` 경유) | DERIVED_REBUILDABLE | 최근 50개 | 합 ≤ 100MB | 요청은 실행 뒤 삭제, 결과·레지스트리 사본·차트 파일(deskfeed/bt)은 51번째부터 또는 결과 합 90MB·차트 합 30MB를 넘으면 오래된 것부터 함께 삭제(다시 돌릴 수 있음) | 대기열 3개 초과 요청 거부 | — |
| ad | TERDIEN V2 섀도우 신호 엔진(2026-10-25) | `data/runtime_v3/terdien_v2/{ledger.jsonl(신호·가상 청산 사건 추가 전용), state.json(열린 가상 거래, 원장에서 재구성 가능), panel/(이번 실행 4H 패널 40종목), live/<SYM>/{bars_1m,oi,top_ls,g_ls,fund}.parquet · live/dvol.parquet(레이크 뒤 공개 REST 보충, 최근 45일)}` · `deskfeed/terdien_v2/state.json`(스냅샷) | `scripts/ops/crypto_terdien_v2.py`(데스크 피드 곁가지 분리 실행 · 4H 마감마다 신호, 그 사이 가상 거래 추적) · `scripts/ops/terdien_v2_live_data.py`(live/) | 데스크(`deskfeed/terdien_v2`) · 연구(원장) | 원장 = 섀도우 판정 증거(가상, 주문·원장 효과 없음 — 수정·삭제 금지) · 나머지 DERIVED_REBUILDABLE | 원장 영구 · live 45일 · 패널 최신 1개 | 원장 ≤ 50MB · live ≤ 300MB · 패널 ≤ 300MB(`# unverified initial`) | live = 45일 지난 행을 쓸 때마다 잘라냄 · 패널 = 실행마다 덮어씀 | 원장·live 상한 초과 = 쓰지 않고 오류(실행 실패로 커맨더 기록) | parity: 레이크 겹침 구간 1분봉·OI·펀딩 차이 0, 같은 시작일 패널 41특성 차이 0, 가상 체결 R = `terdien_v2.simulate` 차이 0 |
| ae | TERDIEN V3 돌파 추세 섀도우 엔진(2026-10-26, V2 행 ad 대체 — V2 파일·원장 보존 · 10-28 21:26~22:21 잠시 꺼짐 → 정민님 「둘 섞어라」로 다시 켬, 행 ag 섞음 계좌의 한 축) | `data/runtime_v3/breakout_v3/{ledger.jsonl(대기·진입·청산·수정 사건 추가 전용), state.json(마지막 결정적 재계산 결과 — 레이크+REST 캐시로 재구성 가능), engine.log(≤ 5MB, 넘으면 새로)}` · `deskfeed/breakout_v3/{<SYM>.json, model.json}` | `scripts/ops/crypto_breakout_v3.py`(데스크 피드 곁가지 분리 실행 5분 · 매 실행 2026-05-15부터 결정적 재계산 → 새 사건만 원장) · 1분봉 보충은 행 ad `terdien_v2/live/` 캐시 공유 | 데스크(`deskfeed/breakout_v3`) · 연구(원장) | 원장 = 섀도우 판정 증거(가상, 주문·원장 효과 없음 — 수정·삭제 금지) · 나머지 DERIVED_REBUILDABLE | 원장 영구 · 나머지 최신 1개 | 원장 ≤ 50MB · state ≤ 5MB · deskfeed ≤ 2MB(`# unverified initial`) | 상태·데스크 = 실행마다 덮어씀 | 원장 상한 초과 = 쓰지 않고 오류 | parity: 연구 `scenario_lab` 42차 B(X1) RECENT 63건과 진입 시각·R 차이 0(10-26) · 10-30 00:00 KST 뒤 체결 본절 = 진입가 + 0.3 %(연구 `btc_be_03` RECENT BTC 16건 R 차이 0 · 전환 전 77건 그대로, 10-29) |
| af | ZONE3-SP v1 지지 눌림 섀도우 엔진(2026-10-28 21:26 KST 가동 — 돌파 행 ae 와 함께, 섞음 계좌 행 ag 의 한 축 · 증거금 1 % × 20배) | `data/runtime_v3/zone3_sp/{ledger.jsonl(대기·취소·진입·건너뜀·청산·수정 사건 추가 전용), state.json(마지막 결정적 재계산 결과 — 레이크+REST 캐시로 재구성 가능), desired.json(켜기·끄기 의사, 없으면 꺼짐), engine.log(≤ 5MB, 넘으면 새로)}` · `deskfeed/zone3_sp/{<SYM>.json, model.json, book.json, commander.json, on.json}` | `scripts/ops/crypto_zone3_sp.py`(계산 = `scripts/research/zone3_sp.py` — 연구와 같은 함수, `crypto_shadow_engines.py`가 돌파 다음 차례로 5분마다(`--no-refresh`) · 매 실행 2026-05-15부터 결정적 재계산 → 새 사건만 원장) · 1분봉 보충은 행 ad `terdien_v2/live/` 캐시 공유 | 데스크(`deskfeed/zone3_sp` — 홈 자산·열린 포지션·최근 체결, 자동매매 탭, 기록, 차트 표식) · 연구(원장) | 원장 = 섀도우 판정 증거(가상, 주문·원장 효과 없음 — 수정·삭제 금지) · 나머지 DERIVED_REBUILDABLE | 원장 영구 · 나머지 최신 1개 | 원장 ≤ 50MB · state ≤ 5MB · deskfeed ≤ 2MB(`# unverified initial`, 10-28 실측 state 0.26MB · deskfeed 0.12MB) | 상태·데스크 = 실행마다 덮어씀 | 원장 상한 초과 = 쓰지 않고 오류 | parity: 연구 `support_ladder_diag` 2026-05-15~10-27 규칙 통과 사건 233건과 체결 시각·R 차이 0, 3묶음·20배·증거금 2 % 계좌 186건 ×1.5351 동일(10-28) · 10-30 00:00 KST 뒤 체결 본절 = +2R → 평단 + 0.3 %(연구 `btc_be_03` 2026 BTC 71건 R 차이 0 · 전환 전 432건 그대로, 10-29) |
| ag | 섀도우 계좌(2026-10-28 「둘 섞어라」 → 10-30 00:00 KST BTC 묶음: 지지 눌림 롱 + 돌파 롱 + 20일 신저가 숏 · 5배 · 증거금 20 % · 펀딩 반영, 세션 `session_20261028_zone3_presplit_engine` §41) | `data/runtime_v3/deskfeed/shadow_mix/{book.json, model.json, commander.json, on.json}` · `data/runtime_v3/shadow_engines.log`(묶음 실행기 자체 출력, ≤ 1MB 넘으면 새로) | `scripts/ops/crypto_shadow_engines.py`(데스크 피드 곁가지 분리 실행 5분 — 돌파 → 지지 눌림 → 20일 신저가 숏 → 섞음 차례, REST 캐시를 두 엔진이 동시에 쓰지 않게) · `scripts/ops/crypto_shadow_mix.py`(세 엔진 state.json 에서 BTC 거래만 읽어 한 계좌 — 배율 5배 · 진입마다 증거금 20 % · 전략마다 1건 · 펀딩 = 레이크 + REST 캐시, 시작 = 10-30 00:00 KST · 옛 섞음 계좌 사본 `deskfeed/shadow_mix/archive_20261029/{book,model,commander}.json`) | 데스크 홈·자동매매·기록·차트 성적 · 커맨더센터 섀도우 칸 | DERIVED_REBUILDABLE(두 엔진 원장·상태에서 다시 만듦) | 최신 1개 | ≤ 2MB(`# unverified initial`) | 실행마다 덮어씀 | 엔진 결과 없으면 이번 주기 건너뜀(로그) | 근거: `scripts/research/shadow_mix.py` 4기간 모두 어느 한쪽 단독보다 수익 큼(session_20261028_zone3_presplit_engine §26) |
| ah | BTC 일봉 20일 신저가 숏 섀도우 엔진(2026-10-30 00:00 KST 가동 — 정민님 10-29 「이거로 가자 반영해둬」, 계좌 행 ag 의 숏 축) | `data/runtime_v3/turtle_short/{ledger.jsonl(진입·청산·수정 사건 추가 전용), state.json(마지막 결정적 재계산 결과 — 레이크+REST 캐시로 재구성 가능), desired.json(켜기·끄기 의사, 없으면 켜짐), engine.log(≤ 5MB, 넘으면 새로)}` · `deskfeed/turtle_short/{BTC.json, model.json, on.json}` | `scripts/ops/crypto_turtle_short.py`(`crypto_shadow_engines.py`가 지지 눌림 다음 차례로 5분마다 `--no-refresh` · 매 실행 2026-05-15부터 결정적 재계산 → 새 사건만 원장) · 1분봉 보충은 행 ad `terdien_v2/live/` 캐시 공유(읽기만) | 계좌 행 ag · 연구(원장) · 데스크(표식 파일 — 화면 연결은 데스크 빌드 뒤) | 원장 = 섀도우 판정 증거(가상, 주문·원장 효과 없음 — 수정·삭제 금지) · 나머지 DERIVED_REBUILDABLE | 원장 영구 · 나머지 최신 1개 | 원장 ≤ 50MB · state ≤ 1MB · deskfeed ≤ 1MB(`# unverified initial`) | 상태·데스크 = 실행마다 덮어씀 | 원장 상한 초과 = 쓰지 않고 오류 | parity: 연구 `btc_short_hunt` T20 하락 문 2026-05-15~ 1건(2026-05-23, +2.525R) 체결 시각·R 차이 0(10-29) |

- **새 저장 경로 추가 = 이 표에 행 추가 + `RetentionPolicy` + 레지스트리 + §3-7 예산 재산출이 먼저다.** 행 없는 SQLite 파일·디렉터리는 만들지 않는다.
- `gc --dry-run` / `gc --apply <plan>`은 **표 밖**(레거시 §3-9, 정상 재생 run LRU 초과, study) 전용이다. apply는 대표님이 승인한 plan만 실행한다. 표 안의 기간 경과 처리는 정책 실행이므로 정비 태스크가 자동으로 한다.

### §3-3. 커널 입력 레지스트리 (부록 S-05)

등록 위치 = `crypto-domain::stream_registry` const 표. 레지스트리에 없는 스트림은 crypto-store 핸들을 만들 수 없다(T111). §3-2의 레이크 행은 이 표에서만 파생한다.

| # | 입력 | 소비 함수 | 저장 |
|---|---|---|---|
| R1 | 확정봉 1m native(라이브 Binance USDⓈ-M klines REST, 과거 Binance/Kraken 아카이브) | map · LSM · trigger | 레이크 H1 영구 |
| R2 | 파생 TF 5m~MO1(§5-5 순위 8종 중 1m 제외 — 3m은 v3 판단 TF가 아님) | 같음 | **영속 0**(메모리 재집계) |
| R3 | mark 1m OHLC + `mark_source` 태그(S1~S4, STRATEGY EXEC-01) | shadow::protection · feasibility · equity | 1m 영구 |
| R4 | funding(`premiumIndex.lastFundingRate`·정산 fundingRate) | 비용 게이트 · 펀딩 규칙 · 회계 | 영구 |
| R5 | OI(`/fapi/v1/openInterest` 1m 샘플) | thesis health THESIS_DEGRADE | 1m 영구 |
| R6 | premiumIndex(mark·index·basis) 1m 샘플 | R3·R4 원천 | 1m 영구 |
| R7 | top-20 호가 스냅샷 — 주문 게시·재페그·체결 판정 step에서만 | shadow 페그·TOB arm | Tape + 사건 슬라이스 |
| R8 | bookTicker(라이브) | 메모리 페그 기준만 | **원시 0**(R7에 포함) |
| R9 | aggTrades 라이브 REST: 1m 롤업(taker buy/sell·count·CVD) 상시 + 원시는 **주문 활성 구간 ±30분만** | evidence_score(기록) · 큐 arm | 롤업 영구 · 원시 EVENT_SLICE |
| R10 | L2 depth WS(이 호스트 배달됨) | 메모리 호가 → R7 · OFI 1m 롤업 | **원시 0**, OFI 롤업 영구 |
| R11 | capability · AuthorityChanged · TEXT 분류 봉투 · 거시 달력 | 전 커널 | 원장·Tape |
| R12 | 포지셔닝 5m 스냅샷(전체 계정 롱숏비 · 상위 트레이더 포지션 롱숏비 · OI 합계; 과거 Binance Vision `metrics` 아카이브, 라이브 `/futures/data` 공개 REST) | 증거 RF3 · RF6(기록, PLAN I38-a) · 청산맵 생산자 7(OI 합계, PLAN I38-b) | 레이크 영구(`positioning_1m` · `open_interest_hist_1m`) |
| R13 | Hyperliquid 공개 자산 컨텍스트 1m 샘플(`metaAndAssetCtxs`: OI · 펀딩 · mark · oracle · 최대 레버리지; `POST /info` 읽기 전용 형식만, `/exchange`·서명·지갑 0; 전진 수집 전용 — 수집 시작 전 재생은 MISSING) | 청산맵 생산자 7(교차 venue OI, PLAN I38-b) | 레이크 영구(`hyperliquid/hl_asset_ctx_1m`) |
| R14 | 미 거시 일간 초판(FRED/ALFRED: SP500 · VIXCLS · DGS10 · DTWEXBGS; vintage = 초판, `available_at` = 첫 공개일 끝(ET), ALFRED가 없는 SP500은 관측일 + 평일 2일 끝) | 거시 레짐 증거 `MACRO_REGIME`(기록, PLAN I38-c) | 레이크 영구(`macro/us_macro_daily.v1.json`) |
| R15 | Kalshi 예측시장 내재 `MARKET_IMPLIED` 예상값(CPI·PCE·NFP 사다리, FOMC 결과) · FRED/Kalshi 초판 실제값 · z 서프라이즈(§18-0 2, vintage = 발표일, `available_at` = `release_at`) | 거시 서프라이즈 증거 `MACRO_SURPRISE`(기록, PLAN I38-f) | 레이크 영구(`macro/macro_expectation.v1.json` · `macro_actual.v1.json` · `macro_surprise.v1.json`) |
| R16 | Alternative.me 일별 공포탐욕 지수(`available_at` = 값 시각 + 15분 `# unverified initial`) | 심리 증거 `FEAR_GREED`(기록, I14; `SentimentContext::read → evaluate_sentiment`, PLAN I47 A8) | 레이크 영구(`sentiment/fear_greed.v1.json`) |
| R17 | DefiLlama 일별 총 스테이블코인 공급(USD e8, i128; `available_at` = 일 시작 + 24h + 6h `# unverified initial`) | 유동성 증거 `STABLECOIN_LIQUIDITY`(기록; `LiquidityContext::read → evaluate_liquidity`, PLAN I47 A5) | 레이크 영구(`liquidity/stablecoin_supply.v1.json`) |
| R18 | CFTC TFF Futures Only BTC/ETH 주간 포지션(시장 코드별 base 단위, `available_at` = 금요일 공개 + 30분, 순방향 관측은 max(공개, 첫 관측)) — BTC/ETH 외 구조적 MISSING | 자금흐름 증거 `COT_POSITIONING`(기록; `CotContext::read → evaluate_cot`, PLAN I47 A7) | 레이크 영구(`positioning/cftc_tff_{btc,eth}.v1.json`) |
| R19 | Binance·Bybit 닫힌 시간 합산 OI(한쪽 기준 코인 수량)·OI 가중 확정 펀딩(`available_at` = 기여 행 최댓값, Bybit는 수신 시각) — OKX는 수량 기준 확인 전 제외 | 포지셔닝 증거 `OI_AGGREGATE_FUNDING`(기록, RF4와 같은 펀딩 계열 = 계열 집계 1회; `OiAggregateContext::read → evaluate_oi_aggregate`, PLAN I47 B1/B2) | 레이크 영구(`cross_venue/oi_aggregate_<symbol>.v1.json`) |

**R7/R10 입력 구현(2026-10-05, I34-b 부분).** IO 없는 `crypto-data::orderbook`이 snapshot과 buffered diff의 U/u/pu·가격/수량·시각·coverage를 검증한다. `live::books`는 CORE5별 epoch/request 세대·census와 bounded 메모리를 소유하며 단일 demand worker가 공개 `/fapi/v1/depth?limit=1000`을 재동기화할 때만 요청한다. 소비 API는 원시 diff를 저장하지 않고 top-20/무효화 사실을 exact decision Tape에 먼저 저장한 뒤 동일 Kernel에 전달한다. 무효화는 복구 baseline보다 먼저 한 cut에 남기고, Tape 실패는 후속 결정을 latch한다. 실제 임시 Tape/원장의 재생 전이 일치까지 인수했으며 `record --run`은 capture-only다. 정상 bar/authority barrier·상주 recovery/caller·R9 개별 체결·OFI 롤업·R7 사건 슬라이스·전체 저장 정비는 후속이다. `BookFact`의 경제 시각은 기존 E 계약이며 원천 T는 복원 상태에 보존한다. 새 저장 경로나 새 실행 경로는 만들지 않았다. 증거 = `pipeline/results/session_20261005_live_depth.md`.

- mark 원천 사슬(S-12): S1 WS `markPrice@1s`(이 호스트 no_delivery) → S2 REST `premiumIndex` 5초 폴링(`# unverified initial`) → S3 REST `/fapi/v1/markPriceKlines` 1m(**`PublicEndpoint` enum 신규 등록 필요**, 이 호스트 응답 미확인) → S4 REST `klines` last 1m. 판정 규칙 = STRATEGY EXEC-01. 원장에는 원천 전이(`ProtectionSourceChanged`, 히스테리시스 60초)만 쓰고 분마다 쓰지 않는다.
- 거시(R11 달력 · R14 일간 · R15 예상값·실제값·서프라이즈)는 레이크 `macro/` 아래 버전된 JSON 산출물이다(`crypto_etl macro calendar|daily|expectation|actual|surprise`, §10-2). 심볼·1m 분할 `LakeStream`이 아닌 전역 사건·일간 자료(수백 KB)라 Parquet 스트림으로 만들지 않았다. 파일 다이제스트와 규칙 상수가 run fingerprint에 들어가고, 달력 범위 밖 run은 거부된다(PLAN I38-c). R15는 대표님 2026-09-28 승인(설문 컨센서스 대신 Kalshi 예측시장 내재값을 `MARKET_IMPLIED`로 구분해 쓴다, PLAN I38-f).
- I47 축(R16 심리 · R17 유동성 · R18 COT · R19 합산 OI·가중 펀딩)도 같은 방식의 레이크 버전 JSON 산출물이다(`crypto_etl fear-greed|stablecoin-supply|cftc-tff|cross-venue oi-aggregate`, 2026-10-04 실측 전체 약 2MB). run의 컨텍스트 스위치(기본 OFF)가 켜질 때만 로드하며, 켜면 산출물 다이제스트와 규칙 상수가 run fingerprint에 들어간다. 오래된 관측(주기의 2배 초과)·결손·미공개는 Unknown이며 중립값으로 바꾸지 않는다. 네 축 모두 기록 전용(I14)이고 크기·게이트·자동 청산에 쓰지 않는다 — 판단 반영은 PLAN I48.
- 옵션·forceOrder는 R06/R09 승인 시 `data/research_v3/lake_optional/`에 연구 전용·별도 예산으로만 둔다(현재 0).

### §3-4. 저장 금지 목록

| # | 금지 | 근거(86GB 실측, §3-9) | 대신 |
|---|---|---|---|
| N1 | 레지스트리(R1~R19) 밖 스트림 저장 · 소비자 0 저장 | source_availability 12.46GB·liquidation_estimates 3.44GB·capture_completeness 2.8GB 모두 매매 소비자 0 | 저장 0 |
| N2 | REST/WS 원시 응답 전문을 증거로 영구 저장 | source_availability: 모든 REST 응답을 틱마다, 메타 3중 | 롤업·결정 전이만 |
| N3 | 화면(HTTP·readmodel) 응답 아카이브 | ollama_desk_brief 8.32GB, 하루 7.44GB | readmodel 최근 2세대 |
| N4 | 전체 상태 스냅샷을 틱·스캔마다 기록 | hypothesis_sets 2.6~3.7MB/스캔 | 원장 = 전이만, 체크포인트 = 1H·수명 전이·종료 |
| N5 | 재계산 가능한 파생값 영속(파생 TF 봉 포함) | observation_snapshots kinetics_json 73% | 메모리 재계산 |
| N6 | 변화 없는 틱마다 1행 · no-op 영수증 · 증가하는 sequence로 멱등 작업 재기록 | capture_completeness 97.4% no-op, calibration 199/200 written=0 | 멱등 키 = 내용 digest, 변경 시에만 기록 |
| N7 | L2 diff·bookTicker·Deribit 옵션·forceOrder 원시 | depth 분당 약 84,000 프레임(SAF-10) | R7·R10 롤업 |
| N8 | 원장 update-in-place 테이블 · 16KB 초과 행 | runtime freelist 70.7% | 순수 append + 메모리 projection |
| N9 | 실패·중단 run의 부분 산출 방치 · 오류를 무한 반복하는 run | replay 22.65GB·6.48GB, 같은 TypeError 120,501회 | lease·연속 오류 fail-fast·자동 회수 |
| N10 | 전 페어·전 TF 원천 아카이브 로컬 보관 | Kraken 3,042 페어 × 8TF, 사용 7% 미만 | 코어 추출만 레이크 적재 |
| N11 | 레포 작업트리의 대용량 원천·DB를 git에 포획 | .git 4.51GB, 절단 손상 blob 3.59GB | `data/`·원천 zip·캐시는 `.gitignore`. 레포 = 코드·문서만 |
| N12 | Python·DuckDB의 레이크·보관 계층 쓰기(`COPY TO`, CTAS 포함) | — | crypto-store 단일 writer |
| N13 | 결정 루프(스캔 틱)에 편승한 정리 · 쓰기 락을 잡은 채 전체 스캔 | source_availability 보존 패스 37분~6시간 51분 동안 scan 틱 미완료 | 정비 태스크 분리, 파티션 파일 삭제 |
| N14 | 회전 없는 로그 · 같은 traceback 반복 기록 | v3_runtime.log 85.6MB/일, Traceback 239,670회 | §3-2 m행 |
| N15 | 실행마다 새 이름의 테스트 임시 디렉터리 | C:/pt 70GB | 고정 basetemp 재사용(§10-7) |

### §3-5. 보존 클래스와 기간 경과 동작

| 클래스 | 뜻 | 기간 경과 동작 | 삭제 | COLD |
|---|---|---|---|---|
| `SOR_PERMANENT` | 원장 이벤트·체결·보호·holdout·매니페스트·LLM outbox·model artifact | 봉인 → Parquet+ZSTD → 보관 계층 | **금지**(원본 제거는 보관 사본 해시 일치 + COLD 해시 일치 뒤에만) | 필수 |
| `ROLLUP_PERMANENT` | 1m 봉·1m 롤업(OFI·aggTrades)·trace 일/월 롤업·mark·funding·OI | 레이크 안 compaction(연 파일로 병합, ZSTD 9) | 금지 | 필수 |
| `RAW_ROLLING(n)` | 봉인 Tape | n일 경과 → 슬라이스 추출 뒤 COLD 또는 정책 삭제 | TTL(`RetentionApplied`) | 지정 뒤 |
| `EVENT_SLICE` | 사건 전후 원천 부분집합 | 1년 경과 → 체결분 보관 계층, 비체결분 COLD | 체결분 금지 | 필수(체결분) |
| `EVALUATION_WINDOW` | soak 5일 Tape | M 판정 + 90일 뒤 RAW_ROLLING 강등 | 강등 뒤 TTL | 선택 |
| `DERIVED_REBUILDABLE` | 체크포인트(월 1개 제외)·재생 run·study·카탈로그 | LRU·TTL | 가능(실패 run 자동, 정상 run은 gc 계획) | 불필요 |
| `EPHEMERAL` | readmodel·로그·staging·LLM inbox | TTL(시간~일) | 가능 | 불필요 |
| `BUILD_ARTIFACT` | rust/target·도구체인 캐시·pytest basetemp | 상한 관측, 정리는 별도 호출 | 가능 | 불필요 |

### §3-6. 기간 경과 자동 압축 보관 파이프라인 (대표님 지시 2026-09-23)

사람이 수동으로 정리하지 않는다. runtime 정비 태스크(§4-2)가 아래 단계를 자동 실행하고 결과를 원장에 남긴다.

| 단계 | 동작 | 주체 | 통과 조건 |
|---|---|---|---|
| ① 활성 | writer 1개가 파티션(시간·일·월)에 append | 저장소별 writer(§3-2) | 파티션 경계 도달 또는 활성 보존 경과 |
| ② 봉인 | writer가 파일을 닫고 read-only로 표시. 정렬 키 순서로 **논리 해시**(정준 행 인코딩 SHA-256, 시간별 Merkle root) 계산 → 매니페스트 `sealed` | crypto-store | 봉인 뒤 쓰기 0 |
| ③ 변환 | Parquet + ZSTD(레이크 봉인 3, 보관 계층 9, `# unverified initial`)로 `_staging/<job_id>/`에 쓴다. 파일 KV 메타 = schema_version·logical_hash·source_revision·release_bundle_id·retention_class | crypto-store | StorageBudget preflight: 여유 ≥ max(10GB, 1.5 × 예정 쓰기량) |
| ④ 보관 계층 기록 | staging → 원자적 rename으로 `data/archive/…`(또는 레이크 연 파일) → 매니페스트 세대 교체(temp + rename) | crypto-store | rename 성공 |
| ⑤ 해시 검증 | 사본 파일 sha256 기록 + 사본 재판독 논리 해시 = 원본 논리 해시. 원장 세그먼트는 DecisionHash 체인 재계산 = 기록 체인 | crypto-store | 불일치 = 원본 유지 + 경보 + job 실패 기록 |
| ⑥ 원본 제거 | ⑤ 일치 + 리더 보호 유예 24h 뒤, 파티션 **파일 단위 unlink**(행 DELETE 0). SOR 클래스는 COLD 사본 해시 일치까지 원본 유지(COLD 지정 전에는 read-only 원본 유지) | crypto-store | — |
| ⑦ 기록 | `RetentionApplied{policy_id, class, src_path, src_bytes, logical_hash, dst_path, dst_sha256, job_id}`를 원장 P3 레인에 append | runtime 원장 태스크 | — |

- **멱등**: job_id = (kind, store, partition, input_manifest_gen). 이미 적용된 job은 no-op. 어느 단계에서 크래시해도 재실행하면 같은 최종 상태로 수렴한다(매니페스트가 진실). 고아 staging GC = 마커 있는 staging(crypto-store job) 24h · 마커 없는 staging(Python export 등, Rust 잠금 밖) 3일(T112·T113).
- **비용 상한**: 정리 비용은 파티션 수에 비례하고 저장소 행 수에 비례하지 않는다. 한 번에 job 1개, 결정 step 지연 예산(§5-10)을 넘으면 정비를 양보한다.
- **스케줄**: Tape 봉인 = 매시 마감 +2분. compaction·보관·TTL = 하루 1회 정비 창(1H 마감 뒤). 원장 세그먼트 = 회전 조건 충족 시 UTC 월 경계. W1 이상이면 정비 창을 당겨 즉시 실행.
- **감시**: `retention_debt`(TTL이 지났는데 남은 바이트), 마지막 정비 시각, 정비 연속 실패 2회 → 텔레그램 경보(§4-2).
- **COLD 매체 미지정(B7) 동안**: SOR·체결 슬라이스는 로컬 보관 계층에 read-only로 남고 원 구역 상한에 합산된다. 봉인 Tape 30일 경과분은 정책 삭제한다.

### §3-7. 디스크 예산 · 게이트 · 워터마크

**v3 저장 예산 B_v3 = 76.5GB**(부록 S-05, 전부 `# unverified initial`, I34 실측으로 잠금)

| 구역 | 내용 | 상한 |
|---|---|---|
| Z1 | 레이크 H1 봉(Binance 5심볼 1m + Kraken 과거) · 롤업 · mark · funding · OI · premiumIndex · 거시 · 카탈로그 | 10GB |
| Z2 | Tape 활성 + 봉인 30일 롤링(일 300MB 가정) | 9GB |
| Z3 | soak Tape 5일 보류분 | 1.5GB |
| Z4 | 사건 슬라이스(연 상한, 보관분 포함) | 3GB |
| Z5 | 원장 · 체크포인트 · inbox · LLM outbox(보관분 포함) | 3GB |
| Z6 | readmodel · 로그 · trace | 2GB |
| Z7 | 정비 스테이징 헤드룸 | 5GB |
| Z8 | ballast | 2GB |
| Z9 | 재생 run LRU | 20GB |
| Z10 | 연구 study 2개 | 10GB |
| Z11 | rust/target | 8GB 계획 기준; 재사용 캐시 보존·실제 여유로 판단 |
| Z12 | 도구체인 캐시(python/.venv · uv cache · node_modules · pnpm store) | 3GB |
| **합계** | | **76.5GB** |

- **정상 상태 = 평탄(plateau)**. 해마다 늘어나는 것은 SOR·체결 슬라이스·롤업뿐이다(연 수 GB 이하, 가정). 구역 상한에 닿기 전에 COLD로 이관한다(B7 결정 뒤). 레거시 Arm A 저장소는 B_v3 밖이며 §3-9 순서로 0을 향해 줄인다.
- **착수 디스크 게이트(C10-04, 유일값)**: C: 여유 ≥ ⌈1.5 × 76.5⌉ = **115GB**(실측). **runway ≥ 30일은 크립토가 실제로 쓰는 동안에만 판정한다** — 봇은 섀도우 완전 구현 전까지 켜지 않으므로(대표님 2026-09-25) runway는 80% 기록기 24h bytes/day(C80-10·11)와 아래 빠른 누수 규칙이 잰다. 이하 runway 정의는 그때 적용. runway = 여유 ÷ 일 감소량(48h 이상 간격을 둔 `df` 3회 측정의 (첫 값 − 끝 값) ÷ 경과일). **연속 두 측정 차이가 20GB를 넘으면 '불안정' = FAIL**. 2026-09-23 실측: 09:45 17GB → 12:40 160GB(다른 세션의 C:/pt 정리로 회복, 주체 미확인) → **불안정 FAIL**.
- **작업별 preflight(C20-12 StorageBudget)**: 여유 ≥ max(10GB, 1.5 × 예정 쓰기량). cargo build의 초기 예정량은 8GB → 여유 12GB이며, 기존 캐시를 재사용하는 후속 빌드는 예상 추가 쓰기량으로 판단한다. **대표님 2026-10-05 지시:** `rust/target` 8GB 초과만으로 작업을 멈추거나 곧 재생성할 캐시를 지우지 않는다. 실제 디스크 여유·메모리·동시 빌드 부하를 확인하고, 당장 재사용하지 않을 소유 산출물만 선별 정리한다. 거래 증거의 보존·무결성 계약은 유지한다.
- **census**: 정비 태스크가 **C: 여유를 30초마다**(Elasticsearch `cluster.info.update.interval` 기본 30s, 비용 = `fs4::available_space` 1회) · **구역별 바이트를 5분마다**(디렉터리 순회라 무거움) 측정하고 워터마크를 판정한다(`config/v3/storage_policy.toml` `[census]`).
- **빠른 누수 규칙**(node_exporter node-mixin `NodeFilesystemSpaceFillingUp` 경보, `docs/node-mixin/alerts/alerts.libsonnet`·`config.libsonnet`): 최근 6시간 여유 감소 추세(`predict_linear`)로 24시간 안 소진이 예측되고 여유율 < 40%면 W1, 4시간 안 소진 예측이고 여유율 < 20%면 W2 — 둘 다 조건이 1시간 지속될 때 발동. 여유율 조건이 없으면 여유가 넉넉할 때의 일시적 대량 쓰기에도 경보가 난다. 일 단위 runway(14/7일)는 계획용이고, v3 밖의 대량 쓰기(예: 09-23 C:/pt 70GB)를 이 규칙이 잡는다.

**워터마크(두 축 중 더 심한 쪽 적용, 복귀는 한 단계 아래 조건이 연속 10분 유지될 때)**

| 단계 | B_v3 사용률 | 또는 C: 여유 / runway | 자동 동작 | 매매 영향(정본 = STRATEGY OBS-07) |
|---|---|---|---|---|
| W0 | < 80% | ≥ 50GB ∧ runway ≥ 14일 | — | 없음 |
| W1 | ≥ 80% | < 50GB ∨ runway < 14일 | 경보 · 정비 창 즉시 실행(보관·compaction 우선) · 새 평가 창 선언 금지 | 없음 |
| W2 | ≥ 85% | < 30GB ∨ runway < 7일 | 비체결 사건 슬라이스 · trace 상세 기록 중지 | 없음 |
| W3 | ≥ 90% | < 20GB | 사건 슬라이스 전부 중지 · 신규 replay run·study 쓰기 거부 | **SCOUT 금지**(큐 arm 원천 결손) |
| W4 | ≥ 95% | < 10GB | 원장 P0/P1·보호·Tape만 쓰기, 나머지 중지 | **신규 위험 0**, 보호·청산 유지 |
| W5 | — | 쓰기 실패(ENOSPC) | ballast 2GB 해제 → P0 commit → 보호 전용 모드 → 경보 | 신규 위험 0 |

- 부팅 preflight: W3 이상이면 24/7 모드 거부, 재생 모드는 허용. 단계 전이는 `CapabilityDegraded/Recovered{STORAGE, W<n>}`로 원장에 기록한다.
- surface 런타임 건강 축: 구역별 bytes/day·예산 대비 비율 · 파티션별 파일 수와 8MB 미만 비율 · 가장 오래된 미정비 파티션 나이 · WAL 크기·체크포인트 연속 실패 시간 · 원장 P0 commit p50/p99 · 체크포인트 크기 · C: 여유·runway·워터마크 단계 · 마지막 정비 시각 · `retention_debt`.

### §3-8. 도구 역할: DuckDB · Arrow · Parquet · DataFusion · SQLite

| 도구 | 쓰는 쪽 | 읽는 쪽 | 금지 |
|---|---|---|---|
| **Parquet**(Apache) | crypto-store만(Tape 봉인·compaction·과거 적재·보관 계층) | crypto-store(재생 Tape 조립 = Rust k-way merge) · DuckDB VIEW · Polars/PyArrow(Python RO) | Python·DuckDB 쓰기 |
| **Arrow IPC** | 커널 스레드(활성 Tape) · crypto-store(체크포인트·staging 수용) · runtime::projection(readmodel) · Python(staging, 교환 파일) | runtime(복구·재생) · surface(readmodel) · crypto-py(bytes) | 장기 보관(봉인 뒤 Parquet) |
| **DuckDB** | `crypto_etl catalog rebuild` one-shot만(VIEW 파일, temp + rename) | Python 연구·보고서·검수 · (선택) 데스크 로컬 분석 DuckDB-WASM | 물질화 테이블 · CTAS · `COPY TO` 레이크/보관 · 판단 코드 사용 · 긴 read-write 세션. 리더는 `read_only=True`, 기본은 세션별 in-memory VIEW |
| **DataFusion** | — | — | crypto-store `optional = true` + feature `sql`(기본 off, 켜는 crate 0). 결정 경로 사용 금지. 재도입 조건 = surface 대화형 질의가 필요할 때 surface feature로만, ORDER BY 전순서 키 필수·target_partitions = 1·산출물을 결정 입력으로 쓰지 않음 |
| **SQLite** | 원장 태스크(원장) · `operator_command()`(inbox) · 재생 run(자기 run 원장) | runtime · 감사(RO) | surface 직접 접근 · §3-2 행 없는 새 SQLite 파일 |
| **Polars · PyArrow** | — | Python 통계·보정·리포트 | 레이크·보관 쓰기 · pandas 쓰기 경로 |

- 동시성: 파티션마다 writer 1개. 라이브 writer와 과거 적재 CLI는 watermark로 시간을 나눈다. 리더는 매니페스트 세대 스냅샷의 파일만 읽고, 구 파일은 24h 유예 뒤 지운다.
- Arrow 타입 규칙·버전 호환 = §10-5.

### §3-9. 86GB 근본 원인과 레거시 감축

**공통 근본 원인(실측, `tool-results/b7070bhrz.txt` 6그룹 조사 + 반증)**: 틱마다 '영구 증거'로 쌓으면서 **크기 상한·보존 기한·정리 주체를 어느 저장 경로에도 두지 않은 설계**. 루프 실패 가설(09-20~23 구간 스캔 기반 스토어 증가율 90~97% 감소)은 맞지만, 이는 보호 장치가 아니라 장애 증상이다. 86GB는 `data/` 기준(09-21 기록 86.3, 09-23 `du -h` 84.5GiB — 단위 혼용 주의).

| 대상 | 크기 | 원인(실측) | v3 방지 계약 |
|---|---|---|---|
| `C:/pt`(저장소 밖) | 70.0GB | 실행마다 고유 basetemp, 정리 주체·상한 없음, 테스트마다 전체 SQLite store 세트. 이 중 replay run store 15.76GB | 고정 basetemp 재사용(§10-7) · §3-2 w행 |
| `runtime.sqlite3` | 23.2GB(빈 페이지 16.4GB, 70.7%) | hypothesis_sets가 전체 상태 스냅샷(행당 2.6~3.7MB)을 심볼·스캔마다 append, 크기 아닌 시간 기준 보존(30일 → 6.8일 만에 42.5GB), auto_vacuum=0 | DP-3 · N4 · N8 · 체크포인트 ≤ 8MB 원장 밖 |
| 실패 replay run `cd259c4ab` + `replay_archive` `bed7a25` | 22.65GB + 6.48GB | 라이브 조립 그대로 5년 재생이 틱마다 감사 평면 기록, 비정상 종료 뒤 회수 주체 없음 · 같은 예외 120,501회에도 48h 타임아웃까지 계속 | N9 · §3-2 p행(lease·자동 회수·LRU) · 연속 오류 fail-fast |
| `source_availability.sqlite3` | 12.46GB | 모든 REST 응답을 모든 레인·틱마다 PIT 증거로 영구 append, 메타 3중, 매매 소비자 0, 정리 패스가 전체 스캔 | N1 · N2 · N13 · 레지스트리 R1~R11 |
| `ollama_desk_brief.sqlite3` | 8.32GB | 데스크 화면 GET 응답 전문을 폴링마다 불변 증거로 저장(하루 7.44GB), 생산자 사멸 뒤 고아 | N3 · Python 화면 서버 0(§4-1) |
| `research/lab/Kraken_OHLCVT.zip` | 7.89GB | 3,042 페어 × 8TF 전체를 작업트리·ignore 밖에 보관, 사용 7% 미만 | N10 · DP-9 |
| `rust/target` | 6.2GB | 미사용 datafusion 2.49GB · dev full debuginfo · arrow/parquet 3가지 feature 조합 중복 약 1.39GB(가설) · 상한 없음 | datafusion `sql` off · debug `line-tables-only` · Z11 8GB |
| `.git` | 4.51GB | 작업트리 스냅샷 도구가 대용량 원천·DB를 객체로 복제, 4GiB 초과 zip이 3.59GB 손상 blob | N11 |
| `liquidation_estimates.sqlite3` | 3.44GB | 틱마다 약 130셀 60~90KB JSON, 보존 함수 호출자 0 | DP-2(보존 = store 강제) · T111 |
| `capture_completeness.sqlite3` | 2.8GB | attempt마다 증가 sequence로 새 행, 영수증 97.4% no-op | N6 |
| `observation_snapshots.sqlite3` | 1.93GB(빈 페이지 1.33GB) | 프레임마다 70KB 재직렬화, 보존은 있으나 공간 회수 없음 · 쓰기 락 안 전체 스캔 | N5 · N8 · N13 |
| scan_dispositions·learning·calibration·hyperliquid·direction_feed | 0.77 · 0.58 · 0.54 · 0.55 · 0.11GB | 변화 없어도 틱마다 1행, 보존 정책 없음 | N6 · DP-2 |
| 로그 · pipeline stderr | 0.34 · 0.49GB | 회전 없음, 같은 traceback 반복(85.6MB/일), 실패 루프 stderr 상한 없음 | N14 |

**레거시 감축 단계** — 삭제·VACUUM·이동은 전부 **대표님 승인 항목**이다. 공통 전제(LG0): 봇 정지 실측 · Arm A 기준선 봉인(C10-01, ATTACH 사본 + sha256·행 수·PK 최소/최대) · 대상별 매니페스트(경로·크기·mtime·sha256) 기록 · 삭제는 별도 호출. 절감량은 조사 추정치다.

| 단계 | 대상 | 방법 | 예상 절감 | 시점 |
|---|---|---|---|---|
| LG1 | GARBAGE(data/): replay run `cd259c4ab` 22.65 · `bed7a25` 6.45(요약 약 20KB 보존) · 기타 run 9개 store 0.65(report 보존) · desk_exposure 번들 중복 2개 0.37 · `data/backups` 0.34 · `ollama_desk_brief` 8.32(소유 확인 뒤, 데스크 = orca 제어면 가능성) | 매니페스트 → 삭제 | **약 38.8GB** | 10% 전(승인 즉시 가능) |
| LG2 | 빈 페이지 회수: `runtime.sqlite3` 16.4 · `observation_snapshots` 1.33 | 기준선 봉인 뒤 `VACUUM INTO` 새 파일 → 교체(대상 여유 ≥ 8GB) | **약 17.7GB** | 10% |
| LG3 | 소비자 0 대형 저장소(data/): source_availability 11.5~12.0 · capture_completeness 2.5~2.6 · liquidation_estimates 약 3.4 · calibration 0.54 · scan_dispositions 약 0.7(I36 증거라 이관만) · hyperliquid 약 0.5 · learning 0.2~0.3 · direction_feed 0.1 · replay_archive 나머지 1.2~1.4 | Python sqlite3 RO → staging Arrow IPC → `crypto-runtime archive seal`(Parquet+ZSTD, 논리 해시 대조) → 원본 제거 | **약 20.6~21.5GB** | 20%(crypto-store 보관 writer 뒤) |
| LG4 | 재취득 가능 원천: Kraken zip 7.2(코어 추출 0.6~0.7GB 레이크 적재 뒤 zip → COLD) · `data/replay/datasets` 1.28(파일 261,141개 → 레이크 파티션 수백 개) | 레이크 적재(I21) → 매니페스트 → COLD 이동 | **약 7.2GB** + 파일 수 감축 | 20% + B7 |
| LG5 | 개발 산출물(레포): `.git` 4.35(refs/codex/turn-diffs 삭제 + gc, 사용 중인 Codex 세션 영향 확인 선행) · `rust/target` ≥ 3.9(datafusion optional 2.5 + feature 통일 1.4, debuginfo 축소 30~50%는 가설) · 로그 0.32 · pipeline stderr 0.4 · research/lab 캐시 0.3~0.4 · 구 `.venv`·`.tmp` 0.4 | 의존 재배치(C10-08) · gc · 회전·압축 | **약 9.7GB** | 10% |
| LG6 | `C:/pt`(저장소 밖) 크립토 몫 ≥ 55GB. **stockbot 몫 9GB는 다른 프로젝트라 손대지 않는다** | 진행 중 워커 0 확인 → 오래된 basetemp·미사용 worktree 정리 | **≥ 55GB** | 대표님 대상 지정 시 즉시 **→ 2026-09-23 완료(대표님 지시): 70GB → 425MB, 보관 `data/archive/pt_legacy_20260923/`** |
| LG7 | Arm A 잔여(runtime 잔여 약 6.8GB 등) | 기준선 봉인본 → Parquet 보관 → `00_auto_trade` legacy 이동 → 원본 제거 | 잔여 전량(크기 미측정) | 100%(C100-10·11) |

- **목표**: `data/` 레거시 86GB → LG1~LG3 뒤 약 8.5GB(추정) → LG7 뒤 Arm A 로컬 원본 0(보관 계층 Parquet만). 레포의 data/ 밖 약 17GB(LG4·LG5) · 저장소 밖 ≥ 55GB(LG6)는 별도.
- 감축 뒤 재발 방지는 §3-2~§3-7이 맡는다. Arm A 라이브는 영구 정지이므로(D-36) Arm A 저장소 증가는 0이어야 한다(C10-02).

### §3-10. 시장 자료 계약

- 무료 공개 소스가 코어다(Binance Spot/Futures public, Kraken public 아카이브, BLS/Fed/BEA/SEC/CFTC 달력). 유료는 optional enrichment.
- **과거 검증 capability tier**: `H1_CORE_HISTORY` = OHLCV·mark 1m 아카이브·지도/레벨/시나리오 장기 이력 · `H2_DERIVATIVES_HISTORY` = aggTrades/OI/funding의 실제 coverage 구간만 · `H3_MICROSTRUCTURE` = L2/OFI/queue/fill realism의 보존된 recent tape + forward shadow. Recipe는 required/optional capability와 유효 시작일을 선언한다. 과거에 없던 L2/OI를 0 또는 미래자료로 복원하지 않는다. **M1 판정 대상 = H1 tier mask의 `policy_fingerprint`**(SemanticFingerprint − latency_model_version). full-tier 정책은 M1 PASS를 승계하지 않고 자기 forward 창을 선언한다(S-07).
- **봉 SSOT**: 1m·3m·5m·15m·30m·1h·4h·1d·1w 원천/파생, MO1 = D1 재집계. 구간은 **반개구간 `[open_time, open_time+interval)`**, 라벨 = open_time. Kraken에 native가 없는 TF는 결정적 리샘플. 확정/잠정·late correction(`BarRevised`)을 명시한다. `empty_interval_semantics`: Kraken 1m 결측 = NO_TRADE, Binance kline 결측 = GAP. TF별로 map이 소비할 `series_id`를 config에 하나만 선언한다(native 우선).
- 시간 4축(source_event_time·received_at·available_at·decision_at)을 섞지 않는다(§5-3).

---

## §4. 프로세스 모델

### §4-1. 프로세스

| 프로세스 | 내용 | 상주 |
|---|---|---|
| `crypto-runtime`(feature `live`) | 단일 프로세스. tokio는 live IO에만: 공개 WS/REST 수신 → ingest_seq → **Tape write-ahead** → `Kernel::step`(단일 스레드, §5-5 순서) → 원장 태스크(P0~P3 레인) → projection → 체크포인트. backpressure 우선순위 P0 순번 복구·호가 무결·체결/캠페인 안전 > P1 체결·호가·확정봉·OI/펀딩 > P2 교차 venue·TEXT > P3 화면 투영·정비. **supervisor**: 워커 반복 예외 → 보호 전용 모드(신규 위험 0·보호·청산·알림 유지), 영구 정지 없음(T39). 프로세스 사망 → 마지막 체크포인트에서 같은 `protection.rs`로 보호 전용 커널 기동 | 24/7(기술 측정·안전·복구·저장·패키지 핀 검증 및 기동 권한, D-40. M1 독립) |
| `crypto-runtime` 비상주 서브커맨드 | `replay` · `tape build` · `lake {ingest,seal,compact,verify}` · `archive seal` · `holdout {open,freeze,declare-forward,list}` · `schema check` · `gc {--dry-run \| --apply <plan>}` · `perf <case>` · `maintain --plan`. CLI 파서 = clap(derive, 2026-09-24 채택 — 대표님 의존 승인 OWN-F, 서브커맨드 증가로 수작업 파서 대신). 코드에 PLAN ID를 쓰지 않는다 | one-shot |
| `crypto-surface` | Axum read model(readmodel 세대 파일) + WS 델타 + why-not + provenance + **`ui/desk/dist` 정적 서빙**. 계산 재생산 없음. 원장·store 미접근. 명령 경계 = `operator_command` 1개 | 24/7, 별도 프로세스 |
| `ui/desk` | **Svelte 5 + Vite + TypeScript(pnpm)** 정적 앱. 데이터는 surface HTTP/WS만. 화면 구성·모션(글자 모션·로딩창·앱 실행창·위젯 박스·팝업, stockbot 대시보드·rewampui 참고) = UI 화면구성 기능명세서 소관. **Python 화면 서버 0** | 빌드 산출물(dist) |
| Python one-shot | `crypto_etl`(원천 다운로드·staging·매니페스트·holdout seed·catalog·legacy export) · `crypto_research`(`crypto-runtime replay` subprocess 조율·절제·통계·리포트) · `crypto_models`(보정·walk-forward·artifact) · `crypto_semantic`(TEXT 분류, enum만) · `crypto_contracts`(정준 인코딩·고정소수·레지스트리·`operator_command`, stdlib만) — 입력 매니페스트 → 산출 + lineage → 종료 | 비상주 |
| LLM 분류 | runtime이 TEXT 사건 수신 시 `python -m crypto_semantic classify --input <manifest> --out <outbox>`를 동시성 1~2, timeout `llm.timeout_s`로 실행 → outbox → Rust가 스키마·enum·인용 hash 재검증 → `EventEnvelope(TEXT_CLASSIFICATION, C_MODELLED, available_at = 수신 ClockTick)`로 Tape 기록. 재생은 기록을 재사용하고 LLM을 재호출하지 않는다. 폴백 의미 = STRATEGY §19 | runtime 자식 |
| 현행 Arm A 봇 | **라이브 영구 정지**(D-36). `./ctl bot *`로만 제어(승인 필요). 데스크 :9103은 orca 제어면 소유(v3 데스크 대체 = PLAN I35) | 정지 |

**상주 history 준비 경계(2026-10-05, 부분 구현).** `Kernel::create_owned`는 `OwnedSymbolSource`의 확정 seed를 소유하며 이후 admitted M1을 기존 집계·판단 경로에 전달한다. `MapStream`은 같은 생산자 수식·ZoneBook에 새 TF 마감을 증분 반영하고 빈 cut에서도 만료를 처리한다. 미래 입력·역순·이전 마감 교정은 거부하며 교정/이력 원점 변경은 명시 재구성이 필요하다. 새 구간의 nonzero source revision은 허용하고 TF별 source identity는 유지한다. history 오류는 해당 owner에 latch한다. MapStream 오류 시 소유 파생 RAM은 해제하되 caller가 보유한 이전 불변 `PitFacts`는 보존한다(시장 원본·거래 증거 삭제 아님). 현재 자원 한계는 호출자가 지정하며 장기 rebase·실측 예산·실제 live caller·seed/복구·context/authority·R9 조립은 후속이다. 증거 = `pipeline/results/session_20261005_incremental_history.md`.

**현재-cut 지도 revision 보존(2026-10-08).** 상주 `DriverHistory::prepare`는 이전 불변 facts를 해제한 뒤 `apply_closed_current`로 다음 확정 입력을 반영한다. 초기 seed와 이후 cut 모두 각 원래 생산 batch 사이에서 현재 revision suffix만 유지한다. 기존 `apply_closed`는 누적 이력을 유지한다. revision 신원은 보존 vector 길이가 아니라 마지막 절대 번호의 checked successor다. 같은 cut의 geometry·touch·reaction·held 상태와 mutable cursor, 캠페인/시나리오의 별도 pin은 바꾸지 않는다. 이미 발급한 `PitFacts`는 COW로 보존한다. snapshot lineage encoding2는 revision0부터의 누적 이력, encoding3은 원래 절대 번호를 가진 연속 suffix이며 번호 간격·overflow·버전/원점 불일치를 거절한다. 전체 역사 조회를 제공하는 borrowed `MapReplay` 복원은 encoding3을 허용하지 않는다. 원래 seed/Tape/과거 CP는 원본 증거로 보존하며 원본 파일 제거 권한을 이 메모리 정리에서 얻지 않는다. source bar/ATR/cursor·살아 있는 pivot/zone의 장기 보존과 전체 owner/RSS plateau는 별도 인수다. 실제 적용·계측·복구 비교의 범위는 `pipeline/results/session_20261008_framework_recovery.md`를 따른다.

실제 execution daemon(credential 보유)은 만들지 않는다. `crypto-shadow`는 runtime 내부 상태기계다.

**분봉 소비자의 집계 범위(2026-10-08).** `TriggerSeries`와 비용용 `FiveMinuteBars`는 같은 `BarAggregator`의 intraday 범위(M5/M15)를 쓴다. 완전한M15 구간만 메모리 봉인하고 누락 구간은 늦은 source 복구를 위해 유지한다. 봉인된 구간의 수정/중복은 거절한다. 판단용6일 feed와 비용용64개M5 보존은 각각의 owner가 소유한다. 지도/BarBook의 전체 시간대 집계는기존D1/W1/MO1 봉인 규칙을 따른다. full snapshot v1과intraday v2를 구분하며 full reader는v2를 거절한다. intraday 소비자의 옛v1은 그대로 복원한 뒤 다음 입력에서 한 번 범위를 줄인다. 원본 파일 삭제·기간상한 상향·매매 임계값 변경을 이 메모리 정리에 포함하지 않는다. 검증·계측 범위는 같은 복구 결과 문서를 따른다.

### §4-2. 정비 태스크 (runtime 내부, P3 레인, 결정 루프와 독립 스케줄)

**복구 중단 경계(2026-10-08, 부분 인수).** 상주 cold assembly는 기존5초 stop-file 간격의 호출자 소유 probe를 원본/체크포인트/packed/basis read와 owner·Tape/WAL 경계에 전달한다. 같은 probe는 게시 이력의 manifest 항목·파일·Parquet batch/행·완료 staging job/Arrow 행 경계와 해시/Arrow 물리 읽기에도 전달한다. 별도 watcher/daemon·전역 취소 상태는 없다. 제어 객체는 snapshot identity에 직렬화하지 않는다. 중단은 인증을 통과시킨 것과 다르며 후보를 전부 폐기한다. WAL에서 이미 완료된 cut은 원장에 남고 다음 cold recovery가 원래 pointer/Tape/chain으로 대사한다. 완성된 basis/게시 proof에는 probe를 남기지 않아 정상 종료의 마지막 CP 게시나 이후 proof 조회를 후발 stop으로 무효화하지 않는다. 기존 hash/EOF·holdout·row/file/job/byte 예산을 유지한다. 단일 OS IO/owner 동기 계산/fresh seed·Parquet 또는 manifest JSON decode의 절대 종료 지연은 별도 실측 인수이며, fixture 통과를120초 운영 보장으로 대신하지 않는다. 실행 범위·남은 경계는 `pipeline/results/session_20261008_framework_recovery.md`를 따른다.

Tape 최초 writer 조립의 IPC 읽기·닫힌 원본 SHA·봉인 Parquet SHA/batch/행과, 재개 시 원래 Tape 범위/lineage 판독·증가한 Tape의 저장 buffer prefix 대사에도 같은 probe를 전달한다. IO decoder가 중단을 torn tail/짧은 정상 EOF로 바꾸지 못하도록 해당 reader의 거절을 고정한다. 저장 buffer 대사는 저장된 마지막 순번까지만 읽고 모든 행 오류를 확인하며, 아홉 row-family와 시장 복구 owner는 모든 fallible 준비와 마지막 probe가 성공한 후 함께 채택한다. 정상 조립된 TapeWriter에는 startup probe를 보관하지 않는다. 파일 목록/catalog 탐색·최초 저장 census와 단일 OS IO의 선점은 이 경계의 보장이 아니다.

| 태스크 | 주기·창 | 동작 | 멱등 키 | 실패 시 |
|---|---|---|---|---|
| Tape 봉인 | 매시 마감 +2분 | §3-6 ②~⑦(.arrows → 레이크 Parquet) | (tape, hour, input_gen) | 원본 .arrows 유지 + 경보 |
| 레이크 compaction·롤업 | 하루 1회 정비 창(1H 마감 뒤) · W1 이상 즉시 | 8MB 미만 병합, 일 → 월·연, ZSTD 재압축, 롤업 생성 | (stream, partition, input_gen) | 재실행 수렴 |
| 보존 집행·보관 | 같음 | §3-5 클래스별 기간 경과 동작, §3-6 파이프라인 | job_id | 원본 유지 |
| 원장 WAL | 1H 마감 직후 | `wal_checkpoint(TRUNCATE)` 1회를 **busy_timeout 0으로 시도**(TRUNCATE는 대기 중 새 writer를 막으므로 P0 commit을 늦추지 않게, SQLITE_BUSY면 연속 실패로 집계 — sqlite.org c3ref/wal_checkpoint_v2). **WAL > 64MiB = 경보**(정상 WAL ≈ 4MB = wal_autocheckpoint 1000쪽; 64MiB 초과는 checkpoint starvation 신호, sqlite.org/wal.html) · WAL > 256MB ∨ 체크포인트 연속 실패 > 10분 → `STORAGE=DEGRADED` | — | 경보 |
| 원장 회전 | 회전 조건 충족 시 UTC 월 경계 | Checkpoint → `SegmentOpened{prev_sha256, carry_checkpoint_digest}` → 구 세그먼트 `SegmentSealed` → §3-6 | `SegmentSealed` 존재 | 재실행 |
| 체크포인트 | 1H 마감 · 캠페인 수명 전이 · 정상 종료 | 원장 트랜잭션 밖에서 쓰고 fsync, 원장에 포인터 1행 | sha256 | 경보(> 8MB) |
| 재생 run 회수 | `crypto-runtime replay` 시작 시 + 하루 1회 | lease 만료 run = manifest·chain·오류 요약만 남기고 회수 | runkey | — |
| 디스크 census·워터마크 | C: 여유 30초 · 구역 바이트 5분(§3-7 근거) | §3-7 | — | census 실패 = W1 취급 |
| 경보 | 상시 | W1 이상 진입 · 정비 연속 실패 2회 · 체크포인트 > 8MB · 원장 행 16KB 초과 거부 → 텔레그램 | — | — |

정비는 P0 쓰기를 막지 않는다(T117). 정비가 결정 step 지연 예산을 넘기면 양보한다.

### §4-3. 운영자 명령(kill) 경로 (부록 S-11)

| 항목 | 계약 |
|---|---|
| 단일 함수 | `operator_command(mode ∈ {KILL_ENTRIES, KILL_FLATTEN, KILL_CLEAR}, reason, source)` — `python/src/crypto_contracts/operator_inbox.py`(stdlib sqlite3만). 스키마 = `rust/crypto-domain/schemas/control/operator_command.v1.json`. inbox가 없으면 만든다 |
| inbox 테이블 | `operator_command(seq INTEGER PRIMARY KEY AUTOINCREMENT, nonce TEXT UNIQUE, command TEXT CHECK(command IN ('KILL_ENTRIES','KILL_FLATTEN','KILL_CLEAR')), reason TEXT NOT NULL, requested_by TEXT, requested_at_us INTEGER)` |
| 호출자 허용목록 | Arm A `storage.kill.trip_manual`(Arm A 저장소 기록 뒤 KILL_FLATTEN, `kill-manual --entries-only`면 KILL_ENTRIES — 전량청산 래치가 걸린 동안의 진입전용 요청은 거부) · `storage.kill.clear_manual`(KILL_CLEAR) · v3 surface 텔레그램(subprocess) · P7 CLI. inbox 파일을 직접 여는 코드 0(`python/tests/test_operator_inbox_single_writer.py`) |
| 적용 | runtime `control`이 inbox를 RO로 읽어 seq 순으로 `AuthorityChanged{inbox_seq}`(멱등)를 원장에 기록. epoch 증가는 여기서만 |
| 실패 | inbox 기록 실패 → CLI exit ≠ 0, 텔레그램은 실패 회신. `./ctl bot status`는 Arm A epoch와 v3 AuthorityState를 나란히 표시하고 불일치면 경보 |
| 정본 명령 문구 | AGENTS §1 `kill-manual/kill-clear`는 P7까지 유효. 문구 변경은 대표님 지시로만 |

명령 없는 첫 설치는 `./ctl bot prepare-inbox --backend native`에서 같은 Python connection owner의 `initialize_operator_inbox`를 호출해 빈 두 테이블만 준비한다. 기존 파일은 덮지 않으며 dry-run은 파일을 만들지 않는다. 이 절차는 명령 수신증·epoch/킬 변경·registry 활성화·원래 cursor/history 복구가 아니며, runtime은 기존 durable cursor가 실제 inbox에 있는지 계속 검사한다. start/keepalive에서 누락 파일을 자동 재생성하지 않는다.

### §4-4. 인터프리터 역할

| 인터프리터 | 역할 | 금지 |
|---|---|---|
| `.venv-win` | Arm A 봇·ctl · golden 생성기 실행(읽기 전용 사용) | 설치·변경 0(동결), `maturin develop` 금지 |
| `python/.venv`(uv, `==3.12.*`, 3.12.10) | v3 오프라인 전부 + `maturin develop` | Arm A 경로 import |
| 전역 Python312 | 사용 안 함(잠금 없음) | — |

---

## §5. 결정론 (유일 정본: 부록 S-03이 Rust 설계 §3-5·§3-7·§3-8·§3-9를 여기로 확정)

### §5-1. 수치 타입

| 타입 | Rust | 스케일 | 용도 | Arrow/레이크 |
|---|---|---|---|---|
| 가격 | `Px(i64)` | 1e-8 quote | 호가·손절·구역·지정가 | Int64 `*_e8` |
| 수량 | `Qty(i64)` | 1e-8 base | 주문·레이어 수량 | Int64 `*_e8` |
| 거래량·집계 | `Vol(i128)` | 1e-8 base | 봉 거래량·OI 명목 | Decimal128(38,8) |
| 금액 | `Money(i128)` | **1e-16 quote** | 명목·PnL·수수료·R_cash(px_e8 × qty_e8 정확 곱) | 원장 = 정준 JSON 문자열 |
| 비율 | `Rate(i64)` | 1e-8 | r_fraction·배수·단계 비율·수수료율·펀딩률·mmr | Int64 `*_e8` |
| 시각 | `Ts(i64)`·`Dur(i64)` | µs UTC | 4축 전부 | `Timestamp(Microsecond,"UTC")` |
| 통계 | `f64` | — | ATR·EMA·VP·ER·z·evidence_score | Float64 `*_f64`(연구 산출만) |

틱·스텝 수 newtype은 두지 않는다(tickSize가 시기·venue마다 바뀜). 양자화는 `CapitalGrant/OrderIntent` 경계 한 곳에서만 한다.

### §5-2. 경계 변환·반올림

| 값 | 규칙 |
|---|---|
| 매수/매도 진입 지정가 | `floor_to_tick` / `ceil_to_tick`(post-only 쪽) |
| 손절·비상선 | 바깥쪽: 롱 floor, 숏 ceil(`stop_outward`) |
| 익절 지정가·여지 게이트 목표가 | 진입 쪽(롱 floor, 숏 ceil) |
| `ZoneView` lo / hi · ε·버퍼 | lo floor / hi ceil · ceil |
| 수량 | 정렬된 스톱으로 재계산 → `floor_qty`. 올림 금지. 최소 미달 = DENY |
| float 기원 수량(연구·golden 입력) | `quantize_from_f64_snap`(Arm A `_STEP_SNAP_FRACTION = 1e-9` 의미, golden 고정). 커널 정수 경로에는 snap 없음 |
| no-retreat | 정렬된 정수 Px 비교 + revision CAS |
| 수수료·펀딩 | 지불 ceil, 수취 floor. 슬리피지는 불리한 방향 |
| stat → 해시 입력 | `(x*1e8).round_ties_even()` |
| e8 정수 → f64 | 정확 반올림(\|n\| < 2^53은 `(n as f64)/1e8`, 그 이상은 i128 정확 나눗셈) |
| 원천 문자열 → e8 | Decimal 파싱 → 정수(float 경유 금지) |
| 공식 과거 규격 부재 | aggTrades 가격 해상도로 추정, `B_RECONSTRUCTED` |

### §5-3. 시간 헌장

| 규칙 | 내용 |
|---|---|
| 단위 | 모든 시각 = i64 epoch µs UTC. **Int64 시각 열은 로더가 거부**. tz 문자열은 "UTC"·"+00:00"만 허용·정규화 |
| 라벨 의미 | 레지스트리 필드 `label_semantics ∈ {START, END, INSTANT}` 필수. Kraken OHLCVT = START·초, Binance kline openTime = START·ms |
| available_at | 역사: `open + interval + publish_lag(venue, stream)`(lag는 매니페스트 기록, 모형 버전은 fingerprint). 라이브: `received_at`. 불변식 `available_at ≥ open + interval`. Binance closeTime(open+interval−1ms)을 available_at으로 쓰지 않는다 |
| decision_at | barrier가 닫힌 시각. 커널 안 시간 비교(TTL·만료·시간 상자)는 전부 이 값 기준, wall clock 0 |
| wall clock | `crypto-runtime::live::clock`·`perf`에서만 읽는다 |
| 반례 | T01에 초↔ms 오해석 fixture(1726963200초를 ms로 읽으면 1970-01-20) |

### §5-4. 부동소수 허용 범위

통계 특징에서 `+ − × ÷ sqrt abs min max floor ceil round_ties_even`만 쓴다. 초월 함수·`mul_add`는 커널에서 금지(머신 간 비트 차이). 비교는 `total_cmp`, `==`는 clippy `float_cmp` deny. 가격·수량·금액·시각·해시 입력에는 f64를 쓰지 않는다.

### §5-5. 전순서 키 · barrier · step 적용 순서

| 항목 | 규칙 |
|---|---|
| Tape 전순서 키 | `(available_at_us, class_rank, tf_rank, symbol_rank, venue_rank, venue_seq, ingest_seq)`. class_rank = `AuthorityChanged < Capability < Bar(MO1>W1>D1>4H>1H>15m>5m>1m) < Mark < Book < Deriv < Text < ClockTick`. symbol_rank = BTC, ETH, SOL, XRP, BNB. 역사 아카이브에 seq가 없으면 null이고 앞 키로 유일성 보장(유일하지 않으면 적재 거부) |
| barrier | 1m 격자 경계 B마다 5심볼 확정봉이 모두 오거나 timeout τ(`step.barrier_timeout`, `# unverified initial`, I34 p99로 잠금)가 지나면 닫힌다. 미도착 심볼 = MISSING, 해당 카드 NOT_READY. `BarrierClosed{boundary, present_mask, closed_at}`를 Tape에 기록하고 재생은 기록을 그대로 소비 |
| **step 내 순서** | ① AuthorityChanged ② Capability ③ **보호 평가**(mark 1m, BTC 먼저) ④ 봉 적용(TF 높은 순 × symbol_rank) ⑤ 전 심볼 map ⑥ BTC 컨텍스트 ⑦ scenario(`CampaignView` = 직전 step 종료 상태) ⑧ SCR 재실행 ≤ 1(넘으면 `ORDER_AMBIGUOUS`) ⑨ campaign(내부: 관리 — 청산이 신규보다 먼저 → 승인·`allocate`) ⑩ shadow effect gate ⑪ 체인 갱신 |
| 보호 선행 이유 | 거래소 상주 stop은 봉 중간에 발동하므로 종가 기반 결정보다 먼저 평가해야 모형이 실거래와 같아진다 |
| E_rt 갱신 적용 | ⑨에서 S_close ratchet으로 생긴 새 E_rt는 **다음 1m 경계의 ③부터** 적용(지연 최대 1m, 보수적). 같은 경계에서 E_rt 관통과 종가 규칙이 동시에 나면 ③ 체결이 먼저이고 종가 규칙은 재고 0으로 no-op(T130) |
| 봉 사이 사건 | 1m 이하 트리거·top-N 호가·kill: `(available_at, ingest_seq)` 순서 |
| 늦게 온 봉 | 다음 barrier에서 `late=true`로 적용 |
| 라이브 소비 기록 | 커널 스레드가 dequeue 순서로 ingest_seq를 붙이고 **적용 전에 Tape에 기록**. Tape 쓰기 실패 → `CapabilityDegraded(TAPE)` → 신규 위험 0, 보호 유지 |

### §5-6. 정준 인코딩 · 해시

**판단 세션 구현 경계(2026-10-05).** `live::recorder::run::execute_decision_recorder`는 기존 IO/수신 루프와 단일 sequencer·`StoreRollupSink`를 공유한다. `DecisionInputs`는 실제 수신 확정 REST M1과 S1/S2/S3 mark를 caller 지정 수량/bytes/보존 한도 안에 보유한다. barrier 닫힘은 수신 루프의 실제 관측 시각이며 원본 receipt로 소급하지 않는다. 동일 봉 재전송은 no-op, 확인된 과거 봉 교정/상한 오류는 재구성 전까지 거부한다. 다음 샘플이 없어도 명시 grace 뒤 실제 수신 mark 극값만 확정하며, 늦은 R3가 기존 S4를 지우지 않는 의미 변경은 engine v47이다. `DecisionSession`은 exact cut을 같은 TapeWriter에 먼저 기록한 뒤 Kernel을 호출하고 성공 후 입력 소유권을 전진한다. 작은 cut은 기존 v1 바이트, 큰 cut은 ordered chunk+barrier/count/whole-content seal의 단일 append다. seal/순서/전체 기대 Tape 범위가 맞지 않으면 재생을 거부하며 chunk 사이 capture 행도 허용하지 않는다. 이 경계는 격리 Tape/SQLite 동치와 실패 거부까지 확인했으나, CLI bootstrap·고정 resident 신원·full-state+suffix 복구·감독/보호 지속·context/authority·R9·저장 봉인/정비·실측 자원 예산은 후속이다. 증거 = `pipeline/results/session_20261005_live_decision_session.md`.

- 정준 JSON 부분집합: 키 ASCII 사전순, 구분자 `,` `:`, 공백 없음, UTF-8. 값은 i64·문자열·bool·null·배열·객체만. i128 = `{"i128":"<10진>"}`, f64 비트(golden 전용) = `{"f64b":"<16 hex>"}`. float 발견 = 오류. **보관 행 인코딩 확장 `crypto.v3.archive.row.v1`**(§3-6 논리 해시 전용, 결정 identity 아님): 보관 대상 행의 f64 값 = `{"f64b":…}`, 바이너리 = `{"hex":"…"}`, 봉인 스키마(필드·타입·nullability)를 해시 입력 앞에 둔다(`crypto_domain::canonical`·`crypto_store::retention`). Python(`json.dumps(sort_keys=True, separators=(',',':'), ensure_ascii=False, allow_nan=False)` + float 선검사)과 Rust(`serde_json::Value` 순회, BTreeMap)가 교차 golden으로 바이트 동일.
- 해시 = `SHA-256(tag ‖ 0x00 ‖ bytes)`, tag 예 `crypto.v3.LevelZone.v1`. blake3는 Python 표준 라이브러리 밖이라 쓰지 않는다.
- `config_hash` = TOML 파일 바이트가 아니라 파싱 값의 섹션별 정준 해시(주석 변경 불변). **TOML float 금지**(정수 + 단위 접미 또는 10진 문자열 `"0.25"`). `config/v3/ops/`는 fingerprint 제외.
- 파일 sha256(무결성, 압축 버전에 따라 바뀜)과 `content_hash`·`tape_hash`(정준 행 인코딩, 결정 identity)를 분리한다.

### §5-7. 식별자와 해시 체인

| 식별자 | 정의 |
|---|---|
| SemanticFingerprint | engine_version · domain_schema_hash · map/lsm/trend/scenario policy versions · recipe_set_hash · campaign_policy_version · execution_model_version · cost_model_version · 섹션별 config_hash · calibration versions · numeric/time/ordering_contract_version · latency_model_version · capability_mask_hash · calibration_set_hash |
| policy_fingerprint | SemanticFingerprint − latency_model_version(M1 판정 대상, §3-10) |
| **RunKey** | replay의 기존 `RunKey::derive` = `H(tape_hash, fingerprint, package_set_hash, capability_mask_hash)`는 불변. resident는 `crypto.v3.ResidentRunIdentity.v1` domain의 고정 seed/M1 cut·CORE5 exact history/context·전체 정책·실제 loaded aux/registry/MMR·fingerprint로 식별한다. 미래 전체 Tape hash를 resident genesis에 요구하지 않는다. **release_bundle_id는 넣지 않는다** |
| ReleaseBundle | git tree hash · toolchain · Cargo.lock/uv.lock 해시 · schema 해시 · 바이너리/휠 체크섬 · 패키지 집합 · 데이터셋 매니페스트. RunManifest에 기록만 |
| **DecisionHash 체인** | `h_0 = H("crypto.v3.chain.genesis" ‖ RunKey)`, `h_n = H("crypto.v3.chain" ‖ h_{n-1} ‖ seq_n(u64 BE) ‖ H(canonical(transition_n)))`. 입력 = §6-1 durable 전이 전부(원장 순서). Checkpoint는 체인에서 빼고 체인 값만 저장 |
| 부분 체인 | 체크포인트마다 `(seq, h)`를 원장에 남기고, 불일치 시 이분 탐색으로 첫 분기 전이를 찾아 divergence axis로 기록 |
| bump 강제 | Golden Decision Tape에 `(RunKey, 기대 DecisionHash, fingerprint)`를 커밋. 출력이 바뀌었는데 fingerprint가 같으면 실패 |
| T38·T92 | 같은 RunKey 2회 · 재생 병렬 설정 · debug vs release에서 DecisionHash 동일 |

**I39 구현(2026-10-01, 재생 경로).** I39 도입 당시 의미 버전은 `crypto-runtime.kernel.v9`이며 I41 pin/entry 경계 변경은 `crypto-runtime.kernel.v10`, I42 국면/create 판단 소비 변경은 `crypto-runtime.kernel.v11`, pinned 수명/재가격 판단은 `crypto-runtime.kernel.v12`로 구분한다. `config_hashes`에 파싱된 MMR 조건, 주 거래소/사용 중인 Hyperliquid 레이크 seal, 심볼별 실제 history 시작점을 포함한다. Tape 창 밖 warm-up 변경도 다른 RunKey다. reader를 열기 전 source hash와 로딩 후 fingerprint를 대조하고, kernel-stage 종료 시 입력 fingerprint를 다시 대조한다. 전체 venue seal을 쓰므로 같은 venue의 무관한 입력 변경도 재사용을 거부할 수 있다(보수적 식별; 미래의 창별 manifest 개선은 별도).

Kernel-stage 출력은 `create_new`로 생성한다. 각 run의 header → day/campaign → summary → funnel 뒤 전체 명령의 `crypto.v3.kernel_replay.completed.v1` 봉인 레코드(manifest hash·레코드 수·원출력 chain hash)를 기록·동기화한다. `--resume`은 봉인·순서·내용 및 현재 기대 header의 engine/Tape/package/policy/capability/window/chunking 신원이 모두 맞을 때만 결과를 읽는다. 중단 출력의 이어 쓰기나 구 summary만의 재사용은 허용하지 않는다. 다른 입력은 새 output 경로를 사용하고 기존 증거는 보존한다. 격자 runner의 binary checksum은 파일 보존용 디렉터리 구분일 뿐 RunKey 입력이 아니다. 전체 패키지 본문 소비/registry는 I40~I43의 열린 계약이다. 검증 범위와 기존 golden 재동결 미실행은 `pipeline/results/session_20261001_i39_identity_pit.md`에 기록한다.

### §5-8. 난수

난수 0. 3-arm은 결정적 모형이고 `rand` 직접 의존을 제거한다. 확률 arm이 등록되면 그때만 키 기반 `u = SHA256(seed ‖ order_intent_hash ‖ attempt_no) → [0,1)`. `StdRng`·`thread_rng`·`rand::rng`·ChaCha 스트림 금지. DataFusion은 결정 경로 금지.

### §5-9. 병렬 · 패닉 · 격리

- 커널 step = 단일 스레드 동기 함수. 병렬은 run 단위로만(각 run 단일 스레드, 결과는 RunKey 순 병합). 공유 자본 run은 단일.
- reducer 호출은 심볼 단위 `catch_unwind`. 같은 event_id에서 3회 panic → `EventQuarantined{event_id, symbol, panic_hash}`. 격리 심볼은 scenario·campaign reducer만 동결하고 ③ 보호 평가·알림은 계속. 재생에서도 같은 격리가 재현되고 체인에 들어간다.
- 보호를 다른 스레드·task에서 돌리지 않는다(전순서 파괴). 같은 스레드 안에서 fault domain만 분리한다.
- `[profile.release] overflow-checks = true`. `panic = "abort"` 금지.
- 커널 패턴: `reduce(&State, &Input, &Policy) -> Result<Vec<DurableTransition>, E>`(순수) + `apply(&mut State, &DurableTransition)`(실패 없음). 복구 = 체크포인트 + apply, 재생 = reduce 다음 apply.

### §5-10. 핀 · 캐시 · 성능 예산

- **포지션 pin**: 캠페인 개시 시 map_revision·card revision·recipe versions·정책 버전·config_hash·release_bundle_id를 고정한다. 새 패키지 배포가 열린 캠페인을 자동 변경하지 않는다(explicit migration만). config_hash만 다르면 핀 config로 관리 계속, engine·schema·campaign_policy가 다르면 PROTECT_ONLY(STRATEGY §8 RISK-06·§6).
- **캐시 correctness**: key = 입력 revision·feature version·달력 revision·config_hash·engine version. TTL로 정확성을 주장하지 않는다. 원천 정정·백필은 DAG를 따라 무효화한다.
- **성능 예산**: 먼저 측정하고 잠근다. release 프로필로만, 봇 정지 창·동시 빌드 0, 워밍업 1 + 측정 5회, 중앙값·p95·max, 잠금값 = p95 × 1.5(`# unverified initial`) → `config/v3/ops/perf_budget.toml`. 지표 = 빌드 시간·target 크기 · 레이크 읽기/리샘플 행/s · 지도 5심볼×5년 시간·RSS · 단계별 step 지연 p50/95/99 · 재생 steps/s·RSS·write 바이트·run 원장 commit p99 · ingest lag·barrier 닫힘 지연·결정 지연·복구 시간·디스크/일. 근거 없는 지연 숫자를 정본에 박지 않는다.

---

## §6. 이벤트 소싱 · 체크포인트 · 복구

### §6-1. durable 전이 (전부 append-only)

`ShadowOrderSourceArchived`(P1, engine v39)은 finalize/campaign-close 제거 전 original WorkingOrder producer·economic approval/grant·최초 reservation release/현재 settlement·campaign full pin/card/기하/보호 근거·stage/native consumption cursor를 같은 원장에 보존한다. 원래 native state와 campaign-close tombstone을 구분하고 release/종료 이력을 바꾸지 않는다. checked source는 canonical digest·sealed intent·ownership·PIT·prefix/consumption을 생성/역직렬화에서 검사한다. 명시 committed seq의1행 reader와 기존 verified CAS를 쓰며 새 writer/무제한 terminal memory/매 틱 이력 scan은 없다. 원본 보존 구현이며 실제 인수는 해당 세션 증거를 따른다. 순수 producer 복원은 risk grant/active order 재게시 권한이 아니며 terminal/orphan/closed 실제 소비·보호전용 인계는 I43 후속, full-state/suffix는 I44다.

공통 `WriterSink`는16KiB 초과 본문을 기존 verified CAS에 먼저 externalize한 뒤 `ExternalPayloadRef`를 같은 원장에 append한다. HashChain은 동일한 wire reference를 사용해 pure 실행/writer/recovery의 대형 본문 해시 표현을 맞춘다. native snapshot/원본 보존의 인수는 실제 경제 기장/재개 권한이 아니다. 보호선 이력에는 이미 결정된 다음 분 rearm이 있을 수 있으므로 effective 시각을 시장 관측 시각으로 읽지 않는다. future line은 정확히 다음 분 경계·현재 보호선 일치만 허용하고 가격 관측/체결의 PIT 계약은 유지한다. 구현/실제 회귀 범위=`pipeline/results/session_20261002_i43_terminal_source.md`.

I43의 terminal 복구 조립은 원래 committed archive를 확인한 caller가 같은 run의 current retained campaign·최초 release/현재 settlement·누적 layer와 checked native suffix를 대조한다. 원래 producer 상태/prefix와 정확한 state knowledge barrier를 유지하며 terminal order의 미소비 receipt만 기존 `book_pending_native_fills`에 넘긴다. 조립 자체는 cash/예약/보호를 바꾸지 않고 기장은 정규 Kernel step의 동일 확정 경계를 사용한다. 최신 archive의 suffix0은 no-op, stale archive/현재 주문 충돌·closed/orphan는 명시 거부한다. 이 API는 full-state checkpoint 또는 genesis 재생의 자동 source 전달이 아니다. native 원본은 같은 RunKey를 포함하므로 이를 같은 실행의 시장 Tape 입력으로 재투입하지 않는다. I44/full-state·상주 전달과 closed/orphan 보호전용·기정산 보정은 후속, 실제 검증 범위=`pipeline/results/session_20261002_i43_terminal_restore.md`.

2026-10-03 retained-closed 보완(v40 초안)은 원래 종료와 entry pin을 그대로 둔 경제/보호 정합이다. 일치하는 release·누적 layer/consumed prefix·closure reason·retained protection state/book 없이 종료 주문을 되살리지 않는다. checked 추가 receipt는 같은 common booking에서 비용과 actual inventory를 정산하고 최신 source를 archive한 뒤 producer tick 없이 제거한다. closed 비용/실현 합계에는 새 delta만 append하며 current mark/공유 노출은 closed residual도 읽는다. 전략 관리/카드·예약은 재개하지 않고 같은 effect gate의 공통 보호/mandatory reduce로 정리한다. 이미 filled된 stop version의 다음 분 rearm은 현재 분 보호 평가 뒤 기록하여 역사 선을 다시 쓰지 않는다. orphan/full-state·자동 source 전달/기정산 보정은 계속 후속이며 기존 역사 funding guard를 유지한다. 현재 실제 동작 인수 전 초안이고 검증 커서=`pipeline/results/session_20261003_i43_closed_native.md`.

`FundingSettled`(P1, engine v38/참조 A·B0.30.0)는 최초 정산 선택과 당시 캠페인별 original pin·side·노출·notional/현금 금액을 같은 원장에 기록한다. 노출0도 postings=[]로 선택 근거를 남기며 mark 결손을 이후 가격으로 채우지 않는다. 기존 관측/가정 요율·경제 시각/receipt 구분·공식/last 가격 우선순위·지급 올림/수취 내림은 유지한다. FundingEntry는 실제 선택 source_id·mark·inventory를 함께 보존한다. 메모리에는 CORE symbol당 최신 source 하나만 두며 과거 원본은 기존 W0~W5·GB 상한/보존 계약의 append-only 원장에 귀속한다. 새 writer/저장 폴더·틱별 전체 이력 snapshot은 없다. source digest는 retained reader가 제공한 사실의 신원이며 제공하지 않은 vendor EventId/last receipt timestamp를 만들지 않는다. source는 생성·역직렬화 모두 PIT/가격·basis·digest 검증을 통과한다. 최초 선택의 실제 격리 인수 범위이며 correction/terminal-source/full-state 인수와 구분한다.

2026-10-02 12:32 KST 위 최초 선택/실제 SQL·genesis 복구와 관련13target 및 보완2target·clippy/manual safety 인수를 마감했다. engine v38은 판단/원장 의미 버전이며 과거174자산을 보존하고 참조2개 불변 버전의 source/IR/manifest를 추가했다. funding correction·terminal-source/full-state/상주·정상 신규 거래는 계속 후속이다. 증거=`pipeline/results/session_20261002_i43_funding_source.md`.

`PackageActivation`(P0 명령 receipt) · `PackageEvaluated`(P2 국면/create·pinned lifecycle·recipe setup/단계 평가·pin/원자별 시간 근거; 매매 action 아님) · `MapRevision` · `LevelEvent` · `TrendRevision` · `BarRevised` · `ScenarioCreated/Revised/Promoted/Invalidated/Expired/Replaced` · `TriggerObserved` · `EntryIntent` · `CapitalReserved/Released` · `OrderIntent` · `ShadowOrderCreated/Amended/Canceled` · `FillObserved` · `ProtectionArmed/Moved` · **`ProtectionTriggered`** · **`ProtectionSourceChanged`** · `ManageIntent` · `CampaignOpened/Closed` · `CapabilityDegraded/Recovered`(STORAGE·TAPE 포함) · **`AuthorityChanged`** · **`EventQuarantined`** · `HumanOverride` · **`RetentionApplied`** · `Checkpoint`(포인터) · (회전 도입 시) `SegmentOpened/Sealed`. `BarrierClosed`는 원장이 아니라 Tape에 기록한다. read model은 캐시이고 authoritative history는 원장이다.

I42 후속 단계 소비의 의미 버전은 engine v13·참조 A/B 0.5.0이다. `crypto.v3.package_entry.v1`은 원래 full pin·card/revision·recipe/stage·common TriggerEvent·setup/조건/program 평가·execution_ready를 보존한다. recipe feed AND setup AND owner-bound when의 적격과 전체 실행 준비를 분리한다. 현재 지원하는 common hit/CONFIRMATION source와 actual LSM row의 setup 증거만 허용하며 근거 결손/비지원은 Unknown이다. 조건 소비는 기존 intent 소비가 일어난 뒤에만 append하고 reset은 새 epoch 키를 만들며 이전 기록을 지우지 않는다. actual writer의 작은 receipt roundtrip은 격리 검증했고 warm-history Kernel→entry/fill/manage 및 큰 trace/CAS·조건 cursor 전체 복구는 남는다. 미연결 신규 증가 차단을 유지하며 기존 위험 감소·보호 경로를 대체하지 않는다.

패키지 수명 평가의 `PackageReviewRecord`는 원래 full pin·card/revision·map revision·시간·invalidate 프로그램·limits/room·보류/latch를 기록한다. `RevisionCause::PackageEvaluation`은 record의 canonical digest와 시각을 참조한다. 참인 미체결 카드만 terminal Invalidated로 전이하며 체결 카드는 기하·핀·보호/감축 경로를 유지한다. 미확인은 신규 BUILD를 허용하지 않고, 이미 참인 invalidate latch는 자동 해제하지 않는다. 유효 기간은 다음 scenario close와 predicate expiry 중 이른 시각이다. entry 허용은 패키지 수명 평가의 결과이며 common qualification·capability·risk/kill 승인 또는 프로그램 연결 완료를 대체하지 않는다. 현재 entry/manage unbound gate는 유지한다. 전체 writer E2E·큰 trace의 16KB/CAS 인수는 남음(`pipeline/results/session_20261001_i42_card_lifecycle.md`).

### §6-2. 원장 쓰기

| 항목 | 규칙 |
|---|---|
| writer | 단일 원장 태스크(lockfile pid·boot_id + `BEGIN EXCLUSIVE`), step당 트랜잭션 1개, 체인 해시 기록 |
| 우선순위 레인 | **P0** = Protection·Exit·OrderIntent·PackageActivation · **P1** = Fill·Order·FundingSettled · **P2** = Card·Level·Scenario revision·PackageEvaluated · **P3** = 체크포인트 포인터·능력 사건·`RetentionApplied`. P0는 대기열 맨 앞 |
| 행 | 페이로드 ≤ 16KB. 초과 = content-addressed 파일 + digest 행(거부 시 경보) |
| 활성 상태 | 활성 카드·캠페인·예약은 update-in-place 테이블 없이 메모리 projection(freelist ≈ 0) |
| PRAGMA(생성 시) | `journal_mode=WAL, synchronous=FULL, auto_vacuum=NONE, wal_autocheckpoint=1000, journal_size_limit=67108864` — auto_vacuum은 SQLite 기본 NONE(순수 append 원장에는 비는 페이지가 없어 INCREMENTAL은 포인터맵 쓰기만 늘고 "can actually make fragmentation worse", sqlite.org/pragma.html), synchronous=FULL = WAL에서 전원 차단 뒤에도 커밋 유지(NORMAL은 롤백 가능) |
| 파일 재작성 | `VACUUM INTO`만 |
| 보호 평가 | commit 지연 동안 기존 stop이 유효. write-ahead 지연 시 `ProtectionState=degraded` 표시 |

### §6-3. 권한 부팅 규칙 (부록 S-11)

1. genesis AuthorityState = `KILL_ENTRIES{epoch 1, reason "genesis"}`. Arm A 래치 reason은 기록만 한다.
2. 이후 상태는 체크포인트에서 복원한다.
3. inbox 행 중 `requested_at ≥ genesis_at`인 것만 seq 순서로 적용한다(v3 생성 전 kill-clear는 v3 가동 동의가 아니다).
4. inbox가 없거나 판독 불가 → 현재 mode가 CLEAR이면 `KILL_ENTRIES{reason "inbox_unreadable"}` + 알림. KILL_FLATTEN을 자동으로 푸는 경로 0.
5. 신규 위험은 inbox `KILL_CLEAR` 행(대표님)이 적용된 뒤에만 허용한다.
6. `FORBIDDEN_CONFIG_PREFIXES`(`manual_kill`·`thesis_invalidation`·`data_eligibility`·`liquidity_eligibility`·`duplicate_guard`) 키가 보이면 부팅 실패. 비핵심 심볼은 `enum Symbol`로 표현 불가, 봉투 적재 단계에서 거부(T45).

### §6-4. 복구

**2026-10-08 원본 전체 읽기 전용 복원과 COLD 종료 근거.** `PreparedResident::read_original`은 기존 genesis/원본 descriptor/seed/aux만 인증하며 누락 시 새 source 로딩으로 전환하지 않는다. 진단은 기존 ledger/Tape/archive writer의 공유 lease와 동일 owner 예산 안에서 원래 guarded recorder 복원을 호출하고, 시장 정합 이전의 sinkless 상태만 반환한다. 원본에서의 성공은 외부 COLD 사본 복원이나 실행 재개의 성공이 아니다. COLD publisher는 실제 native `CLOSED`/`Closed`·2h `DurationElapsed` 보고서를 요구하고, 그 보고서의 마지막 CP 파일/관측 시각·DecisionHash·경제 chain ordinal·확정 prefix를 현재 WAL-aware 원장 tail/CP에 대사한 뒤 목적지를 생성한다. 같은 RunKey·같은 chain이라도 마지막 CP가 바뀌면 예전 보고서를 거절한다. 미확정 queue·writer 오류·누락된 완료 근거·실행 창 밖 CP도 거절한다. SQL 대사는 native chain 재계산을 대신하지 않으며 전체 COLD 판독·시장 재동기화·운영 인수는 별도다.

**2026-10-08 원래 checkpoint의 물리 압축 계약.** 과거 단독 `CV3CP001`의 `CV3BP001` 사본은 원장에 고정된 원래 byte/hash/path를 바꾸지 않고 직접 존재하는 단독 basis 한 개와 inline 구간으로 동일 바이트를 복원한다. 원본이 존재하면 원본을 우선하고 원본 손상을 사본으로 숨기지 않는다. 사본·basis의 파일 인증과 복원된 원래 digest/길이, 모든 해독/owner 예산을 확인한다. physical basis의 사슬/순환은 금지한다. COLD inventory는 token basis와 physical basis까지 닫힌 파일 집합을 갖춘다. 압축 게시 명령은 기존 ledger lease·storage gate 안에서 사본만 추가하며 원본 제거 권한은 없다. 원본 retirement는 §3-6의24h 리더 유예·검증 수신증·SOR COLD 조건·승인과 dependency closure를 갖춘 정비만 수행한다. 최신48개 원장 pointer를 물리 파일명 변경이나 새 genesis로 바꾸지 않는다. 기존 원본을 retire한 뒤에는 이 reader를 포함한 binary가 필요하다. 보존 선택/회전·owner RAM plateau와 실제 운영 적용 범위는 복구 세션 결과에서 판정한다.

**2026-10-08 COLD 원본 관측과 SQLite 사본.** 정지 writer의 기존 lease 안에서 packed catalog·등록 사본·직접 basis를 원본 존재 여부와 무관하게 보존하고 catalog original identity를 실제 원장 pointer에 대사한다. native artifact digest와 COLD 파일 SHA를 구분한다. 원본 SQLite에 WAL이 있으면 WAL-aware `mode=ro` transaction으로 읽으며 `immutable=1`은 WAL 부재 원본과 완성된 standalone 사본에만 사용한다. 기존 SHM 부재·rollback journal·신원 변경은 복구/생성 없이 거절한다. 원본 DB/WAL fingerprint·물리 크기/owner·zone 예산을 확인하고 backup API로 새 standalone DB를 만든 뒤 전체 원장 행 비교·tail/CP 및 원본 불변을 대사한다. SHM은 임시 index여서 내용 해시를 거래 증거로 봉인하지 않는다. 원본 WAL/SHM을 새 DB 위에 복사하거나 원본에 checkpoint/SQL write를 하지 않는다. 보고서의 WAL pin은 원본 관측 근거이며 복제본 파일 목록은 실제 backup DB다. 이 사본 게시 계약은 native DecisionHash 재계산·전체 커널 cold restore·원본 제거·운영 권한 인수를 대신하지 않는다.

**2026-10-08 Desk의 생성 전 평가 증거.** 커널은 성공한 실제 scenario evaluation을 원래 심볼/sTF/cut·view/event·거절 geometry·package pin/평가 원자와 함께 마지막10 lane으로 보존한다. 각 lane은256행·JSON128KiB의 표시 예산이며 생략 수를 공개한다. view/가격 입력 부재, 실제 후보0, 거절, 과거 증거 부재를 구분한다. 인증 snapshot에서 복원하고 minute cut마다 원래 평가 시각을 갱신하지 않는다. 이 캐시·projection·Desk는 거래 판단/최종 신규 위험 승인 소유자가 아니다. 기존 WHYNOT22열과 새45열의 명시 호환 reader를 먼저 배포한다. 패키지 조건 통과와 실제 stage 가격·자본·위험·kill gate 통과를 분리한다.

**2026-10-08 보존 계획·경보 구현 경계.** `archive plan-checkpoints`는 원래 ledger lease에서 실제 pointer를 읽고, 최근48개(seq순)·현재 UTC일 포함30일의 일별 마지막(event time,seq순)·월별 마지막을 선택한다. 현재 달의 월 후보도 보수적으로 보호한다. 최근48개 논리 신원은 물리 사본 대체 후에도 유지하며 직접 basis·원래 seed/aux·최신/monthly 파일의 모든 alias를 함께 보호한다. 단일 `packed_catalog.v1.json`은 검증된 원래/물리/basis pointer와 최초 verification time을 보존한다(1MiB 초기 metadata 상한, 신원당 개별 JSON 파일 없음). copy receipt는 삭제 권한이 아니다. 이 읽기 전용 계획은24h grace·unregistered dependency·복구 원장 불변을 확인하나 native `RetentionApplied` P3 배선/실제 unlink/TTL/회전 완료를 뜻하지 않는다. 실제 checkpoint pointer commit 뒤 반환된 파일 bytes/hash만 health·resident report로 전달하며 기존8MB(storage binary 단위8MiB) 초과는 `SIZE_ALERT`다. 옛 projection의 크기 부재는 미관측이다. 경보 기준으로 저장 한도를 상향하거나 상태를 자르지 않는다.

**2026-10-08 정비 감사 소비 계약.** archive writer의 canonical `retention_log.jsonl`은 원래 공유 OS 잠금 안에서 bounded suffix로 읽는다(초기64KiB/행·8행/회, 초과 거부). 원래 `(line,start,end,sha256)` cursor와 record는 R11 `RetentionAudit`(ClockTick) 입력으로 기존 Tape/순번/PIT 검증을 통과하고, 커널은 `RetentionAuditFact{previous,record}`를 기존 P3 `RetentionApplied`로 기록한다. 적용 cursor는 고정 크기로 CP에 보존하되 P3 queue가 남은 상태를 durable ACK/CP 게시로 해석하지 않는다. 같은 pending 행 재조회는 새 lease를 소모하지 않고 내용 충돌은 실패 latch를 따른다. writer busy는 유보, 파일/anchor 손상은 Storage 저하이며 읽기 경로는 원본을 고치거나 제거하지 않는다. 옛 CP 부재 cursor는 origin이고 미사용 필드는 생략한다. 이미 소비한 prefix의 매초 재스캔이나 무한 job-id 집합은 추가하지 않는다. COLD inventory는 Tape 보관 여부와 별개로 감사 source와 기존 lock을 보존하며, 원장 P3가 있는데 source가 빠진 게시를 거부한다. 이 소비 경로는 retire 승인·grace·보호 dependency·지속 intent/완료 생산자·packed catalog closure나 실제 운영 인수를 대체하지 않는다. 구현/운영 검증 범위는 같은 복구 세션 결과가 소유한다.

**2026-10-08 체크포인트 원본 대체 생산자.** `archive retire-checkpoints --approved-plan <digest>`는 정지한 원장 writer lease와 기존 archive writer lease 안에서 승인된 계획·RunKey·원장 prefix·검증된 사본과 직접 basis를 재확인한다. 정책 b의 SOR 분류는 월 보관 대상의 행 단위 표현이며, 이 별도 경로는 현재·월 SOR·seed/aux·모든 basis와 그 alias를 제외한 DERIVED 원본만 대상으로 한다. 첫 `CheckpointRetirementPrepared` 행에 승인 파일 집합 전체를 한 번 기록하고 모든 대상의 준비 기록을 fsync한 뒤 파일 단위 제거와 `SourceRemoved`를 기록한다. 준비는 회수0B이며 원본 포인터/해시·catalog·원장 행은 바꾸지 않는다. 승인 전체 집합은 최대32개, 정비 journal은16MiB 초기 자원 한도이며 초과 시 거부하고 자르지 않는다. 원장이 진행돼도 승인 prefix와 현재 의존성이 보존됐으면 같은 집합만 재시도한다. 새 후보는 이전 승인에 합치지 않으며 새로 보호된 대상·다른 미완료 배치·원본/사본 손상은 거절한다. 원래 기록의 fsync는 P3 ACK가 아니므로 결과의 `native_p3_commit_verified`는 false이며, 이후 기존 R11→Tape→P3 소비가 별도로 증명해야 한다. 24h grace·명시 원본 제거 승인은 계속 필요하다. 이 명령의 구현은 일별 자동 정비/TTL·Tape 원본 제거·COLD 전체 복구·실제 운영 완료를 뜻하지 않는다.

**중단된 원본 대체의 취소.** `archive cancel-checkpoint-retirement --approved-plan <digest> --reason <text>`는 같은 두 writer lease와 원래 승인 prefix를 검증하고, 기존 journal에 전체 배치의 `CheckpointRetirementCancelled`를 기록한다. 새 unlink와 회수 byte는0이다. 전체 준비 뒤 이미 unlink된 파일의 완료 기록만 원본 packed/basis·준비 SHA 재검증으로 복원하며, 부분 준비 중의 파일 소실은 정상 효과로 추정하지 않는다. 준비 전 취소·전부 완료된 계획의 취소 재표기·취소 후 후속 효과는 허용하지 않는다. 멱등 재시도는 최초 사유를 반환한다. 같은 RunKey의 마지막 취소 cursor는 이후 계획 digest에 포함해 같은 파일 집합도 새 승인을 요구한다. 취소 이력이 없으면 필드를 생략하므로 기존 계획 신원은 보존된다. 사유512B는 초기 metadata 상한이며 초과/공백/제어문자는 거부한다. 기존 R11/Tape/P3 감사 소비·미확정 tail 복구만 재사용하며 취소 자체는 P3 ACK나 새 원본 제거 승인이 아니다.

**2026-10-08 체크포인트 저장 표현 보완.** `CV3CP002`는 같은 typed token stream을 기존 단독 `CV3CP001` 기준본의 인증된 구간 참조와 변경 구간 Arrow IPC/ZSTD로 기록한다. 기준본은 검증된 원장 checkpoint에서 선택하며 디렉터리 탐색/새 genesis로 대체하지 않는다. SHA-256·크기·상대 경로를 파일에 고정하고 참조 구간의 typed digest도 검사한다. 기준본은 반드시 단독 파일 1개여야 하며 참조 사슬/순환은 거절한다. 파일 전체 인증 전/후, 확장 token/text·frame/scalar/depth 예산, native owner/PIT/pin/ledger 검증은 그대로다. 두 고정폭 검색 인덱스의 합산 capacity는 resident의 별도 16MiB 초기 자원 상한 안에 둔다. 파일은 기존 fsync→immutable 게시→원장 pointer 경로에서만 확정한다. basis는 Z5에 이미 존재하는 필수 의존성이고 새 파일 쓰기 한도는 실제 Z5 잔여량을 넘지 않는다. COLD publisher/reader는 기준본까지 폐쇄된 파일 목록을 요구하며 누락/변조 시 원본 위치로 fallback하지 않는다. 보존 정비는 유지할 checkpoint의 기준본을 함께 보존해야 한다. 이 표현 변경은 history rebase/retention 완료나 월·장기 저장 plateau를 증명하지 않으며 native 판단 의미를 바꾸지 않는다. 구현·격리/운영 측정 범위는 `pipeline/results/session_20261008_framework_recovery.md`를 따른다.

**현재 구현 경계(2026-10-06, I44 진행):** 회계/재고·예약/grant/release·Campaign/DecisionState·registry artifact/세대/receipt·지도/LSM/시나리오·추세·trigger/집계·market 입력/소비·BTC·격리/funnel·owned BarBook/MapStream 및 borrowed MapReplay·auxiliary owner를 동일 완료 cut에서 복원한다. 카드/package pin·주문 소비 prefix·authority/inbox·trigger/spent·정산 hold·보호 takeover와 실패 latch를 보존한다. 신규 개시 없는 보호전용 재고에는 takeover owner를 요구하고, VerifiedFundingInterval은 원본 원장의 지정 physical fence 증명으로 검증한다. 모든 심볼을 먼저 준비한 뒤 적용하며 현재 capability는 계속 신규 위험을 제한한다. 원래 seed의 미마감 M1·보존 봉/미수집 구간·context 실제 행/coverage/미래 입력과 정책은 bounded chunk 식별값으로 결합한다. 선적재 미래 입력은 식별하되 PIT 커서는 cut까지 닫힌 prefix로 검사하며 HOT 전체를 매 checkpoint에 복사하지 않는다. 전체 native artifact는 고정 5열 typed Arrow IPC/ZSTD bounded frame으로 직접 저장하고 fsync 후 content-addressed 게시하며 기존 파일을 덮어쓰지 않는다. decode 전과 같은 handle의 decode 후 전체 파일 hash를 검사하고 검증된 원본 physical checkpoint pointer에 재결합한다. 임의 decoded DTO는 복원 handle을 만들 수 없다. revision lineage v2의 공통 prefix+tail은 정확한 float bits·이력 축소·재정렬을 lossless 보존한다. 중첩 용량 상한은 압축된 개수가 아니라 전체 native 확장 이력을 합산한다. 같은 1,120일 BTC/ETH rich fixture는 기존 DTO/Kernel 해제 후 인증 full-file 복원·1,399개 native per-cut hash·최종 summary·lifecycle/원장 검증을 통과했다. 파일 396,603,648bytes는 이전 439,141,232bytes 대비 42,537,584bytes(9.6865%) 절감했다. debug/shared host 쓰기 82.5549402s·인증 읽기 158.1497455s·전체 시험 396.95s(이전 93.6108719s·178.3207944s·430.28s)는 관측값으로 runtime 성능 인수가 아니다. 단일 TapeWriter의 실제 append receipt/global prefix는 모든 capture·decision 행 및 reopen scan을 추적하며 기존 physical hash wire를 유지한다. 불확실한/torn 쓰기는 reopen 전 정상 ack를 거부하고 새 append cap은 과거 행을 소급 거부하지 않는다. core 위치는 enriched cut의 Kernel 적용 성공 뒤, session 위치는 input commit 성공 뒤 공개한다. streaming 원본 Tape physical seq/전체 prefix 검증과 full_state durable suffix 대사는 미확정 저우선순위 queue를 보존하며 writer를 연결하지 않는다. 작은 owned 350-cut suffix와 P0 부분 커밋 뒤 대기 펀딩 단일 flush 및 native/store/live/architecture 표적 검증을 통과했다. full_state는 physical 1부터 원본 prefix를 확인하며 archived prefix 조립은 별도다. 기존 recovery API는 genesis 재생이고 record --run은 capture-only다. resident 신원 조립의 후속 경계는 아래와 같다. 증거=`pipeline/results/session_20261005_checkpoint_owners.md`, `pipeline/results/session_20261005_campaign_checkpoint.md`, `pipeline/results/session_20261005_decision_checkpoint.md`, `pipeline/results/session_20261005_books_checkpoint.md`, `pipeline/results/session_20261005_input_checkpoint.md`, `pipeline/results/session_20261005_producer_checkpoint.md`, `pipeline/results/session_20261005_aux_checkpoint.md`, `pipeline/results/session_20261005_kernel_sections.md`, `pipeline/results/session_20261006_checkpoint_artifact.md`, `pipeline/results/session_20261006_checkpoint_compaction.md`.

**2026-10-06 resident genesis 조립 검증.** 기존 replay `RunKey::derive` 공식과 결과는 유지한다. resident는 별도 `crypto.v3.ResidentRunIdentity.v1` domain에서 고정 seed/M1 cut·CORE5 exact history/context·전체 정책·실제 로딩한 global auxiliary/registry/MMR·최종 fingerprint를 결합한다. 동일 기존 Kernel/ledger를 사용하며 pinned 입력 변경과 nonempty ledger의 fresh 생성은 거부한다. fresh authority는 KILL_ENTRIES이고 복구는 sinkless다. 실제 TempDir Tape/SQLite/full artifact의 3개 cut과 다음 cut 일치, seed 이후 lake append 및 늦은 revision-zero 행의 PIT/identity 유지, FINAL_LOCK 읽기 거부를 검증했다. resident bootstrap/seed loading·기존 kernel reuse·architecture/identity 표적 시험, live clippy와 safety 검사도 통과했다. descriptor는 신원 검증과 파일 게시 API이며 원래 운영 artifact의 영속 확보를 증명하지 않는다. `record --run`은 capture-only다. original artifacts availability·checked input/session/core cursor 복원·WAL 대사·writer lease/authority·live context/R9·archived prefix·Desk·상주 자원 인수는 남는다. 증거=`pipeline/results/session_20261006_resident_genesis.md`.

**2026-10-06 live owner와 공동 파일 경계.** `DecisionInputsSnapshot.v2`는 원래 seed/정책·M1 boundary·pending envelope/body·bar identity·열린/merged mark·retention 및 recovery_late_through를 보존한다. 기존 수신 루프는 preset stop 이후 session/core restart를 함께 준비한다. 두 owner의 시각·epoch/cursor 검증이 성공한 뒤 실제 startup 시각의 M1 floor까지 닫힌 Bar를 LATE로 표시한다. 따라서 순차 catch-up의 close==boundary도 소급 진입에 사용되지 않으며 이후 새 마감 봉은 정상 입력으로 돌아온다. 원래 pending body와 dedup digest는 변경하지 않고 결정 payload에서만 late를 산출한다. v1 input owner는 명시적 schema 불일치로 거부한다. 늦은 dequeue의 과거 receipt를 이미 소비한 입력으로 간주하지 않는다. `DecisionSessionSnapshot`은 실제 Tape position·cut 수·kernel ledger·core next ingest sequence에 결합하며 physical Tape seq와 ingest seq는 별개다. `RecorderCoreSnapshot.v2`는 native book revision/pending diff·요청 generation/발행 baseline·route epoch·전체 rollup/context·census/sequence/counter 및 단조 증가한 receipt/timer 관찰 시각을 보존한다. delayed poll이 원천별 마지막 시각을 덮어써도 더 이른 cutoff/restart는 거부한다. 중첩 owner는 그 관찰 시각 안에서 검증한다. `CapturedRecorderCheckpoint`는 실제 session/core borrow 아래 이 owner들을 Kernel sections와 같은 typed Arrow IPC/ZSTD 파일에 기록한다(`KernelStateCompanionFile.v1`; 기존 kernel-only 형식 유지). 기존 store의 byte/frame/token/text/depth 제한·동일 handle의 전후 파일 인증·fsync 후 immutable 게시를 사용하고 성공한 파일만 기존 ledger에 pointer로 기록한다. 파일 제한 실패는 pointer를 만들지 않으며 pointer 실패는 core/session을 차단한다. Native sequencer의 마지막 할당값은 공동 파일에 봉인한 증거이며 Tape 행 번호로 추정하지 않는다. 관찰 cutoff와 마지막 decision cut은 다를 수 있다. Reader는 세 owner의 cut/count/ledger/cursor·live 중첩 예산을 대조하고 입력을 한 번 준비한다. Prepared session은 cached immutable config/source binding도 확인한다. Kernel owner 예산·원래 source는 이후 기존 native Kernel restore가 검사한다. Companion suffix 복구는 기존 Kernel 알고리즘을 공유한다. 새 RecorderRecovery는 같은 인증 파일에서 owner를 준비하고 단일 Tape 순회의 post-checkpoint cut마다 pending 순번·전체 envelope·typed body를 대조한다. Bar의 late 값은 원래 native 준비 함수와 같은 boundary/fence 변환을 쓴다. 원래 checkpoint 이후의 restart가 기록한 추가 LATE는 보수적 metadata로 허용하되 checkpoint/boundary가 요구한 LATE 제거는 거부한다. 추가 LATE 자체를 실제 restart 시각이나 전체 시장 state의 독립 증명으로 취급하지 않는다. 일부 원장 행만 확정된 cut도 전체 native step이 실행됐다면 입력을 소비하고 미확정 queue를 보존한다. 미적용 WAL cut은 계보를 검증하되 소비·경제 효과로 승격하지 않는다. 누락·재등장·변조를 거부하며 EOF와 ledger tail 일치 이후에만 결과를 내보낸다. 원래 core/session은 checkpoint 상태로 보존하고 결과는 시장 정합 대기인 읽기 전용 조회만 제공한다. cut의 ingest 최댓값은 관측된 하한일 뿐 전체 dequeue cursor 복원 증거가 아니다. 미관측 mark/trade/OI/premium/context recurrence를 첫 timer로 정상 게시해서는 안 된다. 수신 루프 주입은 첫 평가 전 old book/request 무효화·새 epoch·실제 처리 aggTrade ID 다음 조회를 유지한다. 미반영 WAL의 후속 적용·시장 입력 재동기화·writer lease/authority 및 전체 상주 인수는 남으며 CLI는 capture-only다. 후속으로 첫 timer 이전 CORE5 mark/OI/premium/HL 열린 집계를 정확한 restart fence로 중단하고, 실제 trade ID·열린 거래량은 보존한 채 cutoff까지 연속 처리 전 timer 마감을 보류한다. 아직 수신하지 않은 심볼도 같은 경계를 적용한다. 확정 selector/mark·pending receipt/sequence·positioning half/cursor는 보존하며 작은 owner map의 준비를 모두 마친 뒤 적용한다. 즉시 JSON 복원·첫 timer 미발행·새 샘플/연속 ID의 실제 출력 및 기존 소급 증가 차단/보호 감축 시험을 통과했다. R9 후속은 실제 HTTP page의 fromId/ID·행수·요청/수신 시각과 포화 여부를 원래 frame에 대사한다. terminal short/empty query의 시작이 close+기존 grace에 도달해야 timer 마감을 허용하며, 늦은 receipt·페이지 예산 소진·만료 ID의 빈 응답은 완료로 읽지 않는다. Trade snapshot v3가 조회 증거와 실제 마지막 체결 시각을 보존한다. 실제 decoded backlog/지연/retention 경계·기존 경제 효과 시험이 통과했다. cold coordinator는 원래 checkpoint session binder를 소비하고 durable cut에 실제 사용된 pending만 제거한다. WAL scan cursor와 durable cursor를 분리해 WAL-only 입력의 순번·수신 시각·raw body를 보존하고, native commit과 같은 보존 경계만 전진시킨다. 부분 P1 commit의 미확정 queue는 그대로다. 서로 다른 suffix cut의 순번 재사용은 bounded interval 집합으로 거부하며 과거 미사용 번호는 허용한다. 실제 mixed durable/WAL·빈 suffix·부분 commit과 재인코딩한 중복 순번 시험을 통과했다. 이 pending snapshot은 시장 정합 대기인 진단 자료이며 실행 session이나 완전한 수신 high-water를 증명하지 않는다. 이어서 단일 TapeWriter의 기존 continuity/prefix scan에 영속 수신 순번 예약을 연결했다. raw 미저장 frame과 파생 mark/book/capability는 사용 전 같은 allocator에서 번호를 받는다. 범위 내 발급은 추가 쓰기 없이 진행하고 reopen은 예약 끝으로 이동해 미사용 번호를 재사용하지 않는다. 예약 실패·불확실한 쓰기는 할당/입력 적용을 차단한다. 0부터 연속 예약한 범위와 typed R11 metadata를 검증하며 decoder는 이를 완료 cut 사이에서만 허용하고 원래 global prefix에 포함한다. 실제 파일의 raw 미저장 입력→JSON core 복원→Store reopen→native cut, 미사용 범위 폐기 및 Arrow 쓰기 실패 검증이 통과했다. 후속으로 cold pass가 원본 WAL position을 bounded proof로 보존하고, 동일 Tape lock·전체 EOF prefix와 writer의 run/physical ledger tail/checkpoint pointer를 대사한 뒤 기존 WAL만 순차 적용한다. 재append·새 수신 순번 발급 없이 original cut을 정확히 비교하고 native step 성공 뒤 pending을 소비한다. 이미 적용된 partial cut은 반복하지 않으며 기존 queue는 다음 cut의 lane scheduling으로 정산한다. 오류는 객체를 소비해 fresh cold recovery를 요구하고, 성공 뒤 writer를 해제한 읽기 전용 시장 정합 대기를 유지한다. 실제 WAL-only/mixed/partial 파일의 전체 native 상태 일치·funding 중복 0·원본 Tape 보존·writer 변경/실패 거부와 재복구 검증을 통과했다. 후속으로 실제 적용한 cut의 봉·마크 identity를 입력 owner에 정합했다. Bar LATE는 원시 dedup에서만 정규화하고 동일 재전송·변경 충돌을 구분한다. Mark의 불변 슬롯·원래 receipt를 보존하며 raw sample 이력은 만들지 않고 별도 bounded closed proof를 snapshot v3에 봉인한다(v2 빈 proof 호환). 겹치는 열린 prefix는 기존 interruption으로 폐기하며 snapshot 복원에서도 그 겹침을 거부한다. 실제 durable/WAL 파일의 반영 시점·native retained identity 일치·원본 Tape 보존, 재전송 멱등·receipt 무갱신·malformed 복원 거부가 검증됐고 lib43/session37/input2·clippy·safety가 통과했다. Core/selector/R9와 실제 lake·staging 게시 identity 대사는 별도 후속이며 실행 session은 아직 반환하지 않는다. 후속으로 실제 lake·completed staging의 원본 게시 proof를 같은 StoreRollupSink의 buffer 이전에 연결했다. part는 같은 열린 handle의 bytes/SHA 및 bounded batch의 전체 logical hash·row 계약으로 인증하고 staging도 기존 digest/EOF/row 검증을 재사용한다. 요청 및 실제 decode extent의 홀드아웃 guard와 행/파일/job/byte budget을 적용한다. 수신 시각만 달라진 동일 봉·선택 마크·체결 집계는 원본을 보존하며 추가 저장을 생략하고, 값/출처/ID 충돌·원본 미확보는 Core latch로 observer 이전에 차단한다. cutoff는 원본 row availability이며 과거 게시 완료 시각의 증거가 아니다. 실제 Store reopen에서 동일3출력·추가job0·파일bytes 보존과 native REST conflict latch를 확인했고 store59/census25/session37·clippy·safety가 통과했다. 후속으로 원본 게시가 확인된 selector pending만 개별 정리하고 미확인 minute와 scalar cursor는 보존했다. MarkRowSelector v2는 sparse proof·원래 source/receipt·Official 창·통합 예산을 검사하며 빈 proof의 v1을 지원한다. 동일 lake의 fresh sink 연결 성공 뒤에만 Core 변경을 적용한다. trade는 checkpoint ID·열린 누적 상태를 유지해 실제 REST로 따라잡고, 원본 분봉 각각이 native emit과 sink guard에서 일치해야 acknowledgment를 제거한다. 완료 확인에는 원본 전부 일치·새 gap0·CORE5 실제 terminal query coverage·native timer/cursor가 필요하다. gap 이후 query 정상화만으로 완료되지 않으며 새 실행 권한은 부여하지 않는다. 실제 Store/JSON/REST의 정상·gap 분기, sparse mark·wrong-root/entry/text 예산 원자성·추가job0·원본 bytes 보존과 lib47/rollup3/core13/session37·최종census27, clippy·safety를 확인했다. 후속으로 미게시 Store의 아홉 native row-family와 원래 window/receipt/source·canonical roots·Tape prefix/counters를 bounded typed section으로 공동 artifact v2에 결합했다. 일반 capture는 실제 마지막 decision append receipt를 사용하고 reopen은 원본 Tape를 streaming 검증한다. 기존 owner-only/v1은 buffer 연속성 증거가 없으며 cold owner도 인증된 opaque buffer를 보존한다. 복원은 같은 fresh sink의 경로/정책/source/Tape를 확인하고 아홉 family의 현재 lake·staging과 원래 receipt까지 full equality로 대사한 뒤 준비한 buffer만 원자적으로 적용한다. 이미 게시된 원본은 제외하며 나머지는 기존 window cadence를 유지하고 현재 watermark/cap을 덮어쓰지 않는다. 실제 CORE5 REST→Store→native cut→artifact→owner 폐기 시험에서 미게시5행은 단일 게시, checkpoint 뒤 기게시5행은 추가job0·원래 bytes/receipt 보존을 확인했다. 물리 Tape suffix·reopen 재capture·cold 보존과 source mismatch 원자성, 아홉 nonempty family의 Arrow/ZSTD 및 1<<100 i128 roundtrip이 통과했다. store60/lib49/census27/session38·clippy·safety 통과. 후속으로 WAL 적용 여부·경제 chain/tail·전체 Tape EOF를 확인한 cold owner가 buffer/selector/pending/transport 준비를 같은 fresh Store에 원자적으로 결합하는 RecorderMarketRecovery를 구현했다. 확인 전 과거·새 window 체결 출력은 함께 bounded quarantine에 보관하고 CORE5 실제 query/ID/timer 증명 후 시간순으로 저장한다. 원래 held mark는 단일 소비하며 private native selector 경로에서만 마감 내 source 승격을 허용한다. 실제 owner 폐기·파일 복원, 세 trade 원본과 Official mark 재조회, 조기 확인/변경 EOF/legacy/오류 latch를 확인했다. lib53/census27/session40·clippy·safety 통과. 후속으로 실제 원래 checkpoint pointer·전체 physical ledger tail·마지막 Tape cut을 확인한 writer에 원래 pending/cutcount/currentsequence를 결합하는 동기식 decision handoff를 구현했다. 같은 native DecisionSession 실행 경로에 O(1) move로 위임하며 cp-only와 durable suffix 후 남은 ETH/SOL 입력의 단일 소비, native 비교군 전체 Kernel sections 일치, same-chain 새 pointer의 거부를 확인했다. 여섯 context 출력의 재게시도 원본과 대사해 중복/변조를 차단하며 실제 REST OI/ratio/funding 파일 보존과 observer 이전 거부가 통과했다. lib53/census28/session41 및 최종 handoff 표적·clippy·safety 통과. 후속으로 같은 receiver/tasks의 내부 driver에서 복구 대기→기존 decision 실행을 연결했다. CORE5 원본/query/timer 대기는 재시도하며 ID gap·native 불일치는 실패로 고정한다. 원래 Core/Store/pending/현재 순번·epoch를 이동하고 transport를 재준비하지 않는다. 기존 route seed의 단일 사용과 equal-epoch 연결 관측·누락 lane·시각 경계를 검사한다. 실제 cold 파일의 대기 중 원장 보존→pending 단일 소비, 실패 latch, preset-stop owner/Tape/원장 보존과 lib56/census28/session43·clippy·safety를 확인했다. 운영 live-loop 전환 실행은 하지 않았다. 고정 seed ContextSeries의 live PIT 소비, guard를 유지한 재-checkpoint·장기 pending 처리는 후속이다. 전체 상주 복구·Desk·자원 인수는 미완이다. 기존 미예약/봉인 origin의 인증 이관, 시장 정합 및 cold transport/session 실행 권한 조립은 남는다. 증거=`pipeline/results/session_20261006_live_input_resume.md`, `pipeline/results/session_20261006_live_core_resume.md`, `pipeline/results/session_20261006_joint_checkpoint.md`, `pipeline/results/session_20261006_pending_recovery.md`, `pipeline/results/session_20261006_restart_backfill.md`, `pipeline/results/session_20261006_market_interruption.md`, `pipeline/results/session_20261006_trade_poll_coverage.md`, `pipeline/results/session_20261006_pending_adoption.md`, `pipeline/results/session_20261006_sequence_lease.md`, `pipeline/results/session_20261006_wal_adoption.md`, `pipeline/results/session_20261006_source_identity.md`, `pipeline/results/session_20261006_publication_guard.md`, `pipeline/results/session_20261006_publication_replay.md`, `pipeline/results/session_20261006_sink_checkpoint.md`, `pipeline/results/session_20261006_market_recovery.md`, `pipeline/results/session_20261006_decision_resume.md`, `pipeline/results/session_20261006_recovery_loop.md`.

- cold boot = 마지막 durable 체크포인트 + 이후 전이 apply → 캠페인·섀도우 주문·예약·보호 대사 → **정합 전 신규 위험 0**. 정지 중 마감 봉 처리·소급 진입 0·소급 위험 축소 즉시(`*_LATE`)·E_rt mark 1m 백필 판정 = STRATEGY §9 EXEC-05.
- 복구 전후 semantic fingerprint가 다르면 자동 continuation 금지(explicit migration). 모르는 상태를 정상으로 가장하지 않는다. required capability 결손은 관련 카드만 NOT_READY. 위험 축소 행동은 stale advisory에 막히지 않는다.

### §6-5. failure matrix (P7 전수 시험, 26행)

| # | 주입 | # | 주입 |
|---|---|---|---|
| F01 | WS 단절 | F14 | Parquet 손상 |
| F02 | REST 타임아웃 | F15 | 부분 섀도우 체결 |
| F03 | 순번 갭 | F16 | cancel/replace 경합 |
| F04 | L2 체크섬 실패 | F17 | 미체결 주문·열린 캠페인 상태의 재시작 |
| F05 | 중복/역순/지연 이벤트 | F18 | 체크포인트 손상 |
| F06 | stale provider | F19 | config/schema 불일치 |
| F07 | venue 충돌 | F20 | 모델 artifact 결손 |
| F08 | OI/펀딩 갭 | F21 | 패키지 비호환 |
| F09 | 옵션/거시 결손 | F22 | 워커 반복 예외 |
| F10 | 시계 점프 | F23 | mark 4원천 결손(S-12, T129) |
| F11 | 프로세스 크래시 | F24 | inbox 판독 불가(T128) |
| F12 | SQLite busy | F25 | 보관 파이프라인 단계별 크래시(T113) |
| F13 | 디스크 부족·ENOSPC(W1~W5, T119·T120) | F26 | Tape 쓰기 실패 |

PLAN C100-06 수용 = 이 표 26/26.

---

## §7. 검증 플레인

### §7-1. 플레인

| 플레인 | 무엇 | 도구 |
|---|---|---|
| 동일 커널 재생 | 5심볼 × 5년 레이크 → `crypto-runtime replay` → 카드·의도·체결·회계·DecisionHash | Rust |
| 절제·통계 | STRATEGY EVID-00 절제 축, 레짐 버킷, 비용 스트레스, 공유 자본, holdout 원장 준수(P5 산출 = PASS / FAIL / `INCONCLUSIVE_NO_UNTOUCHED`) | Python(`crypto-runtime replay` subprocess) · DuckDB |
| 지도 parity | Python 참조구현(Arm A 스윙 클러스터·VP·기간 레벨)과 Rust 지도의 PIT 일치 — **지도만**. 기준 = bin·HVN 후보 인덱스 exact, 좌표 e8 ±1틱. CPython 호환 보정은 **oracle 쪽**(golden 생성 스크립트)에 두고 운영 커널에 넣지 않는다. "revision 시계열 재생 = 일괄 계산" 대조 포함 | pytest + Rust tests |
| Arm A 비교(I36, 비게이트) | **기준선 창(2026-09-18T08:07Z~09-22T22:40:29Z) 입력으로 v3를 재생한 결과 대 봉인 Arm A 원장**의 divergence census. Arm A 라이브·Arm A forward 재생은 하지 않는다(D-36) | 원장 대 원장 |
| Golden Decision Tape | `tests/v3/golden/tapes/<name>/{tape.jsonl, runkey.json, fingerprint.json, expected.json{decision_hash, checkpoint_hashes[], transition_count}}` | Rust |
| 데이터 플레인 | T110~T125(plateau·레지스트리 도달성·정비 멱등·크래시 수렴·논리 해시 불변·PIT revision·원장 행 상한·P0 격리·능력 진동·워터마크·ENOSPC·원장 회전·백업 복원·holdout 무결·DuckDB 읽기 전용·small-file) | Rust · pytest |

옛 무기 의미론을 Rust로 복제하는 parity는 하지 않는다(STRATEGY D-20).

### §7-2. golden primitive

한 줄 정준 JSON: `{"schema":"golden.v1","primitive":…,"case_id":…,"legacy_symbol":…,"legacy_git_sha":"<40hex>","input":…,"expected":…,"compare":"exact"}`. `legacy_git_sha`는 I30-a에서 고정하고 이후 Arm A 코드 변경 금지. 생성 2단계: ① `python/.venv` `crypto_etl export-fixture` → `tests/v3/golden/inputs/*.jsonl`(e8 정수) ② `.venv-win` `scripts/research/golden_export_<p>.py` → expected. 대상은 import 부작용 없는 순수 함수만. 속성 기반 사례는 hypothesis로 생성해 JSONL로 고정하고 Rust는 재생만 한다(proptest 미도입). 랩 `export_golden_rust.py`(pickle → f64 struct, 레포 밖) 형식은 재사용 금지.

### §7-3. 아키텍처 테스트

| 테스트 | 내용 |
|---|---|
| `crypto-shadow/tests/no_private_capability.rs`(확장) | 범위 = rust/(target 제외) + python + strategies + config/v3 + ui/desk(node_modules·dist 제외), 확장자 .rs/.toml/.json/.py/.ts/.svelte/.js. **읽기 실패 = FAIL**. 토큰(ci = 대소문자 무시): `ws-fapi` `ws-api.binance` `order.place` `order.cancel` `order.modify` `session.logon` `/fapi/v3/` `/sapi/` `/dapi/` `/papi/` `listenkey`(ci) `recvwindow`(ci) `x-mbx-apikey`(ci) `signature=`(ci) `"signature"` `Hmac<` `hmac::` `ring::hmac` `aws_lc_rs::hmac` `ring::signature` `ed25519`(ci) `testnet`(ci) |
| `crypto-runtime/tests/arch_deps.rs` | `cargo metadata --no-deps`로 §1-4 금지 의존 대조 + Cargo.lock 신규 서명 crate 검사 + 의존 그래프가 커널 체인의 부분그래프인지(T137). 네트워크 없음 |
| `crypto-runtime/tests/arch_kernel_purity.rs` | 커널 crate 금지 심볼 스캔 · protection.rs import 금지 · surface 원장 경로·READ_WRITE 미사용 |
| `crypto-domain/tests/config_forbidden_keys.rs` | 금지 키·TOML float 거부 |
| `crypto-runtime/tests/live_endpoints.rs` | `PublicEndpoint` enum = GET 전용 허용목록(Arm A `test_binance_rest.py:125` allowlist를 KEEP-AS-IS 이관 + markPriceKlines 등록) |

---

## §8. 현행 Python V3 (Arm A) — 흐름 지도

```
market_data → structure → strategies → setup → entry → risk → execution(shadow) → position → research
(observe)     (levels)    (strategy+     (scenario)              (execute)         (manage)   (learn+
                           weapons)                                                            replay)
```

| 단계 | 산출 계약 객체 | 정의 위치 | v3 crate 대응 |
|---|---|---|---|
| market_data | `SymbolSnapshot` | `00_auto_trade/src/auto_trade/market_data/models.py:2196` | `crypto-data` |
| structure | `LevelBook` | `00_auto_trade/src/auto_trade/structure/models.py:159` | `crypto-map` |
| strategies | `StrategyOpinion` | `00_auto_trade/src/auto_trade/strategies/models.py:207` | `crypto-scenario`(레시피) |
| setup | `ScenarioCandidate` | `00_auto_trade/src/auto_trade/setup/models.py:828` | `crypto-scenario`(카드) |
| entry | `EntryIntent` | `00_auto_trade/src/auto_trade/entry/models.py:182` | `crypto-scenario`·`crypto-campaign` |
| risk | `RiskDecision`(+`RiskApproval`) | `00_auto_trade/src/auto_trade/risk/models.py:929` | `crypto-campaign` |
| execution(shadow) | `ExecutionEvent` | `00_auto_trade/src/auto_trade/execution/lifecycle.py:106` | `crypto-shadow` |
| position | `TradeCampaignParent`(+`ManageDecision`) | `00_auto_trade/src/auto_trade/position/models.py:385` | `crypto-campaign` |
| research | `PositionAttribution` | `00_auto_trade/src/auto_trade/research/learn/attribution.py:755` | `crypto-runtime`(attribution) |
| storage | (원장·저장소) | `00_auto_trade/src/auto_trade/storage/` | `crypto-store` |
| app | (조립·레인) | `00_auto_trade/src/auto_trade/app/` | `crypto-runtime` |

각 단계는 다음 단계로 전달할 계약 객체만 만든다. 리스크 증가(entry/ADD)는 `(setup|position)→risk 승인→execution`, 리스크 감소(exit/SL tighten)는 `position→execution`로만 흐른다(`AGENTS.md` §4).

**의존 방향(현행, 불변)**: 위 순서가 SSOT다. 상위(뒤) 단계가 하위(앞) 단계의 구현 내부를 import하지 않는다 — 계약 객체만 참조한다(예: `strategies/`는 `market_data/sources/`를 몰라야 하고 `market_data.models.SymbolSnapshot`만 안다). 하위(앞)가 상위(뒤)를 import하면 역방향(금지). `storage/`(옛 `infra/`)는 최하위 공용 계층이라 순서 밖이고, `app/`은 조립·호출 순서만 가지며 어떤 단계도 `app/`을 import하지 않는다. 기계적 tripwire(경고만) = `.claude/hooks/posttooluse_pycheck.py`. 레인·호출 순서 = `STRATEGY.md` §16-0, 모듈 지도 = §16.

디렉터리 대응(R1 이동 2026-09-14): `observe/→market_data/` · `levels/→structure/` · `strategy/+weapons/→strategies/` · `scenario/→setup/` · `entry/` · `risk/` · `execute/→execution/` · `manage/→position/` · `learn/+replay/→research/` · `infra/→storage/` · `app/`.

---

## §9. 저장소 배치 (목표, PROJECT_LAYOUT §1)

```
rust/                crypto-domain(+schemas/{lake,replay_out,readmodel,artifact,classification,control}/*.v<N>.json) · crypto-data · crypto-map
                     crypto-scenario · crypto-campaign · crypto-shadow · crypto-store · crypto-runtime · crypto-surface · crypto-py
strategies/          schema/ · packages/<ID>/<VERSION>/strategy.toml → strategy.spkg.json(정준 JSON) + manifest.json
python/              pyproject.toml · uv.lock · src/{crypto_contracts, crypto_etl, crypto_research, crypto_models, crypto_semantic} · tests/
ui/desk/             Svelte 5 + Vite + TypeScript(pnpm) · Lightweight Charts · Arrow IPC → dist/(crypto-surface가 서빙, git 추적 0)
config/v3/           정책 값 TOML(config_hash) · ops/(fingerprint 제외) · holdout_ledger.jsonl(git 추적, prev_sha256 체인)
tests/v3/            golden/{canon,numeric,time,inputs,primitive/<name>,map_parity,tapes/<name>,arrow_compat}/ · holdout/
data/                lake/(+_staging, _manifests, tape, slices, trace, _catalog/) · runtime_v3/ · replay_v3/ · research_v3/
                     archive/(+_staging, _manifest) · exchange_v3/semantic/{inbox,outbox} · auto_trade_runtime/(Arm A, 감축 대상)   .gitignore
scripts/research/    golden_export_<p>.py(.venv-win 실행)
00_auto_trade/       현행 Python V3(Arm A) — P7에서 legacy/로 이동
```

새 루트 디렉터리는 위 목록 밖에 만들지 않는다. 스키마 파일은 필드 추가·타입 변경·의미 변경마다 새 `v<N>` 파일로 만들고 기존 버전은 고치지 않는다.

---

## §10. Rust/Python 분담과 빌드·테스트

### §10-1. 분담 원칙

| # | 원칙 |
|---|---|
| P-1 | Rust = 결정을 만들거나 재생하는 코드 전부 + 커널 입력 순서를 정하는 코드(라이브 ingest·barrier·Tape 기록) + 원장·체크포인트·holdout 원장·레이크·보관 계층의 유일 writer |
| P-2 | Python = 오프라인 one-shot만: 원천 다운로드(native), 통계·절제·보정·리포트, LLM 텍스트 분류, Arm A golden 생성 |
| P-3 | Python이 쓰는 파일은 전부 "후보": ① 레이크·보관 staging IPC ② ModelArtifact ③ ClassificationEnvelope outbox ④ 운영자 inbox(`operator_command`). Rust 관문(ingest 봉인·artifact 로더·outbox 재검증·inbox 수집)이 받아야 커널이 본다 |
| P-4 | 주 경계 = 프로세스와 파일(`crypto-runtime` CLI → Parquet / Arrow IPC / 정준 JSONL). PyO3는 순수 함수만, live·원장 경로 없음 |
| P-5 | 같은 의미를 두 언어로 구현하지 않는다. 예외: ⓐ parity 참조(Arm A oracle, 동결) ⓑ 정준 인코딩(양쪽 필수, 교차 golden으로 바이트 동일) |
| P-6 | SQL 엔진은 결정 경로에 들어가지 않는다. 연구 SQL = DuckDB, Tape 조립 = Rust k-way merge |

### §10-2. 구성요소 분담표

| 구성요소 | 언어·위치 | 경계 객체(입력 → 출력) |
|---|---|---|
| 공개 WS/REST 라이브 ingest | Rust `crypto-runtime::live`(feature `live`) | 원시 프레임 → `EventEnvelope` → Tape |
| 과거 원천 다운로드(Kraken zip CSV, Binance 공개 아카이브) | Python `crypto_etl` | 원천 → `_staging/<job_id>/*.arrows` + 매니페스트 |
| 레이크 적재·봉인·compaction·content hash · 보관 계층 | Rust `crypto-store`(`lake`·`archive` CLI) | staging → Parquet + `LakeSeal{content_hash}` |
| 파생 TF·W1/MO1 재집계 | Rust `crypto-data::bars`(메모리만) | native `Bar` → derived `Bar` |
| Tape 조립(k-way merge·가용성 모형·capability 마스크·합성 barrier) | Rust `crypto-store::tape` | 레이크 → Tape(Arrow IPC) |
| 지도·LSM·추세·정렬 / 카드·트리거·레시피 / 사이징·승인·관리·회계 / 섀도우 체결·보호 | Rust `crypto-map` / `crypto-scenario` / `crypto-campaign` / `crypto-shadow` | §2 계약 객체 |
| 원장·체크포인트·holdout 원장 | Rust `crypto-store` | `DurableTransition` → SQLite |
| 재생·DecisionHash·퍼널·attribution | Rust `crypto-runtime replay` | Tape + RunManifest → run 산출 Parquet |
| 절제·레짐·비용 스트레스·공유자본·리포트 | Python `crypto_research` | run 산출 → `session_*.md` |
| 보정(R05) | Python `crypto_models` | RESEARCH 창 run 산출 → ModelArtifact(정준 JSON, pickle 금지) |
| LLM 텍스트 분류 | Python `crypto_semantic`(runtime subprocess) | TEXT manifest → outbox → Rust 재검증 |
| 거시 달력·vintage | Python `crypto_etl.macro` | → staging → 레이크 macro stream |
| Arm A 레거시 이관(LG3) | Python `crypto_etl legacy-export`(sqlite3 RO) → Rust `archive seal` | SQLite → staging IPC → 보관 계층 Parquet |
| Arm A golden·지도 참조 | Python `scripts/research/golden_export_*.py`(`.venv-win`) | fixture JSONL → golden JSONL |
| 카탈로그·연구 SQL | DuckDB VIEW(`crypto_etl catalog`) | 판단 코드는 읽지 않음 |
| readmodel 투영 / 데스크 API / 데스크 화면 | Rust `runtime::projection` / Rust `crypto-surface` / Svelte `ui/desk` | readmodel 세대 파일 → HTTP/WS → 화면 |
| 운영 CLI | Python `scripts/ops/crypto_ctl.py`(AGENTS §13) | → 프로세스 기동·inbox(`operator_command`) |
| 대화형 호출 | `crypto-py`(PyO3) | Arrow IPC bytes ↔ Arrow IPC bytes |

**Python이 하지 않는 것**: 원장·체크포인트·holdout 원장·readmodel·레이크·보관 계층 쓰기 · 파생 TF·레벨·카드·사이징 산출을 커널 입력으로 공급 · float 가격·수량 쓰기·pandas 쓰기 · 24/7 상주 · 매매 방향·수량·주문 결정(LLM 포함) · private/서명 endpoint · pickle·joblib 산출물 · `.venv-win` 변경 · 봇 가동 중 무거운 실행 · crypto-py로 live·원장 경로 호출.

### §10-3. Rust 의존 변경 (전부 승인 필요, 10% 체크포인트 C10-08)

| 변경 | 대상 | 이유 |
|---|---|---|
| 추가 sha2 0.11.0 | domain | SHA-256 |
| 추가 arrow 59(+`ipc_compression`) | store(feature) · surface·py(직접) | IPC zstd·IPC 읽기 |
| 추가 toml 1.1.6 | runtime(직접) | 설정 로더 |
| 제거 rand | shadow | 난수 0 |
| optional화 datafusion | store `sql`(기본 off) | 빌드 비용 0(약 2.5GB), 결정 경로 금지 |
| 이동 reqwest·tokio-tungstenite·tokio | data → runtime `live` | data IO 0 |
| 이동 arrow·parquet | data → store | 단일 writer |
| 제거 crypto-store | data·surface에서 | 원장 writer 도달 불가 |
| 제거/추가 crypto-runtime / crypto-data | py | py의 runtime 의존 0 |
| 추가 clap 4.6.7(derive) | runtime | CLI 서브커맨드(2026-09-24 채택) |
| 추가 fs4 1.1.0(default-features off) | store | StorageBudget preflight 여유 공간 조회(unsafe 금지라 windows-sys 직접 호출 대신, 2026-09-24) |
| 보류(권장 대안) | proptest·insta → hypothesis golden · criterion·windows-sys → perf CLI + PowerShell · libm → 커널 초월 함수 금지 · cargo-deny → `arch_deps.rs`(clap은 2026-09-24 crypto-runtime CLI에 채택, §4-1) | 의존 최소 |

### §10-4. Python 환경

단일 uv 프로젝트 1개·lock 1개·venv 1개(`python/.venv`, `.gitignore` `.venv/`가 모든 깊이 매칭). 버전(전역 실측값, 설치는 승인 필요, C7 = 10%): Python 3.12.10 · pyarrow 25.0.1 · duckdb 1.5.5 · polars 1.44.2 · pydantic 2.13.4 · numpy 2.5.2 · scipy 1.18.1 · dev: pytest 9.1.1 · hypothesis 6.165.2 · maturin 1.15.0. 제외: pandas(쓰기 경로 금지), requests·httpx(stdlib urllib), scikit-learn(PAV 자체 구현). Arm A 지도 참조는 `scripts/research/golden_export_map.py`(`.venv-win`)에 둔다.

### §10-5. 경계 파일·스키마·Arrow 타입

- 스키마 레지스트리 = `rust/crypto-domain/schemas/…/*.v<N>.json`(사람이 커밋, SSOT). 예: `lake/bar_ohlcv.v1.json` = `label_semantics START · interval_rule HALF_OPEN · empty_interval_semantics · source_time_unit · sort_key · partition · compression **zstd level 3 명시**(parquet-rs 기본은 무압축, `ZstdLevel::default()`=1 — zstd 공식 기본 레벨 3) · row_group_rows = 1,048,576(DuckDB 권장 100K~1M행, 1분봉 월 파일 ≤ 44,640행 = row group 1개) · fields(open_time timestamp_us_utc, *_e8 int64, volume_e8 decimal128_38_8)`. 레지스트리 파일 sha256은 매니페스트와 fingerprint(`domain_schema_hash`)에 넣는다.
- Arrow 허용(pyarrow 25.0.1 ↔ arrow-rs 59.3.0): Int8/16/32/64 · Boolean · Utf8 · Binary · FixedSizeBinary(32) · Timestamp(µs,"UTC") · Decimal128(38,8) · Float64(`*_f64` 연구 산출만). 금지: LargeUtf8·Utf8View/BinaryView(Polars string_view는 캐스트) · Float16/32 · tz 없는 Timestamp · Date · Duration(→ Int64 `*_us`) · Map · Union · 레이크의 List/Struct · Dictionary. 호환 게이트 `tests/v3/golden/arrow_compat/`(양방향 왕복), 버전 상향 시 필수 통과.
- ModelArtifact 로더: `available_at ≤ decision_at` 아니면 거부 · `trained_window ∩ FINAL_UNTOUCHED ≠ ∅`이면 실패 · 재생 사다리 기본 `calibrated_probability = null`(배수 1.0) · 보정 배수는 walk-forward(`trained_through < 적용 창 시작 − embargo`) 절제 arm으로만 · FINAL·forward 판정은 holdout 시작 전 artifact 1개 고정 · `ScenarioCard.pin.calibration_artifact_id` 기록.
- holdout: 재생은 열리지 않은 FINAL 창을 읽지 않는다. 원장 = `config/v3/holdout_ledger.jsonl`(§3-2 d행).

### §10-6. 빌드·테스트 명령 (Windows, 레포 루트 기준, 실행은 승인 후)

| 단계 | 명령 |
|---|---|
| ⑤ Rust 해당 테스트 1회 | `cargo test --manifest-path rust/Cargo.toml --locked -p <crate> --test <name>` |
| ⑦ Rust 전체 회귀 1회 | `cargo fmt --manifest-path rust/Cargo.toml --all -- --check` → `cargo clippy --manifest-path rust/Cargo.toml --locked --all-targets -- -D warnings` → `cargo test --manifest-path rust/Cargo.toml --locked`(default-members = crypto-py 제외, `rust/Cargo.toml:16`). crypto-py는 pytest 스모크로 검증 |
| 안전 트립와이어(모든 v3 변경) | `cargo test --manifest-path rust/Cargo.toml --locked -p crypto-shadow --test no_private_capability` · `… -p crypto-runtime --test arch_deps --test arch_kernel_purity` |
| Python ⑤ | `python/.venv/Scripts/python.exe -m pytest -o addopts= -q python/tests/<x>.py --basetemp=C:/pt/v3u` |
| Python ⑦ | `python/.venv/Scripts/python.exe -m pytest -o addopts= -q python/tests --basetemp=C:/pt/v3r` |
| golden 생성 | `.venv-win/Scripts/python.exe scripts/research/golden_export_<p>.py --out tests/v3/golden/primitive/<p>/cases.jsonl` |
| crypto-py | `uv run --project python maturin develop --release -m rust/crypto-py/Cargo.toml` → `pytest python/tests/test_crypto_py_smoke.py`(Windows cp312-abi3 휠 1회) |
| ui/desk | `pnpm --dir ui/desk install --frozen-lockfile` → `pnpm --dir ui/desk build`(→ `ui/desk/dist`). Node·pnpm 설치 = 대표님 승인 항목 |
| Arm A | AGENTS §10 명령 그대로(`--basetemp=C:/pt/<짧은이름>`, 전체 회귀 `C:/pt/reg`) |

PLAN의 `cargo test --workspace` 표기는 crypto-py 링크 문제(미확인)를 피하려고 default-members 기준 위 명령으로 맞춘다(PLAN 소관).

### §10-7. 선행 게이트 · 경로 · 디스크 규칙

| 규칙 | 내용 |
|---|---|
| 디스크 preflight | 무거운 빌드·테스트·재생·적재 전 StorageBudget: 여유 ≥ max(10GB, 1.5 × 예정 쓰기량). cargo build = 12GB |
| 봇 | Arm A 영구 정지 상태 확인(`./ctl bot status` 미가동). 이 호스트에서는 봇 가동 중 pytest·빌드 금지(디스크 포화 선례) |
| 동시 부하 | pytest·빌드·재생은 한 번에 하나 |
| `--basetemp` | 슬래시 + 짧은 경로(백슬래시 = 레포 루트 오염, 긴 경로 = MAX_PATH 가짜 실패). **이름은 고정 목록만 재사용**(`C:/pt/v3u` 단위 · `C:/pt/v3r` 회귀 · Arm A `C:/pt/reg` 등). pytest는 `--basetemp` 디렉터리가 있으면 실행 시작에 지우므로 실행 1회분만 남는다. 실행마다 새 이름 금지. 세션 종료 시 자기 basetemp를 정리한다 |
| `rust/target` | 현재 위치의 단일 빌드 캐시 유지. Z11 8GB는 계획 기준이며 초과만으로 `cargo clean`이나 작업 중단을 하지 않는다(대표님 2026-10-05). 실제 여유와 다음 재사용 여부로 선별 정리한다. profile: `[profile.dev] debug = "line-tables-only"`, `[profile.dev.package."*"] debug = false`, `[profile.release] codegen-units = 1, lto = "thin", debug = 1, overflow-checks = true` |
| lints | `[workspace.lints.rust] unsafe_code = "forbid"`(crypto-py 미상속) · `[workspace.lints.clippy]` disallowed_methods/types·unwrap_used·expect_used·panic·float_cmp = deny. 커널 crate마다 `clippy.toml`(`allow-unwrap-in-tests = true`) |
| 캐시 | uv 캐시 = `uv sync` 뒤 `uv cache prune` 별도 호출 · pnpm store = `pnpm store prune` 별도 호출(Z12 3GB) |

---

## §11. 이 문서를 갱신할 때

| 층 | 규칙 |
|---|---|
| 목표 계약(§1~§7·§9·§10) | 대표님 승인(D08 계열)으로만 갱신한다. 구현이 없는 항목은 목표 계약으로 읽는다. 바꾸면 STRATEGY 절 번호 참조·PLAN 체크포인트와 함께 고친다 |
| 구현 실재 | crate·계약 객체·의존을 "구현됨"으로 적기 전에 `cargo metadata --manifest-path rust/Cargo.toml --no-deps`·`grep -rn "^pub struct\|^pub enum" rust`로 실재를 확인한다. 지어내지 않는다 |
| 현행 Python 지도(§8) | 경로가 바뀌면 `grep "^class "`로 재확인한 뒤 갱신한다 |
| 저장 경로 | 새 저장 경로는 §3-2 행 + `RetentionPolicy` + §3-3 레지스트리 + §3-7 예산 재산출을 먼저 넣는다. 상한 없는 저장 경로는 추가하지 않는다 |
| 경계 | 매매 판단 규칙(식·임계·전이·파라미터·반례)은 여기 적지 않는다(`STRATEGY.md`). 작업 순서·진행률은 여기 적지 않는다(`PLAN.md`·`plan/scenario_first_v3.md`). 안전선 문구는 `AGENTS.md`(대표님 지시로만) |
| 수치 | 근거 없는 수치는 `# unverified initial`로 표기하고 I34 실측으로 잠근 뒤 표기를 뗀다 |
