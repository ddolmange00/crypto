"""상대 강도 시장 중립 쌍매매 (2026-10-25, 정민님 "어느 국면에서든 꾸준히 돈을 버는 엔진" — §16 상대 R 은 표본 밖에서도 유지되지만
방향 매매로는 시장 방향에 지워짐). 신호 종목을 신호 방향으로 + 같은 시각 같은 위험(ATR 기준)으로 반대 방향 헤지, 신호 거래 청산 때 함께 청산.
사전 등록(1회): 신호 = trades_rulesA_{seg}(§16 A, 순 점수 직전 60일 상위 10 %, 메이저, 손절 1.5 · 목표 3 ATR).
  헤지 = ① BTC(신호 종목이 BTC 면 ETH) ② 신호 종목을 뺀 메이저 동일 위험 바구니. 헤지 다리 수익(R) = −방향 × 수익률 ÷ (1.5 × ATR%),
  가격 = 4H 종가(진입 = 신호 봉 종가, 청산 = 청산 시각 직후 4H 종가 — 근사), 헤지 비용 = COST ÷ (1.5 × ATR%).
  합격선 = 최근 창 쌍 손익 비용 후 평균 > 0 · t > 2, 상승·하락·비추세 국면 각각 평균 ≥ 0(국면 무관 확인). 확인 창은 상대 R 선별에 써서 참고.
사용: TV2_TF=240 py -3.12 scripts/research/terdien_v2_pairs.py
"""
import os
import sys

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import terdien_v2 as V
import terdien_v2_panel as P
import terdien_v2_rules as R

REG = R.REG


def closes(seg):
    b = pl.read_parquet(os.path.join(R.OUT, f"base_{seg}.parquet")).filter(pl.col("sym").is_in(P.MAJOR)).select("sym", "t", "c", "atr", "reg")
    return b.sort("t")


def leg(cl, sym, t0, t1, d):
    """헤지 다리 R(반대 방향)·비용 R. cl = 종목별 (t, c, atr) 배열."""
    t, c, a = cl[sym]
    i0 = np.searchsorted(t, t0, "right") - 1; i1 = min(np.searchsorted(t, t1, "left"), len(t) - 1)
    if i0 < 0 or i1 <= i0:
        return np.nan, np.nan
    atrp = 1.5 * a[i0] / c[i0]
    return -d * (c[i1] / c[i0] - 1) / atrp, V.COST / atrp


def main():
    res = {}
    for seg in ("dev", "recent"):
        tr = pl.read_parquet(os.path.join(P.OUT, f"trades_rulesA_{seg}.parquet"))
        b = closes(seg); cl = {s: (g["t"].to_numpy(), g["c"].to_numpy(), g["atr"].to_numpy()) for s, g in b.group_by("sym", maintain_order=True) for s in [s[0]]}
        reg = tr.join(b.select("sym", "t", "reg"), on=["sym", "t"], how="left")["reg"].to_numpy()
        out = {"BTC": [], "바구니": []}
        for r in tr.iter_rows(named=True):
            d = 1.0 if r["long"] else -1.0
            h = "ETH" if r["sym"] == "BTC" else "BTC"
            x, cst = leg(cl, h, r["t"], r["t_exit"], d); out["BTC"].append(r["net"] + x - cst)
            xs = [leg(cl, s, r["t"], r["t_exit"], d) for s in cl if s != r["sym"]]
            xs = np.array([q for q in xs if np.isfinite(q[0])])
            out["바구니"].append(r["net"] + xs[:, 0].mean() - xs[:, 1].mean() if len(xs) else np.nan)
        lab = "확인 창(참고)" if seg == "dev" else "최근 창"
        print(f"\n[{lab}] 신호 거래 {tr.height} · 신호 다리만 {tr['net'].mean():+.3f}R")
        for k, v in out.items():
            v = np.array(v); ok = np.isfinite(v); v_ = v[ok]
            tt = v_.mean() / v_.std() * np.sqrt(len(v_))
            line = " · ".join(f"{REG[g]} {v[ok & (reg == g)].mean():+.3f}R(n{(ok & (reg == g)).sum()})" for g in range(3))
            print(f"  헤지 {k}: 쌍 평균 {v_.mean():+.3f}R · t {tt:.2f} · 승률 {(v_ > 0).mean()*100:.0f}% · 합 {v_.sum():+.0f}R | {line}")
            res[f"{seg}_{k}"] = dict(n=int(ok.sum()), net=float(v_.mean()), t=float(tt))
        pl.DataFrame({"sym": tr["sym"], "t": tr["t"], "t_exit": tr["t_exit"], "long": tr["long"], "net_sig": tr["net"],
                      "pair_btc": out["BTC"], "pair_basket": out["바구니"], "reg": reg}).write_parquet(os.path.join(P.OUT, f"pairs_{seg}.parquet"))
    V.record_trial("pairs", dict(signals="rulesA", hedges=["BTC", "basket"], price="4H close approx"), res)


if __name__ == "__main__":
    main()
