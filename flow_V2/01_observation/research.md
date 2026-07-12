---
type: research
status: active
updated: 2026-07-12
component: 01_observation
campaign: trade-rebuild Wave 5
track: internal-terrain (researcher, file:line 실측)
basis: [whitepaper/01_observation.md(기조사·재조사 금지), flow_V2/README.md, flow_V2/02_levels/research.md(양식)]
---

# Wave 5 — 01_observation 내부 지형 전수 조사 (`engine/observe/` → `trade/observe/` 이주용)

> Phase lock: `pipeline/board/phase/PROGRESS.md:41` — 마감 순서 ①"Wave 5(risk·execute·infra 틀 이주 + engine/ 소멸)" 명시(대표님 2026-07-12). 본 조사 = 그 중 01_observation(수집 계층, 개서 최소) 지형.
> 방법: `engine/observe/**` 84파일 전수 glob + LOC(grep `^` count) + export(grep `^(class|def)`) + 소비자 전수(grep `(from|import) engine.observe` 전 repo *.py = **751 사이트/250파일**) + 봉합자국(grep `IMP-|Codex`) + 네트워크(grep URL/서명어) + 핵심 지점 직접 Read. 실행 검증(pytest) = 없음(read-only researcher — lead 위임).

## §0. 스코프 노트 + 백서 01 교차검증 발견 (lead 확정 필요)

| # | 발견 | 판정 후보 | 근거 |
|---|---|---|---|
| H-1 | **백서 1-4 "레거시 scanner WS 라이브 미배선(인스턴스화 0)" 서술은 부분 부정확** — `bot.py:894`가 `BinanceWSClient(symbols=...)`를 실제 인스턴스화. 단 **paper(섀도우 기본 러너) 모드는 skip**(`bot.py:877-878` IMP-353), binance_virtual 모드 + `CRYPTO_WS_ENABLED=1`(기본)에서만 기동(testnet WS, `bot.py:872-873` 한국 ISP mainnet WS 차단 메모) | 백서 정오표 대상. 이주 시 scanner WS를 "미배선 via-negativa"로 삭제하면 **binance_virtual 런타임 회귀** | `bot.py:877-898` 직접 Read |
| H-2 | `trend_phase.py:194` → `engine.execute.execution.support_resistance_gate.detect_capitulation_breakdown` **lazy import + `except Exception → capit=False` 무음 흡수**(`:196-197`). Wave 5에서 execute가 먼저/따로 이주하면 ImportError도 삼켜져 **capitulation 감지가 조용히 영구 False** — 테스트가 못 잡는 silent 거동 변화 | S2 latent(observe↔execute 동시성 제약). 이주 순서 강제 or import 경로 고정 슬라이스 | `trend_phase.py:193-197` 직접 Read |
| H-3 | `news_classifier.py` **프로덕션 소비자 0건**(전 repo *.py grep: 소비 = `tests/test_news_classifier.py`뿐. `news_sentiment_gate.py:6,78`은 주석 언급만, 실 import 없음. 역방향으로 news_classifier:22가 news_sentiment_gate를 import) | uncertain — inspected scope 한정(동적/lazy 미배제). via-negativa 후보 or 소비 배선 슬라이스 판정 | grep `news_classifier|assess_headline|assess_batch|NewsAssessment` 전 repo |
| H-4 | `rvol_tod_provider.py:23` 헤더 "기본 OFF" = doc-drift(코드 default ON) — 백서 1-8이 이미 지적, 이주 시 주석 정정 기회 | S3 | 백서 1-8 + `_resolve_enforce:89` |
| H-5 | 백서 1-1 "21개 수집 파일" — 실측 scanner/ = **22파일**(`__init__` 포함 시; .py 실체 21 + init 1). 실질 일치 | 정합 확인 | glob |

---

## §1. 모듈 전수 인벤토리 — 85파일(빈 `engine/observe/__init__.py` 포함) · 16,768 LOC

**Wave 1 이주완료(재조사 금지·표기만):** `sr_levels.py`·`key_levels.py`·`fibonacci.py`·`zone_score.py`·`exit_depth.py`·`stop_floor.py`·`structural_stop.py`·`tp_policy.py`·`sl_basis_registry.py`는 glob 부재 = `trade/levels/`로 이주 완료(02_levels/result.md). **단 `analysis/vwap.py`·`analysis/volume_profile.py`는 잔존** — 레벨 source가 아닌 지표 원시이며, `trade/levels/sources/volume_profile.py:15`가 이를 wrapper import(이원화 아님, 소스 하나).

### 1-a. scanner/ (22파일, 수집 — 전부 공개 GET/WS)

| 파일 | LOC | 역할 1줄 | 주요 export |
|---|---|---|---|
| market_data.py | 547 | **MarketSnapshot 조립 SSOT**(forming-drop·병렬 scan·국면 주입) | `Candle:51` `MarketSnapshot:61` `StaticMarketDataClient:142` `LiveMarketDataClient:272`(`get_snapshot:338대`·`scan`) `_resolve_market_regime:14` |
| binance_live_client.py | 827 | Binance USD-M 공개 REST(TTL/LRU 캐시·staleness·rate governor F6) | `BinanceLiveClient:215` `compute_staleness_meta:70` `ticker_price_v2_enabled:62` |
| binance_ws_client.py | 399 | 스레드형 WS 클라이언트+`_LatestCache` dedup — **binance_virtual 모드 라이브**(H-1), paper skip | `BinanceWSClient:127` `_LatestCache:74` `compute_realtime_cvd:382` |
| cvd_accumulator.py | 219 | IMP-005 WS aggTrade 실시간 CVD 누적(15m/1h bucket) | `CvdAccumulator:47` `get_global_accumulator:205` |
| taker_flow_client.py | 100 | 공개 klines taker buy/sell(spot·perp), IMP-250 미러 over-fetch+drop(`:39`) | `TakerFlowClient:26` `get_default_taker_client:92` |
| us_market_client.py | 454 | yfinance NDX/SPX/VIX/DXY/10Y + NYSE 세션 DST | `USMarketClient:88` `_classify_session:61` |
| event_calendar_client.py | 281 | 하드코딩 FOMC + FRED CPI/NFP/PCE | `EventCalendarClient:73` |
| earnings_calendar_client.py | 196 | Finnhub 어닝(MSTR/COIN/MARA/RIOT) | `EarningsCalendarClient:40` |
| social_monitor_client.py | 475 | NewsAPI/CryptoPanic/Nitter RSS 소셜 shock | `SocialMonitorClient:91` |
| news_feed.py | 345 | finnhub/RSS/cryptocurrency.cv 뉴스 수집+캐시 | `NewsItem:60` `get_recent_news_cached:284` |
| news_classifier.py | 231 | 헤드라인 방향·관련도·소스티어 분류 코어(**소비자 0 — H-3**) | `NewsAssessment:59` `assess_headline:142` `assess_batch:173` |
| news_force_refresh.py | 241 | 고임팩트 뉴스 강제 리프레시 트리거(IMP-375 G-FORCEREFRESH) | `evaluate_news_triggers:172` `NewsRefreshTrigger:131` |
| fear_greed_client.py | 62 | alternative.me 공포탐욕 | `FearGreedClient:35` |
| coingecko_client.py | 83 | CoinGecko global mcap(BTC.D 입력) | `fetch_global:64` |
| stablecoin_monitor.py | 162 | 스테이블 depeg 감시 → **`set_kill` 호출**(`:155-157`) | `StablecoinMonitor:86`(`auto_trigger:146`) |
| exchange_incident_monitor.py | 350 | 거래소 health ping+공지 → **`set_kill`/IMP-291 auto-recover**(`:297,:332`) | `ExchangeIncidentMonitor:187` |
| basis_monitor.py | 106 | perp-spot basis 분류 | `compute_basis:84` `BasisReport:36` |
| cross_exchange.py | 174 | Coinbase/Upbit/환율 김프 | `compute_cross_exchange:134` |
| deribit_skew_client.py | 509 | Deribit 25δ skew + max pain | `DeribitSkewClient:150` `score_options_skew:453` `MaxPainResult:110` |
| universe_builder.py | 245 | `build_universe:86`(볼륨 absolute/percentile IMP-080 + 펀딩 contrarian IMP-083) | `build_universe` `fetch_24h_quote_volume:45` |
| __init__.py | 1 | 빈 패키지 docstring(재수출 없음) | — |

### 1-b. analysis/ (38파일 + market_bias/ 8 = 46)

| 파일 | LOC | 역할 1줄 | 주요 export |
|---|---|---|---|
| indicators.py | 536 | 표준지표 폐형식(BB/RSI/MACD/Stoch/SAR/ADX/Keltner) + **swing SSOT** | `find_swing_highs:418` `find_swing_lows:437` `adx:353` `bollinger_band:38` `keltner_channel:465` |
| technical.py | 266 | 원시 primitive(sma/ema/rsi/atr/**wilder_atr:151**/alma/trend_direction) | `ema_series:35` `wilder_atr:151` `alma:213` `trend_direction_from_candles:65` |
| confluence.py | 614 | `analyze_snapshot:170` 종합 리포트(**41엔진 전 소비 계약** `CryptoAnalysisReport:33`) — 구 가산 스코어 허브(백서 D2) | `analyze_snapshot` `CryptoAnalysisReport` |
| multi_timeframe.py | 177 | 15m/1h/4h TF 합성 리포트 | `analyze_multi_timeframe:172` |
| orderbook.py | 280 | OBI/depth/스프레드/iceberg/liquidity gap/sweep | `analyze_orderbook:227` `detect_liquidity_gap:136` |
| order_flow.py | 156 | 캔들근사 CVD + WS CVD 합류(**fail-CLOSED Codex S0 `:89`**) | `compute_cvd_series:37` `cvd_values:61` `compute_simple_ofi:129` |
| cvd_imbalance.py | 70 | spot/perp taker 불균형·다이버전스 | `net_taker_imbalance:25` `spot_perp_divergence:56` |
| positioning.py | 153 | LSR/OI MAD-z 다이버전스·taker flow 사분면 | `divergence_zscore:111` `classify_taker_flow:67` |
| divergence.py | 111 | 가격-지표 다이버전스 검출 | `find_divergence:55` |
| divergence_baseline.py | 202 | 심볼별 다이버전스 롤링 baseline 영속 provider | `DivergenceBaselineProvider:47` `get_cvd_provider:176` |
| baseline_warmstart.py | 111 | 재기동 시 LSR/CVD baseline warm-start(공개 GET) | `warmstart_positioning:56` `warmstart_cvd:82` |
| volume_analysis.py | 231 | 거래량 리포트(vwap 근사 포함) | `analyze_volume:42` |
| volume_profile.py | 172 | VPVR POC/VAH/VAL(레벨 소스의 원시 — trade/levels가 wrapper) | `compute_volume_profile:78` |
| vwap.py | 254 | 세션 VWAP+incremental(IMP-029 fingerprint 캐시) | `compute_vwap:38/:240` `IncrementalVWAP:146` |
| elliott.py | 151 | 엘리엇 파동 패턴 | `detect_wave_pattern:46` |
| ichimoku.py | 141 | 일목균형 | `compute_ichimoku:58` |
| ma_alignment.py | 104 | MA 정배열 | `compute_ma_alignment:45` |
| hurst.py | 99 | Hurst R/S(IMP-024, regime 부품) | `hurst_exponent:25` |
| volatility.py | 125 | ATR-percentile 변동성 regime + SL/TP 배수 | `classify_volatility_regime:32` `apply_sltp_multiplier:86` |
| vol_state.py | 147 | per-symbol vol_state(calm~panic, AB-0026 D1) | `compute_vol_state:92` `VolState:39` |
| reversal_candle.py | 230 | 반전 캔들 + 눌림목/숏셋업 품질 | `detect_reversal_candles:26` `eval_pullback_quality:132` |
| trend_reversal.py | 427 | CHoCH/BOS 단·장기 flip 분류(IMP-375 G-REVERSAL, Codex S2-1~4 봉합) | `classify_trend_reversal:336` `detect_structure_shift:217` |
| approach_character.py | 171 | 지지/저항 접근성격(panic/orderly — 5y study 정박) | `classify_approach_character:50` |
| liquidation_map.py | 218 | 레버리지 버킷 청산가 추정 그리드+density map | `estimate_liquidation_zones:46` `build_liquidation_density_map:130` |
| liquidity_trap_risk.py | 83 | 청산 자기장 함정 리스크(계획 진입가 기준, Codex S2 `:47`) | `compute_liquidity_trap_risk:31` |
| market_state_score.py | 241 | A′ G1~G6 직교그룹 결합(observe-only, G4↔G6 이중계산 제거 `:22`) | `compute_market_state_score:166` |
| effective_breadth.py | 179 | BR_eff/N_eff/shrunk_IC/conviction 수학 primitive | `br_eff:50` `shrunk_ic:130` `conviction:158` |
| cross_engine_confluence.py | 138 | 엔진→그룹 매핑 합의 메타등급(IMP-377 §3) | `evaluate_cross_engine_confluence:101` |
| engine_eligibility.py | 421 | 엔진×조건셀 eligibility map build/load/판정(observe) | `build_eligibility_map:195` `classify_eligibility:335` |
| entry_quality.py | 109 | **fee SSOT `resolve_taker_fee_rate:28`** + expected_net_R 기하(driftless null 정직 0-A) | `compute_expected_net_r:40` |
| scenario_probabilities.py | 65 | zone 시나리오 확률 관측 | `compute_zone_scenario_probabilities:28` |
| position_thesis.py | 129 | 보유 thesis 무효화 판정(MSS/시나리오, ⑤-S4 mark 폴백 금지 `:79`) | `check_position_thesis:116` |
| tradeability.py | 102 | 이벤트 기반 stand_down verdict(HARD 게이트 입력) | `compute_tradeability:48` |
| event_hierarchy.py | 159 | 이벤트 키 정규화·severity·TTL·active 필터 | `event_severity:93` `filter_active_events:155` |
| events.py | 129 | 크립토 이벤트 리스크 스코어 | `score_crypto_event_risk:32` |
| daily_bias_report.py | 417 | 일일 verdict(LONG/SHORT_FAVORED/NEUTRAL/STAND_DOWN, 가산식 — 백서 D2) | `generate_daily_bias:63` `DailyBiasReport:24` |
| session_risk_schedule.py | 417 | 세션 permission 정적+동적(regime×RVOL, 이벤트 BLOCK sacred) | `get_session_context:325` `SessionContext:39` |
| intraday_pattern.py | 121 | 시간대 세션 스코어 | `compute_intraday_score:76` |
| relative_strength.py | 221 | universe-wide RS+섹터강도(IMP-274) | `compute_relative_strength:103` |
| btc_dominance.py | 95 | BTC.D 자금순환 단계 | `classify_phase:49` `fetch_and_classify:89` |
| btc_multitf_state.py | 208 | BTC 7-TF 앵커(soft prior, **trade.levels.api 소비 `:175`**) | `build_btc_multitf_state:114` |
| market_macro_context.py | 134 | 매크로 컨텍스트 묶음(macro_bias 소비) | `build_macro_context:75` |
| rvol_tod_provider.py | 322 | RVOL time-of-day baseline(enforce 기본 ON — H-4 doc-drift) | `market_rvol_ratio:281` `gate_volume_baseline:238` |
| __init__.py | 27 | **eager 재수출 6종**(confluence/events/market_bias/multi_timeframe/orderbook/volatility — `:7-12`) | `__all__` 12개 |
| market_bias/ 8파일 | ~500 | 컴포넌트 스코어러(macro/earnings/social/liquidity/volatility)+aggregator(`macro_only_score:37` — liquidity 중복 제거 봉합 `aggregator.py:32`) | `evaluate_market_bias:112` `MarketBiasReport(types.py:25)` |

### 1-c. regime/ (6파일) — 백서 1-12 "4개 직교 어휘"

| 파일 | LOC | 역할 | export |
|---|---|---|---|
| regime.py | 189 | 1d bull/range/bear(표시 전용) | `classify_regime:81` |
| regime_classifier.py | 322 | ADX+Hurst+VR+ER 4축 trend/range + momentum verdict(observe) | `classify_trend_range:127` `classify_momentum_verdict:244` `variance_ratio:95` `efficiency_ratio:78` |
| regime_cell.py | 137 | 학습 셀 라벨 {up/down/flat}_{trend/chop}(히스테리시스, `engine.infra.state.regime_state` 의존 `:33`) | `tag_regime:102` |
| regime_policy.py | 44 | bias verdict → on/neutral/off(grade tier, IMP-237 parity) | `regime_from_bias_verdict:30` |
| trend_phase.py | 307 | Wyckoff 연속국면 합성(키스톤 exhaustion, **execute lazy import H-2**) | `classify_trend_phase:148` `is_confirmed_counter_flip:288` |
| __init__.py | 6 | R3 물리결집 기록(eager-confluence 순환 차단 설계 메모 — 이주 시 보존) | — |

### 1-d. market_context/ (4파일)

| 파일 | LOC | 역할 | export |
|---|---|---|---|
| tier.py | 106 | 심볼 tier + Amihud illiquidity(finite-or-None 계약 `:79`) | `classify_symbol_tier:36` `compute_amihud_illiquidity:55` `tier_risk_multiplier:88` |
| micro_score.py | 197 | tier별 미시구조 스코어 + **micro hard-block**(보수 차단) | `score_micro_by_tier:83` `check_micro_hard_block:150` |
| sector.py | 26 | 심볼→섹터 | `get_sector:24` |
| __init__.py | 5 | 빈 재수출 | — |

### 1-e. 루트 위성 4모듈 (물리적으로 engine/observe 밖·소속은 01/02 — 백서 1-1·1-7·1-10·1-11 명시, **동시 이주 판정 필요**)

| 파일 | 역할 | observe와의 결합 |
|---|---|---|
| `engine/macro_regime_provider.py` | 매크로 regime SSOT 캐시(`get_macro_regime:135`) | market_data:26·session_risk_schedule:285가 소비, us_market_client:130 소유 |
| `engine/macro_bias.py` | risk regime 하드-임계 계산(+FRED/Deribit) | us_market_client:45·deribit_skew_client:258 소비, market_macro_context:85가 역소비 |
| `engine/event_calendar.py` | 이벤트 블록/사이즈 게이트 | event_calendar_client:49·session_risk_schedule:125 소비 |
| `engine/microstructure_signal.py` | `fetch_all` 6신호 집계(OBI+TFI double-count) | binance_live_client:30·market_data:31 소비, market_data:308이 역소비 |

---

## §2. 소비자 지도 (이주 시 갱신할 import 사이트)

**총계(실측):** `(from|import) engine.observe…` = **751 사이트 / 250파일**(전 repo *.py). 그중 engine/observe **내부 자기참조 ≈100 사이트**(패키지 개명 시 함께 개서) → **외부 ≈651 사이트**. 아래 수치는 grep 덤프 수작업 집계(±1~2 오차 가능, 재검 명령: `rg -o "engine\.observe[\w.]+" -g'*.py'`).

### 2-a. 모듈별 외부 소비 집계 (런타임 = 비-test)

| observe 모듈 | 런타임 사이트 | 테스트 사이트 | 대표 소비자 |
|---|---|---|---|
| scanner/market_data | **51** (엔진 41 + bot/main/simulator/replay/data_loader/candle_buffer/microstructure/alt_gate/auxiliary_booster + script 1) | ≈63 | `trade/strategy/engines/*`, `bot.py:362`, `engine/infra/backtest/simulator.py:53` |
| analysis/technical | **≈63** (엔진 39 + engine_profile 4 + main 2 + executor 2 + 기타) | 5 | `engine/decide/signal/engine_profile.py:30,519,609,741`, `trade/entry/executor.py:1858,1899` |
| analysis/confluence | **≈38** (엔진 36 + engine_profile 2) | ≈8 | 41개 전략엔진의 `CryptoAnalysisReport` 계약 |
| analysis/indicators | **≈32** (엔진 16+chart_patterns 6 + trade/levels/sources 5 + snapshot_builders·leg2_placement·tier_entry_filter·engine_profile·regime_engine_gate) | ≈20 | `trade/levels/sources/{fib:24,key:21,vwap:24,trendline:24,swing:12}` |
| analysis/volatility | **≈25** (엔진 23 + executor 2) | 2 | `trade/entry/executor.py:135,1930` |
| analysis/reversal_candle | 10 | 1 | `trade/manage/pyramiding_engine.py:288` |
| analysis/vwap | 6 | 4 | `engine_profile:521`, `over_extension_gate:268`, `range_bundle:67` |
| analysis/volume_profile | 5 | 2 | `trade/levels/sources/volume_profile.py:15`(wrapper), `engine_profile:520,542` |
| analysis/approach_character | 6 | 3 | `engine_profile:604,701`, `trade/strategy/scenario/queue.py:561` |
| analysis/trend_reversal | 4 | 5 | `engine/learn/ai_native/orchestrator.py:520`, `reversal_entry_gate:24` |
| analysis/effective_breadth | 5 | 1 | `entry_evidence:30`, `trade/strategy/mixing.py:50`, `trade/levels/cluster.py:41` |
| analysis/entry_quality | 4 | 2 | `engine_profile:914`, `trade/levels/api.py:85`, `trade/strategy/scenario/zone_scenario.py:346` |
| analysis/daily_bias_report | 5 | 8 | `bot.py:552`, `main.py:117`, `simulator:1497`, `bot_app/loops:1857` |
| analysis/session_risk_schedule | 5 | 3 | `bot_app/status:120`, `entry_danger_guard:37`, `fomc_schedule:28` |
| analysis/position_thesis | 3 | 1 | `trade/manage/position_monitor.py:530`, `bot_app/loops:1469`, `action_executor:686` |
| analysis/divergence_baseline | 4 | 6 | `trade/learn/a5_positioning_observe.py:22`, `position_monitor:734` |
| analysis/rvol_tod_provider | 4 | 2 | `bot_app/scan:132` + 엔진 3 |
| analysis/{divergence 5, cvd_imbalance 2, positioning 2, order_flow 2, orderbook 3, volume_analysis 2, elliott 1, liquidation_map 2, liquidity_trap_risk 1, scenario_probabilities 1, cross_engine_confluence 3, engine_eligibility 1+scripts 3, btc_multitf_state 2, relative_strength 2, vol_state 2, tradeability 1, market_macro_context 1, multi_timeframe 1, baseline_warmstart 0+script 1} | 표기 값 | 각 1~6 | — |
| analysis/{ichimoku, ma_alignment, intraday_pattern, hurst, market_state_score, market_bias/*, events, event_hierarchy, btc_dominance} | **외부 0**(confluence/daily_bias 내부 소비 전용) | 각 1~11 | confluence.py가 유일 경로 |
| regime/regime_cell | **9** | 7 | `bot_app/{scan_helpers:324,loops:562,679,scan:787}`, `trade/entry/executor:1153,1250`, `regime_side_gate:72`, `style_regime_size:58`, `thesis_builder:156` |
| regime/regime_classifier | 7(+script 1) | 4 | `exit_profile:142`, `engine_profile:619,1143`, `trade/learn/mistake_ledger.py:121`, `range_bundle:68` |
| regime/trend_phase | 4 | 4 | `bot_app/scan:350`, `loops:1174`, `trend_initiation:27`, `support_dip:131` |
| regime/regime_policy | 2 | 1 | `simulator:1498`, `trade/entry/executor.py:435` |
| regime/regime | 외부 0 | 1 | confluence:24 내부 전용 |
| market_context/tier | 7 | 1 | `risk_engine:438`, `threshold_resolver:499,516`, `engine_profile:1203`, `tier_classifier:5` |
| market_context/micro_score | 1 | — | `tiered_micro_scorer:5`(+confluence:349 내부) |
| market_context/sector | 1 | — | `alt_specific/sector_map:5` |
| scanner/binance_live_client | 13 | 8 | `binance_virtual:56`, `crypto_dashboard_{state:848,fetch:26}`, `bot_app/valuation:45,113`, `main:131` |
| scanner/binance_ws_client | 1 (**bot.py:882** — H-1) | 2 | — |
| scanner/deribit_skew_client | 3 | 4 | `engine/macro_bias.py:258`, `bot_app/scan:930`, `max_pain_pin:31` |
| scanner/us_market_client | 6 | 1 | `engine/macro_{regime_provider:130,bias:45}`, `main:127`, `simulator:1504` |
| scanner/event_calendar_client | 6 | 2 | `engine/event_calendar.py:49`, `fomc_schedule:20`, `loops:1718,1860` |
| scanner/{earnings 3, social 3, universe_builder 2, news_force_refresh 1, stablecoin 1, incident 1, taker_flow 2} | 표기 값 | 각 1~10 | `bot.py:405`, `bot_app/scan_helpers:462`, `loops:1787-1788` |
| scanner/{news_feed, fear_greed, coingecko, cvd_accumulator, basis_monitor, cross_exchange, news_classifier} | **외부 0**(market_data:478 lazy news_feed·daily_bias:304,319·btc_dominance:91 등 내부 소비) | 각 1~4 | H-3(news_classifier) |

### 2-b. 허브 소비자 (파일당 import 사이트 수 — 이주 diff 최다 지점)

`engine/decide/signal/engine_profile.py` **23**(최대 허브 — 14개 observe 모듈 소비) · `bot_app/loops.py` 16 · `bot_app/scan.py` 11 · `main.py` 10 · `bot.py` 4 · `trade/entry/executor.py` 8 · `engine/infra/backtest/simulator.py` 6 · `trade/strategy/engines/*` 41파일 합계 ≈250 · `trade/levels/*` 7파일 9 · `tests/` ≈95파일 ≈260 사이트.

---

## §3. 실사고 봉합 자국 전수 (이주 시 유실 금지 — grep `IMP-|Codex` + 직접 Read)

**★ 안전 최상위(유실 = S0/S1 급):**
1. `order_flow.py:87-89` — **fail-CLOSED(Codex S0)**: WS CVD end_bucket 산출 불가 시 WS 미사용(forming-drop 정합, lookahead 방어).
2. `exchange_incident_monitor.py:296-306` — health/공지 → `set_kill`(critical=all_block) · `:309-343` IMP-291 auto-recover는 **health-origin reason만 + `reset_kill_if_reason` 원자 compare-and-clear(S1/TOCTOU)** · `:71` "트립을 어렵게만 하는 완화(kill 경로 자체 불변)".
3. `stablecoin_monitor.py:146-157` — depeg → `set_kill`(critical=all_block/major=entry_only).
4. `market_data.py:251,:326` — IMP-250 forming-drop(limit+1 fetch 후 마지막 봉 드롭, lookahead 구조 방어) · `taker_flow_client.py:39` 동일 미러.
5. `session_risk_schedule.py:375` — **비이벤트 floor=CAUTIOUS, 동적 레이어는 절대 BLOCK 생성 금지(이벤트 BLOCK만 sacred, Codex S1)** · `:366` RVOL unknown → static identity(S1) · `:243` unknown vs normal 구분(S1) · `:302` scan hot-path에서 FINNHUB HTTP 회피(S2).
6. `position_thesis.py:79` — ⑤-S4 enforce(Codex S1): `require_closed_close=True`면 mark 폴백 금지.

**수치/오염 가드(S2~S3, 전부 보존):**
7. `binance_live_client.py:333`(S1 NaN/Inf 문자열 차단) · `:402`(NaN이 `index<=0` 통과하는 비교함정) · `:319`(캐시키에 endpoint 버전 — v2↔v1 flip 오염) · `:537`(LSR malformed row skip) · `:577`(funding 누락=skip, 0 삽입 금지 — 분포 오염) · `:413`(v2 premiumIndex 404 실측 → V1 유지) · `:122-213`(F6 rate governor: Retry-After 우선·지수 backoff cap 60s·창당 1 WARN·per-call sleep 10s cap).
8. `daily_bias_report.py:284-288` — loud-graceful: 컴포넌트 실패 ERROR 로깅+drop, **re-raise 금지**(게이트 fail-OPEN 방지, Codex S1).
9. `regime_classifier.py:141`(NaN 캔들→adx nan 차단, JSONL 오염) · `:142`(Hurst max_lag 적응 — live 100봉에서 항상-None 버그 봉합) · `:275`(malformed scalar→None).
10. `vol_state.py:35,:109,:136` — prior 분포에서 current 제외 + min_sample 20(신규상장 오분류 방지).
11. `rvol_tod_provider.py:208` — inf가 `vol<=0` 통과→무한 baseline(항상 차단) 봉합.
12. `trend_reversal.py:30,:122,:188,:258,:406` — Codex S2-1~4(비방향 패턴 제외·OHLC 원자 추출·전체 HH/HL 확인·같은 방향만 합의 가산).
13. `engine_eligibility.py:163`(ctx-only 시 9,934건 divergence — regime 인자 폴백) · `:230`(NaN net-R 차단) · `:302`(UnicodeDecodeError 포함 never-raise) · `:356`(buckets None-safety).
14. `market_state_score.py:22`(funding G4↔G6 이중계산 제거) · `:94`(캐시 maxpain distance = 현재 mark 재계산) · `:213`·`confluence.py:167`(공유 singleton mutable hazard — fresh 반환) · `confluence.py:133`(캐시 distance 부호 stale).
15. `entry_quality.py:28-37` — **fee SSOT: `FEE_RATE` env 직접(=settings.py:384 소스 추종, hot-path 비캐시 회피), squeeze와 동일 floor(drift 0)** · `:54` fee_rate default 생략 footgun 차단(Codex S2) · 헤더 `:12-17` driftless null 정직성(uncalibrated p_hit 게이트 금지 = 0-A lock).
16. `positioning.py:46`(log-ratio overflow 회피) · `:126`(빈 history IndexError) · `liquidation_map.py:145`(finite 가드) · `volume_profile.py:41,:53`(buckets≤0·non-finite) · `btc_multitf_state.py:43`(RS lookback 의미 드리프트 방지) · `:62`(가짜 −1.0 수익률 차단) · `liquidity_trap_risk.py:47`(계획 진입가 기준) · `tier.py:79`(finite-or-None 계약 완성).
17. `news_feed.py:295` — Codex S2 fanout 차단(뉴스는 전역 fetch 후 심볼 필터 — 심볼별 재fetch 금지) · `market_data.py:476-489` news lazy import+실패 흡수.
18. `binance_ws_client.py:220`(markPrice 5s stale=outage 의심) · `:230`(outage 중 버퍼된 오래된 trade 거부 — IMP-295 기준) · `_LatestCache.add_trade:93`(aggTradeId dedup — CVD 이중집계 차단).
19. `divergence_baseline.py:118`(실패 스캔 stale 잔존 방지 — 미관측=폴백) · `market_bias/aggregator.py:32`(liquidity=G4 중복 → macro_only 분해, breadth 인플레 봉합).
20. `approach_character.py:96`(RSI 비대칭 >=70 vs <30 = 원본 보존, Codex S2) · `:20` uncalibrated 분류 게이트 금지.
21. `universe_builder.py:105-182`(IMP-080 percentile 게이트) · `:216-234`(IMP-083 contrarian 유지) · API 실패=심볼 제외+warning(silent fallback 금지).
22. `regime/__init__.py:1-6` — indicators/technical **lazy 디커플로 analysis eager-confluence 순환 차단** 설계 메모(이주 시 순환 재발 주의).
23. `analysis/__init__.py:7-12` — eager 재수출 6종: 패키지 레벨 import(`from engine.observe.analysis import …`)를 쓰는 소비자·테스트(test_indicators:13, test_common_env:58, test_engine_eligibility:18, test_rvol_tod:14) 존재 → 재수출 표면 보존 필요.

---

## §4. 경계 판정 (observe 소속 vs 타 컴포넌트)

**확정 observe(01 시장 관측):** scanner/ 전부 · regime/ 전부 · daily_bias_report · session_risk_schedule · market_macro_context · rvol_tod_provider · relative_strength · btc_dominance · btc_multitf_state · market_bias/ · events·event_hierarchy·tradeability(이벤트 데이터·verdict) · 루트 위성 4(macro_bias·macro_regime_provider·event_calendar·microstructure_signal — 백서 1-1 표가 01 물리 위치로 명시).

**확정 observe(02 심볼 관측):** indicators·technical(primitive)·orderbook·positioning·cvd_imbalance·order_flow·vwap·volume_profile·volume_analysis·divergence(+baseline·warmstart)·hurst·ichimoku·ma_alignment·elliott·intraday_pattern·multi_timeframe·reversal_candle·approach_character·trend_reversal·liquidation_map·vol_state·volatility·market_context/.

**애매 — 권고 소속(근거 동반):**

| 파일 | 성격 | 권고 |
|---|---|---|
| confluence.py | 관측 리포트라기보다 **구 가산 스코어 조립**(백서 D2 지목·2-3-c 교체 대상). 단 41엔진 전부의 `CryptoAnalysisReport` 계약이라 즉시 분해 불가 | **observe로 이주(1순위 배치)** — 재설계(M4)는 백서 로드맵의 별도 거동변경 슬라이스, Wave 5(개서 최소)에서 건드리지 않음 |
| effective_breadth.py | 순수 수학 primitive. 소비 = entry_evidence(조립)·mixing(전략)·levels/cluster·market_state_score | observe 잔류보다 **공용 primitive** — trade/observe에 두되 03/04가 소비(현행 방향과 동일). 신규 폴더 신설 불요(via-negativa) |
| entry_quality.py | fee SSOT + 진입 room 기하 = **04_entry 성격**(소비: engine_profile·levels/api·zone_scenario) | Wave 3 완료된 `trade/entry/`로 — 단 fee SSOT는 levels squeeze와 공유하므로 이동 시 3소비처 동시 갱신(§2-a) |
| scenario_probabilities.py | zone 시나리오 확률 = 03 성격, 소비 engine_profile 1곳 | 03(`trade/strategy/scenario/`) 인접 배치 권고 |
| position_thesis.py | 보유 무효화 판정 = **06_manage 성격**(소비: position_monitor·loops 관리 루프·action_executor) | `trade/manage/`로 |
| engine_eligibility.py | 학습 산출 map 소비·생산 = 07_learn 성격 + engine_profile 소비 | `trade/learn/` 또는 observe 잔류 — data_rollup 산출물 경로와 함께 판정(Wave 4 결과와 정합) |
| cross_engine_confluence.py | 엔진 합의 메타 = 03 mixing 인접(소비: engine_consensus·engine_profile·scan) | 03 인접 권고(단 grade 문자열 계약 보존) |
| reversal_candle·trend_phase·daily_bias_report·session_risk_schedule | 질문의 후보들 — 백서 01이 **명시 01 소속**(1-11·1-13·1-15; reversal_candle은 02 primitive로 trend_reversal·엔진 9곳 소비) | **전부 observe 확정**(백서 SSOT 우선) |

**engine/decide/signal 잔여물과의 관계:** `engine_profile.py`(23사이트)·`entry_evidence.py`·`multi_tf_confluence.py`·`thesis_builder.py`·`alt_gate.py` 등 36파일은 **조립층(Wave 5 별도 배정)** — observe의 최대 소비자이지 observe 구성원이 아님. observe 이주 시 이들의 import 갱신이 diff의 최대 덩어리(§2-b). `engine/infra/ws/`(fast_path_runner·candle_buffer)는 08_infra 소속 — scanner/binance_ws_client(동명 클래스)와 혼동 금지(백서 1-4), 단 **H-1**(bot.py:894 scanner WS 실배선)을 반영해 via-negativa 판정은 binance_virtual 경로 확인 후에만.

---

## §5. 상향 import 잔여 + 이주 순서 제약

**trade/* → engine/observe/* (Wave 5에서 일괄 전환할 신층 상향 import, ≈280 사이트):**
- `trade/strategy/engines/` 41파일(≈250) · `trade/levels/` 7파일 9사이트(sources/{fib:24,key:21,vwap:24,trendline:24,swing:12,volume_profile:15}·cluster:41·api:30,85) · `trade/entry/` 3파일 11(executor 8·threshold_resolver 2·seq_quality 1) · `trade/manage/` 3파일 5(position_monitor:530,734·pyramiding:288·persona_classifier:37-38) · `trade/learn/` 2파일 5(a5_positioning_observe:21-23,107·mistake_ledger:121) · `trade/strategy/` 기타 3(mixing:50·zone_scenario:346·queue:561).

**engine/observe → 외부 의존(이주 순서 제약):**

| 의존 | 지점 | 제약 |
|---|---|---|
| `engine.risk.risk.kill_switch`(set_kill·reset_kill_if_reason·get_kill_info·is_kill_active) | stablecoin_monitor:155 · exchange_incident_monitor:297,332 | **안전코어(05, byte-identical)** — observe 모니터 2종은 kill_switch 이주와 같은 슬라이스 or 이후. 함수 시그니처 계약 개서 금지 |
| `engine.execute.execution.support_resistance_gate.detect_capitulation_breakdown` | trend_phase:194(lazy, except 흡수) | **H-2 함정** — execute(08) 이주 시 이 경로 끊겨도 무음. trend_phase와 detect_capitulation_breakdown 이동을 동일 슬라이스로 or 선행 경로 고정 + pin 테스트 |
| `engine.risk.risk.news_sentiment_gate` | news_classifier:22 · news_force_refresh:191 | 05와 순서 조율(값 소비만인지 슬라이스에서 확인) |
| `engine.infra.common.env` | micro_score:13 · confluence:486 · universe_builder:39,42 | 08 공용 유틸 — 잔류 SSOT로 두고 import 유지(Wave 2~4 관행과 동일) |
| `engine.infra.common.atomic_io` | divergence_baseline:139 | 상동 |
| `engine.infra.state.regime_state` | regime_cell:33 | 상동(히스테리시스 영속) |
| `engine.macro_regime_provider` / `engine.macro_bias` / `engine.event_calendar` / `engine.microstructure_signal` | market_data:26,308 · session_risk_schedule:285 · market_macro_context:85 · confluence:598 | **루트 위성 4 = observe와 동시 이동 세트**(§1-e) — 남기면 trade/observe→engine 루트 상향 import 잔존 |
| `trade.levels.api` | btc_multitf_state:175 | 신층 소비(정상) — 제약 없음 |
| `config.settings` / `config.universe` | engine_eligibility:46 · incident:47 · divergence_baseline:28 · universe_builder:31 | config 잔류 SSOT — 제약 없음 |

**공용 primitive 현 위치(질문 항목):** `find_swing_highs/lows` = `analysis/indicators.py:418/:437` · `wilder_atr` = **`analysis/technical.py:151`**(indicators 아님 — Wave 1 research A-4와 동일 확인). 소비 = trade/levels sources 5파일 + 엔진 다수 + executor:1858,1899 → **indicators+technical은 첫 슬라이스로 이동**해야 후속 모듈이 새 경로를 참조(둘은 confluence eager 순환 차단 lazy 구조(§3-22) 유지 필수).

---

## §6. 테스트 지도 (engine.observe를 import하는 tests ≈95파일 — 클러스터 매핑)

| 클러스터 | 대표 테스트 |
|---|---|
| scanner 코어 | test_binance_live_cache_lru · test_binance_stale_meta · test_binance_rate_governor · test_ticker_price_v2 · test_binance_positioning_data · test_imp060_low_tf_candles · test_imp250_forming_bar · test_imp063_scan_parallel · test_imp361/362(macro regime resolve/provider) · test_imp067_funding_cliff |
| WS/CVD | test_ws_client · test_scanner_ws_price_fresh · test_cvd_accumulator · test_cvd_imbalance · test_order_flow |
| 외부 소스 | test_us_market_session_dst · test_event_calendar · test_session_dynamic · test_news_integration · test_news_classifier · test_news_force_refresh · test_social_monitor_freshness · test_fear_greed_client · test_deribit_skew_client · test_deribit_max_pain · test_basis_cross_exchange |
| 안전 모니터 | **test_safety_monitors**(incident:13,225 + stablecoin:18 — kill 트립/회복 pin) |
| universe | test_universe_builder(패키지 레벨 import 9사이트 — 재수출 표면 의존) |
| 지표/primitive | test_indicators(15+) · test_hurst · test_ichimoku · test_vwap · test_imp029_vwap_incremental · test_ma_alignment_volume_profile · test_levels_primitives · test_key_levels_swing_ssot |
| regime | test_regime · test_regime_classifier · test_regime_trend_axes · test_regime_cell · test_imp237_regime_parity · test_trend_phase · test_imp254_regime_side_gate · test_style_regime_size |
| 국면/바이어스 | test_analysis · test_daily_bias_news_cap · test_market_bias_components · test_market_state_score(11) · test_confluence_with_macro_bias · test_market_macro_context · test_btc_dominance · test_btc_multitf_state · test_tradeability · test_rvol_tod_provider |
| 관측 파생 | test_trend_reversal(+pivot_ssot) · test_mss_structure_shift · test_approach_character · test_position_thesis · test_liquidation_density_map · test_imp062_liquidation_estimate · test_liquidity_trap_risk · test_vol_state · test_vol_of_vol_gate · test_scenario_probabilities · test_effective_breadth · test_cross_engine_confluence · test_engine_eligibility · test_entry_quality · test_relative_strength · test_a5_positioning_observe · test_divergence_baseline · test_baseline_warmstart · test_amihud_illiquidity |
| 엔진 경유(간접) | test_signal_engines 외 엔진별 ≈40파일(market_data/confluence 계약 경유) · conftest.py:179,193(divergence_baseline·taker_flow 격리 fixture — **이주 시 conftest 경로 갱신 필수**) |

---

## §7. 네트워크/자격 경계 (정책 2026-06-08 재확인 표)

grep(`hmac|signature|api_secret|/order|/account|X-MBX`, -i) 실측 = **서명·주문·계좌 경로 0건**(매치 전부 `signed float` 산술 용어 — market_state_score `_clamp_signed` 등). 백서 1-1 "signature|hmac grep 0건"과 일치.

| 모듈 | 엔드포인트 | 인증 | 판정 |
|---|---|---|---|
| binance_live_client·universe_builder·taker_flow·baseline_warmstart·incident(ping)·basis_monitor | `fapi.binance.com`·`api.binance.com` 공개 GET(klines/premiumIndex/depth/trades/OI/LSR/funding/24hr/exchangeInfo/ping) | 무키·무서명 | ✅ 허용(공개 마켓데이터 — "mainnet 누수" 오플래그 금지) |
| binance_ws_client | **testnet WS**(bot.py:872-873, binance_virtual 전용·paper skip) | 무서명 구독 | ✅ 데모 경로 |
| cross_exchange | Coinbase/Binance spot/Upbit/exchangerate-api 공개 GET | 무키 | ✅ |
| deribit_skew_client | `deribit.com/api/v2/public` | 무키 | ✅ |
| fear_greed_client | `api.alternative.me/fng` | 무키 | ✅ |
| coingecko_client·stablecoin_monitor | `api.coingecko.com` | 선택 API key(쿼리, read-only) | ✅ |
| us_market_client | yfinance | 무키 | ✅ |
| event_calendar_client | `api.fred.stlouisfed.org` | `FRED_API_KEY`(선택, read-only) | ✅ |
| earnings_calendar_client·news_feed | Finnhub | `FINNHUB_API_KEY`(선택) | ✅ |
| social_monitor_client | NewsAPI/CryptoPanic/Nitter | `NEWS_API_KEY`/`CRYPTOPANIC_API_KEY`(선택) | ✅ |
| news_feed RSS | cointelegraph/decrypt/coindesk/cryptocurrency.cv | 무키 | ✅ |

주문/계좌/서명 경로 = engine/observe 전체에서 **물리적 부재**(1차 방어선 유지). ※ 이 표는 researcher 후보 판정 — S0 sign-off는 독립 검수 스택(/deep-review + /indie-review) 몫.

---

## §8. 이주 슬라이스 제안 초안 (모듈 군집·순서·동시 이동 세트)

> 원칙: 개서 최소(byte-identical 우선) · 슬라이스마다 pytest 전체 PASS + 구경로 grep 0 + import 검증. H-1/H-2 함정 선처리.

| # | 슬라이스 | 내용 | 동시 이동 필수 세트 / 제약 |
|---|---|---|---|
| O-0 | **함정 선봉합** | H-2: trend_phase↔detect_capitulation_breakdown 경로 pin 테스트 추가(또는 함수를 observe로 선이동 판정) · H-1: scanner WS의 binance_virtual 배선 존치 확인 문서화 · H-3: news_classifier 소비자 0 판정(via-negativa vs 배선) | 거동 불변 확인용 pin이 목적 |
| O-1 | **primitive** | technical.py + indicators.py → trade/observe | trade/levels sources 5파일 + executor 2사이트 + 엔진 전부의 import 동시 갱신. confluence 순환 차단 lazy 구조 보존(§3-22) |
| O-2 | **심볼 관측 파생(무 I/O)** | orderbook·positioning·cvd_imbalance·order_flow·vwap·volume_profile·volume_analysis·divergence(+baseline·warmstart)·hurst·ichimoku·ma_alignment·elliott·intraday_pattern·multi_timeframe·reversal_candle·approach_character·trend_reversal·vol_state·volatility·liquidation_map·liquidity_trap_risk·market_context/ | order_flow↔cvd_accumulator 결합 → O-3과 인접. trend_reversal→reversal_candle 내부 의존 동일 슬라이스 |
| O-3 | **scanner 수집층** | market_data + binance_live_client + binance_ws_client + cvd_accumulator + taker_flow + 외부 소스 클라이언트 전부 + universe_builder + **루트 위성 4**(macro_bias·macro_regime_provider·event_calendar·microstructure_signal) | market_data가 scanner 6종+microstructure+macro_regime_provider를 eager/lazy 소비 = **한 덩어리**. bot/main/simulator/loops/commands_leaf 허브 갱신. conftest:179,193 |
| O-4 | **국면·바이어스층** | regime/ 4종 + trend_phase + daily_bias_report + session_risk_schedule + market_bias/ + events·event_hierarchy·tradeability + market_state_score + confluence + btc_dominance + btc_multitf_state + market_macro_context + relative_strength + rvol_tod_provider + effective_breadth + cross_engine_confluence + analysis/__init__ 재수출 표면 | confluence eager 재수출(analysis/__init__) 이름 계약 보존. regime_cell↔infra.state 의존은 import 유지. trend_phase = O-0 pin 후 |
| O-5 | **안전 모니터(kill 결합)** | stablecoin_monitor + exchange_incident_monitor | **05 kill_switch 이주와 순서 조율**(byte-identical·set_kill 계약 불변). test_safety_monitors pin |
| O-6 | **소속 재배치(개서 판정)** | entry_quality→trade/entry(fee SSOT 3소비처 동시) · position_thesis→trade/manage · scenario_probabilities→03 인접 · engine_eligibility 소속 판정 · news_classifier 처분(H-3) | 각각 plan.md에서 보존/개선 명시 판정 — "무비판 복사 금지" 규칙 적용 지점 |
| O-7 | **잔여 소거** | engine/observe 빈 껍데기·구경로 참조 grep 0 확인 + 백서 01 정오표(H-1) 기록 | engine/ 소멸 로드맵과 정합 |

**리스크 요약:** 최대 diff = 엔진 41파일×평균 6사이트(≈250) — 기계적 일괄 치환 + pytest 전체(≈6,400)가 회귀망. 유일한 "조용한" 함정 = H-2(lazy import except 흡수)·H-1(paper에선 안 죽는 binance_virtual 전용 경로)·analysis/__init__ 재수출·conftest 격리 fixture 경로.

---

### Role Output (계약 필드)
- Role: Researcher · Task: Wave 5 01_observation 내부 지형 전수 조사 · **Decision: INFO_ONLY**
- Active Phase: `pipeline/board/phase/PROGRESS.md:41` — 마감 순서 ① Wave 5(risk·execute·infra 틀 이주 + engine/ 소멸). Runtime baseline = paper 섀도우 기본(+binance_virtual 데모). Mainnet = 공개 GET만(실거래 차단 불변).
- Files changed: none(read-only) · Tests run: none(read-only/no Bash — lead 위임: `python3 -m pytest tests/ -q`)
- Absence claims: ①news_classifier 프로덕션 소비자 0(scope: 전 repo *.py grep `news_classifier|assess_headline|assess_batch|NewsAssessment` — 동적 경로 미배제, uncertain) ②engine/observe 내 서명/주문/계좌 경로 0(scope: grep `hmac|signature|api_secret|/order|/account|X-MBX` -i)
- Safety findings = 후보(sign-off 아님, 독립검수=review stack): kill_switch 결합 2모듈(O-5)·H-2 silent capitulation 유실 함정·forming-drop/fail-CLOSED 불변식 목록(§3)
- Deferred: O-6 소속 재배치 판정·H-1 백서 정오표 → plan.md
- Recommended next: lead가 본 문서를 `flow_V2/01_observation/research.md`로 기록 → plan.md(슬라이스 계약 O-0~O-7) 착수. 외부 이중트랙(investigate)은 백서 §2-2 기조사로 충분(신규 갭 미식별 — 본 조사는 지형 한정).
