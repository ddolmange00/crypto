"""Deribit network orchestration for the options context layer (PLAN I38-e C90-22): fetch → parse → (DVOL) merge or
(gamma) compute + append. See :mod:`crypto_etl.options` for the pure document builders and
:mod:`crypto_etl.options_gamma` for the GEX math.
"""

from __future__ import annotations

import datetime as dt
import math
from typing import Any

from crypto_etl.options_gamma import CALL, PUT, OptionQuote, build_gamma_profile
from crypto_etl.sources import deribit

#: Deribit index names of the two currencies with a meaningful listed option chain.
CURRENCIES = ("BTC", "ETH")
_INDEX_NAMES = {"BTC": "btc_usd", "ETH": "eth_usd"}
_YEAR_SECONDS = 365.0 * 24.0 * 3600.0
#: Plausibility band for the DECIMAL implied vol (unit-change tripwire: `mark_iv` arrives in PERCENT).
_MIN_IMPLIED_VOL = 0.01
_MAX_IMPLIED_VOL = 5.0


class OptionsFetchError(RuntimeError):
    """A fetch produced no usable rows."""


def fetch_dvol_history(currency: str, start_ms: int, end_ms: int, *, resolution: int = 3600) -> list[tuple[int, float, float, float, float]]:
    """DVOL OHLC rows of ``currency`` over ``[start_ms, end_ms]``, Deribit's per-call cap respected by the caller
    (module docs: `resolution` seconds; the venue caps rows per call, so a multi-year backfill needs several
    calls — this function makes exactly one)."""
    rows = deribit.fetch_volatility_index(currency, start_ms, end_ms, resolution=resolution)
    return [(int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4])) for r in rows]


def _numeric(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    numeric = float(value)
    return numeric if math.isfinite(numeric) else None


_Geometry = dict[str, tuple[float, int, str, float]]


def _parse_instrument_geometry(instruments: list[dict[str, Any]]) -> _Geometry:
    """``instrument_name -> (strike, expiry_ms, option_type, contract_size)`` of every usable open instrument."""
    geometry: _Geometry = {}
    for row in instruments:
        name = str(row.get("instrument_name") or "").strip()
        strike = _numeric(row.get("strike"))
        expiry_ms = _numeric(row.get("expiration_timestamp"))
        contract_size = _numeric(row.get("contract_size"))
        option_type = str(row.get("option_type") or "").strip().lower()
        if not name or strike is None or strike <= 0 or expiry_ms is None:
            continue
        if option_type not in (CALL, PUT) or contract_size is None or contract_size <= 0:
            continue
        geometry[name] = (strike, int(expiry_ms), option_type, contract_size)
    return geometry


def _parse_book_quotes(rows: list[dict[str, Any]], geometry: _Geometry) -> tuple[list[OptionQuote], int | None]:
    """Usable ``(quotes, newest_creation_timestamp_ms)`` joined against ``geometry`` (module docs of
    :func:`fetch_gamma_snapshot`); ``tenor_years`` is left ``0.0`` here, resolved once the snapshot instant is
    known (:func:`_resolve_tenors`)."""
    quotes: list[OptionQuote] = []
    newest_stamp_ms: int | None = None
    for row in rows:
        name = str(row.get("instrument_name") or "").strip()
        geom = geometry.get(name)
        if geom is None:
            continue  # settled series still listed at an expiry roll (module docs); benign.
        strike, _expiry_ms, option_type, contract_size = geom
        open_interest = _numeric(row.get("open_interest"))
        mark_iv = _numeric(row.get("mark_iv"))
        forward = _numeric(row.get("underlying_price"))
        if open_interest is None or open_interest < 0 or mark_iv is None or forward is None or forward <= 0:
            continue
        implied_vol = mark_iv / 100.0
        if not (_MIN_IMPLIED_VOL <= implied_vol <= _MAX_IMPLIED_VOL):
            continue
        stamp_ms = _numeric(row.get("creation_timestamp"))
        if stamp_ms is not None:
            newest_stamp_ms = max(newest_stamp_ms or 0, int(stamp_ms))
        quotes.append(OptionQuote(
            instrument_name=name, option_type=option_type, strike=strike, tenor_years=0.0,
            open_interest=open_interest, contract_size=contract_size,
            forward_price=forward, implied_vol=implied_vol,
            interest_rate=_numeric(row.get("interest_rate")) or 0.0,
        ))
    return quotes, newest_stamp_ms


def _resolve_tenors(quotes: list[OptionQuote], geometry: _Geometry, snapshot_at_ms: int) -> list[OptionQuote]:
    """``quotes`` with ``tenor_years`` filled from each instrument's expiry and the snapshot instant."""
    snapshot_at_s = snapshot_at_ms / 1000.0
    return [
        OptionQuote(
            instrument_name=q.instrument_name, option_type=q.option_type, strike=q.strike,
            tenor_years=(geometry[q.instrument_name][1] / 1000.0 - snapshot_at_s) / _YEAR_SECONDS,
            open_interest=q.open_interest, contract_size=q.contract_size,
            forward_price=q.forward_price, implied_vol=q.implied_vol, interest_rate=q.interest_rate,
        )
        for q in quotes
    ]


def fetch_gamma_snapshot(currency: str) -> tuple[int, Any]:
    """Fetches one option-chain snapshot of ``currency`` and computes its :class:`GammaProfile`
    (``crypto_etl.options_gamma``); ``(snapshot_at_us, profile_or_none)``. Order: index price, then book summary,
    then instruments (module docs of :mod:`crypto_etl.sources.deribit`); a network failure on any of the three
    raises."""
    normalized = currency.strip().upper()
    index_name = _INDEX_NAMES.get(normalized)
    if index_name is None:
        raise OptionsFetchError(f"deribit gamma {normalized}: currency is not allowlisted")
    spot = deribit.fetch_index_price(index_name)
    rows = deribit.fetch_book_summary(normalized, kind="option")
    instruments = deribit.fetch_instruments(normalized, kind="option", expired=False)
    geometry = _parse_instrument_geometry(instruments)
    if not geometry:
        raise OptionsFetchError(f"deribit gamma {normalized}: no usable instrument geometry")
    quotes, newest_stamp_ms = _parse_book_quotes(rows, geometry)
    if not quotes:
        raise OptionsFetchError(f"deribit gamma {normalized}: no usable option quotes")
    if newest_stamp_ms is None:
        raise OptionsFetchError(f"deribit gamma {normalized}: no usable snapshot timestamp")
    resolved = _resolve_tenors(quotes, geometry, newest_stamp_ms)
    return newest_stamp_ms * 1000, build_gamma_profile(normalized, spot, resolved)


def now_ms() -> int:
    return int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000)
