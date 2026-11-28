"""15분 진입 시점 시험 (2026-10-25, 정민님 "ㄱㄱㄱ" — §18 결론: 체결 크기·호가는 4H 판단엔 잡음 → 짧은 시간봉 진입 시점에 쓴다).
대상 = 사양 a 거래(trades_base) 신호 그대로 · 청산 규칙 그대로(손절 2 · +1R 뒤 4 ATR 추적 · 목표 20 ATR · 16일, ATR = 신호 4H ATR).
바뀌는 것은 진입 시각뿐: 4H 마감 t 부터 8시간(15분 봉 32개) 안에서 15분 봉 마감마다 조건을 보고, 처음 맞는 봉 마감 다음 1분 시가에 진입.
  15분 봉 값(그 봉 마감까지 끝난 5분 봉만): 큰손 순매수 = (b2+b3) − (s2+s3)(선물 aggTrades 10만 USDT 이상) · 현물 테이커 순매수 = 2·tbqv − qv ·
  15분 등락 = 현물 종가 ÷ 직전 15분 종가 − 1. 방향 = 신호 방향으로 부호를 맞춤.
사전 등록(1회, 임계값 없이 부호만):
  E0 = 즉시 진입(재현 — trades_base net 과 같아야 함)
  F1 = 큰손 순매수 > 0 이고 현물 순매수 > 0 인 첫 15분 봉 · 8시간 안에 없으면 8시간 시점 시장가
  F2 = 신호 반대로 밀린 15분 봉(등락 < 0)에서 큰손 순매수 > 0(눌림을 큰손이 받음) · 없으면 8시간 시점 시장가
  F3 = F2 와 같되 없으면 진입 안 함
  체결 크기 자료가 없는 신호(SOL 2026-03~ 미수집)는 즉시 진입(E0 와 같게).
  합격선 = 개발 앞(2021-08~2023-12)·뒤(2024-01~2025-09) 둘 다 거래당 R ≥ E0 · t ≥ E0, 2022-08~ 포트폴리오(위험 2 %) 수익 > E0 · 낙폭 ≤ E0 + 5 %p.
  최근 창은 서술만.
사용: TV2_TF=240 py -3.12 scripts/research/terdien_v2_ltf.py
"""
import os
import sys

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
import terdien_v2 as V
import terdien_v2_eval as EV
import terdien_v2_extra as XF
import terdien_v2_panel as P
import terdien_v2_xtest as XT

M15 = 15 * 60 * 10**6
WAIT = 32  # 15분 봉 32개 = 8시간 # unverified initial
X = V.EXIT | EV.EXIT


def bars15(sym, seg):
    E.START, E.END = P.SEGS[seg]; lo = str(np.datetime64(E.START) - np.timedelta64(2, "D")); hi = E.END
    f = XF.read("flow", sym, lo, hi); s = XF.read("spot", sym, lo, hi)
    if f is None or s is None:
        return None
    q = lambda df, aggs: df.with_columns(t=(pl.col("t") // M15 + 1) * M15).group_by("t").agg(aggs)  # t = 15분 봉 마감
    f = q(f, [((pl.col("b2") + pl.col("b3")) - (pl.col("s2") + pl.col("s3"))).sum().alias("whale"), pl.len().alias("nf")])
    s = q(s, [(2 * pl.col("tbqv") - pl.col("qv")).sum().alias("scvd"), pl.col("c").last().alias("sc"), pl.len().alias("ns")])
    x = s.join(f, on="t", how="inner").filter((pl.col("nf") == 3) & (pl.col("ns") == 3)).sort("t")  # 5분 봉 3개가 다 있는 15분 봉만
    return x.with_columns(ret=pl.col("sc") / pl.col("sc").shift(1) - 1)


def entry_times(sig, b, mode):
    """각 신호의 진입 시각(1분 봉 시작 µs). None = 진입 안 함."""
    bt = b["t"].to_numpy(); wh = b["whale"].to_numpy(); sc = b["scvd"].to_numpy(); rt = b["ret"].to_numpy()
    out = []; trig = []
    for t0, lg in zip(sig["t"].to_numpy(), sig["long"].to_numpy()):
        if mode == "E0":
            out.append(t0); trig.append(0); continue
        d = 1.0 if lg else -1.0
        i0 = np.searchsorted(bt, t0, side="right")  # t0 이후에 마감하는 첫 15분 봉
        win = slice(i0, i0 + WAIT)
        if i0 >= len(bt) or bt[i0] > t0 + M15 or bt[min(i0 + WAIT - 1, len(bt) - 1)] < t0 + WAIT * M15 - M15:
            out.append(t0); trig.append(-1); continue  # 체결 크기 자료가 이 창에 없음 → 즉시 진입
        w_ = wh[win] * d; s_ = sc[win] * d; r_ = rt[win] * d; tt = bt[win]
        ok = (w_ > 0) & (s_ > 0) if mode == "F1" else (r_ < 0) & (w_ > 0)
        k = np.flatnonzero(ok)
        if k.size:
            out.append(int(tt[k[0]])); trig.append(1)
        elif mode == "F3":
            out.append(None); trig.append(2)
        else:
            out.append(int(t0 + WAIT * M15)); trig.append(2)
    return out, trig


def run(seg, mode):
    base = pl.read_parquet(os.path.join(P.OUT, f"trades_base_{seg}.parquet")).select("sym", "t", "long", "atr", e0="entry", net0="net")
    rows = []
    for sym in base["sym"].unique().to_list():
        s = base.filter(pl.col("sym") == sym).sort("t"); b = bars15(sym, seg)
        if b is None:
            continue
        te, trig = entry_times(s, b, mode)
        s = s.with_columns(t_in=pl.Series(te, dtype=pl.Int64), trig=pl.Series(trig, dtype=pl.Int8)).filter(pl.col("t_in").is_not_null())
        E.START, E.END = P.SEGS[seg]; m = E.load_1m(sym)
        mt = m["t"].to_numpy(); mo, mh, ml, mc = (m[k].to_numpy() for k in ("o", "h", "l", "c"))
        a = s["atr"].to_numpy(); z = np.zeros(len(a)); lg = s["long"].to_numpy()
        tk, pin, pout, why, tx = V.simulate(mt, mo, mh, ml, mc, s["t_in"].to_numpy(), lg, a, X["sl_m"], X["tp_m"], int(X["max_h"] * 60), 0,
                                            X["cut_r"], X["trail_m"], 0.0, 0, z, z, 0.0)
        d = np.where(lg, 1.0, -1.0); risk = X["sl_m"] * a / pin
        rows.append(s.with_columns(taken=pl.Series(tk), entry=pl.Series(pin), exit_px=pl.Series(pout), why=pl.Series(why), t_exit=pl.Series(tx),
                                   net=pl.Series(((pout - pin) / pin * d - V.COST) / risk), stop_pct=pl.Series(risk),
                                   gain=pl.Series((s["e0"].to_numpy() - pin) * d / a)).filter(pl.col("taken")))
    return pl.concat(rows).sort("t")


def main():
    res = {}
    for seg in ("dev", "recent"):
        print(f"\n[{seg}]")
        for mode in ("E0", "F1", "F2", "F3"):
            tr = run(seg, mode)
            r = dict(all=XT.stat(tr), first=XT.stat(tr.filter(pl.col("t") < XT.HALF)), second=XT.stat(tr.filter(pl.col("t") >= XT.HALF)), book=XT.book(tr, seg))
            tg = tr.group_by("trig").agg(n=pl.len(), r=pl.col("net").mean()).sort("trig")
            r["trig"] = {int(a): dict(n=int(b), r=float(c)) for a, b, c in tg.iter_rows()}
            res[f"{seg}_{mode}"] = r
            extra = f" · 재현 최대 차이 {(tr['net'] - tr['net0']).abs().max():.2e}" if mode == "E0" else ""
            print(f"  {mode}: {r['all']['n']}건 {r['all']['avgR']:+.3f}R t {r['all']['t']:.2f} | 앞 {r['first']['avgR']:+.3f}R t {r['first']['t']:.2f}"
                  f" · 뒤 {r['second']['avgR']:+.3f}R t {r['second']['t']:.2f} | 진입가 개선 평균 {tr['gain'].mean():+.3f} ATR"
                  f" | 위험 2 % {r['book']['eq']:.2f}배 연 {r['book']['cagr']*100:+.0f}% 낙폭 {r['book']['mdd']*100:.1f}%{extra}")
            print("     " + " · ".join(f"{ {0: '즉시', -1: '자료없음→즉시', 1: '조건 충족', 2: '8시간 만료'}[k]} {v['n']}건 {v['r']:+.2f}R" for k, v in r["trig"].items()), flush=True)
    a = res["dev_E0"]; verdict = {}
    for mode in ("F1", "F2", "F3"):
        b = res[f"dev_{mode}"]
        verdict[mode] = bool(all(b[h]["avgR"] >= a[h]["avgR"] and b[h]["t"] >= a[h]["t"] for h in ("first", "second"))
                             and b["book"]["eq"] > a["book"]["eq"] and b["book"]["mdd"] <= a["book"]["mdd"] + 0.05)
    print("\n판정:", " · ".join(f"{k} {'합격' if v else '불합격'}" for k, v in verdict.items()))
    res["pass"] = verdict
    V.record_trial("ltf15", dict(wait=WAIT, modes=["E0", "F1", "F2", "F3"], exit=X), res)


if __name__ == "__main__":
    main()
