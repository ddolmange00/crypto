"""Report for sr_scenarios (pre-registered with it).
  1. base rates — touch outcome (BREAK / HOLD / NONE) by level kind and 4H trend alignment; failed share.
  2. prediction — walk-forward (score_wf quarters, expanding, trained on touches resolved before the
     quarter) logistic regression BREAK-vs-HOLD and FAILED-vs-held-break; OOS AUC overall.
  3. P&L grid — per (scenario, stop buffer, management): discovery / validation n, win, mean net R
     (duplicates at one entry minute from overlapping levels collapse to the highest-rank level).
  4. walk-forward score — per cell, ridge on net R (clipped −1.5..3.5) refitted each quarter; OOS corr,
     tercile means, compounding with size clip(1 + 2z, 0, 10) and equal size at 1 % risk."""
import os, sys
import numpy as np, polars as pl
from sklearn.linear_model import LogisticRegression, RidgeCV
from sklearn.metrics import roc_auc_score
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
from score_wf import QUARTERS, us
from score_model import compound
SUF = "" if os.environ.get("SR_TF", "60") == "60" else "_tf" + os.environ["SR_TF"]

FEATS = ["kind", "touches_prior", "lv_age_h", "tr4", "tr1d", "stretch4", "approach", "vol1h", "cvd1", "cvd4", "oi4", "oi24",
         "oi_with", "fund", "topls", "gls", "dvol", "squeeze", "room", "rsi1", "macd1", "long"]


def zmat(df, cols, ref):
    X = df.select([pl.col(c).cast(pl.Float64) for c in cols]).to_numpy(); Xr = ref.select([pl.col(c).cast(pl.Float64) for c in cols]).to_numpy()
    mu = np.nanmean(Xr, axis=0); sd = np.nanstd(Xr, axis=0); sd[~(sd > 0)] = 1
    return np.nan_to_num((X - mu) / sd)


def wf_predict(df, ycol, tcol, kind):
    preds = []
    for q0, q1 in zip(QUARTERS[:-1], QUARTERS[1:]):
        a, b = us(q0), us(q1)
        tr = df.filter(pl.col(tcol) < a - 3 * 86400 * 10**6); te = df.filter((pl.col("t") >= a) & (pl.col("t") < b))
        if tr.height < 200 or te.height == 0:
            continue
        Ztr, Zte = zmat(tr, FEATS, tr), zmat(te, FEATS, tr)
        y = tr[ycol].to_numpy()
        if kind == "logit":
            m = LogisticRegression(C=0.1, max_iter=2000).fit(Ztr, y); p = m.predict_proba(Zte)[:, 1]; ptr = m.predict_proba(Ztr)[:, 1]
        else:
            m = RidgeCV(alphas=np.logspace(-1, 3, 30)).fit(Ztr, np.clip(y, -1.5, 3.5)); p = m.predict(Zte); ptr = m.predict(Ztr)
        c1, c2 = np.quantile(ptr, [1 / 3, 2 / 3])
        preds.append(te.with_columns(p=pl.Series(p), z=pl.Series((p - ptr.mean()) / (ptr.std() or 1)),
                                     tier=pl.Series(np.where(p > c2, 2, np.where(p > c1, 1, 0)))))
    return pl.concat(preds) if preds else None


def main():
    pl.Config.set_tbl_rows(100); pl.Config.set_tbl_width_chars(220); pl.Config.set_float_precision(3)
    T = pl.read_parquet(os.path.join(E.OUT, f"sr_touches{SUF}.parquet"))
    T = T.sort("kind", descending=True).unique(subset=["sym", "t", "approach_side"], keep="first").sort("t")
    print("1. 닿음 결과 비율 (레벨 종류별):")
    print(T.group_by(["kind_name", "window"]).agg(n=pl.len(), 돌파=(pl.col("outcome") == "BREAK").mean(), 반등=(pl.col("outcome") == "HOLD").mean(),
          돌파중실패=(pl.col("failed").sum() / (pl.col("outcome") == "BREAK").sum())).sort(["kind_name", "window"]))
    print("   4H 추세가 돌파 방향과 같음(+1) / 반대(−1):")
    print(T.group_by(["tr4", "window"]).agg(n=pl.len(), 돌파=(pl.col("outcome") == "BREAK").mean(),
          돌파중실패=(pl.col("failed").sum() / (pl.col("outcome") == "BREAK").sum())).sort(["tr4", "window"]))
    bh = T.filter(pl.col("outcome").is_in(["BREAK", "HOLD"])).with_columns(y=(pl.col("outcome") == "BREAK").cast(pl.Int8), tres=pl.col("t"))
    pr = wf_predict(bh, "y", "tres", "logit")
    print(f"2. 돌파 vs 반등 예측 (분기 재학습, 학습 안 쓴 구간 {pr.height}건): AUC {roc_auc_score(pr['y'], pr['p']):.3f}")
    print(pr.group_by("tier").agg(n=pl.len(), 실제돌파=pl.col("y").mean()).sort("tier"))
    br = T.filter(pl.col("outcome") == "BREAK").with_columns(y=pl.col("failed").cast(pl.Int8), tres=pl.col("t"))
    pf = wf_predict(br, "y", "tres", "logit")
    print(f"   돌파 실패 예측 ({pf.height}건): AUC {roc_auc_score(pf['y'], pf['p']):.3f}")
    print(pf.group_by("tier").agg(n=pl.len(), 실제실패=pl.col("y").mean()).sort("tier"))

    S = pl.read_parquet(os.path.join(E.OUT, f"sr_scenarios{SUF}.parquet"))
    S = S.sort("kind", descending=True).unique(subset=["sym", "scn", "b", "mode", "t_entry"], keep="first").sort("t_entry")
    keys = ["scn", "b", "mode"]
    g = S.group_by(keys + ["window"]).agg(n=pl.len(), win=(pl.col("net") > 0).mean(), e=pl.col("net").mean(), g=pl.col("gross").mean(), R_atr=pl.col("R_atr").median())
    w = g.pivot(on="window", index=keys, values=["n", "win", "e", "g", "R_atr"]).sort(keys)
    print("3. 상황 × 손절 여유 × 관리 (건당 net R):")
    print(w.select(keys + ["n_disc", "n_val", "R_atr_disc", "g_disc", "g_val", "e_disc", "e_val"]))
    print("   두 기간 모두 양수:", w.filter((pl.col("e_disc") > 0) & (pl.col("e_val") > 0)).height, "/", w.height)

    print("4. 분기 재학습 점수 (학습 안 쓴 2023-02..2025-03):")
    years = (np.datetime64("2025-03-26") - np.datetime64("2023-02-01")).astype(int) / 365
    out = []
    for (scn, b, mode), d in S.group_by(keys):
        d = d.with_columns(t=pl.col("t_entry"), tres=pl.col("t_exit"), t_exit=pl.max_horizontal(pl.col("t_exit"), pl.col("t_entry") + 1))
        p = wf_predict(d, "net", "tres", "ridge")
        if p is None or p.height < 60:
            continue
        y = p["net"].to_numpy()
        rows = p.to_dicts()
        eq_e, mdd_e = compound([dict(r, w=1.0) for r in rows], 0.01)
        eq_s, mdd_s = compound([dict(r, w=float(np.clip(1 + 2 * r["z"], 0, 10))) for r in rows], 0.01)
        out.append(dict(scn=scn, b=b, mode=mode, n=p.height, corr=float(np.corrcoef(p["p"].to_numpy(), y)[0, 1]),
                        e_all=float(y.mean()), t0=float(y[p["tier"].to_numpy() == 0].mean()), t2=float(y[p["tier"].to_numpy() == 2].mean()),
                        equal_1pct=f"{(eq_e - 1) * 100:+.0f}% (낙폭 {mdd_e:.0%})", score_1pct=f"{(eq_s - 1) * 100:+.0f}% (연 {eq_s ** (1 / years) - 1:+.0%}, 낙폭 {mdd_s:.0%})"))
    print(pl.DataFrame(out).sort(["scn", "b", "mode"]))


if __name__ == "__main__":
    main()
