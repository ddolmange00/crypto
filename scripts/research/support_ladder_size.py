"""ZONE3-SP v1 크기(묶음당 위험) 곡선 — 정민님 10-28 "거래 수 적은 대신 시드·배율 높여". 메이저 4종, 3묶음.
전 기간 사건을 시간순으로 이어 한 계좌로 굴리고, 위험별 연도 배수 · 청산 기준 낙폭 · 종목별/총 레버리지 · 10-21 상한(BTC 20배·알트 10배) 초과 횟수.

Usage (repo root):  python/.venv/Scripts/python.exe -X utf8 scripts/research/support_ladder_size.py
"""
from __future__ import annotations

import math
import os

import numpy as np
import polars as pl

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "data", "research_v3", "zone3", "support_ladder")
CAP = {"BTC": 20.0, "ETH": 10.0, "SOL": 10.0, "XRP": 10.0}
RISKS = (0.005, 0.01, 0.015, 0.02, 0.03, 0.04, 0.05, 0.06)


def take(x: pl.DataFrame, K: int = 3) -> list[dict]:
    rows, open_ = [], {}
    for r in x.sort("t_fill").iter_rows(named=True):
        cur = [te for te in open_.get(r["sym"], []) if te > r["t_fill"]]
        if len(cur) >= K:
            open_[r["sym"]] = cur
            continue
        cur.append(r["x_TR"])
        open_[r["sym"]] = cur
        rows.append(r)
    return rows


def run(trades: list[dict], risk: float) -> dict:
    ev = sorted([(r["t_fill"], 0, i) for i, r in enumerate(trades)] + [(r["x_TR"], 1, i) for i, r in enumerate(trades)])
    eq, peak, mdd = 1.0, 1.0, 0.0
    money, notl = {}, {}
    lev_sym, lev_tot, bind = 0.0, 0.0, 0
    year_eq = {}
    for t_, kind, i in ev:
        r = trades[i]
        if kind == 0:
            money[i] = risk * eq
            notl[i] = money[i] / r["stop_pct"]
            per = {}
            for j, v in notl.items():
                per[trades[j]["sym"]] = per.get(trades[j]["sym"], 0.0) + v
            for s, v in per.items():
                lev_sym = max(lev_sym, v / eq)
                bind += v / eq > CAP[s]
            lev_tot = max(lev_tot, sum(per.values()) / eq)
        else:
            eq += money[i] * r["r_TR"]
            notl.pop(i, None)
            peak = max(peak, eq)
            mdd = max(mdd, 1 - eq / peak) if peak > 0 else 1.0
            y = int(np.datetime64(int(t_), "us").astype("datetime64[Y]").astype(int) + 1970)
            year_eq[y] = eq
            if eq <= 0:
                eq = 1e-9
    return {"eq": eq, "mdd": mdd, "lev_sym": lev_sym, "lev_tot": lev_tot, "bind": bind, "year_eq": year_eq}


def main() -> None:
    d = pl.read_parquet(os.path.join(OUT, "diag_events.parquet"))
    rule = (pl.col("btc_ath") >= -0.507) & (pl.col("rally30") <= 0.347) & pl.col("btc_ath").is_not_nan() & pl.col("rally30").is_not_nan()
    tr = take(d.filter(rule))
    print(f"거래 {len(tr)}건 (2020-05 ~ 2026-10, 자료 공백 구간 제외) · 손절폭 중앙 {np.median([r['stop_pct'] for r in tr]) * 100:.2f}%")
    print("\n묶음당 위험 · 전 기간 배수 · 청산 기준 최대 낙폭 · 종목별 최대 레버리지 · 총 최대 레버리지 · 상한 초과 횟수")
    res = {}
    for k in RISKS:
        o = run(tr, k)
        res[k] = o
        print(f"  {k:.1%}: ×{o['eq']:,.1f} · 낙폭 {o['mdd']:.0%} · 종목 {o['lev_sym']:.1f}배 · 총 {o['lev_tot']:.1f}배 · 초과 {o['bind']}")
    print("\n연도별 배수(그 해 시작 대비)")
    years = sorted({y for o in res.values() for y in o["year_eq"]})
    for k in RISKS:
        ye = res[k]["year_eq"]
        prev, cells = 1.0, []
        for y in years:
            if y in ye:
                cells.append(f"{y} ×{ye[y] / prev:.2f}")
                prev = ye[y]
        print(f"  {k:.1%}: " + " · ".join(cells))


if __name__ == "__main__":
    main()
