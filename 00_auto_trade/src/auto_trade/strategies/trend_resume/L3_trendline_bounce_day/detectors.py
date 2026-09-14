"""Causal constrained-log trendline bounce evidence for L3."""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from datetime import timedelta
from typing import ClassVar

from auto_trade.structure.models import LevelRole
from auto_trade.market_data.horizons import bars_in
from auto_trade.market_data.models import MarketRegime, Timeframe
from auto_trade.strategies.detector import DetectionContext, DetectorConfigurationError
from auto_trade.strategies.primitives import (
    abstain,
    candles,
    clamp01,
    detection,
    integer_parameter,
    parameter,
    usable,
)
from auto_trade.strategies.models import (
    AnchorBand,
    AnchorKind,
    EvidenceGroup,
    MicroAnchor,
    Side,
    SignalDetection,
)
from auto_trade.strategies.pattern_primitives import warmed_wilder_atr, wilder_lookback


# ── U9-c 시간 선언 (값 불변) ─────────────────────────────────────────────────────────────
# 이 무기의 분석/수명 창은 **시간**이 SSOT 이고 봉 수는 그 TF 로 파생한다(``horizons.bars_in``,
# 정수 나눗셈). 봉 수만 적힌 선언은 같은 숫자가 TF 마다 다른 시간을 뜻하는데 같은 뜻인 척한다 —
# U9 가 없애는 문제 클래스다. 선언은 다이얼 판독(accessor)이 사는 이 파일이 소유하고 manifest 는
# 파생값을 import 한다(``H1_HISTORY_DEFAULT`` 선례: 두 파일이 각자 숫자를 적으면 그것이 이원화).

#: 10h — 구 리터럴 40봉 @M15
TRENDLINE_LOOKBACK_SECONDS = 10 * 60 * 60
TRENDLINE_LOOKBACK_DEFAULT = bars_in(TRENDLINE_LOOKBACK_SECONDS, Timeframe.M15)
#: 5h — 구 리터럴 20봉 @M15
TRENDLINE_VOLUME_LOOKBACK_SECONDS = 5 * 60 * 60
TRENDLINE_VOLUME_LOOKBACK_DEFAULT = bars_in(TRENDLINE_VOLUME_LOOKBACK_SECONDS, Timeframe.M15)

_STRATEGY = "L3_trendline_bounce_day"


@dataclass(frozen=True)
class TrendlineGeometry:
    timeframe: Timeframe
    slope_log_per_bar: float
    intercept_log: float
    fit_bars: int
    projected_bar_index: int
    touch_count: int
    tolerance_price: float
    atr_at_confirmation: float
    swing_width: int
    minimum_touches: int
    slope_steps: int
    fit_tolerance_atr: float

    def __post_init__(self) -> None:
        if not isinstance(self.timeframe, Timeframe):
            raise ValueError("trendline timeframe must be a Timeframe")
        for name in ("slope_log_per_bar", "intercept_log"):
            if not math.isfinite(getattr(self, name)):
                raise ValueError(f"trendline {name} must be finite")
        for name in (
            "fit_bars",
            "projected_bar_index",
            "touch_count",
            "swing_width",
            "minimum_touches",
            "slope_steps",
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"trendline {name} must be an integer")
        if self.fit_bars < 2:
            raise ValueError("trendline fit_bars must be at least two")
        if self.projected_bar_index < self.fit_bars:
            raise ValueError("trendline projection cannot precede the fitted window")
        if self.touch_count < 2:
            raise ValueError("trendline touch_count must be at least two")
        if self.swing_width < 1 or self.minimum_touches < 2:
            raise ValueError("trendline pivot and touch configuration is invalid")
        if self.slope_steps < 1 or self.slope_steps % 2 == 0:
            raise ValueError("trendline slope_steps must be positive and odd")
        for name in ("tolerance_price", "atr_at_confirmation"):
            value = getattr(self, name)
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"trendline {name} must be finite and positive")
        if not math.isfinite(self.fit_tolerance_atr) or self.fit_tolerance_atr <= 0:
            raise ValueError("trendline fit_tolerance_atr must be finite and positive")
        projected = self.value_at(self.projected_bar_index)
        if not math.isfinite(projected) or projected <= 0:
            raise ValueError("trendline projected value must be finite and positive")

    def value_at(self, bar_index: int) -> float:
        if isinstance(bar_index, bool) or not isinstance(bar_index, int) or bar_index < 0:
            raise ValueError("trendline bar_index must be a non-negative integer")
        try:
            return math.exp(self.slope_log_per_bar * bar_index + self.intercept_log)
        except OverflowError:
            return math.inf


def _pivots(values: tuple[float, ...], width: int, *, support: bool) -> tuple[int, ...]:
    found = []
    for index in range(width, len(values) - width):
        center = values[index]
        neighbours = values[index - width : index] + values[index + 1 : index + width + 1]
        if support and all(center < value for value in neighbours):
            found.append(index)
        if not support and all(center > value for value in neighbours):
            found.append(index)
    return tuple(found)


def _ols(xs: tuple[int, ...], ys: tuple[float, ...]) -> float | None:
    if len(xs) < 2:
        return None
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys[index] for index in xs) / len(xs)
    variance = sum((index - mean_x) ** 2 for index in xs)
    if variance <= 0:
        return None
    return sum((index - mean_x) * (ys[index] - mean_y) for index in xs) / variance


def _fit(
    prices: tuple[float, ...],
    pivots: tuple[int, ...],
    *,
    support: bool,
    tolerance_log: float,
    minimum_touches: int,
    slope_steps: int,
) -> tuple[float, float, int, int] | None:
    logs = tuple(math.log(value) for value in prices)
    seed = _ols(pivots, logs)
    if seed is None:
        return None
    unit = (max(logs) - min(logs)) / max(1, len(logs) - 1)
    span = unit
    if slope_steps == 1 or span == 0:
        slopes = (seed,)
    else:
        step = 2.0 * span / (slope_steps - 1)
        slopes = tuple(seed - span + step * index for index in range(slope_steps))
    best = None
    for slope in slopes:
        offsets = tuple(value - slope * index for index, value in enumerate(logs))
        intercept = min(offsets) if support else max(offsets)
        error = sum(
            (logs[index] - (slope * index + intercept)) ** 2 for index in pivots
        )
        candidate = (error, slope, intercept)
        if best is None or candidate < best:
            best = candidate
    if best is None:
        return None
    _, slope, intercept = best
    touches = 0
    touching = False
    for index, price_log in enumerate(logs):
        current = abs(price_log - (slope * index + intercept)) <= tolerance_log
        if current and not touching:
            touches += 1
        touching = current
    if touches < minimum_touches:
        return None
    return slope, intercept, touches, pivots[0]


def _geometry_fingerprint(geometry: TrendlineGeometry, side: Side) -> str:
    payload = (
        f"{geometry.timeframe.value}:{geometry.slope_log_per_bar:.17g}:"
        f"{geometry.intercept_log:.17g}:{geometry.fit_bars}:"
        f"{geometry.projected_bar_index}:{geometry.touch_count}:"
        f"{geometry.tolerance_price:.17g}:{geometry.atr_at_confirmation:.17g}:"
        f"{geometry.swing_width}:{geometry.minimum_touches}:{geometry.slope_steps}:"
        f"{geometry.fit_tolerance_atr:.17g}:{side.value}"
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:12]


@dataclass(frozen=True)
class TrendlineBounceDetector:
    produced_anchor_kinds: ClassVar[frozenset[str]] = frozenset(
        {AnchorKind.TRENDLINE.value}
    )
    detector_id: str = "trendline_bounce_structure"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE

    def evaluate(self, context: DetectionContext) -> SignalDetection | None:
        if context.strategy.strategy_id != self.strategy_id:
            return None
        max_age = parameter(
            context, "max_frame_age_seconds", 900.0, lower=0.0, upper=3600.0
        )
        if not usable(
            context,
            regimes=frozenset({MarketRegime.TREND, MarketRegime.TRANSITION}),
            max_age_seconds=max_age,
        ):
            return None
        lookback = integer_parameter(
            context, "trendline_lookback", TRENDLINE_LOOKBACK_DEFAULT, lower=20, upper=200
        )
        atr_period = integer_parameter(
            context, "trendline_atr_period", 14, lower=5, upper=50
        )
        available = candles(
            context,
            Timeframe.M15,
            max(lookback + 1, wilder_lookback(atr_period) + 1),
        )
        if available is None:
            return None
        series = available[-(lookback + 1) :]
        fit = tuple(series[-(lookback + 1) : -1])
        trigger = series[-1]
        atr = warmed_wilder_atr(available[:-1], atr_period)
        if atr is None:
            return abstain(context, "atr_unavailable")
        swing_width = integer_parameter(
            context, "trendline_swing_width", 3, lower=2, upper=10
        )
        minimum_touches = integer_parameter(
            context, "trendline_minimum_touches", 3, lower=2, upper=10
        )
        slope_steps = integer_parameter(
            context, "trendline_slope_steps", 41, lower=1, upper=101
        )
        if slope_steps % 2 == 0:
            raise DetectorConfigurationError("trendline_slope_steps must be odd")
        fit_tolerance = parameter(
            context, "trendline_fit_tolerance_atr", 0.5, lower=0.0, upper=2.0
        )
        touch_tolerance = parameter(
            context, "trendline_touch_tolerance_atr", 0.1, lower=0.0, upper=1.0
        )
        reclaim_margin = parameter(
            context, "trendline_reclaim_margin_atr", 0.25, lower=0.0, upper=2.0
        )
        if touch_tolerance >= reclaim_margin:
            raise DetectorConfigurationError(
                "trendline touch tolerance must be below reclaim margin"
            )
        volume_lookback = integer_parameter(
            context, "trendline_volume_lookback", TRENDLINE_VOLUME_LOOKBACK_DEFAULT, lower=5, upper=100
        )
        volume_ratio_minimum = parameter(
            context, "trendline_volume_ratio", 1.2, lower=1.0, upper=10.0,
            lower_inclusive=True,
        )
        if lookback < max(atr_period + 1, volume_lookback, 2 * swing_width + 3):
            raise DetectorConfigurationError(
                "trendline lookback is shorter than dependent detector windows"
            )
        # 품질 형상(바닥 + 터치 수 + 볼륨 비율) 다이얼 — 종전 하드코드 0.45/0.08/5/0.15/2.0 은
        # SPEC 밖이라 변주축이 만질 수 없었다(N9/N10). 레거시 값 그대로 승격.
        quality_base = parameter(
            context, "trendline_quality_base", 0.45, lower=0.0, upper=1.0
        )
        touch_weight = parameter(
            context, "trendline_quality_touch_weight", 0.08, lower=0.0, upper=1.0
        )
        touch_cap = integer_parameter(
            context, "trendline_quality_touch_cap", 5, lower=1, upper=50
        )
        volume_weight = parameter(
            context, "trendline_quality_volume_weight", 0.15, lower=0.0, upper=1.0
        )
        volume_full_scale = parameter(
            context, "trendline_quality_volume_full_scale", 2.0, lower=0.0, upper=100.0
        )
        if len(fit) < volume_lookback:
            return abstain(context, "window_below_minimum")
        baseline = sum(bar.volume for bar in fit[-volume_lookback:]) / volume_lookback
        volume_floor = baseline * volume_ratio_minimum
        if baseline <= 0 or trigger.volume < volume_floor:
            return abstain(
                context,
                "volume_ratio_below_min",
                margin=trigger.volume / volume_floor if volume_floor > 0 else None,
            )

        reference = fit[-1].close
        tolerance_log = fit_tolerance * atr / reference
        lines = []
        # census bookkeeping only (no verdict effect): the furthest stage any side reached, so the
        # abstention below can name the guard instead of one "no bounce" for three different absences
        fitted_any = aligned_any = touched_any = False
        for side, role, support in (
            (Side.LONG, LevelRole.SUPPORT, True),
            (Side.SHORT, LevelRole.RESISTANCE, False),
        ):
            prices = tuple(bar.low if support else bar.high for bar in fit)
            pivots = _pivots(prices, swing_width, support=support)
            fitted = _fit(
                prices,
                pivots,
                support=support,
                tolerance_log=tolerance_log,
                minimum_touches=minimum_touches,
                slope_steps=slope_steps,
            )
            if fitted is None:
                continue
            fitted_any = True
            slope, intercept, touches, anchor_index = fitted
            if (side is Side.LONG and slope < 0) or (side is Side.SHORT and slope > 0):
                continue
            aligned_any = True
            projected_index = len(fit)
            line_value = math.exp(slope * projected_index + intercept)
            tolerance_price = touch_tolerance * atr
            touched = (
                abs(trigger.low - line_value) <= tolerance_price
                if side is Side.LONG
                else abs(trigger.high - line_value) <= tolerance_price
            )
            directional_close = (
                trigger.close > trigger.open
                and trigger.close > line_value + reclaim_margin * atr
                if side is Side.LONG
                else trigger.close < trigger.open
                and trigger.close < line_value - reclaim_margin * atr
            )
            touched_any = touched_any or touched
            if not touched or not directional_close:
                continue
            volume_ratio = trigger.volume / baseline
            quality = clamp01(
                quality_base
                + touch_weight * min(touches, touch_cap)
                + volume_weight * min((volume_ratio - 1.0) / volume_full_scale, 1.0)
            )
            lines.append(
                (
                    quality,
                    side,
                    role,
                    slope,
                    intercept,
                    touches,
                    anchor_index,
                    line_value,
                    tolerance_price,
                    volume_ratio,
                )
            )
        if not lines:
            # neither side offered a fitted line the trigger bar touched and reclaimed — named by the
            # furthest stage reached: no fitted line / slope against the side / not touched / no reclaim close
            return abstain(
                context,
                "no_fitted_trendline"
                if not fitted_any
                else "trendline_slope_against_side"
                if not aligned_any
                else "trendline_not_touched"
                if not touched_any
                else "no_directional_reclaim_close",
            )
        (
            quality,
            side,
            role,
            slope,
            intercept,
            touches,
            anchor_index,
            line_value,
            tolerance_price,
            volume_ratio,
        ) = max(lines, key=lambda item: (item[0], item[1].value))
        geometry = TrendlineGeometry(
            timeframe=Timeframe.M15,
            slope_log_per_bar=slope,
            intercept_log=intercept,
            fit_bars=len(fit),
            projected_bar_index=len(fit),
            touch_count=touches,
            tolerance_price=tolerance_price,
            atr_at_confirmation=atr,
            swing_width=swing_width,
            minimum_touches=minimum_touches,
            slope_steps=slope_steps,
            fit_tolerance_atr=fit_tolerance,
        )
        fingerprint = _geometry_fingerprint(geometry, side)
        expiry = parameter(
            context,
            "trendline_anchor_expiry_seconds",
            14400.0,
            lower=900.0,
            upper=86400.0,
            lower_inclusive=True,
        )
        anchor = MicroAnchor(
            anchor_id=(
                f"trendline:{context.snapshot.symbol}:{Timeframe.M15.value}:"
                f"{side.value}:{fit[-1].close_time.isoformat()}:{fingerprint}"
            ),
            kind=AnchorKind.TRENDLINE,
            symbol=context.snapshot.symbol,
            role=role,
            band=AnchorBand(
                line_value - tolerance_price,
                line_value,
                line_value + tolerance_price,
            ),
            owner_strategy_id=self.strategy_id,
            frame_id=context.snapshot.frame_id,
            source="closed_candle_constrained_log_trendline",
            observed_at=fit[anchor_index].close_time,
            confirmed_at=fit[-1].close_time,
            expires_at=context.evaluated_at + timedelta(seconds=expiry),
            geometry_payload=geometry,
        )
        reliability = parameter(
            context, "trendline_reliability", 0.60, lower=0.0, upper=1.0
        )
        return detection(
            context,
            detector_id=self.detector_id,
            side=side,
            group=self.evidence_group,
            strength=quality,
            reliability=reliability,
            facts={
                "event": "closed_trendline_touch_bounce",
                "touch_count": touches,
                "volume_ratio": volume_ratio,
                "fit_horizon_close_time": fit[-1].close_time.isoformat(),
                "bounce_bar_close_time": trigger.close_time.isoformat(),
            },
            reason="closed candle touched and rejected a causal projected trendline",
            anchor_id=None,
            micro_anchors=(anchor,),
            invalidation_hint="closed candle loses the projected trendline beyond its ATR buffer",
            ttl_seconds=integer_parameter(
                context,
                "trendline_detection_ttl_seconds",
                1800,
                lower=1800,
                upper=21600,
            ),
        )


__all__ = ["TrendlineBounceDetector", "TrendlineGeometry"]
