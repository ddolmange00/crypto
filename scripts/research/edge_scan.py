"""Entry-edge scan (2026-10-21, 정민님 "1R·2R·3R 먼저 닿는 확률 찾아봐 — 분할진입할 건 분할, 1차만 할 건 1차만").

Offline research over the lake's 1m bars (no engine, no live store). For every level touch it
simulates pre-registered entry methods and measures, per entry, which of +1R / +2R / +3R the path
reaches before the stop (-1R from the average entry), plus the net result of a few exit rules
after maker/taker fees (the engine's 0.02 % / 0.05 %). Every figure is point-in-time: levels are
used only after they are confirmed, features read closed bars before the event.

Usage: py -3.12 scripts/research/edge_scan.py build   -> data/research_v3/edge_scan/events_<sym>.parquet
       py -3.12 scripts/research/edge_scan.py report  -> slice tables (discovery / validation)
Windows: discovery 2022-08-01..2023-12-31, validation 2024-01-01..2025-03-26 (RESEARCH minus
B08, feedback-v3-backtest-window-b08). 2026 is not read.
"""
from __future__ import annotations

import math
import json
import os
import sys
import time

import duckdb
import numpy as np
import polars as pl
from numba import njit

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
LAKE = os.path.join(ROOT, "data", "lake", "binance_um")
OUT = os.path.join(ROOT, "data", "research_v3", "edge_scan")
ALT_LAKE = os.path.join(ROOT, "data", "research_v3", "alt_lake", "binance_um")  # 연구용 추가 알트(fetch_alt_lake.py) — 운영 lake 아님


def lake(sym: str) -> str:
    """Lake root holding `sym`: the production lake for core symbols, the research alt copy otherwise."""
    return LAKE if os.path.isdir(os.path.join(LAKE, sym)) else ALT_LAKE
SYMBOLS = os.environ.get("EDGE_SYMS", "BTC,ETH,SOL,XRP").split(",")  # 2026-10-22: BNB 등 추가 심볼은 EDGE_SYMS로
START = os.environ.get("EDGE_START", "2022-08-01")
SPLIT = os.environ.get("EDGE_SPLIT", "2024-01-01")
END = os.environ.get("EDGE_END", "2025-03-26")
TAG = os.environ.get("EDGE_TAG", "")  # output suffix of a non-research window run (2026 one-shot)
WARMUP_DAYS = 60
MAKER, TAKER = 0.0002, 0.0005
MAX_HOLD_MIN = 3 * 1440
THROUGH = 0.0001  # a resting limit fills only when the 1m extreme trades 0.01 % through it
ROUND_STEP = {"BTC": 1000.0, "ETH": 100.0, "SOL": 10.0, "XRP": 0.1, "BNB": 10.0}
US = 1_000_000
MIN_US = 60 * US


# ----------------------------------------------------------------------------- holdout guard (D-34 · 10-25 R4)
HOLDOUT_LEDGER = os.path.join(ROOT, "config", "v3", "holdout_ledger.jsonl")
B08_OPENED_BY = {"RES-V3-02"}  # RESEARCH rows that open B08 for v3 development (정민님 2026-10-25)
# VALIDATION rows opened for one final test in this process — set only by a frozen final-test entry point that records the
# opening (terdien_v2.py final, 정민님 2026-10-25 "연구창 더 쓰고싶은거 써"); never set in exploratory code.
OPENED_VALIDATION: set[str] = set()


class HoldoutViolation(RuntimeError):
    """A research window touches a window the holdout ledger forbids for v3 research."""


def locked_windows(sym: str) -> list[tuple[str, int, int, str]]:
    """(id, t0_us, t1_us, rule) of the ledger rows that bind ``sym`` (config/v3/holdout_ledger.jsonl, the one source):
    B08-* = LAB Phase-2 FINAL, v3 use forbidden (STRATEGY D-34) · VALIDATION = no performance output · FINAL_LOCK = no read.
    A symbol the ledger does not list (research alt bundle) has no lock.
    B08 is open for research inside the RESEARCH rows named in B08_OPENED_BY (정민님 2026-10-25 approval, declared with
    `crypto-runtime holdout declare` — the row is the approval record); the part of B08 outside them stays locked."""
    out = []
    with open(HOLDOUT_LEDGER, encoding="utf-8") as f:
        rows = [json.loads(line) for line in f]
    opened = [(r["window"]["t0_us"], r["window"]["t1_us"]) for r in rows
              if r["id"] in B08_OPENED_BY and r["kind"] == "RESEARCH" and sym in r.get("symbols", [])]
    for r in rows:
            if sym not in r.get("symbols", []):
                continue
            w = r["window"]
            if r["id"].startswith("B08"):
                t0, t1 = w["t0_us"], w["t1_us"]
                for a, b in opened:  # one contiguous research row: keep the remainder after it
                    if a <= t0 < b:
                        t0 = min(b, t1)
                if t0 < t1:
                    out.append((r["id"], t0, t1, "eval"))
            elif r["kind"] == "VALIDATION" and r["id"] not in OPENED_VALIDATION:
                out.append((r["id"], w["t0_us"], w["t1_us"], "eval"))
            elif r["kind"] == "FINAL_LOCK":
                out.append((r["id"], w["t0_us"], w["t1_us"], "read"))
    return out


def assert_window_allowed(sym: str, start: str, end: str, read_from: str | None = None) -> None:
    """Refuse an evaluation window [start, end) that overlaps a B08 / VALIDATION row, or a read [read_from, end) that
    overlaps a FINAL_LOCK row (D-34 — 10-25 review S1-2: the GAP window 2025-04-01..2026-05-15 ran through both)."""
    to_us = lambda d: int(np.datetime64(d, "us").astype(np.int64))
    s, e, r0 = to_us(start), to_us(end), to_us(read_from or start)
    for rid, t0, t1, rule in locked_windows(sym):
        lo = s if rule == "eval" else r0
        if lo < t1 and t0 < e:
            raise HoldoutViolation(f"{sym} window {read_from or start}..{end} overlaps holdout {rid} ({rule} forbidden) — "
                                   "pick another window; changing a lock is 정민님's decision (config/v3/holdout_ledger.jsonl)")


# ----------------------------------------------------------------------------- data
def real_sql(col: str) -> str:
    """Lake `*_e8` column → real units in DuckDB. Two encodings exist: Int64 = value × 1e8 (prices, funding, ratios — and
    every column of the research alt lake, `fetch_alt_lake.py`) and Decimal(38, 8) = the value itself (core-lake volumes,
    open interest). A blanket `/1e8` made core-symbol volume/OI 1e8× smaller than the alt symbols' (2026-10-25; desk feed
    had the same fix 2026-10-12, `crypto_desk_feed.real_units`)."""
    return f"(CASE WHEN typeof({col}) LIKE 'DECIMAL%' THEN {col}::DOUBLE ELSE {col}::DOUBLE / 1e8 END)"


def real_expr(df: pl.DataFrame, col: str) -> pl.Expr:
    """`real_sql` for a polars frame read straight from lake parquet."""
    e = pl.col(col).cast(pl.Float64)
    return e if isinstance(df.schema[col], pl.Decimal) else e / 1e8


def load_1m(sym: str) -> pl.DataFrame:
    lo = np.datetime64(START) - np.timedelta64(WARMUP_DAYS, "D")
    assert_window_allowed(sym, START, END, read_from=str(lo))
    q = f"""
      select epoch_us(open_time)::BIGINT t, open_e8/1e8 o, high_e8/1e8 h, low_e8/1e8 l, close_e8/1e8 c,
             {real_sql("volume_e8")} v, {real_sql("taker_buy_volume_e8")} tb
      from read_parquet('{lake(sym)}/{sym}/bars_1m/year=*/*/*.parquet')
      where open_time >= TIMESTAMP '{lo}' and open_time < TIMESTAMP '{END}'
      qualify row_number() over (partition by open_time order by revision desc) = 1
      order by 1"""
    tb = duckdb.connect().execute(q).fetch_arrow_table()
    d = pl.from_arrow(tb) if tb.num_rows else pl.DataFrame(schema={"t": pl.Int64, "o": pl.Float64, "h": pl.Float64, "l": pl.Float64, "c": pl.Float64, "v": pl.Float64, "tb": pl.Float64})
    if LIVE_TOPUP is not None:  # 섀도우 신호 엔진(scripts/ops/terdien_v2_live): 레이크가 아직 없는 최근 1분봉을 공개 REST 캐시로 잇는다
        x = LIVE_TOPUP(sym)
        if x is not None and x.height:
            last = int(d["t"].max()) if d.height else -1
            end = int(np.datetime64(END).astype("datetime64[us]").astype(np.int64))
            d = pl.concat([d, x.filter((pl.col("t") > last) & (pl.col("t") < end)).select(d.columns).cast(d.schema)])
    return d


LIVE_TOPUP = None  # sym → 1분봉 DataFrame(t, o, h, l, c, v, tb) — 연구 실행에선 None(레이크만)


def resample(m1: pl.DataFrame, minutes: int) -> pl.DataFrame:
    step = minutes * MIN_US
    return (m1.with_columns((pl.col("t") // step * step).alias("bt"))
            .group_by("bt", maintain_order=True)
            .agg(pl.col("o").first(), pl.col("h").max(), pl.col("l").min(), pl.col("c").last(), pl.col("v").sum())
            .rename({"bt": "t"})
            .with_columns((pl.col("t") + step).alias("close_t")))


def wilder_atr(df: pl.DataFrame, n: int = 14) -> np.ndarray:
    h, l, c = df["h"].to_numpy(), df["l"].to_numpy(), df["c"].to_numpy()
    pc = np.concatenate([[c[0]], c[:-1]])
    tr = np.maximum(h - l, np.maximum(abs(h - pc), abs(l - pc)))
    out = np.empty_like(tr)
    out[0] = tr[0]
    a = 1.0 / n
    for i in range(1, len(tr)):
        out[i] = out[i - 1] + a * (tr[i] - out[i - 1])
    return out


def ema(x: np.ndarray, n: int) -> np.ndarray:
    out = np.empty_like(x)
    out[0] = x[0]
    a = 2.0 / (n + 1)
    for i in range(1, len(x)):
        out[i] = out[i - 1] + a * (x[i] - out[i - 1])
    return out


def asof(times: np.ndarray, ref_close_t: np.ndarray, values: np.ndarray) -> np.ndarray:
    """Value of the last higher-TF bar CLOSED at or before each time (point-in-time)."""
    idx = np.searchsorted(ref_close_t, times, side="right") - 1
    out = np.full(len(times), np.nan)
    ok = idx >= 0
    out[ok] = values[idx[ok]]
    return out


# ----------------------------------------------------------------------------- levels
def swing_levels(df: pl.DataFrame, k: int, kind: str) -> list[tuple[int, float, str]]:
    """Confirmed pivots: a high (low) above (below) the k bars on each side, usable from the close
    of the k-th bar after it (no lookahead). Returns (available_from_us, price, kind)."""
    h, l, ct = df["h"].to_numpy(), df["l"].to_numpy(), df["close_t"].to_numpy()
    out = []
    for i in range(k, len(h) - k):
        if h[i] == h[i - k:i + k + 1].max():
            out.append((int(ct[i + k]), float(h[i]), f"{kind}_H"))
        if l[i] == l[i - k:i + k + 1].min():
            out.append((int(ct[i + k]), float(l[i]), f"{kind}_L"))
    return out


def period_levels(df: pl.DataFrame, kind: str) -> list[tuple[int, float, str]]:
    """Previous period high/low, usable from that period's close."""
    out = []
    for t, h, l in zip(df["close_t"].to_list(), df["h"].to_list(), df["l"].to_list()):
        out.append((int(t), float(h), f"{kind}_H"))
        out.append((int(t), float(l), f"{kind}_L"))
    return out


# ----------------------------------------------------------------------------- touch events
@njit(cache=True)
def find_touches(t, h, l, c, atr, lv_from, lv_px, lv_until, approach_k):
    """For each level, every approach episode: price was >= approach_k*ATR away on one side, then a
    1m bar touches the level. Emits (bar index, level index, side +1 = test from above (support),
    -1 = from below (resistance)). One event per approach; the level retires when a 1m close goes
    3 ATR through it (broken) or at lv_until."""
    ev_i, ev_lv, ev_side = [], [], []
    n = len(t)
    for j in range(len(lv_px)):
        p = lv_px[j]
        start = np.searchsorted(t, lv_from[j])
        armed_above = False
        armed_below = False
        for i in range(start, n):
            if t[i] >= lv_until[j]:
                break
            a = atr[i]
            if not (a > 0):
                continue
            if l[i] > p + approach_k * a:
                armed_above = True
            if h[i] < p - approach_k * a:
                armed_below = True
            if armed_above and l[i] <= p:
                ev_i.append(i); ev_lv.append(j); ev_side.append(1)
                armed_above = False
            elif armed_below and h[i] >= p:
                ev_i.append(i); ev_lv.append(j); ev_side.append(-1)
                armed_below = False
    return np.array(ev_i), np.array(ev_lv), np.array(ev_side)


# ----------------------------------------------------------------------------- outcome simulation
@njit(cache=True)
def path_outcome(h, l, c, start, entry, stop, long, max_bars):
    """From bar `start` (inclusive): bars until +1R/+2R/+3R and until the stop (-1R), and the
    results of the exit rules. Stop first on a same-bar tie (conservative). Returns
    (first1, first2, first3, stop_bar, r_tp1, r_tp2, r_tp3, r_half_be, r_runner, r_close)."""
    R = abs(entry - stop)
    n = len(h)
    end = min(n, start + max_bars)
    f1 = f2 = f3 = sb = -1
    # exit-rule state
    tp_done = np.zeros(3)  # tp1 tp2 tp3 results (nan = open)
    tp_open = np.ones(3, dtype=np.bool_)
    half = False; hb_res = 0.0; hb_stop = -1.0; hb_open = True; hb_peak = 0.0
    rn_stop = -1.0; rn_open = True; rn_peak = 0.0; rn_res = 0.0
    last = 0.0
    for i in range(start, end):
        fav = (h[i] - entry) / R if long else (entry - l[i]) / R
        adv = (l[i] - entry) / R if long else (entry - h[i]) / R
        last = (c[i] - entry) / R if long else (entry - c[i]) / R
        stopped = adv <= -1.0
        if stopped and sb < 0:
            sb = i - start
        if sb < 0 or sb > i - start:
            if fav >= 1 and f1 < 0: f1 = i - start
            if fav >= 2 and f2 < 0: f2 = i - start
            if fav >= 3 and f3 < 0: f3 = i - start
        for k in range(3):
            if tp_open[k]:
                if stopped:
                    tp_done[k] = -1.0; tp_open[k] = False
                elif fav >= k + 1:
                    tp_done[k] = k + 1.0; tp_open[k] = False
        if hb_open:
            if adv <= hb_stop:
                hb_res += (0.5 if half else 1.0) * hb_stop; hb_open = False
            else:
                if not half and fav >= 1:
                    half = True; hb_res = 0.5; hb_stop = 0.0; hb_peak = 1.0
                if half:
                    hb_peak = max(hb_peak, fav)
                    hb_stop = max(hb_stop, math.floor(hb_peak - 1.0))
        if rn_open:
            if adv <= rn_stop:
                rn_res = rn_stop; rn_open = False
            else:
                rn_peak = max(rn_peak, fav)
                if rn_peak >= 1:
                    rn_stop = max(rn_stop, math.floor(rn_peak - 1.0))
        if not (tp_open[0] or tp_open[1] or tp_open[2] or hb_open or rn_open):
            break
    for k in range(3):
        if tp_open[k]:
            tp_done[k] = last
    if hb_open:
        hb_res += (0.5 if half else 1.0) * last
    if rn_open:
        rn_res = last
    return f1, f2, f3, sb, tp_done[0], tp_done[1], tp_done[2], hb_res, rn_res, last


# ----------------------------------------------------------------------------- build
def build(sym: str) -> pl.DataFrame:
    t0 = time.time()
    m1 = load_1m(sym)
    t = m1["t"].to_numpy(); h = m1["h"].to_numpy(); l = m1["l"].to_numpy(); c = m1["c"].to_numpy()
    v = m1["v"].to_numpy(); tb = m1["tb"].to_numpy()
    m5, m15, h1, h4, d1 = (resample(m1, x) for x in (5, 15, 60, 240, 1440))
    w1 = resample(m1, 10080)
    a15 = wilder_atr(m15); a1h = wilder_atr(h1)
    atr15 = asof(t, m15["close_t"].to_numpy(), a15)
    atr1h = asof(t, h1["close_t"].to_numpy(), a1h)
    # trend features (closed bars only)
    c1h, c4h, c1d = h1["c"].to_numpy(), h4["c"].to_numpy(), d1["c"].to_numpy()
    e4f, e4s = ema(c4h, 20), ema(c4h, 50)
    e1d20, e1d50 = ema(c1d, 20), ema(c1d, 50)
    e1h50 = ema(c1h, 50)
    trend4h = asof(t, h4["close_t"].to_numpy(), np.sign(e4f - e4s))
    trend1d = asof(t, d1["close_t"].to_numpy(), np.sign(e1d20 - e1d50))
    # levels
    levels = []
    levels += swing_levels(h1, 3, "SW1H")
    levels += swing_levels(h4, 3, "SW4H")
    levels += period_levels(d1, "PD")
    levels += period_levels(w1, "PW")
    lv = pl.DataFrame(levels, schema=["from", "px", "kind"], orient="row").sort("from")
    lv_from = lv["from"].to_numpy().astype(np.int64)
    lv_px = lv["px"].to_numpy().astype(np.float64)
    lv_until = lv_from + 14 * 1440 * MIN_US
    ev_i, ev_lv, ev_side = find_touches(t, h, l, c, atr15, lv_from, lv_px, lv_until, 1.5)
    print(f"{sym}: bars {len(t)} levels {len(lv)} touches {len(ev_i)} ({time.time() - t0:.0f}s)")
    kinds = lv["kind"].to_list()
    rows = []
    c15_close_t = m15["close_t"].to_numpy(); c15 = m15["c"].to_numpy()
    c5_close_t = m5["close_t"].to_numpy(); c5o = m5["o"].to_numpy(); c5c = m5["c"].to_numpy(); c5h = m5["h"].to_numpy(); c5l = m5["l"].to_numpy()
    start_us = int(np.datetime64(START, "us").astype(np.int64))
    for i, j, side in zip(ev_i, ev_lv, ev_side):
        if t[i] < start_us:
            continue
        p = lv_px[j]; a1 = atr1h[i]; a15v = atr15[i]
        if not (a1 > 0 and a15v > 0):
            continue
        sup = side == 1  # support test from above
        feat = dict(sym=sym, t=int(t[i]), kind=kinds[j], level=p, sup=bool(sup),
                    trend4h=float(trend4h[i]), trend1d=float(trend1d[i]),
                    ret24=float(c[i - 1] / c[max(0, i - 1441)] - 1) if i > 1441 else np.nan,
                    atr_pct=float(a1 / c[i]), hour=int((t[i] // 3_600_000_000) % 24),
                    vol_ratio=float(v[i] / max(1e-9, v[max(0, i - 60):i].mean())) if i > 60 else np.nan,
                    buy_ratio=float(tb[max(0, i - 15):i].sum() / max(1e-9, v[max(0, i - 15):i].sum())) if i > 15 else np.nan,
                    above_e1h50=float(np.sign(c[i - 1] - asof(np.array([t[i]]), h1["close_t"].to_numpy(), e1h50)[0])))
        for stop_k in (0.5, 1.0):
            # --- reversal: long at support / short at resistance
            long = sup
            stop = p - stop_k * a1 if long else p + stop_k * a1
            # R1 touch limit, single leg (fills at the level on the touch bar; outcome from next bar)
            fp1, fw1, lf1, dead1 = _ladder_fill(h, l, i, [p], [1.0], long, stop, 60 * 4)
            if fw1 > 0:
                out = STOPPED if dead1 else path_outcome(h, l, c, lf1 + 1, p, stop, long, MAX_HOLD_MIN)
                rows.append({**feat, "method": "REV_TOUCH_1LEG", "stop_k": stop_k, "long": long, "entry": p, "stop": stop,
                             "fill_cost": MAKER, **_unpack(out)})
            # R2 ladder pre-placed: legs at p, p-1/3 S, p-2/3 S (weights 50/25/25), stop fixed
            S = abs(p - stop)
            legs = [p, p - S / 3, p - 2 * S / 3] if long else [p, p + S / 3, p + 2 * S / 3]
            w = [0.5, 0.25, 0.25]
            filled_px, filled_w, last_fill, dead = _ladder_fill(h, l, i, legs, w, long, stop, 60 * 4)
            if filled_w > 0:
                out = STOPPED if dead else path_outcome(h, l, c, last_fill + 1, filled_px, stop, long, MAX_HOLD_MIN)
                rows.append({**feat, "method": "REV_LADDER_3LEG", "stop_k": stop_k, "long": long, "entry": filled_px,
                             "stop": stop, "fill_cost": MAKER, "filled_w": filled_w, **_unpack(out)})
            # R3 reaction confirm: first 5m bar closing back on the level's entry side within 1h
            k5 = np.searchsorted(c5_close_t, t[i] + MIN_US, side="left")
            for q in range(k5, min(k5 + 12, len(c5c))):
                closes_back = c5c[q] > p and c5c[q] > c5o[q] if long else c5c[q] < p and c5c[q] < c5o[q]
                broke = (c5l[q] <= stop) if long else (c5h[q] >= stop)
                if broke:
                    break
                if closes_back:
                    bi = np.searchsorted(t, c5_close_t[q], side="left")
                    if bi < len(c):
                        ent = c[bi - 1]
                        out = path_outcome(h, l, c, bi, ent, stop, long, MAX_HOLD_MIN)
                        rows.append({**feat, "method": "REV_5M_CONFIRM", "stop_k": stop_k, "long": long, "entry": ent,
                                     "stop": stop, "fill_cost": TAKER, **_unpack(out)})
                    break
            # --- continuation: 15m close through the level by 0.25 ATR15 within 4h
            long_b = not sup
            k15 = np.searchsorted(c15_close_t, t[i] + MIN_US, side="left")
            for q in range(k15, min(k15 + 16, len(c15))):
                through = c15[q] < p - 0.25 * a15v if not long_b else c15[q] > p + 0.25 * a15v
                held = c15[q] > p + 0.5 * a1 if not long_b else c15[q] < p - 0.5 * a1  # bounced away instead
                if held:
                    break
                if through:
                    bi = np.searchsorted(t, c15_close_t[q], side="left")
                    if bi >= len(c):
                        break
                    ent = c[bi - 1]
                    stop_b = p + stop_k * a1 if not long_b else p - stop_k * a1
                    out = path_outcome(h, l, c, bi, ent, stop_b, long_b, MAX_HOLD_MIN)
                    rows.append({**feat, "method": "BRK_15M_CLOSE", "stop_k": stop_k, "long": long_b, "entry": ent,
                                 "stop": stop_b, "fill_cost": TAKER, **_unpack(out)})
                    # retest limit at the level within 4h after the break
                    fp, fw, lf, dead = _ladder_fill(h, l, bi, [p], [1.0], long_b, stop_b, 240)
                    if fw > 0:
                        out = STOPPED if dead else path_outcome(h, l, c, lf + 1, fp, stop_b, long_b, MAX_HOLD_MIN)
                        rows.append({**feat, "method": "BRK_RETEST_LIMIT", "stop_k": stop_k, "long": long_b,
                                     "entry": fp, "stop": stop_b, "fill_cost": MAKER, **_unpack(out)})
                    break
    df = pl.DataFrame(rows, infer_schema_length=None)
    print(f"{sym}: rows {len(df)} ({time.time() - t0:.0f}s)")
    return df


def _ladder_fill(h, l, i, legs, w, long, stop, window):
    """Pre-placed limits from bar i; a leg fills when the 1m low (high) reaches it, until the
    window ends or the stop trades (remaining legs cancelled). Returns (avg px, filled weight,
    index of the last filling bar)."""
    filled = [False] * len(legs)
    last = i
    stopped_bar = -1
    for b in range(i, min(len(h), i + window)):
        for k, px in enumerate(legs):
            thr = px * (1 - THROUGH) if long else px * (1 + THROUGH)
            if not filled[k] and ((l[b] <= thr) if long else (h[b] >= thr)):
                filled[k] = True
                last = b
        if (l[b] <= stop) if long else (h[b] >= stop):
            stopped_bar = b  # stop traded on this bar: whatever filled is stopped (conservative)
            break
        if all(filled):
            break
    fw = sum(wk for wk, f in zip(w, filled) if f)
    if fw == 0:
        return 0.0, 0.0, i, False
    avg = sum(px * wk for px, wk, f in zip(legs, w, filled) if f) / fw
    return avg, fw, last, stopped_bar >= 0


STOPPED = (-1, -1, -1, 0, -1.0, -1.0, -1.0, -1.0, -1.0, -1.0)


def _unpack(out):
    f1, f2, f3, sb, r1, r2, r3, rhb, rrn, rc = out
    return dict(first1=int(f1), first2=int(f2), first3=int(f3), stop_bar=int(sb), r_tp1=float(r1), r_tp2=float(r2),
                r_tp3=float(r3), r_half_be=float(rhb), r_runner=float(rrn), r_close=float(rc))


# ----------------------------------------------------------------------------- report
def load_events() -> pl.DataFrame:
    df = pl.concat([pl.read_parquet(os.path.join(OUT, f"events_{s}.parquet")) for s in SYMBOLS], how="diagonal_relaxed")
    df = df.with_columns(pl.col("long").cast(pl.Boolean), pl.col("sup").cast(pl.Boolean))
    R = (pl.col("entry") - pl.col("stop")).abs()
    cost_r = (pl.col("entry") * (pl.col("fill_cost") + TAKER)) / R  # entry fee + exit (taker worst case)
    split_us = int(np.datetime64(SPLIT, "us").astype(np.int64))
    return df.with_columns(
        cost_r=cost_r,
        hit1=(pl.col("first1") >= 0), hit2=(pl.col("first2") >= 0), hit3=(pl.col("first3") >= 0),
        window=pl.when(pl.col("t") < split_us).then(pl.lit("disc")).otherwise(pl.lit("val")),
        with4h=((pl.col("trend4h") > 0) == pl.col("long")) & (pl.col("trend4h") != 0),
        with1d=((pl.col("trend1d") > 0) == pl.col("long")) & (pl.col("trend1d") != 0),
        with24=((pl.col("ret24") > 0) == pl.col("long")),
        session=pl.when(pl.col("hour") < 8).then(pl.lit("ASIA")).when(pl.col("hour") < 13).then(pl.lit("EU")).otherwise(pl.lit("US")),
    ).with_columns(
        **{f"net_{x}": pl.col(f"r_{x}") - pl.col("cost_r") for x in ("tp1", "tp2", "tp3", "half_be", "runner")}
    )


def summarize(df: pl.DataFrame, by: list[str]) -> pl.DataFrame:
    return (df.group_by(by + ["window"]).agg(
        n=pl.len(), p1=pl.col("hit1").mean(), p2=pl.col("hit2").mean(), p3=pl.col("hit3").mean(),
        cost=pl.col("cost_r").mean(),
        **{f"e_{x}": pl.col(f"net_{x}").mean() for x in ("tp1", "tp2", "tp3", "half_be", "runner")},
        **{f"t_{x}": pl.col(f"net_{x}").mean() / (pl.col(f"net_{x}").std() / pl.len().sqrt()) for x in ("tp1", "tp2", "tp3", "half_be", "runner")},
    ).sort(by + ["window"]))


def main():
    os.makedirs(OUT, exist_ok=True)
    cmd = sys.argv[1] if len(sys.argv) > 1 else "build"
    if cmd == "build":
        for s in (sys.argv[2:] or SYMBOLS):
            build(s).write_parquet(os.path.join(OUT, f"events_{s}.parquet"))
    elif cmd == "report":
        df = load_events()
        pl.Config.set_tbl_rows(200); pl.Config.set_tbl_cols(30); pl.Config.set_tbl_width_chars(250)
        print(df.group_by("window").len())
        print(summarize(df, ["method", "stop_k"]))


if __name__ == "__main__":
    main()
