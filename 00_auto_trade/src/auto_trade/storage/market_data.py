"""Credential-free request descriptions for public Binance USD-M market data."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Mapping, Tuple
from urllib.parse import urlencode

from auto_trade.storage.endpoints import PublicMarketDataEndpoint


_PUBLIC_REST_PATHS = frozenset(
    {
        "/fapi/v1/depth",
        "/fapi/v1/klines",
        # Exchange server time. Public, unauthenticated, parameterless GET — the same
        # market-data read carve-out as every other path here (no /order, /account,
        # api-key or HMAC). It is the exchange's own published clock reference, read so
        # the runtime can express its wall clock on the exchange timeline instead of on a
        # drifting local clock (observe/sources/exchange_clock.py).
        "/fapi/v1/time",
        "/fapi/v1/premiumIndex",
        "/fapi/v1/fundingRate",
        "/fapi/v1/fundingInfo",
        "/fapi/v1/openInterest",
        "/fapi/v1/ticker/bookTicker",
        "/fapi/v1/exchangeInfo",
        # Compressed/aggregate trades — the X7 maker tape's authoritative source (maker
        # 캠페인 슬라이스 A, 설계 SSOT = 01_flow_V3/07_execute/MAKER_WIRING_DESIGN.md §②).
        # Public, unauthenticated GET, IP weight 20 — the same market-data read carve-out
        # as every other path here (no /order, /account, api-key or HMAC).
        "/fapi/v1/aggTrades",
        "/futures/data/globalLongShortAccountRatio",
        # Top-trader position long/short ratio ("smart money" exposure). Public,
        # unauthenticated GET — same market-data read carve-out as the other
        # /futures/data/* ratio endpoints (no /order, /account, api-key or HMAC).
        "/futures/data/topLongShortPositionRatio",
        # Top-trader ACCOUNT long/short ratio — the unit-matched counterpart of
        # ``globalLongShortAccountRatio`` (both count ACCOUNTS, while the position
        # ratio above weighs NOTIONAL). D-3 adds it so a crowd<->smart-money
        # divergence can be taken between two ratios of the same unit. Public,
        # unauthenticated GET — same market-data read carve-out as the other
        # /futures/data/* ratio endpoints (no /order, /account, api-key or HMAC).
        "/futures/data/topLongShortAccountRatio",
        "/futures/data/openInterestHist",
        "/futures/data/takerlongshortRatio",
    }
)
_FORBIDDEN_PARAMETER_KEYS = frozenset(
    {
        "api_key",
        "apikey",
        "signature",
        "secret",
        "timestamp",
        "recvwindow",
        "listenkey",
        "x_mbx_apikey",
        "authorization",
    }
)
_SYMBOL = re.compile(r"^[A-Z0-9]{5,20}$")
_STREAM = re.compile(
    r"^(?:aggTrade|bookTicker|forceOrder|markPrice(?:@1s)?|"
    r"depth(?:@(?:100ms|250ms|500ms))?|"
    r"kline_(?:1m|3m|5m|15m|30m|1h|2h|4h|6h|8h|12h|1d))$"
)


@dataclass(frozen=True)
class PublicRestRequest:
    method: str
    url: str
    headers: Tuple[Tuple[str, str], ...] = ()


@dataclass(frozen=True)
class PublicWebSocketRequest:
    url: str
    stream_name: str


@dataclass(frozen=True)
class PublicMarketDataRequestBuilder:
    endpoint: PublicMarketDataEndpoint

    @classmethod
    def binance_usdm(cls) -> "PublicMarketDataRequestBuilder":
        return cls(PublicMarketDataEndpoint.binance_usdm())

    def rest(
        self,
        path: str,
        parameters: Mapping[str, object],
    ) -> PublicRestRequest:
        if path not in _PUBLIC_REST_PATHS:
            raise ValueError("path is not an allowlisted public market-data path")
        normalized = {str(key).strip().lower().replace("-", "_") for key in parameters}
        if normalized & _FORBIDDEN_PARAMETER_KEYS:
            raise ValueError("credential/signing parameters are forbidden")
        query = urlencode(sorted((str(key), str(value)) for key, value in parameters.items()))
        url = f"{self.endpoint.rest_base_url}{path}"
        if query:
            url = f"{url}?{query}"
        return PublicRestRequest(method="GET", url=url)

    def all_market_websocket(self, stream: str) -> PublicWebSocketRequest:
        """The ``!<stream>@arr`` all-market form (B1 — 안전 렌즈 S2-6: every public WS URL must be
        assembled by THIS validated builder; a second string-concat site was the drift that made
        blueprint-level declarations a no-op elsewhere). Same ``_STREAM`` allowlist."""
        normalized_stream = stream.strip()
        if not _STREAM.fullmatch(normalized_stream):
            raise ValueError("stream is not an allowlisted public market-data stream")
        stream_name = f"!{normalized_stream}@arr"
        return PublicWebSocketRequest(
            url=f"{self.endpoint.websocket_base_url}/ws/{stream_name}",
            stream_name=stream_name,
        )

    def websocket(self, symbol: str, stream: str) -> PublicWebSocketRequest:
        normalized_symbol = symbol.strip().upper()
        if not _SYMBOL.fullmatch(normalized_symbol):
            raise ValueError("invalid public stream symbol")
        normalized_stream = stream.strip()
        if not _STREAM.fullmatch(normalized_stream):
            raise ValueError("stream is not an allowlisted public market-data stream")
        stream_name = f"{normalized_symbol.lower()}@{normalized_stream}"
        return PublicWebSocketRequest(
            url=f"{self.endpoint.websocket_base_url}/ws/{stream_name}",
            stream_name=stream_name,
        )

    def combined_websocket(
        self, streams: Iterable[Tuple[str, str]]
    ) -> PublicWebSocketRequest:
        """The ``/stream?streams=a/b/c`` multiplexed form — ONE socket for many pairs.

        Every ``(symbol, stream)`` entry is normalized and validated by :meth:`websocket`
        above, so this adds a MULTIPLEXING SHAPE and never a second allowlist (안전 S2-6:
        the single validated assembly site is the whole point of this builder). A duplicate
        entry is refused rather than silently deduplicated — a caller that subscribes the
        same stream twice has a wiring bug, not a preference.
        """
        names: Tuple[str, ...] = tuple(
            self.websocket(symbol, stream).stream_name for symbol, stream in streams
        )
        if not names:
            raise ValueError("combined stream requires at least one stream")
        if len(set(names)) != len(names):
            raise ValueError("combined stream names must be unique")
        joined = "/".join(names)
        return PublicWebSocketRequest(
            url=f"{self.endpoint.websocket_base_url}/stream?streams={joined}",
            stream_name=joined,
        )


__all__ = [
    "PublicMarketDataRequestBuilder",
    "PublicRestRequest",
    "PublicWebSocketRequest",
]
