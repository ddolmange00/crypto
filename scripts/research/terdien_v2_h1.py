"""1H 돌파 묶음 (2026-10-25, 정민님 "거래가 너무 적다" — 사양 c 개발 2022-08~ 월 약 26건(기준 8.8 · 추가 4.8 · 추세선 12.2), 메이저 12종 합).
사양 a 기계를 1시간 봉에 그대로: 48봉(2일) 종가 돌파 · 지속 모델(압축 특성 중 1H 패널에 있는 것, 40종목 분기 워크포워드 표본 밖) ·
정답 2p0_4p0(48봉) · 롱은 일봉 EMA50 위 · 직전 60일 상위 15 % · 청산 = 손절 2 · +1R 뒤 4 ATR 추적 · 목표 20 ATR(1H ATR) · 최대 96시간.
사전 등록(1회, 숫자는 4H 사양의 비율을 그대로 옮김 — 1H 에서 다시 고르지 않음):
  합격선 = 1H 묶음 개발(메이저) t > 2 · 앞(2021-08~2023-12)·뒤(2024-01~2025-09) 평균 R > 0,
           그리고 2022-08~ 포트폴리오 사양 c(2·1·2 %) + 1H(1 %)가 사양 c 단독보다 수익 크고 낙폭 ≤ +5 %p. 최근 창은 서술만.
사용: py -3.12 scripts/research/terdien_v2_h1.py   (1H 패널 TV2_TF=60 이 먼저 있어야 함)
"""
import os
import sys

os.environ["TV2_TF"] = "60"; os.environ.setdefault("TV2_UNIV", "all"); os.environ["TV2_BRK"] = "2p0_4p0"

import numpy as np
import polars as pl
from sklearn.metrics import roc_auc_score

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import portfolio_eval as PE
import terdien_v2 as V
import terdien_v2_eval as EV
import terdien_v2_panel as P
import terdien_v2_xtest as XT

os.environ["TV2_EXTRA"] = "0"
X = dict(V.FINAL["exit"], max_h=96)  # 4H 의 384시간(4H 96봉) → 1H 96봉
CTX = ("d1_e50", "brk_dist", "btc_d1_e50", "h4_r3")  # 사양 c 거래 파일(4H)도 같은 P.OUT 폴더


def frame(d, p):
    return d.select("sym", "t", "c", "atr", "entry", "brk48", *CTX, *[c for c in d.columns if c.startswith(("yl_", "ys_"))]).with_columns(
        p=pl.Series(p), onset=pl.lit(True))


def trades(o, seg):
    o = EV.trend_rule(o.filter(pl.col("sym").is_in(P.MAJOR)), "1")
    fn = f"oos_h1_{seg}.parquet"; o.write_parquet(os.path.join(P.OUT, fn))
    tr, _ = V.run_trades(p_file=os.path.join(P.OUT, fn), conf=-0.15, exit_cfg=X, seg=seg, out_name=f"trades_h1_{seg}.parquet")
    return tr


def book(seg, h1):
    a0, b0 = P.SEGS[seg]; a0 = "2022-08-01" if seg == "dev" else a0; lo = int(np.datetime64(a0).astype("datetime64[us]").astype(np.int64))
    mk = lambda df, k: [dict(sl=k, sym=q["sym"], t=q["t"], t_exit=q["t_exit"], net=q["net"], z=0.0, stop_pct=q["stop_pct"], long=q["long"])
                        for q in df.filter(pl.col("t") >= lo).iter_rows(named=True)]
    c = []
    for k, f in (("BASE", "trades_base"), ("ADD", "trades_adds"), ("TL", "trades_d1tl")):
        c += mk(pl.read_parquet(os.path.join(P.OUT, f"{f}_{seg}.parquet")), k)
    hh = mk(h1, "H1"); syms = sorted({r["sym"] for r in c + hh})
    for s in syms:
        PE.CAP.setdefault(s, 10)
    bars = PE.load_mtm_bars(syms, a0, b0); adv = PE.load_adv(syms, a0, b0); yrs = (np.datetime64(b0) - np.datetime64(a0)).astype(int) / 365
    out = {}
    for nm, rr in (("사양 c", c), ("사양 c + 1H", c + hh)):
        o = PE.sim_book(sorted(rr, key=lambda r: r["t"]), {"BASE": 0.02, "ADD": 0.01, "TL": 0.02, "H1": 0.01}, bars=bars, adv=adv, one_per_sym=False)
        out[nm] = dict(eq=float(o["eq"]), cagr=float(o["eq"] ** (1 / yrs) - 1), mdd=float(o["mdd_mtm"]), n=int(o["n"]), per_month=float(o["n"] / (yrs * 12)))
        print(f"   {nm}: {o['eq']:.2f}배 · 연 {out[nm]['cagr']*100:+.0f}% · 낙폭 {o['mdd_mtm']*100:.1f}% · 거래 {o['n']}(월 {out[nm]['per_month']:.0f}건)", flush=True)
    return out


def main():
    every = P.CORE + P.ALTS
    dev = V.aligned(V.load("dev", every).filter(pl.col("brk48") != 0)); rc = V.aligned(V.load("recent", P.MAJOR).filter(pl.col("brk48") != 0))
    feats = [f for f in V.compact(V.features(dev)) if f in rc.columns]
    y = V.brk_label(dev); p = XT.dev_oos(dev, feats); ok = np.isfinite(p) & np.isfinite(y)
    print(f"1H 돌파 사건 {dev.height:,} · 특성 {len(feats)} · 표본 밖 AUC {roc_auc_score(y[ok], p[ok]):.3f}", flush=True)
    okd = np.isfinite(y); model = XT.fit(XT.mat(dev, feats)[okd], y[okd], feats)
    res = {}
    for seg, o in (("dev", frame(dev, p)), ("recent", frame(rc, model.predict_proba(XT.mat(rc, feats))[:, 1]))):
        print(f"\n[{seg}]")
        tr = trades(o, seg)
        r = dict(all=XT.stat(tr), first=XT.stat(tr.filter(pl.col("t") < XT.HALF)), second=XT.stat(tr.filter(pl.col("t") >= XT.HALF)))
        V.summarize(tr, "  1H 돌파 묶음")
        print(f"   앞 {r['first']['n']}건 {r['first']['avgR']:+.3f}R · 뒤 {r['second']['n']}건 {r['second']['avgR']:+.3f}R")
        r["book"] = book(seg, tr); res[seg] = r
    d = res["dev"]; b = d["book"]
    ok = d["all"]["t"] > 2 and d["first"]["avgR"] > 0 and d["second"]["avgR"] > 0 and \
        b["사양 c + 1H"]["eq"] > b["사양 c"]["eq"] and b["사양 c + 1H"]["mdd"] <= b["사양 c"]["mdd"] + 0.05
    print(f"\n판정: {'합격' if ok else '불합격'}")
    res["pass"] = bool(ok)
    V.record_trial("h1_sleeve", dict(exit=X, top=0.15, rule="1", feats=feats), res)


if __name__ == "__main__":
    main()
