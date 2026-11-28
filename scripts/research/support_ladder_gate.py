"""§21 하락 해 반등 손실 — 장세 관문 10개 탐색(메이저 4종). 고정 전략 = 상승 장세 지지 눌림 롱 L5·S2·TR4H·3묶음.

Usage (repo root):  python/.venv/Scripts/python.exe -X utf8 scripts/research/support_ladder_gate.py
"""
from __future__ import annotations

import os
import sys
import time

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support_ladder as S  # noqa: E402
import support_ladder_book2 as B  # noqa: E402

Z3, Z5, E, V = S.Z3, S.Z5, S.E, S.V
DAY, H = S.DAY, S.H
US = S.US
P0_START = {"BTC": "2020-05-01", "ETH": "2021-09-01", "SOL": "2021-09-01", "XRP": "2021-12-01"}
P0_END = "2022-01-01"
GATES = ("G0", "G1", "G2", "G3", "G4", "G5", "G6", "G7", "G8", "G9")


def daily_flags(f: dict) -> dict:
    """Per D1 close: the gate inputs known at that close."""
    d = f["p1d"]
    ct, c = d["close_t"], d["c"]
    idx = np.arange(len(c))
    e50, e200 = V.ema(c, 50), V.ema(c, 200)
    up50 = (c > e50) & (idx >= 50)
    above200 = (c > e200) & (idx >= 200)
    slope = np.concatenate([np.zeros(5, bool), e50[5:] > e50[:-5]]) & (idx >= 55)
    run = np.zeros(len(c))
    for i in range(len(c)):
        run[i] = (run[i - 1] + 1.0 if i > 0 else 1.0) if up50[i] else 0.0
    sw = V.swing_index(d, V.SWING_K["1d"])
    dow = Z3.struct_state(d, sw, ct) == 1
    # weekly close (Monday 00:00 UTC weeks) vs weekly EMA20, known at the week's last daily close
    day_idx = (ct - 1) // DAY                      # day of the bar that closes at ct
    wk = (day_idx + 3) // 7                        # 1970-01-01 is a Thursday -> weeks start on Monday
    last = np.append(wk[1:] != wk[:-1], True)
    wct, wc = ct[last], c[last]
    wup = (wc > V.ema(wc, 20)) & (np.arange(len(wc)) >= 20)
    return {"ct": ct, "up50": up50.astype(float), "above200": above200.astype(float), "slope": slope.astype(float),
            "run": run, "dow": dow.astype(float), "wct": wct.astype(np.int64), "wup": wup.astype(float)}


def events(sym: str, f: dict, lo: int, hi: int, label: str, btc_up: tuple) -> list[dict]:
    m = f["m1"]
    t, o, h, l, c = m["t"], m["o"], m["h"], m["l"], m["c"]
    g = f["bars15"]["close_t"].to_numpy().astype(np.int64)
    px = f["bars15"]["c"].to_numpy()
    a1 = E.asof(g, f["ts"], f["a1"])
    a4 = E.asof(g, f["p4h"]["close_t"], f["p4h"]["atr"])
    zz = Z3.zones_at(g, px, a4, *f["lv"], Z3.LIFE_MAX_US, Z3.MERGE_ATR4, Z3.MAJOR, Z3.SCAN_ATR4, True)
    top, bot = zz[:, 5], zz[:, 4]
    reg = Z5.regime(f, g)
    hi16 = pl.Series(px).rolling_max(16, min_samples=16).to_numpy()
    gmin = np.searchsorted(t, g, side="left")
    c4 = f["p4h"]["close_t"].astype(np.int64)
    trl = Z3.trail_line(f["p4h"], f["sw4h"], c4, 1)
    a4c = f["p4h"]["atr"].astype(float)
    df = daily_flags(f)

    def flag(key: str) -> np.ndarray:
        return E.asof(g, df["ct"], df[key]) == 1.0

    up200, slope, dow = flag("above200"), flag("slope"), flag("dow")
    run10 = np.nan_to_num(E.asof(g, df["ct"], df["run"])) >= 10
    wup = E.asof(g, df["wct"], df["wup"]) == 1.0
    btc = E.asof(g, btc_up[0], btc_up[1]) == 1.0
    gate = {"G0": np.ones(len(g), bool), "G1": up200, "G2": wup, "G3": btc, "G4": slope, "G5": dow, "G6": run10,
            "G7": up200 & btc, "G8": slope & btc, "G9": wup & btc}
    with np.errstate(invalid="ignore"):
        ok = (np.isfinite(top) & (a1 > 0) & (px - top >= 0.25 * a1) & (px - top <= a4) & ((hi16 - px) / a1 < 1.5)
              & (reg == 1) & (g >= lo) & (g < hi))
    out, recent = [], []
    for k in np.flatnonzero(ok):
        j0 = gmin[k]
        if j0 >= len(t):
            continue
        recent = [(tt, z) for tt, z in recent if g[k] - tt < DAY]
        if any(abs(z - top[k]) <= S.Z2.DUP_ATR1 * a1[k] for _, z in recent):
            continue
        recent.append((g[k], top[k]))
        s_ = bot[k] - 1.0 * a1[k]
        if (S.MAKER * top[k] + S.TAKER * s_) / max(top[k] - s_, 1e-12) > 0.25:
            continue
        r, jf, jx = S.ladder_t(o, h, l, c, t, j0, np.array([top[k], 0.0, 0.0]), np.array([1.0, 0.0, 0.0]), False, 0.0, s_, 3,
                               0.0, 0.0, 24 * 60, top[k] + a4[k], 0, S.THROUGH, S.MAKER, S.TAKER, 15 * S.MIN, c4, trl, a4c)
        if np.isfinite(r) and jf >= 0:
            out.append(dict(sym=sym, side=1, period=label, t_fill=int(t[jf]), t_exit=int(t[min(jx, len(t) - 1)]), r=float(r),
                            **{x: bool(gate[x][k]) for x in GATES}))
    return out


def main() -> None:
    gctx = V.global_context()
    t0 = time.time()
    rows = []
    btc_up = None
    for s in S.SYMS:                                   # P0: per-symbol start, BTC first for G3
        Z3.WINDOWS["C0"] = (P0_START[s], P0_END)
        f = Z3.features(s, "C0", gctx)
        if s == "BTC":
            dfb = daily_flags(f)
            btc_up = (dfb["ct"], dfb["up50"])
        rows += events(s, f, US(P0_START[s]), US(P0_END), "p0", btc_up)
        print(f"P0 {s} {len(rows)} {time.time() - t0:.0f}s", flush=True)
        del f
    for w, pers in (("A", ("disc", "val1")), ("B", ("val2",))):
        btc_up = None
        for s in S.SYMS:
            f = Z3.features(s, w, gctx)
            if s == "BTC":
                dfb = daily_flags(f)
                btc_up = (dfb["ct"], dfb["up50"])
            for per in pers:
                lo, hi = S.PERIODS[per]
                rows += events(s, f, lo, hi, per, btc_up)
            print(f"{w} {s} {len(rows)} {time.time() - t0:.0f}s", flush=True)
            del f
    d = pl.DataFrame(rows).with_columns(year=pl.from_epoch("t_fill", time_unit="us").dt.year())
    d.write_parquet(os.path.join(S.OUT, "gate_events.parquet"))
    print("\n관문 · 구간별 (3묶음 · 묶음당 0.5 %): 거래 · 평균 R · 배수(청산 기준 낙폭)")
    res = []
    for gname in GATES:
        x = d.filter(pl.col(gname))
        r_, line = {"gate": gname}, []
        for per in ("p0", "disc", "val1", "val2"):
            a = B.book(x.filter(pl.col("period") == per), 0.005, 3)
            r_[per] = a
            line.append(f"{per} {a.get('n', 0)}건 {a.get('mean', float('nan')):+.3f}R ×{a.get('eq', float('nan')):.2f}({a.get('mdd', float('nan')):.0%})")
        y22 = B.book(x.filter(pl.col("year") == 2022), 0.005, 3)
        r_["y22"] = y22
        line.append(f"2022 {y22.get('n', 0)}건 {y22.get('mean', float('nan')):+.3f}R ×{y22.get('eq', float('nan')):.2f}")
        res.append(r_)
        print(f"  {gname}: " + " · ".join(line))
    b0 = res[0]
    print("\n판정(사전 고정):")
    for r_ in res[1:]:
        sel = r_["y22"].get("mean", -1) >= 0 and r_["disc"].get("mean", -1) > b0["disc"]["mean"]
        ok = sel and all(r_[p].get("mean", -1) > 0 and r_[p].get("mdd", 9) <= b0[p]["mdd"] for p in ("p0", "val1", "val2"))
        print(f"  {r_['gate']}: 발견 선택 {'예' if sel else '아니오'} → {'★ 해결' if ok else '미해결'}")


if __name__ == "__main__":
    main()
