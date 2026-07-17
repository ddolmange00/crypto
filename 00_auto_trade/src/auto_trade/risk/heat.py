"""Conservative cash heat budget owned by the risk layer."""

from __future__ import annotations

from dataclasses import dataclass
import math
from types import MappingProxyType
from typing import Mapping
from typing import Optional

from auto_trade.risk.models import PortfolioRiskSnapshot, ReservationState, RiskLimits


_ACTIVE_RESERVATIONS = {
    ReservationState.RESERVED,
    ReservationState.PARTIALLY_CONSUMED,
    ReservationState.RELEASE_PENDING,
    ReservationState.UNKNOWN_RECONCILE,
}


@dataclass(frozen=True)
class HeatBudget:
    portfolio_remaining_cash: float
    cluster_remaining_cash: Mapping[str, float]
    initial_margin_cash: float = 0.0
    unknown_reason: Optional[str] = None

    def __post_init__(self) -> None:
        if (
            not math.isfinite(self.portfolio_remaining_cash)
            or self.portfolio_remaining_cash < 0
            or not math.isfinite(self.initial_margin_cash)
            or self.initial_margin_cash < 0
        ):
            raise ValueError("heat budget cash values must be finite and non-negative")
        clusters = dict(self.cluster_remaining_cash)
        if any(
            not str(cluster).strip()
            or not math.isfinite(value)
            or value < 0
            for cluster, value in clusters.items()
        ):
            raise ValueError("cluster heat budget must be registered and non-negative")
        object.__setattr__(self, "cluster_remaining_cash", MappingProxyType(clusters))
        if self.unknown_reason is not None and not self.unknown_reason.strip():
            raise ValueError("unknown_reason must be non-empty when present")


def _unknown(
    clusters: Mapping[str, float],
    reason: str,
) -> HeatBudget:
    return HeatBudget(
        portfolio_remaining_cash=0.0,
        cluster_remaining_cash={cluster: 0.0 for cluster in clusters},
        initial_margin_cash=0.0,
        unknown_reason=reason,
    )


def project_heat(snapshot: PortfolioRiskSnapshot, limits: RiskLimits) -> HeatBudget:
    risk_cash = 0.0
    initial_margin = 0.0
    registered_by_symbol = dict(snapshot.correlation_clusters)
    cluster_risk_cash = {
        cluster: 0.0 for cluster in set(registered_by_symbol.values())
    }
    for position in snapshot.positions:
        expected_cluster = registered_by_symbol.get(position.symbol)
        if expected_cluster is None or expected_cluster != position.correlation_cluster:
            return _unknown(
                cluster_risk_cash,
                f"portfolio_heat_unregistered_cluster:{position.position_id}",
            )
        position_risk = position.risk_cash
        if position_risk is None:
            return _unknown(
                cluster_risk_cash,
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
        expected_cluster = registered_by_symbol.get(reservation.symbol)
        if expected_cluster is None or expected_cluster != reservation.correlation_cluster:
            return _unknown(
                cluster_risk_cash,
                f"portfolio_heat_unregistered_cluster:{reservation.reservation_id}",
            )
        risk_cash += reservation.risk_cash
        initial_margin += reservation.initial_margin
        cluster_risk_cash[reservation.correlation_cluster] = (
            cluster_risk_cash.get(reservation.correlation_cluster, 0.0)
            + reservation.risk_cash
        )
    return HeatBudget(
        portfolio_remaining_cash=max(
            0.0,
            snapshot.equity * limits.max_portfolio_heat_fraction - risk_cash,
        ),
        cluster_remaining_cash={
            cluster: max(
                0.0,
                snapshot.equity * limits.max_cluster_heat_fraction - cluster_risk,
            )
            for cluster, cluster_risk in cluster_risk_cash.items()
        },
        initial_margin_cash=initial_margin,
    )


__all__ = ["HeatBudget", "project_heat"]
