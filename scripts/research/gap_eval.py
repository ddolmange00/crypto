"""Forward-gap evaluation of the current 4-sleeve book (2026-10-22).

Window: 2025-04-01 .. 2026-05-15, the only window that was never used in
selection. Inputs are rebuilt by:
  trend_combo.py      EDGE_TAG=_gap
  feature_scan.py     EDGE_TAG=_gap
  sleeves.py          EDGE_TAG=_gap   (A_TP3 model frozen on OOS)
  signal_mgmt.py      EDGE_TAG=_gap, MGMT_IDS=<strong+short ids>, MGMT_TP3_ONLY=1
  pattern_lab.py      EDGE_TAG=_gap, PL_TFS=1H
  tide_panel.py       gap panel

This script only evaluates. It does not write engine state and does not touch
the live/shadow store.

Caveat: the exact final candidate sizes ASIG/H1SIG/SHU by their walk-forward z
scores. Those score files do not exist for the gap, so this reconstruction uses
z=0 for those three sleeves. A_TP3 uses the frozen OOS model. Entry/exit rules,
TIDE, and overlap are the same as the final candidate.

Usage: py -3.12 scripts/research/gap_eval.py
"""
import os
import sys

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import combo_lab as C
import exit_overlap_lab as X
import minimax_tide as MT
import portfolio_eval as PE
import tide_panel as TP

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                   "data", "research_v3", "edge_scan")


def build_rows():
    rows = C.best_rows("_gap")
    panel = pl.read_parquet(os.path.join(OUT, "mmx_tide_panel_gap.parquet"))
    shocks = TP.macro_shocks()
    R = MT.attach_terms(rows, panel, shocks)
    f9 = MT.tide_mult(5.0, X.SCALL, terms="tide")
    fs = MT.tide_mult(1.0, X.SCALL, terms="tide_s")
    t = [dict(r, wmul=f9(r) * fs(r)) for r in R]
    B = X.load_bars("gap")
    c = X.apply_overlap(t, X.clusters(t, B, 48, 0.015), 1.0)
    c0 = X.apply_overlap([dict(r, wmul=1.0) for r in R],
                         X.clusters([dict(r, wmul=1.0) for r in R], B, 48, 0.015), 1.0)
    return rows, c, c0


def main():
    rows, c, c0 = build_rows()
    print("gap sleeves:", {k: sum(1 for r in rows if r["sl"] == k)
                           for k in sorted(set(r["sl"] for r in rows))})
    print("\n| k | TIDE+overlap return | DD | margin | no-TIDE return | DD |")
    print("|---:|---:|---:|---:|---:|---:|")
    rec = []
    for k in (0.05, 0.1, 0.15, 0.2, 0.25, 0.3, 0.4, 0.5, 0.6):
        risk = {a: b * k for a, b in PE.RISK_BASE.items()}
        e, m, pm, cs = PE.sim_rows(c, risk)
        e0, m0, _, _ = PE.sim_rows(c0, risk)
        print(f"| {k} | {(e-1)*100:,.1f}% | {m*100:.1f}% | {pm:.2f} | "
              f"{(e0-1)*100:,.1f}% | {m0*100:.1f}% |")
        rec.append(dict(k=k, ret=(e-1)*100, dd=m*100, margin=pm, cut=cs,
                        ret_no_tide=(e0-1)*100, dd_no_tide=m0*100))
    pl.DataFrame(rec).write_csv(os.path.join(OUT, "gap_eval.csv"))

    print("\n| sleeve | n | mean R | win | median R |")
    print("|---|---:|---:|---:|---:|")
    for sl in ("A_TP3", "ASIG", "H1SIG", "SHU"):
        x = [r["net"] for r in rows if (r["sl"] == sl or (sl == "ASIG" and r["sl"].startswith("SIG_")))]
        print(f"| {sl} | {len(x)} | {np.mean(x):+.3f} | {np.mean(np.array(x) > 0):.1%} | {np.median(x):+.3f} |")


if __name__ == "__main__":
    main()
