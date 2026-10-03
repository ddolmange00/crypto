"""Public CFTC Socrata TFF Futures Only GET client (I47 B2), checked 2026-10-03.

Only https://publicreporting.cftc.gov/resource/gpe5-46if.json is reachable.
ALLOWED_PATH_PREFIXES is an EXACT path allowlist here, not a startswith guard.
Queries use only $where/$order/$limit/$offset, no token, account or signing input.
Redirects are refused before a second socket can open. CME market codes were
measured by the lead: BTC 133741/133742, ETH 146021/146022. Contract sizes come
from each response's contract_units, never from these market-code mappings.

Publication evidence and exclusions are documented in cot_release_calendar:
https://www.cftc.gov/MarketReports/CommitmentsofTraders/ReleaseSchedule/index.htm
https://www.cftc.gov/MarketReports/CommitmentsofTraders/HistoricalSpecialAnnouncements/index.htm
The source has no publication timestamp; report dates alone are not PIT evidence.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from typing import Any

from crypto_etl.cot_release_calendar import validate_day

API_ROOT = "https://publicreporting.cftc.gov"
ALLOWED_PATH_PREFIXES = ("/resource/gpe5-46if.json",)
ALLOWED_QUERY_PARAMETERS = frozenset(("$where", "$order", "$limit", "$offset"))
MARKET_CODES = {"BTC": ("133741", "133742"), "ETH": ("146021", "146022")}
USER_AGENT = "crypto-etl/0.1 (research; public read-only)"
PAGE_SIZE = 1000
MAX_PAGES = 64  # Safety ceiling: far above two weekly markets over 2017-2026.
REQUEST_SPACING_S = 0.3  # unverified initial: polite spacing; no advertised quota assumed.


class CftcError(RuntimeError):
    """A refused request or unusable public-source response."""


class _RefuseRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise CftcError("CFTC redirects are outside the endpoint allowlist")


def validate_allowed_path(path: str) -> None:
    if path not in ALLOWED_PATH_PREFIXES:
        raise CftcError(f"path {path!r} is not in ALLOWED_PATH_PREFIXES")


def fetch_json(path: str, params: dict[str, Any], *, timeout_s: float = 30.0) -> Any:
    """GET the one public endpoint; all guard checks precede opener creation."""
    validate_allowed_path(path)
    if set(params) - ALLOWED_QUERY_PARAMETERS:
        raise CftcError("query parameter outside $where/$order/$limit/$offset")
    url = API_ROOT + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT}, method="GET")
    try:
        opener = urllib.request.build_opener(_RefuseRedirects())
        with opener.open(request, timeout=timeout_s) as response:
            return json.loads(response.read())
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
        raise CftcError(f"CFTC public GET failed: {type(error).__name__}") from None
    finally:
        time.sleep(REQUEST_SPACING_S)


def fetch_tff_page(
    symbol: str, *, from_day: str | None = None, offset: int = 0, limit: int = PAGE_SIZE
) -> list[dict[str, Any]]:
    if symbol not in MARKET_CODES:
        raise CftcError("symbol must be BTC or ETH")
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= PAGE_SIZE:
        raise CftcError("invalid page offset/limit")
    codes = ",".join(f"'{code}'" for code in MARKET_CODES[symbol])
    where = f"cftc_contract_market_code in ({codes}) AND futonly_or_combined = 'FutOnly'"
    if from_day is not None:
        validate_day(from_day)
        where += f" AND report_date_as_yyyy_mm_dd >= '{from_day}T00:00:00'"
    result = fetch_json(ALLOWED_PATH_PREFIXES[0], {
        "$where": where, "$order": "report_date_as_yyyy_mm_dd ASC,cftc_contract_market_code ASC",
        "$limit": limit, "$offset": offset,
    })
    if not isinstance(result, list) or any(not isinstance(row, dict) for row in result) or len(result) > limit:
        raise CftcError("TFF response must be a bounded list of row objects")
    return result


def fetch_tff_pages(symbol: str, *, from_day: str | None = None) -> Iterator[list[dict[str, Any]]]:
    """Oldest-first pages; default starts at the market's first source row."""
    for page_number in range(MAX_PAGES):
        page = fetch_tff_page(symbol, from_day=from_day, offset=page_number * PAGE_SIZE, limit=PAGE_SIZE)
        if not page:
            return
        yield page
        if len(page) < PAGE_SIZE:
            return
    raise CftcError("TFF page ceiling reached; refusing a partial artifact")
