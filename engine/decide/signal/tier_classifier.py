"""Legacy import wrapper for market-context tier classification."""

from __future__ import annotations

from engine.observe.market_context.tier import (
    TIER_BTC,
    TIER_MAJOR_ALT,
    TIER_SMALL_ALT,
    classify_symbol_tier,
    tier_risk_multiplier,
)

__all__ = (
    "classify_symbol_tier",
    "TIER_BTC",
    "TIER_MAJOR_ALT",
    "TIER_SMALL_ALT",
    "tier_risk_multiplier",
)
