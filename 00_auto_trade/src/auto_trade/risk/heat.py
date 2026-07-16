"""Conservative portfolio heat and margin projections."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping
from typing import Optional

from auto_trade.risk.models import PortfolioRiskSnapshot, ReservationState


_ACTIVE_RESERVATIONS = {
    ReservationState.RESERVED,
    ReservationState.PARTIALLY_CONSUMED,
    ReservationState.RELEASE_PENDING,
    ReservationState.UNKNOWN_RECONCILE,
}


@dataclass(frozen=True)
class HeatProjection:
    risk_cash: float
    initial_margin: float
    cluster_risk_cash: Mapping[str, float]
    unknown_reason: Optional[str] = None


def project_heat(snapshot: PortfolioRiskSnapshot) -> HeatProjection:
    risk_cash = 0.0
    initial_margin = 0.0
    cluster_risk_cash: dict[str, float] = {}
    for position in snapshot.positions:
        position_risk = position.risk_cash
        if position_risk is None:
            return HeatProjection(
                risk_cash,
                initial_margin,
                MappingProxyType(cluster_risk_cash),
                f"portfolio_heat_unknown_stop:{position.position_id}",
            )
        risk_cash += position_risk
        initial_margin += position.initial_margin
        cluster_risk_cash[position.correlation_cluster] = (
            cluster_risk_cash.get(position.correlation_cluster, 0.0) + position_risk
        )
    for reservation in snapshot.reservations:
        if reservation.state not in _ACTIVE_RESERVATIONS:
            continue
        risk_cash += reservation.risk_cash
        initial_margin += reservation.initial_margin
        cluster_risk_cash[reservation.correlation_cluster] = (
            cluster_risk_cash.get(reservation.correlation_cluster, 0.0)
            + reservation.risk_cash
        )
    return HeatProjection(
        risk_cash,
        initial_margin,
        MappingProxyType(cluster_risk_cash),
    )


__all__ = ["HeatProjection", "project_heat"]
