"""주요 구간 포착 진단 (2026-10-25, 정민님 "너가 봐도 차트에서 주요 구간에 못 들어가는 게 보이지").
주요 구간 = 4시간 종가 지그재그에서 한 방향 움직임이 ZZ·ATR(4H) 이상인 구간(되돌림도 ZZ·ATR 이상일 때 끝남).
신호 출처마다 구간별로 잰다.
  초입 진입: 구간 방향과 같은 거래가 구간 시작 ~ 움직임의 1/3 지점 안에서 진입.
  먹은 비율: 구간 안에서 진입한 같은 방향 거래들의 실현 수익(%) 합 ÷ 구간 움직임(%).
  역방향: 구간 안에서 진입한 반대 방향 거래 수.
  놓친 이유: 초입에 진입이 없을 때, 원 사건(돌파·선 사건)이 초입에 있었는데 걸러졌는가 / 아예 없었는가.
사용: TV2_TF=240 py -3.12 scripts/research/terdien_v2_capture.py [ZZ]
"""
import os
import sys

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
import terdien_v2 as V
import terdien_v2_panel as P

ZZ = float(sys.argv[1]) if len(sys.argv) > 1 else 10.0  # 지그재그 반전 문턱(4H ATR 배수) # unverified initial
WIN = ("2022-08-01", "2025-09-11")  # 돌파 사양 개발 창 표본 밖 구간
D = P.OUT


def legs(sym):
    E.START, E.END = P.SEGS["dev"]
    b = P.resample(E.load_1m(sym), 240); a = E.wilder_atr(b, 14)
    c = b["c"].to_numpy().astype(float); t = b["close_t"].to_numpy()
    out = []; piv = 0; d = 0; ext = 0
    for i in range(1, len(c)):
        if d >= 0 and c[i] > c[ext] if d > 0 else False:
            ext = i
        if d <= 0 and d != 0 and c[i] < c[ext]:
            ext = i
        if d == 0:
            if c[i] - c[piv] >= ZZ * a[i]:
                d, ext = 1, i
            elif c[piv] - c[i] >= ZZ * a[i]:
                d, ext = -1, i
            continue
        if (c[ext] - c[i]) * d >= ZZ * a[i]:  # 반전 확정 → 이전 극값까지가 한 구간
            out.append(dict(sym=sym, t0=int(t[piv]), t1=int(t[ext]), d=d, p0=c[piv], p1=c[ext], atr=ZZ))
            piv, d, ext = ext, -d, i
    lo, hi = (int(np.datetime64(x).astype("datetime64[us]").astype(np.int64)) for x in WIN)
    return [x for x in out if x["t0"] >= lo and x["t1"] <= hi]


def judge(lg, trades, raw, name):
    rows = []
    for x in lg:
        mv = (x["p1"] - x["p0"]) / x["p0"] * x["d"]
        third_px = x["p0"] + (x["p1"] - x["p0"]) / 3
        tr = trades.filter((pl.col("sym") == x["sym"]) & (pl.col("t") >= x["t0"]) & (pl.col("t") < x["t1"]))
        same = tr.filter(pl.col("dd") == x["d"]); opp = tr.filter(pl.col("dd") != x["d"])
        early = same.filter(((pl.col("entry") - third_px) * x["d"] <= 0))
        got = float(((same["exit_px"] - same["entry"]) / same["entry"] * x["d"]).sum()) if same.height else 0.0
        rw = raw.filter((pl.col("sym") == x["sym"]) & (pl.col("t") >= x["t0"]) & (pl.col("t") < x["t1"]) & (pl.col("dd") == x["d"])
                        & ((pl.col("c") - third_px) * x["d"] <= 0))
        rows.append(dict(x, move=mv, early=early.height > 0, any_same=same.height > 0, n_opp=opp.height, captured=got / mv,
                         raw_early=rw.height > 0))
    r = pl.DataFrame(rows)
    n = r.height
    print(f"\n## {name} — 주요 구간 {n}개(메이저, {WIN[0]}~{WIN[1]}, 지그재그 {ZZ} ATR)")
    print(f"  초입(움직임 1/3 안) 같은 방향 진입: {r['early'].sum()}개 ({r['early'].mean()*100:.0f}%) · 구간 중 아무 때나 같은 방향 진입: {r['any_same'].mean()*100:.0f}%")
    print(f"  먹은 비율 중앙값 {r['captured'].median()*100:.0f}% · 평균 {r['captured'].mean()*100:.0f}% · 구간 평균 움직임 {r['move'].mean()*100:.0f}%")
    print(f"  역방향 진입이 있던 구간 {(r['n_opp'] > 0).mean()*100:.0f}% (평균 {r['n_opp'].mean():.1f}건)")
    miss = r.filter(~pl.col("early"))
    print(f"  초입을 놓친 {miss.height}개 중 원 사건(걸러지기 전)이 초입에 있었음 {miss['raw_early'].sum()}개 ({miss['raw_early'].mean()*100:.0f}%) · 아예 없었음 {(~miss['raw_early']).sum()}개")
    for dd, nm in ((1, "상승"), (-1, "하락")):
        g = r.filter(pl.col("d") == dd)
        print(f"   {nm} 구간 {g.height}개: 초입 진입 {g['early'].mean()*100:.0f}% · 먹은 비율 중앙값 {g['captured'].median()*100:.0f}%")
    return r


def main():
    lg = [x for s in P.MAJOR for x in legs(s)]
    spec = pl.read_parquet(os.path.join(D, "trades_spec_dev.parquet")).with_columns(dd=pl.when(pl.col("long")).then(1).otherwise(-1))
    raw_b = V.load("dev").filter(pl.col("brk48") != 0).select("sym", "t", "c", dd=pl.col("brk48").cast(pl.Int64))
    r1 = judge(lg, spec, raw_b, "4H 돌파 지속 사양(동결)")
    lv = pl.read_parquet(os.path.join(D, "levels", "trades_lv_dev.parquet"))
    lv = lv.with_columns(dd=pl.col("d"), entry=pl.col("px"), exit_px=pl.col("px") * (1 + pl.col("net2") * pl.col("stop_pct") * pl.col("d")))
    raw_l = pl.concat([pl.read_parquet(os.path.join(D, "levels", "events_dev.parquet")), pl.read_parquet(os.path.join(D, "levels", "events_1440_dev.parquet"))],
                      how="diagonal_relaxed").select("sym", "t", c=pl.col("px"), dd=pl.col("d"))
    r2 = judge(lg, lv, raw_l, "박스·추세선 학습 선별")
    r1.write_parquet(os.path.join(D, "capture_spec.parquet")); r2.write_parquet(os.path.join(D, "capture_levels.parquet"))
    print("\n## BTC 2024 주요 구간(돌파 사양 · 박스·추세선)")
    for a_, b_ in zip(r1.filter(pl.col("sym") == "BTC").iter_rows(named=True), r2.filter(pl.col("sym") == "BTC").iter_rows(named=True)):
        if not str(np.datetime64(a_["t0"], "us")).startswith("2024"):
            continue
        print(f"  {str(np.datetime64(a_['t0'], 'us'))[:10]}→{str(np.datetime64(a_['t1'], 'us'))[:10]} {'상승' if a_['d'] > 0 else '하락'} {a_['move']*100:+.0f}% "
              f"| 돌파: 초입 {'O' if a_['early'] else 'X'} 먹음 {a_['captured']*100:.0f}% 역 {a_['n_opp']} "
              f"| 선: 초입 {'O' if b_['early'] else 'X'} 먹음 {b_['captured']*100:.0f}% 역 {b_['n_opp']}")


if __name__ == "__main__":
    main()
