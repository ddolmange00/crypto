"""Coinbase Exchange public read-only client (PLAN I38-e C90-22; STRATEGY §21 컨텍스트 축 — Coinbase spot vs
Binance perp/spot premium, never a size/sizing input).

**Endpoints (public GET, no key, no auth)**, under ``/products/``:
- ``{product_id}/ticker`` — best bid/ask + last trade price, current only.
- ``{product_id}/candles`` (``granularity`` seconds, ``start``/``end`` ISO8601, <=300 candles per call): spot OHLCV
  history — measured 2026-09-28, BTC-USD/ETH-USD/SOL-USD/XRP-USD answer; Coinbase does not list a BNB spot market
  (BNB is a Binance-native token), so the Coinbase side of the BNB premium is `UNMEASURED` by construction, not a
  fetch failure.

**Key hygiene / allowlist**: no key, no account, no order endpoint. :data:`ALLOWED_PATH_PREFIXES` is the full read
surface this module can reach; :func:`fetch_json` refuses any other path before opening a socket (a guard test
asserts this without network, and a Rust architecture tripwire refuses the venue's authenticated path prefix and
signing headers anywhere in the tree, `rust/crypto-shadow/tests/no_private_capability.rs`).
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

API_ROOT = "https://api.exchange.coinbase.com"
USER_AGENT = "crypto-etl/0.1 (research; read-only)"
#: Polite spacing between requests (Coinbase Exchange public rate limit ~10 req/s). # unverified initial
REQUEST_SPACING_S = 0.2
#: The only path prefixes this module may request (module docs); order/account paths are not here.
ALLOWED_PATH_PREFIXES = ("/products/",)
#: Products a core symbol maps to; BNB has no Coinbase spot listing (module docs).
CORE_PRODUCTS = {"BTC": "BTC-USD", "ETH": "ETH-USD", "SOL": "SOL-USD", "XRP": "XRP-USD"}


class CoinbaseError(RuntimeError):
    """A refused or failed Coinbase request."""


def _check_allowed(path: str) -> None:
    if not path.startswith(("/",)) or not any(path.startswith(prefix) for prefix in ALLOWED_PATH_PREFIXES):
        raise CoinbaseError(f"path {path!r} is not in ALLOWED_PATH_PREFIXES")


def _get_once(path: str, url: str, timeout_s: float) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        detail = error.read()[:200].decode("utf-8", "replace")
        raise CoinbaseError(f"Coinbase {path}: HTTP {error.code}: {detail}") from None
    finally:
        time.sleep(REQUEST_SPACING_S)


def fetch_json(path: str, params: dict[str, Any], *, timeout_s: float = 30.0, attempts: int = 3) -> Any:
    """``GET {API_ROOT}{path}?params``; refuses ``path`` outside :data:`ALLOWED_PATH_PREFIXES` before any
    request."""
    _check_allowed(path)
    url = f"{API_ROOT}{path}?{urllib.parse.urlencode(params)}" if params else f"{API_ROOT}{path}"
    body = b""
    for attempt in range(1, attempts + 1):
        try:
            body = _get_once(path, url, timeout_s)
            break
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            if attempt == attempts:
                raise CoinbaseError(f"Coinbase {path}: {type(error).__name__} after {attempts} attempts") from None
            time.sleep(3.0 * attempt)
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        raise CoinbaseError(f"Coinbase {path}: body is not JSON") from None


def fetch_ticker(product_id: str) -> dict[str, Any]:
    """Current best bid/ask + last trade of ``product_id`` (module docs)."""
    document = fetch_json(f"/products/{product_id}/ticker", {})
    if not isinstance(document, dict) or "price" not in document:
        raise CoinbaseError(f"Coinbase ticker {product_id}: unusable payload {document!r}")
    return document


def fetch_candles(
    product_id: str, *, granularity: int = 300, start: str | None = None, end: str | None = None
) -> list[list[float]]:
    """``[[time_s, low, high, open, close, volume], ...]`` candles of ``product_id`` (module docs)."""
    params: dict[str, Any] = {"granularity": granularity}
    if start is not None:
        params["start"] = start
    if end is not None:
        params["end"] = end
    document = fetch_json(f"/products/{product_id}/candles", params)
    if not isinstance(document, list):
        raise CoinbaseError(f"Coinbase candles {product_id}: unusable payload {document!r}")
    return document
