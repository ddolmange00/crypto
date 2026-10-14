"""Ablation E0..E7 on identical signals/data/costs + incremental attribution."""
from __future__ import annotations

from ..config import LabConfig
from ..data.models import Bar, EntrySignal
from .baseline import run

LEVELS = ["E0", "E1", "E2", "E3", "E4", "E5", "E6", "E7"]


def run_ablation(bars: list[Bar], signals: list[EntrySignal], cfg: LabConfig,
                 side_filter: str = "BOTH") -> dict[str, dict]:
    out: dict[str, dict] = {}
    for lvl in LEVELS:
        r = run(bars, signals, cfg, lvl, side_filter)
        ev = r.ledger.wallet + r.counts.get("mtm", 0.0) - cfg.initial_cash
        out[lvl] = {"ev": ev, "equity": r.counts.get("equity", 0.0),
                    "counts": r.counts, "result": r}
    prev = None
    attr: dict[str, float] = {}
    for lvl in LEVELS:
        attr[f"dEV_{lvl}_vs_prev"] = (out[lvl]["ev"] - prev) if prev is not None else 0.0
        prev = out[lvl]["ev"]
    out["_attribution"] = {
        "dEV_protection": attr["dEV_E1_vs_prev"],
        "dEV_build": attr["dEV_E2_vs_prev"],
        "dEV_pyramid": attr["dEV_E3_vs_prev"],
        "dEV_partial": attr["dEV_E4_vs_prev"],
        "dEV_trail": attr["dEV_E5_vs_prev"],
        "dEV_reentry": attr["dEV_E6_vs_prev"],
    }
    return out
