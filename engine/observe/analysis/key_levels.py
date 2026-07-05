"""Key support and resistance level detection.

Identifies significant price levels from:
- Previous Day High/Low (PDH/PDL)
- Previous Week High/Low (PWH/PWL)
- Recent swing highs/lows (fractal-based)
- Psychological round numbers

Used as entry/exit filters: entries near support (for longs) or
near resistance (for shorts) get a confluence bonus.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

from engine.observe.analysis.indicators import find_swing_highs, find_swing_lows


@dataclass(frozen=True)
class KeyLevel:
    price: float
    level_type: str    # pdh | pdl | pwh | pwl | swing_high | swing_low | round_number
    timeframe: str     # 1d | 1w | intraday
    strength: int      # 1-5 (higher = more significant)

    def is_support(self) -> bool:
        return self.level_type in {"pdl", "pwl", "swing_low"}

    def is_resistance(self) -> bool:
        return self.level_type in {"pdh", "pwh", "swing_high", "round_number"}


@dataclass(frozen=True)
class KeyLevelsReport:
    levels: Tuple[KeyLevel, ...]
    nearest_support: Optional[float]
    nearest_resistance: Optional[float]
    at_support: bool       # current price within 0.5% of a support level
    at_resistance: bool    # current price within 0.5% of a resistance level
    near_round_number: bool

    @property
    def confluence_bonus(self) -> int:
        """Returns a bonus score for confluence analysis."""
        bonus = 0
        if self.at_support:
            bonus += 8
        if self.at_resistance:
            bonus -= 8
        if self.near_round_number:
            bonus += 3
        return bonus


def analyze_key_levels(
    current_price: float,
    candles_1d: Sequence[object],
    candles_1h: Optional[Sequence[object]] = None,
    proximity_pct: float = 0.005,
) -> KeyLevelsReport:
    """Identify key price levels and assess current price proximity.

    Args:
        current_price: latest mark price
        candles_1d: daily candles (at least 7 for weekly)
        candles_1h: hourly candles for intraday swing detection
        proximity_pct: price within X% of a level counts as "at" that level
    """
    levels: List[KeyLevel] = []

    # Previous Day High/Low (requires at least 2 daily candles)
    if len(candles_1d) >= 2:
        yesterday = candles_1d[-2]
        pdh = float(getattr(yesterday, "high", 0) or 0)
        pdl = float(getattr(yesterday, "low", 0) or 0)
        if pdh > 0:
            levels.append(KeyLevel(pdh, "pdh", "1d", strength=4))
        if pdl > 0:
            levels.append(KeyLevel(pdl, "pdl", "1d", strength=4))

    # Previous Week High/Low (requires at least 7 daily candles)
    if len(candles_1d) >= 7:
        last_week = list(candles_1d)[-8:-1]  # 7 candles ending yesterday
        week_highs = [float(getattr(c, "high", 0) or 0) for c in last_week]
        week_lows = [float(getattr(c, "low", 0) or 0) for c in last_week]
        pwh = max((h for h in week_highs if h > 0), default=0.0)
        pwl = min((l for l in week_lows if l > 0), default=0.0)
        if pwh > 0:
            levels.append(KeyLevel(pwh, "pwh", "1w", strength=5))
        if pwl > 0:
            levels.append(KeyLevel(pwl, "pwl", "1w", strength=5))

    # Intraday swing highs/lows from 1h candles (fractal: higher than 2 neighbors)
    if candles_1h and len(candles_1h) >= 10:
        swing_levels = _detect_swings(candles_1h, lookback=20)
        levels.extend(swing_levels)

    # Psychological round numbers near current price
    round_levels = _find_round_numbers(current_price, count=3)
    levels.extend(round_levels)

    # Filter levels too far from current price (>10%)
    levels = [
        lvl for lvl in levels
        if current_price > 0 and abs(lvl.price - current_price) / current_price <= 0.10
    ]
    levels.sort(key=lambda lvl: lvl.price)

    supports = [lvl for lvl in levels if lvl.is_support()]
    resistances = [lvl for lvl in levels if lvl.is_resistance()]
    nearest_support = _nearest_below(current_price, supports)
    nearest_resistance = _nearest_above(current_price, resistances)

    at_support = _within_proximity(current_price, supports, proximity_pct)
    at_resistance = _within_proximity(current_price, resistances, proximity_pct)
    near_round = any(
        abs(lvl.price - current_price) / current_price <= proximity_pct * 2
        for lvl in levels
        if lvl.level_type == "round_number"
    )

    return KeyLevelsReport(
        levels=tuple(levels),
        nearest_support=nearest_support,
        nearest_resistance=nearest_resistance,
        at_support=at_support,
        at_resistance=at_resistance,
        near_round_number=near_round,
    )


# ------------------------------------------------------------------
# Internal helpers
# ------------------------------------------------------------------

def _detect_swings(candles: Sequence[object], lookback: int = 20) -> List[KeyLevel]:
    """5-bar fractal swing high/low. 계산 SSOT = indicators.find_swing_highs/lows(strict=False —
    center==max(window) 관대 tie 거동과 동치). i 순서 보존으로 거동 불변(레벨 SSOT 수렴 1-a)."""
    levels: List[KeyLevel] = []
    candles_list = list(candles)[-lookback:]
    if len(candles_list) < 5:
        return levels

    highs = [float(getattr(c, "high", 0) or 0) for c in candles_list]
    lows = [float(getattr(c, "low", 0) or 0) for c in candles_list]
    swing_high_idx = set(find_swing_highs(highs, 2, 2, strict=False))
    swing_low_idx = set(find_swing_lows(lows, 2, 2, strict=False))

    for i in range(2, len(candles_list) - 2):
        if i in swing_high_idx and highs[i] > 0:
            levels.append(KeyLevel(highs[i], "swing_high", "intraday", strength=2))
        if i in swing_low_idx and lows[i] > 0:
            levels.append(KeyLevel(lows[i], "swing_low", "intraday", strength=2))

    return levels


def _find_round_numbers(price: float, count: int = 3) -> List[KeyLevel]:
    """Generate nearby round number levels."""
    if price <= 0:
        return []

    # Determine step size based on price magnitude
    magnitude = 10 ** (len(str(int(price))) - 2)  # e.g., BTC~95000 → step=1000
    step = max(magnitude, 100.0)

    base = round(price / step) * step
    levels: List[KeyLevel] = []
    for offset in range(-count, count + 1):
        level_price = base + offset * step
        if level_price > 0 and abs(level_price - price) / price <= 0.10:
            levels.append(KeyLevel(level_price, "round_number", "1d", strength=2))
    return levels


def _nearest_below(price: float, levels: List[KeyLevel]) -> Optional[float]:
    below = [lvl.price for lvl in levels if lvl.price < price]
    return max(below) if below else None


def _nearest_above(price: float, levels: List[KeyLevel]) -> Optional[float]:
    above = [lvl.price for lvl in levels if lvl.price > price]
    return min(above) if above else None


def _within_proximity(
    price: float, levels: List[KeyLevel], proximity_pct: float
) -> bool:
    return any(
        abs(lvl.price - price) / price <= proximity_pct for lvl in levels
    )
