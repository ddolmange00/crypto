"""Volume-profile zone pullbacks (2026-10-21, 정민님 "주요구간 매물대 눌림에서 분할진입이 안 통한다고? 추세추종만 하면
끝물에서 망하고 초입을 못 잡잖아"). Pre-registered:
  zones   — every UTC day close: the last 30 days of 1H bars, volume binned by price (bin = 0.25 ×
            the day's ATR(14, 1D)); bins in the top 20 % of volume merged into contiguous zones.
            Usable from that close until the next day close (point-in-time).
  trend   — TREND4H: the A system's 4H DON20 trade state (+1/−1 while open) · D1: close vs EMA50(1D).
  event   — trend side long: price was ≥ 2·ATR1H above a zone's top since it last touched it, then a 1m
            low reaches the zone top (mirror for shorts). One event per zone approach.
  entries — LIMIT1 at the zone top (fills when traded 0.01 % through) · LADDER3 at top / mid / bottom
            (50/25/25, the average over the filled legs) · CONFIRM15 a 15m close back above the top
            within 4h after the touch (taker next 1m open). Entry window 4h.
  stop    — zone bottom − 0.5·ATR1H (mirror).
  exits   — tp2, tp3, prior extreme (the high since the zone was left; ≥ 1R else skipped), runner
            (break-even after +1R, then 1R steps).
Costs: maker on limits and targets, taker + 0.05 % slippage on market legs and stops."""
import itertools, os, sys
import numpy as np, polars as pl
from numba import njit
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
from scalp_scan import trend_state_4h

SLIP = 0.0005


@njit(cache=True)
def exits(h, l, c, start, entry, long, stop, ext_px, end):
    """Returns r for (tp2, tp3, prior extreme, runner) and the stop flags (exit how per rule)."""
    R = (entry - stop) if long else (stop - entry)
    res = np.full(4, np.nan); how = np.zeros(4, np.int64)
    rn_stop = stop; peak = entry
    end = min(len(h), end)
    for i in range(start, end):
        hi, lo = h[i], l[i]
        for k in range(3):
            if res[k] == res[k]:
                continue
            tgt = (entry + (2 + k) * R) if (long and k < 2) else ((entry - (2 + k) * R) if k < 2 else ext_px)
            if (lo <= stop) if long else (hi >= stop):
                res[k] = -1.0; how[k] = 0
            elif (hi >= tgt) if long else (lo <= tgt):
                res[k] = ((tgt - entry) if long else (entry - tgt)) / R; how[k] = 1
        if res[3] != res[3]:
            if (lo <= rn_stop) if long else (hi >= rn_stop):
                res[3] = ((rn_stop - entry) if long else (entry - rn_stop)) / R; how[3] = 0
            else:
                peak = max(peak, hi) if long else min(peak, lo)
                fav = ((peak - entry) if long else (entry - peak)) / R
                if fav >= 1:
                    s = entry + np.floor(fav - 1.0) * R if long else entry - np.floor(fav - 1.0) * R
                    rn_stop = max(rn_stop, s) if long else min(rn_stop, s)
        if res[0] == res[0] and res[1] == res[1] and res[2] == res[2] and res[3] == res[3]:
            break
    for k in range(4):
        if res[k] != res[k]:
            res[k] = ((c[end - 1] - entry) if long else (entry - c[end - 1])) / R; how[k] = 2
    return res, how


def daily_zones(h1, d1):
    """{day close time: [(lo, hi), ...]} from the last 30 days of 1H bars up to that close."""
    ct1 = h1["close_t"].to_numpy(); c1 = h1["c"].to_numpy(); v1 = h1["v"].to_numpy()
    dct = d1["close_t"].to_numpy(); datr = E.wilder_atr(d1)
    out = {}
    for k in range(30, len(dct)):
        a = datr[k]
        if not a > 0:
            continue
        m = (ct1 > dct[k] - 30 * 86400 * 10**6) & (ct1 <= dct[k])
        px, vol = c1[m], v1[m]
        if len(px) < 200:
            continue
        b = 0.25 * a
        lo0 = px.min(); idx = ((px - lo0) // b).astype(np.int64)
        hist = np.bincount(idx, weights=vol)
        thr = np.quantile(hist[hist > 0], 0.8)
        hot = hist >= thr
        zones = []; i = 0
        while i < len(hot):
            if hot[i]:
                j = i
                while j + 1 < len(hot) and hot[j + 1]:
                    j += 1
                zones.append((lo0 + i * b, lo0 + (j + 1) * b)); i = j + 1
            else:
                i += 1
        out[int(dct[k])] = zones
    return out


def scan(sym):
    m1 = E.load_1m(sym)
    t, o, h, l, c = (m1[x].to_numpy() for x in ("t", "o", "h", "l", "c"))
    h1 = E.resample(m1, 60); a1 = E.wilder_atr(h1); ct1 = h1["close_t"].to_numpy()
    d1 = E.resample(m1, 1440); e50 = E.ema(d1["c"].to_numpy(), 50); dct = d1["close_t"].to_numpy(); dside = np.sign(d1["c"].to_numpy() - e50)
    b15 = E.resample(m1, 15); c15, t15 = b15["c"].to_numpy(), b15["close_t"].to_numpy()
    tr4 = trend_state_4h(m1)
    zones = daily_zones(h1, d1)
    days = sorted(zones)
    start_us = int(np.datetime64(E.START, "us").astype(np.int64))
    rows = []
    for di in range(len(days) - 1):
        d0, d1_ = days[di], days[di + 1]
        if d0 < start_us:
            continue
        i0, i1 = np.searchsorted(t, d0, side="left"), np.searchsorted(t, d1_, side="left")
        if i1 - i0 < 60:
            continue
        ka = np.searchsorted(ct1, d0, side="right") - 1
        atr1 = a1[ka] if ka >= 0 else np.nan
        kd = np.searchsorted(dct, d0, side="right") - 1
        for zlo, zhi in zones[d0]:
            for trend_name in ("TREND4H", "D1"):
                for side in (1, -1):
                    L = side > 0
                    seg_h, seg_l = h[i0:i1], l[i0:i1]
                    # leave ≥ 2·ATR1H away on the trend side, then touch the near edge
                    away = (seg_l > zhi + 2 * atr1) if L else (seg_h < zlo - 2 * atr1)
                    if not away.any():
                        continue
                    first_away = np.argmax(away)
                    touch = (seg_l[first_away:] <= zhi) if L else (seg_h[first_away:] >= zlo)
                    if not touch.any():
                        continue
                    it = i0 + first_away + np.argmax(touch)
                    st_tr = (tr4[it] == side) if trend_name == "TREND4H" else (dside[kd] == side if kd >= 0 else False)
                    if not st_tr:
                        continue
                    ext = h[i0 + first_away:it].max() if L else l[i0 + first_away:it].min()
                    stop = zlo - 0.5 * atr1 if L else zhi + 0.5 * atr1
                    near = zhi if L else zlo; mid = (zlo + zhi) / 2; far = zlo if L else zhi
                    win_end = min(len(t), it + 240)
                    for entry_name in ("LIMIT1", "LADDER3", "CONFIRM15"):
                        if entry_name == "CONFIRM15":
                            q0 = np.searchsorted(t15, t[it], side="right"); q1 = np.searchsorted(t15, t[win_end - 1], side="left")
                            fill = None
                            for q in range(q0, q1):
                                ii = np.searchsorted(t, t15[q], side="left")
                                if ((l[it:ii].min() <= stop) if L else (h[it:ii].max() >= stop)):
                                    break
                                if (c15[q] > near) if L else (c15[q] < near):
                                    fill = (ii, o[ii] * (1 + SLIP) if L else o[ii] * (1 - SLIP), E.TAKER + SLIP); break
                            if fill is None:
                                continue
                            s0, entry, ecost = fill
                        else:
                            legs = [near] if entry_name == "LIMIT1" else [near, mid, far]
                            w = [1.0] if entry_name == "LIMIT1" else [0.5, 0.25, 0.25]
                            filled = []; s0 = it; dead = False
                            for b in range(it, win_end):
                                for k, px in enumerate(legs):
                                    if k not in [f[0] for f in filled]:
                                        thr = px * (1 - 0.0001) if L else px * (1 + 0.0001)
                                        if (l[b] <= thr) if L else (h[b] >= thr):
                                            filled.append((k, px)); s0 = b
                                if (l[b] <= stop) if L else (h[b] >= stop):
                                    dead = bool(filled); break
                                if len(filled) == len(legs):
                                    break
                            if not filled:
                                continue
                            fw = sum(w[k] for k, _ in filled)
                            entry = sum(px * w[k] for k, px in filled) / fw; ecost = E.MAKER
                            if dead:
                                R = (entry - stop) if L else (stop - entry)
                                cost = (ecost + E.TAKER + SLIP) * entry / R
                                for xn in ("tp2", "tp3", "extreme", "runner"):
                                    rows.append((sym, trend_name, entry_name, xn, int(t[it]), int(t[s0]), bool(L), float(-1 - cost)))
                                continue
                        R = (entry - stop) if L else (stop - entry)
                        if R <= 0:
                            continue
                        res, how = exits(h, l, c, s0 + 1, entry, L, stop, ext, s0 + 7 * 1440)
                        for k, xn in enumerate(("tp2", "tp3", "extreme", "runner")):
                            if xn == "extreme" and ((ext - entry) if L else (entry - ext)) < R:
                                continue
                            xc = E.MAKER if how[k] == 1 else E.TAKER + SLIP
                            rows.append((sym, trend_name, entry_name, xn, int(t[it]), int(t[s0]), bool(L),
                                         float(res[k] - (ecost + xc) * entry / R)))
    return pl.DataFrame(rows, schema=["sym", "trend", "entry", "exit", "t", "t_fill", "long", "net"], orient="row")


def main():
    df = pl.concat([scan(s) for s in E.SYMBOLS])
    split = int(np.datetime64(E.SPLIT, "us").astype(np.int64))
    df = df.with_columns(window=pl.when(pl.col("t") < split).then(pl.lit("disc")).otherwise(pl.lit("val")),
                         hr=pl.col("t") // 3_600_000_000)
    df.write_parquet(os.path.join(E.OUT, f"vp_pullback{E.TAG}.parquet"))
    d = df.unique(subset=["sym", "trend", "entry", "exit", "hr"], keep="first")  # one per symbol-hour (overlapping zones)
    keys = ["trend", "entry", "exit"]
    g = d.group_by(keys + ["window"]).agg(n=pl.len(), win=(pl.col("net") > 0).mean(), e=pl.col("net").mean(),
                                          t=pl.col("net").mean() / (pl.col("net").std() / pl.len().sqrt()))
    w = g.pivot(on="window", index=keys, values=["n", "win", "e", "t"]).sort(keys)
    pl.Config.set_tbl_rows(40); pl.Config.set_tbl_width_chars(220); pl.Config.set_float_precision(3)
    print(w)
    print("cells positive in both:", w.filter((pl.col("e_disc") > 0) & (pl.col("e_val") > 0)).height, "/", w.height)


if __name__ == "__main__":
    main()
