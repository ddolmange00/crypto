"""Crypto universe tier 정의 및 symbol 메타데이터.

Phase D (2026-05-23) — Multi-symbol 확장.

* DEFAULT_UNIVERSE  (10 종목): top-cap 우량 알트 + 메이저
* EXTENDED_UNIVERSE (15 종목): + 미드캡 5 종목
* 환경변수:
    - ``CRYPTO_UNIVERSE_TIER``  : ``default`` | ``extended`` | ``custom``
    - ``CRYPTO_CUSTOM_SYMBOLS`` : 쉼표 구분 override (tier='custom' 시 필수)

심볼 메타 (``SYMBOL_META``):
    leverage_max     — 거래소 최대 레버리지 (실제 운영은 settings.max_leverage 와 min)
    min_notional     — Binance Futures MIN_NOTIONAL (USDT)
    tick_size        — 가격 호가 단위
    price_precision  — 가격 표시 소수점

근거: Binance USDⓈ-M Futures exchangeInfo (2026-05 기준 안정값) 을 정적 fallback 으로 보관.
실시간 값은 ``BinanceLiveClient.get_symbol_filters`` 가 ``exchangeInfo`` 로부터 가져와 덮어쓰는 구조.

CLAUDE.md §0-A: 모든 메타값은 Binance 공식 exchangeInfo 기반. 추정 금지.
CLAUDE.md §2: 정책 1 (paper / binance_virtual 만 허용) 변경 없음.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple


@dataclass(frozen=True)
class SymbolMeta:
    """심볼별 거래소 메타."""

    symbol: str
    leverage_max: int
    min_notional: float
    tick_size: float
    price_precision: int
    step_size: float = 0.001  # LOT_SIZE stepSize — BinanceLiveClient 실패 시 fallback


# ── Universe Tier 정의 ────────────────────────────────────────────────────
# Default (10): 시가총액 top + 거래량 안정성 검증된 페어
DEFAULT_UNIVERSE: Tuple[str, ...] = (
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "XRPUSDT",
    "BNBUSDT",
    "AVAXUSDT",
    "MATICUSDT",
    "DOGEUSDT",
    "LINKUSDT",
    "ADAUSDT",
)

# Extended (15): + 미드캡 5
EXTENDED_UNIVERSE: Tuple[str, ...] = DEFAULT_UNIVERSE + (
    "DOTUSDT",
    "UNIUSDT",
    "ATOMUSDT",
    "NEARUSDT",
    "FILUSDT",
)

# Binance USDⓈ-M Futures 정적 메타 fallback (2026-05 기준).
# 실시간 갱신은 BinanceLiveClient.get_symbol_filters 에 의존.
# step_size: Binance USDⓈ-M Futures exchangeInfo LOT_SIZE.stepSize (2026-05 기준)
# BinanceLiveClient.get_symbol_filters 실패 시 이 값으로 폴백.
SYMBOL_META: Dict[str, SymbolMeta] = {
    "BTCUSDT":   SymbolMeta("BTCUSDT",   125, 5.0,  0.10,    2, step_size=0.001),
    "ETHUSDT":   SymbolMeta("ETHUSDT",   100, 5.0,  0.01,    2, step_size=0.001),
    "SOLUSDT":   SymbolMeta("SOLUSDT",    50, 5.0,  0.001,   3, step_size=0.01),
    "XRPUSDT":   SymbolMeta("XRPUSDT",    50, 5.0,  0.0001,  4, step_size=0.1),
    "BNBUSDT":   SymbolMeta("BNBUSDT",    75, 5.0,  0.01,    2, step_size=0.001),
    "AVAXUSDT":  SymbolMeta("AVAXUSDT",   50, 5.0,  0.001,   3, step_size=0.01),
    "MATICUSDT": SymbolMeta("MATICUSDT",  25, 5.0,  0.0001,  4, step_size=1.0),
    "DOGEUSDT":  SymbolMeta("DOGEUSDT",   50, 5.0,  0.00001, 5, step_size=1.0),
    "LINKUSDT":  SymbolMeta("LINKUSDT",   50, 5.0,  0.001,   3, step_size=0.01),
    "ADAUSDT":   SymbolMeta("ADAUSDT",    50, 5.0,  0.0001,  4, step_size=1.0),
    "DOTUSDT":   SymbolMeta("DOTUSDT",    50, 5.0,  0.001,   3, step_size=0.1),
    "UNIUSDT":   SymbolMeta("UNIUSDT",    50, 5.0,  0.001,   3, step_size=0.01),
    "ATOMUSDT":  SymbolMeta("ATOMUSDT",   25, 5.0,  0.001,   3, step_size=0.01),
    "NEARUSDT":  SymbolMeta("NEARUSDT",   25, 5.0,  0.001,   3, step_size=0.1),
    "FILUSDT":   SymbolMeta("FILUSDT",    25, 5.0,  0.001,   3, step_size=0.1),
}


# ── Public API ────────────────────────────────────────────────────────────

def _parse_custom_symbols(raw: Optional[str]) -> Tuple[str, ...]:
    if raw is None:
        return ()
    parts = tuple(p.strip().upper() for p in raw.split(",") if p.strip())
    return parts


def resolve_universe(
    tier: Optional[str] = None,
    custom_symbols: Optional[str] = None,
) -> Tuple[str, ...]:
    """Tier + custom override → 최종 symbol tuple.

    우선순위:
      1. ``tier=='custom'`` 이면서 custom_symbols 가 비어있지 않으면 custom 사용
      2. ``tier=='extended'`` → EXTENDED
      3. 그 외 (None / 'default') → DEFAULT

    환경변수 ``CRYPTO_UNIVERSE_TIER`` / ``CRYPTO_CUSTOM_SYMBOLS`` 사용 시
    호출자가 인자로 명시 전달.
    """
    t = (tier or "default").strip().lower()
    if t == "custom":
        custom = _parse_custom_symbols(custom_symbols)
        if not custom:
            raise ValueError(
                "CRYPTO_UNIVERSE_TIER=custom requires CRYPTO_CUSTOM_SYMBOLS"
            )
        return custom
    if t == "extended":
        return EXTENDED_UNIVERSE
    if t in ("default", ""):
        return DEFAULT_UNIVERSE
    raise ValueError(
        f"Unknown universe tier '{tier}'. Use default / extended / custom."
    )


def get_symbol_meta(symbol: str) -> Optional[SymbolMeta]:
    """심볼 메타 조회. 미등록 심볼은 None 반환 (호출자가 BinanceLiveClient 폴백 권장)."""
    return SYMBOL_META.get(symbol.upper())


def load_universe_from_env() -> Tuple[str, ...]:
    """환경변수 기반 universe 즉시 빌더 (.env 로드 후 호출)."""
    tier = os.getenv("CRYPTO_UNIVERSE_TIER", "default")
    custom = os.getenv("CRYPTO_CUSTOM_SYMBOLS", "") or None
    return resolve_universe(tier=tier, custom_symbols=custom)


# Re-export
__all__ = [
    "SymbolMeta",
    "DEFAULT_UNIVERSE",
    "EXTENDED_UNIVERSE",
    "SYMBOL_META",
    "resolve_universe",
    "get_symbol_meta",
    "load_universe_from_env",
]
