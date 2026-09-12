---
type: research
status: active
updated: 2026-08-01
component: 11_replay
---

# 11_replay 자료조사 (착수 실측 — R0에서 확장)

## 확인된 기존 자산 (2026-08-01 실측)
- 설계: `01_flow_V3/REPLAY_LAB_DESIGN.md`(705줄, 코덱스) — 제품정의·virtual runtime·PIT·DatasetManifest·모드(CLI) 완비. 미구현.
- 재사용 후보 코드: `execute/shadow.py`(결정론 fill)·`execute/queue_model.py`(passive)·`observe/capture.py`(프레임 조립)·`learn/{trials,acceptance}.py`(홀드아웃·판정 — 2026-08-01 durable/결함 봉합 완료).
- 문제 SSOT: `SYSTEM_AUDIT.md` 11계층(③정의만/④없음/⑤틀림 31절) + `CODEX_SYSTEM_DESIGN.md` PROBLEM-00-01~05.
- 환경: swiftc 6.3.1 arm64 실재(`/usr/bin/swiftc`) — 네이티브 앱 셸 설치 0으로 가능.
- 렉 단서: 대시보드 `/api/crypto/v3_status` 15s+ 무응답 1회 실측(2026-08-01) — 프로파일 필요.
- 봇 상태: 정지(포지션 0 · kill 래치 `drawdown:limit` epoch 177 잔존).

## R0-1 — REPLAY_LAB_DESIGN 판정 요지 (2026-08-01 · 전문은 조사 에이전트 산출, lead 채택)

- **가능성 확정**: 도메인 01~08 판정 로직에 벽시계 직접 호출 0건 — virtual clock 차단 지점은 실질 `app/ticks.py:312` 한 줄. `test_shadow_e2e_smoke.py`가 이미 실조립+가짜 transport+핀 시계로 종단 완주(선례).
- **필수 계약 2**: ①HistoricalTransport의 `received_monotonic`과 VirtualClock 합성 monotonic은 **같은 좌표계**(아니면 `observe/quality.py:102` cache_age로 전 필드 STALE→진입 0) ②replay 조립 시 **inert notifier 명시 주입**(미주입 = `notify_startup` 무조건 발신 → 대표님 폰 알림).
- **데이터 판정**: 1차 소스 = Binance 공개 아카이브(data.binance.vision) — klines(2019-12~)·markPriceKlines·fundingRate·metrics(OI/LSR/taker 5분)·bookTicker·bookDepth(2023-01~). 파생지표 REST는 30일 한계라 아카이브 필수. 로컬 관측 store는 보존 3일/30일 → 데이터셋 소스 부적격(fidelity 교차검증용). 재구성 불가 = forceOrder 청산 스트림·매크로/뉴스/GEX → 해당 무기는 replay 영구 abstain.
- **설계 정정 5(문서 stale)**: SqliteTrialLedger 기존재(신설 금지) · bookDepth 아카이브 실재(SYNTHETIC 강제 과보수) · LSR/taker도 30일 한계(OI만이 아님) · 08 동적 격자 재현 기각(StrategyBundle 확정 — **2026-09-03 (b) 개정: 격자 재현이 리플레이 기본 채점이 됨**, 기각 기록은 역사) · maker/queue_model 기각(프로덕션 taker-only).
- **재사용 확정(신설 금지)**: simulate_aggressive_fill·simulate_protective_triggers·app/fees·capture+builder watermark·risk/engine·scan_disposition/risk_decisions 분모 plane·SqliteTrialLedger·AcceptanceSpec.
- **lead 판정 3건 확정**: 패키지=`auto_trade/replay/` 단일 · 매뉴얼 실행기=`manage/playbook.py` 프로덕션 소유 · `ticks.py:312` 수정은 R1-2+2렌즈.

---

## 2026-09-08 — S06 사전 프로파일 (lead, cProfile, ETHUSDT 2026-08-02~31 데이터셋, step 5m, warmup 6048, max_ticks 240, 격리 runs_root)

| 항목 | 값 |
|---|---|
| 240 틱 벽시계 | 약 64s (`run_replay` cumtime 64.48s) → **≈ 267 ms/틱**(단일 심볼) |
| `app/scan.py:_scan_symbol_sync` | 240회 44.0s = 183 ms/틱 (틱당 스캔이 지배) |
| ├ `observe/capture.py:build_symbol_frame` | 240회 24.1s = 100 ms/틱 (6TF 캔들 프레임 조립) |
| ├ `app/scan.py:_judge_frame` | 240회 19.6s = 82 ms/틱 |
| │ └ `levels/book.py:build_level_book` | 273회 15.7s = 58 ms/호출 (레벨북을 매 틱 재계산) |
| `replay/driver.py:_drive` | 1,681회 25.3s |
| `app/boot.py:close_store` | 1회 **25.0s**(런 종료 체크포인트 — 짧은 런에서 비중 큼) |
| asyncio/thread join 대기 | 스레드풀·프로액터 대기가 cumtime 상단을 차지 — 실제 CPU 는 스캔 경로 |

시사점(S06 계약 입력, 결정 아님): ①틱당 비용의 약 2/3 가 프레임 조립+레벨북 재계산 — 확정봉 캐시·증분 레벨북(변경된 봉만 갱신)이 1차 가속 후보 ②`close_store` 25s 는 런당 고정비 — 배치 런에서 store 체크포인트 전략 검토 ③30일 5m = 8,640틱 × 267ms ≈ 38분(멀티심볼이면 심볼 수 배) — S04 멀티심볼 설계 시 심볼별 프레임 조립을 공유 시계에서 병렬화할지 결정 필요. 동일 입력·경로·결과 digest 보존이 가속의 완료 조건(§11 S06).

> ⚠️ **위 표의 수치는 읽을 때 주의**(2026-09-09 S06 실측 정정): 이 프로파일은 `cumtime` 을 인용했는데,
> 리플레이는 스캔을 스레드풀에서 돌리고 **하나의 `cProfile.Profile` 이 여러 스레드의 이벤트를 함께 받으므로
> cumtime 이 스레드 간 겹침으로 부풀어 있다**. 같은 프로파일에서 `build_volume_profile`(271.5s) +
> `build_naked_poc_facts`(179.6s) 의 합이 그 유일한 호출자 `build_level_book`(315.8s)을 넘고,
> `sqlite3.Connection.close` 는 cumtime 577.7s 인데 tottime 은 0.94s 다 — 둘 다 논리적으로 불가능하다.
> **따라서 `267 ms/tick`·`close_store 25s` 는 배분 증거가 아니다.** 아래 S06 baseline 은 같은 이유로
> **tottime(자기 시간, 가산적)** 과 **런 전체의 프로세스 CPU 시간**만 인용한다.

---

## 2026-09-11 — 반복 입력 캐시의 실제 비용

S12 tail 한 쌍은1,149.828초가 걸렸다. 후속 재생 비용을 줄이기 위해 Sol이 실제 ETH 확정봉36좌표를
조사했다. ADX1,764요청은49내용 키, Hurst36요청은2입력으로 반복됐다. 처음의 짧은 동일 객체
측정은 ADX 후보 계산량을 줄였지만 전체 probe가 마지막 import assertion에서 실패했다.
원 자료와 한계를 [S06 조사](../../pipeline/results/session_20260911_algorithm_continuation_bundle/s06_profile/results.md)에 보존했다.

이후 ADX 후보는 정수/실수의 동일 dataclass 키가 다른 산술 결과를 반환하는 반례와, 계산에 쓰지 않는
메타데이터의 해시 불가 반례를 교정했다. 관련1,285검사와 실제 생애 동일성은 통과했지만 새 봉 객체를
포함한3교대 CPU 비교는 일관된 이득을 보이지 않았고 캐시 포화 추적 메모리는약34.8MB였다.
따라서 해당 캐시는 원본·해시·검증을 보존한 뒤 기각했다. **산술 호출 감소가 전체 비용 감소를 보장하지
않으며**, 캐시만 끈 대조에도 새 검사가 남으면 원 구현 대비 개선 폭을 과장할 수 있다.
[비교 원 출력](../../pipeline/results/session_20260911_algorithm_continuation_bundle/s06_profile/adx_cache/sol_validation.json).

다음 한정 후보는 Hurst의 실제 계산 입력인 로그수익률 튜플과 유효 lag만 재사용하는128키 캐시다.
입력의 가격형·봉 메타데이터 대신 기존 `math.log`가 산출한 값을 키로 삼고 원 R/S 산술은 유지한다.
채택 판단은 같은 새 객체·고정36좌표에서 원 함수와의 CPU·전체 결과·메모리를 별도 대조한다.
초기 색인·배치 병렬·전체 리플레이 가속률은 이 순수 계산 측정의 증거 범위 밖이다.

실행 후 Hurst 후보를 채택했다. 원 구현/캐시 CPU초는0.390625/0.3125,
0.53125/0.3125,0.765625/0.578125로3쌍 모두 감소했다. 매번 새 봉·숫자·datetime을 생성하며
조건 전체와 raw ADX/Hurst 비트가 같았고, R/S 실제 계산36→2회였다. 128키 포화 추적 할당은
2,062,352bytes(원 실행의128삽입 시점)이며 전체 RSS 보장은 아니다. 독립9체크와 관련1,267검사가
통과했고, 생애 재생의 실제 체결·관리·복기·excursion도 동일했다. 원 R/S·Anis-Lloyd·ADX 산술은
바꾸지 않았다. [원 출력](../../pipeline/results/session_20260911_algorithm_continuation_bundle/s06_profile/hurst_cache/sol_validation.json).

## 2026-09-09 — S06 baseline (S05 후, lead, cProfile tottime 기준)

**측정 조건**: `ETHUSDT_2026-08-02_2026-08-31_02afe139a22d`, step 5m, warmup 6048, `max_ticks=240`,
runs_root = `%TEMP%` 격리(저장소 무오염), `cProfile` 기본 타이머 + `tracemalloc`.
**실제 틱 = 300**(계획 240 + 마감 좌표 60). `run_id=replay-67fa9f29f2a5ebfa`,
`report.json` sha256 `9e7a3532041dd1c43bd44a835c96732cfa70da86873b5aa054d1ec61f30ab22d`.

| 항목 | 값 |
|---|---|
| 프로파일 tottime 합 | **830.3s** → 300 틱 = **2.77 s/tick** (단일 심볼, 프로파일러 오버헤드 포함) |
| RAM(tracemalloc peak) | **67.38 MB** |
| 런당 고정비 — `close_store` | **0.002s**(벽시계 직접 계측). 구 "25s" 는 위 cumtime 오염 |
| 런당 고정비 — 데이터셋 파싱 | `replay/loader.py:_parse_kline_csv` tottime 9.5s(735 파티션) |

| 함수 (tottime 상위) | 호출 | tottime(s) | 비중 |
|---|---|---|---|
| `P/levels/profile.py:62:_range_overlap_histogram` | 5,117 | 119.8 | 14.4% |
| `~:0:<method 'append' of 'list' objects>` | 25,689,591 | 79.2 | 9.5% |
| `~:0:<built-in method builtins.max>` | 20,572,046 | 77.3 | 9.3% |
| `P/observe/indicators.py:67:wilder_adx` | 15,102 | 70.8 | 8.5% |
| `~:0:<built-in method builtins.min>` | 10,415,751 | 39.7 | 4.8% |
| `P/observe/indicators.py:327:hurst_exponent` | 336 | 36.2 | 4.4% |
| `LIB/json/encoder.py:205:iterencode` | 119,229 | 28.6 | 3.4% |
| `~:0:<built-in method builtins.abs>` | 8,585,126 | 20.3 | 2.4% |
| `~:0:<method 'isoformat' of 'datetime.datetime'>` | 1,016,631 | 16.4 | 2.0% |
| `~:0:<method 'timestamp' of 'datetime.datetime'>` | 2,332,027 | 16.0 | 1.9% |

**모듈별 tottime**: builtin 343.2(41.3%) · `levels/profile.py` 136.4(16.4%) · `observe/indicators.py`
134.0(16.1%) · stdlib 52.9(6.4%) · `observe/models.py` 26.9(3.2%) · `observe/sources/binance_rest.py`
24.1(2.9%) · `levels/naked_poc.py` 13.4 · `replay/loader.py` 9.5 · `replay/transport.py` 7.6 ·
`observe/builder.py` 5.5 · `observe/conditions.py` 5.4.

**배분(읽는 법)**: builtin 상위 3종(`max`/`min`/`append`)의 호출 수 비(2:1:1)와 위치는
`_range_overlap_histogram` 의 내부 루프와 일치한다 — 즉 **VPVR 히스토그램 배분이 자기 시간 119.8s +
builtin 자식 약 120s = 런의 약 29%** 로 단일 최대 비용이다. 2위는 `classify_market_conditions` 가
매 틱 부르는 `wilder_adx`(50 회/틱) + `hurst_exponent` = 약 13%.

**3심볼 baseline**(같은 날, BTC+ETH+SOL 5년 교집합 창, step 5m, warmup 6048, `max_ticks=120` → 실제
159 틱, **프로파일러 없음** — cProfile 을 걸면 5년 시리즈 색인 때문에 첫 틱을 넘지 못한다):
프로세스 CPU **2,054.4s**(벽시계 2,208.2s) · RAM peak **1,647.8MB** · `close_store` 0.015s ·
`run_id=replay-c262354f42813c3a`. **지배적 런당 고정비는 첫 틱의 심볼별 시리즈 색인**이다
(`transport._closed_bars` 최초 접근 — 1m 만 심볼당 260만 행). `close_store` 는 고정비가 아니다.

**S06 채택 결과(2026-09-09)**: `levels/profile.py:_range_overlap_histogram` 에 내용-키
`lru_cache(256)` — 계약 창 2종에서 **run_id·report sha256 동일(byte-identical)** 이면서 프로세스 CPU
1심볼 **763.3→581.8s(−23.8%)** · 3심볼 **2,054.4→1,826.9s(−11.1%)**, RAM +8.5MB/+7.2MB, 적중률 88%.
기각 3건(측정 근거): 확정봉 프레임 메모 0.4%·RAM +7.6MB · klines 몸통 캐시 0.8% · `close_store` 무존재.
상세 = `pipeline/results/session_20260909_s06_replay_acceleration.md`.

**S06 쓰기 집합 밖의 남은 1순위(다음 슬라이스 몫)**: `observe/indicators.py:wilder_adx` — 창이 그대로인
틱에서도 15,102 회 재계산(70.8s, 8.5%) + `hurst_exponent`(36.2s, 4.4%) = 런의 약 13%. 둘 다 확정봉
창의 순수 함수이고 `warmed_wilder_adx`(`indicators.py:165-171`)가 이미 튜플 접미를 만들어 넘기므로,
이번과 **똑같은 내용-키 메모가 그 자리에 그대로 들어간다**. 두 번째는 위 시리즈 색인의 디스크 캐시화
(`replay/loader.py`) — 배치 스윕은 그 고정비를 런 수만큼 반복해서 낸다.

## 2026-09-08 — S04 사전 지도: 다중 심볼·공유 자본 리플레이 (opus researcher, 읽기 전용 · `P/`=`00_auto_trade/src/auto_trade/`)

**현 조립 경로**: `run_replay`(`replay/driver.py:466`) → `load_dataset`·`_refuse_incomplete_dataset`(`:512-515`) → config 기본 `symbols=(manifest.symbol,)`(`:517`) → **단일 심볼 강제 `_refuse_uncovered_symbols`(`:518→:791-799`, "one dataset = one symbol in v1")** → 시간축 = 그 데이터셋 klines close_time(`:530`, `loader.py:443-461`) → `_run_id`(manifest digest **1개**, `:1097-1138`) → `VirtualClock`·`_ObservedHistoricalTransport`(`:563-575`) → `build_runtime(... quarter_cooloff_seconds=0.0 :608, pooled_authority_store=True :617)` → `_drive`(`:657`): 레인 순서 scan→watch→entry→exit→manage→exit_review(`:696`)→kill(`:697`), 틱마다 `clock.advance_to(close+1ms)`(`:700`), `_refuse_dataset_gap`(`:710`), 호스트 monotonic 데드라인 86,400s(`:117`).
**단일 심볼 가정 전수**: `driver.py:517`(config) · `:530`/`loader.py:450`(전진 좌표) · `loader.py:486-508`(builders 를 manifest.symbol 로만)·`:814-817`(metrics symbol 불일치 거부) · `driver.py:1112`(run_id digest 1개) · `:836-838`(리포트 dataset_id 단수; `symbols` 는 이미 복수) · `dataset.py:292-301,377-380`(spec.symbol 단수·CORE_SYMBOLS 검증) · `batch.py:175,283,312,457,463,489`(데이터셋 1개·출력명·history 키). **transport 는 이미 심볼-불가지**(`SeriesKey` 라우팅 `transport.py:554,604,636,673,699,900`; mapping 또는 callable provider 수용 `:1107-1122`, 계약 테스트 `T/replay/test_transport.py:915`). `report.py:898,1079` 는 이미 `by_symbol`.
**공유 자본 = 이미 심볼-불가지**: `shadow_account_state` singleton(`effect_store.py:1217-1231`, seed `:913`) · 예약 행은 symbol/cluster 를 싣되 상한은 group/portfolio/cluster/margin 전역(`:1083-1104`) · `prepare`(`:4032`) `BEGIN IMMEDIATE`(`:4066`) 한 트랜잭션에서 합산·검사·INSERT → **TOCTOU 없음** · `reservation_reader.py:26-29→effect_store.py:7797` 심볼 필터 없음 · reducer 는 계좌 1행+전 포지션+전 심볼 mark(`portfolio_reducer.py:276-341`, KST `:344`) · `bootstrap.py:1144-1153` `allowed_symbols=frozenset(config.symbols)`, 클러스터 전 심볼 `"crypto-majors"`(`:174,319-320`) · kill 단일 래치(`kill.py:509-510,637-638`), entry/add rate 상한이 **`len(config.symbols)` 파생**(`bootstrap.py:1136-1143`).
**같은 가상 순간 2심볼 판정 시 깨질 수 있는 것**: ①`opportunity_gate.py:253-254,343` heat/exposure 를 배치당 1회 읽고 in-batch 차감 없음(의도 `:394-398`) — 실배분은 `arbiter.py:157-183` running budget 차감뿐, 단일 심볼에선 사실상 무발화 ②`effect_store.py:4126-4131,4152-4157,4163-4168,4186-4191` `MIN(existing cap)` 재적용(§15.4 개정 대상) ③kill 단일 래치 → 한 심볼 트립이 타 심볼 진입을 막되 귀속 미기록 ④`portfolio_reducer._mark`(`:657-713`) `MarkUnavailable` fail-closed → 한 심볼 mark 결손이 전 계좌 kill 틱을 세움.
**가상 시계**: `replay/clock.py:35-117` 벽시계+monotonic 원자 전진, 틱 안에서 시간 정지 → 한 틱의 전 심볼 프레임 동일 `captured_at`(`scan.py:864-876` 정합). 펀딩은 `funding_settlements` 를 manage 레인이 소화(`manage_execution.py:1711-1722`), KST 자정 = `portfolio_reducer.py:344`+`kill.py:509`, TTL = feasibility 30s(`bootstrap.py:1353`)·view max_age 3×scan_interval(`:1370`). 스텝(5m/15m) > TTL 이라 **봉 사이 만료·정산·자정이 관측 없이 지나감** → 전진 좌표를 이벤트축(봉 경계 ∪ 펀딩 8h ∪ KST 자정)으로 확장해야 "봉 사이 순서 보존" 성립. 데이터셋: BTC 2021-08-01~, ETH/SOL/XRP 2021-12-01~(→2026-07-30), BNB 부재 → **시작일 교집합 필수**. 봉 격자 동일이라 close_time 자연 정렬; 심볼별 결손은 transport `_latest_row`(`:1072-1078`) 가 STALE 강등, 행 전무면 `HistoricalDatasetGap` 중단.
**Market view/RS**: 앵커 BTC(`market_view.py:73`), `relative_strength :479-532` 는 앵커 부재/`bar_misaligned`/피어 0 → `no_rankable_peer` → `selection_active=False`(`:600-610`) → 게이트 **fail-open**(`opportunity_gate.py:501-542`). 즉 **현 리플레이는 V-3 유니버스 필터를 한 번도 채점하지 않았다**. 최소 활성 = 앵커 + 랭크 가능 피어 1. 배선은 이미 멀티심볼용(`scan.py:917,974-986,1019-1022`, holder 런타임당 1개 `bootstrap.py:1083,1089,1365`).
**결정론**: 보존 = `_run_id`(`driver.py:1110-1137`) · manifest digest(`dataset.py:619-641`) · `config.digest`(`config.py:560-569`, **symbols 순서 민감**) · byte-identical 리포트 테스트(`T/replay/test_driver.py:737,1741`). 새 위험 = `scan.py:1104-1118` 기본 ThreadPoolExecutor 로 심볼 병렬 → 스토어 write 인터리브가 스케줄 의존(`scan.py:1345`); 읽기는 total order(`scenario_store.py:951,1203,1402,1869` created_at+id 타이브레이크, `arbiter.py:87`) — 가상 시계에선 created_at 동일이라 타이브레이크가 유일 결정자 → 회귀 테스트 필요 · `scan_disposition.py:343` uuid4 세션 id(리포트 미유입) · symbols 순서 → **정렬 정규화**로 강제.
**테스트**: 유지 = `T/replay/test_driver.py:737,1741`(byte-identical = S04 완료 조건)·`:1630,1767`(레인 순서)·`test_transport.py:915,846`·`test_dataset.py:189,690,780`·`test_bootstrap_runtime.py:103`(이미 2심볼)·`test_ticks_clock_seam.py:79,116,250`. 재표현 = `test_driver.py:659,814,953`(2심볼 fixture 추가)·`test_batch.py:68,233,275`(헤더 symbol→universe)·`test_portfolio_reducer.py:177-178`(2심볼+mark 결손)·**`test_opportunity_gate.py:54-55`(stub arbiter 가 `heat_budget` 버림 → 공유 예산 흐름 테스트 신설 필수)**. `_refuse_uncovered_symbols` 테스트 0건.
**최소 설계**: `ReplayUniverse`(`load_universe(dirs) → manifests·callable provider(SeriesKey→심볼별 provider)·exchange_info·boundaries`, transport 무수정) · 공통 시간축 = 심볼별 `bar_close_times(step)` **교집합** + 이벤트축(펀딩·자정) · 심볼 가드는 삭제 아닌 "config 전 심볼이 유니버스에 있어야" 로 일반화 · `RuntimeConfig(symbols=tuple(sorted(...)))` · `_run_id` 의 manifest → `universe_digest`(정렬 (dataset_id,digest)) + `exchange_info_source`(데이터셋별 exchangeInfo sha 상이 실측: BTC `0378…` vs ETH `1c64…`) · 리포트 `datasets:[{id,digest,symbol}]`(REPORT_VERSION +1) · batch `--datasets a,b,c`(기존 `--dataset` 위임), 출력 `<universe_id>__<step>.json`, history 키 universe_id · **손대지 않음** = transport·bootstrap 조립·effect_store 스키마·portfolio_reducer 판정·market_view·arbiter·clock(이벤트축 확장은 driver boundaries 생성부).
**latent_coupling(S2)**: ①게이트 배치 1회 읽기+무차감 vs arbiter 유일 실차감(테스트가 버림) ②`MIN(existing cap)` 상시 발화 가능 ③kill 빈도 상한이 심볼 수 파생 → 심볼 수 다른 런은 동일 정책 비교 아님 ④`MarkUnavailable` 전 계좌 결합 ⑤uuid4 스토어 비결정론(S05/S06 스토어 digest 비교 시) ⑥2심볼 30일 5m ≈ 1.0~1.3h + close_store 25s.
**미확인**: 2심볼 동시 진입의 `ReservationCapExceeded` 실발화 빈도(표본 0) · 유니버스 다중 exchangeInfo 스냅샷 선택 규칙과 fidelity 정합 · 이벤트축 추가 시 기존 30일 런 리포트 변화 크기 · `market_view_max_age`(3×scan_interval) 의 리플레이 의미.

---

## 2026-09-08 — S04 검수 원문 (Codex gpt-6-astra dissent: 시간 계약·gap_days·≥3심볼 결정론 / opus S2 4건) — 교정 배치 입력

대표님, **공유 자본 연결과 펀딩 PIT 경계는 확인했지만, S04 완료에는 아직 동의하지 않습니다.** 시간 동작 계약이 남아 있고, 스냅샷 시차 표시에도 오류가 있습니다.

검토 기준은 `feature/v2-rebuild`, HEAD `60a07d3d`와 미커밋 S04 변경입니다. S16-e는 제외했으며 파일·운영 상태 변경은 없습니다. 아래 `P/`는 `00_auto_trade/src/auto_trade/`입니다.

**1. PIT·결정론**

- **T−1ms 좌표 자체의 lookahead는 반증됐습니다.** 드라이버가 좌표에 1ms를 더해 실제 시계를 **T**로 전진시키고, transport는 그 시각 이하의 펀딩만 제공합니다. 실제 ETH 데이터의 `2026-08-25T16:00:00.005Z` 정산을 조사한 결과, T−1ms에는 미노출, T와 T+1ms에는 노출됐습니다. KST 자정 좌표도 실제 시계 `15:00:00Z`로 복원됩니다. [universe.py:218](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/universe.py:218), [driver.py:1243](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/driver.py:1243), [transport.py:708](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/transport.py:708)
- 공통 봉 교집합과 심볼 정렬은 미래 가격을 앞당겨 공급하지 않습니다. 다만 **내부 결손 봉도 전체 유니버스의 결정 시각에서 제거**합니다. 따라서 이는 완전한 시장경로 재현이 아니라, 공통 데이터가 존재하는 좌표에서의 재현입니다. [universe.py:191](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/universe.py:191)
- **펀딩 행을 T에 읽는 것과 펀딩 반영 후 자본으로 진입하는 것은 다릅니다.** 현재 순서는 `scan→watch→entry→exit→manage→exit_review→kill`입니다. 진입은 자본을 먼저 읽고, 정산 반영은 뒤의 exit/manage에서 수행합니다. 따라서 “T의 정산 후 계좌 상태로 모든 결정을 한다”는 보장은 없습니다. 자정 날짜 전환은 reducer의 watermark를 사용합니다. [driver.py:738](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/driver.py:738), [entry_execution.py:632](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/entry_execution.py:632), [manage_execution.py:1742](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/manage_execution.py:1742), [portfolio_reducer.py:344](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/portfolio_reducer.py:344)

**2심볼 byte-identity의 증명 범위는 좁습니다.** 새 테스트는 두 번의 실행을 비교하지만 각각 2틱이며, 해당 fixture는 코드 주석상 후보가 발생하지 않습니다. 작성자의 120틱 실데이터 스모크는 체결 경로를 보여주지만 반복 실행의 동일성 증거는 아닙니다. [test_driver.py:818](C:/Users/ddolm/orca/crypto/tests/auto_trade/replay/test_driver.py:818), [test_driver.py:994](C:/Users/ddolm/orca/crypto/tests/auto_trade/replay/test_driver.py:994)

**≥3심볼 판정: 작성자의 `write 인터리브→id 비결정론` 가설은 기각하고, 전체 런 결정론은 미인증으로 판정합니다.**

피어 병렬 실행은 실재합니다. 그러나 정렬 키는 삽입 순서 번호가 아니라 내용 해시인 `scenario_id`이며, 읽기와 arbiter 모두 명시적으로 정렬합니다. 실제 ScenarioStore와 arbiter에 BTC·ETH·SOL의 **6가지 순열**을 각각 적용한 메모리 검증에서 읽기 순서·선정 결과가 모두 같았습니다. 따라서 스레드풀을 이유로 즉시 비결정론 결함이라고 할 근거는 없습니다. 다만 이 검증은 전체 scan→fill→report 반복 실행을 대체하지 않습니다. [scan.py:917](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/scan.py:917), [materializer.py:129](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/scenario/materializer.py:129), [scenario_store.py:1203](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/scenario_store.py:1203), [arbiter.py:99](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/scenario/arbiter.py:99)

**2. 공유 자본 검증의 진위**

**기존 stub이 `heat_budget`을 버리던 검증 구멍은 해당 단위 경로에서 닫혔습니다.**

- 새 gate 테스트는 실제 `OpportunityArbiter`에 예산 150/250을 전달하여 선정 수 1/2를 대조합니다. 직접 실행해 통과했습니다. 후보 생성과 `project_heat`는 여전히 대역이므로, 실제 포트폴리오에서 예산을 산출하는 전 경로까지 증명한 것은 아닙니다. [test_opportunity_gate.py:202](C:/Users/ddolm/orca/crypto/tests/auto_trade/app/test_opportunity_gate.py:202)
- 예약 테스트는 실제 `SqliteEffectStore.prepare()`를 호출합니다. 저도 메모리 SQLite에서 실제 구현으로 BTC·ETH 각각 위험 90을 예약했습니다. 포트폴리오/클러스터 예산 150에서는 두 번째 예약이 거절되고 행은 1개, 넓은 예산에서는 2개였습니다. 검사와 삽입은 동일 `BEGIN IMMEDIATE` 트랜잭션입니다. [test_effect_store.py:743](C:/Users/ddolm/orca/crypto/tests/auto_trade/infra/test_effect_store.py:743), [effect_store.py:4066](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/effect_store.py:4066)

따라서 **실제 arbiter와 실제 예약 원장을 각각 검증했다는 주장은 참**입니다. 다중 심볼 replay가 동시 후보를 만들어 이 두 경로를 연속 통과하는 통합 경합 검증은 추가로 필요합니다.

**3. exchangeInfo 선택 규칙**

**원본 스냅샷 하나를 선택하는 방식은 `SNAPSHOT_AT_DOWNLOAD`와 정합합니다.** 로더가 checksum을 검증하고 원문을 반환하며, 선택 출처와 데이터셋 digest가 run identity에 들어갑니다. 실제 BTC·ETH 스냅샷도 각각 **865심볼·1,069,334바이트**, manifest SHA 일치를 확인했습니다. [loader.py:613](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/loader.py:613), [universe.py:301](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/universe.py:301)

미커버 처리는 두 종류입니다.

| 경우 | 현재 처리 | 판정 |
|---|---|---|
| config 심볼의 데이터셋 부재 | 실행 거절 | 적절합니다. |
| 선택된 exchangeInfo에 심볼 부재 | 해당 심볼의 측정 폴백 사용·note 명시 | 허용된 근사이며, 해당 심볼까지 원본 규칙 재현이라고 읽으면 안 됩니다. |

근거: [driver.py:867](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/driver.py:867), [universe.py:346](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/universe.py:346).

**새 오류는 `snapshot_gap_days`입니다.** TypeError 폴백은 고쳤지만 기준일이 여전히 **실제 replay 종료가 아닌 manifest 종료일**입니다. 실제 manifest·스냅샷을 사용한 `_fidelity` 호출은 **17일**을 출력했습니다. 증거 문서의 스모크 종료 `2021-12-22T09:55Z`와 선택 스냅샷 `2026-08-16T10:00:10.894Z`의 차이는 **1,698일**입니다. 실제 실행 종료를 전달해 계산해야 합니다. [driver.py:1105](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/driver.py:1105), [세션 증거:93](C:/Users/ddolm/orca/crypto/pipeline/results/session_20260908_s04_multi_symbol_replay.md:93)

또한 “가장 이른 스냅샷이 가장 가깝다”는 설명은 후보 스냅샷이 모두 평가창 이후일 때만 성립합니다. 원본 선택의 정직성과 역사적 PIT 적격성은 별도입니다.

**4. 이벤트축 A/B 해석**

**실제 `fundingTime` 보존과 8h 격자 반올림 금지에는 동의합니다.** 실제 ETH 7일 데이터에서 추가 좌표 **10개**를 재현했습니다.

그러나 **현재 A/B로 이벤트축의 경제적 무영향을 판정할 수는 없습니다.** `max_ticks=300`을 양쪽에 적용하면서 종료가 5분/10분 달라졌습니다. 평가 구간과 결정 빈도가 함께 바뀌었으므로, funnel 3항목 변화가 마지막 틱 절단만의 효과라는 귀속도 분리 검증되지 않았습니다. [driver.py:583](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/driver.py:583), [세션 증거:113](C:/Users/ddolm/orca/crypto/pipeline/results/session_20260908_s04_multi_symbol_replay.md:113)

더 근본적으로, 펀딩 좌표 하나가 추가될 때마다 **전체 매매 레인**을 재실행합니다. 실데이터 스모크 날짜에도 `08:00:00.000` 봉 틱 직후 `08:00:00.001` 정산 틱이 발생합니다. 이는 원본 정산 시각 보존과 별개로 **모델의 결정 빈도**를 바꿉니다.

S06 기준선은 S04 시간 동작을 확정한 뒤 **동일 시작·종료·유니버스·정책·체결모델**로 다시 고정해야 합니다. 이후 가속 전후의 결정·경제 결과를 비교해야 하며, 현재 1,875.9ms/틱은 해당 창의 측정값으로만 사용해야 합니다.

**5. S03↔S04 대조 실험을 지금 돌릴 수 있는가**

**탐색 실행은 준비할 수 있지만, R1 §6의 판정 가능한 대조 실험은 아직 아닙니다.** 필요한 추가 작업은 다음과 같습니다.

| 빠진 계약 | 구현·소유 |
|---|---|
| **구현 A 고정** | S05에서 pre-S03 `a8687d183932f7ed97ff5cf529bd5809cff72e6c`와 S03 `9dc532a8`에 동일하게 교정된 S04 하니스를 적용하고, 두 소스·설정·환경을 보존해야 합니다. 현재 `would_deny`를 실제 옛 구현으로 대체 사용하면 안 됩니다. |
| **동일 실험 조건** | S05에서 실제 계좌 seed, 초기 학습 상태, 데이터·규칙 스냅샷, 평가 구간, 시간 우선순위를 고정합니다. A/B의 자본·예약 상태는 각각 독립적으로 전파합니다. |
| **난수·동률 처리** | 조사한 book/fill 모델은 결정론적이므로 현재 난수 스트림은 없음으로 명시하면 됩니다. 확률 모델 도입 시 S05에서 스트림을 결속해야 합니다. `scenario_id`는 정책 변경으로 달라질 수 있어, 정책 간 동률 비교 키도 명시해야 합니다. |
| **전체 평가자산 일별 경로** | S05가 KST 자정의 미실현·펀딩 포함 \(W_d\), 무거래일, 결측, 파산 terminal을 생산해야 합니다. 현재 실현 중심 `economics`를 그대로 사용하면 R1의 통계량이 아닙니다. |
| **paired block 통계량** | S05에 이 비교를 실행할 최소 산출기를 포함하고, S14가 유효표본·다중시험·승격 판정을 확장하는 것이 맞습니다. S06은 가속 소유입니다. |
| **trial·holdout 계보** | S05가 기존 trial 원장을 실제 로더 앞에 연결해야 합니다. 배치의 전략 폴더 스냅샷만으로 전체 S03 구현을 복원할 수는 없습니다. |

근거: [R1 비교 계약:1269](C:/Users/ddolm/orca/crypto/01_flow_V3/06_risk/research.md:1269), [driver.py:1027](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/driver.py:1027), [batch.py:136](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/batch.py:136), [S05 계약:253](C:/Users/ddolm/orca/crypto/01_flow_V3/DESIGN_V2_REBUILD.md:253).

주 통계량은 모든 KST 달력일의 \(\Delta\ell_d\)입니다. 동일 거래만 추리거나 심볼별 독립 계좌를 합산하면 안 됩니다. 위 S05 작업을 S04의 추가 완료 조건으로 요구하는 것은 아닙니다.

**6. S1 이상·S0 후보와 최소 보완**

| 등급·판정 | 발견 |
|---|---|
| **S1·확정 — 시간 계약 미완료** | 이벤트축은 펀딩·자정만 추가하고, `quarter_cooloff_seconds=0.0`을 유지합니다. 직접 probe에서 경계 +5ms의 동일 확정 후보가 기본 watcher에서는 `DEFER`, replay 주입값에서는 `INTENT`였습니다. TTL·쿨오프 종료 시각도 전진축에 포함되지 않습니다. 기존 차이가 S04에서 해소되지 않았고, 추가 이벤트는 전체 레인 재실행을 늘립니다. [driver.py:661](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/driver.py:661), [watcher.py:346](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/entry/watcher.py:346) |
| **S1·확정 — 데이터 적격성 표시 오류** | 실제 실행창과 다른 종료일로 스냅샷 시차를 계산하여 1,698일 차이를 17일로 표시합니다. |
| **S1 후보 — 동일 시각 자본 반영 순서** | 펀딩 반영보다 진입 자본 조회가 먼저입니다. 비용 반영 전후로 다른 심볼의 승인 결과가 달라지는 계좌 반례가 필요합니다. 코드 순서는 확인했으며 해당 거래 반례는 미실행입니다. |
| **기각** | 스레드 write 순서가 자동 증가 ID를 바꾸어 경제 결과를 바꾼다는 가설. 실제 키와 소비 정렬이 그 전제와 다릅니다. |
| **S0** | inspected scope에서 신규 확정 S0·유력 후보는 미발견입니다. 역사적 공개 지연·당시 거래소 규칙까지 재현됐다는 판정은 포함하지 않습니다. |

**완료 서명을 위한 최소 집합은 세 가지입니다.**

1. 원래 쿨오프·TTL과 이벤트별 실행 시각·동일 시각 정산/진입 우선순위를 구현하고 경계 반례를 검증합니다.
2. 스냅샷 시차를 실제 실행창 기준으로 수정합니다.
3. 후보·예약 경합·체결이 발생하는 **≥3심볼 동일창 반복/역순 실행**으로 결정·경제·report 동일성을 확인합니다.

직접 검증은 transport·clock·arbiter·opportunity gate **84개**, watcher 경계 **14개**, 합계 **98개 통과**입니다. 별도로 실제 `prepare` 메모리 검증, 3심볼 6순열 검증, 실제 아카이브 PIT probe를 수행했습니다. 전체 replay와 작성자의 `6635 passed`는 읽기 전용 환경의 임시 파일 생성 제한으로 재실행하지 못했습니다.

**PM-B S04: dissent — 시간 동작 계약, 실제 실행창 기준 fidelity, 체결을 포함한 ≥3심볼 결정론 증명까지 보완해야 합니다.**

END_OF_PMB_S04

### lead 실측 (09-08 13:3x KST) — ≥3심볼 결정론 probe
BTC+ETH+SOL 5년 데이터셋(교집합 창), 5m, warmup 6048, max_ticks 60, `%TEMP%` 격리, 데이터셋 나열 순서 정/역 2회: **run_id 동일(`replay-2f02601f025f66c3`), report sha256 동일(`f0e6e0e1…`) = byte-identical**, 332s/327s(≈5.5s/틱·3심볼). 이 창에서 체결 발생 여부는 미확인 — 체결·예약 경합을 포함한 창의 재실측은 S04 교정(항목 4)에서 수행.

---

## 2026-09-08 — S05 사전 지도: 거래 생애·실험 검증 하니스 (opus researcher, 읽기 전용)

**생애 파이프라인(리플레이)**: 레인 루프 `driver.py` `_drive`(모든 좌표가 `_LIVE_LANE_ORDER` 하나 — S04 1차의 정산-우선 재정렬은 2차 검수에서 폐기, 라이브 거울) → fills `effect_store.py:1246-1283`(부분청산 = 같은 position_id 의 REDUCE/PROTECT) → 완전 종결 = closing − open_at_end(`driver.py:1177-1181`, `report.py:1038`) → `exit_review.review_matured_positions :1127`(now = 가상시계 `ticks.py:305-307,973`) → excursion `exit_review.py:1374-1477 → excursion_stats.record :698`(position_id 멱등) → attribution `:1256-1276`(`as_of=min(now, closed_at)`). run store = `runs_root/run_id`(`driver.py:672`), report 는 4파일(`report.py:81-85, 989-1007`).
**excursion 0행의 3 게이트**: ①성숙 `exit_review.py:1241-1250` = 240 post-exit 봉 **or** 7200s 경과(`attribution.py:77`, `exit_review.py:166`, bootstrap 미주입 `:933-939`) → 창 마지막 2h 종결은 행 없음 ②funding proof `:1213-1218`(exit fill `funding_complete=0` 이면 미룸) ③census skip `:1402-1421`(birth cell/net_r/mfe·mae·giveback None/클러스터 불일치 → verdict 만 쓰고 excursion skip, 조용함). report census 는 3상태(없음/0행/요약) — **pending 상태 없음**. 제안: 창 끝 + wait_deadline 드레인 좌표 · horizon/wait 를 런 파라미터화(run_id 포함) · report `pending = 완전종결 − _reviewed_ids()(:1120)` + 사유.
**oracle 픽스처**: `T/replay/test_driver.py:1392 build_scripted_dataset`(A5 셋업 합성 9일, 가격 `:1318`, 봉 `:1336`), 체결가 oracle `:1383 _script_close_at` + `:1414-1456`, byte-identity `:2252-2274`, 레인 순서/테이블 존재 `:2278-2337`(**값 검증 없음**) · `T/replay/test_report.py:244 _build_run_store`, `:1354 _seed_excursions`, `:773` 부분→완전 · `T/app/test_shadow_e2e_smoke.py:421, _bracket_close:275` · `T/learn/test_exit_review_excursion.py:190-333`, `test_join_closure.py`. `_SCRIPT_TICKS=14`(5m) 로는 성숙 2h 부족.
**trial/holdout**: `trials.py:166-189`(campaign/trial/holdout_access), 1회 사용+재시작 생존 `:287-320`, 열람 후 봉인 `:240-251` · **런타임/리플레이 소비자 0**(참조 = `learn/__init__.py`·테스트뿐) · 로더-전 접근 검사 위치 = `driver.py:600`(`load_universe`) 앞, 결속 키 = `universe_identity`(`universe.py:76-96`)+`config.digest`+`runtime_source_digest`(`driver.py:234-262`) — 전부 `_run_id :1375-1422` 에 이미 포함. **AcceptanceSpec 입력 중 report 미생산**(`acceptance.py:110-128` vs `report.py:1042-1110`): dsr_probability·pbo·bh_q·n_eff·expected_shortfall_r·max_drawdown_duration_days·worst_core_cell_net_r_lcb·base/stressed_cost_passed·outer_fold/holdout_direction_consistent·reported_capacity_notional·reported_fill_rate → trial census 자체가 없으므로 INCONCLUSIVE 경로(`:177-188`) 재사용.
**W_d(일별 평가자산)**: 실현 곡선만(`report._simulate_capital:1477-1536`, `driver._economics:1206-1268`, 청산 시점만·일 격자 없음) · 현금 항등식 `effect_store.py:9540-9546`, seed `:1217-1231` · 펀딩 시계열 `shadow_funding_settlements`(`:1312-1324`) 사용 가능 · 미실현 = `observation_snapshots.mark_price`(`report.py:1219-1252`) + fills 로 포지션 재구성(`shadow_account_positions` 는 현재 상태만 `:1232-1245`) · equity 정의 `portfolio_reducer.py:334-337` 재사용 · **틱별 equity 원장 없음**(`shadow_account_state` singleton 덮어씀 `:405-418`) · KST 자정 좌표 SSOT `universe._kst_midnight_coordinates:280-290`·`ReplayTimeAxis.planned_midnight`(`driver.py:438`) · 파산/무거래일/결측 = 신규. → run store 3파일로 오프라인 재구성 가능.
**paired block**: 리포에 부트스트랩 0(CI = 정규근사 z 1.645 `calibration.py:1565-1584`, 분위수 `excursion_stats.quantile:135`, `effective_n.effective_sample_size:84`). 제안 API `paired_block_bootstrap(a,b,*,days,alpha=0.0125,block_length=None,resamples=10000,seed) → PairedBlockResult{mean_diff,lcb,ucb,block_length,resamples,n_days,seed,verdict∈PASS/REJECT/INCONCLUSIVE}` — 양쪽 존재 날만 pair, 파산 terminal 분리, block 규칙 선언·고정(circular, b=max(1,round(n^{1/3}))), 자동선택은 trial 로 기록, `random.Random(seed)`.
**구현 A 고정**: worktree+PYTHONPATH → `runtime_source_content_digest` 가 패키지 루트 해시(`driver.py:241-245`)라 A/B 자동 분리 · 걸림돌 = pre-S03 트리엔 S04 하니스가 없어 **하이브리드 트리(pre-S03 결정코드 + 교정 S04 하니스)** 필요, S01/S02 차이 교란 주의 · 동률 키(`scenario_id` 내용 해시가 정책에 따라 변함) 별도 명시.
**테스트**: 유지 = byte-identity·체결 oracle·부분→완전·`test_acceptance_trials_pit.py:102,170,202` · 승격 = `test_driver.py:2278,2320` 을 값 검증으로 · 재표현 = `test_report.py:1380-1430` census 4상태(pending) · 신규 = W_d 손계산·로더 전 접근 차단·캠페인 ID/별칭 회피 불가.
**미확인**: 리플레이 창에서 240 post-exit 마크 축적 여부 · `funding_complete` 뒤집힘 시점 · 실런 0행 원인 분해(성숙 vs funding vs census skip).

## 2026-09-11 S12 통계 원값과 실행 준비

현행 `DailyEquityPoint.as_document`와 `ArmResult.as_document`의 log_return 반올림은 직접 원값
왕복 정밀도를 잃었다. 실제 native runner는 upstream에서 이미 반올림된 값으로 판정하므로
"기본 runner의 저장 판정 불일치"라는 일반화는 기각했다. 통계용 두 직렬화 지점만 원 float를
보존하도록 보완했으며 금융 표시값과 파산 `-inf`는 유지했다. 실제 일별 계좌 생산자→JSON→arm→
paired→문서→재계산101개 회귀가 통과했다. 미세 합성 수익률은 정밀도 fixture이며 경제 우위 증거가 아니다.
[실행·원값·red/green](../../pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/precision_fix_20260911_report.md).

후속 S12 A/B 소스는 전체 회귀 중인 동일 snapshot에서 각329파일로 준비했다. A는 최종 passive
선택만 taker로 치환하고 comparison/candidate·위험/측정·공유자본 경로를 보존하며, B는 원본이다.
기존 순수12벡터/arm에서 단일 차이를 확인했다. 새 데이터 개방·historical trial은 아직0건이다.
[준비된 소스·단일 패치·원 출력](../../pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/enrollment_arms/preparation.json).


최종 통합 검증: **엔진7865 passed/1 skipped·소비자347 passed, 663파일 각 실행 전후·실행 간 동일**. 통계 원값 보존과 경제적 승격은 별개다. [최종 증거](../../pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/enrollment_results.md).


### 2026-09-11 정확한 자정 시작의 첫 평가일 손익 소실

independent quant가 instant/coordinate 혼동을 재현했다. 7일의 첫날−100이 baseline9900에 흡수돼 6개0수익률이 되며, 종료−1ms에서도 창 밖 자정을 포함했다. 공통report의 한 함수로 교정했다. 실제 funding의 격자밖11좌표도 전진축 cap에 포함해야 정확한 종료에 도달한다. 엔진7926 passed/1 skipped·소비자347 passed, 663파일 각 실행 전후·실행 간 동일. 로컬DeepSeek의 좌표변환−1 제거 주장은 동일 결함을 복원하므로 기각했다. [근거](../../pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/historical_results.md).
