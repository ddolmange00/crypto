"""One-shot check of the frozen candidate on 2026-05-15..2026-10-19 (정민님 2026-10-21 "가 한번 해보자").
Frozen before reading any 2026 outcome: ridge weights + standardization fitted on ALL research-window
trades (feature_scan.parquet, closed by 2025-03-27), size = clip(1 + z, 0, 3) with z standardized by
the training scores (scheme D), one position per symbol, 2·ATR stop / 3R target, costs as research.
Sleeve: 4H pistol continuation (impulse-direction break of a tight base, the 8 4H variants of
pistol.parquet's grid, deduplicated), equal size. Run once; do not tune on this output."""
import itertools, os, sys
import numpy as np, polars as pl
from sklearn.linear_model import RidgeCV
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
import trend_combo as TC
from trend_scan import load_funding
from trend_scan2 import run_pos, COST, SLIP
from score_wf import FEATS, SIGNALS
from score_model import one_per_symbol, compound


def rows_with_sig(df):
    rows = one_per_symbol(df.to_dicts())
    for r in rows:
        for s in SIGNALS:
            r[f"sig_{s}"] = r["signal"] == s
    return rows


def matrix(rows):
    return np.array([[float(r[f]) if r.get(f) is not None else np.nan for f in FEATS] for r in rows])


def pistol_sleeve(start_us):
    out = []
    for sym in E.SYMBOLS:
        m1 = E.load_1m(sym); t, o, h, l, c = (m1[x].to_numpy() for x in ("t", "o", "h", "l", "c"))
        fts, frs = load_funding(sym); fcum = np.concatenate([[0.0], np.cumsum(frs)])
        b = E.resample(m1, 240); bh, bl, bc, bct = (b[x].to_numpy() for x in ("h", "l", "c", "close_t")); atr = E.wilder_atr(b)
        for imp, base_k, base_n in itertools.product((2.0, 3.0), (1.5, 2.5), (4, 8)):
            sig = TC.pistol(bh, bl, bc, atr, 6, imp, base_n, base_k, 0.25); busy = 0
            for k in np.nonzero(sig)[0]:
                tk = bct[k]
                if tk < start_us or tk < busy or not atr[k] > 0:
                    continue
                b0 = k - base_n
                if (np.sign(bc[b0 - 1] - bc[b0 - 7]) > 0) != (sig[k] > 0):
                    continue  # continuation only
                i = np.searchsorted(t, tk, side="left")
                if i >= len(t):
                    continue
                L = sig[k] > 0; entry = o[i] * (1 + SLIP) if L else o[i] * (1 - SLIP); R = 2 * atr[k]
                r, u, j, e = run_pos(h, l, c, t, i, entry, L, R, atr[k], 0, c, c, 0, False, 60 * 24 * 60); busy = int(t[j])
                a0 = np.searchsorted(fts, t[i], side="right"); a1 = np.searchsorted(fts, t[j], side="right")
                fund = (fcum[a1] - fcum[a0]) * entry / R
                out.append(dict(sym=sym, t=int(tk), t_exit=int(t[j]), net=float(r - 2 * COST * entry / R - (fund if L else -fund)), w=1.0))
    return pl.DataFrame(out).unique(subset=["sym", "t"], keep="first").to_dicts() if out else []


def main():
    train = rows_with_sig(pl.read_parquet(os.path.join(E.OUT, "feature_scan.parquet")))
    test = rows_with_sig(pl.read_parquet(os.path.join(E.OUT, "feature_scan_2026.parquet")))
    end_us = int(np.datetime64("2025-03-27", "us").astype(np.int64))
    train = [r for r in train if r["t_exit"] < end_us]
    Xtr, Xte = matrix(train), matrix(test)
    ytr = np.clip(np.array([r["net"] for r in train]), -1.5, 3.5)
    mu = np.nanmean(Xtr, axis=0); sd = np.nanstd(Xtr, axis=0); sd[sd == 0] = 1
    Ztr, Zte = np.nan_to_num((Xtr - mu) / sd), np.nan_to_num((Xte - mu) / sd)
    m = RidgeCV(alphas=np.logspace(-1, 3, 30)).fit(Ztr, ytr)
    s_tr = m.predict(Ztr); smu, ssd = s_tr.mean(), s_tr.std()
    c1, c2 = np.quantile(s_tr, [1 / 3, 2 / 3])
    s_te = m.predict(Zte)
    for r, sc in zip(test, s_te):
        r["score"] = float(sc); r["w"] = float(np.clip(1 + (sc - smu) / ssd, 0, 3)); r["tier"] = 2 if sc > c2 else (1 if sc > c1 else 0)
    y = np.array([r["net"] for r in test])
    print(f"training trades {len(train)} | 2026 trades {len(test)} (one per symbol)")
    print(f"score vs realized R correlation (2026): {np.corrcoef(s_te, y)[0, 1]:.3f}")
    for tier in (0, 1, 2):
        sel = y[[r["tier"] == tier for r in test]]
        print(f"  tier {tier}: n={len(sel)} mean {sel.mean() if len(sel) else float('nan'):+.3f}R")
    print("by signal:", pl.DataFrame(test).group_by("signal").agg(n=pl.len(), e=pl.col("net").mean(), w=pl.col("w").mean()).sort("signal").to_dicts())
    pis = pistol_sleeve(int(np.datetime64(E.START, "us").astype(np.int64)))
    print(f"pistol continuation sleeve: {len(pis)} trades, mean {np.mean([p['net'] for p in pis]) if pis else float('nan'):+.3f}R")
    eqw = [dict(r, w=1.0) for r in test]
    days = (np.datetime64(E.END) - np.datetime64(E.START)).astype(int)
    for risk in (0.02, 0.03):
        a = compound(eqw, risk); b = compound(test, risk); c = compound(test + pis, risk)
        print(f"risk {risk:.0%} ({days} days): equal {(a[0]-1)*100:+.0f}% (MDD {a[1]:.0%}) | scored {(b[0]-1)*100:+.0f}% (MDD {b[1]:.0%}) "
              f"| scored + pistol {(c[0]-1)*100:+.0f}% (MDD {c[1]:.0%})")
    pl.DataFrame(test).write_parquet(os.path.join(E.OUT, "final_2026_trades.parquet"))


if __name__ == "__main__":
    main()
