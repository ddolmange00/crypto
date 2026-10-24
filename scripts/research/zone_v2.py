"""Zone touch + situational judgment v2 (2026-10-24, 대표님 "ㄱㄱ" on the design
`pipeline/results/session_20261024_zone_judgment_design.md` §3·§5·§6). Offline research only.

What changes against v4 (`zone_signal_study.py` + `zone_meta_label.py`, kept untouched as the baseline):
  F1  weekly bars start Monday 00:00 UTC, monthly bars on calendar months (v4: epoch Thursday weeks).
  F2  volume profile from 1m bars, each bar's volume spread over its [low, high] (v4: 1H close bins).
  F3  value area = expand from the POC to the larger neighbour until 70 % (v4: top-bin set min..max).
  F4  every event carries the BTC state (alts) and its own-vs-BTC relative move.
  New zone families: W1 pivots (k2), previous month high/low, unfilled 1H / 4H FVG edges.
  New features (design §6-1 operators, applied with STANDARD periods only — no per-TF tuning):
    ① divergence vs the last confirmed swing on 1H / 4H / D1 for CVD, OBV, RSI14, MACD(12,26,9) hist, OI
    ② co-movement signs over 6 TF bars (price, OI, CVD, volume)
    ③ slope gap: taker imbalance minus price move over 12 TF bars
    ④ multi-TF agreement: trend direction count over 15m/1H/4H/D1/W1, CVD-divergence count over 1H/4H/D1
    ⑤ relative to BTC: 24h move gap, BTC 4H trend
    plus approach speed and taker delta in the 15 / 60 minutes before the touch, FVG context,
    prior touches of the same level, W1/MO1 trend, LVN at the level.
  Every feature is side-oriented (positive = good for the bounce side) or symmetric; no long/short or
  support/resistance flag goes into the model.
Point in time: an indicator value is the last TF bar CLOSED at or before the touch minute; a swing is
usable after its k right bars closed; FVGs after their third bar closed; nothing from the touch bar on.

Trades are the v4 ones at the 4h scale (fade with 0.01 % trade-through fill, break, reclaim; 2R/3R).

Evaluation (`report`, pre-registered 2026-10-24 before any v2 number):
  feature sets, added cumulatively in this order: V4 (v4's 21 features recomputed on v2 events) ->
  +OFLOW (CVD/OBV/OI relations, approach, pre-touch delta) -> +MOM (RSI/MACD relations) -> +STRUCT
  (FVG, touch count, TF agreement, W1/MO1, LVN, new families, BOS, anchored VWAP, retracement) ->
  +CROSS (BTC) -> +POS (top-trader / account long-short and funding 90-day percentiles) -> +VOLX (BTC
  DVOL percentile/change, realised-minus-implied vol, fear & greed, stablecoins, VIX, S&P, dollar, 10y,
  scheduled macro release in 12h, macro surprise in 24h) -> +TIME (hour, weekend, hours to funding) ->
  finally the 15m-confirmation entry as a 4th trade style (design §6-2 step 4) on the kept set.
  Each set: same HGB and take rule as v4, tests T5 (core DISC -> alt VAL+GAP) and T6 (core DISC+VAL ->
  alt GAP). A group is KEPT only if it raises the taken mean R in BOTH T5 and T6 over the last kept
  set; otherwise it is dropped and the next group is tried on the last kept set.
  T5/T6 data were already used for v4, so this ranks feature groups — it is NOT the final verdict. The
  final kept set gets one judgment later on a new alt basket + live data (design §3-4).

Usage (PowerShell, repo root):
  py -3.12 scripts/research/zone_v2.py build                     (core BTC,ETH,SOL,XRP)
  $env:ZV_SYMS="DOGE,ADA,AVAX,LINK"; py -3.12 scripts/research/zone_v2.py build
  Remove-Item Env:ZV_SYMS; py -3.12 scripts/research/zone_v2.py report
Thresholds marked `# unverified initial` have no evidence yet; the rest cite their source.
"""
from __future__ import annotations

import math
import os
import sys
import time

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import zone_signal_study as Z  # sets EDGE_START/END (2022-03..2026-05-15); reuses trades and loaders
import edge_scan as E

OUT = os.path.join(E.ROOT, "data", "research_v3", "zone_v2")
CORE = ("BTC", "ETH", "SOL", "XRP")
ALT = ("DOGE", "ADA", "AVAX", "LINK")
SYMS = tuple(os.environ.get("ZV_SYMS", ",".join(CORE)).split(","))
MIN = 60_000_000
H = Z.H
DAY = Z.DAY
WINDOWS = Z.WINDOWS  # DISC / VAL / GAP — HOLD is never read here

# trade scale = v4 final (4h): ATR4H stops, 4H-close triggers within 48h, 10-day hold
APPROACH_K, MERGE_MIN, MERGE_ATR = 1.0, 240, 0.5          # v4 values
BREAK_K, SWEEP_PAD, FADE_STOP = 0.25, 0.1, 1.0            # v4 values
TRIGGER_H, BAR_US, MAX_HOLD = 48, 4 * H, 10 * 1440        # v4 4h scale
FINE_STEP = 0.001          # fine log-price bin for 1m volume (0.1 %)  # unverified initial
SHELF_SHARE = Z.SHELF_SHARE
LVN_RATIO = 0.2            # bin volume < 20 % of POC = low-volume node  # unverified initial (정의서 D-1)
FVG_MIN_ATR = 0.1          # FVG width >= 0.1 ATR of its TF  # unverified initial (설계 §4)
SWING_K = {"1h": 4, "4h": 4, "1d": 5, "1w": 2, "15m": 3}  # STRATEGY OBS-03 pivot k
FAMILIES = ("vp30", "vp90", "vp_shelf", "piv_w1", "piv_d1", "piv_4h", "per_d", "per_w", "per_m",
            "ema_4h", "ema_d1", "fvg_1h", "fvg_4h")


# ----------------------------------------------------------------------------- bars
def resample(m1: pl.DataFrame, unit: str) -> pl.DataFrame:
    """OHLCV + taker delta. Fixed units ('15m','1h','4h','1d') on the UTC epoch grid (D1 = 00:00 UTC);
    '1w' Monday 00:00 UTC and '1mo' calendar month (F1). close_t = the next bucket start."""
    dt = pl.from_epoch(pl.col("t"), time_unit="us")
    if unit in ("1w", "1mo"):
        start = dt.dt.truncate(unit)
        nxt = start.dt.offset_by(unit)
        df = m1.with_columns(bt=start.dt.epoch("us"), ct=nxt.dt.epoch("us"))
    else:
        step = {"15m": 15, "1h": 60, "4h": 240, "1d": 1440}[unit] * MIN
        df = m1.with_columns(bt=pl.col("t") // step * step).with_columns(ct=pl.col("bt") + step)
    return (df.group_by("bt", maintain_order=True)
            .agg(pl.col("o").first(), pl.col("h").max(), pl.col("l").min(), pl.col("c").last(), pl.col("v").sum(),
                 pl.col("tb").sum(), pl.col("ct").first())
            .rename({"bt": "t", "ct": "close_t"})
            .with_columns(delta=2 * pl.col("tb") - pl.col("v")))


def ema(x: np.ndarray, n: int) -> np.ndarray:
    return E.ema(x, n)


def wilder_rsi(c: np.ndarray, n: int = 14) -> np.ndarray:
    d = np.diff(c, prepend=c[0])
    up, dn = np.maximum(d, 0.0), np.maximum(-d, 0.0)
    au, ad = np.empty_like(c), np.empty_like(c)
    au[0], ad[0] = up[0], dn[0]
    for i in range(1, len(c)):
        au[i] = au[i - 1] + (up[i] - au[i - 1]) / n
        ad[i] = ad[i - 1] + (dn[i] - ad[i - 1]) / n
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(ad > 0, 100 - 100 / (1 + au / ad), 100.0)


def trend_dir(c: np.ndarray) -> np.ndarray:
    """v4 4H direction rule (EMA20 vs EMA50 and the EMA20 5-bar slope) on any TF."""
    e20, e50 = ema(c, 20), ema(c, 50)
    slope = e20 - np.concatenate([np.full(5, np.nan), e20[:-5]])
    return np.where((e20 > e50) & (slope > 0), 1.0, np.where((e20 < e50) & (slope < 0), -1.0, 0.0))


# ----------------------------------------------------------------------------- TF indicator panel
def tf_panel(df: pl.DataFrame, oi_a: np.ndarray, oi_v: np.ndarray) -> dict[str, np.ndarray]:
    """Per-bar indicators of one TF (values known at that bar's close)."""
    h, l, c, v, dl = (df[x].to_numpy().astype(float) for x in ("h", "l", "c", "v", "delta"))
    ct = df["close_t"].to_numpy()
    macd = ema(c, 12) - ema(c, 26)
    obv_step = np.sign(np.diff(c, prepend=c[0])) * v
    return {"close_t": ct, "h": h, "l": l, "c": c, "v": v, "atr": E.wilder_atr(df),
            "cvd": np.cumsum(dl), "cumv": np.cumsum(v), "obv": np.cumsum(obv_step),
            "rsi": wilder_rsi(c), "macd_h": macd - ema(macd, 9), "dir": trend_dir(c),
            "oi": Z.asof_avail(oi_a, oi_v, ct)}


def swing_index(p: dict, k: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Confirmed swing lows / highs: (bar index, available_from) — usable after the k-th right bar closed."""
    h, l, ct = p["h"], p["l"], p["close_t"]
    lo_i, lo_t, hi_i, hi_t = [], [], [], []
    for i in range(k, len(h) - k):  # strictly beyond the k left bars, not exceeded by the k right bars (no flat-tie swings)
        if l[i] < l[i - k:i].min() and l[i] <= l[i + 1:i + k + 1].min():
            lo_i.append(i); lo_t.append(ct[i + k])
        if h[i] > h[i - k:i].max() and h[i] >= h[i + 1:i + k + 1].max():
            hi_i.append(i); hi_t.append(ct[i + k])
    return np.array(lo_i, dtype=np.int64), np.array(lo_t, dtype=np.int64), np.array(hi_i, dtype=np.int64), np.array(hi_t, dtype=np.int64)


def last_closed(ct: np.ndarray, ts: np.ndarray) -> np.ndarray:
    """Index of the last bar closed at or before each time (-1 = none)."""
    return np.searchsorted(ct, ts, side="right") - 1


def divergence_features(p: dict, sw: tuple, ts: np.ndarray, px: np.ndarray, side: np.ndarray, tag: str) -> dict[str, np.ndarray]:
    """Operator ①: touch price vs the last confirmed swing extreme on the touch side, and each indicator
    now vs at that swing. Side-oriented: support tests compare with the last swing LOW, resistance with
    the last swing HIGH; positive values favour the bounce."""
    lo_i, lo_t, hi_i, hi_t = sw
    now = last_closed(p["close_t"], ts)
    out = {k: np.full(len(ts), np.nan) for k in (
        f"px_vs_swing_{tag}", f"cvd_div_{tag}", f"obv_div_{tag}", f"rsi_div_{tag}", f"macd_div_{tag}", f"oi_div_{tag}",
        f"cvd_divflag_{tag}", f"rsi_divflag_{tag}", f"macd_divflag_{tag}")}
    for j in range(len(ts)):
        s, n = side[j], now[j]
        if n < 0:
            continue
        if s == 1:
            q = np.searchsorted(lo_t, ts[j], side="right") - 1
            if q < 0:
                continue
            r = lo_i[q]; ref = p["l"][r]
        else:
            q = np.searchsorted(hi_t, ts[j], side="right") - 1
            if q < 0:
                continue
            r = hi_i[q]; ref = p["h"][r]
        a = p["atr"][n]
        if not (a > 0) or r >= n:
            continue
        beyond = s * (px[j] - ref) / a          # < 0: the touch makes a new extreme past the swing
        vol = p["cumv"][n] - p["cumv"][r]
        cvd = s * (p["cvd"][n] - p["cvd"][r]) / vol if vol > 0 else np.nan   # net taker flow since swing, bounce side +
        obv = s * (p["obv"][n] - p["obv"][r]) / vol if vol > 0 else np.nan
        rsi = s * (p["rsi"][n] - p["rsi"][r])
        mac = s * (p["macd_h"][n] - p["macd_h"][r]) / a
        oi_ref = p["oi"][r]
        oi = p["oi"][n] / oi_ref - 1.0 if oi_ref > 0 else np.nan
        out[f"px_vs_swing_{tag}"][j] = beyond
        out[f"cvd_div_{tag}"][j], out[f"obv_div_{tag}"][j] = cvd, obv
        out[f"rsi_div_{tag}"][j], out[f"macd_div_{tag}"][j], out[f"oi_div_{tag}"][j] = rsi, mac, oi
        newx = beyond < 0
        out[f"cvd_divflag_{tag}"][j] = float(newx and cvd > 0)   # regular divergence: new extreme, flow disagrees
        out[f"rsi_divflag_{tag}"][j] = float(newx and rsi > 0)
        out[f"macd_divflag_{tag}"][j] = float(newx and mac > 0)
    return out


def comove_features(p: dict, ts: np.ndarray, side: np.ndarray, tag: str, w: int = 6, w2: int = 12) -> dict[str, np.ndarray]:
    """Operators ② (signs over w bars) and ③ (taker imbalance minus price move over w2 bars)."""
    n = last_closed(p["close_t"], ts)
    ok = n >= w2
    nn = np.where(ok, n, 0)
    c, a = p["c"], p["atr"]
    with np.errstate(divide="ignore", invalid="ignore"):
        dpx = side * np.sign(c[nn] - c[nn - w])
        doi = np.sign(p["oi"][nn] / p["oi"][nn - w] - 1.0)
        dcvd = side * np.sign(p["cvd"][nn] - p["cvd"][nn - w])
        dvol = np.sign(p["cumv"][nn] - p["cumv"][nn - w] - (p["cumv"][nn - w] - p["cumv"][np.maximum(nn - 2 * w, 0)]))
        imb = side * (p["cvd"][nn] - p["cvd"][nn - w2]) / (p["cumv"][nn] - p["cumv"][nn - w2])
        mv = side * (c[nn] - c[nn - w2]) / a[nn]
    res = {f"dpx_{tag}": dpx, f"doi_{tag}": doi, f"dcvd_{tag}": dcvd, f"dvol_{tag}": dvol,
           f"slopegap_{tag}": imb - np.tanh(mv / 3.0), f"imb12_{tag}": imb}
    return {k: np.where(ok, v, np.nan) for k, v in res.items()}


# ----------------------------------------------------------------------------- volume profile (F2, F3)
def daily_fine_hist(t: np.ndarray, l: np.ndarray, h: np.ndarray, v: np.ndarray, day_close: np.ndarray):
    """Per UTC day: (first fine bin, volume array) of 1m volume spread uniformly over each bar's [low, high]
    on a log-price grid of FINE_STEP."""
    out = []
    starts = np.searchsorted(t, day_close - DAY, side="left")
    ends = np.searchsorted(t, day_close, side="left")
    for s, e in zip(starts, ends):
        if e <= s:
            out.append((0, np.zeros(0))); continue
        lo = np.floor(np.log(l[s:e]) / FINE_STEP).astype(np.int64)
        hi = np.floor(np.log(h[s:e]) / FINE_STEP).astype(np.int64)
        b0, b1 = int(lo.min()), int(hi.max())
        arr = np.zeros(b1 - b0 + 1)
        width = hi - lo + 1
        vv = v[s:e] / width
        for a_, b_, x in zip(lo - b0, hi - b0, vv):
            arr[a_:b_ + 1] += x
        out.append((b0, arr))
    return out


def value_area(hist: np.ndarray, poc: int, share: float = 0.70) -> tuple[int, int]:
    """Standard VA: start at the POC, add the larger neighbouring bin until `share` of the volume."""
    total, lo, hi = hist.sum(), poc, poc
    acc = hist[poc]
    while acc < share * total and (lo > 0 or hi < len(hist) - 1):
        left = hist[lo - 1] if lo > 0 else -1.0
        right = hist[hi + 1] if hi < len(hist) - 1 else -1.0
        if right >= left:
            hi += 1; acc += hist[hi]
        else:
            lo -= 1; acc += hist[lo]
    return lo, hi


def profile_levels_v2(fine, d1: pl.DataFrame, days: int, tag: str):
    """Levels of a `days`-day 1m-volume profile at each D1 close, plus the profile (for the LVN lookup)."""
    dct = d1["close_t"].to_numpy()
    datr = E.wilder_atr(d1)
    levels, profiles = [], {}
    for k in range(days, len(dct)):
        a = datr[k]
        chunk = [fine[j] for j in range(k - days + 1, k + 1) if len(fine[j][1])]
        if not a > 0 or len(chunk) < days * 0.8:
            continue
        b0 = min(c[0] for c in chunk); b1 = max(c[0] + len(c[1]) for c in chunk)
        dense = np.zeros(b1 - b0)
        for s, arr in chunk:
            dense[s - b0:s - b0 + len(arr)] += arr
        px = np.exp((np.arange(b0, b1) + 0.5) * FINE_STEP)
        b = 0.25 * a
        lo0 = float(px[0])
        hist = np.bincount(((px - lo0) / b).astype(np.int64), weights=dense)
        if not hist.sum() > 0:
            continue
        frm, until = int(dct[k]), int(dct[k]) + DAY
        poc = int(hist.argmax())
        va_lo, va_hi = value_area(hist, poc)
        levels += [(frm, until, lo0 + (poc + 0.5) * b, tag), (frm, until, lo0 + va_lo * b, tag),
                   (frm, until, lo0 + (va_hi + 1) * b, tag)]
        thr = np.quantile(hist[hist > 0], 0.80)
        i = 0
        while i < len(hist):
            if hist[i] >= thr:
                j = i
                while j + 1 < len(hist) and hist[j + 1] >= thr:
                    j += 1
                if hist[i:j + 1].sum() >= SHELF_SHARE * hist.sum():
                    levels += [(frm, until, lo0 + i * b, "vp_shelf"), (frm, until, lo0 + (j + 1) * b, "vp_shelf")]
                i = j + 1
            else:
                i += 1
        profiles[frm] = (lo0, b, hist)
    return levels, profiles


def lvn_at(profiles: dict, prof_t: np.ndarray, ts: np.ndarray, px: np.ndarray) -> np.ndarray:
    """1.0 when the level sits in a low-volume node of the latest VP30 (bin < LVN_RATIO x POC)."""
    out = np.full(len(ts), np.nan)
    idx = np.searchsorted(prof_t, ts, side="right") - 1
    for j, q in enumerate(idx):
        if q < 0:
            continue
        lo0, b, hist = profiles[int(prof_t[q])]
        k = int(math.floor((px[j] - lo0) / b))
        if 0 <= k < len(hist):
            out[j] = float(hist[k] < LVN_RATIO * hist.max())
    return out


# ----------------------------------------------------------------------------- FVG
def fvg_list(p: dict, life_bars: int):
    """FVGs of one TF: (from_us, until_us, bottom, top, +1 bull / -1 bear). A bull gap (low[i] > high[i-2])
    is filled when a later bar's low reaches high[i-2]; bear mirrored. A gap retires when filled or after
    `life_bars` bars (bounds the touch scan)  # unverified initial life."""
    h, l, ct, a = p["h"], p["l"], p["close_t"], p["atr"]
    gaps = []
    for i in range(2, len(h) - 1):
        for kind, bot, top in ((1, h[i - 2], l[i]), (-1, h[i], l[i - 2])):
            if not top > bot or top - bot < FVG_MIN_ATR * a[i]:
                continue
            seg = slice(i + 1, min(i + 1 + life_bars, len(h)))
            hit = (l[seg] <= bot) if kind == 1 else (h[seg] >= top)
            q = int(np.argmax(hit)) if hit.any() else -1
            until = ct[seg.start + q] if q >= 0 else ct[seg.stop - 1]
            gaps.append((int(ct[i]), int(until), float(bot), float(top), kind))
    return gaps


def fvg_features(gaps: list, ts: np.ndarray, px: np.ndarray, side: np.ndarray, tag: str, leg_us: int) -> dict[str, np.ndarray]:
    """In a same-direction unfilled gap at the touch (support inside a bull gap) and the number of
    opposite gaps created during the approach leg (the last `leg_us`) — one-way pressure."""
    g = np.array([x[:4] + (x[4],) for x in gaps], dtype=float) if gaps else np.zeros((0, 5))
    inside = np.zeros(len(ts)); against = np.zeros(len(ts))
    for j in range(len(ts)):
        live = (g[:, 0] <= ts[j]) & (g[:, 1] > ts[j])
        same = live & (g[:, 4] == side[j]) & (g[:, 2] <= px[j]) & (px[j] <= g[:, 3])
        inside[j] = float(same.any())
        against[j] = float(((g[:, 0] > ts[j] - leg_us) & (g[:, 0] <= ts[j]) & (g[:, 4] == -side[j])).sum())
    return {f"fvg_in_{tag}": inside, f"fvg_against_leg_{tag}": against}


# ----------------------------------------------------------------------------- events
def merge_events(raw, atr_m) -> list[dict]:
    """v4 merge (same side, MERGE_MIN minutes, MERGE_ATR x ATR) with the v2 family list."""
    raw.sort(key=lambda x: x[0])
    events, open_by_side = [], {1: [], -1: []}
    for i, side, px, fam in raw:
        keep = [e for e in open_by_side[side] if i - e["i"] <= MERGE_MIN]
        open_by_side[side] = keep
        hit = next((e for e in keep if abs(e["level"] - px) <= MERGE_ATR * atr_m[i]), None)
        if hit is not None:
            if i == hit["i"]:  # S0 fix: flags only from the touch bar; later touches are future paths — suppress only
                hit[fam] = True
            continue
        e = {"i": i, "side": side, "level": px, **{f: False for f in FAMILIES}}
        e[fam] = True
        events.append(e); keep.append(e)
    return events


def pivots(p: dict, sw: tuple, life_days: int, tag: str):
    lo_i, lo_t, hi_i, hi_t = sw
    return ([(int(t_), int(t_) + life_days * DAY, float(p["l"][i]), tag) for i, t_ in zip(lo_i, lo_t)]
            + [(int(t_), int(t_) + life_days * DAY, float(p["h"][i]), tag) for i, t_ in zip(hi_i, hi_t)])


def period_hl(p: dict, life_days: int, tag: str):
    return [(int(t_), int(t_) + life_days * DAY, float(x), tag) for t_, hh, ll in zip(p["close_t"], p["h"], p["l"]) for x in (hh, ll)]


# ----------------------------------------------------------------------------- global context (design §5: 변동성·거시·심리)
LAKE = os.path.join(E.ROOT, "data", "lake")


def _json_rows(rel: str, key: str = "rows") -> list:
    import json
    path = os.path.join(LAKE, rel)
    if not os.path.exists(path):
        print("context missing (features stay NaN):", rel, flush=True)
        return []
    d = json.load(open(path, encoding="utf-8"))
    return d if isinstance(d, list) else d.get(key, [])


def _series(rows: list, tkey: str, vkey: str, shift_us: int = 0) -> tuple[np.ndarray, np.ndarray]:
    rows = [r for r in rows if r.get(vkey) is not None and r.get(tkey) is not None]
    if not rows:
        return np.array([], np.int64), np.array([])
    t = np.array([int(r[tkey]) + shift_us for r in rows], np.int64)
    v = np.array([float(r[vkey]) for r in rows])
    o = np.argsort(t)
    return t[o], v[o]


def global_context() -> dict:
    """Market-wide series by availability time. DVOL `at_us` is the START of a 1h candle -> +1h
    (10-22 S0-type finding, session_20261022_exit_overlap_tide.md). Macro daily: (obs date, value, available)."""
    g = {"dvol": _series(_json_rows("options/dvol_btc.v1.json"), "at_us", "close_e8", H),
         "fg": _series(_json_rows("sentiment/fear_greed.v1.json"), "available_at_us", "value"),
         "stable": _series(_json_rows("liquidity/stablecoin_supply.v1.json"), "available_at_us", "total_circulating_usd_e8")}
    cal = _json_rows("macro/macro_calendar.v1.json", key="events")
    g["events"] = np.sort(np.array([e.get("release_at_us") or e.get("at_us") for e in cal if (e.get("release_at_us") or e.get("at_us"))], np.int64))
    shocks = [r for r in _json_rows("macro/macro_surprise.v1.json") if r.get("status") == "MEASURED"]
    g["shock"] = _series(shocks, "release_at_us", "z_e8")
    mac = _json_rows("macro/us_macro_daily.v1.json", key="series")
    for sr in mac:
        ob = sorted((o[2], o[1] / 1e8) for o in sr.get("observations", []) if o[1] is not None and o[2] is not None)
        g["m_" + sr["id"]] = (np.array([a for a, _ in ob], np.int64), np.array([b for _, b in ob]))
    return g


def asof_s(ser: tuple, ts: np.ndarray) -> np.ndarray:
    t_, v_ = ser
    return Z.asof_avail(t_, v_, ts) if len(t_) else np.full(len(ts), np.nan)


def rolling_pct(t_: np.ndarray, v_: np.ndarray, ts: np.ndarray, window_us: int) -> np.ndarray:
    """Percentile of the latest available value within the trailing window of its own history."""
    out = np.full(len(ts), np.nan)
    if not len(t_):
        return out
    hi = np.searchsorted(t_, ts, side="right") - 1
    lo = np.searchsorted(t_, ts - window_us, side="left")
    for j in range(len(ts)):
        if hi[j] - lo[j] >= 20:
            out[j] = float((v_[lo[j]:hi[j]] < v_[hi[j]]).mean())
    return out


def context_features(g: dict, ts: np.ndarray, side: np.ndarray, p1h: dict) -> dict[str, np.ndarray]:
    """VOLX group: volatility regime, macro, sentiment (all side-oriented where directional)."""
    F = {}
    dv_now, dv_24 = asof_s(g["dvol"], ts), asof_s(g["dvol"], ts - DAY)
    F["dvol_pct1y"] = rolling_pct(*g["dvol"], ts, 365 * DAY)
    with np.errstate(divide="ignore", invalid="ignore"):
        F["dvol_chg24"] = dv_now / dv_24 - 1.0
        r1 = np.diff(np.log(p1h["c"]), prepend=np.log(p1h["c"][0]))   # first return 0, not NaN (rolling NaN carry)
        rv = pl.Series(r1).rolling_std(24).to_numpy() * math.sqrt(24 * 365) * 100       # annualised %, like DVOL
        F["rv_minus_dvol"] = E.asof(ts, p1h["close_t"], rv) - dv_now / 1e8
        F["fear_greed_side"] = side * (asof_s(g["fg"], ts) - 50.0)
        st_now, st_30 = asof_s(g["stable"], ts), asof_s(g["stable"], ts - 30 * DAY)
        F["stable_30d"] = st_now / st_30 - 1.0
        if "m_VIXCLS" in g:
            F["vix"] = asof_s(g["m_VIXCLS"], ts)
            F["vix_chg5d"] = F["vix"] - asof_s(g["m_VIXCLS"], ts - 7 * DAY)
        for key, name, days in (("m_SP500", "spx_5d_side", 7), ("m_DTWEXBGS", "dxy_20d_side", 28), ("m_DGS10", "us10y_20d_side", 28)):
            if key in g:
                now, past = asof_s(g[key], ts), asof_s(g[key], ts - days * DAY)
                F[name] = side * ((now / past - 1.0) if key != "m_DGS10" else (now - past))
    ev = g["events"]
    k = np.searchsorted(ev, ts, side="left")
    F["macro_next12h"] = np.array([float(q < len(ev) and ev[q] <= t_ + 12 * H) for q, t_ in zip(k, ts)])   # schedule is public in advance
    st_t, st_v = g["shock"]
    q = np.searchsorted(st_t, ts, side="right") - 1
    F["macro_shock24h"] = np.array([abs(st_v[i]) / 1e8 if i >= 0 and ts[j] - st_t[i] <= DAY else 0.0 for j, i in enumerate(q)]) if len(st_t) else np.zeros(len(ts))
    return F


def positioning_features(sym: str, ts: np.ndarray, side: np.ndarray, fu_a: np.ndarray, fu_v: np.ndarray) -> dict[str, np.ndarray]:
    """POS group: crowding. Values = side x (90-day percentile - 0.5): positive = the crowd already leans
    to the bounce side."""
    F = {}
    for col, name in (("top_position_long_short_ratio_e8", "ls_top"), ("global_long_short_ratio_e8", "ls_global")):
        a_, v_ = Z.load_series(sym, "positioning_1m", col, "open_time")
        F[f"{name}_pct_side"] = side * (rolling_pct(a_, v_, ts, 90 * DAY) - 0.5)
        with np.errstate(divide="ignore", invalid="ignore"):
            F[f"{name}_chg24_side"] = side * (Z.asof_avail(a_, v_, ts) / Z.asof_avail(a_, v_, ts - DAY) - 1.0)
    F["funding_pct90_side"] = side * (rolling_pct(fu_a, fu_v, ts, 90 * DAY) - 0.5)
    return F


def structure_extra(p: dict, sw: tuple, ts: np.ndarray, px: np.ndarray, side: np.ndarray, tag: str) -> dict[str, np.ndarray]:
    """STRUCT extras on one TF: last break of structure (close beyond the last confirmed swing high = +1,
    below the last swing low = -1, side-oriented), anchored VWAP from the last swing on the touch side,
    and retracement depth of the leg into the level."""
    lo_i, lo_t, hi_i, hi_t = sw
    n = last_closed(p["close_t"], ts)
    c, a = p["c"], p["atr"]
    cpv = np.cumsum(c * p["v"]); cv = p["cumv"]
    bos = np.full(len(ts), np.nan); avwap = np.full(len(ts), np.nan); retr = np.full(len(ts), np.nan)
    for j in range(len(ts)):
        if n[j] < 1:
            continue
        ql = np.searchsorted(lo_t, ts[j], side="right") - 1
        qh = np.searchsorted(hi_t, ts[j], side="right") - 1
        if ql < 0 or qh < 0:
            continue
        sl, shh = p["l"][lo_i[ql]], p["h"][hi_i[qh]]
        state = 1.0 if c[n[j]] > shh else (-1.0 if c[n[j]] < sl else 0.0)
        bos[j] = side[j] * state
        r = lo_i[ql] if side[j] == 1 else hi_i[qh]
        if r < n[j] and cv[n[j]] > cv[r] and a[n[j]] > 0:
            vw = (cpv[n[j]] - cpv[r]) / (cv[n[j]] - cv[r])
            avwap[j] = side[j] * (px[j] - vw) / a[n[j]]
        rng = shh - sl
        if rng > 0:
            retr[j] = (shh - px[j]) / rng if side[j] == 1 else (px[j] - sl) / rng
    return {f"bos_{tag}": bos, f"avwap_{tag}": avwap, f"retr_{tag}": retr}


def time_features(ts: np.ndarray) -> dict[str, np.ndarray]:
    hour = (ts // H) % 24
    wd = ((ts // DAY) + 3) % 7  # 1970-01-01 = Thursday -> Monday = 0
    return {"hour_sin": np.sin(2 * np.pi * hour / 24), "hour_cos": np.cos(2 * np.pi * hour / 24),
            "weekend": (wd >= 5).astype(float)}  # hours-to-funding dropped: funding interval differs by symbol (unverified)


def confirm15_trade(t, o, h, l, c, P15: dict, sw15: tuple, i: int, ts_: int, p: float, side: int, atr1h: float):
    """4th style (design §6-2): after the touch, wait up to 24h for a 15m CLOSE beyond the last confirmed
    15m swing on the bounce side (support: above the last swing high = change of character), enter at
    the next 1m open, stop = extreme since the touch -/+ 0.25 x ATR15m, stop 0.3..3 x ATR1H else skip.
    Returns (entry_index, entry, stop) or None."""
    lo_i, lo_t, hi_i, hi_t = sw15
    if side == 1:
        q = np.searchsorted(hi_t, ts_, side="right") - 1
        if q < 0:
            return None
        ref = P15["h"][hi_i[q]]
        if ref <= p:      # review S3-3: a swing high below the touch would "confirm" at the first close
            return None
    else:
        q = np.searchsorted(lo_t, ts_, side="right") - 1
        if q < 0:
            return None
        ref = P15["l"][lo_i[q]]
        if ref >= p:
            return None
    ct15 = P15["close_t"]
    k = int(np.searchsorted(ct15, ts_, side="right"))      # first 15m bar closing after the touch
    ext = p
    while k < len(ct15) and ct15[k] <= ts_ + DAY:
        ext = min(ext, P15["l"][k]) if side == 1 else max(ext, P15["h"][k])
        if (side == 1 and P15["c"][k] > ref) or (side == -1 and P15["c"][k] < ref):
            j = int(np.searchsorted(t, ct15[k], side="left"))
            if j >= len(t):
                return None
            pad = 0.25 * P15["atr"][k]
            stop = ext - pad if side == 1 else ext + pad
            ent = o[j]
            risk = (ent - stop) if side == 1 else (stop - ent)
            if not (0.3 * atr1h <= risk <= 3.0 * atr1h):
                return None
            return j, ent, stop
        k += 1
    return None


def btc_context() -> dict:
    m1 = E.load_1m("BTC").filter(pl.col("t") < WINDOWS["GAP"][1])
    h4, h1 = resample(m1, "4h"), resample(m1, "1h")
    c1 = h1["c"].to_numpy()
    return {"ct4": h4["close_t"].to_numpy(), "dir4": trend_dir(h4["c"].to_numpy()),
            "ct1": h1["close_t"].to_numpy(), "ret24": c1 / np.concatenate([np.full(24, np.nan), c1[:-24]]) - 1.0}


def build(sym: str, btc: dict, gctx: dict) -> pl.DataFrame:
    t0 = time.time()
    m1 = E.load_1m(sym).filter(pl.col("t") < WINDOWS["GAP"][1])
    t, o, h, l, c, v, tb = (m1[x].to_numpy() for x in ("t", "o", "h", "l", "c", "v", "tb"))
    delta = 2 * tb - v
    bars = {u: resample(m1, u) for u in ("15m", "1h", "4h", "1d", "1w", "1mo")}
    oi_a, oi_v = Z.load_series(sym, "open_interest_hist_1m", "sum_open_interest_e8", "open_time")
    fu_a, fu_v = Z.load_series(sym, "funding_1m", "funding_rate_e8", "funding_time")
    P = {u: tf_panel(bars[u], oi_a, oi_v) for u in bars}
    SW = {u: swing_index(P[u], SWING_K[u]) for u in ("15m", "1h", "4h", "1d", "1w")}
    atr_m = E.asof(t, P["4h"]["close_t"], P["4h"]["atr"])                   # trade scale
    atr1h_m = E.asof(t, P["1h"]["close_t"], P["1h"]["atr"])                 # micro scale

    fine = daily_fine_hist(t, l, h, v, P["1d"]["close_t"])
    vp30, prof30 = profile_levels_v2(fine, bars["1d"], 30, "vp30")
    vp90, _ = profile_levels_v2(fine, bars["1d"], 90, "vp90")
    g1, g4 = fvg_list(P["1h"], 30 * 24), fvg_list(P["4h"], 90 * 6)  # 30 / 90-day life
    fvg_lv = ([(a_, b_, x, "fvg_1h") for a_, b_, lo_, hi_, _ in g1 for x in (lo_, hi_)]
              + [(a_, b_, x, "fvg_4h") for a_, b_, lo_, hi_, _ in g4 for x in (lo_, hi_)])
    levels = (vp30 + vp90 + pivots(P["1w"], SW["1w"], 365, "piv_w1") + pivots(P["1d"], SW["1d"], 90, "piv_d1")
              + pivots(P["4h"], SW["4h"], 30, "piv_4h") + period_hl(P["1d"], 1, "per_d") + period_hl(P["1w"], 7, "per_w")
              + period_hl(P["1mo"], 31, "per_m") + fvg_lv)
    raw = Z.collect_touches(t, h, l, c, atr_m, levels)
    for u, n_, fam in (("4h", 20, "ema_4h"), ("4h", 50, "ema_4h"), ("4h", 200, "ema_4h"), ("1d", 50, "ema_d1"), ("1d", 200, "ema_d1")):
        line = E.asof(t, P[u]["close_t"], ema(P[u]["c"], n_))
        ii, ss = Z.find_line_touches(h, l, line, atr_m, APPROACH_K)
        raw += [(int(i), int(s), float(line[i]), fam) for i, s in zip(ii, ss)]
    ev = [e for e in merge_events(raw, atr_m) if WINDOWS["DISC"][0] <= t[e["i"]] < WINDOWS["GAP"][1] and atr_m[e["i"]] > 0]
    if not ev:
        return pl.DataFrame()
    idx = np.array([e["i"] for e in ev]); ts = t[idx]
    side = np.array([e["side"] for e in ev], dtype=float); px = np.array([e["level"] for e in ev])

    F: dict[str, np.ndarray] = {}
    # v4 features (same definitions) for the V4 set
    f1, f4 = Z.h1_features(bars["1h"]), Z.h4_features(bars["4h"])
    a1 = lambda k: E.asof(ts, P["1h"]["close_t"], f1[k])
    a4 = lambda k: E.asof(ts, P["4h"]["close_t"], f4[k])
    d1_above = E.asof(ts, P["1d"]["close_t"], (P["1d"]["c"] > ema(P["1d"]["c"], 50)).astype(float))
    oi_now, oi_4, oi_24 = (Z.asof_avail(oi_a, oi_v, x) for x in (ts, ts - 4 * H, ts - DAY))
    with np.errstate(divide="ignore", invalid="ignore"):
        F |= {"trend_side": side * a4("dir4h"), "er4h": a4("er4h"),
              "d1_aligned": np.where(side == 1, d1_above, 1 - d1_above), "climax24": a1("climax24"), "rvol24": a1("rvol24"),
              "vol_slope24": a1("vol_slope24"), "max_rng24": a1("max_rng24"),
              "move24": np.where(side == 1, a1("drop24"), a1("rise24")),
              "oi_chg4h": oi_now / oi_4 - 1.0, "oi_chg24h": oi_now / oi_24 - 1.0,
              "fund_side": side * Z.asof_avail(fu_a, fu_v, ts) * 1e4}
    # ① divergence and ②③ co-movement on 1H / 4H / D1
    for u, tag in (("1h", "1h"), ("4h", "4h"), ("1d", "d1")):
        F |= divergence_features(P[u], SW[u], ts, px, side, tag)
        F |= comove_features(P[u], ts, side, tag)
    # ④ agreement
    F["trend_agree"] = sum(side * np.nan_to_num(E.asof(ts, P[u]["close_t"], P[u]["dir"])) for u in ("15m", "1h", "4h", "1d", "1w"))
    F["cvd_div_agree"] = sum(np.nan_to_num(F[f"cvd_divflag_{x}"]) for x in ("1h", "4h", "d1"))
    w1dir = P["1w"]["dir"].copy(); w1dir[:55] = np.nan           # review S3-1: EMA50 + slope warm-up
    mo1 = (P["1mo"]["c"] > ema(P["1mo"]["c"], 20)).astype(float); mo1[:20] = np.nan
    F["w1_trend_side"] = side * E.asof(ts, P["1w"]["close_t"], w1dir)
    F["mo1_above20_side"] = side * (2 * E.asof(ts, P["1mo"]["close_t"], mo1) - 1)
    # approach and pre-touch taker flow (1m, strictly before the touch bar)
    for n_ in (15, 60):
        j0 = np.maximum(idx - n_, 0)
        F[f"approach_{n_}"] = side * (c[j0] - px) / atr1h_m[idx]
        cs = np.concatenate([[0.0], np.cumsum(delta)]); cv = np.concatenate([[0.0], np.cumsum(v)])
        with np.errstate(divide="ignore", invalid="ignore"):
            F[f"pre_delta_{n_}"] = side * (cs[idx] - cs[j0]) / (cv[idx] - cv[j0])
    # structure: FVG context, prior touches, LVN
    F |= fvg_features(g1, ts, px, side, "1h", DAY)
    F |= fvg_features(g4, ts, px, side, "4h", 4 * DAY)
    prior = np.zeros(len(ev))
    for j in range(len(ev)):
        k0 = np.searchsorted(ts, ts[j] - 30 * DAY)
        near = np.abs(px[k0:j] - px[j]) <= MERGE_ATR * atr_m[idx[j]]
        prior[j] = float((near & (side[k0:j] == side[j])).sum())
    F["prior_touches_30d"] = prior
    F["lvn30"] = lvn_at(prof30, np.array(sorted(prof30), dtype=np.int64), ts, px)
    # ⑤ BTC
    btc_dir = E.asof(ts, btc["ct4"], btc["dir4"]); btc_r = E.asof(ts, btc["ct1"], btc["ret24"])
    c1 = P["1h"]["c"]; own_r = E.asof(ts, P["1h"]["close_t"], c1 / np.concatenate([np.full(24, np.nan), c1[:-24]]) - 1.0)
    F["btc_trend_side"] = side * btc_dir
    F["rel_btc_24h"] = side * (own_r - btc_r)
    # STRUCT extras, POS, VOLX, TIME
    for u, tag in (("1h", "1h"), ("4h", "4h")):
        F |= structure_extra(P[u], SW[u], ts, px, side, tag)
    F |= positioning_features(sym, ts, side, fu_a, fu_v)
    F |= context_features(gctx, ts, side, P["1h"])
    F |= time_features(ts)

    rows = []
    for j, e in enumerate(ev):
        i, s, p, a = e["i"], e["side"], e["level"], atr_m[e["i"]]
        row = {"sym": sym, "t": int(t[i]), "side": s, "level": p, "atr": a, **{f: e[f] for f in FAMILIES},
               **{k: float(vv[j]) for k, vv in F.items()}}
        long = s == 1
        stop = p - FADE_STOP * a if long else p + FADE_STOP * a
        filled = (l[i] <= p * (1 - E.THROUGH)) if long else (h[i] >= p * (1 + E.THROUGH))
        touched_stop = (l[i] <= stop) if long else (h[i] >= stop)
        for tp in (2.0, 3.0):
            if filled:
                g = -1.0 if touched_stop else Z.fixed_exit(h, l, c, i + 1, p, stop, long, tp, i + 1 + MAX_HOLD)
                row[f"fade_r{int(tp)}"] = g - Z.cost_r(p, stop, E.MAKER)
            else:
                row[f"fade_r{int(tp)}"] = np.nan
        for mode, name, trade_long in ((0, "break", not long), (1, "reclaim", long)):
            jj, ent, stp = Z.find_trigger(t, o, h, l, c, i, p, a, s, mode, BAR_US, TRIGGER_H * H, BREAK_K, SWEEP_PAD)
            ok = jj > 0 and abs(ent - stp) > 0 and (trade_long == (ent > stp))
            if ok and mode == 1:
                ok = 0.3 * a <= abs(ent - stp) <= 3.0 * a
            for tp in (2.0, 3.0):
                row[f"{name}_r{int(tp)}"] = (Z.fixed_exit(h, l, c, jj, ent, stp, trade_long, tp, jj + MAX_HOLD)
                                             - Z.cost_r(ent, stp, E.TAKER + Z.SLIP)) if ok else np.nan
        cf = confirm15_trade(t, o, h, l, c, P["15m"], SW["15m"], i, int(t[i]), p, s, atr1h_m[i])
        for tp in (2.0, 3.0):
            if cf is None:
                row[f"confirm15_r{int(tp)}"] = np.nan
            else:
                jj, ent, stp = cf
                row[f"confirm15_r{int(tp)}"] = (Z.fixed_exit(h, l, c, jj, ent, stp, long, tp, jj + MAX_HOLD)
                                                - Z.cost_r(ent, stp, E.TAKER + Z.SLIP))
        rows.append(row)
    df = pl.DataFrame(rows)
    print(sym, "events", df.height, f"{time.time() - t0:.0f}s", flush=True)
    return df


# ----------------------------------------------------------------------------- evaluation
V4 = ("trend_side", "er4h", "d1_aligned", "climax24", "rvol24", "vol_slope24", "max_rng24", "move24",
      "oi_chg4h", "oi_chg24h", "fund_side", "fam_count", "vp30", "vp90", "vp_shelf", "piv_d1", "piv_4h",
      "per_d", "per_w", "ema_4h", "ema_d1")
TFS = ("1h", "4h", "d1")
GROUPS = {
    "OFLOW": tuple(f"{k}_{x}" for x in TFS for k in ("px_vs_swing", "cvd_div", "obv_div", "oi_div", "cvd_divflag",
                                                     "dpx", "doi", "dcvd", "dvol", "slopegap", "imb12"))
             + ("cvd_div_agree", "approach_15", "approach_60", "pre_delta_15", "pre_delta_60"),
    "MOM": tuple(f"{k}_{x}" for x in TFS for k in ("rsi_div", "macd_div", "rsi_divflag", "macd_divflag")),
    "STRUCT": ("fvg_in_1h", "fvg_against_leg_1h", "fvg_in_4h", "fvg_against_leg_4h", "prior_touches_30d", "lvn30",
               "trend_agree", "w1_trend_side", "mo1_above20_side", "piv_w1", "per_m", "fvg_1h", "fvg_4h"),
    "CROSS": ("btc_trend_side", "rel_btc_24h"),
    "POS": ("ls_top_pct_side", "ls_top_chg24_side", "ls_global_pct_side", "ls_global_chg24_side", "funding_pct90_side"),
    "VOLX": ("dvol_pct1y", "dvol_chg24", "rv_minus_dvol", "fear_greed_side", "stable_30d", "vix", "vix_chg5d",
             "spx_5d_side", "dxy_20d_side", "us10y_20d_side", "macro_next12h", "macro_shock24h"),
    "TIME": ("hour_sin", "hour_cos", "weekend"),
}
GROUPS["STRUCT"] = GROUPS["STRUCT"] + tuple(f"{k}_{x}" for x in ("1h", "4h") for k in ("bos", "avwap", "retr"))
STYLES3 = ("fade", "break", "reclaim")
STYLES4 = STYLES3 + ("confirm15",)
ALL_FEATURES = V4 + tuple(f for cols in GROUPS.values() for f in cols)


def load(syms) -> pl.DataFrame:
    paths = [os.path.join(OUT, f"events_{s}.parquet") for s in syms]
    missing = [p for p in paths if not os.path.exists(p)]
    if missing:
        sys.exit(f"missing {missing} — run build first")
    df = pl.concat([pl.read_parquet(p) for p in paths], how="diagonal_relaxed")
    fam_v4 = ("vp30", "vp90", "vp_shelf", "piv_d1", "piv_4h", "per_d", "per_w", "ema_4h", "ema_d1")
    return df.with_columns(
        fam_count=pl.sum_horizontal([pl.col(f).cast(pl.Int8) for f in fam_v4]).cast(pl.Float64),
        *[pl.col(f).cast(pl.Float64) for f in FAMILIES],
        window=pl.when(pl.col("t") < WINDOWS["DISC"][1]).then(pl.lit("DISC"))
        .when(pl.col("t") < WINDOWS["VAL"][1]).then(pl.lit("VAL"))
        .when(pl.col("t") >= WINDOWS["GAP"][0]).then(pl.lit("GAP")).otherwise(pl.lit("SKIP")),
    ).filter((pl.col("window") != "SKIP") & ~((pl.col("t") >= WINDOWS["GAP"][1] - EMBARGO) & (pl.col("t") < WINDOWS["GAP"][1])))
    missing_cols = [f for f in ALL_FEATURES if f not in df.columns]   # e.g. a macro series absent on this machine
    if missing_cols:
        print("features absent (NaN):", missing_cols, flush=True)
        df = df.with_columns([pl.lit(None, dtype=pl.Float64).alias(f) for f in missing_cols])
    return df


EMBARGO = 12 * DAY  # 48h trigger + 10-day hold


def embargo(df: pl.DataFrame, end_us: int) -> pl.DataFrame:
    return df.filter(pl.col("t") < end_us - EMBARGO)


def stats(r: np.ndarray) -> tuple[int, float, float]:
    r = r[np.isfinite(r)]
    n = len(r)
    if n < 2:
        return n, float(r.mean()) if n else math.nan, math.nan
    sd = r.std(ddof=1)
    return n, float(r.mean()), float(r.mean() / (sd / math.sqrt(n))) if sd > 0 else math.nan


def run_test(tr: pl.DataFrame, te: pl.DataFrame, feats: tuple[str, ...], styles: tuple[str, ...] = STYLES3) -> dict:
    from sklearn.ensemble import HistGradientBoostingRegressor
    Xtr, Xte = tr.select(feats).to_numpy().astype(float), te.select(feats).to_numpy().astype(float)
    pred, real = [], []
    for st in styles:
        y = tr[f"{st}_r2"].to_numpy().astype(float); ok = np.isfinite(y)
        m = HistGradientBoostingRegressor(max_iter=200, learning_rate=0.05, max_leaf_nodes=15,
                                          min_samples_leaf=200, random_state=0).fit(Xtr[ok], y[ok])
        pred.append(m.predict(Xte)); real.append(te[f"{st}_r2"].to_numpy().astype(float))
    pred, real = np.column_stack(pred), np.column_stack(real)
    # S0 fix: choose from predictions only; an untriggered / unfilled plan is no trade (trigger = future)
    best = pred.argmax(axis=1)
    chosen = real[np.arange(len(best)), best]
    take = (pred[np.arange(len(best)), best] >= 0.05) & np.isfinite(chosen)
    got = chosen[take]
    n, m, t = stats(got)
    blk = te["t"].to_numpy()[take] // (10 * DAY)   # holds overlap up to 10 days: 10-day block means
    dm = pl.DataFrame({"d": blk, "r": got}).group_by("d").agg(pl.col("r").mean())["r"].to_numpy()
    return {"n": n, "mean": m, "t": t, "t_day": stats(dm)[2],
            "best_always": max(stats(real[:, k])[1] for k in range(len(styles)))}


def report() -> None:
    core, alt = load(CORE), load(ALT)
    w = pl.col("window")
    tests = {"T5": (embargo(core.filter(w == "DISC"), WINDOWS["DISC"][1]), alt.filter(w.is_in(["VAL", "GAP"]))),
             "T6": (embargo(core.filter(w.is_in(["DISC", "VAL"])), WINDOWS["VAL"][1]), alt.filter(w == "GAP"))}
    print(f"core {core.height} events | alt {alt.height} events")
    kept = V4
    base = {k: run_test(tr, te, kept) for k, (tr, te) in tests.items()}
    lines = [("V4 (baseline features on v2 events)", base, True)]
    for name, cols in GROUPS.items():
        trial = kept + cols
        res = {k: run_test(tr, te, trial) for k, (tr, te) in tests.items()}
        keep = all(res[k]["mean"] > base[k]["mean"] and res[k]["n"] >= 100 for k in tests)
        lines.append((f"+{name} ({len(cols)} features)", res, keep))
        if keep:
            kept, base = trial, res
    # design §6-2 step 4: the 15m-confirmation entry as a 4th style, on the kept feature set
    res = {k: run_test(tr, te, kept, STYLES4) for k, (tr, te) in tests.items()}
    keep4 = all(res[k]["mean"] > base[k]["mean"] and res[k]["n"] >= 100 for k in tests)
    lines.append(("+CONFIRM15 entry style (4 styles)", res, keep4))
    for k, (tr, te) in tests.items():
        n, m, _ = stats(te["confirm15_r2"].to_numpy().astype(float))
        print(f"{k} always-on confirm15: n={n} mean R {m:+.3f}")
    print("\nset | T5 n / mean R / t(10d block) | T6 n / mean R / t(10d block) | kept")
    for label, res, keep in lines:
        print(f"{label:40s} | " + " | ".join(f"{res[k]['n']:5d} {res[k]['mean']:+.3f} {res[k]['t_day']:+.2f}" for k in tests)
              + f" | {'KEEP' if keep else 'drop'}")
    print(f"\nbest always-on: T5 {lines[0][1]['T5']['best_always']:+.3f} | T6 {lines[0][1]['T6']['best_always']:+.3f}")
    print(f"final kept set: {len(kept)} features — groups:", [l[0] for l in lines if l[2]])
    print("Ranking only (T5/T6 data were used for v4). Final verdict = new alt basket + live data, design §3-4.")


def main() -> None:
    os.makedirs(OUT, exist_ok=True)
    cmd = sys.argv[1] if len(sys.argv) > 1 else "report"
    if cmd == "build":
        btc, gctx = btc_context(), global_context()
        for s in SYMS:
            build(s, btc, gctx).write_parquet(os.path.join(OUT, f"events_{s}.parquet"))
    else:
        report()


if __name__ == "__main__":
    main()
