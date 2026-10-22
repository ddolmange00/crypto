"""Trend-following family 3 (2026-10-21, 정민님 "손실 중 손절 관리·포지션관리 섞어서 더 극대화, 4H만 말고 설정 더"):
TF {1H,2H,4H,1D} × channel N {20,55} × exit {tp3, be_steps, turtle (opposite N/2 channel), chandelier3}
× loss management {none, time stop: < +0.5R after 12 TF bars → exit} × pyramid {0, +1 unit per +1R up
to 3, every add raises the whole stop to (last add − 1R)} × filter {none, D1 EMA50 side}. 256 cells,
pre-registered. Entry at the next 1m open after the signal close, taker fee + 0.05 % slippage per
side and actual funding per unit. Selection on discovery only; validation reported as is."""
import itertools, os, sys
import numpy as np, polars as pl
from numba import njit
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
from trend_scan import load_funding

SLIP = 0.0005
COST = E.TAKER + SLIP  # per side per unit


@njit(cache=True)
def run_pos(h, l, c, t, start, entry, long, R, atr, exit_mode, xlong, xshort, time_stop_min, pyr, max_min):
    """Whole-position simulation. exit_mode 0 tp3 · 1 be_steps · 2 turtle (xlong/xshort = 1m as-of
    opposite channel) · 3 chandelier3. Returns (result in initial-R units summed over units,
    units, end index, sum of unit entry indices for funding)."""
    n = len(h)
    end = min(n, start + max_min)
    units = 1
    entries = np.zeros(4)
    eidx = np.zeros(4, dtype=np.int64)
    entries[0] = entry; eidx[0] = start
    stop = entry - R if long else entry + R
    last_add = entry
    peak = entry
    for i in range(start, end):
        hi, lo = h[i], l[i]
        # stop first (whole position)
        if (lo <= stop) if long else (hi >= stop):
            res = 0.0
            for u in range(units):
                res += ((stop - entries[u]) if long else (entries[u] - stop)) / R
            return res, units, i, eidx
        peak = max(peak, hi) if long else min(peak, lo)
        fav = ((peak - entry) if long else (entry - peak)) / R
        # take-profit (tp3 from the initial entry, whole position)
        if exit_mode == 0:
            tgt = entry + 3 * R if long else entry - 3 * R
            if (hi >= tgt) if long else (lo <= tgt):
                res = 0.0
                for u in range(units):
                    res += ((tgt - entries[u]) if long else (entries[u] - tgt)) / R
                return res, units, i, eidx
        # time stop: not +0.5R within the window → exit at this close
        if time_stop_min > 0 and i - start == time_stop_min and fav < 0.5:
            res = 0.0
            for u in range(units):
                res += ((c[i] - entries[u]) if long else (entries[u] - c[i])) / R
            return res, units, i, eidx
        # pyramid: +1 unit every +1R beyond the last add, the whole stop to last add − 1R
        if pyr and units < 4:
            nxt = last_add + R if long else last_add - R
            if (hi >= nxt) if long else (lo <= nxt):
                entries[units] = nxt; eidx[units] = i; units += 1; last_add = nxt
                stop = max(stop, nxt - R) if long else min(stop, nxt + R)
        # trailing rules
        if exit_mode == 1 and fav >= 1:
            s = entry + np.floor(fav - 1.0) * R if long else entry - np.floor(fav - 1.0) * R
            stop = max(stop, s) if long else min(stop, s)
        elif exit_mode == 2:
            x = xlong[i] if long else xshort[i]
            if x == x:
                stop = max(stop, x) if long else min(stop, x)
        elif exit_mode == 3:
            s = peak - 3 * atr if long else peak + 3 * atr
            stop = max(stop, s) if long else min(stop, s)
    res = 0.0
    for u in range(units):
        res += ((c[end - 1] - entries[u]) if long else (entries[u] - c[end - 1])) / R
    return res, units, end - 1, eidx


def scan(sym):
    m1 = E.load_1m(sym)
    t, o, h, l, c = (m1[x].to_numpy() for x in ("t", "o", "h", "l", "c"))
    fts, frs = load_funding(sym)
    fcum = np.concatenate([[0.0], np.cumsum(frs)])
    d1 = E.resample(m1, 1440)
    d1e = E.ema(d1["c"].to_numpy(), 50)
    d1side = np.sign(d1["c"].to_numpy() - d1e)
    start_us = int(np.datetime64(E.START, "us").astype(np.int64))
    rows = []
    for tf_min, tf in ((60, "1H"), (120, "2H"), (240, "4H"), (1440, "1D")):
        b = E.resample(m1, tf_min)
        bc, bh, bl, bct = b["c"].to_numpy(), b["h"].to_numpy(), b["l"].to_numpy(), b["close_t"].to_numpy()
        atr = E.wilder_atr(b)
        fside = E.asof(bct, d1["close_t"].to_numpy(), d1side)  # D1 side known at each TF close
        for N in (20, 55):
            hi = pl.Series(bh).shift(1).rolling_max(N).to_numpy()
            lo = pl.Series(bl).shift(1).rolling_min(N).to_numpy()
            xn = max(2, N // 2)
            xl = pl.Series(bl).rolling_min(xn).to_numpy()  # long exit: N/2 low incl. the closed bar
            xs = pl.Series(bh).rolling_max(xn).to_numpy()
            idx = np.searchsorted(bct, t, side="right") - 1
            xlong = np.where(idx >= 0, xl[np.clip(idx, 0, None)], np.nan)
            xshort = np.where(idx >= 0, xs[np.clip(idx, 0, None)], np.nan)
            for exit_mode, ename in ((0, "tp3"), (1, "be_steps"), (2, "turtle"), (3, "chandelier3")):
                for ts in (0, 12 * tf_min):
                    for pyr in (False, True):
                        for filt in (False, True):
                            busy = 0
                            for k in range(N + 1, len(bc)):
                                if bct[k] < start_us or bct[k] < busy:
                                    continue
                                for long, sig in ((True, bc[k] > hi[k]), (False, bc[k] < lo[k])):
                                    if not sig or not (atr[k] > 0):
                                        continue
                                    if filt and not (fside[k] == (1 if long else -1)):
                                        continue
                                    i = np.searchsorted(t, bct[k], side="left")
                                    if i >= len(t):
                                        continue
                                    entry = o[i] * (1 + SLIP) if long else o[i] * (1 - SLIP)
                                    R = 2.0 * atr[k]
                                    res, units, j, eidx = run_pos(h, l, c, t, i, entry, long, R, atr[k], exit_mode,
                                                                  xlong, xshort, ts, pyr, 60 * 24 * 60)
                                    busy = int(t[j])
                                    cost = units * 2 * COST * entry / R
                                    a1 = np.searchsorted(fts, t[j], side="right")
                                    fund = 0.0
                                    for u in range(units):
                                        a0 = np.searchsorted(fts, t[eidx[u]], side="right")
                                        fund += (fcum[a1] - fcum[a0]) * entry / R
                                    cost += fund if long else -fund
                                    rows.append((sym, tf, N, ename, ts > 0, pyr, filt, long, int(bct[k]), int(t[j]),
                                                 float(res - cost), int(units)))
                                    break
    return pl.DataFrame(rows, schema=["sym", "tf", "N", "exit", "tstop", "pyr", "filt", "long", "t", "t_exit", "net", "units"],
                        orient="row")


def main():
    df = pl.concat([scan(s) for s in E.SYMBOLS])
    split = int(np.datetime64(E.SPLIT, "us").astype(np.int64))
    df = df.with_columns(window=pl.when(pl.col("t") < split).then(pl.lit("disc")).otherwise(pl.lit("val")))
    df.write_parquet(os.path.join(E.OUT, "trend_scan2.parquet"))
    keys = ["tf", "N", "exit", "tstop", "pyr", "filt"]
    g = df.group_by(keys + ["window"]).agg(n=pl.len(), win=(pl.col("net") > 0).mean(), e=pl.col("net").mean(),
                                           t=pl.col("net").mean() / (pl.col("net").std() / pl.len().sqrt()))
    w = g.pivot(on="window", index=keys, values=["n", "win", "e", "t"])
    pl.Config.set_tbl_rows(60); pl.Config.set_tbl_width_chars(220); pl.Config.set_float_precision(3)
    print("cells:", w.height, "| positive in both:", w.filter((pl.col("e_disc") > 0) & (pl.col("e_val") > 0)).height)
    print(w.sort("t_disc", descending=True).head(30))
    w.write_parquet(os.path.join(E.OUT, "trend_scan2_cells.parquet"))


if __name__ == "__main__":
    main()
