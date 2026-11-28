"""ZONE3-SP v1(20배로 통한 지지 눌림 롱) BTC 단독 · 배율 고정 · 묶음 1·2·3 증거금 10 / 20 / 40 % (정민님 2026-10-29
"20배가 통했는데 5-10배가 왜 안 되냐"). 사전 등록 = pipeline/results/session_20261028_zone3_presplit_engine.md §30.

  사건 = support_ladder/diag_events.parquet 확정 규칙(BTC 깊은 하락 · 과열 제외) · 같은 방향 최대 3묶음(support_ladder_size.take).
  새 묶음 증거금 = M[이미 든 묶음 수] × 청산 기준 계좌, 명목 = 증거금 × 배율, 손익 = 명목 × 손절폭 × R(r_TR, 수수료 포함) − 펀딩.
  손절폭 ≥ 1/배율 − 0.5 %면 격리 강제청산이 먼저라 진입 안 함. 낙폭 = 청산 기준.

Usage (repo root):  python/.venv/Scripts/python.exe -X utf8 scripts/research/support_btc_margin.py [--set 30|31]
"""
from __future__ import annotations

import os
import sys

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support_ladder_size as SZ  # noqa: E402
import zone_signal_study as Z  # noqa: E402

MMR = 0.005
BASE = ("20배 · 묶음마다 2 % (기준선 §23-1)", 20.0, (0.02, 0.02, 0.02))
SETS = {"30": (BASE, ("5배 · 10 / 20 / 40 %", 5.0, (0.10, 0.20, 0.40)), ("10배 · 10 / 20 / 40 %", 10.0, (0.10, 0.20, 0.40)),
               ("20배 · 10 / 20 / 40 % (참고)", 20.0, (0.10, 0.20, 0.40))),
        "31": (BASE, ("5배 · 40 / 20 / 10 %", 5.0, (0.40, 0.20, 0.10)), ("10배 · 40 / 20 / 10 %", 10.0, (0.40, 0.20, 0.10)))}   # 세션 문서 절 번호
CONFIGS = SETS[sys.argv[sys.argv.index("--set") + 1] if "--set" in sys.argv else "30"]


def year_of(us: int) -> int:
    return int(np.datetime64(int(us), "us").astype("datetime64[Y]").astype(int) + 1970)


def run(tr: list[dict], lev: float, M: tuple, fa: np.ndarray, fv: np.ndarray) -> dict:
    # 같은 시각이면 청산 먼저(take 와 같은 판정: 청산 시각 = 진입 시각인 묶음은 이미 빠진 것)
    # 진입한 분에 바로 손절된 묶음(청산 시각 = 진입 시각)은 자기 진입 뒤에 청산
    ev = sorted([(r["t_fill"], 1, i) for i, r in enumerate(tr)] + [(r["x_TR"], 0 if r["x_TR"] > r["t_fill"] else 2, i) for i, r in enumerate(tr)])
    eq, peak, mdd, used_max, skipped = 1.0, 1.0, 0.0, 0.0, 0
    pos, out, year_eq = {}, [], {}
    for t_, kind, i in ev:
        r = tr[i]
        if kind == 1:
            if r["stop_pct"] >= 1.0 / lev - MMR:
                skipped += 1
                continue
            k = len(pos)
            pos[i] = (k, M[k] * eq, M[k] * eq * lev, eq)
            used_max = max(used_max, sum(v[1] for v in pos.values()) / eq)
            continue
        if i not in pos:
            continue
        k, margin, notl, eq_in = pos.pop(i)
        m = (fa > r["t_fill"]) & (fa <= r["x_TR"])
        fund = notl * float(np.nansum(fv[m]))
        p = notl * r["stop_pct"] * r["r_TR"] - fund
        out.append(dict(year=year_of(t_), k=k, pnl=p, acct=p / eq, margin=margin, fund=fund / eq))
        eq += p
        if eq <= 0:
            eq = 1e-9
        peak = max(peak, eq)
        mdd = max(mdd, 1.0 - eq / peak)
        year_eq[year_of(t_)] = eq
    return dict(eq=eq, mdd=mdd, used=used_max, skipped=skipped, trades=pl.DataFrame(out), year_eq=year_eq)


def main() -> None:
    d = pl.read_parquet(os.path.join(SZ.OUT, "diag_events.parquet")).filter(pl.col("sym") == "BTC")
    rule = (pl.col("btc_ath") >= -0.507) & (pl.col("rally30") <= 0.347) & pl.col("btc_ath").is_not_nan() & pl.col("rally30").is_not_nan()
    tr = SZ.take(d.filter(rule))
    fa, fv = Z.load_series("BTC", "funding_1m", "funding_rate_e8", "funding_time")
    fa, fv = np.asarray(fa, np.int64), np.asarray(fv, float)
    sp = np.array([r["stop_pct"] for r in tr])
    print(f"BTC 사건 {len(tr)}건(3묶음 적용) · {str(np.datetime64(int(tr[0]['t_fill']), 'us'))[:10]} ~ {str(np.datetime64(int(tr[-1]['t_fill']), 'us'))[:10]} · "
          f"손절폭 중앙 {100 * np.median(sp):.2f}% 최대 {100 * sp.max():.2f}% · 펀딩 {len(fa)}개")
    for name, lev, M in CONFIGS:
        o = run(tr, lev, M, fa, fv)
        t = o["trades"]
        print(f"\n=== {name} ===")
        print(f"  전 기간: {t.height}건 · 승률 {float((t['pnl'] > 0).mean()):.0%} · 수익 {100 * (o['eq'] - 1):+,.0f}% · 최대 낙폭(청산 기준) {100 * o['mdd']:.1f}% · "
              f"거래당 계좌 {100 * t['acct'].mean():+.2f}% · 증거금 대비 {100 * t['pnl'].sum() / t['margin'].sum():+.1f}% · 최악 {100 * t['acct'].min():+.1f}% · "
              f"최대 증거금 사용 {100 * o['used']:.0f}% · 펀딩 합 {-100 * t['fund'].sum():+.1f}%p · 강제청산 거리 때문에 건너뜀 {o['skipped']}건")
        prev, cells = 1.0, []
        for y in sorted(o["year_eq"]):
            n = t.filter(pl.col("year") == y).height
            cells.append(f"{y} {100 * (o['year_eq'][y] / prev - 1):+.0f}% ({n}건)")
            prev = o["year_eq"][y]
        print("  연도별: " + " · ".join(cells))
        bk = t.group_by("k").agg(pl.len().alias("n"), (100 * pl.col("acct").mean()).alias("a")).sort("k").rows()
        print("  묶음 순서별 거래당 계좌: " + " · ".join(f"{k + 1}번째 {n}건 {a:+.2f}%" for k, n, a in bk))


if __name__ == "__main__":
    main()
