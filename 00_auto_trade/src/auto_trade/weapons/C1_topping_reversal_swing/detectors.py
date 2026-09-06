"""Closed-M15 topping-pattern detectors for the C1 short-only weapon."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import timedelta
from typing import ClassVar, Optional, Sequence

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
    PatternLine,
    PatternLineRole,
    PatternPivot,
    PatternPivotKind,
    fit_pattern_line,
    pattern_apex_index,
    pattern_config_fingerprint,
    right_confirmed_pivots,
    warmed_wilder_atr,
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


_STRATEGY = "C1_topping_reversal_swing"

# Per-overlay declaration (was a blanket ``if overlays: return None``). The set is the FULL enum,
# so the gating behaviour for every currently-detectable overlay is byte-identical to the blanket
# form — this is a seam change, not a policy change. What it buys: the demotion funnel
# (``gating_overlays`` / ``OBSERVE_ONLY_OVERLAYS``) now applies here too, and the six unimplemented
# overlays become an EXPLICIT declaration rather than an implicit veto that would silently start
# rejecting this weapon the day their feeds are built, with nobody having reviewed whether a
# topping/continuation swing actually cares about, say, EVENT_WINDOW.
_BLOCKED_OVERLAYS = frozenset(MarketOverlay)
PATTERN_INVALIDITY = AnchorKind("pattern_invalidity")


@dataclass(frozen=True)
class _Configuration:
    formation_lookback: int
    pivot_width: int
    atr_period: int
    prior_lookback: int
    prior_min_move_atr: float
    prior_directional_step_fraction: float
    neckline_tolerance_atr: float
    anchor_ttl_seconds: int
    detection_ttl_seconds: int
    reliability: float
    max_frame_age_seconds: float
    double_min_separation: int
    double_max_age: int
    double_tolerance_atr: float
    double_tolerance_fraction: float
    head_min_separation: int
    head_max_age: int
    head_margin_atr: float
    shoulder_tolerance_atr: float
    shoulder_tolerance_fraction: float
    wedge_slope_threshold_atr: float
    apex_max_horizon_bars: int


_CONFIG_NAMES = (
    "pattern_formation_lookback",
    "pattern_pivot_width",
    "pattern_atr_period",
    "prior_uptrend_lookback",
    "prior_trend_min_move_atr",
    "prior_directional_step_fraction",
    "pattern_neckline_tolerance_atr",
    "pattern_anchor_ttl_seconds",
    "pattern_detection_ttl_seconds",
    "pattern_reliability",
    "max_frame_age_seconds",
    "c1_double_min_separation",
    "c1_double_max_age",
    "c1_double_tolerance_atr",
    "c1_double_tolerance_fraction",
    "c1_head_min_separation",
    "c1_head_max_age",
    "c1_head_margin_atr",
    "c1_shoulder_tolerance_atr",
    "c1_shoulder_tolerance_fraction",
    "c1_wedge_slope_threshold_atr",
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
        prior_lookback=integer_parameter(
            context, "prior_uptrend_lookback", 12, lower=4, upper=100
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
        double_min_separation=integer_parameter(
            context, "c1_double_min_separation", 5, lower=1, upper=100
        ),
        double_max_age=integer_parameter(
            context, "c1_double_max_age", 40, lower=1, upper=200
        ),
        double_tolerance_atr=parameter(
            context, "c1_double_tolerance_atr", 1.0, lower=0.0, upper=10.0
        ),
        double_tolerance_fraction=parameter(
            context, "c1_double_tolerance_fraction", 0.015, lower=0.0, upper=0.20
        ),
        head_min_separation=integer_parameter(
            context, "c1_head_min_separation", 4, lower=1, upper=100
        ),
        head_max_age=integer_parameter(
            context, "c1_head_max_age", 45, lower=1, upper=200
        ),
        head_margin_atr=parameter(
            context, "c1_head_margin_atr", 0.5, lower=0.0, upper=10.0
        ),
        shoulder_tolerance_atr=parameter(
            context, "c1_shoulder_tolerance_atr", 1.2, lower=0.0, upper=10.0
        ),
        shoulder_tolerance_fraction=parameter(
            context, "c1_shoulder_tolerance_fraction", 0.02, lower=0.0, upper=0.20
        ),
        wedge_slope_threshold_atr=parameter(
            context,
            "c1_wedge_slope_threshold_atr",
            0.03,
            lower=0.0,
            upper=1.0,
        ),
        apex_max_horizon_bars=integer_parameter(
            context, "pattern_apex_max_horizon_bars", 45, lower=1, upper=500
        ),
    )
    minimum = max(
        config.atr_period + 1,
        2 * config.pivot_width + 3,
        config.prior_lookback + 2 * config.pivot_width + 3,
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
        regimes=frozenset({MarketRegime.TREND, MarketRegime.TRANSITION}),
        max_age_seconds=config.max_frame_age_seconds,
    ):
        return None
    analysis_bars = max(60, config.formation_lookback + 1, config.atr_period + 2)
    available = candles(
        context,
        Timeframe.M15,
        max(analysis_bars, wilder_lookback(config.atr_period) + 1),
    )
    if available is None:
        return None
    series = available[-analysis_bars:]
    fit = tuple(series[:-1])
    atr = warmed_wilder_atr(available[:-1], config.atr_period)
    if atr is None:
        return abstain(context, "atr_unavailable")
    fingerprint = pattern_config_fingerprint(context.strategy.parameters, _CONFIG_NAMES)
    return fit, series[-1], atr, config, fingerprint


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


def _scalar_line(
    value: float,
    role: PatternLineRole,
    fit: Sequence[CandleBar],
    start_index: int,
    tolerance: float,
) -> PatternLine:
    return PatternLine(
        role=role,
        slope_per_bar=0.0,
        intercept=value,
        fit_start=fit[start_index].close_time,
        fit_end=fit[-1].close_time,
        tolerance_price=tolerance,
        value_at_confirmation=value,
    )


def _pivot_at(
    fit: Sequence[CandleBar],
    index: int,
    kind: PatternPivotKind,
    width: int,
) -> PatternPivot:
    value = fit[index].high if kind is PatternPivotKind.HIGH else fit[index].low
    return PatternPivot(
        kind=kind,
        price=value,
        bar_close_time=fit[index].close_time,
        confirmed_at=fit[min(len(fit) - 1, index + width)].close_time,
        source_index=index,
    )


def _anchors(
    context: DetectionContext,
    geometry: PatternGeometry,
    *,
    neckline_value: float,
    invalidation_value: float,
    tolerance: float,
    measured_value: Optional[float],
    ttl_seconds: int,
    side: Side = Side.SHORT,
) -> tuple[MicroAnchor, ...]:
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
    anchors = [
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
    ]
    if measured_value is not None:
        if measured_value <= 0:
            raise ValueError("measured move must be positive")
        anchors.append(
            MicroAnchor(
                anchor_id=f"{prefix}:measured_move",
                kind=AnchorKind.MEASURED_MOVE,
                role=LevelRole.SUPPORT if side is Side.SHORT else LevelRole.RESISTANCE,
                band=AnchorBand(measured_value, measured_value, measured_value),
                **common,
            )
        )
    return tuple(anchors)


def _emit(
    context: DetectionContext,
    detector_id: str,
    geometry: PatternGeometry,
    anchors: tuple[MicroAnchor, ...],
    config: _Configuration,
    side: Side = Side.SHORT,
) -> SignalDetection:
    return detection(
        context,
        detector_id=detector_id,
        side=side,
        group=EvidenceGroup.STRUCTURE,
        # 확정 패턴의 고정 strength 다이얼 — 하드코드 0.78 승격(N9/N10). ``_Configuration`` 은
        # geometry.config_fingerprint 해시 입력이라 필드를 늘리면 패턴 식별자가 값과 무관하게
        # 바뀐다 → 여기서 직접 읽는다.
        strength=parameter(context, "pattern_strength", 0.78, lower=0.0, upper=1.0),
        reliability=config.reliability,
        facts={
            "event": (
                "closed_m15_topping_breakdown"
                if side is Side.SHORT
                else "closed_m15_bottoming_breakout"
            ),
            "pattern_type": geometry.pattern_type,
            "pattern_geometry_fingerprint": geometry.fingerprint,
            "config_fingerprint": geometry.config_fingerprint,
            "break_bar_close_time": geometry.break_bar_close_time.isoformat(),
        },
        reason=(
            f"closed M15 confirmed {geometry.pattern_type} support breakdown"
            if side is Side.SHORT
            else f"closed M15 confirmed {geometry.pattern_type} resistance breakout"
        ),
        anchor_id=None,
        invalidation_hint=(
            "closed M15 recovers the pattern invalidation boundary"
            if side is Side.SHORT
            else "closed M15 loses the pattern invalidation boundary"
        ),
        micro_anchors=anchors,
        ttl_seconds=config.detection_ttl_seconds,
        expires_at=geometry.break_bar_close_time
        + timedelta(seconds=config.detection_ttl_seconds),
    )


@dataclass(frozen=True)
class DoubleTopStructureDetector:
    produced_anchor_kinds: ClassVar[frozenset[str]] = frozenset(
        {"pattern_neckline", "pattern_invalidity", "measured_move"}
    )
    detector_id: str = "c1_double_top_structure"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE

    def evaluate(self, context: DetectionContext) -> SignalDetection | None:
        common = _common(context)
        if common is None:
            return None
        fit, trigger, atr, config, config_fingerprint = common
        start = max(0, len(fit) - config.formation_lookback)
        highs = right_confirmed_pivots(
            fit,
            PatternPivotKind.HIGH,
            config.pivot_width,
            start_index=start,
        )
        if len(highs) < 2:
            return abstain(context, "pivot_highs_insufficient")
        first, second = highs[-2:]
        pivot_separation = second.source_index - first.source_index
        pivot_age = len(fit) - 1 - second.source_index
        if (
            pivot_separation < config.double_min_separation
            or pivot_age > config.double_max_age
        ):
            return abstain(
                context,
                "pivot_separation_below_min"
                if pivot_separation < config.double_min_separation
                else "pivot_age_above_max",
                margin=(
                    (
                        pivot_separation / config.double_min_separation
                        if config.double_min_separation > 0
                        else None
                    )
                    if pivot_separation < config.double_min_separation
                    else (
                        config.double_max_age / pivot_age if pivot_age > 0 else None
                    )
                ),
            )
        tolerance = max(
            config.double_tolerance_atr * atr,
            config.double_tolerance_fraction * second.price,
        )
        pivot_gap = abs(first.price - second.price)
        if pivot_gap > tolerance:
            return abstain(
                context,
                "pivots_not_equal_within_tolerance",
                margin=tolerance / pivot_gap if pivot_gap > 0 else None,
            )
        if not _prior_uptrend(fit, first.source_index, config, atr):
            return abstain(context, "no_prior_uptrend")
        neckline_index = min(
            range(first.source_index, second.source_index + 1),
            key=lambda index: fit[index].low,
        )
        neckline = fit[neckline_index].low
        line_tolerance = config.neckline_tolerance_atr * atr
        if trigger.close >= neckline - line_tolerance:
            return abstain(context, "no_neckline_breakdown")
        invalidation = max(first.price, second.price)
        height = invalidation - neckline
        if height <= 0 or neckline - height <= 0:
            return abstain(context, "pattern_height_nonpositive")
        pivots = (first, _pivot_at(fit, neckline_index, PatternPivotKind.LOW, config.pivot_width), second)
        line = _scalar_line(neckline, PatternLineRole.NECKLINE, fit, first.source_index, line_tolerance)
        geometry = PatternGeometry(
            pattern_type="double_top",
            timeframe=Timeframe.M15,
            pivots=pivots,
            neckline=line,
            upper_line=None,
            lower_line=None,
            apex_index=None,
            formation_start=fit[first.source_index].close_time,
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
            measured_value=neckline - height,
            ttl_seconds=config.anchor_ttl_seconds,
        )
        return _emit(context, self.detector_id, geometry, anchors, config)


@dataclass(frozen=True)
class HeadShouldersStructureDetector:
    produced_anchor_kinds: ClassVar[frozenset[str]] = DoubleTopStructureDetector.produced_anchor_kinds
    detector_id: str = "c1_head_shoulders_structure"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE

    def evaluate(self, context: DetectionContext) -> SignalDetection | None:
        common = _common(context)
        if common is None:
            return None
        fit, trigger, atr, config, config_fingerprint = common
        start = max(0, len(fit) - config.formation_lookback)
        highs = right_confirmed_pivots(
            fit,
            PatternPivotKind.HIGH,
            config.pivot_width,
            start_index=start,
        )
        if len(highs) < 3:
            return abstain(context, "pivot_highs_insufficient")
        left, head, right = highs[-3:]
        left_gap = head.source_index - left.source_index
        right_gap = right.source_index - head.source_index
        shoulder_age = len(fit) - 1 - right.source_index
        if (
            left_gap < config.head_min_separation
            or right_gap < config.head_min_separation
            or shoulder_age > config.head_max_age
        ):
            separation_below_min = (
                left_gap < config.head_min_separation
                or right_gap < config.head_min_separation
            )
            return abstain(
                context,
                "shoulder_separation_below_min"
                if separation_below_min
                else "shoulder_age_above_max",
                margin=(
                    (
                        min(left_gap, right_gap) / config.head_min_separation
                        if config.head_min_separation > 0
                        else None
                    )
                    if separation_below_min
                    else (
                        config.head_max_age / shoulder_age
                        if shoulder_age > 0
                        else None
                    )
                ),
            )
        head_margin = config.head_margin_atr * atr
        if not (
            head.price > left.price + head_margin
            and head.price > right.price + head_margin
        ):
            return abstain(
                context,
                "head_not_above_shoulders",
                margin=(
                    (head.price - max(left.price, right.price)) / head_margin
                    if head_margin > 0
                    else None
                ),
            )
        shoulder_tolerance = max(
            config.shoulder_tolerance_atr * atr,
            config.shoulder_tolerance_fraction * head.price,
        )
        shoulder_gap = abs(left.price - right.price)
        if shoulder_gap > shoulder_tolerance:
            return abstain(
                context,
                "shoulders_not_level_within_tolerance",
                margin=(
                    shoulder_tolerance / shoulder_gap if shoulder_gap > 0 else None
                ),
            )
        if not _prior_uptrend(fit, left.source_index, config, atr):
            return abstain(context, "no_prior_uptrend")
        trough1_index = min(
            range(left.source_index, head.source_index + 1),
            key=lambda index: fit[index].low,
        )
        trough2_index = min(
            range(head.source_index, right.source_index + 1),
            key=lambda index: fit[index].low,
        )
        neckline = (fit[trough1_index].low + fit[trough2_index].low) / 2.0
        line_tolerance = config.neckline_tolerance_atr * atr
        if trigger.close >= neckline - line_tolerance:
            return abstain(context, "no_neckline_breakdown")
        height = head.price - neckline
        if height <= 0 or neckline - height <= 0:
            return abstain(context, "pattern_height_nonpositive")
        pivots = (
            left,
            _pivot_at(fit, trough1_index, PatternPivotKind.LOW, config.pivot_width),
            head,
            _pivot_at(fit, trough2_index, PatternPivotKind.LOW, config.pivot_width),
            right,
        )
        line = _scalar_line(neckline, PatternLineRole.NECKLINE, fit, left.source_index, line_tolerance)
        geometry = PatternGeometry(
            pattern_type="head_shoulders",
            timeframe=Timeframe.M15,
            pivots=pivots,
            neckline=line,
            upper_line=None,
            lower_line=None,
            apex_index=None,
            formation_start=fit[left.source_index].close_time,
            formation_end=fit[-1].close_time,
            break_bar_close_time=trigger.close_time,
            atr_at_confirmation=atr,
            config_fingerprint=config_fingerprint,
        )
        anchors = _anchors(
            context,
            geometry,
            neckline_value=neckline,
            invalidation_value=right.price,
            tolerance=line_tolerance,
            measured_value=neckline - height,
            ttl_seconds=config.anchor_ttl_seconds,
        )
        return _emit(context, self.detector_id, geometry, anchors, config)


@dataclass(frozen=True)
class RisingWedgeStructureDetector:
    produced_anchor_kinds: ClassVar[frozenset[str]] = frozenset(
        {"pattern_neckline", "pattern_invalidity"}
    )
    detector_id: str = "c1_rising_wedge_structure"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE

    def evaluate(self, context: DetectionContext) -> SignalDetection | None:
        common = _common(context)
        if common is None:
            return None
        fit, trigger, atr, config, config_fingerprint = common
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
            return abstain(context, "wedge_pivots_insufficient")
        highs = highs[-4:]
        lows = lows[-4:]
        line_tolerance = config.neckline_tolerance_atr * atr
        upper = fit_pattern_line(
            highs,
            PatternLineRole.RESISTANCE,
            fit_start=fit[start].close_time,
            fit_end=fit[-1].close_time,
            tolerance_price=line_tolerance,
            confirmation_index=len(fit),
        )
        lower = fit_pattern_line(
            lows,
            PatternLineRole.SUPPORT,
            fit_start=fit[start].close_time,
            fit_end=fit[-1].close_time,
            tolerance_price=line_tolerance,
            confirmation_index=len(fit),
        )
        if upper is None or lower is None:
            return abstain(context, "wedge_line_unavailable")
        threshold = config.wedge_slope_threshold_atr * atr
        if not (
            upper.slope_per_bar > threshold
            and lower.slope_per_bar > threshold
            and lower.slope_per_bar > upper.slope_per_bar
        ):
            # only the slope dial carries a ratio (the line ORDERING does not); when both lines
            # miss it the binding (smallest) ratio is reported
            slope_ratios = [
                slope / threshold
                for slope in (upper.slope_per_bar, lower.slope_per_bar)
                if threshold > 0 and slope <= threshold
            ]
            return abstain(
                context,
                "no_rising_wedge_slope",
                margin=min(slope_ratios) if slope_ratios else None,
            )
        apex = pattern_apex_index(upper, lower)
        apex_horizon_limit = len(fit) - 1 + config.apex_max_horizon_bars
        if apex is None or apex <= len(fit) - 1 or apex > apex_horizon_limit:
            # the lines never converge, or converge behind the confirmation bar / beyond the horizon dial
            # only the horizon dial carries a ratio; the other two causes are absences
            apex_distance = apex - (len(fit) - 1) if apex is not None else 0.0
            return abstain(
                context,
                "apex_missing"
                if apex is None
                else "apex_behind_confirmation"
                if apex <= len(fit) - 1
                else "apex_beyond_horizon",
                margin=(
                    config.apex_max_horizon_bars / apex_distance
                    if apex is not None
                    and apex > apex_horizon_limit
                    and apex_distance > 0
                    else None
                ),
            )
        support_at_break = lower.value_at(len(fit))
        upper_at_break = upper.value_at(len(fit))
        if trigger.close >= support_at_break - line_tolerance:
            return abstain(context, "no_neckline_breakdown")
        if upper_at_break <= support_at_break:
            return abstain(context, "wedge_lines_crossed")
        formation_start_index = min(highs[0].source_index, lows[0].source_index)
        if not _prior_uptrend(fit, formation_start_index, config, atr):
            return abstain(context, "no_prior_uptrend")
        geometry = PatternGeometry(
            pattern_type="rising_wedge",
            timeframe=Timeframe.M15,
            pivots=tuple(sorted(highs + lows, key=lambda item: (item.source_index, item.kind.value))),
            neckline=lower,
            upper_line=upper,
            lower_line=lower,
            apex_index=apex,
            formation_start=fit[formation_start_index].close_time,
            formation_end=fit[-1].close_time,
            break_bar_close_time=trigger.close_time,
            atr_at_confirmation=atr,
            config_fingerprint=config_fingerprint,
        )
        anchors = _anchors(
            context,
            geometry,
            neckline_value=support_at_break,
            # SHORT invalidation = recovery of the upper wedge line (reaction
            # high), not the broken support — mirrors H&S right-shoulder
            # invalidation (판정 3). Using support here put the hard stop just
            # above the breakdown, killing normal retests (grok S1, slice 16).
            invalidation_value=upper_at_break,
            tolerance=line_tolerance,
            measured_value=None,
            ttl_seconds=config.anchor_ttl_seconds,
        )
        return _emit(context, self.detector_id, geometry, anchors, config)


@dataclass(frozen=True)
class DoubleBottomStructureDetector:
    """Price-axis mirror of :class:`DoubleTopStructureDetector` for LONG reversals."""

    produced_anchor_kinds: ClassVar[frozenset[str]] = (
        DoubleTopStructureDetector.produced_anchor_kinds
    )
    detector_id: str = "c1_double_bottom_structure"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE

    def evaluate(self, context: DetectionContext) -> SignalDetection | None:
        common = _common(context)
        if common is None:
            return None
        fit, trigger, atr, config, config_fingerprint = common
        start = max(0, len(fit) - config.formation_lookback)
        lows = right_confirmed_pivots(
            fit, PatternPivotKind.LOW, config.pivot_width, start_index=start
        )
        if len(lows) < 2:
            return abstain(context, "pivot_lows_insufficient")
        first, second = lows[-2:]
        pivot_separation = second.source_index - first.source_index
        pivot_age = len(fit) - 1 - second.source_index
        if (
            pivot_separation < config.double_min_separation
            or pivot_age > config.double_max_age
        ):
            return abstain(
                context,
                "pivot_separation_below_min"
                if pivot_separation < config.double_min_separation
                else "pivot_age_above_max",
                margin=(
                    (
                        pivot_separation / config.double_min_separation
                        if config.double_min_separation > 0
                        else None
                    )
                    if pivot_separation < config.double_min_separation
                    else (
                        config.double_max_age / pivot_age if pivot_age > 0 else None
                    )
                ),
            )
        tolerance = max(
            config.double_tolerance_atr * atr,
            config.double_tolerance_fraction * second.price,
        )
        pivot_gap = abs(first.price - second.price)
        if pivot_gap > tolerance:
            return abstain(
                context,
                "pivots_not_equal_within_tolerance",
                margin=tolerance / pivot_gap if pivot_gap > 0 else None,
            )
        if not _prior_downtrend(fit, first.source_index, config, atr):
            return abstain(context, "no_prior_downtrend")
        neckline_index = max(
            range(first.source_index, second.source_index + 1),
            key=lambda index: fit[index].high,
        )
        neckline = fit[neckline_index].high
        line_tolerance = config.neckline_tolerance_atr * atr
        if trigger.close <= neckline + line_tolerance:
            return abstain(context, "no_neckline_breakout")
        invalidation = min(first.price, second.price)
        height = neckline - invalidation
        if height <= 0:
            return abstain(context, "pattern_height_nonpositive")
        pivots = (
            first,
            _pivot_at(fit, neckline_index, PatternPivotKind.HIGH, config.pivot_width),
            second,
        )
        line = _scalar_line(
            neckline, PatternLineRole.NECKLINE, fit, first.source_index, line_tolerance
        )
        geometry = PatternGeometry(
            pattern_type="double_bottom",
            timeframe=Timeframe.M15,
            pivots=pivots,
            neckline=line,
            upper_line=None,
            lower_line=None,
            apex_index=None,
            formation_start=fit[first.source_index].close_time,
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
            measured_value=neckline + height,
            ttl_seconds=config.anchor_ttl_seconds,
            side=Side.LONG,
        )
        return _emit(context, self.detector_id, geometry, anchors, config, Side.LONG)


@dataclass(frozen=True)
class InverseHeadShouldersStructureDetector:
    produced_anchor_kinds: ClassVar[frozenset[str]] = (
        DoubleTopStructureDetector.produced_anchor_kinds
    )
    detector_id: str = "c1_inverse_head_shoulders_structure"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE

    def evaluate(self, context: DetectionContext) -> SignalDetection | None:
        common = _common(context)
        if common is None:
            return None
        fit, trigger, atr, config, config_fingerprint = common
        start = max(0, len(fit) - config.formation_lookback)
        lows = right_confirmed_pivots(
            fit, PatternPivotKind.LOW, config.pivot_width, start_index=start
        )
        if len(lows) < 3:
            return abstain(context, "pivot_lows_insufficient")
        left, head, right = lows[-3:]
        left_gap = head.source_index - left.source_index
        right_gap = right.source_index - head.source_index
        shoulder_age = len(fit) - 1 - right.source_index
        if (
            left_gap < config.head_min_separation
            or right_gap < config.head_min_separation
            or shoulder_age > config.head_max_age
        ):
            separation_below_min = (
                left_gap < config.head_min_separation
                or right_gap < config.head_min_separation
            )
            return abstain(
                context,
                "shoulder_separation_below_min"
                if separation_below_min
                else "shoulder_age_above_max",
                margin=(
                    (
                        min(left_gap, right_gap) / config.head_min_separation
                        if config.head_min_separation > 0
                        else None
                    )
                    if separation_below_min
                    else (
                        config.head_max_age / shoulder_age
                        if shoulder_age > 0
                        else None
                    )
                ),
            )
        head_margin = config.head_margin_atr * atr
        if not (
            head.price < left.price - head_margin
            and head.price < right.price - head_margin
        ):
            return abstain(
                context,
                "head_not_below_shoulders",
                margin=(
                    (min(left.price, right.price) - head.price) / head_margin
                    if head_margin > 0
                    else None
                ),
            )
        shoulder_tolerance = max(
            config.shoulder_tolerance_atr * atr,
            config.shoulder_tolerance_fraction * head.price,
        )
        shoulder_gap = abs(left.price - right.price)
        if shoulder_gap > shoulder_tolerance:
            return abstain(
                context,
                "shoulders_not_level_within_tolerance",
                margin=(
                    shoulder_tolerance / shoulder_gap if shoulder_gap > 0 else None
                ),
            )
        if not _prior_downtrend(fit, left.source_index, config, atr):
            return abstain(context, "no_prior_downtrend")
        crest1_index = max(
            range(left.source_index, head.source_index + 1),
            key=lambda index: fit[index].high,
        )
        crest2_index = max(
            range(head.source_index, right.source_index + 1),
            key=lambda index: fit[index].high,
        )
        neckline = (fit[crest1_index].high + fit[crest2_index].high) / 2.0
        line_tolerance = config.neckline_tolerance_atr * atr
        if trigger.close <= neckline + line_tolerance:
            return abstain(context, "no_neckline_breakout")
        height = neckline - head.price
        if height <= 0:
            return abstain(context, "pattern_height_nonpositive")
        pivots = (
            left,
            _pivot_at(fit, crest1_index, PatternPivotKind.HIGH, config.pivot_width),
            head,
            _pivot_at(fit, crest2_index, PatternPivotKind.HIGH, config.pivot_width),
            right,
        )
        line = _scalar_line(
            neckline, PatternLineRole.NECKLINE, fit, left.source_index, line_tolerance
        )
        geometry = PatternGeometry(
            pattern_type="inverse_head_shoulders",
            timeframe=Timeframe.M15,
            pivots=pivots,
            neckline=line,
            upper_line=None,
            lower_line=None,
            apex_index=None,
            formation_start=fit[left.source_index].close_time,
            formation_end=fit[-1].close_time,
            break_bar_close_time=trigger.close_time,
            atr_at_confirmation=atr,
            config_fingerprint=config_fingerprint,
        )
        anchors = _anchors(
            context,
            geometry,
            neckline_value=neckline,
            invalidation_value=right.price,
            tolerance=line_tolerance,
            measured_value=neckline + height,
            ttl_seconds=config.anchor_ttl_seconds,
            side=Side.LONG,
        )
        return _emit(context, self.detector_id, geometry, anchors, config, Side.LONG)


@dataclass(frozen=True)
class FallingWedgeStructureDetector:
    produced_anchor_kinds: ClassVar[frozenset[str]] = (
        RisingWedgeStructureDetector.produced_anchor_kinds
    )
    detector_id: str = "c1_falling_wedge_structure"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE

    def evaluate(self, context: DetectionContext) -> SignalDetection | None:
        common = _common(context)
        if common is None:
            return None
        fit, trigger, atr, config, config_fingerprint = common
        start = max(0, len(fit) - config.formation_lookback)
        highs = right_confirmed_pivots(
            fit, PatternPivotKind.HIGH, config.pivot_width, start_index=start
        )[-4:]
        lows = right_confirmed_pivots(
            fit, PatternPivotKind.LOW, config.pivot_width, start_index=start
        )[-4:]
        if len(highs) < 3 or len(lows) < 3:
            return abstain(context, "wedge_pivots_insufficient")
        line_tolerance = config.neckline_tolerance_atr * atr
        upper = fit_pattern_line(
            highs,
            PatternLineRole.RESISTANCE,
            fit_start=fit[start].close_time,
            fit_end=fit[-1].close_time,
            tolerance_price=line_tolerance,
            confirmation_index=len(fit),
        )
        lower = fit_pattern_line(
            lows,
            PatternLineRole.SUPPORT,
            fit_start=fit[start].close_time,
            fit_end=fit[-1].close_time,
            tolerance_price=line_tolerance,
            confirmation_index=len(fit),
        )
        if upper is None or lower is None:
            return abstain(context, "wedge_line_unavailable")
        threshold = config.wedge_slope_threshold_atr * atr
        if not (
            upper.slope_per_bar < -threshold
            and lower.slope_per_bar < -threshold
            and upper.slope_per_bar < lower.slope_per_bar
        ):
            # mirror of the rising wedge: the DESCENT rate is measured against the same dial
            slope_ratios = [
                -slope / threshold
                for slope in (upper.slope_per_bar, lower.slope_per_bar)
                if threshold > 0 and -slope <= threshold
            ]
            return abstain(
                context,
                "no_falling_wedge_slope",
                margin=min(slope_ratios) if slope_ratios else None,
            )
        apex = pattern_apex_index(upper, lower)
        apex_horizon_limit = len(fit) - 1 + config.apex_max_horizon_bars
        if apex is None or apex <= len(fit) - 1 or apex > apex_horizon_limit:
            # the lines never converge, or converge behind the confirmation bar / beyond the horizon dial
            # only the horizon dial carries a ratio; the other two causes are absences
            apex_distance = apex - (len(fit) - 1) if apex is not None else 0.0
            return abstain(
                context,
                "apex_missing"
                if apex is None
                else "apex_behind_confirmation"
                if apex <= len(fit) - 1
                else "apex_beyond_horizon",
                margin=(
                    config.apex_max_horizon_bars / apex_distance
                    if apex is not None
                    and apex > apex_horizon_limit
                    and apex_distance > 0
                    else None
                ),
            )
        resistance_at_break = upper.value_at(len(fit))
        lower_at_break = lower.value_at(len(fit))
        if trigger.close <= resistance_at_break + line_tolerance:
            return abstain(context, "no_neckline_breakout")
        if resistance_at_break <= lower_at_break:
            return abstain(context, "wedge_lines_crossed")
        formation_start_index = min(highs[0].source_index, lows[0].source_index)
        if not _prior_downtrend(fit, formation_start_index, config, atr):
            return abstain(context, "no_prior_downtrend")
        geometry = PatternGeometry(
            pattern_type="falling_wedge",
            timeframe=Timeframe.M15,
            pivots=tuple(
                sorted(highs + lows, key=lambda item: (item.source_index, item.kind.value))
            ),
            neckline=upper,
            upper_line=upper,
            lower_line=lower,
            apex_index=apex,
            formation_start=fit[formation_start_index].close_time,
            formation_end=fit[-1].close_time,
            break_bar_close_time=trigger.close_time,
            atr_at_confirmation=atr,
            config_fingerprint=config_fingerprint,
        )
        anchors = _anchors(
            context,
            geometry,
            neckline_value=resistance_at_break,
            invalidation_value=lower_at_break,
            tolerance=line_tolerance,
            measured_value=None,
            ttl_seconds=config.anchor_ttl_seconds,
            side=Side.LONG,
        )
        return _emit(context, self.detector_id, geometry, anchors, config, Side.LONG)


__all__ = [
    "DoubleBottomStructureDetector",
    "DoubleTopStructureDetector",
    "FallingWedgeStructureDetector",
    "HeadShouldersStructureDetector",
    "InverseHeadShouldersStructureDetector",
    "PATTERN_INVALIDITY",
    "RisingWedgeStructureDetector",
]
