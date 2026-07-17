"""Dimensionally explicit stop-risk calculations."""

from __future__ import annotations

import math
from dataclasses import dataclass

from auto_trade.strategy.models import Side


def _positive(value: float, name: str) -> None:
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be finite and positive")


@dataclass(frozen=True)
class RiskGeometry:
    entry_price: float
    stop_price: float
    side: Side
    stop_distance_quote: float
    stop_fraction: float

    def __post_init__(self) -> None:
        for name in (
            "entry_price",
            "stop_price",
            "stop_distance_quote",
            "stop_fraction",
        ):
            _positive(getattr(self, name), name)
        if self.side is Side.LONG and self.stop_price >= self.entry_price:
            raise ValueError("long stop must be below entry")
        if self.side is Side.SHORT and self.stop_price <= self.entry_price:
            raise ValueError("short stop must be above entry")
        expected_distance = abs(self.entry_price - self.stop_price)
        if not math.isclose(self.stop_distance_quote, expected_distance, rel_tol=1e-12):
            raise ValueError("stop distance is inconsistent with prices")
        if not math.isclose(
            self.stop_fraction,
            self.stop_distance_quote / self.entry_price,
            rel_tol=1e-12,
        ):
            raise ValueError("stop fraction is inconsistent with prices")


def risk_geometry(*, entry_price: float, stop_price: float, side: Side) -> RiskGeometry:
    _positive(entry_price, "entry_price")
    _positive(stop_price, "stop_price")
    distance = abs(entry_price - stop_price)
    _positive(distance, "stop_distance_quote")
    return RiskGeometry(
        entry_price=entry_price,
        stop_price=stop_price,
        side=side,
        stop_distance_quote=distance,
        stop_fraction=distance / entry_price,
    )


def quantity_from_risk(
    *, equity: float, risk_fraction: float, geometry: RiskGeometry
) -> tuple[float, float]:
    _positive(equity, "equity")
    if not math.isfinite(risk_fraction) or not 0 < risk_fraction < 1:
        raise ValueError("risk_fraction must be finite and in (0, 1)")
    risk_cash = equity * risk_fraction
    quantity = risk_cash / geometry.stop_distance_quote
    # Keep reservation/order float identity on one derivation path.  Computing
    # notional independently as risk_cash / stop_fraction can differ by a few
    # ulps from the execution boundary's quantity * reference_price rebuild.
    notional = quantity * geometry.entry_price
    return quantity, notional


def risk_from_quantity(quantity: float, geometry: RiskGeometry) -> float:
    _positive(quantity, "quantity")
    return quantity * geometry.stop_distance_quote


__all__ = [
    "RiskGeometry",
    "quantity_from_risk",
    "risk_from_quantity",
    "risk_geometry",
]
