"""Era / instrument separation + capability fence.

The Kraken archive is SPOT ONLY. Logical eras:
  ANCIENT_SPOT — spot price history before the modern derivatives era cut
  MODERN_SPOT  — spot price history at/after the cut
  MODERN_PERP  — perpetual/futures datasets (never assigned from this source)

Price-only strategies may use spot history wherever it exists. Features that
only exist on derivatives venues (funding, open interest, liquidations,
basis, perpetual-specific signals) are blocked for this source at ANY
timestamp via require_capability — each feature's real valid_from is enforced
and None means "unavailable in this source".
"""
from __future__ import annotations

#: Label-boundary between ancient and modern spot eras (2020-01-01 UTC).
#: A naming convention only — NOT a data-validity claim.
MODERN_SPOT_CUTOFF_TS = 1577836800

ANCIENT_SPOT = "ANCIENT_SPOT"
MODERN_SPOT = "MODERN_SPOT"
MODERN_PERP = "MODERN_PERP"

#: Perpetual-only features: no valid_from exists inside the Kraken spot
#: archive, so they stay blocked for every kraken/spot dataset.
PERP_ONLY_FEATURES = ("funding", "open_interest", "liquidation",
                      "basis", "perp_signal")

#: Price features are valid wherever the underlying spot bars exist.
PRICE_FEATURES = ("open", "high", "low", "close", "volume", "trades")


class CapabilityBlocked(RuntimeError):
    pass


def classify_era(instrument: str, ts: int) -> str:
    if instrument in ("perp", "perpetual", "futures"):
        return MODERN_PERP
    if ts < MODERN_SPOT_CUTOFF_TS:
        return ANCIENT_SPOT
    return MODERN_SPOT


def require_capability(instrument: str, feature: str, ts: int,
                       feature_valid_from: dict[str, int | None] | None = None) -> str:
    """Return the era when (instrument, feature, ts) is usable; else raise.

    feature_valid_from maps perp-only features to their real first-available
    timestamp in a source that carries them. Missing/None -> blocked.
    """
    valid = dict(feature_valid_from or {})
    if feature in PRICE_FEATURES:
        return classify_era(instrument, ts)
    if feature in PERP_ONLY_FEATURES:
        first = valid.get(feature)
        if instrument in ("perp", "perpetual", "futures") and first is not None and ts >= first:
            return MODERN_PERP
        raise CapabilityBlocked(
            f"feature {feature!r} unavailable for instrument={instrument!r} "
            f"at ts={ts} (valid_from={first})")
    raise CapabilityBlocked(f"unknown feature {feature!r}")
