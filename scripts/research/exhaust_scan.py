"""Trend-exhaustion features (2026-10-21, 정민님 "추세 마지막 돌파를 수집 데이터로 검증해서 잘못 안 들어가게,
거기서 돌파 실패 숏 — 넓게 봐라"). Adds point-in-time exhaustion features (at the signal 4H close) to every
feature_scan row and judges them in three pre-registered ways:
  features — trend_age (4H bars since the close was last on the other side of EMA50) · n_brk60 (prior
             same-side 20-bar breakout closes in the last 60 4H bars) · stretch ((close − EMA50)/ATR,
             side-signed) · d1_stretch ((daily close − EMA20 1D)/ATR 1D, last closed day) · move30 (30-day
             return, side-signed) · rsi_div (close at a 20-bar extreme while RSI14 is below its own 20-bar
             extreme) · wick (the signal bar's wick against the side / range) · range_atr (signal bar range /
             ATR) · room90 ((90-day daily extreme − close)/ATR 1D toward the side; ≤ 0 = beyond it) ·
             fund7 (7-day mean funding, side-signed, in bp).
  test 1   — tercile split of each feature (cut points from discovery), base trades' net R in both windows;
             Benjamini-Hochberg q = 0.10 over the discovery p-values, the validation must keep the sign.
  test 2   — exhaustion composite EX = mean z of (trend_age, n_brk60, stretch, d1_stretch, move30, fund7,
             −room90) + rsi_div + wick·2 (z from discovery). Base trades by EX tercile; failed-breakout fades
             (fade_scan rows) by the EX tercile of their breakout.
Writes the features back into feature_scan.parquet (for score_wf WF_EXTRA)."""
import os, sys
import numpy as np, polars as pl
from scipy import stats
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
from trend_combo import rsi
from trend_scan import load_funding

H = 3600 * 10**6
NEW = ["trend_age", "n_brk60", "stretch", "d1_stretch", "move30", "rsi_div", "wick", "range_atr", "room90", "fund7"]


def feats(sym, rows):
    m1 = E.load_1m(sym)
    b = E.resample(m1, 240); bo, bh, bl, bc, bct = (b[x].to_numpy() for x in ("o", "h", "l", "c", "close_t")); a4 = E.wilder_atr(b)
    e50 = E.ema(bc, 50); r14 = rsi(bc, 14)
    hi = pl.Series(bh).shift(1).rolling_max(20).to_numpy(); lo = pl.Series(bl).shift(1).rolling_min(20).to_numpy()
    up_brk = bc > hi; dn_brk = bc < lo
    d = E.resample(m1, 1440); dh, dl, dc, dct = (d[x].to_numpy() for x in ("h", "l", "c", "close_t")); ad = E.wilder_atr(d); de20 = E.ema(dc, 20)
    fts, frs = load_funding(sym)
    out = []
    for r in rows:
        tk = r["t"]; L = r["long"]; s = 1 if L else -1
        k = int(np.searchsorted(bct, tk, side="right") - 1)
        if k < 120 or not a4[k] > 0:
            out.append(dict(r, **{f: None for f in NEW})); continue
        other = (bc[:k + 1] < e50[:k + 1]) if L else (bc[:k + 1] > e50[:k + 1])
        idx = np.nonzero(other)[0]
        age = float(k - idx[-1]) if len(idx) else float(k)
        nb = float((up_brk if L else dn_brk)[k - 60:k].sum())
        stretch = s * (bc[k] - e50[k]) / a4[k]
        kd = int(np.searchsorted(dct, tk, side="right") - 1)
        d1s = s * (dc[kd] - de20[kd]) / ad[kd] if kd >= 90 and ad[kd] > 0 else np.nan
        c30 = bc[k - 180] if k >= 180 else np.nan
        mv30 = s * (bc[k] / c30 - 1)
        ext_now = (bc[k] >= bc[k - 20:k].max()) if L else (bc[k] <= bc[k - 20:k].min())
        rdiv = bool(ext_now and ((r14[k] < r14[k - 20:k].max()) if L else (r14[k] > r14[k - 20:k].min())))
        rg = bh[k] - bl[k]
        wick = ((bh[k] - max(bo[k], bc[k])) if L else (min(bo[k], bc[k]) - bl[k])) / rg if rg > 0 else 0.0
        if kd >= 90 and ad[kd] > 0:
            ext90 = dh[kd - 89:kd + 1].max() if L else dl[kd - 89:kd + 1].min()
            room = s * (ext90 - bc[k]) / ad[kd]
        else:
            room = np.nan
        f0, f1 = np.searchsorted(fts, tk - 7 * 24 * H, side="right"), np.searchsorted(fts, tk, side="right")
        f7 = s * frs[f0:f1].mean() * 1e4 if f1 > f0 else np.nan
        out.append(dict(r, trend_age=age, n_brk60=nb, stretch=float(stretch), d1_stretch=float(d1s), move30=float(mv30),
                        rsi_div=rdiv, wick=float(wick), range_atr=float(rg / a4[k]), room90=float(room), fund7=float(f7)))
    return out


def composite(df, ref):
    parts = []
    for f, sg in (("trend_age", 1), ("n_brk60", 1), ("stretch", 1), ("d1_stretch", 1), ("move30", 1), ("fund7", 1), ("room90", -1)):
        x = ref[f].drop_nulls().drop_nans().to_numpy(); mu, sd = x.mean(), x.std() or 1
        parts.append(sg * (pl.col(f).fill_nan(None).fill_null(mu) - mu) / sd)
    z = parts[0]
    for p in parts[1:]:
        z = z + p
    return df.with_columns(EX=z / len(parts) + pl.col("rsi_div").cast(pl.Float64) + 2 * pl.col("wick"))


def tercile_table(df, col, cuts, val_col):
    q1, q2 = cuts
    d = df.with_columns(ter=pl.when(pl.col(col) <= q1).then(pl.lit("1 낮음")).when(pl.col(col) <= q2).then(pl.lit("2 중간")).otherwise(pl.lit("3 높음")))
    return d.group_by(["ter", "window"]).agg(n=pl.len(), win=(pl.col(val_col) > 0).mean(), e=pl.col(val_col).mean()).sort(["ter", "window"])


def main():
    path = os.path.join(E.OUT, f"feature_scan{E.TAG}.parquet")
    df = pl.read_parquet(path).drop([c for c in NEW + ["EX"] if c in pl.read_parquet(path).columns])
    rows = []
    for s in E.SYMBOLS:
        rows += feats(s, df.filter(pl.col("sym") == s).to_dicts())
    df = pl.DataFrame(rows, infer_schema_length=None)
    df.write_parquet(path)
    pl.Config.set_tbl_rows(80); pl.Config.set_tbl_width_chars(220); pl.Config.set_float_precision(3)
    # test 1
    res = []
    for sig in ("ALL", "DON20", "VOLBRK"):
        d = df if sig == "ALL" else df.filter(pl.col("signal") == sig)
        disc = d.filter(pl.col("window") == "disc"); val = d.filter(pl.col("window") == "val")
        for f in NEW:
            if d[f].dtype == pl.Boolean:
                g = [("참", pl.col(f)), ("거짓", ~pl.col(f))]
            else:
                x = disc[f].drop_nans().drop_nulls().to_numpy(); q1, q2 = np.quantile(x, [1 / 3, 2 / 3])
                g = [("상위", pl.col(f) > q2), ("하위", pl.col(f) <= q1)]
            ad_, bd_ = disc.filter(g[0][1])["net"].to_numpy(), disc.filter(g[1][1])["net"].to_numpy()
            av_, bv_ = val.filter(g[0][1])["net"].to_numpy(), val.filter(g[1][1])["net"].to_numpy()
            if min(len(ad_), len(bd_), len(av_), len(bv_)) < 15:
                continue
            res.append(dict(signal=sig, feature=f, split=f"{g[0][0]}-{g[1][0]}", hi_d=ad_.mean(), lo_d=bd_.mean(),
                            p_disc=stats.ttest_ind(ad_, bd_, equal_var=False).pvalue, hi_v=av_.mean(), lo_v=bv_.mean(),
                            diff_d=ad_.mean() - bd_.mean(), diff_v=av_.mean() - bv_.mean()))
    r = pl.DataFrame(res).sort("p_disc"); m = r.height
    r = r.with_columns(bh_pass=pl.col("p_disc") <= pl.int_range(1, m + 1) / m * 0.10, same_sign=pl.col("diff_d") * pl.col("diff_v") > 0)
    print("시험 1 — 지표별 3분위 (기본 거래 net R), 검정 수:", m)
    print(r.select(["signal", "feature", "split", "hi_d", "lo_d", "p_disc", "hi_v", "lo_v", "bh_pass", "same_sign"]))
    # test 2
    disc = df.filter(pl.col("window") == "disc")
    df = composite(df, disc)
    cuts = tuple(np.quantile(df.filter(pl.col("window") == "disc")["EX"].to_numpy(), [1 / 3, 2 / 3]))
    print("시험 2a — 끝물 점수(EX) 3분위별 기본 추세 거래 성적:")
    print(tercile_table(df, "EX", cuts, "net"))
    fpath = os.path.join(E.OUT, f"fade_scan{E.TAG}.parquet")
    fd = pl.read_parquet(fpath).select(["sym", "t", "signal", "exit", "fade_net", "window"])
    fd = fd.join(df.select(["sym", "t", "signal", "EX"] + NEW), on=["sym", "t", "signal"], how="inner")
    for x in ("tp2", "tp3", "runner"):
        print(f"시험 2b — 돌파 실패 반대 진입({x}) 끝물 점수 3분위별:")
        print(tercile_table(fd.filter(pl.col("exit") == x), "EX", cuts, "fade_net"))
    df.write_parquet(path)


if __name__ == "__main__":
    main()
