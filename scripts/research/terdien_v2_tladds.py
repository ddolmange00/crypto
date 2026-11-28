"""일봉 추세선 보유 중 확률 모델 재진입·불타기 (2026-10-25, 루프 12회차). 사전 등록(1회): 사양 b 추가 규칙 그대로
(signals_ev 상위 10 % · 기준 포지션과 같은 방향 · 보유 구간 안 · 손절 1.5 · 목표 3 ATR · 기준 청산 때 함께 청산 · 한 번에 1개),
기준만 일봉 추세선 거래(trades_d1tl, 목표 2R)로 바꾼다. 합격선 = 추가분 개발 t > 2 · 최근 평균 > 0, 사양 c 포트폴리오 같은 낙폭 개선.
사용: TV2_TF=240 py -3.12 scripts/research/terdien_v2_tladds.py
"""
import os
import sys

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import portfolio_eval as PE
import terdien_v2 as V
import terdien_v2_combo as C
import terdien_v2_panel as P


def main():
    res = {}
    mk = lambda df, k: [dict(sl=k, sym=q["sym"], t=q["t"], t_exit=q["t_exit"], net=q["net"], z=0.0, stop_pct=q["stop_pct"], long=q["long"]) for q in df.iter_rows(named=True)]
    for seg in ("dev", "recent"):
        a0, b0 = P.SEGS[seg]; a0 = "2022-08-01" if seg == "dev" else a0; lo = int(np.datetime64(a0).astype("datetime64[us]").astype(np.int64))
        tl = pl.read_parquet(os.path.join(P.OUT, f"trades_d1tl_{seg}.parquet")).filter(pl.col("t") >= lo)
        sig = pl.read_parquet(os.path.join(P.OUT, f"signals_ev_{seg}.parquet"))
        ad = C.adds_for(seg, tl, sig)
        print(f"\n[{seg}]")
        res[seg] = V.summarize(ad, "  추세선 보유 중 추가")
        for L in (True, False):
            g = ad.filter(pl.col("long") == L)
            if g.height:
                print(f"     {'롱' if L else '숏'} n={g.height} 평균 {g['net'].mean():+.3f}R")
        ad.write_parquet(os.path.join(P.OUT, f"trades_tladds_{seg}.parquet"))
        base = pl.read_parquet(os.path.join(P.OUT, f"trades_base_{seg}.parquet")); adds = pl.read_parquet(os.path.join(P.OUT, f"trades_adds_{seg}.parquet"))
        syms = sorted(set(base["sym"].to_list()) | set(tl["sym"].to_list()))
        for s in syms:
            PE.CAP.setdefault(s, 10)
        bars = PE.load_mtm_bars(syms, a0, b0); adv = PE.load_adv(syms, a0, b0); yrs = (np.datetime64(b0) - np.datetime64(a0)).astype(int) / 365
        c = mk(base, "BASE") + mk(adds, "ADD") + mk(tl, "TL")
        for r in (0.015, 0.02):
            w = {"BASE": r, "ADD": r / 2, "TL": r, "TLADD": r / 2}
            for nm, rr in (("사양 c", c), ("사양 c + 추세선 추가", c + mk(ad, "TLADD"))):
                o = PE.sim_book(sorted(rr, key=lambda x: x["t"]), w, bars=bars, adv=adv, one_per_sym=False)
                print(f"   위험 {r*100:.1f}% {nm}: {o['eq']:.2f}배 · 연 {(o['eq'] ** (1 / yrs) - 1) * 100:+.0f}% · 낙폭 {o['mdd_mtm']*100:.1f}%")
    V.record_trial("tl_adds", dict(add="ev top10 same-dir within TL hold, sl1.5 tp3"), res)


if __name__ == "__main__":
    main()
