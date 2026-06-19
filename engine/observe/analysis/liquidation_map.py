"""Liquidation Zone 추정 모듈 (Refs: #54, #55, #97 Liquidation heatmap).

크립토 시장에서 청산 가격대는 stop hunt zone으로 작동.

추정 방식:
- 최근 N봉 평균가 = 평단가 가정
- leverage 별 청산가 계산: liquidation_price ≈ entry × (1 - 1/leverage) for long
- 시장에 흔한 레버리지 (5x, 10x, 20x, 25x, 50x, 100x) 기준 zone 그룹화
- 청산 zone 인근 가격 = stop hunt 위험 / 반전 후보

봇 적용:
- 현재가가 long 청산 zone 위쪽 →下 sweep 후 반등 가능성 (long 진입 가산)
- 현재가가 short 청산 zone 아래쪽 → 上 sweep 후 하락 가능성 (short 진입 가산)

본 모듈은 보조 도구 (실시간 Open Interest 데이터 없으면 가정 기반).
실제 청산 데이터는 Binance liquidationOrders WS endpoint (Step 18 통합 시 정확화).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Sequence


# 시장 흔한 레버리지 (BTC/ETH 기준)
_COMMON_LEVERAGES = (5, 10, 20, 25, 50, 100)


@dataclass(frozen=True)
class LiquidationZone:
    side: str            # "long" or "short" (해당 방향 포지션의 청산가)
    leverage: int
    price: float


@dataclass(frozen=True)
class LiquidationMap:
    long_zones: List[LiquidationZone]    # long 포지션 청산가 (현재가 아래)
    short_zones: List[LiquidationZone]   # short 포지션 청산가 (현재가 위)
    avg_entry_estimate: float            # 가정한 평단가
    current_price: float


def estimate_liquidation_zones(
    candles: Sequence[object],
    avg_entry_lookback: int = 50,
) -> Optional[LiquidationMap]:
    """최근 N봉 평균가를 평단으로 가정 → 흔한 레버리지별 청산 zone 추정."""
    if not candles or len(candles) < 10:
        return None
    window = list(candles)[-avg_entry_lookback:]
    closes = [getattr(c, "close", 0.0) for c in window]
    if not closes:
        return None
    avg_entry = sum(closes) / len(closes)
    current_price = closes[-1]

    long_zones: List[LiquidationZone] = []
    short_zones: List[LiquidationZone] = []
    for lev in _COMMON_LEVERAGES:
        # long liq price ≈ entry × (1 - 1/lev) (단순 가정, 수수료/펀딩 제외)
        long_liq = avg_entry * (1 - 1.0 / lev)
        # short liq price ≈ entry × (1 + 1/lev)
        short_liq = avg_entry * (1 + 1.0 / lev)
        long_zones.append(LiquidationZone(side="long", leverage=lev, price=long_liq))
        short_zones.append(LiquidationZone(side="short", leverage=lev, price=short_liq))

    return LiquidationMap(
        long_zones=sorted(long_zones, key=lambda z: -z.price),   # 위에서 아래로
        short_zones=sorted(short_zones, key=lambda z: z.price),  # 아래에서 위로
        avg_entry_estimate=avg_entry,
        current_price=current_price,
    )


def nearest_long_liq_distance_pct(lmap: LiquidationMap) -> Optional[float]:
    """현재가에서 가장 가까운 long 청산 zone까지의 거리 (%)."""
    if not lmap.long_zones:
        return None
    candidates = [z for z in lmap.long_zones if z.price < lmap.current_price]
    if not candidates:
        return None
    nearest = max(candidates, key=lambda z: z.price)
    return (lmap.current_price - nearest.price) / lmap.current_price * 100.0


def nearest_short_liq_distance_pct(lmap: LiquidationMap) -> Optional[float]:
    if not lmap.short_zones:
        return None
    candidates = [z for z in lmap.short_zones if z.price > lmap.current_price]
    if not candidates:
        return None
    nearest = min(candidates, key=lambda z: z.price)
    return (nearest.price - lmap.current_price) / lmap.current_price * 100.0
