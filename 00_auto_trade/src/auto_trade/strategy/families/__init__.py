"""Default strategy-owned pilot detector registry."""

from __future__ import annotations

from types import MappingProxyType

from auto_trade.strategy.families.breakout_retest import (
    BreakoutAcceptanceDetector,
    BreakoutFlowQualityDetector,
)
from auto_trade.strategy.families.sweep_reversal import (
    RangeEdgeSweepDetector,
    SweepReclaimQualityDetector,
)
from auto_trade.strategy.families.fvg_reclaim import FVGReclaimDetector
from auto_trade.strategy.families.trendline_bounce import TrendlineBounceDetector
from auto_trade.strategy.families.naked_poc import NakedPocMagnetDetector
from auto_trade.strategy.families.scalp3m_mean_reversion import Scalp3mMeanReversionDetector
from auto_trade.strategy.families.momentum_burst import (
    MomentumBurstFlowDetector,
    MomentumBurstTrendDetector,
)
from auto_trade.strategy.families.trend_pullback import (
    PullbackStructureDetector,
    TrendContinuationQualityDetector,
)


def build_default_detectors():
    detectors = (
        PullbackStructureDetector(),
        TrendContinuationQualityDetector(),
        BreakoutAcceptanceDetector(),
        BreakoutFlowQualityDetector(),
        RangeEdgeSweepDetector(),
        SweepReclaimQualityDetector(),
        FVGReclaimDetector(),
        TrendlineBounceDetector(),
        NakedPocMagnetDetector(),
        Scalp3mMeanReversionDetector(),
        MomentumBurstTrendDetector(),
        MomentumBurstFlowDetector(),
    )
    return MappingProxyType({detector.detector_id: detector for detector in detectors})


__all__ = ["build_default_detectors"]
