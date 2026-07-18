# Strategy roster audit - 2026-07-16

## Scope and count

Read-only audit of all family roster.py files, trade/strategy/strategies.py,
trade/strategy/registry.py, referenced engines, and registry tests. No bot,
market client, network, or order path was run.

StrategySpec.engines is the logical-name set (strategies.py:96-110), and
families.all_family_strategies merges every family with duplicate-ID rejection
(families/__init__.py:14-40). A read-only runtime count returned:
declared=33, ACTIVE=32, ACTIVE/non-catchall=31. The requested exact 33 is
therefore the full declared roster: it includes R_research (active catchall)
and Z_counter_extreme_fade (maintenance-disabled).

No current engine declares the optional data_requirements contract
(registry.py:415-431). The last column is consequently only direct evaluator
reads and visible timeframe guards, not a claimed complete input schema.

## Exact 33-strategy inventory

|#|strategy_id; style; roster evidence|legacy logical engines|implementation evidence|verified direct facts / TFs|
|---:|---|---|---|---|
|1|A_pullback_swing; swing; A_trend/roster.py:18-26|FibonacciPullback; SupportDipLong; TrendPullback; VWAPReclaim|fibonacci_pullback_signal.py:41; support_dip_long_signal.py:163; trend_pullback.py:116; vwap_reclaim_signal.py:46|Fibo 15m+1h (fibonacci:44-88); SupportDip 15m+1h and 1d read (support:166-240); Trend 15m+1h plus funding, 4h/1d conditional (trend:133-243); VWAP 15m+1h (vwap:49-104).|
|2|A2_cvd_divergence_swing; swing; A_trend/roster.py:27-34|CVDDivergence|cvd_divergence_signal.py:50|15m+1h guarded; CVD is candle-derived (67-125).|
|3|A3_elliott_wave3_swing; swing; A_trend/roster.py:35-42|ElliottWave|elliott_wave_signal.py:51|15m+1h guarded (54-125).|
|4|A4_mtf_confluence_swing; swing; A_trend/roster.py:43-50|MTFConfluenceSwing|multi_tf/mtf_confluence_swing.py:69|1h+4h guarded; relative_strength and sector_strength read (137-240).|
|5|A5_htf_day_pullback; day; A_trend/roster.py:51-58|Day15m|multi_tf/day_15m_signal.py:56|15m+1h guarded (75-141).|
|6|A6_breakdown_short_swing; swing; A_trend/roster.py:59-66|Breakdown|breakdown_signal.py:83|funding plus 15m+1h guarded; 4h/1d conditional (96-239).|
|7|B_breakout_day; day; B_breakout/roster.py:16-31|DonchianVolumeBreakout; SessionRangeBreakout; RangeBreakout; AscendingTriangle; SymmetricalTriangle; BullFlag; FallingWedge; CupAndHandle; DoubleBottom; InverseHeadAndShoulders|Set source scenario/zone_scenario.py:225-232. Classes: donchian_volume_breakout_signal.py:92; session_range_breakout_signal.py:141; chart_patterns/{breakout_patterns.py:19,76; triangle.py:64,126; wedge_cup.py:60,99; double_pattern.py:24; head_shoulders.py:75}.|Donchian/Session read 15m+1h. Eight chart engines inherit default 15m evaluator (chart_patterns/base.py:48-68); no subclass TF override was found in the inspected five chart files.|
|8|S_sweep_reversal_swing; swing; S_sweep/roster.py:16-26|WyckoffSpring; WyckoffUTAD; HTFSwingFailure|Set strategies.py:117-122; wyckoff_spring_signal.py:83; wyckoff_utad_signal.py:77; htf_swing_failure_signal.py:65|Spring/UTAD 15m; HTF failure 4h+15m (htf:14,76-118).|
|9|S_sweep_reversal_scalp; scalp; S_sweep/roster.py:27-37|LiquidationRecover; Tier1LiquidationReentry|liquidation_recover.py:58; tier1_liquidation_reentry.py:140|LiquidationRecover reads signed liquidation_usdt plus 15m (liquidation:8-22,64-82). Tier1 reentry is event-based: symbol, price, qty, side, ts, notional (tier1:110-140,231-257).|
|10|C1_topping_reversal_swing; swing; C_chart/roster.py:18-24|DoubleTop; HeadAndShoulders; RisingWedge|chart_patterns/double_pattern.py:69; head_shoulders.py:25; wedge_cup.py:21; base.py:48-68|Default 15m chart-candle series and symbol.|
|11|C2_bear_continuation_swing; swing; C_chart/roster.py:25-31|BearFlag; DescendingTriangle|chart_patterns/breakout_patterns.py:110; triangle.py:95; base.py:48-68|Default 15m chart-candle series and symbol.|
|12|L1_fvg_reclaim_day; day; L_level/roster.py:18-25|FVGSignal|fvg_signal.py:207-263; logical-name override registry.py:311-314,461-471|1h only when configured token is 1h; otherwise 15m (fvg:97-108,239-245). Also calls analyze_snapshot at 248; its full helper input surface is not asserted.|
|13|L3_trendline_bounce_day; day; L_level/roster.py:26-33|TrendlineBounce|trendline_bounce_signal.py:67|15m OHLCV/ATR (70-94).|
|14|L2_naked_poc_magnet_scalp; scalp; L_level/roster.py:34-41|NakedPOCRevisit|naked_poc_revisit_signal.py:74|1h+15m guarded; vol_state read (77-122).|
|15|L4_scalp3m_mr_scalp; scalp; L_level/roster.py:42-49|Scalp3m|multi_tf/scalp_3m_signal.py:56|Native 3m preferred, 15m fallback (81-95); invokes analyze_snapshot (97).|
|16|BM1_momentum_burst_scalp; scalp; BM_momentum/roster.py:18-24|MomentumBurst|momentum_burst_signal.py:45|15m+1h guards; 15m OHLCV/ATR/volume (48-126).|
|17|BM2_vol_contraction_scalp; scalp; BM_momentum/roster.py:25-31|VolatilityContraction|volatility_contraction.py:110|15m+1h guards; 15m OHLCV/ATR/volume (113-156).|
|18|BM3_day5m_transition_day; day; BM_momentum/roster.py:32-38|Day5m|multi_tf/day_5m_signal.py:156|Native 5m preferred, 15m fallback; 1h HTF read (189-228).|
|19|BM4_funding_flow_scalp; scalp; BM_momentum/roster.py:39-46|FundingFlow|funding_flow.py:47|funding_rate, open_interest_change_pct, 15m+1h (58-104).|
|20|BM5_crowded_squeeze_scalp; scalp; BM_momentum/roster.py:47-54|CrowdedSqueeze|crowded_squeeze_signal.py:71|Reads funding, long_short_ratio, open_interest_change_pct, 15m; no formal mandatory/optional declaration.|
|21|BM6_liquidity_gap_scalp; scalp; BM_momentum/roster.py:55-62|LiquidityGap|liquidity_gap_signal.py:79|orderbook read (107-186); module documents 100ms book timing (22-24).|
|22|BM7_1m_momentum_scalp; scalp; BM_momentum/roster.py:63-70|Scalp1m; Scalp1mAlma|multi_tf/scalp_1m_signal.py:66; multi_tf/scalp_1m_alma_signal.py:87|Both prefer 1m, fall back to 15m, and read 1h (scalp1m:86-133; alma:115-166).|
|23|RF1_band_fade_scalp; scalp; RF_fade/roster.py:18-25|KeltnerRSI; VWAPBandReversion|keltner_rsi_signal.py:79; vwap_band_reversion_signal.py:75|Keltner uses 5m then 15m fallback (105-109). VWAPBand reads 15m; both have analyze_snapshot paths, so no wider fact set is inferred.|
|24|RF2_basis_cvd_fade_scalp; scalp; RF_fade/roster.py:26-33|BasisExtremeFade; SpotPerpCVD|basis_extreme_fade_signal.py:72; spot_perp_cvd_signal.py:74|Basis: 15m, basis_pct, OI change (75-116). Spot/perp: 15m, vol_state, public spot/perp taker bars (77-98).|
|25|RF3_crowd_fade_scalp; scalp; RF_fade/roster.py:34-41|CrowdFade|crowd_fade_signal.py:78|15m; long/short, top-trader, taker ratios; vol_state (81-120).|
|26|RF4_funding_fade_scalp; scalp; RF_fade/roster.py:42-49|FundingContrarian|funding_contrarian_signal.py:48|funding_rate plus 15m+1h (51-98).|
|27|RF5_micro_fade_scalp; scalp; RF_fade/roster.py:50-57|Tier1FundingCliff; Tier1OBIExtreme|WS set registry.py:449-458; tier1_funding_cliff.py:78; tier1_obi_extreme.py:95|Event engines: funding event requires symbol/mark/funding/next-funding-ts/ts (tier1 funding:68-120); OBI requires depth symbol/mid/obi/ts plus recent trade-flow sample (tier1 obi:71-149).|
|28|RF6_lsr_flat_funding_scalp; scalp; RF_fade/roster.py:58-65|LongShortRatioFlatFunding|long_short_ratio_signal.py:156|Flat-funding gate then LongShortRatioExtreme delegate (163-185), which reads LSR + 15m+1h (45-83).|
|29|R_range_scalp; scalp; R_research/roster.py:18-25|RangeBundle|range_bundle_signal.py:180|Direct 15m+funding (203-214,336-347); evaluates eight child engines (192-200,239-260), so effective facts are their union.|
|30|R_gex_reversal_scalp; scalp; R_research/roster.py:26-34|GEXReversal|gex_reversal_signal.py:93|15m read at entry (96-101); provider-derived GEX is implementation-local, not a cited snapshot field.|
|31|R_research; scalp; R_research/roster.py:35-44|none; catchall|No engine implementation: engines=frozenset and is_catchall=True (35-44).|No producer facts declared. Catchall semantics strategies.py:312-318; scout-only test tests/test_strategy_registry.py:57-62.|
|32|Z_counter_extreme_fade; scalp; Z_extreme/roster.py:18-25|FearGreedExtreme; LongShortRatioExtreme; MaxPainPin|fear_greed_signal.py:41; long_short_ratio_signal.py:45; max_pain_pin_signal.py:66|Fear/Greed index + 15m+1h; LSR + 15m+1h (long_short:45-83); MaxPain 15m+vol_state. State is DISABLED_MAINTENANCE.|
|33|SW1_albrooks_2nd_entry_day; day; SW_second_entry/roster.py:18-25|AlBrooks2ndEntry|al_brooks_second_entry_signal.py:59|15m candles/timestamp with stateful stop-out/re-entry tracking (97-133,227).|

## Registry integrity and ambiguous mappings

1. Every roster engine set is tested as a subset of live_engine_logical_names
   (tests/test_strategy_registry.py:13-18). The latter is the 57-class main plus
   WS union (registry.py:449-480; tests/test_engine_roster.py:21-28).
2. FVG spelling split: display metadata maps FVGSignalEngine to FVG
   (registry.py:62), while the logical-name override returns FVGSignal
   (registry.py:311-314,461-471), matching row 12.
3. Volatility spelling split: display metadata is Volatility (registry.py:52),
   while suffix stripping yields roster name VolatilityContraction
   (registry.py:461-471), matching row 17.
4. ALMA capitalization split: display metadata is Scalp1mALMA (registry.py:70),
   while suffix stripping yields the row-22 spelling Scalp1mAlma.
5. Tier1 classes are WS/event engines (registry.py:446-458) with the distinct
   EventEngineProtocol.evaluate(event) interface (engines/base.py:31-39).
   Treating rows 9 or 27 as ordinary snapshot consumers would be false.
6. Row 32 deliberately has no active assignment; that behavior is tested at
   tests/test_strategy_registry.py:44-48. Row 31 is deliberately an engine-less
   R-fire receiver, not a missing mapping.

## Tests run

python3 -m pytest -q tests/test_engine_roster.py tests/test_strategy_registry.py
tests/test_sl_basis_registry.py tests/test_feature_ic_registry.py

All selected tests passed. They cover 57-engine roster, thesis/sl-basis coverage
(tests/test_engine_roster.py:21-75), B/S shared-set parity
(tests/test_strategy_registry.py:21-33), and maintenance/catchall routing
(44-72).

## Decision

Read-only audit complete. No code, roster, test, configuration, bot, network,
or order behavior changed; this report is the sole result artifact.

