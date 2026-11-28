"""§22 2022형 손실 진단(구분 신호 24 규칙) + 혼합 청산(9) — 메이저 4종.
기준 전략 = 상승 장세 지지 눌림 롱 L5·S2·느린 접근·3묶음·묶음당 0.5 %. 같은 사건에 청산 4종을 계산해 둔다.

Usage (repo root):  python/.venv/Scripts/python.exe -X utf8 scripts/research/support_ladder_diag.py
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
import support_ladder_gate as G  # noqa: E402

Z3, Z5, E, V, Zs = S.Z3, S.Z5, S.E, S.V, S.Z3.Z
DAY, H = S.DAY, S.H
FEATS = ("dist_ath", "ema200", "w1gap", "rv_pct", "rsi_d", "rally30", "btc_ath", "btc_ret30", "fund_pct", "oi24", "ls_pct", "dvol_pct")
EXITS = ("TR", "R1", "RES", "H12")


def d1_series(f: dict) -> dict:
    d = f["p1d"]
    ct, c, h, l = d["close_t"], d["c"], d["h"], d["l"]
    hi365 = pl.Series(h).rolling_max(365, min_samples=60).to_numpy()
    lo30 = pl.Series(l).rolling_min(30, min_samples=10).to_numpy()
    e200 = V.ema(c, 200)
    r = np.diff(np.log(c), prepend=np.log(c[0]))
    rv = pl.Series(r).rolling_std(30, min_samples=20).to_numpy()
    rvp = np.full(len(c), np.nan)
    for i in range(len(c)):
        lo_ = max(0, i - 365)
        w = rv[lo_:i + 1]
        w = w[np.isfinite(w)]
        if len(w) >= 60 and np.isfinite(rv[i]):
            rvp[i] = float((w < rv[i]).mean())
    ret30 = c / np.concatenate([np.full(30, np.nan), c[:-30]]) - 1.0
    return {"ct": ct, "dist_ath": c / hi365 - 1.0, "ema200": np.where(np.arange(len(c)) >= 200, c / e200 - 1.0, np.nan),
            "rv_pct": rvp, "rsi_d": d["rsi"], "rally30": c / lo30 - 1.0, "ret30": ret30, "below200": (c < e200) & (np.arange(len(c)) >= 200)}


def events(sym: str, f: dict, lo: int, hi: int, label: str, btc: dict, gctx: dict) -> list[dict]:
    m = f["m1"]
    t, o, h, l, c = m["t"], m["o"], m["h"], m["l"], m["c"]
    g = f["bars15"]["close_t"].to_numpy().astype(np.int64)
    px = f["bars15"]["c"].to_numpy()
    a1 = E.asof(g, f["ts"], f["a1"])
    a4 = E.asof(g, f["p4h"]["close_t"], f["p4h"]["atr"])
    zz = Z3.zones_at(g, px, a4, *f["lv"], Z3.LIFE_MAX_US, Z3.MERGE_ATR4, Z3.MAJOR, Z3.SCAN_ATR4, True)
    top, bot, res = zz[:, 5], zz[:, 4], zz[:, 0]
    reg = Z5.regime(f, g)
    hi16 = pl.Series(px).rolling_max(16, min_samples=16).to_numpy()
    gmin = np.searchsorted(t, g, side="left")
    c4 = f["p4h"]["close_t"].astype(np.int64)
    trl = Z3.trail_line(f["p4h"], f["sw4h"], c4, 1)
    a4c = f["p4h"]["atr"].astype(float)
    ds = d1_series(f)
    gf = G.daily_flags(f)
    with np.errstate(invalid="ignore"):
        ok = (np.isfinite(top) & (a1 > 0) & (px - top >= 0.25 * a1) & (px - top <= a4) & ((hi16 - px) / a1 < 1.5)
              & (reg == 1) & (g >= lo) & (g < hi))
    idx = np.flatnonzero(ok)
    keep, recent = [], []
    for k in idx:
        recent = [(tt, z) for tt, z in recent if g[k] - tt < DAY]
        if any(abs(z - top[k]) <= S.Z2.DUP_ATR1 * a1[k] for _, z in recent):
            continue
        recent.append((g[k], top[k]))
        keep.append(k)
    if not keep:
        return []
    kk = np.array(keep)
    ts = g[kk]
    A = lambda key, src=ds: E.asof(ts, src["ct"], np.asarray(src[key], float))  # noqa: E731
    F = {"dist_ath": A("dist_ath"), "ema200": A("ema200"), "rv_pct": A("rv_pct"), "rsi_d": A("rsi_d"), "rally30": A("rally30"),
         "btc_ath": A("dist_ath", btc), "btc_ret30": A("ret30", btc)}
    wc = E.asof(ts, gf["wct"], gf["wup"])
    F["w1gap"] = wc * 2 - 1                               # +1 weekly close above EMA20, -1 below (sign feature)
    fu_a, fu_v = Zs.load_series(sym, "funding_1m", "funding_rate_e8", "funding_time")
    pos = V.positioning_features(sym, ts, np.ones(len(ts)), fu_a, fu_v)
    F["fund_pct"], F["ls_pct"] = pos["funding_pct90_side"], pos["ls_top_pct_side"]
    p1 = f["p1h"]
    n1 = np.searchsorted(p1["close_t"], ts, side="right") - 1
    with np.errstate(divide="ignore", invalid="ignore"):
        F["oi24"] = p1["oi"][n1] / p1["oi"][np.maximum(n1 - 24, 0)] - 1.0
    F["dvol_pct"] = V.rolling_pct(*gctx["dvol"], ts, 365 * DAY)
    bear = {"C_ema200": A("below200") == 1.0, "C_ath35": F["dist_ath"] <= -0.35, "C_btc200": A("below200", btc) == 1.0}
    out = []
    for q, k in enumerate(kk):
        j0 = gmin[k]
        if j0 >= len(t):
            continue
        s_ = bot[k] - 1.0 * a1[k]
        if (S.MAKER * top[k] + S.TAKER * s_) / max(top[k] - s_, 1e-12) > 0.25:
            continue
        p = np.array([top[k], 0.0, 0.0])
        w = np.array([1.0, 0.0, 0.0])
        tg = res[k] if np.isfinite(res[k]) and res[k] > top[k] else top[k] + 2 * (top[k] - s_)
        row = dict(sym=sym, period=label, stop_pct=float((top[k] - s_) / top[k]), **{x: float(F[x][q]) for x in FEATS}, **{x: bool(bear[x][q]) for x in bear})
        filled = True
        for xn, (kind, mr, tgt, hold) in {"TR": (3, 0.0, 0.0, 0), "R1": (0, 1.0, 0.0, 0), "RES": (1, 0.0, tg, 0), "H12": (2, 0.0, 0.0, 720)}.items():
            r, jf, jx = S.ladder_t(o, h, l, c, t, j0, p, w, False, 0.0, s_, kind, mr, tgt, 24 * 60, top[k] + a4[k], hold, S.THROUGH,
                                   S.MAKER, S.TAKER, 15 * S.MIN, c4, trl, a4c)
            if not (np.isfinite(r) and jf >= 0):
                filled = False
                break
            row[f"r_{xn}"], row[f"x_{xn}"], row["t_fill"] = float(r), int(t[min(jx, len(t) - 1)]), int(t[jf])
        if filled:
            out.append(row)
    return out


def run_book(x: pl.DataFrame, rcol: str, xcol: str) -> dict:
    y = x.select("sym", "t_fill", pl.col(rcol).alias("r"), pl.col(xcol).alias("t_exit")).with_columns(side=pl.lit(1))
    return B.book(y, 0.005, 3)


def summary(x: pl.DataFrame, rcol: str = "r_TR", xcol: str = "x_TR") -> dict:
    out = {p: run_book(x.filter(pl.col("period") == p), rcol, xcol) for p in ("p0", "disc", "val1", "val2")}
    out["y22"] = run_book(x.filter(pl.col("year") == 2022), rcol, xcol)
    return out


def fmt(s: dict) -> str:
    return " · ".join(f"{p} {s[p].get('n', 0)}건 {s[p].get('mean', float('nan')):+.3f}R ×{s[p].get('eq', float('nan')):.2f}({s[p].get('mdd', float('nan')):.0%})"
                      for p in ("p0", "disc", "val1", "val2", "y22"))


def judge(s: dict, b0: dict) -> tuple[bool, bool]:
    sel = s["y22"].get("mean", -1) >= 0 and s["disc"].get("mean", -1) > b0["disc"]["mean"]
    ok = sel and all(s[p].get("mean", -1) > 0 and s[p].get("mdd", 9) <= b0[p]["mdd"] for p in ("p0", "val1", "val2"))
    return sel, ok


def main() -> None:
    gctx = V.global_context()
    t0 = time.time()
    rows = []
    for win, plan in (("C0", None), ("A", ("disc", "val1")), ("B", ("val2",))):
        btc = None
        for s in S.SYMS:
            if win == "C0":
                Z3.WINDOWS["C0"] = (G.P0_START[s], G.P0_END)
            f = Z3.features(s, win, gctx)
            if s == "BTC":
                btc = d1_series(f)
            if win == "C0":
                rows += events(s, f, S.US(G.P0_START[s]), S.US(G.P0_END), "p0", btc, gctx)
            else:
                for per in plan:
                    lo, hi = S.PERIODS[per]
                    rows += events(s, f, lo, hi, per, btc, gctx)
            print(f"{win} {s} {len(rows)} {time.time() - t0:.0f}s", flush=True)
            del f
    d = pl.DataFrame(rows).with_columns(year=pl.from_epoch("t_fill", time_unit="us").dt.year())
    d.write_parquet(os.path.join(S.OUT, "diag_events.parquet"))
    b0 = summary(d)
    print(f"\n기준 G0(추적): {fmt(b0)}")
    disc = d.filter(pl.col("period") == "disc")
    print("\nA. 구분 신호(발견 구간 1/3 경계 고정, 한쪽 1/3 제외):")
    found = []
    for ft in FEATS:
        v = disc[ft].drop_nans().drop_nulls().to_numpy()
        if len(v) < 30:
            continue
        q1, q2 = np.quantile(v, [1 / 3, 2 / 3])
        # 2022 vs other years: mean of the feature, for orientation only
        for side, cond in (("아래 1/3 제외", pl.col(ft) >= q1), ("위 1/3 제외", pl.col(ft) <= q2)):
            x = d.filter(cond & pl.col(ft).is_not_nan())
            s_ = summary(x)
            sel, ok = judge(s_, b0)
            found.append((ft, side, ok))
            print(f"  {ft:9s} {side} ({q1:+.3f} / {q2:+.3f}): {fmt(s_)}{'  ← 발견 선택' if sel else ''}{'  ★ 해결' if ok else ''}")
    print("\nB. 혼합 청산(약세 맥락에서만 짧은 청산, 나머지 추적):")
    for ctx in ("C_ema200", "C_ath35", "C_btc200"):
        for xn in ("R1", "RES", "H12"):
            y = d.with_columns(r_mix=pl.when(pl.col(ctx)).then(pl.col(f"r_{xn}")).otherwise(pl.col("r_TR")),
                               x_mix=pl.when(pl.col(ctx)).then(pl.col(f"x_{xn}")).otherwise(pl.col("x_TR")))
            s_ = summary(y, "r_mix", "x_mix")
            sel, ok = judge(s_, b0)
            print(f"  {ctx} → {xn}: {fmt(s_)}{'  ← 발견 선택' if sel else ''}{'  ★ 해결' if ok else ''}")
    print(f"\n{time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
