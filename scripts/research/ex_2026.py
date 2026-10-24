"""One-shot check of the exhaustion rules (wf_exhaust) on 2026-05-15..2026-10-19 (the window final_2026
already used once; it was not used to choose these rules). Frozen before reading: the ridge score as
final_2026 (fit on all research trades closed by 2025-03-27), EX z-stats and tercile cuts from those
same training trades, base size clip(1 + 2z, 0, 10), rules none / SKIP / HALF / TILT (1.5, 1, 0.5)."""
import os, sys
import numpy as np, polars as pl
from sklearn.linear_model import RidgeCV
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
from final_2026 import rows_with_sig, matrix
from exhaust_scan import feats
from wf_exhaust import COMP, ex_value
from score_model import compound


def main():
    train = rows_with_sig(pl.read_parquet(os.path.join(E.OUT, "feature_scan.parquet")))
    end_us = int(np.datetime64("2025-03-27", "us").astype(np.int64))
    train = [r for r in train if r["t_exit"] < end_us]
    raw = pl.read_parquet(os.path.join(E.OUT, "feature_scan_2026.parquet")).with_columns(pl.col("long").cast(pl.Boolean))
    rows = []
    for s in E.SYMBOLS:
        rows += feats(s, raw.filter(pl.col("sym") == s).to_dicts())
    test = rows_with_sig(pl.DataFrame(rows, infer_schema_length=None))
    Xtr, Xte = matrix(train), matrix(test)
    ytr = np.clip(np.array([r["net"] for r in train]), -1.5, 3.5)
    mu = np.nanmean(Xtr, axis=0); sd = np.nanstd(Xtr, axis=0); sd[sd == 0] = 1
    m = RidgeCV(alphas=np.logspace(-1, 3, 30)).fit(np.nan_to_num((Xtr - mu) / sd), ytr)
    s_tr = m.predict(np.nan_to_num((Xtr - mu) / sd)); smu, ssd = s_tr.mean(), s_tr.std()
    s_te = m.predict(np.nan_to_num((Xte - mu) / sd))
    stats = {}
    for f, _ in COMP:
        x = np.array([r[f] for r in train if r.get(f) is not None and r[f] == r[f]], float); stats[f] = (x.mean(), x.std() or 1.0)
    c1, c2 = np.quantile([ex_value(r, stats) for r in train], [1 / 3, 2 / 3])
    for r, sc in zip(test, s_te):
        r["z"] = (sc - smu) / ssd; e = ex_value(r, stats); r["ex_tier"] = 0 if e <= c1 else (1 if e <= c2 else 2)
    d = pl.DataFrame(test)
    print("2026 끝물 3분위별:", d.group_by("ex_tier").agg(n=pl.len(), win=(pl.col("net") > 0).mean(), e=pl.col("net").mean()).sort("ex_tier").to_dicts())
    rules = {"없음": lambda r: 1.0, "끝물 건너뜀": lambda r: 0.0 if r["ex_tier"] == 2 else 1.0,
             "끝물 절반": lambda r: 0.5 if r["ex_tier"] == 2 else 1.0, "끝물 절반·초입 1.5배": lambda r: (1.5, 1.0, 0.5)[r["ex_tier"]]}
    for n, f in rules.items():
        rr = [dict(r, w=float(np.clip(1 + 2 * r["z"], 0, 10)) * f(r)) for r in test]
        line = []
        for risk in (0.01, 0.02, 0.03):
            eq, mdd = compound(rr, risk); line.append(f"{risk:.0%} {(eq - 1) * 100:+6.0f}% (낙폭 {mdd:.0%})")
        print(f"{n:16s} | " + " | ".join(line))


if __name__ == "__main__":
    main()
