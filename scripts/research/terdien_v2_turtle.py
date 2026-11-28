"""일봉 55일 돌파 첫 진입(터틀식) (2026-10-25, 루프 9회차 — 일봉 추세선 돌파만 합격 → 같은 큰 시간봉 사건 계열 확장).
사전 등록(1회, 업계 통상값 Donchian 55 · N = 일봉 ATR 20 · 손절 2N 은 터틀 원본 수치, 추적 4N 은 사양 a 와 같은 비율):
  사건 = 일봉 종가가 직전 55일 최고가 위(롱) / 최저가 아래(숏), 진입 = 일봉 마감 다음 1분 시가, 메이저 · 종목당 1포지션.
  청산 = 손절 2N · +1R 뒤 최고 유리가에서 4N 추적 · 목표 20N · 최대 60일. 롱은 일봉 EMA50 위에서만(사양 a 규칙 1 과 같음) — 변형 A,
  규칙 없음 — 변형 B.
  합격선 = 개발 2021-08~2025-09 비용 후 t > 2 · 연도별 평균 ≥ 0(10건 이상 연도), 최근 창 평균 > 0. 합격 시 사양 c 포트폴리오에 더해 같은 낙폭 비교.
사용: TV2_TF=240 py -3.12 scripts/research/terdien_v2_turtle.py
"""
import os
import sys

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
import portfolio_eval as PE
import terdien_v2 as V
import terdien_v2_panel as P

DC, NA, SL_M, TRAIL, TP_M, MAX_D = 55, 20, 2.0, 4.0, 20.0, 60


def run(seg, rule):
    rows = []
    for sym in P.MAJOR:
        E.START, E.END = P.SEGS[seg]; m = E.load_1m(sym)
        if m.is_empty():
            continue
        b = P.resample(m, 1440); n = E.wilder_atr(b, NA)
        h = b["h"].to_numpy(); l = b["l"].to_numpy(); c = b["c"].to_numpy(); t = b["close_t"].to_numpy()
        e50 = pl.Series(c).ewm_mean(span=50, adjust=False).to_numpy()
        sig_t, sig_l, sig_a = [], [], []
        for i in range(max(DC, 60), len(c)):
            hi = h[i - DC:i].max(); lo = l[i - DC:i].min()
            if c[i] > hi and (rule == "B" or c[i] > e50[i]):
                sig_t.append(t[i]); sig_l.append(True); sig_a.append(n[i])
            elif c[i] < lo:
                sig_t.append(t[i]); sig_l.append(False); sig_a.append(n[i])
        if not sig_t:
            continue
        mt = m["t"].to_numpy(); mo, mh, ml, mc = (m[k].to_numpy() for k in ("o", "h", "l", "c"))
        st = np.array(sig_t, np.int64); lg = np.array(sig_l); a = np.array(sig_a, float); z = np.zeros(len(a))
        tk, pin, pout, why, te = V.simulate(mt, mo, mh, ml, mc, st, lg, a, SL_M, TP_M, MAX_D * 1440, 0, 1.0, TRAIL, 0.0, 0, z, z, 0.0)
        dd = np.where(lg, 1.0, -1.0); risk = SL_M * a / pin
        df = pl.DataFrame(dict(sym=[sym] * len(st), t=st, long=lg, atr=a, taken=tk, entry=pin, exit_px=pout, why=why, t_exit=te,
                               net=((pout - pin) / pin * dd - V.COST) / risk, stop_pct=risk, sl=pin - dd * SL_M * a, tp=pin + dd * TP_M * a))
        rows.append(df.filter(pl.col("taken")))
    return pl.concat(rows).sort("t")


def book(seg, tu):
    mk = lambda df, k: [dict(sl=k, sym=q["sym"], t=q["t"], t_exit=q["t_exit"], net=q["net"], z=0.0, stop_pct=q["stop_pct"], long=q["long"]) for q in df.iter_rows(named=True)]
    a0, b0 = P.SEGS[seg]; a0 = "2022-08-01" if seg == "dev" else a0; lo = int(np.datetime64(a0).astype("datetime64[us]").astype(np.int64))
    base = pl.read_parquet(os.path.join(P.OUT, f"trades_base_{seg}.parquet")); adds = pl.read_parquet(os.path.join(P.OUT, f"trades_adds_{seg}.parquet"))
    tl = pl.read_parquet(os.path.join(P.OUT, f"trades_d1tl_{seg}.parquet")).filter(pl.col("t") >= lo); tu = tu.filter(pl.col("t") >= lo)
    syms = sorted(set(base["sym"].to_list()) | set(tl["sym"].to_list()) | set(tu["sym"].to_list()))
    for s in syms:
        PE.CAP.setdefault(s, 10)
    bars = PE.load_mtm_bars(syms, a0, b0); adv = PE.load_adv(syms, a0, b0); yrs = (np.datetime64(b0) - np.datetime64(a0)).astype(int) / 365
    c = mk(base, "BASE") + mk(adds, "ADD") + mk(tl, "TL")
    for nm, rr, w in (("사양 c 2·1·2", c, {"BASE": 0.02, "ADD": 0.01, "TL": 0.02}), ("사양 c + 55일 돌파 1%", c + mk(tu, "TU"), {"BASE": 0.02, "ADD": 0.01, "TL": 0.02, "TU": 0.01}),
                      ("사양 c 1.5·0.75·1.5 + 55일 1.5%", c + mk(tu, "TU"), {"BASE": 0.015, "ADD": 0.0075, "TL": 0.015, "TU": 0.015})):
        o = PE.sim_book(sorted(rr, key=lambda r: r["t"]), w, bars=bars, adv=adv, one_per_sym=False)
        print(f"   {nm}: {o['eq']:.2f}배 · 연 {(o['eq'] ** (1 / yrs) - 1) * 100:+.0f}% · 낙폭 {o['mdd_mtm']*100:.1f}% · 거래 {o['n']}")


def main():
    res = {}
    for seg in ("dev", "recent"):
        for rule in ("A", "B"):
            tr = run(seg, rule)
            print(f"\n[{seg}] 변형 {rule}")
            res[f"{seg}_{rule}"] = V.summarize(tr, "  55일 돌파")
            if seg == "dev":
                y = tr.with_columns(yr=pl.from_epoch("t", time_unit="us").dt.year()).group_by("yr").agg(n=pl.len(), r=pl.col("net").mean()).sort("yr")
                print("   연도별:", " · ".join(f"{a} n{b} {c:+.2f}R" for a, b, c in y.iter_rows()))
            for L in (True, False):
                g = tr.filter(pl.col("long") == L)
                if g.height:
                    print(f"     {'롱' if L else '숏'} n={g.height} 평균 {g['net'].mean():+.3f}R")
            tr.with_columns(p=pl.lit(0.0)).write_parquet(os.path.join(P.OUT, f"trades_turtle{rule}_{seg}.parquet"))
            if rule == "A":
                book(seg, tr)
    V.record_trial("turtle55", dict(dc=DC, n=NA, sl=SL_M, trail=TRAIL, tp=TP_M, max_d=MAX_D), res)


if __name__ == "__main__":
    main()
