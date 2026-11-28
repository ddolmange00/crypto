"""결합 시험 (2026-10-25, 정민님 "계속 연구해봐" — §15 제안): 첫 진입 = 동결 4H 돌파 사양, 그 포지션이 살아 있는 동안만
확률(기대값) 모델 신호로 같은 방향 재진입·불타기. 박스권에서 확률 모델 단독 매매를 막고, 추세 안에서 여러 번 먹는 구조.
사전 등록(1회): 추가 진입 = signals_ev(기대값 상위 10 %, 추세 문 없음) 중 기준 포지션 방향과 같고 기준 보유 구간 안인 봉,
  손절 1.5 · 목표 3 ATR, 기준 포지션 청산 시 함께 청산, 추가분은 한 번에 1개, 위험 = 기준 1 % · 추가 0.5 %.
  합격선 = 추가분 비용 후 평균 > 0 · t > 2, 그리고 합산 포트폴리오(시가평가)가 기준 단독보다 수익/낙폭 모두 나음.
사용: TV2_TF=240 py -3.12 scripts/research/terdien_v2_combo.py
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

SL, TP, HOLD_BARS, R_BASE, R_ADD = 1.5, 3.0, 48, 0.01, 0.005
# 3번째 매매(2026-10-25 정민님 "차트 위에서 숏, 아래에서 롱이 너무 적다"): 가짜 돌파 역매매 — 돌파 지속 확률이 직전 60일 분포
# 하위 FADE_Q 인 돌파를 반대 방향으로. 손절 1.5 · 목표 3 ATR · 8일 · 위험 1 % · 추세 규칙 없음. 사전 등록 1회.
FADE_Q, R_FADE = 0.10, 0.01


@njit(cache=True)
def sim_adds(mt, mo, mh, ml, mc, t_sig, d, atr, t_end):
    n = len(t_sig); ret = np.full(n, np.nan); px_in = np.full(n, np.nan); px_out = np.full(n, np.nan)
    t_out = np.zeros(n, np.int64); why = np.zeros(n, np.int8); busy = -1
    for i in range(n):
        if t_sig[i] < busy:
            continue
        j = np.searchsorted(mt, t_sig[i])
        if j >= len(mt) or not (atr[i] > 0):
            continue
        e = mo[j]; sl = e - d[i] * SL * atr[i]; tp = e + d[i] * TP * atr[i]
        end = min(j + HOLD_BARS * 240, np.searchsorted(mt, t_end[i]), len(mt)); k = j; w = 0; out = np.nan
        while k < end:
            if (ml[k] <= sl) if d[i] > 0 else (mh[k] >= sl):
                out = sl; w = 1; break
            if (mh[k] >= tp) if d[i] > 0 else (ml[k] <= tp):
                out = tp; w = 2; break
            k += 1
        if w == 0:
            k = max(end - 1, j); out = mc[k]; w = 4
        px_in[i] = e; px_out[i] = out; ret[i] = (out - e) / e * d[i]; why[i] = w; t_out[i] = mt[k] + 60_000_000; busy = t_out[i]
    return px_in, px_out, ret, why, t_out


def adds_for(seg, base, sig):
    rows = []
    for sym in base["sym"].unique().to_list():
        b = base.filter(pl.col("sym") == sym).sort("t"); s = sig.filter(pl.col("sym") == sym).sort("t")
        if s.is_empty():
            continue
        cand = []
        for r in b.iter_rows(named=True):  # 기준 보유 구간 안 · 같은 방향 신호
            g = s.filter((pl.col("t") > r["t"]) & (pl.col("t") < r["t_exit"]) & (pl.col("long") == r["long"]))
            if g.height:
                cand.append(g.with_columns(t_end=pl.lit(r["t_exit"])))
        if not cand:
            continue
        c = pl.concat(cand).unique(["t"], keep="first").sort("t")
        E.START, E.END = P.SEGS[seg]; m = E.load_1m(sym)
        mt = m["t"].to_numpy(); mo, mh, ml, mc = (m[k].to_numpy() for k in ("o", "h", "l", "c"))
        d = np.where(c["long"].to_numpy(), 1.0, -1.0)
        pin, pout, ret, why, tout = sim_adds(mt, mo, mh, ml, mc, c["t"].to_numpy(), d, c["atr"].to_numpy(), c["t_end"].to_numpy())
        risk = SL * c["atr"].to_numpy() / pin
        rows.append(c.with_columns(entry=pl.Series(pin), exit_px=pl.Series(pout), why=pl.Series(why), t_exit=pl.Series(tout),
                                   net=pl.Series((ret - V.COST) / risk), stop_pct=pl.Series(risk)).filter(pl.col("net").is_finite()))
    return pl.concat(rows).sort("t") if rows else None


def fade_signals(seg):
    """돌파 사건 p(지속 확률, 표본 밖) 중 직전 60일 분포 하위 FADE_Q → 반대 방향 신호. 추세 규칙 적용 전 사건 전체."""
    import terdien_v2_eval as EV
    if seg == "dev":
        o = pl.read_parquet(os.path.join(P.OUT, "oos_brk_compact.parquet"))
    else:
        os.environ["TV2_TRAIN"] = "all"; o = EV.recent_oos("compact")
    o = o.filter(pl.col("p").is_not_nan() & pl.col("sym").is_in(P.MAJOR)).sort("t")
    t = o["t"].to_numpy(); p = o["p"].to_numpy(); keep = np.zeros(len(o), bool); lo = 0
    for i in range(len(o)):
        while t[lo] < t[i] - 60 * V.DAY:
            lo += 1
        h = p[lo:i]
        if len(h) >= 30:
            keep[i] = p[i] <= np.quantile(h, FADE_Q)
    return o.filter(pl.Series(keep)).with_columns(long=pl.col("brk48") < 0)


def fade_trades(seg):
    sig = fade_signals(seg); rows = []
    for sym in sig["sym"].unique().to_list():
        s = sig.filter(pl.col("sym") == sym).sort("t")
        E.START, E.END = P.SEGS[seg]; m = E.load_1m(sym)
        mt = m["t"].to_numpy(); mo, mh, ml, mc = (m[k].to_numpy() for k in ("o", "h", "l", "c"))
        a = s["atr"].to_numpy(); z = np.zeros(len(a))
        tk, pin, pout, why, te = V.simulate(mt, mo, mh, ml, mc, s["t"].to_numpy(), s["long"].to_numpy(), a, SL, TP, HOLD_BARS * 240, 0, 1.0, 0.0, 0.0, 0, z, z, 0.0)
        d = np.where(s["long"].to_numpy(), 1.0, -1.0); risk = SL * a / pin
        rows.append(s.with_columns(taken=pl.Series(tk), entry=pl.Series(pin), exit_px=pl.Series(pout), why=pl.Series(why), t_exit=pl.Series(te),
                                   net=pl.Series(((pout - pin) / pin * d - V.COST) / risk), stop_pct=pl.Series(risk),
                                   sl=pl.Series(pin - d * SL * a), tp=pl.Series(pin + d * TP * a)).filter(pl.col("taken")))
    return pl.concat(rows).sort("t")


def book(seg, base, adds, fade=None):
    rows = [dict(sl="BASE", sym=q["sym"], t=q["t"], t_exit=q["t_exit"], net=q["net"], z=0.0, stop_pct=q["stop_pct"], long=q["long"]) for q in base.iter_rows(named=True)]
    rows_f = ([dict(sl="FADE", sym=q["sym"], t=q["t"], t_exit=q["t_exit"], net=q["net"], z=0.0, stop_pct=q["stop_pct"], long=q["long"])
               for q in fade.iter_rows(named=True)] if fade is not None else [])
    rows_a = rows + ([dict(sl="ADD", sym=q["sym"], t=q["t"], t_exit=q["t_exit"], net=q["net"], z=0.0, stop_pct=q["stop_pct"], long=q["long"])
                      for q in adds.iter_rows(named=True)] if adds is not None else [])
    syms = base["sym"].unique().to_list()
    for s in syms:
        PE.CAP.setdefault(s, 10)
    a0, b0 = P.SEGS[seg]
    if seg == "dev":
        a0 = "2022-08-01"
    bars = PE.load_mtm_bars(syms, a0, b0); adv = PE.load_adv(syms, a0, b0)
    for nm, rr in (("기준 단독", rows), ("기준 + 추가", rows_a), ("기준 + 추가 + 가짜돌파 역매매", rows_a + rows_f)):
        o = PE.sim_book(sorted(rr, key=lambda r: r["t"]), {"BASE": R_BASE, "ADD": R_ADD, "FADE": R_FADE}, bars=bars, adv=adv, one_per_sym=False)
        print(f"   {nm}: {o['eq']:.2f}배 · 시가평가 낙폭 {o['mdd_mtm']*100:.1f}% · 거래 {o['n']}")


def main():
    res = {}
    for seg in ("dev", "recent"):
        base = pl.read_parquet(os.path.join(P.OUT, f"trades_base_{seg}.parquet"))
        sig = pl.read_parquet(os.path.join(P.OUT, f"signals_ev_{seg}.parquet"))
        adds = adds_for(seg, base, sig)
        print(f"\n[{seg}]")
        V.summarize(base, "  기준(돌파 사양)")
        r = V.summarize(adds, "  추가 진입(확률 모델, 기준 보유 중 같은 방향)") if adds is not None else {}
        for L in (True, False):
            g = adds.filter(pl.col("long") == L)
            if g.height:
                print(f"     추가 {'롱' if L else '숏'} n={g.height} 평균 {g['net'].mean():+.3f}R")
        fade = fade_trades(seg)
        rf = V.summarize(fade, "  가짜 돌파 역매매(하위 10 % 반대)")
        for L in (True, False):
            g = fade.filter(pl.col("long") == L)
            print(f"     역매매 {'롱(저점)' if L else '숏(고점)'} n={g.height} 평균 {g['net'].mean():+.3f}R")
        fade.with_columns(p=pl.col("p")).write_parquet(os.path.join(P.OUT, f"trades_fade_{seg}.parquet"))
        book(seg, base, adds, fade)
        res[seg + "_fade"] = rf
        res[seg] = r
        if adds is not None:
            adds.with_columns(p=pl.col("p_win"), sl=pl.col("entry") - pl.when(pl.col("long")).then(1).otherwise(-1) * SL * pl.col("atr"),
                              tp=pl.col("entry") + pl.when(pl.col("long")).then(1).otherwise(-1) * TP * pl.col("atr")).write_parquet(
                os.path.join(P.OUT, f"trades_adds_{seg}.parquet"))
    V.record_trial("combo", dict(fade_q=FADE_Q, r_fade=R_FADE, base="spec compact 15% rule1 train all", add="ev top10 no-gate", sl=SL, tp=TP, r_base=R_BASE, r_add=R_ADD), res)


if __name__ == "__main__":
    main()
