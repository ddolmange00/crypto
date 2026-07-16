"""Closed-bar trend-pullback evidence for A_pullback_swing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from auto_trade.observe.models import MarketRegime, Timeframe
from auto_trade.strategy.detector import DetectionContext, DetectorConfigurationError
from auto_trade.strategy.families.common import (
    candles,
    clamp01,
    detection,
    ema,
    integer_parameter,
    parameter,
    usable,
)
from auto_trade.strategy.models import EvidenceGroup, Side, SignalDetection


_STRATEGY = "A_pullback_swing"


def _max_age(context: DetectionContext) -> float:
    return parameter(context, "max_frame_age_seconds", 900.0, lower=0.0, upper=3600.0)


@dataclass(frozen=True)
class PullbackStructureDetector:
    produced_anchor_kinds: ClassVar[frozenset[str]] = frozenset()
    detector_id: str = "pullback_structure"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE

    def evaluate(self, context: DetectionContext) -> SignalDetection | None:
        if context.strategy.strategy_id != self.strategy_id or not usable(
            context,
            regimes=frozenset({MarketRegime.TREND}),
            max_age_seconds=_max_age(context),
        ):
            return None
        series = candles(context, Timeframe.M15, 3)
        if series is None:
            return None
        previous, latest = series[-2:]
        tolerance = parameter(
            context, "pullback_level_tolerance_fraction", 0.003, lower=0.0, upper=0.03
        )
        minimum = parameter(
            context, "minimum_structure_quality", 0.60, lower=0.0, upper=1.0
        )
        candidates = []
        for level in context.level_book.supports:
            touched = (
                previous.low <= level.hi * (1.0 + tolerance)
                and level.lo * (1.0 - tolerance)
                <= previous.close
                <= level.hi * (1.0 + tolerance)
            )
            reclaimed = latest.close > level.hi and latest.close > latest.open
            if touched and reclaimed:
                reclaim = (latest.close - level.hi) / max(level.mid * tolerance, level.hi - level.lo, 1e-12)
                quality = clamp01(0.55 * level.base_strength + 0.45 * clamp01(reclaim))
                candidates.append((quality, level, Side.LONG))
        for level in context.level_book.resistances:
            touched = (
                previous.high >= level.lo * (1.0 - tolerance)
                and level.lo * (1.0 - tolerance)
                <= previous.close
                <= level.hi * (1.0 + tolerance)
            )
            reclaimed = latest.close < level.lo and latest.close < latest.open
            if touched and reclaimed:
                reclaim = (level.lo - latest.close) / max(level.mid * tolerance, level.hi - level.lo, 1e-12)
                quality = clamp01(0.55 * level.base_strength + 0.45 * clamp01(reclaim))
                candidates.append((quality, level, Side.SHORT))
        if not candidates:
            return None
        quality, level, side = max(
            candidates,
            key=lambda item: (
                item[0],
                item[1].base_strength,
                -abs(previous.close - item[1].mid),
            ),
        )
        if quality < minimum:
            return None
        return detection(
            context,
            detector_id=self.detector_id,
            side=side,
            group=self.evidence_group,
            strength=quality,
            reliability=clamp01(1.0 - level.uncertainty),
            facts={"event": "level_pullback_reclaim", "level_id": level.id, "quality": quality},
            reason=f"closed pullback reclaimed structural {level.role.value} {level.id}",
            anchor_id=level.id,
            invalidation_hint="closed break beyond the deeper trend structure",
        )


@dataclass(frozen=True)
class TrendContinuationQualityDetector:
    produced_anchor_kinds: ClassVar[frozenset[str]] = frozenset()
    detector_id: str = "trend_continuation_quality"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.TREND_MOMENTUM

    def evaluate(self, context: DetectionContext) -> SignalDetection | None:
        if context.strategy.strategy_id != self.strategy_id or not usable(
            context,
            regimes=frozenset({MarketRegime.TREND}),
            max_age_seconds=_max_age(context),
        ):
            return None
        fast = integer_parameter(context, "trend_fast_ema", 20, lower=2, upper=100)
        slow = integer_parameter(context, "trend_slow_ema", 50, lower=3, upper=250)
        if fast >= slow:
            raise DetectorConfigurationError(
                "trend_fast_ema must be lower than trend_slow_ema"
            )
        series = candles(context, Timeframe.H1, slow)
        if series is None:
            return None
        closes = [bar.close for bar in series]
        fast_value = ema(closes, fast)
        slow_value = ema(closes, slow)
        separation = abs(fast_value - slow_value) / slow_value
        side = Side.LONG if fast_value > slow_value and closes[-1] > fast_value else None
        if fast_value < slow_value and closes[-1] < fast_value:
            side = Side.SHORT
        if side is None:
            return None
        strength = clamp01(0.55 + separation / 0.04 * 0.45)
        return detection(
            context,
            detector_id=self.detector_id,
            side=side,
            group=self.evidence_group,
            strength=strength,
            reliability=0.78,
            facts={"event": "ema_trend_alignment", "fast_ema": fast_value, "slow_ema": slow_value},
            reason=f"H1 fast/slow trend alignment supports {side.value} continuation",
            anchor_id=None,
            invalidation_hint="fast and slow trend state conflict or structural close failure",
        )


__all__ = ["PullbackStructureDetector", "TrendContinuationQualityDetector"]
