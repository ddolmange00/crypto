"""trade/levels/sources/swing.py — 프랙탈 스윙 레벨 후보 생산자 (trade-rebuild Wave 1 S2).

trade/levels/api.py 의 `_raw_swing_levels` 를 로직 무변경 이동(공개명 raw_swing_levels).
multi-scale fractal swing → [(price, "swing", prominence_atr)].
⭐보존 불변식(research §A-1): 프랙탈 scale(2,3,5) · prominence base = ±10봉 반대극값.
primitives(find_swing_highs/lows)는 engine.observe.analysis 경로 그대로(이동 금지 — 다수 엔진 공용, A-4).
"""
from __future__ import annotations

from typing import List, Sequence, Tuple

from engine.observe.analysis.indicators import find_swing_highs, find_swing_lows

# multi-scale swing 후보 폭 (±N봉). micro-pivot(±2) 편향 완화 — 컷이 아니라 후보 확장.
_SWING_SCALES: Tuple[int, ...] = (2, 3, 5)
# prominence 측정 윈도(봉). swing 봉 양옆으로 이 폭 내 반대 극값 대비 솟은 정도.
_PROM_WINDOW = 10


def raw_swing_levels(highs: Sequence[float], lows: Sequence[float], atr: float
                     ) -> List[Tuple[float, str, float]]:
    """multi-scale fractal swing → [(price, family, prominence_atr)]. 레벨 수식 재작성 아님(find_swing 재사용)."""
    out: List[Tuple[float, str, float]] = []
    n = len(highs)
    if n < 5 or atr <= 0:
        return out
    for scale in _SWING_SCALES:
        for i in find_swing_highs(highs, scale, scale):
            lo_w = max(0, i - _PROM_WINDOW)
            hi_w = min(n, i + _PROM_WINDOW + 1)
            base = min(lows[lo_w:hi_w]) if hi_w > lo_w else lows[i]
            prom = max(0.0, (highs[i] - base) / atr)
            if highs[i] > 0:
                out.append((float(highs[i]), "swing", prom))
        for i in find_swing_lows(lows, scale, scale):
            lo_w = max(0, i - _PROM_WINDOW)
            hi_w = min(n, i + _PROM_WINDOW + 1)
            base = max(highs[lo_w:hi_w]) if hi_w > lo_w else highs[i]
            prom = max(0.0, (base - lows[i]) / atr)
            if lows[i] > 0:
                out.append((float(lows[i]), "swing", prom))
    return out
