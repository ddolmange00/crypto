"""Equity-curve sizing on the current best portfolio (2026-10-22). The 50 % drawdown cap binds at k≈1.2; if risk is cut while
the book is under water (and/or raised at new highs), the drawdown per unit of return may fall and a larger k may fit.
Pre-registered grid: under-water factor f(dd) = mult when dd ≥ thr (thr ∈ 10/20/30 %, mult ∈ 0.5/0.33), plus a cap on the
number of simultaneously open same-direction positions (none / 8 / 12). Same evaluator as combo_lab.frontier (fit policy)."""
import os, sys, itertools
import numpy as np, polars as pl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import combo_lab as C
from alt_combo import core, RISK


def sim_t(rows, risk, thr=None, mult=1.0, max_dir=None, margin_cap=1.0):
    ev = sorted([(r["t"], 1, i) for i, r in enumerate(rows) if r["sl"] in risk] + [(r["t_exit"], 0, i) for i, r in enumerate(rows) if r["sl"] in risk])
    eq = peak = 1.0; mdd = 0.0; opn = {}; mg = 0.0; nd = {True: 0, False: 0}
    for _, k, i in ev:
        r = rows[i]
        if k == 1:
            if max_dir and nd[r["long"]] >= max_dir:
                continue
            w = float(np.clip(1 + 2 * r["z"], 0, 10)) if r["sl"].startswith("A") else 1.0
            if thr is not None and 1 - eq / peak >= thr:
                w *= mult
            amt = eq * risk[r["sl"]] * w
            if amt <= 0:
                continue
            m = amt / r["stop_pct"] / C.CAP[r["sym"]]; free = margin_cap * eq - mg
            if m > free:
                if free <= 0:
                    continue
                amt *= free / m; m = free
            opn[i] = (amt, m, r["long"]); mg += m; nd[r["long"]] += 1
        elif i in opn:
            amt, m, L = opn.pop(i); mg -= m; nd[L] -= 1
            eq = max(1e-9, eq + amt * r["net"]); peak = max(peak, eq); mdd = max(mdd, 1 - eq / peak)
    return eq, mdd


def best_k(rows, rows26, cfg, cap=0.5):
    best = None
    for k in np.round(np.arange(0.4, 6.01, 0.2), 2):
        e, m = sim_t(rows, {a: b * k for a, b in RISK.items()}, **cfg)
        if m <= cap and (best is None or e > best[0]):
            best = (e, k, m)
    if not best:
        return dict(배율=None)
    e2, m2 = sim_t(rows26, {a: b * best[1] for a, b in RISK.items()}, **cfg)
    return dict(배율=best[1], 수익=(best[0] - 1) * 100, 낙폭=best[2] * 100, y2026=(e2 - 1) * 100, 낙폭2026=m2 * 100)


if __name__ == "__main__":
    base, base26 = core(""), core("_2026"); res = []
    grid = [dict()] + [dict(thr=t, mult=m) for t, m in itertools.product((0.1, 0.2, 0.3), (0.5, 0.33))]
    for g, md in itertools.product(grid, (None, 8, 12)):
        cfg = dict(g, max_dir=md)
        res.append(dict(설정=f"손실{int(g.get('thr', 0) * 100)}%↓×{g.get('mult', 1):.2f} 동방향≤{md or '-'}", **best_k(base, base26, cfg)))
    pl.Config.set_tbl_rows(40); pl.Config.set_tbl_width_chars(200); pl.Config.set_float_precision(1)
    print(pl.DataFrame(res).sort("수익", descending=True, nulls_last=True))
