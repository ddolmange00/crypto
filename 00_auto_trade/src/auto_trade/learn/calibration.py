"""Typed edge lookup boundary without the deferred CellKey resolver."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from auto_trade.scenario.edge import EdgeEstimate
from auto_trade.strategy.models import Side


def resolve_edge_estimate(
    calibrated: Optional[EdgeEstimate],
    *,
    strategy_id: str,
    scenario_id: str,
    regime: str,
    side: Side,
    style: str,
    liquidity_state: str,
    calibrated_at: datetime,
    expires_at: datetime,
) -> EdgeEstimate:
    """Return a typed calibrated edge or a zero-sample bootstrap payload.

    CellKey construction and store lookup remain owned by the later E5c slice.
    This boundary only removes Optional from the 09 -> 06 hand-off.
    """
    if calibrated is not None:
        expected = (
            strategy_id,
            scenario_id,
            regime,
            side,
            style,
            liquidity_state,
        )
        actual = (
            calibrated.strategy_id,
            calibrated.scenario_id,
            calibrated.regime,
            calibrated.side,
            calibrated.style,
            calibrated.liquidity_state,
        )
        if actual != expected:
            raise ValueError("calibrated edge lookup identity mismatch")
        return calibrated
    return EdgeEstimate(
        strategy_id=strategy_id,
        scenario_id=scenario_id,
        regime=regime,
        side=side,
        style=style,
        graduated=False,
        calibration_band=None,
        liquidity_state=liquidity_state,
        n_eff=0.0,
        gross_r_mean=0.0,
        cost_r=0.0,
        funding_r=0.0,
        net_r_mean=0.0,
        net_r_lcb=0.0,
        gross_r_lcb=0.0,
        cost_r_tail=0.0,
        capacity_notional=0.0,
        calibrated_at=calibrated_at,
        expires_at=expires_at,
        model_version="bootstrap-ungraduated-v1",
        provenance=("calibration:ungraduated",),
    )


__all__ = ["resolve_edge_estimate"]
