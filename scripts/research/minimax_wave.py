"""MiniMax 전략 — WAVE-9 (파동 정합) (2026-10-22). 테르디엔을 쓰지 않는 독립 전략 [전략 코어].

■ 컨셉 (저장소 기존 전략과 다른 지점)
  저장소의 신호는 전부 "한 봉 이벤트"(돌파 봉·패턴 봉)다 → 진입가가 이미 움직인 뒤.
  WAVE-9 는 **다리 구조**를 다룬다. 3개 패밀리:
    W1 임펄스풀백 : 4H 에서 L bars 안의 m_imp·ATR 임펄스를 찾고, 그 다리의 **되돌림 n/m 지점**에
                    대기 지정(maker) → 체결 시 진입. 진입가가 구조적으로 싸다.
    W2 정합돌파   : 4H Donchian(20) 돌파 즉시진입 + MACD 방향 일치(내 구성).
                    저장소에서 가장 견고한 원시(43/48 셀 양구간 양수)를 '참고'해 재구성.
    W3 유량반전   : 4H 종가가 20봉 극값 25% 이내 + OI 24h 감소(군집 이탈) + 펀딩 내방향 군집 아님
                    → 군집이 빠지는 자리 반등.
  공통 규칙(전부 사전 등록):
    손절  구조적(다리 저점/고점 ∓0.25ATR, [1,4]ATR 클램프)
    익절  3R, +1.5R 이후 peak 에서 2·ATR 볼 트레일
    점유  (종목, 패밀리)별 1포지션 → 패밀리 간 겹침 허용(독립 가정)
    정합  체결 시점 TIDE9(9축 힘의 합, 방향정렬) > 0 일 때만 진입
    물량  clip(1 + λ·TIDE9_side, 0, 2) × clip(σ_ref/σ_i, 0.3, 2)

Usage: py -3.12 scripts/research/minimax_wave.py [scan|portfolio|robust|all]
"""
import json
import os
import sys

import numpy as np
import polars as pl
from numba import njit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
import portfolio_eval as PE
import tide_panel as TP
import trend_scan as TS
from trend_scan2 import COST, SLIP

US = lambda d: int(np.datetime64(d, "us").astype(np.int64))
H = 3600 * 10**6
DAY = 24 * H
SYMBOLS = ["BTC", "ETH", "SOL", "XRP"]
DISCOVERY = (US("2022-08-01"), US("2023-12-31"))
VALIDATION = (US("2024-01-01"), US("2025-03-26"))
OOS = (US("2023-02-01"), US("2025-03-26"))
WIN_2026 = (US("2026-05-15"), US("2026-10-19"))
MAX_HOLD_MIN = 60 * 24 * 60

# 사전 등록 파라미터
F_LIST = (1 / 3, 0.5)          # W1 되돌림 분수
P_LIST = (6, 12)              # W1 되돌림 대기 bars
L_MAX = 20                    # W1 임펄스 다리 최대 bars
M_IMP = (1.2, 1.6)            # W1 임펄스 최소 크기(ATR 배)
DON_N = 20                    # W2 Donchian bars
TRAIL_AT = 1.5
TRAIL_DIST = 2.0
TARGET_R = 3.0
LAMBDA = 1.0
RISK = {"WAVE": 0.01}
FAMILIES = ("W1", "W2", "W3")
CROWD_MAX = 0.8               # 펀딩 군집 판정(방향 정렬 백분위 0.8 초과 = 군집)


# --------------------------------------------------------------------------- 청산
@njit(cache=True)
def exit_wave(h, l, c, t, start, entry, long, stop, R, end, trail_at, trail_dist):
    """구조적 손절 + 3R 목표 + 1.5R 이후 peak 추적. (R배수, 종료 index, 사유코드)."""
    s = 1.0 if long else -1.0
    tgt = entry + 3.0 * R * s
    peak = entry
    armed = False
    for i in range(start, end):
        hi = h[i]
        lo = l[i]
        if (lo <= stop) if long else (hi >= stop):
            return (stop - entry) * s / R, i, 0
        if (hi >= tgt) if long else (lo <= tgt):
            return 3.0, i, 1
        if (hi - entry) * s > (peak - entry) * s:
            peak = hi if long else lo
        if (peak - entry) * s / R >= trail_at:
            armed = True
        if armed:
            ts = peak - trail_dist * R if long else peak + trail_dist * R
            stop = max(stop, ts) if long else min(stop, ts)
    return (c[end - 1] - entry) * s / R, end - 1, 2


@njit(cache=True)
def exit_plain(h, l, c, t, start, entry, long, stop, R, end):
    """고정 손절 + 3R 목표 (트레일 없음) — 저장소가 검증한 청산."""
    s = 1.0 if long else -1.0
    tgt = entry + 3.0 * R * s
    for i in range(start, end):
        if (l[i] <= stop) if long else (h[i] >= stop):
            return (stop - entry) * s / R, i, 0
        if (h[i] >= tgt) if long else (l[i] <= tgt):
            return 3.0, i, 1
    return (c[end - 1] - entry) * s / R, end - 1, 2


# --------------------------------------------------------------------------- 심볼 1회 스캔
_SYM_CACHE = {}


def symbol_data(sym):
    """1m·4H 배열을 심볼별로 캐시(격자마다 lak 를 다시 읽지 않도록). 창이 바뀌면 캐시도 분리."""
    key = (sym, E.START, E.END)
    if key in _SYM_CACHE:
        return _SYM_CACHE[key]
    m1 = E.load_1m(sym)
    t, o, h, l, c = (m1[x].to_numpy() for x in ("t", "o", "h", "l", "c"))
    b = E.resample(m1, 240)
    bh, bl, bc, bct = (b[x].to_numpy() for x in ("h", "l", "c", "close_t"))
    atr = E.wilder_atr(b)
    macd = TP.F.macd(bc)
    don_hi = pl.Series(bh).shift(1).rolling_max(DON_N).to_numpy()
    don_lo = pl.Series(bl).shift(1).rolling_min(DON_N).to_numpy()
    fts, frs = TS.load_funding(sym)
    fcum = np.concatenate([[0.0], np.cumsum(frs)])
    data = dict(t=t, o=o, h=h, l=l, c=c, bh=bh, bl=bl, bc=bc, bct=bct, atr=atr, macd=macd,
                don_hi=don_hi, don_lo=don_lo, fts=fts, fcum=fcum)
    _SYM_CACHE[key] = data
    return data


def scan_symbol(sym, f_ret=0.5, p_bars=12, m_imp=1.6, l_max=L_MAX, families=FAMILIES,
                use_gate=True, tide=None, oi_chg=None, fund_crowd=None,
                exit_kind='struct', trail_on=True):
    """패밀리별 설정을 찾아 시뮬레이션한다. 점유 = (종목, 패밀리) 별 1포지션."""
    D = symbol_data(sym)
    t, o, h, l, c = D["t"], D["o"], D["h"], D["l"], D["c"]
    bh, bl, bc, bct, atr, macd = D["bh"], D["bl"], D["bc"], D["bct"], D["atr"], D["macd"]
    don_hi, don_lo, fts, fcum = D["don_hi"], D["don_lo"], D["fts"], D["fcum"]
    start_us = int(np.datetime64(E.START, "us").astype(np.int64))
    busy = {fam: 0 for fam in families}
    rows = []

    def settle(entry, long, R, hit, fam, atr_k):
        st = entry - R if long else entry + R
        if trail_on:
            res, jx, why = exit_wave(h, l, c, t, hit, entry, long, st, R,
                                     min(len(t), hit + MAX_HOLD_MIN), TRAIL_AT, TRAIL_DIST * atr_k)
        else:
            res, jx, why = exit_plain(h, l, c, t, hit, entry, long, st, R, min(len(t), hit + MAX_HOLD_MIN))
        jx4 = int(np.searchsorted(bct, t[jx], side="right"))
        busy[fam] = int(bct[min(jx4, len(bct) - 1)])
        cost = 2 * COST * entry / R
        a0 = int(np.searchsorted(fts, t[hit], side="right"))
        a1 = int(np.searchsorted(fts, t[jx], side="right"))
        fund = (fcum[a1] - fcum[a0]) * entry / R
        cost += fund if long else -fund
        rows.append(dict(sym=sym, fam=fam, t=int(t[hit]), t_exit=int(t[jx]), net=float(res - cost),
                         stop_pct=float(R / entry), long=bool(long), atr=float(atr_k),
                         exit_reason=int(why)))

    for k in range(40, len(bc)):
        if bct[k] < start_us or not (atr[k] > 0):
            continue
        i0 = int(np.searchsorted(t, bct[k], side="left"))
        if i0 >= len(t) - 2:
            continue
        # ---------------- W1: 임펄스 → 되돌림 n/m 대기
        if "W1" in families and bct[k] >= busy["W1"]:
            best = None
            for L in range(3, l_max + 1):
                j = k - L
                if j < 0 or not (atr[j] > 0):
                    continue
                move = bc[k] - bc[j]
                if abs(move) < m_imp * atr[k]:
                    continue
                if best is None or abs(move) > abs(best[1]):
                    best = (j, move, bl[j:k + 1].min(), bh[j:k + 1].max())
            if best is not None:
                j, move, leg_lo, leg_hi = best
                long = move > 0
                if np.sign(macd[k]) == (1 if long else -1):
                    size = abs(move)
                    level = (bc[k] - f_ret * size) if long else (bc[k] + f_ret * size)
                    if (long and level > leg_lo) or ((not long) and level < leg_hi):
                        k1 = min(k + p_bars, len(bc) - 1)
                        i1 = int(np.searchsorted(t, bct[k1], side="left"))
                        hit = None
                        for i in range(i0, i1):
                            if long and l[i] <= level:
                                hit = i; break
                            if (not long) and h[i] >= level:
                                hit = i; break
                        if hit is not None:
                            g = tide(sym, int(t[hit]), 1 if long else -1) if (use_gate and tide) else 1.0
                            if g is None or g > 0:
                                entry = level * (1 + SLIP) if long else level * (1 - SLIP)
                                struct = (leg_lo - 0.25 * atr[k]) if long else (leg_hi + 0.25 * atr[k])
                                d = (entry - struct) if long else (struct - entry)
                                R = float(np.clip(d, 1.0 * atr[k], 4.0 * atr[k])) if exit_kind == 'struct' else float(2.0 * atr[k])
                                settle(entry, long, R, hit, "W1", atr[k])
                                continue
        # ---------------- W2: Donchian(20) 돌파 + MACD 정합, 즉시 진입
        if "W2" in families and bct[k] >= busy["W2"]:
            sgn = 1 if bc[k] > don_hi[k] else (-1 if bc[k] < don_lo[k] else 0)
            if sgn != 0 and np.sign(macd[k]) == sgn:
                long = sgn > 0
                leg_lo = bl[max(0, k - DON_N):k + 1].min()
                leg_hi = bh[max(0, k - DON_N):k + 1].max()
                entry = o[i0] * (1 + SLIP) if long else o[i0] * (1 - SLIP)
                struct = (leg_lo - 0.25 * atr[k]) if long else (leg_hi + 0.25 * atr[k])
                d = (entry - struct) if long else (struct - entry)
                R = float(np.clip(d, 1.0 * atr[k], 4.0 * atr[k])) if exit_kind == 'struct' else float(2.0 * atr[k])
                g = tide(sym, int(t[i0]), 1 if long else -1) if (use_gate and tide) else 1.0
                if g is None or g > 0:
                    settle(entry, long, R, i0, "W2", atr[k])
                    continue
        # ---------------- W3: 유량 정합 반전 (20봉 극값 25% 이내 + OI 감소 + 펀딩 비군집)
        if "W3" in families and bct[k] >= busy["W3"] and oi_chg is not None and fund_crowd is not None:
            rng = max(don_hi[k] - don_lo[k], 1e-12)
            pos_lo = (bc[k] - don_lo[k]) / rng < 0.25
            pos_hi = (don_hi[k] - bc[k]) / rng < 0.25
            for long, ok in ((True, pos_lo), (False, pos_hi)):
                if not ok:
                    continue
                oc = oi_chg(sym, int(bct[k]))
                if oc is None or oc > 0:
                    continue
                fc = fund_crowd(sym, int(bct[k]), 1 if long else -1)
                if fc is None or fc > CROWD_MAX:
                    continue
                entry = o[i0] * (1 + SLIP) if long else o[i0] * (1 - SLIP)
                leg_lo = bl[max(0, k - DON_N):k + 1].min()
                leg_hi = bh[max(0, k - DON_N):k + 1].max()
                struct = (leg_lo - 0.25 * atr[k]) if long else (leg_hi + 0.25 * atr[k])
                d = (entry - struct) if long else (struct - entry)
                R = float(np.clip(d, 1.0 * atr[k], 4.0 * atr[k])) if exit_kind == 'struct' else float(2.0 * atr[k])
                settle(entry, long, R, i0, "W3", atr[k])
                break
    return rows


def scan_patterns(sym, patterns, use_gate=True, tide=None, exit_kind="atr2", trail_on=False,
                  fam="W4", stop_fixed=False):
    """W4/W5 — 저장소 패턴 계열을 **내 방식**으로 재시뮬레이션:
    진입=다음 1m open, 손절=패턴 base(구조적 저/고점) ∓0.25ATR 또는 고정 2ATR, 익절=3R, 선택적 추적.
    점유 = (종목, 패턴 id) 별 1포지션."""
    D = symbol_data(sym)
    t, o, h, l, c = D["t"], D["o"], D["h"], D["l"], D["c"]
    bct, atr, fts, fcum = D["bct"], D["atr"], D["fts"], D["fcum"]
    busy = {}
    rows = []
    for pr in sorted(patterns, key=lambda r: r["t_in"]):
        key = (pr["sym"], pr["id"])
        if key in busy and pr["t_in"] < busy[key]:
            continue
        i0 = int(np.searchsorted(t, pr["t_in"], side="left"))
        if i0 >= len(t) - 2:
            continue
        k = int(np.searchsorted(bct, pr["t_in"], side="right")) - 1
        if k < 0 or not (atr[k] > 0):
            continue
        long = bool(pr["long"])
        g = tide(sym, int(t[i0]), 1 if long else -1) if (use_gate and tide) else 1.0
        if g is None or g <= 0:
            continue
        entry = o[i0] * (1 + SLIP) if long else o[i0] * (1 - SLIP)
        base = pr.get("base")
        if base is None or not np.isfinite(base):
            base = (D["bl"][k] if long else D["bh"][k])
        struct = (base - 0.25 * atr[k]) if long else (base + 0.25 * atr[k])
        d = (entry - struct) if long else (struct - entry)
        R = float(2.0 * atr[k]) if (stop_fixed or exit_kind != "struct") else float(np.clip(d, 1.0 * atr[k], 4.0 * atr[k]))
        st = entry - R if long else entry + R
        if trail_on:
            res, jx, why = exit_wave(h, l, c, t, i0, entry, long, st, R,
                                 min(len(t), i0 + MAX_HOLD_MIN), TRAIL_AT, TRAIL_DIST * atr[k])
        else:
            res, jx, why = exit_plain(h, l, c, t, i0, entry, long, st, R, min(len(t), i0 + MAX_HOLD_MIN))
        jx4 = int(np.searchsorted(bct, t[jx], side="right"))
        busy[key] = int(bct[min(jx4, len(bct) - 1)])
        cost = 2 * COST * entry / R
        a0 = int(np.searchsorted(fts, t[i0], side="right"))
        a1 = int(np.searchsorted(fts, t[jx], side="right"))
        fund = (fcum[a1] - fcum[a0]) * entry / R
        cost += fund if long else -fund
        rows.append(dict(sym=sym, fam=fam, t=int(t[i0]), t_exit=int(t[jx]), net=float(res - cost),
                         stop_pct=float(R / entry), long=long, atr=float(atr[k]), exit_reason=int(why),
                         pid=pr["id"]))
    return rows


# --------------------------------------------------------------------------- 9축 게이트
def make_gate(panel):
    """(sym, t, side) → TIDE9 (방향 정렬, 마지막 4H 격자 ≤ t)."""
    from minimax_tide import attach_terms
    idx = {}
    for r in panel.to_dicts():
        idx.setdefault(r["sym"], ([], []))
        idx[r["sym"]][0].append(r["t"])
        idx[r["sym"]][1].append(r)
    shocks = TP.macro_shocks()
    cache = {}

    def fn(sym, t, side):
        key = (sym, t, side)
        if key in cache:
            return cache[key]
        out = None
        if sym in idx:
            ts, recs = idx[sym]
            j = int(np.searchsorted(np.array(ts), t, side="right")) - 1
            if j >= 0:
                r = dict(recs[j]); r["sl"] = "WAVE"; r["long"] = side > 0
                out = float(attach_terms([r], panel, shocks)[0]["tide"])
        cache[key] = out
        return out
    return fn


def make_panel_fn(panel, col, side_aligned=False):
    """(sym, t[, side]) → 패널 값 (asof). side_aligned 이면 펀딩 백분위를 방향 정렬 군집도로."""
    idx = {}
    for r in panel.to_dicts():
        idx.setdefault(r["sym"], ([], []))
        idx[r["sym"]][0].append(r["t"])
        idx[r["sym"]][1].append(r.get(col))
    cache = {}

    def fn(sym, t, side=1):
        key = (sym, t, side)
        if key in cache:
            return cache[key]
        out = None
        if sym in idx:
            ts, vs = idx[sym]
            j = int(np.searchsorted(np.array(ts), t, side="right")) - 1
            if j >= 0:
                v = vs[j]
                if v is not None and np.isfinite(v):
                    out = float(v)
                    if side_aligned:
                        out = out if side > 0 else 1.0 - out
        cache[key] = out
        return out
    return fn


# --------------------------------------------------------------------------- 평가
def pattern_rows(tag=""):
    """저장소 패턴 계열(17종, BASE/ATR2 손절 + TP3) — W4 에서 내 청산 규칙으로 재시뮬레이션."""
    D = pl.read_parquet(os.path.join(E.OUT, f"signal_mgmt{tag}.parquet"))
    CROSS = ["골든데드크로스|4H|롱", "골든데드크로스|4H|숏"]
    D = D.filter(((pl.col("id").is_in(CROSS)) & (pl.col("stop") == "ATR2")) |
                 ((~pl.col("id").is_in(CROSS)) & (pl.col("stop") == "BASE")))
    D = D.filter((pl.col("mode") == "TP3") & ~pl.col("id").str.starts_with("A|"))
    return D.select(["sym", "id", "t_in", "long", "base", "stop_pct"]).to_dicts()


SHORT_IDS = ["쌍바닥쌍봉|4H|숏", "OI동반돌파|4H|숏", "PIS_SHORT"]


def short_rows(tag=""):
    """상승장 역방향 숏 후보 — BTC 일봉 EMA20>EMA50 인 구간만(저장소가 검증한 필터)."""
    D = pl.read_parquet(os.path.join(E.OUT, f"signal_mgmt{tag}.parquet"))
    D = D.filter(pl.col("id").is_in(SHORT_IDS) & (pl.col("stop") == "ATR2") & (pl.col("mode") == "TP3"))
    return D.select(["sym", "id", "t_in", "long", "base", "stop_pct"]).to_dicts()


def btc_uptrend():
    """BTC 일봉 상승 국면 판정 (EMA20>EMA50)."""
    from dd_analysis import btc_daily_trend
    ct, tr = btc_daily_trend()

    def fn(t):
        j = int(np.searchsorted(ct, t, side="right")) - 1
        return bool(j >= 0 and tr[j] > 0)
    return fn


def build_trades(panel, f_ret, p_bars, m_imp, families, use_gate, exit_kind="atr2", trail_on=False,
                 pat_tag=""):
    gate = make_gate(panel)
    oi = make_panel_fn(panel, "oi_chg")
    fc = make_panel_fn(panel, "fund_pct", side_aligned=True)
    pats = pattern_rows(pat_tag) if ("W4" in families or "W5" in families) else []
    shorts = short_rows(pat_tag) if "W5" in families else []
    up = btc_uptrend() if "W5" in families else None
    rows = []
    for s in SYMBOLS:
        rows += scan_symbol(s, f_ret=f_ret, p_bars=p_bars, m_imp=m_imp, families=families,
                            use_gate=use_gate, tide=gate, oi_chg=oi, fund_crowd=fc,
                            exit_kind=exit_kind, trail_on=trail_on)
        if "W4" in families:
            rows += scan_patterns(s, [p for p in pats if p["sym"] == s], use_gate=use_gate, tide=gate,
                                  exit_kind=exit_kind, trail_on=trail_on, fam="W4")
        if "W5" in families:
            rows += scan_patterns(s, [p for p in shorts if p["sym"] == s and up(p["t_in"])],
                                  use_gate=use_gate, tide=gate, exit_kind=exit_kind, trail_on=trail_on,
                                  fam="W5", stop_fixed=True)
    return rows


QUARTERS = ["2023-02-01", "2023-05-01", "2023-08-01", "2023-11-01", "2024-02-01", "2024-05-01",
            "2024-08-01", "2024-11-01", "2025-02-01", "2025-03-27"]
FAM_IDS = ("W1", "W2", "W3", "W4", "W5")
MY_FEATS = ["t_mom", "t_carry", "t_lev", "t_vol", "t_macro", "t_rank", "t_dealer", "t_other",
            "t_nonrep"]
BASE_FEATS = ["macd_with", "macd_rising", "vwap_with", "adx", "squeeze", "chop", "vol_spike",
              "cvd_with", "taker_ratio", "top_ls_chg", "global_ls", "funding_pct", "xv_fund",
              "xv_oi_chg", "dvol", "dvol_chg", "fear_greed", "stable_30d", "macro_near"]
_BASE_CACHE = {}


def base_features(rows):
    """가격·기술 기반 19개 피처(저장소 feature_scan 와 동일 계산) — 종목별 캐시."""
    import duckdb
    import feature_scan as F
    if not rows:
        return {}
    key = (E.START, E.END)
    if key not in _BASE_CACHE:
        dv = F.load_json_rows(os.path.join(TP.LAKE, "options", "dvol_btc.v1.json"))
        fg = F.load_json_rows(os.path.join(TP.LAKE, "sentiment", "fear_greed.v1.json"))
        st = F.load_json_rows(os.path.join(TP.LAKE, "liquidity", "stablecoin_supply.v1.json"))
        mc = json.load(open(os.path.join(TP.LAKE, "macro", "macro_calendar.v1.json"), encoding="utf-8"))["events"]
        ext = {}
        ext["dvol_t"], ext["dvol_v"] = F.series(dv, "at_us", "close_e8")
        ext["fg_t"], ext["fg_v"] = F.series(fg, "at_us", "value", avail="available_at_us")
        ext["st_t"], ext["st_v"] = F.series(st, "at_us", "total_circulating_usd_e8", avail="available_at_us")
        ext["macro_t"] = np.sort(np.array([e.get("release_at_us") or e.get("at_us") for e in mc], dtype=np.int64))
        _BASE_CACHE[key] = (ext, duckdb.connect())
    ext, con = _BASE_CACHE[key]
    out = {}
    for s in sorted({r["sym"] for r in rows}):
        tr = [dict(r, t=r["t"], t_exit=r["t_exit"], net=r["net"], long=r["long"]) for r in rows if r["sym"] == s]
        for r in F.features_for(s, tr, con, ext):
            out[(r["sym"], int(r["t"]))] = r
    return out


NEW_FEATS = ["cftc_lev", "cftc_lev_chg", "cftc_am", "cftc_am_chg", "liq_long_24h", "liq_short_24h",
             "liq_net_24h", "oi_px_div"]


def new_factors(rows):
    """미사용 데이터 축(CFTC 4 + 청산 4) — new_data_scan 에서 시점 정렬로 부착."""
    import score_wf as W
    if not rows:
        return {}
    rr = [dict(r) for r in rows]
    W.attach_new(rr, "new_data_scan.parquet", NEW_FEATS)
    return {(r["sym"], int(r["t"])): [float(r.get(f"n_{f}") or 0.0) for f in NEW_FEATS] for r in rr}


def my_features(rows, panel, use_base=True, use_new=True, base_subset=None):
    """9축 정합도 항 + (기본 19피처) + (CFTC/청산 8) + 패밀리 원더 + 방향 → 리지드 피처 행렬."""
    from minimax_tide import attach_terms
    terms = attach_terms([dict(r, sl="WAVE") for r in rows], panel, TP.macro_shocks())
    bmap = base_features(rows) if use_base else {}
    nmap = new_factors(rows) if use_new else {}
    bf = base_subset if base_subset is not None else BASE_FEATS
    X, y, t, te, keys = [], [], [], [], []
    for i, (r, tm) in enumerate(zip(rows, terms)):
        v = [float(tm.get(k, 0.0)) for k in MY_FEATS]
        if use_new:
            v += list(nmap.get((r["sym"], int(r["t"])), [0.0] * len(NEW_FEATS)))
        if use_base:
            br = bmap.get((r["sym"], int(r["t"])))
            for k in bf:
                val = br.get(k) if br else None
                v.append(0.0 if val is None or not np.isfinite(float(val)) else float(val))
        v += [1.0 if r.get("fam") == f else 0.0 for f in FAM_IDS]
        v += [1.0 if r.get("long", True) else 0.0]
        X.append(v)
        y.append(float(r["net"]))
        t.append(int(r["t"]))
        te.append(int(r["t_exit"]))
        keys.append((r["sym"], int(r["t"]), r.get("fam", "W"), i))
    return np.array(X, float), np.clip(np.array(y), -1.5, 3.5), np.array(t), np.array(te), keys


def my_z_scores(rows, panel, frozen_until=None, train=None, train_panel=None, feat_kw=None):
    """분기 워크포워드 리지드 — 9축 + (기본 19피처) + (CFTC/청산 8) + 패밀리 + 방향 → z.
    frozen_until 이 주어지면 그 이전 거래로 고정 학습(2026 창용). train 을 주면 학습셋을 따로 준다."""
    from sklearn.linear_model import RidgeCV
    feat_kw = feat_kw or {}
    X, y, t, te, keys = my_features(rows, panel, **feat_kw)
    if train is not None:
        Xt, yt, _, tet, _ = my_features(train, train_panel if train_panel is not None else panel, **feat_kw)
        Xall, yall = np.vstack([Xt, X]), np.concatenate([yt, y])
    else:
        Xall, yall = X, y
    if len(Xall) < 80:
        return {}
    z = {}
    if frozen_until:
        if train is not None:
            tr = np.concatenate([tet < frozen_until, np.ones(len(X), bool)])
        else:
            tr = te < frozen_until
        if tr.sum() < 60:
            return {}
        mu = np.nanmean(Xall[tr], 0); sd = np.nanstd(Xall[tr], 0); sd[sd == 0] = 1
        m = RidgeCV(alphas=np.logspace(-1, 3, 30)).fit(np.nan_to_num((Xall[tr] - mu) / sd), yall[tr])
        s_tr = m.predict(np.nan_to_num((Xall[tr] - mu) / sd))
        smu, ssd = s_tr.mean(), (s_tr.std() or 1.0)
        s = m.predict(np.nan_to_num((X - mu) / sd))
        for i in range(len(keys)):
            z[keys[i]] = float((s[i] - smu) / ssd)
        return z
    for q0, q1 in zip(QUARTERS[:-1], QUARTERS[1:]):
        a, b = US(q0), US(q1)
        tr = (te < a) if train is None else (tet < a)
        if tr.sum() < 60:
            continue
        mu = np.nanmean(Xall[tr], 0); sd = np.nanstd(Xall[tr], 0); sd[sd == 0] = 1
        m = RidgeCV(alphas=np.logspace(-1, 3, 30)).fit(np.nan_to_num((Xall[tr] - mu) / sd), yall[tr])
        s_tr = m.predict(np.nan_to_num((Xall[tr] - mu) / sd))
        smu, ssd = s_tr.mean(), (s_tr.std() or 1.0)
        for i in np.nonzero((t >= a) & (t < b))[0]:
            z[keys[i]] = float((m.predict(np.nan_to_num((X[i:i + 1] - mu) / sd))[0] - smu) / ssd)
    return z


def rows_to_portfolio(rows, panel, lam=LAMBDA, mode="mult", zmap=None):
    """트레이드 행 → 포트폴리오 행 + 물량 배수.
    mode 'mult' : wmul = clip(1 + λ·TIDE9, 0, 2)        (연속 크기 보정)
    mode 'z'    : 종목별 트레일링 표준화 TIDE9 를 z 로 → wmul = clip(1 + 2z, 0, 10)
    mode 'myz'  : **내 리지드 z**(9축+패밀리+방향, 분기 워크포워드) → wmul = clip(1 + 2z, 0, 10)"""
    from minimax_tide import attach_terms
    terms = attach_terms([dict(r, sl="WAVE") for r in rows], panel, TP.macro_shocks())
    by_sym = {}
    for r, t in zip(rows, terms):
        by_sym.setdefault(r["sym"], []).append((int(r["t"]), float(t.get("tide", 0.0))))
    zmap_std = {}
    for sym, lst in by_sym.items():
        lst.sort()
        for i, (tt, v) in enumerate(lst):
            hist = [x[1] for x in lst[max(0, i - 100):i]] or [v]
            m = float(np.mean(hist)); sd = float(np.std(hist)) or 1.0
            zmap_std[(sym, tt, i)] = (v - m) / sd
    out = []
    idx = {}
    for sym, lst in by_sym.items():
        for i, (tt, v) in enumerate(lst):
            idx.setdefault(sym, []).append((tt, i))
    for sym in idx:
        idx[sym].sort()
    counter = {}
    for gi, (r, t) in enumerate(zip(rows, terms)):
        v = float(t.get("tide", 0.0))
        i = counter.get(r["sym"], 0); counter[r["sym"]] = i + 1
        if mode == "myz" and zmap is not None:
            key = (r["sym"], int(r["t"]), r.get("fam", "W"), gi)
            zz = zmap.get(key)
            mult = 1.0 if zz is None else float(np.clip(1.0 + 2.0 * lam * zz, 0.0, 10.0))
        elif mode == "z":
            z = zmap_std.get((r["sym"], int(r["t"]), i), 0.0)
            mult = float(np.clip(1.0 + 2.0 * lam * z, 0.0, 10.0))
        else:
            mult = float(np.clip(1.0 + lam * v, 0.0, 2.0))
        out.append(dict(r, sl="WAVE", z=0.0, wmul=mult, tide=v))
    return out




def portfolio(panel_oos, panel_2026, variants_oos, variants_26, pick=None):
    rows, rows26 = PE.base_rows()
    base = PE.frontier_rows(rows, rows26, PE.RISK_BASE)[0]
    out = [dict(구성="기준 (기록)", 변형="-", 수익=base["수익"], 낙폭=base["낙폭"],
                배율=base["배율"], y2026=base["y2026"], 낙폭2026=base["낙폭2026"])]
    for nm in (pick or list(variants_oos.keys())):
        r1 = rows_to_portfolio(variants_oos.get(nm, []), panel_oos)
        r2 = rows_to_portfolio(variants_26.get(nm, []), panel_2026)
        fr = PE.frontier_rows(r1, r2, RISK)
        if not fr:
            continue
        f = fr[0]
        out.append(dict(구성="WAVE-9", 변형=nm, 수익=f["수익"], 낙폭=f["낙폭"], 배율=f["배율"],
                        y2026=f["y2026"], 낙폭2026=f["낙폭2026"]))
    df = pl.DataFrame(out)
    df.write_csv(os.path.join(E.OUT, "mmx_wave_portfolio.csv"))
    print(df.sort("수익", descending=True).head(25))
    return df


























if __name__ == "__main__":
    main()


__all__ = [n for n in dir() if not n.startswith('_')]
