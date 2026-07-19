# 01 시장·심볼 관측 (Observation)

> 답하는 질문: **"시장 데이터를 무엇으로 어떻게 얻으며, 얻은 것을 어떻게 활용하고, 지금 국면을 어떻게 판정하는가."**
> flow 대응 = `01_observe_market`(시장·매크로 국면, 심볼-무관 상위 맥락) + `02_observe_symbol`(심볼별 데이터·지표·미시구조).
> 불변식: 실거래 절대 차단(공개 GET/WS만) · kill_switch 우회 금지 · 주문 단일경로 · **regime/macro = 소프트 prior, 방향 hard-veto 금지(도리#1)**.

---

## Part 1 — 기존 매매 시스템

### 1-1. 관측층 개관 — 책임 분리와 provenance 뿌리

관측층은 두 개의 순수 record 계층으로 나뉜다. 어느 쪽도 방향을 *생성하거나 막지 않는다*.

| 계층 | 질문 | 산출 | 물리 위치 |
|---|---|---|---|
| **01 시장 관측** | "지금 시장·매크로 국면이 무엇인가?" | 국면 라벨 + 소프트 prior(macro regime, daily bias, session permission, btc anchor, trend phase) | `trade/observe/macro_*`, `trade/observe/regime/`, `trade/observe/analysis/{daily_bias_report,session_risk_schedule,btc_multitf_state}.py` |
| **02 심볼 관측** | "이 심볼의 데이터·지표·실시간 상태가 무엇인가?" | `MarketSnapshot`(캔들·지표·미시구조 상태벡터) | `trade/observe/scanner/`, `trade/observe/analysis/{indicators,orderbook,positioning,cvd_imbalance}.py`, `trade/observe/microstructure_signal.py` |

- **단일 진입점(SSOT)** = `LiveMarketDataClient.get_snapshot()`(`market_data.py:338`). 모든 하류 심볼 데이터는 이 `MarketSnapshot`을 참조하며 로컬 재수집을 하지 않는다 — provenance의 뿌리.
- **매크로 국면 SSOT** = `macro_regime_provider.get_macro_regime()`(`macro_regime_provider.py:135`). scanner·signal 두 소비자가 이 provider만 의존한다.
- **안전 경계**: 21개 수집 파일 전부 Binance 무인증 공개 GET/WS만 사용(`signature|hmac|api_key|/order|/account` grep 0건, `02/research.md`). 서명·주문 경로 물리적 부재가 실거래 차단의 1차 방어선.

기본 심볼 = `("BTCUSDT","ETHUSDT","SOLUSDT","XRPUSDT")`(`config/settings.py:83`, env `SYMBOLS` override 시 default `("BTCUSDT","ETHUSDT")` `:533`). 스캔 주기 = `SCAN_INTERVAL_SECONDS` 기본 30초(`settings.py:555`).

---

### 1-2. 데이터 수집 — Binance USD-M Futures 공개 REST (`binance_live_client.py`)

무인증 공개 엔드포인트만 사용하는 `BinanceLiveClient`. 심볼×엔드포인트별 TTL 캐시(기본 60초, LRU 상한 256 entries = `CRYPTO_LIVE_CACHE_MAX_ENTRIES`, `binance_live_client.py:58,234`)로 rate limit을 완화한다. 네트워크 실패 시 전부 `None`/빈 리스트로 graceful 강등.

| 데이터 | 메서드 | 엔드포인트 | 비고 |
|---|---|---|---|
| 캔들(klines) | `get_candles` `:245` | `/fapi/v1/klines` | interval별 limit; forming 봉 포함(호출자 드롭) |
| 과거구간 캔들 | `get_klines_range` `:260` | `/fapi/v1/klines?startTime&endTime` | forming 봉 **미드롭**(의도적 — 소비자 가드 의무) |
| mark price | `get_mark_price` `:306` | `/fapi/v1/premiumIndex` | markPrice |
| last price | `get_last_price` `:312` | `/fapi/v2/ticker/price` | 체결가, TP/SL 트리거용. NaN/≤0 차단 |
| funding rate | `get_funding_rate` `:379` | `/fapi/v1/premiumIndex` | lastFundingRate(공유 캐시) |
| perp-spot basis | `get_basis_pct` `:385` | `/fapi/v1/premiumIndex` | (mark−index)/index×100, 추가 fetch 0 |
| open interest | `get_open_interest` `:426` | `/fapi/v1/openInterest` | coin 단위 |
| OI 변화율 | `get_open_interest_change_pct` `:463` | `/futures/data/openInterestHist` | period별(기본 1h) 최근 2점 %변화 |
| 24h 볼륨 | `get_24h_quote_volume` `:439` | `/fapi/v1/ticker/24hr` | quoteVolume, universe 필터용 |
| 글로벌 LSR | `get_long_short_ratio` `:499` | `/futures/data/globalLongShortAccountRatio` | 5m, 계정수 기준(소액 군중) |
| LSR percentile | `get_long_short_ratio_percentile` `:512` | 위 엔드포인트 limit=288 | 자기분포 24h 롤링, 표본<30→None |
| funding percentile | `get_funding_rate_percentile` `:554` | `/fapi/v1/fundingRate` limit=90 | 자기분포 ~30일, 표본<30→None |
| top-trader LSR | `get_top_trader_long_short_ratio` `:593` | `/futures/data/topLongShortPositionRatio` | 스마트머니 노출 |
| taker buy/sell | `get_taker_buy_sell_ratio` `:618` | `/futures/data/takerlongshortRatio` | CVD proxy |
| 심볼 필터 | `get_symbol_filters` `:648` | `/fapi/v1/exchangeInfo` | step/tick/minQty/minNotional, 영구 캐시 |
| 오더북 | `get_orderbook` `:705` | `/fapi/v1/depth?limit=20` | 20-level bid/ask |
| 최근 체결 | `get_recent_trades` `:730` | `/fapi/v1/trades` | isBuyerMaker(TFI 계산용) |

**Staleness 거버넌스**: `compute_staleness_meta`(`:70`)가 응답 timestamp → `age_seconds`/`is_stale`/`is_blocked` 산출. 임계 WARN 300s / BLOCK 900s(`CRYPTO_STALE_PRICE_WARN_SEC`/`_BLOCK_SEC`). 코인은 24/7이라 본장 가드 없이 순수 시간차만 검증. 현재 mark price에만 `get_mark_price_with_meta`로 노출, 나머지 소스는 record-only 미확장(provenance backlog T1).

**Rate governor(F6, 2026-07-07 배선 완료)** — `binance_live_client.py:122-213`: 4워커 병렬 scan이 같은 IP rate budget을 공유하므로 **모듈 스코프 공유 쿨다운**. `_get`(`:780`)이 429/418 응답 시 `Retry-After` 헤더(정수 초) 우선, 없으면 지수 backoff(base 2s → ×2, cap 60s)로 공유 쿨다운을 열고 창당 1회 WARN. per-call sleep은 10초로 캡(무한대기 방지). 429/418 자체는 여전히 `None` 반환(재시도 루프 없음 — 다음 tick 강등 재시도). `CRYPTO_RATE_GOVERNOR_ENABLED`(기본 ON).

---

### 1-3. 데이터 수집 — 외부 소스

| 소스 | 클라이언트 | 데이터 | 캐시 TTL | 키 |
|---|---|---|---|---|
| **yfinance** | `us_market_client.py` | ^NDX·^GSPC·^VIX·DX-Y.NYB·^TNX 종가·%변화 | 300s(`market_data.py:317`) | 무키 |
| **FRED** | `macro_bias._FredClient` | DGS10(10Y) 5영업일 %변화 | 3600s(`macro_bias.py:49`) | `FRED_API_KEY`(선택) |
| **Finnhub** | `event_calendar.EventCalendar` / `earnings_calendar_client` | MSTR·COIN·MARA·RIOT 어닝 | 3600s | `FINNHUB_API_KEY`(선택) |
| **Deribit** | `deribit_skew_client` | BTC 25δ 옵션 스큐 | 싱글톤 negative-cache | 무키 |
| **Fear&Greed** | `fear_greed_client` | 공포탐욕 지수(0~100) | 3600s | 무키 |
| **뉴스** | `news_feed`(NewsAPI/CryptoPanic) | 심볼별 최근 헤드라인(as_dict tuple) | 180s(`CRYPTO_NEWS_FEED_TTL_SEC`) | `NEWS_API_KEY`/`CRYPTOPANIC_API_KEY`(선택) |
| **소셜** | `social_monitor_client` | Nitter RSS 소셜 shock | 300s | `NITTER_BASE_URL`(선택) |
| **이벤트** | `event_calendar_client` | 하드코딩 FOMC + FRED CPI/NFP/PCE | 900s(`market_data.py:318`) | — |

yfinance는 네트워크 실패를 자체 ERROR로 스팸 로깅해 로거를 CRITICAL로 눌렀다(`us_market_client.py:26`). NYSE 세션은 zoneinfo(America/New_York)로 DST 자동 처리, tzdata 부재 시 EST-winter UTC 폴백.

---

### 1-4. WS 저지연 경로 (`binance_ws_client.py`, `fast_path_runner.py`)

**⚠️ 동명 WS 클라이언트 2개(역할 분리 — 라이브 fast-path는 하나뿐):** `BinanceWSClient` 클래스명이 두 파일에 공존한다.
- **라이브 fast-path = `trade/infra/ws/binance_ws_client.py`**(class `:138`) — **asyncio-native**(별도 스레드 없음, combined-stream 단일 커넥션, 5종 stream별 콜백, **캐시 미보유** — 수신자가 직접 처리). `fast_path_runner.py`가 이것을 인스턴스화(`import :50`, `self._client = BinanceWSClient(...)` `:183`)하며 `event_dispatcher`가 소비 = **실제 반응형 저지연 경로**(2026-05-23 설계, forceOrder/depth/aggTrade/markPrice/kline 즉시 push).
- **레거시(미배선) = `trade/observe/scanner/binance_ws_client.py`**(class `:127`, `start` `:154`) — 백그라운드 데몬 스레드 + thread-safe `_LatestCache`(`add_trade` `:93`로 `aggTradeId` **재연결/중복배달 dedup**, CVD 이중집계 차단) + 동기 봇의 캐시 조회 모델. 라이브 코드에서 인스턴스화되지 않는다(grep: 자기 docstring 예시 외 import 0 — infra/ws 헤더가 "기존 scanner 클라이언트와의 차이"로 명시 대조).

즉 위 `_LatestCache`/`add_trade :93`/`:127` 서술은 레거시 scanner 클라이언트의 dedup **설계**를 가리키며, 실 라이브 경로(infra/ws)는 별도다. WS 경로는 **enqueue-only**(즉시 발주 없음, `SYSTEM_FLOW_MAP` A-1) — REST scan과 동일한 `build_entry_decision`으로 합류한다. spot-perp CVD split은 `USE_WEBSOCKET_CVD` **기본 OFF**(활성화 전 forming-drop + aggTrade dedup 선결 = S0 승격, `02/structure.md` §6).

---

### 1-5. MarketSnapshot 조립 (`market_data.py:338` `get_snapshot`)

한 심볼의 전체 상태를 하나의 frozen `MarketSnapshot`(`:60-139`)으로 조립한다. 필드 = 캔들 다중TF + 파생 스칼라 + 미시구조 dict + 국면 주입 슬롯.

**① 캔들 취득 + forming-drop**: `_closed_candles`(`:325`)가 `limit+1`개 fetch 후 마지막 forming(미완료) 봉을 드롭해 엔진이 **closed 봉으로만** 평가하도록 한다(`CRYPTO_DROP_FORMING_BAR` 기본 ON `:263`). intrabar repaint에 의한 가짜 신호·잘못된 유형 학습 차단 = lookahead의 구조적 방어. 취득 TF:
- 표준: 15m·1h·4h(각 100봉), 1d(60봉).
- 저TF(`CRYPTO_LOW_TF_CANDLES_ENABLED` 기본 ON): 1m·3m·5m(각 120봉) — scalp/day 엔진용.
- 상위TF(`CRYPTO_HTF_CANDLES_ENABLED` 기본 ON): 30m(100)·1w(60)·1mo(36, interval="1M") — BTC 다중TF 구조맵용. fail-soft(malformed payload → 해당 TF 빈 리스트).

**② 파생 스칼라**(전부 공개 무키 GET, 검증된 것은 default ON): mark_price·funding_rate·basis_pct·oi_change_pct(1h)·long_short_ratio(+percentile)·funding_pct·top_long_short_ratio·taker_buy_sell_ratio·orderbook. mark price API 실패 시 마지막 캔들 종가로 폴백(`:425`).

**③ 시장 맥락 주입**: us_indices(yfinance)·macro_events(lookahead 4h)·earnings_events(3d)·social_events(lookback 2h)·fear_greed_index·news(tuple).

**④ 미시구조**: `MicrostructureSignal.fetch_all(symbol)`(`CRYPTO_MICROSTRUCTURE_ENABLED` 기본 ON, 실패 시 None `:442`).

**⑤ liquidation_usdt(휴리스틱 추정)**: Binance 공개 API가 forceOrders를 미제공하므로, 미시구조 heuristic(wick + OI drop + volume spike)의 `strength`를 `last_5m.volume × close × strength`로 매핑(`:454-469`). 부호 = long_liquidation(+)/short_liquidation(−). **정확값 아님** — 정확한 청산량은 인증 forceOrders WebSocket 필요.

**⑥ vol_state**: `compute_vol_state(candles_1h)` → per-symbol ATR 변동성 상태(calm/normal/elevated/panic/unknown) + `vol_of_vol_high`(`:471`). macro regime(글로벌 risk)에 직교하는 per-symbol 변동성.

**⑦ regime 주입**: `_resolve_market_regime()`(`:14`)가 `macro_regime_provider`의 `threshold_regime`("on"/"neutral"/"off")을 읽어 `MarketSnapshot.regime`에 실는다. 코드버그(provider rename→ImportError, 계약 드리프트→AttributeError)는 graceful 마스킹 금지(즉시 표면화, 0-A); 데이터/네트워크 실패는 provider가 내부에서 neutral로 흡수.

**병렬 scan**: `scan(symbols)`(`:527`)는 심볼별 I/O bound이므로 `ThreadPoolExecutor`(기본 4워커 = `CRYPTO_SCAN_PARALLEL_WORKERS`, `CRYPTO_SCAN_PARALLEL_ENABLED` 기본 ON)로 병렬 수집, `pool.map`으로 입력 순서 보존. **캐시 TTL 설계**: 캔들 = `max(15, scan//2)`(스캔당 신선), 미시구조 = `max(15, scan)`(매 스캔 갱신)(`:313-315`).

---

### 1-6. 심볼 지표 (`indicators.py`)

closed 캔들에서 표준 기술지표를 폐형식으로 산출: Bollinger Band(`:38`)·RSI(`:79`)·MACD(`:160`)·Stochastic(`:240`)·Parabolic SAR(`:266`)·ADX(+DI/−DI, `:353`)·swing high/low(`:418`)·Keltner Channel(`:465`). ADX·Hurst는 regime 판정의 1차 부품(1-12·1-13에서 소비). 모든 입력이 forming-drop된 closed 봉이라 lookahead 구조적 불가.

---

### 1-7. 미시구조 (`microstructure_signal.py`, `orderbook.py`, `positioning.py`, `cvd_imbalance.py`)

`MicrostructureSignal.fetch_all(symbol)`(`:482`)가 6개 신호를 한 dict로 반환: funding·open_interest·long_short_ratio·liquidations·**OBI**(order-book imbalance)·**TFI**(trade-flow imbalance). 각 신호는 `signal_side`(long/short/neutral) + `strength`를 낸다. 집계 `net_side`/`net_strength`는 6신호 strength 가중합이며, **OBI+TFI가 같은 방향이면 결합 strength를 double-count**(학술 confluence boost, 단일 OBI false-positive 완화 `:509`). 캐시 TTL = scan 주기. 별도로 `positioning.py`가 LSR/OI + MAD-z divergence, `orderbook.py`가 OBI/depth, `cvd_imbalance.py`가 spot/perp CVD 불균형을 담당. 미시구조 hard-block(micro_score OBI)은 *신호 차단(보수)*뿐 — 사이징/레버리지에 직접 유입되지 않는다(`02/structure.md` §3).

---

### 1-8. rvol / 시간대 baseline (`rvol_tod_provider.py`)

상대거래량(rvol)을 시간대(time-of-day) baseline으로 계산한다. `market_rvol_ratio`(`:281`)가 마지막 **closed** 15m 봉 볼륨 ÷ tod 중앙값 = 시장 bellwether(BTC) RVOL을 산출(세션 동적 레이어 primary 신호). forming 봉 제외(`candles[-2]` 기준). `CRYPTO_RVOL_TOD_ENFORCE` **기본 ON**(`_resolve_enforce` `:90` = `os.getenv(...,"1")`, 2026-07-02 observe→enforce 도리) = 게이트 baseline을 tod로 전환; OFF일 때만 관측(tod 계산·불일치 로깅, 게이트 baseline avg20 유지). ⚠️ 모듈 헤더 주석(`:23`)의 "기본 OFF"는 stale doc-drift(코드 default와 상충 — 코드값 ON이 SSOT). 단 마스터 compute 스위치 `CRYPTO_RVOL_TOD_ENABLED`는 별도로 기본 OFF(`_resolve_enabled` — behavior-changing이라 반대 polarity 의도)이므로, tod 게이트 실배선은 두 플래그가 모두 켜져야 발동.

---

### 1-9. 유니버스 선정 (`universe_builder.py`)

`build_universe(tier)`(`:86`)가 tier base 리스트(`config/universe.resolve_universe` — default/extended/custom)에 두 필터를 적용:
- **볼륨 필터**: 24h quote volume ≥ `CRYPTO_MIN_24H_VOLUME_USDT`(기본 1억). 또는 `CRYPTO_VOLUME_GATE_MODE=percentile` 시 base 분포의 N-percentile 이상만 통과(기본 P40 = 상위 60%, IMP-080). 저변동일에도 후보 확보.
- **펀딩 필터**: `|funding| > CRYPTO_EXTREME_FUNDING_THRESHOLD`(기본 0.003 = 0.3%/8h) 극단 종목 제외. `CRYPTO_EXTREME_FUNDING_MODE=contrarian` 시 오히려 포함(FundingContrarianSignal 공급).

API 실패 시 silent fallback 금지 → 해당 심볼 제외 + `logger.warning`. 공유 client 1회 생성해 캐시·재시도 재사용(transient 드롭 완화). 입력 순서 보존.

---

### 1-10. 매크로 국면 (`macro_bias.py` → `macro_regime_provider.py` SSOT)

**계산**(`macro_bias.compute_macro_bias` `:199`): yfinance 지수 + FRED로 risk regime을 하드-임계 분류.
- **risk-OFF(우선)**: VIX ≥ 25 **또는** SPX ≤ −1%.
- **risk-ON**: SPX ≥ +0.5% **AND** VIX ≤ 16. 단 DXY ≥ +0.4%면 crypto headwind로 NEUTRAL 강등.
- 그 외 → NEUTRAL.
- **DXY pressure**: ±0.4% → STRONG/WEAK_DOLLAR. **yield pressure**: DGS10 5일 %변화 ±5% → RISING/FALLING.
- **Deribit 옵션 스큐 보정**(`:252`): 25δ skew > 15 + regime=ON → NEUTRAL 강등(극단 공포); skew > 10 + NEUTRAL → fearful reason 기록.

**SSOT 캐시**(`macro_regime_provider.get_macro_regime` `:135`): `RLock` + monotonic TTL(`CRYPTO_REGIME_CACHE_TTL_SEC` 기본 300s)로 scan당 `1(preset) + N(symbol)` 중복 호출을 TTL당 1회로 수렴. 공유 `USMarketClient`(5분 하위 캐시) 소유. **명시 계약 필드** 이중 제공: `risk_regime`(대문자 ON/OFF/NEUTRAL, preset selector 계약) + `threshold_regime`(소문자, threshold_resolver 계약) — call site가 casing을 재유도하지 않게(드리프트 차단). 근본 원인 교정 = IMP-362 이전 두 곳(scanner·signal)이 독립 산출해 같은 scan에서 regime이 갈리던 SSOT 부재를 봉합. `CRYPTO_MACRO_REGIME_RESOLVE_ENABLED`(기본 ON, OFF=neutral 고정 롤백). compute 실패/이상값 → neutral 폴백(미캐시 → 다음 재시도). **degraded**(yfinance/FRED 일시 실패)는 **캐시하지 않음**(복구 후 최대 TTL 동안 neutral 고정 방지, `:229`).

**히스테리시스**(`:178`, `CRYPTO_MACRO_REGIME_HYSTERESIS_MIN` 기본 **0 = OFF**): 하드-임계는 입력이 경계를 진동하면 OFF↔NEUTRAL↔ON whipsaw → preset·threshold cell이 인접 스캔마다 교란된다. dwell-time 보류(`RegimeStateStore` 재사용)로 평활 가능하나 default OFF(byte-identical 원시 라벨). emit 라벨 *전이* 시 항상 로깅(flip-rate cohort용).

**소비**: `MarketSnapshot.regime` → signal `_resolve_th`(YAML 18-cell threshold 선택) / `regime_preset_selector`(활성 엔진 preset). **소프트 prior — 방향 hard-veto 없음**.

---

### 1-11. 이벤트 게이트 (`event_calendar.py`, `session_risk_schedule.py`)

**이벤트 캘린더**(`event_calendar.py`): Finnhub 어닝(MSTR/COIN/MARA/RIOT — MSTR은 BTC 프록시로 high-vol) + 하드코딩 FOMC 날짜(`_ALL_FOMC`) + FRED CPI/NFP/PCE. `should_block_entry`(`:318`): **high-vol 이벤트가 D−3h..D+1h 창**(env `CRYPTO_EVENT_PRE_BUFFER_H` 3.0 / `_POST_BUFFER_H` 1.0)이면 `block=True`. `entry_size_multiplier`(`:345`): high-vol 이벤트 D+1h..D+6h(post-vol 창)면 사이즈 ×1.3(post-release vol 포착). 이것은 Tradeability HARD 게이트(stand_down 창).

**세션 스케줄**(`session_risk_schedule.py`): UTC 시각 → `entry_permission`(ALLOWED/CAUTIOUS/BLOCKED). 정적 매핑(`:67`): US regular(15-20 UTC)=ALLOWED, premarket·open 첫 30분·close warning·afterhours·Asia·weekend=CAUTIOUS, FOMC 창(발표 전 1h~후 2h)·econ release 창=BLOCKED. **동적 레이어**(`get_session_context` `:325`, `CRYPTO_SESSION_DYNAMIC_ENABLED`/`_ENFORCE` 기본 ON): 정적 base 위에 `regime × BTC-RVOL band`로 사다리 ±1 이동(`_delta_steps` `:262` — RVOL primary, regime modulator). RVOL band: quiet<0.6 / normal / elevated>1.8. **이벤트 BLOCK은 sacred**(동적 상향이 절대 못 건드림). 비이벤트 세션 floor = CAUTIOUS(동적 레이어는 절대 BLOCK 안 함). RVOL 미측정(unknown)이면 동적 무적용(static identity).

---

### 1-12. 레짐 분류 — 4개의 직교 'regime' 어휘

프로젝트에는 서로 다른 4개의 'regime'이 공존한다(혼동 금지). 통합이 아니라 **소비 경로가 분리**되어 있다.

| 모듈 | 함수 | 어휘 | 해상도 | 소비 |
|---|---|---|---|---|
| `regime.py` | `classify_regime` `:81` | bull/range/bear | 1d(EMA50 기울기+ADX+DI) | confluence **reasons/표시 전용**(score 미가중, 방향 veto 아님) |
| `regime_cell.py` | `tag_regime` `:102` | {up/down/flat}_{trend/chop} | 1h(EMA20/50+ADX) | **학습 셀 라벨**(trade_log opener, 히스테리시스 15분) |
| `regime_classifier.py` | `classify_momentum_verdict` `:244` | allow/block/neutral | 진입시점 스칼라 합성 | **observe 전용**(journal 기록, veto 아님) |
| `regime_policy.py` | `regime_from_bias_verdict` `:30` | on/neutral/off | daily bias verdict 파생 | **grade tier 임계**(YAML cell) |

**핵심 신형 부품** = `classify_trend_range`(`regime_classifier.py:127`): ADX + Hurst + **VR(Lo-MacKinlay Variance Ratio)** + **ER(Kaufman Efficiency Ratio)** 4축 투표로 trend/range/transition 판정. 임계는 문헌 prior: ADX trend 25/range 20, Hurst 0.55/0.45, ER 0.40/0.20(window 20), VR 1.20/0.80(q5 window40). VR/ER는 record-only 보강(2축 trend_range는 byte-identical — Hurst 단기윈도우 불안정 보완). `classify_momentum_verdict`(`:244`)는 진단(`SYSTEM_DIAGNOSIS 2026-06-12`, n=97)의 손실 sink(up_chop −0.49R·mid_rvol·TF_mixed·funding_neg)를 **block 우선**(risk-first)으로 합성하나 **재계산 엔진이 아니라 이미 기록 중인 스칼라 합성 observe층**이다. 과거 thesis D3 veto로 승격됐으나 **2026-06-15 폐기**(도리#1 — regime은 방향 안 막음).

---

### 1-13. trend-phase — 연속 추세국면 합성 (`trend_phase.py`)

봇이 "지지=롱" 한 가지만 알아 하락 초입(숏자리)에 칼날을 잡던 문제를 해결하기 위해, **신규 계산 없이** 4개 부품을 합성해 연속 국면 state를 산출(`classify_trend_phase` `:148`):
1. `classify_trend_range` → adx/hurst. ⭐ 키스톤 = **High ADX(>25) + Low Hurst(<0.45) = 추세소진**(`is_exhaustion`).
2. `classify_trend_reversal` → bullish/bearish_flip(CHoCH/BOS, early/confirmed).
3. `classify_approach_character` → panic/orderly + support/resistance 접근.
4. `detect_capitulation_breakdown` → 패닉 급락 bool.

**국면 라벨**(Wyckoff 4국면 ∪ markdown 세분): accumulation/markup/distribution/markdown_early/markdown_mid/capitulation/bottoming/undetermined. 각 라벨은 base bias(`:65`)를 갖는다: markup +0.6, markdown_early **−0.7**(대표님 "초입 숏"), bottoming +0.5(대표님 "끝물 롱"), capitulation −0.1(낙하칼 보류). 국면 = **우선순위 캐스케이드**(risk-first): bottoming → capitulation → markdown_early → markdown_mid → distribution → markup → accumulation. **비대칭 안전**: bottoming(끝물 롱 재활성 = 최고 falling-knife 위험)은 **확정(KIND_CONFIRMED) bullish flip + RSI 회복 + non-panic만** 허용(early flip은 dead-cat 반등 통과 위험, 5y 76.9% 추가붕괴); bearish(롱 억제)는 early도 허용.

출력 `phase_bias ∈ [-1,+1] = base × confidence`. **소프트 방향신호(하드게이트 아님, 도리#1)** — 소비처(S2)가 ① markdown 초입 dip-long 억제 ② 확정 flip 승격 ③ bottoming에서 capitulation_guard 해제에 사용. 방향 자체는 여전히 setup이 생성. `is_confirmed_counter_flip`(`:288`)은 leg2(분할진입) 역행 확정전환 차단(anti-martingale).

---

### 1-14. BTC 앵커 (`btc_multitf_state.py`)

"1순위는 비트코인의 방향성" 미션을 *예측/하드게이트*가 아니라 **소프트 prior**로 구현. `build_btc_multitf_state(btc_snapshot)`(`:114`): 7개 TF(15m~1mo) 각각 `trend_direction_from_candles`(EMA 정배열) 재사용 → 가중합 `trend_confidence ∈ [-1,+1]`(상위TF 가중↑, weight 15m 0.5 ~ 1w 2.5). `htf_align_score`(1h/4h/1d/1w bull+1/bear−1 합, [-4,+4]). `per_tf_return`(TF별 %수익률, per-alt RS 기준). sr_levels로 nearest support/resistance zone. **None 미상은 분모 미포함**(0으로 오인 안 함). 스캔당 BTC 스냅샷에서 **1회 산출 → 전 심볼 snapshot에 동일 주입**(`scan.py:550-604`, RS 패턴 동형). ⚠️ **현재 observe 전용·소프트**: 어떤 진입결정/방향게이트/사이징도 이 키를 읽지 않는다(`engine_profile.py:778`, `CRYPTO_BTC_ALIGN_OBSERVE_ENABLED` — entry ctx에 `btc_thesis_aligned` 기록만, enforce는 cohort n≥30 후). = **미배선(unwired)**.

---

### 1-15. 일일 방향성 종합 (`daily_bias_report.py`)

`generate_daily_bias`(`:63`)가 모든 매크로 신호를 단일 verdict(LONG_FAVORED/SHORT_FAVORED/NEUTRAL/STAND_DOWN)로 종합. US 개장 전(22:30 KST) 1회 실행 → Telegram 아침 브리핑. **가산식 점수(−100~+100)**: US 지수 방향(±30/±15)·VIX(≥30 −20+stand_down / ≥20 −10)·매크로 이벤트(high-impact D당일 → stand_down)·어닝(±10~15)·소셜(**±10 캡** `_NEWS_TREND_CAP` — 뉴스가 단독으로 verdict 못 흔들게)·BTC 4h/1d 추세(±10~15)·BTC.D 자금순환 단계·basis·cross-exchange(김프). verdict 임계: stand_down flag → STAND_DOWN; score ≥+35 → LONG_FAVORED(≥+55 HIGH), ≤−35 → SHORT_FAVORED, ±15 → LOW conf FAVORED, 그 외 NEUTRAL. 코드버그(모듈 rename)는 loud-graceful(ERROR 로깅하되 컴포넌트만 drop, re-raise 금지 — 게이트 fail-OPEN 방지 `:284`). **소비**: verdict → `regime_from_bias_verdict` → grade tier(on/neutral/off) + STAND_DOWN → 진입 차단 게이트.

---

### 1-16. 출력 → 소비 요약 (누가 무엇을 소비하는가)

| 산출 | 생산자 | 소비자 | 배선 상태 |
|---|---|---|---|
| `MarketSnapshot.regime` | macro_regime_provider | signal `_resolve_th`(threshold cell)·preset selector | ✅ 소프트 prior |
| daily bias verdict | daily_bias_report | regime_policy → grade tier / STAND_DOWN 게이트 | ✅ (STAND_DOWN=하드 이벤트 게이트) |
| session permission | session_risk_schedule | 진입 게이트(BLOCKED=이벤트만 하드) | ✅ |
| event block/size | event_calendar | Tradeability 하드 게이트 / 사이즈 ×1.3 | ✅ |
| trend_phase phase_bias | trend_phase | dip-long 억제·flip 승격·leg2 counter-flip | 🔶 일부(support_dip_long·leg2) |
| btc_multitf_state | btc_multitf_state | entry ctx 기록만 | ⬜ observe-only(unwired) |
| conviction / RS per-TF | (A' 미완) | entry ctx 기록만 | ⬜ observe-only |
| vol_state / micro net_side | vol_state·microstructure | 엔진 threshold·micro hard-block(보수) | ✅ 부분 |

////

## Part 2 — 진단과 정점 재설계

### 2-1. 진단

전면 감사(`SYSTEM_FLOW_MAP` Part B, 4렌즈)와 본 집필자의 구조 검토를 종합한다. **골격(01+02 순수 record 계층·SSOT·소프트 prior 불변식)은 외부 합의와 정합** — 폐기 대상이 아니라 **완결·정렬 대상**이다. 실질 결함은 다음 5개다.

**D1 — Observe purgatory(측정 연옥): 가장 값진 신호가 결정에 닿지 않는다.**
BTC 앵커(1-14), conviction/RS per-TF, trend_phase 상당 부분이 전부 `entry ctx 기록만`으로 축적된다. "cohort n≥30 후 enforce" 게이트가 사실상 영구 대기실이 됐고(F5 conviction AUC≈0.49 — fill cohort 미축적으로 재측정 불가, G1 하류), 그 결과 **관측은 풍부한데 결정은 빈약**하다. 북극성(기회빈도 × EV선별)의 상류 레버가 관측층에 잠겨 있다.

**D2 — 가산식 하드코딩 스코어(daily_bias·conviction)의 D1~D4 결함.**
`daily_bias_report`(1-15)와 (미완의) conviction은 `MARKET_ANALYSIS_OBSERVE_REDESIGN`이 지목한 동일 결함을 그대로 갖는다: ① 수동 가산상수(US지수 ±30, 어닝 ±10 등 근거 없는 정수) ② 상관 이중카운트(US지수·VIX·BTC.D·basis가 같은 risk-on/off 축을 중복 가산) ③ argmax 단일선택 ④ strength-합 conviction(AUC≈0.49 = 무변별). 정규화·직교화·상관보상(BR_eff) 없이 스칼라를 더하는 구조.

**D3 — 하드-임계 regime의 whipsaw + 히스테리시스 default OFF.**
`macro_bias._classify_risk_regime`(1-10)은 VIX 25·SPX ±1% 등 하드 컷이라 경계 진동 시 OFF↔NEUTRAL↔ON을 반복하고, 이것이 preset·threshold cell을 인접 스캔마다 교란한다. 평활 장치(`CRYPTO_MACRO_REGIME_HYSTERESIS_MIN`)는 있으나 **기본 0 = OFF**. regime을 이산 라벨로만 emit하는 것 자체가 문제 — 확률/신뢰도가 없어 소비처가 soft-weight을 만들 수 없다.

**D4 — provenance/freshness 미집행(record-only).**
`compute_staleness_meta`는 mark price에만 붙고 OI/LSR/funding/basis/skew/maxpain은 stale 여부를 모른 채 소비된다(provenance backlog T1~T5 전부 record-only). 이질적 소스(300s yfinance, 3600s FRED, 180s 뉴스)의 age가 하류에 노출되지 않아, **낡은 매크로 스냅샷이 신선한 것처럼 국면 판정에 섞인다**. liquidation_usdt는 forceOrders 부재로 heuristic 추정값인데 소비처가 그 불확실성을 모른다.

**D5 — 국면 어휘 파편화 + latent coupling.**
'regime'이 4개(bull/range/bear · cell · momentum verdict · on/neutral/off, 1-12) + trend_phase + macro regime = 6개의 병렬 국면 개념이 소유·소비 경계가 문서로만 분리돼 있다. `us_market_client`/`news_feed`/`universe_builder`가 물리적으로 `observe/scanner/`(02 폴더)에 살면서 소유는 01(`01/structure.md` §7 latent_coupling) — 파일 이동 시 import 파장. regime_classifier가 risk/gate에 소비되므로 soft→hard veto 재도입은 도리#1 회귀 S0 함정.

*보조 관측(현재 무해)*: 세션 스케줄이 US-centric(Asia 상시 CAUTIOUS — 크립토는 24/7 글로벌인데 아시아 유동성을 일괄 저평가), 이벤트 캘린더가 하드코딩 FOMC 날짜에 의존(날짜 소진 시 silent 미감지 — 미래 결합 결함, `event_calendar_client._ALL_FOMC` 갱신 누락 위험).

*긍정 확인*: rate governor(F6)는 2026-07-07 배선 완료(1-2) — 심볼 확장 전제 해소. forming-drop·mainnet 경계·kill fail-closed는 clean.

---

### 2-2. 자료조사

**① 레짐 탐지 SOTA — HMM에서 Statistical Jump Model로.**
전통 HMM은 크립토처럼 regime 불균형·낮은 signal-to-noise·데이터 희소 환경에서 지속성 없는 상태열을 생성해 잦은 false alarm을 낸다. **Statistical Jump Model(JM, Nystrup et al. 2024)**은 상태 전이마다 명시적 **jump penalty λ**를 부과해 regime 전환 빈도를 조절, 노이즈 강건성·안정성을 크게 개선한다(HMM 대비 통계적 정확도 우위, stylized+real-data 검증). **Sparse JM(SJM)**은 feature별 in-sample 군집효과 기반 가중·선택으로 고차원 확장. 이는 D3(whipsaw)의 정공법 — 히스테리시스 후처리 대신 목적함수에 지속성을 내장한다. ([Statistical Jump Model, arXiv:2402.05272](https://arxiv.org/html/2402.05272v3))

**② 온라인 change-point + 실시간 regime.** Bayesian Online Change-Point Detection(BOCPD)은 실시간 regime 식별에 쓰이며, regime 내부 Markovian dynamics·score-driven 확장이 나와 있다. filtered/forward-only(smoothed/Viterbi는 lookahead → S0 금지)가 라이브 안전 조건. ([Online Learning of Order Flow with Bayesian Change-Point, arXiv:2307.02375](https://arxiv.org/pdf/2307.02375))

**③ 변동성 예측 — HAR-RV + regime-aware.** HAR-RV는 크립토 RV 예측에서 여전히 강력한 baseline(BTC-USD 최저 오차·최적 QLIKE). **RAFT**(Regime-Adaptive Forecasting, Binance 5 USDT-perp 분봉 2020-2025)는 HMM posterior 불확실성을 forward-carry해 contagion-hour QLIKE를 MS-HAR 대비 19.2% 개선. multi-horizon RV 성분이 단·중·장기 상호작용을 더 강건하게 기술. ([Regime-switching RV forecasting, ScienceDirect S105905602500334X](https://www.sciencedirect.com/science/article/pii/S105905602500334X); [RAFT tail-risk, ScienceDirect S1544612326008147](https://www.sciencedirect.com/science/article/abs/pii/S1544612326008147)) — 현 `vol_state`(ATR percentile = 현재값)를 *forecast*로 승격하는 근거.

**④ 크립토 perp 미시구조.** perp가 크립토 선물 거래량 ~93%. CEX가 가격발견 주도(DEX 대비 통합도 +61%, 정보흐름 CEX→DEX 단방향). **funding-OI-liquidation 3자 결합이 inflection 예측 신호**: crowded side 프리미엄 하락 → funding 하락 → contrarian 유인 소멸 → unwind 가속(지속 극단 funding이 최대 반전 선행). = 본 시스템의 funding percentile·top-trader LSR·OI change 배선의 학술 정합. ([Perp microstructure econometrics, MDPI 2227-7072/14/5/103](https://www.mdpi.com/2227-7072/14/5/103); [Two-tiered funding rate markets, MDPI 2227-7390/14/2/346](https://www.mdpi.com/2227-7390/14/2/346))

**⑤ 결합 아키텍처(기존 flow research 흡수).** BR_eff = N/(1+(N−1)ρ̄)(Buckle 2004)로 상관 이중카운트(D2-②) 보상. 그룹간 등가중(DeMiguel-Garlappi-Uppal 2009 — 1/N > 최적화 OOS). IR = IC√BR(Grinold-Kahn). conviction = |Score|·√BR_eff·shrunk_IC, **방향 veto 금지 · AUC는 과거 데이터 오프라인 백테로 검증해 >0.55 통과 시 size 배선(라이브 병행 관측 아님)**.

**⑥ 검증 한계 명시.** 위 수치(λ, HAR 성분수, IC₀, ρ̄)는 문헌 prior이며 본 시스템 데이터로 재검증 전. 단일출처 단정 금지 — 파라미터는 과거 크립토 perp 데이터 오프라인 백테로 IC 추정 → 재가중(0-A). JM/RAFT는 타 자산 검증이 주라 크립토 perp 일반화는 교체 전 오프라인 백테 검증 필요.

---

### 2-3. 정점 재설계

처음부터 다시 설계한다면, 관측층은 **"소프트 확률 국면 + 집행된 provenance + 배선된 conviction"** 3축으로 재정렬한다. 골격(SSOT·순수 record·소프트 prior)은 유지하되 D1~D5를 원천 제거한다.

#### 2-3-a. 데이터 소스 계약 (provenance 집행 — D4 해소)

모든 소스가 단일 DataPoint 계약을 통과한다(현 mark-only staleness를 전 소스로 **전면 교체** — record-only 관측 단계 없이 quality down-weight를 국면·conviction 결합에 직접 배선; 정확성은 교체 전 과거 스냅샷 replay로 오프라인 검증):

```
DataPoint{ value, source, as_of_utc, age_sec, is_stale, is_blocked, quality∈[0,1] }
```

- `compute_staleness_meta`를 **전 소스 확장**(OI/LSR/funding/basis/skew/maxpain/yfinance/FRED/news) — 소스별 TTL 기준 age 부착.
- 하류 **stale down-weight**: `quality = clip(1 − age/block_ttl, 0, 1)`. 국면·conviction 결합 시 각 소스 기여를 quality로 스케일(낡은 매크로가 신선처럼 안 섞이게).
- MAD ingest outlier 가드(modified-z |0.6745·(x−med)/MAD| > 3.5, 기존 `positioning.divergence_zscore` 재사용) + candle timestamp-continuity(`_INTERVAL_MINUTES` gap 검증) + WS 재연결 backfill(`get_klines_range`).
- liquidation_usdt는 **추정 라벨 명시**(`estimated=True, method="heuristic"`) — 소비처가 불확실성 인지. 정확값은 인증 forceOrders WS 확보 시 승격.

#### 2-3-b. 국면 판정 파이프라인 (D3 해소 — 확률 regime)

이산 라벨 대신 **regime posterior 확률**을 emit한다.

```
features_t = normalize(winsor±3σ → z/rank)[ ADX, Hurst, VR, ER, ret, |ret|, RV, funding_z, OI_chg, VIX, DXY, SPX ]
              # forming-drop된 closed 봉만 (lookahead 구조적 불가)
regime_probs_t = StatisticalJumpModel.filter(features_t; λ=jump_penalty)   # forward-only, K=3~4 state
vol_forecast_t = HAR_RV(RV_d, RV_w, RV_m) with regime-aware weighting (RAFT-style posterior carry)
trend_phase_t  = 기존 cascade 유지(연속 phase_bias) — JM state와 교차검증(합의 시 confidence↑)
```

- **JM state**: K=3(range/trend-up/trend-down) 또는 K=4(+ high-vol/transition). λ는 flip-rate cohort로 정박(문헌 시작값 → forward 튜닝). **filtered posterior만**(smoothed/Viterbi = lookahead 금지).
- 출력 = `P(regime=k)` 벡터 → 소비처가 **soft-weight**(가장 확률 높은 라벨 + 그 확률 = confidence). whipsaw는 λ가 목적함수에서 억제(히스테리시스 후처리 불요).
- 기존 `classify_trend_range`의 VR/ER/ADX/Hurst는 그대로 **feature로 재사용**(재계산 아님). regime_cell(학습 셀)·regime.py(표시)는 존치하되 소비 경로 명확화(통합 아님).

#### 2-3-c. 결합 → conviction (D1·D2 해소 — 배선된 A')

daily_bias·conviction의 가산 하드코딩을 **정규화 → 직교 그룹 → BR_eff 결합**으로 교체:

```
groups = { G1 Price/Trend, G2 Momentum/MeanRev, G3 Volume/Flow,
           G4 Positioning/Derivs(funding·OI·LSR·taker), G5 Options(skew), G6 Macro/Cross-asset(regime·BTC·DXY) }
score_g   = Σ_i (w_i · z_i · quality_i),  w_i = shrunk_IC(group-internal denoise)
Score     = mean_g(score_g)                          # 그룹간 등가중(1/N robust)
BR_eff    = N / (1 + (N−1)·ρ̄)                        # 상관 이중카운트 보상
conviction = |Score| · √BR_eff · shrunk_IC
```

- **G6(regime·BTC anchor·DXY) = 게이트/prior, 가법 아님**: Score를 *가중*(size_mult)하거나 demote만. **방향 veto 절대 금지(도리#1 불변)**.
- **BTC 앵커 배선(D1 해소)**: `btc_multitf_state.trend_confidence`를 G6 소프트 가중으로 실배선 — `btc_thesis_aligned`가 conviction의 size_mult에 기여(정렬 시 +, 역행 시 demote), **방향 강제 없음**. FOMO 재발 방지 = 하드 방향차단 금지.
- **배선 선결 = 오프라인 AUC 검증**: conviction→size 배선 전에 conviction의 예측력을 **과거 데이터 오프라인 백테(P4 백테 패리티가 생성하는 결정론 fill)로 AUC>0.55 검증** — 통과하면 즉시 전면 교체 배선, 미통과면 가산 하드코딩 conviction을 배선하지 않는다(라이브 병행 관측 아님). fill cohort를 라이브로 축적해 대기하던 관측 연옥(F5→G1)을 오프라인 백테로 원천 대체.

#### 2-3-d. 출력 스키마 (통합 MarketState — D5 완화)

파편화된 6개 국면 개념을 **하나의 소프트 record**로 종합(소비처는 필요 필드만 read):

```
MarketState{
  regime_probs: {range:p, trend_up:p, trend_down:p, high_vol:p},   # JM posterior (soft)
  vol_forecast: {rv_1d, rv_ratio, band},                            # HAR-RV forecast
  phase_bias: float∈[-1,+1], phase_label,                           # trend_phase (soft)
  btc_anchor: {trend_confidence∈[-1,+1], htf_align, beta},          # G6 weight (soft)
  daily_bias: {verdict, score, confidence},                         # STAND_DOWN=하드 이벤트 ∪ VIX≥30(daily_bias_report.py:115-120)
  session: {permission, rvol_band},  event_gate: {block, size_mult},# 하드 게이트(이벤트/세션)
  provenance: {per_source quality, worst_age_sec}                   # D4
}
```

**하드 vs 소프트 명시 계약**: `event_gate.block`·`session BLOCKED`·`STAND_DOWN`만 하드(안전 이벤트 차단, 비방향); regime_probs·vol_forecast·phase_bias·btc_anchor·conviction은 **전부 소프트 prior**(size/선별/prior만, 방향 hard-veto 0). 이것이 도리#1의 스키마 수준 집행.

#### 2-3-e. 파라미터 근거 (직관 하드코딩 금지)

| 파라미터 | 값(시작) | 근거 |
|---|---|---|
| JM jump penalty λ | flip-rate 목표로 정박 | Nystrup 2024(arXiv:2402.05272) |
| regime state K | 3~4 | JM/HMM 크립토 관행(low/high-vol + trend) |
| ADX/Hurst/VR/ER 임계 | 25/20·0.55/0.45·1.2/0.8·0.4/0.2 | Wilder·Peters·Lo-MacKinlay·Kaufman(현행 유지) |
| winsor / z | ±3σ | A' 정규화 표준 |
| ρ̄ (BR_eff) | 0.8/0.1 시작값 | Buckle 2004, 오프라인 백테 IC 재추정 |
| conviction enforce AUC | >0.55 | 무변별(0.49) 대비 최소 판별력 |
| HAR-RV 성분 | RV_d/w/m | Corsi HAR 표준 |

전부 문헌 prior이며 **env 노출 + 교체 전 오프라인 백테 보정 대상**(동결 아님).

---

### 2-4. 이행 경로 (전면 교체 슬라이스 — 오프라인 검증 후 교체)

업그레이드는 확인된 결함(D1~D5) + 이론값 근거가 있어 하는 것이므로 구 로직을 살려둔 관측 병행이 아니라 **전면 교체**로 완결한다. 각 슬라이스는 ①검증(백테·과거 스냅샷 replay·적대 REFUTE·pytest)을 **교체 전 오프라인에서 완료** → ②기존 파일 수정/삭제 후 신규로 교체 → ③구 로직·이행용 플래그 잔존 0. 의존 순서는 유지하되 각 단계는 관측 단계가 아니라 교체 슬라이스다.

| # | 교체 슬라이스 | 교체 전 오프라인 검증 | 의존 |
|---|---|---|---|
| **M1** | provenance 계약을 전 소스로 교체(2-3-a): mark-only staleness → 전 소스 staleness + quality down-weight를 국면·conviction 결합에 배선 | pytest(계약) + 과거 스냅샷 replay로 stale down-weight 정확성·회귀 0 | 없음 |
| **M2** | JM regime posterior가 macro_bias 하드-임계 이산 라벨을 교체(2-3-b) | 과거 크립토 perp 캔들 오프라인 백테로 whipsaw 감소·regime 정확도 검증 + filtered/forward-only lookahead REFUTE | M1 |
| **M3** | HAR-RV vol_forecast가 vol_state(ATR percentile 현재값)를 교체 | 과거 RV 오프라인 백테 QLIKE 오차(현 vol_state 대비) | M1 |
| **M4** | A' 결합 conviction이 가산 하드코딩 conviction/daily_bias를 교체(2-3-c) | 과거 fill(P4 백테 패리티 결정론 생성) 오프라인 백테로 AUC>0.55 검증 — 미통과면 교체 보류 | M1·P4 백테 패리티 |
| **M5** | BTC 앵커 G6 소프트 가중을 conviction size_mult에 배선 | M4 오프라인 AUC 통과 + 2-lens REFUTE(방향 veto 0 확인, 도리#1) | M4 |
| **M6** | regime posterior를 threshold cell soft-weight로 배선 | M2 오프라인 백테 패리티(P4) | M2 |
| **M7** | conviction→size 실배선 완료(가산 하드코딩 최종 제거) | M4·M5 오프라인 백테 패리티 | M5 |
| **M8** | MarketState 통합 스키마 교체 + 6개 국면 어휘 정리(D5) | 리팩터 회귀 pytest(소비 byte-identical) | M2~M4 |

**불변 제약(전 슬라이스)**: regime/macro/BTC anchor/conviction = 소프트 prior, 방향 hard-veto 금지 · 공개 GET/WS만 · forming-drop 유지(lookahead 0) · JM은 filtered/forward-only. **핵심 원칙**: 관측을 결정에 전면 교체로 연결하되(D1 해소), 신호 예측력(AUC)의 검증은 **과거 데이터 오프라인 백테**로 교체 전에 수행한다(라이브 병행 관측 아님) — record-only 영구 대기(관측 연옥)를 원천 제거한다.

---

**출처**: [Statistical Jump Model (Nystrup 2024)](https://arxiv.org/html/2402.05272v3) · [Bayesian Online Change-Point / Order Flow](https://arxiv.org/pdf/2307.02375) · [Regime-switching RV forecasting](https://www.sciencedirect.com/science/article/pii/S105905602500334X) · [RAFT crypto tail-risk](https://www.sciencedirect.com/science/article/abs/pii/S1544612326008147) · [Crypto perp microstructure (MDPI)](https://www.mdpi.com/2227-7072/14/5/103) · [Two-tiered funding markets (MDPI)](https://www.mdpi.com/2227-7390/14/2/346) · [Ensemble-HMM regime voting](https://www.aimspress.com/article/id/69045d2fba35de34708adb5d) · 내부 flow research(VR/ER·BR_eff·A'·MARKET_PHASE_READING) + `SYSTEM_FLOW_MAP` Part B.
