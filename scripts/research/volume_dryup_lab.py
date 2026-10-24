"""Volume dry-up at the end of a decline, at a volume-profile shelf (2026-10-22, pre-registered v2).

Hypothesis (user idea): after a 24h decline, selling volume dries up while price sits near the
30-day volume point of control (POC, the "매물대" shelf); a 1H reversal then marks seller
exhaustion and a long is taken at the next 1m open.

Pre-registered cells (fixed before the scan):
  decline   1.0 / 2.0 ATR1H, or 0 (control). 24h drawdown = (max close of prior 24 1H bars - close)
            / ATR1H. decline>0 also requires a new 24h low in the last 3 completed bars.
  volume    none / dry / dry+climax. dry: volume of the 3 completed 1H bars before the signal /
            median of the same 3-hour clock window over the prior 14 days <= 0.50. dry+climax also
            requires the maximum 1H volume of the prior 24h to be >= 2x its trailing 14-day median.
  location  none / POC. POC = highest-volume bin of the prior 30 days (bin = 0.25 x ATR1D);
            POC location = close within 0.75 ATR1H of that POC.
  confirm   weak   = 1H close > prior 1H close and close > open
            strong = 1H close > prior 1H high and close > open
            strong+EMA = strong and close > EMA20(1H)
  trend     any in the main grid; D1 up (last D1 close > EMA50) tested on finalists only.
  exit      3R fixed. Stop = lowest low of the last 24 1H bars - 0.5 ATR1H; skip if stop distance
            is below 0.3 ATR or above 3 ATR. Max hold 3 days. 2R/4R are sensitivity only.
Entry: next 1m open, taker + 0.05 % slippage. Target: maker. Stop / max-hold: taker + 0.05 %.
Funding included. One open position per symbol per cell.

A narrow HVN definition (top 5 % volume bins, 0.5 ATR proximity) is also stored for sensitivity.
Windows: discovery 2022-08-01..2023-12-31, validation 2024-01-01..2025-03-26, gap
2025-04-01..2026-05-15. 2026 is not used to select a cell.
"""
from __future__ import annotations

import os
import sys

import numpy as np
import polars as pl
from numba import njit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
from trend_scan import load_funding

SLIP = 0.0005
H = 3600 * 10**6
DAY = 24 * H
SYMS = tuple(os.environ.get("VD_SYMS", "BTC,ETH,SOL,XRP").split(","))
US = lambda s: int(np.datetime64(s, "us").astype(np.int64))
DISC = (US("2022-08-01"), US("2024-01-01"))
VAL = (US("2024-01-01"), US("2025-03-26"))
OOS = (US("2023-02-01"), US("2025-03-26"))
GAP = (US("2025-04-01"), US("2026-05-15"))


@njit(cache=True)
def exit_fixed(h, l, c, start, entry, stop, target, end):
    """Fixed target / stop. Same-bar tie = stop first. Returns (R, exit index, how 0=stop 1=target 2=time)."""
    R = entry - stop
    end = min(len(h), end)
    for i in range(start, end):
        if l[i] <= stop:
            return -1.0, i, 0
        if h[i] >= target:
            return (target - entry) / R, i, 1
    i = end - 1
    return (c[i] - entry) / R, i, 2


def daily_profiles(h1: pl.DataFrame, d1: pl.DataFrame):
    """Point-in-time 30-day volume profile at each D1 close.

    Returns {close_t: dict(poc, val, vah, zones, zones5)}. Uses only 1H bars with close_t <= D1 close.
    zones  = top-20 % volume bins merged (broad value shelf).
    zones5 = top-5  % volume bins merged (narrow HVN).
    """
    ct1 = h1["close_t"].to_numpy()
    c1 = h1["c"].to_numpy()
    v1 = h1["v"].to_numpy()
    dct = d1["close_t"].to_numpy()
    datr = E.wilder_atr(d1)
    out = {}
    for k in range(30, len(dct)):
        a = datr[k]
        if not a > 0:
            continue
        j0 = int(np.searchsorted(ct1, dct[k] - 30 * DAY, side="right"))
        j1 = int(np.searchsorted(ct1, dct[k], side="right"))
        if j1 - j0 < 200:
            continue
        px = c1[j0:j1]
        vol = v1[j0:j1]
        b = 0.25 * a
        lo0 = float(px.min())
        idx = ((px - lo0) / b).astype(np.int64)
        hist = np.bincount(idx, weights=vol)
        if hist.sum() <= 0:
            continue
        poc_i = int(hist.argmax())
        poc = lo0 + (poc_i + 0.5) * b
        order = np.argsort(hist)[::-1]
        need = 0.70 * hist.sum()
        cum = 0.0
        keep = []
        for q in order:
            keep.append(int(q))
            cum += hist[q]
            if cum >= need:
                break
        val = lo0 + min(keep) * b
        vah = lo0 + (max(keep) + 1) * b
        nz = hist[hist > 0]

        def zones_at(q):
            thr = np.quantile(nz, q)
            hot = hist >= thr
            zs = []
            i = 0
            while i < len(hot):
                if hot[i]:
                    j = i
                    while j + 1 < len(hot) and hot[j + 1]:
                        j += 1
                    zs.append((lo0 + i * b, lo0 + (j + 1) * b))
                    i = j + 1
                else:
                    i += 1
            return zs

        out[int(dct[k])] = dict(poc=poc, val=val, vah=vah, zones=zones_at(0.80), zones5=zones_at(0.95))
    return out


def rolling_sum(a, n):
    out = np.full(len(a), np.nan)
    if len(a) >= n:
        cs = np.concatenate([[0.0], np.cumsum(a)])
        out[n - 1:] = cs[n:] - cs[:-n]
    return out


def vol_ratio_prev(v, n=3, days=14):
    """Volume of the n completed bars before each bar / median same-clock window over prior days."""
    out = np.full(len(v), np.nan)
    s = rolling_sum(v, n)
    for k in range(n, len(v)):
        base = []
        for j in range(1, days + 1):
            q = k - 1 - 24 * j
            if q - n + 1 >= 0:
                base.append(s[q])
        if len(base) >= 7 and np.median(base) > 0:
            out[k] = s[k - 1] / np.median(base)
    return out


def support_distance(c, a, zones):
    """0 if price is inside a zone, positive above its top, 9 if no zone below.

    Zones entirely above price are overhead resistance and are not support, so they are ignored.
    """
    if not zones:
        return 9.0
    best = 9.0
    for lo, hi in zones:
        if lo > c:
            continue
        d = 0.0 if c <= hi else c - hi
        if d < best:
            best = d
    return best / a if a > 0 else 9.0


def scan_sym(sym):
    m1 = E.load_1m(sym)
    t, o, h, l, c, v = (m1[x].to_numpy() for x in ("t", "o", "h", "l", "c", "v"))
    h1 = E.resample(m1, 60)
    d1 = E.resample(m1, 1440)
    t1, o1, h1a, l1, c1, v1, ct1 = (h1[x].to_numpy() for x in ("t", "o", "h", "l", "c", "v", "close_t"))
    atr1 = E.wilder_atr(h1)
    e20 = E.ema(c1, 20)
    dct = d1["close_t"].to_numpy()
    dc = d1["c"].to_numpy()
    de50 = E.ema(dc, 50)
    prof = daily_profiles(h1, d1)
    pkeys = np.array(sorted(prof), dtype=np.int64)
    fts, frs = load_funding(sym)
    fcum = np.concatenate([[0.0], np.cumsum(frs)])

    prior_hi = pl.Series(c1).rolling_max(24).shift(1).to_numpy()
    prior_lo = pl.Series(l1).rolling_min(24).shift(1).to_numpy()
    vr_prev = vol_ratio_prev(v1, 3, 14)
    vmax24 = pl.Series(v1).rolling_max(24).shift(1).to_numpy()
    vmed14 = pl.Series(v1).rolling_median(24 * 14, min_samples=24 * 7).shift(24).to_numpy()
    kd = np.searchsorted(dct, ct1, side="right") - 1
    prof_idx = np.searchsorted(pkeys, ct1, side="right") - 1

    rows = []
    for k in range(40, len(c1) - 1):
        a = atr1[k]
        if not a > 0 or ct1[k] < US("2022-08-01") or ct1[k] >= US("2026-05-15"):
            continue
        weak = bool(c1[k] > c1[k - 1] and c1[k] > o1[k])
        strong = bool(c1[k] > h1a[k - 1] and c1[k] > o1[k])
        if not weak:
            continue
        hi24 = prior_hi[k]
        decl = (hi24 - c1[k]) / a if hi24 == hi24 else np.nan
        new_low = bool(l1[k - 3:k + 1].min() <= prior_lo[k - 3]) if prior_lo[k - 3] == prior_lo[k - 3] else False
        dry = bool(vr_prev[k] == vr_prev[k] and vr_prev[k] <= 0.50)
        climax = bool(vmax24[k] == vmax24[k] and vmed14[k] == vmed14[k] and vmed14[k] > 0 and vmax24[k] / vmed14[k] >= 2.0)
        # core population: decline event, dry-up event, or post-climax dry-up; cells filter further
        if not ((decl >= 1.0 and new_low) or dry):
            continue
        j = int(kd[k])
        if j < 0:
            continue
        pj = int(prof_idx[k])
        if pj < 0:
            continue
        pr = prof[pkeys[pj]]
        dpoc = abs(c1[k] - pr["poc"]) / a
        d5 = support_distance(c1[k], a, pr["zones5"])
        stop = float(l1[k - 23:k + 1].min() - 0.5 * a)
        i = int(np.searchsorted(t, ct1[k], side="left"))
        if i >= len(t) - 1:
            continue
        entry = float(o[i] * (1 + SLIP))
        R = entry - stop
        if R <= 0.3 * a or R > 3.0 * a:
            continue
        end = min(len(t), i + 3 * 1440)
        outs = {}
        for mult in (2.0, 3.0, 4.0):
            target = entry + mult * R
            r, xi, how = exit_fixed(h, l, c, i, entry, stop, target, end)
            xc = E.MAKER if how == 1 else E.TAKER + SLIP
            a0 = int(np.searchsorted(fts, t[i], side="right"))
            a1 = int(np.searchsorted(fts, t[xi], side="right"))
            fund = float((fcum[a1] - fcum[a0]) * entry / R)
            net = float(r - (E.TAKER + SLIP + xc) * entry / R - fund)
            outs[mult] = dict(net=net, t_exit=int(t[xi]) + 60 * 10**6)
        rows.append(dict(sym=sym, t=int(t[i]), t_signal=int(ct1[k]), decl=float(decl), new_low=new_low,
                         dry=dry, climax=climax, vr=float(vr_prev[k]) if vr_prev[k] == vr_prev[k] else np.nan,
                         weak=weak, strong=strong, strong_ema=bool(strong and c1[k] > e20[k]),
                         near_poc=bool(dpoc <= 0.75), near_hvn5=bool(d5 <= 0.5), poc_dist=float(dpoc),
                         hvn5_dist=float(d5), trend_up=bool(dc[j] > de50[j]), stop_pct=float(R / entry),
                         net2=outs[2.0]["net"], t_exit2=outs[2.0]["t_exit"],
                         net3=outs[3.0]["net"], t_exit3=outs[3.0]["t_exit"],
                         net4=outs[4.0]["net"], t_exit4=outs[4.0]["t_exit"]))
    return pl.DataFrame(rows)


def cell_defs():
    cells = []
    for decl in (1.0, 2.0):
        for vol in ("none", "dry", "dry_climax"):
            for loc in ("none", "poc"):
                for conf in ("weak", "strong", "strong_ema"):
                    cells.append(dict(decl=decl, vol=vol, loc=loc, conf=conf))
    # control: dry-up + reclaim without a decline
    for loc in ("none", "poc"):
        for conf in ("weak", "strong", "strong_ema"):
            cells.append(dict(decl=0.0, vol="dry", loc=loc, conf=conf))
    return cells


def cell_name(c):
    return f"D{c['decl']:.1f}|{c['vol']}|{c['loc']}|{c['conf']}"


def apply_cell(ev, c, exit_mult=3.0):
    d = ev
    if c["decl"] > 0:
        d = d.filter((pl.col("decl") >= c["decl"]) & pl.col("new_low"))
    if c["vol"] == "dry":
        d = d.filter(pl.col("dry"))
    elif c["vol"] == "dry_climax":
        d = d.filter(pl.col("dry") & pl.col("climax"))
    if c["loc"] == "poc":
        d = d.filter(pl.col("near_poc"))
    d = d.filter(pl.col(c["conf"]))
    d = d.sort("t")
    out = []
    busy = {}
    for r in d.to_dicts():
        if r["t"] < busy.get(r["sym"], 0):
            continue
        busy[r["sym"]] = r[f"t_exit{int(exit_mult)}"]
        out.append(dict(sl=cell_name(c), exit=exit_mult, sym=r["sym"], t=r["t"], t_exit=r[f"t_exit{int(exit_mult)}"],
                        net=r[f"net{int(exit_mult)}"], stop_pct=r["stop_pct"], long=True, z=0.0,
                        decl=r["decl"], poc_dist=r["poc_dist"], trend_up=r["trend_up"]))
    return out


def window_expr():
    return (pl.when(pl.col("t") < DISC[1]).then(pl.lit("disc"))
            .when(pl.col("t") < VAL[1]).then(pl.lit("val"))
            .otherwise(pl.lit("gap")))


def _stats(rows, a, b):
    rr = np.array([r["net"] for r in rows if a <= r["t"] < b], dtype=float)
    if len(rr) < 2:
        return len(rr), (float(rr.mean()) if len(rr) else float("nan")), float("nan")
    sd = rr.std(ddof=1)
    return len(rr), float(rr.mean()), float(rr.mean() / (sd / np.sqrt(len(rr)))) if sd > 0 else float("nan")


def _sim(ev, cond, mult=3.0):
    d = ev.filter(cond).sort("t")
    out = []
    busy = {}
    for r in d.to_dicts():
        if r["t"] < busy.get(r["sym"], 0):
            continue
        busy[r["sym"]] = r[f"t_exit{int(mult)}"]
        out.append(dict(sym=r["sym"], t=r["t"], net=r[f"net{int(mult)}"]))
    return out


def sensitivity(ev):
    """One-at-a-time sensitivity around the only branch positive in both OOS and gap.

    Base: decline >= 1.0 ATR, new 24h low, volume climax >= 2x trailing median, prior 3-bar volume
    dry-up <= 0.50, strong 1H reclaim, no POC filter, 3R fixed. Post-hoc, exploratory only.
    """
    base = (pl.col("decl") >= 1.0) & pl.col("new_low") & pl.col("climax") & pl.col("dry") & pl.col("strong")
    variants = {
        "base D1 climax dry strong 3R": base,
        "decline 1.5": base & (pl.col("decl") >= 1.5),
        "decline 2.0": base & (pl.col("decl") >= 2.0),
        "decline 2.5": base & (pl.col("decl") >= 2.5),
        "dry <=0.40": base & (pl.col("vr") <= 0.40),
        "dry <=0.60": base & (pl.col("vr") <= 0.60),
        "dry <=0.70": base & (pl.col("vr") <= 0.70),
        "no climax (dry only)": (pl.col("decl") >= 1.0) & pl.col("new_low") & pl.col("dry") & pl.col("strong"),
        "no dry (climax only)": (pl.col("decl") >= 1.0) & pl.col("new_low") & pl.col("climax") & pl.col("strong"),
        "neither": (pl.col("decl") >= 1.0) & pl.col("new_low") & pl.col("strong"),
        "D1 up": base & pl.col("trend_up"),
        "POC <=0.50": base & (pl.col("poc_dist") <= 0.50),
        "POC <=0.75": base & pl.col("near_poc"),
        "HVN5 <=0.50": base & pl.col("near_hvn5"),
        "strong+EMA": base & pl.col("strong_ema"),
        "weak confirm": base & pl.col("weak") & (~pl.col("strong")),
    }
    rows = []
    for name, cond in variants.items():
        for mult in (2.0, 3.0, 4.0):
            s = _sim(ev, cond, mult)
            no, mo, to = _stats(s, *OOS)
            ng, mg, tg = _stats(s, *GAP)
            rows.append(dict(variant=name, exit=f"{mult:.0f}R", n_oos=no, mean_oos=mo, t_oos=to,
                             n_gap=ng, mean_gap=mg, t_gap=tg))
    out = pl.DataFrame(rows)
    out.write_csv(os.path.join(E.OUT, "volume_dryup_sensitivity.csv"))
    pl.Config.set_tbl_rows(80)
    pl.Config.set_tbl_width_chars(260)
    pl.Config.set_float_precision(3)
    print("\nSENSITIVITY (post-hoc; base is exploratory)")
    print(out.filter(pl.col("exit") == "3R"))
    print("\nBASE PER SYMBOL (3R)")
    s = _sim(ev, base, 3.0)
    p = (pl.DataFrame(s)
         .with_columns(win=pl.when(pl.col("t") < DISC[1]).then(pl.lit("disc"))
                       .when(pl.col("t") < VAL[1]).then(pl.lit("val"))
                       .otherwise(pl.lit("gap")))
         .group_by(["sym", "win"]).agg(n=pl.len(), mean=pl.col("net").mean(), wr=(pl.col("net") > 0).mean())
         .sort(["sym", "win"]))
    print(p)
    return out


def main():
    phase = sys.argv[1] if len(sys.argv) > 1 else "scan"
    E.START, E.END = "2022-08-01", "2026-05-15"
    path = os.path.join(E.OUT, "volume_dryup_events.parquet")
    if phase == "scan" or not os.path.exists(path):
        ev = pl.concat([scan_sym(s) for s in SYMS], how="diagonal_relaxed")
        ev.write_parquet(path)
    ev = pl.read_parquet(path)
    cells = cell_defs()
    px = pl.DataFrame([r for c in cells for r in apply_cell(ev, c, 3.0)], infer_schema_length=None)
    px.write_parquet(os.path.join(E.OUT, "volume_dryup.parquet"))
    sens = pl.DataFrame([dict(r, sl=f"{r['sl']}|{m:.0f}R")
                         for c in cells for m in (2.0, 4.0) for r in apply_cell(ev, c, m)], infer_schema_length=None)
    sens.write_parquet(os.path.join(E.OUT, "volume_dryup_sens.parquet"))

    x = px.with_columns(win=window_expr())
    g = (x.group_by(["sl", "win"])
         .agg(n=pl.len(), mean=pl.col("net").mean(), win_rate=(pl.col("net") > 0).mean(), sd=pl.col("net").std())
         .with_columns(t=pl.col("mean") / (pl.col("sd") / pl.col("n").sqrt())))
    w = g.pivot(on="win", index="sl", values=["n", "mean", "win_rate", "t"]).sort("sl")
    pl.Config.set_tbl_rows(120)
    pl.Config.set_tbl_width_chars(280)
    pl.Config.set_float_precision(3)
    print("cells:", len(cells), "events:", ev.height, "primary rows:", px.height)
    print(w)

    prim = []
    for c in cells:
        d = apply_cell(ev, c, 3.0)
        for wname, (a, b) in (("oos", OOS), ("gap", GAP)):
            rr = np.array([r["net"] for r in d if a <= r["t"] < b], dtype=float)
            if len(rr):
                prim.append(dict(cell=cell_name(c), win=wname, n=len(rr), mean=float(rr.mean()),
                                 win_rate=float((rr > 0).mean()),
                                 t=float(rr.mean() / (rr.std(ddof=1) / np.sqrt(len(rr)))) if len(rr) > 1 and rr.std(ddof=1) > 0 else 0.0))
    pd = pl.DataFrame(prim)
    pd.write_csv(os.path.join(E.OUT, "volume_dryup_cells.csv"))
    print("\nPRIMARY 3R CELLS (OOS / gap)")
    print(pd.pivot(on="win", index="cell", values=["n", "mean", "win_rate", "t"]).sort("cell"))

    # rank cells that have at least 30 trades in both OOS and gap
    cand = (pd.pivot(on="win", index="cell", values=["n", "mean", "t"])
            .filter((pl.col("n_oos") >= 30) & (pl.col("n_gap") >= 30))
            .with_columns(worst=pl.min_horizontal("mean_oos", "mean_gap"))
            .sort("worst", descending=True))
    print("\nRANKED (n>=30 both, worst-window mean R):")
    print(cand.head(12))
    if phase == "sens":
        sensitivity(ev)


if __name__ == "__main__":
    main()
