"""One-shot 2026-05-15..2026-10-19 check of the 4H support/resistance study (sr_scenarios SR_TF=240),
frozen before reading: cells FAIL_FADE · buffer 2.0 · {절반익절+본절+3R, 절반익절+본절+1H추적} (the two best
walk-forward cells), ridge on all research rows closed by 2025-03-27, size clip(1 + 2z, 0, 10), 1 % risk.
Also equal-size means of every buffer-2.0 cell, descriptive only."""
import os, sys
import numpy as np, polars as pl
from sklearn.linear_model import RidgeCV
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
from sr_report import FEATS, zmat
from score_model import compound


def dedup(S):
    return S.sort("kind", descending=True).unique(subset=["sym", "scn", "b", "mode", "t_entry"], keep="first").sort("t_entry")


def main():
    tr = dedup(pl.read_parquet(os.path.join(E.OUT, "sr_scenarios_tf240.parquet")))
    te = dedup(pl.read_parquet(os.path.join(E.OUT, "sr_scenarios_tf240_2026.parquet")))
    end = int(np.datetime64("2025-03-27", "us").astype(np.int64))
    tr = tr.filter(pl.col("t_exit") < end)
    print("2026 동일 물량 (손절 여유 2ATR):")
    print(te.filter(pl.col("b") == 2.0).group_by(["scn", "mode"]).agg(n=pl.len(), win=(pl.col("net") > 0).mean(), e=pl.col("net").mean()).sort(["scn", "mode"]))
    for mode in ("절반익절+본절+3R", "절반익절+본절+1H추적"):
        a = tr.filter((pl.col("scn") == "FAIL_FADE") & (pl.col("b") == 2.0) & (pl.col("mode") == mode))
        b = te.filter((pl.col("scn") == "FAIL_FADE") & (pl.col("b") == 2.0) & (pl.col("mode") == mode))
        m = RidgeCV(alphas=np.logspace(-1, 3, 30)).fit(zmat(a, FEATS, a), np.clip(a["net"].to_numpy(), -1.5, 3.5))
        ptr = m.predict(zmat(a, FEATS, a)); p = m.predict(zmat(b, FEATS, a)); z = (p - ptr.mean()) / ptr.std()
        c1, c2 = np.quantile(ptr, [1 / 3, 2 / 3]); y = b["net"].to_numpy()
        rows = [dict(r, t=r["t_entry"], t_exit=max(r["t_exit"], r["t_entry"] + 1)) for r in b.to_dicts()]
        eq0, md0 = compound([dict(r, w=1.0) for r in rows], 0.01)
        eq1, md1 = compound([dict(r, w=float(np.clip(1 + 2 * zz, 0, 10))) for r, zz in zip(rows, z)], 0.01)
        print(f"[{mode}] n={len(y)} 평균 {y.mean():+.3f}R | 점수 하위 {y[p <= c1].mean():+.3f} 중간 {y[(p > c1) & (p <= c2)].mean():+.3f} 상위 {y[p > c2].mean():+.3f}R "
              f"| 상관 {np.corrcoef(p, y)[0, 1]:+.3f} | 동일물량 1% {(eq0 - 1) * 100:+.0f}% (낙폭 {md0:.0%}) | 점수물량 1% {(eq1 - 1) * 100:+.0f}% (낙폭 {md1:.0%})")


if __name__ == "__main__":
    main()
