"""Closed-M15 topping-pattern detectors for the C1 short-only weapon."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import ClassVar, Mapping, Optional, Sequence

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
    DOUBLE_PATTERN_REJECTS,
    HEAD_SHOULDERS_REJECTS,
    WEDGE_REJECTS,
    DoublePatternSolution,
    HeadShouldersSolution,
    MirrorAxis,
    MirrorReject,
    PatternGeometry,
    PatternLine,
    PatternLineRole,
    PatternPivot,
    PatternPivotKind,
    WedgeSolution,
    directional_prior_trend,
    pattern_config_fingerprint,
    solve_double_pattern,
    solve_head_shoulders,
    solve_wedge,
    warmed_wilder_atr,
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
PRIOR_UPTREND_LOOKBACK_SECONDS = 3 * 60 * 60
PRIOR_UPTREND_LOOKBACK_DEFAULT = bars_in(PRIOR_UPTREND_LOOKBACK_SECONDS, Timeframe.M15)
#: 11.25h — 구 리터럴 45봉 @M15
PATTERN_APEX_MAX_HORIZON_BARS_SECONDS = 675 * 60
PATTERN_APEX_MAX_HORIZON_BARS_DEFAULT = bars_in(PATTERN_APEX_MAX_HORIZON_BARS_SECONDS, Timeframe.M15)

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
            context, "pattern_formation_lookback", PATTERN_FORMATION_LOOKBACK_DEFAULT, lower=20, upper=200
        ),
        pivot_width=integer_parameter(
            context, "pattern_pivot_width", 3, lower=1, upper=10
        ),
        atr_period=integer_parameter(
            context, "pattern_atr_period", 14, lower=2, upper=100
        ),
        prior_lookback=integer_parameter(
            context, "prior_uptrend_lookback", PRIOR_UPTREND_LOOKBACK_DEFAULT, lower=4, upper=100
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
            context, "pattern_apex_max_horizon_bars", PATTERN_APEX_MAX_HORIZON_BARS_DEFAULT, lower=1, upper=500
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


def _prior_trend(
    fit: Sequence[CandleBar],
    formation_start_index: int,
    config: _Configuration,
    atr: float,
    axis: MirrorAxis,
) -> bool:
    """선행 추세 판정 — **반전형**이므로 천장형은 선행 상승을, 바닥형은 선행 하락을 요구한다."""
    return directional_prior_trend(
        fit,
        formation_start_index,
        rising=axis is MirrorAxis.BEARISH,
        lookback=config.prior_lookback,
        min_move_atr=config.prior_min_move_atr,
        directional_step_fraction=config.prior_directional_step_fraction,
        atr=atr,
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


# 커널의 중립 reject key → 이 detector 의 census 가드 코드명. 코드명은 성과·근접실패 계보의
# 키이므로 **무기 파일에 남는다**(S08 §2 동결) — 커널은 코드명을 모르고, 매핑이 커널의
# ``*_REJECTS`` 전량을 덮는지는 테스트가 잠근다(누락 = KeyError 가 아니라 조립 전 실패).
_DOUBLE_TOP_GUARDS: dict[str, str] = {
    "pivots_insufficient": "pivot_highs_insufficient",
    "separation_below_min": "pivot_separation_below_min",
    "age_above_max": "pivot_age_above_max",
    "pivots_not_equal": "pivots_not_equal_within_tolerance",
    "no_prior_trend": "no_prior_uptrend",
    "no_break": "no_neckline_breakdown",
}
_DOUBLE_BOTTOM_GUARDS: dict[str, str] = {
    "pivots_insufficient": "pivot_lows_insufficient",
    "separation_below_min": "pivot_separation_below_min",
    "age_above_max": "pivot_age_above_max",
    "pivots_not_equal": "pivots_not_equal_within_tolerance",
    "no_prior_trend": "no_prior_downtrend",
    "no_break": "no_neckline_breakout",
}
_HEAD_SHOULDERS_GUARDS: dict[str, str] = {
    "pivots_insufficient": "pivot_highs_insufficient",
    "separation_below_min": "shoulder_separation_below_min",
    "age_above_max": "shoulder_age_above_max",
    "head_not_beyond_shoulders": "head_not_above_shoulders",
    "shoulders_not_level": "shoulders_not_level_within_tolerance",
    "no_prior_trend": "no_prior_uptrend",
    "no_break": "no_neckline_breakdown",
}
_INVERSE_HEAD_SHOULDERS_GUARDS: dict[str, str] = {
    "pivots_insufficient": "pivot_lows_insufficient",
    "separation_below_min": "shoulder_separation_below_min",
    "age_above_max": "shoulder_age_above_max",
    "head_not_beyond_shoulders": "head_not_below_shoulders",
    "shoulders_not_level": "shoulders_not_level_within_tolerance",
    "no_prior_trend": "no_prior_downtrend",
    "no_break": "no_neckline_breakout",
}
_RISING_WEDGE_GUARDS: dict[str, str] = {
    "pivots_insufficient": "wedge_pivots_insufficient",
    "line_unavailable": "wedge_line_unavailable",
    "no_wedge_slope": "no_rising_wedge_slope",
    "apex_missing": "apex_missing",
    "apex_behind_confirmation": "apex_behind_confirmation",
    "apex_beyond_horizon": "apex_beyond_horizon",
    "no_break": "no_neckline_breakdown",
    "lines_crossed": "wedge_lines_crossed",
    "no_prior_trend": "no_prior_uptrend",
}
_FALLING_WEDGE_GUARDS: dict[str, str] = {
    "pivots_insufficient": "wedge_pivots_insufficient",
    "line_unavailable": "wedge_line_unavailable",
    "no_wedge_slope": "no_falling_wedge_slope",
    "apex_missing": "apex_missing",
    "apex_behind_confirmation": "apex_behind_confirmation",
    "apex_beyond_horizon": "apex_beyond_horizon",
    "no_break": "no_neckline_breakout",
    "lines_crossed": "wedge_lines_crossed",
    "no_prior_trend": "no_prior_downtrend",
}

#: (detector_id → 매핑, 커널 key 집합) — 전수성 계약의 SSOT (테스트가 읽는다).
MIRROR_GUARD_MAPS: tuple[tuple[str, dict[str, str], frozenset[str]], ...] = (
    ("c1_double_top_structure", _DOUBLE_TOP_GUARDS, DOUBLE_PATTERN_REJECTS),
    ("c1_double_bottom_structure", _DOUBLE_BOTTOM_GUARDS, DOUBLE_PATTERN_REJECTS),
    ("c1_head_shoulders_structure", _HEAD_SHOULDERS_GUARDS, HEAD_SHOULDERS_REJECTS),
    (
        "c1_inverse_head_shoulders_structure",
        _INVERSE_HEAD_SHOULDERS_GUARDS,
        HEAD_SHOULDERS_REJECTS,
    ),
    ("c1_rising_wedge_structure", _RISING_WEDGE_GUARDS, WEDGE_REJECTS),
    ("c1_falling_wedge_structure", _FALLING_WEDGE_GUARDS, WEDGE_REJECTS),
)


def _reject(
    context: DetectionContext, guards: Mapping[str, str], reject: MirrorReject
) -> None:
    """커널의 중립 key 를 이 무기의 census 코드로 옮겨 기권한다 (마진은 그대로 탄다)."""
    return abstain(context, guards[reject.key], margin=reject.margin)


def _solve_double(
    context: DetectionContext, axis: MirrorAxis
) -> tuple[object, ...] | None:
    common = _common(context)
    if common is None:
        return None
    fit, trigger, atr, config, config_fingerprint = common
    outcome = solve_double_pattern(
        fit,
        trigger,
        axis=axis,
        atr=atr,
        formation_lookback=config.formation_lookback,
        pivot_width=config.pivot_width,
        min_separation=config.double_min_separation,
        max_age=config.double_max_age,
        tolerance_atr=config.double_tolerance_atr,
        tolerance_fraction=config.double_tolerance_fraction,
        neckline_tolerance_atr=config.neckline_tolerance_atr,
        prior_trend=lambda index: _prior_trend(fit, index, config, atr, axis),
    )
    return fit, trigger, atr, config, config_fingerprint, outcome


def _solve_head_shoulders(
    context: DetectionContext, axis: MirrorAxis
) -> tuple[object, ...] | None:
    common = _common(context)
    if common is None:
        return None
    fit, trigger, atr, config, config_fingerprint = common
    outcome = solve_head_shoulders(
        fit,
        trigger,
        axis=axis,
        atr=atr,
        formation_lookback=config.formation_lookback,
        pivot_width=config.pivot_width,
        min_separation=config.head_min_separation,
        max_age=config.head_max_age,
        head_margin_atr=config.head_margin_atr,
        shoulder_tolerance_atr=config.shoulder_tolerance_atr,
        shoulder_tolerance_fraction=config.shoulder_tolerance_fraction,
        neckline_tolerance_atr=config.neckline_tolerance_atr,
        prior_trend=lambda index: _prior_trend(fit, index, config, atr, axis),
    )
    return fit, trigger, atr, config, config_fingerprint, outcome


def _solve_wedge(context: DetectionContext, axis: MirrorAxis) -> tuple[object, ...] | None:
    common = _common(context)
    if common is None:
        return None
    fit, trigger, atr, config, config_fingerprint = common
    outcome = solve_wedge(
        fit,
        trigger,
        axis=axis,
        atr=atr,
        formation_lookback=config.formation_lookback,
        pivot_width=config.pivot_width,
        slope_threshold_atr=config.wedge_slope_threshold_atr,
        apex_max_horizon_bars=config.apex_max_horizon_bars,
        neckline_tolerance_atr=config.neckline_tolerance_atr,
        prior_trend=lambda index: _prior_trend(fit, index, config, atr, axis),
    )
    return fit, trigger, atr, config, config_fingerprint, outcome


def _double_geometry(
    fit: Sequence[CandleBar],
    trigger: CandleBar,
    config: _Configuration,
    config_fingerprint: str,
    solution: DoublePatternSolution,
    *,
    axis: MirrorAxis,
    atr: float,
    pattern_type: str,
) -> PatternGeometry:
    pivots = (
        solution.first,
        _pivot_at(fit, solution.neckline_index, axis.counter_kind, config.pivot_width),
        solution.second,
    )
    line = _scalar_line(
        solution.neckline,
        PatternLineRole.NECKLINE,
        fit,
        solution.first.source_index,
        solution.line_tolerance,
    )
    return PatternGeometry(
        pattern_type=pattern_type,
        timeframe=Timeframe.M15,
        pivots=pivots,
        neckline=line,
        upper_line=None,
        lower_line=None,
        apex_index=None,
        formation_start=fit[solution.first.source_index].close_time,
        formation_end=fit[-1].close_time,
        break_bar_close_time=trigger.close_time,
        atr_at_confirmation=atr,
        config_fingerprint=config_fingerprint,
    )


def _head_shoulders_geometry(
    fit: Sequence[CandleBar],
    trigger: CandleBar,
    config: _Configuration,
    config_fingerprint: str,
    solution: HeadShouldersSolution,
    *,
    axis: MirrorAxis,
    atr: float,
    pattern_type: str,
) -> PatternGeometry:
    first_index, second_index = solution.counter_indices
    pivots = (
        solution.left,
        _pivot_at(fit, first_index, axis.counter_kind, config.pivot_width),
        solution.head,
        _pivot_at(fit, second_index, axis.counter_kind, config.pivot_width),
        solution.right,
    )
    line = _scalar_line(
        solution.neckline,
        PatternLineRole.NECKLINE,
        fit,
        solution.left.source_index,
        solution.line_tolerance,
    )
    return PatternGeometry(
        pattern_type=pattern_type,
        timeframe=Timeframe.M15,
        pivots=pivots,
        neckline=line,
        upper_line=None,
        lower_line=None,
        apex_index=None,
        formation_start=fit[solution.left.source_index].close_time,
        formation_end=fit[-1].close_time,
        break_bar_close_time=trigger.close_time,
        atr_at_confirmation=atr,
        config_fingerprint=config_fingerprint,
    )


def _wedge_geometry(
    fit: Sequence[CandleBar],
    trigger: CandleBar,
    config_fingerprint: str,
    solution: WedgeSolution,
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
class DoubleTopStructureDetector:
    produced_anchor_kinds: ClassVar[frozenset[str]] = frozenset(
        {"pattern_neckline", "pattern_invalidity", "measured_move"}
    )
    detector_id: str = "c1_double_top_structure"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE

    def evaluate(self, context: DetectionContext) -> SignalDetection | None:
        solved = _solve_double(context, MirrorAxis.BEARISH)
        if solved is None:
            return None
        fit, trigger, atr, config, config_fingerprint, outcome = solved
        if isinstance(outcome, MirrorReject):
            return _reject(context, _DOUBLE_TOP_GUARDS, outcome)
        height = outcome.height
        if height <= 0 or outcome.neckline - height <= 0:
            return abstain(context, "pattern_height_nonpositive")
        geometry = _double_geometry(
            fit,
            trigger,
            config,
            config_fingerprint,
            outcome,
            axis=MirrorAxis.BEARISH,
            atr=atr,
            pattern_type="double_top",
        )
        anchors = _anchors(
            context,
            geometry,
            neckline_value=outcome.neckline,
            invalidation_value=outcome.invalidation,
            tolerance=outcome.line_tolerance,
            measured_value=outcome.neckline - height,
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
        solved = _solve_head_shoulders(context, MirrorAxis.BEARISH)
        if solved is None:
            return None
        fit, trigger, atr, config, config_fingerprint, outcome = solved
        if isinstance(outcome, MirrorReject):
            return _reject(context, _HEAD_SHOULDERS_GUARDS, outcome)
        height = outcome.height
        if height <= 0 or outcome.neckline - height <= 0:
            return abstain(context, "pattern_height_nonpositive")
        geometry = _head_shoulders_geometry(
            fit,
            trigger,
            config,
            config_fingerprint,
            outcome,
            axis=MirrorAxis.BEARISH,
            atr=atr,
            pattern_type="head_shoulders",
        )
        anchors = _anchors(
            context,
            geometry,
            neckline_value=outcome.neckline,
            invalidation_value=outcome.right.price,
            tolerance=outcome.line_tolerance,
            measured_value=outcome.neckline - height,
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
        solved = _solve_wedge(context, MirrorAxis.BEARISH)
        if solved is None:
            return None
        fit, trigger, atr, config, config_fingerprint, outcome = solved
        if isinstance(outcome, MirrorReject):
            return _reject(context, _RISING_WEDGE_GUARDS, outcome)
        geometry = _wedge_geometry(
            fit,
            trigger,
            config_fingerprint,
            outcome,
            axis=MirrorAxis.BEARISH,
            atr=atr,
            pattern_type="rising_wedge",
        )
        anchors = _anchors(
            context,
            geometry,
            neckline_value=outcome.boundary_at_break,
            # SHORT invalidation = recovery of the upper wedge line (reaction
            # high), not the broken support — mirrors H&S right-shoulder
            # invalidation (판정 3). Using support here put the hard stop just
            # above the breakdown, killing normal retests (grok S1, slice 16).
            invalidation_value=outcome.counter_at_break,
            tolerance=outcome.line_tolerance,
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
        solved = _solve_double(context, MirrorAxis.BULLISH)
        if solved is None:
            return None
        fit, trigger, atr, config, config_fingerprint, outcome = solved
        if isinstance(outcome, MirrorReject):
            return _reject(context, _DOUBLE_BOTTOM_GUARDS, outcome)
        height = outcome.height
        if height <= 0:
            return abstain(context, "pattern_height_nonpositive")
        geometry = _double_geometry(
            fit,
            trigger,
            config,
            config_fingerprint,
            outcome,
            axis=MirrorAxis.BULLISH,
            atr=atr,
            pattern_type="double_bottom",
        )
        anchors = _anchors(
            context,
            geometry,
            neckline_value=outcome.neckline,
            invalidation_value=outcome.invalidation,
            tolerance=outcome.line_tolerance,
            measured_value=outcome.neckline + height,
            ttl_seconds=config.anchor_ttl_seconds,
            side=Side.LONG,
        )
        return _emit(context, self.detector_id, geometry, anchors, config, Side.LONG)


@dataclass(frozen=True)
class InverseHeadShouldersStructureDetector:
    """Price-axis mirror of :class:`HeadShouldersStructureDetector` for LONG reversals."""

    produced_anchor_kinds: ClassVar[frozenset[str]] = (
        DoubleTopStructureDetector.produced_anchor_kinds
    )
    detector_id: str = "c1_inverse_head_shoulders_structure"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE

    def evaluate(self, context: DetectionContext) -> SignalDetection | None:
        solved = _solve_head_shoulders(context, MirrorAxis.BULLISH)
        if solved is None:
            return None
        fit, trigger, atr, config, config_fingerprint, outcome = solved
        if isinstance(outcome, MirrorReject):
            return _reject(context, _INVERSE_HEAD_SHOULDERS_GUARDS, outcome)
        height = outcome.height
        if height <= 0:
            return abstain(context, "pattern_height_nonpositive")
        geometry = _head_shoulders_geometry(
            fit,
            trigger,
            config,
            config_fingerprint,
            outcome,
            axis=MirrorAxis.BULLISH,
            atr=atr,
            pattern_type="inverse_head_shoulders",
        )
        anchors = _anchors(
            context,
            geometry,
            neckline_value=outcome.neckline,
            invalidation_value=outcome.right.price,
            tolerance=outcome.line_tolerance,
            measured_value=outcome.neckline + height,
            ttl_seconds=config.anchor_ttl_seconds,
            side=Side.LONG,
        )
        return _emit(context, self.detector_id, geometry, anchors, config, Side.LONG)


@dataclass(frozen=True)
class FallingWedgeStructureDetector:
    """Price-axis mirror of :class:`RisingWedgeStructureDetector` for LONG breakouts."""

    produced_anchor_kinds: ClassVar[frozenset[str]] = (
        RisingWedgeStructureDetector.produced_anchor_kinds
    )
    detector_id: str = "c1_falling_wedge_structure"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE

    def evaluate(self, context: DetectionContext) -> SignalDetection | None:
        solved = _solve_wedge(context, MirrorAxis.BULLISH)
        if solved is None:
            return None
        fit, trigger, atr, config, config_fingerprint, outcome = solved
        if isinstance(outcome, MirrorReject):
            return _reject(context, _FALLING_WEDGE_GUARDS, outcome)
        geometry = _wedge_geometry(
            fit,
            trigger,
            config_fingerprint,
            outcome,
            axis=MirrorAxis.BULLISH,
            atr=atr,
            pattern_type="falling_wedge",
        )
        anchors = _anchors(
            context,
            geometry,
            neckline_value=outcome.boundary_at_break,
            invalidation_value=outcome.counter_at_break,
            tolerance=outcome.line_tolerance,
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
