"""R_gex_reversal_scalp weapon package.

It also holds the weapon's SHARED coordinates, because the arsenal layout invariant
(``tests/auto_trade/app/test_composition.py::test_weapon_layout_is_colocated_and_obsolete_defaults_are_absent``)
fixes every weapon package at exactly five modules — so a sixth ``constants.py`` would have to
loosen that uniformity for all 19 weapons to serve one. The package module is the one file both
``detectors`` and ``blueprint`` can import without either owning the other.

The detector's "is there still time to trade this?" floor and the blueprint's trigger patience are
the SAME physical quantity — how long the entry may legitimately take — so they may not be two
independent numbers. They live here and both sides import them, which is why the floor is a DERIVED
constant rather than a new free dial: adding one would let the two drift into a state where the
detector admits setups the trigger can never confirm before settlement.
"""

from __future__ import annotations

from auto_trade.market_data.horizons import bars_in
from auto_trade.market_data.models import Timeframe, timeframe_seconds


#: The judgment/trigger cadence (M15).
TIMEFRAME = Timeframe.M15
TIMEFRAME_SECONDS = timeframe_seconds(TIMEFRAME)
#: Entry patience, declared as **time** (U9-c): 45 minutes — the RF fade family's retest window.
#: This is ENTRY patience, not holding horizon: the position itself runs to the option clock,
#: which is why the manifest declares ``style="day"``. The bar count below is DERIVED from it
#: (``horizons.bars_in``) so the declaration cannot mean a different span on a different cadence.
RETEST_SECONDS = 45 * 60
RETEST_BARS = bars_in(RETEST_SECONDS, TIMEFRAME)

#: MINIMUM time to expiry for a fresh detection, DERIVED: the full trigger window
#: (``TIMEFRAME_SECONDS * RETEST_BARS`` = 2700s) plus the one closed bar the confirmation itself
#: needs (900s) = 3600s. Below this the setup cannot be confirmed before settlement, so admitting it
#: would only manufacture arm-then-expire churn — and, worse, a confirmation that lands AFTER
#: settlement would enter on a pin that no longer exists.
MIN_SECONDS_TO_EXPIRY = TIMEFRAME_SECONDS * (RETEST_BARS + 1)

#: Holding tail past the settlement instant. Zero: the pin's force ends AT settlement, and the
#: external-deadline line the manage lane enforces is that instant verbatim. Kept as a named
#: constant so the second-defence ``max_holding_seconds`` cannot silently drift away from it.
POST_EXPIRY_HOLDING_SECONDS = 0


__all__ = [
    "MIN_SECONDS_TO_EXPIRY",
    "POST_EXPIRY_HOLDING_SECONDS",
    "RETEST_BARS",
    "RETEST_SECONDS",
    "TIMEFRAME",
    "TIMEFRAME_SECONDS",
]
