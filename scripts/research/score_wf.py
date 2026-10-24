"""Walk-forward situation score (2026-10-21). Base = every trade of the five 4H entry signals
(DON20, VOLBRK, SUPERTREND, MA, PISTOL; feature_scan rows), one position per symbol, none skipped by
the score. Each quarter from 2023-02-01 the ridge weights are refitted on the trades CLOSED before the
quarter start (expanding window, standardization on that training set) and applied to the quarter's
trades. Tier cut points = the training rows' own score terciles at refit time (point-in-time).
Pre-registered sizing schemes: A 0.5/1/1.5 · B 0.25/1/2 · C 0/1/2 · D clip(1 + z, 0, 3) with z
the score standardized by the training scores. Out-of-sample track 2023-02-01..2025-03-26."""
import os, sys
import numpy as np, polars as pl
from sklearn.linear_model import RidgeCV
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
from score_model import FEATS as BASE_FEATS, one_per_symbol, compound

SIGNALS = ["DON20", "VOLBRK", "SUPERTREND", "MA", "PISTOL"]
EXTRA = os.environ.get("WF_EXTRA", "").split(",") if os.environ.get("WF_EXTRA") else []
NEW = [x for x in os.environ.get("WF_NEW", "").split(",") if x]
FEATS = [f for f in BASE_FEATS if f != "is_vol"] + [f"sig_{s}" for s in SIGNALS] + EXTRA + [f"n_{x}" for x in NEW]
QUARTERS = (os.environ.get("WF_QUARTERS").split(",") if os.environ.get("WF_QUARTERS") else
            ["2023-02-01", "2023-05-01", "2023-08-01", "2023-11-01", "2024-02-01", "2024-05-01", "2024-08-01",
             "2024-11-01", "2025-02-01", "2025-03-27"])


def attach_new(rows, fname, names=None):
    """Unused-data factors (new_data_scan) as of each row's signal close, side-aligned (× +1 long / −1 short) → r["n_<f>"]."""
    names = NEW if names is None else names
    N = (fname if isinstance(fname, pl.DataFrame) else pl.read_parquet(os.path.join(E.OUT, fname))).sort(["sym", "t"])
    idx = {s_: N.filter(pl.col("sym") == s_) for s_ in N["sym"].unique().to_list()}
    tt = {s_: g["t"].to_numpy() for s_, g in idx.items()}; cols = {s_: {f: (g[f].to_numpy() if f in g.columns else np.full(g.height, np.nan)) for f in names} for s_, g in idx.items()}
    for r in rows:
        j = int(np.searchsorted(tt[r["sym"]], r["t"], side="right") - 1) if r["sym"] in tt else -1; sg = 1.0 if r["long"] else -1.0
        for f in names:
            v = cols[r["sym"]][f][j] if j >= 0 else np.nan
            r[f"n_{f}"] = None if not np.isfinite(v) else float(v) * (1.0 if f.endswith("_raw") else sg)
    return rows


def us(d):
    return int(np.datetime64(d, "us").astype(np.int64))


def main():
    df = pl.read_parquet(os.path.join(E.OUT, os.environ.get("WF_INPUT", "feature_scan.parquet")))
    rows = one_per_symbol(df.to_dicts())
    if NEW:
        attach_new(rows, os.environ.get("WF_NEW_FILE", "new_data_scan.parquet"))
    for r in rows:
        for s in SIGNALS:
            r[f"sig_{s}"] = r["signal"] == s
        v = r.get("btc_with")
        if v is not None and v == v:
            r["btc_abs"] = abs(v)
    X = np.array([[float(r[f]) if r[f] is not None else np.nan for f in FEATS] for r in rows])
    y = np.clip(np.array([r["net"] for r in rows]), -1.5, 3.5)
    t = np.array([r["t"] for r in rows]); te = np.array([r["t_exit"] for r in rows])
    oos = []
    for q0, q1 in zip(QUARTERS[:-1], QUARTERS[1:]):
        a, b = us(q0), us(q1)
        tr = te < a
        mu = np.nanmean(X[tr], axis=0); sd = np.nanstd(X[tr], axis=0); sd[sd == 0] = 1
        Z = np.nan_to_num((X - mu) / sd)
        if os.environ.get("WF_MODEL") == "hgb":  # nonlinear check, fixed pre-registered settings (no tuning)
            from sklearn.ensemble import HistGradientBoostingRegressor
            m = HistGradientBoostingRegressor(max_depth=3, learning_rate=0.05, max_iter=150, min_samples_leaf=40, l2_regularization=1.0, random_state=0).fit(Z[tr], y[tr])
        else:
            m = RidgeCV(alphas=np.logspace(-1, 3, 30)).fit(Z[tr], y[tr])
        s_tr = m.predict(Z[tr]); c1, c2 = np.quantile(s_tr, [1 / 3, 2 / 3]); smu, ssd = s_tr.mean(), s_tr.std() or 1
        for i in np.nonzero((t >= a) & (t < b))[0]:
            sc = float(m.predict(Z[i:i + 1])[0]); z = (sc - smu) / ssd
            tier = 2 if sc > c2 else (1 if sc > c1 else 0)
            oos.append(dict(rows[i], score=sc, z=z, tier=tier, q=q0))
    print("OOS trades:", len(oos))
    yv = np.array([r["net"] for r in oos]); sv = np.array([r["score"] for r in oos])
    print(f"OOS score vs realized R correlation: {np.corrcoef(sv, yv)[0, 1]:.3f}")
    for tier in (0, 1, 2):
        sel = [r["net"] for r in oos if r["tier"] == tier]
        print(f"  tier {tier}: n={len(sel)} mean {np.mean(sel):+.3f}R win {np.mean(np.array(sel) > 0):.0%}")
    schemes = {"equal": lambda r: 1.0, "A .5/1/1.5": lambda r: (0.5, 1.0, 1.5)[r["tier"]],
               "B .25/1/2": lambda r: (0.25, 1.0, 2.0)[r["tier"]], "C 0/1/2": lambda r: (0.0, 1.0, 2.0)[r["tier"]],
               "D 1+z": lambda r: float(np.clip(1 + r["z"], 0, 3)),
               "D cap4": lambda r: float(np.clip(1 + r["z"], 0, 4)), "D cap5": lambda r: float(np.clip(1 + r["z"], 0, 5)),
               "E 1+2z cap5": lambda r: float(np.clip(1 + 2 * r["z"], 0, 5))}
    years = (np.datetime64("2025-03-26") - np.datetime64("2023-02-01")).astype(int) / 365
    for name, f in schemes.items():
        rr = [dict(r, w=f(r)) for r in oos]
        line = []
        for risk in (0.01, 0.015, 0.02, 0.03):
            eq, mdd = compound(rr, risk)
            line.append(f"{risk:.0%} {(eq - 1) * 100:6.0f}% (yr {eq ** (1 / years) - 1:+.0%}, MDD {mdd:.0%})")
        print(f"{name:11s} | " + " | ".join(line))
    pl.DataFrame(oos).write_parquet(os.path.join(E.OUT, f"score_wf_oos{os.environ.get('WF_TAG', '')}.parquet"))
    print("by signal (OOS):")
    print(pl.DataFrame(oos).group_by("signal").agg(n=pl.len(), e=pl.col("net").mean(), tier2=(pl.col("tier") == 2).mean()).sort("signal"))


if __name__ == "__main__":
    main()
