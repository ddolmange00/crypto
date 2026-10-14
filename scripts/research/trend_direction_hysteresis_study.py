"""STATE-01 ① direction: engine reconstruction, flicker, lag, forward moves, hysteresis arms.

Read-only research script (session `pipeline/results/session_20261012_trend_logic_review.md`).
Reads `data/lake/binance_um/<SYM>/bars_1m` only; writes one JSON + one text log to `--out`.

Reconstructs `rust/crypto-map/src/trend` with the same definitions:
- H1/H4/D1/W1 bars re-aggregated from 1m (W1 opens Monday 00:00 UTC); a bar with any missing
  minute is GAPPED and is dropped (`crypto-data/src/bars.rs` status rule, `dump/book.rs`
  `apply_record`), which leaves a hole that splits contiguous runs (`trend/swings.rs`
  `compute_runs`).
- EMA20/50: SMA-seeded recursion over exactly the last 3 x period closes of the trailing run
  (`trend/indicators.rs` `compute_warmed_ema`); LS slope over `slope_bars` closes of the trailing
  run; Wilder ATR(14) with the hole rule of `atr.rs` `WilderState::advance`.
- Swings: strict k-pivots per run, alternating zig-zag reduction, pattern/side/flip of
  `trend/swings.rs`; health (`trend/health.rs`) and maturity without EXHAUSTED
  (`trend/maturity.rs`; EXHAUSTED needs views).
Known deviation: full history instead of the 1500-bar `trend_bars` window (differences only near
the window start; see the session file).
Window: RESEARCH 2021-08-01 .. 2025-03-27 (B08-02 starts 2025-03-27; nothing at/after it is read).
"""

from __future__ import annotations

import argparse
import bisect
import json
import math
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import polars as pl

LAKE = Path("data/lake/binance_um")
T0 = datetime(2021, 8, 1, tzinfo=timezone.utc)
T1 = datetime(2025, 3, 27, tzinfo=timezone.utc)  # exclusive: B08-02 quarantine starts here
BACKTEST_START = datetime(2022, 8, 1, tzinfo=timezone.utc)  # D1 365 ready (map min_history)
SYMBOLS = ["BTC", "ETH", "SOL", "XRP"]  # BNB: FINAL_LOCK until 2026-03-28

TF_MIN = {"H1": 60, "H4": 240, "D1": 1440, "W1": 10080}
PIVOT_K = {"H1": 4, "H4": 4, "D1": 5, "W1": 2}  # MapPolicy.pivot_k
SLOPE_BARS = {"H1": 72, "H4": 36, "D1": 45, "W1": 30}  # TrendPolicy.slope_bars
EMA_FAST, EMA_SLOW, WARM = 20, 50, 3
ATR_P = 14
ER_BARS = 10
RETRACE_SHALLOW, RETRACE_INVALID, LEG_SYM_MIN = 0.236, 0.618, 0.618
MAT_MEDIAN_LEGS, MAT_MEDIAN_MIN, EARLY_MAX, LATE_LEGS = 5, 3, 1, 3
HORIZONS = (1, 4, 12)

UP, DOWN, RANGE, TRANS, UNK = "UP", "DOWN", "RANGE", "TRANSITION", "UNKNOWN"
ARMS = ["RAW", "SIDE", "SIDE2", "HYS_N1", "HYS_N2", "HYS_N3", "HYS_OPP"]


def minute_index(dt: datetime) -> int:
    return int(dt.timestamp()) // 60


# ---------------------------------------------------------------- data


def load_minutes(sym: str) -> pl.DataFrame:
    files = sorted((LAKE / sym / "bars_1m").glob("year=*/month=*/*.parquet"))
    lf = pl.scan_parquet(files, hive_partitioning=False).select(
        ["open_time", "revision", "open_e8", "high_e8", "low_e8", "close_e8"]
    )
    lf = lf.filter((pl.col("open_time") >= T0) & (pl.col("open_time") < T1))
    df = (
        lf.sort(["open_time", "revision"])
        .unique(subset="open_time", keep="last", maintain_order=True)
        .with_columns((pl.col("open_time").dt.epoch("s") // 60).alias("m"))
        .drop(["open_time", "revision"])
        .collect()
    )
    return df


def gap_stats(m: np.ndarray) -> dict:
    lo, hi = minute_index(T0), minute_index(T1)
    expected = hi - lo
    present = len(m)
    d = np.diff(np.concatenate(([lo - 1], m, [hi])))
    spans = d[d > 1] - 1
    starts = np.concatenate(([lo - 1], m))[d > 1] + 1
    top = sorted(zip(spans.tolist(), starts.tolist()), reverse=True)[:8]
    return {
        "expected_minutes": int(expected),
        "present_minutes": int(present),
        "missing_minutes": int(expected - present),
        "gap_spans": int(len(spans)),
        "gap_spans_1min": int((spans == 1).sum()),
        "largest_spans": [
            {"minutes": int(s), "start": datetime.fromtimestamp(st * 60, timezone.utc).isoformat()}
            for s, st in top
        ],
    }


def bucket_open(m: np.ndarray, tf: str) -> np.ndarray:
    if tf == "W1":
        day = m // 1440
        return (day - (day + 3) % 7) * 1440  # 1970-01-01 was a Thursday (time.rs:155)
    w = TF_MIN[tf]
    return m // w * w


def aggregate(df: pl.DataFrame, tf: str) -> tuple[dict, dict]:
    """Complete bars of `tf` (GAPPED dropped) and the count of GAPPED / empty grid intervals."""
    m = df["m"].to_numpy()
    b = bucket_open(m, tf)
    agg = (
        df.with_columns(pl.Series("b", b))
        .group_by("b", maintain_order=True)
        .agg(
            pl.col("open_e8").first(),
            pl.col("high_e8").max(),
            pl.col("low_e8").min(),
            pl.col("close_e8").last(),
            pl.len().alias("n"),
        )
        .sort("b")
    )
    w = TF_MIN[tf]
    lo, hi = minute_index(T0), minute_index(T1)
    inside = (agg["b"] >= lo) & (agg["b"] + w <= hi)
    agg = agg.filter(inside)
    complete = agg.filter(pl.col("n") == w)
    gapped = int((agg["n"] < w).sum())
    first = int(bucket_open(np.array([lo]), tf)[0])
    if first < lo:
        first += w
    grid = (hi - first) // w if tf != "W1" else (hi - first) // w
    empty = int(grid - len(agg))
    bars = {
        "open": complete["b"].to_numpy().astype(np.int64),
        "o": complete["open_e8"].to_numpy().astype(np.int64),
        "h": complete["high_e8"].to_numpy().astype(np.int64),
        "l": complete["low_e8"].to_numpy().astype(np.int64),
        "c": complete["close_e8"].to_numpy().astype(np.int64),
    }
    gapped_opens = agg.filter(pl.col("n") < w)["b"].to_list()
    info = {
        "complete": int(len(complete)),
        "gapped": gapped,
        "empty": empty,
        "gapped_opens": [
            datetime.fromtimestamp(x * 60, timezone.utc).isoformat() for x in gapped_opens[:20]
        ],
    }
    return bars, info


# ---------------------------------------------------------------- engine pieces


def run_positions(opens: np.ndarray, w: int) -> np.ndarray:
    pos = np.zeros(len(opens), dtype=np.int64)
    for i in range(1, len(opens)):
        pos[i] = pos[i - 1] + 1 if opens[i] == opens[i - 1] + w else 0
    return pos


def wilder_atr(bars: dict, w: int) -> np.ndarray:
    n = len(bars["c"])
    out = np.full(n, np.nan)
    h, l, c, op = bars["h"] / 1e8, bars["l"] / 1e8, bars["c"] / 1e8, bars["open"]
    seed: list[float] = []
    atr = None
    for i in range(1, n):
        if op[i] > op[i - 1] + w:  # hole: seed cleared, recurrence kept (atr.rs advance)
            seed.clear()
            continue
        tr = max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
        if atr is not None:
            atr = ((ATR_P - 1) * atr + tr) / ATR_P
        else:
            seed.append(tr)
            if len(seed) < ATR_P:
                continue
            atr = sum(seed) / ATR_P
        if math.isfinite(atr) and atr > 0:
            out[i] = atr
    return out


def warmed_ema(x: np.ndarray, pos: np.ndarray, period: int) -> np.ndarray:
    win = WARM * period
    m = win - period
    a = 2.0 / (period + 1.0)
    n = len(x)
    out = np.full(n, np.nan)
    if n < win:
        return out
    weights = a * (1.0 - a) ** np.arange(m)  # weight of x[i-j]
    rec = np.convolve(x, weights, mode="full")[:n]  # rec[i] = sum_j w_j x[i-j]
    csum = np.concatenate(([0.0], np.cumsum(x)))
    idx = np.arange(n)
    s_start = idx - win + 1
    ok = (pos + 1 >= win) & (s_start >= 0)
    sma = np.full(n, np.nan)
    sma[ok] = (csum[s_start[ok] + period] - csum[s_start[ok]]) / period
    out[ok] = (1.0 - a) ** m * sma[ok] + rec[ok]
    return out


def ls_slope(x: np.ndarray, pos: np.ndarray, nbars: int) -> np.ndarray:
    n = len(x)
    out = np.full(n, np.nan)
    if n < nbars:
        return out
    t = np.arange(nbars, dtype=float) - (nbars - 1) / 2.0
    var = float((t * t).sum())
    # out[i] = sum_t t_k * x[i-n+1+k] / var ; convolution reverses the kernel
    cov = np.convolve(x, t[::-1], mode="full")[:n]
    ok = pos + 1 >= nbars
    out[ok] = cov[ok] / var
    return out


def pivots(bars: dict, pos: np.ndarray, k: int) -> tuple[np.ndarray, np.ndarray]:
    """Boolean pivot-high / pivot-low at each bar index (strict, window inside one run)."""
    h, l = bars["h"], bars["l"]
    n = len(h)
    ph = np.zeros(n, dtype=bool)
    pl_ = np.zeros(n, dtype=bool)
    # window [i-k, i+k] in one run <=> pos[i+k] >= 2k
    for i in range(k, n - k):
        if pos[i + k] < 2 * k:
            continue
        hi, lo = h[i], l[i]
        nb_h = np.concatenate((h[i - k : i], h[i + 1 : i + k + 1]))
        nb_l = np.concatenate((l[i - k : i], l[i + 1 : i + k + 1]))
        ph[i] = bool((hi > nb_h).all())
        pl_[i] = bool((lo < nb_l).all())
    return ph, pl_


class Structure:
    """`trend/swings.rs` build_structure, applied incrementally."""

    def __init__(self) -> None:
        self.swings: list[tuple[int, bool, int]] = []  # (index, high, price_e8)
        self.pattern = None  # +1 / -1 / 0
        self.side = 0
        self.origin = None  # (index, high, price)
        self.flip_at = None  # bar index of availability
        self.flip_opposite = False
        self.flips: list[dict] = []
        # legs as (start_index, size) for low->high (up) and high->low (down) pairs
        self.up_legs: list[list[int]] = []
        self.dn_legs: list[list[int]] = []

    def _last_two(self, high: bool):
        got = []
        for s in reversed(self.swings):
            if s[1] == high:
                got.append(s)
                if len(got) == 2:
                    return got[1], got[0]
        return None

    def _legs_on_append(self) -> None:
        if len(self.swings) < 2:
            return
        a, b = self.swings[-2], self.swings[-1]
        if (not a[1]) and b[1]:
            self.up_legs.append([a[0], b[2] - a[2]])
        elif a[1] and not b[1]:
            self.dn_legs.append([a[0], a[2] - b[2]])

    def _legs_on_replace(self) -> None:
        if len(self.swings) < 2:
            return
        a, b = self.swings[-2], self.swings[-1]
        if (not a[1]) and b[1]:
            self.up_legs[-1][1] = b[2] - a[2]
        elif a[1] and not b[1]:
            self.dn_legs[-1][1] = a[2] - b[2]

    def record(self, index: int, high: bool, price: int, avail: int) -> bool:
        if self.swings and self.swings[-1][1] == high:
            last = self.swings[-1]
            more = price > last[2] if high else price < last[2]
            if more:
                self.swings[-1] = (index, high, price)
                self._legs_on_replace()
                self._apply_pattern(avail)
            return more
        self.swings.append((index, high, price))
        self._legs_on_append()
        self._apply_pattern(avail)
        return True

    def _apply_pattern(self, avail: int) -> None:
        hs, ls = self._last_two(True), self._last_two(False)
        if hs is None or ls is None:
            self.pattern = None
            return
        up = hs[1][2] > hs[0][2] and ls[1][2] > ls[0][2]
        dn = hs[1][2] < hs[0][2] and ls[1][2] < ls[0][2]
        if up:
            pat, side, origin = 1, 1, ls[0]
        elif dn:
            pat, side, origin = -1, -1, hs[0]
        else:
            pat, side, origin = 0, 0, None
        self.pattern = pat
        if side != 0 and side != self.side:
            opposite = self.side != 0
            self.side, self.origin, self.flip_at, self.flip_opposite = side, origin, avail, opposite
            self.flips.append({"side": side, "origin": origin[0], "at": avail, "opposite": opposite})


def is_weak_er(c: np.ndarray, t: int, up: bool) -> bool:
    w = c[t - ER_BARS : t + 1].astype(object)  # exact integers
    net = (w[-1] - w[0]) if up else (w[0] - w[-1])
    path = sum(abs(int(w[i + 1]) - int(w[i])) for i in range(ER_BARS))
    if path == 0:
        return True
    return net <= 0 or net * net * ER_BARS < path * path


def assess_series(bars: dict, tf: str) -> dict:
    """Per-bar readings of the engine at each bar close of `tf`."""
    w = TF_MIN[tf]
    k = PIVOT_K[tf]
    n = len(bars["c"])
    pos = run_positions(bars["open"], w)
    x = bars["c"] / 1e8
    atr = wilder_atr(bars, w)
    ema_f = warmed_ema(x, pos, EMA_FAST)
    ema_s = warmed_ema(x, pos, EMA_SLOW)
    slope = ls_slope(x, pos, SLOPE_BARS[tf])
    ph, plo = pivots(bars, pos, k)

    e_vote = np.where(np.isnan(ema_f) | np.isnan(ema_s), np.nan, np.sign(ema_f - ema_s))
    s_ok = ~np.isnan(slope) & ~np.isnan(atr)
    s_vote = np.where(s_ok, np.sign(slope), np.nan)
    p_vote = np.full(n, np.nan)
    side = np.zeros(n)
    health = np.empty(n, dtype=object)
    health_noer = np.empty(n, dtype=object)  # counterfactual: the ER cut removed
    maturity = np.empty(n, dtype=object)
    er_weak = np.full(n, np.nan)
    retr = np.empty(n, dtype=object)
    asym = np.full(n, np.nan)
    legs_n = np.zeros(n, dtype=np.int64)
    neg_legs = 0

    st = Structure()
    h, l, c = bars["h"], bars["l"], bars["c"]
    # running extremes since the last low swing (max high) and the last high swing (min low)
    last_low_idx = last_high_idx = None
    run_max = run_min = None

    for t in range(n):
        i = t - k
        if i >= 0 and pos[t] >= 2 * k:
            for high in (True, False):
                hit = ph[i] if high else plo[i]
                if not hit:
                    continue
                price = int(h[i]) if high else int(l[i])
                if st.record(i, high, price, t):
                    if high:
                        last_high_idx = i
                        run_min = int(l[i : t + 1].min())
                    else:
                        last_low_idx = i
                        run_max = int(h[i : t + 1].max())
        if last_low_idx is not None and run_max is not None:
            run_max = max(run_max, int(h[t]))
        if last_high_idx is not None and run_min is not None:
            run_min = min(run_min, int(l[t]))

        if st.pattern is not None:
            p_vote[t] = st.pattern
        side[t] = st.side

        # ③ health and ④ maturity against the structure side
        if st.side == 0:
            health[t] = UNK
            health_noer[t] = UNK
            maturity[t] = UNK
            continue
        up = st.side == 1
        er_ok = pos[t] >= ER_BARS
        weak = is_weak_er(c, t, up) if er_ok else None
        if weak is not None:
            er_weak[t] = float(weak)
        # retracement from the last opposite-kind swing
        rclass = None
        if up and last_low_idx is not None:
            sw_price = next(s[2] for s in reversed(st.swings) if not s[1])
            leg = run_max - sw_price
            pull = run_max - int(c[t])
        elif (not up) and last_high_idx is not None:
            sw_price = next(s[2] for s in reversed(st.swings) if s[1])
            leg = sw_price - run_min
            pull = int(c[t]) - run_min
        else:
            leg = 0
            pull = 0
        if leg > 0:
            ratio = pull / leg
            rclass = "INVALID" if ratio > RETRACE_INVALID else ("SHALLOW" if ratio < RETRACE_SHALLOW else "NORMAL")
        retr[t] = rclass
        legs = st.up_legs if up else st.dn_legs
        starts = [lg[0] for lg in legs]
        since = legs[bisect.bisect_left(starts, st.origin[0]) :]
        legs_n[t] = len(since)
        a_flag = None
        if len(since) >= 2:
            a_flag = since[-1][1] < LEG_SYM_MIN * since[-2][1]
            asym[t] = float(a_flag)
        if weak is None or rclass is None:
            health[t] = UNK
        elif rclass == "INVALID":
            health[t] = "BROKEN"
        elif weak or a_flag is True:
            health[t] = "WEAKENING"
        else:
            health[t] = "HEALTHY"
        if weak is None or rclass is None:
            health_noer[t] = UNK
        elif rclass == "INVALID":
            health_noer[t] = "BROKEN"
        elif a_flag is True:
            health_noer[t] = "WEAKENING"
        else:
            health_noer[t] = "HEALTHY"
        # maturity
        prior = [lg[1] for lg in legs]
        last = st.swings[-1]
        if last[1] != up:  # leg in progress from an opposite-kind swing
            cur = (run_max - last[2]) if up else (last[2] - run_min)
        else:
            cur = prior.pop() if prior else 0
        pool = prior[-MAT_MEDIAN_LEGS:]
        if len(pool) < MAT_MEDIAN_MIN:
            maturity[t] = UNK
        else:
            srt = sorted(pool)
            mid = len(srt) // 2
            twice_med = 2 * srt[mid] if len(srt) % 2 else srt[mid - 1] + srt[mid]
            late = len(since) >= LATE_LEGS or cur >= twice_med
            maturity[t] = "LATE" if late else ("EARLY" if len(since) <= EARLY_MAX else "MID")
    neg_legs = sum(1 for lg in st.up_legs + st.dn_legs if lg[1] <= 0)

    return {
        "pos": pos,
        "atr": atr,
        "e": e_vote,
        "s": s_vote,
        "p": p_vote,
        "side": side,
        "health": health,
        "health_noer": health_noer,
        "maturity": maturity,
        "er_weak": er_weak,
        "retr": retr,
        "asym": asym,
        "legs_n": legs_n,
        "flips": st.flips,
        "n_swings": len(st.swings),
        "neg_legs": neg_legs,
        "ema_short_run": (pos + 1 < WARM * EMA_SLOW),
    }


def classify(votes: tuple) -> str:
    if any(v is None or (isinstance(v, float) and math.isnan(v)) for v in votes):
        return UNK
    has_up = any(v == 1 for v in votes)
    has_dn = any(v == -1 for v in votes)
    if has_up and has_dn:
        return TRANS
    if all(v == votes[0] for v in votes):
        return UP if votes[0] == 1 else (DOWN if votes[0] == -1 else RANGE)
    return RANGE


def arm_states(r: dict) -> dict[str, list[str]]:
    e, s, p, side = r["e"], r["s"], r["p"], r["side"]
    n = len(e)
    raw = [classify((e[t], s[t], p[t])) for t in range(n)]
    side_v = [np.nan if side[t] == 0 or math.isnan(p[t]) else side[t] for t in range(n)]
    out = {"RAW": raw}
    out["SIDE"] = [classify((e[t], s[t], side_v[t])) for t in range(n)]
    side2 = []
    for t in range(n):
        if raw[t] == UNK or math.isnan(side_v[t]):
            side2.append(UNK)
            continue
        sd = side_v[t]
        if e[t] == -sd and s[t] == -sd:
            side2.append(TRANS)
        else:
            side2.append(UP if sd == 1 else DOWN)
    out["SIDE2"] = side2

    def hysteresis(nreq: int, rule: str) -> list[str]:
        res = []
        state = 0
        pending = 0
        for t in range(n):
            if raw[t] == UNK:
                state, pending = 0, 0
                res.append(UNK)
                continue
            votes = (e[t], s[t], p[t])
            if state != 0:
                if rule == "not2":
                    leave = sum(1 for v in votes if v != state) >= 2
                else:  # "opp2"
                    leave = sum(1 for v in votes if v == -state) >= 2
                pending = pending + 1 if leave else 0
                if pending >= nreq:
                    state, pending = 0, 0
                else:
                    res.append(UP if state == 1 else DOWN)
                    continue
            if raw[t] in (UP, DOWN):
                state = 1 if raw[t] == UP else -1
            res.append(raw[t])
        return res

    out["HYS_N1"] = hysteresis(1, "not2")
    out["HYS_N2"] = hysteresis(2, "not2")
    out["HYS_N3"] = hysteresis(3, "not2")
    out["HYS_OPP"] = hysteresis(1, "opp2")
    return out


# ---------------------------------------------------------------- metrics


def episodes(states: list[str]) -> list[tuple[str, int, int]]:
    eps = []
    start = 0
    for t in range(1, len(states) + 1):
        if t == len(states) or states[t] != states[start]:
            eps.append((states[start], start, t - start))
            start = t
    return eps


def flicker_metrics(states: list[str]) -> dict:
    n = len(states)
    changes = sum(1 for t in range(1, n) if states[t] != states[t - 1])
    eps = episodes(states)
    share = Counter(states)
    label = [x if x in (UP, DOWN) else "NONE" for x in states]
    dir_changes = sum(1 for t in range(1, n) if label[t] != label[t - 1])
    d = {
        "bars": n,
        "share": {k: share.get(k, 0) / n for k in (UP, DOWN, RANGE, TRANS, UNK)},
        "changes_per_100": 100.0 * changes / max(n - 1, 1),
        "dir_changes_per_100": 100.0 * dir_changes / max(n - 1, 1),
    }
    for lab in (UP, DOWN, RANGE, TRANS):
        lens = [ln for s, _, ln in eps if s == lab]
        d[f"dwell_{lab}"] = {
            "episodes": len(lens),
            "median": float(np.median(lens)) if lens else None,
            "p10": float(np.percentile(lens, 10)) if lens else None,
            "le3_share": (sum(1 for x in lens if x <= 3) / len(lens)) if lens else None,
        }
    dir_lens = [ln for s, _, ln in eps if s in (UP, DOWN)]
    d["dir_episode_median"] = float(np.median(dir_lens)) if dir_lens else None
    d["dir_episode_max"] = int(max(dir_lens)) if dir_lens else None
    d["dir_episode_le3_share"] = (sum(1 for x in dir_lens if x <= 3) / len(dir_lens)) if dir_lens else None
    # interruptions: UP -> (RANGE|TRANSITION, <=3 bars) -> UP, and mirror
    inter = 0
    for j in range(1, len(eps) - 1):
        a, b, c = eps[j - 1], eps[j], eps[j + 1]
        if a[0] in (UP, DOWN) and c[0] == a[0] and b[0] in (RANGE, TRANS) and b[2] <= 3:
            inter += 1
    d["short_interruptions"] = inter
    return d


def cluster_mean(values: np.ndarray, clusters: np.ndarray) -> tuple[float, float, int]:
    nv = len(values)
    if nv == 0:
        return float("nan"), float("nan"), 0
    mu = float(values.mean())
    dev = values - mu
    order = np.argsort(clusters, kind="stable")
    cs = clusters[order]
    ds = dev[order]
    bounds = np.flatnonzero(np.diff(cs)) + 1
    sums = np.add.reduceat(ds, np.concatenate(([0], bounds)))
    se = math.sqrt(float((sums**2).sum())) / nv
    return mu, se, nv


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    log = open(out / "run.log", "w", encoding="utf-8")

    def say(*a):
        msg = " ".join(str(x) for x in a)
        print(msg, flush=True)
        log.write(msg + "\n")
        log.flush()

    t_start = time.time()
    result: dict = {"window": [T0.isoformat(), T1.isoformat()], "symbols": SYMBOLS, "per": {}}
    # pooled collectors
    fwd = defaultdict(lambda: defaultdict(list))  # (tf, h) -> per-symbol arrays
    attrib = defaultdict(Counter)
    vote_cfg = defaultdict(Counter)
    lead = defaultdict(list)  # tf -> slope lead vs EMA cross (bars)
    lead_never = Counter()
    turn_lag = defaultdict(lambda: defaultdict(list))  # tf -> what -> lags
    turn_tally = defaultdict(lambda: defaultdict(Counter))  # tf -> what -> already/miss/fresh
    last_to_align = defaultdict(Counter)
    hm = defaultdict(Counter)  # (tf, "health"/"maturity", dir) counts
    flick = {}
    frame_rows = defaultdict(Counter)  # arm -> Counter of (source)
    rank_rows = defaultdict(Counter)  # (arm, card tf) -> row
    flow_rows = defaultdict(Counter)

    for sym in SYMBOLS:
        df = load_minutes(sym)
        say(f"{sym}: minutes {len(df):,} ({time.time() - t_start:.1f}s)")
        per = {"gaps": gap_stats(df["m"].to_numpy())}
        series = {}
        for tf in ("H1", "H4", "D1", "W1"):
            bars, info = aggregate(df, tf)
            r = assess_series(bars, tf)
            st = arm_states(r)
            series[tf] = (bars, r, st)
            raw = st["RAW"]
            first_valid = next((t for t, v in enumerate(raw) if v != UNK), None)
            info["first_valid"] = (
                None
                if first_valid is None
                else datetime.fromtimestamp((bars["open"][first_valid] + TF_MIN[tf]) * 60, timezone.utc).isoformat()
            )
            info["n_swings"] = r["n_swings"]
            info["nonpositive_legs"] = r["neg_legs"]
            per[tf] = info
            say(f"  {tf}: bars {info['complete']} gapped {info['gapped']} empty {info['empty']} first_valid {info['first_valid']}")
            if first_valid is None:
                continue
            ev = slice(first_valid, len(raw))
            closes_m = bars["open"] + TF_MIN[tf]
            # gap-induced unknown inside the eval period
            unk_eval = [t for t in range(first_valid, len(raw)) if raw[t] == UNK]
            info["eval_bars"] = len(raw) - first_valid
            info["eval_unknown"] = len(unk_eval)
            info["eval_unknown_short_ema_run"] = int(sum(1 for t in unk_eval if r["ema_short_run"][t]))
            for arm in ARMS:
                flick[(sym, tf, arm)] = flicker_metrics(st[arm][ev])
            # vote configuration & attribution (RAW)
            e, s, p = r["e"], r["s"], r["p"]
            for t in range(first_valid, len(raw)):
                if raw[t] != UNK:
                    vote_cfg[tf][(int(e[t]), int(s[t]), int(p[t]))] += 1
                if t > first_valid and raw[t] != raw[t - 1] and UNK not in (raw[t], raw[t - 1]):
                    changed = "".join(
                        n for n, a, b in (("E", e[t], e[t - 1]), ("S", s[t], s[t - 1]), ("P", p[t], p[t - 1])) if a != b
                    )
                    attrib[tf][changed or "none"] += 1
                if (
                    t > first_valid
                    and raw[t] in (UP, DOWN)
                    and raw[t - 1] != raw[t]
                    and raw[t - 1] != UNK
                ):
                    sd = 1 if raw[t] == UP else -1
                    late = [n for n, a in (("E", e[t - 1]), ("S", s[t - 1]), ("P", p[t - 1])) if a != sd]
                    last_to_align[tf]["+".join(late) or "none"] += 1
            # slope lead vs EMA cross (+ = slope turned first; the forward search stops when the
            # EMA order flips back, counted as "never")
            for t in range(max(first_valid, 1), len(raw)):
                if math.isnan(e[t]) or math.isnan(e[t - 1]) or e[t] == e[t - 1] or e[t] == 0:
                    continue
                sd = e[t]
                if not math.isnan(s[t]) and s[t] == sd:
                    j = t
                    while j - 1 >= 0 and not math.isnan(s[j - 1]) and s[j - 1] == sd:
                        j -= 1
                    lead[tf].append(t - j)
                else:
                    j = t + 1
                    while j < len(raw) and e[j] == sd and not (not math.isnan(s[j]) and s[j] == sd):
                        j += 1
                    if j < len(raw) and e[j] == sd:
                        lead[tf].append(-(j - t))
                    else:
                        lead_never[tf] += 1
            # turn lags from the structure origin swing (the ex-post extreme) of every opposite
            # side flip: "already" = the reading was on the new side at the extreme (it never
            # registered the previous side), "miss" = it did not reach the new side before the
            # next side flip, else the lag in bars.
            flips = r["flips"]
            for fi, fl in enumerate(flips):
                if not fl["opposite"] or fl["origin"] < first_valid:
                    continue
                o, sd = fl["origin"], fl["side"]
                nxt = flips[fi + 1]["at"] if fi + 1 < len(flips) else len(raw)
                turn_lag[tf]["structure_confirmed"].append(fl["at"] - o)
                want = UP if sd == 1 else DOWN
                readers = {
                    "ema_order": lambda j: not math.isnan(e[j]) and e[j] == sd,
                    "slope_sign": lambda j: not math.isnan(s[j]) and s[j] == sd,
                }
                for arm in ARMS:
                    readers[f"dir_{arm}"] = lambda j, a=arm: st[a][j] == want
                for what, pred in readers.items():
                    if pred(o):
                        turn_tally[tf][what]["already"] += 1
                        continue
                    hit = next((j for j in range(o, nxt) if pred(j)), None)
                    if hit is None:
                        turn_tally[tf][what]["miss"] += 1
                    else:
                        turn_tally[tf][what]["fresh"] += 1
                        turn_lag[tf][what].append(hit - o)
            # health / maturity distributions (eval, by raw direction)
            for t in range(first_valid, len(raw)):
                key = raw[t] if raw[t] in (UP, DOWN) else "NON_DIR"
                hm[(tf, "health", key)][r["health"][t]] += 1
                hm[(tf, "maturity", key)][r["maturity"][t]] += 1
                hm[(tf, "health_noer", key)][r["health_noer"][t]] += 1
                if not math.isnan(r["er_weak"][t]):
                    hm[(tf, "er_weak", key)][int(r["er_weak"][t])] += 1
                hm[(tf, "retr", key)][r["retr"][t]] += 1
                if not math.isnan(r["asym"][t]):
                    hm[(tf, "asym", key)][int(r["asym"][t])] += 1
            # forward moves (ATR units), H1/H4/D1 only: arrays per (tf, hz), one row per symbol
            if tf != "W1":
                c = bars["c"] / 1e8
                atr = r["atr"]
                sym_no = SYMBOLS.index(sym)
                months = (closes_m // 1440 // 30).astype(np.int64)  # 30-day cluster buckets
                for hz in HORIZONS:
                    target = closes_m + hz * TF_MIN[tf]
                    j = np.searchsorted(closes_m, target)
                    jj = np.minimum(j, len(closes_m) - 1)
                    ok = (j < len(closes_m)) & (closes_m[jj] == target) & ~np.isnan(atr)
                    ok[:first_valid] = False
                    idx = np.flatnonzero(ok)
                    y = (c[jj[idx]] - c[idx]) / atr[idx]
                    fwd[(tf, hz)]["y"].append(y)
                    fwd[(tf, hz)]["cl"].append(months[idx] * 10 + sym_no)
                    fwd[(tf, hz)]["sym"].append(np.full(len(idx), sym_no))
                    for arm in ARMS:
                        fwd[(tf, hz)][arm].append(np.array(st[arm], dtype=object)[idx].astype(str))
        # map frame at 1H closes from BACKTEST_START
        b1, r1, st1 = series["H1"]
        c1 = b1["open"] + 60
        lo = minute_index(BACKTEST_START)
        tf_close = {tf: series[tf][0]["open"] + TF_MIN[tf] for tf in ("H4", "D1", "W1")}
        # latest bar of each TF closed by the 1H close (the engine reads the prefix closed by T)
        jlat = {tf: np.searchsorted(tf_close[tf], c1, side="right") - 1 for tf in tf_close}
        for arm in ARMS:
            for t in range(len(c1)):
                if c1[t] < lo:
                    continue

                def latest(tf):
                    j = int(jlat[tf][t])
                    return series[tf][2][arm][j] if j >= 0 else UNK

                d1, w1, h4 = latest("D1"), latest("W1"), latest("H4")
                trans = TRANS in (d1, w1)
                if d1 in (UP, DOWN):
                    bias, src = d1, "D1"
                elif w1 in (UP, DOWN):
                    bias, src = w1, "W1"
                elif RANGE in (d1, w1) and not trans:
                    bias, src = "NEUTRAL", "RANGE"
                else:
                    bias, src = "NEUTRAL", TRANS
                if trans:
                    src = TRANS
                frame_rows[arm][src] += 1
                frame_rows[arm]["bias_" + bias] += 1
                flow_rows[arm][h4] += 1
                if arm == "RAW":
                    frame_rows["W1_state"][w1] += 1
                    frame_rows["D1_state"][d1] += 1
                # rank rows from the trend part only (hazard / TF_CONFLICT not reconstructed)
                for card_tf in ("H1", "H4"):
                    for hkey, tag in (("health", ""), ("health_noer", "+noER")):
                        if card_tf == "H1":
                            hlt = r1[hkey][t]
                        else:
                            j = int(jlat["H4"][t])
                            hlt = series["H4"][1][hkey][j] if j >= 0 else UNK
                        if src == TRANS:
                            row = "row1_transition"
                        elif bias == "NEUTRAL":
                            row = "row2_neutral_range"
                        elif hlt != "HEALTHY":
                            row = "row3_not_healthy"
                        else:
                            row = "row4_5_healthy"
                        rank_rows[(arm + tag, card_tf)][row] += 1
        result["per"][sym] = per
        del df, series
        say(f"{sym} done ({time.time() - t_start:.1f}s)")

    # ---- pooled flicker
    pooled_flicker = {}
    for tf in ("H1", "H4", "D1", "W1"):
        for arm in ARMS:
            rows = [flick[(s, tf, arm)] for s in SYMBOLS if (s, tf, arm) in flick]
            if not rows:
                continue
            nb = sum(r["bars"] for r in rows)
            pooled_flicker[f"{tf}|{arm}"] = {
                "bars": nb,
                "share": {
                    k: sum(r["share"][k] * r["bars"] for r in rows) / nb for k in (UP, DOWN, RANGE, TRANS, UNK)
                },
                "changes_per_100": sum(r["changes_per_100"] * r["bars"] for r in rows) / nb,
                "dir_changes_per_100": sum(r["dir_changes_per_100"] * r["bars"] for r in rows) / nb,
                "dir_episode_median_by_symbol": [r["dir_episode_median"] for r in rows],
                "dir_episode_le3_share_by_symbol": [r["dir_episode_le3_share"] for r in rows],
                "short_interruptions": sum(r["short_interruptions"] for r in rows),
                "dwell": {lab: [r[f"dwell_{lab}"] for r in rows] for lab in (UP, DOWN, RANGE, TRANS)},
            }
    result["flicker"] = pooled_flicker
    result["flicker_by_symbol"] = {f"{s}|{tf}|{a}": v for (s, tf, a), v in flick.items()}
    result["vote_config"] = {tf: {str(k): v for k, v in c.most_common()} for tf, c in vote_cfg.items()}
    result["change_attribution"] = {tf: dict(c.most_common()) for tf, c in attrib.items()}
    result["last_to_align"] = {tf: dict(c.most_common()) for tf, c in last_to_align.items()}
    result["slope_lead_vs_ema_cross"] = {
        tf: {
            "n": len(v),
            "median": float(np.median(v)),
            "p25": float(np.percentile(v, 25)),
            "p75": float(np.percentile(v, 75)),
            "slope_first_share": float(np.mean(np.array(v) > 0)),
            "same_bar_share": float(np.mean(np.array(v) == 0)),
            "ema_recrossed_before_slope": lead_never[tf],
        }
        for tf, v in lead.items()
        if v
    }
    result["turn_lag_from_origin"] = {
        tf: {
            what: {
                "n": len(v),
                "median": float(np.median(v)),
                "p25": float(np.percentile(v, 25)),
                "p75": float(np.percentile(v, 75)),
            }
            for what, v in d.items()
            if v
        }
        for tf, d in turn_lag.items()
    }
    result["turn_tally"] = {tf: {w: dict(c) for w, c in d.items()} for tf, d in turn_tally.items()}
    result["health_maturity"] ={f"{k[0]}|{k[1]}|{k[2]}": dict(v) for k, v in hm.items()}
    fw, hd, fw_sym = {}, {}, {}
    for (tf, hz), d in fwd.items():
        y = np.concatenate(d["y"])
        cl = np.concatenate(d["cl"])
        sy = np.concatenate(d["sym"])
        states = {arm: np.concatenate(d[arm]) for arm in ARMS}
        for arm in ARMS:
            sa = states[arm]
            for stt in (UP, DOWN, RANGE, TRANS, UNK):
                mask = sa == stt
                sign = -1.0 if stt == DOWN else 1.0
                mu, se, nv = cluster_mean(sign * y[mask], cl[mask])
                fw[f"{tf}|{arm}|{stt}|{hz}"] = {
                    "n": nv,
                    "mean_signed" if stt in (UP, DOWN) else "mean_raw": mu,
                    "se_cluster": se,
                    "hit": float(np.mean(sign * y[mask] > 0)) if nv else None,
                    "mean_abs": float(np.mean(np.abs(y[mask]))) if nv else None,
                }
                if stt in (UP, DOWN):
                    for k, s in enumerate(SYMBOLS):
                        m2 = mask & (sy == k)
                        fw_sym[f"{tf}|{arm}|{stt}|{hz}|{s}"] = float((sign * y[m2]).mean()) if m2.any() else None
            # all directional bars pooled: signed move (UP +, DOWN -)
            dmask = (sa == UP) | (sa == DOWN)
            sgn = np.where(sa == UP, 1.0, -1.0)
            mu, se, nv = cluster_mean((sgn * y)[dmask], cl[dmask])
            fw[f"{tf}|{arm}|DIR|{hz}"] = {"n": nv, "mean_signed": mu, "se_cluster": se,
                                          "hit": float(np.mean((sgn * y)[dmask] > 0)) if nv else None}
            if arm != "RAW":
                raw_dir = (states["RAW"] == UP) | (states["RAW"] == DOWN)
                hmask = dmask & ~raw_dir
                mu, se, nv = cluster_mean((sgn * y)[hmask], cl[hmask])
                hd[f"{tf}|{arm}|{hz}"] = {"n": nv, "mean_signed": mu, "se_cluster": se,
                                          "hit": float(np.mean((sgn * y)[hmask] > 0)) if nv else None}
    result["forward"] = fw
    result["forward_by_symbol"] = fw_sym
    result["held_over"] = hd
    result["map_frame_1h_closes_from_2022_08"] = {a: dict(c) for a, c in frame_rows.items()}
    result["flow_4h_at_1h_closes"] = {a: dict(c) for a, c in flow_rows.items()}
    result["rank_rows_trend_only"] = {f"{a}|{tf}": dict(c) for (a, tf), c in rank_rows.items()}
    result["elapsed_s"] = time.time() - t_start
    (out / "trend_study.json").write_text(json.dumps(result, indent=1, default=str), encoding="utf-8")
    say(f"done {result['elapsed_s']:.1f}s -> {out / 'trend_study.json'}")


if __name__ == "__main__":
    main()
