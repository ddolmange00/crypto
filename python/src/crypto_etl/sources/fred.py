"""FRED / ALFRED read-only client (PLAN I38-c C90-18 · C90-19): release dates and daily observations.

**Endpoints (public GET, API key only)**: ``https://api.stlouisfed.org/fred/release/dates`` (the dates a FRED release
published data; ``include_release_dates_with_no_data=true`` adds the release's announced future dates) and
``https://api.stlouisfed.org/fred/series/observations`` (``output_type=4`` = initial release only: each observation's
first vintage with its ``realtime_start``, STRATEGY §18-0 8 "actual = 초판"). FRED terms of use (fred.stlouisfed.org
"Terms of Use"): the API needs a free key; series owned by third parties (S&P 500, Cboe VIX) are for personal use and
are not redistributed — their values stay under ``data/`` (git-ignored), never in the repository.

**Key hygiene**: the key is read from the environment variable ``FRED_API_KEY`` only (AGENTS §12), sent as the query
parameter FRED requires, and never printed, logged or written: every error names the endpoint path and the HTTP status,
never the URL (which carries the key).
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

API_ROOT = "https://api.stlouisfed.org/fred"
KEY_ENV = "FRED_API_KEY"
USER_AGENT = "crypto-etl/0.1 (research; read-only)"
#: Polite spacing between requests (FRED allows 120 requests/minute per key). # unverified initial
REQUEST_SPACING_S = 0.6


class FredError(RuntimeError):
    """A refused or failed FRED request; the message never contains the key or the full URL."""


def _key() -> str:
    key = os.environ.get(KEY_ENV, "").strip()
    if not key:
        raise FredError(f"environment variable {KEY_ENV} is not set")
    return key


def _get_once(path: str, url: str, timeout_s: float) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        detail = error.read()[:200].decode("utf-8", "replace")
        raise FredError(f"FRED {path}: HTTP {error.code}: {detail}") from None
    finally:
        time.sleep(REQUEST_SPACING_S)


def fetch_json(path: str, params: dict[str, Any], *, timeout_s: float = 90.0, attempts: int = 3) -> dict[str, Any]:
    """``GET {API_ROOT}/{path}`` with ``file_type=json`` and the key; the parsed body. A transport error (not an HTTP
    status) is retried up to ``attempts`` times with a growing pause."""
    query = {**params, "file_type": "json", "api_key": _key()}
    url = f"{API_ROOT}/{path}?{urllib.parse.urlencode(query)}"
    body = b""
    for attempt in range(1, attempts + 1):
        try:
            body = _get_once(path, url, timeout_s)
            break
        except FredError as error:
            # 429 / 5xx answer with an HTML page; retry them like transport errors (other 4xx are final)
            transient = any(f"HTTP {code}" in str(error) for code in (429, 500, 502, 503, 504))
            if not transient or attempt == attempts:
                raise
            time.sleep(10.0 * attempt)
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            if attempt == attempts:
                raise FredError(f"FRED {path}: {type(error).__name__} after {attempts} attempts") from None
            time.sleep(5.0 * attempt)
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        raise FredError(f"FRED {path}: body is not JSON") from None


def fetch_release_dates(release_id: int, start: str, *, include_no_data: bool) -> list[str]:
    """Dates (``YYYY-MM-DD``, ascending) of release ``release_id`` from ``start`` on."""
    document = fetch_json(
        "release/dates",
        {
            "release_id": release_id,
            "realtime_start": start,
            "realtime_end": "9999-12-31",
            "include_release_dates_with_no_data": "true" if include_no_data else "false",
            "sort_order": "asc",
            "limit": 10000,
        },
    )
    return sorted({item["date"] for item in document.get("release_dates", [])})


def fetch_initial_release(
    series_id: str, observation_start: str, realtime_start: str, realtime_end: str = "9999-12-31"
) -> list[dict[str, str]]:
    """ALFRED initial release of each observation from ``observation_start`` (``output_type=4``): rows with ``date``,
    ``value`` and ``realtime_start`` (the first vintage date). ``realtime_start`` bounds the vintage count (ALFRED
    refuses more than 2000 vintages per request)."""
    try:
        document = _fetch_vintage_window(series_id, observation_start, realtime_start, realtime_end)
    except FredError as error:
        if "No vintage dates exist" in str(error):
            return []  # a discontinued series (DTWEXB) has no vintage in a later window
        raise
    return list(document.get("observations", []))


def _fetch_vintage_window(series_id: str, observation_start: str, realtime_start: str, realtime_end: str) -> dict[str, Any]:
    return fetch_json(
        "series/observations",
        {
            "series_id": series_id,
            "observation_start": observation_start,
            "realtime_start": realtime_start,
            "realtime_end": realtime_end,
            "output_type": 4,
        },
    )


def fetch_current(series_id: str, observation_start: str) -> list[dict[str, str]]:
    """Current FRED values (no vintage history; for series ALFRED does not keep, e.g. ``SP500``)."""
    document = fetch_json("series/observations", {"series_id": series_id, "observation_start": observation_start})
    return list(document.get("observations", []))


def fetch_vintage_snapshot(
    series_id: str, observation_start: str, observation_end: str, vintage_date: str
) -> list[dict[str, str]]:
    """``series_id`` observations in ``[observation_start, observation_end]`` as known on ``vintage_date``
    (ALFRED ``realtime_start=realtime_end=vintage_date``; PLAN I38-f, STRATEGY §18-0 8): the values a reader saw
    that day, any prior-period revision folded in the same as it would have been read then."""
    document = fetch_json(
        "series/observations",
        {
            "series_id": series_id,
            "observation_start": observation_start,
            "observation_end": observation_end,
            "realtime_start": vintage_date,
            "realtime_end": vintage_date,
        },
    )
    return list(document.get("observations", []))
