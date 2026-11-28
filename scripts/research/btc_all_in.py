"""BTC 한 계좌에 전부 — 지지 눌림 롱 · 돌파 롱 · 저항 숏 · 이탈 숏 · 돌파 숏(돌파 롱 거울) (정민님 2026-10-29 "따로 보지 말고 한번에 넣어서").
사전 등록 = pipeline/results/session_20261028_zone3_presplit_engine.md §34. 나머지 네 시나리오 · 계좌 계산 = btc_all_scen.py(§33) 그대로.

  돌파 숏 = scenario_lab.sim42 다리 B · X1 거울: 12봉 4H 상자 아래 − 0.1 ATR4H 역지정 숏 3일(위 + 0.1 ATR4H 먼저면 취소), 손절 상자 중간,
  +1R 본절, 확정 4H 스윙 고점 + 0.1 ATR4H 추적(내리기만), 본절 뒤 스윙 고점이 낮아질 때 0.5배 불타기 2회, 30일, 비용 0.2 % · 0.12 %.

Usage (repo root):  python/.venv/Scripts/python.exe -X utf8 scripts/research/btc_all_in.py
"""
from __future__ import annotations

import itertools
import os
import sys

import numpy as np
import polars as pl
from numba import njit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import btc_all_scen as A  # noqa: E402
import scenario_lab as L  # noqa: E402

E, US = L.E, A.US
MIN, DAY = 60 * 10**6, 86400 * 10**6
LOADS = (("2022-01-01", "2025-09-11"), ("2026-05-15", "2026-10-28"))
NAME = dict(A.NAME, BRKS="돌파 숏")


@njit(cache=True)
def arm_breakdown(mh, ml, j, up, dn, arm_end):
    """arm_breakout 거울. 반환 (분, 상태 1 숏 체결 · 0 만료 · −1 위가 먼저/같은 분 양쪽 = 취소)."""
    for k in range(j, arm_end):
        u = mh[k] >= up
        d = ml[k] <= dn
        if u:
            return k, -1
        if d:
            return k, 1
    return arm_end - 1, 0


@njit(cache=True)
def exit_short(mh, ml, mc, k, e, stop, end, sh4, at4, add_w, max_add, c_loss, c_win):
    """scenario_lab.exit_long_acc(가속 없음 = X1) 거울. 반환 (R, 마지막 인덱스)."""
    risk = stop - e
    rr = risk / e
    if mh[k] >= stop:
        return (-rr - c_loss) / rr, k
    lim = min(k + 30 * 1440, end)
    sl = stop
    hit1 = False
    px = np.zeros(4)
    n_add = 0
    ref = sh4[k]
    for q in range(k + 1, lim):
        if mh[q] >= sl:
            g = (e - sl) / e - (c_loss if sl > e else c_win)
            for z in range(n_add):
                g += add_w * ((px[z] - sl) / px[z] - 0.002)
            return g / rr, q
        if not hit1 and ml[q] <= e - risk:
            hit1 = True
            sl = min(sl, e)
        if hit1:
            ns = sh4[q] + 0.1 * at4[q]
            if ns < sl and ns > mc[q]:
                sl = ns
            if n_add < max_add and sh4[q] < ref and sh4[q] < e:
                ref = sh4[q]
                px[n_add] = mc[q]
                n_add += 1
    x = mc[lim - 1]
    g = (e - x) / e - c_win
    for z in range(n_add):
        g += add_w * ((px[z] - x) / px[z] - 0.002)
    return g / rr, lim - 1


def swing_high4(m1: pl.DataFrame) -> np.ndarray:
    """minute_context 의 4H 스윙 저점 거울 — 직전 확정 4H 스윙 고점(좌우 4봉), 없으면 +inf."""
    t = m1["t"].to_numpy()
    b = L.bars(m1, 240)
    h, ct = b["h"], b["ct"]
    av, val = [], []
    for i in range(4, len(h) - 4):
        if h[i] == h[i - 4:i + 5].max() and h[i] > h[i - 4:i].max():
            av.append(ct[i + 4])
            val.append(h[i])
    av, val = np.array(av, np.int64), np.array(val)
    q = np.searchsorted(av, t, side="right") - 1
    return np.where(q >= 0, val[np.clip(q, 0, None)], np.inf)


def breakdown_shorts() -> list[dict]:
    out = []
    keep = (E.START, E.END, E.WARMUP_DAYS)
    for st, en in LOADS:
        E.START, E.END, E.WARMUP_DAYS = st, en, 130
        m1 = E.load_1m("BTC")
        mt = m1["t"].to_numpy()
        mh, ml, mc = (m1[x].to_numpy() for x in ("h", "l", "c"))
        cx = L.minute_context(m1)
        sh4 = swing_high4(m1)
        t1 = L.trend_states_from(m1)[L.TR_NAMES[0]]
        ct, o4, h4, l4, c4 = L._bars_ohlc(m1, 240)
        pcl = np.concatenate([[c4[0]], c4[:-1]])
        atr = L._wilder(np.maximum(h4 - l4, np.maximum(abs(h4 - pcl), abs(l4 - pcl))), 14)
        hh = pl.Series(h4).rolling_max(12).to_numpy()
        ll = pl.Series(l4).rolling_min(12).to_numpy()
        lo, hi = US(st), US(en)
        busy = 0
        for i in range(13, len(ct)):
            if not (lo <= ct[i] < hi) or not (atr[i] > 0) or ct[i] < busy:
                continue
            a4 = float(atr[i])
            j = int(np.searchsorted(mt, ct[i]))
            if j >= len(mt) - 2:
                continue
            H, Lo = float(hh[i]), float(ll[i])
            dn = Lo - 0.1 * a4
            k, stt = arm_breakdown(mh, ml, j, H + 0.1 * a4, dn, min(j + 3 * 1440, len(mt)))
            if stt != 1:
                busy = int(mt[k]) + MIN
                continue
            stop = (H + Lo) / 2
            g, xi = exit_short(mh, ml, mc, k, dn, stop, len(mt), sh4, cx["at4"], 0.5, 2, 0.002, 0.0012)
            busy = int(mt[xi]) + MIN
            sp = (stop - dn) / dn
            out.append(dict(src="BRKS", side=-1, t=int(mt[k]), tx=max(int(mt[xi]), int(mt[k]) + 1), u=sp * g, stop=sp,
                            down=L.state_at(t1, int(ct[i])) == -1))
        print(f"  돌파 숏 {st}~{en}: 누적 {len(out)}건", flush=True)
    E.START, E.END, E.WARMUP_DAYS = keep
    return out


def main() -> None:
    gctx = A.V.global_context()
    fa, fv = A.Z3.Z.load_series("BTC", "funding_1m", "funding_rate_e8", "funding_time")
    fa, fv = np.asarray(fa, np.int64), np.asarray(fv, float)
    lg = A.longs()
    zs = A.shorts(gctx)
    bs = breakdown_shorts()
    strip = lambda xs: [{k: v for k, v in x.items() if k != "down"} for x in xs]  # noqa: E731
    sets = {"① 전부 · 숏 언제나": lg + zs[False] + strip(bs),
            "② 전부 · 숏은 하락 장세만": lg + zs[True] + strip([x for x in bs if x["down"]]),
            "③ 롱 둘 + 돌파 숏": lg + strip(bs)}
    b = pl.DataFrame(strip(bs))
    print(f"\n돌파 숏 {b.height}건 · 하락 장세 {sum(x['down'] for x in bs)}건 · 손절폭 중앙 {100 * b['stop'].median():.2f}%")
    print("\n=== BTC 한 계좌 전 기간 수익(최대 낙폭) — 2022-01~2025-09 + 2026-05~10, 펀딩 포함 ===")
    print("  묶음 · 배율 | 증거금 10 % | 20 % | 30 % | 40 %")
    res = {}
    for (sn, trs), lev in itertools.product(sets.items(), (3.0, 5.0, 10.0)):
        cells = []
        for mg in (0.1, 0.2, 0.3, 0.4):
            o = A.run(trs, lev, mg, fa, fv)
            res[(sn, lev, mg)] = o
            cells.append(f"{100 * (o['eq'] - 1):+,.0f}% ({100 * o['mdd']:.0f}%)")
        print(f"  {sn} · {lev:.0f}배 | " + " | ".join(cells), flush=True)
    print("\n=== 연도별(5배 · 증거금 20 %) ===")
    for sn in sets:
        o = res[(sn, 5.0, 0.2)]
        t = o["trades"]
        print(f"  {sn}: {t.height}건 · 승률 {float((t['acct'] > 0).mean()):.0%} · 수익 {100 * (o['eq'] - 1):+,.0f}% · 낙폭 {100 * o['mdd']:.0f}% · 펀딩 {100 * t['fund'].sum():+.0f}%p · {A.yearly(o)}")
        c = t.group_by(["src", "year"]).agg(pl.len().alias("n"), (100 * pl.col("acct").sum()).alias("a")).sort(["src", "year"])
        for src in ("SP", "BRK", "RF", "BS", "BRKS"):
            rows = c.filter(pl.col("src") == src).rows()
            if rows:
                print(f"      {NAME[src]}: " + " · ".join(f"{y} {n}건 {a:+.1f}%p" for _, y, n, a in rows))
    pl.DataFrame([dict(set=k[0], lev=k[1], margin=k[2], ret=v["eq"] - 1, mdd=v["mdd"], years=A.yearly(v)) for k, v in res.items()]).write_parquet(
        os.path.join(A.R3, "zone3", "btc_all_in_grid.parquet"))


if __name__ == "__main__":
    main()
