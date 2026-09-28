"""Kalshi public prediction-market read-only client (PLAN I38-f; STRATEGY §18-0 1 "예상값 = 발표 전 저장본만" —
대표님 2026-09-28 승인: Kalshi 내재 확률을 설문 컨센서스와 구분되는 별도 이름 ``MARKET_IMPLIED``의 자유·합법 출처로 쓴다).

**Endpoints (public GET, no key, no auth)**: ``/events`` (``series_ticker``, ``limit``) lists an indicator's
scheduled events (CPI · NFP · core PCE · FOMC decisions), each carrying ``sub_title`` ("In <Mon> <yyyy>" for a
reference month, "On <Mon> <d>, <yyyy>" for an FOMC meeting day) — the reference the ticker prefix alone does not
reliably give (2026-09-28 probe: the naming convention changed mid-series, e.g. ``CPI-22JUN`` vs ``KXCPI-26AUG``,
both returned by one ``series_ticker=KXCPI`` query). ``/markets`` and ``/historical/markets`` (``event_ticker``)
list an event's ladder rungs (or FOMC's mutually-exclusive outcomes); which one answers depends on the market's
age, not the caller (2026-09-28 probe: ``/markets`` 404s a settled 2022 event, ``/historical/markets/.../
candlesticks`` 404s a 2026 ticker) — :func:`fetch_event_markets` and :func:`fetch_candlesticks` try both and keep
whichever responds. ``/historical/markets/{ticker}/candlesticks`` and ``/series/{series}/markets/{ticker}/
candlesticks`` (``start_ts``, ``end_ts`` epoch seconds, ``period_interval`` minutes) give hourly quote history
(``yes_bid``/``yes_ask``; ``price`` is trade-based and can be null on a quiet hour, the quotes are not).

**Key hygiene / allowlist**: no key, no account, no order or portfolio path. :data:`ALLOWED_PATH_PREFIXES` is the
full read surface this module can reach; :func:`fetch_json` refuses any other path before opening a socket (a
guard test asserts this without network).
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

API_ROOT = "https://api.elections.kalshi.com/trade-api/v2"
USER_AGENT = "crypto-etl/0.1 (research; read-only)"
#: Polite spacing between requests. # unverified initial
REQUEST_SPACING_S = 0.5
#: The only path prefixes this module may request (module docs); account/order/portfolio paths are not here.
ALLOWED_PATH_PREFIXES = ("/events", "/markets", "/historical/markets", "/series/")


class KalshiError(RuntimeError):
    """A refused or failed Kalshi request."""


def _check_allowed(path: str) -> None:
    if not path.startswith(("/",)) or not any(path.startswith(prefix) for prefix in ALLOWED_PATH_PREFIXES):
        raise KalshiError(f"path {path!r} is not in ALLOWED_PATH_PREFIXES")


def _get_once(path: str, url: str, timeout_s: float) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        detail = error.read()[:200].decode("utf-8", "replace")
        raise KalshiError(f"Kalshi {path}: HTTP {error.code}: {detail}") from None
    finally:
        time.sleep(REQUEST_SPACING_S)


def fetch_json(path: str, params: dict[str, Any], *, timeout_s: float = 30.0, attempts: int = 3) -> dict[str, Any]:
    """``GET {API_ROOT}{path}`` with ``params``; refuses ``path`` outside :data:`ALLOWED_PATH_PREFIXES` before any
    request. A transport error (not an HTTP status) is retried with a growing pause."""
    _check_allowed(path)
    url = f"{API_ROOT}{path}?{urllib.parse.urlencode(params)}" if params else f"{API_ROOT}{path}"
    body = b""
    for attempt in range(1, attempts + 1):
        try:
            body = _get_once(path, url, timeout_s)
            break
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            if attempt == attempts:
                raise KalshiError(f"Kalshi {path}: {type(error).__name__} after {attempts} attempts") from None
            time.sleep(3.0 * attempt)
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        raise KalshiError(f"Kalshi {path}: body is not JSON") from None


def fetch_events(series_ticker: str, *, limit: int = 200) -> list[dict[str, Any]]:
    """Every event of ``series_ticker`` (module docs; a single call covers a naming-convention change)."""
    document = fetch_json("/events", {"series_ticker": series_ticker, "limit": limit})
    return list(document.get("events", []))


def _dedup_by_ticker(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: dict[str, dict[str, Any]] = {}
    for row in rows:
        seen.setdefault(row["ticker"], row)
    return list(seen.values())


def fetch_event_markets(event_ticker: str) -> list[dict[str, Any]]:
    """The ladder rungs (or FOMC outcomes) of ``event_ticker``: tries ``/markets`` then ``/historical/markets``
    (module docs), unioned by ``ticker`` (usually only one of the two answers)."""
    rows: list[dict[str, Any]] = []
    for path in ("/markets", "/historical/markets"):
        try:
            document = fetch_json(path, {"event_ticker": event_ticker})
        except KalshiError:
            continue
        rows.extend(document.get("markets", []))
    return _dedup_by_ticker(rows)


def fetch_candlesticks(
    series_ticker: str, ticker: str, start_ts: int, end_ts: int, *, period_interval: int = 60
) -> list[dict[str, Any]]:
    """Hourly candlesticks of ``ticker`` over ``[start_ts, end_ts]`` (epoch seconds): tries
    ``/historical/markets/{ticker}/candlesticks`` then ``/series/{series_ticker}/markets/{ticker}/candlesticks``
    (module docs)."""
    params = {"start_ts": start_ts, "end_ts": end_ts, "period_interval": period_interval}
    for path in (f"/historical/markets/{ticker}/candlesticks", f"/series/{series_ticker}/markets/{ticker}/candlesticks"):
        try:
            document = fetch_json(path, params)
        except KalshiError:
            continue
        return list(document.get("candlesticks", []))
    raise KalshiError(f"Kalshi candlesticks: neither path answered for {ticker!r}")
