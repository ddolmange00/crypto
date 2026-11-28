"""ZONE3 BTC 증거금 사다리 — 배율 고정 · 1·2·3단 증거금 10 / 20 / 40 % (정민님 2026-10-29 "배율 5-10배 고정, 첫 진입 시드 10 %,
두 번째 20 %, 세 번째 40 %, 비트코인으로만 테스트"). 사전 등록 = pipeline/results/session_20261028_zone3_presplit_engine.md §29.

  v4 사다리 4종(BP 돌파 눌림 롱 · SB 지지 분할 롱 · BS 이탈 되돌림 숏 · RF 저항 분할 숏)의 진입·손절·관리 그대로, 크기만 바꾼다:
  단 k 수량 = M[k] × 계좌 × 배율 ÷ 체결가(계좌 = 사다리 시작 때 청산 기준, 복리) · 동시 사다리 1개 · 격리 강제청산 · 8시간 펀딩.
  갈래: 장세 무관(v4 문 없음) · 장세 맞춤(v5 상승 → 롱, 하락 → 숏). 창 = 2022-23 · 2024-25 · 2026(잠금 제외).

Usage (repo root):  python/.venv/Scripts/python.exe -X utf8 scripts/research/zone3_btc_margin.py
"""
from __future__ import annotations

import os
import sys
import time

import numpy as np
import polars as pl
from numba import njit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import zone3v4 as Z4  # noqa: E402
import zone3v5 as Z5  # noqa: E402

Z3v3, Z2, Z3, E, V = Z4.Z3v3, Z4.Z2, Z4.Z3, Z4.E, Z4.V
NAMES, SIDE, H, DAY = Z4.NAMES, Z4.SIDE, Z3.H, Z3.DAY
M = np.array([0.10, 0.20, 0.40])          # 단별 증거금 = 계좌 비율(정민님 10-29)
LEVS = (5.0, 10.0)                        # 배율 고정(정민님 "5-10배")
MMR = 0.005                               # 유지증거금 근사(바이낸스 BTCUSDT 1구간 0.4 % + 청산 수수료 여유)
H8 = 8 * 3600 * 10**6
WINS = (("2022-23", "A", Z3v3.TRAIN), ("2024-25", "A", Z3v3.TESTS["A2"][1:]), ("2026", "B", Z3v3.TESTS["B"][1:]))
COLS = ["t", "t_exit", "r", "legs", "why", "side", "entry", "stop0", "g", "z_near", "z_far", "t1", "atr1", "broke", "tp", "mode", "margin", "liq"]


# ----------------------------------------------------------------------------- simulation (numba)
@njit(cache=True)
def simulate_m(t, o, h, l, c, gmin, gct, is_h, gclose, sig, mode, S0, zn_a, zf_a, t1_a, p1_a, p2_a, p3_a, life_a, exL, exS, a1g, a4g,
              trl, trs, t_lo, t_hi, taker, maker, through, break_wait_us, leg_life_us, ladder_life_us, max_hold_us,
              sb_k, leg3_k, room_k, min_k, away_k, dup_k, K, wq, lev, mmr):
    """zone3v4.simulate5 copy - sizing only: rung k qty = wq[k] / fill price (wq = margin fraction x leverage, equity = 1),
    isolated liquidation at lev (MMR mmr) checked before the stop, trade cols 16 = margin posted, 17 = liquidated.
    Original: v3 simulate4 with a per-signal ladder life (v4 §12); v2 simulate3 with rung 3 = reclaim after the shake-out (v3 §10-1). Up to K same-direction campaigns per symbol. Slot states: 0 empty · 1 continuation leg 1 waiting for the breakout ·
    2 live · 3 fade ladder armed, nothing filled. R units per campaign: budget 1, each rung 1/3 to the stop in force.
    Trades (n, 16) and MTM records (time, trade, cumR, notional R) as zone3.simulate."""
    G, nm = len(gct), len(t)
    trades = np.full((60000, 18), np.nan)
    rec = np.full((8000000, 4), np.nan)
    nt = 0
    nr = 0
    st = np.zeros(K, np.int64)
    md = np.zeros(K, np.int64)
    dd = np.zeros(K)
    Q = np.zeros(K)
    A = np.zeros(K)
    RL = np.zeros(K)
    MG = np.zeros(K)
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
                        q = wq[2] / e3
                        MG[j] += wq[2] / lev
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
                    trades[r, 13] = broke[j]; trades[r, 14] = 1.0 if tpd[j] else 0.0; trades[r, 16] = MG[j]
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
                            q = wq[0] / e
                            MG[j] = wq[0] / lev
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
                        MG[j] = 0.0
                        legs[j] = 0
                        broke[j] = 1.0
                        t_arm[j] = gct[g]
                        life_s[j] = life_a[g]
                        gidx[j] = g
                        st[j] = 3
                        tid[j] = -1
                        if s * (qp[j, 0] - e) >= 0 and s * (e - stop[j]) >= min_k * a1[j]:   # already at the first rung
                            q = wq[0] / e
                            MG[j] = wq[0] / lev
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
                        q = wq[k] / pk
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
                        MG[j] += wq[k] / lev
                        RL[j] -= maker * pk * q
                    act[j, k] = False
            if st[j] == 3:
                continue
            if Q[j] > 0.0:   # isolated liquidation before the stop: lose the remaining margin
                lq = A[j] * (1.0 - d * (1.0 / lev - mmr))
                if (d > 0 and l[i] <= lq and lq > stop[j]) or (d < 0 and h[i] >= lq and lq < stop[j]):
                    RL[j] -= Q[j] * A[j] / lev
                    r = tid[j]
                    trades[r, 1] = t[i]; trades[r, 2] = RL[j]; trades[r, 3] = legs[j]; trades[r, 4] = 7.0
                    trades[r, 13] = broke[j]; trades[r, 14] = 1.0 if tpd[j] else 0.0; trades[r, 16] = MG[j]; trades[r, 17] = 1.0
                    rec[nr, 0] = t[i]; rec[nr, 1] = r; rec[nr, 2] = RL[j]; rec[nr, 3] = 0.0
                    nr += 1
                    st[j] = 0
                    continue
            if (d > 0 and l[i] <= stop[j]) or (d < 0 and h[i] >= stop[j]):
                x = min(stop[j], o[i]) if d > 0 else max(stop[j], o[i])
                RL[j] += d * Q[j] * (x - A[j]) - taker * x * Q[j]
                r = tid[j]
                trades[r, 1] = t[i]; trades[r, 2] = RL[j]; trades[r, 3] = legs[j]; trades[r, 4] = 2.0 if be[j] else 1.0
                trades[r, 13] = broke[j]; trades[r, 14] = 1.0 if tpd[j] else 0.0; trades[r, 16] = MG[j]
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
            trades[r, 13] = broke[j]; trades[r, 14] = 1.0 if tpd[j] else 0.0; trades[r, 16] = MG[j]
            rec[nr, 0] = t[nm - 1]; rec[nr, 1] = r; rec[nr, 2] = RL[j]; rec[nr, 3] = 0.0
            nr += 1
    return trades[:nt], rec[:nr]


def run_m(f: dict, sc: dict, ch: dict, t_lo: int, t_hi: int, lev: float):
    """zone3v4.run5 와 같은 입력 · 동시 사다리 1개 · 증거금 사다리 크기."""
    m = f["m1"]
    t = m["t"]
    g = sc["g"]
    gmin = np.searchsorted(t, g, side="left").astype(np.int64)
    gmin[gmin >= len(t)] = -1
    is_h = (g % H) == 0
    none = np.zeros(len(g), bool)
    tr, rec = simulate_m(t, m["o"], m["h"], m["l"], m["c"], gmin, g, is_h, sc["px"], ch["sig"], ch["mode"], ch["S0"], ch["zn"],
                         ch["zf"], ch["t1"], ch["p1"], ch["p2"], ch["p3"], ch["life"], none, none, sc["a1"], sc["a4"],
                         sc["trl"], sc["trs"], t_lo, t_hi, Z3.TAKER, Z3.MAKER, Z3.THROUGH, Z3.BREAK_WAIT_H * H,
                         Z3.LEG_LIFE_H * H, Z2.LADDER_LIFE_H * H, Z3.MAX_HOLD_D * DAY, Z3.SB_ATR1, Z3.LEG3_ATR1,
                         Z3.LEG3_ROOM_ATR1, Z3.RISK_MIN_ATR1, Z2.APPROACH_FADE_ATR4, Z2.DUP_ATR1, 1, M * lev, lev, MMR)
    df = pl.DataFrame({c: tr[:, i] for i, c in enumerate(COLS)})
    gi = df["g"].to_numpy().astype(np.int64) if df.height else np.zeros(0, np.int64)
    pk = ch["pick"]
    return df.with_columns(scenario=pl.Series([NAMES[pk[i]] if pk[i] >= 0 else "?" for i in gi], dtype=pl.String)), rec


def choose(f: dict, sc: dict, gated: bool) -> dict:
    """BTC 하나: v4 문 없음(gated=False) 또는 v5 장세 맞춤(gated=True)과 같은 선택."""
    n = len(sc["g"])
    rg = Z5.regime(f, sc["g"]) if gated else None
    q = {k: sc["geo_ok"][k] & (sc["avail"][k] >= Z3.MIN_TERMS) & (np.ones(n, bool) if rg is None else (rg == SIDE[k])) for k in NAMES}
    return Z4.choose4(sc, q, {k: np.zeros(n) for k in NAMES}, np.ones(n, bool), np.ones(n, bool))


def account(tr: pl.DataFrame, rec: np.ndarray, fa: np.ndarray, fv: np.ndarray) -> tuple[pl.DataFrame, dict]:
    """동시 1개라 거래가 겹치지 않는다(거래 번호 = 시간 순서) → 순서대로 복리.
    펀딩 = 8시간 정각마다 −방향 × 명목 × 펀딩비. MTM 낙폭 = 시가평가 계좌(펀딩 포함)."""
    side = tr["side"].to_numpy()
    raw = tr["r"].to_numpy()
    rec = rec[np.argsort(rec[:, 0], kind="stable")]
    ids = rec[:, 1].astype(np.int64)
    eq, peak, mdd, fund, eq0s = 1.0, 1.0, 0.0, [], []
    for i in range(tr.height):
        rows = rec[ids == i]
        fs = 0.0
        if len(rows):
            tt = rows[:, 0].astype(np.int64)
            _, first = np.unique(tt, return_index=True)
            once = np.zeros(len(rows), bool)
            once[first] = True
            on8 = (tt % H8 == 0) & (rows[:, 3] > 0) & once
            rate = np.nan_to_num(E.asof(tt, fa, fv))
            cum_f = np.cumsum(np.where(on8, -side[i] * rows[:, 3] * rate, 0.0))
            fs = float(cum_f[-1])
            mtm = eq * (1.0 + rows[:, 2] + cum_f)
            pk = np.maximum.accumulate(np.concatenate([[peak], mtm]))[1:]
            mdd = max(mdd, float(np.max(1.0 - mtm / pk)))
            peak = float(pk[-1])
        eq0s.append(eq)
        fund.append(fs)
        eq = max(eq * (1.0 + raw[i] + fs), 0.0)
        peak = max(peak, eq)
        mdd = max(mdd, 1.0 - eq / peak)
    tr = tr.with_columns(fund=pl.Series(fund), eq0=pl.Series(eq0s)).with_columns(ra=pl.col("r") + pl.col("fund"))
    return tr, dict(ret=eq - 1.0, mdd=mdd)


def report(tag: str, tr: pl.DataFrame, o: dict, lev: float) -> None:
    if not tr.height:
        print(f"  {tag}: 거래 없음")
        return
    ra = tr["ra"].to_numpy()
    roe = ra.sum() / tr["margin"].sum()   # 손익 합 ÷ 낸 증거금 합
    dist = np.abs(tr["entry"].to_numpy() - tr["stop0"].to_numpy()) / tr["entry"].to_numpy()
    print(f"  {tag}: {tr.height}건 · 승률 {np.mean(ra > 0):.0%} · 복리 {100 * o['ret']:+,.1f}% · MTM 최대 낙폭 {100 * o['mdd']:.1f}% · "
          f"강제청산 {int(np.nansum(tr['liq'].to_numpy()))}건 · 거래당 계좌 {100 * ra.mean():+.2f}% · 증거금 대비(평단 × {lev:.0f}배) {100 * roe:+.2f}% · "
          f"최악 {100 * ra.min():+.1f}% · 최고 {100 * ra.max():+.1f}% · 펀딩 합 {100 * tr['fund'].sum():+.2f}%p · "
          f"1단 손절거리 중앙 {100 * np.median(dist):.2f}% 최대 {100 * dist.max():.2f}%", flush=True)
    for k in NAMES:
        x = tr.filter(pl.col("scenario") == k)
        if x.height:
            print(f"      {k}: {x.height}건 · 승률 {np.mean(x['ra'].to_numpy() > 0):.0%} · 거래당 계좌 {100 * x['ra'].mean():+.2f}% · 합 {100 * x['ra'].sum():+.1f}%")
    lg = tr.group_by("legs").agg(pl.len().alias("n"), (100 * pl.col("ra").mean()).round(2).alias("avg"),
                                 (100 * pl.col("margin")).mean().round(0).alias("mg")).sort("legs").rows()
    print("      단 수별: " + " · ".join(f"{int(a)}단 {b}건 거래당 계좌 {c:+.2f}% 증거금 {d:.0f}%" for a, b, c, d in lg))


def main() -> None:
    t0 = time.time()
    gctx = V.global_context()
    out = []
    for wname, wkey, (lo, hi) in WINS:
        f = Z3.features("BTC", wkey, gctx)
        fa, fv = Z3.Z.load_series("BTC", "funding_1m", "funding_rate_e8", "funding_time")
        fa, fv = np.asarray(fa, np.int64), np.asarray(fv, float)
        sc = Z4.grid4(f, None)
        print(f"\n=== {wname} ({str(np.datetime64(lo, 'us'))[:10]} ~ {str(np.datetime64(hi, 'us'))[:10]}) · 펀딩 {len(fa)}개 중앙 {100 * np.nanmedian(fv):.4f}% ===",
              flush=True)
        for gated in (False, True):
            ch = choose(f, sc, gated)
            for lev in LEVS:
                tr, rec = run_m(f, sc, ch, lo, hi, lev)
                arm = "장세 맞춤" if gated else "장세 무관"
                if not tr.height:
                    print(f"  {arm} · {lev:.0f}배: 거래 없음")
                    continue
                tr, o = account(tr, rec, fa, fv)
                report(f"{arm} · {lev:.0f}배", tr, o, lev)
                out.append(tr.with_columns(window=pl.lit(wname), arm=pl.lit(arm), lev=pl.lit(lev), ret=pl.lit(o["ret"]), mdd=pl.lit(o["mdd"])))
    pl.concat(out, how="diagonal").write_parquet(os.path.join(Z3.OUT, "btc_margin_trades.parquet"))
    print(f"\n{time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
