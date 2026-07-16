"""Capability-separated public-data and virtual-effect endpoint contracts."""

from __future__ import annotations

from dataclasses import dataclass


BINANCE_PUBLIC_USDM_REST_URL = "https://fapi.binance.com"
BINANCE_PUBLIC_USDM_WEBSOCKET_URL = "wss://fstream.binance.com"
BINANCE_VIRTUAL_EFFECT_BASE_URL = "https://demo-fapi.binance.com"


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


@dataclass(frozen=True)
class EffectEndpoint:
    base_url: str

    def __post_init__(self) -> None:
        normalized = self.base_url.rstrip("/")
        if normalized != BINANCE_VIRTUAL_EFFECT_BASE_URL:
            raise RuntimeError("refusing non-virtual effect endpoint before signing")
        object.__setattr__(self, "base_url", normalized)

    @classmethod
    def binance_virtual(cls) -> "EffectEndpoint":
        return cls(base_url=BINANCE_VIRTUAL_EFFECT_BASE_URL)

