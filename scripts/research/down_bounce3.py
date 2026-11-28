"""하락 반등 3차 — 상황 판단을 모델(HGB)로 (정민님 2026-10-28). 사전 등록 = session_20261028_zone3_presplit_engine.md §18.

Reads down_bounce2/outcomes.parquet (events x 42 executions, R with costs), adds point-in-time features per event,
picks ONE execution by expanding-window out-of-fold top-20 % mean R inside discovery, then validates only that one.

Usage (repo root):  python/.venv/Scripts/python.exe -X utf8 scripts/research/down_bounce3.py
"""
from __future__ import annotations

import math
import os
import sys
import time

import numpy as np
import polars as pl
from sklearn.ensemble import HistGradientBoostingRegressor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import down_bounce2 as D2  # noqa: E402

D1, Z5, Z3, E, V, Zs = D2.D1, D2.Z5, D2.Z3, D2.E, D2.V, D2.Zs
SYMS = Z3.SYMS
H, DAY = Z3.H, Z3.DAY
OUT = D2.OUT
FOLDS, TOP_Q = 5, 0.80
HGB = dict(max_iter=200, learning_rate=0.05, min_samples_leaf=40, random_state=0)   # unverified initial


def features(f: dict, ev: pl.DataFrame, btc: dict | None, gctx: dict) -> pl.DataFrame:
    m = f["m1"]
    t, o = m["t"], m["o"]
    it = ev["it"].to_numpy()
    ts = t[it]
    px = np.where(ev["fam"].to_numpy() == "Z", ev["top"].to_numpy(), o[it])
    p1, p4, pd_ = f["p1h"], f["p4h"], f["p1d"]
    n1 = np.searchsorted(p1["close_t"], ts, side="right") - 1
    n4 = np.searchsorted(p4["close_t"], ts, side="right") - 1
    nd = np.searchsorted(pd_["close_t"], ts, side="right") - 1
    a1, a4 = p1["atr"][n1], p4["atr"][n4]
    v1 = p1["v"]
    vmax3 = pl.Series(v1).rolling_max(3, min_samples=1).to_numpy()
    vmed7 = pl.Series(v1).rolling_median(168, min_samples=24).to_numpy()
    c1 = p1["c"]
    lag = lambda k: c1[np.maximum(n1 - k, 0)]  # noqa: E731
    oi = p1["oi"]
    with np.errstate(divide="ignore", invalid="ignore"):
        F = {"climax": vmax3[n1] / vmed7[n1], "rsi1h": p1["rsi"][n1], "rsi4h": p4["rsi"][n4],
             "dev4h": (V.ema(p4["c"], 20)[n4] - px) / a4, "d1dist": (px - V.ema(pd_["c"], 50)[nd]) / pd_["atr"][nd],
             "ret1h": (px - lag(1)) / a1, "ret4h": (px - lag(4)) / a1, "ret24h": (px - lag(24)) / a1, "vol": a1 / px,
             "oi4h": oi[n1] / oi[np.maximum(n1 - 4, 0)] - 1.0, "oi24h": oi[n1] / oi[np.maximum(n1 - 24, 0)] - 1.0,
             "fam_code": np.array([{"Z": 0, "C": 1, "O": 2, "V": 3}[x] for x in ev["fam"].to_list()], float),
             "zdist": np.where(ev["fam"].to_numpy() == "Z", 0.0, (px - ev["ref"].to_numpy()) / a1),
             "hour": (ts // H) % 24, "wday": ((ts // DAY) + 3) % 7, "sym_code": np.full(len(ts), float(SYMS.index(ev["sym"][0]))),
             "t_us": ts.astype(float)}
    side = np.ones(len(ts))
    fu_a, fu_v = Zs.load_series(ev["sym"][0], "funding_1m", "funding_rate_e8", "funding_time")
    pos = V.positioning_features(ev["sym"][0], ts, side, fu_a, fu_v)
    F["fund_pct"], F["ls_top_pct"], F["ls_glob_pct"] = pos["funding_pct90_side"], pos["ls_top_pct_side"], pos["ls_global_pct_side"]
    d1f = V.divergence_features(p1, f["sw1h"], ts, px, side, "1h")
    d4f = V.divergence_features(p4, f["sw4h"], ts, px, side, "4h")
    F["cvd1h"], F["cvddiv1h"], F["cvd4h"], F["cvddiv4h"] = d1f["cvd_div_1h"], d1f["cvd_divflag_1h"], d4f["cvd_div_4h"], d4f["cvd_divflag_4h"]
    dv_now, dv_24 = V.asof_s(gctx["dvol"], ts), V.asof_s(gctx["dvol"], ts - DAY)
    with np.errstate(divide="ignore", invalid="ignore"):
        F["dvol24"] = dv_now / dv_24 - 1.0
    if btc is not None:
        F["btc_dir4h"] = E.asof(ts, btc["ct4"], btc["dir4"])
        with np.errstate(divide="ignore", invalid="ignore"):
            F["btc_rel24"] = (px / lag(24) - 1.0) - E.asof(ts, btc["ct1"], btc["ret24"])
    return ev.with_columns(**{k: pl.Series(np.asarray(v, float)) for k, v in F.items()})


def btc_ctx(f: dict) -> dict:
    p1, p4 = f["p1h"], f["p4h"]
    c1 = p1["c"]
    return {"ct4": p4["close_t"], "dir4": p4["dir"], "ct1": p1["close_t"], "ret24": c1 / np.concatenate([np.full(24, np.nan), c1[:-24]]) - 1.0}


def tstat(r: np.ndarray) -> tuple[int, float, float]:
    n = len(r)
    if n < 3:
        return n, float("nan"), float("nan")
    sd = r.std(ddof=1)
    return n, float(r.mean()), float(r.mean() / sd * math.sqrt(n)) if sd > 0 else float("nan")


def main() -> None:
    t0 = time.time()
    gctx = V.global_context()
    oc = pl.read_parquet(os.path.join(OUT, "outcomes.parquet"))
    evk = ["sym", "period", "fam", "it"]
    ev_all = oc.select(evk + ["k", "ref", "top", "a1", "a4", "r1", "speed"]).unique(subset=evk, maintain_order=True)
    feats = []
    for w, pers in (("A", ("disc", "val1")), ("B", ("val2",))):
        fb = Z3.features("BTC", w, gctx)
        btc = btc_ctx(fb)
        for s in SYMS:
            f = fb if s == "BTC" else Z3.features(s, w, gctx)
            ev = ev_all.filter((pl.col("sym") == s) & pl.col("period").is_in(pers))
            if ev.height:
                feats.append(features(f, ev, None if s == "BTC" else btc, gctx))
            print(f"{w} {s} features {ev.height} {time.time() - t0:.0f}s", flush=True)
            if s != "BTC":
                del f
        del fb
    FE = pl.concat(feats, how="diagonal")
    fcols = [c for c in FE.columns if c not in evk + ["k", "ref", "top", "a1", "a4", "t_us", "r1", "speed"]]
    D = oc.join(FE.select(evk + fcols + ["t_us"]), on=evk, how="inner").with_columns(r1f=pl.col("r1").cast(pl.Float64))
    fcols = fcols + ["speed", "r1f"]
    print(f"특성 {len(fcols)}개: {fcols}")
    out = []
    for (en, sn, ex), g in D.group_by(["entry", "stop", "exit"], maintain_order=True):
        d = g.filter(pl.col("period") == "disc").sort("t_us")
        if d.height < 200:
            continue
        X, y = d.select(fcols).to_numpy(), d["R"].to_numpy()
        chunks = np.array_split(np.arange(d.height), FOLDS)   # time order (expanding window)
        oof_r = []
        for i in range(1, FOLDS):
            tr, te = np.concatenate(chunks[:i]), chunks[i]
            mdl = HistGradientBoostingRegressor(**HGB).fit(X[tr], y[tr])
            thr = np.quantile(mdl.predict(X[tr]), TOP_Q)
            oof_r.append(y[te][mdl.predict(X[te]) >= thr])
        n_, m_, t_ = tstat(np.concatenate(oof_r))
        out.append(dict(entry=en, stop=sn, exit=ex, n_disc=len(y), base_disc=float(y.mean()), oof_n=n_, oof_mean=m_, oof_t=t_))
    print("집행 후보", len(out))
    O = pl.DataFrame(out).sort("oof_mean", descending=True)
    O.write_parquet(os.path.join(OUT, "model_oof.parquet"))
    print("\n발견 구간 안 확장 창 OOF(상위 20 %) — 상위 10:")
    for r in O.head(10).iter_rows(named=True):
        print(f"  {r['entry']} {r['stop']} {r['exit']:4s}: 기준 {r['base_disc']:+.3f}R(n {r['n_disc']}) → OOF 상위 n {r['oof_n']} {r['oof_mean']:+.3f}R t {r['oof_t']:+.2f}")
    pick = O.filter(pl.col("oof_n") >= 30).row(0, named=True)
    g = D.filter((pl.col("entry") == pick["entry"]) & (pl.col("stop") == pick["stop"]) & (pl.col("exit") == pick["exit"]))
    d, v = g.filter(pl.col("period") == "disc").sort("t_us"), g.filter(pl.col("period") != "disc")
    mdl = HistGradientBoostingRegressor(**HGB).fit(d.select(fcols).to_numpy(), d["R"].to_numpy())
    thr = float(np.quantile(mdl.predict(d.select(fcols).to_numpy()), TOP_Q))
    pv = mdl.predict(v.select(fcols).to_numpy())
    sel = v.with_columns(pred=pl.Series(pv)).filter(pl.col("pred") >= thr)
    n_, m_, t_ = tstat(sel["R"].to_numpy())
    per = {p_: tstat(sel.filter(pl.col("period") == p_)["R"].to_numpy()) for p_ in ("val1", "val2")}
    nb, mb, tb = tstat(v["R"].to_numpy())
    found = n_ >= 40 and m_ > 0 and t_ >= 2.0 and all(x[0] < 10 or x[1] > 0 for x in per.values())
    print(f"\n고른 집행: {pick['entry']} {pick['stop']} {pick['exit']} (발견 OOF 상위 {pick['oof_mean']:+.3f}R)")
    print(f"검증 전체 기준선 n {nb} {mb:+.3f}R t {tb:+.2f} → 모델 상위 n {n_} {m_:+.3f}R t {t_:+.2f} "
          f"(24-25 n {per['val1'][0]} {per['val1'][1]:+.3f} · 26 n {per['val2'][0]} {per['val2'][1]:+.3f}) → {'★ 찾음' if found else '불합격'}")
    print(f"{time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
