"""§20-6 거래 수를 늘리는 두 방향(보고용 포트폴리오) — 메이저 4종.
양방향(상승 → 느린 눌림 지지 롱 · 하락 → 느린 되돌림 저항 숏, 모두 L5·S2·TR4H) × 물량(종목당 1포지션 / 같은 방향 3묶음).
Shorts run on the negated price series (a short on P = a long on -P), so the long ladder walker applies unchanged.

Usage (repo root):  python/.venv/Scripts/python.exe -X utf8 scripts/research/support_ladder_book2.py
"""
from __future__ import annotations

import math
import os
import sys
import time

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support_ladder as S  # noqa: E402

Z3, Z5, E, V = S.Z3, S.Z5, S.E, S.V


def events_dir(sym: str, f: dict) -> list[dict]:
    m = f["m1"]
    t = m["t"]
    g = f["bars15"]["close_t"].to_numpy().astype(np.int64)
    px = f["bars15"]["c"].to_numpy()
    a1 = E.asof(g, f["ts"], f["a1"])
    a4 = E.asof(g, f["p4h"]["close_t"], f["p4h"]["atr"])
    zz = Z3.zones_at(g, px, a4, *f["lv"], Z3.LIFE_MAX_US, Z3.MERGE_ATR4, Z3.MAJOR, Z3.SCAN_ATR4, True)
    reg = Z5.regime(f, g)
    hi16 = pl.Series(px).rolling_max(16, min_samples=16).to_numpy()
    lo16 = pl.Series(px).rolling_min(16, min_samples=16).to_numpy()
    gmin = np.searchsorted(t, g, side="left")
    c4 = f["p4h"]["close_t"].astype(np.int64)
    a4c = f["p4h"]["atr"].astype(float)
    out = []
    for side in (1, -1):
        if side == 1:
            o, h, l, c = m["o"], m["h"], m["l"], m["c"]
            top, bot = zz[:, 5], zz[:, 4]                       # support: near edge = top
            dist = px - top
            speed = (hi16 - px) / a1
            okreg = (reg == 1) | (reg == 0)
            trl = Z3.trail_line(f["p4h"], f["sw4h"], c4, 1)
        else:
            o, h, l, c = -m["o"], -m["l"], -m["h"], -m["c"]     # mirror: highs become -lows
            top, bot = -zz[:, 0], -zz[:, 1]                     # resistance near edge (low) -> top in -P space
            dist = (-px) - top
            speed = (px - lo16) / a1
            okreg = (reg == -1) | (reg == 0)
            trl = -Z3.trail_line(f["p4h"], f["sw4h"], c4, -1)
        ok = np.isfinite(top) & (a1 > 0) & (dist >= 0.25 * a1) & (dist <= a4) & (speed < 1.5) & okreg
        recent = []
        for k in np.flatnonzero(ok):
            per = next((nm for nm, (a, b) in S.PERIODS.items() if a <= g[k] < b), None)
            j0 = gmin[k]
            if per is None or j0 >= len(t):
                continue
            recent = [(tt, z) for tt, z in recent if g[k] - tt < S.DAY]
            if any(abs(z - top[k]) <= S.Z2.DUP_ATR1 * a1[k] for _, z in recent):
                continue
            recent.append((g[k], top[k]))
            s_ = bot[k] - 1.0 * a1[k]                             # S2
            if (S.MAKER * abs(top[k]) + S.TAKER * abs(s_)) / max(top[k] - s_, 1e-12) > 0.25:
                continue
            r, jf, jx = S.ladder_t(o, h, l, c, t, j0, np.array([top[k], 0.0, 0.0]), np.array([1.0, 0.0, 0.0]), False, 0.0, s_, 3,
                                   0.0, 0.0, 24 * 60, top[k] + a4[k], 0, S.THROUGH, S.MAKER, S.TAKER, 15 * S.MIN, c4, trl, a4c)
            if np.isfinite(r) and jf >= 0:
                out.append(dict(sym=sym, side=side, reg=int(reg[k]), period=per, t_fill=int(t[jf]), t_exit=int(t[min(jx, len(t) - 1)]), r=float(r)))
    return out


def book(x: pl.DataFrame, risk: float, K: int) -> dict:
    """Up to K same-direction campaigns per symbol, no opposite while holding; 1R = risk x closed equity at the fill."""
    taken, open_ = [], {}
    for r in x.sort("t_fill").iter_rows(named=True):
        cur = [(sd, te) for sd, te in open_.get(r["sym"], []) if te > r["t_fill"]]
        if any(sd != r["side"] for sd, _ in cur) or len(cur) >= K:
            open_[r["sym"]] = cur
            continue
        cur.append((r["side"], r["t_exit"]))
        open_[r["sym"]] = cur
        taken.append(r)
    if not taken:
        return {"n": 0}
    ev = sorted([(r["t_fill"], 0, i) for i, r in enumerate(taken)] + [(r["t_exit"], 1, i) for i, r in enumerate(taken)])
    eq, peak, mdd, money = 1.0, 1.0, 0.0, {}
    for _, kind, i in ev:
        if kind == 0:
            money[i] = risk * eq
        else:
            eq += money[i] * taken[i]["r"]
            peak = max(peak, eq)
            mdd = max(mdd, 1 - eq / peak)
    rr = np.array([r["r"] for r in taken])
    return {"n": len(rr), "mean": float(rr.mean()), "t": float(rr.mean() / rr.std(ddof=1) * math.sqrt(len(rr))) if len(rr) > 2 else float("nan"),
            "eq": eq, "mdd": mdd, "long": int(sum(r["side"] == 1 for r in taken))}


def main() -> None:
    gctx = V.global_context()
    t0 = time.time()
    rows = []
    for w in ("A", "B"):
        for s in S.SYMS:
            f = Z3.features(s, w, gctx)
            rows += events_dir(s, f)
            print(f"{w} {s} {len(rows)} {time.time() - t0:.0f}s", flush=True)
            del f
    d = pl.DataFrame(rows).with_columns(year=pl.from_epoch("t_fill", time_unit="us").dt.year())
    d.write_parquet(os.path.join(S.OUT, "book2_events.parquet"))
    L_up, L_neu, S_dn, S_neu = (pl.col("side") == 1) & (pl.col("reg") == 1), (pl.col("side") == 1) & (pl.col("reg") == 0), \
        (pl.col("side") == -1) & (pl.col("reg") == -1), (pl.col("side") == -1) & (pl.col("reg") == 0)
    variants = {"V1 상승 롱 + 하락 숏": L_up | S_dn, "V2 상승·중립 롱 + 하락 숏": L_up | L_neu | S_dn,
                "숏만(하락)": S_dn, "숏만(하락·중립)": S_dn | S_neu}
    for name, cond in variants.items():
        x = d.filter(cond)
        for K in (1, 3):
            print(f"\n=== {name} · {'종목당 1포지션' if K == 1 else '같은 방향 3묶음'} ===")
            ok_all = True
            for per in ("disc", "val1", "val2"):
                y = x.filter(pl.col("period") == per)
                a, b = book(y, 0.01, K), book(y, 0.02, K)
                if a["n"]:
                    yrs = (S.PERIODS[per][1] - S.PERIODS[per][0]) / (365.25 * S.DAY)
                    ok_all &= a["mean"] > 0
                    print(f"  {per}: 거래 {a['n']}건(연 {a['n'] / yrs:.0f}, 롱 {a['long']}) 평균 {a['mean']:+.3f}R t {a['t']:+.2f} · "
                          f"1 % ×{a['eq']:.2f}(낙폭 {a['mdd']:.0%}) · 2 % ×{b['eq']:.2f}({b['mdd']:.0%})")
            y22 = book(x.filter(pl.col("year") == 2022), 0.01, K)
            for yv in sorted(x["year"].unique().to_list()):
                a = book(x.filter(pl.col("year") == yv), 0.01, K)
                if a["n"]:
                    print(f"    {yv}: {a['n']}건 평균 {a['mean']:+.3f}R · 1 % ×{a['eq']:.2f}")
            cand = ok_all and y22.get("eq", 0) >= 0.8
            print(f"  섀도우 후보(세 구간 양수 ∧ 2022 ×0.8 이상): {'예' if cand else '아니오'}")


if __name__ == "__main__":
    main()
