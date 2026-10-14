"""Structural protection (STRATEGY.md MGMT-02).

LONG:  S_candidate = confirmed_pullback_low - noise_buffer
       S_new = max(S_old, S_candidate). SHORT symmetric. No retreat ever.
BE != structural stop. A stop that would trigger immediately is not a valid
protection order -> caller must route to exit/hold path.
"""
from __future__ import annotations

from ..state.structure import UNMEASURED, NoiseBuffer


def structural_stop_long(confirmed_pullback_low: float, buf: NoiseBuffer,
                         s_old: float) -> float | str:
    v = buf.value()
    if v == UNMEASURED:
        return UNMEASURED
    assert isinstance(v, float)
    return max(s_old, confirmed_pullback_low - v)


def structural_stop_short(confirmed_pullback_high: float, buf: NoiseBuffer,
                          s_old: float) -> float | str:
    v = buf.value()
    if v == UNMEASURED:
        return UNMEASURED
    assert isinstance(v, float)
    return min(s_old, confirmed_pullback_high + v)


def check_no_retreat(side: str, s_old: float, s_new: float) -> bool:
    if side == "LONG":
        return s_new >= s_old
    return s_new <= s_old
