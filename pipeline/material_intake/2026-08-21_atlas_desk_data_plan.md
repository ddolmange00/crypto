# Material Intake - Atlas Desk data implementation plan

## Source

- Date: 2026-08-21
- Source type: `file` + `link`
- Source path or reference: `C:/Users/ddolm/aibrain/domains/invest/atlas/DESK_DATA_IMPLEMENTATION_PLAN.md`, `http://127.0.0.1:8768`
- User request: 계획과 시안을 읽고 Crypto Desk 앱을 전면 업데이트.
- Sensitivity: `private`

## Source Summary

- Key point: official macro/public originals를 PIT 원장에 수집하고 source-health와 자산 scope를 보존한 채
  stock/crypto Desk lens, 이후 decision bundle에 같은 사실을 전달한다.
- Evidence: plan Task 10~13은 crypto observation stores, reader/UI lenses, scheduler/health, integration smoke를
  명시한다. Task 18~20은 decision bundle과 authority promotion을 별도 후속으로 둔다.
- Limits or uncertainty: :8768은 API 없는 정적 Atlas 시안이다. stock 파일은 다른 repo이며, 이 repo는
  mainnet public-read + paper-shadow, order/signing capability 0 경계다.

## Project Relevance

- Active Phase fit: Desk 관측·표시 data-plane은 F축 보강으로 즉시 적용. decision authority는 현행
  Phase 2-G0 큐와 안전 경계를 따라 별도 슬라이스.
- Affected modules or docs: briefing observation infra, macro/social producers, CryptoReader, Desk API/UI,
  scheduler, observe/infra plans and checklist.
- Existing local pattern to reuse: WAL observation stores, read-only `CryptoReader`, `crypto_desk.py` scheduler,
  existing five briefing lenses and Hyperliquid cohort.
- Conflicts with current code or policy: plan의 `LIVE_DECISION`은 현 repo에서 허용되지 않는다. 로컬 hazard
  calendar 권위도 공식 ICS로 자동 교체할 수 없다.

## Extracted Ideas

| ID | Idea | Evidence From Source | Expected Benefit | Risk / Safety Concern | Verification Needed | Routing |
|---|---|---|---|---|---|---|
| MI-001 | Crypto macro/public PIT observation plane | Task 10 | 실제값·원문·provenance 보존 | lookahead, secret, store coupling | PIT/error/restart tests | `apply now` |
| MI-002 | Five source-aware briefing lenses | Task 11 | mock/glossary를 실제 facts와 결측으로 교체 | XSS, stock HIP-3 scope 혼입 | payload/JS/browser tests | `apply now` |
| MI-003 | Per-source cadence/health | Task 12 | 한 원천 장애가 전체 briefing을 막지 않음 | 429 폭주, stale 위장 | scheduler/health regressions | `apply now` |
| MI-004 | Decision bundle/authority promotion | Tasks 18~20 | 향후 판단 lineage | 현 안전/Phase와 `LIVE_DECISION` 충돌 | replay/authority design review | `Phase defer` |

## Apply Now

- Idea: MI-001~003와 Task 13의 offline/temp integration.
- Files to inspect first: existing CryptoReader, Desk API/UI, macro calendar, Hyperliquid projection/tests.
- Files to change: session result의 변경 파일 목록 참조.
- Tests / checks: 201 targeted tests, compile, static secret/order scan, isolated Browser smoke, independent QA.

## Registry Candidates

- Candidate title: 없음 — 현행 V3 PLAN/layer plan에 직접 반영.
- Suggested impact: `Moderate`
- Suggested target Phase: F-axis Desk data-plane.
- Why it belongs there: 신규 독립 backlog가 아니라 기존 Desk/observe/infra 계약 강화다.

## Deferred To Phase

- Deferred idea: append-only source-health history, model/components/cross-asset reaction producer,
  crypto decision bundle/counterfactual authority.
- Target Phase: Task 18 replay 전 및 현행 Phase 2-G0 이후.
- Prerequisite: reaction provider 계약, PIT lineage, paper-shadow authority review.
- Reason for deferral: 현재 slice의 UI/data plane을 넘고 실행 판단 계약을 변경한다.

## Rejected / Not Useful

- Rejected idea: crypto `LIVE_DECISION` 구현.
- Reason: 현 프로젝트는 주문/서명 코드 0, paper-shadow 전용이다.

## Follow-Up Questions

- Question: 실제 public source collector temp smoke를 실행할 승인 시점.
- Why it matters: 외부 read-only 호출이지만 runtime/collector start 명시승인 게이트다.

## Promotion Log

- REGISTRY updated: `no`
- IMP detail file created: `no`
- PHASE.md updated: `no`
- Session result referencing this intake: `pipeline/results/session_20260821_crypto_desk_data_update.md`

## Design Follow-Up - 2026-08-21

- User clarification: 데이터만이 아니라 `http://127.0.0.1:8768/#/desk`에 구현된 UI 디자인대로
  Crypto Desk 전 화면을 개편한다.
- Reference audit: Atlas 실제 Chrome DOM/computed style과 1360/844/433px 화면을 확인했다. 이식 대상은
  Atlas 연구 사이트의 전역 stock/crypto chrome이 아니라 `.desk > .dnav + .desk-body > .dx` terminal
  language다.
- Applied now: :9103 Desk의 hub/shell/rail/topbar/page heading/card/table/pane/responsive composition을
  flat evidence surface로 교체했다. 실제 데이터/API/loader/DOM ID와 watch·trade·backtest 조작 계약은
  유지했다.
- Hardening found during visual verification: persisted `kill_reason`과 replay draft 등 사용자·원천 문자열이
  `innerHTML`에 도달하는 저장형 self-XSS를 escaping하고 회귀 테스트를 추가했다. hash navigation,
  Back/Forward, trade subview, keyboard editable/modifier guard도 함께 잠갔다.
- Verification: 204 targeted tests PASS; isolated Edge at 433/844/896/897/1360px with page overflow 0,
  flat-card contract, legacy/canonical route, Back, keyboard, malicious fixture assertions PASS. 운영 관측
  SQLite 3개의 size/mtime은 probe 전후 동일했다.
- Scope boundary: bot/collector/runtime 미기동, backend schema와 주문·서명·authority 경로 변경 0.
- Session result: `pipeline/results/session_20260821_atlas_desk_ui_redesign.md`

## Watch Listing-History Resistance Follow-Up - 2026-08-21

- User clarification: 강한 상승장에서 짧은 최근 창만으로 상단 저항이 사라지므로 전체 봉 또는
  TradingView 장기 데이터를 구조 판독에 쓰고 싶다.
- Root cause: Desk fetch는 H1 500/H4 180이지만 authoritative `build_level_book`은 고정 suffix H1 269/H4
  155만 사용한다. 따라서 raw fetch 수만 늘려도 구조 geometry는 byte-equivalent이며 오래된 상단은 계속
  잘린다. TradingView Advanced Chart/widget은 Desk에 market data를 공급하는 계약이 아니며 외부 검산 UI다.
- Applied now: 봇의 fixed suffix는 불변. 기존 allowlisted/fail-closed
  `BinancePublicRestSource.klines_range`로 2019-01-01 pre-listing bound부터 D1 closed history를 전부 읽는다.
  성공 6시간 cache, 실패 60초 재시도, close 15분 guard. 기존 `build_swing_levels`의 confirmed two-touch
  band만 `venue_listing_history`로 live zones와 crypto briefing evidence에 합친다.
- Truth states: complete history + confirmed overhead = 역사 저항. complete history + 현재가가 venue closed
  high 위 = `VENUE_PRICE_DISCOVERY`/저항 미생성. incomplete/stale history는 price-discovery를 주장하지 않는다.
- UI: 상장 이후 일봉 bar count/date/touch/source time을 표시하고, TradingView는 “Desk 레벨 데이터 원천
  아님”으로 명시한다.
- Verification: BTC public read 2,539 D1 bars(2019-09-08~2026-08-21), venue high 126,208.5,
  current mark 약 75,135에서 nearest confirmed D1 resistance 약 76,007(+1.10%, 3 touches). 관련 desk/API
  203 tests, core range 7 tests, chart harness 44/44, py_compile/diff check PASS. safety scan은 기존 spot-public
  URL warnings 2건·new error 0. runtime/collector/order/signing/DB write 0.

## Crypto-First Briefing And Operational UX Follow-Up - 2026-08-21

- User clarification: AI desk가 미국 증시 연결만 서술하지 말고 현재 crypto breadth/BTC 구조·지지·저항·
  매물대·news/event·whale·FOMO와 bounce/retest/fake-bounce 조건을 실제 수집 근거로 브리핑해야 한다.
  브리핑만이 아니라 observe/auto-trade/backtest/self-development도 Atlas HTML의 정보 위계로 보강한다.
- Root cause: `ollama_desk_brief.py`의 system/input/output 계약이 US snapshot 중심이며, 이미 Desk에 있는
  crypto board·observe structure/flow·scenario·news·cohort를 producer가 소비하지 않았다. 따라서 prompt
  문구만 바꾸지 않고 producer → store → reader → API → escaped UI 전체 계약을 교체했다.
- Applied now: `crypto_briefing_evidence.v1`, level proximity와 explicit unconfirmed reaction, strict v2
  output/evidence/numeric validation, append-only history/attempt receipt, lineage/freshness UI. 전 operational
  page에는 실제 데이터 host를 유지한 채 surface flow와 page-specific split을 추가했다.
- Safety boundary: interpretation-only이며 order/risk/kill consumer가 없다. runtime/collector/POST는 기동하지
  않았고 Atlas dummy/live-decision 문구를 가져오지 않았다.
- Verification: 관련 210 tests, Python compile, diff check PASS. 격리 static Browser에서 5개 route의 최신
  surface class/flow와 document overflow 0을 확인했다. 실행 중 :9103은 시작 시 읽은 HTML을 보유하므로
  다음 앱 재시작 전에는 이전 UI가 보인다.
- Session result: `pipeline/results/session_20260821_crypto_first_brief_and_operational_ux.md`

## Windows Startup Screenshot Follow-Up - 2026-08-21

- Source: 대표님 screenshot — packaged `CryptoTrader.exe`가 `_run_desk_flag`의 `sys.stderr.write`에서
  `cp949 codec can't encode character '\u2014'`로 종료.
- Root trace: child ensure는 먼저 UTF-8 log에 `port 9103 is occupied by a NON-desk process — ...`를 남겼다.
  old Desk teardown 중 TCP connect와 HTTP signature probe 사이에 listener가 사라졌으나 `_ensure`가 포트를
  재확인하지 않아 1차 오판했고, GUI 셸이 그 오류를 cp949 stderr에 재기록하며 2차 UnicodeEncodeError로
  원인을 덮었다.
- Applied now: signature probe 뒤 포트가 free면 fresh signed Desk spawn으로 재수렴. 여전히 점유 중인 unsigned
  listener는 기존처럼 fail-closed. frozen/windowed stream은 unencodable 문자를 backslash-safe하게 출력하며
  원문은 UTF-8 durable log에 보존한다.
- Verification: two direct regression tests, related 212 tests, py_compile/diff check, PyInstaller rebuild,
  built EXE self-test PASS. 앱/데스크/collector/bot runtime은 기동하지 않았다.
- Session result: `pipeline/results/session_20260821_windows_desktop_cp949_reopen_fix.md`

## Live Watch Follow-Up - 2026-08-21

- User clarification: 관찰 본문도 Atlas watch의 정보 위계·박스 구성·시각화로 전면 교체하고, 앱에서
  지지·저항과 구조 반응을 현재 시장 기준으로 즉시 관찰해야 한다.
- Root cause: watch API는 요청 시점의 공개 mark/klines와 bot scan이 9.7일 전 저장한 level/flow/regime을
  한 payload에 섞었다. 자동매매 OFF의 정상 앱 수명주기는 bot scan producer를 시작하지 않으므로 12초 UI
  poll은 오래된 level을 반복 재표시할 뿐이었다. 전체 bot 기동은 entry/manage paper-shadow 범위를 함께
  넓히므로 해결책이 아니다.
- Applied now: public-read-only `desk_live_structure.v1`이 6개 TF를 병렬·per-key cache로 읽고 기존
  `LevelBook`을 재사용해 closed-candle structural/micro bands와 provenance를 만든다. 15분 확정봉으로
  support reaction, reclaim/retest wait, fake-bounce risk, resistance rejection, breakdown/retest wait를
  판정하며 다음 확인과 invalidation을 제공한다. 저장 bot snapshot은 `historical_context_only`다.
- UI: current map → compact primary axes → live chart/flow → structure zones → folded TV/AI/source/bot archive.
  레벨 band를 차트 음영으로 그리고 round/24h reference는 structural=false로 분리한다.
- Startup: boot 직후 BTC/15m public-read 관찰을 1회 예열한다. 관찰 진입이 15초를 넘으면 예열 응답을
  재사용하지 않고 현재 데이터를 다시 요청한다.
- Verification: 197 desk/API tests + 29 Windows/UTF-8 tests, chart harness 44/44, py_compile/diff-check,
  safety invariant PASS. 격리된 no-background-loop server에서 public API `quality=current`, 구조 age 0.03s,
  old snapshot age 14,034.7m/context-only를 실측했다. Chromium 1360/844/433px에서 document overflow 0,
  14-axis compact grid와 collapsed TV/archive를 확인했고 `#hub` 부팅만으로 observe GET 1회를 확인했다.
  격리 listener는 종료 확인했다.
- Boundary: bot runtime/collector/order/signing capability를 시작하거나 추가하지 않았다.
- Session result: `pipeline/results/session_20260821_atlas_desk_ui_redesign.md`
