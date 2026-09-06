"""Closed-M15 bearish-continuation detectors for the C2 short-only weapon."""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from datetime import timedelta
from typing import ClassVar, Sequence

from auto_trade.levels.models import LevelRole
from auto_trade.observe.models import (
    CandleBar,
    MarketOverlay,
    MarketRegime,
    Timeframe,
    gating_overlays,
)
from auto_trade.strategy.detector import DetectionContext, DetectorConfigurationError
from auto_trade.strategy.models import (
    AnchorBand,
    AnchorKind,
    EvidenceGroup,
    MicroAnchor,
    Side,
    SignalDetection,
)
from auto_trade.strategy.pattern_primitives import (
    PatternGeometry,
    PatternLineRole,
    PatternPivot,
    PatternPivotKind,
    fit_pattern_line,
    pattern_apex_index,
    pattern_config_fingerprint,
    right_confirmed_pivots,
    warmed_wilder_adx,
    warmed_wilder_atr,
    wilder_adx_lookback,
    wilder_lookback,
)
from auto_trade.strategy.primitives import (
    abstain,
    candles,
    detection,
    integer_parameter,
    parameter,
    usable,
)


_STRATEGY = "C2_bear_continuation_swing"

# Per-overlay declaration (was a blanket ``if overlays: return None``). The set is the FULL enum,
# so the gating behaviour for every currently-detectable overlay is byte-identical to the blanket
# form — this is a seam change, not a policy change. What it buys: the demotion funnel
# (``gating_overlays`` / ``OBSERVE_ONLY_OVERLAYS``) now applies here too, and the six unimplemented
# overlays become an EXPLICIT declaration rather than an implicit veto that would silently start
# rejecting this weapon the day their feeds are built, with nobody having reviewed whether a
# topping/continuation swing actually cares about, say, EVENT_WINDOW.
_BLOCKED_OVERLAYS = frozenset(MarketOverlay)
PATTERN_INVALIDITY = AnchorKind("pattern_invalidity")
_wilder_adx = warmed_wilder_adx


@dataclass(frozen=True)
class _Configuration:
    formation_lookback: int
    pivot_width: int
    atr_period: int
    adx_period: int
    adx_min: float
    prior_lookback: int
    prior_min_move_atr: float
    prior_directional_step_fraction: float
    neckline_tolerance_atr: float
    anchor_ttl_seconds: int
    detection_ttl_seconds: int
    reliability: float
    max_frame_age_seconds: float
    flag_pole_bars: int
    flag_bars: int
    flag_pole_min_atr: float
    flag_max_range_atr: float
    flag_parallel_tolerance_atr: float
    triangle_support_slope_atr: float
    triangle_resistance_slope_atr: float
    triangle_low_tolerance_atr: float
    apex_max_horizon_bars: int


_CONFIG_NAMES = (
    "pattern_formation_lookback",
    "pattern_pivot_width",
    "pattern_atr_period",
    "c2_adx_period",
    "c2_adx_min",
    "prior_downtrend_lookback",
    "prior_trend_min_move_atr",
    "prior_directional_step_fraction",
    "pattern_neckline_tolerance_atr",
    "pattern_anchor_ttl_seconds",
    "pattern_detection_ttl_seconds",
    "pattern_reliability",
    "max_frame_age_seconds",
    "c2_flag_pole_bars",
    "c2_flag_bars",
    "c2_flag_pole_min_atr",
    "c2_flag_max_range_atr",
    "c2_flag_parallel_tolerance_atr",
    "c2_triangle_support_slope_atr",
    "c2_triangle_resistance_slope_atr",
    "c2_triangle_low_tolerance_atr",
    "pattern_apex_max_horizon_bars",
)


def _configuration(context: DetectionContext) -> _Configuration:
    config = _Configuration(
        formation_lookback=integer_parameter(
            context, "pattern_formation_lookback", 45, lower=20, upper=200
        ),
        pivot_width=integer_parameter(
            context, "pattern_pivot_width", 3, lower=1, upper=10
        ),
        atr_period=integer_parameter(
            context, "pattern_atr_period", 14, lower=2, upper=100
        ),
        adx_period=integer_parameter(
            context, "c2_adx_period", 14, lower=2, upper=100
        ),
        adx_min=parameter(
            context, "c2_adx_min", 20.0, lower=0.0, upper=100.0
        ),
        prior_lookback=integer_parameter(
            context, "prior_downtrend_lookback", 12, lower=4, upper=100
        ),
        prior_min_move_atr=parameter(
            context,
            "prior_trend_min_move_atr",
            0.5,
            lower=0.0,
            upper=10.0,
            lower_inclusive=True,
        ),
        prior_directional_step_fraction=parameter(
            context,
            "prior_directional_step_fraction",
            0.60,
            lower=0.0,
            upper=1.0,
        ),
        neckline_tolerance_atr=parameter(
            context,
            "pattern_neckline_tolerance_atr",
            0.05,
            lower=0.0,
            upper=1.0,
        ),
        anchor_ttl_seconds=integer_parameter(
            context, "pattern_anchor_ttl_seconds", 4500, lower=4500, upper=21600
        ),
        detection_ttl_seconds=integer_parameter(
            context, "pattern_detection_ttl_seconds", 4500, lower=4500, upper=21600
        ),
        reliability=parameter(
            context, "pattern_reliability", 0.60, lower=0.0, upper=1.0
        ),
        max_frame_age_seconds=parameter(
            context, "max_frame_age_seconds", 900.0, lower=0.0, upper=3600.0
        ),
        flag_pole_bars=integer_parameter(
            context, "c2_flag_pole_bars", 8, lower=3, upper=50
        ),
        flag_bars=integer_parameter(
            context, "c2_flag_bars", 6, lower=3, upper=50
        ),
        flag_pole_min_atr=parameter(
            context, "c2_flag_pole_min_atr", 2.5, lower=0.0, upper=20.0
        ),
        flag_max_range_atr=parameter(
            context, "c2_flag_max_range_atr", 1.5, lower=0.0, upper=20.0
        ),
        flag_parallel_tolerance_atr=parameter(
            context,
            "c2_flag_parallel_tolerance_atr",
            0.10,
            lower=0.0,
            upper=2.0,
        ),
        triangle_support_slope_atr=parameter(
            context,
            "c2_triangle_support_slope_atr",
            0.05,
            lower=0.0,
            upper=2.0,
        ),
        triangle_resistance_slope_atr=parameter(
            context,
            "c2_triangle_resistance_slope_atr",
            0.05,
            lower=0.0,
            upper=2.0,
        ),
        triangle_low_tolerance_atr=parameter(
            context,
            "c2_triangle_low_tolerance_atr",
            0.20,
            lower=0.0,
            upper=5.0,
        ),
        apex_max_horizon_bars=integer_parameter(
            context, "pattern_apex_max_horizon_bars", 45, lower=1, upper=500
        ),
    )
    minimum = max(
        config.atr_period + 1,
        2 * config.adx_period + 1,
        config.flag_pole_bars + config.flag_bars + config.prior_lookback,
        2 * config.pivot_width + 3,
    )
    if config.formation_lookback < minimum:
        raise DetectorConfigurationError(
            "pattern formation lookback is shorter than dependent windows"
        )
    if config.anchor_ttl_seconds < config.detection_ttl_seconds:
        raise DetectorConfigurationError(
            "pattern anchor TTL cannot precede detection TTL"
        )
    return config


def _common(context: DetectionContext):
    if context.strategy.strategy_id != _STRATEGY:
        return None
    config = _configuration(context)
    if gating_overlays(context.snapshot.market_conditions.overlays, _BLOCKED_OVERLAYS):
        return abstain(context, "blocked_overlay")
    if not usable(
        context,
        regimes=frozenset({MarketRegime.TREND}),
        max_age_seconds=config.max_frame_age_seconds,
    ):
        return None
    analysis_bars = max(
        55,
        config.formation_lookback + 1,
        2 * config.adx_period + 2,
        config.atr_period + 2,
        config.flag_pole_bars + config.flag_bars + config.prior_lookback + 1,
    )
    indicator_bars = max(
        wilder_adx_lookback(config.adx_period) + 1,
        wilder_lookback(config.atr_period) + 1,
    )
    available = candles(context, Timeframe.M15, max(analysis_bars, indicator_bars))
    if available is None:
        return None
    series = available[-analysis_bars:]
    fit = tuple(series[:-1])
    atr = warmed_wilder_atr(available[:-1], config.atr_period)
    adx = _wilder_adx(available[:-1], config.adx_period)
    # one guard, three causes named apart: a zero-volatility ATR / degenerate ADX (indicator
    # unavailable — ``candles`` already guarantees both Wilder lookbacks) vs the ADX floor dial.
    if atr is None or adx is None or adx < config.adx_min:
        return abstain(
            context,
            "atr_unavailable"
            if atr is None
            else "adx_unavailable"
            if adx is None
            else "adx_below_min",
            margin=(
                adx / config.adx_min
                if atr is not None and adx is not None and config.adx_min > 0
                else None
            ),
        )
    fingerprint = pattern_config_fingerprint(context.strategy.parameters, _CONFIG_NAMES)
    return fit, series[-1], atr, adx, config, fingerprint


def _prior_downtrend(
    fit: Sequence[CandleBar],
    formation_start_index: int,
    config: _Configuration,
    atr: float,
) -> bool:
    end = max(1, formation_start_index)
    start = end - config.prior_lookback
    if start < 0:
        return False
    window = tuple(item.close for item in fit[start:end])
    if len(window) < config.prior_lookback:
        return False
    falling_steps = sum(right < left for left, right in zip(window, window[1:]))
    required_steps = math.ceil(
        (len(window) - 1) * config.prior_directional_step_fraction
    )
    return (
        window[0] - window[-1] >= config.prior_min_move_atr * atr
        and falling_steps >= required_steps
    )


def _prior_uptrend(
    fit: Sequence[CandleBar],
    formation_start_index: int,
    config: _Configuration,
    atr: float,
) -> bool:
    end = max(1, formation_start_index)
    start = end - config.prior_lookback
    if start < 0:
        return False
    window = tuple(item.close for item in fit[start:end])
    if len(window) < config.prior_lookback:
        return False
    rising_steps = sum(right > left for left, right in zip(window, window[1:]))
    required_steps = math.ceil(
        (len(window) - 1) * config.prior_directional_step_fraction
    )
    return (
        window[-1] - window[0] >= config.prior_min_move_atr * atr
        and rising_steps >= required_steps
    )


def _pivot_at(
    fit: Sequence[CandleBar],
    index: int,
    kind: PatternPivotKind,
    confirmation_index: int,
) -> PatternPivot:
    value = fit[index].high if kind is PatternPivotKind.HIGH else fit[index].low
    return PatternPivot(
        kind=kind,
        price=value,
        bar_close_time=fit[index].close_time,
        confirmed_at=fit[confirmation_index].close_time,
        source_index=index,
    )


def _anchors(
    context: DetectionContext,
    geometry: PatternGeometry,
    *,
    neckline_value: float,
    invalidation_value: float,
    tolerance: float,
    measured_value: float,
    ttl_seconds: int,
    side: Side = Side.SHORT,
) -> tuple[MicroAnchor, ...]:
    if measured_value <= 0:
        raise ValueError("measured move must be positive")
    expiry = geometry.break_bar_close_time + timedelta(seconds=ttl_seconds)
    common = {
        "symbol": context.snapshot.symbol,
        "owner_strategy_id": _STRATEGY,
        "frame_id": context.snapshot.frame_id,
        "source": f"closed_m15_{geometry.pattern_type}",
        "observed_at": geometry.formation_start,
        "confirmed_at": geometry.break_bar_close_time,
        "expires_at": expiry,
        "geometry_payload": geometry,
    }
    prefix = f"{_STRATEGY}:{geometry.pattern_type}:{geometry.fingerprint[:20]}"
    return (
        MicroAnchor(
            anchor_id=f"{prefix}:neckline",
            kind=AnchorKind.PATTERN_NECKLINE,
            role=LevelRole.SUPPORT if side is Side.SHORT else LevelRole.RESISTANCE,
            band=AnchorBand(
                neckline_value - tolerance,
                neckline_value,
                neckline_value + tolerance,
            ),
            **common,
        ),
        MicroAnchor(
            anchor_id=f"{prefix}:invalidity",
            kind=PATTERN_INVALIDITY,
            role=LevelRole.RESISTANCE if side is Side.SHORT else LevelRole.SUPPORT,
            band=AnchorBand(invalidation_value, invalidation_value, invalidation_value),
            **common,
        ),
        MicroAnchor(
            anchor_id=f"{prefix}:measured_move",
            kind=AnchorKind.MEASURED_MOVE,
            role=LevelRole.SUPPORT if side is Side.SHORT else LevelRole.RESISTANCE,
            band=AnchorBand(measured_value, measured_value, measured_value),
            **common,
        ),
    )


def _volume_ratio(fit: Sequence[CandleBar], formation_start: int) -> float:
    prior = tuple(item.volume for item in fit[:formation_start] if item.volume > 0)
    formation = tuple(item.volume for item in fit[formation_start:])
    baseline = statistics.median(prior) if prior else 0.0
    return (sum(formation) / len(formation) / baseline) if baseline > 0 else 0.0


def _emit(
    context: DetectionContext,
    detector_id: str,
    geometry: PatternGeometry,
    anchors: tuple[MicroAnchor, ...],
    adx: float,
    volume_ratio: float,
    config: _Configuration,
    side: Side = Side.SHORT,
) -> SignalDetection:
    return detection(
        context,
        detector_id=detector_id,
        side=side,
        group=EvidenceGroup.STRUCTURE,
        # 확정 패턴의 고정 strength 다이얼 — 하드코드 0.78 승격(N9/N10). ``_Configuration`` 은
        # geometry.config_fingerprint 해시 입력이라 여기서 직접 읽는다(식별자 결정론 보존).
        strength=parameter(context, "pattern_strength", 0.78, lower=0.0, upper=1.0),
        reliability=config.reliability,
        facts={
            "event": (
                "closed_m15_bear_continuation_breakdown"
                if side is Side.SHORT
                else "closed_m15_bull_continuation_breakout"
            ),
            "pattern_type": geometry.pattern_type,
            "pattern_geometry_fingerprint": geometry.fingerprint,
            "config_fingerprint": geometry.config_fingerprint,
            "break_bar_close_time": geometry.break_bar_close_time.isoformat(),
            "adx": adx,
            "volume_ratio": volume_ratio,
        },
        reason=(
            f"closed M15 confirmed {geometry.pattern_type} support breakdown"
            if side is Side.SHORT
            else f"closed M15 confirmed {geometry.pattern_type} resistance breakout"
        ),
        anchor_id=None,
        invalidation_hint=(
            "closed M15 recovers the bearish continuation boundary"
            if side is Side.SHORT
            else "closed M15 loses the bullish continuation boundary"
        ),
        micro_anchors=anchors,
        ttl_seconds=config.detection_ttl_seconds,
        expires_at=geometry.break_bar_close_time
        + timedelta(seconds=config.detection_ttl_seconds),
    )


@dataclass(frozen=True)
class BearFlagStructureDetector:
    produced_anchor_kinds: ClassVar[frozenset[str]] = frozenset(
        {"pattern_neckline", "pattern_invalidity", "measured_move"}
    )
    detector_id: str = "c2_bear_flag_structure"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE

    def evaluate(self, context: DetectionContext) -> SignalDetection | None:
        common = _common(context)
        if common is None:
            return None
        fit, trigger, atr, adx, config, config_fingerprint = common
        flag_start = len(fit) - config.flag_bars
        pole_start = flag_start - config.flag_pole_bars
        pole_end = flag_start - 1
        if pole_start < config.prior_lookback:
            return abstain(context, "window_below_minimum")
        if not _prior_downtrend(fit, pole_start, config, atr):
            return abstain(context, "no_prior_downtrend")
        pole_length = fit[pole_start].close - fit[pole_end].close
        pole_minimum = config.flag_pole_min_atr * atr
        if pole_length < pole_minimum:
            return abstain(
                context,
                "pole_below_min",
                margin=pole_length / pole_minimum if pole_minimum > 0 else None,
            )
        flag = fit[flag_start:]
        flag_range = max(item.high for item in flag) - min(item.low for item in flag)
        flag_range_limit = config.flag_max_range_atr * atr
        if flag_range > flag_range_limit:
            return abstain(
                context,
                "flag_range_above_max",
                margin=flag_range_limit / flag_range if flag_range > 0 else None,
            )

        confirmation_index = len(fit) - 1
        upper_pivots = (
            _pivot_at(fit, flag_start, PatternPivotKind.HIGH, confirmation_index),
            _pivot_at(fit, len(fit) - 1, PatternPivotKind.HIGH, confirmation_index),
        )
        lower_pivots = (
            _pivot_at(fit, flag_start, PatternPivotKind.LOW, confirmation_index),
            _pivot_at(fit, len(fit) - 1, PatternPivotKind.LOW, confirmation_index),
        )
        line_tolerance = config.neckline_tolerance_atr * atr
        upper = fit_pattern_line(
            upper_pivots,
            PatternLineRole.RESISTANCE,
            fit_start=fit[flag_start].close_time,
            fit_end=fit[-1].close_time,
            tolerance_price=line_tolerance,
            confirmation_index=len(fit),
        )
        lower = fit_pattern_line(
            lower_pivots,
            PatternLineRole.SUPPORT,
            fit_start=fit[flag_start].close_time,
            fit_end=fit[-1].close_time,
            tolerance_price=line_tolerance,
            confirmation_index=len(fit),
        )
        if upper is None or lower is None:
            return abstain(context, "pattern_line_unfit")
        if upper.slope_per_bar < 0 or lower.slope_per_bar < 0:
            return abstain(context, "flag_not_counter_trend")
        slope_gap = abs(upper.slope_per_bar - lower.slope_per_bar)
        parallel_tolerance = config.flag_parallel_tolerance_atr * atr
        if slope_gap > parallel_tolerance:
            return abstain(
                context,
                "flag_lines_not_parallel",
                margin=parallel_tolerance / slope_gap if slope_gap > 0 else None,
            )
        neckline = lower.value_at(len(fit))
        invalidation = upper.value_at(len(fit))
        if invalidation <= neckline or trigger.close >= neckline - line_tolerance:
            return abstain(context, "no_neckline_break")
        measured = neckline - pole_length
        if measured <= 0:
            return abstain(context, "measured_move_nonpositive")
        pivots = (
            _pivot_at(fit, pole_start, PatternPivotKind.HIGH, confirmation_index),
            _pivot_at(fit, pole_end, PatternPivotKind.LOW, confirmation_index),
            upper_pivots[0],
            lower_pivots[0],
            upper_pivots[1],
            lower_pivots[1],
        )
        geometry = PatternGeometry(
            pattern_type="bear_flag",
            timeframe=Timeframe.M15,
            pivots=pivots,
            neckline=lower,
            upper_line=upper,
            lower_line=lower,
            apex_index=None,
            formation_start=fit[pole_start].close_time,
            formation_end=fit[-1].close_time,
            break_bar_close_time=trigger.close_time,
            atr_at_confirmation=atr,
            config_fingerprint=config_fingerprint,
        )
        anchors = _anchors(
            context,
            geometry,
            neckline_value=neckline,
            invalidation_value=invalidation,
            tolerance=line_tolerance,
            measured_value=measured,
            ttl_seconds=config.anchor_ttl_seconds,
        )
        return _emit(
            context,
            self.detector_id,
            geometry,
            anchors,
            adx,
            _volume_ratio(fit, pole_start),
            config,
        )


@dataclass(frozen=True)
class DescendingTriangleStructureDetector:
    produced_anchor_kinds: ClassVar[frozenset[str]] = BearFlagStructureDetector.produced_anchor_kinds
    detector_id: str = "c2_descending_triangle_structure"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE

    def evaluate(self, context: DetectionContext) -> SignalDetection | None:
        common = _common(context)
        if common is None:
            return None
        fit, trigger, atr, adx, config, config_fingerprint = common
        start = max(0, len(fit) - config.formation_lookback)
        highs = right_confirmed_pivots(
            fit,
            PatternPivotKind.HIGH,
            config.pivot_width,
            start_index=start,
        )
        lows = right_confirmed_pivots(
            fit,
            PatternPivotKind.LOW,
            config.pivot_width,
            start_index=start,
        )
        if len(highs) < 3 or len(lows) < 3:
            return abstain(context, "pivots_insufficient")
        highs = highs[-4:]
        lows = lows[-4:]
        if not all(left.price > right.price for left, right in zip(highs, highs[1:])):
            return abstain(context, "highs_not_descending")
        low_spread = max(item.price for item in lows) - min(item.price for item in lows)
        low_flat_tolerance = config.triangle_low_tolerance_atr * atr
        if low_spread > low_flat_tolerance:
            return abstain(
                context,
                "lows_not_flat",
                margin=low_flat_tolerance / low_spread if low_spread > 0 else None,
            )
        formation_start = min(highs[0].source_index, lows[0].source_index)
        if not _prior_downtrend(fit, formation_start, config, atr):
            return abstain(context, "no_prior_downtrend")
        line_tolerance = config.neckline_tolerance_atr * atr
        upper = fit_pattern_line(
            highs,
            PatternLineRole.RESISTANCE,
            fit_start=fit[formation_start].close_time,
            fit_end=fit[-1].close_time,
            tolerance_price=line_tolerance,
            confirmation_index=len(fit),
        )
        lower = fit_pattern_line(
            lows,
            PatternLineRole.SUPPORT,
            fit_start=fit[formation_start].close_time,
            fit_end=fit[-1].close_time,
            tolerance_price=line_tolerance,
            confirmation_index=len(fit),
        )
        if upper is None or lower is None:
            return abstain(context, "pattern_line_unfit")
        support_limit = config.triangle_support_slope_atr * atr
        resistance_limit = config.triangle_resistance_slope_atr * atr
        if abs(lower.slope_per_bar) >= support_limit:
            return abstain(
                context,
                "support_not_flat",
                margin=(
                    support_limit / abs(lower.slope_per_bar)
                    if lower.slope_per_bar
                    else None
                ),
            )
        if upper.slope_per_bar > -resistance_limit:
            # min side on the DESCENT rate: the line must fall at least ``resistance_limit``/bar
            return abstain(
                context,
                "resistance_not_descending",
                margin=(
                    -upper.slope_per_bar / resistance_limit
                    if resistance_limit > 0
                    else None
                ),
            )
        apex = pattern_apex_index(upper, lower)
        latest_pivot = max(item.source_index for item in highs + lows)
        apex_horizon_limit = len(fit) - 1 + config.apex_max_horizon_bars
        if apex is None or apex <= latest_pivot or apex > apex_horizon_limit:
            # only the horizon dial carries a ratio — a missing or backward apex is not a
            # threshold miss, so those two causes report no margin
            apex_distance = apex - (len(fit) - 1) if apex is not None else 0.0
            return abstain(
                context,
                "apex_out_of_horizon",
                margin=(
                    config.apex_max_horizon_bars / apex_distance
                    if apex is not None
                    and apex > apex_horizon_limit
                    and apex_distance > 0
                    else None
                ),
            )
        neckline = lower.value_at(len(fit))
        invalidation = upper.value_at(len(fit))
        if invalidation <= neckline or trigger.close >= neckline - line_tolerance:
            return abstain(context, "no_neckline_break")
        height = max(item.price for item in highs) - min(item.price for item in lows)
        measured = neckline - height
        if height <= 0 or measured <= 0:
            return abstain(context, "measured_move_nonpositive")
        geometry = PatternGeometry(
            pattern_type="descending_triangle",
            timeframe=Timeframe.M15,
            pivots=tuple(
                sorted(highs + lows, key=lambda item: (item.source_index, item.kind.value))
            ),
            neckline=lower,
            upper_line=upper,
            lower_line=lower,
            apex_index=apex,
            formation_start=fit[formation_start].close_time,
            formation_end=fit[-1].close_time,
            break_bar_close_time=trigger.close_time,
            atr_at_confirmation=atr,
            config_fingerprint=config_fingerprint,
        )
        anchors = _anchors(
            context,
            geometry,
            neckline_value=neckline,
            invalidation_value=invalidation,
            tolerance=line_tolerance,
            measured_value=measured,
            ttl_seconds=config.anchor_ttl_seconds,
        )
        return _emit(
            context,
            self.detector_id,
            geometry,
            anchors,
            adx,
            _volume_ratio(fit, formation_start),
            config,
        )


@dataclass(frozen=True)
class BullFlagStructureDetector:
    produced_anchor_kinds: ClassVar[frozenset[str]] = (
        BearFlagStructureDetector.produced_anchor_kinds
    )
    detector_id: str = "c2_bull_flag_structure"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE

    def evaluate(self, context: DetectionContext) -> SignalDetection | None:
        common = _common(context)
        if common is None:
            return None
        fit, trigger, atr, adx, config, config_fingerprint = common
        flag_start = len(fit) - config.flag_bars
        pole_start = flag_start - config.flag_pole_bars
        pole_end = flag_start - 1
        if pole_start < config.prior_lookback:
            return abstain(context, "window_below_minimum")
        if not _prior_uptrend(fit, pole_start, config, atr):
            return abstain(context, "no_prior_uptrend")
        pole_length = fit[pole_end].close - fit[pole_start].close
        pole_minimum = config.flag_pole_min_atr * atr
        if pole_length < pole_minimum:
            return abstain(
                context,
                "pole_below_min",
                margin=pole_length / pole_minimum if pole_minimum > 0 else None,
            )
        flag = fit[flag_start:]
        flag_range = max(item.high for item in flag) - min(item.low for item in flag)
        flag_range_limit = config.flag_max_range_atr * atr
        if flag_range > flag_range_limit:
            return abstain(
                context,
                "flag_range_above_max",
                margin=flag_range_limit / flag_range if flag_range > 0 else None,
            )
        confirmation_index = len(fit) - 1
        upper_pivots = (
            _pivot_at(fit, flag_start, PatternPivotKind.HIGH, confirmation_index),
            _pivot_at(fit, len(fit) - 1, PatternPivotKind.HIGH, confirmation_index),
        )
        lower_pivots = (
            _pivot_at(fit, flag_start, PatternPivotKind.LOW, confirmation_index),
            _pivot_at(fit, len(fit) - 1, PatternPivotKind.LOW, confirmation_index),
        )
        line_tolerance = config.neckline_tolerance_atr * atr
        upper = fit_pattern_line(
            upper_pivots,
            PatternLineRole.RESISTANCE,
            fit_start=fit[flag_start].close_time,
            fit_end=fit[-1].close_time,
            tolerance_price=line_tolerance,
            confirmation_index=len(fit),
        )
        lower = fit_pattern_line(
            lower_pivots,
            PatternLineRole.SUPPORT,
            fit_start=fit[flag_start].close_time,
            fit_end=fit[-1].close_time,
            tolerance_price=line_tolerance,
            confirmation_index=len(fit),
        )
        if upper is None or lower is None:
            return abstain(context, "pattern_line_unfit")
        if upper.slope_per_bar > 0 or lower.slope_per_bar > 0:
            return abstain(context, "flag_not_counter_trend")
        slope_gap = abs(upper.slope_per_bar - lower.slope_per_bar)
        parallel_tolerance = config.flag_parallel_tolerance_atr * atr
        if slope_gap > parallel_tolerance:
            return abstain(
                context,
                "flag_lines_not_parallel",
                margin=parallel_tolerance / slope_gap if slope_gap > 0 else None,
            )
        neckline = upper.value_at(len(fit))
        invalidation = lower.value_at(len(fit))
        if invalidation >= neckline or trigger.close <= neckline + line_tolerance:
            return abstain(context, "no_neckline_break")
        measured = neckline + pole_length
        pivots = (
            _pivot_at(fit, pole_start, PatternPivotKind.LOW, confirmation_index),
            _pivot_at(fit, pole_end, PatternPivotKind.HIGH, confirmation_index),
            upper_pivots[0],
            lower_pivots[0],
            upper_pivots[1],
            lower_pivots[1],
        )
        geometry = PatternGeometry(
            pattern_type="bull_flag",
            timeframe=Timeframe.M15,
            pivots=pivots,
            neckline=upper,
            upper_line=upper,
            lower_line=lower,
            apex_index=None,
            formation_start=fit[pole_start].close_time,
            formation_end=fit[-1].close_time,
            break_bar_close_time=trigger.close_time,
            atr_at_confirmation=atr,
            config_fingerprint=config_fingerprint,
        )
        anchors = _anchors(
            context,
            geometry,
            neckline_value=neckline,
            invalidation_value=invalidation,
            tolerance=line_tolerance,
            measured_value=measured,
            ttl_seconds=config.anchor_ttl_seconds,
            side=Side.LONG,
        )
        return _emit(
            context,
            self.detector_id,
            geometry,
            anchors,
            adx,
            _volume_ratio(fit, pole_start),
            config,
            Side.LONG,
        )


@dataclass(frozen=True)
class AscendingTriangleStructureDetector:
    produced_anchor_kinds: ClassVar[frozenset[str]] = (
        BearFlagStructureDetector.produced_anchor_kinds
    )
    detector_id: str = "c2_ascending_triangle_structure"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE

    def evaluate(self, context: DetectionContext) -> SignalDetection | None:
        common = _common(context)
        if common is None:
            return None
        fit, trigger, atr, adx, config, config_fingerprint = common
        start = max(0, len(fit) - config.formation_lookback)
        highs = right_confirmed_pivots(
            fit, PatternPivotKind.HIGH, config.pivot_width, start_index=start
        )
        lows = right_confirmed_pivots(
            fit, PatternPivotKind.LOW, config.pivot_width, start_index=start
        )
        if len(highs) < 3 or len(lows) < 3:
            return abstain(context, "pivots_insufficient")
        highs = highs[-4:]
        lows = lows[-4:]
        if not all(left.price < right.price for left, right in zip(lows, lows[1:])):
            return abstain(context, "lows_not_ascending")
        high_spread = max(item.price for item in highs) - min(item.price for item in highs)
        high_flat_tolerance = config.triangle_low_tolerance_atr * atr
        if high_spread > high_flat_tolerance:
            return abstain(
                context,
                "highs_not_flat",
                margin=high_flat_tolerance / high_spread if high_spread > 0 else None,
            )
        formation_start = min(highs[0].source_index, lows[0].source_index)
        if not _prior_uptrend(fit, formation_start, config, atr):
            return abstain(context, "no_prior_uptrend")
        line_tolerance = config.neckline_tolerance_atr * atr
        upper = fit_pattern_line(
            highs,
            PatternLineRole.RESISTANCE,
            fit_start=fit[formation_start].close_time,
            fit_end=fit[-1].close_time,
            tolerance_price=line_tolerance,
            confirmation_index=len(fit),
        )
        lower = fit_pattern_line(
            lows,
            PatternLineRole.SUPPORT,
            fit_start=fit[formation_start].close_time,
            fit_end=fit[-1].close_time,
            tolerance_price=line_tolerance,
            confirmation_index=len(fit),
        )
        if upper is None or lower is None:
            return abstain(context, "pattern_line_unfit")
        flat_limit = config.triangle_support_slope_atr * atr
        rising_limit = config.triangle_resistance_slope_atr * atr
        if abs(upper.slope_per_bar) >= flat_limit:
            return abstain(
                context,
                "resistance_not_flat",
                margin=(
                    flat_limit / abs(upper.slope_per_bar)
                    if upper.slope_per_bar
                    else None
                ),
            )
        if lower.slope_per_bar < rising_limit:
            return abstain(
                context,
                "support_not_rising",
                margin=(
                    lower.slope_per_bar / rising_limit if rising_limit > 0 else None
                ),
            )
        apex = pattern_apex_index(upper, lower)
        latest_pivot = max(item.source_index for item in highs + lows)
        apex_horizon_limit = len(fit) - 1 + config.apex_max_horizon_bars
        if apex is None or apex <= latest_pivot or apex > apex_horizon_limit:
            # only the horizon dial carries a ratio — a missing or backward apex is not a
            # threshold miss, so those two causes report no margin
            apex_distance = apex - (len(fit) - 1) if apex is not None else 0.0
            return abstain(
                context,
                "apex_out_of_horizon",
                margin=(
                    config.apex_max_horizon_bars / apex_distance
                    if apex is not None
                    and apex > apex_horizon_limit
                    and apex_distance > 0
                    else None
                ),
            )
        neckline = upper.value_at(len(fit))
        invalidation = lower.value_at(len(fit))
        if invalidation >= neckline or trigger.close <= neckline + line_tolerance:
            return abstain(context, "no_neckline_break")
        height = max(item.price for item in highs) - min(item.price for item in lows)
        measured = neckline + height
        if height <= 0:
            return abstain(context, "pattern_height_nonpositive")
        geometry = PatternGeometry(
            pattern_type="ascending_triangle",
            timeframe=Timeframe.M15,
            pivots=tuple(
                sorted(highs + lows, key=lambda item: (item.source_index, item.kind.value))
            ),
            neckline=upper,
            upper_line=upper,
            lower_line=lower,
            apex_index=apex,
            formation_start=fit[formation_start].close_time,
            formation_end=fit[-1].close_time,
            break_bar_close_time=trigger.close_time,
            atr_at_confirmation=atr,
            config_fingerprint=config_fingerprint,
        )
        anchors = _anchors(
            context,
            geometry,
            neckline_value=neckline,
            invalidation_value=invalidation,
            tolerance=line_tolerance,
            measured_value=measured,
            ttl_seconds=config.anchor_ttl_seconds,
            side=Side.LONG,
        )
        return _emit(
            context,
            self.detector_id,
            geometry,
            anchors,
            adx,
            _volume_ratio(fit, formation_start),
            config,
            Side.LONG,
        )


__all__ = [
    "AscendingTriangleStructureDetector",
    "BearFlagStructureDetector",
    "BullFlagStructureDetector",
    "DescendingTriangleStructureDetector",
    "PATTERN_INVALIDITY",
    "_wilder_adx",
]
