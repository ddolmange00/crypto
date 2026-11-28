"""ZONE3 v5 — 장세 방향 안에서만 구간 사다리 (정민님 2026-10-28 "추세 안에서 추세에 맞게 물량 모아가기").
사전 등록 = pipeline/results/session_20261028_zone3_presplit_engine.md §14 (v4 §12 문 없음 갈래 위에서).

  regime per symbol (closed bars only): up = D1 close > D1 EMA50 and 4H trend_dir = +1; down mirrored; else neutral
  up -> BP (breakout pullback long) and SB (support ladder long) only; down -> BS and RF only; neutral -> no entry
  BTC pairs: reference = BTC's open position, else BTC's regime; RS #1 alt that direction, RS #3 the opposite, the
  middle none, reference 0 -> own regime; an alt also needs its own regime to agree
  gate to shadow (fixed before results): 2022-01..2023-11 mean R > 0 and each year >= 0 (in-sample direction check)

Usage (repo root):  python/.venv/Scripts/python.exe -X utf8 scripts/research/zone3v5.py
"""
from __future__ import annotations

import os
import sys
import time

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import zone3v4 as Z4  # noqa: E402

Z3v3, Z2, Z3, E, V = Z4.Z3v3, Z4.Z2, Z4.Z3, Z4.E, Z4.V
SYMS, ALTS, NAMES, SIDE = Z3.SYMS, Z3.ALTS, Z4.NAMES, Z4.SIDE
H = Z3.H
TRAIN, TESTS = Z3v3.TRAIN, Z3v3.TESTS


def regime(f: dict, g: np.ndarray) -> np.ndarray:
    """+1 up · -1 down · 0 neutral at each grid close (last closed D1 and 4H bars)."""
    d1 = f["p1d"]
    above = (d1["c"] > V.ema(d1["c"], 50)).astype(float)
    above[:50] = np.nan                       # EMA50 warm-up
    a = E.asof(g, d1["close_t"], above)
    t4 = E.asof(g, f["p4h"]["close_t"], f["p4h"]["dir"])
    return np.where((a == 1.0) & (t4 == 1.0), 1, np.where((a == 0.0) & (t4 == -1.0), -1, 0)).astype(np.int64)


def engine(F: dict, t_lo: int, t_hi: int):
    rs1 = Z3.pair_allowed(F)
    recs, trs = {}, []

    def q_of(sc, allowL, allowS):
        return {k: sc["geo_ok"][k] & (sc["avail"][k] >= Z3.MIN_TERMS) & (allowL if SIDE[k] == 1 else allowS) for k in NAMES}

    zeros = lambda sc: {k: np.zeros(len(sc["g"])) for k in NAMES}  # noqa: E731
    scB = Z4.grid4(F["BTC"], None)
    rB = regime(F["BTC"], scB["g"])
    qB = q_of(scB, rB == 1, rB == -1)
    chB = Z4.choose4(scB, qB, zeros(scB), np.ones(len(scB["g"]), bool), np.ones(len(scB["g"]), bool))
    trB, recs["BTC"] = Z4.run5(F["BTC"], scB, chB, t_lo, t_hi, Z2.STACK, Z2.DUP_ATR1)
    trs.append(trB)
    ref = Z2.btc_reference(trB, scB["g"], rB.astype(float))
    R = np.vstack([E.asof(scB["g"], rs1["_bt"], rs1["_rs"][s]) for s in ALTS])
    okr = np.all(np.isfinite(R), axis=0)
    order = np.argsort(-np.nan_to_num(R, nan=-1e9), axis=0, kind="stable")
    btc_dir = F["BTC"]["dir"].astype(float)
    for j, s in enumerate(ALTS):
        scA = Z4.grid4(F[s], btc_dir)
        rA = regime(F[s], scA["g"])
        allowed = np.where(~okr, 0.0, np.where(order[0] == j, ref, np.where(order[2] == j, -ref, 0.0)))
        al = E.asof(scA["g"], scB["g"], allowed)
        fr = E.asof(scA["g"], scB["g"], (ref == 0).astype(float)) == 1.0
        allowL = (fr | (al == 1)) & (rA == 1)
        allowS = (fr | (al == -1)) & (rA == -1)
        chA = Z4.choose4(scA, q_of(scA, allowL, allowS), zeros(scA), np.ones(len(scA["g"]), bool), np.ones(len(scA["g"]), bool))
        trA, recs[s] = Z4.run5(F[s], scA, chA, t_lo, t_hi, Z2.STACK, Z2.DUP_ATR1)
        trs.append(trA)
    tr = pl.concat([x for x in trs if x.height]) if any(x.height for x in trs) else pl.DataFrame()
    return tr, recs


def main() -> None:
    gctx = V.global_context()
    t0 = time.time()
    FA = {s: Z3.features(s, "A", gctx) for s in SYMS}
    trT, rcT = engine(FA, *TRAIN)
    mT = Z4.report("방향 확인: 2022-01 ~ 2023-11 (표본 안 — v3·v4 학습 · 관문 아이디어 출처)", trT, rcT)
    yr = trT.with_columns(y=pl.from_epoch(pl.col("t").cast(pl.Int64), time_unit="us").dt.year()).group_by("y").agg(pl.col("r").mean()).sort("y")
    ys = dict(yr.rows())
    trA2, rcA2 = engine(FA, *TESTS["A2"][1:])
    Z4.report("참고: 2024-01 ~ 2025-09-11 (이미 다섯 번 본 구간)", trA2, rcA2)
    del FA
    FB = {s: Z3.features(s, "B", gctx) for s in SYMS}
    trB, rcB = engine(FB, *TESTS["B"][1:])
    Z4.report("참고: 2026-05-15 ~ 10-27 (이미 다섯 번 본 구간)", trB, rcB)
    out = [trT.with_columns(window=pl.lit("2022-23")), trA2.with_columns(window=pl.lit("A2")), trB.with_columns(window=pl.lit("B"))]
    pl.concat([x for x in out if x.height], how="diagonal").write_parquet(os.path.join(Z3.OUT, "trades_v5.parquet"))
    ok = mT > 0 and all(v >= 0 for v in ys.values())
    print(f"\n섀도우 진입 기준(사전 고정): 2022-23 평균 {mT:+.3f}R · 연도별 {', '.join(f'{k} {v:+.3f}' for k, v in ys.items())} → {'통과' if ok else '미달'}")
    print(f"{time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
