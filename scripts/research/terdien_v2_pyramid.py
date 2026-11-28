"""기계식 불타기 (2026-10-25, 루프 6회차 — §17-6: 돌파 수익은 바로 가는 거래에서 나옴 → 이익 난 쪽에 더 싣기).
사전 등록(1회): 대상 = 사양 a 첫 진입(trades_base)과 같은 신호 · 같은 청산(손절 2 ATR · +1R 뒤 4 ATR 추적 · 목표 20 ATR · 16일).
  +1R(최고 유리 가격 = e + 2 ATR)에 닿는 순간 그 가격에 추가 · 그때부터 전체 손절 하한 = 본전(e)(추적이 더 유리하면 추적).
  변형 G0 = 추가 없이 본전 하한만(효과 분리) · G1 = 추가 0.5 몫(추가 위험 0.5R) · G2 = 추가 1 몫(추가 위험 1R, 원래 몫은 본전이라 총 1R).
  비용 = 다리마다 COST × 명목. 단위 R = 원래 1 몫의 손절 위험(2 ATR).
  재현 확인 = 추가·본전 없이 돌리면 trades_base 의 net 과 같아야 한다.
  합격선 = 개발(2022-08~) 포트폴리오(위험 2 · 3 %)가 사양 a 단독보다 수익 크고 낙폭 같거나 작음, 최근 창 같은 방향.
사용: TV2_TF=240 py -3.12 scripts/research/terdien_v2_pyramid.py
"""
import os
import sys

import numpy as np
import polars as pl
from numba import njit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
import portfolio_eval as PE
import terdien_v2 as V
import terdien_v2_panel as P

SL_M, TP_M, TRAIL, MAX_MIN = 2.0, 20.0, 4.0, 384 * 60
LO = int(np.datetime64("2022-08-01").astype("datetime64[us]").astype(np.int64))
VARS = {"재현": (0.0, False), "G0 본전 하한": (0.0, True), "G1 +0.5 몫": (0.5, True), "G2 +1 몫": (1.0, True)}


@njit(cache=True)
def path(mh, ml, mc, j, d, a, e, add, be):
    sl = e - d * SL_M * a; tp = e + d * TP_M * a; best = e; reached = False; trig = e + d * SL_M * a
    end = min(j + MAX_MIN, len(mc)); k = j; out = np.nan; added = False
    while k < end:
        if (ml[k] <= sl) if d > 0 else (mh[k] >= sl):
            out = sl; break
        if (mh[k] >= tp) if d > 0 else (ml[k] <= tp):
            out = tp; break
        fav = mh[k] if d > 0 else ml[k]
        if (fav - best) * d > 0:
            best = fav
        if (best - e) * d >= SL_M * a:
            if not reached:
                reached = True
                if add > 0:
                    added = True
                if be and (e - sl) * d > 0:
                    sl = e
            ns = best - d * TRAIL * a
            if (ns - sl) * d > 0:
                sl = ns
        k += 1
    if np.isnan(out):
        k = end - 1; out = mc[k]
    return out, added, trig


def run(seg, add, be):
    tr = pl.read_parquet(os.path.join(P.OUT, f"trades_base_{seg}.parquet"))
    rows = []
    for sym in tr["sym"].unique().to_list():
        s = tr.filter(pl.col("sym") == sym).sort("t")
        E.START, E.END = P.SEGS[seg]; m = E.load_1m(sym)
        mt = m["t"].to_numpy(); mh = m["h"].to_numpy(); ml = m["l"].to_numpy(); mc = m["c"].to_numpy()
        for r in s.iter_rows(named=True):
            j = np.searchsorted(mt, r["t"]); d = 1.0 if r["long"] else -1.0; a = r["atr"]; e = r["entry"]
            x, added, trig = path(mh, ml, mc, j, d, a, e, add, be)
            u = 1.0 / (SL_M * a)
            net = u * ((x - e) * d - V.COST * e) + (add * u * ((x - trig) * d - V.COST * trig) if added else 0.0)
            rows.append(dict(sym=sym, t=r["t"], t_exit=r["t_exit"], long=r["long"], net=net, net_ref=r["net"], added=added, stop_pct=SL_M * a / e))
    return pl.DataFrame(rows).sort("t")


def main():
    res = {}
    for seg in ("dev", "recent"):
        a0, b0 = P.SEGS[seg]; a0 = "2022-08-01" if seg == "dev" else a0
        out = {}
        for nm, (add, be) in VARS.items():
            df = run(seg, add, be)
            if seg == "dev":
                df = df.filter(pl.col("t") >= LO)
            out[nm] = df
        ref = out["재현"]
        print(f"\n[{seg}] 재현 확인: 최대 차이 {np.abs(ref['net'].to_numpy() - ref['net_ref'].to_numpy()).max():.4f}R")
        syms = ref["sym"].unique().to_list()
        for s in syms:
            PE.CAP.setdefault(s, 10)
        bars = PE.load_mtm_bars(syms, a0, b0); adv = PE.load_adv(syms, a0, b0); yrs = (np.datetime64(b0) - np.datetime64(a0)).astype(int) / 365
        for nm, df in out.items():
            n = df["net"].to_numpy(); t_ = n.mean() / n.std() * np.sqrt(len(n))
            line = f"  {nm}: 거래당 {n.mean():+.3f}R t {t_:.2f} · 추가 {df['added'].cast(pl.Float64).mean()*100:.0f}%"
            for rb in (0.02, 0.03):
                o = PE.sim_book([dict(sl="B", sym=q["sym"], t=q["t"], t_exit=q["t_exit"], net=q["net"], z=0.0, stop_pct=q["stop_pct"], long=q["long"])
                                 for q in df.iter_rows(named=True)], {"B": rb}, bars=bars, adv=adv, one_per_sym=False)
                line += f" | 위험 {rb*100:.0f}% {o['eq']:.2f}배 연 {(o['eq'] ** (1 / yrs) - 1) * 100:+.0f}% 낙폭 {o['mdd_mtm']*100:.1f}%"
            print(line)
            res[f"{seg}_{nm}"] = dict(avgR=float(n.mean()), t=float(t_))
    V.record_trial("pyramid", dict(vars={k: list(v) for k, v in VARS.items()}), res)


if __name__ == "__main__":
    main()
