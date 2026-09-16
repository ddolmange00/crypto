"""Maker/taker fee schedule with VIP/BNB/referral effective-fee scenarios.

LAB-only research module. Pure deterministic math: no network, no order
capability, no credentials. Strategy signals are inputs, never modified here.

Rate anchors (public Binance USD-M Futures support pages, looked up 2026-09-16):
- Regular: maker 2.0 bps / taker 5.0 bps.
- VIP1: maker 1.6 bps / taker 4.0 bps. VIP2: maker 1.4 bps / taker 3.5 bps.
- BNB payment: 10% off standard futures fees (sufficient BNB balance required).
- Referral Pro futures: commission tiers 10%/30%/40%/50%; invitee-facing
  rebate share settable up to 20% (2025-10-25 policy).

Stacking assumption (LAB scenario, not an exchange promise): the VIP tier
selects the base rate, the BNB discount applies next, and the invitee rebate
share applies last as a direct reduction of the trader-facing fee. Actual
rebate settlement flows through the affiliate ledger; LAB models only the
effective bps the trader experiences.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class FeeTier:
    """One VIP tier of the public USD-M futures schedule (bps per side)."""

    name: str
    maker_bps: float
    taker_bps: float


# Public schedule anchors (bps). Higher tiers exist; LAB needs three points.
FEE_TIERS: tuple[FeeTier, ...] = (
    FeeTier(name="regular", maker_bps=2.0, taker_bps=5.0),
    FeeTier(name="vip1", maker_bps=1.6, taker_bps=4.0),
    FeeTier(name="vip2", maker_bps=1.4, taker_bps=3.5),
)

#: Standard BNB-pay futures discount (fraction, not bps).
BNB_DISCOUNT_FRACTION: float = 0.10

#: Maximum invitee-facing futures rebate share (fraction, 2025-10-25 policy).
MAX_REBATE_SHARE_FRACTION: float = 0.20


def _fraction(value: float, name: str) -> float:
    if isinstance(value, bool) or not math.isfinite(value) or not 0 <= value < 1:
        raise ValueError(f"{name} must be finite and within [0, 1)")
    return float(value)


def _bps(value: float, name: str) -> float:
    if isinstance(value, bool) or not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be finite and non-negative bps")
    return float(value)


def calculate_effective_fee_bps(
    *,
    base_bps: float,
    bnb_discount_fraction: float = 0.0,
    rebate_share_fraction: float = 0.0,
) -> float:
    """Return the trader-facing fee in bps after BNB and rebate reductions."""
    base = _bps(base_bps, "base_bps")
    bnb = _fraction(bnb_discount_fraction, "bnb_discount_fraction")
    rebate = _fraction(rebate_share_fraction, "rebate_share_fraction")
    if rebate > MAX_REBATE_SHARE_FRACTION:
        raise ValueError("rebate_share_fraction exceeds public 20% maximum")
    return base * (1.0 - bnb) * (1.0 - rebate)


Role = Literal["maker", "taker"]


def calculate_fee_quote(*, notional_quote: float, fee_bps: float) -> float:
    """Return the fee in quote currency for one leg (always non-negative)."""
    if isinstance(notional_quote, bool) or not math.isfinite(notional_quote):
        raise ValueError("notional_quote must be finite")
    rate = _bps(fee_bps, "fee_bps")
    return abs(float(notional_quote)) * rate / 10_000.0


def tier_rate(*, tier_name: str, role: Role) -> float:
    """Return the public base bps for a tier/role pair (unknown tier raises)."""
    for tier in FEE_TIERS:
        if tier.name == tier_name:
            return tier.maker_bps if role == "maker" else tier.taker_bps
    known = ", ".join(tier.name for tier in FEE_TIERS)
    raise ValueError(f"unknown tier {tier_name!r} (known: {known})")


__all__ = [
    "BNB_DISCOUNT_FRACTION",
    "FEE_TIERS",
    "MAX_REBATE_SHARE_FRACTION",
    "FeeTier",
    "Role",
    "calculate_effective_fee_bps",
    "calculate_fee_quote",
    "tier_rate",
]
