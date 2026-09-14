"""Parse layer for the Deribit options chain — pure over an injected key-less transport.

Three allowlisted public GETs per currency, then a join (the order below is the order they are
issued in, and it is load-bearing — see :meth:`DeribitOptionChainSource.fetch_chain`):

  1. ``/public/get_index_price?index_name=btc_usd``            -> spot (the GEX reference price),
  2. ``/public/get_book_summary_by_currency?currency=BTC&kind=option``
                                                              -> open_interest / mark_iv /
                                                                 underlying_price (the expiry's
                                                                 forward) / interest_rate /
                                                                 creation_timestamp,
  3. ``/public/get_instruments?currency=BTC&kind=option``       -> strike / expiry / type /
                                                                  contract_size (authoritative
                                                                  geometry — never parsed out of
                                                                  the instrument-name string).

``creation_timestamp`` is the venue's RESPONSE SNAPSHOT instant, not a per-instrument last-quote
time — verified 2026-07-26, all 870 live BTC rows carried it to within 11 ms of each other. The
newest value therefore becomes ``OptionChain.snapshot_at`` and must never be read as evidence that
any individual instrument is being quoted.

Failure contract, identical to the macro sources: a network failure, a non-200, a JSON-RPC error
object, or an unusable payload raises :class:`MacroFetchError` — the collector grades that DEAD
(an alert), never a quiet neutral. A single MALFORMED ROW is skipped instead (one bad instrument
must not cost the whole chain), and the drop counts are reported on the result — split into
"unjoined" (expected expiry-roll skew) and malformed — so the collector logs what actually happened
rather than silently thinning the profile.

Field names, units and shapes were verified against the LIVE public endpoints on 2026-07-26
(``BTC``: 870 listed instruments, 721 with open interest, 12 expiries, ``contract_size`` 1.0,
``mark_iv`` in PERCENT, ``open_interest`` in contracts, ``interest_rate`` 0.0).
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, Optional, Tuple

from auto_trade.market_data.option_gamma import CALL, PUT, OptionChain, OptionQuote
from auto_trade.market_data.sources.base import TransportNetworkError, TransportResponse
from auto_trade.market_data.sources.deribit_transport import (
    DeribitPublicRestTransport,
    DeribitRestRequest,
)
from auto_trade.market_data.sources.macro_sources import MacroFetchError
from auto_trade.storage.deribit_endpoints import (
    BOOK_SUMMARY_PATH,
    INDEX_PRICE_PATH,
    INSTRUMENTS_PATH,
)


# Deribit index names for the currencies whose option chains carry meaningful open interest.
_INDEX_NAMES = {"BTC": "btc_usd", "ETH": "eth_usd"}

# Plausibility band for the DECIMAL implied vol, i.e. 1%..500% annualised. This is a UNIT-CHANGE
# TRIPWIRE, not a data filter: ``mark_iv`` arrives in percent and is divided by 100, so if the venue
# ever switched to decimals every row would land at ~0.004 and be skipped loudly (visible as a
# skipped-row count) instead of silently producing a chain whose gamma is off by 100x. The band is
# wide enough that no genuine crypto option quote is excluded — live 2026-07-26 BTC ran 39.7%..
# well inside it, and a 500%+ mark on a deep-OTM expiring option is real but contributes no gamma.
_MIN_IMPLIED_VOL = 0.01
_MAX_IMPLIED_VOL = 5.0


@dataclass(frozen=True)
class OptionChainFetch:
    """One fetched chain plus why any rows were dropped.

    ``unjoined_rows`` is broken out from ``skipped_rows`` because the two mean opposite things and
    conflating them invites a future session to chase a phantom data-quality problem: an unjoined row
    is a book-summary entry with no live geometry, which around an 08:00 UTC expiry roll is simply a
    settled series the venue still lists (benign, self-healing, and it would be excluded by the
    zero-tenor filter anyway). A malformed row is a genuine parse concern.
    """

    chain: OptionChain
    skipped_rows: int  # TOTAL dropped (unjoined + malformed)
    unjoined_rows: int  # subset with no live instrument geometry (expiry-roll skew, expected)


def _payload(response: TransportResponse, what: str) -> object:
    if response.status_code != 200:
        raise MacroFetchError(f"{what}: HTTP {response.status_code}")
    try:
        body = json.loads(response.body)
    except (ValueError, TypeError) as exc:
        raise MacroFetchError(f"{what}: unparseable JSON body") from exc
    if not isinstance(body, dict):
        raise MacroFetchError(f"{what}: payload is not an object")
    if body.get("error") is not None:
        raise MacroFetchError(f"{what}: vendor error")
    if "result" not in body:
        raise MacroFetchError(f"{what}: payload carries no result")
    return body["result"]


def _numeric(value: object) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    numeric = float(value)
    return numeric if math.isfinite(numeric) else None


class DeribitOptionChainSource:
    """Fetch + parse one currency's full open option chain (key-less public GETs)."""

    def __init__(self, transport: DeribitPublicRestTransport) -> None:
        self._transport = transport

    def fetch_chain(self, currency: str) -> OptionChainFetch:
        normalized = currency.strip().upper()
        index_name = _INDEX_NAMES.get(normalized)
        if index_name is None:
            raise MacroFetchError(f"deribit options {normalized}: currency is not allowlisted")
        spot = self._spot(index_name, normalized)
        # ORDER IS LOAD-BEARING: book summary FIRST, geometry SECOND. The two endpoints are separate
        # snapshots taken a moment apart, and at an expiry roll (08:00 UTC) that gap matters —
        # measured 2026-07-26 08:05Z, the book summary already listed the freshly created 30JUL
        # series while a get_instruments snapshot taken seconds EARLIER did not, so 32 live rows had
        # no geometry and were skipped. Fetching geometry second makes it the newer snapshot, which
        # covers everything the book listed; its own extras (the just-expired series) are simply
        # unused map entries and cost nothing.
        rows = self._book_rows(normalized)
        instruments = self._instruments(normalized)
        return self._chain(normalized, spot=spot, instruments=instruments, rows=rows)

    # -- individual GETs -----------------------------------------------------

    def _get(self, path: str, params: Dict[str, object], what: str) -> object:
        try:
            response = self._transport.fetch(DeribitRestRequest(path, params))
        except TransportNetworkError as exc:
            raise MacroFetchError(f"{what}: network failure") from exc
        return _payload(response, what)

    def _spot(self, index_name: str, currency: str) -> float:
        label = f"deribit index {currency}"
        result = self._get(INDEX_PRICE_PATH, {"index_name": index_name}, label)
        if not isinstance(result, dict):
            raise MacroFetchError(f"{label}: result is not an object")
        spot = _numeric(result.get("index_price"))
        if spot is None or spot <= 0:
            raise MacroFetchError(f"{label}: missing or non-positive index_price")
        return spot

    def _instruments(self, currency: str) -> Dict[str, Tuple[float, datetime, str, float]]:
        """``instrument_name -> (strike, expiry, option_type, contract_size)`` for open options."""
        label = f"deribit instruments {currency}"
        result = self._get(
            INSTRUMENTS_PATH, {"currency": currency, "kind": "option", "expired": "false"}, label
        )
        if not isinstance(result, list) or not result:
            raise MacroFetchError(f"{label}: empty instrument list")
        geometry: Dict[str, Tuple[float, datetime, str, float]] = {}
        for row in result:
            if not isinstance(row, dict):
                continue
            name = str(row.get("instrument_name") or "").strip()
            strike = _numeric(row.get("strike"))
            expiry_ms = _numeric(row.get("expiration_timestamp"))
            contract_size = _numeric(row.get("contract_size"))
            option_type = str(row.get("option_type") or "").strip().lower()
            if not name or strike is None or strike <= 0 or expiry_ms is None:
                continue
            if option_type not in (CALL, PUT) or contract_size is None or contract_size <= 0:
                continue
            try:
                expiry = datetime.fromtimestamp(expiry_ms / 1000.0, tz=timezone.utc)
            except (ValueError, OverflowError, OSError):
                continue
            geometry[name] = (strike, expiry, option_type, contract_size)
        if not geometry:
            raise MacroFetchError(f"{label}: no usable instrument geometry")
        return geometry

    def _book_rows(self, currency: str) -> list:
        """The raw book-summary rows (fetched BEFORE geometry — see ``fetch_chain``)."""
        label = f"deribit book summary {currency}"
        result = self._get(
            BOOK_SUMMARY_PATH, {"currency": currency, "kind": "option"}, label
        )
        if not isinstance(result, list) or not result:
            raise MacroFetchError(f"{label}: empty book summary")
        return result

    def _chain(
        self,
        currency: str,
        *,
        spot: float,
        instruments: Dict[str, Tuple[float, datetime, str, float]],
        rows: list,
    ) -> OptionChainFetch:
        label = f"deribit book summary {currency}"
        result = rows
        quotes = []
        skipped = 0
        unjoined = 0
        newest_stamp: Optional[datetime] = None
        for row in result:
            if not isinstance(row, dict):
                skipped += 1
                continue
            name = str(row.get("instrument_name") or "").strip()
            geometry = instruments.get(name)
            open_interest = _numeric(row.get("open_interest"))
            mark_iv = _numeric(row.get("mark_iv"))
            forward = _numeric(row.get("underlying_price"))
            if geometry is None:
                # No LIVE geometry for a listed row: around an expiry roll this is a settled series
                # the book still carries, not bad data. Counted separately so the log can say so.
                skipped += 1
                unjoined += 1
                continue
            if open_interest is None or open_interest < 0:
                skipped += 1
                continue
            # ``mark_iv`` is quoted in PERCENT by the venue; the gamma math takes a decimal.
            if mark_iv is None or forward is None or forward <= 0:
                skipped += 1
                continue
            implied_vol = mark_iv / 100.0
            if not (_MIN_IMPLIED_VOL <= implied_vol <= _MAX_IMPLIED_VOL):
                skipped += 1
                continue
            strike, expiry, option_type, contract_size = geometry
            rate = _numeric(row.get("interest_rate")) or 0.0
            try:
                quotes.append(
                    OptionQuote(
                        instrument_name=name,
                        option_type=option_type,
                        strike=strike,
                        expiry=expiry,
                        open_interest=open_interest,
                        contract_size=contract_size,
                        forward_price=forward,
                        implied_vol=implied_vol,
                        interest_rate=rate,
                    )
                )
            except ValueError:
                # The dataclass is the last fail-closed gate; a row it refuses is skipped, never
                # coerced into a placeholder.
                skipped += 1
                continue
            stamp_ms = _numeric(row.get("creation_timestamp"))
            if stamp_ms is None:
                continue
            try:
                stamp = datetime.fromtimestamp(stamp_ms / 1000.0, tz=timezone.utc)
            except (ValueError, OverflowError, OSError):
                continue
            if newest_stamp is None or stamp > newest_stamp:
                newest_stamp = stamp
        if not quotes:
            raise MacroFetchError(f"{label}: no usable option quotes")
        if newest_stamp is None:
            # Every row lacked a usable stamp -> we cannot place this chain in time. Refuse rather
            # than stamp it with the fetch instant (that would fabricate provenance).
            raise MacroFetchError(f"{label}: no usable snapshot timestamp")
        return OptionChainFetch(
            chain=OptionChain(
                currency=currency,
                spot=spot,
                quotes=tuple(quotes),
                snapshot_at=newest_stamp,
            ),
            skipped_rows=skipped,
            unjoined_rows=unjoined,
        )


__all__ = ["DeribitOptionChainSource", "OptionChainFetch"]
