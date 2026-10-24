"""Desk multi-TF S/R zones (desk.js mtfZones, 2026-10-22) applied to the strong signals (2026-10-22, 정민님 "지지·저항을
어떻게 산정해야 더 좋은 수익이 나는지 연구하며 다듬어라").
Zones = the desk algorithm ported point-in-time: swing pivots (k=3) whose 10-bar opposite excursion ≥ 0.8·ATR, members within
0.25·ATR form a zone (width 0.2..0.6·ATR), score = Σ min(excursion, 4) + 0.3·members + recency, same-TF spacing 1.2·ATR,
TF order 1D → signal TF with a common 0.8·ATR(signal TF) gap; only pivots confirmed before the signal close are used.
Events = strong-signal entries of signal_mgmt (family stop, TP3), re-simulated from 1m with pre-registered variants:
  stop   — FAM (family rule, as researched) · ZONE (below the nearest support zone ∓ 0.25·ATR, clamped 1..4·ATR)
  target — TP3 · ZONE_TP (just before the next resistance zone if ≥ 1.5R away, else 3R) · RUN (5R when the next resistance is
           beyond 3R or absent, else 3R)
  context — room to the next resistance zone in R (bins), compared with the pivot-based "clear" flag.
Output: sr_zone_study{TAG}.parquet."""
import os, sys
import numpy as np, polars as pl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
from trend_scan import load_funding
from signal_mgmt import manage, SLIP
from sig_portfolio import STRONG

US = lambda d: int(np.datetime64(d, "us").astype(np.int64))
CROSS = ["골든데드크로스|4H|롱"]


def pivots(b, k=3):
    h, l, ct = b["h"].to_numpy(), b["l"].to_numpy(), b["close_t"].to_numpy(); a = E.wilder_atr(b); n = len(h); out = []
    for i in range(k, n - k):
        w0, w1 = max(0, i - 10), min(n - 1, i + 10)
        if h[i] == h[i - k:i + k + 1].max():
            amp = (h[i] - l[w0:w1 + 1].min()) / a[i] if a[i] > 0 else 0
            if amp >= 0.8: out.append((int(ct[min(n - 1, max(i + k, w1))]), float(h[i]), float(amp), i))
        if l[i] == l[i - k:i + k + 1].min():
            amp = (h[w0:w1 + 1].max() - l[i]) / a[i] if a[i] > 0 else 0
            if amp >= 0.8: out.append((int(ct[min(n - 1, max(i + k, w1))]), float(l[i]), float(amp), i))
    # availability = after both the k-bar confirmation and the 10-bar excursion window (no lookahead)
    return np.array(out, dtype=float) if out else np.zeros((0, 4)), a


def zones_at(P, atr_tf, ct, t, look):
    """Zones from pivots available at time t (µs), last `look` bars of that TF."""
    k = np.searchsorted(ct, t, side="right") - 1
    if k < 30 or not atr_tf[k] > 0:
        return [], np.nan
    a = atr_tf[k]; m = (P[:, 0] <= t) & (P[:, 3] >= k - look)
    pv = P[m]
    if not len(pv):
        return [], a
    pv = pv[np.argsort(pv[:, 1])]; cl = []
    for row in pv:
        if cl and row[1] - cl[-1]["hi"] <= 0.25 * a:
            cl[-1]["m"].append(row); cl[-1]["hi"] = row[1]
        else:
            cl.append({"m": [row], "lo": row[1], "hi": row[1]})
    zs = []
    for c in cl:
        mid = (c["lo"] + c["hi"]) / 2; half = min(0.3 * a, max(0.1 * a, (c["hi"] - c["lo"]) / 2)); last = max(r[3] for r in c["m"])
        zs.append(dict(lo=mid - half, hi=mid + half, mid=mid, n=len(c["m"]), score=sum(min(r[2], 4) for r in c["m"]) + 0.3 * len(c["m"]) + last / max(k, 1)))
    keep = []
    for z in sorted(zs, key=lambda z: -z["score"]):
        if all(abs(q["mid"] - z["mid"]) >= 1.2 * a for q in keep):
            keep.append(z)
    return keep, a


def main():
    D = pl.read_parquet(os.path.join(E.OUT, f"signal_mgmt{E.TAG}.parquet"))
    D = D.filter(pl.col("id").is_in(STRONG) & (pl.col("mode") == "TP3") & (((pl.col("id").is_in(CROSS)) & (pl.col("stop") == "ATR2")) | ((~pl.col("id").is_in(CROSS)) & (pl.col("stop") == "BASE"))))
    rows = []
    for sym in E.SYMBOLS:
        ev = D.filter(pl.col("sym") == sym).to_dicts()
        if not ev:
            continue
        m1 = E.load_1m(sym); t, o, h, l, c = (m1[x].to_numpy() for x in ("t", "o", "h", "l", "c"))
        fts, frs = load_funding(sym); fcum = np.concatenate([[0.0], np.cumsum(frs)])
        B = {tf: E.resample(m1, mins) for tf, mins in (("4H", 240), ("1D", 1440))}
        PV = {tf: pivots(b) for tf, b in B.items()}; CT = {tf: B[tf]["close_t"].to_numpy() for tf in B}
        b4 = B["4H"]; bc4, bct4, bl4, bh4 = (b4[x].to_numpy() for x in ("c", "close_t", "l", "h")); a4 = E.wilder_atr(b4); e20 = E.ema(bc4, 20)
        j = np.searchsorted(bct4, t, side="right") - 1; ok = j >= 0
        ctf = np.where(ok, bc4[np.clip(j, 0, None)], np.nan); etf = np.where(ok, e20[np.clip(j, 0, None)], np.nan); atf = np.where(ok, a4[np.clip(j, 0, None)], np.nan)
        bnd = np.zeros(len(t), np.bool_); bnd[np.clip(np.searchsorted(t, bct4, side="left"), 0, len(t) - 1)] = True
        for r in ev:
            tf = r["tf"]; L = bool(r["long"]); s = 1 if L else -1
            i = np.searchsorted(t, r["t_in"], side="left")
            if i >= len(t) - 2:
                continue
            t_sig = r["t"]  # signal close (µs)
            # zones: 1D first, then the signal TF, common gap 0.8·ATR(signal TF)
            zs_all = []; _, a_sig = zones_at(*PV[tf], CT[tf], t_sig, 360 if tf == "4H" else 365)
            for ztf in (["1D", "4H"] if tf == "4H" else ["1D"]):
                zs, _ = zones_at(*PV[ztf], CT[ztf], t_sig, 360 if ztf == "4H" else 365)
                for z in zs:
                    if all(z["hi"] + 0.8 * a_sig < q["lo"] or z["lo"] - 0.8 * a_sig > q["hi"] for q in zs_all):
                        zs_all.append(z)
            entry = o[i] * (1 + SLIP) if L else o[i] * (1 - SLIP)
            a = a_sig
            if not a > 0:
                continue
            R_fam = r["stop_pct"] * entry
            sup = [z for z in zs_all if (z["hi"] < entry if L else z["lo"] > entry)]
            res = [z for z in zs_all if (z["lo"] > entry if L else z["hi"] < entry)]
            nsup = (max(sup, key=lambda z: z["hi"]) if L else min(sup, key=lambda z: z["lo"])) if sup else None
            nres = (min(res, key=lambda z: z["lo"]) if L else max(res, key=lambda z: z["hi"])) if res else None
            for stop_kind in ("FAM", "ZONE"):
                if stop_kind == "FAM":
                    R = R_fam
                else:
                    if nsup is None:
                        continue
                    sp = nsup["lo"] - 0.25 * a if L else nsup["hi"] + 0.25 * a
                    R = min(max((entry - sp) * s, a), 4 * a)
                stop = entry - s * R
                room_R = ((nres["lo"] - entry) * s / R) if nres is not None and L else ((entry - nres["hi"]) / R if nres is not None else 99.0)
                if nres is not None and not L:
                    room_R = (entry - nres["hi"]) / R
                for tk in ("TP3", "ZONE_TP", "RUN"):
                    if tk == "TP3":
                        tg = entry + s * 3 * R
                    elif tk == "ZONE_TP":
                        tg = (nres["lo"] - 0.1 * a if L else nres["hi"] + 0.1 * a) if (nres is not None and room_R >= 1.5) else entry + s * 3 * R
                    else:
                        tg = entry + s * (5 if room_R >= 3 else 3) * R
                    g, x, fee, _ = manage(h, l, c, o, i, entry, L, stop, R, 5, bnd, ctf, etf, atf, i + 60 * 1440, E.MAKER, E.TAKER + SLIP, tg)
                    a0 = np.searchsorted(fts, t[i], side="right"); a1 = np.searchsorted(fts, t[x], side="right")
                    net = g - ((E.TAKER + SLIP) + fee + (fcum[a1] - fcum[a0]) * s) * entry / R
                    rows.append(dict(sym=sym, id=r["id"], tf=tf, long=L, t=int(t[i]), t_exit=int(max(t[x], t[i] + 1)), stop=stop_kind, target=tk,
                                     net=float(net), stop_pct=float(R / entry), room_R=float(min(room_R, 99.0)), clear_pivot=bool(r["room"] / r["r_atr"] >= 3)))
        print(sym, len(rows), flush=True)
    df = pl.DataFrame(rows)
    split = US(E.SPLIT)
    df = df.with_columns(window=pl.lit("2026") if E.TAG else pl.when(pl.col("t") < split).then(pl.lit("앞")).otherwise(pl.lit("뒤")))
    df.write_parquet(os.path.join(E.OUT, f"sr_zone_study{E.TAG}.parquet"))


if __name__ == "__main__":
    main()
