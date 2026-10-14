"""Event grammar exec-time checks (causal; ORDER_AMBIGUOUS on same-bar uncertainty)."""
from __future__ import annotations

from ..data.causal import same_bar_ambiguous
from ..data.models import Bar
from ..playbooks.base import TriggerEvent

AMBIGUOUS = "ORDER_AMBIGUOUS"


def stop_vs_target_order(bar: Bar, stop: float, target: float) -> str:
    if same_bar_ambiguous(bar, stop, target):
        return AMBIGUOUS
    return "ORDERED"


def is_invalidate(side: str, price: float, invalidate_price: float) -> bool:
    if side == "LONG":
        return price < invalidate_price
    return price > invalidate_price


def detect_events(bar: Bar, prev_close: float, band_lo: float, band_hi: float,
                  eps: float) -> list[str]:
    evs: list[str] = []
    if bar.low <= band_hi and bar.high >= band_lo:
        evs.append(TriggerEvent.TOUCH.value)
    if prev_close <= band_hi + eps and bar.close > band_hi + eps:
        evs.append(TriggerEvent.CLOSE_BREAK.value)
    return evs
