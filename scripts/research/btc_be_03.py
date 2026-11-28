"""본절 자리 = 진입가 + 0.3 % (정민님 2026-10-29). 사전 등록 = pipeline/results/session_20261028_zone3_presplit_engine.md §39.
커널 = btc_be_fee 정정 본절 커널 복사본에서 본절 가격만 × 1.003(지지 눌림은 본절 시점 +1R · +2R 두 벌). 사건 생성 · 계좌는 btc_be_fee 그대로.

Usage (repo root):  python/.venv/Scripts/python.exe -X utf8 scripts/research/btc_be_03.py
"""
from __future__ import annotations

import os
import sys

import numpy as np
import polars as pl
from numba import njit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import btc_be_fee as BF  # noqa: E402

A, H, S = BF.A, BF.H, BF.S


@njit(cache=True)
def exit_long_acc_b03(mh, ml, mc, k, e, stop, end, sw4, sw1, at4, at1, add_w, max_add, acc_r, c_loss, c_win):
    """scenario_lab.exit_long_acc 복사 — 본절 손절만 진입가 → 진입가 × (1 + c_loss)(수수료 빼고 0, 정민님 10-29)."""
    risk = e - stop; rr = risk / e
    if ml[k] <= stop:
        return (-rr - c_loss) / rr, k
    lim = min(k + 30 * 1440, end)
    sl = stop; hit1 = False; px = np.zeros(4); n_add = 0; ref = sw4[k]; fast = False
    for q in range(k + 1, lim):
        if ml[q] <= sl:
            g = (sl - e) / e - (c_loss if sl < e else c_win)
            for z in range(n_add):
                g += add_w * ((sl - px[z]) / px[z] - 0.002)
            return g / rr, q
        if not hit1 and mh[q] >= e + risk:
            hit1 = True; sl = max(sl, e * 1.003)   # 본절 = 진입가 + 0.3 %(§39)
        if acc_r > 0 and not fast and mh[q] >= e + acc_r * risk:
            fast = True
        if hit1:
            ns = (sw1[q] - 0.1 * at1[q]) if fast else (sw4[q] - 0.1 * at4[q])
            if ns > sl and ns < mc[q]:
                sl = ns
            if n_add < max_add and sw4[q] > ref and sw4[q] > e:
                ref = sw4[q]; px[n_add] = mc[q]; n_add += 1
    x = mc[lim - 1]; g = (x - e) / e - c_win
    for z in range(n_add):
        g += add_w * ((x - px[z]) / px[z] - 0.002)
    return g / rr, lim - 1




@njit(cache=True)
def ladder_t_b03_1r(o, h, l, c, t, j0, p, w, reclaim, sweep_px, s, kind, m_r, tgt, life, away, hold, through, maker, taker, min15,
           c4, sw4, a4):
    """One support ladder from minute j0. p/w: up to 3 rung prices (descending) and risk shares (sum 1); reclaim: the 3rd
    rung is a market buy after a sweep below sweep_px and a 15m close back above p[1]. kind 0 = +m_r R of the budget
    (limit), 1 = fixed target tgt (limit), 2 = time exit after `hold` minutes from the first fill. Stop first.
    Returns R of the 1R budget (costs included) or NaN when nothing filled."""
    n = len(o)
    q = np.zeros(3)
    act = np.ones(3, np.bool_)
    for k in range(3):
        if not (w[k] > 0) or not (p[k] > s):
            act[k] = False
    if reclaim:
        act[2] = False
    swept = False
    pend = False
    used = reclaim and w[2] > 0
    filled = False
    j_first = -1
    pnl = 0.0          # realized money in R units
    Q = 0.0
    PQ = 0.0           # sum of qty * price
    hh = 0.0
    be = False
    q4 = 0
    while q4 < len(c4) and c4[q4] <= t[j0]:
        q4 += 1
    end = min(n, j0 + life)
    for j in range(j0, n):
        if not filled and (j >= end or h[j] >= away):
            return np.nan, -1, -1
        if j >= end:
            act[0] = act[1] = act[2] = False
            pend = False
            used = False
        # pending reclaim rung: market at this minute's open
        if pend:
            pend = False
            e = o[j]
            if e > s:
                qq = w[2] / (e - s)
                Q += qq
                PQ += qq * e
                pnl -= taker * abs(e) * qq
                if not filled:
                    filled = True
                    j_first = j
        for k in range(3):
            if act[k] and l[j] <= p[k] * (1 - through):
                qq = w[k] / (p[k] - s)
                Q += qq
                PQ += qq * p[k]
                pnl -= maker * abs(p[k]) * qq
                act[k] = False
                if not filled:
                    filled = True
                    j_first = j
        if used and not swept and l[j] <= sweep_px:
            swept = True
        if used and swept and (t[j] + 60_000_000) % min15 == 0 and c[j] > p[1]:
            pend = True
            used = False
        if not filled:
            continue
        if l[j] <= s:
            x = min(s, o[j]) if j > j_first else s
            return (pnl + Q * x - PQ - taker * abs(x) * Q), j_first, j
        if kind >= 3:
            if h[j] > hh:
                hh = h[j]
            if not be and Q > 0 and pnl + Q * h[j] - PQ >= 1.0:
                be = True
                avg = PQ / Q * 1.003   # 본절 = 평단 + 0.3 %(§39)   # 본절 = 수수료 빼고 0(정민님 10-29), 원본은 평단 그대로
                if avg > s:
                    s = avg
            while q4 < len(c4) and c4[q4] <= t[j] + 60_000_000:      # a 4H bar closed at the end of this minute
                if be:
                    x4 = sw4[q4] if kind == 3 else hh - 3.0 * a4[q4]
                    if x4 == x4 and x4 > s and x4 < c[j]:
                        s = x4
                q4 += 1
            if j - j_first >= 30 * 1440:
                x = c[j]
                return (pnl + Q * x - PQ - taker * abs(x) * Q), j_first, j
            continue
        if kind == 2:
            if j - j_first >= hold:
                x = c[j]
                return (pnl + Q * x - PQ - taker * abs(x) * Q), j_first, j
            continue
        X = (m_r - pnl + PQ) / Q if kind == 0 else tgt
        if X > 0 and j > j_first and h[j] >= X * (1 + through):   # no target in the first fill's minute (order unknown)
            return (pnl + Q * X - PQ - maker * abs(X) * Q), j_first, j
        if j - j_first >= 7 * 1440:
            x = c[j]
            return (pnl + Q * x - PQ - taker * abs(x) * Q), j_first, j
    if filled:
        x = c[n - 1]
        return (pnl + Q * x - PQ - taker * abs(x) * Q), j_first, n - 1
    return np.nan, -1, -1


@njit(cache=True)
def ladder_t_b03_2r(o, h, l, c, t, j0, p, w, reclaim, sweep_px, s, kind, m_r, tgt, life, away, hold, through, maker, taker, min15,
           c4, sw4, a4):
    """One support ladder from minute j0. p/w: up to 3 rung prices (descending) and risk shares (sum 1); reclaim: the 3rd
    rung is a market buy after a sweep below sweep_px and a 15m close back above p[1]. kind 0 = +m_r R of the budget
    (limit), 1 = fixed target tgt (limit), 2 = time exit after `hold` minutes from the first fill. Stop first.
    Returns R of the 1R budget (costs included) or NaN when nothing filled."""
    n = len(o)
    q = np.zeros(3)
    act = np.ones(3, np.bool_)
    for k in range(3):
        if not (w[k] > 0) or not (p[k] > s):
            act[k] = False
    if reclaim:
        act[2] = False
    swept = False
    pend = False
    used = reclaim and w[2] > 0
    filled = False
    j_first = -1
    pnl = 0.0          # realized money in R units
    Q = 0.0
    PQ = 0.0           # sum of qty * price
    hh = 0.0
    be = False
    q4 = 0
    while q4 < len(c4) and c4[q4] <= t[j0]:
        q4 += 1
    end = min(n, j0 + life)
    for j in range(j0, n):
        if not filled and (j >= end or h[j] >= away):
            return np.nan, -1, -1
        if j >= end:
            act[0] = act[1] = act[2] = False
            pend = False
            used = False
        # pending reclaim rung: market at this minute's open
        if pend:
            pend = False
            e = o[j]
            if e > s:
                qq = w[2] / (e - s)
                Q += qq
                PQ += qq * e
                pnl -= taker * abs(e) * qq
                if not filled:
                    filled = True
                    j_first = j
        for k in range(3):
            if act[k] and l[j] <= p[k] * (1 - through):
                qq = w[k] / (p[k] - s)
                Q += qq
                PQ += qq * p[k]
                pnl -= maker * abs(p[k]) * qq
                act[k] = False
                if not filled:
                    filled = True
                    j_first = j
        if used and not swept and l[j] <= sweep_px:
            swept = True
        if used and swept and (t[j] + 60_000_000) % min15 == 0 and c[j] > p[1]:
            pend = True
            used = False
        if not filled:
            continue
        if l[j] <= s:
            x = min(s, o[j]) if j > j_first else s
            return (pnl + Q * x - PQ - taker * abs(x) * Q), j_first, j
        if kind >= 3:
            if h[j] > hh:
                hh = h[j]
            if not be and Q > 0 and pnl + Q * h[j] - PQ >= 2.0:
                be = True
                avg = PQ / Q * 1.003   # 본절 = 평단 + 0.3 %(§39)   # 본절 = 수수료 빼고 0(정민님 10-29), 원본은 평단 그대로
                if avg > s:
                    s = avg
            while q4 < len(c4) and c4[q4] <= t[j] + 60_000_000:      # a 4H bar closed at the end of this minute
                if be:
                    x4 = sw4[q4] if kind == 3 else hh - 3.0 * a4[q4]
                    if x4 == x4 and x4 > s and x4 < c[j]:
                        s = x4
                q4 += 1
            if j - j_first >= 30 * 1440:
                x = c[j]
                return (pnl + Q * x - PQ - taker * abs(x) * Q), j_first, j
            continue
        if kind == 2:
            if j - j_first >= hold:
                x = c[j]
                return (pnl + Q * x - PQ - taker * abs(x) * Q), j_first, j
            continue
        X = (m_r - pnl + PQ) / Q if kind == 0 else tgt
        if X > 0 and j > j_first and h[j] >= X * (1 + through):   # no target in the first fill's minute (order unknown)
            return (pnl + Q * X - PQ - maker * abs(X) * Q), j_first, j
        if j - j_first >= 7 * 1440:
            x = c[j]
            return (pnl + Q * x - PQ - taker * abs(x) * Q), j_first, j
    if filled:
        x = c[n - 1]
        return (pnl + Q * x - PQ - taker * abs(x) * Q), j_first, n - 1
    return np.nan, -1, -1


def main() -> None:
    gctx = S.V.global_context()
    sp1, sp2, bk = BF.sp_events(gctx, ladder_t_b03_1r), BF.sp_events(gctx, ladder_t_b03_2r), BF.brk_trades(exit_long_acc_b03)
    fa, fv = H.Z.load_series("BTC", "funding_1m", "funding_rate_e8", "funding_time")
    fa, fv = np.asarray(fa, np.int64), np.asarray(fv, float)
    sh = pl.read_parquet(os.path.join(A.R3, "zone3", "btc_short_hunt_trades.parquet")).filter((pl.col("fam") == "T20") & pl.col("bear"))
    shorts = [dict(src="T20", side=-1, t=r["t"], tx=r["tx"], u=r["u"], stop=r["stop"]) for r in sh.to_dicts()]
    for tag, sp in (("지지 +1R", sp1), ("지지 +2R", sp2)):
        lg = BF.longs_from(sp, bk)
        cells = []
        for src, nm in (("SP", "지지 눌림"), ("BRK", "돌파(+1R)")):
            r = np.array([x["R"] for x in lg if x["src"] == src])
            cells.append(f"{nm} {len(r)}건 손절 {(r <= -0.9).mean():.0%} · 본절 {((r > -0.9) & (r <= 0.25)).mean():.0%} · 이익 {(r > 0.25).mean():.0%} · 합계 {r.sum():+.0f}R")
        o = A.run([{k: v for k, v in x.items() if k != "R"} for x in lg] + shorts, 5.0, 0.2, fa, fv)
        print(f"본절 진입가 + 0.3 % · {tag} · 돌파 +1R: 전체 {100 * (o['eq'] - 1):+,.0f}% · 낙폭 {100 * o['mdd']:.0f}% · {A.yearly(o)}")
        print("    " + " | ".join(cells), flush=True)


if __name__ == "__main__":
    main()
