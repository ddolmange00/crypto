"""Stop / management / re-entry study on the desk catalog signals (2026-10-21, from the contact sheets: losers often stopped
by the post-breakout pullback into the base then went on · winners start from flat bases, losers after extended runs ·
break-even after 1R shook out 90-day-high runners).
Events = every catalog signal (signal_catalog.json, included) on its own TF, one open event per signal id per symbol
(as research), entry next 1m open (taker + slippage), funding over the hold, 60-day cap. Pre-registered grid:
  stop   — ATR2 (entry ∓ 2·ATR) · ATR3 · BASE (lowest low / highest high of the 10 bars before the signal ∓ 0.25·ATR,
           clamped to 1..4·ATR).
  manage — TP3 fixed 3R · STEP break-even after +1R then 1R steps · BE2_CH break-even after +2R then chandelier 3·ATR ·
           THIRD 1/3 at +2R then break-even + chandelier 3·ATR · EMA after +1R break-even, exit when a TF bar closes
           beyond EMA20.
  re-entry — after a stop-out within 10 TF bars, if a TF bar closes back beyond the signal-bar close, one re-entry with
           the same stop / manage rule (stop from that bar).
  context — stretch = (close − EMA50) / ATR side-signed at the signal · base = (max high − min low of the 20 bars before)
           / ATR. Terciles with cut points from the discovery window.
Output: signal_mgmt{TAG}.parquet."""
import json, os, sys
import numpy as np, polars as pl
from numba import njit
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
from trend_scan import load_funding
sys.path.insert(0, os.path.join(E.ROOT, "scripts", "ops"))
from crypto_signal_marks import raw_signals  # same detectors as the desk feed

SLIP = 0.0005
TFS = {"4H": 240, "1D": 1440}
STOPS = ("ATR2", "ATR3", "BASE")
MODES = ("TP3", "STEP", "BE2_CH", "THIRD", "EMA", "RES", "RES_HALF", "PYR", "SCALE")


@njit(cache=True)
def manage(h, l, c, o, start, entry, long, stop0, R, mode, bnd, ctf, etf, atf, end, mk, tk, rtgt):
    s = 1.0 if long else -1.0; stop = stop0; rem = 1.0; res = 0.0; fee = 0.0; peak = entry; be = False; part = False
    end = min(len(h), end)
    for i in range(start, end):
        if (l[i] <= stop) if long else (h[i] >= stop):
            return res + rem * (stop - entry) * s / R, i, fee + rem * tk, 1
        if mode == 5:  # RES: take profit just before the nearest swing resistance if it sits between +1R and +3R, else 3R
            tg = rtgt
            if (h[i] >= tg) if long else (l[i] <= tg):
                return res + rem * (tg - entry) * s / R, i, fee + rem * mk, 0
        if mode == 6:  # RES_HALF: half there, break-even, rest to 3R
            if not part:
                tg = rtgt
                if (h[i] >= tg) if long else (l[i] <= tg):
                    res += 0.5 * (tg - entry) * s / R; fee += 0.5 * mk; rem = 0.5; part = True
                    stop = max(stop, entry) if long else min(stop, entry)
            tg = entry + 3 * R * s
            if (h[i] >= tg) if long else (l[i] <= tg):
                return res + rem * 3.0, i, fee + rem * mk, 0
        if mode == 0:
            tg = entry + 3 * R * s
            if (h[i] >= tg) if long else (l[i] <= tg):
                return res + rem * 3.0, i, fee + rem * mk, 0
        if mode == 3 and not part:
            tg = entry + 2 * R * s
            if (h[i] >= tg) if long else (l[i] <= tg):
                res += 2.0 / 3.0; fee += mk / 3.0; rem = 2.0 / 3.0; part = True
        if mode == 4 and be and bnd[i] and ctf[i] == ctf[i]:
            if (ctf[i] < etf[i]) if long else (ctf[i] > etf[i]):
                return res + rem * (o[i] - entry) * s / R, i, fee + rem * tk, 0
        peak = max(peak, h[i]) if long else min(peak, l[i])
        fav = (peak - entry) * s / R
        if mode == 1 and fav >= 1:
            st = entry + np.floor(fav - 1.0) * R * s
            stop = max(stop, st) if long else min(stop, st)
        if (mode == 2 or mode == 3) and fav >= 2:
            be = True
        if mode == 4 and fav >= 1:
            be = True; stop = max(stop, entry) if long else min(stop, entry)
        if (mode == 2 or mode == 3) and be and atf[i] == atf[i]:
            st = peak - 3 * atf[i] * s
            st = max(st, entry) if long else min(st, entry)
            stop = max(stop, st) if long else min(stop, st)
    return res + rem * (c[end - 1] - entry) * s / R, end - 1, fee + rem * tk, 0


@njit(cache=True)
def manage2(h, l, c, start, entry, long, stop0, R, mode, end, mk, tk):
    """7 PYR: +1 unit at +1R (taker), whole stop to the first entry, target first entry + 3R; PnL in first-unit R.
    8 SCALE: planned 2/3 at entry + 2/3 limit at entry − 0.5R (maker), same stop and target (both filled = 1R at risk)."""
    s = 1.0 if long else -1.0; stop = stop0; tgt = entry + 3 * R * s; end = min(len(h), end)
    if mode == 7:
        added = False; e2 = 0.0; fee = 0.0
        for i in range(start, end):
            if (l[i] <= stop) if long else (h[i] >= stop):
                g = (stop - entry) * s / R + ((stop - e2) * s / R if added else 0.0)
                return g, i, fee + tk * (2.0 if added else 1.0), 1
            if (h[i] >= tgt) if long else (l[i] <= tgt):
                g = 3.0 + ((tgt - e2) * s / R if added else 0.0)
                return g, i, fee + mk * (2.0 if added else 1.0), 0
            if not added:
                a1 = entry + R * s
                if (h[i] >= a1) if long else (l[i] <= a1):
                    added = True; e2 = a1; fee += tk; stop = entry
        g = (c[end - 1] - entry) * s / R + ((c[end - 1] - e2) * s / R if added else 0.0)
        return g, end - 1, fee + tk * (2.0 if added else 1.0), 0
    w = 2.0 / 3.0; lim = entry - 0.5 * R * s; filled = False; fee = 0.0
    for i in range(start, end):
        if not filled and ((l[i] <= lim) if long else (h[i] >= lim)):
            filled = True; fee += w * mk
        if (l[i] <= stop) if long else (h[i] >= stop):
            g = w * (stop - entry) * s / R + (w * (stop - lim) * s / R if filled else 0.0)
            return g, i, fee + tk * w * (2.0 if filled else 1.0), 1
        if (h[i] >= tgt) if long else (l[i] <= tgt):
            g = w * 3.0 + (w * 3.5 if filled else 0.0)
            return g, i, fee + mk * w * (2.0 if filled else 1.0), 0
    g = w * (c[end - 1] - entry) * s / R + (w * (c[end - 1] - lim) * s / R if filled else 0.0)
    return g, end - 1, fee + tk * w * (2.0 if filled else 1.0), 0


def run_sym(sym, catalog):
    m1 = E.load_1m(sym); t, o, h, l, c = (m1[x].to_numpy() for x in ("t", "o", "h", "l", "c"))
    fts, frs = load_funding(sym); fcum = np.concatenate([[0.0], np.cumsum(frs)])
    start_us = int(np.datetime64(E.START, "us").astype(np.int64)); rows = []
    import duckdb
    oi = duckdb.connect().execute(f"""select epoch_us(available_at)::BIGINT a, {E.real_sql("sum_open_interest_e8")} v
        from read_parquet('{E.lake(sym)}/{sym}/open_interest_hist_1m/year=202[1-6]/*/*.parquet')
        qualify row_number() over (partition by open_time order by revision desc)=1 order by 1""").fetchnumpy()
    for tf, mins in TFS.items():
        cat = [s for s in catalog if s["tf"] == tf]
        b = E.resample(m1, mins).with_columns((pl.col("t") // 10**6).alias("ts"))
        bh, bl, bc, bct = (b[x].to_numpy() for x in ("h", "l", "c", "close_t")); atr = E.wilder_atr(b); e20 = E.ema(bc, 20); e50 = E.ema(bc, 50)
        bb = b.with_columns(close_t=pl.col("close_t") // 10**6).select(["t", "o", "h", "l", "c", "v", "close_t"])
        oi_a = np.searchsorted(oi["a"], b["t"].to_numpy(), side="right") - 1; oi_b = np.searchsorted(oi["a"], b["close_t"].to_numpy(), side="right") - 1
        with np.errstate(divide="ignore", invalid="ignore"):
            oi_chg = np.where((oi_a >= 0) & (oi_b >= 0), oi["v"][np.clip(oi_b, 0, None)] / oi["v"][np.clip(oi_a, 0, None)] - 1, np.nan)
        P = raw_signals(bb, atr, oi_chg, tf)
        # 1m views of the last CLOSED TF bar
        j = np.searchsorted(bct, t, side="right") - 1
        ok = j >= 0
        ctf = np.where(ok, bc[np.clip(j, 0, None)], np.nan); etf = np.where(ok, e20[np.clip(j, 0, None)], np.nan); atf = np.where(ok, atr[np.clip(j, 0, None)], np.nan)
        ph = np.zeros(len(bc), np.bool_); pw = np.zeros(len(bc), np.bool_)
        for q in range(3, len(bc) - 3):
            ph[q] = bh[q] == bh[q - 3:q + 4].max(); pw[q] = bl[q] == bl[q - 3:q + 4].min()
        def room(k, L):
            lo = max(0, k - 360); idx = np.arange(lo, max(lo, k - 3))
            if L:
                cand = bh[idx][ph[idx] & (bh[idx] > bc[k])]
                return float((cand.min() - bc[k]) / atr[k]) if len(cand) else 99.0
            cand = bl[idx][pw[idx] & (bl[idx] < bc[k])]
            return float((bc[k] - cand.max()) / atr[k]) if len(cand) else 99.0
        bnd = np.zeros(len(t), np.bool_); bnd[np.clip(np.searchsorted(t, bct, side="left"), 0, len(t) - 1)] = True
        for sg in cat:
            key = sg["pattern"] if sg["src"] != "A" else "DON20"
            if key not in P:
                continue
            sig, _ = P[key]; want = 1 if sg["dir"] == "롱" else -1; L = want > 0
            for stop_kind in STOPS:
                for mi, mode in enumerate(MODES):
                    busy = 0
                    for k in np.nonzero(sig == want)[0]:
                        if bct[k] < start_us or bct[k] < busy or not atr[k] > 0 or k < 25:
                            continue
                        legs = []; kk = k; reent = False
                        while True:
                            i = np.searchsorted(t, bct[kk], side="left")
                            if i >= len(t) - 2:
                                break
                            a = atr[kk]; entry = o[i] * (1 + SLIP) if L else o[i] * (1 - SLIP)
                            if stop_kind == "BASE":
                                ext = bl[kk - 10:kk + 1].min() - 0.25 * a if L else bh[kk - 10:kk + 1].max() + 0.25 * a
                                R = min(max((entry - ext) if L else (ext - entry), a), 4 * a)
                            else:
                                R = (2 if stop_kind == "ATR2" else 3) * a
                            stop = entry - R if L else entry + R
                            rm = room(kk, L) * a; rp = (bc[kk] + rm - 0.1 * a) if L else (bc[kk] - rm + 0.1 * a)
                            rtgt = rp if rm < 98 * a and R <= abs(rp - entry) <= 3 * R else (entry + 3 * R if L else entry - 3 * R)
                            if mi >= 7:
                                g, x, fee, stopped = manage2(h, l, c, i, entry, L, stop, R, mi, i + 60 * 1440, E.MAKER, E.TAKER + SLIP)
                            else:
                                g, x, fee, stopped = manage(h, l, c, o, i, entry, L, stop, R, mi, bnd, ctf, etf, atf, i + 60 * 1440, E.MAKER, E.TAKER + SLIP, rtgt)
                            a0 = np.searchsorted(fts, t[i], side="right"); a1 = np.searchsorted(fts, t[x], side="right")
                            fund = (fcum[a1] - fcum[a0]) * (1 if L else -1)
                            legs.append(dict(net=float(g - ((E.TAKER + SLIP) + fee + fund) * entry / R), t_exit=int(t[x]), t_in=int(t[i]), stop_pct=float(R / entry), r_atr=float(R / a), stopped=bool(stopped and g < 0)))
                            if reent or not legs[-1]["stopped"]:
                                break
                            # one re-entry: a TF close back beyond the signal-bar close within 10 bars after the stop
                            xb = int(np.searchsorted(bct, t[x], side="left"))
                            nxt = [q for q in range(xb, min(xb + 10, len(bc))) if ((bc[q] > bc[k]) if L else (bc[q] < bc[k]))]
                            if not nxt:
                                break
                            kk = nxt[0]; reent = True
                        if not legs:
                            continue
                        busy = legs[-1]["t_exit"]
                        st = want * (bc[k] - e50[k]) / atr[k]; base = (bh[k - 20:k].max() - bl[k - 20:k].min()) / atr[k]
                        rows.append(dict(sym=sym, id=sg["id"], tf=tf, stop=stop_kind, mode=mode, t=int(bct[k]), first=legs[0]["net"],
                                         with_re=sum(x["net"] for x in legs), n_legs=len(legs), stretch=float(st), base=float(base),
                                         room=room(k, L), t_in=legs[0]["t_in"], t_exit=legs[0]["t_exit"], stop_pct=legs[0]["stop_pct"], r_atr=legs[0]["r_atr"], long=L))
    return rows


def main():
    cat = list(json.load(open(os.path.join(E.ROOT, "data", "research_v3", "signal_catalog.json"), encoding="utf-8"))["signals"])  # 보류 신호까지(상승장 숏 등)
    if os.environ.get("MGMT_IDS"):
        want = set(os.environ["MGMT_IDS"].split(","))
        cat = [s for s in cat if s["id"] in want]
    if os.environ.get("MGMT_TP3_ONLY"):
        global STOPS, MODES
        STOPS = tuple(os.environ.get("MGMT_STOPS", "ATR2,BASE").split(","))
        MODES = ("TP3",)
    rows = []
    for s in E.SYMBOLS:
        rows += run_sym(s, cat); print(s, len(rows), flush=True)
    df = pl.DataFrame(rows)
    split = int(np.datetime64(E.SPLIT, "us").astype(np.int64))
    df = df.with_columns(window=pl.lit("2026") if E.TAG else pl.when(pl.col("t") < split).then(pl.lit("앞")).otherwise(pl.lit("뒤")))
    df.write_parquet(os.path.join(E.OUT, f"signal_mgmt{E.TAG}.parquet"))


if __name__ == "__main__":
    main()
