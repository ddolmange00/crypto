"""Exact scenario blueprint roster paired with the default strategy roster."""

from __future__ import annotations

from auto_trade.scenario.blueprints import (
    BreakoutDayBlueprint,
    FVGReclaimDayBlueprint,
    PullbackSwingBlueprint,
    SweepReversalSwingBlueprint,
    TrendlineBounceDayBlueprint,
    NakedPocMagnetScalpBlueprint,
    Scalp3mMeanReversionBlueprint,
    MomentumBurstScalpBlueprint,
)
from auto_trade.scenario.registry import BlueprintRegistry


def build_default_blueprint_registry() -> BlueprintRegistry:
    return BlueprintRegistry(
        (
            PullbackSwingBlueprint(),
            BreakoutDayBlueprint(),
            FVGReclaimDayBlueprint(),
            SweepReversalSwingBlueprint(),
            TrendlineBounceDayBlueprint(),
            NakedPocMagnetScalpBlueprint(),
            Scalp3mMeanReversionBlueprint(),
            MomentumBurstScalpBlueprint(),
        )
    )


__all__ = ["build_default_blueprint_registry"]
