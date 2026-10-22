"""TIDE-9 데이터 층 (2026-10-22) — 4H 격자 위 9축 원시값 (점시간).

scripts/research/minimax_tide.py 의 전략 층이 쓰는 원천 읽기와 지표 패널을 담당한다.
원천(전부 available_at ≤ 조회시각):
  bars_1m            → 4H MACD 히스토그램 부호(모멘텀)
  funding_1m         → 펀딩 90d 백분위(캐리)
  open_interest_hist_1m → OI 24h 변화(레버리지)
  options/dvol_btc   → BTC DVOL 90d z(변동성)
  macro/macro_surprise.v1 → 시장임플라이드 대비 서프라이즈 z(매크로 충격)
  positioning_1m     → 탑트레이더 L/S − 전체 L/S(스마트머니 랭크)
  positioning/cftc_tff_* → 딜러 / Other Reportables / Nonreportable 순포지션

Usage: py -3.12 scripts/research/tide_panel.py [research|2026]
"""
import json
import os
import sys

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
import feature_scan as F

US = lambda d: int(np.datetime64(d, "us").astype(np.int64))
H = 3600 * 10**6
DAY = 24 * H
SYMBOLS = ["BTC", "ETH", "SOL", "XRP"]
LAKE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "data", "lake")
GRID_WARMUP = 150 * DAY
Z_WIN = 540
Z_MINP = 270
RESEARCH = (US("2022-08-01"), US("2025-03-26"))
WIN_2026 = (US("2026-05-15"), US("2026-10-19"))


# --------------------------------------------------------------------------- 수학
def trailing_mean(t_avail, v, grid, win):
    """grid 각 시각의 [t−win, t] 구간(available_at ≤ t) 평균. NaN 제외."""
    ok = np.isfinite(v)
    ta, va = np.asarray(t_avail)[ok], np.asarray(v)[ok]
    cs = np.concatenate([[0.0], np.cumsum(va)])
    j = np.searchsorted(ta, grid, side="right")
    i = np.searchsorted(ta, grid - win, side="left")
    n = j - i
    return np.where(n > 0, (cs[j] - cs[i]) / np.maximum(n, 1), np.nan)


def asof_last(t_avail, v, grid):
    j = np.searchsorted(np.asarray(t_avail), grid, side="right") - 1
    out = np.full(len(grid), np.nan)
    ok = j >= 0
    out[ok] = np.asarray(v)[j[ok]]
    return out


def rolling_z(x, win=Z_WIN, minp=Z_MINP):
    """트레일링 z (NaN 안전, 현재 봉 포함 = 그 시점까지 정보만)."""
    ok = np.isfinite(x)
    xf = np.where(ok, x, 0.0)
    cs = np.concatenate([[0.0], np.cumsum(xf)])
    cs2 = np.concatenate([[0.0], np.cumsum(xf * xf)])
    cnt = np.concatenate([[0], np.cumsum(ok.astype(int))])
    idx = np.arange(len(x))
    lo = np.maximum(0, idx - win + 1)
    c1 = cnt[idx + 1] - cnt[lo]
    c2 = cs[idx + 1] - cs[lo]
    s2 = cs2[idx + 1] - cs2[lo]
    mean = np.where(c1 > 0, c2 / np.maximum(c1, 1), np.nan)
    var = np.where(c1 > 1, np.maximum(s2 / np.maximum(c1, 1) - mean ** 2, 0.0), np.nan)
    sd = np.sqrt(var)
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where((c1 >= minp) & (sd > 0), (x - mean) / sd, np.nan)


def grid_4h(t0, t1):
    step = 4 * H
    return np.arange((t0 // step) * step, t1, step, dtype=np.int64)


# --------------------------------------------------------------------------- 원천
def _duck(sym, kind):
    import duckdb
    root = E.lake(sym)
    if kind == "positioning":
        q = f"""select epoch_us(available_at)::BIGINT a, top_position_long_short_ratio_e8/1e8 top,
                       global_long_short_ratio_e8/1e8 g
                from read_parquet('{root}/{sym}/positioning_1m/year=202[1-6]/*/*.parquet')
                qualify row_number() over (partition by open_time order by revision desc)=1 order by 1"""
    elif kind == "funding":
        q = f"""select epoch_us(funding_time)::BIGINT ft, funding_rate_e8/1e8 r
                from read_parquet('{root}/{sym}/funding_1m/year=202[1-6]/*/*.parquet')
                qualify row_number() over (partition by funding_time order by revision desc)=1 order by 1"""
    else:
        q = f"""select epoch_us(available_at)::BIGINT a, sum_open_interest_e8/1e8 v
                from read_parquet('{root}/{sym}/open_interest_hist_1m/year=202[1-6]/*/*.parquet')
                qualify row_number() over (partition by open_time order by revision desc)=1 order by 1"""
    return duckdb.connect().execute(q).fetchnumpy()


def dvol_series():
    dv = F.load_json_rows(os.path.join(LAKE, "options", "dvol_btc.v1.json"))
    return F.series(dv, "at_us", "close_e8")


def cftc_series(sym):
    """CFTC TFF: 딜러 / Other Reportables / Nonreportable 순포지션 (OI 대비 비율). available_at 기준."""
    if sym not in ("BTC", "ETH"):
        return None
    p = os.path.join(LAKE, "positioning", f"cftc_tff_{sym.lower()}.v1.json")
    rows = sorted(json.load(open(p, encoding="utf-8"))["rows"], key=lambda r: r["available_at_us"])
    t = np.array([r["available_at_us"] for r in rows], np.int64)
    oi = np.array([max(r["open_interest_contracts"], 1) for r in rows], float)
    out = {}
    for key, lk, sk in (("dealer", "dealer_long_contracts", "dealer_short_contracts"),
                        ("other", "other_rept_long_contracts", "other_rept_short_contracts"),
                        ("nonrep", "nonrept_long_contracts", "nonrept_short_contracts")):
        out[key] = (np.array([r[lk] for r in rows], float) - np.array([r[sk] for r in rows], float)) / oi
    return t, out


def macro_shocks():
    """매크로 서프라이즈 — 시장 임플라이드 대비 z. 같은 kind 의 과거 |z| 중앙값 대비 상대 크기.
    24h 동안 '충격' 으로 작동한다(변동성 충격 가드 — 방향 베팅 아님)."""
    p = os.path.join(LAKE, "macro", "macro_surprise.v1.json")
    rows = [r for r in json.load(open(p, encoding="utf-8"))["rows"] if r.get("status") == "MEASURED"]
    out = []
    for kind in sorted({r["kind"] for r in rows}):
        sub = sorted([r for r in rows if r["kind"] == kind], key=lambda r: r["release_at_us"])
        for i, r in enumerate(sub):
            z = r["z_e8"] / 1e8
            prior = [abs(x["z_e8"]) / 1e8 for x in sub[:i]]
            med = float(np.median(prior)) if len(prior) >= 4 else 0.0
            rel = abs(z) / med if med > 0 else 0.0
            out.append((int(r["release_at_us"]), float(min(2.0, max(0.0, rel - 1.5)))))
    return out


# --------------------------------------------------------------------------- 패널
def build_panel(sym, t0, t1):
    """4H 격자에 TIDE 9축의 원시값."""
    g = grid_4h(t0 - GRID_WARMUP, t1)
    m1 = E.load_1m(sym)
    b = E.resample(m1, 240)
    bc, bct = b["c"].to_numpy(), b["close_t"].to_numpy()
    macd_sign = np.sign(F.macd(bc))
    pos, fun, oi = _duck(sym, "positioning"), _duck(sym, "funding"), _duck(sym, "oi")
    top = trailing_mean(pos["a"], pos["top"], g, 24 * H)
    glob = trailing_mean(pos["a"], pos["g"], g, 24 * H)
    lt = np.log(np.where(top > 0, top, np.nan))
    lg = np.log(np.where(glob > 0, glob, np.nan))
    z_gap = rolling_z(lt - lg)
    fr, frs = fun["ft"], fun["r"]
    fp = np.full(len(frs), np.nan)
    for i in range(270, len(frs)):
        fp[i] = (frs[i - 270:i] < frs[i]).mean()
    fund_pct = asof_last(fr, fp, g)
    oi_now = asof_last(oi["a"], oi["v"], g)
    oi_24 = asof_last(oi["a"], oi["v"], g - DAY)
    with np.errstate(divide="ignore", invalid="ignore"):
        oi_chg = np.where((oi_now > 0) & (oi_24 > 0), oi_now / oi_24 - 1.0, np.nan)
    dvt, dvv = dvol_series()
    dvol_z = rolling_z(asof_last(dvt, dvv / 1e8, g))
    cf = cftc_series(sym)
    z_dealer = np.full(len(g), np.nan)
    z_other = np.full(len(g), np.nan)
    z_nonrep = np.full(len(g), np.nan)
    if cf is not None:
        ct, legs = cf
        for key, arr in (("dealer", z_dealer), ("other", z_other), ("nonrep", z_nonrep)):
            arr[:] = rolling_z(asof_last(ct, legs[key], g), win=Z_WIN, minp=8)
    data = dict(sym=sym, t=g, macd_sign=asof_last(bct, macd_sign, g), fund_pct=fund_pct,
                oi_chg=oi_chg, dvol_z=dvol_z, z_gap=z_gap, z_dealer=z_dealer, z_other=z_other, z_nonrep=z_nonrep)
    keep = g >= t0
    return pl.DataFrame({k: (v[keep] if isinstance(v, np.ndarray) else v) for k, v in data.items()})


def set_window(start, end):
    """edge_scan 의 1m 로딩 구간을 바꾼다(2026 창 등)."""
    import importlib
    os.environ["EDGE_START"], os.environ["EDGE_END"] = start, end
    importlib.reload(E)
    E.START, E.END = start, end
    E.WARMUP_DAYS = 200
    return E


def build_panels(window, tag):
    t0, t1 = window
    E.WARMUP_DAYS = 200
    D = pl.concat([build_panel(s, t0, t1) for s in SYMBOLS], how="diagonal_relaxed")
    path = os.path.join(E.OUT, f"mmx_tide_panel{tag}.parquet")
    D.write_parquet(path)
    print(f"[{tag}] 패널 {D.height}행 → {path}")
    return D


if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "research"
    if which == "2026":
        set_window("2026-05-15", "2026-10-19")
        build_panels(WIN_2026, "_2026")
    else:
        build_panels(RESEARCH, "")
