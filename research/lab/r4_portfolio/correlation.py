"""Alpha correlation (일별 실현 PnL Pearson + 활성일 Jaccard). stdlib only."""
from __future__ import annotations

import math

from .trade_stream import Trade, daily_pnl


def _pearson(xs: list[float], ys: list[float]) -> float:
    n = len(xs)
    if n == 0 or len(ys) != n:
        raise ValueError("series length mismatch")
    mx = sum(xs) / n
    my = sum(ys) / n
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx == 0 or syy == 0:
        return 0.0
    return sxy / math.sqrt(sxx * syy)


def alpha_correlation(trades: list[Trade]) -> dict:
    if not trades:
        return {"alphas": [], "rho": {}, "jaccard": {}, "n_bars": 0}
    per = daily_pnl(trades)
    alphas = sorted(per)
    lo = min(t.entry_bar for t in trades)
    hi = max(t.exit_bar for t in trades)
    bars = list(range(lo, hi + 1))
    series = {a: [per[a].get(b, 0.0) for b in bars] for a in alphas}
    active = {a: {b for b, v in zip(bars, series[a]) if v != 0.0} for a in alphas}
    rho: dict[str, float] = {}
    jac: dict[str, float] = {}
    for i in range(len(alphas)):
        for j in range(i + 1, len(alphas)):
            a, b = alphas[i], alphas[j]
            k = f"{a}+{b}"
            rho[k] = _pearson(series[a], series[b])
            ua, ub = active[a], active[b]
            union = ua | ub
            jac[k] = (len(ua & ub) / len(union)) if union else 0.0
    return {"alphas": alphas, "rho": rho, "jaccard": jac, "n_bars": len(bars)}
