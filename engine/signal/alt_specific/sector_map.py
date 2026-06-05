"""알트코인 섹터 정적 매핑.

정적 리스트 — API 실패 시 폴백용.
섹터 분류 기준: CoinGecko 카테고리 + 시장 관행.
"""

from typing import Optional

SECTOR_MAP: dict[str, list[str]] = {
    "layer1": ["ETHUSDT", "BNBUSDT", "SOLUSDT", "AVAXUSDT", "ADAUSDT"],
    "layer2": ["MATICUSDT", "ARBUSDT", "OPUSDT", "LDOUSDT"],
    "defi": ["UNIUSDT", "AAVEUSDT", "LINKUSDT"],
    "meme": ["DOGEUSDT", "SHIBUSDT", "PEPEUSDT"],
    "btc_proxy": ["BTCUSDT"],
}

# 역방향 조회용 캐시
_SYMBOL_TO_SECTOR: dict[str, str] = {
    symbol: sector
    for sector, symbols in SECTOR_MAP.items()
    for symbol in symbols
}


def get_sector(symbol: str) -> Optional[str]:
    """심볼의 섹터 반환. 없으면 None."""
    return _SYMBOL_TO_SECTOR.get(symbol.upper())
