"""Feature screen over the base trend trades (2026-10-21, 정민님 "지표·데이터 자산 엄청 많잖아 — 고래 포지션, MACD,
VWAP 돌파, 휩쏘, 청산 끝 반대 진입 등"). Base = DON20 and VOLBRK 4H breakouts (trend_combo trades,
every trade of the unfiltered systems). For each trade, point-in-time features at the signal close;
each feature splits the trades (binary, or terciles with cut points from the DISCOVERY window only)
and the split is judged in both windows. Multiple testing: Benjamini-Hochberg over the discovery
p-values (q = 0.10), then the validation window must show the same sign.

Pre-registered features: macd_with (4H MACD histogram sign with the side), macd_rising, vwap_with
(close vs 7-day rolling VWAP), adx (14), squeeze (Bollinger 20 width percentile over 120 bars, low =
contraction before the break), chop (EMA20 crosses in the last 30 4H bars), vol_spike (breakout
bar volume / 20-bar mean), cvd_with, taker_ratio, top_ls_chg (top-trader position L/S ratio 24h
change with the side), global_ls (accounts L/S extreme vs side), funding_pct (side-signed), xv_fund
(Binance − Bybit funding, side-signed), xv_oi_chg (aggregate OI 24h change), dvol (BTC DVOL level),
dvol_chg (24h), fear_greed (side-signed distance from 50), stable_30d (stablecoin supply 30d
change), macro_near (a scheduled macro release within ±12h)."""
import json, os, sys
import numpy as np, polars as pl, duckdb
from scipy import stats
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E

LAKE = os.path.join(E.ROOT, "data", "lake")
H = 3600 * 10**6


def load_json_rows(path, key="rows"):
    if not os.path.exists(path):  # 교차 거래소 자료는 핵심 심볼만 수집 — 연구용 알트는 빈 값
        return []
    d = json.load(open(path))
    return d if isinstance(d, list) else d[key]


def series(rows, tkey, vkey, avail=None):
    rows = [r for r in rows if r.get(vkey) is not None]
    if not rows:
        return np.array([], np.int64), np.array([], float)
    t = np.array([r.get(avail or tkey) for r in rows], dtype=np.int64)
    v = np.array([float(r[vkey]) for r in rows])
    o = np.argsort(t)
    return t[o], v[o]


DVOL_BAR_US = 3600 * 10**6  # Deribit DVOL resolution 3600 s; `at_us` = candle OPEN (crypto_etl.options_fetch)


def dvol_series(rows):
    """DVOL close keyed by when it is KNOWN: candle open `at_us` + 1h (the engine reads it the same way,
    `crypto-scenario` DvolPolicy::bar). Every research reader goes through here — keying by `at_us` leaks 1h."""
    t, v = series(rows, "at_us", "close_e8")
    return t + DVOL_BAR_US, v


def asof_v(t_ref, v_ref, t):
    if not len(t_ref):
        return np.full(len(t), np.nan)
    i = np.searchsorted(t_ref, t, side="right") - 1
    return np.where(i >= 0, v_ref[np.clip(i, 0, None)], np.nan)


def macd(c):
    m = E.ema(c, 12) - E.ema(c, 26)
    return m - E.ema(m, 9)


def adx(h, l, c, n=14):
    up = np.diff(h, prepend=h[0]); dn = -np.diff(l, prepend=l[0])
    pdm = np.where((up > dn) & (up > 0), up, 0.0); ndm = np.where((dn > up) & (dn > 0), dn, 0.0)
    pc = np.concatenate([[c[0]], c[:-1]])
    tr = np.maximum(h - l, np.maximum(abs(h - pc), abs(l - pc)))
    def wild(x):
        o = np.empty_like(x); o[0] = x[0]
        for i in range(1, len(x)):
            o[i] = o[i - 1] + (x[i] - o[i - 1]) / n
        return o
    atr = wild(tr); pdi = 100 * wild(pdm) / np.maximum(atr, 1e-12); ndi = 100 * wild(ndm) / np.maximum(atr, 1e-12)
    dx = 100 * abs(pdi - ndi) / np.maximum(pdi + ndi, 1e-12)
    return wild(dx)


def features_for(sym, trades, con, ext):
    m1 = E.load_1m(sym)
    t, c, v, tb = (m1[x].to_numpy() for x in ("t", "c", "v", "tb"))
    b = E.resample(m1, 240)
    bh, bl, bc, bv, bct = (b[x].to_numpy() for x in ("h", "l", "c", "v", "close_t"))
    hist = macd(bc); ax = adx(bh, bl, bc)
    sd = pl.Series(bc).rolling_std(20).to_numpy(); bw = 4 * sd / np.maximum(pl.Series(bc).rolling_mean(20).to_numpy(), 1e-12)
    bwp = pl.Series(bw).rolling_map(lambda s: (s[:-1] < s[-1]).mean() if len(s) > 1 else np.nan, window_size=120).to_numpy()
    e20 = E.ema(bc, 20); side_e = np.sign(bc - e20); crosses = np.abs(np.diff(side_e, prepend=side_e[0])) > 0
    chop = pl.Series(crosses.astype(float)).rolling_sum(30).to_numpy()
    vmean = pl.Series(bv).shift(1).rolling_mean(20).to_numpy()
    cv = np.concatenate([[0], np.cumsum(v)]); cpv = np.concatenate([[0], np.cumsum(v * c)]); ctb = np.concatenate([[0], np.cumsum(tb)])
    pos = con.execute(f"""select epoch_us(available_at)::BIGINT a, top_position_long_short_ratio_e8/1e8 top, global_long_short_ratio_e8/1e8 g
        from read_parquet('{E.lake(sym)}/{sym}/positioning_1m/year=202[1-6]/*/*.parquet')
        qualify row_number() over (partition by open_time order by revision desc)=1 order by 1""").fetchnumpy()
    g_hi = pl.Series(pos["g"]).rolling_quantile(0.8, window_size=90 * 288, min_samples=30 * 288).to_numpy()
    g_lo = pl.Series(pos["g"]).rolling_quantile(0.2, window_size=90 * 288, min_samples=30 * 288).to_numpy()
    fr = con.execute(f"""select epoch_us(funding_time)::BIGINT ft, funding_rate_e8/1e8 r
        from read_parquet('{E.lake(sym)}/{sym}/funding_1m/year=202[1-6]/*/*.parquet')
        qualify row_number() over (partition by funding_time order by revision desc)=1 order by 1""").fetchnumpy()
    fpct = np.full(len(fr["r"]), np.nan)
    for i in range(270, len(fr["r"])):
        fpct[i] = (fr["r"][i - 270:i] < fr["r"][i]).mean()
    xv_rows = load_json_rows(os.path.join(LAKE, "cross_venue", f"oi_funding_{sym.lower()}.v1.json"))
    v2 = load_json_rows(os.path.join(LAKE, "cross_venue", f"oi_funding_{sym.lower()}.v2.json"))  # 10-04부터 수집기가 v2에 쓴다 — v1 끝 뒤만 잇는다
    if v2:
        v1_end = max((r["at_us"] for r in xv_rows if r.get("kind") == "FUNDING"), default=0)
        xv_rows = xv_rows + [r for r in v2 if r.get("kind") == "FUNDING" and r.get("venue") == "bybit" and r["at_us"] > v1_end]
    xft, xfr = series([r for r in xv_rows if r.get("kind") == "FUNDING"], "at_us", "funding_rate_e8")
    oag = load_json_rows(os.path.join(LAKE, "cross_venue", f"oi_aggregate_{sym.lower()}.v1.json"))
    oat, oav = series(oag, "at_us", "aggregate_single_base_e8", avail="available_at_us")
    out = []
    for r in trades:
        tk = r["t"]; L = r["long"]; sgn = 1 if L else -1
        k = np.searchsorted(bct, tk, side="right") - 1
        i = np.searchsorted(t, tk, side="left")
        i7 = np.searchsorted(t, tk - 7 * 24 * H, side="left"); i24 = np.searchsorted(t, tk - 24 * H, side="left"); i4 = np.searchsorted(t, tk - 4 * H, side="left")
        vwap7 = (cpv[i] - cpv[i7]) / max(cv[i] - cv[i7], 1e-12)
        cvd24 = 2 * (ctb[i] - ctb[i24]) - (cv[i] - cv[i24])
        pj = np.searchsorted(pos["a"], tk, side="right") - 1; pj24 = np.searchsorted(pos["a"], tk - 24 * H, side="right") - 1
        top_chg = pos["top"][pj] / pos["top"][pj24] - 1 if pj >= 0 and pj24 >= 0 and pos["top"][pj24] > 0 else np.nan
        gl = pos["g"][pj] if pj >= 0 else np.nan
        fi = np.searchsorted(fr["ft"], tk, side="right") - 1
        bf = fr["r"][fi] if fi >= 0 else np.nan
        xf = asof_v(xft, xfr / 1e8, np.array([tk]))[0]
        oa_now = asof_v(oat, oav, np.array([tk]))[0]; oa_24 = asof_v(oat, oav, np.array([tk - 24 * H]))[0]
        dv_now = asof_v(ext["dvol_t"], ext["dvol_v"], np.array([tk]))[0]; dv_24 = asof_v(ext["dvol_t"], ext["dvol_v"], np.array([tk - 24 * H]))[0]
        fg = asof_v(ext["fg_t"], ext["fg_v"], np.array([tk]))[0]
        st_now = asof_v(ext["st_t"], ext["st_v"], np.array([tk]))[0]; st_30 = asof_v(ext["st_t"], ext["st_v"], np.array([tk - 30 * 24 * H]))[0]
        mac = ext["macro_t"]; mj = np.searchsorted(mac, tk - 12 * H)
        out.append(dict(r,
            macd_with=bool(np.sign(hist[k]) == sgn), macd_rising=bool(np.sign(hist[k] - hist[k - 1]) == sgn),
            vwap_with=bool(np.sign(c[i - 1] - vwap7) == sgn), adx=float(ax[k]), squeeze=float(bwp[k]), chop=float(chop[k]),
            vol_spike=float(bv[k] / vmean[k]) if vmean[k] > 0 else np.nan,
            cvd_with=bool(np.sign(cvd24) == sgn), taker_ratio=float(sgn * ((ctb[i] - ctb[i4]) / max(cv[i] - cv[i4], 1e-12) - 0.5)),
            top_ls_chg=float(sgn * top_chg), global_ls=float(sgn * (int(gl > g_hi[pj]) - int(gl < g_lo[pj]))) if pj >= 0 else np.nan,
            funding_pct=float(sgn * (fpct[fi] - 0.5)) if fi >= 0 else np.nan,
            xv_fund=float(sgn * (bf - xf)) if bf == bf and xf == xf else np.nan,
            xv_oi_chg=float(oa_now / oa_24 - 1) if oa_24 and oa_24 == oa_24 else np.nan,
            dvol=float(dv_now), dvol_chg=float(dv_now / dv_24 - 1) if dv_24 and dv_24 == dv_24 else np.nan,
            fear_greed=float(sgn * (fg - 50)), stable_30d=float(st_now / st_30 - 1) if st_30 and st_30 == st_30 else np.nan,
            macro_near=bool(mj < len(mac) and mac[mj] <= tk + 12 * H)))
    return out


def main():
    base = pl.read_parquet(os.path.join(E.OUT, f"trend_combo{E.TAG}.parquet"))
    dv = load_json_rows(os.path.join(LAKE, "options", "dvol_btc.v1.json"))
    fg = load_json_rows(os.path.join(LAKE, "sentiment", "fear_greed.v1.json"))
    st = load_json_rows(os.path.join(LAKE, "liquidity", "stablecoin_supply.v1.json"))
    mc = json.load(open(os.path.join(LAKE, "macro", "macro_calendar.v1.json")))["events"]
    ext = {}
    ext["dvol_t"], ext["dvol_v"] = dvol_series(dv)
    ext["fg_t"], ext["fg_v"] = series(fg, "at_us", "value", avail="available_at_us")
    ext["st_t"], ext["st_v"] = series(st, "at_us", "total_circulating_usd_e8", avail="available_at_us")
    ext["macro_t"] = np.sort(np.array([e.get("release_at_us") or e.get("at_us") for e in mc if (e.get("release_at_us") or e.get("at_us"))], dtype=np.int64))
    con = duckdb.connect()
    rows = []
    for s in E.SYMBOLS:
        rows += features_for(s, base.filter(pl.col("sym") == s).to_dicts(), con, ext)
    df = pl.DataFrame(rows, infer_schema_length=None)
    df.write_parquet(os.path.join(E.OUT, f"feature_scan{E.TAG}.parquet"))
    feats = ["macd_with", "macd_rising", "vwap_with", "adx", "squeeze", "chop", "vol_spike", "cvd_with", "taker_ratio",
             "top_ls_chg", "global_ls", "funding_pct", "xv_fund", "xv_oi_chg", "dvol", "dvol_chg", "fear_greed", "stable_30d", "macro_near"]
    res = []
    for sig in ("DON20", "VOLBRK"):
        d = df.filter(pl.col("signal") == sig)
        disc = d.filter(pl.col("window") == "disc"); val = d.filter(pl.col("window") == "val")
        for f in feats:
            if d[f].dtype == pl.Boolean:
                groups = [("true", pl.col(f)), ("false", ~pl.col(f))]
            else:
                x = disc[f].drop_nans().drop_nulls().to_numpy()
                if len(x) < 30:
                    continue
                q1, q2 = np.quantile(x, [1 / 3, 2 / 3])
                groups = [("high", pl.col(f) > q2), ("low", pl.col(f) <= q1)]
            a_d = disc.filter(groups[0][1])["net"].to_numpy(); b_d = disc.filter(groups[1][1])["net"].to_numpy()
            a_v = val.filter(groups[0][1])["net"].to_numpy(); b_v = val.filter(groups[1][1])["net"].to_numpy()
            if min(len(a_d), len(b_d), len(a_v), len(b_v)) < 15:
                continue
            p = stats.ttest_ind(a_d, b_d, equal_var=False).pvalue
            res.append(dict(signal=sig, feature=f, split=f"{groups[0][0]}-vs-{groups[1][0]}", n_d=len(a_d) + len(b_d),
                            diff_disc=a_d.mean() - b_d.mean(), p_disc=p, diff_val=a_v.mean() - b_v.mean(),
                            hi_d=a_d.mean(), lo_d=b_d.mean(), hi_v=a_v.mean(), lo_v=b_v.mean()))
    r = pl.DataFrame(res).sort("p_disc")
    m = r.height
    r = r.with_columns(rank=pl.int_range(1, m + 1), bh=pl.int_range(1, m + 1) / m * 0.10)
    r = r.with_columns(bh_pass=pl.col("p_disc") <= pl.col("bh"), same_sign=(pl.col("diff_disc") * pl.col("diff_val")) > 0)
    pl.Config.set_tbl_rows(60); pl.Config.set_tbl_width_chars(240); pl.Config.set_float_precision(3)
    print("tests:", m)
    print(r.select(["signal", "feature", "split", "n_d", "hi_d", "lo_d", "p_disc", "hi_v", "lo_v", "bh_pass", "same_sign"]))


if __name__ == "__main__":
    main()
