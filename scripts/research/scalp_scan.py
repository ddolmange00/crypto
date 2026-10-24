"""Scalp / day-trade family (2026-10-21, 정민님 "15분봉 0.2R 고정 익절로 빠르게, 스캘핑·단타·스윙 섞어봐").
TF {5m, 15m} × entry {BRK20 (20-bar breakout), PULLBACK (with the 4H DON20 trend state: close back
above EMA20 after a bar whose low touched it, longs while the 4H system is long; mirror),
RSI2 (RSI(2) < 10 long / > 90 short, only with the 4H DON20 trend state)} × target {0.2, 0.5, 1, 2}R ×
fill {taker: next 1m open + slippage, both sides taker; maker: limit at the signal close, filled only
if the next bar trades 0.01 % through it, target as a resting maker limit, stop taker}. Stop 1.5·ATR
of the TF, max hold 1 day. One position per (symbol, cell). Research windows as edge_scan."""
import itertools, os, sys
import numpy as np, polars as pl
from numba import njit
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
from trend_scan import load_funding
from trend_combo import rsi

SLIP = 0.0005


@njit(cache=True)
def run_tp(h, l, c, start, entry, long, R, tp, max_bars):
    stop = entry - R if long else entry + R
    tgt = entry + tp * R if long else entry - tp * R
    end = min(len(h), start + max_bars)
    for i in range(start, end):
        if (l[i] <= stop) if long else (h[i] >= stop):
            return -1.0, i, 0
        if (h[i] >= tgt) if long else (l[i] <= tgt):
            return tp, i, 1
    return ((c[end - 1] - entry) if long else (entry - c[end - 1])) / R, end - 1, 2


def trend_state_4h(m1):
    """+1 / −1 while the 4H DON20 breakout trade (2·ATR stop, 3R target) of the A system is open,
    0 otherwise, as a 1m-resolution array (state known from the breakout close)."""
    t, o, h, l, c = (m1[x].to_numpy() for x in ("t", "o", "h", "l", "c"))
    b = E.resample(m1, 240); bh, bl, bc, bct = (b[x].to_numpy() for x in ("h", "l", "c", "close_t")); atr = E.wilder_atr(b)
    hi = pl.Series(bh).shift(1).rolling_max(20).to_numpy(); lo = pl.Series(bl).shift(1).rolling_min(20).to_numpy()
    st = np.zeros(len(t), np.int8); busy = 0
    for k in range(21, len(bc)):
        tk = bct[k]
        if tk < busy or not atr[k] > 0:
            continue
        s = 1 if bc[k] > hi[k] else (-1 if bc[k] < lo[k] else 0)
        if s == 0:
            continue
        i = np.searchsorted(t, tk, side="left")
        if i >= len(t):
            continue
        r, j, _ = run_tp(h, l, c, i, o[i], s > 0, 2 * atr[k], 3.0, 60 * 24 * 60)
        st[i:j + 1] = s; busy = int(t[j])
    return st


def scan(sym):
    m1 = E.load_1m(sym)
    t, o, h, l, c = (m1[x].to_numpy() for x in ("t", "o", "h", "l", "c"))
    trend = trend_state_4h(m1)
    start_us = int(np.datetime64(E.START, "us").astype(np.int64))
    rows = []
    for tfm, tf in ((5, "5m"), (15, "15m")):
        b = E.resample(m1, tfm)
        bh, bl, bc, bct = (b[x].to_numpy() for x in ("h", "l", "c", "close_t"))
        atr = E.wilder_atr(b); e20 = E.ema(bc, 20); r2 = rsi(bc, 2)
        hi = pl.Series(bh).shift(1).rolling_max(20).to_numpy(); lo = pl.Series(bl).shift(1).rolling_min(20).to_numpy()
        ti = np.clip(np.searchsorted(t, bct, side="left"), 0, len(t) - 1)
        tr = trend[ti]
        sig = {
            "BRK20": np.where(bc > hi, 1, np.where(bc < lo, -1, 0)),
            "PULLBACK": np.where((tr > 0) & (np.roll(bl, 1) <= np.roll(e20, 1)) & (bc > e20), 1,
                                 np.where((tr < 0) & (np.roll(bh, 1) >= np.roll(e20, 1)) & (bc < e20), -1, 0)),
            "RSI2": np.where((tr > 0) & (r2 < 10), 1, np.where((tr < 0) & (r2 > 90), -1, 0)),
        }
        for (name, s), tp, fill in itertools.product(sig.items(), (0.2, 0.5, 1.0, 2.0), ("taker", "maker")):
            busy = 0
            for k in np.nonzero(s)[0]:
                tk = bct[k]
                if k < 60 or tk < start_us or tk < busy or not atr[k] > 0:
                    continue
                L = s[k] > 0; R = 1.5 * atr[k]
                i = ti[k] if t[ti[k]] >= tk else ti[k] + 1
                if i >= len(t) - 1:
                    continue
                if fill == "taker":
                    entry = o[i] * (1 + SLIP) if L else o[i] * (1 - SLIP); start = i
                    cost = (E.TAKER + SLIP) * 2 * entry / R
                else:
                    px = bc[k]; thr = px * (1 - 0.0001) if L else px * (1 + 0.0001)
                    end = min(len(t), i + tfm)  # the next TF bar
                    hit = np.nonzero((l[i:end] <= thr) if L else (h[i:end] >= thr))[0]
                    if len(hit) == 0:
                        continue
                    entry = px; start = i + hit[0]
                    cost = None
                r, j, how = run_tp(h, l, c, start, entry, L, R, tp, 1440)
                if fill == "maker":
                    # entry maker; exit maker on the target, taker + slippage on the stop / time exit
                    cost = (E.MAKER + (E.MAKER if how == 1 else E.TAKER + SLIP)) * entry / R
                busy = int(t[j])
                rows.append((sym, tf, name, tp, fill, int(tk), int(t[j]), bool(L), float(r - cost), float(cost)))
    return pl.DataFrame(rows, schema=["sym", "tf", "signal", "tp", "fill", "t", "t_exit", "long", "net", "cost"], orient="row")


def main():
    df = pl.concat([scan(s) for s in E.SYMBOLS])
    split = int(np.datetime64(E.SPLIT, "us").astype(np.int64))
    df = df.with_columns(window=pl.when(pl.col("t") < split).then(pl.lit("disc")).otherwise(pl.lit("val")))
    df.write_parquet(os.path.join(E.OUT, f"scalp_scan{E.TAG}.parquet"))
    keys = ["tf", "signal", "tp", "fill"]
    g = df.group_by(keys + ["window"]).agg(n=pl.len(), win=(pl.col("net") > 0).mean(), e=pl.col("net").mean(), cost=pl.col("cost").mean())
    w = g.pivot(on="window", index=keys, values=["n", "win", "e", "cost"]).sort(keys)
    pl.Config.set_tbl_rows(100); pl.Config.set_tbl_width_chars(230); pl.Config.set_float_precision(3)
    print(w)
    print("cells positive in both:", w.filter((pl.col("e_disc") > 0) & (pl.col("e_val") > 0)).height, "/", w.height)


if __name__ == "__main__":
    main()
