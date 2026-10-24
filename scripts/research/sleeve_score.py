"""Walk-forward score sizing for the 1H-signal (H1SIG) and up-regime-short (SHU) sleeves (2026-10-22). Same recipe as
sig_score (A's score_wf): point-in-time features at entry + cell one-hot, ridge on net R clipped −1.5..3.5, refit each
quarter on trades closed before it (expanding), z standardized by training scores; 2026 frozen on trades closed before
2025-03-27. Output: sleeve_score_oos.parquet / sleeve_score_2026.parquet (sl, sym, t, z)."""
import json, os, sys
import numpy as np, polars as pl, duckdb
from sklearn.linear_model import RidgeCV
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import combo_lab as C
import edge_scan as E
from feature_scan import features_for, load_json_rows, series, LAKE
from score_model import FEATS as BASE_FEATS
from score_wf import QUARTERS, us

FEATS = [f for f in BASE_FEATS if f not in ("is_vol", "fvg_with", "crowd", "oi_up", "rsi_hot")]


def raw_rows(tag):
    if not tag:
        C.LO, C.HI = 0, us("2025-03-27")
    out = {"H1SIG": C.h1(tag), "SHU": C.shu(tag)}
    C.LO, C.HI = us("2023-02-01"), us("2025-03-26")
    return out


def ext_series():
    dv = load_json_rows(os.path.join(LAKE, "options", "dvol_btc.v1.json")); fg = load_json_rows(os.path.join(LAKE, "sentiment", "fear_greed.v1.json"))
    st = load_json_rows(os.path.join(LAKE, "liquidity", "stablecoin_supply.v1.json")); mc = json.load(open(os.path.join(LAKE, "macro", "macro_calendar.v1.json")))["events"]
    ext = {}
    ext["dvol_t"], ext["dvol_v"] = series(dv, "at_us", "close_e8"); ext["fg_t"], ext["fg_v"] = series(fg, "at_us", "value", avail="available_at_us")
    ext["st_t"], ext["st_v"] = series(st, "at_us", "total_circulating_usd_e8", avail="available_at_us")
    ext["macro_t"] = np.sort(np.array([e.get("release_at_us") or e.get("at_us") for e in mc if (e.get("release_at_us") or e.get("at_us"))], dtype=np.int64))
    return ext


def featurize(rows, ext, con):
    out = []
    for s in E.SYMBOLS:
        tr = [dict(r) for r in rows if r["sym"] == s]
        if tr:
            out += features_for(s, tr, con, ext)
    return sorted(out, key=lambda r: r["t"])


def X(rows):
    return np.array([[float(r[f]) if r.get(f) is not None else np.nan for f in FEATS] for r in rows])


def fit(Xr, y):
    mu = np.nanmean(Xr, 0); sd = np.nanstd(Xr, 0); sd[~(sd > 0)] = 1
    Z = np.nan_to_num((Xr - mu) / sd); m = RidgeCV(alphas=np.logspace(-1, 3, 30)).fit(Z, y); s = m.predict(Z)
    return lambda A: (m.predict(np.nan_to_num((A - mu) / sd)) - s.mean()) / (s.std() or 1)


def main():
    ext = ext_series(); con = duckdb.connect(); R = {k: featurize(v, ext, con) for k, v in raw_rows("").items()}
    os.environ["EDGE_START"] = "2026-05-15"; E.START, E.END = "2026-05-15", "2026-10-19"
    T = {k: featurize(v, ext, con) for k, v in raw_rows("_2026").items()}
    oos, y26 = [], []
    for sl, rows in R.items():
        Xr = X(rows); y = np.clip([r["net"] for r in rows], -1.5, 3.5); te = np.array([r["t_exit"] for r in rows]); t = np.array([r["t"] for r in rows])
        for q0, q1 in zip(QUARTERS[:-1], QUARTERS[1:]):
            a, b = us(q0), us(q1); tr = te < a; idx = np.nonzero((t >= a) & (t < b))[0]
            if tr.sum() < 60 or not len(idx):
                continue
            z = fit(Xr[tr], y[tr])(Xr[idx])
            oos += [dict(sl=sl, sym=rows[i]["sym"], t=int(rows[i]["t"]), net=float(rows[i]["net"]), z=float(v)) for i, v in zip(idx, z)]
        tr = te < us("2025-03-27"); z = fit(Xr[tr], y[tr])(X(T[sl]))
        y26 += [dict(sl=sl, sym=r["sym"], t=int(r["t"]), net=float(r["net"]), z=float(v)) for r, v in zip(T[sl], z)]
    for name, rows in (("oos", oos), ("2026", y26)):
        D = pl.DataFrame(rows); D.write_parquet(os.path.join(E.OUT, f"sleeve_score_{name}.parquet"))
        for sl in ("H1SIG", "SHU"):
            g = D.filter(pl.col("sl") == sl)
            print(name, sl, g.height, f"상관 {np.corrcoef(g['z'], g['net'])[0, 1]:+.3f}",
                  g.with_columns(q=pl.col("z").qcut(3, labels=["하", "중", "상"])).group_by("q").agg(n=pl.len(), e=pl.col("net").mean()).sort("q").to_dicts())


if __name__ == "__main__":
    main()
