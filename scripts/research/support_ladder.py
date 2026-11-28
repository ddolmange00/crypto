"""지지 눌림 분할매수 전수 탐색 — 메이저 4종 (정민님 2026-10-28). 사전 등록 = session_20261028_zone3_presplit_engine.md §20.

Usage (repo root):  python/.venv/Scripts/python.exe -X utf8 scripts/research/support_ladder.py
"""
from __future__ import annotations

import math
import os
import sys
import time

import numpy as np
import polars as pl
from numba import njit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import zone3v5 as Z5  # noqa: E402

Z3, Z2, E, V = Z5.Z3, Z5.Z2, Z5.E, Z5.V
SYMS = Z3.SYMS
H, DAY, MIN = Z3.H, Z3.DAY, Z3.MIN
US = lambda d: int(np.datetime64(d, "us").astype(np.int64))  # noqa: E731
PERIODS = {"disc": (US("2022-01-01"), US("2023-12-01")), "val1": (US("2024-01-01"), US("2025-09-11")),
           "val2": (US("2026-05-15"), US("2026-10-27"))}
TAKER, MAKER, THROUGH = Z3.TAKER, Z3.MAKER, Z3.THROUGH
LADDERS = ("L1", "L2", "L3", "L4", "L5")
STOPS = ("S1", "S2", "S3")
EXITS = ("R05", "R1", "R2", "RES", "H12", "H48") if os.environ.get("SL_TRAIL") != "1" else ("TR4H", "CHN")
OUT = os.path.join(Z3.OUT, "support_ladder")


@njit(cache=True)
def ladder(o, h, l, c, t, j0, p, w, reclaim, sweep_px, s, kind, m_r, tgt, life, away, hold, through, maker, taker, min15,
           c4, sw4, a4):
    """One support ladder from minute j0. p/w: up to 3 rung prices (descending) and risk shares (sum 1); reclaim: the 3rd
    rung is a market buy after a sweep below sweep_px and a 15m close back above p[1]. kind 0 = +m_r R of the budget
    (limit), 1 = fixed target tgt (limit), 2 = time exit after `hold` minutes from the first fill. Stop first.
    Returns R of the 1R budget (costs included) or NaN when nothing filled."""
    n = len(o)
    q = np.zeros(3)
    act = np.ones(3, np.bool_)
    for k in range(3):
        if not (w[k] > 0) or not (p[k] > s):
            act[k] = False
    if reclaim:
        act[2] = False
    swept = False
    pend = False
    used = reclaim and w[2] > 0
    filled = False
    j_first = -1
    pnl = 0.0          # realized money in R units
    Q = 0.0
    PQ = 0.0           # sum of qty * price
    hh = 0.0
    be = False
    q4 = 0
    while q4 < len(c4) and c4[q4] <= t[j0]:
        q4 += 1
    end = min(n, j0 + life)
    for j in range(j0, n):
        if not filled and (j >= end or h[j] >= away):
            return np.nan
        if j >= end:
            act[0] = act[1] = act[2] = False
            pend = False
            used = False
        # pending reclaim rung: market at this minute's open
        if pend:
            pend = False
            e = o[j]
            if e > s:
                qq = w[2] / (e - s)
                Q += qq
                PQ += qq * e
                pnl -= taker * e * qq
                if not filled:
                    filled = True
                    j_first = j
        for k in range(3):
            if act[k] and l[j] <= p[k] * (1 - through):
                qq = w[k] / (p[k] - s)
                Q += qq
                PQ += qq * p[k]
                pnl -= maker * p[k] * qq
                act[k] = False
                if not filled:
                    filled = True
                    j_first = j
        if used and not swept and l[j] <= sweep_px:
            swept = True
        if used and swept and (t[j] + 60_000_000) % min15 == 0 and c[j] > p[1]:
            pend = True
            used = False
        if not filled:
            continue
        if l[j] <= s:
            x = min(s, o[j]) if j > j_first else s
            return (pnl + Q * x - PQ - taker * x * Q)
        if kind >= 3:
            if h[j] > hh:
                hh = h[j]
            if not be and Q > 0 and pnl + Q * h[j] - PQ >= 1.0:
                be = True
                avg = PQ / Q
                if avg > s:
                    s = avg
            while q4 < len(c4) and c4[q4] <= t[j] + 60_000_000:      # a 4H bar closed at the end of this minute
                if be:
                    x4 = sw4[q4] if kind == 3 else hh - 3.0 * a4[q4]
                    if x4 == x4 and x4 > s and x4 < c[j]:
                        s = x4
                q4 += 1
            if j - j_first >= 30 * 1440:
                x = c[j]
                return (pnl + Q * x - PQ - taker * x * Q)
            continue
        if kind == 2:
            if j - j_first >= hold:
                x = c[j]
                return (pnl + Q * x - PQ - taker * x * Q)
            continue
        X = (m_r - pnl + PQ) / Q if kind == 0 else tgt
        if X > 0 and j > j_first and h[j] >= X * (1 + through):   # no target in the first fill's minute (order unknown)
            return (pnl + Q * X - PQ - maker * X * Q)
        if j - j_first >= 7 * 1440:
            x = c[j]
            return (pnl + Q * x - PQ - taker * x * Q)
    if filled:
        x = c[n - 1]
        return (pnl + Q * x - PQ - taker * x * Q)
    return np.nan


@njit(cache=True)
def ladder_t(o, h, l, c, t, j0, p, w, reclaim, sweep_px, s, kind, m_r, tgt, life, away, hold, through, maker, taker, min15,
           c4, sw4, a4):
    """One support ladder from minute j0. p/w: up to 3 rung prices (descending) and risk shares (sum 1); reclaim: the 3rd
    rung is a market buy after a sweep below sweep_px and a 15m close back above p[1]. kind 0 = +m_r R of the budget
    (limit), 1 = fixed target tgt (limit), 2 = time exit after `hold` minutes from the first fill. Stop first.
    Returns R of the 1R budget (costs included) or NaN when nothing filled."""
    n = len(o)
    q = np.zeros(3)
    act = np.ones(3, np.bool_)
    for k in range(3):
        if not (w[k] > 0) or not (p[k] > s):
            act[k] = False
    if reclaim:
        act[2] = False
    swept = False
    pend = False
    used = reclaim and w[2] > 0
    filled = False
    j_first = -1
    pnl = 0.0          # realized money in R units
    Q = 0.0
    PQ = 0.0           # sum of qty * price
    hh = 0.0
    be = False
    q4 = 0
    while q4 < len(c4) and c4[q4] <= t[j0]:
        q4 += 1
    end = min(n, j0 + life)
    for j in range(j0, n):
        if not filled and (j >= end or h[j] >= away):
            return np.nan, -1, -1
        if j >= end:
            act[0] = act[1] = act[2] = False
            pend = False
            used = False
        # pending reclaim rung: market at this minute's open
        if pend:
            pend = False
            e = o[j]
            if e > s:
                qq = w[2] / (e - s)
                Q += qq
                PQ += qq * e
                pnl -= taker * abs(e) * qq
                if not filled:
                    filled = True
                    j_first = j
        for k in range(3):
            if act[k] and l[j] <= p[k] * (1 - through):
                qq = w[k] / (p[k] - s)
                Q += qq
                PQ += qq * p[k]
                pnl -= maker * abs(p[k]) * qq
                act[k] = False
                if not filled:
                    filled = True
                    j_first = j
        if used and not swept and l[j] <= sweep_px:
            swept = True
        if used and swept and (t[j] + 60_000_000) % min15 == 0 and c[j] > p[1]:
            pend = True
            used = False
        if not filled:
            continue
        if l[j] <= s:
            x = min(s, o[j]) if j > j_first else s
            return (pnl + Q * x - PQ - taker * abs(x) * Q), j_first, j
        if kind >= 3:
            if h[j] > hh:
                hh = h[j]
            if not be and Q > 0 and pnl + Q * h[j] - PQ >= 1.0:
                be = True
                avg = PQ / Q
                if avg > s:
                    s = avg
            while q4 < len(c4) and c4[q4] <= t[j] + 60_000_000:      # a 4H bar closed at the end of this minute
                if be:
                    x4 = sw4[q4] if kind == 3 else hh - 3.0 * a4[q4]
                    if x4 == x4 and x4 > s and x4 < c[j]:
                        s = x4
                q4 += 1
            if j - j_first >= 30 * 1440:
                x = c[j]
                return (pnl + Q * x - PQ - taker * abs(x) * Q), j_first, j
            continue
        if kind == 2:
            if j - j_first >= hold:
                x = c[j]
                return (pnl + Q * x - PQ - taker * abs(x) * Q), j_first, j
            continue
        X = (m_r - pnl + PQ) / Q if kind == 0 else tgt
        if X > 0 and j > j_first and h[j] >= X * (1 + through):   # no target in the first fill's minute (order unknown)
            return (pnl + Q * X - PQ - maker * abs(X) * Q), j_first, j
        if j - j_first >= 7 * 1440:
            x = c[j]
            return (pnl + Q * x - PQ - taker * abs(x) * Q), j_first, j
    if filled:
        x = c[n - 1]
        return (pnl + Q * x - PQ - taker * abs(x) * Q), j_first, n - 1
    return np.nan, -1, -1


def events(sym: str, f: dict) -> list[dict]:
    m = f["m1"]
    t, o, h, l, c = m["t"], m["o"], m["h"], m["l"], m["c"]
    g = f["bars15"]["close_t"].to_numpy().astype(np.int64)
    px = f["bars15"]["c"].to_numpy()
    a1 = E.asof(g, f["ts"], f["a1"])
    a4 = E.asof(g, f["p4h"]["close_t"], f["p4h"]["atr"])
    zz = Z3.zones_at(g, px, a4, *f["lv"], Z3.LIFE_MAX_US, Z3.MERGE_ATR4, Z3.MAJOR, Z3.SCAN_ATR4, True)
    slo, shi, sw, rlo = zz[:, 4], zz[:, 5], zz[:, 6], zz[:, 0]
    reg = Z5.regime(f, g)
    thq = pl.Series(sw).fill_nan(None).forward_fill().rolling_quantile(0.8, window_size=90 * 96, min_samples=96 * 7).to_numpy()
    hi16 = pl.Series(px).rolling_max(16, min_samples=16).to_numpy()
    gmin = np.searchsorted(t, g, side="left")
    c4 = f["p4h"]["close_t"].astype(np.int64)
    sw4 = Z3.trail_line(f["p4h"], f["sw4h"], c4, 1)
    a4c = f["p4h"]["atr"].astype(float)
    ok = np.isfinite(shi) & (a1 > 0) & (px - shi >= 0.25 * a1) & (px - shi <= a4)
    out, recent = [], []
    for k in np.flatnonzero(ok):
        per = next((nm for nm, (a, b) in PERIODS.items() if a <= g[k] < b), None)
        j0 = gmin[k]
        if per is None or j0 >= len(t):
            continue
        recent = [(tt, z) for tt, z in recent if g[k] - tt < DAY]
        if any(abs(z - shi[k]) <= Z2.DUP_ATR1 * a1[k] for _, z in recent):
            continue
        recent.append((g[k], shi[k]))
        lo_, hi_, A1, A4 = slo[k], shi[k], a1[k], a4[k]
        mid = 0.5 * (lo_ + hi_)
        stops = {"S1": lo_ - 0.25 * A1, "S2": lo_ - 1.0 * A1, "S3": lo_ - 0.5 * A4}
        res = rlo[k] if np.isfinite(rlo[k]) else np.nan
        row = dict(sym=sym, period=per, t=int(g[k]), reg=int(reg[k]), speed=float((hi16[k] - px[k]) / A1),
                   thick=bool(np.isfinite(thq[k]) and sw[k] >= thq[k]))
        for ln in LADDERS:
            p = {"L1": (hi_, mid, lo_), "L2": (hi_, lo_, 0.0), "L3": (hi_, lo_, 0.0), "L4": (hi_, mid, lo_), "L5": (hi_, 0.0, 0.0)}[ln]
            w = {"L1": (1 / 3, 1 / 3, 1 / 3), "L2": (0.5, 0.5, 0.0), "L3": (1 / 3, 1 / 3, 1 / 3), "L4": (1 / 6, 2 / 6, 3 / 6), "L5": (1.0, 0.0, 0.0)}[ln]
            for sn, s in stops.items():
                rec = ln == "L3"
                sweep = lo_ - 0.25 * A1
                ww = np.array(w, float)
                if rec and not (sweep - s >= 0.25 * A1):
                    ww = np.array([0.5, 0.5, 0.0])      # no room for the shake-out rung under this stop
                pp = np.array(p, float)
                cost_ok = (MAKER * hi_ + TAKER * s) / max(hi_ - s, 1e-12) <= 0.25   # §16 cost gate on the first rung
                for xn in EXITS:
                    if not cost_ok:
                        row[f"{ln}|{sn}|{xn}"] = np.nan
                        continue
                    kind, mr, tgt, hold = {"R05": (0, 0.5, 0.0, 0), "R1": (0, 1.0, 0.0, 0), "R2": (0, 2.0, 0.0, 0),
                                           "RES": (1, 0.0, res if np.isfinite(res) and res > hi_ else hi_ + 2 * (hi_ - s), 0),
                                           "H12": (2, 0.0, 0.0, 12 * 60), "H48": (2, 0.0, 0.0, 48 * 60),
                                           "TR4H": (3, 0.0, 0.0, 0), "CHN": (4, 0.0, 0.0, 0)}[xn]
                    row[f"{ln}|{sn}|{xn}"] = ladder(o, h, l, c, t, j0, pp, ww, rec and ww[2] > 0, sweep, s, kind, mr, tgt,
                                                    24 * 60, hi_ + A4, hold, THROUGH, MAKER, TAKER, 15 * MIN, c4, sw4, a4c)
        out.append(row)
    return out


def tstat(r: np.ndarray) -> tuple[int, float, float]:
    n = len(r)
    if n < 3:
        return n, float("nan"), float("nan")
    sd = r.std(ddof=1)
    return n, float(r.mean()), float(r.mean() / sd * math.sqrt(n)) if sd > 0 else float("nan")


def ex_top(r: np.ndarray) -> float:
    """Mean after dropping the top 1 % (at least one trade) — tail dependence check."""
    if len(r) < 20:
        return float("nan")
    k = max(1, len(r) // 100)
    return float(np.sort(r)[:-k].mean())


def main() -> None:
    os.makedirs(OUT, exist_ok=True)
    gctx = V.global_context()
    t0 = time.time()
    rows = []
    for w in ("A", "B"):
        for s in SYMS:
            f = Z3.features(s, w, gctx)
            rows += events(s, f)
            print(f"{w} {s} 사건 {len(rows)} {time.time() - t0:.0f}s", flush=True)
            del f
    d = pl.DataFrame(rows)
    tag = "_trail" if os.environ.get("SL_TRAIL") == "1" else ""
    d.write_parquet(os.path.join(OUT, f"events{tag}.parquet"))
    print("무장 사건:", d.group_by(["period"]).agg(pl.len()).sort("period").rows(),
          "· 장세 분포(발견):", d.filter(pl.col("period") == "disc").group_by("reg").agg(pl.len()).sort("reg").rows())
    cols = [c for c in d.columns if "|" in c]
    regs = {"전체": pl.lit(True), "상승": pl.col("reg") == 1, "중립": pl.col("reg") == 0, "하락": pl.col("reg") == -1}
    spds = {"전체": pl.lit(True), "빠름": pl.col("speed") >= 3.0, "느림": pl.col("speed") < 1.5}
    thks = {"전체": pl.lit(True), "두꺼움": pl.col("thick")}
    res = []
    for rn, rc in regs.items():
        for sn_, sc in spds.items():
            for tn, tc in thks.items():
                x = d.filter(rc & sc & tc)
                for col in cols:
                    rd = x.filter(pl.col("period") == "disc")[col].drop_nans().drop_nulls().to_numpy()
                    a = tstat(rd)
                    v = x.filter(pl.col("period") != "disc")[col].drop_nans().drop_nulls().to_numpy()
                    b = tstat(v)
                    b1 = tstat(x.filter(pl.col("period") == "val1")[col].drop_nans().drop_nulls().to_numpy())
                    b2 = tstat(x.filter(pl.col("period") == "val2")[col].drop_nans().drop_nulls().to_numpy())
                    ln, st, ex = col.split("|")
                    res.append(dict(reg=rn, speed=sn_, thick=tn, ladder=ln, stop=st, exit=ex, n=a[0], m=a[1], t=a[2],
                                    n_v=b[0], m_v=b[1], t_v=b[2], n1=b1[0], m1=b1[1], n2=b2[0], m2=b2[1], x_d=ex_top(rd), x_v=ex_top(v)))
    R = pl.DataFrame(res)
    R.write_parquet(os.path.join(OUT, f"combos{tag}.parquet"))
    print(f"\n조합 {R.height}개")
    base = R.filter((pl.col("reg") == "전체") & (pl.col("speed") == "전체") & (pl.col("thick") == "전체") & (pl.col("exit") == EXITS[1 if len(EXITS) > 2 else 0]))
    print("기준선(칸 나누기 없음 · +1R 익절):")
    for r in base.sort(["ladder", "stop"]).iter_rows(named=True):
        print(f"  {r['ladder']} {r['stop']}: 발견 n {r['n']} {r['m']:+.3f}R t {r['t']:+.2f} · 검증 n {r['n_v']} {r['m_v']:+.3f}R t {r['t_v']:+.2f}")
    cand = R.filter((pl.col("n") >= 100) & (pl.col("m") > 0) & (pl.col("t") >= 2.0)).sort("t", descending=True)
    okx = ((pl.col("n_v") >= 60) & (pl.col("m_v") > 0) & (pl.col("t_v") >= 2.0) & (pl.col("m1") > 0) & (pl.col("m2") > 0))
    print(f"\n발견 후보(n ≥ 100 · 평균 > 0 · t ≥ 2): {cand.height}개 · 검증 통과: {cand.filter(okx).height}개")
    for r in cand.with_columns(ok=okx).head(30).iter_rows(named=True):
        print(f"  {r['reg']}·{r['speed']}·{r['thick']} {r['ladder']} {r['stop']} {r['exit']:3s}: 발견 n {r['n']} {r['m']:+.3f}R t {r['t']:+.2f} → "
              f"검증 n {r['n_v']} {r['m_v']:+.3f}R t {r['t_v']:+.2f} (24-25 {r['m1']:+.3f} · 26 {r['m2']:+.3f}) · 상위1%뺌 {r['x_d']:+.3f}/{r['x_v']:+.3f} {'★ 찾음' if r['ok'] else ''}")
    print(f"{time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
