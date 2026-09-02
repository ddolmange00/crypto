# Session Result - Atlas Crypto Desk UI redesign

## Outcome

`http://127.0.0.1:8768/#/desk`의 Atlas terminal 디자인을 실제 Desk `:9103`의 전 화면에 이식했다.
Atlas 더미 데이터나 연구 사이트의 stock/crypto 전역 chrome은 복사하지 않았고, 기존 real API와
operational control은 유지했다.

## Goal Contract

- Result: hub, briefing, observe, auto-trade, backtest, self-development가 하나의 flat evidence surface와
  동일한 정보 위계·반응형 문법을 사용한다.
- Boundary: `scripts/ops/desk_ui.html`과 UI contract tests만 수정한다. backend schema, collector,
  bot runtime, 주문·서명·decision authority는 건드리지 않는다.
- Verification: existing API/DOM ID 보존, JS parse, canonical/legacy hash navigation, keyboard,
  malicious persisted strings, 433~1360px overflow와 Atlas flat-card contract를 검사한다.

## Implementation

- Atlas tokens를 적용하고 10.5rem local rail, 2rem gap, 88rem evidence surface, no-radius/no-shadow,
  thin divider, compact mono metadata/table typography로 공통 shell을 재구성했다.
- cinematic hub를 상태 한 줄과 5개 flat destination row로 교체했다.
- 모든 operational page에 page heading/lede/provenance hierarchy를 추가하고 briefing lens와 KPI,
  observe evidence, trade controls, replay panes, growth log를 같은 dense pane/table 문법으로 통일했다.
- `56rem`에서 rail을 horizontal wrap으로 전환하고 모든 split을 한 열로 접었다. 구 1100px compressed
  rail 규칙과의 901~1100px 충돌을 제거했다.
- canonical routes `#brief:<lens>`, `#watch`, `#trade:<subview>`, `#btest`, `#grow`를 발행한다.
  legacy `#brief`, `#perf`를 수용하며 Back/Forward와 invalid-to-hub를 지원한다.
- INPUT/TEXTAREA/SELECT/contentEditable와 modifier chord에서 1~5/Escape navigation을 차단했다.
- `kill_reason`, replay draft/setup/strategy/bundle, roster/trade/watch/performance/growth 문자열을
  HTML/attribute context에 맞게 escape하고 inline graduation name interpolation을 제거했다.

## Roles And Review

- `desk_ui_mapper` (read-only): Atlas 실제 DOM, computed CSS, desktop/mobile screenshot, current Desk
  interaction/data binding을 대조했다.
- lead: common shell과 page composition, routing, escaping, tests를 구현·통합했다.
- `desk_qa_review` (read-only, adversarial): shell/DOM mismatch, breakpoint collision, hash SSOT,
  keyboard interception, stored XSS와 desktop external-link risk를 검수했다. accepted finding을 반영했고
  inspected scope에서 S0는 없었다.
- Used skills: Browser control은 Atlas의 실제 56rem breakpoint와 layout dimensions를 확정하는 데,
  safe-probe는 runtime/DB를 건드리지 않는 fixture server 검증에, variant-analysis는 동류 innerHTML
  sink 전수검색에 사용했다.

## Verification

### Automated

```powershell
.\.venv-win\Scripts\python.exe -m pytest -q tests/test_briefing_observations.py tests/test_crypto_dashboard_app.py tests/test_hyperliquid_dashboard.py tests/test_crypto_desk.py tests/test_windows_desktop.py
```

- Result: `204 passed` (exit 0).
- Added contracts: Atlas shell/responsive selectors, canonical/legacy route and trade subview hash,
  persisted status/replay escaping.
- `git diff --check -- scripts/ops/desk_ui.html tests/test_crypto_desk.py`: PASS.

### Isolated browser

Pure fixture HTTP server on temporary port `19108` served the static UI and stub JSON only. It did not import
`crypto_desk.py`, open observation stores, start collectors, or call public endpoints.

- 1360px: local rail 168px, content flat, no page overflow, rounded-card contract false.
- 844px and 433px: horizontal rail, one-column composition, `scrollWidth == innerWidth`.
- exact boundary: 896px horizontal rail; 897px 168px local rail; both overflow 0.
- canonical/legacy routes, `#perf -> #trade:perf`, Back, invalid-to-hub, SELECT/contentEditable/modifier key guard PASS.
- malicious kill reason, draft text, and attribute-breaking fixture: injected element 0, script flag 0.

### State isolation

The following observation stores had identical size and UTC mtime before and after browser verification:

- `public_figure_posts.sqlite3`: 77,824 bytes / `639228486398769538`
- `macro_releases.sqlite3`: 49,152 bytes / `639228486396311078`
- `hyperliquid_observations.sqlite3`: 479,232 bytes / `639228486599190603`

## Remaining Risk

- macOS `WKWebView` and Windows pywebview에서 `target=_blank` 원문/TradingView 링크가 외부 브라우저로
  열리는지는 실제 설치 셸 수동 확인이 남았다. UI와 data/action path에는 영향이 없으며, 승인 없이
  desktop runtime을 기동하지 않았다.
- Pretendard/JetBrains Mono는 네트워크 폰트 로딩 없이 선언되어 미설치 장비에서는 기존 system/mono
  fallback을 사용한다.

## Watch Live Structure Follow-Up - 2026-08-21

### Outcome

관찰 화면을 Atlas watch의 실제 읽기 순서로 다시 구성하고, 자동매매 OFF일 때 멈추던 bot snapshot level을
현재 레벨로 쓰지 않게 했다. 앱의 관찰 요청은 공개 확정봉으로 fresh structure를 즉시 계산한다.

### Root Cause And Boundary

- 유일 level producer가 bot scan worker에 묶여 있었고 정상 `auto-trade OFF + kill 없음` desktop startup은
  그 bot을 시작하지 않았다. 실제 latest snapshot은 약 9.7일 전이었다.
- API는 request-time mark/klines에 그 오래된 level을 합쳐 차트에 권위 있게 표시했다.
- 전체 bot을 켜는 수정은 entry/manage paper-shadow worker까지 시작하므로 기각했다. 새 plane은 Binance
  USD-M public GET과 pure `LevelBook` 계산만 사용하며 store/order/key/signed request를 만들지 않는다.

### Implementation

- `1m/3m/5m/15m/1h/4h` 공개 kline을 source별로 병렬 수집하고 한 TF 실패가 나머지를 막지 않게 했다.
- 진행봉을 제외한 `CandleBar`와 기존 `build_level_book`으로 structural(1h+)·micro zone, source close,
  timeframe/kind/confluence/touch/age provenance를 보존한다. H1은 Hurst SSOT 480 returns를 위해 500봉을
  읽고 화면 chart는 마지막 120봉만 전달한다.
- 15분 확정봉만으로 `SUPPORT_REACTION`, `RECLAIM_WAIT_RETEST`, `FAKE_BOUNCE_RISK`,
  `RESISTANCE_REJECTION`, `BREAKDOWN_WAIT_RETEST`를 판정하고 다음 확인·무효화 조건을 제공한다.
- bot 저장본은 `historical_context_only`로 명시하고 current direction/차트/level table의 입력에서 제외했다.
- Desk boot에서 BTC/15m public observation을 1회 예열한다. 15초 안의 watch 진입만 같은 Promise를
  재사용하고 이후에는 새 요청으로 교체해 예열본이 장기 stale 첫 화면이 되지 않게 했다.
- Watch composition을 현재 구간 지도 → 핵심 방향 `N/14`축(+변동성 맥락) → live chart/RSI/flow →
  structural/micro bands → folded TradingView/AI/source audit/bot archive 순으로 교체했다. 24h 고저와
  round number는 구조 level이 아닌 tactical reference로 표시한다.

### Roles And Skills

- `desk_plan_mapper` read-only: 기존 LevelBook·capture·observe producer→consumer와 이미 작성됐지만
  미배선이던 live structure 함수를 대조했다.
- `desk_ui_mapper` read-only: Atlas/current 1360·844·433 DOM/computed layout과 첫 viewport 순서를 비교했다.
- `desk_qa_review` read-only adversarial: bot lifecycle 결합, stale level 권위 표시, provenance 유실,
  runtime 경계와 테스트 공백을 검수했다. inspected scope에서 S0는 없었다.
- `root-cause-trace`가 stale value의 생산자까지 역추적하는 데, `safe-probe`가 public-read/temp listener와
  no-background-loop 검증을 분리하는 데, Browser control이 실제 DOM/viewport 검수에 영향을 줬다.

### Verification

- `pytest tests/test_desk_direction_axes.py tests/test_crypto_desk.py tests/test_crypto_dashboard_app.py`:
  197 passed.
- `pytest tests/test_windows_desktop.py tests/test_script_console_utf8.py`: 29 passed.
- `node tests/desk_chart_harness.mjs`: 44/44 passed.
- `py_compile`, focused `git diff --check`, `safety_invariant_check.py`: PASS.
- isolated public-read API: live structure `quality=current`, age `0.03s`; stored bot snapshot
  `historical_context_only=true`, age `14,034.7m`; order capability 0.
- Chromium exact viewport: 1360/844/433 모두 `document.scrollWidth == innerWidth`; chart start y는
  846/1,019/1,079px, 14-axis grid와 closed TV/archive 확인. 임시 9113 listener는 PID/command line을
  확인한 뒤 종료했고 listener 0을 재확인했다.
- `#hub` boot smoke는 사용자 이동 전 `/api/observe?symbol=BTCUSDT&tf=15m` 요청이 정확히 1회 발생하고
  app shell이 정상 활성화되는 것을 확인했다.

### Remaining Risk

- 실제 9103 desktop process는 사용자 승인 없이 재기동하지 않았다. 다음 앱 실행부터 새 HTML/Python이
  로드된다. public exchange 장애 시 TF별 실패와 degraded quality를 표시하며 오래된 bot level로 복귀하지 않는다.

## Watch Listing-History Resistance Follow-Up - 2026-08-21

### Outcome

강한 상승장에서 최근 H1/H4 창 위의 과거 매물 구조가 잘려 저항이 0이 되던 관찰 공백을, Binance USD-M
상장 이후 전체 확정 일봉을 쓰는 장기 구조 기억으로 보완했다. 현재 봇 LevelBook geometry는 바꾸지 않았다.

### Root Cause And Design

- Desk fetch H1 500/H4 180을 더 늘려도 `levels/book.py`가 H1 269/H4 155 suffix만 소비하므로 결과가
  변하지 않는다. 그 suffix는 봇의 구조 정책이므로 UI 요구로 확장하지 않았다.
- TradingView widget에는 Desk가 소비할 raw candle datafeed가 없고 외부 차트가 독립적으로 데이터를
  표시한다. 따라서 TradingView scraping/연결은 기각하고 allowlisted Binance public range를 authority로 썼다.
- 기존 `BinancePublicRestSource.klines_range`의 1,000-bar pages/5-page cap, 429/418 Retry-After,
  malformed/partial failure fail-close를 재사용했다. D1은 2019 pre-listing bound부터 현재까지 5,000-bar cap
  안에 들어 full venue history를 커버한다.
- 장기 lane은 성공 6시간 single-flight cache, 실패 60초 retry, UTC daily close 15분 guard다. 기존
  `build_swing_levels`의 confirmed two-touch facts만 지지/저항이며 single venue high는 non-structural reference다.
- complete venue history 위 신고가만 `VENUE_PRICE_DISCOVERY`; incomplete/stale이면 그 표현을 금지한다.
  산출은 Desk/briefing display evidence 전용이며 SymbolSnapshot/Thesis/Risk/Order에는 들어가지 않는다.

### Wiring And UI

- `desk_live_structure.v1.history`에 coverage/bar count/start/end/venue high/price-discovery와 D1 level lineage를
  싣고 live structural zones에 합쳤다. zone은 history scope, touch count, confirmed source time을 보존한다.
- crypto-first briefing evidence도 stale bot level보다 fresh public closed structure + listing history를 우선한다.
- Watch 현재 구간 지도와 구조 band에 “상장 이력/일봉 전체/N회 확인”을 표시한다. TradingView fold는
  “외부 검산 차트 · Desk 레벨 데이터 원천 아님”으로 명시했다.

### Verification

- 신규 계약: full listing D1 overhead recovery, current LevelBook suffix 불변, incomplete coverage의
  price-discovery 금지, venue high 위 fabricated resistance 0, allowlisted range reuse, cache single-flight.
- `pytest tests/test_desk_direction_axes.py tests/test_crypto_desk.py tests/test_crypto_dashboard_app.py`:
  203 passed.
- `pytest tests/auto_trade/observe/test_klines_range.py`: 7 passed.
- `node tests/desk_chart_harness.mjs`: 44/44 passed. `py_compile`, focused diff check PASS.
- safety invariant scan: new error 0; 변경 전부터 있던 spot-public URL warning 2건만 남음.
- isolated public read: BTC D1 2,539 bars, first 2019-09-08, last closed 2026-08-21,
  venue listing high 126,208.5. current mark 약 75,135에서 nearest confirmed historical resistance
  75,998.9~76,014.2(mid 76,007.37), +1.10%, three touches; live structure quality=current, failures=0.
- 첫 combined run에서 기존 Windows 임시 HTTP fixture의 cross-origin test가 `WinError 10053`으로 1회
  socket-abort했으나 단독 재실행 1/1과 동일 전체 묶음 재실행 203/203은 통과했다.
- 이 세션은 앱/runtime/collector/POST/order/signing/DB write를 새로 실행하지 않았다. 기존 user-owned
  :9103 `pythonw.exe`(PID 11328, 14:13 시작)는 종료·재시작하지 않았다.
