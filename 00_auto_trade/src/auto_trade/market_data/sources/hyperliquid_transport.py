"""Credential-free Hyperliquid public transport.

Hyperliquid's public account/market API uses ``POST /info``.  It must not weaken
the project's Binance GET-only transport, so this module owns a separate exact
host/path/body contract.  ``/exchange``, signing material, arbitrary headers and
redirects are unrepresentable.
"""

from __future__ import annotations

import json
import math
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Optional
from urllib.parse import urlsplit

from auto_trade.storage.hyperliquid_endpoints import (
    HYPERLIQUID_INFO_TYPES,
    HYPERLIQUID_INFO_URL,
    HYPERLIQUID_LEADERBOARD_URL,
    HYPERLIQUID_VAULTS_URL,
)
from auto_trade.market_data.sources.base import TransportNetworkError, TransportResponse

DEFAULT_TIMEOUT_SECONDS = 10.0
DEFAULT_USER_AGENT = "auto-trade-hyperliquid-observe/1.0"
MAX_INFO_BYTES = 8 * 1024 * 1024
MAX_STATS_BYTES = 64 * 1024 * 1024

_ADDRESS_KEYS = frozenset({"user", "vaultAddress"})
_FORBIDDEN_KEYS = frozenset(
    {
        "agentAddress",
        "apiKey",
        "authorization",
        "builder",
        "cookie",
        "expiresAfter",
        "nonce",
        "privateKey",
        "secret",
        "signature",
    }
)
_ALLOWED_KEYS_BY_TYPE = {
    "allPerpMetas": frozenset(),
    "clearinghouseState": frozenset({"user", "dex"}),
    "metaAndAssetCtxs": frozenset({"dex"}),
    "perpCategories": frozenset(),
    "perpConciseAnnotations": frozenset(),
    "perpDexs": frozenset(),
    "portfolio": frozenset({"user"}),
    "userFillsByTime": frozenset(
        {"user", "startTime", "endTime", "aggregateByTime"}
    ),
    "vaultDetails": frozenset({"vaultAddress", "user"}),
}

Opener = Callable[[urllib.request.Request, float], Any]


@dataclass(frozen=True)
class HyperliquidInfoRequest:
    info_type: str
    params: Mapping[str, object] = field(default_factory=dict)


class _NoFollowRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


def _build_no_redirect_opener() -> Opener:
    director = urllib.request.build_opener(_NoFollowRedirectHandler)

    def _open(request: urllib.request.Request, timeout: float) -> Any:
        return director.open(request, timeout=timeout)

    return _open


def _now() -> tuple[datetime, float]:
    return datetime.now(timezone.utc), time.monotonic()


def _normal_key(value: object) -> str:
    return str(value).strip().replace("-", "").replace("_", "").lower()


def _valid_address(value: object) -> bool:
    text = str(value)
    if len(text) != 42 or not text.startswith("0x"):
        return False
    try:
        int(text[2:], 16)
    except ValueError:
        return False
    return True


class HyperliquidPublicTransport:
    """Execute only pinned public Hyperliquid stats GETs and allowlisted info POSTs."""

    def __init__(
        self,
        *,
        opener: Optional[Opener] = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        user_agent: str = DEFAULT_USER_AGENT,
        clock: Optional[Callable[[], tuple[datetime, float]]] = None,
    ) -> None:
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be finite and positive")
        if not user_agent.strip():
            raise ValueError("user_agent must be non-empty")
        self._opener = opener or _build_no_redirect_opener()
        self._clock = clock or _now
        self.timeout_seconds = float(timeout_seconds)
        self._user_agent = user_agent

    def fetch_info(self, request: HyperliquidInfoRequest) -> TransportResponse:
        body = self._info_body(request)
        wire = urllib.request.Request(
            HYPERLIQUID_INFO_URL,
            data=body,
            headers={
                "Content-Type": "application/json",
                "User-Agent": self._user_agent,
            },
            method="POST",
        )
        return self._execute(wire, MAX_INFO_BYTES)

    def fetch_leaderboard(self) -> TransportResponse:
        return self._fetch_stats(HYPERLIQUID_LEADERBOARD_URL)

    def fetch_vaults(self) -> TransportResponse:
        return self._fetch_stats(HYPERLIQUID_VAULTS_URL)

    def _fetch_stats(self, url: str) -> TransportResponse:
        if url not in {HYPERLIQUID_LEADERBOARD_URL, HYPERLIQUID_VAULTS_URL}:
            raise ValueError("hyperliquid transport refuses arbitrary stats URL")
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.netloc != "stats-data.hyperliquid.xyz":
            raise ValueError("hyperliquid stats host must be pinned https")
        wire = urllib.request.Request(
            url, headers={"User-Agent": self._user_agent}, method="GET"
        )
        return self._execute(wire, MAX_STATS_BYTES)

    def _info_body(self, request: HyperliquidInfoRequest) -> bytes:
        if not isinstance(request, HyperliquidInfoRequest):
            raise TypeError("expected HyperliquidInfoRequest")
        info_type = request.info_type.strip()
        if info_type not in HYPERLIQUID_INFO_TYPES:
            raise ValueError(f"hyperliquid info type is not allowlisted: {info_type}")
        supplied = set(request.params)
        normalized = {_normal_key(key) for key in supplied}
        forbidden = {_normal_key(key) for key in _FORBIDDEN_KEYS}
        if normalized & forbidden:
            raise ValueError("credential/signing fields are forbidden")
        allowed = _ALLOWED_KEYS_BY_TYPE[info_type]
        if not supplied <= allowed:
            raise ValueError(
                f"unsupported fields for {info_type}: {sorted(supplied - allowed)}"
            )
        for key in supplied & _ADDRESS_KEYS:
            if not _valid_address(request.params[key]):
                raise ValueError(f"{key} must be a 0x-prefixed 20-byte address")
        payload = {"type": info_type, **dict(request.params)}
        return json.dumps(payload, separators=(",", ":"), allow_nan=False).encode()

    def _execute(
        self, wire: urllib.request.Request, max_bytes: int
    ) -> TransportResponse:
        try:
            with self._opener(wire, self.timeout_seconds) as response:
                received_time, received_monotonic = self._clock()
                status = int(response.status)
                headers = tuple(
                    (str(name), str(value)) for name, value in response.headers.items()
                ) if response.headers is not None else ()
                body = response.read(max_bytes + 1)
        except urllib.error.HTTPError as exc:
            received_time, received_monotonic = self._clock()
            status = int(exc.code)
            headers = tuple(
                (str(name), str(value)) for name, value in exc.headers.items()
            ) if exc.headers is not None else ()
            body = exc.read(max_bytes + 1)
        except (urllib.error.URLError, OSError) as exc:
            raise TransportNetworkError(wire.full_url, reason=str(exc)) from exc
        if len(body) > max_bytes:
            raise ValueError("hyperliquid response exceeds bounded size")
        return TransportResponse(
            status_code=status,
            body=body.decode("utf-8", errors="replace"),
            headers=headers,
            received_time=received_time,
            received_monotonic=received_monotonic,
        )


__all__ = [
    "HyperliquidInfoRequest",
    "HyperliquidPublicTransport",
    "MAX_INFO_BYTES",
    "MAX_STATS_BYTES",
]
