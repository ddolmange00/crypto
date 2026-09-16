"""Optimistic/base/stressed execution profiles (LAB-only, deterministic).

Every number lives in the ExecutionProfile dataclass. Anchored values cite
their source below; everything else is marked `# unverified initial` and is
a scenario assumption, not a measurement.

Anchors:
- Fees: public USD-M schedule via fee_schedule.py (Regular 2/5 bps,
  VIP1 1.6/4 bps, BNB 10%, rebate up to 20%).
- Funding: default interest component 1.0 bps per 8h; dampening clamp
  5.0 bps (public funding-rate explainers, 2026-09-16 lookup).
- Rest: spread/slippage/latency/partial-fill/impact coefficients are
  `# unverified initial` scenario dials for sensitivity analysis.
"""

from __future__ import annotations

from dataclasses import dataclass

from .fee_schedule import (
    BNB_DISCOUNT_FRACTION,
    MAX_REBATE_SHARE_FRACTION,
    calculate_effective_fee_bps,
    tier_rate,
)


@dataclass(frozen=True)
class ExecutionProfile:
    """One execution realism scenario. All rates in bps unless noted."""

    name: str
    maker_fee_bps: float
    taker_fee_bps: float
    spread_bps: float  # full bid-ask spread at decision time
    slippage_bps: float  # adverse shift per filled leg
    latency_shift_bps: float  # adverse mid move during submit delay (taker)
    fill_ratio: float  # filled share of requested qty at limit (0, 1]
    residual_penalty_bps: float  # extra adverse bps on the unfilled remainder
    impact_slope_bps: float  # per unit of qty/depth ratio
    funding_8h_bps: float  # signed; positive = longs pay (per 8h interval)

    def __post_init__(self) -> None:
        for field_name in (
            "maker_fee_bps",
            "taker_fee_bps",
            "spread_bps",
            "slippage_bps",
            "latency_shift_bps",
            "residual_penalty_bps",
            "impact_slope_bps",
        ):
            value = getattr(self, field_name)
            if not isinstance(value, (int, float)) or value < 0:
                raise ValueError(f"{field_name} must be non-negative")
        if not 0 < self.fill_ratio <= 1:
            raise ValueError("fill_ratio must be within (0, 1]")


def build_optimistic_profile() -> ExecutionProfile:
    """VIP1 base + BNB + full 20% rebate; minimal frictions."""
    return ExecutionProfile(
        name="optimistic",
        maker_fee_bps=calculate_effective_fee_bps(
            base_bps=tier_rate(tier_name="vip1", role="maker"),
            bnb_discount_fraction=BNB_DISCOUNT_FRACTION,
            rebate_share_fraction=MAX_REBATE_SHARE_FRACTION,
        ),
        taker_fee_bps=calculate_effective_fee_bps(
            base_bps=tier_rate(tier_name="vip1", role="taker"),
            bnb_discount_fraction=BNB_DISCOUNT_FRACTION,
            rebate_share_fraction=MAX_REBATE_SHARE_FRACTION,
        ),
        spread_bps=0.5,  # unverified initial
        slippage_bps=0.5,  # unverified initial
        latency_shift_bps=0.0,  # resting order: no submit-delay drift
        fill_ratio=1.0,
        residual_penalty_bps=0.0,
        impact_slope_bps=0.0,  # deep-book scenario
        funding_8h_bps=0.0,  # no-carry scenario
    )


def build_base_profile() -> ExecutionProfile:
    """Regular base + 10% invitee rebate; moderate frictions."""
    return ExecutionProfile(
        name="base",
        maker_fee_bps=calculate_effective_fee_bps(
            base_bps=tier_rate(tier_name="regular", role="maker"),
            rebate_share_fraction=0.10,
        ),
        taker_fee_bps=calculate_effective_fee_bps(
            base_bps=tier_rate(tier_name="regular", role="taker"),
            rebate_share_fraction=0.10,
        ),
        spread_bps=1.0,  # unverified initial
        slippage_bps=1.0,  # unverified initial
        latency_shift_bps=0.5,  # unverified initial
        fill_ratio=0.9,  # unverified initial
        residual_penalty_bps=1.0,  # unverified initial
        impact_slope_bps=1.0,  # unverified initial
        funding_8h_bps=1.0,  # default interest component per 8h
    )


def build_stressed_profile() -> ExecutionProfile:
    """Regular undiscounted; wide frictions and capped funding."""
    return ExecutionProfile(
        name="stressed",
        maker_fee_bps=tier_rate(tier_name="regular", role="maker"),
        taker_fee_bps=tier_rate(tier_name="regular", role="taker"),
        spread_bps=3.0,  # unverified initial
        slippage_bps=3.0,  # unverified initial
        latency_shift_bps=2.0,  # unverified initial
        fill_ratio=0.6,  # unverified initial
        residual_penalty_bps=3.0,  # unverified initial
        impact_slope_bps=3.0,  # unverified initial
        funding_8h_bps=5.0,  # dampening clamp threshold per 8h
    )


PROFILES: tuple[str, ...] = ("optimistic", "base", "stressed")


def build_profile(name: str) -> ExecutionProfile:
    """Return a profile by name (unknown name raises, no silent default)."""
    builders = {
        "optimistic": build_optimistic_profile,
        "base": build_base_profile,
        "stressed": build_stressed_profile,
    }
    try:
        return builders[name]()
    except KeyError:
        raise ValueError(f"unknown profile {name!r} (known: {', '.join(PROFILES)})") from None


__all__ = [
    "PROFILES",
    "ExecutionProfile",
    "build_base_profile",
    "build_optimistic_profile",
    "build_profile",
    "build_stressed_profile",
]
