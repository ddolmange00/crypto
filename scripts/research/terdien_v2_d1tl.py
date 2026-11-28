"""일봉 추세선 돌파 첫 진입 (2026-10-25, 루프 2회차 — 큰 구간 61 % 는 초입에 4H 돌파 사건이 없음 → 다른 첫 진입 후보).
사건 = levels.py 1D 사건 종류 5(확정 피벗 3개 이상 닿은 일봉 추세선을 종가로 돌파), 손절·목표 = 사건의 sd·td(구조), 최대 20일.
독립 라벨(40종목) 개발 +0.21R(2,493) · 최근 +0.49R(169) 은 사건 정의 뒤 처음 본 집계(§14-5)라 사후 관찰.
사전 등록(1회): 메이저 · 종목당 1포지션 · 1분 경로 실매매, 개발 2021-08~2025-09 전체와 2022-08 이후, 연도별, 4H 돌파 사양 거래와 겹침.
  합격선 = 개발 비용 후 t > 2 · 연도별 평균 ≥ 0(20건 이상 연도), 최근 창 평균 > 0(집계는 이미 봤음 → 참고).
  합격 시 사양 b 와 합친 포트폴리오(위험 3 % · 추가 1.5 % · 추세선 1.5 %)를 시가평가로 비교.
루프 11회차(TV2_TL_EXIT=trail, 1회): 같은 사건, 청산만 바꿈 — 목표 2R 대신 +1R 뒤 일봉 ATR 2배 추적 · 목표 20 ATR · 최대 30일
  (큰 추세를 끝까지 따라가기). 합격선 = 개발 거래당 R 과 포트폴리오(같은 낙폭)가 목표 2R 보다 나음, 최근 같은 방향.
사용: TV2_TF=240 [TV2_TL_EXIT=trail] py -3.12 scripts/research/terdien_v2_d1tl.py
"""
import os
import sys

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
import portfolio_eval as PE
import terdien_v2 as V
import terdien_v2_panel as P

KIND, HOLD_D = 5, 20
R_BASE, R_ADD, R_TL = 0.03, 0.015, 0.015
TRAIL = os.environ.get("TV2_TL_EXIT") == "trail"
LTF = int(os.environ.get("TV2_TL_TF", 1440))  # 루프 14회차: 720 = 12시간봉 추세선(최대 15일)
if LTF == 720:
    HOLD_D = 15
TAG = ("_trail" if TRAIL else "") + ("" if LTF == 1440 else f"_{LTF}")


def trades(seg):
    ev = pl.read_parquet(os.path.join(P.OUT, "levels", f"events_{LTF}_{seg}.parquet")).filter((pl.col("kind") == KIND) & pl.col("sym").is_in(P.MAJOR))
    rows = []
    for sym in ev["sym"].unique().to_list():
        s = ev.filter(pl.col("sym") == sym).sort("t")
        E.START, E.END = P.SEGS[seg]; m = E.load_1m(sym)
        mt = m["t"].to_numpy(); mo, mh, ml, mc = (m[k].to_numpy() for k in ("o", "h", "l", "c"))
        lg = s["d"].to_numpy() > 0; sd = s["sd"].to_numpy(); td = s["td"].to_numpy(); a = sd.copy()
        if TRAIL:
            a = s["atrp"].to_numpy() * s["px"].to_numpy(); td = 20 * a
            tk, pin, pout, why, te = V.simulate(mt, mo, mh, ml, mc, s["t"].to_numpy(), lg, a, 1.0, 20.0, 30 * 1440, 0, 1.0, 2.0, 0.0, 0, sd, td, 0.0)
        else:
            tk, pin, pout, why, te = V.simulate(mt, mo, mh, ml, mc, s["t"].to_numpy(), lg, a, 1.0, 1.0, HOLD_D * 1440, 0, 1.0, 0.0, 0.0, 0, sd, td, 0.0)
        dd = np.where(lg, 1.0, -1.0); risk = sd / pin
        rows.append(s.with_columns(long=pl.Series(lg), taken=pl.Series(tk), entry=pl.Series(pin), exit_px=pl.Series(pout), why=pl.Series(why), t_exit=pl.Series(te),
                                   net=pl.Series(((pout - pin) / pin * dd - V.COST) / risk), stop_pct=pl.Series(risk),
                                   sl=pl.Series(pin - dd * sd), tp=pl.Series(pin + dd * td)).filter(pl.col("taken")))
    return pl.concat(rows).sort("t")


def book(seg, tl):
    base = pl.read_parquet(os.path.join(P.OUT, f"trades_base_{seg}.parquet")); adds = pl.read_parquet(os.path.join(P.OUT, f"trades_adds_{seg}.parquet"))
    mk = lambda df, k: [dict(sl=k, sym=q["sym"], t=q["t"], t_exit=q["t_exit"], net=q["net"], z=0.0, stop_pct=q["stop_pct"], long=q["long"]) for q in df.iter_rows(named=True)]
    a0, b0 = P.SEGS[seg]
    if seg == "dev":
        a0 = "2022-08-01"; tl = tl.filter(pl.col("t") >= int(np.datetime64(a0).astype("datetime64[us]").astype(np.int64)))
    syms = sorted(set(base["sym"].to_list()) | set(tl["sym"].to_list()))
    for s in syms:
        PE.CAP.setdefault(s, 10)
    bars = PE.load_mtm_bars(syms, a0, b0); adv = PE.load_adv(syms, a0, b0)
    yrs = (np.datetime64(b0) - np.datetime64(a0)).astype(int) / 365
    for nm, rr in (("사양 b", mk(base, "BASE") + mk(adds, "ADD")), ("사양 b + 일봉 추세선", mk(base, "BASE") + mk(adds, "ADD") + mk(tl, "TL"))):
        o = PE.sim_book(sorted(rr, key=lambda r: r["t"]), {"BASE": R_BASE, "ADD": R_ADD, "TL": R_TL}, bars=bars, adv=adv, one_per_sym=False)
        print(f"   {nm}: {o['eq']:.2f}배 · 연 {(o['eq'] ** (1 / yrs) - 1) * 100:+.0f}% · 시가평가 낙폭 {o['mdd_mtm']*100:.1f}% · 거래 {o['n']}")


def main():
    res = {}
    for seg in ("dev", "recent"):
        tr = trades(seg)
        print(f"\n[{seg}]")
        res[seg] = V.summarize(tr, "  일봉 추세선 돌파(메이저 실매매)")
        if seg == "dev":
            V.summarize(tr.filter(pl.col("t") >= int(np.datetime64("2022-08-01").astype("datetime64[us]").astype(np.int64))), "  같은 사건 2022-08 이후")
            y = tr.with_columns(yr=pl.from_epoch("t", time_unit="us").dt.year()).group_by("yr").agg(n=pl.len(), r=pl.col("net").mean()).sort("yr")
            print("   연도별:", " · ".join(f"{a} n{b} {c:+.2f}R" for a, b, c in y.iter_rows()))
        for L in (True, False):
            g = tr.filter(pl.col("long") == L)
            if g.height:
                print(f"     {'롱' if L else '숏'} n={g.height} 평균 {g['net'].mean():+.3f}R 승률 {(g['net'] > 0).mean()*100:.0f}%")
        base = pl.read_parquet(os.path.join(P.OUT, f"trades_base_{seg}.parquet"))
        ov = tr.join(base.select("sym", bt="t", bx="t_exit", bl="long"), on="sym").filter((pl.col("t") >= pl.col("bt")) & (pl.col("t") < pl.col("bx")))
        print(f"   4H 돌파 사양 보유 중 진입 {ov['t'].n_unique()}건 / {tr.height}")
        tr.with_columns(p=pl.lit(0.0)).write_parquet(os.path.join(P.OUT, f"trades_d1tl{TAG}_{seg}.parquet"))
        book(seg, tr)
    V.record_trial("d1tl", dict(ltf=LTF, exit="trail" if TRAIL else "2R", kind=KIND, hold_d=HOLD_D, r=[R_BASE, R_ADD, R_TL]), res)


if __name__ == "__main__":
    main()
