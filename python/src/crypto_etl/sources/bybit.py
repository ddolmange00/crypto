"""Bybit v5 public read-only client (PLAN I38-e C90-22; STRATEGY §21 컨텍스트 축 — multi-venue OI/funding
aggregation, never a size/sizing input).

**Endpoints (public GET, no key, no auth)**, under ``/v5/market/``:
- ``open-interest`` (``category=linear``, ``symbol``, ``intervalTime``, ``startTime``/``endTime``, ``limit``<=200):
  history via ``startTime``/``endTime`` windowing — measured 2026-09-28, BTCUSDT/ETHUSDT/SOLUSDT/XRPUSDT/BNBUSDT all
  answer at 2021-01-01 (`# unverified initial` how much further back each symbol's own listing goes; a
  window with an empty ``list`` means "before this symbol's own inception or outside Bybit's retention", collapsed
  to ``UNMEASURED`` rather than assumed zero).
- ``funding/history`` (``category=linear``, ``symbol``, ``startTime``/``endTime``, ``limit``<=200): settled funding,
  same windowing, measured back to at least 2021-01-01.

**Key hygiene / allowlist**: no key, no account, no order/position/trade endpoint. :data:`ALLOWED_PATH_PREFIXES`
is the full read surface this module can reach; :func:`fetch_json` refuses any other path before opening a
socket (a guard test asserts this without network, and a Rust architecture tripwire refuses the venue's
authenticated path prefixes and signing headers anywhere in the tree,
`rust/crypto-shadow/tests/no_private_capability.rs`).
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

API_ROOT = "https://api.bybit.com"
USER_AGENT = "crypto-etl/0.1 (research; read-only)"
#: Polite spacing between requests. # unverified initial
REQUEST_SPACING_S = 0.2
#: The only path prefixes this module may request (module docs); order/position/account paths are not here.
ALLOWED_PATH_PREFIXES = ("/v5/market/open-interest", "/v5/market/funding/history")


class BybitError(RuntimeError):
    """A refused or failed Bybit request."""


def _check_allowed(path: str) -> None:
    if not path.startswith(("/",)) or not any(path.startswith(prefix) for prefix in ALLOWED_PATH_PREFIXES):
        raise BybitError(f"path {path!r} is not in ALLOWED_PATH_PREFIXES")


def _get_once(path: str, url: str, timeout_s: float) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        detail = error.read()[:200].decode("utf-8", "replace")
        raise BybitError(f"Bybit {path}: HTTP {error.code}: {detail}") from None
    finally:
        time.sleep(REQUEST_SPACING_S)


def fetch_json(path: str, params: dict[str, Any], *, timeout_s: float = 30.0, attempts: int = 3) -> dict[str, Any]:
    """``GET {API_ROOT}{path}?params``; refuses ``path`` outside :data:`ALLOWED_PATH_PREFIXES` before any request.
    Returns the ``result`` field; a non-zero ``retCode`` raises."""
    _check_allowed(path)
    url = f"{API_ROOT}{path}?{urllib.parse.urlencode(params)}" if params else f"{API_ROOT}{path}"
    body = b""
    for attempt in range(1, attempts + 1):
        try:
            body = _get_once(path, url, timeout_s)
            break
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            if attempt == attempts:
                raise BybitError(f"Bybit {path}: {type(error).__name__} after {attempts} attempts") from None
            time.sleep(3.0 * attempt)
    try:
        document = json.loads(body)
    except json.JSONDecodeError:
        raise BybitError(f"Bybit {path}: body is not JSON") from None
    if document.get("retCode") != 0:
        raise BybitError(f"Bybit {path}: retCode {document.get('retCode')} {document.get('retMsg')!r}")
    if "result" not in document:
        raise BybitError(f"Bybit {path}: payload carries no result")
    return document["result"]


def fetch_open_interest(
    symbol: str, *, interval: str = "1h", start_ms: int | None = None, end_ms: int | None = None, limit: int = 200
) -> list[dict[str, Any]]:
    """``open-interest`` rows of ``symbol`` (linear USDT perp) over an optional ``[start_ms, end_ms]`` window
    (module docs)."""
    params: dict[str, Any] = {"category": "linear", "symbol": symbol, "intervalTime": interval, "limit": limit}
    if start_ms is not None:
        params["startTime"] = start_ms
    if end_ms is not None:
        params["endTime"] = end_ms
    result = fetch_json("/v5/market/open-interest", params)
    return list(result.get("list", []))


def fetch_funding_history(
    symbol: str, *, start_ms: int | None = None, end_ms: int | None = None, limit: int = 200
) -> list[dict[str, Any]]:
    """Settled ``funding/history`` rows of ``symbol`` over an optional ``[start_ms, end_ms]`` window (module
    docs)."""
    params: dict[str, Any] = {"category": "linear", "symbol": symbol, "limit": limit}
    if start_ms is not None:
        params["startTime"] = start_ms
    if end_ms is not None:
        params["endTime"] = end_ms
    result = fetch_json("/v5/market/funding/history", params)
    return list(result.get("list", []))
