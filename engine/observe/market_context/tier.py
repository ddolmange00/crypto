"""Symbol tier classification.

This module is intentionally neutral: it provides market classification data,
not signal opinion, risk permission, or execution behavior.
"""

from __future__ import annotations

__all__ = (
    "classify_symbol_tier",
    "TIER_BTC",
    "TIER_MAJOR_ALT",
    "TIER_SMALL_ALT",
    "tier_risk_multiplier",
)

TIER_BTC = "btc"
TIER_MAJOR_ALT = "major_alt"
TIER_SMALL_ALT = "small_alt"

_BTC_TIER: frozenset[str] = frozenset({"BTCUSDT"})

_MAJOR_ALT_TIER: frozenset[str] = frozenset({
    "ETHUSDT",
    "SOLUSDT",
    "XRPUSDT",
    "BNBUSDT",
})


def classify_symbol_tier(symbol: str) -> str:
    """Return ``btc``, ``major_alt``, or ``small_alt`` for a symbol."""
    sym = symbol.upper()
    if sym in _BTC_TIER:
        return TIER_BTC
    if sym in _MAJOR_ALT_TIER:
        return TIER_MAJOR_ALT
    return TIER_SMALL_ALT


def tier_risk_multiplier(symbol: str) -> float:
    """Return tier risk multiplier with existing environment overrides."""
    import os

    tier = classify_symbol_tier(symbol)
    if tier == TIER_BTC:
        env = os.environ.get("CRYPTO_TIER_RISK_BTC")
    elif tier == TIER_MAJOR_ALT:
        env = os.environ.get("CRYPTO_TIER_RISK_MAJOR")
    else:
        env = os.environ.get("CRYPTO_TIER_RISK_SMALL")
    defaults = {TIER_BTC: 1.0, TIER_MAJOR_ALT: 0.7, TIER_SMALL_ALT: 0.4}
    if env is None or env.strip() == "":
        return defaults[tier]
    try:
        v = float(env)
        return max(0.0, min(2.0, v))
    except (TypeError, ValueError):
        return defaults[tier]
