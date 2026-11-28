"""ZONE3 — 돌파 전 선진입 3분할 · BTC 기준 쌍 (정민님 2026-10-28). Offline backtest; the shadow wrapper reuses `run_symbol`.

Pre-registered rules (fixed before any result): pipeline/results/session_20261028_zone3_presplit_engine.md §1~§6.
  zones   1H/4H/1D/1W swing S/R · 30/90-day volume profile (POC·VA·shelves) · day/week/month high-low · unfilled
          1H/4H/1D FVG edges (zone_v2 producers, usable from their formation close) → merged within 0.5 ATR4H,
          strength = TF-weighted count, major ≥ 3
  trend   Dow structure (last two confirmed swing highs and lows) on 1H/4H/1D; dir = 4H with 1D not against
  score   11 terms in {-1,0,+1}, equal weight (1/N prior); leg 1 when B ≥ 3 with ≥ 7 terms available
  legs    1: before the breakout at the 1H close · 2: limit at the broken edge (pullback) · 3: limit 0.25 ATR1H
          beyond the near edge (shake-out); R/3 each; common stop tightened to the zone after the breakout
  manage  breakeven at +1R, then confirmed 4H swing ∓ 0.1 ATR4H trail · 1/3 limit at the next major zone · 30 days
  pairs   BTC trades its own dir; of ETH/SOL/XRP the strongest 7-day RS vs BTC may trade BTC's direction, the
          weakest the opposite one, the middle none; an alt also needs its own dir to agree
Point in time: everything at an hour uses bars closed at or before that hour's close; entries at the next 1m open.

Usage (repo root):  python/.venv/Scripts/python.exe -X utf8 scripts/research/zone3.py
"""
from __future__ import annotations

import math
import os
import sys
import time

os.environ["EDGE_START"] = "2022-01-01"  # edge_scan reads these at import; every load below sets E.START/E.END itself
os.environ["EDGE_END"] = "2025-09-11"

import numpy as np
import polars as pl
from numba import njit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E  # noqa: E402
import zone_signal_study as Z  # noqa: E402
import zone_v2 as V  # noqa: E402

OUT = os.path.join(E.ROOT, "data", "research_v3", "zone3")
SYMS = ("BTC", "ETH", "SOL", "XRP")
ALTS = ("ETH", "SOL", "XRP")
WINDOWS = {"A": ("2022-01-01", "2025-09-11"), "B": ("2026-05-15", "2026-10-27")}  # B08-01 · VAL-V3-01 excluded
WARMUP_DAYS = 120  # VP90 + D1 swings before the first evaluated hour
H, DAY, MIN = 3_600_000_000, 86_400_000_000, 60_000_000

# §1 zones
LEVEL_W = {"vp30": 2, "vp90": 3, "vp_shelf": 2, "piv_1h": 1, "piv_4h": 2, "piv_d1": 3, "piv_w1": 4,
           "per_d": 2, "per_w": 3, "per_m": 4, "fvg_1h": 1, "fvg_4h": 2, "fvg_1d": 3}  # unverified initial (higher TF heavier)
MERGE_ATR4 = 0.5        # v4 merge width
MAJOR = 3.0             # unverified initial
SCAN_ATR4 = 8.0         # levels farther than this are not clustered (only the nearest and next zones are used)
LIFE_MAX_US = 366 * DAY
# §3 score
B_ENTRY, MIN_TERMS, B_REJECT = 3, 7, -2   # unverified initial
DVOL_CHG = 0.03                          # unverified initial
THICK = 8.0                              # unverified initial
# §4 geometry
NEAR_ATR4 = 2.0           # zone at most this far ahead  # unverified initial
I_PAD_ATR1 = 0.25         # stop beyond the structural low (10-13 rule 0.1~0.25)
RISK_MIN_ATR1, RISK_MAX_ATR4 = 0.5, 3.0
BREAK_WAIT_H = 48         # unverified initial
SB_ATR1, LEG3_ATR1, LEG3_ROOM_ATR1 = 0.75, 0.25, 0.25   # unverified initial
LEG_LIFE_H = 72           # unverified initial
TRAIL_ATR4 = 0.1
MAX_HOLD_D = 30
# §5 pairs
RS_HOURS = 168            # unverified initial
# §6 costs
TAKER = E.TAKER + Z.SLIP  # market / stop side
MAKER = E.MAKER           # resting limit side
THROUGH = E.THROUGH


# ----------------------------------------------------------------------------- structure
def struct_state(p: dict, sw: tuple, ts: np.ndarray) -> np.ndarray:
    """+1 HH·HL, -1 LH·LL, 0 otherwise — last two confirmed swing highs and lows at each time."""
    lo_i, lo_t, hi_i, hi_t = sw
    ql = np.searchsorted(lo_t, ts, side="right") - 1
    qh = np.searchsorted(hi_t, ts, side="right") - 1
    out = np.zeros(len(ts))
    ok = (ql >= 1) & (qh >= 1)
    a, b = lo_i[np.maximum(ql - 1, 0)], lo_i[np.maximum(ql, 0)]
    c_, d_ = hi_i[np.maximum(qh - 1, 0)], hi_i[np.maximum(qh, 0)]
    hl, hh = p["l"][b] > p["l"][a], p["h"][d_] > p["h"][c_]
    ll, lh = p["l"][b] < p["l"][a], p["h"][d_] < p["h"][c_]
    out[ok & hh & hl] = 1.0
    out[ok & lh & ll] = -1.0
    return out


def cvd_swing_term(p: dict, sw: tuple, ts: np.ndarray, side: int) -> tuple[np.ndarray, np.ndarray]:
    """Term 4: long — last two confirmed swing highs: price HH with CVD higher +1, lower -1 (bearish divergence);
    short mirrored on swing lows. Returns (term, available)."""
    lo_i, lo_t, hi_i, hi_t = sw
    idx, tt, px = (hi_i, hi_t, p["h"]) if side == 1 else (lo_i, lo_t, p["l"])
    q = np.searchsorted(tt, ts, side="right") - 1
    ok = q >= 1
    a, b = idx[np.maximum(q - 1, 0)], idx[np.maximum(q, 0)]
    new_ext = side * (px[b] - px[a]) > 0
    flow = side * (p["cvd"][b] - p["cvd"][a])
    term = np.where(ok & new_ext, np.where(flow > 0, 1.0, -1.0), 0.0)
    return term, ok


def last_swing_px(p: dict, sw: tuple, ts: np.ndarray, side: int) -> np.ndarray:
    """Latest confirmed 1H swing low (long) / high (short) price — the structural invalidation I."""
    lo_i, lo_t, hi_i, hi_t = sw
    idx, tt, px = (lo_i, lo_t, p["l"]) if side == 1 else (hi_i, hi_t, p["h"])
    q = np.searchsorted(tt, ts, side="right") - 1
    return np.where(q >= 0, px[idx[np.maximum(q, 0)]], np.nan)


def trail_line(p4: dict, sw4: tuple, ts: np.ndarray, side: int) -> np.ndarray:
    lo_i, lo_t, hi_i, hi_t = sw4
    idx, tt, px = (lo_i, lo_t, p4["l"]) if side == 1 else (hi_i, hi_t, p4["h"])
    q = np.searchsorted(tt, ts, side="right") - 1
    a4 = E.asof(ts, p4["close_t"], p4["atr"])
    return np.where(q >= 0, px[idx[np.maximum(q, 0)]] - side * TRAIL_ATR4 * a4, np.nan)


# ----------------------------------------------------------------------------- zones (numba)
@njit(cache=True)
def zones_at(ts, px, atr4, lv_from, lv_until, lv_px, lv_w, win_us, merge_k, major, scan_k, bounded=False):
    """Per hour: nearest major zone above (lo, hi, w) and the next major above it (lo); nearest below (lo, hi, w)
    and the next below it (hi). Levels are active when from <= T < until (sorted by from)."""
    n, m = len(ts), len(lv_from)
    out = np.full((n, 8), np.nan)
    bp, bw = np.empty(m), np.empty(m)
    start, end = 0, 0
    for k in range(n):
        T, a, p = ts[k], atr4[k], px[k]
        while end < m and lv_from[end] <= T:
            end += 1
        while start < end and lv_from[start] < T - win_us:
            start += 1
        if not (a > 0):
            continue
        cnt = 0
        for j in range(start, end):
            if lv_until[j] > T and abs(lv_px[j] - p) <= scan_k * a:
                bp[cnt] = lv_px[j]
                bw[cnt] = lv_w[j]
                cnt += 1
        if cnt == 0:
            continue
        order = np.argsort(bp[:cnt])
        clo, chi, cw = np.empty(cnt), np.empty(cnt), np.empty(cnt)
        nc = 0
        for r in range(cnt):
            x, w = bp[order[r]], bw[order[r]]
            if nc > 0 and x - (clo[nc - 1] if bounded else chi[nc - 1]) <= merge_k * a:   # v2: width <= merge_k ATR4H
                chi[nc - 1] = x
                cw[nc - 1] += w
            else:
                clo[nc], chi[nc], cw[nc] = x, x, w
                nc += 1
        # above: clusters entirely above price
        first = -1
        for r in range(nc):
            if clo[r] > p and cw[r] >= major:
                if first < 0:
                    first = r
                    out[k, 0], out[k, 1], out[k, 2] = clo[r], chi[r], cw[r]
                else:
                    out[k, 3] = clo[r]
                    break
        first = -1
        for r in range(nc - 1, -1, -1):
            if chi[r] < p and cw[r] >= major:
                if first < 0:
                    first = r
                    out[k, 4], out[k, 5], out[k, 6] = clo[r], chi[r], cw[r]
                else:
                    out[k, 7] = chi[r]
                    break
    return out


# ----------------------------------------------------------------------------- simulation (numba)
@njit(cache=True)
def simulate(t, o, h, l, c, hmin, hct, sig, S0, znear, zfar, t1, bl, bs, atr1, trl, trs, c1h,
             t_lo, t_hi, taker, maker, through, break_wait_us, leg_life_us, max_hold_us, sb_k, leg3_k, room_k, min_k):
    """One symbol, one position at a time. R units: total risk budget = 1, each leg 1/3 of it to the stop in force.
    Returns trades (n, 16) and MTM records (time, trade, cumR net of fees, notional in R units): one at entry, one
    per hour close while open, one at the exit (also for a trade that opens and closes inside one hour)."""
    nh, nm = len(hct), len(t)
    trades = np.full((4096, 16), np.nan)
    rec = np.full((600000, 4), np.nan)
    nr = 0
    nt = 0
    state = 0  # 0 flat · 1 leg 1, waiting for the breakout · 2 broken out
    d = 0.0
    Q = A = realized = 0.0
    stop = zn = zf = tp = a1 = 0.0
    p2 = p3 = 0.0
    act2 = act3 = False
    be = tp_done = False
    legs = 0
    k_in = 0
    t_in = t_brk = 0
    stop0 = entry0 = 0.0
    kp = 0
    while kp < nh and (hmin[kp] < 0 or hct[kp] < t_lo):
        kp += 1
    i0 = hmin[kp] if kp < nh else nm
    for i in range(i0, nm):
        # ---- hour boundaries reached at this minute (decisions use the hour just closed)
        while kp < nh and hmin[kp] == i:
            k = kp
            kp += 1
            if state > 0 and nr < 600000:
                rec[nr, 0] = hct[k]; rec[nr, 1] = nt; rec[nr, 2] = realized + d * Q * (c[i - 1] - A); rec[nr, 3] = Q * c[i - 1]
                nr += 1
            exit_px = -1.0
            why = 0.0
            if state == 1:
                if d * (c1h[k] - zf) > 0:  # breakout confirmed on the 1H close
                    state = 2
                    t_brk = hct[k]
                    cand = zn - d * sb_k * a1
                    stop = max(stop, cand) if d > 0 else min(stop, cand)
                    p2 = zf
                    p3 = zn - d * leg3_k * a1
                    act2 = True
                    act3 = d * (p3 - stop) >= room_k * a1
                elif (bl[k] if d > 0 else bs[k]) <= -2:
                    exit_px, why = o[i], 3.0      # resistance (rejection) predicted
                elif hct[k] - t_in >= break_wait_us:
                    exit_px, why = o[i], 4.0      # no breakout in time
            if state == 2:
                if hct[k] - t_brk >= leg_life_us:
                    act2 = act3 = False
                if be:
                    x = trl[k] if d > 0 else trs[k]
                    if x == x and d * (c1h[k] - x) > 0:
                        stop = max(stop, x) if d > 0 else min(stop, x)
            if state > 0 and exit_px < 0 and hct[k] - t_in >= max_hold_us:
                exit_px, why = o[i], 5.0
            if exit_px > 0:
                realized += d * Q * (exit_px - A) - taker * exit_px * Q
                trades[nt, 1] = hct[k]; trades[nt, 2] = realized; trades[nt, 3] = legs; trades[nt, 4] = why
                trades[nt, 13] = 1.0 if state == 2 else 0.0
                trades[nt, 14] = 1.0 if tp_done else 0.0
                rec[nr, 0] = hct[k]; rec[nr, 1] = nt; rec[nr, 2] = realized; rec[nr, 3] = 0.0
                nr += 1
                nt += 1
                state = 0
            if state == 0 and sig[k] != 0 and t_lo <= hct[k] < t_hi and nt < 4096:
                dd = sig[k]
                e = o[i]
                s0 = S0[k]
                if dd * (e - s0) > 0 and dd * (znear[k] - e) > 0:
                    d = dd
                    a1 = atr1[k]
                    stop = s0
                    q = (1.0 / 3.0) / (d * (e - stop))
                    Q, A, legs = q, e, 1
                    realized = -taker * e * q
                    zn, zf, tp = znear[k], zfar[k], t1[k]
                    act2 = act3 = be = tp_done = False
                    t_in = hct[k]
                    k_in = k
                    stop0, entry0 = stop, e
                    state = 1
                    trades[nt, 0] = hct[k]; trades[nt, 5] = d; trades[nt, 6] = e; trades[nt, 7] = stop
                    trades[nt, 8] = k_in; trades[nt, 9] = zn; trades[nt, 10] = zf; trades[nt, 11] = tp
                    trades[nt, 12] = a1
                    rec[nr, 0] = hct[k]; rec[nr, 1] = nt; rec[nr, 2] = realized; rec[nr, 3] = Q * e
                    nr += 1
        if state == 0:
            continue
        # ---- inside the minute: resting legs, then the stop (worse first), then the partial take-profit
        if state == 2 and act2 and ((d > 0 and l[i] <= p2 * (1 - through)) or (d < 0 and h[i] >= p2 * (1 + through))):
            q = (1.0 / 3.0) / (d * (p2 - stop))
            if d * (p2 - stop) >= min_k * a1:
                A = (A * Q + p2 * q) / (Q + q); Q += q; legs += 1
                realized -= maker * p2 * q
            act2 = False
        if state == 2 and act3 and ((d > 0 and l[i] <= p3 * (1 - through)) or (d < 0 and h[i] >= p3 * (1 + through))):
            q = (1.0 / 3.0) / (d * (p3 - stop))
            if d * (p3 - stop) >= min_k * a1:
                A = (A * Q + p3 * q) / (Q + q); Q += q; legs += 1
                realized -= maker * p3 * q
            act3 = False
        hit = (d > 0 and l[i] <= stop) or (d < 0 and h[i] >= stop)
        if hit:
            x = min(stop, o[i]) if d > 0 else max(stop, o[i])
            realized += d * Q * (x - A) - taker * x * Q
            trades[nt, 1] = t[i]; trades[nt, 2] = realized; trades[nt, 3] = legs
            trades[nt, 4] = 2.0 if be else 1.0
            trades[nt, 13] = 1.0 if state == 2 else 0.0
            trades[nt, 14] = 1.0 if tp_done else 0.0
            rec[nr, 0] = t[i]; rec[nr, 1] = nt; rec[nr, 2] = realized; rec[nr, 3] = 0.0
            nr += 1
            nt += 1
            state = 0
            continue
        if state == 2 and not tp_done and tp == tp and d * (tp - A) > 0 and \
                ((d > 0 and h[i] >= tp * (1 + through)) or (d < 0 and l[i] <= tp * (1 - through))):
            q = Q / 3.0
            realized += d * q * (tp - A) - maker * tp * q
            Q -= q
            tp_done = True
        if not be and d * (stop - A) < 0:   # breakeven once +1R on the current stop distance (from the next minute)
            r = d * (A - stop)
            if (d > 0 and h[i] >= A + r) or (d < 0 and l[i] <= A - r):
                stop = A
                be = True
    if state > 0 and nm > 0:   # window end: mark at the last close
        x = c[nm - 1]
        realized += d * Q * (x - A) - taker * x * Q
        trades[nt, 1] = t[nm - 1]; trades[nt, 2] = realized; trades[nt, 3] = legs; trades[nt, 4] = 6.0
        trades[nt, 13] = 1.0 if state == 2 else 0.0
        trades[nt, 14] = 1.0 if tp_done else 0.0
        rec[nr, 0] = t[nm - 1]; rec[nr, 1] = nt; rec[nr, 2] = realized; rec[nr, 3] = 0.0
        nr += 1
        nt += 1
    return trades[:nt], rec[:nr]


# ----------------------------------------------------------------------------- per symbol
def levels_of(m1: pl.DataFrame, P: dict, SW: dict, bars: dict) -> tuple[np.ndarray, ...]:
    t, h, l, v = (m1[x].to_numpy() for x in ("t", "h", "l", "v"))
    fine = V.daily_fine_hist(t, l, h, v, P["1d"]["close_t"])
    vp30, _ = V.profile_levels_v2(fine, bars["1d"], 30, "vp30")
    vp90, _ = V.profile_levels_v2(fine, bars["1d"], 90, "vp90")
    lv = (vp30 + vp90
          + V.pivots(P["1h"], SW["1h"], 7, "piv_1h") + V.pivots(P["4h"], SW["4h"], 30, "piv_4h")
          + V.pivots(P["1d"], SW["1d"], 90, "piv_d1") + V.pivots(P["1w"], SW["1w"], 365, "piv_w1")
          + V.period_hl(P["1d"], 1, "per_d") + V.period_hl(P["1w"], 7, "per_w") + V.period_hl(P["1mo"], 31, "per_m"))
    for u, life, tag in (("1h", 30 * 24, "fvg_1h"), ("4h", 90 * 6, "fvg_4h"), ("1d", 365, "fvg_1d")):
        lv += [(a_, b_, x, tag) for a_, b_, lo_, hi_, _ in V.fvg_list(P[u], life) for x in (lo_, hi_)]
    lv.sort(key=lambda x: x[0])
    return (np.array([x[0] for x in lv], np.int64), np.array([x[1] for x in lv], np.int64),
            np.array([x[2] for x in lv]), np.array([LEVEL_W[x[3]] for x in lv], float))


def features(sym: str, window: str, gctx: dict) -> dict:
    """Hourly decision inputs of one symbol for one window (point in time)."""
    t0 = time.time()
    E.START, E.END = WINDOWS[window]
    E.WARMUP_DAYS = WARMUP_DAYS
    m1 = E.load_1m(sym)
    bars = {u: V.resample(m1, u) for u in ("1h", "4h", "1d", "1w", "1mo")}
    oi_a, oi_v = Z.load_series(sym, "open_interest_hist_1m", "sum_open_interest_e8", "open_time")
    fu_a, fu_v = Z.load_series(sym, "funding_1m", "funding_rate_e8", "funding_time")
    P = {u: V.tf_panel(bars[u], oi_a, oi_v) for u in bars}
    SW = {u: V.swing_index(P[u], V.SWING_K[u]) for u in ("1h", "4h", "1d", "1w")}
    p1 = P["1h"]
    ts, px = p1["close_t"], p1["c"]
    a1 = p1["atr"]
    a4 = E.asof(ts, P["4h"]["close_t"], P["4h"]["atr"])
    st = {u: (struct_state(P[u], SW[u], ts)) for u in ("1h", "4h", "1d")}
    dirv = np.where((st["4h"] == 1) & (st["1d"] >= 0), 1, np.where((st["4h"] == -1) & (st["1d"] <= 0), -1, 0)).astype(np.int64)
    lvf, lvu, lvp, lvw = levels_of(m1, P, SW, bars)
    zz = zones_at(ts.astype(np.int64), px, a4, lvf, lvu, lvp, lvw, LIFE_MAX_US, MERGE_ATR4, MAJOR, SCAN_ATR4)

    dv_now, dv_24 = V.asof_s(gctx["dvol"], ts), V.asof_s(gctx["dvol"], ts - DAY)
    with np.errstate(divide="ignore", invalid="ignore"):
        dvc = dv_now / dv_24 - 1.0
    t9 = np.where(dvc > DVOL_CHG, 1.0, np.where(dvc < -DVOL_CHG, -1.0, 0.0))
    ok9 = np.isfinite(dvc)
    terms = {}
    for side in (1, -1):
        sd = np.full(len(ts), float(side))
        T = {}
        T["d1"] = (side * st["1d"], np.ones(len(ts), bool))
        T["h1"] = (side * st["1h"], np.ones(len(ts), bool))
        cv = V.divergence_features(p1, SW["1h"], ts, px, sd, "1h")["cvd_div_1h"]
        T["cvd"] = (np.sign(np.nan_to_num(cv)), np.isfinite(cv))
        T["cvdsw"] = cvd_swing_term(P["4h"], SW["4h"], ts, side)
        cm = V.comove_features(p1, ts, sd, "1h")
        dpx, dvl, doi = cm["dpx_1h"], cm["dvol_1h"], cm["doi_1h"]
        T["vol"] = (np.where(dpx > 0, np.where(dvl > 0, 1.0, np.where(dvl < 0, -1.0, 0.0)), 0.0), np.isfinite(dpx) & np.isfinite(dvl))
        T["oi"] = (np.where(dpx > 0, np.where(doi > 0, 1.0, np.where(doi < 0, -1.0, 0.0)), 0.0), np.isfinite(dpx) & np.isfinite(doi))
        pos = V.positioning_features(sym, ts, sd, fu_a, fu_v)
        fx, lx = pos["funding_pct90_side"], pos["ls_top_pct_side"]
        T["fund"] = (np.where(fx < 0, 1.0, np.where(fx > 0.4, -1.0, 0.0)), np.isfinite(fx))
        T["ls"] = (np.where(lx < -0.4, 1.0, np.where(lx > 0.4, -1.0, 0.0)), np.isfinite(lx))
        T["dvol"] = (t9, ok9)
        thick = zz[:, 2] if side == 1 else zz[:, 6]
        T["thick"] = (np.where(thick >= THICK, -1.0, 0.0), np.isfinite(thick))
        terms[side] = T
    out = {"sym": sym, "ts": ts.astype(np.int64), "px": px, "a1": a1, "a4": a4, "dir": dirv, "zz": zz, "terms": terms,
           "I": {s: last_swing_px(p1, SW["1h"], ts, s) for s in (1, -1)},
           "trail": {s: trail_line(P["4h"], SW["4h"], ts, s) for s in (1, -1)},
           "m1": {x: m1[x].to_numpy() for x in ("t", "o", "h", "l", "c", "v", "tb")},
           # for v2 (zone3v2.py): levels, panels and swings to evaluate on the 15m grid
           "lv": (lvf, lvu, lvp, lvw), "p1h": p1, "sw1h": SW["1h"], "p4h": P["4h"], "sw4h": SW["4h"], "p1d": P["1d"],
           "bars15": V.resample(m1, "15m").select("close_t", "c")}
    print(f"{window} {sym} hours {len(ts)} levels {len(lvf)} {time.time() - t0:.0f}s", flush=True)
    return out


def pair_allowed(F: dict) -> dict[str, np.ndarray]:
    """§5 on BTC's hourly grid, then read on each symbol's grid (same 1H closes)."""
    b = F["BTC"]
    bt, bc = b["ts"], b["px"]
    with np.errstate(divide="ignore", invalid="ignore"):
        b_rs = np.log(bc / np.concatenate([np.full(RS_HOURS, np.nan), bc[:-RS_HOURS]]))
    rs = {}
    for s in ALTS:
        c = E.asof(bt, F[s]["ts"], F[s]["px"])
        with np.errstate(divide="ignore", invalid="ignore"):
            rs[s] = np.log(c / np.concatenate([np.full(RS_HOURS, np.nan), c[:-RS_HOURS]])) - b_rs
    bdir = b["dir"].astype(float)
    allow = {"BTC": bdir.copy()}
    R = np.vstack([rs[s] for s in ALTS])          # 3 x n, name order breaks ties (stable argsort)
    ok = np.all(np.isfinite(R), axis=0)
    order = np.argsort(-np.nan_to_num(R, nan=-1e9), axis=0, kind="stable")
    for j, s in enumerate(ALTS):
        top, bot = order[0] == j, order[2] == j
        a = np.where(top, bdir, np.where(bot, -bdir, 0.0))
        allow[s] = np.where(ok, a, 0.0)
    return {s: E.asof(F[s]["ts"], bt, allow[s]) if s != "BTC" else allow[s] for s in SYMS} | {"_rs": rs, "_bt": bt}


def signals(f: dict, allow: np.ndarray, btc_dir: np.ndarray | None) -> dict:
    """Leg-1 signal per hour (±1) with the side's stop, zone edges and T1; scores for both sides."""
    n = len(f["ts"])
    zz, px, a1, a4 = f["zz"], f["px"], f["a1"], f["a4"]
    B, avail = {}, {}
    for side in (1, -1):
        T = dict(f["terms"][side])
        if btc_dir is not None:
            T["btc"] = (side * np.nan_to_num(btc_dir), np.isfinite(btc_dir))
        B[side] = sum(np.where(ok, v, 0.0) for v, ok in T.values())
        avail[side] = sum(ok.astype(int) for _, ok in T.values())
    sig = np.zeros(n, np.int64)
    S0, zn, zf, t1 = (np.full(n, np.nan) for _ in range(4))
    for side in (1, -1):
        near = zz[:, 0] if side == 1 else zz[:, 5]
        far = zz[:, 1] if side == 1 else zz[:, 4]
        nxt = zz[:, 3] if side == 1 else zz[:, 7]
        I = f["I"][side]
        s = I - side * I_PAD_ATR1 * a1
        dist = side * (px - s)
        ahead = side * (near - px)
        ok = ((f["dir"] == side) & (allow == side) & np.isfinite(near) & (ahead > 0) & (ahead <= NEAR_ATR4 * a4)
              & np.isfinite(I) & (side * (px - I) > 0) & (dist >= RISK_MIN_ATR1 * a1) & (dist <= RISK_MAX_ATR4 * a4)
              & (B[side] >= B_ENTRY) & (avail[side] >= MIN_TERMS))
        sig[ok] = side
        S0[ok], zn[ok], zf[ok], t1[ok] = s[ok], near[ok], far[ok], nxt[ok]
    return {"sig": sig, "S0": S0, "zn": zn, "zf": zf, "t1": t1, "B": B, "avail": avail}


def run_symbol(f: dict, sg: dict, window: str) -> tuple[pl.DataFrame, dict]:
    m = f["m1"]
    t = m["t"]
    hmin = np.searchsorted(t, f["ts"], side="left").astype(np.int64)
    hmin[hmin >= len(t)] = -1
    lo, hi = (int(np.datetime64(x, "us").astype(np.int64)) for x in WINDOWS[window])
    tr, rec = simulate(t, m["o"], m["h"], m["l"], m["c"], hmin, f["ts"], sg["sig"], sg["S0"], sg["zn"], sg["zf"],
                                   sg["t1"], sg["B"][1], sg["B"][-1], f["a1"], f["trail"][1], f["trail"][-1], f["px"],
                                   lo, hi, TAKER, MAKER, THROUGH, BREAK_WAIT_H * H, LEG_LIFE_H * H, MAX_HOLD_D * DAY,
                                   SB_ATR1, LEG3_ATR1, LEG3_ROOM_ATR1, RISK_MIN_ATR1)
    cols = ["t", "t_exit", "r", "legs", "why", "side", "entry", "stop0", "k", "z_near", "z_far", "t1", "atr1", "broke", "tp"]
    df = pl.DataFrame({c: tr[:, i] for i, c in enumerate(cols[:13])} | {"broke": tr[:, 13], "tp": tr[:, 14]})
    k = df["k"].to_numpy().astype(np.int64) if df.height else np.zeros(0, np.int64)
    df = df.with_columns(sym=pl.lit(f["sym"]), window=pl.lit(window),
                         B=pl.Series([float(sg["B"][int(s)][i]) for s, i in zip(df["side"].to_numpy(), k)] if df.height else [], dtype=pl.Float64))
    return df, rec


# ----------------------------------------------------------------------------- portfolio (hourly MTM)
CAP = {"BTC": 20.0, "ETH": 10.0, "SOL": 10.0, "XRP": 10.0}  # 10-21 directive, reported only


def portfolio(recs: dict, risk: float) -> dict:
    """MTM book from the per-trade records of every symbol: 1R money is fixed at the trade's first record (its entry,
    risk x equity then); equity moves by money x (cumR - previous cumR), fees included. Drawdown on the MTM equity
    after each instant; gross notional vs equity for the leverage report (10-21 caps, not applied)."""
    rows = [(r[0], si, int(r[1]), r[2], r[3]) for si, s in enumerate(SYMS) for r in recs[s]]
    rows.sort(key=lambda x: x[0])
    eq, peak, mdd, lev_max, bind = 1.0, 1.0, 0.0, 0.0, 0
    money, last, notl = {}, {}, {}
    i = 0
    while i < len(rows):
        tnow = rows[i][0]
        while i < len(rows) and rows[i][0] == tnow:
            _, si, tid, cum, nr = rows[i]
            key = (si, tid)
            if key not in money:
                money[key], last[key] = risk * eq, 0.0
            eq += money[key] * (cum - last[key])
            last[key] = cum
            notl[key] = money[key] * nr
            if nr == 0.0:
                notl.pop(key, None)
            i += 1
        gross = sum(notl.values())
        for (si, _), x in notl.items():
            if eq > 0 and x / eq > CAP[SYMS[si]]:
                bind += 1
        peak = max(peak, eq)
        mdd = max(mdd, 1 - eq / peak) if peak > 0 else 1.0
        lev_max = max(lev_max, gross / eq if eq > 0 else float("inf"))
    return {"eq": eq, "mdd": mdd, "lev_max": lev_max, "cap_bind": bind}


# ----------------------------------------------------------------------------- report
def stats(r: np.ndarray) -> dict:
    n = len(r)
    if n == 0:
        return {"n": 0}
    sd = r.std(ddof=1) if n > 1 else float("nan")
    top = np.sort(r)[: max(n - max(1, n // 100), 1)] if n >= 20 else r
    return {"n": n, "mean": r.mean(), "t": r.mean() / sd * math.sqrt(n) if sd > 0 else float("nan"),
            "win": float((r > 0).mean()), "sum": r.sum(), "mean_ex_top1": top.mean()}


def main() -> None:
    os.makedirs(OUT, exist_ok=True)
    gctx = V.global_context()
    all_tr, books = [], {}
    for w in WINDOWS:
        F = {s: features(s, w, gctx) for s in SYMS}
        allow = pair_allowed(F)
        btc_dir = F["BTC"]["dir"].astype(float)
        recs = {}
        for s in SYMS:
            bd = None if s == "BTC" else E.asof(F[s]["ts"], F["BTC"]["ts"], btc_dir)
            sg = signals(F[s], allow[s], bd)
            df, recs[s] = run_symbol(F[s], sg, w)
            all_tr.append(df)
            print(f"{w} {s} signals {int((sg['sig'] != 0).sum())} trades {df.height}", flush=True)
        books[w] = {k: portfolio(recs, k) for k in (0.01, 0.02)}
        del F
    tr = pl.concat([x for x in all_tr if x.height])
    tr = tr.with_columns(year=pl.from_epoch(pl.col("t").cast(pl.Int64), time_unit="us").dt.year())
    tr.write_parquet(os.path.join(OUT, "trades_v1.parquet"))
    WHY = {1: "손절", 2: "본전·추적", 3: "저항 판정", 4: "돌파 없음 48h", 5: "30일", 6: "창 끝"}
    print("\n=== ZONE3 v1 — 거래 R(비용 후) ===")
    for key, frame in [("전체", tr)] + [(f"창 {w}", tr.filter(pl.col("window") == w)) for w in WINDOWS] \
            + [(f"{y}", tr.filter(pl.col("year") == y)) for y in sorted(tr["year"].unique().to_list())]:
        s_ = stats(frame["r"].to_numpy())
        if s_["n"]:
            print(f"{key:8s} n {s_['n']:4d} 평균 {s_['mean']:+.3f}R t {s_['t']:+.2f} 승률 {s_['win']:.0%} 합계 {s_['sum']:+.1f}R 상위1%뺀평균 {s_['mean_ex_top1']:+.3f}R")
    print("\n종목·방향별")
    for (s, d), g in tr.group_by(["sym", "side"], maintain_order=True):
        s_ = stats(g["r"].to_numpy())
        print(f"{s} {'롱' if d > 0 else '숏'} n {s_['n']:4d} 평균 {s_['mean']:+.3f}R t {s_['t']:+.2f} 승률 {s_['win']:.0%} 합계 {s_['sum']:+.1f}R")
    print("\n다리 수·돌파 여부·청산 사유")
    print(tr.group_by("legs").agg(pl.len(), pl.col("r").mean().alias("평균R")).sort("legs"))
    print(tr.group_by("broke").agg(pl.len(), pl.col("r").mean().alias("평균R")).sort("broke"))
    print(tr.group_by("why").agg(pl.len(), pl.col("r").mean().alias("평균R")).sort("why").with_columns(
        pl.col("why").cast(pl.Int64).replace_strict(WHY, return_dtype=pl.String, default="?").alias("사유")))
    print("\n포트폴리오(시가평가 MTM 낙폭)")
    for w, bk in books.items():
        for k, o in bk.items():
            print(f"창 {w} 위험 {k:.0%}: 배수 ×{o['eq']:.2f} · MTM 낙폭 {o['mdd']:.1%} · 최대 총 레버리지 {o['lev_max']:.1f}배 · 상한 초과 기록 {o['cap_bind']}")


if __name__ == "__main__":
    main()
