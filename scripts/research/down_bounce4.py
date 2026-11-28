"""하락 반등 4차 — A 스윙(일봉) · B 지지 매도 흡수(1분 테이커) (정민님 2026-10-28). 사전 등록 = §19.

Usage (repo root):  python/.venv/Scripts/python.exe -X utf8 scripts/research/down_bounce4.py
"""
from __future__ import annotations

import math
import os
import sys
import time

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import down_bounce2 as D2  # noqa: E402

D1, Z5, Z3, E, V = D2.D1, D2.Z5, D2.Z3, D2.E, D2.V
SYMS = Z3.SYMS
H, DAY, MIN = Z3.H, Z3.DAY, Z3.MIN
DISC, VALS = D1.DISC, D1.VALS
TAKER, MAKER = D1.TAKER, D1.MAKER
OUT = os.path.join(Z3.OUT, "down_bounce4")


def period_of(t_: int) -> str | None:
    if DISC[0] <= t_ < DISC[1]:
        return "disc"
    if VALS[0][0] <= t_ < VALS[0][1]:
        return "val1"
    if VALS[1][0] <= t_ < VALS[1][1]:
        return "val2"
    return None


def swing(sym: str, f: dict, tf: str = "1d") -> list[dict]:
    m = f["m1"]
    t, o, h, l, c = m["t"], m["o"], m["h"], m["l"], m["c"]
    p = f["p1d"] if tf == "1d" else f["p4h"]
    unit = DAY if tf == "1d" else 4 * H
    ct, dh, dl, dc, dv, rsi, atr = p["close_t"], p["h"], p["l"], p["c"], p["v"], p["rsi"], p["atr"]
    ema20, ema50 = V.ema(dc, 20), V.ema(dc, 50)
    r1 = Z5.regime(f, ct) == -1
    pdd = f["p1d"]
    bel = (pdd["c"] < V.ema(pdd["c"], 50)).astype(float)
    bel[:50] = np.nan
    r2 = E.asof(ct, pdd["close_t"], bel) == 1.0
    lo_i, lo_t, _, _ = V.swing_index(p, V.SWING_K[tf])
    vmed = pl.Series(dv).rolling_median(20, min_samples=10).shift(1).to_numpy()
    out, last = [], {"SW1": -10**18, "SW2": -10**18, "SW3": -10**18}
    for k in range(60, len(ct)):
        per = period_of(int(ct[k]))
        if per is None or not r2[k] or not atr[k] > 0:
            continue
        rng = dh[k] - dl[k]
        q = np.searchsorted(lo_t, ct[k] - unit, side="right") - 1     # swing confirmed before this bar opened
        fams = {"SW1": rsi[k] <= 30.0,
                "SW2": rng >= 2 * atr[k] and dv[k] >= 2 * vmed[k] and rng > 0 and (dc[k] - dl[k]) / rng >= 0.5,
                "SW3": q >= 0 and dl[k] < dl[lo_i[q]] < dc[k]}
        j = int(np.searchsorted(t, ct[k], side="left"))
        if j >= len(t):
            continue
        for fam, ok in fams.items():
            if not ok or ct[k] - last[fam] < (3 * DAY if tf == "1d" else 12 * H):
                continue
            last[fam] = ct[k]
            e = o[j]
            for sn, pad in (("S1", 0.25), ("S2", 1.0)):
                s = dl[k] - pad * atr[k]
                rr = e - s
                if not rr > 0 or (TAKER * e + TAKER * s) / rr > D1.COST_MAX_R:
                    continue
                tgt = ema20[k] if ema20[k] - e >= 0.5 * rr else e + 2 * rr
                big = e * 100.0
                cap = 10 * 1440 if tf == "1d" else 5 * 1440
                tA, tB = (3 * 1440, 7 * 1440) if tf == "1d" else (12 * 60, 48 * 60)
                R = {"EMA20": D1.walk(o, h, l, c, j, e, s, tgt, False, cap, TAKER),
                     "T1": D1.walk(o, h, l, c, j, e, s, e + rr, False, cap, TAKER),
                     "T2": D1.walk(o, h, l, c, j, e, s, e + 2 * rr, False, cap, TAKER),
                     "D3" if tf == "1d" else "H12": D1.walk(o, h, l, c, j, e, s, big, False, tA, TAKER),
                     "D7" if tf == "1d" else "H48": D1.walk(o, h, l, c, j, e, s, big, False, tB, TAKER)}
                out += [dict(part="A" if tf == "1d" else "C", sym=sym, period=per, fam=fam, r1=bool(r1[k]), stop=sn, exit=x, R=v, t=int(ct[k])) for x, v in R.items()]
    return out


def absorption(sym: str, f: dict) -> list[dict]:
    m = f["m1"]
    t, o, h, l, c, v, tb = m["t"], m["o"], m["h"], m["l"], m["c"], m["v"], m["tb"]
    g = f["bars15"]["close_t"].to_numpy().astype(np.int64)
    px = f["bars15"]["c"].to_numpy()
    a4g = E.asof(g, f["p4h"]["close_t"], f["p4h"]["atr"])
    zz = Z3.zones_at(g, px, a4g, *f["lv"], Z3.LIFE_MAX_US, Z3.MERGE_ATR4, Z3.MAJOR, Z3.SCAN_ATR4, True)
    rlo = zz[:, 0]
    out = []
    for lo, hi in [DISC, VALS[0], VALS[1]]:
        if not (t[0] <= lo or t[-1] >= lo):
            continue
        ev = D2.detect(sym, f, lo, hi)
        if not ev.height:
            continue
        for r in ev.filter(pl.col("fam") == "Z").iter_rows(named=True):
            it, ref, a1 = r["it"], r["ref"], r["a1"]
            if it < 60 or it + 16 >= len(t):
                continue
            w = slice(it, it + 15)
            vol15, tb15 = v[w].sum(), tb[w].sum()
            prior = v[it - 60:it].sum() / 4.0
            cd = np.cumsum(2 * tb[w] - v[w])
            sig = {"AB1": vol15 > 0 and 1 - tb15 / vol15 >= 0.6 and vol15 >= 2 * prior and c[it + 14] >= ref,
                   "AB2": cd.min() < 0 and cd[-1] > 0}
            j = it + 15
            e = o[j]
            per = period_of(int(t[it]))
            if per is None:
                continue
            for sname, ok in sig.items():
                if not ok:
                    continue
                for sn, pad in (("S1", 0.25), ("S2", 1.0)):
                    s = ref - pad * a1
                    rr = e - s
                    if not rr > 0 or (TAKER * e + TAKER * s) / rr > D1.COST_MAX_R:
                        continue
                    gi = int(np.searchsorted(g, t[j], side="right")) - 1
                    res = rlo[gi] if gi >= 0 else np.nan
                    t_res = res if np.isfinite(res) and res - e >= 0.5 * rr else e + 2 * rr
                    R = {"T1": D1.walk(o, h, l, c, j, e, s, e + rr, False, 48 * 60, TAKER),
                         "T2": D1.walk(o, h, l, c, j, e, s, e + 2 * rr, False, 48 * 60, TAKER),
                         "RES": D1.walk(o, h, l, c, j, e, s, t_res, False, 48 * 60, TAKER),
                         "H12": D1.walk(o, h, l, c, j, e, s, e * 100.0, False, 12 * 60, TAKER)}
                    out += [dict(part="B", sym=sym, period=per, fam=sname, r1=bool(r["r1"]), stop=sn, exit=x, R=val, t=int(t[it]))
                            for x, val in R.items()]
    return out


def tstat(r: np.ndarray) -> tuple[int, float, float]:
    n = len(r)
    if n < 3:
        return n, float("nan"), float("nan")
    sd = r.std(ddof=1)
    return n, float(r.mean()), float(r.mean() / sd * math.sqrt(n)) if sd > 0 else float("nan")


def judge(d: pl.DataFrame, part: str, nd_min: int, td_min: float, nv_min: int, tv_min: float, each_ge: bool) -> None:
    x = d.filter(pl.col("part") == part)
    rows = []
    for reg, cond in (("R1", pl.col("r1")), ("R2", pl.lit(True))):
        y = x.filter(cond)
        for (fam, sn, ex), g in y.group_by(["fam", "stop", "exit"], maintain_order=True):
            a = tstat(g.filter(pl.col("period") == "disc")["R"].drop_nans().to_numpy())
            b = tstat(g.filter(pl.col("period") != "disc")["R"].drop_nans().to_numpy())
            b1 = tstat(g.filter(pl.col("period") == "val1")["R"].drop_nans().to_numpy())
            b2 = tstat(g.filter(pl.col("period") == "val2")["R"].drop_nans().to_numpy())
            rows.append(dict(reg=reg, fam=fam, stop=sn, exit=ex, n=a[0], m=a[1], t=a[2], n_v=b[0], m_v=b[1], t_v=b[2],
                             n1=b1[0], m1=b1[1], n2=b2[0], m2=b2[1]))
    R = pl.DataFrame(rows).sort("t", descending=True, nulls_last=True)
    R.write_parquet(os.path.join(OUT, f"combos_{part}.parquet"))
    cand = R.filter((pl.col("n") >= nd_min) & (pl.col("m") > 0) & (pl.col("t") >= td_min))
    cmp = (lambda m_: m_ >= 0) if each_ge else (lambda m_: m_ > 0)
    print(f"\n=== {part} · 조합 {R.height}개 · 발견 후보 {cand.height}개 ===")
    found = 0
    for r in R.head(12).iter_rows(named=True):
        ok = (r["n"] >= nd_min and (r["m"] or -1) > 0 and (r["t"] or -9) >= td_min and r["n_v"] >= nv_min and (r["m_v"] or -1) > 0
              and (r["t_v"] or -9) >= tv_min and (r["n1"] < 10 or cmp(r["m1"])) and (r["n2"] < 10 or cmp(r["m2"])))
        found += ok
        print(f"  {r['reg']} {r['fam']} {r['stop']} {r['exit']:5s}: 발견 n {r['n']} {r['m']:+.3f}R t {r['t']:+.2f} → 검증 n {r['n_v']} "
              f"{r['m_v']:+.3f}R t {r['t_v']:+.2f} (24-25 n {r['n1']} {r['m1']:+.3f} · 26 n {r['n2']} {r['m2']:+.3f}) {'★ 찾음' if ok else ''}")
    print(f"  검증 통과: {found}개 (상위 12 안)")


def main() -> None:
    os.makedirs(OUT, exist_ok=True)
    gctx = V.global_context()
    t0 = time.time()
    rows = []
    for w in ("A", "B"):
        for s in SYMS:
            f = Z3.features(s, w, gctx)
            if os.environ.get("DB4_ONLY_4H") == "1":
                rows += swing(s, f, "4h")
            else:
                rows += swing(s, f)
                rows += absorption(s, f)
            print(f"{w} {s} {len(rows)} {time.time() - t0:.0f}s", flush=True)
            del f
    d = pl.DataFrame(rows).unique(subset=["part", "sym", "fam", "stop", "exit", "t"], keep="first")
    if os.environ.get("DB4_ONLY_4H") == "1":
        d.write_parquet(os.path.join(OUT, "outcomes_4h.parquet"))
        print("사건 수:", d.filter((pl.col("exit") == "T1") & (pl.col("stop") == "S1")).group_by(["fam", "period"]).agg(pl.len()).sort(["fam", "period"]).rows())
        judge(d, "C", 20, 1.65, 15, 1.65, True)
        judge(d, "C", 60, 2.0, 40, 2.0, False)
        return
    d.write_parquet(os.path.join(OUT, "outcomes.parquet"))
    print("사건 수:", d.filter(pl.col("exit").is_in(["T1"]) & (pl.col("stop") == "S1")).group_by(["part", "fam", "period"]).agg(pl.len()).sort(["part", "fam", "period"]).rows())
    judge(d, "A", 20, 1.65, 15, 1.65, True)
    judge(d, "B", 60, 2.0, 40, 2.0, False)
    print(f"{time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
