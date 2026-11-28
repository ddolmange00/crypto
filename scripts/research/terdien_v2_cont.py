"""추세 지속 재진입 (2026-10-25, 루프 3회차 — 차트 v12: 첫 포지션이 익절·추적 청산된 뒤 추세가 이어지는 2024-02~03 BTC 52k→73k 가 비어 있음).
사전 등록(1회):
  창 = 첫 진입(4H 돌파 사양 a 또는 일봉 추세선) 거래가 비용 후 이익(net > 0)으로 끝난 시각부터, 그 방향 일봉 추세(d1_e50 부호)가
    유지되는 동안 최대 WIN_D 일.
  신호 = 창 안 4H 봉 중 4H 종가가 EMA20 쪽으로 눌렸다가(직전 봉 방향 정렬 h4_e20 ≤ 0) 다시 추세 방향으로 회복(현재 봉 > 0).
  체결 = 다음 1분 시가, 손절 1.5 · 목표 3 ATR · 최대 8일, 종목당 1포지션(겹치면 건너뜀), 손절 뒤에도 창이 살아 있으면 다음 신호 재진입.
  합격선 = 개발 2022-08~2025-09 메이저 비용 후 t > 2 · 연도별 평균 ≥ 0, 최근 창 평균 > 0. 합격 시 사양 c 포트폴리오에 더해 비교.
4회차(TV2_CONT=brk, 1회): 신호 = 같은 창 안에서 같은 방향 4H 48봉 돌파(brk48, 지속 점수 문 없음 — 사양 a 상위 15 % 가 걸러낸 것 포함),
  청산 = 사양 a 와 같음(손절 2 ATR · +1R 뒤 4 ATR 추적 · 최대 16일). 합격선 같음.
사용: TV2_TF=240 [TV2_CONT=brk] py -3.12 scripts/research/terdien_v2_cont.py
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

WIN_D, SL, TP, HOLD = 20, 1.5, 3.0, 48
MODE = os.environ.get("TV2_CONT", "e20")
LO = int(np.datetime64("2022-08-01").astype("datetime64[us]").astype(np.int64))


def signals(seg):
    first = pl.concat([pl.read_parquet(os.path.join(P.OUT, f"trades_base_{seg}.parquet")).select("sym", "t_exit", "long", "net"),
                       pl.read_parquet(os.path.join(P.OUT, f"trades_d1tl_{seg}.parquet")).select("sym", "t_exit", "long", "net")]).filter(pl.col("net") > 0)
    d = V.load(seg, P.MAJOR).select("sym", "t", "c", "atr", "h4_e20", "d1_e50", "brk48").sort("sym", "t")
    rows = []
    for sym in P.MAJOR:
        g = d.filter(pl.col("sym") == sym); f = first.filter(pl.col("sym") == sym).sort("t_exit")
        if g.is_empty() or f.is_empty():
            continue
        t = g["t"].to_numpy(); e20 = g["h4_e20"].to_numpy(); tr = g["d1_e50"].to_numpy(); bk = g["brk48"].to_numpy()
        for r in f.iter_rows(named=True):
            s = 1.0 if r["long"] else -1.0
            i = np.searchsorted(t, r["t_exit"], "left")
            while i < len(t) and t[i] < r["t_exit"] + WIN_D * V.DAY and tr[i] * s > 0:
                hit = (bk[i] * s > 0) if MODE == "brk" else (i > 0 and e20[i - 1] * s <= 0 < e20[i] * s)
                if hit:
                    rows.append(dict(sym=sym, t=int(t[i]), long=s > 0, src_exit=r["t_exit"]))
                i += 1
    return pl.DataFrame(rows).unique(["sym", "t"]).join(d.select("sym", "t", "c", "atr"), on=["sym", "t"]).sort("t")


def trades(sig, seg):
    rows = []
    for sym in sig["sym"].unique().to_list():
        s = sig.filter(pl.col("sym") == sym).sort("t")
        E.START, E.END = P.SEGS[seg]; m = E.load_1m(sym)
        mt = m["t"].to_numpy(); mo, mh, ml, mc = (m[k].to_numpy() for k in ("o", "h", "l", "c"))
        a = s["atr"].to_numpy(); z = np.zeros(len(a))
        if MODE == "brk":
            x = V.EXIT | V.FINAL["exit"]; sl_m = x["sl_m"]
            tk, pin, pout, why, te = V.simulate(mt, mo, mh, ml, mc, s["t"].to_numpy(), s["long"].to_numpy(), a, x["sl_m"], x["tp_m"], int(x["max_h"] * 60),
                                                int(x["cut_h"] * 60), x["cut_r"], x["trail_m"], x["pull_m"], int(x["fill_h"] * 60), z, z, 0.0)
        else:
            sl_m = SL
            tk, pin, pout, why, te = V.simulate(mt, mo, mh, ml, mc, s["t"].to_numpy(), s["long"].to_numpy(), a, SL, TP, HOLD * 240, 0, 1.0, 0.0, 0.0, 0, z, z, 0.0)
        dd = np.where(s["long"].to_numpy(), 1.0, -1.0); risk = sl_m * a / pin
        rows.append(s.with_columns(taken=pl.Series(tk), entry=pl.Series(pin), exit_px=pl.Series(pout), why=pl.Series(why), t_exit=pl.Series(te),
                                   net=pl.Series(((pout - pin) / pin * dd - V.COST) / risk), stop_pct=pl.Series(risk),
                                   sl=pl.Series(pin - dd * sl_m * a), tp=pl.Series(pin + dd * TP * a)).filter(pl.col("taken")))
    return pl.concat(rows).sort("t")


def book(seg, cont):
    mk = lambda df, k: [dict(sl=k, sym=q["sym"], t=q["t"], t_exit=q["t_exit"], net=q["net"], z=0.0, stop_pct=q["stop_pct"], long=q["long"]) for q in df.iter_rows(named=True)]
    a0, b0 = P.SEGS[seg]; a0 = "2022-08-01" if seg == "dev" else a0
    lo = int(np.datetime64(a0).astype("datetime64[us]").astype(np.int64))
    base = pl.read_parquet(os.path.join(P.OUT, f"trades_base_{seg}.parquet")); adds = pl.read_parquet(os.path.join(P.OUT, f"trades_adds_{seg}.parquet"))
    tl = pl.read_parquet(os.path.join(P.OUT, f"trades_d1tl_{seg}.parquet")).filter(pl.col("t") >= lo); cont = cont.filter(pl.col("t") >= lo)
    syms = sorted(set(base["sym"].to_list()) | set(tl["sym"].to_list()) | set(cont["sym"].to_list()))
    for s in syms:
        PE.CAP.setdefault(s, 10)
    bars = PE.load_mtm_bars(syms, a0, b0); adv = PE.load_adv(syms, a0, b0); yrs = (np.datetime64(b0) - np.datetime64(a0)).astype(int) / 365
    c_rows = mk(base, "BASE") + mk(adds, "ADD") + mk(tl, "TL")
    for nm, rr, w in (("사양 c(2·1·2)", c_rows, {"BASE": 0.02, "ADD": 0.01, "TL": 0.02}),
                      ("사양 c + 지속 재진입 1%", c_rows + mk(cont, "CONT"), {"BASE": 0.02, "ADD": 0.01, "TL": 0.02, "CONT": 0.01}),
                      ("사양 c + 지속 재진입 2%", c_rows + mk(cont, "CONT"), {"BASE": 0.02, "ADD": 0.01, "TL": 0.02, "CONT": 0.02})):
        o = PE.sim_book(sorted(rr, key=lambda r: r["t"]), w, bars=bars, adv=adv, one_per_sym=False)
        print(f"   {nm}: {o['eq']:.2f}배 · 연 {(o['eq'] ** (1 / yrs) - 1) * 100:+.0f}% · 시가평가 낙폭 {o['mdd_mtm']*100:.1f}% · 거래 {o['n']}")


def main():
    res = {}
    for seg in ("dev", "recent"):
        sig = signals(seg); tr = trades(sig, seg)
        if seg == "dev":
            tr = tr.filter(pl.col("t") >= LO)
        print(f"\n[{seg}] 신호 {sig.height}")
        res[seg] = V.summarize(tr, "  추세 지속 재진입")
        if seg == "dev":
            y = tr.with_columns(yr=pl.from_epoch("t", time_unit="us").dt.year()).group_by("yr").agg(n=pl.len(), r=pl.col("net").mean()).sort("yr")
            print("   연도별:", " · ".join(f"{a} n{b} {c:+.2f}R" for a, b, c in y.iter_rows()))
        for L in (True, False):
            g = tr.filter(pl.col("long") == L)
            if g.height:
                print(f"     {'롱' if L else '숏'} n={g.height} 평균 {g['net'].mean():+.3f}R 승률 {(g['net'] > 0).mean()*100:.0f}%")
        tr.with_columns(p=pl.lit(0.0)).write_parquet(os.path.join(P.OUT, f"trades_cont{'_brk' if MODE == 'brk' else ''}_{seg}.parquet"))
        book(seg, tr)
    V.record_trial("cont", dict(mode=MODE, win_d=WIN_D, sl=SL, tp=TP, trigger="h4_e20 reclaim in d1 trend after profitable first-entry exit"), res)


if __name__ == "__main__":
    main()
