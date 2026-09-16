"""Alpha/execution attribution: gross alpha vs per-profile net (LAB-only).

Gross is the strategy's own economics: mid-to-mid move on the full
quantity with zero frictions. It is computed without any profile input,
so it is identical across profiles by construction. Net subtracts the
execution drag of one profile. Mixing the two (e.g. retuning signals on
net without naming the profile) is out of scope and must stay out.

Fill accounting per leg:
- Filled share executes at the realistic fill price of the chosen role.
- Residual share executes with the residual penalty added (adverse).
- Fees apply to the full notional at the profile's role rate.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

from .execution_profiles import ExecutionProfile
from .fee_schedule import calculate_fee_quote
from .fill_realism import (
    calculate_fill_price,
    calculate_market_impact_bps,
    calculate_slippage_quote,
    calculate_spread_cost_bps,
    estimate_partial_fill,
)
from .funding_schedule import FundingSpec, calculate_funding_quote

Side = Literal["LONG", "SHORT"]
Role = Literal["maker", "taker"]


def _price(value: float, name: str) -> float:
    if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be finite and positive")
    return float(value)


@dataclass(frozen=True)
class CostBreakdown:
    """Execution drag in quote. Funding is signed; the rest are >= 0."""

    fee_quote: float
    spread_quote: float
    slippage_quote: float
    latency_quote: float
    impact_quote: float
    residual_quote: float
    funding_quote: float

    @property
    def total_quote(self) -> float:
        """Total drag in quote (positive reduces the gross)."""
        return (
            self.fee_quote
            + self.spread_quote
            + self.slippage_quote
            + self.latency_quote
            + self.impact_quote
            + self.residual_quote
            + self.funding_quote
        )


@dataclass(frozen=True)
class Attribution:
    """Gross alpha, execution drag, and net for one profile/role."""

    profile_name: str
    role: Role
    gross_quote: float
    drag: CostBreakdown
    net_quote: float


def calculate_gross_quote(
    *, side: Side, entry_mid: float, exit_mid: float, quantity: float
) -> float:
    """Mid-to-mid PnL on the full quantity (profile-free alpha leg)."""
    entry = _price(entry_mid, "entry_mid")
    exit_ = _price(exit_mid, "exit_mid")
    if isinstance(quantity, bool) or not math.isfinite(quantity) or quantity < 0:
        raise ValueError("quantity must be finite and non-negative")
    if side == "LONG":
        return (exit_ - entry) * float(quantity)
    if side == "SHORT":
        return (entry - exit_) * float(quantity)
    raise ValueError(f"unknown side {side!r}")


def build_attribution(
    *,
    side: Side,
    entry_mid: float,
    exit_mid: float,
    quantity: float,
    role: Role,
    profile: ExecutionProfile,
    reference_depth_qty: float,
    settlements: int = 0,
) -> Attribution:
    """Attribute one round trip into gross alpha and profile execution drag."""
    entry = _price(entry_mid, "entry_mid")
    exit_ = _price(exit_mid, "exit_mid")
    gross = calculate_gross_quote(
        side=side, entry_mid=entry, exit_mid=exit_, quantity=quantity
    )
    if isinstance(reference_depth_qty, bool) or not math.isfinite(
        reference_depth_qty
    ):
        raise ValueError("reference_depth_qty must be finite")
    if reference_depth_qty <= 0:
        raise ValueError("reference_depth_qty must be positive")

    fee_bps = profile.maker_fee_bps if role == "maker" else profile.taker_fee_bps
    notional = float(quantity) * entry
    fee = calculate_fee_quote(notional_quote=notional, fee_bps=fee_bps) * 2.0

    spread_bps = calculate_spread_cost_bps(role=role, spread_bps=profile.spread_bps)
    spread_quote = abs(notional) * abs(spread_bps) / 10_000.0
    if spread_bps < 0:
        spread_quote = -spread_quote  # maker price improvement reduces drag

    slippage_quote = calculate_slippage_quote(
        notional_quote=notional, slippage_bps=profile.slippage_bps
    )
    slip_only_price = calculate_fill_price(
        mid_price=entry,
        side=side,
        role=role,
        spread_bps=0.0,
        slippage_bps=0.0,
        latency_shift_bps=profile.latency_shift_bps,
        impact_bps=0.0,
    )
    latency_quote = abs(slip_only_price - entry) * float(quantity)
    impact_bps = calculate_market_impact_bps(
        order_qty=float(quantity),
        reference_depth_qty=float(reference_depth_qty),
        slope_bps=profile.impact_slope_bps,
    )
    impact_quote = abs(notional) * impact_bps / 10_000.0

    split = estimate_partial_fill(
        requested_qty=float(quantity), fill_ratio=profile.fill_ratio
    )
    residual_quote = (
        abs(split.residual_qty) * entry * profile.residual_penalty_bps / 10_000.0
    )
    funding_quote = calculate_funding_quote(
        side=side,
        position_qty=float(quantity),
        mark_price=exit_,
        settlements=settlements,
        spec=FundingSpec(
            rate_8h_bps=profile.funding_8h_bps,
            cap_8h_bps=max(5.0, abs(profile.funding_8h_bps)),
        ),
    )
    drag = CostBreakdown(
        fee_quote=fee,
        spread_quote=spread_quote,
        slippage_quote=slippage_quote,
        latency_quote=latency_quote,
        impact_quote=impact_quote,
        residual_quote=residual_quote,
        funding_quote=funding_quote,
    )
    return Attribution(
        profile_name=profile.name,
        role=role,
        gross_quote=gross,
        drag=drag,
        net_quote=gross - drag.total_quote,
    )


__all__ = [
    "Attribution",
    "CostBreakdown",
    "Role",
    "Side",
    "build_attribution",
    "calculate_gross_quote",
]
