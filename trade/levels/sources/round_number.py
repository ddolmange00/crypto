"""trade/levels/sources/round_number.py — 심리적 라운드넘버 레벨 (trade-rebuild Wave 1 S2).

key_levels.py `_find_round_numbers` 를 분리 승격(공개명 find_round_numbers). key.py 가 import 해 호출.
거동 동일(분리만) — Osler(2000) 라운드넘버 T1 메커니즘(주문 클러스터링)은 주석으로만 라벨(강도 배선 아님).
KeyLevel 은 key.py 소유 → 순환참조 방지 위해 런타임 지연 import(구조적 분리 필요, 거동 무변경).
"""
from __future__ import annotations

from typing import TYPE_CHECKING, List

if TYPE_CHECKING:  # 타입 힌트 전용(런타임 미평가)
    from trade.levels.sources.level_types import KeyLevel


def find_round_numbers(price: float, count: int = 3) -> "List[KeyLevel]":
    """Generate nearby round number levels."""
    from trade.levels.sources.level_types import KeyLevel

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
