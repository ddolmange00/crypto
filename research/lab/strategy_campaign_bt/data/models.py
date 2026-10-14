"""Core bar / signal models (STRATEGY.md OBS-01 시점 계약)."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Bar:
    idx: int
    ts: int  # monotonic logical time; available_at == close of this bar
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0


@dataclass(frozen=True)
class EntrySignal:
    bar_idx: int       # signal available_at (close of this bar)
    available_at: int
    side: str          # "LONG" | "SHORT"
    ref_price: float
    thesis_id: str
    anchor_low: float | None = None
    anchor_high: float | None = None
