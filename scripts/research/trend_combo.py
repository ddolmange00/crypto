"""Family 5 (2026-10-21, 정민님 "FVG·CVD 같은 지표, 다른 추세 신호도 섞어서, 반대 헤지 없이 장점 종합"):
4H entry signals {DON20 breakout, MA (close crosses EMA50 with EMA20 on that side), VOLBRK (close
moves ≥ 1.5·ATR from the previous close), SUPERTREND (10, 3) flip}, each 2·ATR stop, 3R target,
next 1m open entry, fees + 0.05 % slippage + funding (trend_scan2 costs), one position per
(symbol, signal). Entry features (point-in-time): CVD 24h (taker buy − sell) with the side, a
same-side unfilled 4H FVG within 6 bars, funding crowding (trailing 90-day top / bottom 20 %),
OI 24h rising, RSI14 overextended (long > 75, short < 25). Output = one row per trade."""
import os, sys
import numpy as np, polars as pl, duckdb
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
from trend_scan import load_funding
from trend_scan2 import run_pos, COST, SLIP


def rsi(c, n=14):
    d = np.diff(c, prepend=c[0]); up = np.maximum(d, 0); dn = np.maximum(-d, 0)
    au = np.empty_like(c); ad = np.empty_like(c); au[0] = up[0]; ad[0] = dn[0]
    for i in range(1, len(c)):
        au[i] = au[i - 1] + (up[i] - au[i - 1]) / n; ad[i] = ad[i - 1] + (dn[i] - ad[i - 1]) / n
    return 100 - 100 / (1 + au / np.maximum(ad, 1e-12))


def supertrend_dir(h, l, c, atr, mult=3.0):
    hl2 = (h + l) / 2; up = hl2 - mult * atr; dn = hl2 + mult * atr
    d = np.ones(len(c)); fu = up.copy(); fd = dn.copy()
    for i in range(1, len(c)):
        fu[i] = max(up[i], fu[i - 1]) if c[i - 1] > fu[i - 1] else up[i]
        fd[i] = min(dn[i], fd[i - 1]) if c[i - 1] < fd[i - 1] else dn[i]
        d[i] = 1 if c[i] > fd[i - 1] else (-1 if c[i] < fu[i - 1] else d[i - 1])
    return d


def pistol(bh, bl, bc, atr, imp_bars=6, imp_k=3.0, base_bars=6, base_k=1.5, brk_k=0.25):
    """정민님 "권총차트": a big move (|close change over imp_bars| >= imp_k·ATR), then a tight base
    (the next base_bars bars' high-low range <= base_k·ATR), then a close beyond the base range by
    brk_k·ATR fires that way (either direction). Closed 4H bars only; one fire per base."""
    n = len(bc)
    out = np.zeros(n, dtype=np.int64)
    for k in range(imp_bars + base_bars + 1, n):
        b0, b1 = k - base_bars, k - 1  # base = the base_bars bars before the trigger bar
        a = atr[b0 - 1]
        if not (a > 0):
            continue
        if abs(bc[b0 - 1] - bc[b0 - 1 - imp_bars]) < imp_k * a:
            continue
        hi = bh[b0:b1 + 1].max(); lo = bl[b0:b1 + 1].min()
        if hi - lo > base_k * a:
            continue
        if bc[k] > hi + brk_k * a:
            out[k] = 1
        elif bc[k] < lo - brk_k * a:
            out[k] = -1
    return out


def scan(sym, every_bar=False):
    """Trades of the five 4H signals; every_bar=True instead returns the entry context of a hypothetical long and short at
    every 4H close from E.START (signal = the one that fired there, or "NONE"), without outcomes — the TERDIEN line."""
    m1 = E.load_1m(sym)
    t, o, h, l, c = (m1[x].to_numpy() for x in ("t", "o", "h", "l", "c"))
    v, tb = m1["v"].to_numpy(), m1["tb"].to_numpy()
    cvd = np.concatenate([[0.0], np.cumsum(2 * tb - v)])
    fts, frs = load_funding(sym)
    fcum = np.concatenate([[0.0], np.cumsum(frs)])
    fpct = np.full(len(frs), np.nan)
    for i in range(270, len(frs)):
        fpct[i] = (frs[i - 270:i] < frs[i]).mean()
    con = duckdb.connect()
    oi = con.execute(f"""select epoch_us(available_at)::BIGINT avail, {E.real_sql("sum_open_interest_e8")} v
        from read_parquet('{E.lake(sym)}/{sym}/open_interest_hist_1m/year=202[1-6]/*/*.parquet')
        qualify row_number() over (partition by open_time order by revision desc)=1 order by 1""").fetchnumpy()
    b = E.resample(m1, int(os.environ.get("TC_TF", "240")))  # bar minutes (default 4H; 60/1440 = 1H/1D variants)
    bo, bh, bl, bc, bct = (b[x].to_numpy() for x in ("o", "h", "l", "c", "close_t"))
    atr = E.wilder_atr(b)
    e20, e50 = E.ema(bc, 20), E.ema(bc, 50)
    r14 = rsi(bc)
    st = supertrend_dir(bh, bl, bc, E.wilder_atr(b, 10))
    don_hi = pl.Series(bh).shift(1).rolling_max(20).to_numpy(); don_lo = pl.Series(bl).shift(1).rolling_min(20).to_numpy()
    sig = {
        "DON20": np.where(bc > don_hi, 1, np.where(bc < don_lo, -1, 0)),
        "MA": np.where((bc > e50) & (np.roll(bc, 1) <= np.roll(e50, 1)) & (e20 > e50), 1,
                       np.where((bc < e50) & (np.roll(bc, 1) >= np.roll(e50, 1)) & (e20 < e50), -1, 0)),
        "VOLBRK": np.where(bc - np.roll(bc, 1) >= 1.5 * np.roll(atr, 1), 1, np.where(np.roll(bc, 1) - bc >= 1.5 * np.roll(atr, 1), -1, 0)),
        "SUPERTREND": np.where((st == 1) & (np.roll(st, 1) == -1), 1, np.where((st == -1) & (np.roll(st, 1) == 1), -1, 0)),
        "PISTOL": pistol(bh, bl, bc, atr),
    }
    # FVG on closed 4H bars: bullish if low[k] > high[k-2]; unfilled while no later low <= high[k-2]
    bull_fvg = np.zeros(len(bc), bool); bear_fvg = np.zeros(len(bc), bool)
    for k in range(2, len(bc)):
        lo_k = max(0, k - 6)
        for j in range(max(2, lo_k), k + 1):
            if bl[j] > bh[j - 2] and bl[j:k + 1].min() > bh[j - 2]:
                bull_fvg[k] = True
            if bh[j] < bl[j - 2] and bh[j:k + 1].max() < bl[j - 2]:
                bear_fvg[k] = True
    start_us = int(np.datetime64(E.START, "us").astype(np.int64))

    def context(k, i, long):
        m24 = np.searchsorted(t, bct[k] - 24 * 3600 * 10**6, side="left")
        cvd24 = cvd[i] - cvd[m24]
        fi = np.searchsorted(fts, bct[k], side="right") - 1
        fp = fpct[fi] if fi >= 0 else np.nan
        oj = np.searchsorted(oi["avail"], bct[k], side="right") - 1; oj24 = np.searchsorted(oi["avail"], bct[k] - 24 * 3600 * 10**6, side="right") - 1
        oich = oi["v"][oj] / oi["v"][oj24] - 1 if oj >= 0 and oj24 >= 0 and oi["v"][oj24] > 0 else np.nan
        return dict(cvd_with=bool((cvd24 > 0) == long), fvg_with=bool(bull_fvg[k] if long else bear_fvg[k]),
                    crowd=bool((fp > 0.8) if long else (fp < 0.2)) if fp == fp else False,
                    oi_up=bool(oich > 0) if oich == oich else False,
                    rsi_hot=bool((r14[k] > 75) if long else (r14[k] < 25)))

    if every_bar:
        out = []
        for k in range(60, len(bc)):
            if bct[k] < start_us or not (atr[k] > 0):
                continue
            i = min(np.searchsorted(t, bct[k], side="left"), len(t) - 1)
            for long in (True, False):
                fired = [n for n, s_ in sig.items() if s_[k] == (1 if long else -1)]
                out.append(dict(sym=sym, signal=fired[0] if fired else "NONE", long=long, t=int(bct[k]), atr=float(atr[k]), close=float(bc[k]), **context(k, i, long)))
        return pl.DataFrame(out)
    rows = []
    for name, s in sig.items():
        s[:60] = 0
        busy = 0
        for k in range(60, len(bc)):
            if s[k] == 0 or bct[k] < start_us or bct[k] < busy or not (atr[k] > 0):
                continue
            long = s[k] > 0
            i = np.searchsorted(t, bct[k], side="left")
            if i >= len(t):
                continue
            entry = o[i] * (1 + SLIP) if long else o[i] * (1 - SLIP)
            R = 2.0 * atr[k]
            res, units, j, eidx = run_pos(h, l, c, t, i, entry, long, R, atr[k], 0, c, c, 0, False, 60 * 24 * 60)
            busy = int(t[j])
            cost = 2 * COST * entry / R
            a0 = np.searchsorted(fts, t[i], side="right"); a1 = np.searchsorted(fts, t[j], side="right")
            fund = (fcum[a1] - fcum[a0]) * entry / R
            cost += fund if long else -fund
            rows.append(dict(sym=sym, signal=name, long=long, t=int(bct[k]), t_exit=int(t[j]), net=float(res - cost), **context(k, i, long)))
    return pl.DataFrame(rows)


def main():
    df = pl.concat([scan(s) for s in E.SYMBOLS])
    split = int(np.datetime64(E.SPLIT, "us").astype(np.int64))
    df = df.with_columns(window=pl.when(pl.col("t") < split).then(pl.lit("disc")).otherwise(pl.lit("val")))
    df.write_parquet(os.path.join(E.OUT, f"trend_combo{E.TAG}.parquet"))
    pl.Config.set_tbl_rows(80); pl.Config.set_tbl_width_chars(220); pl.Config.set_float_precision(3)
    agg = dict(n=pl.len(), e=pl.col("net").mean(), win=(pl.col("net") > 0).mean())
    print(df.group_by(["signal", "window"]).agg(**agg).pivot(on="window", index="signal", values=["n", "e", "win"]).sort("signal"))
    for f in ("cvd_with", "fvg_with", "crowd", "oi_up", "rsi_hot"):
        print("##", f)
        print(df.group_by(["signal", f, "window"]).agg(**agg).pivot(on="window", index=["signal", f], values=["n", "e"]).sort(["signal", f]))


if __name__ == "__main__":
    main()
