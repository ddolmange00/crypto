"""Deribit public JSON-RPC-over-HTTP read-only client (PLAN I38-e C90-22; STRATEGY §21 컨텍스트 축 —
options enter only as context evidence, never sizing, D-19).

**Endpoints (public GET, no key, no auth)**, all under ``/api/v2/public/``:
- ``get_volatility_index_data`` — DVOL (BTC/ETH) OHLC history, ``resolution`` seconds. Measured
  2026-09-28: BTC DVOL has no data before 2021-04-01T00:00Z (empty result, not an error) — the venue's own
  launch date, so history before it is `UNMEASURED`, not zero.
- ``get_index_price`` — the venue's own spot index (the GEX reference price, ``index_name`` e.g. ``btc_usd``).
- ``get_book_summary_by_currency`` — per-instrument ``open_interest`` / ``mark_iv`` (percent) / ``underlying_price``
  (the expiry's forward) / ``interest_rate`` / ``creation_timestamp`` (the response SNAPSHOT instant, not a
  per-instrument quote time — verified against the docs cited in :mod:`crypto_etl.options_gamma`).
- ``get_instruments`` — authoritative strike / expiry / option type / contract size per open instrument (never
  parsed out of the instrument-name string).

Forward-only for the option chain (no free historical order book / OI snapshots exist for Deribit options); DVOL
can be backfilled from 2021-04-01.

**Key hygiene / allowlist**: no key, no account, no order/portfolio/trading method. :data:`ALLOWED_METHODS` is the
full read surface this module can reach; :func:`fetch_json` refuses any other method before opening a socket (a
guard test asserts this without network, and a Rust architecture tripwire refuses the venue's authenticated method
namespace anywhere in the tree, `rust/crypto-shadow/tests/no_private_capability.rs`). This module only ever calls
``API_ROOT`` (``.../public``) methods.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

API_ROOT = "https://www.deribit.com/api/v2/public"
USER_AGENT = "crypto-etl/0.1 (research; read-only)"
#: Polite spacing between requests. # unverified initial
REQUEST_SPACING_S = 0.3
#: The only JSON-RPC methods this module may call (module docs); no order/portfolio/private method is here.
ALLOWED_METHODS = (
    "get_volatility_index_data",
    "get_index_price",
    "get_book_summary_by_currency",
    "get_instruments",
)


class DeribitError(RuntimeError):
    """A refused or failed Deribit request."""


def _check_allowed(method: str) -> None:
    if method not in ALLOWED_METHODS:
        raise DeribitError(f"method {method!r} is not in ALLOWED_METHODS")


def _get_once(method: str, url: str, timeout_s: float) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        detail = error.read()[:200].decode("utf-8", "replace")
        raise DeribitError(f"Deribit {method}: HTTP {error.code}: {detail}") from None
    finally:
        time.sleep(REQUEST_SPACING_S)


def fetch_json(method: str, params: dict[str, Any], *, timeout_s: float = 30.0, attempts: int = 3) -> Any:
    """``GET {API_ROOT}/{method}?params`` (JSON-RPC over GET, Deribit's own convention for ``public/*``); refuses
    ``method`` outside :data:`ALLOWED_METHODS` before any request. Returns the ``result`` field; a vendor
    ``error`` object raises."""
    _check_allowed(method)
    url = f"{API_ROOT}/{method}?{urllib.parse.urlencode(params)}" if params else f"{API_ROOT}/{method}"
    body = b""
    for attempt in range(1, attempts + 1):
        try:
            body = _get_once(method, url, timeout_s)
            break
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            if attempt == attempts:
                raise DeribitError(f"Deribit {method}: {type(error).__name__} after {attempts} attempts") from None
            time.sleep(3.0 * attempt)
    try:
        document = json.loads(body)
    except json.JSONDecodeError:
        raise DeribitError(f"Deribit {method}: body is not JSON") from None
    if document.get("error") is not None:
        raise DeribitError(f"Deribit {method}: vendor error {document['error']!r}")
    if "result" not in document:
        raise DeribitError(f"Deribit {method}: payload carries no result")
    return document["result"]


def fetch_volatility_index(currency: str, start_ms: int, end_ms: int, *, resolution: int = 3600) -> list[list[float]]:
    """``[[timestamp_ms, open, high, low, close], ...]`` DVOL OHLC rows (module docs)."""
    result = fetch_json(
        "get_volatility_index_data",
        {"currency": currency, "start_timestamp": start_ms, "end_timestamp": end_ms, "resolution": resolution},
    )
    return list(result.get("data", []))


def fetch_index_price(index_name: str) -> float:
    """The venue's own spot index (module docs)."""
    result = fetch_json("get_index_price", {"index_name": index_name})
    return float(result["index_price"])


def fetch_book_summary(currency: str, *, kind: str = "option") -> list[dict[str, Any]]:
    """Per-instrument book summary rows of ``currency`` (module docs)."""
    result = fetch_json("get_book_summary_by_currency", {"currency": currency, "kind": kind})
    return list(result)


def fetch_instruments(currency: str, *, kind: str = "option", expired: bool = False) -> list[dict[str, Any]]:
    """Authoritative instrument geometry rows of ``currency`` (module docs)."""
    result = fetch_json("get_instruments", {"currency": currency, "kind": kind, "expired": str(expired).lower()})
    return list(result)
