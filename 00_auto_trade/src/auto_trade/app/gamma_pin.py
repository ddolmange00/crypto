"""Composition-root reader that turns the durable GEX plane into sign-free pin FACTS.

PLACEMENT. The record-only lock (``tests/auto_trade/market_data/test_macro_collector.py``
``test_the_gamma_lane_reaches_no_judgment_module``) forbids ``strategy``/``scenario``/``entry``/
``risk``/``execute``/``manage``/``weapons`` from importing the gamma lane at all. That lock is the
point, not an obstacle: the composition root is exactly where a durable observation plane is
allowed to be opened and graded, and what it hands downstream is the sign-free
:class:`~auto_trade.market_data.gamma_fact.GammaPinFact` — a type with no signed field. So the weapon
depends on a fact, never on the plane, and the lock keeps holding.

TWO INDEPENDENT STALENESS AXES, BOTH REQUIRED.

* The ROW's age at the decision instant (``observed_at`` -> ``now``). This is the axis the store
  read cannot see: if the macro worker died, ``latest_as_of`` still returns its last row forever.
* The CHAIN's own grade (``freshness``), stored on the row. Rows are journalled ONLY inside the
  collector's fetch path (a reused cache profile is re-graded for publication but never
  re-journalled), so a DEGRADED/DEAD stored row means the VENUE's own snapshot stamp was already
  old — or anomalous, e.g. future-dated — AT FETCH TIME. Reading only the row age would then accept
  a hours-old option chain that had simply been retrieved a moment ago.

Grading both, and requiring FRESH on both, is what makes ``usable`` mean "someone actually looked,
recently, at a chain the venue itself stamped recently". Note the two axes COMPOSE: a fact can be
usable with a chain up to the producer's own 900s FRESH ceiling AND a row up to this module's 900s
ceiling, so the worst-case age of a usable pin is ~1800s. That is the honest bound; both halves are
recorded on the fact (``snapshot_age_seconds``) so the realised distribution can be measured rather
than assumed.

FAIL-SOFT, NEVER SILENT. A store error degrades to a reasoned abstain instead of killing the scan
tick (the same isolation ``app/scan.py::_refresh_event_window`` applies to the event-window axis) —
but the reason travels with the fact, so a consumer can never mistake "we could not look" for
"there is no pin".
"""

from __future__ import annotations

import logging
from datetime import datetime
from types import MappingProxyType
from typing import Mapping, Optional, Sequence

from auto_trade.storage.gex_observations import (
    GexObservationRow,
    SqliteGexObservationStore,
    utc_from_epoch,
)
from auto_trade.market_data.gamma_fact import GammaPinFact, abstain
from auto_trade.market_data.us_session import MacroFreshness

logger = logging.getLogger(__name__)

#: Perp symbols whose underlying has a listed Deribit option chain. Anything else has no options
#: market at all, so it has no pin fact to read (not "an empty one" — none).
SYMBOL_CURRENCIES: Mapping[str, str] = MappingProxyType(
    {"BTCUSDT": "BTC", "ETHUSDT": "ETH"}
)
#: Currencies the reader grades every tick, in a stable order.
GAMMA_CURRENCIES: Sequence[str] = ("BTC", "ETH")

#: Maximum age of the stored row at the decision instant. Held EQUAL to the producer's own chain
#: budget (``observe/option_gamma._FRESH_BUDGET_SECONDS`` = 900.0) so neither axis is silently
#: looser than the other, and pinned to it by a contract test (restated rather than imported
#: because the record-only lock keeps gamma-lane imports off this side of the boundary).
#:
#: What 900s buys, measured rather than assumed: the gamma lane refreshes on a 300s gate evaluated
#: by a 120s macro worker, so a currency is actually re-fetched about every 360s. 900s is therefore
#: ~2.5 cadences = tolerance for ~1.5 missed refreshes — NOT the "three missed refreshes" the
#: producer's own comment assumes from a 300s cadence. Tight enough that a dead worker is caught
#: within ~2 cycles.
MAX_ROW_AGE_SECONDS = 900.0

#: Reason strings (one per distinguishable blindness — blind ≠ measured-quiet).
REASON_UNWIRED = "no_feed(collector_unwired)"
REASON_NO_ROW = "no_feed"
REASON_READ_FAILED = "read_failed"
REASON_CLOCK_SKEW = "clock_skew"
REASON_NO_PIN = "no_pin_coordinate"
REASON_OBSERVED = "pin_observed"
REASON_CLOCK_FAILED = "clock_unreadable"
REASON_ROW_CORRUPT = "row_unusable"


def currency_for_symbol(symbol: str) -> Optional[str]:
    """The option-chain currency backing ``symbol``, or ``None`` when it has no options market."""
    return SYMBOL_CURRENCIES.get(symbol.strip().upper())


def _dominant_wall(row: GexObservationRow):
    """The wall row carrying the largest ``gamma_notional`` (strike, notional), or ``(None, None)``.

    Ties break on the LOWER strike so the choice is deterministic across replays. Rows whose JSON
    is missing/rubbish are skipped rather than defaulted — a fabricated zero wall would read as a
    measured absence of gamma.
    """
    candidates = []
    for wall in row.walls:
        strike = wall.get("strike")
        notional = wall.get("gamma_notional")
        if isinstance(strike, bool) or not isinstance(strike, (int, float)):
            continue
        if isinstance(notional, bool) or not isinstance(notional, (int, float)):
            continue
        strike = float(strike)
        notional = float(notional)
        if strike <= 0.0 or notional < 0.0:
            continue
        candidates.append((strike, notional))
    if not candidates:
        return None, None
    strike, notional = max(candidates, key=lambda item: (item[1], -item[0]))
    return strike, notional


def _grade(row: GexObservationRow, *, now: datetime, max_age_seconds: float) -> GammaPinFact:
    currency = row.currency
    observed_at = utc_from_epoch(row.observed_at)
    if observed_at is None:
        return abstain(currency, REASON_NO_ROW)
    age = (now - observed_at).total_seconds()
    if age < 0.0:
        # ``latest_as_of`` already ceilings on the same instant, so this can only mean the caller
        # graded against an earlier clock than it queried with. Refuse rather than negotiate.
        return abstain(currency, REASON_CLOCK_SKEW)
    if age > max_age_seconds:
        return abstain(currency, f"stale:{age:.0f}s")
    if str(row.freshness) != MacroFreshness.FRESH.value:
        # The producer's OWN grade of the option chain behind this row (see module docstring).
        return abstain(currency, f"chain_{str(row.freshness).strip().lower() or 'ungraded'}")
    wall_strike, wall_notional = _dominant_wall(row)
    max_pain = row.max_pain
    max_pain_expiry = utc_from_epoch(row.max_pain_expiry)
    if max_pain is not None and max_pain_expiry is None:
        # The producer emits the strike and its expiry together; a half-written pair is not a
        # coordinate this fact may publish (GammaPinFact enforces the same rule).
        max_pain = None
    if max_pain is None and wall_strike is None:
        return abstain(currency, REASON_NO_PIN)
    return GammaPinFact(
        currency=currency,
        usable=True,
        reason=REASON_OBSERVED,
        observed_at=observed_at,
        snapshot_age_seconds=age,
        max_pain=max_pain,
        max_pain_expiry=max_pain_expiry if max_pain is not None else None,
        dominant_wall_strike=wall_strike,
        dominant_wall_notional=wall_notional,
        gamma_notional_total=row.gamma_notional_total,
        gamma_flip_level=row.gamma_flip_level,
        # Carried so the Deribit-vs-Binance price-frame basis is MEASURABLE downstream. No
        # normalisation is applied anywhere — see the field's docstring.
        deribit_spot=row.spot,
    )


class GammaPinReader:
    """Reads the newest point-in-time GEX row per currency and grades it into a sign-free fact."""

    def __init__(
        self,
        store: SqliteGexObservationStore,
        *,
        currencies: Sequence[str] = GAMMA_CURRENCIES,
        max_row_age_seconds: float = MAX_ROW_AGE_SECONDS,
    ) -> None:
        self._store = store
        self._currencies = tuple(
            currency.strip().upper() for currency in currencies if currency.strip()
        )
        if not self._currencies:
            raise ValueError("gamma pin reader requires at least one currency")
        if max_row_age_seconds <= 0:
            raise ValueError("max_row_age_seconds must be positive")
        self._max_row_age_seconds = float(max_row_age_seconds)

    def read(self, now: datetime) -> Mapping[str, GammaPinFact]:
        """One fact per configured currency at ``now`` — never a partial mapping, never an empty one."""
        try:
            rows = {
                row.currency: row
                for row in self._store.latest_as_of(now, currencies=self._currencies)
            }
        except Exception:  # noqa: BLE001 — an observation plane never aborts a scan tick
            logger.warning("gamma pin read failed", exc_info=True)
            return blind_facts(REASON_READ_FAILED, self._currencies)
        facts = {}
        for currency in self._currencies:
            row = rows.get(currency)
            if row is None:
                facts[currency] = abstain(currency, REASON_NO_ROW)
                continue
            # PER-CURRENCY isolation: one corrupted row (a non-finite coordinate, a value the fact's
            # own validation refuses) must degrade ONLY its own currency. Grading them together let
            # a single bad BTC row blank ETH as well — a blindness with the wrong cause attached,
            # which is the failure this whole fact type exists to prevent.
            try:
                facts[currency] = _grade(
                    row, now=now, max_age_seconds=self._max_row_age_seconds
                )
            except Exception:  # noqa: BLE001
                logger.warning("gamma pin row unusable for %s", currency, exc_info=True)
                facts[currency] = abstain(currency, REASON_ROW_CORRUPT)
        return MappingProxyType(facts)


def blind_facts(
    reason: str, currencies: Sequence[str] = GAMMA_CURRENCIES
) -> Mapping[str, GammaPinFact]:
    """One abstaining fact per currency, carrying the ACTUAL cause of the blindness.

    The caller must pass its own reason — an unwired deploy, a failed clock read and a reader that
    raised are three different states, and collapsing them into one string would be the same
    quiet-fallback lie the fact type exists to prevent.
    """
    normalized = tuple(
        currency.strip().upper() for currency in currencies if currency.strip()
    )
    return MappingProxyType(
        {currency: abstain(currency, reason) for currency in normalized}
    )


__all__ = [
    "GAMMA_CURRENCIES",
    "MAX_ROW_AGE_SECONDS",
    "REASON_CLOCK_FAILED",
    "REASON_CLOCK_SKEW",
    "REASON_NO_PIN",
    "REASON_NO_ROW",
    "REASON_OBSERVED",
    "REASON_READ_FAILED",
    "REASON_ROW_CORRUPT",
    "REASON_UNWIRED",
    "SYMBOL_CURRENCIES",
    "GammaPinReader",
    "blind_facts",
    "currency_for_symbol",
]
