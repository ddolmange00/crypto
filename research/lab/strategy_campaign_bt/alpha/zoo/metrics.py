"""Zoo Phase 1 metrics — deterministic, documented, no tuning.

Conventions (uniform across the Matrix):
- Net trade PnL = pnl_gross - fees (portfolio ClosedTrades; engine qty is
  fixed 1.0, so turnover notional = entry_price + exit_price per trade).
- PF = gross positive net / |gross negative net| (None when denominator is 0).
- Expectancy = mean net PnL per closed trade.
- Tail dependence on 48-bar (~12h) exit buckets vs the C-E1 bucket series on
  the same bars: P(Z<q10 | C1<q10), joint worst bucket, tail n. Small-n is
  reported, never smoothed.
- Fee sensitivity: EV at 1x/2x/5x (engine reruns) + analytic breakeven
  multiple gross_1x/fees_1x (linear-fee assumption, stated).
"""
from __future__ import annotations

import math


def trade_stats(nets: list[float], holds: list[float]) -> dict:
    n = len(nets)
    pos = sum(x for x in nets if x > 0)
    neg = sum(x for x in nets if x < 0)
    return {"n": n,
            "ev": sum(nets),
            "expectancy": sum(nets) / n if n else 0.0,
            "win_rate": sum(1 for x in nets if x > 0) / n if n else 0.0,
            "pf": (pos / abs(neg)) if neg else (float("inf") if pos else 0.0),
            "avg_hold": sum(holds) / len(holds) if holds else 0.0}


def breakeven_mult(ev_1x: float, fees_1x: float) -> float:
    if fees_1x <= 0:
        return float("inf")
    return (ev_1x + fees_1x) / fees_1x


def turnover(entry_exit_prices: list[tuple[float, float]], w0: float) -> float:
    return sum(e + x for e, x in entry_exit_prices) / w0 if w0 else 0.0


def mdd(curve: list[float]) -> float:
    peak, dd = curve[0], 0.0
    for x in curve:
        peak = max(peak, x)
        dd = max(dd, (peak - x) / peak if peak else 0.0)
    return dd


def bucket_series(exit_idx: list[int], nets: list[float], n_bars: int,
                  width: int = 48) -> list[float]:
    nb = math.ceil(n_bars / width)
    s = [0.0] * nb
    for i, v in zip(exit_idx, nets):
        if 0 <= i < n_bars:
            s[min(i // width, nb - 1)] += v
    return s


def _q10(xs: list[float]) -> float:
    s = sorted(xs)
    return s[max(0, math.ceil(0.1 * len(s)) - 1)]


def tail_dependence(z_buckets: list[float], c1_buckets: list[float]) -> dict:
    """Lower-tail co-movement of Zoo vs C-E1 bucketed PnL (same bars)."""
    assert len(z_buckets) == len(c1_buckets)
    qz, qc = _q10(z_buckets), _q10(c1_buckets)
    tail_b = [i for i, v in enumerate(c1_buckets) if v < qc]
    joint = [i for i in tail_b if z_buckets[i] < qz]
    worst = min(range(len(z_buckets)),
                key=lambda i: z_buckets[i] + c1_buckets[i])
    return {"q10_z": qz, "q10_c1": qc, "n_tail_c1": len(tail_b),
            "p_z_tail_given_c1_tail": len(joint) / len(tail_b) if tail_b else 0.0,
            "joint_worst_bucket": worst,
            "joint_worst_sum": z_buckets[worst] + c1_buckets[worst]}


def regime_concentration(regime_tbl: dict[str, dict]) -> dict:
    tot = sum(abs(v["ev_proxy"]) for v in regime_tbl.values())
    if not tot:
        return {"dominant": None, "share": 0.0, "robust": True}
    dom, val = max(regime_tbl.items(), key=lambda kv: abs(kv[1]["ev_proxy"]))
    share = abs(val["ev_proxy"]) / tot
    return {"dominant": dom, "share": share, "robust": share <= 0.8}
