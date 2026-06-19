"""Static sector mapping for cross-symbol market context."""

from __future__ import annotations

from typing import Optional

__all__ = ("SECTOR_MAP", "get_sector")

SECTOR_MAP: dict[str, list[str]] = {
    "layer1": ["ETHUSDT", "BNBUSDT", "SOLUSDT", "AVAXUSDT", "ADAUSDT"],
    "layer2": ["MATICUSDT", "ARBUSDT", "OPUSDT", "LDOUSDT"],
    "defi": ["UNIUSDT", "AAVEUSDT", "LINKUSDT"],
    "meme": ["DOGEUSDT", "SHIBUSDT", "PEPEUSDT"],
    "btc_proxy": ["BTCUSDT"],
}

_SYMBOL_TO_SECTOR: dict[str, str] = {
    symbol: sector
    for sector, symbols in SECTOR_MAP.items()
    for symbol in symbols
}


def get_sector(symbol: str) -> Optional[str]:
    """Return the static sector for a symbol, or None when unmapped."""
    return _SYMBOL_TO_SECTOR.get(symbol.upper())
