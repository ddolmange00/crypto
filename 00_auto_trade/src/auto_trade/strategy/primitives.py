"""Shared closed-bar math primitives for strategy-owned detectors."""

from __future__ import annotations

import math
import statistics
from datetime import datetime, timedelta
from typing import Iterable, Optional, Sequence

from auto_trade.levels.models import LevelBookQuality
from auto_trade.observe.health import DataHealthState
from auto_trade.observe.indicators import ema_series
from auto_trade.observe.models import CandleBar, MarketRegime, Timeframe
from auto_trade.strategy.detector import DetectionContext, DetectorConfigurationError
from auto_trade.strategy.models import EvidenceGroup, MicroAnchor, Side, SignalDetection


def parameter(
    context: DetectionContext,
    name: str,
    default: float,
    *,
    lower: float,
    upper: float,
    lower_inclusive: bool = False,
) -> float:
    value = float(context.strategy.parameters.get(name, default))
    lower_ok = value >= lower if lower_inclusive else value > lower
    if not math.isfinite(value) or not lower_ok or value > upper:
        raise DetectorConfigurationError(
            f"strategy parameter {name} is outside detector bounds"
        )
    return value


def integer_parameter(
    context: DetectionContext,
    name: str,
    default: int,
    *,
    lower: int,
    upper: int,
) -> int:
    value = parameter(
        context,
        name,
        float(default),
        lower=float(lower),
        upper=float(upper),
        lower_inclusive=True,
    )
    if not value.is_integer():
        raise DetectorConfigurationError(f"strategy parameter {name} must be an integer")
    return int(value)


def usable(
    context: DetectionContext,
    *,
    regimes: frozenset[MarketRegime],
    max_age_seconds: float,
) -> bool:
    snapshot = context.snapshot
    age = (context.evaluated_at - snapshot.coherent_watermark).total_seconds()
    return (
        snapshot.data_health.state is DataHealthState.HEALTHY
        and context.level_book.quality is LevelBookQuality.VALID
        and snapshot.market_conditions.primary_regime in regimes
        and 0 <= age <= max_age_seconds
    )


def candles(
    context: DetectionContext,
    timeframe: Timeframe,
    minimum: int,
) -> Optional[tuple[CandleBar, ...]]:
    series = tuple(context.snapshot.candles.get(timeframe, ()))
    if len(series) < minimum:
        return None
    return series


def ema(values: Sequence[float], period: int) -> float:
    """Current SMA-seeded EMA (the observe organ's single definition, last entry only).

    Delegates to ``observe/indicators.py::ema_series`` — same seeding, same alpha, same
    operation order, so every weapon's number is byte-unchanged. The strict raise (rather
    than the organ's ``()`` abstention) is this seam's contract: a detector asking for an
    EMA it has no window for is a configuration error, and the callers all pre-check their
    bar requirement.
    """
    if period < 2 or len(values) < period:
        raise ValueError("EMA requires at least period observations")
    return ema_series(values, period)[-1]


def median_volume(series: Sequence[CandleBar]) -> float:
    values = [bar.volume for bar in series if bar.volume > 0]
    return statistics.median(values) if values else 0.0


def clamp01(value: float) -> float:
    return max(0.0, min(1.0, value))


def detection(
    context: DetectionContext,
    *,
    detector_id: str,
    side: Side,
    group: EvidenceGroup,
    strength: float,
    reliability: float,
    facts: dict[str, object],
    reason: str,
    anchor_id: str | None,
    invalidation_hint: str,
    micro_anchors: tuple[MicroAnchor, ...] = (),
    ttl_seconds: int = 900,
    expires_at: Optional[datetime] = None,
) -> SignalDetection:
    if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, int) or ttl_seconds <= 0:
        raise ValueError("detection ttl_seconds must be a positive integer")
    expiry = expires_at or context.evaluated_at + timedelta(seconds=ttl_seconds)
    return SignalDetection(
        detector_id=detector_id,
        strategy_id=context.strategy.strategy_id,
        symbol=context.snapshot.symbol,
        side=side,
        evidence_group=group,
        strength=clamp01(strength),
        reliability=clamp01(reliability),
        observed_at=context.snapshot.coherent_watermark,
        expires_at=expiry,
        frame_id=context.snapshot.frame_id,
        facts=facts,
        reason=reason,
        anchor_hints=(anchor_id,) if anchor_id is not None else (),
        micro_anchors=micro_anchors,
        invalidation_hint=invalidation_hint,
    )


__all__ = [
    "candles",
    "clamp01",
    "detection",
    "ema",
    "integer_parameter",
    "median_volume",
    "parameter",
    "usable",
]
