"""상태 → 확률 → 행동 기대값 모델 (2026-10-25, 정민님 "이 상태에선 이런 조합으로 판단했을 때 확률이 이거니까 이걸 한다 ·
분할이든 뭐든 극대화 · 한 번에 길게 안 먹어도 들어가고 또 들어가서 먹는 식도 좋다").
사건(돌파·선 닿음)을 기다리지 않는다. 4시간 봉마다(메이저 판단, 40종목 학습):
  1) 롱·숏 각각 3분류 확률(목표 먼저 / 손절 먼저 / 기간 만료) — 손절 SL·ATR, 목표 TP·ATR, 최대 48봉(8일), 1분 경로 정답(패널 yl_·ys_).
  2) 기대값 R = P(목표)·TP/SL − P(손절) − 비용/R. 롱·숏 중 큰 쪽.
  3) 그 기대값이 0 보다 크고, 직전 60일 메이저 봉들의 기대값 분포 상위 TOP 안이면 진입(상대 순위 — 절대 기준은 VAL 에서 깨짐).
  4) 종목당 1포지션, 청산 뒤 조건이 맞으면 바로 재진입(추세 안에서 여러 번 먹기).
사전 등록(실행 전 고정, 1회): PAIR = 1p5_3p0 · 특성 = 압축 41개의 원값(정렬 전) + 가설 변화 11개 원값 · TOP = 10 % ·
  합격선 = 개발 창 메이저 실매매 비용 후 평균 > 0 · t > 3, 최근 창은 일관성만, 주요 구간 포착 비율은 돌파 사양(12 %)과 비교.
사용: TV2_TF=240 py -3.12 scripts/research/terdien_v2_ev.py
"""
import os
import sys

import numpy as np
import polars as pl
from sklearn.ensemble import HistGradientBoostingClassifier

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
import terdien_v2 as V
import terdien_v2_panel as P

PAIR, SL, TP, TOP, WIN_D = "1p5_3p0", 1.5, 3.0, 0.10, 60
# 2차(차트에서 본 실패: BTC 2024 강한 상승 중 과열 숏 반복 −1R) — 추세 문(일봉 EMA50 반대 방향 금지). 1회 시도.
TREND_GATE = os.environ.get("TV2_EV_TREND") == "1"
PURGE = P.HORIZON_BARS * P.BAR * 60 * 10**6 + V.DAY
EVERY = P.CORE + P.ALTS


def feats_raw(cols):
    base = {f[2:] if f.startswith("a_") else f for f in V.COMPACT} | {f[2:] if f.startswith("a_") else f for f in V.HYP}
    return [c for c in cols if c in base]


def fit_predict(d, rc, fs):
    out = {}
    for side, lab in (("l", f"yl_{PAIR}"), ("s", f"ys_{PAIR}")):
        y = d[lab].to_numpy(); ok = np.isfinite(y); yc = np.where(y > 0, 2, np.where(y < 0, 0, 1))  # 0 손절 · 1 만료 · 2 목표
        X = d.select(fs).to_numpy().astype(np.float32); X[~np.isfinite(X)] = np.nan; t = d["t"].to_numpy()
        pw = np.full(len(d), np.nan); pl_ = np.full(len(d), np.nan)
        for lo, hi in V.quarters(int(t.max())):
            tr = (t < lo - PURGE) & ok; te = (t >= lo) & (t < hi)
            if tr.sum() < 20000 or not te.any():
                continue
            m = HistGradientBoostingClassifier(**dict(V.HGB, min_samples_leaf=300, class_weight=None)).fit(X[tr], yc[tr])
            pr = m.predict_proba(X[te]); cl = list(m.classes_)
            pw[te] = pr[:, cl.index(2)]; pl_[te] = pr[:, cl.index(0)]
        m = HistGradientBoostingClassifier(**dict(V.HGB, min_samples_leaf=300, class_weight=None)).fit(X[ok], yc[ok])
        Xr = rc.select(fs).to_numpy().astype(np.float32); Xr[~np.isfinite(Xr)] = np.nan
        pr = m.predict_proba(Xr); cl = list(m.classes_)
        out[side] = (pw, pl_, pr[:, cl.index(2)], pr[:, cl.index(0)])
    return out


def decide(x, pw_l, pl_l, pw_s, pl_s):
    cost_r = V.COST / (SL * x["atr"].to_numpy() / x["c"].to_numpy())
    ev_l = pw_l * TP / SL - pl_l - cost_r; ev_s = pw_s * TP / SL - pl_s - cost_r
    if TREND_GATE:
        up = x["d1_e50"].to_numpy() > 0
        ev_l = np.where(up, ev_l, -np.inf); ev_s = np.where(~up, ev_s, -np.inf)
    long = ev_l >= ev_s
    x = x.with_columns(ev=pl.Series(np.where(long, ev_l, ev_s)), long=pl.Series(long), p_win=pl.Series(np.where(long, pw_l, pw_s)))
    x = x.filter(pl.col("ev").is_finite() & pl.col("sym").is_in(P.MAJOR)).sort("t")
    t = x["t"].to_numpy(); ev = x["ev"].to_numpy(); keep = np.zeros(len(x), bool); lo = 0
    for i in range(len(x)):  # 직전 60일 메이저 봉 기대값 분포의 상위 TOP(그 시각에 알려진 값만)
        while t[lo] < t[i] - WIN_D * V.DAY:
            lo += 1
        h = ev[lo:i]
        if len(h) >= 500 and ev[i] > 0:
            keep[i] = ev[i] >= np.quantile(h, 1 - TOP)
    return x.filter(pl.Series(keep))


def trade(sig, seg):
    rows = []
    for sym in sig["sym"].unique().to_list():
        s = sig.filter(pl.col("sym") == sym).sort("t")
        E.START, E.END = P.SEGS[seg]; m = E.load_1m(sym)
        mt = m["t"].to_numpy(); mo, mh, ml, mc = (m[k].to_numpy() for k in ("o", "h", "l", "c"))
        a = s["atr"].to_numpy(); z = np.zeros(len(a))
        tk, pin, pout, why, te = V.simulate(mt, mo, mh, ml, mc, s["t"].to_numpy(), s["long"].to_numpy(), a, SL, TP,
                                            P.HORIZON_BARS * P.BAR, 0, 1.0, 0.0, 0.0, 0, z, z, 0.0)
        d = np.where(s["long"].to_numpy(), 1.0, -1.0); risk = SL * a / pin
        rows.append(s.with_columns(taken=pl.Series(tk), entry=pl.Series(pin), exit_px=pl.Series(pout), why=pl.Series(why), t_exit=pl.Series(te),
                                   net=pl.Series(((pout - pin) / pin * d - V.COST) / risk), stop_pct=pl.Series(risk),
                                   sl=pl.Series(pin - d * SL * a), tp=pl.Series(pin + d * TP * a)).filter(pl.col("taken")))
    return pl.concat(rows).sort("t")


def main():
    d = V.load("dev", EVERY); rc = V.load("recent", EVERY)
    fs = feats_raw([c for c in d.columns if c in rc.columns])
    print(f"특성 {len(fs)}개 · 학습 봉 {d.height:,}", flush=True)
    pr = fit_predict(d, rc, fs)
    res = {}
    for seg, x, k in (("dev", d, 0), ("recent", rc, 2)):
        sig = decide(x.select("sym", "t", "c", "atr", "d1_e50"), pr["l"][k], pr["l"][k + 1], pr["s"][k], pr["s"][k + 1])
        sig.write_parquet(os.path.join(P.OUT, f"signals_ev{'_tg' if TREND_GATE else ''}_{seg}.parquet"))  # 결합 시험용 봉별 신호
        tr = trade(sig, seg)
        r = V.summarize(tr, f"[{seg}] 기대값 상위 {TOP*100:.0f}% · 손절 {SL}/목표 {TP} ATR · 재진입")
        for L in (True, False):
            g = tr.filter(pl.col("long") == L); print(f"     {'롱' if L else '숏'} n={g.height} 평균 {g['net'].mean():+.3f}R")
        per_yr = tr.height / ((tr["t"].max() - tr["t"].min()) / (365 * V.DAY))
        print(f"   연 {per_yr:.0f}건 · 신호 봉 {sig.height:,}")
        tr.write_parquet(os.path.join(P.OUT, f"trades_ev{'_tg' if TREND_GATE else ''}_{seg}.parquet")); res[seg] = r
    V.record_trial("ev", dict(pair=PAIR, top=TOP, trend_gate=TREND_GATE, feats=len(fs), reentry=True, univ_eval="major", train="all40"), res)


if __name__ == "__main__":
    main()
