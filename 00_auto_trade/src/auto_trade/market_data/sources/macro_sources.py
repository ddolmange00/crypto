"""Parse layer for the O6 macro feeds — pure over an injected transport.

Each source builds an allowlisted :class:`MacroRestRequest`, hands it to the injected
``MacroRestTransport``, and parses the raw JSON into a small typed record. Like the
exchange ``binance_rest`` source, the transport does the network I/O and these stay
parse-only, so recorded fixtures and live traffic hit the exact same path.

Failure contract (anti silent-death): a network failure, a non-200 status, or an
unparseable / vendor-error body raises :class:`MacroFetchError`. The collector catches it
per field and grades that field ``MacroFreshness.DEAD`` — absence is an alert, never a
quiet ``None`` folded into a neutral reading (the V2 FRED lesson).
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from typing import List, Optional, Tuple

from auto_trade.market_data.sources.base import TransportNetworkError, TransportResponse
from auto_trade.market_data.sources.macro_transport import (
    MacroRestRequest,
    MacroRestTransport,
    redact_url,
)


class MacroFetchError(Exception):
    """A macro feed did not yield a usable value (network / status / parse). Never silent."""


@dataclass(frozen=True)
class EtfQuote:
    """A Finnhub ETF-proxy quote (SPY/QQQ/UUP/TLT/VIXY)."""

    symbol: str
    price: float  # c (current)
    change_pct: float  # dp (percent change)
    prev_close: float  # pc (previous close)
    event_time: datetime  # t (quote timestamp) — the point-in-time coordinate
    source: str = "unstamped"
    received_at: Optional[datetime] = None
    available_at: Optional[datetime] = None


@dataclass(frozen=True)
class FredObservation:
    """The latest observation of a FRED daily series (DGS10, VIXCLS, …)."""

    series_id: str
    value: float
    event_time: datetime  # observation date (00:00 UTC) — daily, may lag 1-3 days
    source: str = "fred_series"
    received_at: Optional[datetime] = None
    available_at: Optional[datetime] = None


@dataclass(frozen=True)
class EarningsEvent:
    ticker: str
    event_date: date
    hour: Optional[str]  # "bmo"/"amc"/"" per Finnhub


def _require_200(response: TransportResponse, what: str) -> object:
    if response.status_code != 200:
        raise MacroFetchError(f"{what}: HTTP {response.status_code}")
    try:
        payload = json.loads(response.body)
    except (ValueError, TypeError) as exc:
        raise MacroFetchError(f"{what}: unparseable JSON body") from exc
    return payload


def _finite(value: object, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MacroFetchError(f"{what}: value is not numeric ({value!r})")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise MacroFetchError(f"{what}: value is not finite")
    return numeric


class FinnhubQuoteSource:
    """Fetch + parse one Finnhub ETF quote (``/api/v1/quote?symbol=SPY``)."""

    _PATH = "/api/v1/quote"

    def __init__(self, transport: MacroRestTransport) -> None:
        self._transport = transport

    def fetch(self, symbol: str) -> EtfQuote:
        normalized = symbol.strip().upper()
        if not normalized:
            raise MacroFetchError("empty ETF symbol")
        request = MacroRestRequest("finnhub", self._PATH, {"symbol": normalized})
        try:
            response = self._transport.fetch(request)
        except TransportNetworkError as exc:
            raise MacroFetchError(f"finnhub quote {normalized}: network failure") from exc
        payload = _require_200(response, f"finnhub quote {normalized}")
        if not isinstance(payload, dict):
            raise MacroFetchError(f"finnhub quote {normalized}: payload is not an object")
        # Finnhub returns a vendor error object OR {c,d,dp,h,l,o,pc,t}. A subscription-blocked
        # symbol (e.g. an index) returns {"error": "..."} — surface it (redacted) as a fetch
        # error rather than parsing garbage.
        if "error" in payload:
            raise MacroFetchError(
                f"finnhub quote {normalized}: vendor error {redact_url(str(payload.get('error')))}"
            )
        price = _finite(payload.get("c"), f"finnhub quote {normalized} c")
        # A brand-new/halted symbol can return c=0 with t=0 — treat as no data, not a real 0.
        raw_t = payload.get("t")
        if isinstance(raw_t, bool) or not isinstance(raw_t, (int, float)) or raw_t <= 0:
            raise MacroFetchError(f"finnhub quote {normalized}: missing/zero timestamp")
        # An out-of-range / clock-skewed epoch (e.g. t=1e30) makes fromtimestamp raise
        # ValueError/OverflowError/OSError — catch it as a fetch error (⇒ DEAD field) so a
        # single bad timestamp can never escape as an unhandled exception that sinks the cycle.
        try:
            event_time = datetime.fromtimestamp(float(raw_t), tz=timezone.utc)
        except (ValueError, OverflowError, OSError) as exc:
            raise MacroFetchError(f"finnhub quote {normalized}: out-of-range timestamp") from exc
        return EtfQuote(
            symbol=normalized,
            price=price,
            change_pct=_finite(payload.get("dp", 0.0), f"finnhub quote {normalized} dp"),
            prev_close=_finite(payload.get("pc", 0.0), f"finnhub quote {normalized} pc"),
            event_time=event_time,
            source="finnhub_quote",
            received_at=response.received_time,
            available_at=response.received_time,
        )


class YahooIndexSource:
    """Fetch one INDEX level from Yahoo's chart endpoint (``/v8/finance/chart/^VIX``).

    WHY THIS EXISTS. Finnhub does not serve index symbols on our tier — probed 2026-07-22,
    ``/quote?symbol=^VIX`` and ``^TNX`` both return an EMPTY payload while ETFs return normally.
    That is the reason the ETF proxies (VIXY/TLT) exist at all. But a proxy carries only the
    CHANGE, never the LEVEL: VIXY at -2.68% cannot tell you whether VIX is 15 or 45, and the level
    is what identifies the regime. This source supplies the level, plus a previous close so a
    change-rate is derivable and the field can also join the existing risk-score weighting.

    SUBORDINATE BY CONSTRUCTION. Yahoo is an UNOFFICIAL, key-less endpoint, so it is treated as the
    least-trusted feed we have: read-only GET on one allowlisted path, and every failure — network,
    non-200, malformed payload, missing/zero timestamp — raises :class:`MacroFetchError`, which the
    collector grades ``MacroFreshness.DEAD``. A dead field is dropped from the risk score (absent =
    neutral), so if Yahoo disappears the bot loses this nudge and NOTHING else changes.

    Reuses :class:`EtfQuote` verbatim: the shape (symbol/price/change_pct/prev_close/event_time) is
    exactly what a level reading needs, so no parallel type is invented.
    """

    # Yahoo carries the symbol IN THE PATH, and the allowlist pins each one, so this map is the
    # complete set of index symbols this source can ever request.
    _PATHS = {
        "^VIX": "/v8/finance/chart/%5EVIX",
        "^TNX": "/v8/finance/chart/%5ETNX",
    }

    def __init__(self, transport: MacroRestTransport) -> None:
        self._transport = transport

    def fetch(self, symbol: str) -> EtfQuote:
        normalized = symbol.strip().upper()
        path = self._PATHS.get(normalized)
        if path is None:
            raise MacroFetchError(f"yahoo index {normalized}: symbol is not allowlisted")
        label = f"yahoo index {normalized}"
        # range=1d is LOAD-BEARING, not a default. ``chartPreviousClose`` is the close preceding the
        # REQUESTED RANGE, so range=5d makes it the 5-day-ago close and the derived change flips sign
        # against the real session move (probed 2026-07-22: VIX 17.05 read +8.81% vs the true
        # -8.58%). A sign-flipped macro change would push the risk score the wrong way, so the range
        # must stay one day = a true previous-session close.
        request = MacroRestRequest("yahoo", path, {"interval": "1d", "range": "1d"})
        try:
            response = self._transport.fetch(request)
        except TransportNetworkError as exc:
            raise MacroFetchError(f"{label}: network failure") from exc
        payload = _require_200(response, label)
        if not isinstance(payload, dict):
            raise MacroFetchError(f"{label}: payload is not an object")
        chart = payload.get("chart")
        if not isinstance(chart, dict):
            raise MacroFetchError(f"{label}: missing chart object")
        error = chart.get("error")
        if error:
            raise MacroFetchError(f"{label}: vendor error")
        results = chart.get("result")
        if not isinstance(results, list) or not results:
            raise MacroFetchError(f"{label}: empty result")
        meta = results[0].get("meta") if isinstance(results[0], dict) else None
        if not isinstance(meta, dict):
            raise MacroFetchError(f"{label}: missing meta")

        price = _finite(meta.get("regularMarketPrice"), f"{label} regularMarketPrice")
        previous = meta.get("chartPreviousClose")
        if previous is None:
            previous = meta.get("previousClose")
        prev_close = _finite(previous, f"{label} previousClose")
        if prev_close <= 0:
            raise MacroFetchError(f"{label}: non-positive previous close")
        raw_t = meta.get("regularMarketTime")
        if isinstance(raw_t, bool) or not isinstance(raw_t, (int, float)) or raw_t <= 0:
            raise MacroFetchError(f"{label}: missing/zero timestamp")
        try:
            event_time = datetime.fromtimestamp(float(raw_t), tz=timezone.utc)
        except (ValueError, OverflowError, OSError) as exc:
            raise MacroFetchError(f"{label}: out-of-range timestamp") from exc
        return EtfQuote(
            symbol=normalized,
            price=price,
            # Yahoo gives no percent field on meta — derive it from the two levels it does give.
            change_pct=(price - prev_close) / prev_close * 100.0,
            prev_close=prev_close,
            event_time=event_time,
            source="yahoo_index",
            received_at=response.received_time,
            available_at=response.received_time,
        )


@dataclass(frozen=True)
class NewsArticle:
    """One crypto headline from the Finnhub news feed (display-only observation)."""

    article_id: str  # vendor id — the idempotency key for the append-only store
    headline: str
    source: str  # publisher (CoinDesk / Cointelegraph / …)
    url: str
    summary: str
    published_at: datetime  # vendor ``datetime`` epoch — the point-in-time coordinate


class FinnhubNewsSource:
    """Fetch + parse the Finnhub crypto news feed (``/api/v1/news?category=crypto``).

    DISPLAY-ONLY (2026-07-22). Nothing here reaches a trading judgment: the articles are recorded
    for the dashboard's market-briefing panel, which had been showing "뉴스 피드 미관측 — 생산자가
    아직 배선되지 않았습니다" even though the credential and this exact transport were already in
    use by the ETF quote source. Parsing mirrors :class:`FinnhubQuoteSource` — same host key, same
    ``_require_200`` contract, same "a bad row is skipped, never crashes the cycle" discipline.
    """

    _PATH = "/api/v1/news"
    _CATEGORY = "crypto"

    def __init__(self, transport: MacroRestTransport) -> None:
        self._transport = transport

    def fetch(self, *, limit: int = 20) -> List[NewsArticle]:
        request = MacroRestRequest("finnhub", self._PATH, {"category": self._CATEGORY})
        try:
            response = self._transport.fetch(request)
        except TransportNetworkError as exc:
            raise MacroFetchError("finnhub news: network failure") from exc
        payload = _require_200(response, "finnhub news")
        if isinstance(payload, dict) and "error" in payload:
            raise MacroFetchError(
                f"finnhub news: vendor error {redact_url(str(payload.get('error')))}"
            )
        if not isinstance(payload, list):
            raise MacroFetchError("finnhub news: payload is not an array")
        out: List[NewsArticle] = []
        for row in payload:
            # A malformed row is SKIPPED, never fatal: one vendor hiccup must not cost the whole
            # feed (the panel degrades to fewer headlines, which is honest, rather than to empty).
            if not isinstance(row, dict):
                continue
            headline = str(row.get("headline") or "").strip()
            url = str(row.get("url") or "").strip()
            raw_ts = row.get("datetime")
            if not headline or not url:
                continue
            if isinstance(raw_ts, bool) or not isinstance(raw_ts, (int, float)) or raw_ts <= 0:
                continue
            try:
                published_at = datetime.fromtimestamp(float(raw_ts), tz=timezone.utc)
            except (ValueError, OverflowError, OSError):
                continue
            raw_id = row.get("id")
            article_id = (
                str(raw_id) if raw_id not in (None, "") else f"url:{url}"
            )
            out.append(
                NewsArticle(
                    article_id=article_id,
                    headline=headline,
                    source=str(row.get("source") or "").strip() or "unknown",
                    url=url,
                    summary=str(row.get("summary") or "").strip(),
                    published_at=published_at,
                )
            )
            if len(out) >= limit:
                break
        return out


class FredSeriesSource:
    """Fetch + parse the latest observation of a FRED daily series."""

    _PATH = "/fred/series/observations"

    def __init__(self, transport: MacroRestTransport) -> None:
        self._transport = transport

    def fetch_latest(self, series_id: str) -> FredObservation:
        normalized = series_id.strip().upper()
        if not normalized:
            raise MacroFetchError("empty FRED series id")
        # limit=5 (not 1): FRED uses "." for a covered-but-missing date (e.g. DGS10/VIXCLS
        # on a market holiday), and with sort_order=desc that "." can be the newest row. We
        # take the newest observation that carries a REAL numeric value, so a "." landing on
        # row 0 does not false-DEAD the whole field when a valid prior value exists.
        request = MacroRestRequest(
            "fred",
            self._PATH,
            {
                "series_id": normalized,
                "file_type": "json",
                "sort_order": "desc",
                "limit": 5,
            },
        )
        try:
            response = self._transport.fetch(request)
        except TransportNetworkError as exc:
            raise MacroFetchError(f"fred {normalized}: network failure") from exc
        payload = _require_200(response, f"fred {normalized}")
        if not isinstance(payload, dict):
            raise MacroFetchError(f"fred {normalized}: payload is not an object")
        observations = payload.get("observations")
        if not isinstance(observations, list) or not observations:
            raise MacroFetchError(f"fred {normalized}: no observations")
        for latest in observations:  # newest-first; first row with a real value wins
            if not isinstance(latest, dict):
                continue
            raw_value = latest.get("value")
            if raw_value in (None, ".", ""):
                continue
            try:
                value = float(raw_value)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(value):
                continue
            raw_date = latest.get("date")
            if not isinstance(raw_date, str):
                continue
            try:
                observation_day = date.fromisoformat(raw_date.strip())
            except ValueError:
                continue
            event_time = datetime.combine(observation_day, time(0, 0), tzinfo=timezone.utc)
            return FredObservation(
                series_id=normalized,
                value=value,
                event_time=event_time,
                source="fred_series",
                received_at=response.received_time,
                available_at=response.received_time,
            )
        raise MacroFetchError(f"fred {normalized}: no observation with a usable value")


class FinnhubEarningsSource:
    """Fetch + parse the Finnhub earnings calendar for one crypto-correlated ticker."""

    _PATH = "/api/v1/calendar/earnings"

    def __init__(self, transport: MacroRestTransport) -> None:
        self._transport = transport

    def fetch(self, ticker: str, *, from_date: date, to_date: date) -> Tuple[EarningsEvent, ...]:
        normalized = ticker.strip().upper()
        if not normalized:
            raise MacroFetchError("empty earnings ticker")
        request = MacroRestRequest(
            "finnhub",
            self._PATH,
            {"symbol": normalized, "from": from_date.isoformat(), "to": to_date.isoformat()},
        )
        try:
            response = self._transport.fetch(request)
        except TransportNetworkError as exc:
            raise MacroFetchError(f"finnhub earnings {normalized}: network failure") from exc
        payload = _require_200(response, f"finnhub earnings {normalized}")
        if not isinstance(payload, dict):
            raise MacroFetchError(f"finnhub earnings {normalized}: payload is not an object")
        rows = payload.get("earningsCalendar")
        if not isinstance(rows, list):
            raise MacroFetchError(f"finnhub earnings {normalized}: no earningsCalendar")
        out: List[EarningsEvent] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            raw_date = row.get("date")
            if not isinstance(raw_date, str):
                continue
            try:
                event_date = date.fromisoformat(raw_date.strip())
            except ValueError:
                continue
            hour = row.get("hour")
            out.append(
                EarningsEvent(
                    ticker=normalized,
                    event_date=event_date,
                    hour=hour if isinstance(hour, str) else None,
                )
            )
        out.sort(key=lambda event: event.event_date)
        return tuple(out)


__all__ = [
    "EarningsEvent",
    "EtfQuote",
    "FinnhubEarningsSource",
    "FinnhubNewsSource",
    "FinnhubQuoteSource",
    "FredObservation",
    "FredSeriesSource",
    "MacroFetchError",
    "NewsArticle",
]
