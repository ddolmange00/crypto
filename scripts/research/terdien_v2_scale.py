"""계획 물타기 · 분할 진입 (2026-10-25, 루프 5회차 — 정민님 "진입을 못하더라도 손익비 좋게 손절하거나 물타서 수익" ·
메모리 '무효화선 기준 총위험 고정 분할 · 계획 물타기').
사전 등록(1회): 대상 = 사양 a 첫 진입(trades_base) 그대로(같은 신호 · 같은 손절선 S = e1 ∓ 2 ATR · +1R 뒤 4 ATR 추적 · 같은 청산).
  1차 = 신호 다음 1분 시가 e1, 2차 = 지정가 L = e1 ∓ k·ATR(k = 0.5 · 1.0 두 변형), 같은 수량 u, 손절선 공유.
  총위험 고정: u·|e1 − S| + u·|L − S| = 1R → u = 1R ÷ ((2 + 2 − k)·ATR). 2차가 안 채워지면 그 거래 위험은 1R 보다 작다.
  2차 유효 = 진입 뒤 +1R(추적 시작) 전, 청산 전. 청산은 두 몫 같은 시각 · 같은 가격. 비용 = 다리마다 COST × 명목.
  비교 = 같은 거래의 단일 진입 1R. 합격선 = 개발(2022-08~) 거래당 평균 R 이 단일보다 크고 포트폴리오(같은 위험)가 수익·낙폭 모두 같거나 나음, 최근 창 같은 방향.
사용: TV2_TF=240 py -3.12 scripts/research/terdien_v2_scale.py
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

SL_M = 2.0
KS = (0.5, 1.0)
LO = int(np.datetime64("2022-08-01").astype("datetime64[us]").astype(np.int64))


def scale(seg, k):
    tr = pl.read_parquet(os.path.join(P.OUT, f"trades_base_{seg}.parquet"))
    out = []
    for sym in tr["sym"].unique().to_list():
        s = tr.filter(pl.col("sym") == sym).sort("t")
        E.START, E.END = P.SEGS[seg]; m = E.load_1m(sym)
        mt = m["t"].to_numpy(); mh = m["h"].to_numpy(); ml = m["l"].to_numpy()
        for r in s.iter_rows(named=True):
            d = 1.0 if r["long"] else -1.0; a = r["atr"]; e1 = r["entry"]; x = r["exit_px"]
            j0 = np.searchsorted(mt, r["t"]); j1 = max(np.searchsorted(mt, r["t_exit"]) - 1, j0)
            L = e1 - d * k * a; trig = e1 + d * SL_M * a
            hi = mh[j0:j1 + 1]; lo = ml[j0:j1 + 1]
            fill_ix = np.nonzero(lo <= L)[0] if d > 0 else np.nonzero(hi >= L)[0]
            trig_ix = np.nonzero(hi >= trig)[0] if d > 0 else np.nonzero(lo <= trig)[0]
            f = len(fill_ix) > 0 and (len(trig_ix) == 0 or fill_ix[0] < trig_ix[0])
            u = 1.0 / ((2 * SL_M - k) * a)  # 1R 당 수량
            pnl = u * ((x - e1) * d - V.COST * e1) + (u * ((x - L) * d - V.COST * L) if f else 0.0)
            single = ((x - e1) * d - V.COST * e1) / (SL_M * a)
            out.append(dict(sym=sym, t=r["t"], t_exit=r["t_exit"], long=r["long"], net=pnl, net_single=single, filled=f,
                            stop_pct=SL_M * a / e1, risk_used=(u * SL_M * a + (u * (2 * SL_M - k - SL_M) * a if f else 0.0))))
    return pl.DataFrame(out).sort("t")


def book(seg, df):
    mk = lambda df_, col: [dict(sl="BASE", sym=q["sym"], t=q["t"], t_exit=q["t_exit"], net=q[col], z=0.0, stop_pct=q["stop_pct"], long=q["long"]) for q in df_.iter_rows(named=True)]
    a0, b0 = P.SEGS[seg]; a0 = "2022-08-01" if seg == "dev" else a0
    syms = df["sym"].unique().to_list()
    for s in syms:
        PE.CAP.setdefault(s, 10)
    bars = PE.load_mtm_bars(syms, a0, b0); adv = PE.load_adv(syms, a0, b0); yrs = (np.datetime64(b0) - np.datetime64(a0)).astype(int) / 365
    for rb in (0.02, 0.03):
        for nm, col in (("단일", "net_single"), ("분할", "net")):
            o = PE.sim_book(mk(df, col), {"BASE": rb}, bars=bars, adv=adv, one_per_sym=False)
            print(f"     위험 {rb*100:.0f}% {nm}: {o['eq']:.2f}배 · 연 {(o['eq'] ** (1 / yrs) - 1) * 100:+.0f}% · 낙폭 {o['mdd_mtm']*100:.1f}%")


def main():
    res = {}
    for seg in ("dev", "recent"):
        for k in KS:
            df = scale(seg, k)
            if seg == "dev":
                df = df.filter(pl.col("t") >= LO)
            n = df["net"].to_numpy(); s1 = df["net_single"].to_numpy(); fl = df["filled"].to_numpy().astype(bool)
            t_ = lambda v: v.mean() / v.std() * np.sqrt(len(v))
            print(f"\n[{seg}] k={k} · 거래 {df.height} · 2차 체결 {fl.mean()*100:.0f}%")
            print(f"   단일 1R: 평균 {s1.mean():+.3f}R t {t_(s1):.2f} · 분할: 평균 {n.mean():+.3f}R t {t_(n):.2f}")
            print(f"   2차 체결 거래: 단일 {s1[fl].mean():+.3f}R → 분할 {n[fl].mean():+.3f}R (n{fl.sum()}) · 미체결: 단일 {s1[~fl].mean():+.3f}R → 분할 {n[~fl].mean():+.3f}R")
            book(seg, df)
            res[f"{seg}_{k}"] = dict(n=int(df.height), single=float(s1.mean()), scaled=float(n.mean()), fill=float(fl.mean()))
    V.record_trial("scale_in", dict(ks=KS, sl_m=SL_M, base="spec a trades_base"), res)


if __name__ == "__main__":
    main()
