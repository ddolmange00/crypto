---
type: implementation-plan
status: active
updated: 2026-08-01
component: 11_replay
code_target: 00_auto_trade/src/auto_trade/replay/
---

# 11_replay 실행 계획 (Claude 실행층 — 체크는 작업한 턴에)

> Goal 소제목 1-A~1-E의 실행 분해. 세부 계약은 착수 시 조사 후 확정(승인 불요 — 규약 2조).
> 상세 설계 원료 = [REPLAY_LAB_DESIGN.md](../REPLAY_LAB_DESIGN.md)(코덱스 토론본 — 채택/기각은 실코드 대조 후).

## R0. 착수 조사 — ✅ 완료 (2026-08-01)
- [x] REPLAY_LAB_DESIGN 판정표 — 채택 다수·핵심 정정 5(F1 SqliteTrialLedger 기존재·F5 bookDepth 아카이브 실재(2023-01~)·F6 파생지표 REST 30일 한계는 metrics 아카이브가 대체·D1 동적관리 재현 기각(번들 확정)·D4 maker 기각). 원문 = research.md §R0-1
- [x] 데이터 소스 실측 — **1차 소스 = Binance 공개 아카이브**(klines 2019-12~·markPriceKlines·fundingRate·metrics·bookTicker/bookDepth — 프레임 필수 입력 전부 EXACT/DERIVED). 로컬 store는 보존 3일/30일이라 부적격(C7 기각). 재구성 불가 = forceOrder·매크로/GEX(해당 무기 abstain)
- [x] SYSTEM_AUDIT 3분류 — 결함 17·미배선 15·설계선택 6·반증 5 · RL흡수 13·RL선행 16·독립 21. SSOT = `pipeline/results/session_20260801_system_audit_triage.md`

### R0 → lead 판정 확정 3건 (2026-08-01)
- [x] 패키지 = `auto_trade/replay/` 단일 응집(코덱스 4패키지 분산안 기각 — R1 스미어링 재판 방지)
- [x] 매뉴얼 실행기 소유 = **프로덕션 `manage/playbook.py`**, replay는 import(관리자 이원화 금지)
- [x] `app/ticks.py:312` monotonic 주입 수정 = R1-2에서 수행 + 2렌즈 검수(review_priority)

## R1. Replay Lab 뼈대 (skeleton-first — v1 = "전략 1개·BTCUSDT 30d·신호→손익·재현")
- [~] **R1-1 번들 스키마** — ✅착지(2026-08-01): `manage/playbook.py`(선언 매뉴얼 — PARTIAL_EXIT/MOVE_STOP 2어휘·오름차순·합<1·no-retreat 불변식) + `replay/bundle.py`(StrategyBundle=전략ref+매뉴얼+overrides, digest=재현성 축) + 계약 테스트 7. 잔여: 번들↔무기 spec 검증(조립 시점)
- [x] R1-2 — ✅2026-08-01 착지(커밋 b1a6022a): VirtualClock(벽시계·monotonic 동일 델타·실시계 0) +
  HistoricalTransport(PublicRestTransport 포트 — 프로토콜은 market_data가 아니라 observe/sources/base.py
  실측 정정 · klines/premiumIndex 합성 서빙(무소스 필드 날조 금지) · lookahead S0 봉합 ±1ms 테스트 ·
  bookTicker=optional 404 정직 부재(아카이브 2024-03 이후 미발행) · 필수 시리즈 결측=런 거부).
  2렌즈(quant/safety REFUTE) 검수 가동. 잔여: `ticks.py` watch_tick `time.monotonic()` 1줄(R1-5에서)
- [~] R1-3 — 실측: `build_runtime`에 clock/transport/notifier 주입 seam **이미 존재**(bootstrap.py:431).
  잔여 = replay 드라이버가 inert notifier(token=None) 명시 주입(F3 — 미주입 시 env로 실발신 위험 실측)
- [x] R1-4 — ✅2026-08-01 착지(커밋 b1a6022a): DatasetSpec/Manifest(digest에 built_at 배제) +
  data.binance.vision 경로 규칙 HEAD 프로브 실측(fundingRate 월 파티션·발행랙 D-2·CHECKSUM 대조·
  404=MISSING 기록·metrics 포함 30d=301파일 dry-run). 실다운로드 = 대표님 국면 1회로 확정 예정
- [ ] **R1-5 착수 게이트 (safety 렌즈 2026-08-01 — S0/S1=0, S2 5건은 driver에서 잠근다)**:
  ① inert notifier 강제 게이트(S2-1: bootstrap 기본 = env 실발신 + startup/체결/atexit 알림 —
     driver 조립이 `notifier.configured is False`를 assert하는 테스트 필수)
  ② 오배선 양방향 가드(S2-2: Historical→라이브 조립·라이브 transport→replay 조립 둘 다 조용히
     성공함 — replay 조립 함수에서 UrllibPublicRestTransport 비인스턴스화 assert)
  ③ HistoricalDatasetGap 런 중단 승격(S2-3: scan.py per-symbol except가 gap을 error 문자열로
     강등 — driver 레벨에서 gap=런 거부로 승격+테스트)
  ④ 데이터 재사용 경로도 CHECKSUM 대조 + 리포트에 manifest digest 필수 인용(S2-4)
  ⑤ 시리즈 어휘 통일(S2-5: metrics 서빙 경로 없음·bookDepth 다운로더 없음 + transport 미서빙
     allowlist 경로(openInterest/LSR/depth/exchangeInfo/time) 처리 방침) + 진입 레인 depth 요구
     (entry_execution.py:706,712) 배선 순서
  ⑥ U-1: bookDepth 아카이브 생존 HEAD 프로브 확정(0-A) · S3-1: AST 네트워크-0 테스트 강화
  **+ quant 렌즈(2026-08-01 — S0/S1=0, 우선순위 F1→F7→F2→F6→F4→F5)**:
  ⑦ F1: capture가 무조건 부르는 openInterest·/futures/data/*를 transport가 못 서빙 → 현재는 종단
     리플레이가 스냅샷 0 — metrics 아카이브를 그 4경로로 서빙 배선(driver 슬라이스의 본체)
  ⑧ F7: watch 레인 monotonic 좌표 분열(ticks.py:312 host monotonic) → 주입 시계의
     now_with_monotonic()로 통일 — 안 하면 cache_age 폭주로 트리거 영구 STALE
  ⑨ F2: premiumIndex time=mark봉 closeTime이 coherent_watermark를 끌어내려 전 TF 1봉 지연
     (보수적·무누설이나 라이브 타이밍과 어긋남) — time을 가상 now로 승격 또는 fidelity 등급 명시
  ⑩ F4: markPriceKlines bars[-1] 순서 신뢰 → max(closeTime) 선택으로 · F5: 부재 로그 dedup 키를
     (series,symbol)로 · F3: mark_price_interval을 소비자 신선도 상한(90s)과 결부해 거부
  ⑪ F13(uncertain): lastFundingRate 라이브 의미(차기 정산 예상치) vs 아카이브(직전 정산) 괴리 —
     라이브 프로브 후 펀딩 민감 무기 결과 신뢰 판정
- [x] R1-5 — ✅2026-08-02 착지(opus 일꾼+lead): `replay/loader.py`(manifest+zip→provider,
  CHECKSUM 디스크 재대조, 열 규약 실측 파싱, bookTicker 미적재=unloaded 명시) +
  `replay/driver.py`(run_replay — build_runtime 단일 조립·게이트①~⑤·15m 경계 advance·
  격리 store·report.json). **종단 실가동**: 합성 2일 192틱 = cell-obs 7,296·scan error 0·
  시계 seam 단언(ticks._exchange_clock is VirtualClock — F7 잠금). 65 tests.
  lead 판정: DEFAULT_KLINE_INTERVALS 4→6종(무기고 실측 요구 — 30d=421파일)
- [x] R1-6 모델 북 — ✅2026-08-02(커밋 fe275cd5): ModeledBook(실측 대비 63배 보수·파라미터
  fidelity 인용) transport 주입 seam — 실아카이브 스모크 종단 체결 3·청산 4.
  **잔여 3건도 ✅2026-08-02 완결(커밋 9c9c66ea)**: playbook 오버레이(run_manage_tick 직후
  단일 포트·가산만·no-retreat 프로덕션 소유·선언 30% 부분청산 실체결 증거) · 전략 필터
  (assemble_weapons strategy_ids — 조립 레벨 fail-closed) · exchangeInfo 스냅샷(사이징 2.0x
  편향 소멸·BTC/ETH 부착·SNAPSHOT_AT_DOWNLOAD 근사 등급). manage 접촉분 2렌즈 REFUTE 가동.
  미결 이월: kill/calibration 틱 구동 판정(R2 전) · levels/swing.py ULP(분리 칩 진행 중) ·
  B_breakout 도달성 uncertain · 리플레이 step은 트리거 TF보다 잘게(테스트 주석 고정)
- [x] R1-7 — ✅2026-08-02(커밋 505924a2): replay/report.py 지표 엔진(레짐·시장방향 분해·
  자본 시뮬·MDD·R 분포·청산 사유·뮤테이션 검증 25 tests) + desk /api/replay/* 3종·백테스트
  실행 콘솔 배선(3ed13c6d) + BTC 30d 실데이터(391파일 CHECKSUM 대조)
- [x] R1-8 — ✅2026-08-02 실데이터 실측: 같은 데이터셋 2회 재생(격리 runs_root) →
  **run_id 결정론(SAME) + 리포트 BYTE-IDENTICAL**. 부산물 검증 = 동일 run store 재사용 시
  driver가 clean-store 계약으로 정직 거부(ReplayRefused). 전구간(2,880틱) 이중 실행 계약은
  비용상 400틱 실측 + driver 단위테스트로 갈음 — 체결 구간 포함 재검은 R2 성적표 국면에서 1회

### 게이트 진행 (2026-08-01 저녁)
- [x] ⑦ F1 metrics 4경로 서빙 — 아카이브↔라이브 1:1 대조로 열·타임스탬프 규약 실측 확정
  (OI/LSR=T+5m 스냅샷·taker=T 유량 — 뮤테이션으로 PIT 게이트 실효 검증) · ⑥ AST 강화(49 tests)
- [x] ⑧ F7 ticks.py watch_tick 시계 통일 — exchange_clock 페어 읽기(라이브 거동 불변:
  ExchangeClock monotonic=무보정 local), 2렌즈 REFUTE 가동
- [x] **⑤ lead 판정(bookDepth)**: 아카이브 bookDepth=%버킷(호가 레벨 없음) — depth 합성 금지
  유지. **진입 집행 = 모델 체결 + fidelity 등급 명시(MODELED)로 우회**(R1-7 리포트에 등급 필수
  인용), bookDepth 기반 capacity 신계약은 후속 슬라이스. 창 제한(≤2024-03)은 최근 레짐 검증
  불가라 기각. + 드라이버 manifest 게이트에 metrics PRESENT 필수(일꾼 권고 수용)
- 신규 `replay/driver.py` — `run_replay(bundle, dataset_dir, config) -> ReplayResult`:
  ① 조립 = `build_runtime(config, base_path=data/replay/runs/<run_id>/(격리 store),
    transport=HistoricalTransport(manifest provider), clock=VirtualClock(dataset start),
    notifier=TelegramNotifier(token=None, chat_id=None))` — **assert notifier.configured is False**
    (게이트①·F3) + **assert isinstance(transport, HistoricalTransport)**(게이트② 절반 — 역방향은
    "프로덕션 코드의 replay import 0" 기존 테스트 유지)
  ② 시작 전 `manifest.missing_files` 검사 — 필수 시리즈(klines·markPriceKlines·fundingRate·metrics)
    구멍 = **런 거부**(게이트③·④: 재사용 파일 CHECKSUM 재대조 + 리포트에 manifest digest 필수 인용)
  ③ 루프 = closed-bar 경계마다 `clock.advance_to(bar_close+1ms)` → scan→watch→entry→exit·manage
    tick 순차(TickContext 합성) — 선행: **ticks.py watch_tick 1줄(host monotonic → 주입 시계
    now_with_monotonic)** + 2렌즈(게이트⑧·F7, review_priority)
  ④ 종료 = 격리 store의 fills/decisions → R1-7 리포트(funnel+economics+digest 인용)
- 백테스트 페이지 배선 = `/api/replay_run`(초안 큐 소비) — 엔진 완성 후 마지막에

## R2. 전략 재수립 루프
- [x] 전략 1개 파일럿(RF6) 종단 백테스트 → 성적표 양식 확정 — ✅2026-08-02: 979s/전략 실측.
  후보 0 진단 완주(§3-N — transport 5경로 probe 200·레짐 분포 건강·라이브 대조 RF6 후보 4,776건 중
  BTC **0건**·LSR 실분포 min 0.988): **수급(RF) 계열 = BTC 구조적 무발화 = 심볼 궁합, 버그 아님**
  ⚠️ 재분류(2026-08-16 감사): **R_gex 는 이 그룹이 아님** — 리플레이는 격리 store 로 조립돼
  (`replay/driver.py:416-421`) 빈 `gex_observations.sqlite3` 를 열고 gamma 생산자(macro_collector)는
  미주입 → `context.gamma_pin` 항상 None = **구조적 발화 불가(unjudgeable:no_gamma_producer)**.
  심볼을 바꿔도 0 이다. Deribit 스냅샷의 데이터셋 시리즈 편입 전까지 R_gex 성적은 판정불가로 취급
- [x] 19 전략 일괄 성적표 — ✅2026-08-02: `replay/batch.py`(1전략 1런·기존 런 재사용·quant 병합,
  `ed4fa458`) 4병렬 청크+취합 → `data/replay/batches/BTCUSDT_…3c5a186bee3f.json`.
  결과 3그룹: **체결 2종**(A_pullback 15청산 −14.61R 승률 0% MDD 7.5% · C1_topping 4청산 −3.55R 승률 0%
  — 둘 다 small_sample) / **후보만 8종**(L1 68·A5 47·RF3 22·BM3 14·L3 8·A6 6·BM2 5·L2 3 — 진입 0,
  트리거·게이트 미통과) / **후보 0 9종**(RF1/RF4/RF6=심볼 궁합 · R_gex=**판정불가(no_gamma_producer,
  2026-08-16 재분류 — 위 ⚠️)** · B/BM1/C2/L4/S=조건 미발생).
  desk 전략 카드 백테스트 슬롯 실배선(3분류 한글 표기, `9d5f5ac8`) — UI 실측 검증 완료
- [x] 선행 3건 — ✅2026-08-02: ①병목 해부 완료 — 진입 0 근본 = step 15m ≫ 레그 대기(L1·L3 900s,
  A5 3600s, A6·B·S 4500s), 8종 전멸 사인 전수 계수 = 레그 expired(라이브는 30s 케이던스로 L1
  intent 1,397건 발화 실증). watch_tick 은 snapshot.latest() 재사용이라 step 전체를 잘게 해야 유효.
  **step=5m 실측 판정**(L1 40h 파일럿: 1m=후보15·체결1 / 5m=후보3·체결1 — 체결 동일, 비용 1/3,
  280ms/틱) → batch `--step`(기본 5m) 배선 + 산출 `<dataset_id>__<step>.json`(`4ab42a2f`)
  ②알트 SOL/XRP 7월 ③장세 BTC 4월(+11.8%)/5월(−3.5%)/6월(−20.4%) — 5종 전부 exchangeInfo
  부착·missing 0. **전판 파이프라인 가동 중**(scripts/replay/run_batch_pipeline.sh — 7 데이터셋
  순차 × 4청크 병렬, 데이터셋당 ~3.3h 추정)
- [⏸] **전판 실행 = 보류(대표님 2026-08-02: "백테스트는 나중에 컴터 사면")** — 세팅은 완결:
  5년 창 실측 확인(metrics 2020-09~)·기간은 장기 단일 창(한 달 단위 폐기)·transport 사전파싱
  캐시(`5b50d133`, 테스트 120 PASS — 풀런 동일성 프로브만 잔여)·Kaggle 킷(`launch.py` —
  마운트 경로/자동압축해제/업로드 견고화 완료, 벤치 689ms/틱 실측)·전략 양식 SSOT
  (`WEAPON_FORMAT.md`)·소스 스냅샷/변천사/진행바/연도 분해 배선. **재개 절차 = RUNBOOK.md**
  (새 컴퓨터에서 위에서부터 실행 — 1순위는 동일성 검증)
- [ ] 통과 기준(대표님과 임계 확정) → roster 재구성 — 입력 = 심볼 4 × 5년 성적표(장세·연도
  분해). 후보 0 은 "판정불가(심볼 궁합)"로 구분(§3-N — 거짓 0 금지)
- [ ] 홀드아웃/과적합 가드(기존 SqliteTrialLedger·AcceptanceSpec 재사용 — 신설 금지)

## R3. 코덱스 findings 해소 (1-D)
- [ ] R0 3분류표 기준: Replay Lab 흡수분 표기 · 독립 결함 슬라이스 큐 등록 · 설계선택은 Goal 문서에 [확정] 기록

## A-트랙. 앱 네이티브화·최적화 (병행)
- [x] swiftc WKWebView 셸 — ✅2026-08-01: `desktop/CryptoTraderShell.swift`(JS confirm/prompt→NSAlert 필수 구현 포함) + `scripts/ops/build_desktop_app.sh`(arm64 빌드·ad-hoc 서명). 크롬 의존 폐지. 스모크 = 네이티브 프로세스 기동→ensure 체인→대시보드 HTTP 200
- [x] 신 UI v2 — ✅2026-08-01 대표님 2차 정정 반영(**애플 디자인** — apple-design 스킬): 뉴트럴 다크·SF 대형
  타이포·press 즉시 피드백·reduced-motion/transparency 대응. **허브 홈 = 가운데 정렬 세로 메뉴**(1~4 키·esc),
  페이지 = 반투명 툴바+‹홈. **브리핑 = 서버측 한글 문장 조립**(JSON 덤프 폐지 — 오늘 성적/진입/놓친 것(사유
  상위 한국어 라벨)/반복 패턴(detail 문장)/최근 7일 표). 자동매매 = 자체 계기판(봇 프로세스·KILL 사유/시각·
  포지션 표·레인 심장박동·재발 감사). 스크린샷 3면 검증(허브·브리핑·자동매매 — kill 시각 키 버그도 스크린샷으로 발견·수정)
- [x] **대시보드 은퇴 1단계** — ✅2026-08-01: desk가 `crypto_reader` **인프로세스 직독**으로 전환(HTTP 프록시·
  iframe·dash 자동기동·ctl dash 버튼 전부 제거, RLock TTL 캐시 5s). 실측 = 렉 해소(v3_admin 0.9s·status 0.5s
  vs 구 15s+ 타임아웃) + bot_alive = 프로세스 프로브 1순위(잔상 오표시 봉합 — 구 A트랙 2항목 동시 해소)
- [x] **콘텐츠 확장 v3** — ✅2026-08-01(3·4차 지시): **브리핑 헤지펀드화**(미장 6지수 야후 무키·크립토 보드+BTC
  도미넌스·경제 캘린더=봇 무키 일정 재사용·뉴스 RSS 이중소스) · **관찰 페이지 신설**(심볼 탭 6·실시간
  시세/펀딩/OI 공개 GET·TradingView 차트(그리기 가능)·지지/저항/매물대/TF별 수급/판정 근거 **전부 한글 번역**
  — 번역 사전 SSOT=`desk_data.py`) · **성과 차트 4종**(일별 손익 바·시가평가 곡선·성장 vs BTC·언더워터 —
  경량 캔버스, 외부 라이브러리 0). 공개 호스트는 endpoints SSOT 파생(safety PASS). 스크린샷 4면 검증
- [~] **대시보드 은퇴 2단계 = 변형 24 이식** — ✅대부분 완료(2026-08-01 5차 지시): 오늘 산출량 0건 경보 ·
  시나리오 큐(진입밴드/SL/TP/TTL) · 게이트 최근 판정+누적 거절 사유(**한글 사유 사전** GATE_REASON_KR) ·
  관리 판정 저널(상황 27종·액션 9종 한글 사전) · 셀 졸업 1줄 · 로그 tail(레벨 필터) · 성과 KPI 확장(수익률·
  시가평가·미실현·최대낙폭·BTC 알파·재구성 검증 배지·먼지 구분) · 아쉬운 청산 복기 · 심볼별 성적 · 봇 뉴스
  우선(RSS 폴백) · **봇 시야 캔들차트**(15분봉+지지/저항/매물대 한글 라벨+진입▲청산▼ 마커 — chart_markers
  죽은 소스를 `shadow_account_fills` 직독으로 **재배선**, 미배선 ②해소) · 파생 관측 카드(OI/테이커/펀딩).
  판정표 SSOT = [`session_20260801_dashboard_migration_inventory.md`](../../pipeline/results/session_20260801_dashboard_migration_inventory.md).
  **잔여 4건도 완료(2026-08-01 6차 지시 — UI 전면 개편과 함께)**: 포지션 표 확장(마크가·미실현·ROE·
  plan_brief — 렌더 배선 완료, 실물 검증은 봇 가동 후 열린 포지션에서) · AI 데스크 해석(ollama_desk_brief
  store 실데이터 확인, caveats·"봇 매매 미사용" 라벨) · 청산 verdict 칩(잘함/아쉬움 — exit_reviews 조인,
  실데이터 검증) · 값 변화 flash(관찰 12s 자동갱신). 다음 = `dashboard/app.py`·`./ctl dash`·:9102 흔적 제거
- [x] **UI 전면 개편 v4 (2026-08-01 — DESK_UI_CRITIQUE P0~P2 집행)**: 860px 센터·1열 스택 폐기 →
  풀블리드 1560px·2열 관제 그리드·KPI 스트립(히어로 1~2)·카드 밀도 상향·문서형 헤더 폐지(툴바 흡수).
  **봇 시야 차트 v2** = TF 셀렉터(15분/1시간/4시간, TV interval 동기) + **레벨 층 분리**(구조 H1+ 진하게
  +TF 라벨 · 단기 흐리게/1h+에선 숨김 — SSOT는 `levels/query.py STRUCTURAL_MIN_TIMEFRAME` 거울, 표시
  dedupe 0.06%·라벨 충돌 회피·거래량 밴드·현재가선·진입밴드 음영). 대표님 실지적("근거 없는 저항선이
  현재가에 붙어있다") 실증 = 지지 −0.005%가 5m 잔요철, 구조 지지는 4h −0.19% — 원인은 봇이 아니라
  무필터 표시(봇 관리층은 이미 H1 하한, TP는 경제 하한으로 방어 · **봇쪽 잔여 = 240-bin 과분할 소스
  수리, query.py 주석의 "별도 캠페인" — Replay Lab 후보**). 우측 패널 = 구조/단기 레벨 표(TF 칩)·RSI(14)
  3TF·TF수급·도면·판정근거. 버그 3봉합 = TTL sentinel(무기한 표기)·승률 x100 이중 스케일(구 코드 유래,
  실측 51.0%)·perf 스트립 경합. 검증 = 스크린샷 4면(관찰 15m/4h·브리핑·자동매매·성과) + desk 테스트 6/6
  + safety PASS
- [x] **이식 중 발견 미배선 잔여 2건 — 실제로는 해소됨(2026-08-17 U4 문서 드리프트 정정)**:
  ①daily_review funnel 은 로그 파싱이 아니라 `scan_dispositions.sqlite3` 를 직독한다
  (`dashboard/crypto_reader.py:5115 _daily_funnel_from_store`, 호출부 `:5588`, KST 일 슬라이스)
  ③`risk_decisions.sqlite3`(06 사이징 인과)는 자동매매 페이지 '리스크 판정' 카드로 표시된다
  (`desk_data.trade_extras` → `reader.risk_decisions_summary()`, `desk_ui.html` 리스크 판정 카드).
  (②마커는 위에서 해소) — 체크박스만 낡아 있었다.
- [x] 자연어 초안 큐 → 번들 생성기 배선(R1-1 스키마 소비) — 2026-08-04 완료
  (`desk_data.generate_bundle_from_draft` + `POST /api/bundle_generate`, 3겹 fail-closed 검증).
  2026-08-17 추가: **수치 변주는 LLM 을 태우지 않는 결정론 경로**로 분리
  (`desk_data.save_parameter_variation` + `POST /api/replay/variation` — 검증은 같은 함수 재사용).


## V2 rebuild S06 인수 (2026-09-09)

- [x] 확정봉 히스토그램 캐시의 체결·관리·복기·excursion 전 행 동일성 보강, 실재생 2 passed.
- [ ] ADX/Hurst·초기 색인·배치 병렬화 후보의 전후 측정. 기존 메모 가속과 분리된 잔여다.
- 근거: [S06 세션](../../pipeline/results/session_20260909_s06_replay_acceleration.md).
