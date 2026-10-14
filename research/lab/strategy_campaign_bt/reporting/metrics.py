"""Metrics: pooled + per-side; never counts partials as independent wins."""
from __future__ import annotations

import math


def summarize(layer_stats: list[dict], equity_curve_end: float,
              w0: float) -> dict:
    pnls = [s["pnl"] for s in layer_stats]
    n = len(pnls)
    wins = [p for p in pnls if p > 0]
    win_rate = (len(wins) / n) if n else 0.0
    avg_win = sum(wins) / len(wins) if wins else 0.0
    losses = [p for p in pnls if p <= 0]
    avg_loss = sum(losses) / len(losses) if losses else 0.0
    payoff = (avg_win / abs(avg_loss)) if avg_loss else 0.0
    expectancy = sum(pnls) / n if n else 0.0
    net = equity_curve_end - w0
    log_g = math.log(equity_curve_end / w0) if equity_curve_end > 0 else float("-inf")
    mfe = sum(s["mfe"] for s in layer_stats)
    mae = sum(s["mae"] for s in layer_stats)
    giveback = mfe - sum(pnls) if n else 0.0
    hold = sum(s["hold"] for s in layer_stats) / n if n else 0.0
    return {"net": net, "log_growth": log_g, "count": n, "win_rate": win_rate,
            "payoff": payoff, "expectancy": expectancy, "mfe": mfe, "mae": mae,
            "giveback": giveback, "avg_hold_bars": hold}
