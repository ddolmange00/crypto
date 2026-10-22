"""K4 neighbourhood (2026-10-21): DON20 ∪ VOLBRK breakouts with a same-side unfilled 4H FVG, funding
crowding skipped, one position per symbol — FVG lookback {3,6,10} × stop {1.5,2,3}·ATR × target
{2,3,4}R. Same costs and fills as trend_combo. Reports per cell: discovery / validation expectancy
and the 3 %-risk compounding over the research window."""
import os, sys
import numpy as np, polars as pl
from numba import njit
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
from trend_scan import load_funding
from trend_scan2 import COST, SLIP


@njit(cache=True)
def run_tp(h, l, c, start, entry, long, R, tp, max_bars):
    stop = entry - R if long else entry + R
    tgt = entry + tp * R if long else entry - tp * R
    end = min(len(h), start + max_bars)
    for i in range(start, end):
        if (l[i] <= stop) if long else (h[i] >= stop):
            return -1.0, i
        if (h[i] >= tgt) if long else (l[i] <= tgt):
            return tp, i
    return ((c[end - 1] - entry) if long else (entry - c[end - 1])) / R, end - 1


def prep(sym):
    m1 = E.load_1m(sym)
    a = {x: m1[x].to_numpy() for x in ("t", "o", "h", "l", "c")}
    b = E.resample(m1, 240)
    a.update({f"b{x}": b[x].to_numpy() for x in ("h", "l", "c", "close_t")})
    a["atr"] = E.wilder_atr(b)
    hi = pl.Series(a["bh"]).shift(1).rolling_max(20).to_numpy(); lo = pl.Series(a["bl"]).shift(1).rolling_min(20).to_numpy()
    bc, atr = a["bc"], a["atr"]
    don = np.where(bc > hi, 1, np.where(bc < lo, -1, 0))
    vol = np.where(bc - np.roll(bc, 1) >= 1.5 * np.roll(atr, 1), 1, np.where(np.roll(bc, 1) - bc >= 1.5 * np.roll(atr, 1), -1, 0))
    a["sig"] = np.where(don != 0, don, vol); a["sig"][:60] = 0
    fts, frs = load_funding(sym)
    a["fts"] = fts; a["fcum"] = np.concatenate([[0.0], np.cumsum(frs)])
    fp = np.full(len(frs), np.nan)
    for i in range(270, len(frs)):
        fp[i] = (frs[i - 270:i] < frs[i]).mean()
    a["fp"] = fp
    return a


def fvg_flags(bh, bl, lb):
    n = len(bh); bull = np.zeros(n, bool); bear = np.zeros(n, bool)
    for k in range(2, n):
        for j in range(max(2, k - lb), k + 1):
            if bl[j] > bh[j - 2] and bl[j:k + 1].min() > bh[j - 2]:
                bull[k] = True
            if bh[j] < bl[j - 2] and bh[j:k + 1].max() < bl[j - 2]:
                bear[k] = True
    return bull, bear


def trades(D, lb, stop_k, tp):
    start_us = int(np.datetime64(E.START, "us").astype(np.int64))
    out = []
    for sym, a in D.items():
        bull, bear = a[f"fvg{lb}"]
        busy = 0
        for k in np.nonzero(a["sig"])[0]:
            tk = a["bclose_t"][k]
            if tk < start_us or tk < busy or not (a["atr"][k] > 0):
                continue
            long = a["sig"][k] > 0
            if not (bull[k] if long else bear[k]):
                continue
            fi = np.searchsorted(a["fts"], tk, side="right") - 1
            fp = a["fp"][fi] if fi >= 0 else np.nan
            if fp == fp and ((fp > 0.8) if long else (fp < 0.2)):
                continue
            t = a["t"]; i = np.searchsorted(t, tk, side="left")
            if i >= len(t):
                continue
            entry = a["o"][i] * (1 + SLIP) if long else a["o"][i] * (1 - SLIP)
            R = stop_k * a["atr"][k]
            r, j = run_tp(a["h"], a["l"], a["c"], i, entry, long, R, tp, 60 * 24 * 60)
            busy = int(t[j])
            a0 = np.searchsorted(a["fts"], t[i], side="right"); a1 = np.searchsorted(a["fts"], t[j], side="right")
            fund = (a["fcum"][a1] - a["fcum"][a0]) * entry / R
            cost = 2 * COST * entry / R + (fund if long else -fund)
            out.append((int(tk), int(t[j]), float(r - cost)))
    return out


def compound(rows, risk, start=None):
    rows = [r for r in rows if start is None or r[0] >= start]
    ev = sorted([(r[0], 1, i) for i, r in enumerate(rows)] + [(r[1], 0, i) for i, r in enumerate(rows)])
    eq = 1.0; peak = 1.0; mdd = 0.0; st = {}
    for _, k, i in ev:
        if k == 1:
            st[i] = eq * risk
        else:
            eq = max(1e-9, eq + st.pop(i) * rows[i][2])
        peak = max(peak, eq); mdd = max(mdd, 1 - eq / peak)
    return eq, mdd


def main():
    D = {s: prep(s) for s in E.SYMBOLS}
    for a in D.values():
        for lb in (3, 6, 10):
            a[f"fvg{lb}"] = fvg_flags(a["bh"], a["bl"], lb)
    split = int(np.datetime64(E.SPLIT, "us").astype(np.int64))
    res = []
    for lb in (3, 6, 10):
        for sk in (1.5, 2.0, 3.0):
            for tp in (2.0, 3.0, 4.0):
                tr = trades(D, lb, sk, tp)
                d = [x[2] for x in tr if x[0] < split]; v = [x[2] for x in tr if x[0] >= split]
                eq, mdd = compound(tr, 0.03)
                res.append(dict(fvg_lb=lb, stop=sk, tp=tp, n_disc=len(d), e_disc=np.mean(d), n_val=len(v), e_val=np.mean(v),
                                comp3=(eq - 1) * 100, mdd3=mdd))
    df = pl.DataFrame(res)
    pl.Config.set_tbl_rows(40); pl.Config.set_tbl_width_chars(200); pl.Config.set_float_precision(3)
    print(df)
    print("cells positive in both:", df.filter((pl.col("e_disc") > 0) & (pl.col("e_val") > 0)).height, "/", df.height)
    print("median 3% compounding:", df["comp3"].median(), "% | min:", df["comp3"].min())


if __name__ == "__main__":
    main()
