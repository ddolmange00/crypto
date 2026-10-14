"""Lab entrypoint: frozen C-E1 edge -> PB01 -> campaign -> ablation -> report.

- Parity gate FIRST (mismatch = no results).
- Default input is the frozen REAL dataset (per --asset, or --all).
- Screening splits only: TRAIN / VAL / TEST. The held-out tail is NEVER
  executed or printed here — see run_final.py (lock-gated, one-shot).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from research.lab.strategy_campaign_bt.adapters.c_e1 import (
    c_e1_signals, imported_ok, probed_imports)
from research.lab.strategy_campaign_bt.alpha.parity import require_parity
from research.lab.strategy_campaign_bt.alpha.pipeline import split3
from research.lab.strategy_campaign_bt.config import LabConfig
from research.lab.strategy_campaign_bt.data.causal import detect_pivots
from research.lab.strategy_campaign_bt.data.real_data import dataset_id, load_all
from research.lab.strategy_campaign_bt.experiments.ablation import run_ablation
from research.lab.strategy_campaign_bt.reporting.attribution import format_attr
from research.lab.strategy_campaign_bt.reporting.metrics import summarize
from research.lab.strategy_campaign_bt.validation import accounting as vacc
from research.lab.strategy_campaign_bt.validation import invariants as vinv
from research.lab.strategy_campaign_bt.validation import lookahead as vlook


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--asset", type=str, default="BTCUSDT")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--side", type=str, default="BOTH")
    args = ap.parse_args()

    require_parity()
    cfg = LabConfig()
    ds = load_all()
    assets = sorted(ds) if args.all else [args.asset]
    print(f"dataset: frozen REAL {dataset_id()[:16]} evidence=REAL_RESEARCH")

    for asset in assets:
        bars = ds[asset].bars
        pivots = detect_pivots(bars)
        signals = c_e1_signals(bars, pivots, cfg.ce1, side="BOTH")
        audit = vlook.audit(bars)
        print(f"\n#### {asset} bars={len(bars)} "
              f"signals={len(signals)} lookahead_pass={audit['pass']}")
        print(f"production probes (read-only): {probed_imports()}")
        print(f"production imports ok: {imported_ok()}")
        parts = split3(bars, cfg)
        for split, chunk in parts.items():
            idx = {b.idx for b in chunk}
            for side in ("LONG", "SHORT", "BOTH"):
                sigs = [x for x in signals
                        if x.bar_idx in idx and (side == "BOTH" or x.side == side)]
                out = run_ablation(chunk, sigs, cfg, side_filter=side)
                print(f"\n== {asset} {split} / {side} ==")
                for lvl in ("E0", "E1", "E2", "E3", "E4", "E5", "E6", "E7"):
                    r = out[lvl]["result"]
                    m = summarize(r.layer_stats, out[lvl]["equity"], cfg.initial_cash)
                    c = out[lvl]["counts"]
                    print(f"  {lvl} ev={out[lvl]['ev']:+.2f} eq={out[lvl]['equity']:.2f} "
                          f"n={m['count']} wr={m['win_rate']:.2f} exp={m['expectancy']:+.2f} "
                          f"mfe={m['mfe']:.1f} mae={m['mae']:.1f} give={m['giveback']:.1f} "
                          f"hold={m['avg_hold_bars']:.1f} fees={r.ledger.fees:.2f} "
                          f"fund={r.ledger.funding:.2f} mtm={c.get('mtm', 0.0):+.2f} "
                          f"pyr={c.get('pyramid', 0)} bld={c.get('build', 0)} "
                          f"part={c.get('partial', 0)}")
                print("  attribution: " + "; ".join(format_attr(out["_attribution"])))
                e7 = out["E7"]["result"]
                inv = vinv.check(e7.campaigns, e7.ledger.wallet, e7.ledger.w0,
                                 e7.ledger.realized, e7.ledger.fees, e7.ledger.funding)
                rec = vacc.reconcile(e7.campaigns)
                print(f"  invariants: {inv} reconcile: camp_pnl={rec['campaign_realized']:.2f} "
                      f"ledger_realized={e7.ledger.realized:.2f} "
                      f"match={abs(rec['campaign_realized'] - e7.ledger.realized) < 1e-6}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
