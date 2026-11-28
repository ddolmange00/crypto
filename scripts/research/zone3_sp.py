"""ZONE3-SP v1 — 상승 장세 지지 눌림 매수 · 4H 스윙 추적 (정민님 2026-10-28). 백테스트와 섀도우 엔진이 함께 쓰는 계산.
규칙 정본 = pipeline/results/session_20261028_zone3_presplit_engine.md §22-2 확정 전략 · 크기 §23-1(20배 고정 · 진입당 증거금 2 % · 3묶음).

compute(sym, f, btc_d1, t_lo) -> 사건 목록(대기 · 열림 · 청산 · 취소 상태 포함). 판단은 그 시점에 마감된 봉만:
  상승 장세(일봉 > EMA50 ∧ 4H trend_dir +1) · 가장 가까운 주요 지지(v2 폭 상한 구간) 위 0.25 ATR1H ~ 1 ATR4H ·
  4시간 고점 대비 < 1.5 ATR1H(느린 눌림) · 같은 구간 24시간에 한 번 · BTC 1년 고점 대비 ≥ −50.7 % · 30일 저점 대비 ≤ +34.7 % ·
  (진입 수수료 + 손절 비용) ÷ 위험 ≤ 0.25 → 지정가 매수 = 구간 상단(24시간, 1 ATR4H 위로 멀어지면 취소) · 손절 = 구간 하단 − 1 ATR1H ·
  +1R 도달 뒤 본전 → 4H 마감마다 확정 4H 스윙 저점 − 0.1 ATR4H 로 올림(올리기만) · 최대 30일.
walk는 연구에 쓴 support_ladder.ladder_t(kind 3, 단 1개)와 같은 판정 순서·비용 — 상태(대기·열림)와 손절선 경로를 더 돌려준다.
"""
from __future__ import annotations

import os
import sys

import numpy as np
import polars as pl
from numba import njit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support_ladder as S  # noqa: E402
import support_ladder_diag as DG  # noqa: E402

Z3, Z5, E = S.Z3, S.Z5, S.E
DAY, MIN = S.DAY, S.MIN
SYMS = S.SYMS
BTC_ATH_MIN, RALLY30_MAX = -0.507, 0.347          # §22-1 (2022-23 사건 1/3 경계)
APPROACH_MIN_ATR1, SLOW_ATR1 = 0.25, 1.5
STOP_ATR1, LIFE_MIN, HOLD_MIN = 1.0, 24 * 60, 30 * 1440
COST_MAX_R = 0.25
BE_R_NEW, BE_OFF_NEW = 2.0, 0.003                 # 정민님 10-29(§37~§41): 전환 시각 뒤 체결 = +2R 도달 → 평단 + 0.3 % 본절(수수료 빼고 이익)
LEVERAGE, MARGIN_FRAC, STACK = 20.0, 0.01, 3       # §23-1 단독 2 % → §26 돌파와 섞을 때 1 %(정민님 10-28 "둘 섞어라", 4기간 모두 어느 한쪽보다 수익 큼)
LIQ_DIST = 0.045                                   # 격리 20배 강제청산 거리(유지증거금 포함 근사) — 손절폭이 이 이상이면 진입 안 함
SPEC = "ZONE3-SP v1 · 상승 장세 지지 눌림 매수 · 지지 상단 지정가 · 손절 하단 − 1 ATR1H · +1R 본전 → 4H 스윙 추적 · 증거금 1 % × 20배 · 3묶음"


@njit(cache=True)
def walk(o, h, l, c, t, j0, top, s0, life, away, hold, through, maker, taker, c4, sw4, t_rule, be_r_new, be_off_new):
    """Status 0 cancelled · 1 pending (armed, unfilled at the data end) · 2 open · 3 closed.
    Returns (status, R, j_fill, j_end, stop_now, breakeven, why 1 stop / 2 stop after breakeven / 5 time, path_j[], path_s[], n_path).
    Same order as support_ladder.ladder_t kind 3 with one rung: cancel check, fill, stop (worse first), breakeven, 4H trail, time.
    Breakeven: fill before t_rule = +1R → entry (research rule); fill at/after t_rule = +be_r_new R → entry × (1 + be_off_new)."""
    n = len(o)
    pj = np.zeros(1024, np.int64)
    ps = np.zeros(1024)
    npth = 0
    s = s0
    Q = 1.0 / (top - s0)
    PQ = 0.0
    pnl = 0.0
    filled = False
    jf = -1
    be = False
    be_r = 1.0
    be_px = top
    q4 = 0
    while q4 < len(c4) and c4[q4] <= t[j0]:
        q4 += 1
    end = min(n, j0 + life)
    for j in range(j0, n):
        if not filled and (j >= end or h[j] >= away):
            return 0, np.nan, -1, j, s, False, 0, pj, ps, npth
        if not filled and l[j] <= top * (1 - through):
            PQ = Q * top
            pnl = -maker * abs(top) * Q
            filled = True
            jf = j
            if t[jf] >= t_rule:
                be_r = be_r_new
                be_px = top * (1.0 + be_off_new)
            pj[0] = j
            ps[0] = s
            npth = 1
        if not filled:
            continue
        if l[j] <= s:
            x = min(s, o[j]) if j > jf else s
            return 3, pnl + Q * x - PQ - taker * abs(x) * Q, jf, j, s, be, 2 if be else 1, pj, ps, npth
        if not be and pnl + Q * h[j] - PQ >= be_r:
            be = True
            if be_px > s:
                s = be_px
                if npth < 1024:
                    pj[npth] = j
                    ps[npth] = s
                    npth += 1
        while q4 < len(c4) and c4[q4] <= t[j] + 60_000_000:
            if be:
                x4 = sw4[q4]
                if x4 == x4 and x4 > s and x4 < c[j]:
                    s = x4
                    if npth < 1024:
                        pj[npth] = j
                        ps[npth] = s
                        npth += 1
            q4 += 1
        if j - jf >= hold:
            x = c[j]
            return 3, pnl + Q * x - PQ - taker * abs(x) * Q, jf, j, s, be, 5, pj, ps, npth
    if filled:
        x = c[n - 1]
        return 2, pnl + Q * x - PQ - taker * abs(x) * Q, jf, n - 1, s, be, 0, pj, ps, npth
    return 1, np.nan, -1, n - 1, s, False, 0, pj, ps, npth


def compute(sym: str, f: dict, btc_d1: dict, t_lo: int, t_hi: int | None = None, t_rule: int = 1 << 62) -> tuple[list[dict], dict]:
    """Every armed ladder from t_lo (arm time) with its state at the end of the loaded data, and the rule state at the last closed 15m bar.
    t_rule = fills at/after this time use the new breakeven (BE_R_NEW · BE_OFF_NEW); default = never (research rule)."""
    m = f["m1"]
    t, o, h, l, c = m["t"], m["o"], m["h"], m["l"], m["c"]
    g = f["bars15"]["close_t"].to_numpy().astype(np.int64)
    px = f["bars15"]["c"].to_numpy()
    a1 = E.asof(g, f["ts"], f["a1"])
    a4 = E.asof(g, f["p4h"]["close_t"], f["p4h"]["atr"])
    zz = Z3.zones_at(g, px, a4, *f["lv"], Z3.LIFE_MAX_US, Z3.MERGE_ATR4, Z3.MAJOR, Z3.SCAN_ATR4, True)
    top, bot = zz[:, 5], zz[:, 4]
    reg = Z5.regime(f, g)
    hi16 = pl.Series(px).rolling_max(16, min_samples=16).to_numpy()
    gmin = np.searchsorted(t, g, side="left")
    c4 = f["p4h"]["close_t"].astype(np.int64)
    sw4 = Z3.trail_line(f["p4h"], f["sw4h"], c4, 1)
    own = DG.d1_series(f)
    btc_ath = E.asof(g, btc_d1["ct"], np.asarray(btc_d1["dist_ath"], float))
    rally = E.asof(g, own["ct"], np.asarray(own["rally30"], float))
    last_bar = int(t[-1]) + MIN
    with np.errstate(invalid="ignore"):
        ok = (np.isfinite(top) & (a1 > 0) & (px - top >= APPROACH_MIN_ATR1 * a1) & (px - top <= a4) & ((hi16 - px) / a1 < SLOW_ATR1)
              & (reg == 1) & (g >= t_lo) & (g <= last_bar))
        excl = ~((btc_ath >= BTC_ATH_MIN) & (rally <= RALLY30_MAX))   # 연구 순서(§22-1·§23): 중복 제거 뒤에 제외 — 제외된 신호도 24시간 자리를 쓴다
        if t_hi is not None:
            ok &= g < t_hi
    out, recent = [], []
    for k in np.flatnonzero(ok):
        j0 = gmin[k]
        if j0 >= len(t):
            continue
        recent = [(tt, z) for tt, z in recent if g[k] - tt < DAY]
        if any(abs(z - top[k]) <= S.Z2.DUP_ATR1 * a1[k] for _, z in recent):
            continue
        recent.append((g[k], top[k]))
        if excl[k]:
            continue
        s0 = bot[k] - STOP_ATR1 * a1[k]
        if (S.MAKER * top[k] + S.TAKER * s0) / max(top[k] - s0, 1e-12) > COST_MAX_R:
            continue
        stop_pct = (top[k] - s0) / top[k]
        st, r, jf, je, sl, be, why, pj, ps, npth = walk(o, h, l, c, t, j0, top[k], s0, LIFE_MIN, top[k] + a4[k], HOLD_MIN,
                                                         S.THROUGH, S.MAKER, S.TAKER, c4, sw4, t_rule, BE_R_NEW, BE_OFF_NEW)
        ev = dict(id=f"SP-{sym}-{int(g[k])}", sym=sym, t_arm=int(g[k]), zone_lo=float(bot[k]), zone_hi=float(top[k]), limit=float(top[k]),
                  stop0=float(s0), stop_pct=float(stop_pct), away=float(top[k] + a4[k]), t_expire=int(g[k]) + LIFE_MIN * MIN,
                  a1=float(a1[k]), a4=float(a4[k]), btc_ath=float(btc_ath[k]), rally30=float(rally[k]),
                  status=("cancelled", "pending", "open", "closed")[st], liq_skip=bool(stop_pct >= LIQ_DIST))
        if st >= 2:
            ev.update(t_fill=int(t[jf]), entry=float(top[k]), r=float(r), sl_now=float(sl), breakeven=bool(be),
                      path=[[int(t[pj[z]]), float(ps[z])] for z in range(npth)])
        if st == 3:
            x = float(min(sl, o[je]) if why in (1, 2) and je > jf else (sl if why in (1, 2) else c[je]))
            ev.update(t_exit=int(t[je]) + MIN, exit_px=x, why={1: "손절", 2: "본전·추적 청산", 5: "30일"}[int(why)])
        if st == 0:
            ev.update(t_cancel=int(t[min(je, len(t) - 1)]) + MIN)
        if st == 2:
            ev.update(mark_px=float(c[je]), t_mark=int(t[je]) + MIN)
        out.append(ev)
    return out, now_state(g, px, top, bot, a1, a4, hi16, reg, btc_ath, rally, last_bar, f)


def now_state(g, px, top, bot, a1, a4, hi16, reg, btc_ath, rally, last_bar, f) -> dict:
    """마지막 마감 15분봉에서 규칙의 각 조건 값과 대기 주문이 없는 이유(데스크·커맨더 표시용, 판단에는 안 씀)."""
    k = int(np.searchsorted(g, last_bar, side="right") - 1)
    if k < 0:
        return dict(reason="자료 없음")
    d1 = f["p1d"]
    up_d1 = E.asof(g[k:k + 1], d1["close_t"], (d1["c"] > Z5.V.ema(d1["c"], 50)).astype(float))[0]
    t4 = E.asof(g[k:k + 1], f["p4h"]["close_t"], f["p4h"]["dir"].astype(float))[0]
    fin = lambda v: float(v) if np.isfinite(v) else None  # noqa: E731
    st = dict(t=int(g[k]), px=float(px[k]), regime=int(reg[k]), d1_above_ema50=bool(up_d1 == 1.0), trend4h=fin(t4),
              zone_lo=fin(bot[k]), zone_hi=fin(top[k]), a1=fin(a1[k]), a4=fin(a4[k]), btc_ath=fin(btc_ath[k]), rally30=fin(rally[k]))
    dist = (px[k] - top[k]) / a1[k] if np.isfinite(top[k]) and a1[k] > 0 else np.nan
    drop = (hi16[k] - px[k]) / a1[k] if a1[k] > 0 else np.nan
    st.update(dist_atr1=fin(dist), drop4h_atr1=fin(drop), reach_atr1=fin(a4[k] / a1[k]) if a1[k] > 0 else None)
    if reg[k] != 1:
        why = f"상승 장세 아님 — 일봉 EMA50 {'위' if up_d1 == 1.0 else '아래'} · 4시간 추세 {'상승' if t4 == 1 else ('하락' if t4 == -1 else '중립')}"
    elif not (np.isfinite(btc_ath[k]) and btc_ath[k] >= BTC_ATH_MIN):
        why = f"BTC 1년 고점 대비 −{abs(100 * btc_ath[k]):.1f}% (기준 −50.7% 이내)"
    elif not (np.isfinite(rally[k]) and rally[k] <= RALLY30_MAX):
        why = f"30일 저점 대비 +{100 * rally[k]:.1f}% 급등 (기준 +34.7% 이하)"
    elif not np.isfinite(top[k]):
        why = "아래 가까운 주요 지지 없음"
    elif dist < APPROACH_MIN_ATR1:
        why = f"지지 구간에 붙음·안쪽 ({dist:.2f} ATR(1시간), 기준 0.25 이상)"
    elif px[k] - top[k] > a4[k]:
        why = f"지지까지 {dist:.1f} ATR(1시간) — {a4[k] / a1[k]:.1f} ATR 안으로 내려오면 지정가"
    elif not drop < SLOW_ATR1:
        why = f"빠른 하락 (4시간 고점 대비 {drop:.1f} ATR(1시간), 기준 1.5 미만)"
    else:
        why = "조건 충족 — 같은 구간 24시간 1회 또는 비용 관문으로 건너뜀"
    st["reason"] = why
    return st


def book(events: list[dict], started_at: int, equity0: float = 10_000.0) -> tuple[list[dict], dict]:
    """Portfolio: up to STACK same-direction campaigns per symbol (open or still pending ladders do not block — only fills),
    20x leverage on MARGIN_FRAC x closed equity at the fill; entries with stop >= LIQ_DIST skipped. Live tally counts fills at or
    after started_at. Returns (taken trades with money fields, tally)."""
    fills = sorted([e for e in events if e["status"] in ("open", "closed") and not e["liq_skip"]], key=lambda e: e["t_fill"])
    open_, taken = {}, []
    for e in fills:
        cur = [te for te in open_.get(e["sym"], []) if te > e["t_fill"]]
        if len(cur) >= STACK:
            open_[e["sym"]] = cur
            continue
        cur.append(e["t_exit"] - MIN if "t_exit" in e else 1 << 62)   # 연구 take()와 같은 기준: 청산 분의 시작에 자리가 빈다
        open_[e["sym"]] = cur
        taken.append(dict(e))
    live = [e for e in taken if e["t_fill"] >= started_at]
    ev = sorted([(e["t_fill"], 0, i) for i, e in enumerate(live)] + [(e["t_exit"] - MIN, 1, i) for i, e in enumerate(live) if e["status"] == "closed"])
    eq, peak, mdd = equity0, equity0, 0.0
    for _, kind, i in ev:
        e = live[i]
        if kind == 0:
            e["margin"] = MARGIN_FRAC * eq
            e["notional"] = LEVERAGE * e["margin"]
            e["risk_money"] = e["notional"] * e["stop_pct"]
        else:
            e["pnl"] = e["risk_money"] * e["r"]
            eq += e["pnl"]
            peak = max(peak, eq)
            mdd = max(mdd, 1 - eq / peak)
    opn = [e for e in live if e["status"] == "open"]
    for e in opn:
        e["pnl_open"] = e["risk_money"] * e["r"]
    cl = np.array([e["r"] for e in live if e["status"] == "closed"])
    t_ = float(cl.mean() / cl.std(ddof=1) * np.sqrt(len(cl))) if len(cl) > 2 and cl.std() > 0 else None
    tally = dict(n=len(cl), avg_r=float(cl.mean()) if len(cl) else None, t=t_, win=float((cl > 0).mean()) if len(cl) else None,
                 equity=eq, equity0=equity0, ret=eq / equity0 - 1, dd_closed_basis=mdd, open=len(opn),
                 open_pnl=float(sum(e["pnl_open"] for e in opn)), margin_used=float(sum(e["margin"] for e in opn)))
    return taken, tally
