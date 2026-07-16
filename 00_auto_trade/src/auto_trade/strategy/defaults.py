"""Initial active strategy roster; strategy state is the only feature inclusion switch."""

from __future__ import annotations

from auto_trade.observe.models import MarketRegime, Timeframe
from auto_trade.strategy.models import EvidenceGroup
from auto_trade.strategy.registry import StrategyRegistry
from auto_trade.strategy.spec import CandleRequirement, GapPolicy, StrategySpec, StrategyState


def build_default_strategy_registry() -> StrategyRegistry:
    specs = (
        StrategySpec(
            strategy_id="A_pullback_swing",
            label="Trend pullback swing",
            family="trend_pullback",
            style="swing",
            detector_ids=("pullback_structure", "trend_continuation_quality"),
            blueprint_id="A_PULLBACK_SWING_V1",
            required_evidence=frozenset(
                {EvidenceGroup.STRUCTURE, EvidenceGroup.TREND_MOMENTUM}
            ),
            state=StrategyState.ACTIVE,
            allowed_regimes=frozenset({MarketRegime.TREND}),
            candle_requirements=(
                CandleRequirement(Timeframe.M15, 3, 900.0, GapPolicy.REJECT),
                CandleRequirement(Timeframe.H1, 50, 3600.0, GapPolicy.REJECT),
            ),
            parameters={
                "minimum_structure_quality": 0.60,
                "pullback_level_tolerance_fraction": 0.003,
                "trend_fast_ema": 20.0,
                "trend_slow_ema": 50.0,
                "max_frame_age_seconds": 900.0,
            },
        ),
        StrategySpec(
            strategy_id="B_breakout_day",
            label="Accepted breakout retest",
            family="breakout",
            style="day",
            detector_ids=("breakout_acceptance", "breakout_flow_quality"),
            blueprint_id="B_BREAKOUT_DAY_V1",
            required_evidence=frozenset(
                {EvidenceGroup.STRUCTURE, EvidenceGroup.VOLUME_FLOW}
            ),
            state=StrategyState.ACTIVE,
            allowed_regimes=frozenset({MarketRegime.TREND, MarketRegime.TRANSITION}),
            candle_requirements=(
                CandleRequirement(Timeframe.M15, 23, 900.0, GapPolicy.REJECT),
            ),
            parameters={
                "minimum_acceptance_quality": 0.65,
                "breakout_retest_tolerance_fraction": 0.003,
                "breakout_max_close_extension_fraction": 0.02,
                "breakout_volume_ratio": 1.5,
                "max_frame_age_seconds": 900.0,
            },
        ),
        StrategySpec(
            strategy_id="S_sweep_reversal_swing",
            label="Range liquidity sweep reversal",
            family="liquidity_reversal",
            style="swing",
            detector_ids=("range_edge_sweep", "sweep_reclaim_quality"),
            blueprint_id="S_SWEEP_REVERSAL_SWING_V1",
            required_evidence=frozenset(
                {EvidenceGroup.STRUCTURE, EvidenceGroup.EXECUTION_LIQUIDITY}
            ),
            state=StrategyState.ACTIVE,
            allowed_regimes=frozenset({MarketRegime.RANGE, MarketRegime.TRANSITION}),
            candle_requirements=(
                CandleRequirement(Timeframe.M15, 22, 900.0, GapPolicy.REJECT),
            ),
            parameters={
                "minimum_reclaim_quality": 0.65,
                "sweep_min_depth_fraction": 0.001,
                "sweep_max_depth_fraction": 0.04,
                "sweep_volume_ratio": 1.5,
                "sweep_min_rejection_wick_ratio": 0.45,
                "max_frame_age_seconds": 900.0,
            },
        ),
        StrategySpec(
            strategy_id="L1_fvg_reclaim_day",
            label="Closed-candle FVG reclaim",
            family="level",
            style="day",
            detector_ids=("fvg_reclaim_structure",),
            blueprint_id="L1_FVG_RECLAIM_DAY_V1",
            required_evidence=frozenset({EvidenceGroup.STRUCTURE}),
            state=StrategyState.ACTIVE,
            allowed_regimes=frozenset({MarketRegime.TREND, MarketRegime.TRANSITION}),
            candle_requirements=(
                CandleRequirement(
                    Timeframe.M15,
                    7,
                    900.0,
                    GapPolicy.REJECT,
                    lookback_parameter="fvg_lookback",
                    lookback_offset=4,
                ),
            ),
            parameters={
                "fvg_lookback": 8.0,
                "fvg_reliability": 0.72,
                "fvg_anchor_expiry_seconds": 14400.0,
                "max_frame_age_seconds": 900.0,
            },
        ),
        StrategySpec(
            strategy_id="L3_trendline_bounce_day",
            label="Projected trendline bounce and retest",
            family="level",
            style="day",
            detector_ids=("trendline_bounce_structure",),
            blueprint_id="L3_TRENDLINE_BOUNCE_DAY_V1",
            required_evidence=frozenset({EvidenceGroup.STRUCTURE}),
            state=StrategyState.ACTIVE,
            allowed_regimes=frozenset({MarketRegime.TREND, MarketRegime.TRANSITION}),
            candle_requirements=(
                CandleRequirement(
                    Timeframe.M15,
                    30,
                    900.0,
                    GapPolicy.REJECT,
                    lookback_parameter="trendline_lookback",
                    lookback_offset=1,
                ),
            ),
            parameters={
                "trendline_lookback": 40.0,
                "trendline_atr_period": 14.0,
                "trendline_swing_width": 3.0,
                "trendline_minimum_touches": 3.0,
                "trendline_slope_steps": 41.0,
                "trendline_fit_tolerance_atr": 0.5,
                "trendline_touch_tolerance_atr": 0.1,
                "trendline_reclaim_margin_atr": 0.25,
                "trendline_volume_lookback": 20.0,
                "trendline_volume_ratio": 1.2,
                "trendline_reliability": 0.60,
                "trendline_anchor_expiry_seconds": 14400.0,
                "max_frame_age_seconds": 900.0,
            },
        ),
        StrategySpec(
            strategy_id="L2_naked_poc_magnet_scalp",
            label="Untouched UTC-session POC magnet",
            family="level",
            style="scalp",
            detector_ids=("naked_poc_magnet_reversal",),
            blueprint_id="L2_NAKED_POC_MAGNET_SCALP_V1",
            required_evidence=frozenset({EvidenceGroup.STRUCTURE}),
            state=StrategyState.ACTIVE,
            allowed_regimes=frozenset({MarketRegime.RANGE, MarketRegime.TRANSITION}),
            candle_requirements=(
                CandleRequirement(Timeframe.H1, 264, 3600.0, GapPolicy.REJECT),
                CandleRequirement(Timeframe.M15, 15, 900.0, GapPolicy.REJECT),
            ),
            parameters={
                "npoc_atr_period": 14.0,
                "npoc_min_distance_atr": 0.30,
                "npoc_max_distance_atr": 1.50,
                "npoc_min_reversal_wick_ratio": 0.35,
                "npoc_reliability": 0.55,
                "max_frame_age_seconds": 900.0,
            },
        ),
        StrategySpec(
            strategy_id="L4_scalp3m_mr_scalp",
            label="Native 3m closed-rejection mean reversion",
            family="level",
            style="scalp",
            detector_ids=("scalp3m_closed_band_rejection",),
            blueprint_id="L4_SCALP3M_MR_SCALP_V1",
            required_evidence=frozenset({EvidenceGroup.STRUCTURE}),
            state=StrategyState.ACTIVE,
            allowed_regimes=frozenset({MarketRegime.RANGE}),
            candle_requirements=(
                CandleRequirement(
                    Timeframe.M3,
                    26,
                    180.0,
                    GapPolicy.REJECT,
                    lookback_parameter="scalp3m_lookback_bars",
                ),
            ),
            parameters={
                "scalp3m_lookback_bars": 26.0,
                "scalp3m_bb_period": 20.0,
                "scalp3m_bb_std": 2.0,
                "scalp3m_rsi_period": 14.0,
                "scalp3m_rsi_low": 30.0,
                "scalp3m_rsi_high": 70.0,
                "scalp3m_atr_period": 14.0,
                "scalp3m_min_wick_ratio": 0.30,
                "scalp3m_max_trigger_range_atr": 2.5,
                "scalp3m_max_directional_run": 5.0,
                "scalp3m_stop_buffer_atr": 0.15,
                "scalp3m_reliability": 0.55,
                "max_frame_age_seconds": 180.0,
            },
        ),
        StrategySpec(
            strategy_id="BM1_momentum_burst_scalp",
            label="Controlled M15 momentum impulse",
            family="momentum",
            style="scalp",
            detector_ids=("bm1_m15_trend_momentum", "bm1_m15_volume_flow"),
            blueprint_id="BM1_MOMENTUM_BURST_SCALP_V1",
            required_evidence=frozenset(
                {EvidenceGroup.TREND_MOMENTUM, EvidenceGroup.VOLUME_FLOW}
            ),
            state=StrategyState.ACTIVE,
            allowed_regimes=frozenset({MarketRegime.TREND}),
            candle_requirements=(
                CandleRequirement(
                    Timeframe.M15,
                    100,
                    900.0,
                    GapPolicy.REJECT,
                    lookback_parameter="bm1_m15_history",
                ),
                CandleRequirement(
                    Timeframe.H1,
                    60,
                    3600.0,
                    GapPolicy.REJECT,
                    lookback_parameter="bm1_h1_history",
                ),
            ),
            parameters={
                "bm1_m15_history": 100.0,
                "bm1_h1_history": 60.0,
                "bm1_h1_ema_fast": 20.0,
                "bm1_h1_ema_slow": 50.0,
                "bm1_macd_fast": 12.0,
                "bm1_macd_slow": 26.0,
                "bm1_macd_signal": 9.0,
                "bm1_stoch_period": 14.0,
                "bm1_stoch_smooth_k": 3.0,
                "bm1_stoch_smooth_d": 3.0,
                "bm1_stoch_low": 20.0,
                "bm1_stoch_high": 80.0,
                "bm1_adx_period": 14.0,
                "bm1_adx_minimum": 20.0,
                "bm1_volume_baseline_bars": 20.0,
                "bm1_rvol_minimum": 2.0,
                "bm1_rvol_maximum": 5.0,
                "bm1_origin_bars": 3.0,
                "bm1_atr_period": 14.0,
                "bm1_min_trigger_range_atr": 1.0,
                "bm1_max_trigger_range_atr": 3.5,
                "bm1_min_body_ratio": 0.60,
                "bm1_max_counter_wick_ratio": 0.25,
                "bm1_stop_buffer_atr": 0.25,
                "bm1_reliability": 0.60,
                "bm1_ttl_seconds": 1800.0,
                "max_frame_age_seconds": 900.0,
            },
        ),
    )
    blueprint_ids = frozenset(spec.blueprint_id for spec in specs)
    return StrategyRegistry(specs=specs, blueprint_ids=blueprint_ids, revision=1)


__all__ = ["build_default_strategy_registry"]
