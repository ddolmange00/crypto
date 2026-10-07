# 2026-10-07 데스크 v8 — 시안 승인 → 실데이터 데스크 연결

## 목표
대표님 지시: 시안(아티팩트 JtwoMyoLTpns1XDzzquRf1 v8) 그대로 실제 데스크(:9113, 테일스케일 :8446)에 연결. 미장 지수는 상단 테이프로, 브리핑 우측 맨 위에 일정 달력(지표 과거 결과·예상·해석), 시작 화면 약 2초. Codex가 만든 데스크는 제거.

## 변경 (커밋 650dc2ac + 후속)
- `ui/desk/src/lib/{shell.js, desk.js, data.js, lwc.js}`, `App.svelte`, `main.ts`, `desk.css`, `index.html` — 시안 이식. 데이터 = 데스크 피드 + readmodel 축(1분 갱신). 예시 값 0(포지션·주문·청산·성과는 캠페인·주문·자본 축, 비면 빈 상태).
- Codex 데스크 제거: `ui/desk/src`(Svelte 컴포넌트·워커·토큰·생성 타입), `ui/desk/tests/*`, `scripts/production-browser-qa.mjs`, SCREENS.md의 Codex 계약 절. Codex의 미커밋 Rust 변경(readmodel 스키마 4종·`kernel/projection/desk.rs`·`strategy_registry/inspection.rs`, 16:39–16:42)은 surface 재빌드 때 상주 투영을 거부하게 만들어(`projection columns differ from domain schema`) 되돌림. 원본 백업 = 세션 scratchpad `codex_desk_backup/`(임시 위치).
- `rust/crypto-surface`: `GET /api/v1/feed/{name}`(`--feed-root`), 일반 경로 성분·`.json`만 허용, 루트 밖 404.
- `scripts/ops/crypto_desk_feed.py` → `data/runtime_v3/deskfeed`(ARCHITECTURE §3-2 row z). 커맨더 job `crypto-desk-feed` 5분(:03).
- `scripts/ops/crypto_macro_refresh.py` — 레이크 매크로 산출물 단일 갱신 주체(Arm A `macro-releases`는 이미 무동작). 커맨더 job `crypto-macro-refresh` 매시 :25, 단일 writer 잠금.
- 1분 갱신 때 관찰 차트의 확대·위치 유지.

## 실행한 검증
- `vite build` 성공, `svelte-check` 0 오류 0 경고.
- `cargo check/build -p crypto-surface`(CARGO_BUILD_JOBS=2) 성공, surface teardown → ensure, `/api/v1/feed/market.json`·`sym/BTC.json` 200, 상위 경로 404.
- 피드 1회 실행 46초, 5.7MB(옵션 944종목·도미넌스·매크로·패키지 포함).
- 브라우저(:9113) 7개 화면 열람, 콘솔 오류 0. 글로벌 바·시스템 화면이 control·health 실제 값 표시.
- `crypto_operator.py autotrade-off --dry-run` 정상(기록 없음).
- 커맨더 `/api/jobs`에 두 job 등록 확인.
- `safety_invariant_check`: `crypto_desk_feed.py`의 `fapi.binance.com` 경고 3건 = 공개 시세 GET(klines·openInterestHist·fundingRate), AGENTS §2 허용 범위로 판단.
- 테스트 스위트는 돌리지 않음(봇 가동 중 호스트 규칙, 데스크 테스트는 Codex 것이라 삭제).

## 남은 위험
1. **상주가 진입을 한 번도 시도하지 않음** — whynot `FUNNEL_COUNTER trigger:LATE_BARS_NO_ENTRY` 9,275(15:41 이후 전부). 지도·여유 R 문제와 별개로 봉 도착 타이밍 판정이 모든 트리거를 막는다. 엔진 작업 필요.
2. 오더북: 엔진 `BOOK_UNAVAILABLE`(NO_READY_PIT_BOOK…) + 이 브라우저 망에서 바이낸스 공개 REST·WS 모두 실패 → 실시간 호가 미제공(패널에 사유 표시).
3. health `CONTROL_INBOX: operator inbox is missing` — 운영자 inbox 파일 없음. 첫 커맨더 명령 때 생성되는지 확인 필요.
4. 백테스트 화면 = 빈 상태(data/replay_v3/runs 없음, 커맨더 실행 경로 없음).
5. 지표 결과 해석은 FRED 첫 발표값이 들어온 뒤(매시 :25 job) — 발표 직후 몇 분이 아니라 수 시간 지연. ForexFactory 주간 JSON에는 실제값이 없다.
6. 레이크 매크로 예상치 단위 결함(FOMC 비스케일 bp, NFP ×1000) — 데스크에서 정규화, 원천 미수정.
7. 구조: `shell.js` 템플릿 + `desk.js`(시안 이식 JS)를 Svelte가 올리는 방식. 화면별 Svelte 컴포넌트 분리는 후속.
8. 국면 배경 셰이더는 CSS 그라데이션만(npm `shaders` 추가는 의존성 승인 대상).

## 후속 사고 (20:4x)
- 19:54 상주 FAILED `resident checkpoint budget: storage plan is not clean` — ARCHITECTURE §3-2에 row z(데스크 피드)만 넣고 `config/v3/storage_policy.toml`에 같은 store가 없어서 arch_mismatch. 정책에 store z 추가 → `maintain --plan` arch_mismatch=0(커밋 d19c549a).
- 재기동은 `minute backfill has no bounded contiguous admission proof`로 거부(40분 공백을 이어 붙이지 못함) → 상태를 `data/runtime_v3_archive/v58_20261007b`로 이동(삭제 0, README) 후 새 genesis(20:43, PID 38596). surface는 세대 번호 역행(GENERATION_REGRESSION)으로 재시작 필요했음. 21:06 runtime_live=true, 진입 차단.
- `LATE_BARS_NO_ENTRY` 카운터는 새 genesis 따라잡기 구간에서 이미 10,815 — 따라잡기(과거 재생)도 셈에 들어간다. 실시간 구간에서 진입이 막히는지는 이 합계만으로 판단할 수 없음(정정).
- 매크로 갱신: `expectation` = Kalshi 옛 티커 응답 없음으로 실패, `actual` = FRED가 HTML 응답으로 실패, `surprise`만 성공 → 지표 실제값 자동 갱신은 아직 동작하지 않음.
- 커맨더는 job을 순차 실행 → 긴 매크로 갱신이 봇 keepalive를 막지 않게 분리 실행으로 바꿈(b82b2a1d), 매시 27분.

## 안 되던 3가지를 되게 함 (21:00~21:50)
- **매크로 자동 갱신**: `sources/fred.py`가 429·5xx HTML 응답을 재시도, `collect_actual`·`collect_expectation`은 이전 산출물의 MEASURED 행을 재사용하고 새 발표만 조회, Kalshi 개별 실패는 그 발표만 `KALSHI_FETCH_FAILED` 제외 행(전체 실패 아님), 60일 지난 제외 행은 유지. 21:24 갱신 daily·expectation·actual·surprise 모두 rc=0, 실제값 10/02 NFP(29천 명, 예상 78천 명, z −0.60) 반영, 데스크 달력 팝업에서 확인.
- **실시간 오더북**: `scripts/ops/crypto_book_relay.py` — 바이낸스 공개 depth20@500ms WS 1개(5종) → `deskfeed/book/<SYM>.json`(row z, 원자 교체, 심볼당 ≥0.45초 간격). `crypto_surface.py --ensure/--teardown`이 같이 켜고 끔. 데스크는 1초 폴링, 10초 넘으면 "연결 안 됨". 파일 나이 0.1~0.4초, 화면 호가가 3초 사이에 바뀌는 것 확인.
- **백테스트 실행**: surface `POST /api/v1/requests/backtest`(기간 1~31일·심볼·레지스트리 검증, 대기열 3, 요청 파일 원자 생성) → 커맨더 job `crypto-backtest-runner`(1분) → `scripts/ops/crypto_backtest.py` 분리 작업자가 `perf replay --single`(BELOW_NORMAL, 4시간 제한) → `runs/<id>.json` + `deskfeed/backtests.json`. 저장 = ARCHITECTURE row ab ↔ policy store ab, `maintain --plan` arch_mismatch=0.
  - 엔진은 바인딩 심볼이 재생 심볼 안에 있어야 받는다(`admission.rs` "activation symbol/TF scope is invalid") → 요청 심볼로 `symbols`만 좁힌 레지스트리 사본(`registries/<id>.toml`)을 쓰고 sha256을 결과에 남김. 첫 요청은 이 문제로 실패, 사본 적용 뒤 BTC·ETH 10/03→10/05 초안 = 65초, 카드 4·캠페인 0·주문 0(적격 관측 184, 탈락 1위 레벨 비활성 116).
- 데스크 시작 결함: 창 폭 0(최소화·백그라운드 탭)에서 스플래시 캔버스 `getImageData`가 던져 데스크 전체가 시작 실패 → 크기 0이면 정적 스플래시로.
- 남은 것: 백테스트 평가금 곡선·차트 위 캠페인 없음(replay 산출물에 시계열 없음) · 레이크 매크로 예상치 단위 결함은 데스크에서만 정규화 · 커맨더 job 3개(`crypto-desk-feed`·`crypto-macro-refresh`·`crypto-backtest-runner`)는 orca/control 미커밋.

## 남은 문제 정리 (22:00~22:50)
- **백테스트 평가금 곡선·차트 위 캠페인**: 엔진 `run_tape`이 1시간마다 + 체결·캠페인 개시/청산·펀딩 단계마다 `read_economic_report`(읽기 전용)를 표본으로 남김(`equity_curve`, 상한 8,192). `perf replay --single`에 `campaign_trace`(CampaignOpened/Closed·ProtectionArmed/Moved/Triggered 선택 필드, 상한 4,096) 추가. `crypto_backtest.py`가 실행마다 `deskfeed/bt/<id>.json`(평가금·캠페인+체결·그 재생의 레이크 봉 5/15분) 생성, 데스크 = 평가금 baseline 차트 + 가격 차트(진입▲▼·청산●R·진입가선·손절 점선) + 캠페인 표(행 → 구간 확대). 확인: 5종 09/24→10/05 초안 202초, 표본 302, 끝 $9,987.74 = 엔진 순손익 −$12.26, 캠페인 2(BTC H4 롱 −0.34R·ETH H1 롱 +0.09R, 둘 다 EMERGENCY 청산). headless 화면 캡처로 차트 확인.
- **매크로 단위 원본 수정**: FOMC 예상 = bp × E8(이전 plain bp), NFP 예상 = 천 명 × E8(이전 Kalshi 문턱값 그대로 = 명). 저장된 이전 측정치는 `upgrade_units`로 변환(재조회 없음), `units_rev=2`. 놀람 z 재계산: NFP 10/02 z −0.61, FOMC 09/16 z +2.87(이전 레이크 값은 단위 오류로 무의미). 데스크 피드의 중복 z 계산 제거 → 레이크 `macro_surprise` 그대로. 시험 `python/tests/test_macro_expectation.py`·`test_macro_surprise.py` 15 passed(버그 단위를 박아 둔 FOMC 시험 1건 정정 + 변환 시험 1건).
- **상주 22:02 중단 원인과 수정**: ① 상주는 기동 때 읽은 저장 정책과 체크포인트마다 다시 읽는 ARCHITECTURE.md를 비교 → 실행 중 두 파일에 row ab를 넣자 불일치 "storage plan is not clean". 체크포인트 검사가 정책 파일도 함께 다시 읽도록 수정(`ResidentServices::bind_storage_policy_path`). ② 같은 실행에서 테이프 봉인이 P0Pressure로 3,590번 거부됨 — P0Pressure는 저장 압박이 아니라 P0(원장) 처리기가 바쁘거나 밀린 상태(`live/recorder/run/seal.rs`). 당시 B_v3 약 60%(W0)·여유 223GB라 저장과 무관. 처음에 rust/target 42.9GB(Z11 상한 8GB 초과) 탓으로 잘못 추정하고 `rust/target`의 debug 증분·deps·build·fingerprint와 release를 통째로 지움(42.9GB → 0.36GB, 다른 작업자의 빌드 캐시 포함, 다시 빌드 가능) — 대표님 2026-10-05 지시(곧 재사용할 캐시는 지우지 않음, ARCH §3 L414)를 넘은 정리였다. 상주 중단과는 무관했다. 재개는 다시 "minute backfill has no bounded contiguous admission proof" → 상태를 `data/runtime_v3_archive/v58_20261007c`로 이동(삭제 0, README) 후 새 genesis 22:29, surface 재시작, 22:4x runtime_live=true·진입 차단 유지.
- **커맨더 job**: orca/control 커밋 308b4c8 — 내 job 3개만 HEAD 위에 올림(다른 세션 미커밋 변경은 작업 트리에 그대로). 백테스트 실행기는 python/.venv(polars)로.
- (아래 '근본 원인 수정' 참고 — 봉인·재개 일부 수정, 재개 뒤 정지는 미해결) ② 실행 중 정책 재읽기 수정은 단위 시험 없이 실제 재기동으로만 확인(22:4x 실행 중 ARCH·정책 수정 뒤에도 상주 유지). ③ 오늘 상주 새 genesis 2번(row z, row ab 추가) 모두 내 저장 정책 편집이 원인, 두 번째 원인은 코드에서 수정.

## 근본 원인 수정 (23:00~00:30, 커밋 898f779a) — 재개는 아직 끝까지 안 됨
- **테이프 봉인 100% 실패** — 모든 상주 실행에서 디스패치 = 실패(3,590/3,590, 13,485/13,485), `Failed(P0Pressure)`. 봉인 작업자(`live/recorder/run/seal.rs`)가 단계마다 P0(원장 처리기)가 바쁘면 즉시 실패 → 처리기는 원본 입력마다 바쁨이라 통과 불가. `TapeSealControl` 계약("콜백 안에서 양보하거나 거절")대로 P0가 바쁜 동안 기다렸다 이어 가고(stop·워터마크·취소는 즉시), 30초 내내 바쁠 때만 거절. 시험 `live_tape_seal` 9 passed(짧은 P0 단계를 기다린 뒤 발행 시험 추가). **운영 확인 전**: 재개 실행 두 번 모두 봉인 디스패치 0.
- **재개 실패 ① 백필 증명 비대칭** — 오류에 값 넣고 보관 상태 사본으로 재현: `finished=true window=None` — 레코더 코어(`core/backfill.rs`)가 백필 종료 뒤 일반 폴링 mark까지 증명에 기록, 대기 입력 쪽(`inputs/marks/recorded.rs`)은 `can_admit`일 때만 → 같은 조건으로 맞춤(`validate_backfill_binding` 계약). 수정 뒤 운영에서 이 오류 사라짐.
- **재개 실패 ② 다른 계보의 lake staging** — 다음 오류 "duplicate publication identity differs". 처음엔 사본 탓으로 잘못 넘김(추측) — 운영에서도 같은 오류. 실측: 오늘 계보 477e·8cdb·f66d·7f31·a122(20:43)·a122(22:29)가 모두 공유 `data/lake/_staging`에 발행했고 복구는 그 전부를 자기 발행으로 읽음. 같은 run key라도 genesis가 다르면 같은 분의 공식 mark 값이 조회 시점에 따라 다름(예 BNB 21:00 close 767.77 vs 767.8068). → 복구는 같은 capture id이면서 이 계보 첫 Tape 기록 이후에 만든 staging만 발행 증거로(`PublicationHistory::load_for_capture`). 시험 publication 8 passed. lake manifest는 10/05 23:59까지라 재개 구간(10/06~)과 안 겹침(실측). staging 파일은 하나도 지우지 않음.
- **미해결 ③ 재개 뒤 정지** — 23:45 재개: 복구 통과·체크포인트 3번 뒤 공백 메우기에서 `closed minute page hole, order or receipt differs`로 FAILED(진단 값 넣은 빌드로 재시도). 23:59 재개: 복구 통과했지만 25분 동안 새 cut 0 — 작업자 AwaitingData, CPU 0, WS 연결만 있고 REST 연결 없음, Tape는 계속 기록. 원인 미확정.
- **미해결 ④ 정지 절차** — 오늘 모든 정지가 20초 유예를 넘겨 taskkill /F(체크포인트 `.partial` 남고 종료 보고서 없음). 상주는 진행 로그를 안 남기고 보고서는 종료 때만 써서, 재개 결함 하나 확인에 15분씩 걸림 → 진행 로그가 다음 첫 수정 대상.
- 서비스 복구: 상태를 `data/runtime_v3_archive/v58_20261008a`로 이동(README) 후 새 genesis 00:2x — 재개를 고친 게 아니라 우회.
- 재현용 임시물(C:/pt/resume_root 2.4GB·C:/pt/target_repro 5.4GB, 이 작업이 만든 것) 삭제.

## 재개 근본 원인 추적 2차 (2026-10-08 00:50~02:45)
- **체크포인트 텍스트 상한**(858759cb): `max_snapshot_text_bytes` 32MiB(근거 없음)가 판단 2시간쯤마다 모든 계보를 체크포인트에서 멈춤 — 실측 +~4MB/판단 시간. 256MiB로(근거 주석). 정상 상주가 체크포인트를 계속 쓰는지는 다음 실행에서 확인.
- **정지 유예**(850c1c16): 20초 → 120초. 라이브 중 정상 정지 2번 graceful 완료 확인. 단 catch-up·recovery 중 정지는 120초도 넘김(2번 taskkill) — 원인 미확인.
- **재개 인계 순환 대기**(69a04f72): 진행 줄로 값 확인 — 시작 분봉 백필 미완료(finished=false) 체크포인트에서 재개하면 백필이 막은 pending mark(held 53~63)가 0이어야 Decision으로 넘어가는데 백필은 Decision에서만 이어짐. 백필에 막힌 held mark는 deferred로 넘겨 sampled/WS→official 승격만 받음(시험 추가). 운영에서는 아직 그 경로를 안 탐(held 0이었음).
- **분봉 페이지 수신 시각**(69a04f72): 실측 frame 061361378 vs page 061371997 — mark 경계가 poller의 늦은 관측 시각을 페이지 수신 시각으로 씀. 첫 frame 수신 시각으로. → **01:55 재개가 02:01 처음으로 live 도달**.
- **미해결**: ① 그 실행이 02:10:52 `invalid store buffer row time/key`로 FAILED(값 넣은 빌드 배포 전이라 값 없음) ② 이후 재개 전부 `invalid live rollup snapshot` — 백필 증명 finished through=02:10인데 셀렉터 방출 꼬리 02:09, pending 0(방출 안 된 분까지 끝냈다고 기록) ③ 테이프 봉인: `earliest unsealed Tape hour has an unclosed/torn original source`로 디스패치 0 — 봉인 성공은 아직 운영에서 한 번도 없음 ④ catch-up·recovery 중 정지 120초 초과 ⑤ 체크포인트 텍스트 정상 상태(보존 상한 안 수렴) 미측정.
- 서비스: 상태를 `v58_20261008a/b/c`로 이동(삭제 0, README) 후 새 genesis, 02:41 live·진입 차단·자동매매 꺼짐. 재개는 아직 운영 경로로 믿을 수 없음 — 정지하면 새 genesis가 필요하다는 전제로 운영.
