"""BTC 숏 찾기 — 가격 모양이 아닌 정보(정민님 2026-10-29 "계속 찾아"). 사전 등록 = pipeline/results/session_20261028_zone3_presplit_engine.md §35.

  튜닝 없음, 교과서 기본값 고정, 전부 출력. 하락 장세 문 = 마감된 일봉 종가 < 일봉 EMA200(문 있음/없음 둘 다).
  1 일봉 돈치안(터틀 20/10 · 55/20, 손절 2 ATR20) 2 롱 과열 되돌림(펀딩 90 백분위 ∧ OI 3일 변화 80 백분위 ∧ 30일 고가 2 % 안 → 4H 종가 < 직전 4H 저가)
  3 포지션 엇갈림(상위 롱숏비 24h 변화 하위 10 % ∧ 전체 롱숏비 상위 10 % → 4H 종가 < EMA20) 4 CVD 약세 다이버전스(→ 4H 종가 < 직전 스윙 저점)
  4H 계열 관리 = btc_all_in.exit_short(돌파 숏과 같음). 통과 = 문 있음 단독 평균 R > 0 이 2022 와 2023 이후 둘 다.

Usage (repo root):  python/.venv/Scripts/python.exe -X utf8 scripts/research/btc_short_hunt.py
"""
from __future__ import annotations

import os
import sys

import numpy as np
import polars as pl
from numba import njit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import btc_all_in as BI  # noqa: E402
import btc_all_scen as A  # noqa: E402
import scenario_lab as L  # noqa: E402
import support_ladder_size as SZ  # noqa: E402
import zone_signal_study as Z  # noqa: E402

E = L.E
US = A.US
MIN, H4, DAY = 60 * 10**6, 240 * 60 * 10**6, 86400 * 10**6
LOADS = (("2020-08-01", "2025-09-11"), ("2026-05-15", "2026-10-28"))   # 예열이 HF1-KRAKEN(2018~2019 읽기 금지)·B08 에 닿지 않게
C_LOSS, C_WIN = 0.002, 0.0012
FAM = {"T20": "일봉 돈치안 20/10", "T55": "일봉 돈치안 55/20", "CROWD": "롱 과열 되돌림", "POS": "포지션 엇갈림", "CVD": "CVD 다이버전스"}


@njit(cache=True)
def turtle_walk(mo, mh, mc, j, e, stop, lvl, end, cost):
    """숏 j 분 시가 진입. 손절(고정) 또는 직전 n_out 일 고가(lvl, 분마다) 중 먼저 닿는 것. 반환 (R, 마지막 인덱스)."""
    rr = (stop - e) / e
    for q in range(j, end):
        lv = min(stop, lvl[q])
        if mh[q] >= lv:
            x = lv if q == j else max(lv, mo[q])
            return ((e - x) / e - cost) / rr, q
    x = mc[end - 1]
    return ((e - x) / e - cost) / rr, end - 1


def asof(ts: np.ndarray, at: np.ndarray, val: np.ndarray, stale: int | None = None) -> np.ndarray:
    q = np.searchsorted(at, ts, side="right") - 1
    out = np.where(q >= 0, val[np.clip(q, 0, None)], np.nan)
    if stale is not None:
        out = np.where((q >= 0) & (ts - at[np.clip(q, 0, None)] <= stale), out, np.nan)
    return out


def past_quantile(x: np.ndarray, w: int, qv: float, min_n: int = 100) -> np.ndarray:
    """x[k] 까지(포함) 직전 w 개의 qv 백분위. 유효값이 min_n 미만이면 nan."""
    out = np.full(len(x), np.nan)
    for k in range(len(x)):
        a = x[max(0, k - w + 1):k + 1]
        a = a[np.isfinite(a)]
        if len(a) >= min_n:
            out[k] = np.quantile(a, qv)
    return out


def span_trades(st: str, en: str, fa, fv, sym: str = "BTC") -> list[dict]:
    E.START, E.END, E.WARMUP_DAYS = st, en, (225 if st.startswith("2026") else 210)   # 2026 예열이 B08(2025-09-11~10-01)에 닿지 않게
    m1 = E.load_1m(sym)
    mt = m1["t"].to_numpy()
    mo, mh, ml, mc = (m1[x].to_numpy() for x in ("o", "h", "l", "c"))
    n = len(mt)
    lo, hi = US(st), US(en)
    # 일봉 · 하락 문
    ctD, oD, hD, lD, cD = L._bars_ohlc(m1, 1440)
    pD = np.concatenate([[cD[0]], cD[:-1]])
    atrD = L._wilder(np.maximum(hD - lD, np.maximum(abs(hD - pD), abs(lD - pD))), 20)
    emaD = E.ema(cD, 200)
    bearD = (cD < emaD) & (np.arange(len(cD)) >= 200)

    def bear_at(t):
        q = np.searchsorted(ctD, t, side="right") - 1
        return bool(q >= 0 and bearD[q])
    out = []

    def rec(fam, j, xi, R, e, stop, t_sig):
        sp = (stop - e) / e
        out.append(dict(fam=fam, t=int(mt[j]), tx=max(int(mt[xi]), int(mt[j]) + 1), R=float(R), u=float(R) * sp, stop=sp, bear=bear_at(t_sig)))

    # 1 터틀
    qmin = np.clip(np.searchsorted(ctD, mt, side="right") - 1, 0, None)
    for fam, n_in, n_out in (("T20", 20, 10), ("T55", 55, 20)):
        lowN = pl.Series(lD).rolling_min(n_in).shift(1).to_numpy()
        hiOut = pl.Series(hD).rolling_max(n_out).to_numpy()
        lvl = np.where(np.isfinite(hiOut[qmin]), hiOut[qmin], np.inf)
        busy = 0
        for i in range(n_in + 1, len(ctD)):
            if not (lo <= ctD[i] < hi) or ctD[i] < busy or not np.isfinite(lowN[i]) or not (atrD[i] > 0):
                continue
            if cD[i] < lowN[i]:
                j = int(np.searchsorted(mt, ctD[i]))
                if j >= n - 2:
                    continue
                e = mo[j]
                stop = e + 2.0 * atrD[i]
                R, xi = turtle_walk(mo, mh, mc, j, e, stop, lvl, n, C_LOSS)
                busy = int(mt[xi]) + MIN
                rec(fam, j, xi, R, e, stop, int(ctD[i]))
    # 4H 공통
    ct4, o4, h4, l4, c4 = L._bars_ohlc(m1, 240)
    p4 = np.concatenate([[c4[0]], c4[:-1]])
    atr4 = L._wilder(np.maximum(h4 - l4, np.maximum(abs(h4 - p4), abs(l4 - p4))), 14)
    ema20 = E.ema(c4, 20)
    cx = L.minute_context(m1)
    sh4 = BI.swing_high4(m1)

    def short_at(fam, m, stop, t_sig):
        """4H 마감 m 다음 분 시가 숏. 반환 청산 시각(바쁨)."""
        j = int(np.searchsorted(mt, ct4[m]))
        if j >= n - 2:
            return 0
        e = mo[j]
        if not (stop > e * 1.0005):
            return 0
        R, xi = BI.exit_short(mh, ml, mc, j, e, stop, n, sh4, cx["at4"], 0.5, 2, C_LOSS, C_WIN)
        rec(fam, j, xi, R, e, stop, t_sig)
        return int(mt[xi]) + MIN
    ok4 = (ct4 >= lo) & (ct4 < hi) & (atr4 > 0)
    # 2 롱 과열
    f_now = asof(ct4, fa, fv)
    f_q90 = np.full(len(ct4), np.nan)
    for k in range(len(ct4)):
        a, b = np.searchsorted(fa, ct4[k] - 90 * DAY, side="right"), np.searchsorted(fa, ct4[k], side="right")
        if b - a >= 100:
            f_q90[k] = np.quantile(fv[a:b], 0.9)
    oa, ov = Z.load_series(sym, "open_interest_hist_1m", "sum_open_interest_e8", "open_time")
    oa, ov = np.asarray(oa, np.int64), np.asarray(ov, float)
    keep = ov > 0
    oi4 = asof(ct4, oa[keep], ov[keep], stale=2 * 3600 * 10**6)
    ch3 = np.full(len(ct4), np.nan)
    ch3[18:] = oi4[18:] / oi4[:-18] - 1.0
    ch3_q80 = past_quantile(ch3, 540, 0.8)
    h30 = pl.Series(h4).rolling_max(180).to_numpy()
    busy = 0
    for k in range(180, len(ct4)):
        if not ok4[k] or ct4[k] < busy:
            continue
        if f_now[k] >= f_q90[k] and ch3[k] >= ch3_q80[k] and c4[k] >= 0.98 * h30[k]:
            for m in range(k + 1, min(k + 7, len(ct4))):
                if c4[m] < l4[m - 1]:
                    busy = short_at("CROWD", m, float(np.max(h4[k - 179:m + 1])) + 0.25 * atr4[m], int(ct4[m]))
                    break
    # 3 포지션 엇갈림
    pa, ptop = Z.load_series(sym, "positioning_1m", "top_position_long_short_ratio_e8", "open_time")
    ga, pglb = Z.load_series(sym, "positioning_1m", "global_long_short_ratio_e8", "open_time")
    pa, ptop, ga, pglb = np.asarray(pa, np.int64), np.asarray(ptop, float), np.asarray(ga, np.int64), np.asarray(pglb, float)
    st_ = 3600 * 10**6
    top_now, top_24 = asof(ct4, pa, ptop, st_), asof(ct4 - DAY, pa, ptop, st_)
    glb = asof(ct4, ga, pglb, st_)
    tch = top_now / top_24 - 1.0
    tch_q10, glb_q90 = past_quantile(tch, 540, 0.1), past_quantile(glb, 540, 0.9)
    busy = 0
    for k in range(20, len(ct4)):
        if not ok4[k] or ct4[k] < busy:
            continue
        if tch[k] <= tch_q10[k] and glb[k] >= glb_q90[k]:
            for m in range(k, min(k + 7, len(ct4))):
                if c4[m] < ema20[m]:
                    busy = short_at("POS", m, float(np.max(h4[m - 11:m + 1])) + 0.1 * atr4[m], int(ct4[m]))
                    break
    # 4 CVD 다이버전스
    d4 = (m1.with_columns(bt=(pl.col("t") // H4) * H4 + H4, dl=2.0 * pl.col("tb") - pl.col("v")).group_by("bt").agg(pl.col("dl").sum()).sort("bt"))
    dl4 = asof(ct4, d4["bt"].to_numpy(), d4["dl"].to_numpy())
    dl4 = np.where(np.isin(ct4, d4["bt"].to_numpy()), dl4, np.nan)
    cvd20 = pl.Series(dl4).rolling_sum(20).to_numpy()
    piv_h = [i for i in range(4, len(h4) - 4) if h4[i] == h4[i - 4:i + 5].max() and h4[i] > h4[i - 4:i].max()]
    piv_l = [i for i in range(4, len(l4) - 4) if l4[i] == l4[i - 4:i + 5].min() and l4[i] < l4[i - 4:i].min()]
    conf_l = np.array([i + 4 for i in piv_l], np.int64)
    busy = 0
    for a_, b_ in zip(piv_h[:-1], piv_h[1:]):
        k = b_ + 4                                     # 새 스윙 고점이 확정되는 봉
        if k >= len(ct4) or not ok4[k] or ct4[k] < busy:
            continue
        if h4[b_] > h4[a_] and np.isfinite(cvd20[b_]) and np.isfinite(cvd20[a_]) and cvd20[b_] < cvd20[a_]:
            for m in range(k + 1, min(k + 13, len(ct4))):
                ql = np.searchsorted(conf_l, m, side="right") - 1
                if ql < 0:
                    break
                if c4[m] < l4[piv_l[ql]]:
                    busy = short_at("CVD", m, h4[b_] + 0.1 * atr4[m], int(ct4[m]))
                    break
    pos_ok = np.isfinite(glb) & ok4
    yrs = (ct4 // (365.2425 * DAY) + 1970).astype(int)
    print(f"  {st}~{en}: 거래 {len(out)} · 롱숏비 있는 4H 비율 " + " · ".join(f"{y} {pos_ok[(yrs == y) & ok4].mean():.0%}" for y in sorted(set(yrs[ok4]))), flush=True)
    episodes = []
    run_ = None
    for i in range(len(ctD)):
        inside = lo <= ctD[i] < hi
        if inside and bearD[i]:
            run_ = [int(ctD[i] - DAY), int(ctD[i])] if run_ is None else [run_[0], int(ctD[i])]
        elif run_ is not None:
            episodes.append(tuple(run_))
            run_ = None
    if run_ is not None:
        episodes.append(tuple(run_))
    return out, [ep for ep in episodes if ep[1] - ep[0] >= 20 * DAY]


def longs_all() -> list[dict]:
    d = pl.read_parquet(os.path.join(A.R3, "zone3", "support_ladder", "diag_events.parquet")).filter(pl.col("sym") == "BTC")
    rule = (pl.col("btc_ath") >= -0.507) & (pl.col("rally30") <= 0.347) & pl.col("btc_ath").is_not_nan() & pl.col("rally30").is_not_nan()
    sp = [dict(src="SP", side=1, t=r["t_fill"], tx=r["x_TR"], u=r["stop_pct"] * r["r_TR"], stop=r["stop_pct"]) for r in SZ.take(d.filter(rule), 1)]
    b = pl.read_parquet(os.path.join(A.R3, "scenario_lab", "trades_engine_v2.parquet")).filter((pl.col("leg") == "B") & (pl.col("x") == "X1") & (pl.col("sym") == "BTC"))
    brk = [dict(src="BRK", side=1, t=r["t"], tx=r["tx"], u=r["stop_pct"] * r["r"], stop=r["stop_pct"]) for r in b.iter_rows(named=True)]
    spans = [(US(a), US(b_)) for a, b_ in LOADS]
    return [x for x in sp + brk if any(a <= x["t"] < b_ for a, b_ in spans)]


def main() -> None:
    fa, fv = Z.load_series("BTC", "funding_1m", "funding_rate_e8", "funding_time")
    fa, fv = np.asarray(fa, np.int64), np.asarray(fv, float)
    trs, eps = [], []
    for st, en in LOADS:
        t_, e_ = span_trades(st, en, fa, fv)
        trs += t_
        eps += e_
    df = pl.DataFrame(trs).with_columns(year=pl.from_epoch("t", time_unit="us").dt.year())
    df.write_parquet(os.path.join(A.R3, "zone3", "btc_short_hunt_trades.parquet"))
    y23 = US("2023-01-01")
    print("\n=== 숏 계열 · 단독 평균 R(건수) — 손절 1번 = −1R, 수수료 포함 ===")
    passed = []
    for fam in FAM:
        for gated in (True, False):
            x = df.filter(pl.col("fam") == fam)
            if gated:
                x = x.filter(pl.col("bear"))
            if not x.height:
                print(f"  {FAM[fam]} · {'하락 문' if gated else '문 없음'}: 거래 없음")
                continue
            a = x.filter(pl.col("year") == 2022)
            b = x.filter(pl.col("t") >= y23)
            m22 = float(a["R"].mean()) if a.height else float("nan")
            m23 = float(b["R"].mean()) if b.height else float("nan")
            ok = gated and a.height > 0 and b.height > 0 and m22 > 0 and m23 > 0
            if ok:
                passed.append(fam)
            yr = x.group_by("year").agg(pl.len().alias("n"), pl.col("R").mean().alias("r")).sort("year").rows()
            print(f"  {FAM[fam]} · {'하락 문' if gated else '문 없음'}: 전체 {x['R'].mean():+.2f}R({x.height}) · 승률 {float((x['R'] > 0).mean()):.0%} · "
                  f"2022 {m22:+.2f}R({a.height}) · 2023~ {m23:+.2f}R({b.height}) · 손절폭 중앙 {100 * x['stop'].median():.1f}% {'→ 통과' if ok else ''}")
            print("      해마다: " + " · ".join(f"{y} {r:+.2f}R({k})" for y, k, r in yr))
    print("\n=== 하락 구간(일봉 종가 < EMA200, 20일 이상)별 하락 문 숏 평균 R(건수) ===")
    for a_, b_ in eps:
        x = df.filter(pl.col("bear") & (pl.col("t") >= a_) & (pl.col("t") < b_))
        cells = []
        for fam in FAM:
            y = x.filter(pl.col("fam") == fam)
            cells.append(f"{FAM[fam]} {y['R'].mean():+.2f}R({y.height})" if y.height else f"{FAM[fam]} —")
        d0, d1 = str(np.datetime64(a_, "us"))[:10], str(np.datetime64(b_, "us"))[:10]
        print(f"  {d0}~{d1}({(b_ - a_) // DAY}일): " + " · ".join(cells))
    lg = longs_all()
    base = A.run(lg, 5.0, 0.2, fa, fv)
    print(f"\n=== 롱 둘 계좌(5배 · 증거금 20 %, 2020-07~)에 하락 문 숏 넣기 — 해마다 수익 ===\n  롱 둘만: 전체 {100 * (base['eq'] - 1):+,.0f}% · 낙폭 {100 * base['mdd']:.0f}% · {A.yearly(base)}")
    for fam in FAM:
        sh = [dict(src=fam, side=-1, t=r["t"], tx=r["tx"], u=r["u"], stop=r["stop"]) for r in df.filter((pl.col("fam") == fam) & pl.col("bear")).to_dicts()]
        o = A.run(lg + sh, 5.0, 0.2, fa, fv)
        print(f"  + {FAM[fam]}: 전체 {100 * (o['eq'] - 1):+,.0f}% · 낙폭 {100 * o['mdd']:.0f}% · {A.yearly(o)}")
    print(f"\n통과(사전 기준: 하락 문 단독 2022 > 0 ∧ 2023~ > 0): {', '.join(FAM[f] for f in passed) or '없음'}")


def sign_check() -> None:
    """§35 부호 확인: 같은 값 그대로 ETH · SOL · XRP(자기 일봉 EMA200 문). 고르는 데 쓰지 않는다."""
    y23 = US("2023-01-01")
    for sym in ("ETH", "SOL", "XRP"):
        fa, fv = Z.load_series(sym, "funding_1m", "funding_rate_e8", "funding_time")
        fa, fv = np.asarray(fa, np.int64), np.asarray(fv, float)
        trs = []
        for st, en in (("2022-03-01", "2025-09-11"), ("2026-05-15", "2026-10-28")):   # 자료 시작 2021-08 + EMA200 예열
            trs += span_trades(st, en, fa, fv, sym)[0]
        df = pl.DataFrame(trs).with_columns(year=pl.from_epoch("t", time_unit="us").dt.year())
        print(f"\n=== {sym} · 하락 문 / 문 없음 — 평균 R(건수) ===")
        for fam in FAM:
            cells = []
            for gated in (True, False):
                x = df.filter((pl.col("fam") == fam) & (pl.col("bear") if gated else pl.lit(True)))
                a, b = x.filter(pl.col("year") == 2022), x.filter(pl.col("t") >= y23)
                f = lambda z: f"{z['R'].mean():+.2f}R({z.height})" if z.height else "—"  # noqa: E731
                cells.append(f"{'하락 문' if gated else '문 없음'} 전체 {f(x)} · 2022 {f(a)} · 2023~ {f(b)}")
            print(f"  {FAM[fam]}: " + " | ".join(cells))


if __name__ == "__main__":
    sign_check() if "--sign" in sys.argv else main()
