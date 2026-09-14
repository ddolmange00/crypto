"""Public-data endpoint contract (read-only, credential-free).

Only public unauthenticated market-data GET/WS endpoints exist here. No order-submitting
effect endpoint is defined: V3 is paper-shadow only (실거래 영구 차단), so an order scaffold —
even an inert one — is deliberately absent (구조확정 4, binance_virtual 은퇴 2026-07-17).
"""

from __future__ import annotations

from dataclasses import dataclass


BINANCE_PUBLIC_USDM_REST_URL = "https://fapi.binance.com"
BINANCE_PUBLIC_USDM_WEBSOCKET_URL = "wss://fstream.binance.com"


@dataclass(frozen=True, init=False)
class PublicMarketDataEndpoint:
    rest_base_url: str
    websocket_base_url: str

    @classmethod
    def binance_usdm(cls) -> "PublicMarketDataEndpoint":
        instance = object.__new__(cls)
        object.__setattr__(instance, "rest_base_url", BINANCE_PUBLIC_USDM_REST_URL)
        object.__setattr__(instance, "websocket_base_url", BINANCE_PUBLIC_USDM_WEBSOCKET_URL)
        return instance

