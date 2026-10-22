"""Unused-data factor scan (2026-10-22, 정민님 "안 쓴 데이터도 활용해서 새 수익원, 우리만의 TERDIEN 지표").
Data never used by the research so far: Kraken spot 1m (→ perp-vs-spot premium), Binance mark 1m (→ last-vs-mark
premium), US macro daily (S&P 500, VIX, 10y yield, broad dollar), CFTC TFF weekly (leveraged funds / asset managers).
At every 4H close t (point-in-time: each source as of its available_at ≤ t) compute the factors below and the forward
return over 24 h / 72 h in 4H-ATR units, entered at the next 1m open. Report per window (앞 2022-08..2023-12, 뒤 2024-01..
2025-03-26, and the 2026 window when EDGE_TAG=_2026) the Spearman IC and the top-minus-bottom quintile forward return.
Output: new_data_scan{TAG}.parquet (one row per symbol × 4H close with all factors and forward returns)."""
import glob, json, os, sys
import numpy as np, polars as pl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E

LAKE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "data", "lake")
US = lambda d: int(np.datetime64(d, "us").astype(np.int64))


def parquet_1m(path, cols):
    fs = sorted(glob.glob(os.path.join(path, "year=*", "month=*", "*.parquet")))
    lo, hi = US(E.START) - 120 * 86400 * 10**6, US(E.END) + 4 * 86400 * 10**6
    d = pl.concat([pl.read_parquet(f, columns=["open_time", "revision", "available_at"] + cols) for f in fs], how="vertical_relaxed")
    d = d.with_columns(t=pl.col("open_time").dt.epoch("us"), av=pl.col("available_at").dt.epoch("us")).filter((pl.col("t") >= lo) & (pl.col("t") < hi))
    return d.sort(["t", "revision"]).unique("t", keep="last").sort("t")


def asof(src_t, src_v, t):
    j = np.searchsorted(src_t, t, side="right") - 1
    return np.where(j >= 0, src_v[np.clip(j, 0, None)], np.nan)


def macro_series():
    j = json.load(open(os.path.join(LAKE, "macro", "us_macro_daily.v1.json")))
    out = {}
    for s in j["series"]:
        ob = [(o[2], o[1] / 1e8, int(np.datetime64(o[0], "us").astype(np.int64))) for o in s["observations"] if o[1] is not None]
        ob.sort(); out[s["id"]] = (np.array([a for a, _, _ in ob], np.int64), np.array([b for _, b, _ in ob]))
        out[s["id"] + "_obs"] = np.array([c for _, _, c in ob], np.int64)
    return out


def macro_change(ser, t, days):
    """value as of t vs value as of t − days (both by availability)."""
    st, sv = ser
    return asof(st, sv, t) - asof(st, sv, t - days * 86400 * 10**6)


def cftc(sym):
    f = os.path.join(LAKE, "positioning", f"cftc_tff_{'eth' if sym == 'ETH' else 'btc'}.v1.json")
    rows = sorted(json.load(open(f))["rows"], key=lambda r: r["release_at_us"])
    t = np.array([r["release_at_us"] for r in rows], np.int64)
    oi = np.array([max(r["open_interest_contracts"], 1) for r in rows], float)
    lev = np.array([r["lev_money_long_contracts"] - r["lev_money_short_contracts"] for r in rows], float) / oi
    am = np.array([r["asset_mgr_long_contracts"] - r["asset_mgr_short_contracts"] for r in rows], float) / oi
    return t, lev, am


def scan(sym, mac):
    m1 = E.load_1m(sym); t1 = m1["t"].to_numpy(); o1 = m1["o"].to_numpy(); c1 = m1["c"].to_numpy()
    b = E.resample(m1, 240); bc, bct = b["c"].to_numpy(), b["close_t"].to_numpy(); atr = E.wilder_atr(b)
    keep = bct >= US(E.START)
    # forward returns from the next 1m open after the 4H close
    i0 = np.clip(np.searchsorted(t1, bct, side="left"), 0, len(t1) - 1); px0 = o1[i0]
    fwd = {}
    for hrs in (24, 72):
        i1 = np.clip(np.searchsorted(t1, bct + hrs * 3600 * 10**6, side="left"), 0, len(t1) - 1)
        ok = (t1[i1] - bct) <= (hrs + 1) * 3600 * 10**6
        fwd[f"f{hrs}"] = np.where(ok, (c1[i1] - px0) / atr, np.nan)
    F = {}
    # Kraken spot premium: perp close minus Kraken spot close (bp), averaged over the 4H bar; z over 30 days
    kp = os.path.join(LAKE, "kraken", sym, "bars_1m")
    if os.path.isdir(kp):
        k = parquet_1m(kp, ["close_e8"]).with_columns(kc=pl.col("close_e8").cast(pl.Float64) / 1e8)
        kt, kav, kc = k["t"].to_numpy(), k["av"].to_numpy(), k["kc"].to_numpy()
    else:
        kt = np.array([], np.int64)
    if os.path.isdir(kp) and len(kt):  # Kraken archive ends 2025-12 → no premium in the 2026 window (factor left empty)
            j = np.searchsorted(kt, t1); hit = (j < len(kt)) & (kt[np.clip(j, 0, len(kt) - 1)] == t1)
            prem = np.full(len(t1), np.nan); prem[hit] = (c1[hit] / kc[j[hit]] - 1) * 1e4
            prem[np.abs(prem) > 300] = np.nan  # bad Kraken prints (|perp/spot − 1| > 3 %) are data errors, not signal
            P = pl.DataFrame({"t": t1, "p": prem}).with_columns(g=(pl.col("t") // (240 * 60 * 10**6))).group_by("g").agg(p=pl.col("p").mean(), n=pl.col("p").is_not_nan().sum()).sort("g")
            gt = (P["g"].to_numpy() + 1) * 240 * 60 * 10**6; pv = np.where(P["n"].to_numpy() >= 60, P["p"].to_numpy(), np.nan)
            s = pl.Series(pv).fill_nan(None); mu = s.rolling_mean(180, min_samples=90).shift(1); sd = s.rolling_std(180, min_samples=90).shift(1)
            z = ((s - mu) / sd).to_numpy().astype(float)
            F["kprem"] = asof(gt, pv, bct); F["kprem_z"] = asof(gt, z, bct)
            F["kprem_chg"] = F["kprem"] - asof(gt, pv, bct - 24 * 3600 * 10**6)
    # Mark premium: last close vs mark close (bp), 4H mean, z over 30 days
    mk = parquet_1m(os.path.join(E.lake(sym), sym, "mark_1m"), ["close_e8"]).with_columns(mc=pl.col("close_e8").cast(pl.Float64) / 1e8)
    mt, mc = mk["t"].to_numpy(), mk["mc"].to_numpy()
    j = np.searchsorted(mt, t1); hit = (j < len(mt)) & (mt[np.clip(j, 0, len(mt) - 1)] == t1)
    mp = np.full(len(t1), np.nan); mp[hit] = (c1[hit] / mc[j[hit]] - 1) * 1e4
    P = pl.DataFrame({"t": t1, "p": mp}).with_columns(g=(pl.col("t") // (240 * 60 * 10**6))).group_by("g").agg(p=pl.col("p").mean()).sort("g")
    gt = (P["g"].to_numpy() + 1) * 240 * 60 * 10**6; s = P["p"].fill_nan(None)
    z = ((s - s.rolling_mean(180, min_samples=90).shift(1)) / s.rolling_std(180, min_samples=90).shift(1)).to_numpy().astype(float)
    F["mprem"] = asof(gt, s.to_numpy().astype(float), bct); F["mprem_z"] = asof(gt, z, bct)
    # Macro (availability-timed)
    F["spx_20d"] = macro_change(mac["SP500"], bct, 28) / asof(*mac["SP500"], bct - 28 * 86400 * 10**6)
    F["spx_5d"] = macro_change(mac["SP500"], bct, 7) / asof(*mac["SP500"], bct - 7 * 86400 * 10**6)
    F["vix"] = asof(*mac["VIXCLS"], bct); F["vix_chg5"] = macro_change(mac["VIXCLS"], bct, 7)
    F["us10y_chg20"] = macro_change(mac["DGS10"], bct, 28)
    F["dxy_20d"] = macro_change(mac["DTWEXBGS"], bct, 28) / asof(*mac["DTWEXBGS"], bct - 28 * 86400 * 10**6)
    # Regime-aware macro: rolling 60-observation correlation of the coin's daily return with each macro series' daily change,
    # both measured at each macro observation (coin close at 21:00 UTC of the observation date), usable from the observation's
    # available_at; the impulse feature = macro move × that correlation (equity-led / dollar-led pressure in the current regime)
    for key, mv in (("SP500", "spx_5d"), ("DTWEXBGS", "dxy_20d"), ("DGS10", "us10y_chg20")):
        st, sv = mac[key]; od = mac[key + "_obs"]
        cc = asof(t1, c1, od + 21 * 3600 * 10**6)
        x = np.diff(np.log(sv)) if key != "DGS10" else np.diff(sv)
        y = np.diff(np.log(cc)); okk = np.isfinite(x) & np.isfinite(y)
        cor = np.full(len(sv), np.nan)
        for i in range(60, len(sv)):
            seg = slice(i - 60, i); m_ = okk[seg]
            if m_.sum() >= 40:
                cor[i] = np.corrcoef(x[seg][m_], y[seg][m_])[0, 1]
        F[f"{mv}_c60"] = asof(st, cor, bct); F[f"{mv}_x_c"] = F[mv] * F[f"{mv}_c60"]
    # Liquidation proxy from 5-minute OI and price: OI falling while price falls = longs forced out (and mirror), summed over
    # 24 h as a share of OI; OI rising while price falls 24 h = shorts building into weakness (squeeze fuel), and mirror
    oi = parquet_1m(os.path.join(E.lake(sym), sym, "open_interest_hist_1m"), ["sum_open_interest_e8"]).with_columns(v=pl.col("sum_open_interest_e8").cast(pl.Float64) / 1e8)
    ot, oav, ov = oi["t"].to_numpy(), oi["av"].to_numpy(), oi["v"].to_numpy()
    op = asof(t1, c1, ot + 5 * 60 * 10**6 - 1)
    dO = np.diff(ov, prepend=np.nan) / np.where(ov > 0, ov, np.nan); dP = np.diff(op, prepend=np.nan)
    ll = np.where((dO < 0) & (dP < 0), -dO, 0.0); ls_ = np.where((dO < 0) & (dP > 0), -dO, 0.0)
    cl, cs = np.nancumsum(ll), np.nancumsum(ls_)
    w = 24 * 3600 * 10**6
    li = lambda arr: asof(oav, arr, bct) - asof(oav, arr, bct - w)
    F["liq_long_24h"] = li(cl); F["liq_short_24h"] = li(cs); F["liq_net_24h"] = F["liq_short_24h"] - F["liq_long_24h"]
    oi_now = asof(oav, ov, bct); oi_24 = asof(oav, ov, bct - w); px24 = asof(t1, c1, bct - w)
    F["oi_px_div"] = (oi_now / oi_24 - 1) * -np.sign(bc / px24 - 1)  # > 0: OI built against the 24 h move
    # CFTC
    ct, lev, am = cftc(sym)
    F["cftc_lev"] = asof(ct, lev, bct); F["cftc_lev_chg"] = F["cftc_lev"] - asof(ct, lev, bct - 8 * 86400 * 10**6)
    F["cftc_am"] = asof(ct, am, bct); F["cftc_am_chg"] = F["cftc_am"] - asof(ct, am, bct - 8 * 86400 * 10**6)
    # Calendar (raw, not side-aligned): weekend close, US-session close (13:00–21:00 UTC), Asia close (00:00–08:00 UTC)
    hr = (bct // (3600 * 10**6)) % 24; wd = ((bct // (86400 * 10**6)) + 3) % 7  # 1970-01-01 = Thursday → Mon = 0
    F["wknd_raw"] = (wd >= 5).astype(float); F["us_sess_raw"] = ((hr >= 13) & (hr <= 21)).astype(float); F["asia_raw"] = (hr <= 8).astype(float)
    F["wknd"] = F["wknd_raw"]; F["us_sess"] = F["us_sess_raw"]
    # price context for conditioning (trend side)
    e50 = E.ema(bc, 50); F["trend_up"] = (bc > e50).astype(float)
    d = {"sym": sym, "t": bct, **fwd, **F}
    return pl.DataFrame({k: (v[keep] if isinstance(v, np.ndarray) else v) for k, v in d.items()})


def report(D):
    split = US(E.SPLIT)
    D = D.with_columns(w=pl.lit("2026") if E.TAG else pl.when(pl.col("t") < split).then(pl.lit("앞")).otherwise(pl.lit("뒤")))
    facs = [c for c in D.columns if c not in ("sym", "t", "f24", "f72", "w", "trend_up")]
    out = []
    for f in facs:
        for w in D["w"].unique().sort().to_list():
            for h in ("f24", "f72"):
                g = D.filter((pl.col("w") == w) & pl.col(f).is_not_nan() & pl.col(f).is_not_null() & pl.col(h).is_not_nan())
                if g.height < 200:
                    continue
                ic = g.select(pl.corr(f, h, method="spearman")).item()
                q = g.with_columns(qq=pl.col(f).rank("ordinal").over("sym") / pl.len().over("sym"))
                spread = q.filter(pl.col("qq") > 0.8)[h].mean() - q.filter(pl.col("qq") <= 0.2)[h].mean()
                out.append(dict(factor=f, w=w, h=h, n=g.height, ic=ic, top_bot=spread))
    R = pl.DataFrame(out)
    pl.Config.set_tbl_rows(200); pl.Config.set_tbl_width_chars(220); pl.Config.set_float_precision(3)
    print(R.pivot(on=["w", "h"], index="factor", values="ic").sort("factor"))
    print(R.pivot(on=["w", "h"], index="factor", values="top_bot").sort("factor"))


if __name__ == "__main__":
    mac = macro_series()
    D = pl.concat([scan(s, mac) for s in E.SYMBOLS], how="diagonal_relaxed")
    D.write_parquet(os.path.join(E.OUT, f"new_data_scan{E.TAG}.parquet"))
    report(D)
