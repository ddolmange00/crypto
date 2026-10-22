"""Weighted situation score (2026-10-21, 정민님 "AND로 덕지덕지 붙이지 말고 상황 판단에 가중치"): every base trade
(DON20 / VOLBRK 4H breakouts, feature_scan rows) is taken; a ridge regression fitted on the
DISCOVERY trades maps standardized point-in-time features to expected net R; the size multiplier is
fixed in advance by score tercile (cut points from the discovery scores): top 1.5×, middle 1×,
bottom 0.5× (no trade is skipped, so the position path is the base system's — no ordering
artefact). Validation trades use the discovery weights and cut points unchanged."""
import os, sys
import numpy as np, polars as pl
from sklearn.linear_model import RidgeCV
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
import trend_k4_grid as G

FEATS = ["macd_with", "macd_rising", "vwap_with", "adx", "squeeze", "chop", "vol_spike", "cvd_with", "taker_ratio",
         "top_ls_chg", "global_ls", "funding_pct", "xv_fund", "xv_oi_chg", "dvol", "dvol_chg", "fear_greed", "stable_30d",
         "macro_near", "fvg_with", "crowd", "oi_up", "rsi_hot", "is_vol", "long"]


def one_per_symbol(rows):
    keep, busy = [], {}
    for r in sorted(rows, key=lambda r: r["t"]):
        if r["t"] < busy.get(r["sym"], 0):
            continue
        busy[r["sym"]] = r["t_exit"]; keep.append(r)
    return keep


def compound(rows, risk, start=None):
    rows = [r for r in rows if start is None or r["t"] >= start]
    ev = sorted([(r["t"], 1, i) for i, r in enumerate(rows)] + [(r["t_exit"], 0, i) for i, r in enumerate(rows)])
    eq = 1.0; peak = 1.0; mdd = 0.0; st = {}
    for _, k, i in ev:
        if k == 1:
            st[i] = eq * risk * rows[i]["w"]
        else:
            eq = max(1e-9, eq + st.pop(i) * rows[i]["net"])
        peak = max(peak, eq); mdd = max(mdd, 1 - eq / peak)
    return eq, mdd


def main():
    df = pl.read_parquet(os.path.join(E.OUT, "feature_scan.parquet")).with_columns(is_vol=pl.col("signal") == "VOLBRK")
    rows = one_per_symbol(df.to_dicts())
    X = np.array([[float(r[f]) if r[f] is not None else np.nan for f in FEATS] for r in rows])
    y = np.array([r["net"] for r in rows])
    split = int(np.datetime64(E.SPLIT, "us").astype(np.int64))
    dmask = np.array([r["t"] < split for r in rows])
    mu = np.nanmean(X[dmask], axis=0); sd = np.nanstd(X[dmask], axis=0); sd[sd == 0] = 1
    Z = np.nan_to_num((X - mu) / sd)
    yc = np.clip(y, -1.5, 3.5)
    m = RidgeCV(alphas=np.logspace(-1, 3, 30)).fit(Z[dmask], yc[dmask])
    s = m.predict(Z)
    q1, q2 = np.quantile(s[dmask], [1 / 3, 2 / 3])
    for r, sc in zip(rows, s):
        r["score"] = float(sc); r["w"] = 1.5 if sc > q2 else (1.0 if sc > q1 else 0.5)
    print(f"ridge alpha {m.alpha_:.1f}; weights (standardized, + = better):")
    for f, w in sorted(zip(FEATS, m.coef_), key=lambda x: -abs(x[1])):
        print(f"  {f:12s} {w:+.3f}")
    v = ~dmask
    ic_d = np.corrcoef(s[dmask], y[dmask])[0, 1]; ic_v = np.corrcoef(s[v], y[v])[0, 1]
    print(f"score vs realized R correlation: discovery {ic_d:.3f} | validation {ic_v:.3f}")
    for name, msk in (("disc", dmask), ("val", v)):
        for tier, lo, hi in (("bottom", -np.inf, q1), ("middle", q1, q2), ("top", q2, np.inf)):
            sel = msk & (s > lo) & (s <= hi)
            print(f"  {name} {tier:6s} n={sel.sum():3d} mean net {y[sel].mean():+.3f}R")
    eq_rows = [dict(r, w=1.0) for r in rows]
    for risk in (0.02, 0.03, 0.04, 0.05):
        a = compound(eq_rows, risk); b = compound(rows, risk)
        av = compound(eq_rows, risk, split); bv = compound(rows, risk, split)
        print(f"risk {risk:.0%}: equal {(a[0]-1)*100:6.0f}% (MDD {a[1]:.0%}) | scored {(b[0]-1)*100:6.0f}% (MDD {b[1]:.0%}) "
              f"|| validation only: equal {(av[0]-1)*100:5.0f}% | scored {(bv[0]-1)*100:5.0f}% (MDD {bv[1]:.0%})")
    pl.DataFrame(rows).write_parquet(os.path.join(E.OUT, "score_model_trades.parquet"))


if __name__ == "__main__":
    main()
