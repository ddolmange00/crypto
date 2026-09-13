# 봉수·기간·창·한도 파라미터 전수 인벤토리 (opus researcher, read-only, 2026-09-13 10:0x KST)

대표님 지시: "빗각이 TF 별로 14봉 하드코딩 — 이런 식으로 하드코딩된 로직 전수조사해서 뜯어고쳐라. 봉 수집 수백·수천."
클래스 = **H** 시간지평(TF 로 스케일해야 함 = 교정 대상) · **P** per-bar 지표 관례 기간(값 유지, warm-up 배수 등록) · **S** 통계 최소 표본수(TF 무관) · **F** 수집/보존/페이지 한도 · **K** 피벗 span·기하 상수.
검사 범위: `00_auto_trade/src/auto_trade/**` 전 계층(무기 19종 포함), `scripts/ops/desk_data.py`, `desk/shell.html`, `desk/charts.js`, `dashboard/crypto_reader.py`, `config/runtime_tuning*.json`(미확인), `01_flow_V3/01_observe/research.md`.

| class | file:line | symbol | value | per-TF? | unit | consumers | identity impact | note |
|---|---|---|---|---|---|---|---|---|
| H | `observe/indicators.py:492` | `TREND_ATR_PERIOD` | 14 | N | bars | `build_trend_facts`(:629-631) → `builder.py:284-294`(6 TF 전부) → `market_view.py:159` tanh; `desk_data.py:3736` | **YES** evidence digest(`market_view.py:150-154`가 `slope_lookback` 포함 `asdict(facts)` 해시) → `setup_digest`(`materializer.py:60-67`) → episode_key(`:145-146`) | **대표님 지적 지점.** :488-492 주석 "NOT a free dial"은 slope 창=ATR 창 결박 근거이지 지평 근거 아님 |
| H | `observe/indicators.py:629-632` | `build_trend_facts(atr_period=)` → `slope_lookback` | 14 | N | bars | `builder.py:285` | 상동 | `app/scan.py:572-586 _derive_trend_ema_periods`는 EMA 기간만 TF 별, slope 는 아님 |
| H | `observe/indicators.py:652` | `BAR_FLOW_LOOKBACK` | =14 | N | bars | `build_bar_flow_facts` → `builder.py:297-300`; CVD slope·`cvd_price_divergence` | evidence(`market_view.py:175-176` 15m flow 해시) | 1m 에서 CVD 순위 14분 |
| H | `observe/indicators.py:887` | `RANGE_VOL_PERIOD` | =14 | N | bars | `build_range_vol_facts` → `builder.py:304-307`; RS `market_view.py:573` | 없음 | |
| H | `observe/indicators.py:894` | `RANGE_VOL_BASELINE` | 100 | N | bars | 백분위 prior `indicators.py:1010` | 없음 | H1 보정값 `_VOL_LOOKBACK` 복사 |
| H | `observe/indicators.py:328,370,443` | `hurst_exponent(min_lag=10,max_lag=100)`/`max_lag_cap=50` | 10/100/50 | N | lags | conditions 레짐; `manage/evidence.py:65` | 없음 | |
| H | `observe/conditions.py:296` | `_VOL_LOOKBACK` | 100 | N(H1) | bars | VOL_SHOCK 백분위(:371-389) | O5 revision ∈ frame_id(`builder.py:206`) | |
| H | `observe/conditions.py:307` | `_HURST_RETURN_WINDOW` | 480 | N(H1) | returns | Hurst 축 | 상동 | `O5_H1_MIN_HISTORY_BARS` 유도 |
| H | `observe/conditions.py:311` | `_REPLAY_WINDOW` | 48 | N(H1) | bars | hysteresis(:599) | 상동 | "48=2일" 유일한 달력 근거 |
| H | `observe/conditions.py:298-299` | `_HURST_MIN_LAG`/`_HURST_MAX_LAG_CAP` | 10/50 | N | lags | 상동 | 상동 | |
| H | `observe/cascade.py:48` | `CASCADE_ATR15_WINDOW_BARS` | wilder_lookback(14)=140 | Y(M15) | bars | `scan.py:552-554` floor | frame_id | |
| H | `observe/market_view.py:244` | `RS_HORIZON_BARS` | (1,4) | N(H1) | H1 bars | `:412,610` RS → opportunity gate | evidence digest | |
| H | `observe/market_view.py:159` | `tanh(slope_atr_per_bar)` scale | 1.0 | N | — | `MarketEvidenceItem.strength` | evidence digest | TF 무관 |
| H | `observe/macro_calendar.py:226` | `_VOL_WINDOW` | 6h | N | seconds | 매크로 | 없음 | 시간 표기 |
| H | `observe/macro_relation.py:28` | `DEFAULT_RELATION_WINDOW` | 3d | N | seconds | 매크로 | 없음 | 시간 표기 |
| H | `observe/macro_collector.py:97` | `_LEVEL_HISTORY_DAYS` | 90 | N | days | 매크로 | 없음 | 시간 표기 |
| H | `manage/evidence.py:86` | `MANAGE_CANDLE_WINDOW_BARS` | 140 | Y(M3) | bars | `scan.py:549-551`; `manage_execution.py:5145-5147` | frame_id | 7h |
| H | `manage/charter.py:147,994` | `_SIGNAL_WINDOW_BARS` | 20 → 20×thesis_tf_seconds | **Y** | bars→seconds | SignalFlow λ̂ | 없음 | **TF-aware 선례** |
| H | `manage/adds.py:204,810` | `add_confirm_window_bars` | 3(dial) | N(M3) | bars | `adds.py:1100` | 없음 | 등록 dial |
| H | `manage/payoff.py:201` | `min_bars_before_breakeven` | 3(dial) | 부분 | manage-tick bars | BE arming; charter 가 thesis TF 환산 | 없음 | |
| H | `app/manage_execution.py:1042` | `signal_baseline_window_hours` | 24.0(dial) | N | hours | SignalFlow baseline | 없음 | **시간 dial 선례** |
| H | `app/flow_reader.py:67-68,72,75,78,80,83` | `oi_return_lookback_sec`/`oi_z_window_sec`/`price_return_lookback_sec`/`lookback_tolerance_sec`/`taker_z_window_sec`/`taker_run_max_bars`/`funding_pct_window_sec` | 3600/21600/3600/120/86400/12/2592000 | N | seconds(·5m bucket) | FlowReads → 06/08 | 없음 | **초 단위 선례**, retention 파생(:138-144) |
| H | `app/ticks.py:135` | `_COOLDOWN_OBSERVATION_WINDOW_SECONDS` | 60 | N | seconds | census | 없음 | |
| H | `learn/attribution.py:79` | `DEFAULT_MARKOUT_HORIZON_BARS` | 240 | N | marks | markout·exit_review | 없음 | :77-78 "style-aware horizon 이 다음 단계" 자기 지적 |
| H | `learn/exit_review.py:247` | `DEFAULT_MARKOUT_WAIT_DEADLINE_SECONDS` | 7200 | N | seconds | 성숙 판정 | 없음 | |
| H | `strategy/pattern_primitives.py:664-665` | `_APPROACH_BARS`/`_APPROACH_VOL_LOOKBACK` | 6/20 | N | bars | approach organ | 없음 | |
| H | `strategy/pattern_primitives.py:799-802` | `_SHORT_BOUNCE_MIN_BARS`/`_LONG_WINDOW`/`_SHORT_WINDOW`/`_RECENT_WINDOW` | 10/20/5/10 | N | bars | reversal organ | 없음 | |
| H | `weapons/*/manifest.py` | 무기별 lookback | A5 `a5_lookback_bars_15m` 30(:93) · A6 `_LOOKBACK_15M` 50/`_LOOKBACK_1H` max(50,150)/`_LOOKBACK_4H` max(50,150)(:52-54), `a6_bounce_lookback_bars` 10(:179) · BM1 `bm1_m15_history` 100(:71) · BM2 45/20/20(:87,90,92) · BM3 `bm3_lookback_bars_5m` 40(:95) · C1/C2 `pattern_formation_lookback` 45, `prior_*trend_lookback` 12, `pattern_apex_max_horizon_bars` 45(C1:69,72,92/C2:65,70,88), C2 `c2_flag_pole_bars` 8/`c2_flag_bars` 6(:80-81) · L1 `fvg_lookback` 8(+offset 4, :43) · L3 `trendline_lookback` 40/`trendline_volume_lookback` 20(:51,59) · L4 `scalp3m_lookback_bars` 26(:50) · RF1 30(:85) · RF3 30(:133) · RF4 50/52(:108-109) · RF6 50/52(:103-104) · R `gex_lookback_15m` 30(:109) | Y(각 TF 고정) | bars | `strategy/requirements.py:25-36 effective_candle_bars` → `scan.py:520-525` fetch | **YES** frame_id | 무기 횡단 지평 정책 없음 |
| H | `weapons/*/blueprint.py` | `_RETEST_BARS`/`_MAX_HOLDING_BARS` | retest 3(RF1:41,RF3:53,RF4:44,RF6:44,BM2:55,R `__init__:24`)·4(A5:61,BM3:56)·5(A6:85); holding 6(BM2:56)·8(A5:62,A6:86,RF1:42,RF3:54,RF4:45,RF6:45)·12(BM3:57) | Y | bars | 도면 patience/무효화 | blueprint payload | A6:85 는 초, BM3:57 은 분으로 근거 — 무기별 지평 추론 존재 |
| H | `weapons/*/detectors.py` | `_TIMEFRAME_TTL_BARS`/`*_detection_ttl_bars` | 2(RF1:72,RF3:103,RF4:94,RF6:77,R:126); 2.0~5.0(RF1:100,RF3:151,RF4:127,RF6:121,R:124,BM2:104,BM3:105,A5:104,A6:210) | Y | bars | detection TTL | opinion payload | |
| H | `weapons/B_breakout_day/detectors.py:38,41,44` | `_RETEST_SCAN_BARS`/`_MINIMUM_BARS`/`_VOLUME_BASELINE_BARS` | 6/29/20 | Y(M15) | bars | B + manifest:52 | frame_id | |
| H | `weapons/BM1/manifest.py:85,88` | `bm1_volume_baseline_bars`/`bm1_origin_bars` | 20/3 | Y(M15) | bars | BM1 | — | |
| H | `scripts/ops/desk_data.py:3736` | `lookback = TREND_ATR_PERIOD` | 14 | N | bars | `_chart_drawings` 회귀선(라벨 :3758) | 표시 | **대표님 지적 표시측**(엔진 상수 import :56-64 = 이중 결박) |
| H | `scripts/ops/desk_data.py:6405` | `_CVD_BARS` | 24 | N(1h) | bars | spot/perp CVD 축 | 표시 | |
| H | `scripts/ops/desk_data.py:4436` | `_KL_1H_LIMIT` | 720(=30d) | Y | bars | TOD vol 프로파일 | 표시 | |
| P | `observe/indicators.py:32-33` | `WILDER_WARMUP_PERIODS`/`INDICATOR_WARMUP_CONTRACT_VERSION` | 10/"wilder10p-supertrend10p-v1" | N | ×period | `wilder_lookback`(:43-52)·`wilder_adx_lookback`(:55-64) | replay run id 결합(research.md:495-496) | |
| P | `observe/indicators.py:484-485` | `DEFAULT_EMA_STACK_PERIODS`/`EMA_WARMUP_FACTOR` | (9,20,21,50)/3 | N | period | `builder.py:287-291` 전 TF | evidence digest | |
| P | `observe/conditions.py:294-295` | `_ADX_PERIOD`/`_ATR_PERIOD` | 14/14 | N | period | O5 | frame_id | |
| P | `observe/cascade.py:41` | `CASCADE_ATR15_PERIOD` | 14 | Y | period | cascade | — | |
| P | `observe/market_view.py:237-238` | `STRUCTURE_EMA_FAST/_SLOW` | 20/50 | N | period | `resolve_bias` H4 | evidence | |
| P | `levels/config.py:43` | `swing_atr_period` | 14 | N | period | swing ATR | LevelBook | |
| P | `manage/evidence.py:111-115` | adx/atr/ema_fast/ema_slow | 14/14/9/21 | N(H1) | period | conviction | 없음 | |
| P | `scenario/materializer.py:51` | `_CHARTER_ATR_PERIOD` | 14 | N | period | charter ATR | scenario payload | |
| P | `strategy/pattern_primitives.py:341-359,666` | `supertrend_lookback`(10×)/`_APPROACH_RSI_PERIOD` | 10×/14 | N | ×period/period | BM3/approach | — | |
| P | `weapons/*/manifest.py` | 관례 기간 | atr 14(A5:95,111·A6:153·BM1:89·BM2:100·L2:49·L3:52·L4:56·R:110·RF1:87,107·RF3:143·RF4:120·RF6:114·C1:71·C2:67) · rsi 14(A6:154,BM2:94,L4:53,RF1:89,RF4:117,RF6:111) · adx 14(BM1:83,C2:68,RF1:102,RF4:111,RF6:109) · stoch 14(BM1:78) · bb 20(BM2:88,L4:51) · keltner 20(RF1 manifest:29) · rf4 ema 20(:113) · bm3 st 10/vol 10/chop atr 14(:96,98,103) · A6 EMA 20/20(:48-49) · RF4 EMA slow 50(:44) | Y | period | detectors | fetch→frame_id | M3~H4 동일 14 |
| P | `weapons/L1/blueprint.py:43`, `weapons/B/blueprint.py:71` | `_ATR_PERIOD` | 14 | Y | period | 도면 | payload | |
| P | `scripts/ops/desk_data.py:4545-4570,6303-6308,6365` | `_rsi14`/일목 9·26·52·26·78/`_DONCHIAN_WINDOW` 20 | | N | period | 표시 | 표시 | :4956-4958 무기 창 상이로 pass/block 판정 거부 |
| S | `observe/indicators.py:657,895` · `conditions.py:297` · `level_regime.py:63`(일수) · `macro_relation.py:29` · `binance_rest.py:197` · `flow_reader.py:69,79,84` · `desk_data.py:6477` | `*_MIN_SAMPLES`/`_VOL_MIN_SAMPLE`/`_DIVERGENCE_MIN_SAMPLES`/`*_min_samples`/`_TOD_MIN_BUCKET_SAMPLES` | 전부 20 | N | samples | z/percentile | 없음 | 11행 중 10행이 20(`binance_rest.py:197` 인용) |
| S | `binance_streams.py:239` · `learn/paired_block.py:71` | `_DEPTH_MIN_BUFFERED_EVENTS`/`DEFAULT_RESAMPLES` | 2/10000 | N | events/resamples | | 없음 | |
| F | `observe/capture.py:110-111` | `CLOSED_BAR_FETCH_MARGIN`/`O5_H1_MIN_HISTORY_BARS` | 5/495 | N/Y(H1) | bars | `scan.py:566,539-541` | **YES** frame_id | 495+5=500 = weight-2 tier 상한 |
| F | `observe/market_view.py:263` | `MARKET_VIEW_H4_MIN_HISTORY_BARS` | ema_lookback(50)=150 | Y(H4) | bars | `scan.py:561-563` | **YES** | |
| F | `app/scan.py:502-569` | `_derive_fetch_limits`(M1 3 `:546`, M3 140 `:549-551`, M15 140 `:552-554`) | 라이브 맵 `1m=8,3m=146,5m=145,15m=146,1h=269,4h=155` | **Y** | bars | `scan.py:742,1224` → capture | **YES** frame_id(`builder.py:189-205`) | 단일 엔진측 생산자 |
| F | `levels/book.py:42-51` | `LEVEL_BOOK_STRUCTURAL_WINDOW_BARS` | M1 8/M3 31/M5 45/M15 105/H1 269/H4 155 | **Y** | bars | `_structural_window`(:54-57) → VPVR/swing/round/naked-POC | **YES** LevelBook + `_level_id`(:68-71) | 엔진 유일 per-TF 표; 시간 환산 8분~25.8일로 불균일 |
| F | `binance_rest.py:180,186-187,88` | `_DIVERGENCE_HISTORY_LIMIT`/`_KLINES_RANGE_PAGE_LIMIT`/`_KLINES_RANGE_MAX_PAGES`/`AGG_TRADES_MAX_LIMIT` | 288/1000/5/1000 | N | rows/pages | | 없음 | range 최대 5,000봉 |
| F | `binance_streams.py:242,229` · `binance_ws.py:64` · `orderbook.py:20` · `orderbook_imbalance.py:34,12` · `models.py:398-399` | `_CLOSED_BAR_HISTORY` 8/`DEPTH_SNAPSHOT_LIMIT` 1000/`_BUCKET_HISTORY_MINUTES` 30/`MAX_BUFFERED_DEPTH_EVENTS` 2000/`OBI_DEPTH_LIMIT` 500·`OBI_WINDOW_BPS` 10/`FORCE_ORDER_SNAPSHOT_LIMIT` 128·raw 16384 | | N | | | OBI→frame_id(`builder.py:242-267`) | |
| F | `app/exit_execution.py:132` · `app/watch.py:71` · `effect_store.py:102` · `decision_journal.py:72` · `levels/profile.py:68` | backfill 1000/1000 · scan 5000/64 · cache 256 | | N | rows | | 없음 | |
| F | `replay/dataset.py:241-248,189-190,222-231` | `DEFAULT_KLINE_INTERVALS`(6 TF, `_derive_fetch_limits(assemble_weapons())` 유도 :234-240)/`REQUIRED_ARCHIVE_SERIES`/`ARCHIVE_DAILY_KLINE_INTERVALS`(8 TF, 30m·1d 포함) | | **Y** | TF set | driver | **YES** dataset identity·run 거부 | 엔진 TF 추가 = 데이터셋 필요 |
| F | `replay/loader.py:183-197` | `_LRU_LOOKBACK_BARS`/`_LRU_SPARE_PARTITIONS`/`_INTERVAL_MINUTES` | 1000/2/map | **Y** | | LRU | 없음 | **per-TF 파생 선례** |
| F | `replay/transport.py:213,216,237` · `replay/book_model.py:65` | depth 500/klines 500/ratio 30/levels 10 | | N | rows | | 없음 | |
| F | `scripts/ops/desk_data.py:3458,3466,4435-4437,3459-3461,4573,7656-7658,8177` | `_CHART_TFS`(1m 360/3m 360/5m 480/15m 480/1h 600/4h 480)/`_LIVE_LEVEL_LIMITS`(120/120/120/120/500/180)/`_KL_1D_LIMIT` 140·`_KL_1H_LIMIT` 720·`_KL_1H_SPOT_LIMIT` 26/`_INTERVAL_MS`·TTL 12s/`_TF_MINUTES`/LLM 20·24·12/depth 50 | | Y | bars·ms·s | 표시 | 표시 | `_LIVE_LEVEL_LIMITS` ≠ LevelBook suffix(주석과 불일치) |
| F | `desk/shell.html:3766,3768` · `charts.js:514,527` | `WATCH_VISIBLE_BARS` 150/`CANVAS_WATCH_BARS` 240/slice | | N | bars | 표시 | 표시 | |
| K | `levels/config.py:39` · `manage/evidence.py:117` | `swing_pivot_k` | 2/2 | N | bars/side | swing; desk `desk_data.py:3762` | **YES** LevelBook | 소유자 2곳 |
| K | `levels/config.py:18,30-33,45-46` | `profile_bins` 240/`min_structure_separation_fraction` 0.0010/`value_area_fraction` 0.70/`hvn_mean_factor` 1.0/`peak_separation_fraction` 0.05/`minimum_candles` 10/`naked_poc_max_age_sessions` 10 | | N | | VPVR/naked POC | **YES** LevelBook | 0.05 근거 미확인(`profile.py:203`) |
| K | `levels/round_grid.py:63-64` · `weapons/R/manifest.py:111` · `desk_data.py:3648-3652` · `manage/charter.py:136,140` | round 10/100 · gex swing 5 · extend 5/touch 0.15 ATR/min span 3/linear · ADD 0.5 ATR/0.5 R | | N | | | | 시간 아님 |

## 시간 인식 선례(정책이 재사용할 것)
1. `manage/charter.py:141-147,978-994` 20봉 → `20×thesis_tf_seconds` 환산 helper. 2. `app/flow_reader.py:56-94` 전 창이 `*_sec`, `__post_init__` 검증(:99-136), retention 파생(:138-144). 3. `signal_baseline_window_hours` 시간 dial(`infra/config.py:191,395`). 4. `learn/exit_review.py:247` 초 단위 + `attribution.py:77-78` style-aware horizon 명시. 5. `levels/query.py:100-109 timeframe_rank_seconds` / `observe/models.timeframe_seconds`(`manage/barrier_facts.py:176` 사용). 6. `replay/loader.py:186-197 _lru_capacity` bars↔TF분↔일 환산. 7. per-TF 표 4개(`levels/book.py:42-51`, `desk_data.py:3458,3466,4573`). 8. 달력 근거 주석 2곳(`conditions.py:308-311`, `capture.py:98-109`).

## 집계
| class | 표 행 | 비고 |
|---|---|---|
| H | 35행(무기별 전개 시 ~95 상수) | TF 파생은 2곳(`charter._SIGNAL_WINDOW_BARS`, `*_sec/_hours` 계열)뿐 |
| P | 15행(~55 상수) | warm-up 배수 중앙화: Wilder 10×(`indicators.py:32`)·Supertrend 10×(`pattern_primitives.py:341`)·EMA 3×(`indicators.py:485`) |
| S | 11 | 10/11 이 20 |
| F | 31 | per-TF 표 4개, 엔진 생산자 = `_derive_fetch_limits` |
| K | 8 | `swing_pivot_k=2` 소유자 2곳 |

## 정체성 영향(H 이동 시)
- `frame_id`(`builder.py:181-205→269-272`) = TF 별 전체 종결 봉 목록 해시 → fetch map 변경 = 전 프레임 재키잉.
- evidence digest(`market_view.py:150-154`) = `{"bars":[...],"facts":asdict(TrendFacts)}` — `slope_lookback` 포함 → `TREND_ATR_PERIOD` 또는 창 변경 = 전 `MarketEvidenceItem.ref_id`·`MarketEvidenceState.digest` 변경.
- 시나리오 episode(`materializer.py:60-67→145-146`) = M15 price_structure ref_ids 해시 → 15m 창·slope lookback 변경 = 라이브 시나리오 전부 새 episode key(확인된 체인).
- LevelBook(`book.py:54-57,68-71`) 표 변경 = 레벨 id 이동(SL/TP 앵커·manage 구조 읽기 소비).
- replay(`dataset.py:234-248,189-190`) 요구 세트 = fetch map 유도 → 창·TF 변경 시 기존 데이터셋 run 거부.
- `INDICATOR_WARMUP_CONTRACT_VERSION`(`indicators.py:33`) 이 replay run id 에 결합 → warm-up 정책 변경 시 bump.

## 미발견(검사 범위 내)
지평→봉 변환(`horizon_seconds / timeframe_seconds`) 모듈 없음(검색어 horizon/HORIZON/_BARS/lookback/timeframe_seconds/timeframe_rank_seconds). 등록 dial 은 3개뿐(`manage.min_bars_before_breakeven`, `manage.add_confirm_window_bars`, `manage.signal_baseline_window_hours`). `crypto_reader.py`·`learn/{calibration,effective_n,excursion_stats,trials}`·`entry/*`·`risk/*` 에 창 상수 미발견(부재 단정 아님).
