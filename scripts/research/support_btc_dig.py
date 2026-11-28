"""ZONE3-SP v1 BTC 단독 크기 더 파기 (정민님 2026-10-29 "좀 더 파봐"). 사전 등록 = pipeline/results/session_20261028_zone3_presplit_engine.md §32.

  1) 손실 해 분해(5배 · 40/20/10 % · 3묶음) 2) 펀딩 점검 3) 묶음 수 K 4) 격자 360개 걷기 앞으로(발견 2020-05~2023-12 → 시험 2024~).
  크기 = 증거금(청산 기준 계좌 비율) × 배율. 손익 = 증거금 × 배율 × 손절폭 × R(r_TR, 수수료 포함) − 펀딩(8시간 정산, 롱 지불).

Usage (repo root):  python/.venv/Scripts/python.exe -X utf8 scripts/research/support_btc_dig.py
"""
from __future__ import annotations

import itertools
import os
import sys

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support_btc_margin as SB  # noqa: E402

SZ, Z, MMR = SB.SZ, SB.Z, SB.MMR
US = lambda s: int(np.datetime64(s, "us").astype(np.int64))  # noqa: E731
SPLIT = US("2024-01-01")
H8 = 8 * 3600 * 10**6


def events() -> pl.DataFrame:
    d = pl.read_parquet(os.path.join(SZ.OUT, "diag_events.parquet")).filter(pl.col("sym") == "BTC")
    rule = (pl.col("btc_ath") >= -0.507) & (pl.col("rally30") <= 0.347) & pl.col("btc_ath").is_not_nan() & pl.col("rally30").is_not_nan()
    return d.filter(rule).sort("t_fill")


def run2(tr: list[dict], lev: float, M: tuple, fa, fv, half_over: float | None = None) -> dict:
    """support_btc_margin.run + 증거금 상한(남은 계좌만큼) · 손절폭 넓으면 절반 · 거래별 손익/펀딩 분리."""
    ev = sorted([(r["t_fill"], 1, i) for i, r in enumerate(tr)] + [(r["x_TR"], 0 if r["x_TR"] > r["t_fill"] else 2, i) for i, r in enumerate(tr)])
    eq, peak, mdd = 1.0, 1.0, 0.0
    pos, out, year_eq = {}, [], {}
    for t_, kind, i in ev:
        r = tr[i]
        if kind == 1:
            if r["stop_pct"] >= 1.0 / lev - MMR:
                continue
            k = len(pos)
            if k >= len(M):
                continue
            want = M[k] * eq * (0.5 if half_over is not None and r["stop_pct"] > half_over else 1.0)
            margin = min(want, eq - sum(v[1] for v in pos.values()))
            if margin <= 0:
                continue
            pos[i] = (k, margin, margin * lev)
            continue
        if i not in pos:
            continue
        k, margin, notl = pos.pop(i)
        m = (fa > r["t_fill"]) & (fa <= r["x_TR"])
        fund = notl * float(np.nansum(fv[m]))
        g = notl * r["stop_pct"] * r["r_TR"]
        out.append(dict(year=SB.year_of(t_), t=r["t_fill"], k=k, trade=g / eq, fund=-fund / eq, acct=(g - fund) / eq, stop=r["stop_pct"],
                        R=r["r_TR"], n_fund=int(m.sum()), rate_sum=float(np.nansum(fv[m])), notl=notl / eq, hold_h=(r["x_TR"] - r["t_fill"]) / 3.6e9))
        eq = max(eq + g - fund, 1e-9)
        peak = max(peak, eq)
        mdd = max(mdd, 1.0 - eq / peak)
        year_eq[SB.year_of(t_)] = eq
    return dict(eq=eq, mdd=mdd, trades=pl.DataFrame(out), year_eq=year_eq)


def yearly(o: dict) -> str:
    prev, cells = 1.0, []
    for y in sorted(o["year_eq"]):
        cells.append(f"{y} {100 * (o['year_eq'][y] / prev - 1):+.0f}%")
        prev = o["year_eq"][y]
    return " · ".join(cells)


def main() -> None:
    ev = events()
    fa, fv = Z.load_series("BTC", "funding_1m", "funding_rate_e8", "funding_time")
    fa, fv = np.asarray(fa, np.int64), np.asarray(fv, float)
    tr3 = SZ.take(ev, 3)

    print("=== 2) 펀딩 점검 ===")
    off = fa % H8
    print(f"  정산 시각 키: 8시간 정각 {np.mean(off == 0):.1%} · 정각 뒤 1분 안 {np.mean(off < 60 * 10**6):.1%} · 중앙 어긋남 {np.median(off) / 1e6:.0f}초")
    yrs = (fa // (365.2425 * 86400 * 10**6) + 1970).astype(int)
    print("  연도별 펀딩비 평균(8시간당): " + " · ".join(f"{y} {100 * fv[yrs == y].mean():.4f}%" for y in sorted(set(yrs)) if (yrs == y).sum() > 100))
    o = run2(tr3, 5.0, (0.4, 0.2, 0.1), fa, fv)
    t = o["trades"]
    held = t.filter(pl.col("n_fund") > 0)
    print(f"  보유 중 정산 평균 {100 * (held['rate_sum'].sum() / held['n_fund'].sum()):.4f}% · 정산 횟수 평균 {t['n_fund'].mean():.1f}회 · 보유 평균 {t['hold_h'].mean():.0f}시간")
    big = t.sort("fund").head(5)
    for r in big.iter_rows(named=True):
        cap = r["notl"] * 0.001 * max(r["hold_h"] / 8, 1)
        print(f"    펀딩 큰 거래: 계좌 {100 * r['fund']:+.2f}% · 증거금×배율 {r['notl']:.2f} · 보유 {r['hold_h']:.0f}h · 정산 {r['n_fund']}회 · 합 펀딩비 {100 * r['rate_sum']:.3f}% · 상한 {100 * cap:.2f}% {'초과!' if -r['fund'] > cap else ''}")

    print("\n=== 1) 손실 해 분해 (5배 · 40/20/10 % · 3묶음, 해마다 계좌 %p 합) ===")
    by = t.group_by("year").agg(pl.len().alias("n"), (100 * pl.col("trade").sum()).alias("tr"), (100 * pl.col("fund").sum()).alias("fu"),
                                pl.col("R").mean().alias("R"), (pl.col("stop").median() * 100).alias("st")).sort("year")
    for y, n, a, b, R, st in by.rows():
        print(f"  {y}: {n}건 · 거래 손익 {a:+.1f}%p · 펀딩 {b:+.1f}%p · 평균 {R:+.2f}R · 손절폭 중앙 {st:.2f}%")
    t = t.with_columns(band=pl.when(pl.col("stop") <= 0.01).then(pl.lit("≤1%")).when(pl.col("stop") <= 0.02).then(pl.lit("1~2%")).otherwise(pl.lit(">2%")))
    bb = t.group_by(["year", "band"]).agg(pl.len().alias("n"), (100 * pl.col("acct").sum()).alias("a"), pl.col("R").mean().alias("R")).sort(["year", "band"])
    for y in sorted(t["year"].unique().to_list()):
        rows = bb.filter(pl.col("year") == y).rows()
        print(f"  {y} 손절폭별: " + " · ".join(f"{b} {n}건 {a:+.1f}%p ({R:+.2f}R)" for _, b, n, a, R in rows))
    ba = t.group_by("band").agg(pl.len().alias("n"), (100 * pl.col("acct").sum()).alias("a"), pl.col("R").mean().alias("R"), (100 * pl.col("acct").min()).alias("w")).sort("band")
    print("  전체 손절폭별: " + " · ".join(f"{b} {n}건 {a:+.1f}%p ({R:+.2f}R, 최악 {w:+.1f}%)" for b, n, a, R, w in ba.rows()))
    for y in (2021, 2025):
        x = t.filter(pl.col("year") == y).with_columns(mo=pl.from_epoch(pl.col("t").cast(pl.Int64), time_unit="us").dt.month())
        mm = x.group_by("mo").agg(pl.len().alias("n"), pl.col("R").mean().alias("R"), (100 * pl.col("acct").sum()).alias("a")).sort("mo")
        print(f"  {y} 월별: " + " · ".join(f"{m}월 {n}건 {R:+.2f}R {a:+.1f}%p" for m, n, R, a in mm.rows()))

    print("\n=== 3) 묶음 수 (40 → 20 → 10 %) ===")
    for lev in (5.0, 10.0):
        for K, M in ((1, (0.4,)), (2, (0.4, 0.2)), (3, (0.4, 0.2, 0.1))):
            trK = SZ.take(ev, K)
            o = run2(trK, lev, M, fa, fv)
            tk = o["trades"]
            print(f"  {lev:.0f}배 · K={K}: {tk.height}건 · 수익 {100 * (o['eq'] - 1):+,.0f}% · 낙폭 {100 * o['mdd']:.0f}% · 펀딩 {100 * tk['fund'].sum():+.0f}%p · {yearly(o)}")

    print("\n=== 4) 격자 360 · 발견 2020-05~2023-12 → 시험 2024-01~ ===")
    fund_cut = float(ev.filter(pl.col("t_fill") < SPLIT)["fund_pct"].quantile(2 / 3))
    print(f"  펀딩 문 경계(발견 사건 fund_pct 상위 1/3) = {fund_cut:.3f}")
    rows = []
    for lev, m1, K, rule, fgate in itertools.product((3.0, 5.0, 7.0, 10.0), (0.2, 0.3, 0.4, 0.5, 0.6), (1, 2, 3), ("없음", "절반>2%", "제외>3%"), (False, True)):
        e = ev.filter(pl.col("fund_pct") <= fund_cut) if fgate else ev
        if rule == "제외>3%":
            e = e.filter(pl.col("stop_pct") <= 0.03)
        M = tuple(m1 * w for w in (1.0, 0.5, 0.25)[:K])
        half = 0.02 if rule == "절반>2%" else None
        res = {}
        for wn, ee in (("발견", e.filter(pl.col("t_fill") < SPLIT)), ("시험", e.filter(pl.col("t_fill") >= SPLIT))):
            o = run2(SZ.take(ee, K), lev, M, fa, fv, half)
            res[wn] = (o["eq"] - 1, o["mdd"], o["trades"].height, yearly(o))
        rows.append(dict(lev=lev, m1=m1, K=K, rule=rule, fgate=fgate, d_ret=res["발견"][0], d_mdd=res["발견"][1], d_n=res["발견"][2], d_y=res["발견"][3],
                         t_ret=res["시험"][0], t_mdd=res["시험"][1], t_n=res["시험"][2], t_y=res["시험"][3]))
    g = pl.DataFrame(rows).sort("d_ret", descending=True)
    g.write_parquet(os.path.join(SZ.OUT, "btc_dig_grid.parquet"))
    lab = lambda r: f"{r['lev']:.0f}배 · 증거금 {100 * r['m1']:.0f}%" + (f"/{50 * r['m1']:.0f}%" if r["K"] >= 2 else "") + (f"/{25 * r['m1']:.1f}%" if r["K"] >= 3 else "") + f" · 손절폭 {r['rule']} · 펀딩 문 {'있음' if r['fgate'] else '없음'}"  # noqa: E731
    for i, r in enumerate(g.head(5).iter_rows(named=True)):
        print(f"  {'고른 것' if i == 0 else f'발견 {i + 1}위'}: {lab(r)}")
        print(f"      발견 {100 * r['d_ret']:+,.0f}% (낙폭 {100 * r['d_mdd']:.0f}%, {r['d_n']}건) [{r['d_y']}]")
        print(f"      시험 {100 * r['t_ret']:+,.0f}% (낙폭 {100 * r['t_mdd']:.0f}%, {r['t_n']}건) [{r['t_y']}]")
    tr_rank = g.with_columns(pl.col("t_ret").rank(descending=True).alias("t_rank"))
    print(f"  발견 상위 5개의 시험 순위(360개 중): {tr_rank.head(5)['t_rank'].to_list()} · 시험 1위: {lab(g.sort('t_ret', descending=True).row(0, named=True))} "
          f"시험 {100 * g['t_ret'].max():+,.0f}%")
    print(f"  격자 전체: 발견 > 0 {int((g['d_ret'] > 0).sum())}개 · 시험 > 0 {int((g['t_ret'] > 0).sum())}개 · 둘 다 > 0 {int(((g['d_ret'] > 0) & (g['t_ret'] > 0)).sum())}개")
    for col, vals in (("lev", (3.0, 5.0, 7.0, 10.0)), ("K", (1, 2, 3)), ("rule", ("없음", "절반>2%", "제외>3%")), ("fgate", (False, True))):
        cells = []
        for v in vals:
            x = g.filter(pl.col(col) == v)
            cells.append(f"{v}: 발견 중앙 {100 * x['d_ret'].median():+.0f}% · 시험 중앙 {100 * x['t_ret'].median():+.0f}%")
        print(f"  {col}별 → " + " | ".join(cells))


if __name__ == "__main__":
    main()
