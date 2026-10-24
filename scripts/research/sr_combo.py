"""A (4H trend score, size clip(1 + 2z, 0, 10)) + 4H failed-breakout fade (FAIL_FADE · buffer 2.0 ·
half at 1R + break-even + 3-bar trail, ridge size clip(1 + 2z, 0, 10)) on one equity curve.
Walk-forward OOS 2023-02..2025-03 (both sleeves' own quarterly refits) and the 2026 one-shot
(both frozen on research data). Risk per unit weight: A ∈ {1.5 %, 2 %}, fade ∈ {0, 0.5 %, 1 %}."""
import os, sys
import numpy as np, polars as pl
from sklearn.linear_model import RidgeCV
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("SR_TF", "240")
import edge_scan as E
from sr_report import wf_predict, FEATS, zmat
from sr_2026 import dedup
from score_model import compound
from final_2026 import rows_with_sig, matrix
MODE = "절반익절+본절+1H추적"


def a_rows_2026():
    train = rows_with_sig(pl.read_parquet(os.path.join(E.OUT, "feature_scan.parquet")))
    end = int(np.datetime64("2025-03-27", "us").astype(np.int64)); train = [r for r in train if r["t_exit"] < end]
    test = rows_with_sig(pl.read_parquet(os.path.join(E.OUT, "feature_scan_2026.parquet")))
    Xtr, Xte = matrix(train), matrix(test); mu = np.nanmean(Xtr, 0); sd = np.nanstd(Xtr, 0); sd[sd == 0] = 1
    m = RidgeCV(alphas=np.logspace(-1, 3, 30)).fit(np.nan_to_num((Xtr - mu) / sd), np.clip([r["net"] for r in train], -1.5, 3.5))
    s_tr = m.predict(np.nan_to_num((Xtr - mu) / sd)); s = m.predict(np.nan_to_num((Xte - mu) / sd))
    return [dict(t=r["t"], t_exit=r["t_exit"], net=r["net"], z=(x - s_tr.mean()) / s_tr.std()) for r, x in zip(test, s)]


def fade_rows(S, oos):
    d = S.filter((pl.col("scn") == "FAIL_FADE") & (pl.col("b") == 2.0) & (pl.col("mode") == MODE))
    d = d.with_columns(t=pl.col("t_entry"), tres=pl.col("t_exit"), t_exit=pl.max_horizontal(pl.col("t_exit"), pl.col("t_entry") + 1))
    if oos:
        p = wf_predict(d, "net", "tres", "ridge")
        return [dict(t=r["t"], t_exit=r["t_exit"], net=r["net"], z=r["z"]) for r in p.to_dicts()]
    return d


def run(a, f, label, years):
    print(label)
    for ra in (0.015, 0.02):
        for rf in (0.0, 0.005, 0.01):
            rows = [dict(r, w=float(np.clip(1 + 2 * r["z"], 0, 10)) * ra / 0.01) for r in a]
            rows += [dict(r, w=float(np.clip(1 + 2 * r["z"], 0, 10)) * rf / 0.01) for r in f]
            eq, mdd = compound(rows, 0.01)
            yr = f" (연 {eq ** (1 / years) - 1:+.0%})" if years else ""
            print(f"  A {ra:.1%} + 돌파실패 {rf:.1%}: {(eq - 1) * 100:+7.0f}%{yr} 낙폭 {mdd:.0%}")


def main():
    S = dedup(pl.read_parquet(os.path.join(E.OUT, "sr_scenarios_tf240.parquet")))
    a = [dict(t=r["t"], t_exit=r["t_exit"], net=r["net"], z=r["z"]) for r in pl.read_parquet(os.path.join(E.OUT, "score_wf_oos.parquet")).to_dicts()]
    f = fade_rows(S, True); f = [r for r in f if r["t"] < int(np.datetime64("2025-03-26", "us").astype(np.int64))]
    run(a, f, "학습 안 쓴 2023-02..2025-03 (2.15년):", (np.datetime64("2025-03-26") - np.datetime64("2023-02-01")).astype(int) / 365)
    tr = S.filter(pl.col("t_exit") < int(np.datetime64("2025-03-27", "us").astype(np.int64)))
    tr = tr.filter((pl.col("scn") == "FAIL_FADE") & (pl.col("b") == 2.0) & (pl.col("mode") == MODE))
    te = dedup(pl.read_parquet(os.path.join(E.OUT, "sr_scenarios_tf240_2026.parquet")))
    te = te.filter((pl.col("scn") == "FAIL_FADE") & (pl.col("b") == 2.0) & (pl.col("mode") == MODE))
    m = RidgeCV(alphas=np.logspace(-1, 3, 30)).fit(zmat(tr, FEATS, tr), np.clip(tr["net"].to_numpy(), -1.5, 3.5))
    ptr = m.predict(zmat(tr, FEATS, tr)); p = m.predict(zmat(te, FEATS, tr))
    f26 = [dict(t=r["t_entry"], t_exit=max(r["t_exit"], r["t_entry"] + 1), net=r["net"], z=(x - ptr.mean()) / ptr.std()) for r, x in zip(te.to_dicts(), p)]
    run(a_rows_2026(), f26, "2026-05-15..10-19 (157일, 1회 확인):", None)


if __name__ == "__main__":
    main()
