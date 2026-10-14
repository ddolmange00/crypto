"""Simultaneous-position analysis (동시 포지션 겹침 측정만, 배분 변경 없음)."""
from __future__ import annotations

from .trade_stream import Trade


def concurrency_histogram(trades: list[Trade]) -> dict:
    if not trades:
        return {"hist": {}, "peak": 0, "mean": 0.0, "bars": 0,
                "bars_ge2": 0, "pair_overlap_bars": {}}
    lo = min(t.entry_bar for t in trades)
    hi = max(t.exit_bar for t in trades)
    hist: dict[int, int] = {}
    pair: dict[tuple[str, str], int] = {}
    ge2 = 0
    total = 0
    for bar in range(lo, hi + 1):
        live = [t for t in trades if t.entry_bar <= bar < t.exit_bar]
        n = len(live)
        hist[n] = hist.get(n, 0) + 1
        total += n
        if n >= 2:
            ge2 += 1
        alphas = sorted({t.alpha_id for t in live})
        for i in range(len(alphas)):
            for j in range(i + 1, len(alphas)):
                k = (alphas[i], alphas[j])
                pair[k] = pair.get(k, 0) + 1
    bars = hi - lo + 1
    peak = max(hist) if hist else 0
    return {"hist": hist, "peak": peak, "mean": total / bars,
            "bars": bars, "bars_ge2": ge2,
            "pair_overlap_bars": {f"{a}+{b}": v for (a, b), v in pair.items()}}
