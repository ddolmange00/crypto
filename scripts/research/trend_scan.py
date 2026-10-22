"""Trend-following scan (2026-10-21, hypothesis family 2): Donchian breakouts on 4H / 1D closes,
stop k·ATR, exits = chandelier trail, break-even + 1R steps, opposite breakout. Long and short.
Same windows and fees as edge_scan (discovery 2022-08..2023-12, validation 2024-01..2025-03-26).
Point-in-time: the channel is the prior N closed bars; entry at the breakout bar's close
(taker); the stop and trail run on 1m bars after the entry (stop first on a same-bar tie)."""
import itertools, sys, os
import numpy as np, polars as pl
from numba import njit
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E


@njit(cache=True)
def run_trade(h, l, c, start, entry, long, R, atr, mode, max_bars):
    """mode 0 = chandelier (extreme − 3·ATR), 1 = BE then 1R steps, 2 = fixed 3R, 3 = fixed 5R.
    Returns result in R (before fees) and bars held."""
    stop = entry - R if long else entry + R
    peak = entry
    n = len(h)
    end = min(n, start + max_bars)
    for i in range(start, end):
        if long:
            if l[i] <= stop:
                return (stop - entry) / R, i - start
            peak = max(peak, h[i])
            fav = (peak - entry) / R
            if mode == 0:
                stop = max(stop, peak - 3 * atr)
            elif mode == 1 and fav >= 1:
                stop = max(stop, entry + np.floor(fav - 1.0) * R)
            elif mode == 2 and h[i] >= entry + 3 * R:
                return 3.0, i - start
            elif mode == 3 and h[i] >= entry + 5 * R:
                return 5.0, i - start
        else:
            if h[i] >= stop:
                return (entry - stop) / R, i - start
            peak = min(peak, l[i])
            fav = (entry - peak) / R
            if mode == 0:
                stop = min(stop, peak + 3 * atr)
            elif mode == 1 and fav >= 1:
                stop = min(stop, entry - np.floor(fav - 1.0) * R)
            elif mode == 2 and l[i] <= entry - 3 * R:
                return 3.0, i - start
            elif mode == 3 and l[i] <= entry - 5 * R:
                return 5.0, i - start
    last = c[end - 1]
    return ((last - entry) if long else (entry - last)) / R, end - start


def load_funding(sym):
    import duckdb
    q = f"""select epoch_us(funding_time)::BIGINT ft, funding_rate_e8/1e8 r
            from read_parquet('{E.lake(sym)}/{sym}/funding_1m/year=202[2-6]/*/*.parquet')
            qualify row_number() over (partition by funding_time order by revision desc) = 1 order by 1"""
    a = duckdb.connect().execute(q).fetchnumpy()
    return a["ft"], a["r"]


SLIP = float(os.environ.get("TREND_SLIP", "0.0005"))  # per side, on top of the taker fee


def scan(sym):
    m1 = E.load_1m(sym)
    t, h, l, c = (m1[x].to_numpy() for x in ("t", "h", "l", "c"))
    o = m1["o"].to_numpy()
    fts, frs = load_funding(sym)
    fcum = np.concatenate([[0.0], np.cumsum(frs)])
    rows = []
    start_us = int(np.datetime64(E.START, "us").astype(np.int64))
    for tf_min, tf in ((240, "4H"), (1440, "1D")):
        b = E.resample(m1, tf_min)
        bc, bh, bl, bct = b["c"].to_numpy(), b["h"].to_numpy(), b["l"].to_numpy(), b["close_t"].to_numpy()
        atr = E.wilder_atr(b)
        for N in (20, 55):
            hi = pl.Series(bh).shift(1).rolling_max(N).to_numpy()
            lo = pl.Series(bl).shift(1).rolling_min(N).to_numpy()
            for stop_k in (1.5, 2.0, 3.0):
                for mode, name in ((0, "chandelier3"), (1, "be_steps"), (2, "tp3"), (3, "tp5")):
                    busy_until = 0  # one position per (symbol, config): no new entry while one is open
                    for k in range(N + 1, len(bc)):
                        if bct[k] < start_us or bct[k] < busy_until:
                            continue
                        for long, sig in ((True, bc[k] > hi[k]), (False, bc[k] < lo[k])):
                            if not sig or not (atr[k] > 0):
                                continue
                            i = np.searchsorted(t, bct[k], side="left")
                            if i >= len(t):
                                continue
                            # fill at the next 1m open after the signal close, worse by the slippage
                            entry = o[i] * (1 + SLIP) if long else o[i] * (1 - SLIP)
                            R = stop_k * atr[k]
                            cost = entry * (E.TAKER + E.TAKER + SLIP) / R
                            r, held = run_trade(h, l, c, i, entry, long, R, atr[k], mode, 60 * 24 * 60)
                            busy_until = int(t[min(len(t) - 1, i + held)])
                            # funding paid by longs when positive (received when negative), shorts mirror
                            a0, a1 = np.searchsorted(fts, t[i], side="right"), np.searchsorted(fts, busy_until, side="right")
                            fund = (fcum[a1] - fcum[a0]) * entry / R
                            cost += fund if long else -fund
                            rows.append(dict(sym=sym, tf=tf, N=N, long=long, stop_k=stop_k, exit=name, t=int(bct[k]),
                                             r=float(r), net=float(r - cost), cost=float(cost), fund=float(fund if long else -fund),
                                             held_h=held / 60))
    return pl.DataFrame(rows)


def main():
    df = pl.concat([scan(s) for s in E.SYMBOLS])
    split = int(np.datetime64(E.SPLIT, "us").astype(np.int64))
    df = df.with_columns(window=pl.when(pl.col("t") < split).then(pl.lit("disc")).otherwise(pl.lit("val")))
    df.write_parquet(os.path.join(E.OUT, f"trend_scan_slip{int(SLIP*1e4)}.parquet"))
    pl.Config.set_tbl_rows(200); pl.Config.set_tbl_width_chars(220); pl.Config.set_float_precision(3)
    g = df.group_by(["tf", "N", "stop_k", "exit", "window"]).agg(
        n=pl.len(), win=(pl.col("net") > 0).mean(), avg_win=pl.col("net").filter(pl.col("net") > 0).mean(),
        e=pl.col("net").mean(), t=pl.col("net").mean() / (pl.col("net").std() / pl.len().sqrt()),
        held_h=pl.col("held_h").median()).sort(["tf", "N", "stop_k", "exit", "window"])
    print("cells:", g.height // 2)
    w = g.pivot(on="window", index=["tf", "N", "stop_k", "exit"], values=["n", "win", "e", "t"])
    print(w.sort("t_val", descending=True))
    print("cells positive in both windows:", w.filter((pl.col("e_disc") > 0) & (pl.col("e_val") > 0)).height, "/", w.height)


if __name__ == "__main__":
    main()
