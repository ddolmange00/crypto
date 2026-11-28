"""ZONE3 v2 — 구간마다 4시나리오(RB 돌파 롱 · RF 저항 숏 · SX 이탈 숏 · SB 반등 롱) · 15분 판단 · 돌파 실패 → 저항 숏 전환 ·
같은 방향 최대 3묶음(물량 모아가기) · BTC 기준 쌍 (정민님 2026-10-28).
사전 등록 = pipeline/results/session_20261028_zone3_presplit_engine.md §8 (v1 §1~§6 위에, 결과 전 보완 1~4 포함).

Reuses zone3 (v1) for zones, terms, the continuation 3-split and the MTM book. New here:
  * 15m decision grid (terms = last closed 1H value, zones = levels active at the 15m close), no trend gate
  * zones bounded to 0.5 ATR4H wide (first level anchors the cluster); "thick" = top 20 % of the symbol's last 90 days
  * fade ladders: RF short = limit sells at the zone's near edge, far edge and 0.25 ATR1H beyond it (shake-out), stop
    0.75 ATR1H beyond; SB long mirrored. Each rung R/3 to the stop; armed ladder cancelled after 24h or when price
    moves more than 1 ATR4H away from the first rung
  * flip: an open pre-breakout continuation leg is closed when the opposite fade qualifies (or its own score <= -2);
    the fade can then open at the same instant
  * up to 3 same-direction campaigns per symbol (each 1R, not at a zone already held); opposite signals ignored while
    holding, except the flip above
  * pairs: reference = BTC's open position direction, else BTC's 4H/1D structure; RS #1 alt that direction only,
    RS #3 alt the opposite only, the middle alt none; reference 0 -> alts trade their own signals

Usage (repo root):  python/.venv/Scripts/python.exe -X utf8 scripts/research/zone3v2.py
"""
from __future__ import annotations

import os
import sys
import time

import numpy as np
import polars as pl
from numba import njit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import zone3 as Z3  # noqa: E402  (sets the edge_scan window env first)

E, V = Z3.E, Z3.V
SYMS, ALTS, WINDOWS = Z3.SYMS, Z3.ALTS, Z3.WINDOWS
H, DAY = Z3.H, Z3.DAY
APPROACH_FADE_ATR4 = 1.0   # unverified initial (also the armed-ladder cancel distance)
LADDER_LIFE_H = 24         # unverified initial
FADE_SWEEP_ATR1, FADE_STOP_ATR1 = 0.25, 0.75   # same offsets as the continuation shake-out leg / common stop
B_FLIP = -2
STACK = 3                  # same-direction campaigns per symbol (물량 모아가기)  # unverified initial
DUP_ATR1 = 0.5             # a new campaign at a zone already held (first price within this) is skipped
THICK_Q, THICK_DAYS = 0.80, 90   # unverified initial


# ----------------------------------------------------------------------------- simulation (numba)
@njit(cache=True)
def simulate3(t, o, h, l, c, gmin, gct, is_h, gclose, sig, mode, S0, zn_a, zf_a, t1_a, p1_a, p2_a, p3_a, exL, exS, a1g, a4g,
              trl, trs, t_lo, t_hi, taker, maker, through, break_wait_us, leg_life_us, ladder_life_us, max_hold_us,
              sb_k, leg3_k, room_k, min_k, away_k, dup_k, K):
    """Up to K same-direction campaigns per symbol. Slot states: 0 empty · 1 continuation leg 1 waiting for the breakout ·
    2 live · 3 fade ladder armed, nothing filled. R units per campaign: budget 1, each rung 1/3 to the stop in force.
    Trades (n, 16) and MTM records (time, trade, cumR, notional R) as zone3.simulate."""
    G, nm = len(gct), len(t)
    trades = np.full((60000, 16), np.nan)
    rec = np.full((8000000, 4), np.nan)
    nt = 0
    nr = 0
    st = np.zeros(K, np.int64)
    md = np.zeros(K, np.int64)
    dd = np.zeros(K)
    Q = np.zeros(K)
    A = np.zeros(K)
    RL = np.zeros(K)
    stop = np.zeros(K)
    zn = np.zeros(K)
    zf = np.zeros(K)
    tp = np.zeros(K)
    a1 = np.zeros(K)
    qp = np.zeros((K, 3))
    act = np.zeros((K, 3), np.bool_)
    be = np.zeros(K, np.bool_)
    tpd = np.zeros(K, np.bool_)
    legs = np.zeros(K, np.int64)
    broke = np.zeros(K)
    t_in = np.zeros(K, np.int64)
    t_arm = np.zeros(K, np.int64)
    t_brk = np.zeros(K, np.int64)
    tid = np.full(K, -1, np.int64)
    gidx = np.zeros(K, np.int64)
    gp = 0
    while gp < G and (gmin[gp] < 0 or gct[gp] < t_lo):
        gp += 1
    i0 = gmin[gp] if gp < G else nm
    for i in range(i0, nm):
        while gp < G and gmin[gp] == i:
            g = gp
            gp += 1
            for j in range(K):
                if st[j] == 0:
                    continue
                d = dd[j]
                if (st[j] == 1 or st[j] == 2) and nr < 8000000:
                    rec[nr, 0] = gct[g]; rec[nr, 1] = tid[j]; rec[nr, 2] = RL[j] + d * Q[j] * (c[i - 1] - A[j]); rec[nr, 3] = Q[j] * c[i - 1]
                    nr += 1
                ex = -1.0
                why = 0.0
                if st[j] == 1:
                    if is_h[g] and d * (gclose[g] - zf[j]) > 0:
                        st[j] = 2
                        broke[j] = 1.0
                        t_brk[j] = gct[g]
                        cand = zn[j] - d * sb_k * a1[j]
                        stop[j] = max(stop[j], cand) if d > 0 else min(stop[j], cand)
                        qp[j, 1] = zf[j]
                        qp[j, 2] = zn[j] - d * leg3_k * a1[j]
                        act[j, 1] = True
                        act[j, 2] = d * (qp[j, 2] - stop[j]) >= room_k * a1[j]
                    elif (exL[g] if d > 0 else exS[g]):
                        ex, why = o[i], 3.0
                    elif gct[g] - t_in[j] >= break_wait_us:
                        ex, why = o[i], 4.0
                elif st[j] == 2:
                    if gct[g] - (t_brk[j] if md[j] == 0 else t_arm[j]) >= (leg_life_us if md[j] == 0 else ladder_life_us):
                        act[j, 0] = False
                        act[j, 1] = False
                        act[j, 2] = False
                    if be[j] and is_h[g]:
                        x = trl[g] if d > 0 else trs[g]
                        if x == x and d * (gclose[g] - x) > 0:
                            stop[j] = max(stop[j], x) if d > 0 else min(stop[j], x)
                elif st[j] == 3:
                    away = (gclose[g] - qp[j, 0]) if d > 0 else (qp[j, 0] - gclose[g])
                    if gct[g] - t_arm[j] >= ladder_life_us or away > away_k * a4g[g]:
                        st[j] = 0
                        continue
                if (st[j] == 1 or st[j] == 2) and ex < 0 and gct[g] - t_in[j] >= max_hold_us:
                    ex, why = o[i], 5.0
                if ex > 0:
                    RL[j] += d * Q[j] * (ex - A[j]) - taker * ex * Q[j]
                    r = tid[j]
                    trades[r, 1] = gct[g]; trades[r, 2] = RL[j]; trades[r, 3] = legs[j]; trades[r, 4] = why
                    trades[r, 13] = broke[j]; trades[r, 14] = 1.0 if tpd[j] else 0.0
                    rec[nr, 0] = gct[g]; rec[nr, 1] = r; rec[nr, 2] = RL[j]; rec[nr, 3] = 0.0
                    nr += 1
                    st[j] = 0
            s = sig[g]
            if s != 0 and t_lo <= gct[g] < t_hi and nt < 59999:
                ok = True
                free = -1
                for j in range(K):
                    if st[j] != 0:
                        if dd[j] != s or abs(zn[j] - zn_a[g]) <= dup_k * a1g[g]:
                            ok = False
                    elif free < 0:
                        free = j
                if ok and free >= 0:
                    j = free
                    e = o[i]
                    if mode[g] == 0:
                        if s * (e - S0[g]) >= min_k * a1g[g] and s * (zn_a[g] - e) > 0:
                            dd[j], md[j], a1[j], stop[j] = s, 0, a1g[g], S0[g]
                            q = (1.0 / 3.0) / (s * (e - stop[j]))
                            Q[j], A[j], legs[j] = q, e, 1
                            RL[j] = -taker * e * q
                            zn[j], zf[j], tp[j] = zn_a[g], zf_a[g], t1_a[g]
                            act[j, 0] = False
                            act[j, 1] = False
                            act[j, 2] = False
                            be[j] = False
                            tpd[j] = False
                            broke[j] = 0.0
                            t_in[j] = gct[g]
                            st[j] = 1
                            tid[j] = nt
                            trades[nt, 0] = gct[g]; trades[nt, 5] = s; trades[nt, 6] = e; trades[nt, 7] = stop[j]; trades[nt, 8] = g
                            trades[nt, 9] = zn[j]; trades[nt, 10] = zf[j]; trades[nt, 11] = tp[j]; trades[nt, 12] = a1[j]; trades[nt, 15] = 0.0
                            rec[nr, 0] = gct[g]; rec[nr, 1] = nt; rec[nr, 2] = RL[j]; rec[nr, 3] = Q[j] * e
                            nr += 1
                            nt += 1
                    else:
                        dd[j], md[j], a1[j], stop[j] = s, 1, a1g[g], S0[g]
                        qp[j, 0] = p1_a[g]
                        qp[j, 1] = p2_a[g]
                        qp[j, 2] = p3_a[g]
                        zn[j], zf[j], tp[j] = p1_a[g], p2_a[g], t1_a[g]
                        act[j, 0] = True
                        act[j, 1] = True
                        act[j, 2] = True
                        be[j] = False
                        tpd[j] = False
                        Q[j] = 0.0
                        A[j] = 0.0
                        RL[j] = 0.0
                        legs[j] = 0
                        broke[j] = 1.0
                        t_arm[j] = gct[g]
                        gidx[j] = g
                        st[j] = 3
                        tid[j] = -1
                        if s * (qp[j, 0] - e) >= 0 and s * (e - stop[j]) >= min_k * a1[j]:   # already at the first rung
                            q = (1.0 / 3.0) / (s * (e - stop[j]))
                            Q[j], A[j], legs[j] = q, e, 1
                            RL[j] = -taker * e * q
                            act[j, 0] = False
                            t_in[j] = gct[g]
                            st[j] = 2
                            tid[j] = nt
                            trades[nt, 0] = gct[g]; trades[nt, 5] = s; trades[nt, 6] = e; trades[nt, 7] = stop[j]; trades[nt, 8] = g
                            trades[nt, 9] = zn[j]; trades[nt, 10] = zf[j]; trades[nt, 11] = tp[j]; trades[nt, 12] = a1[j]; trades[nt, 15] = 1.0
                            rec[nr, 0] = gct[g]; rec[nr, 1] = nt; rec[nr, 2] = RL[j]; rec[nr, 3] = Q[j] * e
                            nr += 1
                            nt += 1
        # ---- inside the minute, per campaign: resting rungs in price order, then stop, take-profit, breakeven
        for j in range(K):
            if st[j] == 0:
                continue
            d = dd[j]
            for k in range(3):
                if not act[j, k] or (md[j] == 0 and st[j] != 2):
                    continue
                pk = qp[j, k]
                if (d > 0 and l[i] <= pk * (1 - through)) or (d < 0 and h[i] >= pk * (1 + through)):
                    if d * (pk - stop[j]) >= min_k * a1[j] * 0.999999 and nt < 59999:   # rung 3 sits at the minimum
                        q = (1.0 / 3.0) / (d * (pk - stop[j]))
                        if st[j] == 3:
                            st[j] = 2
                            t_in[j] = t[i]
                            tid[j] = nt
                            trades[nt, 0] = t[i]; trades[nt, 5] = d; trades[nt, 6] = pk; trades[nt, 7] = stop[j]
                            trades[nt, 8] = gidx[j]; trades[nt, 9] = zn[j]; trades[nt, 10] = zf[j]; trades[nt, 11] = tp[j]
                            trades[nt, 12] = a1[j]; trades[nt, 15] = 1.0
                            rec[nr, 0] = t[i]; rec[nr, 1] = nt; rec[nr, 2] = -maker * pk * q; rec[nr, 3] = q * pk
                            nr += 1
                            nt += 1
                        A[j] = (A[j] * Q[j] + pk * q) / (Q[j] + q)
                        Q[j] += q
                        legs[j] += 1
                        RL[j] -= maker * pk * q
                    act[j, k] = False
            if st[j] == 3:
                continue
            if (d > 0 and l[i] <= stop[j]) or (d < 0 and h[i] >= stop[j]):
                x = min(stop[j], o[i]) if d > 0 else max(stop[j], o[i])
                RL[j] += d * Q[j] * (x - A[j]) - taker * x * Q[j]
                r = tid[j]
                trades[r, 1] = t[i]; trades[r, 2] = RL[j]; trades[r, 3] = legs[j]; trades[r, 4] = 2.0 if be[j] else 1.0
                trades[r, 13] = broke[j]; trades[r, 14] = 1.0 if tpd[j] else 0.0
                rec[nr, 0] = t[i]; rec[nr, 1] = r; rec[nr, 2] = RL[j]; rec[nr, 3] = 0.0
                nr += 1
                st[j] = 0
                continue
            if st[j] == 2 and not tpd[j] and tp[j] == tp[j] and d * (tp[j] - A[j]) > 0 and \
                    ((d > 0 and h[i] >= tp[j] * (1 + through)) or (d < 0 and l[i] <= tp[j] * (1 - through))):
                q = Q[j] / 3.0
                RL[j] += d * q * (tp[j] - A[j]) - maker * tp[j] * q
                Q[j] -= q
                tpd[j] = True
            if not be[j] and d * (stop[j] - A[j]) < 0:
                rr = d * (A[j] - stop[j])
                if (d > 0 and h[i] >= A[j] + rr) or (d < 0 and l[i] <= A[j] - rr):
                    stop[j] = A[j]
                    be[j] = True
    for j in range(K):
        if (st[j] == 1 or st[j] == 2) and nm > 0:
            d = dd[j]
            x = c[nm - 1]
            RL[j] += d * Q[j] * (x - A[j]) - taker * x * Q[j]
            r = tid[j]
            trades[r, 1] = t[nm - 1]; trades[r, 2] = RL[j]; trades[r, 3] = legs[j]; trades[r, 4] = 6.0
            trades[r, 13] = broke[j]; trades[r, 14] = 1.0 if tpd[j] else 0.0
            rec[nr, 0] = t[nm - 1]; rec[nr, 1] = r; rec[nr, 2] = RL[j]; rec[nr, 3] = 0.0
            nr += 1
    return trades[:nt], rec[:nr]


# ----------------------------------------------------------------------------- signals on the 15m grid
def scenario_grid(f: dict, btc_dir_1h: np.ndarray | None) -> dict:
    """Scores, geometry and exit flags of the four scenarios at every 15m close (before pair gating)."""
    g = f["bars15"]["close_t"].to_numpy().astype(np.int64)
    px = f["bars15"]["c"].to_numpy()
    ts1 = f["ts"]
    up = lambda x: E.asof(g, ts1, np.asarray(x, dtype=float))
    a1 = up(f["a1"])
    a4 = E.asof(g, f["p4h"]["close_t"], f["p4h"]["atr"])
    zz = Z3.zones_at(g, px, a4, *f["lv"], Z3.LIFE_MAX_US, Z3.MERGE_ATR4, Z3.MAJOR, Z3.SCAN_ATR4, True)
    T = {side: {k: (up(v), up(ok.astype(float)) == 1.0) for k, (v, ok) in f["terms"][side].items()} for side in (1, -1)}
    if btc_dir_1h is not None:
        bd = up(btc_dir_1h)
        for side in (1, -1):
            T[side]["btc"] = (side * np.nan_to_num(bd), np.isfinite(bd))
    res_w, sup_w = zz[:, 2], zz[:, 6]
    win = THICK_DAYS * 96   # 15m closes in 90 days; the percentile uses past and current values only

    def thick(w: np.ndarray) -> np.ndarray:
        q = pl.Series(w).fill_nan(None).forward_fill().rolling_quantile(THICK_Q, window_size=win, min_samples=96 * 7).to_numpy()
        q = np.asarray(q, dtype=float)
        return np.where(np.isfinite(w) & np.isfinite(q) & (w >= q), 1.0, 0.0)
    thick_res, thick_sup = thick(res_w), thick(sup_w)

    terms_by = {}

    def total(side: int, over: dict, name: str = "") -> tuple[np.ndarray, np.ndarray]:
        terms = {k: v for k, v in T[side].items() if k != "thick"} | over
        terms_by[name] = {k: np.where(ok, v, np.nan) for k, (v, ok) in terms.items()}   # diagnostics only
        return (sum(np.where(ok, v, 0.0) for v, ok in terms.values()), sum(ok.astype(int) for _, ok in terms.values()))

    dv, dvok = T[1]["dvol"]
    S = {"RB": total(1, {"thick": (-thick_res, np.isfinite(res_w))}, "RB"),
         "SX": total(-1, {"thick": (-thick_sup, np.isfinite(sup_w))}, "SX"),
         "RF": total(-1, {"cvdsw": (-T[1]["cvdsw"][0], T[1]["cvdsw"][1]), "dvol": (-dv, dvok), "thick": (thick_res, np.isfinite(res_w))}, "RF"),
         "SB": total(1, {"cvdsw": (-T[-1]["cvdsw"][0], T[-1]["cvdsw"][1]), "dvol": (-dv, dvok), "thick": (thick_sup, np.isfinite(sup_w))}, "SB")}
    rlo, rhi, rnx, shi, slo, snx = zz[:, 0], zz[:, 1], zz[:, 3], zz[:, 5], zz[:, 4], zz[:, 7]
    IL, IS = Z3.last_swing_px(f["p1h"], f["sw1h"], g, 1), Z3.last_swing_px(f["p1h"], f["sw1h"], g, -1)
    sL, sS = IL - Z3.I_PAD_ATR1 * a1, IS + Z3.I_PAD_ATR1 * a1
    with np.errstate(invalid="ignore"):
        geo = {
            "RB": np.isfinite(rlo) & (rlo - px > 0) & (rlo - px <= Z3.NEAR_ATR4 * a4) & (px - IL > 0)
                  & (px - sL >= Z3.RISK_MIN_ATR1 * a1) & (px - sL <= Z3.RISK_MAX_ATR4 * a4),
            "SX": np.isfinite(shi) & (px - shi > 0) & (px - shi <= Z3.NEAR_ATR4 * a4) & (IS - px > 0)
                  & (sS - px >= Z3.RISK_MIN_ATR1 * a1) & (sS - px <= Z3.RISK_MAX_ATR4 * a4),
            "RF": np.isfinite(rlo) & (rlo - px <= APPROACH_FADE_ATR4 * a4) & (px < rhi) & (a1 > 0),
            "SB": np.isfinite(shi) & (px - shi <= APPROACH_FADE_ATR4 * a4) & (px > slo) & (a1 > 0)}
    q = {k: geo[k] & (S[k][0] >= Z3.B_ENTRY) & (S[k][1] >= Z3.MIN_TERMS) for k in S}
    out = {"g": g, "px": px, "a1": a1, "a4": a4, "S": S, "q": q, "terms_by": terms_by, "geo_ok": geo, "zz": zz,
           "exL": q["RF"] | (S["RB"][0] <= B_FLIP), "exS": q["SB"] | (S["SX"][0] <= B_FLIP),
           "trl": Z3.trail_line(f["p4h"], f["sw4h"], g, 1), "trs": Z3.trail_line(f["p4h"], f["sw4h"], g, -1)}
    n = len(g)
    geo_vals = {"RB": (1, 0, sL, rlo, rhi, rnx, np.nan, np.nan, np.nan),
                "SX": (-1, 0, sS, shi, slo, snx, np.nan, np.nan, np.nan),
                "RF": (-1, 1, rhi + FADE_STOP_ATR1 * a1, rlo, rhi, shi, rlo, rhi, rhi + FADE_SWEEP_ATR1 * a1),
                "SB": (1, 1, slo - FADE_STOP_ATR1 * a1, shi, slo, rlo, shi, slo, slo - FADE_SWEEP_ATR1 * a1)}
    out["geo"] = {k: tuple(np.broadcast_to(np.asarray(x, dtype=float), (n,)) for x in v[2:]) for k, v in geo_vals.items()}
    out["side_mode"] = {k: v[:2] for k, v in geo_vals.items()}
    return out


def choose(sc: dict, allowL: np.ndarray, allowS: np.ndarray) -> dict:
    """Highest qualifying score among the allowed scenarios at each 15m close; ties skip."""
    n = len(sc["g"])
    best = np.full(n, -1e9)
    second = np.full(n, -1e9)
    pick = np.full(n, -1)
    names = ("RB", "SX", "RF", "SB")
    for j, k in enumerate(names):
        side, _ = sc["side_mode"][k]
        ok = sc["q"][k] & (allowL if side == 1 else allowS)
        s = np.where(ok, sc["S"][k][0], -1e9)
        better = s > best
        second = np.where(better, best, np.maximum(second, s))
        pick = np.where(better, j, pick)
        best = np.maximum(best, s)
    pick = np.where((best > -1e9) & (best > second), pick, -1)
    sig = np.zeros(n, np.int64)
    mode = np.zeros(n, np.int64)
    arrs = {x: np.full(n, np.nan) for x in ("S0", "zn", "zf", "t1", "p1", "p2", "p3")}
    for j, k in enumerate(names):
        m = pick == j
        side, md = sc["side_mode"][k]
        sig[m], mode[m] = side, md
        for x, v in zip(("S0", "zn", "zf", "t1", "p1", "p2", "p3"), sc["geo"][k]):
            arrs[x][m] = v[m]
    return {"sig": sig, "mode": mode, "pick": pick, **arrs}


def run2(f: dict, sc: dict, ch: dict, window: str) -> tuple[pl.DataFrame, np.ndarray]:
    m = f["m1"]
    t = m["t"]
    g = sc["g"]
    gmin = np.searchsorted(t, g, side="left").astype(np.int64)
    gmin[gmin >= len(t)] = -1
    is_h = (g % H) == 0
    lo, hi = (int(np.datetime64(x, "us").astype(np.int64)) for x in WINDOWS[window])
    tr, rec = simulate3(t, m["o"], m["h"], m["l"], m["c"], gmin, g, is_h, sc["px"], ch["sig"], ch["mode"], ch["S0"], ch["zn"],
                        ch["zf"], ch["t1"], ch["p1"], ch["p2"], ch["p3"], sc["exL"], sc["exS"], sc["a1"], sc["a4"], sc["trl"], sc["trs"],
                        lo, hi, Z3.TAKER, Z3.MAKER, Z3.THROUGH, Z3.BREAK_WAIT_H * H, Z3.LEG_LIFE_H * H, LADDER_LIFE_H * H,
                        Z3.MAX_HOLD_D * DAY, Z3.SB_ATR1, Z3.LEG3_ATR1, Z3.LEG3_ROOM_ATR1, Z3.RISK_MIN_ATR1,
                        APPROACH_FADE_ATR4, DUP_ATR1, STACK)
    cols = ["t", "t_exit", "r", "legs", "why", "side", "entry", "stop0", "g", "z_near", "z_far", "t1", "atr1", "broke", "tp", "mode"]
    df = pl.DataFrame({c: tr[:, i] for i, c in enumerate(cols)}).with_columns(sym=pl.lit(f["sym"]), window=pl.lit(window))
    gi = df["g"].to_numpy().astype(np.int64) if df.height else np.zeros(0, np.int64)
    names = np.array(["RB", "SX", "RF", "SB"])
    df = df.with_columns(scenario=pl.Series([str(names[ch["pick"][i]]) for i in gi], dtype=pl.String))
    return df, rec


def btc_reference(btc_tr: pl.DataFrame, g: np.ndarray, btc_dir_g: np.ndarray) -> np.ndarray:
    """BTC's open position direction at each grid close, else its 4H/1D structure direction."""
    ref = np.nan_to_num(btc_dir_g).copy()
    if btc_tr.height:
        for t0, t1, s in btc_tr.select("t", "t_exit", "side").iter_rows():
            a, b = np.searchsorted(g, t0, side="left"), np.searchsorted(g, t1, side="left")
            ref[a:b] = s
    return ref


def main() -> None:
    os.makedirs(Z3.OUT, exist_ok=True)
    gctx = V.global_context()
    all_tr, books = [], {}
    for w in WINDOWS:
        t0 = time.time()
        F = {s: Z3.features(s, w, gctx) for s in SYMS}
        rs1 = Z3.pair_allowed(F)
        btc_dir = F["BTC"]["dir"].astype(float)
        recs = {}
        # BTC first (no pair restriction), then the alts against BTC's reference
        scB = scenario_grid(F["BTC"], None)
        n = len(scB["g"])
        chB = choose(scB, np.ones(n, bool), np.ones(n, bool))
        trB, recs["BTC"] = run2(F["BTC"], scB, chB, w)
        ref = btc_reference(trB, scB["g"], E.asof(scB["g"], F["BTC"]["ts"], btc_dir))
        R = np.vstack([E.asof(scB["g"], rs1["_bt"], rs1["_rs"][s]) for s in ALTS])
        okr = np.all(np.isfinite(R), axis=0)
        order = np.argsort(-np.nan_to_num(R, nan=-1e9), axis=0, kind="stable")
        all_tr.append(trB)
        print(f"{w} BTC grid {n} picks {int((chB['pick'] >= 0).sum())} trades {trB.height}", flush=True)
        for j, s in enumerate(ALTS):
            scA = scenario_grid(F[s], btc_dir)
            allowed = np.where(~okr, 0.0, np.where(order[0] == j, ref, np.where(order[2] == j, -ref, 0.0)))
            free = (ref == 0)
            al = E.asof(scA["g"], scB["g"], allowed)
            fr = E.asof(scA["g"], scB["g"], free.astype(float)) == 1.0
            allowL, allowS = fr | (al == 1), fr | (al == -1)
            chA = choose(scA, allowL, allowS)
            trA, recs[s] = run2(F[s], scA, chA, w)
            all_tr.append(trA)
            print(f"{w} {s} grid {len(scA['g'])} picks {int((chA['pick'] >= 0).sum())} trades {trA.height}", flush=True)
        books[w] = {k: Z3.portfolio(recs, k) for k in (0.01, 0.02)}
        print(f"{w} done {time.time() - t0:.0f}s", flush=True)
        del F
    tr = pl.concat([x for x in all_tr if x.height])
    tr = tr.with_columns(year=pl.from_epoch(pl.col("t").cast(pl.Int64), time_unit="us").dt.year())
    tr.write_parquet(os.path.join(Z3.OUT, "trades_v2.parquet"))
    print("거래 수", tr.height, "· 종목별", tr.group_by("sym").agg(pl.len()).sort("sym").rows())
    WHY = {1: "손절", 2: "본전·추적", 3: "전환·저항 판정", 4: "돌파 없음 48h", 5: "30일", 6: "창 끝"}

    def pr(key: str, frame: pl.DataFrame) -> None:
        s_ = Z3.stats(frame["r"].to_numpy())
        if s_["n"]:
            print(f"{key:10s} n {s_['n']:5d} 평균 {s_['mean']:+.3f}R t {s_['t']:+.2f} 승률 {s_['win']:.0%} 합계 {s_['sum']:+.1f}R 상위1%뺀평균 {s_['mean_ex_top1']:+.3f}R")

    print("\n=== ZONE3 v2 — 거래 R(비용 후) ===")
    pr("전체", tr)
    for w in WINDOWS:
        pr(f"창 {w}", tr.filter(pl.col("window") == w))
    for y in sorted(tr["year"].unique().to_list()):
        pr(str(y), tr.filter(pl.col("year") == y))
    print("\n시나리오별")
    for k in ("RB", "RF", "SX", "SB"):
        pr(k, tr.filter(pl.col("scenario") == k))
    print("\n종목·시나리오별")
    for (s, k), gg in tr.sort(["sym", "scenario"]).group_by(["sym", "scenario"], maintain_order=True):
        pr(f"{s} {k}", gg)
    print("\n다리 수·청산 사유")
    print(tr.group_by(["scenario", "legs"]).agg(pl.len(), pl.col("r").mean().alias("평균R")).sort(["scenario", "legs"]))
    print(tr.group_by("why").agg(pl.len(), pl.col("r").mean().alias("평균R")).sort("why").with_columns(
        pl.col("why").cast(pl.Int64).replace_strict(WHY, return_dtype=pl.String, default="?").alias("사유")))
    print("\n포트폴리오(시가평가 MTM 낙폭)")
    for w, bk in books.items():
        for k, o in bk.items():
            print(f"창 {w} 위험 {k:.0%}: 배수 ×{o['eq']:.2f} · MTM 낙폭 {o['mdd']:.1%} · 최대 총 레버리지 {o['lev_max']:.1f}배 · 상한 초과 기록 {o['cap_bind']}")


if __name__ == "__main__":
    main()
