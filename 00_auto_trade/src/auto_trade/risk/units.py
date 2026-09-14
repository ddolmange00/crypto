"""Dimensionally explicit stop-risk calculations."""

from __future__ import annotations

import math
from dataclasses import dataclass

from auto_trade.strategies.models import Side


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


def fill_risk_drift(
    *, fill_price: float, stop_price: float, budgeted_risk_per_unit: float
) -> float:
    """REALIZED per-unit entry risk / BUDGETED per-unit entry risk (a dimensionless multiple).

    06 sizes an order from the approved geometry: ``quantity = risk_cash / |approved_entry -
    approved_stop|``. The order then fills wherever the executing book took it, while the
    protective stop is armed at the SAME approved stop and the quantity is never recomputed — so
    the position's real loss at that stop is ``quantity * |fill - stop|``, i.e. this ratio times
    the R the engine budgeted. ``1.0`` means the fill landed exactly one budgeted stop-distance away
    from the stop — i.e. AT the coordinate 06 sized from.

    That coordinate is the WORST fill inside the declared entry band (E-1, 2026-09-03: LONG = band
    high, SHORT = band low — ``risk/engine.evaluate_entry_intent``), not the band's mid reference,
    so every fill INSIDE its own band now reads ``<= 1.0`` by construction. What this ratio still
    measures is the part the band cannot bound: a fill admitted OUTSIDE the band (a closed-reclaim
    trigger's region extends to ``stop -/+ max_fill_risk_drift * budgeted``) or a taker walk past
    the band on thin depth.

    IT IS A DISTANCE MULTIPLE, NOT A DIRECTION (§3-J). Both terms are absolute, so the function is
    V-shaped about the stop: ``> 1`` says the fill sits FARTHER from the stop than the budget
    allowed — which is normally the adverse side, but a fill that punched THROUGH the stop and kept
    going would also read ``> 1`` while being a completely different failure. Crossing is therefore
    NOT this function's business: the entry lane checks it first
    (``entry_fill_crosses_approved_stop``) and the ADD lane has always done so
    (``add_fill_crosses_current_stop``), so by the time this ratio is consulted the fill is known to
    be on the correct side and the multiple means exactly what it says.

    Side-symmetric by construction, so a LONG that fills above its reference and a SHORT that fills
    below its own are measured on one scale. Both callers pass the SAME durable approval facts
    (``execution_order_facts.stop_price`` and ``initial_risk_cash / order_quantity``), so the
    fill-time gate and the recorded metric can never diverge into two definitions.
    """
    _positive(fill_price, "fill_price")
    _positive(stop_price, "stop_price")
    _positive(budgeted_risk_per_unit, "budgeted_risk_per_unit")
    return abs(fill_price - stop_price) / budgeted_risk_per_unit


__all__ = [
    "RiskGeometry",
    "fill_risk_drift",
    "quantity_from_risk",
    "risk_from_quantity",
    "risk_geometry",
]
