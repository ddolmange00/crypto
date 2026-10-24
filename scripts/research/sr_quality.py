"""Support / resistance definition study (2026-10-22, 정민님 "지지선 저항선 제대로 정의하고 연구해서").
Question: which point-in-time level definition actually holds price better than chance?
Pre-registered:
  levels  — PIV_1H / PIV_4H / PIV_1D (confirmed swing pivots k=3, live 60 days) · CLU2 / CLU3 (4H pivots of the last 90 days
            within 0.5·ATR4H of each other, a level is born when the cluster reaches 2 / 3 pivots; price = cluster mean) ·
            VP (30-day 1H volume-profile zone edges, top 20 % bins, renewed daily) · PD / PW (prior day / week high & low) ·
            RN (round numbers: BTC 1000, ETH 100, SOL 10, XRP 0.1) · MTF (a 4H pivot within 0.5·ATR4H of a live 1D pivot or PW).
  touch   — price ≥ 1.5·ATR1H away on one side, then a 1m bar reaches the level (edge_scan.find_touches).
  outcome — within 48 h: HOLD = price moves 2·ATR1H away on the approach side before trading 1·ATR1H through the level;
            BREAK = the reverse; neither = open (dropped).
  control — every level shifted by ±(1.5..3)·ATR1H (seeded random sign and size), same lifetime, same rules.
  report  — hold rate real vs shifted per definition and window (discovery / validation / 2026); lift = difference.
Output: sr_quality{TAG}.parquet (one row per touch)."""
import os, sys
import numpy as np, polars as pl
from numba import njit
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
from vp_pullback import daily_zones

H_US = 3600 * 10**6
D_US = 24 * H_US


@njit(cache=True)
def outcomes(h, l, ev_i, ev_lv, ev_side, lv_px, atr, end_min):
    n = len(ev_i); out = np.zeros(n, np.int8)
    for k in range(n):
        i = ev_i[k]; p = lv_px[ev_lv[k]]; a = atr[i]; up = ev_side[k] == 1  # support: approached from above
        if not (a > 0):
            continue
        for j in range(i, min(len(h), i + end_min)):
            if up:
                if l[j] <= p - a: out[k] = 2; break
                if h[j] >= p + 2 * a: out[k] = 1; break
            else:
                if h[j] >= p + a: out[k] = 2; break
                if l[j] <= p - 2 * a: out[k] = 1; break
    return out


def pivots(b, k, live_days, kind):
    h, l, ct = b["h"].to_numpy(), b["l"].to_numpy(), b["close_t"].to_numpy(); out = []
    for i in range(k, len(h) - k):
        if h[i] == h[i - k:i + k + 1].max(): out.append((int(ct[i + k]), float(h[i]), kind))
        if l[i] == l[i - k:i + k + 1].min(): out.append((int(ct[i + k]), float(l[i]), kind))
    return out


def clusters(b4, atr4):
    """CLU2 / CLU3: when a newly confirmed 4H pivot makes a cluster (within 0.5 ATR4H, last 90 days) reach 2 or 3 members."""
    pv = pivots(b4, 3, 0, "x"); ct = b4["close_t"].to_numpy(); out = []
    for idx, (t0, px, _) in enumerate(pv):
        k = np.searchsorted(ct, t0, side="right") - 1; a = atr4[k]
        if not a > 0:
            continue
        mem = [q for (tq, q, _) in pv[:idx + 1] if t0 - 90 * D_US <= tq <= t0 and abs(q - px) <= 0.5 * a]
        if len(mem) == 2: out.append((t0, float(np.mean(mem)), "CLU2"))
        if len(mem) == 3: out.append((t0, float(np.mean(mem)), "CLU3"))
    return out


def build(sym, rng):
    m1 = E.load_1m(sym); t, h, l, c = (m1[x].to_numpy() for x in ("t", "h", "l", "c"))
    b1, b4, d1, w1 = (E.resample(m1, x) for x in (60, 240, 1440, 10080))
    a1 = E.asof(t, b1["close_t"].to_numpy(), E.wilder_atr(b1)); atr4 = E.wilder_atr(b4)
    L = []
    L += [(f, p, "PIV_1H", 60) for f, p, _ in pivots(b1, 3, 60, "x")]
    L += [(f, p, "PIV_4H", 60) for f, p, _ in pivots(b4, 3, 60, "x")]
    L += [(f, p, "PIV_1D", 120) for f, p, _ in pivots(d1, 3, 120, "x")]
    L += [(f, p, k, 90) for f, p, k in clusters(b4, atr4)]
    L += [(f, p, "PD", 2) for f, p, _ in E.period_levels(d1, "x")]
    L += [(f, p, "PW", 8) for f, p, _ in E.period_levels(w1, "x")]
    for f, zs in daily_zones(b1, d1).items():
        for lo, hi in zs:
            L += [(f, lo, "VP", 1), (f, hi, "VP", 1)]
    step = E.ROUND_STEP[sym]; t0 = int(t[0])
    for px in np.arange(np.floor(np.nanmin(l) / step) * step, np.nanmax(h) + step, step):
        L.append((t0, float(px), "RN", 4000))
    # MTF: 4H pivot near a live 1D pivot or PW level at its confirmation time
    d_lv = [(f, p) for f, p, k, _ in L if k in ("PIV_1D", "PW")]
    d_f = np.array([x[0] for x in d_lv]); d_p = np.array([x[1] for x in d_lv]); ct4 = b4["close_t"].to_numpy()
    for f, p, k, life in [x for x in L if x[2] == "PIV_4H"]:
        kk = np.searchsorted(ct4, f, side="right") - 1; a = atr4[kk]
        live = (d_f <= f) & (d_f > f - 120 * D_US)
        if a > 0 and np.any(np.abs(d_p[live] - p) <= 0.5 * a):
            L.append((f, p, "MTF", 60))
    lv = pl.DataFrame(L, schema=["from", "px", "kind", "life_d"], orient="row").sort("from")
    rows = []
    for shifted in (False, True):
        px = lv["px"].to_numpy().astype(np.float64).copy()
        frm = lv["from"].to_numpy().astype(np.int64)
        if shifted:
            j = np.clip(np.searchsorted(t, frm), 0, len(t) - 1); a = np.nan_to_num(a1[j], nan=0.0)
            a = np.where(a > 0, a, np.nanmedian(a1))  # 라운드 넘버는 시작 시각 ATR이 비어 있어 중앙값으로 옮긴다
            px = px + rng.choice([-1.0, 1.0], len(px)) * rng.uniform(1.5, 3.0, len(px)) * a
        until = frm + lv["life_d"].to_numpy().astype(np.int64) * D_US
        ev_i, ev_lv, ev_side = E.find_touches(t, h, l, c, a1, frm, px, until, 1.5)
        oc = outcomes(h, l, ev_i, ev_lv, ev_side, px, a1, 48 * 60)
        kinds = lv["kind"].to_numpy()
        rows.append(pl.DataFrame({"sym": sym, "t": t[ev_i], "kind": kinds[ev_lv], "support": ev_side == 1, "outcome": oc, "shifted": shifted}))
    print(sym, "levels", lv.height, flush=True)
    return pl.concat(rows)


def main():
    rng = np.random.default_rng(11)
    start = int(np.datetime64(E.START, "us").astype(np.int64))
    df = pl.concat([build(s, rng) for s in E.SYMBOLS]).filter((pl.col("t") >= start) & (pl.col("outcome") > 0))
    split = int(np.datetime64(E.SPLIT, "us").astype(np.int64))
    df = df.with_columns(window=pl.lit("2026") if E.TAG else pl.when(pl.col("t") < split).then(pl.lit("앞")).otherwise(pl.lit("뒤")), hold=pl.col("outcome") == 1)
    # one touch per symbol-hour-kind-shift (overlapping duplicates)
    df = df.with_columns(hr=pl.col("t") // H_US).unique(subset=["sym", "hr", "kind", "shifted", "support"], keep="first")
    df.write_parquet(os.path.join(E.OUT, f"sr_quality{E.TAG}.parquet"))


if __name__ == "__main__":
    main()
