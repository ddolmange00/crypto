"""Breakout of prior-period highs / lows (2026-10-22, from sr_quality: prior-day / prior-week levels break MORE often than
shifted controls in all three windows → treat them as breakout-follow levels, not as support / resistance).
Pre-registered: on closed 4H bars, LONG when the close crosses above the prior day / week / calendar-month high
(previous close at or below it), SHORT mirror on the low. Entry next 1m open (taker + slippage). Stops BASE (10-bar
extreme ∓ 0.25·ATR4H, clamped 1..4·ATR) and ATR2; manage TP3 and EMA (signal_mgmt modes). One open trade per symbol
per signal cell. Also split by "clear path" (nearest confirmed 4H swing pivot in the trade direction ≥ 3R away or none).
Output: brk_levels{TAG}.parquet."""
import os, sys
import numpy as np, polars as pl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
from trend_scan import load_funding
from signal_mgmt import manage, SLIP

US = lambda d: int(np.datetime64(d, "us").astype(np.int64))


def period_hl(b4, unit):
    """Prior completed period high/low for each 4H bar (point-in-time)."""
    t = b4["t"].to_numpy()
    if unit == "D": key = t // (86400 * 10**6)
    elif unit == "W": key = (t // (86400 * 10**6) + 3) // 7  # weeks starting Monday (epoch day 0 = Thursday)
    else:
        d = t.astype("datetime64[us]").astype("datetime64[M]").astype(np.int64); key = d
    h, l = b4["h"].to_numpy(), b4["l"].to_numpy()
    df = pl.DataFrame({"k": key, "h": h, "l": l}).group_by("k", maintain_order=True).agg(pl.col("h").max(), pl.col("l").min()).sort("k")
    ks = df["k"].to_numpy(); ph = np.full(len(t), np.nan); plo = np.full(len(t), np.nan)
    idx = np.searchsorted(ks, key) - 1
    ok = idx >= 0
    ph[ok] = df["h"].to_numpy()[idx[ok]]; plo[ok] = df["l"].to_numpy()[idx[ok]]
    return ph, plo


def main():
    start = US(E.START); rows = []
    for sym in E.SYMBOLS:
        m1 = E.load_1m(sym); t, o, h, l, c = (m1[x].to_numpy() for x in ("t", "o", "h", "l", "c"))
        fts, frs = load_funding(sym); fcum = np.concatenate([[0.0], np.cumsum(frs)])
        b = E.resample(m1, 240); bh, bl, bc, bct = (b[x].to_numpy() for x in ("h", "l", "c", "close_t")); atr = E.wilder_atr(b); e20 = E.ema(bc, 20)
        j = np.searchsorted(bct, t, side="right") - 1; ok = j >= 0
        ctf = np.where(ok, bc[np.clip(j, 0, None)], np.nan); etf = np.where(ok, e20[np.clip(j, 0, None)], np.nan); atf = np.where(ok, atr[np.clip(j, 0, None)], np.nan)
        bnd = np.zeros(len(t), np.bool_); bnd[np.clip(np.searchsorted(t, bct, side="left"), 0, len(t) - 1)] = True
        ph = np.zeros(len(bc), bool); pw = np.zeros(len(bc), bool)
        for q in range(3, len(bc) - 3):
            ph[q] = bh[q] == bh[q - 3:q + 4].max(); pw[q] = bl[q] == bl[q - 3:q + 4].min()
        for unit in ("D", "W", "M"):
            hi, lo = period_hl(b, unit)
            for side in (1, -1):
                L = side > 0; lvl = hi if L else lo
                prev = np.roll(bc, 1)
                sig = ((bc > lvl) & (prev <= lvl)) if L else ((bc < lvl) & (prev >= lvl))
                for stop_kind in ("BASE", "ATR2"):
                    for mi, mode in ((0, "TP3"), (4, "EMA")):
                        busy = 0
                        for k in np.nonzero(sig)[0]:
                            if k < 30 or bct[k] < start or bct[k] < busy or not atr[k] > 0 or not lvl[k] == lvl[k]:
                                continue
                            i = np.searchsorted(t, bct[k], side="left")
                            if i >= len(t) - 2:
                                continue
                            a = atr[k]; entry = o[i] * (1 + SLIP) if L else o[i] * (1 - SLIP)
                            if stop_kind == "BASE":
                                ext = bl[k - 10:k + 1].min() - 0.25 * a if L else bh[k - 10:k + 1].max() + 0.25 * a
                                R = min(max((entry - ext) if L else (ext - entry), a), 4 * a)
                            else:
                                R = 2 * a
                            stop = entry - R if L else entry + R
                            g, x, fee, _ = manage(h, l, c, o, i, entry, L, stop, R, mi, bnd, ctf, etf, atf, i + 60 * 1440, E.MAKER, E.TAKER + SLIP, entry + 3 * R * side)
                            a0 = np.searchsorted(fts, t[i], side="right"); a1 = np.searchsorted(fts, t[x], side="right")
                            net = g - ((E.TAKER + SLIP) + fee + (fcum[a1] - fcum[a0]) * side) * entry / R
                            idx = np.arange(max(0, k - 360), max(0, k - 3))
                            cand = bh[idx][ph[idx] & (bh[idx] > bc[k])] if L else bl[idx][pw[idx] & (bl[idx] < bc[k])]
                            room = (abs(cand.min() - bc[k]) if L else abs(bc[k] - cand.max())) if len(cand) else np.inf
                            busy = int(t[x])
                            rows.append(dict(sym=sym, unit=unit, dir="롱" if L else "숏", stop=stop_kind, mode=mode, t=int(t[i]), t_exit=int(max(t[x], t[i] + 1)),
                                             net=float(net), stop_pct=float(R / entry), clear=bool(room >= 3 * R), long=L))
        print(sym, len(rows), flush=True)
    df = pl.DataFrame(rows)
    split = US(E.SPLIT)
    df = df.with_columns(window=pl.lit("2026") if E.TAG else pl.when(pl.col("t") < split).then(pl.lit("앞")).otherwise(pl.lit("뒤")))
    df.write_parquet(os.path.join(E.OUT, f"brk_levels{E.TAG}.parquet"))


if __name__ == "__main__":
    main()
