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
- [~] R1-2 VirtualClock(3메서드) + HistoricalTransport(와이어 JSON·미래봉 차단) — 2026-08-01 opus 일꾼 구현 중.
  `ticks.py` 차단점 실측 확정: watch_tick만 `time.monotonic()` 직호출(entry/manage는 이미 주입식
  `_monotonic_now()`) — 1줄 수정+2렌즈는 일꾼 산출 통합 시점에
- [~] R1-3 — 실측: `build_runtime`에 clock/transport/notifier 주입 seam **이미 존재**(bootstrap.py:431,
  ExchangeClock 1.0s 드리프트 거부 때문에 시계는 객체째 주입하는 설계 주석까지 완비). 잔여 = inert
  notifier 기본 강제 + replay 조립 진입점에서 seam 소비 확인
- [~] R1-4 DatasetManifest v1 + 아카이브 다운로더(dry-run) — 2026-08-01 opus 일꾼 구현 중
- [ ] R1-5 replay driver(closed-bar 경계 scan→watch→entry→exit 순차, TickContext 합성) + 격리 store(`data/replay/runs/<id>/`)
- [ ] R1-6 매뉴얼 실행기(playbook executor — manage 소유, `simulate_protective_triggers` 재사용) 배선
- [ ] R1-7 종단 리포트 v1: funnel + economics(gross/fee/slippage/funding/net — funding_R만 신설) + inspect 1건
- [ ] R1-8 재현성 계약 테스트: 동일 manifest+번들 digest = byte-동일 리포트(E9 — 난수원 0 실측 확인됨)

## R2. 전략 재수립 루프
- [ ] 전략 1개 파일럿(예: A_pullback) 종단 백테스트 → 성적표 양식 확정
- [ ] 19 전략 일괄 성적표 → 통과 기준(대표님과 임계 확정) → roster 재구성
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
- [ ] **이식 중 발견 미배선 잔여 2건**: ①daily_review funnel 로그 파싱 → `scan_dispositions.sqlite3` durable
  전환(KST 일 슬라이스 최초 성립) ③`risk_decisions.sqlite3`(06 사이징 인과) 화면 미표시 (②마커는 위에서 해소)
- [ ] 자연어 초안 큐 → 번들 생성기 배선(R1-1 스키마 소비 — Replay Lab 연결 시)
