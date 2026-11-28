"""확인형 가짜 돌파 역매매 (2026-10-25, 정민님 "차트 위에서 숏, 아래에서 롱이 너무 적다 · 빈도·정확도·수익 극대화").
§15-4 결과: 돌파 점수 하위 10 % 를 바로 반대로 치면 고점이 확정되기 전에 들어가 실패(차트 v11). 그래서 확인 뒤 진입:
  사건 = 4H 48봉 돌파(brk48) 뒤 CONF 봉 안에 4H 종가가 돌파선 밖에서 안으로 0.25 ATR 넘게 되돌아옴(돌파 실패 확정).
  진입 = 그 봉 마감, 방향 = 돌파 반대. 손절 = 돌파 이후 극값 + 0.25 ATR(최소 0.75 ATR). 목표 = 2R. 최대 48봉.
  변형(사전 등록 2개): A 전체 · B 원래 돌파의 지속 확률 p 가 직전 60일 하위 30 %.
  합격선 = 개발 창 메이저 실매매(종목당 1포지션) 비용 후 t > 2 이고 최근 창 평균 > 0.
사용: TV2_TF=240 py -3.12 scripts/research/terdien_v2_failbrk.py
"""
import os
import sys

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
import terdien_v2 as V
import terdien_v2_panel as P

CONF, BUF, RR, FLOOR, HOLD = 6, 0.25, 2.0, 0.75, 48


def events(seg):
    d = V.load(seg).sort("sym", "t")
    rows = []
    for sym in P.MAJOR:
        g = d.filter(pl.col("sym") == sym)
        if g.is_empty():
            continue
        t, h, l, c, a, b, bd = (g[k].to_numpy() for k in ("t", "h", "l", "c", "atr", "brk48", "brk_dist"))
        for i in np.nonzero(b != 0)[0]:
            s = int(b[i]); lvl = c[i] - s * bd[i] * a[i]  # 돌파선 = 직전 48봉 고가(롱 돌파) / 저가
            ext = h[i] if s > 0 else l[i]
            for k in range(i + 1, min(i + 1 + CONF, len(g))):
                ext = max(ext, h[k]) if s > 0 else min(ext, l[k])
                if (lvl - c[k]) * s > BUF * a[k]:  # 종가가 돌파선 안으로 되돌아옴
                    stop = ext + s * BUF * a[k]; sd = max(abs(stop - c[k]), FLOOR * a[k])
                    rows.append(dict(sym=sym, t=int(t[k]), t_brk=int(t[i]), long=s < 0, c=c[k], atr=a[k], sd=sd))
                    break
    return pl.DataFrame(rows)


def trade(ev, seg):
    out = []
    for sym in ev["sym"].unique().to_list():
        s = ev.filter(pl.col("sym") == sym).sort("t")
        E.START, E.END = P.SEGS[seg]; m = E.load_1m(sym)
        mt = m["t"].to_numpy(); mo, mh, ml, mc = (m[k].to_numpy() for k in ("o", "h", "l", "c"))
        sd = s["sd"].to_numpy(); a = s["atr"].to_numpy()
        tk, pin, pout, why, te = V.simulate(mt, mo, mh, ml, mc, s["t"].to_numpy(), s["long"].to_numpy(), a, 1.0, 2.0, HOLD * 240, 0, 1.0, 0.0, 0.0, 0,
                                            sd, RR * sd, 0.0)
        d = np.where(s["long"].to_numpy(), 1.0, -1.0); risk = sd / pin
        out.append(s.with_columns(taken=pl.Series(tk), entry=pl.Series(pin), exit_px=pl.Series(pout), why=pl.Series(why), t_exit=pl.Series(te),
                                  net=pl.Series(((pout - pin) / pin * d - V.COST) / risk), stop_pct=pl.Series(risk),
                                  sl=pl.Series(pin - d * sd), tp=pl.Series(pin + d * RR * sd)).filter(pl.col("taken")))
    return pl.concat(out).sort("t")


def p_low(ev, seg):
    """원래 돌파의 지속 확률이 직전 60일 하위 30 % 인 사건만."""
    import terdien_v2_eval as EV
    if seg == "dev":
        o = pl.read_parquet(os.path.join(P.OUT, "oos_brk_compact.parquet"))
    else:
        os.environ["TV2_TRAIN"] = "all"; o = EV.recent_oos("compact")
    o = o.filter(pl.col("p").is_not_nan() & pl.col("sym").is_in(P.MAJOR)).sort("t")
    t = o["t"].to_numpy(); p = o["p"].to_numpy(); q = np.full(len(o), np.nan); lo = 0
    for i in range(len(o)):
        while t[lo] < t[i] - 60 * V.DAY:
            lo += 1
        if i - lo >= 30:
            q[i] = np.quantile(p[lo:i], 0.30)
    o = o.with_columns(low=pl.Series(p <= q)).select("sym", t_brk="t", low="low", p="p")
    return ev.join(o, on=["sym", "t_brk"], how="inner").filter(pl.col("low"))


def main():
    res = {}
    for seg in ("dev", "recent"):
        ev = events(seg)
        if seg == "dev":
            ev = ev.filter(pl.col("t") >= int(np.datetime64("2022-08-01").astype("datetime64[us]").astype(np.int64)))
        print(f"\n[{seg}] 돌파 실패 확정 사건 {ev.height:,}")
        for nm, x in (("A 전체", ev), ("B 돌파 점수 하위 30 %", p_low(ev, seg))):
            tr = trade(x, seg)
            r = V.summarize(tr, f"  {nm}")
            for L in (True, False):
                g = tr.filter(pl.col("long") == L)
                print(f"     {'저점 롱' if L else '고점 숏'} n={g.height} 평균 {g['net'].mean():+.3f}R")
            print(f"     연 {tr.height / ((tr['t'].max() - tr['t'].min()) / (365 * V.DAY)):.0f}건")
            res[f"{seg}_{nm[0]}"] = r
            tr.with_columns(p=pl.lit(0.0)).write_parquet(os.path.join(P.OUT, f"trades_failbrk_{nm[0]}_{seg}.parquet"))
    V.record_trial("failbrk", dict(conf=CONF, buf=BUF, rr=RR, floor=FLOOR, variants=["A all", "B p low30"]), res)


if __name__ == "__main__":
    main()
