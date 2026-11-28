"""Binance mainnet public read-only REST client for one-shot ETL reference prices (PLAN I38-e C90-22;
AGENTS.md §2 "Binance mainnet public market-data GET… may be used read-only"). Separate from the Rust live
recorder (`rust/crypto-runtime/src/live/`), which streams continuously for the shadow book; this module is for
low-frequency Python ETL context (Coinbase-vs-Binance premium) fetched at run time, not for the decision path.

**Endpoints (public GET, no key, no auth)**:
- ``https://api.binance.com/api/v3/ticker/price`` — spot last price.
- ``https://fapi.binance.com/fapi/v1/premiumIndex`` — USDⓈ-M mark price (perp reference).

**Key hygiene / allowlist**: no key, no signature. :data:`ALLOWED_PATHS` (per host) is the full read surface this
module can reach; :func:`fetch_json` refuses any other host/path before opening a socket (a guard test asserts
this without network, and the existing Rust architecture tripwire already refuses Binance's signed/account/order
surface anywhere in the tree, `rust/crypto-shadow/tests/no_private_capability.rs`).
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

USER_AGENT = "crypto-etl/0.1 (research; read-only)"
#: Polite spacing between requests. # unverified initial
REQUEST_SPACING_S = 0.2
SPOT_HOST = "https://api.binance.com"
FUTURES_HOST = "https://fapi.binance.com"
#: The only (host, path) pairs this module may request (module docs); order/account paths are not here.
ALLOWED_PATHS: dict[str, tuple[str, ...]] = {
    SPOT_HOST: ("/api/v3/ticker/price",),
    # fundingRate · fundingInfo: settled funding history and per-symbol interval (public market data, AGENTS §2) — the
    # current month that data.binance.vision only publishes after the month ends (crypto_etl.funding_rest)
    # klines · openInterestHist · 롱숏비 2종: TERDIEN V2 섀도우 신호 엔진이 레이크(어제까지) 뒤 최근분을 잇는 공개 시세(2026-10-25)
    FUTURES_HOST: ("/fapi/v1/premiumIndex", "/fapi/v1/fundingRate", "/fapi/v1/fundingInfo", "/fapi/v1/klines",
                   "/futures/data/openInterestHist", "/futures/data/topLongShortPositionRatio", "/futures/data/globalLongShortAccountRatio"),
}


class BinancePublicError(RuntimeError):
    """A refused or failed Binance public request."""


def _check_allowed(host: str, path: str) -> None:
    allowed = ALLOWED_PATHS.get(host, ())
    if not path.startswith(("/",)) or not any(path.startswith(prefix) for prefix in allowed):
        raise BinancePublicError(f"{host}{path!r} is not in ALLOWED_PATHS")


def _get_once(host: str, path: str, url: str, timeout_s: float) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        detail = error.read()[:200].decode("utf-8", "replace")
        raise BinancePublicError(f"Binance {host}{path}: HTTP {error.code}: {detail}") from None
    finally:
        time.sleep(REQUEST_SPACING_S)


def fetch_json(host: str, path: str, params: dict[str, Any], *, timeout_s: float = 30.0, attempts: int = 3) -> Any:
    """``GET {host}{path}?params``; refuses ``(host, path)`` outside :data:`ALLOWED_PATHS` before any request."""
    _check_allowed(host, path)
    url = f"{host}{path}?{urllib.parse.urlencode(params)}" if params else f"{host}{path}"
    body = b""
    for attempt in range(1, attempts + 1):
        try:
            body = _get_once(host, path, url, timeout_s)
            break
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            if attempt == attempts:
                raise BinancePublicError(f"Binance {host}{path}: {type(error).__name__} after {attempts} attempts") from None
            time.sleep(3.0 * attempt)
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        raise BinancePublicError(f"Binance {host}{path}: body is not JSON") from None


def fetch_spot_price(symbol: str) -> float:
    """Spot last price of ``symbol`` (e.g. ``BTCUSDT``)."""
    document = fetch_json(SPOT_HOST, "/api/v3/ticker/price", {"symbol": symbol})
    return float(document["price"])


def fetch_perp_mark_price(symbol: str) -> float:
    """USDⓈ-M perp mark price of ``symbol`` (e.g. ``BTCUSDT``)."""
    document = fetch_json(FUTURES_HOST, "/fapi/v1/premiumIndex", {"symbol": symbol})
    return float(document["markPrice"])


def fetch_funding_history(symbol: str, start_ms: int, end_ms: int) -> list[dict[str, Any]]:
    """Settled funding rows of ``symbol`` with ``start_ms <= fundingTime <= end_ms``, ascending (``/fapi/v1/fundingRate``,
    1000 rows per page)."""
    rows: list[dict[str, Any]] = []
    cursor = start_ms
    while cursor <= end_ms:
        page = fetch_json(FUTURES_HOST, "/fapi/v1/fundingRate", {"symbol": symbol, "startTime": cursor, "endTime": end_ms, "limit": 1000})
        if not page:
            break
        rows.extend(page)
        if len(page) < 1000:
            break
        cursor = int(page[-1]["fundingTime"]) + 1
    return rows


def fetch_funding_intervals() -> dict[str, int]:
    """``symbol -> fundingIntervalHours`` of the symbols whose interval was adjusted (``/fapi/v1/fundingInfo``); a symbol
    not listed settles every 8 h (Binance USDⓈ-M default)."""
    return {row["symbol"]: int(row["fundingIntervalHours"]) for row in fetch_json(FUTURES_HOST, "/fapi/v1/fundingInfo", {})}
