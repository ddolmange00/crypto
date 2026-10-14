"""Additive B0 runner on shared MarketData v1. Existing engine untouched."""
from __future__ import annotations
from research.lab.marketdata_v1_adapter import load_bars
from research.lab.strategy_campaign_bt.adapters.c_e1 import c_e1_signals
from research.lab.strategy_campaign_bt.config import LabConfig
from research.lab.strategy_campaign_bt.data.causal import detect_pivots
from research.lab.strategy_campaign_bt.experiments.baseline import run
from research.lab.strategy_campaign_bt.reporting.metrics import summarize

ASSETS=("BTCUSDT","ETHUSDT","SOLUSDT","XRPUSDT")

def main()->int:
    cfg=LabConfig()
    for asset in ASSETS:
        bars=load_bars(asset,"15m")
        piv=detect_pivots(bars); sig=c_e1_signals(bars,piv,cfg.ce1,side="BOTH")
        # B0 = E0: same frozen entry edge, no advanced management overlays.
        r=run(bars,sig,cfg,"E0","BOTH")
        m=summarize(r.layer_stats,r.counts["equity"],cfg.initial_cash)
        print(f"B0 {asset} bars={len(bars)} signals={len(sig)} trades={m['count']} equity={r.counts['equity']:.2f} wr={m['win_rate']:.4f} exp={m['expectancy']:+.4f} fees={r.ledger.fees:.2f} mtm={r.counts['mtm']:+.2f}",flush=True)
    return 0
if __name__=='__main__': raise SystemExit(main())
