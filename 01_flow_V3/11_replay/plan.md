---
type: implementation-plan
status: active
updated: 2026-08-01
component: 11_replay
code_target: 00_auto_trade/src/auto_trade/research/replay/
---

# 11_replay 실행 계획 (Claude 실행층 — 체크는 작업한 턴에)

> Goal 소제목 1-A~1-E의 실행 분해. 세부 계약은 착수 시 조사 후 확정(승인 불요 — 규약 2조).
> 상세 설계 원료 = [REPLAY_LAB_DESIGN.md](../REPLAY_LAB_DESIGN.md)(코덱스 토론본 — 채택/기각은 실코드 대조 후).

## R0. 착수 조사 — ✅ 완료 (2026-08-01)
- [x] REPLAY_LAB_DESIGN 판정표 — 채택 다수·핵심 정정 5(F1 SqliteTrialLedger 기존재·F5 bookDepth 아카이브 실재(2023-01~)·F6 파생지표 REST 30일 한계는 metrics 아카이브가 대체·D1 동적관리 재현 기각(번들 확정)·D4 maker 기각). 원문 = research.md §R0-1
- [x] 데이터 소스 실측 — **1차 소스 = Binance 공개 아카이브**(klines 2019-12~·markPriceKlines·fundingRate·metrics·bookTicker/bookDepth — 프레임 필수 입력 전부 EXACT/DERIVED). 로컬 store는 보존 3일/30일이라 부적격(C7 기각). 재구성 불가 = forceOrder·매크로/GEX(해당 무기 abstain)
- [x] SYSTEM_AUDIT 3분류 — 결함 17·미배선 15·설계선택 6·반증 5 · RL흡수 13·RL선행 16·독립 21. SSOT = `pipeline/results/session_20260801_system_audit_triage.md`

### R0 → lead 판정 확정 3건 (2026-08-01)
- [x] 패키지 = `auto_trade/research/replay/` 단일 응집(코덱스 4패키지 분산안 기각 — R1 스미어링 재판 방지)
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
- [x] ADX/Hurst 후보 전후 측정 — 09-11 ADX 전체 봉 캐시는 기각·원복, Hurst 로그수익률 캐시는 결과 동일·3교대 CPU 감소를 확인해 채택했다. 관련1,267검증과 독립9체크 통과.
- [~] 초기 색인·배치 병렬화 — 기존 loader 좌표 재사용으로 transport 중복 복사를 제거하고 batch `workers=1/2`를 구현했다. 동결 bounded 결과 동일성은 확인했으며, 전체 historical 병렬 재생·가속률 측정은 잔여다.
- 근거: [S06 세션](../../pipeline/results/session_20260909_s06_replay_acceleration.md).

### 09-13 초기 색인·batch bounded 검증 인수

lead의 격리 동결 로컬 oracle은 **2 passed, 30 deselected in141.32s**다. 소스·테스트 **695파일**의 manifest가 실행 전후 일치했고 09-13 읽기 전용 재해시에서도 변경0이다. Native spawn fixture의 순차/2-worker 결과·예외 동일성, 기존/새 색인 scripted dataset의 실제 진입·청산 및 run_id/report/fills/manage/exit review/excursion 동일성을 확인했다. 진행 소스 변경으로 run_id가 달랐던 초기 실패 영수증은 보존했으며 oracle을 약화하지 않았다.

기존 loader/cache를 재사용하는 범위이며 새 cache 계층을 추가하지 않았다. **실제 다중 전략 historical 병렬 재생의 전체 wall/CPU/RAM·전체 가속률은 미측정**이다. 국소 초기 색인 비용 감소나 fixture141.32초를 전체 재생 배속으로 해석하지 않는다. S12 원본 실행·동결 arm을 변경하거나 새 heavy replay를 시작한 증거 갱신이 아니다.
[bounded 결과와 한계](../../pipeline/results/session_20260911_desk_exposure_execution_bundle/s06_acceleration/results.md) · [2개 oracle 출력](../../pipeline/results/session_20260911_desk_exposure_execution_bundle/s06_acceleration/oracle_20260911T161222Z/result.txt) · [695파일 동결 영수증](../../pipeline/results/session_20260911_desk_exposure_execution_bundle/s06_acceleration/frozen_oracle_result.json).

### 09-11 반복 지표 계산 후속

확정봉36좌표의 순수 conditions 조사에서 warmed ADX 요청1,764회가49개 내용 키를 반복했다.
같은 계산식의 임시 캐시는 실제 계산49회 및 raw ADX/Hurst·전체 conditions 결과 동일을 확인했다.
probe는 마지막 과도한 import assertion에서 실패했으므로 전체 PASS나 확정 가속률로 기록하지 않는다.
[원 측정·한계](../../pipeline/results/session_20260911_algorithm_continuation_bundle/s06_profile/results.md).

ADX 후보는 정수/실수 키 충돌·해시 불가능한 메타데이터 반례를 교정한 뒤 관련1,285검사를 통과했다.
그러나 새 봉·숫자·datetime 객체를 만드는 원 구현 대비3회 교대 비교에서 CPU 절감 중앙값은
**-0.03125초**, 포화 추적 메모리는약34.8MB였다. 일관된 가속 근거가 없어 **기각**하고 해당4개
작업 파일을 검증 baseline으로 복원했다. 기존 S11·사용자 변경은 보존했다.
[후보 원본·원복 해시](../../pipeline/results/session_20260911_algorithm_continuation_bundle/s06_profile/adx_cache/lead_rejection.json).

현재 계약은 `observe/indicators.hurst_from_closes`의 기존 가격→로그수익률 변환·유효값 선택·적응형
lag를 매번 실행한 뒤, **실제 로그수익률 튜플+유효 lag**만128키 helper로 재사용하는 것이다.
원 `hurst_exponent` 산술은 유지하고, 비유한 수익률·다른 lag형은 원래 동작을 유지한다.
봉의 metadata를 캐시 키로 보존하지 않는다. 모든 frame·future 검사·과거48상태·주문·보호·복기를 유지한다.

검증은 지표/conditions·manage 및 기존 소비자, cache 실제 hit와 비어 있지 않은 생애 원장의
체결·관리·복기·excursion 동일성이다. 성능은 원 구현 AST를 복원한 대조와 같은 실제36좌표·새 객체로
교대 측정하여 추가 검사·변환 비용까지 포함한다. 순수 helper 우회는 격리 검증에만 쓰며 운영 토글은 없다.

Hurst 채택 증거: 관련1,267 passed(61.16초), 659파일 검사 중 변경0. 같은 소스의 cached/uncached
실제 생애 원장·report·run_id가 같았고 미래 봉 검사도 유지됐다. 독립9체크 및3교대 원 구현 비교에서
36좌표당 CPU 절감은0.078125/0.21875/0.1875초, R/S 계산36→2회였다. 128키 포화 추적 메모리는
약2.06MB이며 전체 리플레이의 시간/RSS 감소율은 아직 측정하지 않았다.
[후속 결과](../../pipeline/results/session_20260911_algorithm_continuation.md)·
[실측 원 출력](../../pipeline/results/session_20260911_algorithm_continuation_bundle/s06_profile/hurst_cache/sol_validation.json).

### 09-11 S12 통계 입력 정밀도 보존 (검증 완료)

DailyEquityPoint와 ArmResult의 통계용 log_return JSON 반올림을 제거하고 원 float의 왕복 정밀도를
보존한다. 기존 `-inf` sentinel과 표시용 금액 형식은 유지한다. 실제 producer→arm→paired→JSON→
재계산 회귀 및 report/experiment 테스트를 실행한다. 직접 ArmResult 반례는 정밀도 문제이며 기본
runner의 저장 판정 불일치 일반화는 기각했다. tiny 양수 fixture를 경제 유의성 증거로 쓰지 않는다.


실행 결과: 두 report/experiment 모듈101개와 실제 일별 원값 왕복을 검증했고, 최종 **엔진7865 passed/1 skipped·소비자347 passed, 663파일 각 실행 전후·실행 간 동일**를 확인했다. [원 출력](../../pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/enrollment_results.md). 다음 A/B는329파일/arm·단일 변경·12순수벡터/arm만 준비했으며 경제 우위는 미측정이다.


### 09-11 일별 평가자산의 자정 좌표 교정 — 검증 완료

report.py `_kst_midnights` 한 함수에서 실제 순간과 universe의 자정−1ms 좌표를 정수 timedelta로 연결하고 원래 aware datetime 범위로 필터링한다. 같은 calendar SSOT를 유지하며 정확한 시작 자정의 첫날과 종료 직전µs/ms 경계를 바로잡는다. 기존 PIT/현금/펀딩/mark·부분일·원 float 계약은 그대로다.

새61케이스 원본48fail/13pass→관련255pass, 독립QA9680경계와 quant 경제/파산/PIT, **엔진7926 passed/1 skipped·소비자347 passed, 663파일 각 실행 전후·실행 간 동일**. 공유 core5 소스로 전체7일 A/B를 시작했으며 수익 효과의 완료 선언은 하지 않는다. [소스·원 반례·회귀](../../pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/historical_results.md).


<a id="dx08-replay"></a>
## 2026-09-11 DX08 새 구조 검증과 기존 실행 인수

중앙 DX00/DX08 및 이월 S06/S10/S12/S18를 연결한다. **새 기능은 새 trial에만 넣고 기존 arm을 고치지 않는다.**
**Files:** `00_auto_trade/src/auto_trade/research/replay/dataset.py`, `replay/loader.py`, `replay/transport.py`,
`replay/driver.py`, `replay/report.py`, `replay/experiment.py`, `replay/batch.py`,
`learn/trials.py`, `learn/paired_block.py`, `learn/effective_n.py`.
재현 입력은 DX01 availability/raw/revision, DX03 시나리오, DX04 fill 관계, DX05/06 목표·관리 정책이다.

### 기존 S12 고정 pair

- 먼저 `pipeline/results/session_20260911_algorithm_continuation.md`의 종료 인계를 읽는다.
  `s12_ab/historical_full_pair_20260911/`은 같은 continuation_bundle 아래에 있다.
- `execution.json` 유무만으로 실행 실패/종료를 단정하지 않는다. `child_processes.json`·arm outputs·
  실제 PID 생성시각/command line·parent 관계를 함께 확인한다. 이전 PTY 소실로 중복 기동하지 않는다.
- 고정 core5, UTC09-02 15:00~09-09 15:00, KST7일, step1m, warmup58499, planned120972,
  seed10000, 각 arm329 source 파일을 보존한다. source는 `historical_arms_20260911`의 동결본이다.
  arm172800초는 timeout 예산이지 예상 완료시간이 아니다. 실행 중이면 독립 계약/UI 작업을 병행한다.
- 완료 후 각 KST일 시작/종료 equity·funding boundary·현금/비용·모든 시도·maker/taker exposure·partial fill·
  미종결/censored·실제 표본수/분모·trial/holdout을 대사한다. 실패하면 원문과 상태를 보존한다.
  MODELED L2/queue·event-time-assumed·download snapshot 자료는 실제 L2 전체 체결 우위 증거가 아니다.

### 새 기능 평가의 실행 순서

- [ ] 1. DX01 feature/시간/단위 정확성→DX02 evidence 안정성→DX03 가설 상태→DX04~06 event-driven campaign
  replay 순으로 fixture 검증한다. 새 provider history가 event-time만 있으면 당시 available 자료로 위장하지 않는다.
- [~] 2. S06 초기 색인·batch 구현과 동결 bounded oracle 2pass/141.32초·695파일 동일은 위 인수 절로 확인했다. 실제 historical 다중 전략 결과 동일성 및 전체 wall/CPU/RAM·가속률 측정은 남아 있다.
  같은 데이터/CPU/worker에서 초기 로드와 전체 replay 시간을 따로 측정한다. 이미 채택한 Hurst 국소 개선 재작성 금지.
- [ ] 3. 비교 실험을 immutable trial에 등록한다: 기존 단일방향 요약 vs 두 축, 기존 진입 vs evidence Layer,
  기존 배분 vs 목표노출 제어, 축소/반전 vs 비용을 포함한 hedge. HTF 완전금지안은 역사 연구 comparator일 뿐
  production의 삭제된 membership gate를 되살리지 않는다.
- [ ] 4. 기간·심볼·정책·latency·maker/taker·slippage·실제 funding·부분체결·cancel/replace·queue 가정을
  동일하게 하고 Layer/position/campaign의 경제 분모를 09와 대사한다. 7일 arm의 결과를 새 feature 증거로 재사용하지 않는다.
- [ ] 5. walk-forward + regime/scenario/family 조건별 평가, 비용/지연/체결 민감도,
  공통 시간 block bootstrap/Monte Carlo를 실시한다. 상관 있는 동시 포지션을 독립 trade로 shuffle하지 않는다.
  random seed·정책/데이터 hash·파산 terminal·검열·effective_n·모든 시도를 보존한다.
- [ ] 6. S10 계수0/INCONCLUSIVE는 해당 OOS 증거로만 갱신한다. S14 보정·S15 성장 최적 정책·S18 M2~M4의
  기존 acceptance를 평가한다. 미지원 원천/표본/미성숙 hypothesis 때문에 평가 불가하면 이유와 다음 입력을 남긴다.
- [ ] 7. 완성된 구조를 paper 실제 관측/가상 체결에 연결한 뒤 historical와 실제 차이를 대사한다(DX09).
  source/API 무료 접근 성공·synthetic fill 성공·실제 비용 우위는 서로 다른 증거 등급이다.

필수 replay 벡터: 빠른 target 역전 중 미체결, partial add 후 reduce, hedge 한쪽 fill,
재시작 중 fill 중복, 미래 source/revised onchain history, 실제0 vsno coverage, KST 자정/UTC·µs경계,
fees/funding 이중 차감, 실제 손실 예산 소진·0-fill 재시도·예산 root 우회, 공개원천 rate limit, 사후라벨 유입.

```powershell
.venv/Scripts/python.exe -m pytest -q tests/auto_trade/research/replay tests/auto_trade/research/learn/test_paired_block.py tests/auto_trade/research/learn/test_acceptance_trials_pit.py tests/auto_trade/research/learn/test_effective_n.py tests/auto_trade/research/learn/test_cash_capture.py
```
장기 실행 command는 기존 replay CLI/experiment의 현행 `--help`와 기존 arm manifest를 읽어 정확히 생성한다.
실행 전에 `trial_id`, output path, frozen source, dataset hash, time window, requested/completed coverage,
timeout·자원예산을 실행 결과 디렉터리에 보존한다. 알 수 없는 CLI 인자를 계획에서 만들어 고정하지 않는다.
### DOCX §14 연구 후보의 전량 등록

DX08의 trial 목록에 다음을 모두 넣고 탐색 결과·기각 근거·표본 부족을 같은 원장에 남긴다.
이는 결과가 검증되지 않은 정책을 production에 바로 적용한다는 뜻이 아니다.

| 후보 | 비교·산출 | 소비 |
|---|---|---|
| 확률 보정 | isotonic vs logistic, OOS reliability/Brier·분포별 오차 | 09 DX08 |
| adaptive target | 기존 공동 배분을 기준으로 선형 의견·rule controller·contextual bandit 후보 비교; replay 범위에서 학습/행동/보상 시점을 분리 | 06 DX05/S15 |
| layer 정책 | 고정3단계 comparator vs evidence-adaptive 개수/배분; loss 뒤 추가·tail loss·turnover 평가 | 08 DX06/S13 |
| gross/net 제어 | 같은 순노출의 축소/반전/hedge 비용·MDD·margin/청산 비교 | 06/08 |
| feature 가치 | spot/perp divergence·liquidation velocity·anchored VWAP·volume profile HVN/LVN의 기존 구현·중복 재확인 후 ablation | 01/02/04 기존 경로 |
| 이벤트 정책 | 발표 전후 multiplier/cooldown의 지연/기회비용/비용 민감도; 예시 숫자 채택 금지 | 01/06/08 |
| freshness | penalty와 stale source의 신규 위험 차단이 만드는 false reject·coverage·재현성 | 01/06 |
| 설명/행동 목적 | SCOUT/CONFIRM/ADD/HEDGE/REDUCE/TP/EXIT 목적 코드→원장·귀속·UI 왕복 | DX04/DX06/DX07 |

후보 구현은 해당 기존 순수 정책/평가 경로를 확장한다. unused 독립 engine·매매 방식 env 토글을 만들지 않는다.
학습기 비교가 데이터/표본 때문에 불가능하면 검증 도구와 trial spec은 완성하고 효과 판정은 INCONCLUSIVE로 남긴다.
