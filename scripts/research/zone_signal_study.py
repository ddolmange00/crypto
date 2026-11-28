"""Zone × signal study (2026-10-24, pre-registered): at a meaningful zone, which indicator state
says long, short, or pass? Offline research only — reads the 1m lake, never the engine or a store.

Background: `pipeline/results/session_20261024_indicator_definitions.md` (대표님 10-24). Earlier
work bolted zone filters onto signals that already worked (10-22 SR filter: worse than random) or
traded zones alone (POC long: OOS negative). This study turns it around: collect every zone touch
first, then ask which point-in-time state separates bounce from break.

Events (no lookahead — every level/line is usable only after the bar that made it closed):
  VP30 / VP90  30- / 90-day volume profile of 1H closes at each D1 close (bin 0.25 x ATR1D, the
               10-22 convention): POC, VAL, VAH (70 % value area) and the edges of every
               top-20 % shelf holding >= SHELF_SHARE of the window volume ("meaningful 매물대").
               Valid until the next D1 close.
  PIV          confirmed swing pivots, D1 k=5 (90 days) and 4H k=4 (30 days) — STRATEGY OBS-03 k.
  PER          previous day / week high and low.
  EMA          4H EMA 20/50/200 and D1 EMA 50/200 of closed bars (dynamic line).
  A touch = a 1m bar reaches the level after price was >= APPROACH_K x ATR1H away on one side
  (edge_scan.find_touches). side +1 = tested from above (support), -1 = from below (resistance).
  Touches of one side within MERGE_MIN minutes and MERGE_ATR x ATR1H are one event whose family
  flags are OR-ed (confluence).

Trade styles per event (R = entry-stop distance, gross R then costs in R):
  fade     support long / resistance short at the level (maker), stop 1.0 ATR1H beyond the level.
  break    first 1H close >= 0.25 ATR1H through the level within 12h -> trade the break at the next
           1m open (taker), stop 0.5 ATR1H back on the other side.
  reclaim  price trades >= 0.25 ATR1H through the level (sweep), then a 1H close back on the original
           side within 12h -> trade the reclaim at the next 1m open (taker), stop 0.1 ATR1H beyond
           the sweep extreme; skipped if the stop is < 0.3 or > 3 ATR1H (정의서 D-6, 대표님 패턴).
  Exit: fixed 2R (primary) and 3R (sensitivity); same 1m bar stop+target = stop; 3-day max hold
  closes at the last close. Costs: entry maker 0.02 % (fade) or taker 0.05 % + slip 0.05 %; exit
  taker 0.05 % + slip 0.05 % (worst case). Funding not included.

Pre-registered hypotheses (fixed before any result; 대표님 진입 철학 P-3~P-5):
  H1  support + capitulation + oi_flush + meaningful VP shelf  -> reclaim long  mean > 0
  H2  support + orderly decline                                -> fade long     mean < 0
  H3  support + capitulation                                   -> fade long (touch) worse than reclaim
  H4  support + capitulation in the last 48h ("하락 끝물")       -> break short  mean < 0
  H5  mirror of H1 at resistance (blow-off + OI flush)         -> reclaim short mean > 0
Exploratory scan: every pair of the predicates below x side x style, selected on DISC only
(n >= 30, mean > 0, t >= 2), then reported on VAL and GAP. A survivor needs VAL and GAP mean > 0
and n >= 30 each; with ~1,000 cells this is a screening list, not proof (Harvey-Liu-Zhu t > 3).

v2 (2026-10-24, after the first run — definition corrections, not threshold tuning):
  * capitulation v1 was not directional (a 2x-volume bar and a 2 ATR bar anywhere in 24h, up or
    down) and fired on ~40 % of support touches — a volatility flag, not 투매. v2 = v1 AND the move
    into the zone >= 3 ATR1H (support: drop from the 24h high close; resistance: rise). v1 kept as
    `capit_v1` for transparency.
  * stops on the 1H-ATR scale made costs dominate (round trip 0.12-0.2 % of price against a ~0.5-1 %
    stop). Gross R, cost R and the stop size in % of price are now stored and reported so cost and
    edge are separated. No threshold was changed. GAP has now been looked at once — say so when
    reporting any v2 survivor.

Windows: DISC 2022-08-01..2023-12-31 · VAL 2024-01-01..2025-03-26 · GAP 2025-04-01..2026-05-15.
Nothing after 2026-05-15 is loaded (no rule may be tuned on 2026).

Usage (Windows, repo root):
  py -3.12 scripts/research/zone_signal_study.py build    -> data/research_v3/zone_signal/events_<SYM>.parquet
  py -3.12 scripts/research/zone_signal_study.py report   -> console tables + CSVs in the same folder
  ZS_SYMS=BTC,ETH to limit symbols. Every threshold below is `# unverified initial` unless cited.
"""
from __future__ import annotations

import math
import os
import sys
import time

os.environ.setdefault("EDGE_START", "2022-03-01")  # loads from 2022-01 (60-day warm-up) for EMA200/VP90
HOLDOUT = os.environ.get("ZS_HOLDOUT") == "1"  # one-shot 2026-05-15..10-19 build (zone_meta_label holdout)
os.environ.setdefault("EDGE_END", "2026-10-20" if HOLDOUT else "2026-05-15")

import duckdb
import numpy as np
import polars as pl
from numba import njit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E

OUT = os.path.join(E.ROOT, "data", "research_v3", "zone_signal")
SYMS = tuple(os.environ.get("ZS_SYMS", "BTC,ETH,SOL,XRP").split(","))
US = lambda s: int(np.datetime64(s, "us").astype(np.int64))
H = 3600 * 10**6
DAY = 24 * H
WINDOWS = {"DISC": (US("2022-08-01"), US("2024-01-01")),
           "VAL": (US("2024-01-01"), US("2025-03-26")),
           "GAP": (US("2025-04-01"), US("2026-05-15")),
           "HOLD": (US("2026-05-15"), US("2026-10-09"))}  # never read unless ZS_HOLDOUT=1; ends 10 days before EDGE_END so 10-day holds finish

APPROACH_K = 1.0       # ATR1H away before a touch counts  # unverified initial
MERGE_MIN = 240        # minutes; same-side touches closer than this ...  # unverified initial
MERGE_ATR = 0.5        # ... and within this x ATR1H are one event  # unverified initial
SHELF_SHARE = 0.10     # meaningful shelf = >= 10 % of the window volume  # unverified initial
BREAK_K = 0.25         # 1H close this x ATR1H through = break / sweep depth  # unverified initial
# Trade scale (v3, pre-registered 2026-10-24 BEFORE any 4h result): v2 at the 1H scale showed gross
# R ~ 0 for every style (H0 fade -0.02/-0.03/+0.00, break +0.02/+0.10/+0.07, reclaim -0.04/-0.04/0.00)
# with stops ~1 % of price, so costs (~0.2R) decided the sign. ZS_SCALE=4h re-runs the same events
# logic with ATR4H stops / approach / merge, 4H-close triggers within 48h and a 10-day max hold.
# Decision rule fixed now: if H0 gross is <= +0.05R in any window for every style at 4h, the
# zone-touch entry branch is closed (zones stay for targets/stops only).
SCALE = os.environ.get("ZS_SCALE", "1h")
# v4 (2026-10-24): a resting fade limit fills only when the touch bar trades THROUGH the level by
# edge_scan.THROUGH (0.01 %), not on a bare touch — a bare-touch fill credits exactly the bounces a
# real queue would miss. v4 files carry "_tt" so the earlier files (bare-touch) stay reproducible.
# v5 (2026-10-24 review): merge flags from the touch bar only (S0 fix) -> "_tt2"; "_tt" files keep the leak for audit
SUFFIX = ("" if SCALE == "1h" else f"_{SCALE}") + "_tt2" + ("_hold" if HOLDOUT else "")
TRIGGER_H = 12 if SCALE == "1h" else 48  # hours a break / reclaim may take after the touch  # unverified initial
BAR_US = (1 if SCALE == "1h" else 4) * 3600 * 10**6  # trigger bar = 1H or 4H close
FADE_STOP = 1.0        # x ATR1H beyond the level  # unverified initial
BREAK_STOP = 0.5       # x ATR1H back across the level  # unverified initial
SWEEP_PAD = 0.1        # x ATR1H beyond the sweep extreme  # unverified initial
MAX_HOLD = (3 if SCALE == "1h" else 10) * 1440  # 1m bars (edge_scan.MAX_HOLD_MIN at 1h)
SLIP = 0.0005          # per taker side (volume_dryup_lab.SLIP)
# state thresholds — 정의서 D-3~D-5
ER_ONE_WAY = 0.35      # 4H efficiency ratio  # unverified initial
CLIMAX = 2.0           # max 1H volume of the last 24h / 14-day median (10-22 lab, V2 study 2x)
RANGE_CAPIT = 2.0      # a 1H bar range >= this x ATR1H in the last 24h  # unverified initial
RANGE_ORDERLY = 1.5    # orderly = no 1H bar range above this x ATR1H  # unverified initial
RVOL_DRY = 0.8         # 24h volume / (24 x 14-day median 1H volume)  # unverified initial
OI_FLUSH = -0.03       # 4h OI change <= -3 % = forced-close proxy  # unverified initial
FUND_CROWD = 0.0001    # funding in the fade direction above 0.01 % = crowded  # unverified initial

FAMILIES = ("vp30", "vp90", "vp_shelf", "piv_d1", "piv_4h", "per_d", "per_w", "ema_4h", "ema_d1")


# ----------------------------------------------------------------------------- levels
def profile_levels(h1: pl.DataFrame, d1: pl.DataFrame, days: int, tag: str) -> list[tuple[int, int, float, str]]:
    """(from_us, until_us, price, family) of a `days`-day 1H-close volume profile at each D1 close.
    Same construction as volume_dryup_lab.daily_profiles, parameterised by window length."""
    ct1, c1, v1 = h1["close_t"].to_numpy(), h1["c"].to_numpy(), h1["v"].to_numpy()
    dct = d1["close_t"].to_numpy()
    datr = E.wilder_atr(d1)
    out = []
    for k in range(days, len(dct)):
        a = datr[k]
        if not a > 0:
            continue
        j0 = int(np.searchsorted(ct1, dct[k] - days * DAY, side="right"))
        j1 = int(np.searchsorted(ct1, dct[k], side="right"))
        if j1 - j0 < days * 24 * 0.8:
            continue
        px, vol = c1[j0:j1], v1[j0:j1]
        b = 0.25 * a
        lo0 = float(px.min())
        hist = np.bincount(((px - lo0) / b).astype(np.int64), weights=vol)
        total = hist.sum()
        if not total > 0:
            continue
        frm, until = int(dct[k]), int(dct[k]) + DAY
        poc_i = int(hist.argmax())
        out.append((frm, until, lo0 + (poc_i + 0.5) * b, tag))
        order = np.argsort(hist)[::-1]
        cum, keep = 0.0, []
        for q in order:
            keep.append(int(q)); cum += hist[q]
            if cum >= 0.70 * total:
                break
        out.append((frm, until, lo0 + min(keep) * b, tag))
        out.append((frm, until, lo0 + (max(keep) + 1) * b, tag))
        thr = np.quantile(hist[hist > 0], 0.80)
        i = 0
        while i < len(hist):
            if hist[i] >= thr:
                j = i
                while j + 1 < len(hist) and hist[j + 1] >= thr:
                    j += 1
                if hist[i:j + 1].sum() >= SHELF_SHARE * total:
                    out.append((frm, until, lo0 + i * b, "vp_shelf"))
                    out.append((frm, until, lo0 + (j + 1) * b, "vp_shelf"))
                i = j + 1
            else:
                i += 1
    return out


def pivot_levels(df: pl.DataFrame, k: int, life_days: int, tag: str) -> list[tuple[int, int, float, str]]:
    return [(frm, frm + life_days * DAY, px, tag) for frm, px, _ in E.swing_levels(df, k, tag)]


def period_levels(df: pl.DataFrame, life_days: int, tag: str) -> list[tuple[int, int, float, str]]:
    return [(frm, frm + life_days * DAY, px, tag) for frm, px, _ in E.period_levels(df, tag)]


@njit(cache=True)
def find_line_touches(h, l, line, atr, approach_k):
    """Touches of a moving line (value of the last closed higher-TF bar at each 1m bar)."""
    ev_i, ev_side = [], []
    above = below = False
    for i in range(len(h)):
        p, a = line[i], atr[i]
        if not (a > 0) or not (p > 0):
            continue
        if l[i] > p + approach_k * a:
            above = True
        if h[i] < p - approach_k * a:
            below = True
        if above and l[i] <= p:
            ev_i.append(i); ev_side.append(1); above = False
        elif below and h[i] >= p:
            ev_i.append(i); ev_side.append(-1); below = False
    return np.array(ev_i), np.array(ev_side)


# ----------------------------------------------------------------------------- trades
@njit(cache=True)
def fixed_exit(h, l, c, start, entry, stop, long, tp_r, end):
    """Gross R of a fixed tp_r target / stop from bar `start`; same-bar tie = stop; time exit at close."""
    R = abs(entry - stop)
    end = min(len(h), end)
    if start >= end:
        return np.nan
    for i in range(start, end):
        if (long and l[i] <= stop) or (not long and h[i] >= stop):
            return -1.0
        if (long and h[i] >= entry + tp_r * R) or (not long and l[i] <= entry - tp_r * R):
            return tp_r
    last = c[end - 1]
    return (last - entry) / R if long else (entry - last) / R


@njit(cache=True)
def find_trigger(t, o, h, l, c, i, p, a, side, mode, hour_us, window_us, break_k, sweep_pad):
    """Break (mode 0) or reclaim (mode 1) entry after the touch at bar i.
    Returns (entry_bar, entry_px, stop_px) or (-1, nan, nan). Checks only 1m bars that close a 1H bar."""
    sweep_ext = p
    for j in range(i, len(t) - 1):
        if t[j] - t[i] > window_us:
            break
        if side == 1:
            sweep_ext = min(sweep_ext, l[j])
        else:
            sweep_ext = max(sweep_ext, h[j])
        if (t[j] + 60_000_000) % hour_us != 0:
            continue
        if mode == 0:
            through = c[j] <= p - break_k * a if side == 1 else c[j] >= p + break_k * a
            if through:
                stop = p + BREAK_STOP * a if side == 1 else p - BREAK_STOP * a
                return j + 1, o[j + 1], stop
        else:
            swept = sweep_ext <= p - break_k * a if side == 1 else sweep_ext >= p + break_k * a
            back = c[j] > p if side == 1 else c[j] < p
            if swept and back:
                stop = sweep_ext - sweep_pad * a if side == 1 else sweep_ext + sweep_pad * a
                return j + 1, o[j + 1], stop
    return -1, np.nan, np.nan


def cost_r(entry: float, stop: float, entry_fee: float) -> float:
    return entry * (entry_fee + E.TAKER + SLIP) / abs(entry - stop)


# ----------------------------------------------------------------------------- PIT features
def trailing_median(x: np.ndarray, n: int) -> np.ndarray:
    """Median of the n values strictly before each index."""
    s = pl.Series(x).rolling_median(window_size=n, min_samples=n // 2).shift(1)
    return s.to_numpy().astype(float)


def er(c: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(c), np.nan)
    d = np.abs(np.diff(c, prepend=c[0]))
    cs = np.concatenate([[0.0], np.cumsum(d)])
    for i in range(n, len(c)):
        den = cs[i + 1] - cs[i + 1 - n]
        out[i] = abs(c[i] - c[i - n]) / den if den > 0 else np.nan
    return out


def h1_features(h1: pl.DataFrame) -> dict[str, np.ndarray]:
    h, l, c, v = (h1[x].to_numpy() for x in ("h", "l", "c", "v"))
    atr = E.wilder_atr(h1)
    med = trailing_median(v, 14 * 24)
    rng = (h - l) / np.where(atr > 0, atr, np.nan)
    sv = pl.Series(v)
    max_v24 = sv.rolling_max(24).to_numpy()
    sum_v24 = sv.rolling_sum(24).to_numpy()
    max_rng24 = pl.Series(rng).rolling_max(24).to_numpy()
    idx = np.arange(len(v), dtype=float)
    cov = pl.Series(idx * v).rolling_mean(24).to_numpy() - pl.Series(idx).rolling_mean(24).to_numpy() * pl.Series(v).rolling_mean(24).to_numpy()
    hi24 = pl.Series(c).rolling_max(24).to_numpy()
    lo24 = pl.Series(c).rolling_min(24).to_numpy()
    with np.errstate(divide="ignore", invalid="ignore"):
        return {"atr1h": atr, "climax24": max_v24 / med, "rvol24": sum_v24 / (24 * med),
                "vol_slope24": np.sign(cov), "max_rng24": max_rng24,
                "drop24": (hi24 - c) / atr, "rise24": (c - lo24) / atr}


def h4_features(h4: pl.DataFrame) -> dict[str, np.ndarray]:
    c = h4["c"].to_numpy()
    e20, e50 = E.ema(c, 20), E.ema(c, 50)
    slope = e20 - np.concatenate([np.full(5, np.nan), e20[:-5]])
    direction = np.where((e20 > e50) & (slope > 0), 1.0, np.where((e20 < e50) & (slope < 0), -1.0, 0.0))
    return {"dir4h": direction, "er4h": er(c, 20), "ema4h_20": e20, "ema4h_50": e50, "ema4h_200": E.ema(c, 200)}


def load_series(sym: str, stream: str, col: str, key: str) -> tuple[np.ndarray, np.ndarray]:
    """(available_at_us, value) of a lake context stream; empty arrays when the stream is missing."""
    path = f"{E.lake(sym)}/{sym}/{stream}"
    if not os.path.isdir(path):
        return np.array([], dtype=np.int64), np.array([])
    src = f"read_parquet('{path}/year=*/*/*.parquet')"
    cols = {r[0] for r in duckdb.connect().execute(f"describe select * from {src}").fetchall()}
    # FINAL_LOCK rows (read forbidden) are dropped here — load_1m's guard does not cover context streams
    locked = " and ".join(f"not (epoch_us({key}) >= {t0} and epoch_us({key}) < {t1})"
                          for _, t0, t1, rule in E.locked_windows(sym) if rule == "read") or "true"
    # research alt lake (fetch_alt_lake.py) writes funding without available_at: a settled funding
    # rate is known at its settlement time, so the key column is the availability time there
    avail = "available_at" if "available_at" in cols else key
    q = f"""select epoch_us({avail})::BIGINT a, {E.real_sql(col)} v
            from {src} where {locked}
            qualify row_number() over (partition by {key} order by revision desc) = 1 order by 1"""
    r = duckdb.connect().execute(q).fetchnumpy()
    return r["a"], r["v"]


def asof_avail(avail: np.ndarray, vals: np.ndarray, times: np.ndarray) -> np.ndarray:
    if len(avail) == 0:
        return np.full(len(times), np.nan)
    return E.asof(times, avail, vals)


# ----------------------------------------------------------------------------- build
def collect_touches(t, h, l, c, atr_m, levels) -> list[tuple[int, int, float, str]]:
    if not levels:
        return []
    frm = np.array([x[0] for x in levels], dtype=np.int64)
    until = np.array([x[1] for x in levels], dtype=np.int64)
    px = np.array([x[2] for x in levels])
    fam = [x[3] for x in levels]
    ev_i, ev_lv, ev_side = E.find_touches(t, h, l, c, atr_m, frm, px, until, APPROACH_K)
    return [(int(i), int(s), float(px[j]), fam[j]) for i, j, s in zip(ev_i, ev_lv, ev_side)]


def merge_events(raw, atr_m) -> list[dict]:
    raw.sort(key=lambda x: x[0])
    events: list[dict] = []
    open_by_side: dict[int, list[dict]] = {1: [], -1: []}
    for i, side, px, fam in raw:
        a = atr_m[i]
        keep = [e for e in open_by_side[side] if i - e["i"] <= MERGE_MIN]
        open_by_side[side] = keep
        hit = next((e for e in keep if abs(e["level"] - px) <= MERGE_ATR * a), None)
        if hit is not None:
            # S0 fix 2026-10-24: only touches in the SAME 1m bar add family flags. A later touch (up to
            # MERGE_MIN later) needs a re-arm, i.e. a future price path — it may only be suppressed.
            if i == hit["i"]:
                hit[fam] = True
            continue
        e = {"i": i, "side": side, "level": px, **{f: False for f in FAMILIES}}
        e[fam] = True
        events.append(e); keep.append(e)
    return events


def build(sym: str) -> pl.DataFrame:
    t0 = time.time()
    m1 = E.load_1m(sym)
    first, last = (WINDOWS["HOLD"] if HOLDOUT else (WINDOWS["DISC"][0], WINDOWS["GAP"][1]))
    if not HOLDOUT:  # holdout keeps bars to EDGE_END so trades opened before HOLD end can finish
        m1 = m1.filter(pl.col("t") < last)
    t, o, h, l, c = (m1[x].to_numpy() for x in ("t", "o", "h", "l", "c"))
    h1, h4, d1 = (E.resample(m1, x) for x in (60, 240, 1440))
    w1 = E.resample(m1, 10080)
    f1, f4 = h1_features(h1), h4_features(h4)
    ct1, ct4, ctd = h1["close_t"].to_numpy(), h4["close_t"].to_numpy(), d1["close_t"].to_numpy()
    atr_m = E.asof(t, ct1, f1["atr1h"]) if SCALE == "1h" else E.asof(t, ct4, E.wilder_atr(h4))
    cd = d1["c"].to_numpy()
    ed50, ed200 = E.ema(cd, 50), E.ema(cd, 200)

    levels = (profile_levels(h1, d1, 30, "vp30") + profile_levels(h1, d1, 90, "vp90")
              + pivot_levels(d1, 5, 90, "piv_d1") + pivot_levels(h4, 4, 30, "piv_4h")
              + period_levels(d1, 1, "per_d") + period_levels(w1, 7, "per_w"))
    raw = collect_touches(t, h, l, c, atr_m, levels)
    for name, ref_t, vals, fam in (("e20", ct4, f4["ema4h_20"], "ema_4h"), ("e50", ct4, f4["ema4h_50"], "ema_4h"),
                                   ("e200", ct4, f4["ema4h_200"], "ema_4h"), ("d50", ctd, ed50, "ema_d1"),
                                   ("d200", ctd, ed200, "ema_d1")):
        line = E.asof(t, ref_t, vals)
        ii, ss = find_line_touches(h, l, line, atr_m, APPROACH_K)
        raw += [(int(i), int(s), float(line[i]), fam) for i, s in zip(ii, ss)]
    events = merge_events(raw, atr_m)

    oi_a, oi_v = load_series(sym, "open_interest_hist_1m", "sum_open_interest_e8", "open_time")
    fu_a, fu_v = load_series(sym, "funding_1m", "funding_rate_e8", "funding_time")
    rows = []
    for e in events:
        i, side, p = e["i"], e["side"], e["level"]
        ti = t[i]
        if ti < first or ti >= last:
            continue
        a = atr_m[i]
        if not a > 0:
            continue
        g1 = lambda k: float(E.asof(np.array([ti]), ct1, f1[k])[0])
        g4 = lambda k: float(E.asof(np.array([ti]), ct4, f4[k])[0])
        oi_now, oi_4h = (float(asof_avail(oi_a, oi_v, np.array([x]))[0]) for x in (ti, ti - 4 * H))
        oi_24 = float(asof_avail(oi_a, oi_v, np.array([ti - DAY]))[0])
        row = {**e, "sym": sym, "t": int(ti), "atr1h": a,
               "dir4h": g4("dir4h"), "er4h": g4("er4h"),
               "d1_above50": float(E.asof(np.array([ti]), ctd, (cd > ed50).astype(float))[0]),
               "climax24": g1("climax24"), "rvol24": g1("rvol24"), "vol_slope24": g1("vol_slope24"),
               "max_rng24": g1("max_rng24"), "drop24": g1("drop24"), "rise24": g1("rise24"),
               "oi_chg4h": oi_now / oi_4h - 1.0 if oi_4h > 0 else np.nan,
               "oi_chg24h": oi_now / oi_24 - 1.0 if oi_24 > 0 else np.nan,
               "funding": float(asof_avail(fu_a, fu_v, np.array([ti]))[0])}
        long = side == 1
        stop = p - FADE_STOP * a if long else p + FADE_STOP * a
        touched_stop = (l[i] <= stop) if long else (h[i] >= stop)
        filled = (l[i] <= p * (1 - E.THROUGH)) if long else (h[i] >= p * (1 + E.THROUGH))
        for tp in (2.0, 3.0):
            if not filled:
                row[f"fade_g{int(tp)}"] = row[f"fade_r{int(tp)}"] = np.nan
                continue
            g = -1.0 if touched_stop else fixed_exit(h, l, c, i + 1, p, stop, long, tp, i + 1 + MAX_HOLD)
            row[f"fade_g{int(tp)}"] = g
            row[f"fade_r{int(tp)}"] = g - cost_r(p, stop, E.MAKER)
        row["fade_risk"] = abs(p - stop) / p
        for mode, name, trade_long in ((0, "break", not long), (1, "reclaim", long)):
            j, ent, stp = find_trigger(t, o, h, l, c, i, p, a, side, mode, BAR_US, TRIGGER_H * H, BREAK_K, SWEEP_PAD)
            ok = j > 0 and abs(ent - stp) > 0 and (trade_long == (ent > stp))
            if ok and mode == 1:
                ok = 0.3 * a <= abs(ent - stp) <= 3.0 * a
            for tp in (2.0, 3.0):
                if ok:
                    g = fixed_exit(h, l, c, j, ent, stp, trade_long, tp, j + MAX_HOLD)
                    row[f"{name}_g{int(tp)}"] = g
                    row[f"{name}_r{int(tp)}"] = g - cost_r(ent, stp, E.TAKER + SLIP)
                else:
                    row[f"{name}_g{int(tp)}"] = np.nan
                    row[f"{name}_r{int(tp)}"] = np.nan
            row[f"{name}_risk"] = abs(ent - stp) / ent if ok else np.nan
        rows.append(row)
    df = pl.DataFrame(rows)
    print(sym, "events", len(df), f"{time.time() - t0:.0f}s", flush=True)
    return df


# ----------------------------------------------------------------------------- states & report
def add_states(df: pl.DataFrame) -> pl.DataFrame:
    s = pl.col("side")
    against = ((s == 1) & (pl.col("dir4h") == -1)) | ((s == -1) & (pl.col("dir4h") == 1))
    one_way = against & (pl.col("er4h") >= ER_ONE_WAY)
    move24 = pl.when(s == 1).then(pl.col("drop24")).otherwise(pl.col("rise24"))
    capit_v1 = (pl.col("climax24") >= CLIMAX) & (pl.col("max_rng24") >= RANGE_CAPIT)
    capit = capit_v1 & (move24 >= 3.0)  # v2: directional — the move INTO the zone
    orderly = one_way & (pl.col("vol_slope24") < 0) & (pl.col("rvol24") <= RVOL_DRY) & (pl.col("max_rng24") < RANGE_ORDERLY)
    df = df.sort("sym", "t").with_row_index("rid").with_columns(
        window=pl.when(pl.col("t") < WINDOWS["DISC"][1]).then(pl.lit("DISC"))
        .when(pl.col("t") < WINDOWS["VAL"][1]).then(pl.lit("VAL"))
        .when(pl.col("t") >= WINDOWS["HOLD"][0]).then(pl.lit("HOLD"))
        .when(pl.col("t") >= WINDOWS["GAP"][0]).then(pl.lit("GAP")).otherwise(pl.lit("SKIP")),
        against=against, with_trend=((s == 1) & (pl.col("dir4h") == 1)) | ((s == -1) & (pl.col("dir4h") == -1)),
        one_way=one_way, capitulation=capit, capit_v1=capit_v1, orderly=orderly,
        oi_flush=pl.col("oi_chg4h") <= OI_FLUSH, climax=pl.col("climax24") >= CLIMAX,
        vol_drying=(pl.col("vol_slope24") < 0) & (pl.col("rvol24") <= RVOL_DRY),
        deep_move=move24 >= 3.0,
        d1_aligned=((s == 1) & (pl.col("d1_above50") == 1)) | ((s == -1) & (pl.col("d1_above50") == 0)),
        crowded=(s * pl.col("funding")) > FUND_CROWD,
        fam_vp=pl.col("vp30") | pl.col("vp90"), fam_pivot=pl.col("piv_d1") | pl.col("piv_4h"),
        fam_ema=pl.col("ema_4h") | pl.col("ema_d1"), fam_period=pl.col("per_d") | pl.col("per_w"),
    ).with_columns(
        confluence2=(pl.sum_horizontal([pl.col(x).cast(pl.Int8) for x in ("fam_vp", "vp_shelf", "fam_pivot", "fam_ema", "fam_period")]) >= 2),
    )
    # "하락 끝물": a capitulation touch on the same symbol and side in the previous 48h
    late = []
    for (_, side), g in df.group_by(["sym", "side"], maintain_order=True):
        tt, cap = g["t"].to_numpy(), g["capitulation"].fill_null(False).to_numpy()
        cap_t = tt[cap]
        k = np.searchsorted(cap_t, tt, side="left")
        prev = np.where(k > 0, cap_t[np.maximum(k - 1, 0)], -np.inf)
        late.append(g.select("rid").with_columns(late_capit=pl.Series((tt - prev) <= 2 * DAY)))
    return df.join(pl.concat(late), on="rid", how="left")


PREDICATES = ("against", "with_trend", "one_way", "capitulation", "orderly", "oi_flush", "climax", "vol_drying",
              "deep_move", "d1_aligned", "crowded", "fam_vp", "vp_shelf", "fam_pivot", "fam_ema", "fam_period",
              "confluence2", "late_capit")
STYLES = ("fade", "break", "reclaim")


def stats(r: np.ndarray) -> tuple[int, float, float, float]:
    r = r[np.isfinite(r)]
    n = len(r)
    if n < 2:
        return n, float(r.mean()) if n else math.nan, math.nan, math.nan
    sd = r.std(ddof=1)
    return n, float(r.mean()), float(r.mean() / (sd / math.sqrt(n))) if sd > 0 else math.nan, float((r > 0).mean())


def cell_rows(df: pl.DataFrame, label: str, mask: pl.Expr, style: str, tp: int = 2) -> list[dict]:
    col = f"{style}_r{tp}"
    gcol = f"{style}_g{tp}"
    out = []
    for w in WINDOWS:
        sub = df.filter(mask & (pl.col("window") == w))
        r = sub[col].to_numpy().astype(float)
        n, m, tt, win = stats(r)
        row = {"cell": label, "style": style, "tp": tp, "window": w, "n": n, "mean_r": m, "t": tt, "win": win}
        if gcol in sub.columns:
            g = sub[gcol].to_numpy().astype(float)
            row["gross_r"] = float(np.nanmean(g)) if np.isfinite(g).any() else math.nan
            row["risk_pct"] = float(np.nanmedian(sub[f"{style}_risk"].to_numpy().astype(float)) * 100) if np.isfinite(g).any() else math.nan
        out.append(row)
    return out


def show(df: pl.DataFrame) -> None:
    with pl.Config(tbl_rows=-1, tbl_cols=-1, tbl_width_chars=260, fmt_str_lengths=70, float_precision=3):
        print(df)


def report() -> None:
    df = pl.concat([pl.read_parquet(os.path.join(OUT, f"events_{s}{SUFFIX}.parquet")) for s in SYMS], how="diagonal_relaxed")
    df = add_states(df)
    df = df.with_columns([pl.col(p).fill_null(False) for p in PREDICATES])
    print(f"SCALE={SCALE} (stops/approach on ATR{SCALE.upper()}, files events_*{SUFFIX}.parquet)")
    print(f"events {len(df)} | by window", dict(df.group_by("window").len().iter_rows()))
    print("OI coverage", f"{df['oi_chg4h'].is_not_null().mean():.1%}", "| funding coverage", f"{df['funding'].is_not_null().mean():.1%}")

    base = []
    for side, sname in ((1, "support"), (-1, "resistance")):
        for fam in ("fam_vp", "vp_shelf", "fam_pivot", "fam_ema", "fam_period", "confluence2"):
            for st in STYLES:
                base += cell_rows(df, f"{sname}&{fam}", (pl.col("side") == side) & pl.col(fam), st)
    base_df = pl.DataFrame(base)
    base_df.write_csv(os.path.join(OUT, f"baseline{SUFFIX}.csv"))
    print("\n== baseline (2R, net) ==")
    show(base_df.pivot(on="window", index=["cell", "style"], values=["n", "mean_r"]))

    sup, res = pl.col("side") == 1, pl.col("side") == -1
    hyp = {"H0 all support touches -> fade": (sup, "fade"),
           "H0 all support touches -> break short": (sup, "break"),
           "H0 all support touches -> reclaim": (sup, "reclaim"),
           "H1 support&capit&oi_flush&shelf -> reclaim (>0)": (sup & pl.col("capitulation") & pl.col("oi_flush") & pl.col("vp_shelf"), "reclaim"),
           "H1b support&capit&shelf -> reclaim (OI-free)": (sup & pl.col("capitulation") & pl.col("vp_shelf"), "reclaim"),
           "H2 support&orderly -> fade (<0)": (sup & pl.col("orderly"), "fade"),
           "H3a support&capit -> fade (touch)": (sup & pl.col("capitulation"), "fade"),
           "H3v1 support&capit_v1 -> reclaim (v1 def, reference)": (sup & pl.col("capit_v1"), "reclaim"),
           "H3b support&capit -> reclaim": (sup & pl.col("capitulation"), "reclaim"),
           "H4 support&late_capit -> break short (<0)": (sup & pl.col("late_capit"), "break"),
           "H5 resistance&capit&oi_flush&shelf -> reclaim short (>0)": (res & pl.col("capitulation") & pl.col("oi_flush") & pl.col("vp_shelf"), "reclaim")}
    hrows = []
    for label, (mask, st) in hyp.items():
        for tp in (2, 3):
            hrows += cell_rows(df, label, mask, st, tp)
    hdf = pl.DataFrame(hrows)
    hdf.write_csv(os.path.join(OUT, f"hypotheses{SUFFIX}.csv"))
    print("\n== pre-registered hypotheses (net R) ==")
    vals = ["n", "mean_r", "t"] + (["gross_r", "risk_pct"] if "gross_r" in hdf.columns else [])
    show(hdf.filter(pl.col("tp") == 2).pivot(on="window", index=["cell", "style"], values=vals))
    print("(tp=3 rows are in hypotheses.csv; gross_r = before costs, risk_pct = median stop distance % of price)")

    scan = []
    for side, sname in ((1, "support"), (-1, "resistance")):
        for a in range(len(PREDICATES)):
            for b in range(a + 1, len(PREDICATES)):
                pa, pb = PREDICATES[a], PREDICATES[b]
                mask = (pl.col("side") == side) & pl.col(pa) & pl.col(pb)
                for st in STYLES:
                    rows = cell_rows(df, f"{sname}&{pa}&{pb}", mask, st)
                    d = {r["window"]: r for r in rows}
                    if d["DISC"]["n"] >= 30 and d["DISC"]["mean_r"] > 0 and (d["DISC"]["t"] or 0) >= 2:
                        scan.append({"cell": rows[0]["cell"], "style": st,
                                     **{f"{w}_{k}": d[w][k] for w in WINDOWS for k in ("n", "mean_r", "t")}})
    sdf = pl.DataFrame(scan) if scan else pl.DataFrame()
    if len(sdf):
        sdf = sdf.with_columns(survivor=(pl.col("VAL_n") >= 30) & (pl.col("GAP_n") >= 30)
                               & (pl.col("VAL_mean_r") > 0) & (pl.col("GAP_mean_r") > 0)).sort("survivor", "VAL_t", descending=True)
        sdf.write_csv(os.path.join(OUT, f"scan{SUFFIX}.csv"))
    print(f"\n== exploratory scan: {len(sdf)} cells passed DISC; survivors (VAL&GAP >0, n>=30) ==")
    if len(sdf):
        show(sdf.filter(pl.col("survivor")))
    print("\nScreening only: ~", len(PREDICATES) * (len(PREDICATES) - 1) // 2 * 2 * len(STYLES), "cells tried.")


def main() -> None:
    os.makedirs(OUT, exist_ok=True)
    cmd = sys.argv[1] if len(sys.argv) > 1 else "report"
    print(f"zone_signal_study SCALE={SCALE}", flush=True)
    if cmd == "build":
        for s in SYMS:
            build(s).write_parquet(os.path.join(OUT, f"events_{s}{SUFFIX}.parquet"))
    report()


if __name__ == "__main__":
    main()
