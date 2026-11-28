"""하락 반등 2차 탐색 — 사건 4종 × 상황 × 진입 3 × 손절 2 × 청산 7 (정민님 2026-10-28 "상황에 맞게 다양하게").
사전 등록 = pipeline/results/session_20261028_zone3_presplit_engine.md §17.

Usage (repo root):  python/.venv/Scripts/python.exe -X utf8 scripts/research/down_bounce2.py
"""
from __future__ import annotations

import math
import os
import sys
import time

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import down_bounce as D1  # noqa: E402

Z5, Z3, Z2, E, V, Zs = D1.Z5, D1.Z3, D1.Z2, D1.E, D1.V, D1.Zs
SYMS = Z3.SYMS
H, MIN = Z3.H, Z3.MIN
DISC, VALS = D1.DISC, D1.VALS
TAKER, MAKER, THROUGH = D1.TAKER, D1.MAKER, D1.THROUGH
DEDUP_H = 6
OUT = os.path.join(Z3.OUT, "down_bounce2")
EXITS = ("T05", "T1", "T2", "H4", "H12", "RES", "EMA")


def detect(sym: str, f: dict, t_lo: int, t_hi: int) -> pl.DataFrame:
    m = f["m1"]
    t, o, h, l, c = m["t"], m["o"], m["h"], m["l"], m["c"]
    g = f["bars15"]["close_t"].to_numpy().astype(np.int64)
    px = f["bars15"]["c"].to_numpy()
    a1 = E.asof(g, f["ts"], f["a1"])
    a4 = E.asof(g, f["p4h"]["close_t"], f["p4h"]["atr"])
    zz = Z3.zones_at(g, px, a4, *f["lv"], Z3.LIFE_MAX_US, Z3.MERGE_ATR4, Z3.MAJOR, Z3.SCAN_ATR4, True)
    slo, shi = zz[:, 4], zz[:, 5]
    r1 = Z5.regime(f, g) == -1
    d1 = f["p1d"]
    below = (d1["c"] < V.ema(d1["c"], 50)).astype(float)
    below[:50] = np.nan
    r2 = E.asof(g, d1["close_t"], below) == 1.0
    hi16 = pl.Series(px).rolling_max(16, min_samples=16).to_numpy()
    with np.errstate(invalid="ignore", divide="ignore"):
        speed = (hi16 - px) / a1
    p1 = f["p1h"]
    n1 = np.searchsorted(p1["close_t"], g, side="right") - 1
    v1 = p1["v"]
    vmax3 = pl.Series(v1).rolling_max(3, min_samples=1).to_numpy()
    vmed7 = pl.Series(v1).rolling_median(168, min_samples=24).to_numpy()
    climax = np.where(n1 >= 0, vmax3[np.maximum(n1, 0)] / vmed7[np.maximum(n1, 0)], np.nan)
    rsi1 = np.where(n1 >= 0, p1["rsi"][np.maximum(n1, 0)], np.nan)
    ema4 = E.asof(g, f["p4h"]["close_t"], V.ema(f["p4h"]["c"], 20))
    win = (g >= t_lo) & (g < t_hi) & (a1 > 0) & r2
    gmin = np.searchsorted(t, g, side="left")
    rows = []
    with np.errstate(invalid="ignore"):
        fam_mask = {"C": win & (speed >= 3.0) & (climax >= 3.0), "O": win & (rsi1 <= 25.0), "V": win & (px <= ema4 - 3.0 * a4)}
    for fam, mk in fam_mask.items():
        last = -10**18
        for k in np.flatnonzero(mk):
            if k + 1 >= len(g) or g[k] - last < DEDUP_H * H:
                continue
            it = gmin[k]
            if it >= len(t):
                continue
            last = g[k]
            j0 = max(0, it - 60)
            rows.append(dict(fam=fam, k=int(k), it=int(it), ref=float(l[j0:it].min()), top=np.nan, a1=float(a1[k]), a4=float(a4[k]),
                             r1=bool(r1[k]), speed=float(speed[k])))
    # Z: first touch of the support top after a 15m close above it (approach band as §16)
    zc = np.flatnonzero(win & np.isfinite(shi) & (px - shi >= D1.APPROACH_MIN_ATR1 * a1) & (px - shi <= D1.APPROACH_MAX_ATR4 * a4))
    last = -10**18
    for k in zc:
        if k + 1 >= len(g) or g[k] - last < DEDUP_H * H:
            continue
        a_, b_ = gmin[k], gmin[k + 1]
        if a_ >= b_ or b_ > len(t):
            continue
        hit = np.flatnonzero(l[a_:b_] <= shi[k] * (1 - THROUGH))
        if not len(hit):
            continue
        last = g[k]
        rows.append(dict(fam="Z", k=int(k), it=int(a_ + hit[0]), ref=float(slo[k]), top=float(shi[k]), a1=float(a1[k]), a4=float(a4[k]),
                         r1=bool(r1[k]), speed=float(speed[k])))
    return pl.DataFrame(rows).with_columns(sym=pl.lit(sym)) if rows else pl.DataFrame()


def outcomes(f: dict, ev: pl.DataFrame) -> pl.DataFrame:
    m = f["m1"]
    t, o, h, l, c = m["t"], m["o"], m["h"], m["l"], m["c"]
    g = f["bars15"]["close_t"].to_numpy().astype(np.int64)
    px = f["bars15"]["c"].to_numpy()
    a4g = E.asof(g, f["p4h"]["close_t"], f["p4h"]["atr"])
    zz = Z3.zones_at(g, px, a4g, *f["lv"], Z3.LIFE_MAX_US, Z3.MERGE_ATR4, Z3.MAJOR, Z3.SCAN_ATR4, True)
    rlo = zz[:, 0]
    p15, sw15 = D1.p15_panel(m)
    tz = f["p4h"]["close_t"]
    ema20 = V.ema(f["p4h"]["c"], 20)
    out = []
    for idx, r in enumerate(ev.iter_rows(named=True)):
        it, ref, top, a1 = r["it"], r["ref"], r["top"], r["a1"]
        entries = {}
        if r["fam"] == "Z":
            entries["E1"] = (it, top, ref, MAKER)
        elif it + 1 < len(t):
            entries["E1"] = (it, o[it], ref, TAKER)
        lim = int(np.searchsorted(t, t[it] + D1.WAIT_H * H, side="left"))
        sweep = np.flatnonzero(l[it:lim] <= ref - D1.E2_SWEEP_ATR1 * a1)
        if len(sweep):
            q = int(np.searchsorted(p15["close_t"], t[it + sweep[0]], side="right"))
            while q < len(p15["close_t"]) and p15["close_t"][q] <= t[it] + D1.WAIT_H * H:
                if p15["c"][q] > ref:
                    j = int(np.searchsorted(t, p15["close_t"][q], side="left"))
                    if j < len(t):
                        entries["E2"] = (j, o[j], l[it:j].min(), TAKER)
                    break
                q += 1
        cf = V.confirm15_trade(t, o, h, l, c, p15, sw15, it, int(t[it]), o[it] if r["fam"] != "Z" else top, 1, a1)
        if cf is not None:
            entries["E3"] = (cf[0], cf[1], cf[2] + 0.25 * a1, TAKER)   # ref = its extreme (its stop + pad back)
        for en, (j, e, rf, fee) in entries.items():
            for sn, pad in (("S1", 0.25), ("S2", 1.0)):
                s = rf - pad * a1
                rr = e - s
                if not (rr > 0) or j >= len(t) or (fee * e + TAKER * s) / rr > D1.COST_MAX_R:
                    continue
                gi = int(np.searchsorted(g, t[j], side="right")) - 1
                res = rlo[gi] if gi >= 0 else np.nan
                t_res = res if np.isfinite(res) and res - e >= 0.5 * rr else e + 2 * rr
                q4 = int(np.searchsorted(tz, t[j], side="right")) - 1
                em = ema20[q4] if q4 >= 0 else np.nan
                t_ema = em if np.isfinite(em) and em - e >= 0.5 * rr else e + 2 * rr
                big = e * 100.0
                R = {"T05": D1.walk(o, h, l, c, j, e, s, e + 0.5 * rr, False, 48 * 60, fee),
                     "T1": D1.walk(o, h, l, c, j, e, s, e + 1.0 * rr, False, 48 * 60, fee),
                     "T2": D1.walk(o, h, l, c, j, e, s, e + 2.0 * rr, False, 48 * 60, fee),
                     "H4": D1.walk(o, h, l, c, j, e, s, big, False, 4 * 60, fee),
                     "H12": D1.walk(o, h, l, c, j, e, s, big, False, 12 * 60, fee),
                     "RES": D1.walk(o, h, l, c, j, e, s, t_res, False, 48 * 60, fee),
                     "EMA": D1.walk(o, h, l, c, j, e, s, t_ema, False, 48 * 60, fee)}
                out.extend({"i": idx, "entry": en, "stop": sn, "exit": x, "R": v} for x, v in R.items())
    if not out:
        return pl.DataFrame()
    rr_ = pl.DataFrame(out).with_columns(pl.col("i").cast(pl.UInt32))
    return ev.with_row_index("i").join(rr_, on="i", how="inner")


def main() -> None:
    os.makedirs(OUT, exist_ok=True)
    gctx = V.global_context()
    t0 = time.time()
    parts = []
    for w, rngs in (("A", [DISC, VALS[0]]), ("B", [VALS[1]])):
        for s in SYMS:
            f = Z3.features(s, w, gctx)
            for lo, hi in rngs:
                ev = detect(s, f, lo, hi)
                if ev.height:
                    o_ = outcomes(f, ev)
                    if o_.height:
                        per = "disc" if lo == DISC[0] else ("val1" if lo == VALS[0][0] else "val2")
                        parts.append(o_.with_columns(period=pl.lit(per)))
            print(f"{w} {s} {time.time() - t0:.0f}s", flush=True)
            del f
    d = pl.concat(parts, how="diagonal").drop_nans("R")
    d = d.with_columns(sit=pl.when(pl.col("speed") >= 3.0).then(pl.lit("빠름")).when(pl.col("speed") < 1.5).then(pl.lit("느림")).otherwise(pl.lit("중간")))
    d.write_parquet(os.path.join(OUT, "outcomes.parquet"))
    print("사건 수(종류·구간):", d.filter((pl.col("entry") == "E1") & (pl.col("stop") == "S1") & (pl.col("exit") == "T1"))
          .group_by(["fam", "period"]).agg(pl.len()).sort(["fam", "period"]).rows())
    # long table -> combos: regime (R1 strict / R2 broad) x fam x situation (빠름 / 느림 / 전체) x entry x stop x exit
    frames = []
    for reg, cond in (("R1", pl.col("r1")), ("R2", pl.lit(True))):
        x = d.filter(cond)
        for sit, sc in (("빠름", pl.col("sit") == "빠름"), ("느림", pl.col("sit") == "느림"), ("전체", pl.lit(True))):
            frames.append(x.filter(sc).with_columns(reg=pl.lit(reg), situ=pl.lit(sit)))
    L = pl.concat(frames)
    keys = ["reg", "fam", "situ", "entry", "stop", "exit"]
    agg = (L.group_by(keys + ["period"]).agg(n=pl.len(), m=pl.col("R").mean(), sd=pl.col("R").std())
           .with_columns(t=pl.col("m") / pl.col("sd") * pl.col("n").sqrt()))
    disc = agg.filter(pl.col("period") == "disc").drop("period")
    val = (L.filter(pl.col("period") != "disc").group_by(keys).agg(n_v=pl.len(), m_v=pl.col("R").mean(), sd_v=pl.col("R").std())
           .with_columns(t_v=pl.col("m_v") / pl.col("sd_v") * pl.col("n_v").sqrt()))
    v1 = agg.filter(pl.col("period") == "val1").select(keys + [pl.col("n").alias("n_v1"), pl.col("m").alias("m_v1")])
    v2 = agg.filter(pl.col("period") == "val2").select(keys + [pl.col("n").alias("n_v2"), pl.col("m").alias("m_v2")])
    R = disc.join(val, on=keys, how="left").join(v1, on=keys, how="left").join(v2, on=keys, how="left")
    R.write_parquet(os.path.join(OUT, "combos.parquet"))
    print(f"\n조합 {R.height}개 (사전 등록 1,008 중 사건이 있는 것)")
    cand = R.filter((pl.col("n") >= 60) & (pl.col("m") > 0) & (pl.col("t") >= 2.0)).sort("t", descending=True)
    print(f"발견 후보(n ≥ 60 · 평균 > 0 · t ≥ 2): {cand.height}개")
    ok = ((pl.col("n_v") >= 40) & (pl.col("m_v") > 0) & (pl.col("t_v") >= 2.0)
          & ((pl.col("n_v1").fill_null(0) < 10) | (pl.col("m_v1") > 0)) & ((pl.col("n_v2").fill_null(0) < 10) | (pl.col("m_v2") > 0)))
    for r in cand.head(30).with_columns(found=ok).iter_rows(named=True):
        print(f"  {r['reg']} {r['fam']} {r['situ']} {r['entry']} {r['stop']} {r['exit']:4s}: 발견 n {r['n']} {r['m']:+.3f}R t {r['t']:+.2f} → "
              f"검증 n {r['n_v']} {(r['m_v'] or float('nan')):+.3f}R t {(r['t_v'] or float('nan')):+.2f} "
              f"(24-25 {(r['m_v1'] or float('nan')):+.3f} · 26 {(r['m_v2'] or float('nan')):+.3f}) {'★ 찾음' if r['found'] else ''}")
    print(f"\n검증 통과(사전 기준): {cand.filter(ok).height}개 · {time.time() - t0:.0f}s")
    print("\n참고 — 사건 종류별 최선 조합(발견 t 기준, 후보 여부 무관):")
    for fam in ("Z", "C", "O", "V"):
        b = R.filter((pl.col("fam") == fam) & (pl.col("n") >= 60)).sort("t", descending=True).head(3)
        for r in b.iter_rows(named=True):
            print(f"  {fam} {r['reg']} {r['situ']} {r['entry']} {r['stop']} {r['exit']:4s}: 발견 n {r['n']} {r['m']:+.3f}R t {r['t']:+.2f} · 검증 n {r['n_v']} {(r['m_v'] or float('nan')):+.3f}R t {(r['t_v'] or float('nan')):+.2f}")


if __name__ == "__main__":
    main()
