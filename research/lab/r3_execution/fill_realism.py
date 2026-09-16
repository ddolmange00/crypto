"""Fill realism: spread, slippage, latency, partial fill, market impact.

LAB-only, pure functions. Direction convention: LONG pays more when the
fill price moves up; SHORT pays more when it moves down. All shifts are
adverse-or-zero (conservative: frictions never subsidize the trade).

Maker semantics mirror the venue intuition used in operating-stack research:
a resting limit fills at the declared price only (no submit-delay drift,
no spread cross). Taker crosses half the spread plus the profile shifts.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

Side = Literal["LONG", "SHORT"]
Role = Literal["maker", "taker"]


def _price(value: float, name: str) -> float:
    if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be finite and positive")
    return float(value)


def _bps(value: float, name: str) -> float:
    if isinstance(value, bool) or not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be finite and non-negative bps")
    return float(value)


def _qty(value: float, name: str) -> float:
    if isinstance(value, bool) or not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be finite and non-negative")
    return float(value)


def calculate_spread_cost_bps(*, role: Role, spread_bps: float) -> float:
    """Return the spread cost in bps vs mid (maker improvement is negative)."""
    spread = _bps(spread_bps, "spread_bps")
    if role == "taker":
        return spread / 2.0
    if role == "maker":
        return -spread / 2.0
    raise ValueError(f"unknown role {role!r}")


def calculate_slippage_quote(*, notional_quote: float, slippage_bps: float) -> float:
    """Return the slippage drag in quote (always non-negative)."""
    if isinstance(notional_quote, bool) or not math.isfinite(notional_quote):
        raise ValueError("notional_quote must be finite")
    slip = _bps(slippage_bps, "slippage_bps")
    return abs(float(notional_quote)) * slip / 10_000.0


def apply_latency_shift(
    *, price: float, side: Side, shift_bps: float, role: Role
) -> float:
    """Return the price after adverse submit-delay drift (maker unaffected)."""
    mid = _price(price, "price")
    shift = _bps(shift_bps, "shift_bps")
    if role == "maker":
        return mid
    if side == "LONG":
        return mid * (1.0 + shift / 10_000.0)
    if side == "SHORT":
        return mid * (1.0 - shift / 10_000.0)
    raise ValueError(f"unknown side {side!r}")


@dataclass(frozen=True)
class PartialFill:
    """Split of requested quantity into filled and residual remainder."""

    filled_qty: float
    residual_qty: float


def estimate_partial_fill(*, requested_qty: float, fill_ratio: float) -> PartialFill:
    """Split requested quantity by a deterministic fill ratio (no randomness)."""
    requested = _qty(requested_qty, "requested_qty")
    if isinstance(fill_ratio, bool) or not math.isfinite(fill_ratio):
        raise ValueError("fill_ratio must be finite")
    if not 0 <= fill_ratio <= 1:
        raise ValueError("fill_ratio must be within [0, 1]")
    filled = requested * float(fill_ratio)
    return PartialFill(filled_qty=filled, residual_qty=requested - filled)


def calculate_market_impact_bps(
    *, order_qty: float, reference_depth_qty: float, slope_bps: float
) -> float:
    """Return linear impact in bps: slope * order_qty / reference_depth_qty."""
    qty = _qty(order_qty, "order_qty")
    depth = _price(reference_depth_qty, "reference_depth_qty")
    slope = _bps(slope_bps, "slope_bps")
    return slope * qty / depth


def calculate_fill_price(
    *,
    mid_price: float,
    side: Side,
    role: Role,
    spread_bps: float,
    slippage_bps: float,
    latency_shift_bps: float,
    impact_bps: float,
) -> float:
    """Compose mid -> spread cross -> latency drift -> slippage+impact (adverse)."""
    mid = _price(mid_price, "mid_price")
    spread_cost = calculate_spread_cost_bps(role=role, spread_bps=spread_bps)
    impacted = apply_latency_shift(
        price=mid, side=side, shift_bps=latency_shift_bps, role=role
    )
    drag_bps = spread_cost + _bps(slippage_bps, "slippage_bps") + _bps(
        impact_bps, "impact_bps"
    )
    if side == "LONG":
        return impacted * (1.0 + drag_bps / 10_000.0)
    if side == "SHORT":
        return impacted * (1.0 - drag_bps / 10_000.0)
    raise ValueError(f"unknown side {side!r}")


__all__ = [
    "PartialFill",
    "Role",
    "Side",
    "apply_latency_shift",
    "calculate_fill_price",
    "calculate_market_impact_bps",
    "calculate_slippage_quote",
    "calculate_spread_cost_bps",
    "estimate_partial_fill",
]
