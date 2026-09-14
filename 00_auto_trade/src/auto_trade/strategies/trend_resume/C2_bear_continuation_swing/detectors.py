"""Closed-M15 bearish-continuation detectors for the C2 short-only weapon."""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import timedelta
from typing import ClassVar, Mapping, Sequence

from auto_trade.structure.models import LevelRole
from auto_trade.market_data.horizons import bars_in
from auto_trade.market_data.models import (
    CandleBar,
    MarketOverlay,
    MarketRegime,
    Timeframe,
    gating_overlays,
)
from auto_trade.strategies.detector import DetectionContext, DetectorConfigurationError
from auto_trade.strategies.models import (
    AnchorBand,
    AnchorKind,
    EvidenceGroup,
    MicroAnchor,
    Side,
    SignalDetection,
)
from auto_trade.strategies.pattern_primitives import (
    FLAG_REJECTS,
    TRIANGLE_REJECTS,
    FlagSolution,
    MirrorAxis,
    MirrorReject,
    PatternGeometry,
    PatternPivot,
    PatternPivotKind,
    TriangleSolution,
    directional_prior_trend,
    flag_edge_pivots,
    pattern_config_fingerprint,
    solve_flag,
    solve_triangle,
    warmed_wilder_adx,
    warmed_wilder_atr,
    wilder_adx_lookback,
    wilder_lookback,
)
from auto_trade.strategies.primitives import (
    abstain,
    candles,
    detection,
    integer_parameter,
    parameter,
    usable,
)


# ── U9-c 시간 선언 (값 불변) ─────────────────────────────────────────────────────────────
# 이 무기의 분석/수명 창은 **시간**이 SSOT 이고 봉 수는 그 TF 로 파생한다(``horizons.bars_in``,
# 정수 나눗셈). 봉 수만 적힌 선언은 같은 숫자가 TF 마다 다른 시간을 뜻하는데 같은 뜻인 척한다 —
# U9 가 없애는 문제 클래스다. 선언은 다이얼 판독(accessor)이 사는 이 파일이 소유하고 manifest 는
# 파생값을 import 한다(``H1_HISTORY_DEFAULT`` 선례: 두 파일이 각자 숫자를 적으면 그것이 이원화).

#: 11.25h — 구 리터럴 45봉 @M15
PATTERN_FORMATION_LOOKBACK_SECONDS = 675 * 60
PATTERN_FORMATION_LOOKBACK_DEFAULT = bars_in(PATTERN_FORMATION_LOOKBACK_SECONDS, Timeframe.M15)
#: 3h — 구 리터럴 12봉 @M15
PRIOR_DOWNTREND_LOOKBACK_SECONDS = 3 * 60 * 60
PRIOR_DOWNTREND_LOOKBACK_DEFAULT = bars_in(PRIOR_DOWNTREND_LOOKBACK_SECONDS, Timeframe.M15)
#: 2h — 구 리터럴 8봉 @M15
C2_FLAG_POLE_BARS_SECONDS = 2 * 60 * 60
C2_FLAG_POLE_BARS_DEFAULT = bars_in(C2_FLAG_POLE_BARS_SECONDS, Timeframe.M15)
#: 90분 — 구 리터럴 6봉 @M15
C2_FLAG_BARS_SECONDS = 90 * 60
C2_FLAG_BARS_DEFAULT = bars_in(C2_FLAG_BARS_SECONDS, Timeframe.M15)
#: 11.25h — 구 리터럴 45봉 @M15
PATTERN_APEX_MAX_HORIZON_BARS_SECONDS = 675 * 60
PATTERN_APEX_MAX_HORIZON_BARS_DEFAULT = bars_in(PATTERN_APEX_MAX_HORIZON_BARS_SECONDS, Timeframe.M15)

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
            context, "pattern_formation_lookback", PATTERN_FORMATION_LOOKBACK_DEFAULT, lower=20, upper=200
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
            context, "prior_downtrend_lookback", PRIOR_DOWNTREND_LOOKBACK_DEFAULT, lower=4, upper=100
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
            context, "c2_flag_pole_bars", C2_FLAG_POLE_BARS_DEFAULT, lower=3, upper=50
        ),
        flag_bars=integer_parameter(
            context, "c2_flag_bars", C2_FLAG_BARS_DEFAULT, lower=3, upper=50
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
            context, "pattern_apex_max_horizon_bars", PATTERN_APEX_MAX_HORIZON_BARS_DEFAULT, lower=1, upper=500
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


def _prior_trend(
    fit: Sequence[CandleBar],
    formation_start_index: int,
    config: _Configuration,
    atr: float,
    axis: MirrorAxis,
) -> bool:
    """선행 추세 판정 — **지속형**이므로 하락 패턴은 선행 하락을, 상승 패턴은 선행 상승을 요구한다."""
    return directional_prior_trend(
        fit,
        formation_start_index,
        rising=axis is MirrorAxis.BULLISH,
        lookback=config.prior_lookback,
        min_move_atr=config.prior_min_move_atr,
        directional_step_fraction=config.prior_directional_step_fraction,
        atr=atr,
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


# 커널의 중립 reject key → 이 detector 의 census 가드 코드명. 코드명은 근접실패 계보의 키이므로
# **무기 파일에 남는다**(S08 §2 동결). 매핑이 커널의 ``*_REJECTS`` 전량을 덮는지는 테스트가 잠근다.
_BEAR_FLAG_GUARDS: dict[str, str] = {
    "window_below_minimum": "window_below_minimum",
    "no_prior_trend": "no_prior_downtrend",
    "pole_below_min": "pole_below_min",
    "flag_range_above_max": "flag_range_above_max",
    "line_unavailable": "pattern_line_unfit",
    "flag_not_counter_trend": "flag_not_counter_trend",
    "lines_not_parallel": "flag_lines_not_parallel",
    "no_break": "no_neckline_break",
}
_BULL_FLAG_GUARDS: dict[str, str] = {
    "window_below_minimum": "window_below_minimum",
    "no_prior_trend": "no_prior_uptrend",
    "pole_below_min": "pole_below_min",
    "flag_range_above_max": "flag_range_above_max",
    "line_unavailable": "pattern_line_unfit",
    "flag_not_counter_trend": "flag_not_counter_trend",
    "lines_not_parallel": "flag_lines_not_parallel",
    "no_break": "no_neckline_break",
}
_DESCENDING_TRIANGLE_GUARDS: dict[str, str] = {
    "pivots_insufficient": "pivots_insufficient",
    "sloping_side_not_directional": "highs_not_descending",
    "flat_side_not_flat": "lows_not_flat",
    "no_prior_trend": "no_prior_downtrend",
    "line_unavailable": "pattern_line_unfit",
    "flat_line_not_flat": "support_not_flat",
    "sloping_line_not_directional": "resistance_not_descending",
    "apex_out_of_horizon": "apex_out_of_horizon",
    "no_break": "no_neckline_break",
}
_ASCENDING_TRIANGLE_GUARDS: dict[str, str] = {
    "pivots_insufficient": "pivots_insufficient",
    "sloping_side_not_directional": "lows_not_ascending",
    "flat_side_not_flat": "highs_not_flat",
    "no_prior_trend": "no_prior_uptrend",
    "line_unavailable": "pattern_line_unfit",
    "flat_line_not_flat": "resistance_not_flat",
    "sloping_line_not_directional": "support_not_rising",
    "apex_out_of_horizon": "apex_out_of_horizon",
    "no_break": "no_neckline_break",
}

#: (detector_id → 매핑, 커널 key 집합) — 전수성 계약의 SSOT (테스트가 읽는다).
MIRROR_GUARD_MAPS: tuple[tuple[str, dict[str, str], frozenset[str]], ...] = (
    ("c2_bear_flag_structure", _BEAR_FLAG_GUARDS, FLAG_REJECTS),
    ("c2_bull_flag_structure", _BULL_FLAG_GUARDS, FLAG_REJECTS),
    (
        "c2_descending_triangle_structure",
        _DESCENDING_TRIANGLE_GUARDS,
        TRIANGLE_REJECTS,
    ),
    ("c2_ascending_triangle_structure", _ASCENDING_TRIANGLE_GUARDS, TRIANGLE_REJECTS),
)


def _reject(
    context: DetectionContext, guards: Mapping[str, str], reject: MirrorReject
) -> None:
    """커널의 중립 key 를 이 무기의 census 코드로 옮겨 기권한다 (마진은 그대로 탄다)."""
    return abstain(context, guards[reject.key], margin=reject.margin)


def _solve_flag(context: DetectionContext, axis: MirrorAxis) -> tuple[object, ...] | None:
    common = _common(context)
    if common is None:
        return None
    fit, trigger, atr, adx, config, config_fingerprint = common
    outcome = solve_flag(
        fit,
        trigger,
        axis=axis,
        atr=atr,
        prior_lookback=config.prior_lookback,
        pole_bars=config.flag_pole_bars,
        flag_bars=config.flag_bars,
        pole_min_atr=config.flag_pole_min_atr,
        max_range_atr=config.flag_max_range_atr,
        parallel_tolerance_atr=config.flag_parallel_tolerance_atr,
        neckline_tolerance_atr=config.neckline_tolerance_atr,
        prior_trend=lambda index: _prior_trend(fit, index, config, atr, axis),
    )
    return fit, trigger, atr, adx, config, config_fingerprint, outcome


def _solve_triangle(
    context: DetectionContext, axis: MirrorAxis
) -> tuple[object, ...] | None:
    common = _common(context)
    if common is None:
        return None
    fit, trigger, atr, adx, config, config_fingerprint = common
    outcome = solve_triangle(
        fit,
        trigger,
        axis=axis,
        atr=atr,
        formation_lookback=config.formation_lookback,
        pivot_width=config.pivot_width,
        flat_tolerance_atr=config.triangle_low_tolerance_atr,
        flat_slope_atr=config.triangle_support_slope_atr,
        directional_slope_atr=config.triangle_resistance_slope_atr,
        apex_max_horizon_bars=config.apex_max_horizon_bars,
        neckline_tolerance_atr=config.neckline_tolerance_atr,
        prior_trend=lambda index: _prior_trend(fit, index, config, atr, axis),
    )
    return fit, trigger, atr, adx, config, config_fingerprint, outcome


def _flag_geometry(
    fit: Sequence[CandleBar],
    trigger: CandleBar,
    config_fingerprint: str,
    solution: FlagSolution,
    *,
    axis: MirrorAxis,
    atr: float,
    pattern_type: str,
) -> PatternGeometry:
    confirmation_index = len(fit) - 1
    upper_pivots = flag_edge_pivots(fit, solution.flag_start, PatternPivotKind.HIGH)
    lower_pivots = flag_edge_pivots(fit, solution.flag_start, PatternPivotKind.LOW)
    pivots = (
        _pivot_at(fit, solution.pole_start, axis.pivot_kind, confirmation_index),
        _pivot_at(fit, solution.pole_end, axis.counter_kind, confirmation_index),
        upper_pivots[0],
        lower_pivots[0],
        upper_pivots[1],
        lower_pivots[1],
    )
    return PatternGeometry(
        pattern_type=pattern_type,
        timeframe=Timeframe.M15,
        pivots=pivots,
        neckline=axis.boundary_line(solution.upper, solution.lower),
        upper_line=solution.upper,
        lower_line=solution.lower,
        apex_index=None,
        formation_start=fit[solution.pole_start].close_time,
        formation_end=fit[-1].close_time,
        break_bar_close_time=trigger.close_time,
        atr_at_confirmation=atr,
        config_fingerprint=config_fingerprint,
    )


def _triangle_geometry(
    fit: Sequence[CandleBar],
    trigger: CandleBar,
    config_fingerprint: str,
    solution: TriangleSolution,
    *,
    axis: MirrorAxis,
    atr: float,
    pattern_type: str,
) -> PatternGeometry:
    return PatternGeometry(
        pattern_type=pattern_type,
        timeframe=Timeframe.M15,
        pivots=tuple(
            sorted(
                solution.highs + solution.lows,
                key=lambda item: (item.source_index, item.kind.value),
            )
        ),
        neckline=axis.boundary_line(solution.upper, solution.lower),
        upper_line=solution.upper,
        lower_line=solution.lower,
        apex_index=solution.apex_index,
        formation_start=fit[solution.formation_start_index].close_time,
        formation_end=fit[-1].close_time,
        break_bar_close_time=trigger.close_time,
        atr_at_confirmation=atr,
        config_fingerprint=config_fingerprint,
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
        solved = _solve_flag(context, MirrorAxis.BEARISH)
        if solved is None:
            return None
        fit, trigger, atr, adx, config, config_fingerprint, outcome = solved
        if isinstance(outcome, MirrorReject):
            return _reject(context, _BEAR_FLAG_GUARDS, outcome)
        measured = outcome.neckline - outcome.pole_length
        if measured <= 0:
            return abstain(context, "measured_move_nonpositive")
        geometry = _flag_geometry(
            fit,
            trigger,
            config_fingerprint,
            outcome,
            axis=MirrorAxis.BEARISH,
            atr=atr,
            pattern_type="bear_flag",
        )
        anchors = _anchors(
            context,
            geometry,
            neckline_value=outcome.neckline,
            invalidation_value=outcome.invalidation,
            tolerance=outcome.line_tolerance,
            measured_value=measured,
            ttl_seconds=config.anchor_ttl_seconds,
        )
        return _emit(
            context,
            self.detector_id,
            geometry,
            anchors,
            adx,
            _volume_ratio(fit, outcome.pole_start),
            config,
        )


@dataclass(frozen=True)
class DescendingTriangleStructureDetector:
    produced_anchor_kinds: ClassVar[frozenset[str]] = BearFlagStructureDetector.produced_anchor_kinds
    detector_id: str = "c2_descending_triangle_structure"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE

    def evaluate(self, context: DetectionContext) -> SignalDetection | None:
        solved = _solve_triangle(context, MirrorAxis.BEARISH)
        if solved is None:
            return None
        fit, trigger, atr, adx, config, config_fingerprint, outcome = solved
        if isinstance(outcome, MirrorReject):
            return _reject(context, _DESCENDING_TRIANGLE_GUARDS, outcome)
        height = outcome.height
        measured = outcome.neckline - height
        if height <= 0 or measured <= 0:
            return abstain(context, "measured_move_nonpositive")
        geometry = _triangle_geometry(
            fit,
            trigger,
            config_fingerprint,
            outcome,
            axis=MirrorAxis.BEARISH,
            atr=atr,
            pattern_type="descending_triangle",
        )
        anchors = _anchors(
            context,
            geometry,
            neckline_value=outcome.neckline,
            invalidation_value=outcome.invalidation,
            tolerance=outcome.line_tolerance,
            measured_value=measured,
            ttl_seconds=config.anchor_ttl_seconds,
        )
        return _emit(
            context,
            self.detector_id,
            geometry,
            anchors,
            adx,
            _volume_ratio(fit, outcome.formation_start_index),
            config,
        )


@dataclass(frozen=True)
class BullFlagStructureDetector:
    """Price-axis mirror of :class:`BearFlagStructureDetector` for LONG continuations."""

    produced_anchor_kinds: ClassVar[frozenset[str]] = (
        BearFlagStructureDetector.produced_anchor_kinds
    )
    detector_id: str = "c2_bull_flag_structure"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE

    def evaluate(self, context: DetectionContext) -> SignalDetection | None:
        solved = _solve_flag(context, MirrorAxis.BULLISH)
        if solved is None:
            return None
        fit, trigger, atr, adx, config, config_fingerprint, outcome = solved
        if isinstance(outcome, MirrorReject):
            return _reject(context, _BULL_FLAG_GUARDS, outcome)
        measured = outcome.neckline + outcome.pole_length
        geometry = _flag_geometry(
            fit,
            trigger,
            config_fingerprint,
            outcome,
            axis=MirrorAxis.BULLISH,
            atr=atr,
            pattern_type="bull_flag",
        )
        anchors = _anchors(
            context,
            geometry,
            neckline_value=outcome.neckline,
            invalidation_value=outcome.invalidation,
            tolerance=outcome.line_tolerance,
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
            _volume_ratio(fit, outcome.pole_start),
            config,
            Side.LONG,
        )


@dataclass(frozen=True)
class AscendingTriangleStructureDetector:
    """Price-axis mirror of :class:`DescendingTriangleStructureDetector` for LONG breakouts."""

    produced_anchor_kinds: ClassVar[frozenset[str]] = (
        BearFlagStructureDetector.produced_anchor_kinds
    )
    detector_id: str = "c2_ascending_triangle_structure"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE

    def evaluate(self, context: DetectionContext) -> SignalDetection | None:
        solved = _solve_triangle(context, MirrorAxis.BULLISH)
        if solved is None:
            return None
        fit, trigger, atr, adx, config, config_fingerprint, outcome = solved
        if isinstance(outcome, MirrorReject):
            return _reject(context, _ASCENDING_TRIANGLE_GUARDS, outcome)
        height = outcome.height
        measured = outcome.neckline + height
        if height <= 0:
            return abstain(context, "pattern_height_nonpositive")
        geometry = _triangle_geometry(
            fit,
            trigger,
            config_fingerprint,
            outcome,
            axis=MirrorAxis.BULLISH,
            atr=atr,
            pattern_type="ascending_triangle",
        )
        anchors = _anchors(
            context,
            geometry,
            neckline_value=outcome.neckline,
            invalidation_value=outcome.invalidation,
            tolerance=outcome.line_tolerance,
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
            _volume_ratio(fit, outcome.formation_start_index),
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
