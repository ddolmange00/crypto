"""§20-4 포트폴리오 확인(보고용): 통과 조합 대표 3개를 종목당 1포지션으로 시간순 실행 — 메이저 4종.

Usage (repo root):  python/.venv/Scripts/python.exe -X utf8 scripts/research/support_ladder_book.py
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
CONFIGS = ({"상승·느림·분할없음(L5)·S2": ("L5", "S2", "slow"), "상승·3분할(L1)·S3": ("L1", "S3", "all"), "상승·2분할(L2)·S3": ("L2", "S3", "all")}
           if os.environ.get("BOOK_ALLREG") != "1" else
           {"전체 장세·느린 눌림·분할없음(L5)·S2": ("L5", "S2", "slow"), "전체 장세·느린 눌림·3분할(L1)·S2": ("L1", "S2", "slow"),
            "전체 장세·느린 눌림·2분할(L2)·S2": ("L2", "S2", "slow")})
ALLREG = os.environ.get("BOOK_ALLREG") == "1"


def events_t(sym: str, f: dict) -> list[dict]:
    m = f["m1"]
    t, o, h, l, c = m["t"], m["o"], m["h"], m["l"], m["c"]
    g = f["bars15"]["close_t"].to_numpy().astype(np.int64)
    px = f["bars15"]["c"].to_numpy()
    a1 = E.asof(g, f["ts"], f["a1"])
    a4 = E.asof(g, f["p4h"]["close_t"], f["p4h"]["atr"])
    zz = Z3.zones_at(g, px, a4, *f["lv"], Z3.LIFE_MAX_US, Z3.MERGE_ATR4, Z3.MAJOR, Z3.SCAN_ATR4, True)
    slo, shi = zz[:, 4], zz[:, 5]
    reg = Z5.regime(f, g)
    hi16 = pl.Series(px).rolling_max(16, min_samples=16).to_numpy()
    gmin = np.searchsorted(t, g, side="left")
    c4 = f["p4h"]["close_t"].astype(np.int64)
    sw4 = Z3.trail_line(f["p4h"], f["sw4h"], c4, 1)
    a4c = f["p4h"]["atr"].astype(float)
    ok = np.isfinite(shi) & (a1 > 0) & (px - shi >= 0.25 * a1) & (px - shi <= a4) & ((reg == 1) | ALLREG)
    out, recent = [], []
    for k in np.flatnonzero(ok):
        per = next((nm for nm, (a, b) in S.PERIODS.items() if a <= g[k] < b), None)
        j0 = gmin[k]
        if per is None or j0 >= len(t):
            continue
        recent = [(tt, z) for tt, z in recent if g[k] - tt < S.DAY]
        if any(abs(z - shi[k]) <= S.Z2.DUP_ATR1 * a1[k] for _, z in recent):
            continue
        recent.append((g[k], shi[k]))
        lo_, hi_, A1, A4 = slo[k], shi[k], a1[k], a4[k]
        mid = 0.5 * (lo_ + hi_)
        speed = (hi16[k] - px[k]) / A1
        for name, (ln, sn, sp) in CONFIGS.items():
            if sp == "slow" and not speed < 1.5:
                continue
            s = {"S1": lo_ - 0.25 * A1, "S2": lo_ - 1.0 * A1, "S3": lo_ - 0.5 * A4}[sn]
            if (S.MAKER * hi_ + S.TAKER * s) / max(hi_ - s, 1e-12) > 0.25:
                continue
            p = {"L1": (hi_, mid, lo_), "L2": (hi_, lo_, 0.0), "L5": (hi_, 0.0, 0.0)}[ln]
            w = {"L1": (1 / 3, 1 / 3, 1 / 3), "L2": (0.5, 0.5, 0.0), "L5": (1.0, 0.0, 0.0)}[ln]
            r, jf, jx = S.ladder_t(o, h, l, c, t, j0, np.array(p, float), np.array(w, float), False, lo_ - 0.25 * A1, s, 3, 0.0, 0.0,
                                   24 * 60, hi_ + A4, 0, S.THROUGH, S.MAKER, S.TAKER, 15 * S.MIN, c4, sw4, a4c)
            if np.isfinite(r) and jf >= 0:
                out.append(dict(cfg=name, sym=sym, period=per, t_fill=int(t[jf]), t_exit=int(t[min(jx, len(t) - 1)]), r=float(r)))
    return out


def book(x: pl.DataFrame, risk: float) -> dict:
    """One position per symbol; 1R = risk x equity (closed basis) at the fill. Closed-basis drawdown."""
    x = x.sort("t_fill")
    busy = {}
    taken = []
    for r in x.iter_rows(named=True):
        if busy.get(r["sym"], -1) > r["t_fill"]:
            continue
        busy[r["sym"]] = r["t_exit"]
        taken.append(r)
    if not taken:
        return {"n": 0}
    # equity: size at fill from the equity realized by then; realize at exit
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
    k = max(1, len(rr) // 100)
    return {"n": len(rr), "mean": float(rr.mean()), "t": float(rr.mean() / rr.std(ddof=1) * math.sqrt(len(rr))) if len(rr) > 2 else float("nan"),
            "ex_top": float(np.sort(rr)[:-k].mean()) if len(rr) >= 20 else float("nan"), "eq": eq, "mdd": mdd}


def main() -> None:
    gctx = V.global_context()
    t0 = time.time()
    rows = []
    for w in ("A", "B"):
        for s in S.SYMS:
            f = Z3.features(s, w, gctx)
            rows += events_t(s, f)
            print(f"{w} {s} {len(rows)} {time.time() - t0:.0f}s", flush=True)
            del f
    d = pl.DataFrame(rows).with_columns(year=pl.from_epoch("t_fill", time_unit="us").dt.year())
    d.write_parquet(os.path.join(S.OUT, "book_events_allreg.parquet" if ALLREG else "book_events.parquet"))
    for name in CONFIGS:
        x = d.filter(pl.col("cfg") == name)
        print(f"\n=== {name} · TR4H · 종목당 1포지션 ===")
        for per in ("disc", "val1", "val2"):
            y = x.filter(pl.col("period") == per)
            a, b = book(y, 0.01), book(y, 0.02)
            if a["n"]:
                yrs = (S.PERIODS[per][1] - S.PERIODS[per][0]) / (365.25 * S.DAY)
                print(f"  {per}: 거래 {a['n']}건(연 {a['n'] / yrs:.0f}) 평균 {a['mean']:+.3f}R t {a['t']:+.2f} 상위1%뺌 {a['ex_top']:+.3f}R · "
                      f"위험 1 % ×{a['eq']:.2f}(청산 기준 낙폭 {a['mdd']:.0%}) · 2 % ×{b['eq']:.2f}({b['mdd']:.0%})")
        for yv in sorted(x["year"].unique().to_list()):
            a = book(x.filter(pl.col("year") == yv), 0.01)
            if a["n"]:
                print(f"    {yv}: {a['n']}건 평균 {a['mean']:+.3f}R · 위험 1 % ×{a['eq']:.2f}")


if __name__ == "__main__":
    main()
