# Desk 차트 마커·작도·봉 수·히트맵 배선 지도 (opus researcher, read-only, 2026-09-13 05:1x KST)

## 1. 활성 스크립트 = shell.html 인라인 단독
- `scripts/ops/desk/shell.html:1431` 이 유일한 `<script>`; `/desk/*.js` 모듈(charts/opportunity/workbench/…)은 **dormant**(테스트 `tests/test_desk_route_contract.py:459-466` 가 모듈 로드 금지·인라인 중복 정의 금지를 잠금).
- 동적 주입 2건 = lightweight-charts(`:3736-3743`), TradingView tv.js(`:5288-5291`).
- 페이지 라우터 `LOADERS = {brief, trade, watch, btest, grow}` (`:1769`) → 브리핑 `loadBrief:2374` · 관찰 `loadWatch:4405`→`fillWatch:4790` · 자동매매 `loadTrade:3284`/`loadRoster:1887`/`loadAnalysis:3050`+`loadPerf:3640` · 백테스트 `loadBtest:5307` · 자가발전 `loadGrow:5696`.
- charts.js 27/27 함수가 인라인에 중복 존재(예: `renderWatchLwc` 202→3885, `drawCandles` 539→5179, `paintSeriesChart` 393→4074). charts.js 편집은 화면에 무영향(팔레트도 다름).

## 2. 관찰 차트 파이프라인
- API `/api/observe?symbol=&tf=` (`shell.html:4428`, 12s poll `:4450-4463`) → `crypto_desk.py:1833-1855` → `desk_data.py:5085-5100` payload keys: `candles, chart_tf, momentum, momentum_meta, markers, plan, flow, direction, live_structure, live_bar_flow, kline_failures, direction_panel, data_catalog, decision, source_evidence`.
- 캔들 행 `desk_data.py:3565-3572`: `t, close_ms, o,h,l,c,v, quote_volume, trade_count, taker_buy, taker_buy_quote, is_closed, progress, fetched_at`.
- 소비 `shell.html:5030-5048` → `paintWatchChart(j.candles||[], markers, liveStructure, j.plan, TF_MS[curTf], curTf==='15m')`.
- **마커 생산자** `desk_data.py:3389-3415 _fill_markers(symbol, limit=30)`: `SELECT position_id, side, action, price, observed_at FROM shadow_account_fills … LIMIT 30`(30s 캐시 `:5040`) → `{ts, price, entry: action in (entry, add), side, label}`.
- **렌더** `shell.html:4017-4025`: `position: m.entry?'belowBar':'aboveBar'`, `shape: m.entry?'arrowUp':'arrowDown'`, `color:'#FFD60A'` 고정, text `(진입|청산)+price` — **`m.side`·`m.label` 미사용**. 캔버스 폴백 `:5263-5269` 동일.
- 누락 필드(수량·레이어 role·close_reason·net_r)는 원천 테이블에 전부 존재: `effect_store.py:1326-1363`(`side, quantity, realized_pnl, net_pnl, net_r, liquidity_role, close_reason, slippage_bps`).

## 3. 자동매매 페이지
- `loadTrade:3284-3556` = 스트립/표/카드만. 가격 차트 없음(`paintWatchChart` 호출은 `fillWatch:5048` 단 1곳). 통계 차트 4개만(`perf-charts` → `renderPerfCharts:4306`).
- 포지션 side/entry/SL/TP/leverage/mfe_r/mae_r 는 행에 있으나(`:3337-3363`) 그려지지 않음. `p.plan`(`:3236`) 기하도 텍스트만.

## 4. 작도 프리미티브 현황
- 있음: 진입 밴드 `makeEntryBandPrimitive:4030-4057`(수평 fillRect) · 수평 레벨 `watchChartLevels:3771-3819`→`createPriceLine`(`:3964-4002`) · 대기손절/익절 수평선(`:3981-3993`) · `LineSeries` 는 통계 차트에만(`:4154-4158`) · SVG 대각선은 매크로 스파크라인 `historySvg:2694-2727` 에만.
- **가격 차트 위 추세선/회귀선/빗각 = 없음**(`slope|trend|regression|diagonal|빗각|LineSeries` 검색). 기울기는 표 셀로만(`:5143-5147` `slope_atr_per_bar`/`slope_lookback`).
- 서버 기하(미출하): `observe/indicators.py:573-607 normalized_slope`("빗각") · `build_trend_facts:610-630`(`slope_lookback, slope_atr_per_bar`, `observe/models.py:1053-1093`) · 생산 `app/scan.py:460-461` → Desk `desk_data.py:4191-4209 _trend_kr` · **2점 추세선 기하** `weapons/L3_trendline_bounce_day/detectors.py:38-96 TrendlineGeometry(slope_log_per_bar, intercept_log, swing_width, minimum_touches, slope_steps)` + 프로젝터 `:93 exp(slope*bar_index+intercept)` · 스윙 피벗 `levels/swing.py:148-184 SwingTouch(bar_index, price, touched_at, confirmed_at)` 는 계산되나 `SwingLevelFacts` 에 미공개.

## 5. 봉 수
- `desk_data.py:3426 _CHART_TFS = {1m:120, 3m:120, 5m:120, 15m:120, 1h:500, 4h:180}` · `:3433 _LIVE_LEVEL_LIMITS = dict(_CHART_TFS)`(같은 dict) · fetch `:3484-3488` · 6 TF 전부 매 호출(`_live_kline_windows:3491-3528`, 12s TTL `:3429`) · **표시 절단 `:5015 candles = rows_by_tf[tf][-120:]`**.
- 시간축: 첫 마운트 `fitContent()`(`:4027`)만; `setVisibleLogicalRange` 없음. 증분 update 경로 `:3938-3958`(길이 점프 시 1회 전체 교체). 캔버스 폴백 바 폭 `:5191` 2px 하한.
- 변경점 = (a) `_CHART_TFS` (b) `[-120:]` (c) 기본 가시 범위 ~120 유지용 `setVisibleLogicalRange` (d) `_LIVE_LEVEL_LIMITS` 분리 여부. klines 페이지 상한 1000(`binance_rest.py:182-186`).

## 6. 시계열·히트맵 패널
- `paintSeriesChart(id, seriesList, opts)`(`:4074-4098`) · `seriesList[] = {data, name?, color?, width?, dash?, bars?(HistogramSeries), fill?(BaselineSeries)}` · `opts = {times(unix s, strictly increasing), labels, digits, zero}` · `chartCard(id,title,legend)`(`:4180-4186`) · `sliceSeries`(`:4187-4207`).
- **가격빈×시간 히트맵 이미 구현**: 렌더 `drawSourceHeatmap(series, cutoff)` `:4743-4788`, 호스트 `:4731-4740`, CSS `.dx-heatmap:1230`, 선택 `setSourceHeatmap:4687`. 입력 계약 `value.x_axis`(unix s 오름차순)·`value.y_axis`(가격 오름차순)·`value.amounts[col][row]`; 빈칸=미관측, `#233942`=명시 0, 불규칙 간격 허용. 공급 = `coinglass_source.py:20-97`(`liquidation_heatmap_model1`, CG-API-KEY 필요 `analytics_transport.py:29,444`) → `desk_data.py:662-692 source_evidence_read_model`. 실 store 행 유무 미확인.

## 7. 테스트/하니스
- `tests/desk_chart_harness.mjs`: 활성 인라인만 기본(`:213`); 마커 계약 `:368-371`(shape arrowUp/arrowDown, time snap), fixture `:308-311`(30봉 `:276-280`); primitive 스파이 `attachPrimitive:170-173`, `createPriceLine:168-169`, `addSeries:191`.
- `tests/desk_navigation_harness.cjs`: 실 Chromium, `/api/observe` fixture `markers:[]`·48봉, 히트맵 fixture `:37-39`.
- `tests/test_desk_route_contract.py`: MODULES 8 고정(`:27-34`, `:448`), dormant 잠금 `:459-466`, `/desk/*.js` 헤더 `:484-500`.
- `tests/test_crypto_desk.py:3140-3164`: `"paintWatchChart(j.candles || [], markers, liveStructure,"` 리터럴 + `watchChartLevels(`/`watchChartRange(` 호출 수 3 고정; `TV_ATTRIB` 카운트 2(`:1456`).
- `tests/test_desk_direction_axes.py:640` 만 `_fill_markers` 를 `[]` 로 패치 — 마커 필드 assertion 0.

## 판정
(a) 롱/숏 마커 = PARTIAL(데이터 있음, 렌더 무시) · (b) 빗각 작도 = UI MISSING / 엔진 PRESENT · (c) 봉 확대 = 정수 2곳 + 가시범위 · (d) 히트맵 패널 = DONE(공급만 부재 → 로컬 ESTIMATE 시리즈를 같은 계약으로 공급 가능).
