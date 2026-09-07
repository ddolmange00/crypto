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

---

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
