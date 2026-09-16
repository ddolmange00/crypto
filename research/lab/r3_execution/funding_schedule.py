"""Perpetual funding accrual at settlement boundaries (LAB-only, deterministic).

Convention: a positive 8h rate means longs pay shorts. The cost returned is
signed from the position's perspective (positive = drag, negative = credit).

Anchors (public funding-rate explainers, 2026-09-16 lookup):
- Standard settlement every 8h (00/08/16 UTC); some symbols use 4h/1h.
- Default interest component 0.01% (1.0 bps) per 8h interval.
- Dampening clamp around +/-0.05% (5.0 bps); venue cap varies by symbol.

LAB counts whole settlements held through; intraday timing inside an
interval is out of scope and documented, not silently modeled.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

Side = Literal["LONG", "SHORT"]


@dataclass(frozen=True)
class FundingSpec:
    """Funding scenario for one symbol (bps per 8h interval, signed)."""

    rate_8h_bps: float  # positive = longs pay
    cap_8h_bps: float  # absolute clamp per interval
    interval_hours: float = 8.0

    def __post_init__(self) -> None:
        for name in ("rate_8h_bps", "cap_8h_bps", "interval_hours"):
            value = getattr(self, name)
            if isinstance(value, bool) or not math.isfinite(value):
                raise ValueError(f"{name} must be finite")
        if self.cap_8h_bps < 0:
            raise ValueError("cap_8h_bps must be non-negative")
        if self.interval_hours <= 0:
            raise ValueError("interval_hours must be positive")


def calculate_funding_quote(
    *,
    side: Side,
    position_qty: float,
    mark_price: float,
    settlements: int,
    spec: FundingSpec,
) -> float:
    """Return signed funding cost in quote (positive = drag on the position)."""
    if isinstance(position_qty, bool) or not math.isfinite(position_qty):
        raise ValueError("position_qty must be finite")
    if isinstance(mark_price, bool) or not math.isfinite(mark_price) or mark_price <= 0:
        raise ValueError("mark_price must be finite and positive")
    if isinstance(settlements, bool) or not isinstance(settlements, int):
        raise ValueError("settlements must be an integer count")
    if settlements < 0:
        raise ValueError("settlements must be non-negative")
    clamped = max(-spec.cap_8h_bps, min(spec.cap_8h_bps, spec.rate_8h_bps))
    notional = abs(float(position_qty)) * float(mark_price)
    payment = notional * clamped / 10_000.0 * settlements
    if side == "LONG":
        return payment
    if side == "SHORT":
        return -payment
    raise ValueError(f"unknown side {side!r}")


__all__ = ["FundingSpec", "Side", "calculate_funding_quote"]
