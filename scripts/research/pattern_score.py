"""All 22 patterns as one weighted-score sleeve (2026-10-21, 정민님 "AND로 덕지덕지 말고 상황 판단 가중치").
Rows = pattern_lab trades with the standard cell (stop ATR2, exit tp3). Features at the entry minute:
pattern one-hot, long, daily-TF flag, 4H / 1D EMA20-50 trend (side-signed), BTC daily trend (side-signed),
funding percentile (side-signed), OI 24h change, BTC DVOL, 4H MACD sign (side-signed), stop distance %.
Walk-forward ridge per quarter as score_wf (trained on trades closed before the quarter), OOS 2023-02..2025-03;
2026 frozen on research. The sleeve then holds one position per symbol (first come, among trades whose
weight clip(1 + 2z, 0, 10) > 0). Reports OOS / 2026 tercile means and the portfolio with A / PIS / D1_LONG."""
import os, sys, itertools
import numpy as np, polars as pl
from sklearn.linear_model import RidgeCV
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
from trend_scan import load_funding
from feature_scan import series, dvol_series, load_json_rows, macd, LAKE as XLAKE
from dd_analysis import btc_daily_trend
from score_wf import QUARTERS
from portfolio import sim
import duckdb

US = lambda d: int(np.datetime64(d, "us").astype(np.int64))
H = 3600 * 10**6


def bars_all(sym):
    q = f"""select epoch_us(open_time)::BIGINT t, open_e8/1e8 o, high_e8/1e8 h, low_e8/1e8 l, close_e8/1e8 c, {E.real_sql("volume_e8")} v
            from read_parquet('{E.lake(sym)}/{sym}/bars_1m/year=202[1-6]/*/*.parquet')
            qualify row_number() over (partition by open_time order by revision desc) = 1 order by 1"""
    return pl.from_arrow(duckdb.connect().execute(q).arrow())


def featurize(df, dvol, btc):
    out = []; con = duckdb.connect()
    for sym in E.SYMBOLS:
        sel = df.filter(pl.col("sym") == sym).to_dicts()
        if not sel:
            continue
        m1 = bars_all(sym)
        b4, d1 = E.resample(m1, 240), E.resample(m1, 1440)
        c4, ct4 = b4["c"].to_numpy(), b4["close_t"].to_numpy(); tr4 = np.sign(E.ema(c4, 20) - E.ema(c4, 50)); mh = macd(c4)
        cd, ctd = d1["c"].to_numpy(), d1["close_t"].to_numpy(); trd = np.sign(E.ema(cd, 20) - E.ema(cd, 50))
        fts, frs = load_funding(sym); fpct = np.full(len(frs), np.nan)
        for q in range(270, len(frs)):
            fpct[q] = (frs[q - 270:q] < frs[q]).mean()
        oi = con.execute(f"""select epoch_us(available_at)::BIGINT a, {E.real_sql("sum_open_interest_e8")} v
            from read_parquet('{E.lake(sym)}/{sym}/open_interest_hist_1m/year=202[1-6]/*/*.parquet')
            qualify row_number() over (partition by open_time order by revision desc)=1 order by 1""").fetchnumpy()
        for r in sel:
            t = r["t"]; s = 1 if r["dir"] == "롱" else -1
            k4 = np.searchsorted(ct4, t, side="right") - 1; kd = np.searchsorted(ctd, t, side="right") - 1
            fi = np.searchsorted(fts, t, side="right") - 1; bj = np.searchsorted(btc[0], t, side="right") - 1
            j0 = np.searchsorted(oi["a"], t, side="right") - 1; j1 = np.searchsorted(oi["a"], t - 24 * H, side="right") - 1
            dj = np.searchsorted(dvol[0], t, side="right") - 1
            out.append(dict(r, long=float(s > 0), daily=float(r["tf"] == "1D"), tr4=float(s * tr4[k4]), trd=float(s * trd[kd]),
                            btc=float(s * btc[1][bj]) if bj >= 0 else 0.0, fund=float(s * (fpct[fi] - 0.5)) if fi >= 0 and fpct[fi] == fpct[fi] else 0.0,
                            oi24=float(oi["v"][j0] / oi["v"][j1] - 1) if j0 >= 0 and j1 >= 0 and oi["v"][j1] > 0 else 0.0,
                            dvol=float(dvol[1][dj]) if dj >= 0 else np.nan, macd4=float(s * np.sign(mh[k4])), stp=float(r["stop_pct"])))
    return pl.DataFrame(out, infer_schema_length=None)


def matrix(d, pats):
    X = np.column_stack([d["pattern"].to_numpy() == p for p in pats] + [d[c].to_numpy() for c in ("long", "daily", "tr4", "trd", "btc", "fund", "oi24", "dvol", "macd4", "stp")]).astype(float)
    return X


def fit(Xtr, y):
    mu = np.nanmean(Xtr, 0); sd = np.nanstd(Xtr, 0); sd[~(sd > 0)] = 1
    Z = np.nan_to_num((Xtr - mu) / sd)
    m = RidgeCV(alphas=np.logspace(-1, 3, 30)).fit(Z, np.clip(y, -1.5, 3.5)); p = m.predict(Z)
    return lambda X: m.predict(np.nan_to_num((X - mu) / sd)), p.mean(), p.std() or 1.0, np.quantile(p, [1 / 3, 2 / 3])


def one_per_symbol(rows):
    keep, busy = [], {}
    for r in sorted(rows, key=lambda r: r["t"]):
        if r["w"] <= 0 or r["t"] < busy.get(r["sym"], 0):
            continue
        busy[r["sym"]] = r["t_exit"]; keep.append(r)
    return keep


def main():
    dv = dvol_series(load_json_rows(os.path.join(XLAKE, "options", "dvol_btc.v1.json"))); btc = btc_daily_trend()
    sel = lambda d: d.filter((pl.col("stop") == "ATR2") & (pl.col("exit") == "tp3"))
    R = featurize(sel(pl.read_parquet(os.path.join(E.OUT, "pattern_lab.parquet"))), dv, btc)
    Y = featurize(sel(pl.read_parquet(os.path.join(E.OUT, "pattern_lab_2026.parquet"))), dv, btc)
    pats = sorted(R["pattern"].unique().to_list())
    X = matrix(R, pats); y = R["net"].to_numpy(); t = R["t"].to_numpy(); te = R["t_exit"].to_numpy()
    oos = []
    for q0, q1 in zip(QUARTERS[:-1], QUARTERS[1:]):
        a, b = US(q0), US(q1); tr = te < a; idx = np.nonzero((t >= a) & (t < b))[0]
        f, mu, sd, (c1, c2) = fit(X[tr], y[tr]); p = f(X[idx])
        for i, pv in zip(idx, p):
            oos.append(dict(R.row(int(i), named=True), z=(pv - mu) / sd, tier=2 if pv > c2 else (1 if pv > c1 else 0)))
    d = pl.DataFrame(oos)
    print(f"학습 안 쓴 구간 패턴 거래 {d.height}건, 점수-결과 상관 {np.corrcoef(d['z'], d['net'])[0, 1]:+.3f}")
    print(d.group_by("tier").agg(n=pl.len(), e=pl.col("net").mean(), win=(pl.col("net") > 0).mean()).sort("tier"))
    f, mu, sd, (c1, c2) = fit(X[te < US("2025-03-27")], y[te < US("2025-03-27")])
    p26 = f(matrix(Y, pats)); Y = Y.with_columns(z=pl.Series((p26 - mu) / sd), tier=pl.Series(np.where(p26 > c2, 2, np.where(p26 > c1, 1, 0))))
    print(f"2026 패턴 거래 {Y.height}건, 상관 {np.corrcoef(Y['z'], Y['net'])[0, 1]:+.3f}")
    print(Y.group_by("tier").agg(n=pl.len(), e=pl.col("net").mean(), win=(pl.col("net") > 0).mean()).sort("tier"))
    print("2026 점수 상위 1/3의 패턴 구성:", Y.filter(pl.col("tier") == 2).group_by("pattern").agg(n=pl.len(), e=pl.col("net").mean()).sort("n", descending=True).head(8).to_dicts())
    # sleeve: one per symbol, weight clip(1 + 2z, 0, 10)
    sl_o = one_per_symbol([dict(r, w=float(np.clip(1 + 2 * r["z"], 0, 10))) for r in oos])
    sl_y = one_per_symbol([dict(r, w=float(np.clip(1 + 2 * r["z"], 0, 10))) for r in Y.to_dicts()])
    mk = lambda rows: [dict(sl="PAT", sym=r["sym"], t=r["t"], t_exit=max(r["t_exit"], r["t"] + 1), net=r["net"], z=r["z"], stop_pct=r["stop_pct"], long=r["dir"] == "롱") for r in rows]
    S = pl.read_parquet(os.path.join(E.OUT, "sleeves.parquet")).filter((pl.col("t") >= US("2023-02-01")) & (pl.col("t") < US("2025-03-26"))).to_dicts()
    S26 = pl.read_parquet(os.path.join(E.OUT, "sleeves_2026.parquet")).to_dicts()
    po, py = S + mk(sl_o), S26 + mk(sl_y)
    print(f"패턴 묶음 (심볼당 1개): 학습 안 쓴 구간 {len(sl_o)}건 평균 {np.mean([r['net'] for r in sl_o]):+.3f}R · 2026 {len(sl_y)}건 평균 {np.mean([r['net'] for r in sl_y]):+.3f}R")
    years = (np.datetime64("2025-03-26") - np.datetime64("2023-02-01")).astype(int) / 365
    res = []
    for ra, pr, dr, xr in itertools.product((0.01, 0.015), (0.02, 0.03), (0.0, 0.01), (0.0, 0.005, 0.01, 0.02)):
        risk = {"A_TP3": ra, "PIS": pr}
        if dr: risk["D1_LONG"] = dr
        if xr: risk["PAT"] = xr
        # PAT uses the score weight like A
        e, m, pm, pn = sim_pat(po, risk); e2, m2, _, _ = sim_pat(py, risk)
        res.append(dict(조합=" + ".join(f"{k} {v:.1%}" for k, v in risk.items()), 수익=(e - 1) * 100, 연=(e ** (1 / years) - 1) * 100, 낙폭=m * 100,
                        증거금최대=pm, y2026=(e2 - 1) * 100, 낙폭2026=m2 * 100))
    pl.Config.set_tbl_rows(40); pl.Config.set_tbl_width_chars(220); pl.Config.set_fmt_str_lengths(60); pl.Config.set_float_precision(1)
    print(pl.DataFrame(res).sort(["조합"]))


def sim_pat(rows, risk):
    rows = [dict(r, sl=("A_PAT" if r["sl"] == "PAT" else r["sl"])) for r in rows]
    risk = {("A_PAT" if k == "PAT" else k): v for k, v in risk.items()}
    return sim(rows, risk)


if __name__ == "__main__":
    main()
