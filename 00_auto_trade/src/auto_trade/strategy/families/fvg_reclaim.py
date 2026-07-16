"""Closed-candle Fair Value Gap reclaim evidence for L1."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import ClassVar

from auto_trade.levels.models import LevelRole
from auto_trade.observe.models import CandleBar, MarketRegime, Timeframe
from auto_trade.strategy.detector import DetectionContext
from auto_trade.strategy.families.common import (
    candles,
    clamp01,
    detection,
    integer_parameter,
    parameter,
    usable,
)
from auto_trade.strategy.models import (
    AnchorBand,
    AnchorKind,
    EvidenceGroup,
    MicroAnchor,
    Side,
    SignalDetection,
)


_STRATEGY = "L1_fvg_reclaim_day"


def _fresh(
    series: tuple[CandleBar, ...],
    *,
    completed_index: int,
    boundary: float,
    side: Side,
) -> bool:
    intermediate = series[completed_index + 1 : -1]
    if side is Side.LONG:
        return all(bar.close >= boundary for bar in intermediate)
    return all(bar.close <= boundary for bar in intermediate)


def _latest_reclaimed_gap(
    series: tuple[CandleBar, ...], lookback: int
) -> tuple[Side, int, float, float] | None:
    trigger = series[-1]
    earliest_middle = max(1, len(series) - 2 - lookback)
    for middle_index in range(len(series) - 3, earliest_middle - 1, -1):
        before = series[middle_index - 1]
        after = series[middle_index + 1]
        candidates = []
        if after.low > before.high:
            candidates.append((Side.LONG, before.high, after.low))
        if after.high < before.low:
            candidates.append((Side.SHORT, after.high, before.low))
        for side, low, high in candidates:
            mid = (low + high) / 2.0
            if not _fresh(
                series,
                completed_index=middle_index + 1,
                boundary=low if side is Side.LONG else high,
                side=side,
            ):
                continue
            touched = trigger.low <= mid <= trigger.high
            reclaimed = trigger.close >= mid if side is Side.LONG else trigger.close <= mid
            if touched and reclaimed:
                return side, middle_index, low, high
    return None


@dataclass(frozen=True)
class FVGReclaimDetector:
    produced_anchor_kinds: ClassVar[frozenset[str]] = frozenset(
        {AnchorKind.FVG.value}
    )
    detector_id: str = "fvg_reclaim_structure"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE

    def evaluate(self, context: DetectionContext) -> SignalDetection | None:
        if context.strategy.strategy_id != self.strategy_id:
            return None
        max_age = float(context.strategy.parameters.get("max_frame_age_seconds", 900.0))
        if not usable(
            context,
            regimes=frozenset({MarketRegime.TREND, MarketRegime.TRANSITION}),
            max_age_seconds=max_age,
        ):
            return None
        lookback = integer_parameter(
            context,
            "fvg_lookback",
            8,
            lower=3,
            upper=200,
        )
        reliability = parameter(
            context,
            "fvg_reliability",
            0.72,
            lower=0.0,
            upper=1.0,
        )
        anchor_expiry_seconds = parameter(
            context,
            "fvg_anchor_expiry_seconds",
            14400.0,
            lower=900.0,
            upper=86400.0,
            lower_inclusive=True,
        )
        series = candles(context, Timeframe.M15, lookback + 4)
        if series is None:
            return None
        found = _latest_reclaimed_gap(series, lookback)
        if found is None:
            return None
        side, middle_index, low, high = found
        middle = series[middle_index]
        confirmed = series[middle_index + 1].close_time
        width = high - low
        displacement_range = middle.high - middle.low
        gap_share = width / displacement_range if displacement_range > 0 else 0.0
        reclaim_depth = (
            (series[-1].close - low) / width
            if side is Side.LONG
            else (high - series[-1].close) / width
        )
        quality = clamp01(0.45 + 0.30 * clamp01(gap_share) + 0.25 * clamp01(reclaim_depth))
        anchor = MicroAnchor(
            anchor_id=(
                f"fvg:{context.snapshot.symbol}:{Timeframe.M15.value}:"
                f"{side.value}:{confirmed.isoformat()}"
            ),
            kind=AnchorKind.FVG,
            symbol=context.snapshot.symbol,
            role=LevelRole.SUPPORT if side is Side.LONG else LevelRole.RESISTANCE,
            band=AnchorBand(low, (low + high) / 2.0, high),
            owner_strategy_id=self.strategy_id,
            frame_id=context.snapshot.frame_id,
            source="closed_candle_three_bar_imbalance",
            observed_at=series[middle_index - 1].close_time,
            confirmed_at=confirmed,
            expires_at=context.evaluated_at + timedelta(seconds=anchor_expiry_seconds),
        )
        return detection(
            context,
            detector_id=self.detector_id,
            side=side,
            group=self.evidence_group,
            strength=quality,
            reliability=reliability,
            facts={
                "event": "closed_fvg_mid_reclaim",
                "timeframe": Timeframe.M15.value,
                "gap_width_fraction": width / anchor.band.mid,
            },
            reason="closed candle reclaimed the midpoint of a fresh three-bar imbalance",
            anchor_id=None,
            micro_anchors=(anchor,),
            invalidation_hint="closed candle traverses the far edge of the FVG",
        )


__all__ = ["FVGReclaimDetector"]
