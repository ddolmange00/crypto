"""OKX v5 public read-only client (PLAN I38-e C90-22; STRATEGY §21 컨텍스트 축 — multi-venue OI/funding
aggregation, never a size/sizing input).

**Endpoints (public GET, no key, no auth)**, under ``/api/v5/public/``:
- ``open-interest`` (``instType=SWAP``, ``instId``): a CURRENT snapshot only — OKX's public API has no history
  parameter on this endpoint, so this stream is forward-only from first collection (measured 2026-09-28: one row,
  no ``before``/``after`` cursor accepted).
- ``funding-rate-history`` (``instId``, ``before``/``after`` cursor, ``limit``<=100): settled funding, PAGINATED but
  measured 2026-09-28 to answer only within roughly the last 3 months regardless of how far back ``before`` is set
  (a request with ``before`` = 2022-01-01 still returned rows from ~2026-06) — an undocumented server-side retention
  window, not a client bug; older funding is `UNMEASURED` from this endpoint.

**Key hygiene / allowlist**: no key, no account, no trade/position/asset endpoint. :data:`ALLOWED_PATH_PREFIXES`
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

API_ROOT = "https://www.okx.com"
USER_AGENT = "crypto-etl/0.1 (research; read-only)"
#: Polite spacing between requests. # unverified initial
REQUEST_SPACING_S = 0.2
#: The only path prefixes this module may request (module docs); trade/account/asset paths are not here.
ALLOWED_PATH_PREFIXES = ("/api/v5/public/open-interest", "/api/v5/public/funding-rate-history")


class OkxError(RuntimeError):
    """A refused or failed OKX request."""


def _check_allowed(path: str) -> None:
    if not path.startswith(("/",)) or not any(path.startswith(prefix) for prefix in ALLOWED_PATH_PREFIXES):
        raise OkxError(f"path {path!r} is not in ALLOWED_PATH_PREFIXES")


def _get_once(path: str, url: str, timeout_s: float) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        detail = error.read()[:200].decode("utf-8", "replace")
        raise OkxError(f"OKX {path}: HTTP {error.code}: {detail}") from None
    finally:
        time.sleep(REQUEST_SPACING_S)


def fetch_json(path: str, params: dict[str, Any], *, timeout_s: float = 30.0, attempts: int = 3) -> list[Any]:
    """``GET {API_ROOT}{path}?params``; refuses ``path`` outside :data:`ALLOWED_PATH_PREFIXES` before any request.
    Returns the ``data`` array; a non-``"0"`` ``code`` raises."""
    _check_allowed(path)
    url = f"{API_ROOT}{path}?{urllib.parse.urlencode(params)}" if params else f"{API_ROOT}{path}"
    body = b""
    for attempt in range(1, attempts + 1):
        try:
            body = _get_once(path, url, timeout_s)
            break
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            if attempt == attempts:
                raise OkxError(f"OKX {path}: {type(error).__name__} after {attempts} attempts") from None
            time.sleep(3.0 * attempt)
    try:
        document = json.loads(body)
    except json.JSONDecodeError:
        raise OkxError(f"OKX {path}: body is not JSON") from None
    if document.get("code") != "0":
        raise OkxError(f"OKX {path}: code {document.get('code')} {document.get('msg')!r}")
    return list(document.get("data", []))


def fetch_open_interest(inst_id: str) -> dict[str, Any] | None:
    """The current ``open-interest`` snapshot of ``inst_id`` (module docs), or ``None`` if the venue lists none."""
    rows = fetch_json("/api/v5/public/open-interest", {"instType": "SWAP", "instId": inst_id})
    return rows[0] if rows else None


def fetch_funding_rate_history(
    inst_id: str, *, before_ms: int | None = None, after_ms: int | None = None, limit: int = 100
) -> list[dict[str, Any]]:
    """``funding-rate-history`` rows of ``inst_id`` (module docs). OKX's cursor semantics: ``before`` = strictly
    newer than the given ``fundingTime`` (paginate BACKWARD in time by re-issuing with the oldest row's
    ``fundingTime``), ``after`` = strictly older."""
    params: dict[str, Any] = {"instId": inst_id, "limit": limit}
    if before_ms is not None:
        params["before"] = before_ms
    if after_ms is not None:
        params["after"] = after_ms
    return fetch_json("/api/v5/public/funding-rate-history", params)
