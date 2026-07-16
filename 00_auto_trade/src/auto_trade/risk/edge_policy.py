"""After-cost LCB risk fraction policy with a non-bypassable cap."""

from __future__ import annotations

from auto_trade.risk.models import RiskLimits
def edge_risk_fraction(net_r_lcb: float, limits: RiskLimits) -> float:
    if net_r_lcb <= 0:
        return 0.0
    return min(
        limits.max_trade_risk_fraction,
        net_r_lcb * limits.edge_risk_slope,
    )


__all__ = ["edge_risk_fraction"]
