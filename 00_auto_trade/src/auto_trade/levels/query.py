"""Pure queries over a precomputed LevelBook."""

from __future__ import annotations

from typing import FrozenSet, Optional, Tuple

from auto_trade.levels.models import Level, LevelBook, LevelKind


def nearest_support(
    book: LevelBook, price: float, *, kinds: Optional[FrozenSet[LevelKind]] = None
) -> Optional[Level]:
    candidates = [
        level
        for level in book.supports
        if level.mid < price and (kinds is None or level.kind in kinds)
    ]
    return max(candidates, key=lambda level: level.mid) if candidates else None


def nearest_resistance(
    book: LevelBook, price: float, *, kinds: Optional[FrozenSet[LevelKind]] = None
) -> Optional[Level]:
    candidates = [
        level
        for level in book.resistances
        if level.mid > price and (kinds is None or level.kind in kinds)
    ]
    return min(candidates, key=lambda level: level.mid) if candidates else None


def levels_between(
    book: LevelBook, price_a: float, price_b: float, *, include_nodes: bool = False
) -> Tuple[Level, ...]:
    low, high = sorted((price_a, price_b))
    levels = book.supports + book.resistances
    if include_nodes:
        levels += book.nodes
    return tuple(sorted((level for level in levels if low <= level.mid <= high), key=lambda x: (x.mid, x.id)))


def invalidation_candidates(
    book: LevelBook, side: str, entry_band: Tuple[float, float]
) -> Tuple[Level, ...]:
    normalized_side = side.strip().lower()
    entry_low, entry_high = entry_band
    if entry_low <= 0 or entry_high < entry_low:
        raise ValueError("entry_band must satisfy 0 < low <= high")
    if normalized_side == "long":
        return tuple(
            sorted(
                (level for level in book.supports if level.hi < entry_low),
                key=lambda level: (-level.mid, level.id),
            )
        )
    if normalized_side == "short":
        return tuple(
            sorted(
                (level for level in book.resistances if level.lo > entry_high),
                key=lambda level: (level.mid, level.id),
            )
        )
    raise ValueError("side must be 'long' or 'short'")


__all__ = [
    "invalidation_candidates",
    "levels_between",
    "nearest_resistance",
    "nearest_support",
]
