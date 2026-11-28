"""포트폴리오 조절 (2026-10-25, 루프 16회차 — 남은 마지막 레버). 사전값: 문헌상 자산 곡선·연속 손실 조절 효과는 섞임~부정(추세 추종은 손실 연속 뒤 큰 수익이 오는 경우가 많음).
사전 등록(1회): 사양 c 거래(BASE · ADD · TL, 위험 2 · 1 · 2 %)마다 진입 시각까지 '이미 청산된' 사양 c 거래만 본다(PIT).
  T1 연속 손실: 직전 청산 N=4 건 연속 손실이면 위험 × 0.5, 이익 1건 나오면 해제.
  T2 자산 곡선: 직전 청산 30건 R 합 < 0 이면 위험 × 0.5.
  판정 = 개발 창만(채굴 2022-08~2023-12 · 확인 2024-01~2025-09 각각), 같은 낙폭 수익 개선이 두 구간 모두에서. 최근 창은 오염 표시로 서술만.
사용: TV2_TF=240 py -3.12 scripts/research/terdien_v2_throttle.py
"""
import os
import sys

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import portfolio_eval as PE
import terdien_v2 as V
import terdien_v2_panel as P

W = {"BASE": 0.02, "ADD": 0.01, "TL": 0.02}
us = lambda s: int(np.datetime64(s).astype("datetime64[us]").astype(np.int64))


def load(seg, lo):
    src = {"BASE": "trades_base", "ADD": "trades_adds", "TL": "trades_d1tl"}
    return pl.concat([pl.read_parquet(os.path.join(P.OUT, f"{f}_{seg}.parquet")).filter(pl.col("t") >= lo).select("sym", "t", "t_exit", "net", "stop_pct", "long")
                      .with_columns(sl=pl.lit(k)) for k, f in src.items()]).sort("t")


def mult(df, mode):
    t = df["t"].to_numpy(); te = df["t_exit"].to_numpy(); r = df["net"].to_numpy(); order = np.argsort(te); m = np.ones(len(df))
    for i in range(len(df)):
        done = order[te[order] <= t[i]]  # 진입 시각까지 청산된 거래(청산 순)
        if mode == "T1":
            k = 0
            for j in done[::-1]:
                if r[j] < 0:
                    k += 1
                else:
                    break
            m[i] = 0.5 if k >= 4 else 1.0
        else:
            m[i] = 0.5 if len(done) >= 30 and r[done[-30:]].sum() < 0 else 1.0
    return m


def run(df, m, scale, bars, adv):
    rows = [dict(sl=q["sl"] + ("_H" if mm < 1 else ""), sym=q["sym"], t=q["t"], t_exit=q["t_exit"], net=q["net"], z=0.0, stop_pct=q["stop_pct"], long=q["long"])
            for q, mm in zip(df.iter_rows(named=True), m)]
    w = {k: v * scale for k, v in W.items()} | {k + "_H": v * scale * 0.5 for k, v in W.items()}
    return PE.sim_book(rows, w, bars=bars, adv=adv, one_per_sym=False)


def main():
    res = {}
    for nm, seg, a0, b0 in (("채굴 2022-08~2023-12", "dev", "2022-08-01", "2024-01-01"), ("확인 2024-01~2025-09", "dev", "2024-01-01", "2025-09-11"),
                            ("최근(오염, 서술만)", "recent", *P.SEGS["recent"])):
        df = load(seg, us(a0)).filter(pl.col("t") < us(b0))
        syms = df["sym"].unique().to_list()
        for s in syms:
            PE.CAP.setdefault(s, 10)
        bars = PE.load_mtm_bars(syms, a0, b0); adv = PE.load_adv(syms, a0, b0)
        print(f"\n[{nm}] 거래 {df.height}")
        for mode in ("없음", "T1", "T2"):
            m = np.ones(df.height) if mode == "없음" else mult(df, mode)
            line = f"  {mode}(감액 {(m < 1).mean()*100:.0f}%):"
            for sc in (0.75, 1.0, 1.25):
                o = run(df, m, sc, bars, adv)
                line += f" | ×{sc} {o['eq']:.2f}배 낙폭 {o['mdd_mtm']*100:.0f}%"
                res[f"{nm}_{mode}_{sc}"] = dict(eq=float(o["eq"]), mdd=float(o["mdd_mtm"]))
            print(line)
    V.record_trial("throttle", dict(t1="4 consecutive losses -> 0.5", t2="last30 sumR<0 -> 0.5"), res)


if __name__ == "__main__":
    main()
