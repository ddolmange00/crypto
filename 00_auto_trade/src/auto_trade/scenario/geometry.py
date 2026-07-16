"""Side-specific geometry checks for scenario candidates."""

from __future__ import annotations

from auto_trade.scenario.models import LegRole, ScenarioCandidate
from auto_trade.strategy.models import Side


def validate_scenario_geometry(candidate: ScenarioCandidate) -> None:
    by_role = {leg.role: leg for leg in candidate.legs}
    leg1 = by_role.get(LegRole.LEG1)
    if leg1 is None:
        raise ValueError("scenario requires leg1")
    leg2 = by_role.get(LegRole.LEG2)
    first_target = candidate.payoff.targets[0].band
    stop = candidate.invalidation.boundary

    if candidate.side is Side.LONG:
        if stop >= leg1.band.low:
            raise ValueError("long invalidation must be below leg1")
        if leg2 is not None:
            if not stop < leg2.band.low <= leg2.band.high <= leg1.band.low:
                raise ValueError("long leg2 geometry is invalid")
        if first_target.low <= leg1.band.high:
            raise ValueError("long target must be above entry bands")
        return

    if stop <= leg1.band.high:
        raise ValueError("short invalidation must be above leg1")
    if leg2 is not None:
        if not leg1.band.high <= leg2.band.low <= leg2.band.high < stop:
            raise ValueError("short leg2 geometry is invalid")
    if first_target.high >= leg1.band.low:
        raise ValueError("short target must be below entry bands")


__all__ = ["validate_scenario_geometry"]
