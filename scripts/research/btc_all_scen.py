"""BTC 한 계좌 · 시나리오 전부(지지 눌림 롱 · 돌파 롱 · 저항 숏 · 이탈 숏) — 정민님 2026-10-29 "눌림 롱만 보는 게 아니라".
사전 등록 = pipeline/results/session_20261028_zone3_presplit_engine.md §33.

  지지 눌림 롱 = ZONE3-SP v1 사건(support_ladder/diag_events) · 돌파 롱 = TERDIEN V3(scenario_lab/trades_engine_v2 다리 B · X1)
  저항 숏 RF · 이탈 숏 BS = zone3v4 사다리의 1단만(zone3_btc_margin.simulate_m, 수량 1 = 명목 1 → r = 명목 대비 손익률)
  시나리오마다 1개씩, 서로 막지 않음. 크기 = 증거금(청산 기준 계좌 비율) × 배율, 증거금 합 ≤ 계좌.
  손익 = 명목 × (손익률 − 방향 × 보유 중 펀딩 정산 합). 손절폭 ≥ 1/배율 − 0.5 %면 진입 안 함.

Usage (repo root):  python/.venv/Scripts/python.exe -X utf8 scripts/research/btc_all_scen.py
"""
from __future__ import annotations

import itertools
import os
import sys

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support_ladder_size as SZ  # noqa: E402
import zone3_btc_margin as ZB  # noqa: E402

Z4, Z5, Z3, Z3v3, V, E = ZB.Z4, ZB.Z5, ZB.Z3, ZB.Z3v3, ZB.V, ZB.E
R3 = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "data", "research_v3")
US = lambda s: int(np.datetime64(s, "us").astype(np.int64))  # noqa: E731
SPANS = ((US("2022-01-01"), US("2025-09-11")), (US("2026-05-15"), US("2026-10-28")))
MMR = 0.005
NAME = {"SP": "지지 눌림 롱", "BRK": "돌파 롱", "RF": "저항 숏", "BS": "이탈 숏"}


def in_span(t: int) -> bool:
    return any(a <= t < b for a, b in SPANS)


def longs() -> list[dict]:
    d = pl.read_parquet(os.path.join(R3, "zone3", "support_ladder", "diag_events.parquet")).filter(pl.col("sym") == "BTC")
    rule = (pl.col("btc_ath") >= -0.507) & (pl.col("rally30") <= 0.347) & pl.col("btc_ath").is_not_nan() & pl.col("rally30").is_not_nan()
    sp = [dict(src="SP", side=1, t=r["t_fill"], tx=r["x_TR"], u=r["stop_pct"] * r["r_TR"], stop=r["stop_pct"]) for r in SZ.take(d.filter(rule), 1)]
    b = pl.read_parquet(os.path.join(R3, "scenario_lab", "trades_engine_v2.parquet")).filter(
        (pl.col("leg") == "B") & (pl.col("x") == "X1") & (pl.col("sym") == "BTC"))
    brk = [dict(src="BRK", side=1, t=r["t"], tx=r["tx"], u=r["stop_pct"] * r["r"], stop=r["stop_pct"]) for r in b.iter_rows(named=True)]
    return [x for x in sp + brk if in_span(x["t"])]


def shorts(gctx) -> dict[bool, list[dict]]:
    """RF · BS 1단만, 시나리오마다 따로(K=1). gated = 하락 장세(v5)만."""
    out = {False: [], True: []}
    for wkey, (lo, hi) in (("A", Z3v3.TESTS["A2"][1:]), ("B", Z3v3.TESTS["B"][1:])):
        lo = Z3v3.TRAIN[0] if wkey == "A" else lo           # A = 2022-01-01 ~ 2025-09-11 전체
        f = Z3.features("BTC", wkey, gctx)
        sc = Z4.grid4(f, None)
        n = len(sc["g"])
        rg = Z5.regime(f, sc["g"])
        for k in ("RF", "BS"):
            for gated in (False, True):
                q = {x: np.zeros(n, bool) for x in Z4.NAMES}
                q[k] = sc["geo_ok"][k] & (sc["avail"][k] >= Z3.MIN_TERMS) & ((rg == -1) if gated else True)
                ch = Z4.choose4(sc, q, {x: np.zeros(n) for x in Z4.NAMES}, np.ones(n, bool), np.ones(n, bool))
                m = f["m1"]
                g = sc["g"]
                gmin = np.searchsorted(m["t"], g, side="left").astype(np.int64)
                gmin[gmin >= len(m["t"])] = -1
                none = np.zeros(n, bool)
                tr, _ = ZB.simulate_m(m["t"], m["o"], m["h"], m["l"], m["c"], gmin, g, (g % ZB.H) == 0, sc["px"], ch["sig"], ch["mode"], ch["S0"],
                                      ch["zn"], ch["zf"], ch["t1"], ch["p1"], ch["p2"], ch["p3"], ch["life"], none, none, sc["a1"], sc["a4"],
                                      sc["trl"], sc["trs"], lo, hi, Z3.TAKER, Z3.MAKER, Z3.THROUGH, Z3.BREAK_WAIT_H * ZB.H,
                                      Z3.LEG_LIFE_H * ZB.H, ZB.Z2.LADDER_LIFE_H * ZB.H, Z3.MAX_HOLD_D * ZB.DAY, Z3.SB_ATR1, Z3.LEG3_ATR1,
                                      Z3.LEG3_ROOM_ATR1, Z3.RISK_MIN_ATR1, ZB.Z2.APPROACH_FADE_ATR4, ZB.Z2.DUP_ATR1, 1,
                                      np.array([1.0, 0.0, 0.0]), 5.0, MMR)
                for row in tr:
                    e, s0 = row[6], row[7]
                    out[gated].append(dict(src=k, side=-1, t=int(row[0]), tx=int(row[1]), u=float(row[2]), stop=abs(e - s0) / e))
    return out


def run(trs: list[dict], lev: float, mg: float, fa, fv) -> dict:
    ev = sorted([(x["t"], 1, i) for i, x in enumerate(trs)] + [(x["tx"], 0 if x["tx"] > x["t"] else 2, i) for i, x in enumerate(trs)])
    eq, peak, mdd = 1.0, 1.0, 0.0
    busy, pos, out, year_eq = {}, {}, [], {}
    for t_, kind, i in ev:
        x = trs[i]
        if kind == 1:
            if busy.get(x["src"], -1) > x["t"] or x["stop"] >= 1.0 / lev - MMR:
                continue
            margin = min(mg * eq, eq - sum(v for v in pos.values()))
            if margin <= 0:
                continue
            pos[i] = margin
            busy[x["src"]] = x["tx"]
            continue
        if i not in pos:
            continue
        margin = pos.pop(i)
        notl = margin * lev
        m = (fa > x["t"]) & (fa <= x["tx"])
        fund = x["side"] * float(np.nansum(fv[m]))
        p = notl * (x["u"] - fund)
        out.append(dict(src=x["src"], year=int(np.datetime64(int(t_), "us").astype("datetime64[Y]").astype(int) + 1970),
                        acct=p / eq, fund=-notl * fund / eq, u=x["u"]))
        eq = max(eq + p, 1e-9)
        peak = max(peak, eq)
        mdd = max(mdd, 1.0 - eq / peak)
        year_eq[out[-1]["year"]] = eq
    return dict(eq=eq, mdd=mdd, trades=pl.DataFrame(out), year_eq=year_eq)


def yearly(o: dict) -> str:
    prev, cells = 1.0, []
    for y in sorted(o["year_eq"]):
        cells.append(f"{y} {100 * (o['year_eq'][y] / prev - 1):+.0f}%")
        prev = o["year_eq"][y]
    return " · ".join(cells)


def main() -> None:
    gctx = V.global_context()
    fa, fv = ZB.Z3.Z.load_series("BTC", "funding_1m", "funding_rate_e8", "funding_time")
    fa, fv = np.asarray(fa, np.int64), np.asarray(fv, float)
    L = longs()
    S = shorts(gctx)
    print("\n=== 시나리오별 BTC 거래(가격 손익률, 수수료 포함 · 펀딩 전) ===")
    allx = pl.DataFrame(L + S[False] + [dict(x, src=x["src"] + "·하락만") for x in S[True]])
    allx = allx.with_columns(year=pl.from_epoch(pl.col("t"), time_unit="us").dt.year())
    for src in ("SP", "BRK", "RF", "BS", "RF·하락만", "BS·하락만"):
        x = allx.filter(pl.col("src") == src)
        nm = NAME.get(src.split("·")[0], src) + (" (하락 장세만)" if "하락만" in src else "")
        yr = x.group_by("year").agg(pl.len().alias("n"), (100 * pl.col("u").mean()).alias("a")).sort("year").rows()
        print(f"  {nm}: {x.height}건 · 승률 {float((x['u'] > 0).mean()):.0%} · 거래당 {100 * x['u'].mean():+.2f}% · 손절폭 중앙 {100 * x['stop'].median():.2f}% · "
              + " · ".join(f"{y} {n}건 {a:+.2f}%" for y, n, a in yr))
    sets = {"① 롱 둘": L, "② 롱 둘 + 숏 둘(언제나)": L + S[False], "③ 롱 둘 + 숏 둘(하락 장세만)": L + S[True]}
    print("\n=== 한 계좌 · 전 기간 수익(최대 낙폭) — 2022-01~2025-09 + 2026-05~10, 펀딩 포함 ===")
    print("  묶음 · 배율 | 증거금 10 % | 20 % | 30 % | 40 %")
    res = {}
    for (sn, trs), lev in itertools.product(sets.items(), (3.0, 5.0, 10.0)):
        cells = []
        for mg in (0.1, 0.2, 0.3, 0.4):
            o = run(trs, lev, mg, fa, fv)
            res[(sn, lev, mg)] = o
            cells.append(f"{100 * (o['eq'] - 1):+,.0f}% ({100 * o['mdd']:.0f}%)")
        print(f"  {sn} · {lev:.0f}배 | " + " | ".join(cells))
    print("\n=== 연도별 · 시나리오별 기여(5배 · 증거금 20 %, 계좌 %p 합) ===")
    for sn in sets:
        o = res[(sn, 5.0, 0.2)]
        t = o["trades"]
        print(f"  {sn}: {t.height}건 · 수익 {100 * (o['eq'] - 1):+,.0f}% · 낙폭 {100 * o['mdd']:.0f}% · 펀딩 {100 * t['fund'].sum():+.0f}%p · {yearly(o)}")
        c = t.group_by(["src", "year"]).agg(pl.len().alias("n"), (100 * pl.col("acct").sum()).alias("a")).sort(["src", "year"])
        for src in ("SP", "BRK", "RF", "BS"):
            rows = c.filter(pl.col("src") == src).rows()
            if rows:
                print(f"      {NAME[src]}: " + " · ".join(f"{y} {n}건 {a:+.1f}%p" for _, y, n, a in rows))
    pl.DataFrame([dict(set=k[0], lev=k[1], margin=k[2], ret=v["eq"] - 1, mdd=v["mdd"], years=yearly(v)) for k, v in res.items()]).write_parquet(
        os.path.join(R3, "zone3", "btc_all_scen_grid.parquet"))


if __name__ == "__main__":
    main()
