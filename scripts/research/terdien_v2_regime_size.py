"""시장 국면 위험 크기 (2026-10-25, 루프 10회차 — 진입은 그대로, 크기만). 사전 등록(1회, 사전값 = '시장 추세 쪽 매매가 낫다' 통념):
  사양 c 거래(돌파 a · 확률 모델 추가 · 일봉 추세선)마다 진입 시각 BTC 일봉 EMA50 부호와 거래 방향이 같으면 위험 × 1.5, 다르면 × 0.5.
  먼저 같은/다른 쪽 거래당 R 을 보고(개발·최근), 포트폴리오를 같은 낙폭에서 균등 크기와 비교. 합격선 = 개발 같은 낙폭 수익 개선 + 최근 같은 방향.
사용: TV2_TF=240 py -3.12 scripts/research/terdien_v2_regime_size.py
"""
import os
import sys

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import portfolio_eval as PE
import terdien_v2 as V
import terdien_v2_panel as P

UP, DN = 1.5, 0.5


def main():
    res = {}
    for seg in ("dev", "recent"):
        a0, b0 = P.SEGS[seg]; a0 = "2022-08-01" if seg == "dev" else a0; lo = int(np.datetime64(a0).astype("datetime64[us]").astype(np.int64))
        btc = V.load(seg, ["BTC"]).select("t", "btc_d1_e50").sort("t")
        src = {"BASE": "trades_base", "ADD": "trades_adds", "TL": "trades_d1tl"}
        al = []
        for k, f in src.items():
            df = pl.read_parquet(os.path.join(P.OUT, f"{f}_{seg}.parquet")).filter(pl.col("t") >= lo).select("sym", "t", "t_exit", "net", "stop_pct", "long").sort("t")
            df = df.join_asof(btc, on="t").with_columns(sl=pl.lit(k), agree=(pl.col("btc_d1_e50") > 0) == pl.col("long"))
            al.append(df)
        al = pl.concat(al)
        print(f"\n[{seg}]")
        for k in src:
            for ag in (True, False):
                g = al.filter((pl.col("sl") == k) & (pl.col("agree") == ag))
                print(f"   {k} BTC 추세 {'같음' if ag else '반대'}: n={g.height} 평균 {g['net'].mean():+.3f}R")
        syms = al["sym"].unique().to_list()
        for s in syms:
            PE.CAP.setdefault(s, 10)
        bars = PE.load_mtm_bars(syms, a0, b0); adv = PE.load_adv(syms, a0, b0); yrs = (np.datetime64(b0) - np.datetime64(a0)).astype(int) / 365
        rows = [dict(sl=q["sl"] + ("_A" if q["agree"] else "_N"), sym=q["sym"], t=q["t"], t_exit=q["t_exit"], net=q["net"], z=0.0, stop_pct=q["stop_pct"], long=q["long"])
                for q in al.sort("t").iter_rows(named=True)]
        for base_r in (0.015, 0.02, 0.025):
            w0 = {"BASE": base_r, "ADD": base_r / 2, "TL": base_r}
            for nm, (fa, fn) in (("균등", (1.0, 1.0)), ("국면 크기", (UP, DN))):
                w = {f"{k}_A": v * fa for k, v in w0.items()} | {f"{k}_N": v * fn for k, v in w0.items()}
                o = PE.sim_book(rows, w, bars=bars, adv=adv, one_per_sym=False)
                print(f"   기준 {base_r*100:.1f}% {nm}: {o['eq']:.2f}배 · 연 {(o['eq'] ** (1 / yrs) - 1) * 100:+.0f}% · 낙폭 {o['mdd_mtm']*100:.1f}%")
                res[f"{seg}_{base_r}_{nm}"] = dict(eq=float(o["eq"]), mdd=float(o["mdd_mtm"]))
    V.record_trial("regime_size", dict(up=UP, dn=DN, regime="btc_d1_e50 sign vs trade dir"), res)


if __name__ == "__main__":
    main()
