"""하락 장세 지지 반등 탐색 (정민님 2026-10-28 "하락 지지반등 어떻게 해서든 찾아내라").
사전 등록 = pipeline/results/session_20261028_zone3_presplit_engine.md §16.

Events: in a v5 DOWN regime (D1 close < EMA50 and 4H trend_dir = -1), the first 1m touch of the nearest major support
zone's top (v2 bounded zones) after a 15m close 0.25 ATR1H .. 1 ATR4H above it; one per zone per 24h per symbol.
Entries E1 limit at the zone top · E2 sweep below the zone then a 15m close back above it · E3 15m change of character.
Exits X1 first major resistance · X2 1.5R · X3 half at 1R + breakeven, rest X1 · X4 4H EMA20; stops and time stops.
Filters F1..F7 at the touch (closed bars only), singles and pairs. 3 x 4 x 29 = 348 combinations.
Discovery 2022-01-01..2023-11-30 (n >= 60, mean R > 0, t >= 2) -> validation 2024-01-01..2025-09-11 + 2026-05-15..10-27
pooled (n >= 30, mean > 0, t >= 1.65) = found.

Usage (repo root):  python/.venv/Scripts/python.exe -X utf8 scripts/research/down_bounce.py
"""
from __future__ import annotations

import itertools
import math
import os
import sys
import time

import numpy as np
import polars as pl
from numba import njit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import zone3v5 as Z5  # noqa: E402

Z2, Z3, E, V, Zs = Z5.Z2, Z5.Z3, Z5.E, Z5.V, Z5.Z3.Z
SYMS = Z3.SYMS
H, DAY, MIN = Z3.H, Z3.DAY, Z3.MIN
US = lambda d: int(np.datetime64(d, "us").astype(np.int64))  # noqa: E731
DISC = (US("2022-01-01"), US("2023-12-01"))
VALS = [(US("2024-01-01"), US("2025-09-11")), (US("2026-05-15"), US("2026-10-27"))]
TAKER, MAKER, THROUGH = Z3.TAKER, Z3.MAKER, Z3.THROUGH
APPROACH_MIN_ATR1, APPROACH_MAX_ATR4 = 0.25, 1.0
E1_STOP_ATR1, E2_SWEEP_ATR1, PAD_ATR1 = 0.5, 0.1, 0.25
WAIT_H = 24
COST_MAX_R = 0.25          # entry + stop-exit cost above this fraction of R -> no trade (Arm A max_entry_cost_r idea)  # unverified initial
OUT = os.path.join(Z3.OUT, "down_bounce")


# ----------------------------------------------------------------------------- exit walk (numba)
@njit(cache=True)
def walk(o, h, l, c, j0, e, s, tgt, half, nmax, entry_fee):
    """R (costs included) of a long from minute j0 at price e, stop s, target tgt, time limit nmax minutes.
    half: take 50 % at e + 1R and move the stop to e, the rest to tgt. Stop is checked before the target."""
    r = e - s
    if not (r > 0):
        return np.nan
    pos = 1.0
    acc = -entry_fee * e
    stop = s
    took = False
    n = len(o)
    end = min(j0 + nmax, n)
    for j in range(j0, end):
        if l[j] <= stop:
            x = min(stop, o[j]) if j > j0 else stop
            acc += pos * (x - e) - TAKER_ * x * pos
            return acc / r
        if half and not took and h[j] >= (e + r) * (1 + THROUGH_):
            acc += 0.5 * r - MAKER_ * (e + r) * 0.5
            pos = 0.5
            stop = max(stop, e)
            took = True
        if h[j] >= tgt * (1 + THROUGH_):
            acc += pos * (tgt - e) - MAKER_ * tgt * pos
            return acc / r
    x = c[end - 1]
    acc += pos * (x - e) - TAKER_ * x * pos
    return acc / r


TAKER_, MAKER_, THROUGH_ = TAKER, MAKER, THROUGH


# ----------------------------------------------------------------------------- per symbol
def p15_panel(m: dict) -> tuple[dict, tuple]:
    df = pl.DataFrame({"t": m["t"], "o": m["o"], "h": m["h"], "l": m["l"], "c": m["c"]})
    b = (df.with_columns(bt=pl.col("t") // (15 * MIN) * (15 * MIN))
         .group_by("bt", maintain_order=True).agg(pl.col("o").first(), pl.col("h").max(), pl.col("l").min(), pl.col("c").last())
         .with_columns(close_t=pl.col("bt") + 15 * MIN))
    p = {"close_t": b["close_t"].to_numpy(), "h": b["h"].to_numpy(), "l": b["l"].to_numpy(), "c": b["c"].to_numpy(),
         "atr": E.wilder_atr(b)}
    return p, V.swing_index(p, V.SWING_K["15m"])


def events_of(sym: str, f: dict, t_lo: int, t_hi: int) -> pl.DataFrame:
    m = f["m1"]
    t, o, h, l, c = m["t"], m["o"], m["h"], m["l"], m["c"]
    g = f["bars15"]["close_t"].to_numpy().astype(np.int64)
    px = f["bars15"]["c"].to_numpy()
    a1 = E.asof(g, f["ts"], f["a1"])
    a4 = E.asof(g, f["p4h"]["close_t"], f["p4h"]["atr"])
    zz = Z3.zones_at(g, px, a4, *f["lv"], Z3.LIFE_MAX_US, Z3.MERGE_ATR4, Z3.MAJOR, Z3.SCAN_ATR4, True)
    slo, shi, sw, rlo = zz[:, 4], zz[:, 5], zz[:, 6], zz[:, 0]
    reg = Z5.regime(f, g)
    thickq = (pl.Series(sw).fill_nan(None).forward_fill()
              .rolling_quantile(0.8, window_size=90 * 96, min_samples=96 * 7).to_numpy())
    gmin = np.searchsorted(t, g, side="left")
    cand = np.flatnonzero((reg == -1) & np.isfinite(shi) & (px - shi >= APPROACH_MIN_ATR1 * a1) & (px - shi <= APPROACH_MAX_ATR4 * a4)
                          & (g >= t_lo) & (g < t_hi) & (a1 > 0))
    p15, sw15 = p15_panel(m)
    ema20_4h = V.ema(f["p4h"]["c"], 20)
    rows, recent = [], []
    for k in cand:
        if k + 1 >= len(g):
            break
        a_, b_ = gmin[k], gmin[k + 1]
        if a_ >= b_ or b_ > len(t):
            continue
        hit = np.flatnonzero(l[a_:b_] <= shi[k] * (1 - THROUGH))
        if not len(hit):
            continue
        it = a_ + int(hit[0])
        recent = [(tt, z) for tt, z in recent if t[it] - tt < WAIT_H * H]
        if any(abs(z - shi[k]) <= Z2.DUP_ATR1 * a1[k] for _, z in recent):
            continue
        recent.append((t[it], shi[k]))
        rows.append(dict(sym=sym, g=int(k), it=int(it), t=int(t[it]), shi=float(shi[k]), slo=float(slo[k]), a1=float(a1[k]),
                         a4=float(a4[k]), thick=float(sw[k] >= thickq[k]) if np.isfinite(thickq[k]) else 0.0))
    if not rows:
        return pl.DataFrame()
    ev = pl.DataFrame(rows)
    ts = ev["t"].to_numpy()
    # ---- filters at the touch (closed bars only)
    p1, p4 = f["p1h"], f["p4h"]
    n1 = np.searchsorted(p1["close_t"], ts, side="right") - 1
    v1 = p1["v"]
    vmax6 = np.array([v1[max(0, n - 5):n + 1].max() if n >= 0 else np.nan for n in n1])
    vmed7 = np.array([np.median(v1[max(0, n - 167):n + 1]) if n >= 0 else np.nan for n in n1])
    F1 = vmax6 >= 3 * vmed7
    side = np.ones(len(ts))
    F2 = np.nan_to_num(V.divergence_features(p1, f["sw1h"], ts, ev["shi"].to_numpy(), side, "1h")["cvd_divflag_1h"]) == 1.0
    fu_a, fu_v = Zs.load_series(sym, "funding_1m", "funding_rate_e8", "funding_time")
    fp = V.positioning_features(sym, ts, side, fu_a, fu_v)["funding_pct90_side"]
    F3 = np.nan_to_num(fp, nan=1.0) <= -0.3
    oi = p1["oi"]
    with np.errstate(divide="ignore", invalid="ignore"):
        oich = np.array([oi[n] / oi[n - 24] - 1.0 if n >= 24 else np.nan for n in n1])
    F4 = np.nan_to_num(oich, nan=0.0) <= -0.03
    n4 = np.searchsorted(p4["close_t"], ts, side="right") - 1
    F5 = (ema20_4h[n4] - ev["shi"].to_numpy()) / p4["atr"][n4] >= 2.0
    F6 = p4["rsi"][n4] <= 30.0
    F7 = ev["thick"].to_numpy() == 1.0
    ev = ev.with_columns(**{f"F{i}": pl.Series(x.astype(bool)) for i, x in enumerate((F1, F2, F3, F4, F5, F6, F7), start=1)})
    # ---- entries
    ent = {"E1": [], "E2": [], "E3": []}
    for r in ev.iter_rows(named=True):
        it, sh, sl, a1_, a4_ = r["it"], r["shi"], r["slo"], r["a1"], r["a4"]
        ent["E1"].append((it, sh, sl - E1_STOP_ATR1 * a1_, MAKER))
        # E2: sweep below the zone, then a 15m close back above its bottom
        lim = int(np.searchsorted(t, t[it] + WAIT_H * H, side="left"))
        seg_l, seg_h = l[it:lim], h[it:lim]
        sweep = np.flatnonzero(seg_l <= sl - E2_SWEEP_ATR1 * a1_)
        away = np.flatnonzero(seg_h >= sh + a4_)
        e2 = None
        if len(sweep) and (not len(away) or away[0] > sweep[0]):
            ts_ = t[it + sweep[0]]
            q = int(np.searchsorted(p15["close_t"], ts_, side="right"))
            while q < len(p15["close_t"]) and p15["close_t"][q] <= t[it] + WAIT_H * H:
                if p15["c"][q] > sl:
                    j = int(np.searchsorted(t, p15["close_t"][q], side="left"))
                    if j < len(t):
                        lo_ = l[it:j].min()
                        s2 = lo_ - PAD_ATR1 * a1_
                        if 0.3 * a1_ <= o[j] - s2 <= 3.0 * a1_:   # E3's risk bounds (§16 보완: tiny stops made −3.6R gaps)
                            e2 = (j, o[j], s2, TAKER)
                    break
                q += 1
        ent["E2"].append(e2)
        cf = V.confirm15_trade(t, o, h, l, c, p15, sw15, it, int(t[it]), sh, 1, a1_)
        ent["E3"].append((cf[0], cf[1], cf[2], TAKER) if cf is not None else None)
    # ---- exits
    out = []
    tz = f["p4h"]["close_t"]
    for name, lst in ent.items():
        for idx, x in enumerate(lst):
            if x is None:
                continue
            j, e, s, fee = x
            r_ = e - s
            if not (r_ > 0) or j >= len(t):
                continue
            if (fee * e + TAKER * s) / r_ > COST_MAX_R:   # §16 보완 2: round trip > 0.25R -> skip
                continue
            gi = int(np.searchsorted(g, t[j], side="right")) - 1
            res = rlo[gi] if gi >= 0 else np.nan
            t1 = res if np.isfinite(res) and res - e >= 0.5 * r_ else e + 2 * r_
            q4 = int(np.searchsorted(tz, t[j], side="right")) - 1
            em = ema20_4h[q4] if q4 >= 0 else np.nan
            t4 = em if np.isfinite(em) and em - e >= 0.5 * r_ else e + 2 * r_
            R = {"X1": walk(o, h, l, c, j, e, s, t1, False, 48 * 60, fee),
                 "X2": walk(o, h, l, c, j, e, s, e + 1.5 * r_, False, 48 * 60, fee),
                 "X3": walk(o, h, l, c, j, e, s, t1, True, 72 * 60, fee),
                 "X4": walk(o, h, l, c, j, e, s, t4, False, 48 * 60, fee)}
            out.append({"i": idx, "entry": name, **R})
    if not out:
        return pl.DataFrame()
    rr = pl.DataFrame(out).with_columns(pl.col("i").cast(pl.UInt32))
    return ev.with_row_index("i").join(rr, on="i", how="inner")


# ----------------------------------------------------------------------------- search
def stats(r: np.ndarray) -> tuple[int, float, float]:
    n = len(r)
    if n < 3:
        return n, float("nan"), float("nan")
    sd = r.std(ddof=1)
    return n, float(r.mean()), float(r.mean() / sd * math.sqrt(n)) if sd > 0 else float("nan")


def main() -> None:
    os.makedirs(OUT, exist_ok=True)
    gctx = V.global_context()
    t0 = time.time()
    parts = []
    for w, rngs in (("A", [DISC, VALS[0]]), ("B", [VALS[1]])):
        for s in SYMS:
            f = Z3.features(s, w, gctx)
            for lo, hi in rngs:
                ev = events_of(s, f, lo, hi)
                if ev.height:
                    parts.append(ev.with_columns(period=pl.lit("disc" if lo == DISC[0] else "val")))
            print(f"{w} {s} done {time.time() - t0:.0f}s", flush=True)
            del f
    d = pl.concat(parts, how="diagonal")
    d.write_parquet(os.path.join(OUT, "events.parquet"))
    print("사건(진입 성립 기준):", d.group_by(["period", "entry"]).agg(pl.len()).sort(["period", "entry"]).rows())
    fl = [f"F{i}" for i in range(1, 8)]
    combos = [()] + [(x,) for x in fl] + list(itertools.combinations(fl, 2))
    res = []
    for en in ("E1", "E2", "E3"):
        de = d.filter(pl.col("entry") == en)
        for ex in ("X1", "X2", "X3", "X4"):
            for cb in combos:
                m = de
                for x in cb:
                    m = m.filter(pl.col(x))
                rd = m.filter(pl.col("period") == "disc")[ex].drop_nans().to_numpy()
                rv = m.filter(pl.col("period") == "val")[ex].drop_nans().to_numpy()
                nd, md, td = stats(rd)
                nv, mv, tv = stats(rv)
                res.append(dict(entry=en, exit=ex, filt="+".join(cb) or "없음", n_d=nd, r_d=md, t_d=td, n_v=nv, r_v=mv, t_v=tv))
    R = pl.DataFrame(res)
    R.write_parquet(os.path.join(OUT, "combos.parquet"))
    print(f"\n조합 {R.height}개 (N += {R.height})")
    base = R.filter(pl.col("filt") == "없음").sort(["entry", "exit"])
    print("\n필터 없음 기준선(발견 / 검증):")
    for r in base.iter_rows(named=True):
        print(f"  {r['entry']} {r['exit']}: 발견 n {r['n_d']} {r['r_d']:+.3f}R t {r['t_d']:+.2f} · 검증 n {r['n_v']} {r['r_v']:+.3f}R t {r['t_v']:+.2f}")
    cand = R.filter((pl.col("n_d") >= 60) & (pl.col("r_d") > 0) & (pl.col("t_d") >= 2.0)).sort("t_d", descending=True)
    print(f"\n발견 후보(n ≥ 60 · 평균 > 0 · t ≥ 2): {cand.height}개")
    for r in cand.head(25).iter_rows(named=True):
        ok = r["n_v"] >= 30 and r["r_v"] > 0 and r["t_v"] >= 1.65
        print(f"  {r['entry']} {r['exit']} {r['filt']:8s}: 발견 n {r['n_d']} {r['r_d']:+.3f}R t {r['t_d']:+.2f} → 검증 n {r['n_v']} {r['r_v']:+.3f}R t {r['t_v']:+.2f} {'★ 찾음' if ok else ''}")
    found = cand.filter((pl.col("n_v") >= 30) & (pl.col("r_v") > 0) & (pl.col("t_v") >= 1.65))
    print(f"\n검증 통과(사전 기준): {found.height}개 · {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
