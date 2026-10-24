"""TERDIEN score (2026-10-22, 정민님 "우리만의 지표, TERDIEN 지표"): A's walk-forward ridge score with the unused-data
factors added (new_data_scan, side-aligned) — every factor of the scan, no selection. OOS = score_wf with WF_NEW
(quarterly refit); 2026 = frozen on the research trades closed before 2025-03-27. Output: terdien_a_oos.parquet /
terdien_a_2026.parquet (sym, t, long, net, z). Run: WF_NEW=<all factors> py terdien_score.py"""
import os, sys
import numpy as np, polars as pl
from sklearn.linear_model import RidgeCV
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
import score_wf as W
from final_2026 import rows_with_sig

ALL_NEW = "kprem,kprem_chg,kprem_z,mprem,mprem_z,spx_5d,spx_20d,vix,vix_chg5,us10y_chg20,dxy_20d,cftc_lev,cftc_lev_chg,cftc_am,cftc_am_chg"
US = lambda d: int(np.datetime64(d, "us").astype(np.int64))


def matrix(rows):
    return np.array([[float(r[f]) if r.get(f) is not None else np.nan for f in W.FEATS] for r in rows])


def frozen_2026():
    train = rows_with_sig(pl.read_parquet(os.path.join(E.OUT, "feature_scan.parquet"))); train = [r for r in train if r["t_exit"] < US("2025-03-27")]
    test = rows_with_sig(pl.read_parquet(os.path.join(E.OUT, "feature_scan_2026.parquet")))
    W.attach_new(train, "new_data_scan.parquet"); W.attach_new(test, "new_data_scan_2026.parquet")
    Xtr, Xte = matrix(train), matrix(test); mu = np.nanmean(Xtr, 0); sd = np.nanstd(Xtr, 0); sd[~(sd > 0)] = 1
    m = RidgeCV(alphas=np.logspace(-1, 3, 30)).fit(np.nan_to_num((Xtr - mu) / sd), np.clip([r["net"] for r in train], -1.5, 3.5))
    s_tr = m.predict(np.nan_to_num((Xtr - mu) / sd)); s = m.predict(np.nan_to_num((Xte - mu) / sd))
    model = dict(feats=W.FEATS, new=W.NEW, mu=np.nan_to_num(mu).tolist(), sd=sd.tolist(), coef=m.coef_.tolist(), intercept=float(m.intercept_),
                 smu=float(s_tr.mean()), ssd=float(s_tr.std()), trained_until="2025-03-27", n_train=len(train))
    coef = sorted(zip(W.FEATS, m.coef_), key=lambda x: -abs(x[1]))
    print("가중치 상위:", [(f, round(c, 3)) for f, c in coef[:12]])
    return pl.DataFrame([dict(sym=r["sym"], t=r["t"], long=bool(r["long"]), net=r["net"], z=float((x - s_tr.mean()) / s_tr.std())) for r, x in zip(test, s)]), model


GRADES = [("상", 0.5, 99.0), ("중", -0.5, 0.5), ("하", -99.0, -0.5)]


def grade_stats(D):
    out = {}
    for g, lo, hi in GRADES:
        x = D.filter((pl.col("z") >= lo) & (pl.col("z") < hi))["net"].to_numpy()
        out[g] = dict(n=int(len(x)), mean_r=float(x.mean()) if len(x) else None, win=float((x > 0).mean()) if len(x) else None)
    return out


if __name__ == "__main__":
    assert W.NEW, "set WF_NEW"
    os.environ.setdefault("WF_TAG", "_terdien"); W.main()
    O = pl.read_parquet(os.path.join(E.OUT, f"score_wf_oos{os.environ['WF_TAG']}.parquet"))
    O.select(["sym", "t", "long", "net", "z"]).write_parquet(os.path.join(E.OUT, "terdien_a_oos.parquet"))
    T, model = frozen_2026(); T.write_parquet(os.path.join(E.OUT, "terdien_a_2026.parquet"))
    model["grades"] = dict(oos=grade_stats(O), y2026=grade_stats(T), cut=[[g, lo, hi] for g, lo, hi in GRADES])
    import json
    json.dump(model, open(os.path.join(E.ROOT, "data", "research_v3", "terdien_model.json"), "w", encoding="utf-8"), ensure_ascii=False)
    print("등급:", model["grades"])
    print(f"2026 {T.height}건 상관 {np.corrcoef(T['z'], T['net'])[0, 1]:+.3f}",
          T.with_columns(q=pl.col("z").qcut(3, labels=["하", "중", "상"])).group_by("q").agg(n=pl.len(), e=pl.col("net").mean()).sort("q").to_dicts())
