---
type: research
status: active
owner_id: product-lead
updated: 2026-09-23
tags: [crypto, v3.1, design-evidence]
---

> **정본 아님.** 정본 = 루트 `STRATEGY.md`·`ARCHITECTURE.md`·`PLAN.md`·`plan/scenario_first_v3.md`(2026-09-23 v3.1 반영). 이 파일은 완결성 비평 gap 해소 부록 S-01~S-19 원문 보존(D-6).

# v3 설계 보완 부록 S: gap 19건 해소안

- 역할: pm-strategy / product-lead(보완 설계자). 읽기 전용으로 작업했습니다. 파일 생성·수정, cargo, pytest, 봇 조작은 모두 0건입니다.
- 실측 시각: 2026-09-23 14:35~14:45 KST. 실행한 것은 `date`, `./ctl bot status`, `df -h`, 파일 읽기, `grep`입니다.

## 결론

1. **gap 19건을 모두 결정했습니다.** S1 4건(S-01, S-08, S-11, S-12)과 S2 15건입니다. 대표님이 새로 결정할 항목은 4건(D-35~D-38)입니다. 진행률 설계의 D-33·D-34는 그대로 둡니다.

2. **검증 중 새로 확인한 사실 6건입니다.** lead 판정이 필요합니다.

   | # | 심각도(제안) | 사실 | 근거 |
   |---|---|---|---|
   | N-1 | S1 | v3.1 §I 작동 예시의 수량은 거래소 stepSize로 양자화되지 않았습니다. 예: I-4 SCOUT q 0.04607은 BTCUSDT stepSize 0.001이므로 **0.046**이어야 합니다. 교차 golden을 v3.1 숫자 그대로 두면 오답이 기대값이 됩니다 | `data/replay/datasets/BTCUSDT_2021-08-01…/exchangeInfo.json`: `'stepSize': '0.001'`, `'tickSize': '0.10'`, `MIN_NOTIONAL 50`. 계산: 28 ÷ 607.77 = 0.046070 |
   | N-2 | S1 | Arm A 노출 창은 09-18보다 훨씬 이릅니다. 로그의 첫 start 마커는 2026-08-08이고, 세션 결과 기록은 2026-05-25부터 있습니다. LAB Phase-1 동결 창(BTC/ETH/SOL/XRP 15m 2026-08-12T17:00Z~09-16T04:30Z)도 BURNED 목록에 없습니다 | `logs/v3_runtime.log:2` "crypto_ctl start 2026-08-08T15:30:07+09:00" · `ls pipeline/results` 최초 `session_20260525` · `research/lab/strategy_campaign_bt/data/frozen/manifest.json` window 1786554000000~1789533000000 |
   | N-3 | S2 | Kraken 2013-10-06~2019-12-31은 LAB Phase-2 사전 등록에 연구 era로 잡혀 있습니다. 상태는 "SUBMITTED, NOT effective"입니다. D-35와 충돌합니다 | `research/lab/strategy_campaign_bt/alpha/zoo/phase2_prereg_v1.md:1` · `:24` "ERA-A ancient spot research: 2013-10-06..2019-12-31" |
   | N-4 | — | 봇은 **현재 미가동**입니다. 세 번째로 멈췄습니다: 05:24:01Z stopping → 05:24:16Z failed. 기록된 lock PID는 14100(flock 해제), kill 래치는 ON(epoch 103), 포지션은 0입니다 | `./ctl bot status`(14:35 KST) · `logs/v3_runtime.log:2712425-2712426` |
   | N-5 | — | kill 경로는 Arm A에 이미 병목 지점 하나로 모여 있습니다. CLI `kill-manual`과 텔레그램 `/kill`·`/killall`이 모두 `storage.kill.trip_manual`을 호출하고, 해제는 `clear_manual`입니다 | `app/__main__.py:410` · `telegram_desk.py:1111,1132` · `kill.py:1497,1554` |
   | N-6 | — | `/fapi/v1/markPriceKlines`는 Arm A 공개 REST 허용목록에 없습니다. 반면 공개 아카이브 markPriceKlines 1m은 HEAD 200으로 존재합니다. REST premiumIndex는 이 호스트에서 작동합니다 | `storage/market_data.py:15-49` 목록 · `research/replay/dataset.py:17` "markPriceKlines … → 200" · ctl 로그 "the rest on the scan mark" |

3. **반영 후 핵심 수치** (모두 `# unverified initial`)
   - v3 저장 예산 B_v3 = 76.5GB.
   - 착수 디스크 게이트 = C: 여유 ≥ 115GB ∧ runway ≥ 30일. 현재 판정은 **FAIL**입니다. C: 여유는 170G(14:45 `df -h`)로 기준을 넘지만, 12:09 7.5M에서 14:45 170G로 변동해 불안정 판정에 걸립니다.
   - R07-a 사전 등록 시행은 38개입니다.
   - 새 반례는 T126~T137입니다.

---

## S-01 [S1] Rust 모듈 의미가 v3.1과 두 벌로 정의됨

**gap**: Rust §2-2 모듈 표가 v3.1 이전 의미로 적혀 있어 사이징 분모, 논지, LSM이 두 벌입니다. 예: `risk_value = (entry→emergency)+slip_allow`에는 수수료 항이 없고, v3.1 §E-3 `u(P)`와 다릅니다.

**결정**: Rust 문서에서 매매 의미 서술을 지우고, 정본 절 번호만 참조합니다.

| Rust 모듈 | 정본 참조(유일) | 삭제할 Rust 문구 |
|---|---|---|
| crypto-map `lsm.rs` | v3.1 §C-1~§C-5, **21행(L01~L21)**, 가격 원천 §C-2. 추가 공개 함수 `lsm_pinned_step`(핀 기하 전용) | "9 전이", "HARD_INVALIDATION 판정자" |
| crypto-scenario `risk_geometry.rs` | §E-2 `E = min(I, sweep) − max(m·A_pin, tick)`, §E-3 `u(P) = \|P−E\| + slip + f_m·P + f_t·E`, §E-4 cost·p* | `emergency_px = min(zone_lo − k_em·ATR_sTF, …)`, `risk_value = … + slip_allow` |
| crypto-scenario `room_gate.rs` | §E-4(분모 = u(P)) | "분모 = risk_value" |
| crypto-scenario `thesis.rs`(신규) | §D-2 표. `lsm_pinned_step`으로 짝 발화를 판정하고 `ThesisSignal{PAIR_FIRED\|RISK\|RISK_CLEARED}`를 냄 | — |
| crypto-campaign `sizing.rs` | §E-3 q_stage + Rust §3-2 양자화(floor_qty) | `/ risk_value_px` |
| crypto-campaign `feasibility.rs` | §E-6 + 이 부록 S-13 | "청산 거리 k" |
| crypto-campaign `thesis_health.rs` | §F-1 4층(S-15 R7 강등 반영). 입력 = ThesisSignal | "HARD = ACCEPT_against" |
| crypto-campaign `manage.rs` | §F-3 R0~R19 first-match + §F-4 | "MGMT-06 우선순위" |
| Rust §10-1 SAF-04 행 | "scenario::thesis가 map::lsm_pinned_step으로 §D-2를 단일 정의" | "map lsm.rs HARD_INVALIDATION 단일 정의" |
| Rust §10-1 SAF-05 행 | "scenario::risk_geometry u(P)(§E-3)" | risk_value |

**교차 golden T126**: T46 계열, I29 소유, 비교는 exact입니다.
- 입력: `side=SHORT`, `P_e8=8,215,000,000,000`(82,150), `E_e8=8,268,000,000,000`(82,680), `slip_e8=2,000,000,000`(20), `f_m_e8=20,000`, `f_t_e8=50,000`, `R0_plan=70 USDT`(1% × 10,000 × 0.7 × 1.0), `s_stage=0.40`, `step=0.001`, `min_notional=50`.
- 기대값: `u_e8 = 60,777,000,000`(607.77), `q_e8 = 4,600,000`(**0.046**. v3.1의 0.04607이 아님, N-1).

**N-1 정정(§I 전체)**: 수량을 stepSize 0.001로 floor하고 손익을 다시 계산합니다.

| 예시 | 수정 전 → 후 |
|---|---|
| I-1b | 0.06583 → 0.065 |
| I-2 | 0.04892 → 0.048 · 0.03936 → 0.039 · 0.02904 → 0.029 |
| I-4 | 0.04607 → 0.046 · 0.03615 → 0.036 |

FX-0918-B 벡터(T101)는 20% 눈금에서 다시 동결합니다.

**위치**: Rust 설계 §2-2 표, §10-1 · v3.1 §I-1b·§I-2·§I-4 · STRATEGY §13 T126 추가.
**체크포인트**: C60-03(T126), C00-04 반영표.

---

## S-02 [S2] crate 배치와 의존 방향

**gap**: v3.1 §L-2는 room_gate를 campaign에, allocate를 scenario에 둡니다. 그러면 scenario→campaign 역의존이 생기고, 이는 ARCHITECTURE.md:38 `domain ← data ← map ← scenario ← campaign`과 충돌합니다.

**결정**

| 함수 | 소유 | 호출자 |
|---|---|---|
| `emergency_line` · `u_cost` · `entry_cost` · `room_gate` · `room_limit_price` | crypto-scenario::risk_geometry | scenario::book(CREATED/REVISED/단계 재검사) · campaign::sizing(import) |
| `admission_key(card) = (rank 주>부, align WITH>NEUTRAL>AGAINST, net_room_r 내림, sTF 4H>1H, symbol BTC·ETH·SOL·XRP·BNB, card_id)` | crypto-scenario::arbitrate(순수) | campaign::approval |
| `allocate`(증거금 합산 탐욕 배분, `CAPACITY_RANKED_OUT`) | **crypto-campaign::approval** | runtime step ⑨ |
| `arbitrate_symbol`(§D-3 OPPOSITE_CAMPAIGN_OPEN 등) | crypto-scenario::arbitrate | 입력 `CampaignView`: domain 계약 객체, **직전 step 종료 상태**, runtime이 전달 |
| `size_stage` · `liq_feasible` · `leverage_rule` | crypto-campaign::{sizing, feasibility} | approval |

- 근거: 여지 게이트는 Equity가 필요 없습니다. `net_room_r = (target−cost)/u(P)`로 가격만 씁니다. 그래서 scenario에 둘 수 있고, 증거금이 필요한 배분만 campaign에 둡니다.
- ARCH §2에 `CampaignView`와 `ThesisSignal`을 추가하고, ARCH:38 뒤에 "scenario는 CampaignView(domain)를 입력으로만 받는다"를 추가합니다.
- **T73 소유를 I26에서 I29로 옮깁니다.** 진행률 C50-04에서 T73을 빼고 C60-06에 넣습니다.

**위치**: v3.1 §L-2 3·5행 · §D-4 "공동 feasibility" 문장은 campaign::approval로 이동 · §E-8 fn 목록에 소유 주석.
**반례**: T137(arch_deps: 의존 그래프가 `domain←data←map←scenario←campaign←shadow`의 부분그래프인지 검사, scenario→campaign 0).
**체크포인트**: C10-10.

---

## S-03 [S2] 보호 판정 스레드, 전순서, 난수

**결정**: Rust §3-5(전순서 키 + step ①~⑪), §3-7(RunKey·DecisionHash), §3-8(난수 0), §3-9(단일 스레드 + 심볼 fault domain)를 **유일 정본**으로 선언합니다. v3.1은 아래처럼 교체합니다.

| v3.1 위치 | 교체 문구 |
|---|---|
| §F-2 5번째 항목 | "보호 판정기 = `crypto-shadow::protection` 순수 함수. 커널 step 스레드의 **③ 단계**(봉 적용 ④보다 먼저)에서 평가. 심볼별 `catch_unwind` fault domain. map·scenario·campaign import 금지(arch_kernel_purity). 프로세스 사망 시 supervisor가 체크포인트에서 같은 함수로 보호 전용 커널을 띄움" |
| §C-7 키 | Rust §3-5 키 그대로: `(available_at_us, class_rank[Authority<Capability<Bar<Mark<Book<Deriv<Text<ClockTick], tf_rank(MO1>…>1m), symbol_rank, venue_rank, venue_seq, ingest_seq)` |
| §C-7 "2단계" | Rust step ①~⑪. §C-7의 "청산이 신규보다 먼저"는 ⑨ 내부 규칙으로 유지 |
| §L-2 "§C-7 순서·barrier" 행 | 상태기계 = `crypto-data::barrier`(순수, ClockTick 입력). 시계·timeout 공급 = `crypto-runtime::scheduler` |
| §L-5 SAF-09 행 | "RNG = decision seed ChaCha", "DataFusion은 ORDER BY·단일 파티션 로딩만" **삭제** → "난수 0(Rust §3-8), DataFusion 결정 경로 금지(Rust §6-6)" |
| ARCH §5 decision hash 문장 | "실행 모델 seed" 삭제 → "RunKey·DecisionHash = Rust §3-7" |

- 명시 규칙: ⑨에서 정한 S_close ratchet으로 생긴 새 E_rt는 **다음 1m 경계의 ③부터** 적용합니다. E_rt는 오르기만 하므로 지연은 최대 1m이고 보수적입니다.
- **T130**: 같은 1m 경계에서 E_rt 관통과 R6(종가 S_close 너머)이 동시에 나면 ③ 보호가 먼저 체결되고, R6은 재고 0으로 no-op입니다. 결정 묶음은 1개이고 해시는 재생해도 같습니다.
- T38·T92의 기준은 Rust §3-7 DecisionHash 하나입니다.

**체크포인트**: C40-06(T92c), C80-07(T130).

---

## S-04 [S2] 저장 계약이 설계마다 다름 → ARCH §3에 "저장 계약표" 1장

**결정**: 행마다 writer를 1개로 박습니다.

| # | 저장소 | 경로·형식 | writer(1) | reader | 보존·상한 | 정비 |
|---|---|---|---|---|---|---|
| a | 원장 | `data/runtime_v3/ledger.sqlite3` **단일 파일**, 순수 append(update-in-place 테이블 0, 활성 상태는 메모리 projection), 행 ≤ 16KB(초과 시 digest 경로) | runtime 원장 태스크(crypto-store::ledger::writer, lockfile + `BEGIN EXCLUSIVE`) | runtime · 감사(RO) | 영구. 1GB 경보. **회전 조건**: I34-a 뒤 30일 실측 성장 × 365 ≥ 1GB이면 I34-b에서 월 세그먼트 회전(데이터 §3-3 절차) 구현 의무, 미만이면 구현 0 | T116 · T121 |
| b | 체크포인트 | `data/runtime_v3/checkpoints/<sha256>.arrow.zst`(**원장 밖**, 원장에는 포인터 1행) | runtime | runtime | ≤ 8MB/개. 최근 48 + 일 1×30일 + 월 1 영구 | maintenance |
| c | readmodel | `data/runtime_v3/readmodel/<axis>/gen-<n>.arrow`(새 이름으로만 생성, 덮어쓰기 0) | runtime::projection | surface | 최근 2세대, 합 ≤ 50MB | projection |
| d | holdout 원장 | `config/v3/holdout_ledger.jsonl`(git 추적, 행마다 `prev_sha256`). config_hash 입력 아님(Rust §3-6: config_hash = 정책 TOML 파싱 값) | 시드 = `crypto_etl holdout seed` 1회(I21-a). 이후 `crypto-runtime holdout {open,freeze,declare-forward}` 단일 writer(lockfile) | crypto-store::holdout(로더 거부) · Python RO | 영구 | T123 |
| e | DataFusion | crypto-store `optional`, feature `sql` 기본 off, 켜는 crate 0 | — | — | — | 데이터 §7 DataFusion 행 삭제. cold boot tape 꼬리 = crypto-store::tape::ipc 리더 |
| f | 레이크 Parquet(과거 적재·라이브 봉인·compaction 전부) | `data/lake/<venue>/<symbol>/<stream>/…` | **crypto-store**(`crypto-runtime lake {ingest,seal,compact}`) | store · DuckDB VIEW · Python RO | 스트림별(S-05) | Python은 다운로드·CHECKSUM 검증 뒤 `data/lake/_staging/<job_id>/*.arrows`(EPHEMERAL)까지만 씀. staging 삭제는 ingest job 소유 |
| g | retention 실행 | — | 보존표 안 TTL = runtime maintenance 태스크가 자동 실행하고 `RetentionApplied{path, bytes, logical_hash, policy_id}` 기록 | — | — | `gc --dry-run/--apply <plan>`은 **표 밖**(재생 run LRU·레거시·study) 전용. apply는 대표님이 승인한 plan만 |
| h | 라이브 Tape | `data/runtime_v3/tape/<yyyymmdd>/<HH>.arrows`(**단일 전순서 스트림**, 전 심볼·전 stream, 커널 스레드 write-ahead) → 시간 마감 +2분에 `data/lake/tape/date=/hour=HH.parquet`(ZSTD) 봉인·논리 해시 대조 뒤 .arrows 삭제 | 커널 스레드(기록) · crypto-store(봉인) | replay | RAW_ROLLING 30일 + soak 보류분 + 사건 슬라이스 | maintenance |
| i | WAL | `journal_mode=WAL, synchronous=FULL, auto_vacuum=INCREMENTAL(생성 시), wal_autocheckpoint=1000, journal_size_limit=67108864` | — | — | 1H 마감 직후 `wal_checkpoint(TRUNCATE)` 1회. WAL > 256MB ∨ 체크포인트 연속 실패 > 10분 → `STORAGE=DEGRADED` | 원장 태스크 |
| j | 운영자 inbox | `data/runtime_v3/control_inbox.sqlite3` | `operator_command()` 단일 함수(S-11) | runtime RO | 영구(수 KB) | — |
| k | 재생 run · study · artifact | `data/replay_v3/runs/<runkey16>/` · `data/research_v3/{studies,artifacts}/` | `crypto-runtime replay` · Python | Python | run 20GB LRU(golden·보고서 인용 run 제외) · study 5GB/개 · artifact 영구 | gc plan |

선택 근거:
- (a) 원장이 순수 append면 freelist가 0이라 단일 파일로 충분합니다. Arm A 실측 freelist 70.7%(데이터 §1-2)는 update-in-place 때문입니다.
- (b) 체크포인트를 원장 밖에 두는 것은 accepted DATA-01(S1)의 해법입니다.
- (c) 세대 파일은 NEW-06(Windows에서 열린 파일 위로 rename 실패)을 피합니다.
- (f) writer를 하나로 두면 StorageBudget preflight(C20-12)를 거치지 않는 쓰기 경로가 없어집니다.
- (g) 수동 gc만 두면 accepted DATA-05("prune 코드가 있어도 호출자 0", `liquidation_estimates.py:790`)가 재현됩니다.
- (h) 커널이 소비한 순서(ingest_seq)를 한 스트림에 기록해야 Rust §3-5와 맞습니다.

**삭제 문구**
- Rust §5-1: `ledger.sqlite3` 체크포인트 동거 · `tape/live-<yyyymmdd>.arrows` · `data/research_v3/holdout_ledger.sqlite3`
- Rust §5-6 holdout 원장 행 · Rust §6-7 WAL "체크포인트 사건마다 TRUNCATE"·"최근 3개" · Rust §1-2 `crypto_etl.compact (DuckDB)` 행
- Rust P-3 ① "레이크 native 파티션" → "레이크 스테이징 IPC"
- 데이터 §3-3 `ledger-YYYYMM` 기본안(회전 조건부로 강등) · 데이터 §3-2 `_live/<stream>/<symbol>/…` · 데이터 §4 readmodel `<axis>.arrow` 덮어쓰기
- 진행률 §4-1 #10·#11은 이 표로 해소

**반례·체크포인트**: T111·T114·T116·T121·T123 · C10-05(표 동결) · C20-09/12 · C80-05.

---

## S-05 [S2] 소비자 없는 대용량 저장 → 커널 입력 레지스트리

**결정**: v3.1 §L-4를 **커널 입력 레지스트리**로 확정합니다. 등록 위치는 crypto-domain `stream_registry.rs`의 const 표입니다. 레지스트리에 없는 스트림은 crypto-store 핸들을 만들 수 없습니다(T111). 데이터 §4 행은 이 표에서만 파생합니다.

| # | 입력 | 소비 함수 | 저장 |
|---|---|---|---|
| R1 | 확정봉 1m native(라이브 Binance USDⓈ-M klines REST, 과거 Binance/Kraken 아카이브) | map · LSM · trigger | 레이크 H1 영구 |
| R2 | 파생 TF 3m~MO1 | 같음 | **영속 0**(메모리 재집계) |
| R3 | mark 1m OHLC + `mark_source` 태그(S-12) | shadow::protection · feasibility · equity | 1m 영구 |
| R4 | funding(`premiumIndex.lastFundingRate`·정산 fundingRate) | §E-4 fund_rate · §F-8 κ · 회계 | 영구 |
| R5 | OI(`/fapi/v1/openInterest` 1m 샘플) | §F-1 THESIS_DEGRADE | 1m 영구 |
| R6 | premiumIndex(mark·index·basis) 1m 샘플 | R3·R4 원천 | 1m 영구 |
| R7 | top-20 호가 스냅샷, 시각 = 주문 게시·재페그·체결 판정 step만 | shadow 페그·TOB arm | Tape + 사건 슬라이스 |
| R8 | bookTicker(라이브) | 메모리 페그 기준만 | **원시 0**(R7에 포함) |
| R9 | aggTrades 라이브 REST: 1m 롤업(taker buy/sell·count·CVD) 상시 + 원시는 **주문 활성 구간 ±30분만** | evidence_score(기록) · 큐 arm | 롤업 영구 · 원시 EVENT_SLICE |
| R10 | L2 depth WS(이 호스트 delivered) | 메모리 호가 → R7 · OFI 1m 롤업 | **원시 0**, OFI 롤업 영구 |
| R11 | capability · AuthorityChanged · TEXT 분류 봉투 · 거시 달력 | 전 커널 | 원장·Tape |

**데이터 §4에서 삭제할 행**
- L2 diff RAW_ROLLING 7일 · bookTicker 원시 7일과 1초 30일 · Deribit 옵션 원시 · forceOrder
- 옵션과 forceOrder는 "R06/R09 승인 시 `data/research_v3/lake_optional/` 연구 전용, 별도 예산"으로 옮깁니다.
- EVALUATION_WINDOW 25GB는 S-07로 옮깁니다.
- PLAN I28 문구: "OFI = 1m 롤업(원시 저장 0)".

**예산 재산출(B_v3)**

| 구역 | 상한 |
|---|---|
| 레이크 H1 봉(Binance 5심볼 1m + Kraken 과거) · 롤업 · mark · funding · OI · 거시 | 10GB |
| 라이브 Tape 30일 롤링(일 300MB 가정) | 9GB |
| soak Tape 5일 보류분(S-07) | 1.5GB |
| 사건 슬라이스(연 상한, 1년 초과 비체결분은 COLD) | 3GB |
| 원장 · 체크포인트 · inbox | 3GB |
| readmodel · 로그 · trace | 2GB |
| 정비 스테이징 헤드룸 | 5GB |
| ballast | 2GB |
| 재생 run LRU | 20GB |
| 연구 study 2개 | 10GB |
| rust/target | 8GB |
| python/.venv + uv cache | 3GB |
| **합계 B_v3** | **76.5GB** |

**디스크 게이트(유일값, S-06)**
- 착수(C10-04): `여유 ≥ ⌈1.5 × 76.5⌉ = 115GB ∧ runway ≥ 30일`.
- runway = 여유 ÷ 일 감소량. 일 감소량은 48h 이상 간격을 둔 `df` 3회 측정의 (첫 값 − 끝 값) ÷ 경과일입니다.
- **연속 두 측정의 차이가 20GB를 넘으면 "불안정" = FAIL**입니다. 오늘은 12:09 7.5M → 14:45 170G라 FAIL입니다.
- 작업별 preflight(C20-12 StorageBudget): `여유 ≥ max(10GB, 1.5 × 예정 쓰기량)`. cargo build는 예정량 = target 상한 8GB이므로 12GB입니다. **Rust §6-1 "≥ 30GB"와 데이터 §5-1 "135GB"는 삭제**합니다.

**워터마크(데이터 §6-1 절대 여유 축 교체)**

| 단계 | 조건 | 동작 |
|---|---|---|
| W1 | < 50GB ∨ runway < 14일 | 경보 |
| W2 | < 30GB ∨ runway < 7일 | 비체결 사건 슬라이스·trace 상세 중지 |
| W3 | < 20GB | 사건 슬라이스 전부 중지 + SCOUT 금지(큐 arm 원천 결손) |
| W4 | < 10GB | 신규 위험 0 |
| W5 | ENOSPC | ballast 해제 → P0 commit |

**체크포인트**: C10-04 · C10-05 · C90-11(T119·T120).

---

## S-06 [S2] 진행률 사다리 4벌 병존

**결정**
- **진행률 설계 §2를 유일한 막대로 선언합니다.** v3.1 §L-3, Rust §9-1, 데이터 §10 진행률 표는 "레인 내부 체크 목록"으로 이름을 바꾸고 %를 삭제합니다. 통합 눈금 대응은 진행률 §4-4 표를 씁니다.
- 디스크 게이트는 S-05 값 하나만 씁니다.

데이터 §10 시험 16행에 번호를 순서대로 붙이고 check에 연결합니다.

| T | 시험 | 층·check |
|---|---|---|
| T110 | 용량 plateau | E2E C100-08 |
| T111 | 레지스트리 도달성 | C20-12 |
| T112 | 정비 멱등성 | C90-11 |
| T113 | 크래시 수렴 | C90-11 |
| T114 | 논리 해시 불변 | C20-09 |
| T115 | PIT revision | C20-10 |
| T116 | 원장 행 상한 | C80-05 |
| T117 | P0 격리 | C80-05 |
| T118 | 능력 진동 | C80-10 |
| T119 | 워터마크 가드 | C90-11 |
| T120 | ENOSPC 주입 | C90-11 |
| T121 | 원장 회전(S-04 a 회전 조건 판정 + 해시 체인 연속) | C90-11 |
| T122 | 백업 복원 | C100-09 |
| T123 | holdout 무결 | C20-11 |
| T124 | DuckDB 읽기 전용 | C20-09 |
| T125 | small-file | C90-11 |

- 진행률 C90-11 문구 "T110~T125"는 위 배정으로 바꿉니다.
- C00-06의 T 범위는 **T01~T137**로 늘립니다.

---

## S-07 [S2] M1 검증 대상 정책 ≠ 배포 정책

**결정**

1. PLAN I33-p에 아래 문구를 추가합니다.
   > "M1 판정 대상 = `policy_fingerprint`(SemanticFingerprint에서 `latency_model_version`을 뺀 해시; latency는 Tape 속성) 중 capability mask = **H1 tier**{BOOK: MISSING, aggTrades 수신시각: MISSING, TEXT: MISSING, mark: A_OFFICIAL 아카이브 또는 B_RECONSTRUCTED}. full-tier(호가 페그·큐 arm) 정책은 M1 PASS를 승계하지 않는다."

2. **I34-b 1차 운용 정책 = H1 mask fingerprint**입니다. 라이브에서도 R7·R10 호가를 결정에서 가리고 경계 고정가를 씁니다. full-tier fingerprint는 I34-b 시작 시각에 **자기 forward 창**을 선언해야 합니다(`declare-forward`).
   - 근거: 호가 페그는 체결률과 역선택을 바꾸는 정책 변경이라, 검증하지 않은 채 승계하면 VER-02가 다시 생깁니다.

3. **§C-6의 "1m·BOOK MISSING" 행은 두 행으로 나눕니다**(S-16과 공통). Binance 아카이브에는 1m klines와 markPriceKlines가 있으므로 H1 tier의 결손은 BOOK뿐입니다(`dataset.py:16-17` HEAD 200).

4. **EVALUATION_WINDOW의 소비자는 I36·T38(라이브 Tape 재생 = 라이브 원장 체인)로 한정**합니다. 대상 = soak 5일 Tape, 상한 1.5GB(S-05). 데이터 §4·§5-1의 25GB는 삭제합니다.

**위치**: PLAN I33·I34 · plan I33-p/I34-b · v3.1 §C-6 · 데이터 §4 EVALUATION_WINDOW 행.
**체크포인트**: C90-06(fingerprint 등록) · C90-08 · C100-08.

---

## S-08 [S1] holdout BURNED 불완전, historical FINAL 후보 누락

**결정 1: BURNED 시드 전량 등재**(I21-a, C10-11). BURNED는 venue와 무관하게 (심볼, 시간창) 단위로 잠급니다.

| id | 심볼 | 창 | 근거·식별 |
|---|---|---|---|
| B01 | BTC | 2020-01-01~2024-12-31 | `session_20260916T154512Z_lab_5y_actual.md:4` Kraken XBTUSD 15m |
| B02 | BTC·ETH·SOL | support_bounce 1h 5년. 정확한 날짜는 미확인이며 B03에 포함되는 것으로 보수 처리 | v3.1 §H-0 |
| B03-01 | BTC | 2021-06-02~2026-07-30 | `BTCUSDT_2021-06-02_…_0cab132a439e`: manifest 없음 → I21-a에서 디렉터리 트리 sha256 |
| B03-02 | BTC | 2021-08-01~2026-07-30 | `…c2eb4576c7f9` digest `f490a1492feeaf3a…` |
| B03-03 | ETH | 2021-06-02~2026-07-30 | `…a1a8ee8aadf8`: manifest 없음 |
| B03-04 | ETH | 2021-08-01~2026-07-30 | digest `b3ac144e13a55380…` |
| B03-05 | ETH | 2021-12-01~2026-07-30 | `a8d19119d0294c5a…` |
| B03-06 | ETH | 2026-08-02~08-31 | `8c8d5c585f9761a9…` |
| B03-07 | ETH | 2026-08-25~08-31 | `1b5adfc62a121a48…` |
| B03-08 | ETH | 2026-08-29~09-04 | `59d9ce02acc3263a…` |
| B03-09 | SOL | 2021-06-02~2026-07-30 | `…fc72f95d9b3e`: manifest 없음 |
| B03-10 | SOL | 2021-08-01~2026-07-30 | `c1b6a5940fe5d739…` |
| B03-11 | SOL | 2021-12-01~2026-07-30 | `a619e86d77972f2c…` |
| B03-12 | XRP | 2021-06-02~2026-07-30 | `…1713db415e28`: manifest 없음 |
| B03-13 | XRP | 2021-08-01~2026-07-30 | `3086ab30de66b2c8…` |
| B03-14 | XRP | 2021-12-01~2026-07-30 | `bcb1d9bc32942078…` |
| B04 | BTC·ETH·SOL·XRP | 2026-08-12T17:00Z~2026-09-16T04:30Z | LAB Phase-1 frozen manifest(N-2) |
| B05 | **5심볼 전부** | **min(Arm A 저장소 최초 행 시각, 로그 최초 start 마커 2026-08-08T06:30:07Z, 세션 기록 최초일 2026-05-25T00:00Z)** ~ 최종 정지(열린 구간, S-09). 측정 전 기본 시작 = 2026-05-25T00:00Z | N-2. 저장소 최초 행은 I21-a에서 인덱스 MIN 조회(전체 스캔 금지) |
| B06 | BTC | 2026-09-18(fixture, B05 안) | v3.1 |
| B07 | 미확인 | CORE_BO50 TEST 창 | 날짜 미확인 → I21-a에서 세션 파일로 확정 |
| B08 | 4심볼 | 2025-04-01~09-30 LAB FINAL · 2025-03-27~31 격리 | `phase2_prereg_v1.md:25-26`. v3 사용 금지(D-34) |

- 분류 규칙: 세션 기록으로 열람 여부를 확정할 수 없는 (심볼, 창)은 **BURNED**로 둡니다.
- 결과: B03이 BTC·ETH·SOL·XRP의 2021-06-02~2026-07-30을 덮으므로, Binance perp에서 남는 FINAL 후보는 **2021-06-01 이전**과 **BNB**(B05 이전 구간, 노출 여부는 I21-a grep으로 확인)뿐입니다.

**결정 2: D-35(대표님 결정, 0 게이트)**

| 안 | 내용 | 대가 |
|---|---|---|
| **(a) 권장** | Kraken 2018-01-01~2019-12-31 BTC/ETH/XRP(현물 USD, H1 tier)를 historical FINAL 후보로 잠금 + I21-a가 확정한 미노출 Binance perp 셀(BNB, 2021-06-02 이전 ETH/SOL/XRP)을 같은 1회 개봉에 포함 | LAB Phase-2 ERA-A를 2013-10-06~2017-12-31로 줄이는 prereg v2 필요(N-3). 해당 사전 등록은 아직 미발효 |
| (b) | ERA-A는 LAB에 두고, v3 FINAL = 미노출 Binance perp 셀만 | 표본이 BNB 중심으로 편중 |
| (c) | historical FINAL 없음, forward만 | M1이 390~870일 뒤(진행률 §8, 가정) |

**(a)의 셀 조건**
- 한 셀 안에서 지도와 체결 모의는 같은 venue 시리즈를 씁니다(NEW-01).
- 4H는 Kraken 1h native에서 결정적으로 리샘플합니다. Kraken 240m native는 2024년부터만 있습니다(`phase2_prereg_v1.md:29-31`).
- 1H 봉 결측률 > 5%인 (심볼, 연) 셀은 `DATA_UNAVAILABLE`로 빼고, 1m 결측은 봉 단위로 5m 폴백 태그를 붙입니다(§C-2).
- 비용은 Binance 선물 fee(`app/fees.py:57-58`)를 씁니다. 펀딩은 §C-6 결손 가정(0.01%/8h 지불), mark는 last 1m(B_RECONSTRUCTED)입니다.
- 채택되면 forward 창은 보강 증거로 강등됩니다.

**반례 T134**: 위 BURNED 창 안의 FINAL 개봉·로드 요청 → 로더 거부.
**체크포인트**: C10-11 · C20-11.

---

## S-09 [S2] Arm A 기준선·BURNED 종료 시각

**결정**: 두 개념으로 나누고, 세 문서에 같은 문장을 씁니다.

- **기준선 창(비교 증거, 닫힘)** = 2026-09-18T08:07Z ~ 2026-09-22T22:40:29Z (`logs/v3_runtime.log:2709603` "runtime phase -> stopping").
- **Arm A 노출 창(BURNED B05, 열림)** = S-08의 B05 시작 ~ `T_stop_final`.
  - `T_stop_final` 확정 조건: `./ctl bot status` "미가동" 실측, 그리고 그 시각부터 **24h 동안 `crypto_ctl start` 마커 0**. 이때 `T_stop_final` = 마지막 "runtime phase -> stopping" 시각입니다.
  - 확정 전에는 측정 때마다 "~ 측정 시각(KST 병기)"으로 연장합니다.
- **현재 후보**: `T_stop_final` = 2026-09-23T05:24:01.159Z(stopping, `:2712425`) / 05:24:16Z failed. 확정할 수 있는 가장 이른 시각은 2026-09-24T05:24:16Z입니다.
- **태그**: 22:40:29Z~`T_stop_final` = "기준선 밖·BURNED 안"입니다. 22:49:36Z 기동분(`:2709606`)과 04:15:35Z 기동분(`:2710638`)이 여기에 들어갑니다.
- v3.1과 Rust의 "01:10:04Z 종료"와 "22:40:44Z 정지 공백"은 폐기합니다. 로그 실측은 22:40:29Z이고, 01:10 이후에도 재기동이 있었습니다.

**위치**: v3.1 §H-0·§L-5 SAF-20 · Rust §5-6·§6-1 · 진행률 C10-01·C10-02 · 데이터 §8 끝 경계 · PLAN I20 수용 문구("정지 실측 시각 + 24h 마커 0").

---

## S-10 [S2] dual-run 동안 Arm A 저장소 증가 → D-36

**결정 D-36(대표님 결정, 0 게이트). 권장안 (a):**
- **Arm A 라이브는 I20에서 영구 정지**합니다.
- **I36 재정의**: "기준선 창 입력으로 v3를 재생한 결과 vs 봉인한 Arm A 원장(같은 기준선 창)의 divergence census, 비게이트". Arm A 라이브와 Arm A forward 재생은 둘 다 하지 않습니다.
  - Arm A 재생을 하지 않는 이유: 과거 Arm A 재생 run 하나가 22GB였습니다(`replay-cd259c4ab1da71d9`, 데이터 §1-1).
- PLAN:70 I36 문구 "동일 기간"은 "기준선 창"으로 바꿉니다.
- Rust §3-10 "P6 dual-run 동안 Arm A kill.py → v3 inbox fan-out"을 삭제합니다. kill 입력은 S-11의 단일 함수로 대체합니다.
- **C10-02 추가 조건**: `T_stop_final` 이후 24h 동안 `data/auto_trade_runtime/*.sqlite3*` 파일 크기 합의 변화가 0바이트여야 합니다. 재기동 주체 차단(C10-03)이 선행 조건이며, 오늘까지 미확인 재기동이 2회 있었습니다.

대안 (b): Arm A 라이브를 유지하려면 I20-b 하위 승인 작업으로 다음을 둡니다.
- `liquidation_estimates.prune` 호출 배선(현재 호출자 0)
- capture_completeness 상한
- runtime `VACUUM INTO`
- Arm A 일 증가 상한 1GB(가정)와 초과 시 정지

---

## S-11 [S1] kill 입력 경로 단일화

**결정**
- **단일 함수**: `operator_command(mode ∈ {KILL_ENTRIES, KILL_FLATTEN, KILL_CLEAR}, reason, source)`.
  - 위치: `python/src/crypto_contracts/operator_inbox.py`(stdlib sqlite3만 사용).
  - 스키마: `rust/crypto-domain/schemas/control/operator_command.v1.json`. 이 함수가 inbox를 없으면 만듭니다.
- **Arm A 시기 진입점**: Arm A의 기존 병목 지점 2개에만 배선합니다(N-5).
  - `storage.kill.trip_manual`(kill.py:1497): Arm A 저장소에 먼저 기록한 뒤 `operator_command(KILL_FLATTEN)` 호출.
  - `storage.kill.clear_manual`(kill.py:1554): 같은 방식으로 `KILL_CLEAR` 호출.
  - 두 병목 지점을 거치는 경로: CLI `kill-manual`·`kill-clear`, 텔레그램 `/kill`·`/killall`·`/killclear`·`/killoff`.
  - KILL_ENTRIES 수동 입력을 위해 `kill-manual --entries-only` 플래그를 추가합니다.
  - 이 Arm A 변경은 **10%에서 커밋**합니다(C10-14 신설). I30-a의 `legacy_git_sha` 고정(C30-11) 전이어야 합니다. S0 구역이므로 astra + safety-auditor 검수를 거칩니다.
- **정본 명령**: AGENTS §1의 `kill-manual/kill-clear`는 P7까지 그대로 유효합니다. P7(C100-10)에서 `python/.venv/Scripts/python.exe -m crypto_contracts.operator {kill-entries|kill-flatten|kill-clear} --reason`으로 문구를 바꿉니다. 지침 수정이므로 대표님 지시로만 합니다. I35 이후 v3 텔레그램도 `operator_command`를 호출합니다.
- **호출자 허용목록 시험**: `operator_command`를 호출하는 곳은 {kill.py 2곳, v3 surface 텔레그램, P7 CLI}뿐이고, inbox 파일을 직접 여는 코드는 0이어야 합니다(`python/tests/test_operator_inbox_single_writer.py`).
- **v3 부팅·권한 규칙**(Rust §3-10에 추가)
  1. genesis AuthorityState = `KILL_ENTRIES{epoch 1, reason "genesis"}`. Arm A 래치 reason은 기록만 합니다.
  2. 이후 상태는 체크포인트에서 복원합니다.
  3. inbox 행 중 `requested_at ≥ genesis_at`인 것만 seq 순서로 적용합니다. genesis 전 행은 기록만 하고 적용하지 않으므로 v3가 생기기 전의 kill-clear가 v3 가동 동의가 되지 않습니다.
  4. inbox가 없거나 판독 불가 → 현재 mode가 CLEAR이면 `KILL_ENTRIES{reason "inbox_unreadable"}` + 알림. KILL_FLATTEN을 자동으로 푸는 경로는 0입니다.
  5. 신규 위험은 inbox `KILL_CLEAR` 행(대표님)이 적용된 뒤에만 허용합니다.
- **기록 실패 처리**: inbox 기록이 실패하면 CLI는 exit ≠ 0으로 끝나고 텔레그램은 실패를 회신합니다. `./ctl bot status`는 Arm A epoch와 v3 AuthorityState를 나란히 보여 주고, 불일치하면 🚨를 띄웁니다(W23).
- **반례**: **T127**(gap 표기 T43b) 첫 부팅(inbox 행 0 ∨ 부재 ∨ Arm A 래치 ON) → 신규 0, KILL_CLEAR 뒤에만 신규. **T128** 가동 중 inbox 판독 불가 → 다음 step KILL_ENTRIES, 보호·축소 유지, FLATTEN 자동 해제 0.
- **체크포인트**: C10-14(배선) · C60-07(T127c) · C90-10(T127·T128 E2E).

---

## S-12 [S1] 라이브 mark 폴백 사슬

**결정**: 계약으로 적습니다(v3.1 §F-2 라이브 문장과 §C-6 MARK 행 교체).

| 순위 | 원천 | 1m OHLC 생성 | 태그 | 이 호스트 |
|---|---|---|---|---|
| S1 | WS `markPrice@1s` | 1초 집계 | MARK_WS | no_delivery(ctl census) |
| S2 | REST `premiumIndex` 5초 폴링(`# unverified initial`, 가중치는 I34-a 확인) | 샘플 극값 | MARK_SAMPLED | 작동(ctl "scan mark") |
| S3 | REST `/fapi/v1/markPriceKlines` 1m | 공식 1m | MARK_OFFICIAL | 미확인. **v3 `PublicEndpoint` enum에 신규 등록 필요**(N-6) |
| S4 | REST `klines` last 1m | 공식 last | LAST_1M(B_RECONSTRUCTED) | 작동(Arm A 사용) |

**분 단위 판정 규칙(닫힌 1m 봉마다)**
- 마감 시점 판정 원천은 S1, 없으면 S2입니다.
- S2만 있는 분은 `trigger = S2 관통 ∨ S4 관통`(보수 합집합, 태그 `PROT_UNION`)입니다. 이유: 샘플은 봉 중간 극값을 놓칩니다.
- 마감 +60초 안에 S3를 받으면, S3가 관통을 보이는데 앞선 판정이 놓친 경우 **소급 체결 `_LATE`**를 기록합니다. 체결 키는 (campaign, stop_version) 멱등입니다.
- 체결가는 v3.1 §F-2 식입니다: `min(E_rt, 관통 1m 시가) − slip`(롱). 그 분에 판정한 원천으로 계산합니다.

**결손 처리**
- 한 분에 대해 마감 +60초까지 S1~S4 전부 없으면 해당 심볼은 **신규 0**(`MARK_UNAVAILABLE`) + 알림입니다.
- 원천이 복구되면 밀린 분을 순서대로 판정합니다. 미평가로 남는 분은 0입니다.
- 원장에는 원천 전이(`ProtectionSourceChanged`, 히스테리시스 60초)만 기록합니다. 분마다 쓰지 않습니다(ARCH §3 per-tick 쓰기 금지).

**재생**
- 과거 = 아카이브 markPriceKlines 1m(A_OFFICIAL, `dataset.py:17`).
- 라이브 녹화 Tape = 녹화된 원천을 그대로 씁니다.

**반례**
- **T129**(gap 표기 T47b): 4원천 10분 결손 중 가격이 E를 관통 → 먼저 복구된 S4로 소급 체결. 체결가가 식과 같고 태그는 LAST_1M. 나중에 S3가 복구돼도 재체결 0. 손실 > R0_plan이면 `PROTECTION_SLIPPAGE_EXCESS`.
- T47은 유지합니다.

**체크포인트**: C80-03(T129c) · C80-10(census 기대값: S1 MISSING · S2 READY · S3 실측) · C90-09.

---

## S-13 [S2] 증거금·레버리지·MMR 모형

**결정**: v3.1 §H-1에 다음 행을 추가합니다.

| 키 | 값 | 근거 |
|---|---|---|
| `risk.margin_mode` | ISOLATED | `venue_bracket.py` docstring "margin_mode is fixed isolated" |
| `account.shadow_equity_init` | 10,000 USDT(대표님 변경 가능) | `storage/effect_store.py:976` `shadow_seed_equity: float = 10_000.0` |
| `account.equity_basis` | `Equity_snapshot = init + Σ실현(수수료·펀딩 차감) + min(0, Σ미실현@R3 mark)`. 미실현 이익은 제외하고 미실현 손실은 반영(보수적) | 신규 |
| `risk.max_leverage` | 10 | `risk/models.py:60` `max_leverage: int = 10` |
| `risk.leverage_rule` | `L* = min(max_leverage, isolated_stop_leverage_cap(stop = E_rt, buffer = stress_slip + 0.5·A_s))`. 청산가가 E보다 바깥에 남는 **최고** 레버리지. `L* < 1` → DENY `LIQ_BEFORE_EMERGENCY`. PYRAMID 때는 합산 포지션으로 재산출 | `risk/liquidation.py:66` "Return the highest leverage whose planned stop remains above MM+buffer". Arm A 실측에서 최저 레버리지 솔버가 증거금을 다 써 1포지션에 갇힘(`storage/config.py:222-225` "$2,666→$3,035→$44→deny 52건") |
| 청산가 | 롱 `(q·P̄ − m)/(q(1 − mmr))`, 숏 `(m + q·P̄)/(q(1 + mmr))`, `m = q·P̄/L*` | `risk/liquidation.py:28-29` |
| 증거금 물리 한도 | `Σ isolated margin + Σ 예상 수수료 ≤ Equity_snapshot`. 위반 → allocate `CAPACITY_RANKED_OUT` | S-02 |
| `risk.max_total_margin_fraction` | **D-8 A군 정책 플래그**(기본 off, 측정만) | Arm A 0.50(`config.py:213`)은 heat류 자동 차단이라 D-8에 따라 비활성 |
| MMR 표 `mmr_table.v1`(InstrumentSpec, provenance C_MODELLED) | BTC 0.004 · ETH 0.005 · SOL 0.010 · XRP 0.006 · **BNB 0.010** · cum = 0 · 단일 티어. 심볼 명목 > `venue.max_notional_usdt` → DENY(티어 미상) | `venue_bracket.py:_MEASURED_MMR_BY_SYMBOL`, `_CONSERVATIVE_FALLBACK_MMR = 0.01`, `maintenance_amount 0.0`. leverageBracket은 SIGNED라 조회 0(`:3`) |

- Rust `instrument.rs`의 InstrumentSpec에 `mmr: Rate`, `mmr_cum: Money`, `mmr_table_version`을 추가합니다.

**반례**
- **T131**: BNB 행 적용, L*가 E-먼저 조건을 만족하는 최고값인지, L* < 1이면 DENY.
- **T132**: 미실현 이익은 R0_plan을 늘리지 않고, 미실현 손실은 줄인다.
- T84·T14는 이 표를 씁니다.

**체크포인트**: C60-03(T132) · C60-05(T131·T84·T14).

---

## S-14 [S2] 본전·부분익절 계약(CON-06)과 PB04(CON-21)

**결정**: v3.1 §J에 행을 추가합니다.

| STRATEGY 줄 | 교체 |
|---|---|
| :1113 목표 열 "보호선 = sTF 확정 스윙 − ε, 1R 미만 BE 금지, …" | "보호 = §F-2 2선(S_close 구조 ratchet: 새 k_trail(2) 스윙 − ε, R 문턱 없음 · E_rt), 익절 = §F-4(TACTICAL resting T_near + 0.10·A_pin), 러너 = 규칙 C(D-25)" |
| :1944 판정 "계약/정책" | 항목별로 나눕니다. "1R 미만 BE 금지" → **기각**(D-25·§F-4, 비교는 절제 ⑦ arm B) · "부분익절 ≥2R" → **기각**(T1 TACTICAL, room_min_r 0.8~1.2) · "트레일 3종 중 1" → 채택(k_trail 구조 트레일) · "레인지 트레일 금지" → **R07 잔여 절제 ⑲**(RANGE 출처 캠페인 ratchet off), M1 전 기본값 = §F-2 적용 · "타임스톱" → 채택(§F-8) · "MFE 반납 20~40%" → 규칙은 기각하고 지표로 채택(§F-7) |
| :916 `mgmt.be_fallback_mfe_r 0.75` 근거 열 | "D-2 비교 arm 전용(절제 ⑦ B). 정책 경로에서 읽는 코드 0" |
| :1794·:1795 proof_r 행 | S-15 §20 교체에 흡수 |

**D-37(대표님 결정): PB04**
- 충돌: STRATEGY:1910 "CORE 5종에서 PB04 주력 보류 → 연구군" vs v3.1 §D-0 rank 2행(RANGE 출처 SB·RF = 주).
- **권장 = v3.1 유지(주 카드).**
  - :1910 판정을 "외부 문헌 가설, 이 시스템 실측 아님 → 절제 ⑱(RANGE 행 SB/RF = 부)로 비교"로 바꿉니다.
  - 이유: 부 카드로 두면 SCOUT가 0이고 크기가 ×0.7이라, 이미 0건인 밀도(v3.1 §I-1a)가 더 떨어집니다. 대표님의 4시나리오 중 지지 반등과 돌파 실패의 주 무대가 RANGE입니다.

---

## S-15 [S2] 논지·사이징·관리 매트릭스(CON-07·08·10)

**D-38(대표님 결정): R7 상위 TF 반대 구조. 권장 = 강등**

| v3.1 위치 | 교체 |
|---|---|
| §F-1 HARD_INVALIDATION | "상위 TF 반대 구조 CONFIRMED" 삭제 |
| §F-1 THESIS_DEGRADE | 같은 조건 추가 |
| §F-3 R7 | `상위 TF 반대 구조 CONFIRMED(1H 카드 = 4H, 4H 카드 = D1) → 증가 취소, runner_fraction := 0(다음 T 사건부터 TACTICAL 100%), PROMOTE·PYRAMID 금지, HOLD` · reason `HTF_REVERSAL_DEGRADE` |
| §F-11 | `HTF_REVERSAL` 청산 사유는 절제 ⑰(EXIT arm)에서만 사용 |
| STRATEGY:1803 §20 행 | "원 논지 사망 → EXIT" 삭제(§20 전체 교체) |

- 근거: 구역이 버티는 동안 청산하면 논지 단일 정의(§A-1)와 모순되고 대표님의 "조기 손절" 고통을 재현합니다. 손실은 E로 1R 안에 묶여 있습니다. 러너를 0으로 두면 "수익 반납"도 막습니다.
- 반례 **T133**: 1H SB 보유 중 4H 반대 구조 확정, 구역 유지 → EXIT 0, runner 0, PYRAMID 0. 이후 짝 발화 때만 EXIT.

**§23 행 판정 교체**
- :1905 "정책 | 레그 사이징 기본식" → "연구 후보(R06). 사이징 기본식은 RISK-00 `R0_plan ÷ u(P)` 하나(§E-3)".
- :1906 → "연구 후보. EVID-04 통과 전 크기에 확률 사용 금지(v3.1 I14)".

**§20 전체**
- "§F-3 결정 목록 + §F-4 T 매트릭스가 정본"으로 선언합니다.
- §20-0~§20-5 표는 삭제하고, 그 자리에 "`build_cryptoplan.py`가 §F-3·§F-4에서 생성하는 파생 표(수기 편집 금지)" 한 줄을 둡니다(D08-b).
- §20-1 기본 행(:1777 "모든 경우 ENTER/BUILD/PYRAMID 금지 … WAIT")도 삭제합니다. 기본은 R19 HOLD이고, 미지원 조합은 R10 `UNKNOWN_UNSUPPORTED`로 증가만 차단합니다.

**v3.1 K-1에 "CON 처분" 열 추가**: 입력에 원문이 있는 CON만 채웠습니다.

| CON | 처분 |
|---|---|
| CON-06 | S-14 |
| CON-07 | S-15 D-38 |
| CON-08 · CON-10 | S-15 |
| CON-09 | ARCH §2 AuthorityState(C00-08) |
| CON-19 | S-16 |
| CON-20 | 진행률 C00-05 |
| CON-21 | S-14 D-37 |
| CON-24 | S-12 · C80-10 |
| CON-25 | S-13 |
| CON-27 | S-04·S-05 |
| CON-29 · CON-30 | C00-06 |
| CON-31 | C00-11 |

나머지 CON 번호는 원문이 이 입력에 없어 **미확인**입니다. lead가 C00-04에서 채웁니다.

---

## S-16 [S2] CONVICTION 모순(CON-19)

**결정**: v3.1 §C-6의 "1m·BOOK MISSING" 행을 둘로 나누고 "CONVICTION 미승격"을 삭제합니다.

| 능력 | 상태 | 카드 규칙 |
|---|---|---|
| 1m | MISSING | TOUCH 시각 = 5m 마감. SCOUT = 5m 사건만(1m SWEEP_RECLAIM 불가) |
| BOOK | MISSING | 페그 없이 경계 고정가(롱 `min(hi + 0.15·A, p*)`, 숏 `max(lo − 0.15·A, p*_short)`). 체결 arm은 TOB·trade-through만(큐 arm 불가) |

- 두 경우 모두 **CONVICTION은 §E-1 자격(sTF 새 HL > I ∧ build zone)으로 정상 평가**합니다.
- T42 문구 교체 + **T136**: BOOK만 결손이면 1m SWEEP_RECLAIM SCOUT 허용·경계 고정가. 1m·BOOK 모두 결손이면 5m SCOUT. 두 경우 모두 CONVICTION 25% 정상.

**체크포인트**: C60-02.

---

## S-17 [S2] 시행 예산 모순

**결정**: R07-a 사전 등록 목록(선택 가능한 설정 = DSR의 N)을 다음 **38개**로 고정합니다. 기준 설정에서 1요인씩 바꾸고, 상호작용 모서리만 예외입니다.

| # | 축 | 값 | 개수 |
|---|---|---|---|
| 1 | 기준(v3.1 §H-1 초기값) | — | 1 |
| 2-4 | room_min_r (WITH/NEUTRAL/AGAINST) | 0.6/0.8/1.0 · 1.0/1.2/1.4 · 1.2/1.4/1.6 | 3 |
| 5-6 | mgmt.emergency_m | 0.35 · 0.75 | 2 |
| 7-9 | 러너 ⑦ | A · B · 하위 TF 트레일 | 3 |
| 10 | ⑧ 거부형 논지 1봉 | — | 1 |
| 11 | ⑨ 돌파형 mid 1종가 | — | 1 |
| 12-13 | map.core_cap | 0.75 · 1.5 | 2 |
| 14-15 | map.fatigue_tau_max | 2 · 5 | 2 |
| 16 | ⑭ 단일 상위 TF 피벗 MAJOR만 blocking | — | 1 |
| 17-18 | map.link | 0.35 · 0.75 | 2 |
| 19-21 | 페그 ⑩ | 0.35 · 0.5 · 확인 뒤 게시 | 3 |
| 22-23 | mgmt.k_trail | 1 · 3 | 2 |
| 24-25 | horizon(1H/4H) | 48/40 · 120/100 | 2 |
| 26-27 | κ | 0.15 · 0.40 | 2 |
| 28 | ⑰ R7 EXIT(D-38 대안) | — | 1 |
| 29 | ⑫ T1_NEAR_REJECT 끔 | — | 1 |
| 30-33 | ⑦{C,B} × ⑧{2봉,1봉} × ⑭{엄격,MAJOR만}에서 2요인 이상 바뀐 모서리 | — | 4 |
| 34-35 | lsm.eps_k | 0.15 · 0.40 | 2 |
| 36-37 | lsm.n_arm | 1.0 · 2.0 | 2 |
| 38 | ⑱ RANGE 행 SB/RF 부 카드(D-37 대안) | — | 1 |

- 나머지 파라미터(pivot_k, lookback, member_w, near_major, accept·dwell·shape·depart, sweep_reclaim, cost_multiple, stage_split ③, build_zone, liq_buffer, runner_fraction ⑤, tp_offset ⑮, add_risk, checkpoint_ext, ⑬ ⑯ ⑲)는 `# unverified initial`로 고정하고 **R07 잔여(M1 이후)**로 둡니다.
- 선택에 쓰지 않는 귀속 절제(EVID ①~⑥, ⑪, 비용 스트레스 ⑥)는 N에 넣지 않습니다. 그 결과로 동결 설정을 바꾸면 사후 확장이므로 금지합니다.
- 선택 기준(사전 등록): RESEARCH 창 D-1식 일 로그수익 하한(arm ③)의 DSR 조정값 최대. 동률이면 바뀐 파라미터가 적은 쪽을 고릅니다. VALIDATION에서는 선택안 vs 기준을 1회만 확인합니다.
- v3.1 §H-1 "R07 격자" 열 제목은 "후보 격자(사전 등록 시 R07-a 목록에서만 사용)"로 바꿉니다.
- **T135**: 목록 밖 config_hash로 재생을 요청하면 `crypto-runtime replay`가 거부합니다(N 초과 방지).

**체크포인트**: C90-03.

---

## S-18 [S2] 경제성 조기 판정 부재

**결정: C50-14 신설**. 50% 눈금의 check입니다. check가 green이 되는 조건은 보고서 산출이고, 결과 판정은 60% 착수를 막는 조건으로만 씁니다.

- **명령**: `crypto-runtime replay --stage scenario --run-manifest <m>`. map·scenario만 돌리고 캠페인·섀도우는 0입니다.
- **범위**: 5심볼 × {1H, 4H}. 창은 BURNED ∪ RESEARCH만 씁니다. VALIDATION과 FINAL은 로더가 거부합니다(T27′·T134).
- **카드별 산출**: 생성 시각, 정렬, rank, 생성 시 net_room_r, T1_near, E, TRIGGERED 시각. 그리고 TRIGGERED 이후 1m 봉에서 먼저 닿은 쪽을 기록합니다.
  - T1_near 선도달 / E 선도달 / horizon_bars 안 미도달(TIMEOUT).
  - **같은 1m 봉에 둘 다 닿으면 E 선도달**로 셉니다(보수).
- **리포트**: `python/src/crypto_research/early_edge.py`. (심볼, sTF, 정렬)별 n, T1 선도달률 p̂(Wilson 95%), E 선도달률, TIMEOUT률, 중앙 net_room_r W̃, 월당 카드 수.
- **사전 등록 계속 조건**: WITH ∧ PRIMARY 카드를 심볼·sTF에 걸쳐 합쳐서 판정합니다.
  - `n ≥ 30 ∧ p̂ ≥ p_be(W̃, L=1) − 0.05`, 여기서 `p_be = 1/(1 + W̃)`. 예: W̃ 0.8이면 50.6%입니다.
  - `n < 30`이면 D-32(밀도) 결정을 요청합니다.
  - `p̂` 미달이면 **60% 착수 전에** D-24·D-32 결정을 요청합니다. 그동안 막대는 50%에 멈춥니다.
- **한계**: 체결, 러너, 비용 경로를 뺀 필요조건 선별이고 M 판정이 아닙니다. 결과를 보고 R07-a를 설계하는 것은 RESEARCH 창에 한해서만 허용합니다.

---

## S-19 [S2] crate 책임: 데이터 수신·기록 주체

**결정**
- 데이터 §4 "소유" 열을 세 칸으로 나눕니다: **수신 = crypto-runtime::live · 기록 = crypto-store(레이크·Tape 봉인·원장) · 해석 = crypto-data**.
- 데이터 §3-1 HOT 링: 구조 = `crypto-data::bars::BarRing`(순수), 인스턴스 소유 = crypto-runtime kernel.

**ARCHITECTURE.md §1 행 교체문**(D08 diff)

| 행 | 새 문구 |
|---|---|
| 2 crypto-data | "IO 없음. EventEnvelope 검증 · PIT FactStore · 봉 SSOT(집계·리샘플·확정/잠정·revision) · 호가 상태(snapshot+diff 적용·resync 판정) · 파생 상태 · 능력 판정 · mark 시리즈 · barrier 상태기계 \| 의존: domain" |
| 7 crypto-store | "레이크 Parquet 유일 writer(과거 적재·Tape 봉인·compaction)·reader·봉인·content hash · SQLite 원장 writer(lockfile + BEGIN EXCLUSIVE)/reader(RO) · 체크포인트 파일 · holdout 원장 검증 · readmodel 세대 파일 · 보존 레지스트리 강제. DataFusion = 비기본 feature `sql`(소비자 0) \| 의존: domain" |
| 8 crypto-runtime | 기존 문구 + "feature `live`: 공개 WS/REST 수신(Binance USDⓈ-M, `PublicEndpoint` 허용목록) · Tape write-ahead · 정비 태스크" |
| 9 crypto-surface | 의존 "domain, store" → "domain(+arrow IPC 읽기)" |
| 10 crypto-py | 의존 "…, runtime" → "domain, data, map, scenario, campaign(+arrow)" |
| :38 의존 방향 | "`store`는 잎 crate(누구나 의존 가능…)" → "store는 domain에만 의존한다. 커널 crate(data~shadow)는 store에 의존하지 않고 runtime만 store를 쓴다. surface·py는 store·runtime에 의존하지 않는다"(Rust §2-1 정정문) |

- Kraken·Deribit 라이브 어댑터는 레지스트리(S-05)에 소비자가 없으므로 뺍니다. Kraken 과거 자료는 `crypto_etl` 다운로드 + store ingest로만 들어옵니다.

---

## 반영 순서 (D08 diff 1회, 이번 작업 파일만)

1. **STRATEGY**
   - §0에 D-33~D-38을 추가합니다.
   - §3 §C-6 두 행을 반영합니다(S-16).
   - §6 §F-1·§F-3 R7을 반영합니다(S-15).
   - §12 §H-1에 S-13 행을 추가하고 격자 열 제목을 바꿉니다(S-17).
   - §13에 T126~T137을 추가하고 T42를 수정합니다.
   - §14 :1113, §20 전체, §23 :1905·:1906·:1910·:1944를 고칩니다.
   - §I 수량을 양자화합니다(N-1).
2. **ARCHITECTURE**
   - §1 행 2·7·8·9·10과 :38을 고칩니다.
   - §2에 CampaignView·ThesisSignal·AuthorityState를 추가합니다.
   - §3에 저장 계약표(S-04)와 레지스트리(S-05)를 넣고 DataFusion 행을 고칩니다.
   - §5 hash 문장을 고칩니다.
3. **PLAN / plan**
   - I20 수용(S-09), I28 OFI 문구, I33-p(S-07), I36 재정의(S-10)를 반영합니다.
   - C10-14·C50-14를 신설하고 T73을 이동하며 디스크 게이트를 115GB로 바꿉니다.
4. **Rust·데이터·진행률 설계 문서**: S-01·S-03·S-04·S-06의 삭제 문구를 적용합니다.
5. **AGENTS §1 문구**: P7까지는 변경이 없습니다. P7에서 변경할 때는 대표님 지시가 필요합니다.

## 미확인

- CORE_BO50 TEST 창과 support_bounce 창의 정확한 날짜
- Arm A 저장소 최초 행 시각
- BNB와 2021-06-02 이전 ETH/SOL/XRP perp의 노출 여부와 상장일
- 이 호스트에서 `markPriceKlines` REST 응답 여부
- premiumIndex 폴링 가중치
- Kraken 2018~2019 (심볼, 연)별 1H 결측률
- 봇 재기동 주체(2회)
- 디스크 급감·급회복 원인
- 입력에 원문이 없는 CON 번호의 내용

## 관련 파일

- C:/Users/ddolm/orca/crypto/STRATEGY.md (916, 1113, 1777, 1794-1795, 1803, 1905-1906, 1910, 1944)
- C:/Users/ddolm/orca/crypto/ARCHITECTURE.md (28-38, 67-83)
- C:/Users/ddolm/orca/crypto/PLAN.md (53, 70)
- C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/storage/kill.py (148, 1497, 1554)
- C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/storage/telegram_desk.py (1109-1117, 1128-1132)
- C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/__main__.py (407-411)
- C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/venue_bracket.py (1-81)
- C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/liquidation.py (28-29, 66)
- C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/models.py (60)
- C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/storage/config.py (213, 222-225)
- C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/storage/effect_store.py (976)
- C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/storage/market_data.py (15-49)
- C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/research/replay/dataset.py (16-24)
- C:/Users/ddolm/orca/crypto/data/replay/datasets/ (14개, manifest 없는 것 4개)
- C:/Users/ddolm/orca/crypto/research/lab/strategy_campaign_bt/alpha/zoo/phase2_prereg_v1.md (1, 24-26)
- C:/Users/ddolm/orca/crypto/research/lab/strategy_campaign_bt/data/frozen/manifest.json
- C:/Users/ddolm/orca/crypto/logs/v3_runtime.log (2, 2709603, 2709606, 2710638, 2712425-2712426)