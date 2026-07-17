"""Range-edge sweep and reclaim evidence for S_sweep_reversal_swing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from auto_trade.observe.models import MarketRegime, Timeframe
from auto_trade.strategy.detector import DetectionContext, DetectorConfigurationError
from auto_trade.strategy.primitives import (
    candles,
    clamp01,
    detection,
    integer_parameter,
    median_volume,
    parameter,
    usable,
)
from auto_trade.strategy.models import EvidenceGroup, Side, SignalDetection


_STRATEGY = "S_sweep_reversal_swing"


def _detection_ttl(context: DetectionContext) -> int:
    return integer_parameter(
        context,
        "sweep_detection_ttl_seconds",
        4500,
        lower=4500,
        upper=21600,
    )


def _setup(context: DetectionContext):
    max_age = parameter(context, "max_frame_age_seconds", 900.0, lower=0.0, upper=3600.0)
    if not usable(
        context,
        regimes=frozenset({MarketRegime.RANGE, MarketRegime.TRANSITION}),
        max_age_seconds=max_age,
    ):
        return None
    series = candles(context, Timeframe.M15, 22)
    if series is None:
        return None
    sweep, reclaim = series[-2:]
    minimum = parameter(context, "sweep_min_depth_fraction", 0.001, lower=0.0, upper=0.03)
    maximum = parameter(context, "sweep_max_depth_fraction", 0.04, lower=0.001, upper=0.15)
    if minimum >= maximum:
        raise DetectorConfigurationError(
            "sweep minimum depth must be below maximum depth"
        )
    candidates = []
    for level in context.level_book.supports:
        depth = (level.lo - sweep.low) / level.mid
        if minimum <= depth <= maximum and reclaim.close > level.hi:
            candidates.append((depth, level, Side.LONG))
    for level in context.level_book.resistances:
        depth = (sweep.high - level.hi) / level.mid
        if minimum <= depth <= maximum and reclaim.close < level.lo:
            candidates.append((depth, level, Side.SHORT))
    if not candidates:
        return None
    depth, level, side = max(
        candidates,
        key=lambda item: (
            item[1].base_strength - 0.10 * item[1].uncertainty,
            -abs(reclaim.close - item[1].mid),
            -item[0],
        ),
    )
    return series, sweep, reclaim, level, side, depth


@dataclass(frozen=True)
class RangeEdgeSweepDetector:
    produced_anchor_kinds: ClassVar[frozenset[str]] = frozenset()
    detector_id: str = "range_edge_sweep"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE

    def evaluate(self, context: DetectionContext) -> SignalDetection | None:
        if context.strategy.strategy_id != self.strategy_id:
            return None
        setup = _setup(context)
        if setup is None:
            return None
        _, _, _, level, side, depth = setup
        strength = clamp01(0.60 * level.base_strength + 0.40 * depth / 0.02)
        return detection(
            context,
            detector_id=self.detector_id,
            side=side,
            group=self.evidence_group,
            strength=strength,
            reliability=clamp01(1.0 - level.uncertainty),
            facts={"event": "range_edge_sweep_reclaim", "depth_fraction": depth, "level_id": level.id},
            reason=f"range edge {level.id} was swept and reclaimed on closed bars",
            anchor_id=level.id,
            invalidation_hint="closed loss of the reclaimed sweep edge",
            ttl_seconds=_detection_ttl(context),
        )


@dataclass(frozen=True)
class SweepReclaimQualityDetector:
    produced_anchor_kinds: ClassVar[frozenset[str]] = frozenset()
    detector_id: str = "sweep_reclaim_quality"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.EXECUTION_LIQUIDITY

    def evaluate(self, context: DetectionContext) -> SignalDetection | None:
        if context.strategy.strategy_id != self.strategy_id:
            return None
        setup = _setup(context)
        if setup is None:
            return None
        series, sweep, reclaim, level, side, depth = setup
        baseline = median_volume(series[-22:-2])
        if baseline <= 0:
            return None
        volume_ratio = sweep.volume / baseline
        minimum_volume = parameter(
            context, "sweep_volume_ratio", 1.5, lower=1.0, upper=10.0
        )
        full_range = max(sweep.high - sweep.low, 1e-12)
        wick = (
            min(sweep.open, sweep.close) - sweep.low
            if side is Side.LONG
            else sweep.high - max(sweep.open, sweep.close)
        )
        wick_ratio = wick / full_range
        minimum_wick = parameter(
            context, "sweep_min_rejection_wick_ratio", 0.45, lower=0.0, upper=1.0
        )
        if volume_ratio < minimum_volume or wick_ratio < minimum_wick:
            return None
        if reclaim.volume >= sweep.volume:
            return None
        quality = clamp01(
            0.35 * clamp01(volume_ratio / minimum_volume)
            + 0.35 * wick_ratio
            + 0.30 * clamp01(depth / 0.02)
        )
        threshold = parameter(
            context, "minimum_reclaim_quality", 0.65, lower=0.0, upper=1.0
        )
        if quality < threshold:
            return None
        return detection(
            context,
            detector_id=self.detector_id,
            side=side,
            group=self.evidence_group,
            strength=quality,
            reliability=0.74,
            facts={
                "event": "sweep_rejection_quality",
                "volume_ratio": volume_ratio,
                "wick_ratio": wick_ratio,
                "level_id": level.id,
            },
            reason=f"sweep showed {volume_ratio:.2f}x volume and {wick_ratio:.2f} rejection wick",
            anchor_id=level.id,
            invalidation_hint="reclaim fails and price closes beyond the sweep extreme",
            ttl_seconds=_detection_ttl(context),
        )


__all__ = ["RangeEdgeSweepDetector", "SweepReclaimQualityDetector"]
