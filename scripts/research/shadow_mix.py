"""두 전략 한 계좌 혼합(정민님 10-28 "둘 섞어라 — 전략 하나만 쓰는 사람이 어딨냐") — 보고용, 새로 고르는 값 없음.

돌파 TERDIEN V3(다리 B · 청산 X1, `scenario_lab/trades_engine_v2.parquet`) + 지지 눌림 ZONE3-SP v1(`zone3/support_ladder/diag_events.parquet`
규칙 통과 · 강제청산 거리 제외 · 종목당 3묶음)을 시간순으로 한 계좌에 넣는다. 크기는 두 엔진 그대로:
  돌파 = 체결 때 청산 기준 계좌 × 2 %를 1R(BTC 하락 국면 1 %) · 지지 눌림 = 체결 때 계좌 × 2 % 증거금 × 20배(1R = 20 × 증거금 × 손절폭).
두 전략은 서로 막지 않는다(같은 종목을 둘 다 들고 있을 수 있음). 겹치는 기간 4개마다 한 계좌로 굴린다.
Usage (repo root):  python/.venv/Scripts/python.exe -X utf8 scripts/research/shadow_mix.py
"""
from __future__ import annotations

import os
import sys

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support_ladder_size as Z  # noqa: E402

R3 = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "data", "research_v3")
US = lambda d: int(np.datetime64(d, "us").astype(np.int64))  # noqa: E731
WINS = {"2020-07~2021-12": ("2020-07-01", "2022-01-01"), "2022-08~2023-11": ("2022-08-01", "2023-12-01"),
        "2024-01~2025-08": ("2024-01-01", "2025-09-01"), "2026-05~10": ("2026-05-15", "2026-10-28")}
LEV, MARGIN, RISK_B, RISK_B_DOWN = 20.0, 0.02, 0.02, 0.01


def trades() -> tuple[list[dict], list[dict]]:
    b = pl.read_parquet(os.path.join(R3, "scenario_lab", "trades_engine_v2.parquet")).filter((pl.col("leg") == "B") & (pl.col("x") == "X1"))
    brk = [dict(src="돌파", sym=r["sym"], t=r["t"], tx=r["tx"], r=r["r"], stop_pct=r["stop_pct"], risk=RISK_B_DOWN if r["reg"] == -1 else RISK_B)
           for r in b.iter_rows(named=True)]
    d = pl.read_parquet(os.path.join(R3, "zone3", "support_ladder", "diag_events.parquet"))
    rule = (pl.col("btc_ath") >= -0.507) & (pl.col("rally30") <= 0.347) & pl.col("btc_ath").is_not_nan() & pl.col("rally30").is_not_nan()
    zz = Z.take(d.filter(rule & (pl.col("stop_pct") < 0.045)), 3)
    sp = [dict(src="지지", sym=r["sym"], t=r["t_fill"], tx=r["x_TR"], r=r["r_TR"], stop_pct=r["stop_pct"]) for r in zz]
    return brk, sp


def run(tr: list[dict]) -> dict:
    ev = sorted([(x["t"], 0, i) for i, x in enumerate(tr)] + [(x["tx"], 1, i) for i, x in enumerate(tr)])
    eq, peak, mdd, money, notl, max_lev, max_mg = 1.0, 1.0, 0.0, {}, {}, 0.0, 0.0
    for _, kind, i in ev:
        x = tr[i]
        if kind == 0:
            money[i] = (x["risk"] * eq) if x["src"] == "돌파" else LEV * MARGIN * eq * x["stop_pct"]
            notl[i] = money[i] / x["stop_pct"]
            max_lev = max(max_lev, sum(notl.values()) / eq)
            max_mg = max(max_mg, sum(notl.values()) / LEV / eq)
        else:
            eq += money[i] * x["r"]
            notl.pop(i, None)
            peak = max(peak, eq); mdd = max(mdd, 1 - eq / peak)
            if eq <= 0:
                eq = 1e-9
    return dict(eq=eq, mdd=mdd, lev=max_lev, mg=max_mg)


def main() -> None:
    brk, sp = trades()
    print("기간 · 전략 | 거래 수 · 하루 · 평균 R | 수익 · 연환산 · 최대 낙폭(청산 기준) · 최대 총 레버리지 · 최대 증거금(20배 기준)")
    for name, (a, b) in WINS.items():
        lo, hi = US(a), US(b)
        yrs = (hi - lo) / (365.25 * 86400e6)
        days = (hi - lo) / 86400e6
        pick = lambda xs: [x for x in xs if lo <= x["t"] < hi]  # noqa: E731
        rows = {"돌파만": pick(brk), "지지만": pick(sp), "둘 섞음": pick(brk) + pick(sp)}
        print(f"\n[{name}]")
        for k, tr in rows.items():
            if not tr:
                print(f"  {k}: 거래 없음"); continue
            o = run(tr)
            nb, ns = sum(x["src"] == "돌파" for x in tr), sum(x["src"] == "지지" for x in tr)
            cnt = f"{len(tr)}건(돌파 {nb} · 지지 {ns})" if k == "둘 섞음" else f"{len(tr)}건"
            ann = o["eq"] ** (1 / yrs) - 1 if o["eq"] > 0 else -1
            print(f"  {k}: {cnt} · 하루 {len(tr) / days:.2f} · 평균 {np.mean([x['r'] for x in tr]):+.2f}R | "
                  f"{(o['eq'] - 1) * 100:+,.0f}% · 연 {ann * 100:+,.0f}% · 낙폭 {o['mdd'] * 100:.0f}% · 레버 {o['lev']:.1f}배 · 증거금 {o['mg'] * 100:.0f}%")


if __name__ == "__main__":
    main()
