"""ZONE3 v4 — 돌파 눌림 롱(BP) · 지지 분할 롱(SB) + 반대 상황: 이탈 되돌림 숏(BS) · 저항 분할 숏(RF) (정민님 2026-10-28).
사전 등록 = pipeline/results/session_20261028_zone3_presplit_engine.md §12 (v3 §10 위에서).

  * no pre-breakout leg: every entry is a 3-rung zone ladder (each R/3; rung 3 = reclaim close after the shake-out)
  * BP: a 1H close above the resistance zone of the previous 1H close -> ladder on the broken zone (top, bottom,
    reclaim), stop bottom - 0.75 ATR1H, 72h; BS mirrored; SB/RF = v3 fade geometry, 24h
  * two arms judged separately: gated (term weights learned on 2022-01..2023-11, top 20 %, frozen) and ungated
  * test windows, pairs, stacking, management, costs as v3; verdict: mean R > 0 in BOTH A2 and B, per arm

Usage (repo root):  python/.venv/Scripts/python.exe -X utf8 scripts/research/zone3v4.py
"""
from __future__ import annotations

import json
import os
import sys
import time

import numpy as np
import polars as pl
from numba import njit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import zone3v3 as Z3v3  # noqa: E402

Z2, Z3, E, V = Z3v3.Z2, Z3v3.Z3, Z3v3.E, Z3v3.V
SYMS, ALTS = Z3.SYMS, Z3.ALTS
H, DAY = Z3.H, Z3.DAY
TRAIN, TESTS = Z3v3.TRAIN, Z3v3.TESTS
NAMES = ("BP", "BS", "SB", "RF")
TERMS_OF = {"BP": "RB", "BS": "SX", "SB": "SB", "RF": "RF"}
SIDE = {"BP": 1, "BS": -1, "SB": 1, "RF": -1}
LIFE_BREAK_H, LIFE_FADE_H = Z3.LEG_LIFE_H, Z2.LADDER_LIFE_H   # 72h · 24h
WEIGHTS = os.path.join(Z3.OUT, "v4_weights.json")

# ----------------------------------------------------------------------------- simulation (numba)
@njit(cache=True)
def simulate5(t, o, h, l, c, gmin, gct, is_h, gclose, sig, mode, S0, zn_a, zf_a, t1_a, p1_a, p2_a, p3_a, life_a, exL, exS, a1g, a4g,
              trl, trs, t_lo, t_hi, taker, maker, through, break_wait_us, leg_life_us, ladder_life_us, max_hold_us,
              sb_k, leg3_k, room_k, min_k, away_k, dup_k, K):
    """v3 simulate4 with a per-signal ladder life (v4 §12); v2 simulate3 with rung 3 = reclaim after the shake-out (v3 §10-1). Up to K same-direction campaigns per symbol. Slot states: 0 empty · 1 continuation leg 1 waiting for the breakout ·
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
    swept = np.zeros(K, np.bool_)
    life_s = np.zeros(K, np.int64)
    redge = np.zeros(K)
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
                        qp[j, 2] = zn[j] - d * leg3_k * a1[j]   # shake-out line (rung 3 = reclaim after it is swept)
                        redge[j] = zn[j]
                        swept[j] = False
                        act[j, 1] = True
                        act[j, 2] = d * (qp[j, 2] - stop[j]) >= room_k * a1[j]
                    elif (exL[g] if d > 0 else exS[g]):
                        ex, why = o[i], 3.0
                    elif gct[g] - t_in[j] >= break_wait_us:
                        ex, why = o[i], 4.0
                elif st[j] == 2:
                    if gct[g] - (t_brk[j] if md[j] == 0 else t_arm[j]) >= (leg_life_us if md[j] == 0 else life_s[j]):
                        act[j, 0] = False
                        act[j, 1] = False
                        act[j, 2] = False
                    if be[j] and is_h[g]:
                        x = trl[g] if d > 0 else trs[g]
                        if x == x and d * (gclose[g] - x) > 0:
                            stop[j] = max(stop[j], x) if d > 0 else min(stop[j], x)
                elif st[j] == 3:
                    away = (gclose[g] - qp[j, 0]) if d > 0 else (qp[j, 0] - gclose[g])
                    if gct[g] - t_arm[j] >= life_s[j] or away > away_k * a4g[g]:
                        st[j] = 0
                        continue
                if st[j] == 2 and ex < 0 and act[j, 2] and swept[j] and d * (gclose[g] - redge[j]) > 0:
                    e3 = o[i]
                    if d * (e3 - stop[j]) >= min_k * a1[j]:
                        q = (1.0 / 3.0) / (d * (e3 - stop[j]))
                        A[j] = (A[j] * Q[j] + e3 * q) / (Q[j] + q)
                        Q[j] += q
                        legs[j] += 1
                        RL[j] -= taker * e3 * q
                    act[j, 2] = False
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
                        redge[j] = p2_a[g]
                        swept[j] = False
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
                        life_s[j] = life_a[g]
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
                if k == 2:   # v3: the shake-out line is only marked; the rung fills on the reclaim close
                    if (d > 0 and l[i] <= pk * (1 - through)) or (d < 0 and h[i] >= pk * (1 + through)):
                        swept[j] = True
                    continue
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






def grid4(f: dict, btc_dir: np.ndarray | None) -> dict:
    """The four ladders' geometry, terms and availability on the 15m grid (point in time)."""
    sc = Z2.scenario_grid(f, btc_dir)
    g, px, a1, zz = sc["g"], sc["px"], sc["a1"], sc["zz"]
    n = len(g)
    j = np.searchsorted(g, g - H, side="left")
    jv = (j < n) & (g[np.minimum(j, n - 1)] == g - H)
    j = np.where(jv, j, 0)
    is_h = (g % H) == 0
    rlo, rhi, rnx = zz[j, 0], zz[j, 1], zz[j, 3]
    slo, shi, snx = zz[j, 4], zz[j, 5], zz[j, 7]
    with np.errstate(invalid="ignore"):
        bp = is_h & jv & np.isfinite(rlo) & (px > rhi) & (a1 > 0)
        bs = is_h & jv & np.isfinite(shi) & (px < slo) & (a1 > 0)
    nan = np.full(n, np.nan)
    geo = {"BP": (rlo - Z2.FADE_STOP_ATR1 * a1, rhi, rlo, rnx, rhi, rlo, rlo - Z2.FADE_SWEEP_ATR1 * a1),
           "BS": (shi + Z2.FADE_STOP_ATR1 * a1, slo, shi, snx, slo, shi, shi + Z2.FADE_SWEEP_ATR1 * a1),
           "SB": sc["geo"]["SB"], "RF": sc["geo"]["RF"]}
    geo = {k: tuple(np.where(np.isfinite(np.asarray(x, float)), x, nan) for x in v) for k, v in geo.items()}
    ok = {"BP": bp, "BS": bs, "SB": sc["geo_ok"]["SB"], "RF": sc["geo_ok"]["RF"]}
    return {"g": g, "px": px, "a1": a1, "a4": sc["a4"], "trl": sc["trl"], "trs": sc["trs"], "geo": geo, "geo_ok": ok,
            "terms_by": {k: sc["terms_by"][TERMS_OF[k]] for k in NAMES}, "avail": {k: sc["S"][TERMS_OF[k]][1] for k in NAMES},
            "life": {"BP": LIFE_BREAK_H * H, "BS": LIFE_BREAK_H * H, "SB": LIFE_FADE_H * H, "RF": LIFE_FADE_H * H}}


def choose4(sc: dict, q: dict, S: dict, allowL: np.ndarray, allowS: np.ndarray) -> dict:
    n = len(sc["g"])
    best, second, pick = np.full(n, -1e9), np.full(n, -1e9), np.full(n, -1)
    pri = {"BP": 2.0, "BS": 2.0, "SB": 1.0, "RF": 1.0}   # tie-break (§12 보완): breakout events first, then the nearer rung
    for jn, k in enumerate(NAMES):
        ok = q[k] & (allowL if SIDE[k] == 1 else allowS)
        with np.errstate(invalid="ignore"):
            near = np.nan_to_num(np.abs(sc["geo"][k][4] - sc["px"]) / sc["a4"], nan=1e3)
        s = np.where(ok, S[k] + 1e-3 * pri[k] - 1e-7 * np.minimum(near, 1e3), -1e9)
        better = s > best
        second = np.where(better, best, np.maximum(second, s))
        pick = np.where(better, jn, pick)
        best = np.maximum(best, s)
    pick = np.where((best > -1e9) & (best > second), pick, -1)
    ch = {"sig": np.zeros(n, np.int64), "mode": np.ones(n, np.int64), "pick": pick, "life": np.zeros(n, np.int64)}
    for x in ("S0", "zn", "zf", "t1", "p1", "p2", "p3"):
        ch[x] = np.full(n, np.nan)
    for jn, k in enumerate(NAMES):
        m = pick == jn
        ch["sig"][m] = SIDE[k]
        ch["life"][m] = sc["life"][k]
        for x, v in zip(("S0", "zn", "zf", "t1", "p1", "p2", "p3"), sc["geo"][k]):
            ch[x][m] = v[m]
    return ch


def run5(f: dict, sc: dict, ch: dict, t_lo: int, t_hi: int, K: int, dup_k: float):
    m = f["m1"]
    t = m["t"]
    g = sc["g"]
    gmin = np.searchsorted(t, g, side="left").astype(np.int64)
    gmin[gmin >= len(t)] = -1
    is_h = (g % H) == 0
    none = np.zeros(len(g), bool)
    tr, rec = simulate5(t, m["o"], m["h"], m["l"], m["c"], gmin, g, is_h, sc["px"], ch["sig"], ch["mode"], ch["S0"], ch["zn"],
                        ch["zf"], ch["t1"], ch["p1"], ch["p2"], ch["p3"], ch["life"], none, none, sc["a1"], sc["a4"],
                        sc["trl"], sc["trs"], t_lo, t_hi, Z3.TAKER, Z3.MAKER, Z3.THROUGH, Z3.BREAK_WAIT_H * H,
                        Z3.LEG_LIFE_H * H, Z2.LADDER_LIFE_H * H, Z3.MAX_HOLD_D * DAY, Z3.SB_ATR1, Z3.LEG3_ATR1,
                        Z3.LEG3_ROOM_ATR1, Z3.RISK_MIN_ATR1, Z2.APPROACH_FADE_ATR4, dup_k, K)
    cols = ["t", "t_exit", "r", "legs", "why", "side", "entry", "stop0", "g", "z_near", "z_far", "t1", "atr1", "broke", "tp", "mode"]
    df = pl.DataFrame({c: tr[:, i] for i, c in enumerate(cols)}).with_columns(sym=pl.lit(f["sym"]))
    gi = df["g"].to_numpy().astype(np.int64) if df.height else np.zeros(0, np.int64)
    pk = ch["pick"]
    return df.with_columns(scenario=pl.Series([NAMES[pk[i]] if pk[i] >= 0 else "?" for i in gi], dtype=pl.String)), rec


# ----------------------------------------------------------------------------- training
def training_events(f: dict, sc: dict) -> pl.DataFrame:
    rows = []
    g = sc["g"]
    for k in NAMES:
        zn = sc["geo"][k][1]
        ok = sc["geo_ok"][k] & (sc["avail"][k] >= Z3.MIN_TERMS) & (g >= TRAIN[0]) & (g < TRAIN[1])
        keep, recent = [], []
        for i in np.flatnonzero(ok):
            recent = [(tt, z) for tt, z in recent if g[i] - tt < Z3v3.DEDUP_H * H]
            if any(abs(z - zn[i]) <= Z2.DUP_ATR1 * sc["a1"][i] for _, z in recent):
                continue
            keep.append(i)
            recent.append((g[i], zn[i]))
        n = len(g)
        q = {x: np.zeros(n, bool) for x in NAMES}
        q[k][keep] = True
        S = {x: np.zeros(n) for x in NAMES}
        ch = choose4(sc, q, S, np.ones(n, bool), np.ones(n, bool))
        tr, _ = run5(f, sc, ch, TRAIN[0], TRAIN[1], Z3v3.K_TRAIN, -1.0)
        if not tr.height:
            continue
        gi = tr["g"].to_numpy().astype(np.int64)
        terms = {name: arr[gi] for name, arr in sc["terms_by"][k].items()}
        rows.append(tr.select("r", "t", "legs").with_columns(scenario=pl.lit(k), sym=pl.lit(f["sym"]),
                                                             **{f"x_{a}": pl.Series(b) for a, b in terms.items()}))
        print(f"  train {f['sym']} {k}: candidates {len(keep)} trades {tr.height}", flush=True)
    return pl.concat(rows, how="diagonal") if rows else pl.DataFrame()


def fit(ev: pl.DataFrame) -> dict:
    out = {}
    for k in NAMES:
        x = ev.filter(pl.col("scenario") == k)
        w = {}
        for col in [c for c in x.columns if c.startswith("x_")]:
            p, m = x.filter(pl.col(col) == 1.0)["r"], x.filter(pl.col(col) == -1.0)["r"]
            diff = float(p.mean() - m.mean()) if p.len() and m.len() else 0.0
            small = p.len() < Z3v3.MIN_SIDE or m.len() < Z3v3.MIN_SIDE or abs(diff) < Z3v3.FLOOR
            w[col[2:]] = 0.0 if small else float(np.clip(diff, -Z3v3.CLIP, Z3v3.CLIP))
        sc_ = Z3v3.score_of(x, w, prefix="x_")
        theta = max(float(np.quantile(sc_, Z3v3.THETA_Q)), 1e-9) if len(sc_) else float("inf")
        out[k] = {"weights": w, "theta": theta, "n_train": x.height, "train_mean_r": float(x["r"].mean()) if x.height else None}
    return out


# ----------------------------------------------------------------------------- engine (gated or ungated)
def engine(F: dict, W: dict | None, t_lo: int, t_hi: int):
    rs1 = Z3.pair_allowed(F)
    btc_dir = F["BTC"]["dir"].astype(float)

    def qs(sc):
        if W is None:
            return ({k: sc["geo_ok"][k] & (sc["avail"][k] >= Z3.MIN_TERMS) for k in NAMES},
                    {k: np.zeros(len(sc["g"])) for k in NAMES})
        S = {k: Z3v3.score_of(sc["terms_by"][k], W[k]["weights"]) for k in NAMES}
        return ({k: sc["geo_ok"][k] & (sc["avail"][k] >= Z3.MIN_TERMS) & (S[k] >= W[k]["theta"]) for k in NAMES}, S)

    recs, trs = {}, []
    scB = grid4(F["BTC"], None)
    n = len(scB["g"])
    qB, SB_ = qs(scB)
    chB = choose4(scB, qB, SB_, np.ones(n, bool), np.ones(n, bool))
    trB, recs["BTC"] = run5(F["BTC"], scB, chB, t_lo, t_hi, Z2.STACK, Z2.DUP_ATR1)
    trs.append(trB)
    ref = Z2.btc_reference(trB, scB["g"], E.asof(scB["g"], F["BTC"]["ts"], btc_dir))
    R = np.vstack([E.asof(scB["g"], rs1["_bt"], rs1["_rs"][s]) for s in ALTS])
    okr = np.all(np.isfinite(R), axis=0)
    order = np.argsort(-np.nan_to_num(R, nan=-1e9), axis=0, kind="stable")
    for j, s in enumerate(ALTS):
        scA = grid4(F[s], btc_dir)
        qA, SA = qs(scA)
        allowed = np.where(~okr, 0.0, np.where(order[0] == j, ref, np.where(order[2] == j, -ref, 0.0)))
        al = E.asof(scA["g"], scB["g"], allowed)
        fr = E.asof(scA["g"], scB["g"], (ref == 0).astype(float)) == 1.0
        chA = choose4(scA, qA, SA, fr | (al == 1), fr | (al == -1))
        trA, recs[s] = run5(F[s], scA, chA, t_lo, t_hi, Z2.STACK, Z2.DUP_ATR1)
        trs.append(trA)
    tr = pl.concat([x for x in trs if x.height]) if any(x.height for x in trs) else pl.DataFrame()
    return tr, recs


def report(tag: str, tr: pl.DataFrame, recs: dict) -> float:
    print(f"\n=== {tag} ===")
    if not tr.height:
        print("  거래 없음")
        return float("nan")

    def pr(key: str, frame: pl.DataFrame) -> None:
        s_ = Z3.stats(frame["r"].to_numpy())
        if s_["n"]:
            print(f"  {key:8s} n {s_['n']:5d} 평균 {s_['mean']:+.3f}R t {s_['t']:+.2f} 승률 {s_['win']:.0%} 합계 {s_['sum']:+.1f}R 상위1%뺀평균 {s_['mean_ex_top1']:+.3f}R")
    tr = tr.with_columns(year=pl.from_epoch(pl.col("t").cast(pl.Int64), time_unit="us").dt.year())
    pr("전체", tr)
    for y in sorted(tr["year"].unique().to_list()):
        pr(str(y), tr.filter(pl.col("year") == y))
    for k in NAMES:
        pr(k, tr.filter(pl.col("scenario") == k))
    for s in SYMS:
        pr(s, tr.filter(pl.col("sym") == s))
    print("  다리:", tr.group_by(["scenario", "legs"]).agg(pl.len(), pl.col("r").mean().round(3)).sort(["scenario", "legs"]).rows())
    o = Z3.portfolio(recs, 0.01)
    print(f"  포트폴리오 위험 1 %: 배수 ×{o['eq']:.2f} · MTM 낙폭 {o['mdd']:.1%} · 최대 총 레버리지 {o['lev_max']:.1f}배")
    return float(tr["r"].mean())


def main() -> None:
    os.makedirs(Z3.OUT, exist_ok=True)
    gctx = V.global_context()
    t0 = time.time()
    FA = {s: Z3.features(s, "A", gctx) for s in SYMS}
    btc_dir = FA["BTC"]["dir"].astype(float)
    ev = pl.concat([training_events(FA[s], grid4(FA[s], None if s == "BTC" else btc_dir)) for s in SYMS], how="diagonal")
    ev.write_parquet(os.path.join(Z3.OUT, "v4_train_events.parquet"))
    W = fit(ev)
    with open(WEIGHTS, "w", encoding="utf-8") as fh:
        json.dump(W, fh, ensure_ascii=False, indent=1)
    print("\n=== 학습 결과(고정) ===")
    for k in NAMES:
        nz = {a: round(b, 2) for a, b in W[k]["weights"].items() if b}
        print(f"  {k}: 학습 {W[k]['n_train']}건 평균 {W[k]['train_mean_r']:+.3f}R · 문턱 {W[k]['theta']:.3f} · 가중 {nz}")
    res, out = {}, []
    for arm, w_ in (("문 있음", W), ("문 없음", None)):
        tr, rc = engine(FA, w_, *TESTS["A2"][1:])
        res[(arm, "A2")] = report(f"{arm} · 시험 A2 (2024-01 ~ 2025-09-11)", tr, rc)
        out.append(tr.with_columns(window=pl.lit("A2"), arm=pl.lit(arm)))
    del FA
    FB = {s: Z3.features(s, "B", gctx) for s in SYMS}
    for arm, w_ in (("문 있음", W), ("문 없음", None)):
        tr, rc = engine(FB, w_, *TESTS["B"][1:])
        res[(arm, "B")] = report(f"{arm} · 시험 B (2026-05-15 ~ 10-27)", tr, rc)
        out.append(tr.with_columns(window=pl.lit("B"), arm=pl.lit(arm)))
    pl.concat([x for x in out if x.height], how="diagonal").write_parquet(os.path.join(Z3.OUT, "trades_v4_test.parquet"))
    print()
    for arm in ("문 있음", "문 없음"):
        a, b = res[(arm, "A2")], res[(arm, "B")]
        print(f"판정(사전 고정) {arm}: A2 {a:+.3f}R · B {b:+.3f}R → {'통과(섀도우 후보)' if a > 0 and b > 0 else '불합격'}")
    print(f"{time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
