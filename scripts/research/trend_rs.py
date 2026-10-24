"""BTC-anchored relative-strength basket (2026-10-21, 정민님 "비트 고정, 비트 방향은 상대강도 센 알트 하나,
반대방향은 상대강도 약한 알트 하나, 최대 3심볼, 시드 분배·물량 몰아주기").

Signal = BTC 4H Donchian-20 breakout (next 1m open, 2·ATR stop, 3R target — the family-3 winner).
At each BTC entry: rank ETH/SOL/XRP by RS = alt return − BTC return over the lookback (4H closes).
Legs: BTC (side s) · WITH = strongest alt for a long s (weakest for a short) on side s · HEDGE =
weakest alt for a long s (strongest for a short) on the opposite side. Each leg: own 4H ATR,
2·ATR stop, 3R target; exit mode indep (own stop/target) or sync (also closed when BTC closes).
Weights = risk multiples per leg. 16 pre-registered cells: lookback {3d, 7d} × weights
{1:1:0, 1:1:1, 1:0.5:0.5, 1:1:0.5} × exit {indep, sync}. Costs as trend_scan2."""
import os, sys
import numpy as np, polars as pl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
from trend_scan import load_funding
from trend_scan2 import run_pos, COST, SLIP

ALTS = ["ETH", "SOL", "XRP"]
WEIGHTS = {"1:1:0": (1, 1, 0), "1:1:1": (1, 1, 1), "1:.5:.5": (1, 0.5, 0.5), "1:1:.5": (1, 1, 0.5)}


def load_sym(sym):
    m1 = E.load_1m(sym)
    a = {x: m1[x].to_numpy() for x in ("t", "o", "h", "l", "c")}
    b = E.resample(m1, 240)
    a["b_ct"] = b["close_t"].to_numpy(); a["b_c"] = b["c"].to_numpy(); a["b_h"] = b["h"].to_numpy(); a["b_l"] = b["l"].to_numpy()
    a["atr"] = E.wilder_atr(b)
    a["fts"], fr = load_funding(sym)
    a["fcum"] = np.concatenate([[0.0], np.cumsum(fr)])
    return a


def leg(a, t_signal, long, max_until):
    """One leg entered at the first 1m open at/after t_signal; returns (net R, exit time)."""
    t = a["t"]
    i = np.searchsorted(t, t_signal, side="left")
    k = np.searchsorted(a["b_ct"], t_signal, side="right") - 1
    if i >= len(t) or k < 0 or not (a["atr"][k] > 0):
        return None
    entry = a["o"][i] * (1 + SLIP) if long else a["o"][i] * (1 - SLIP)
    R = 2.0 * a["atr"][k]
    max_min = len(t) - i if max_until is None else max(1, int(np.searchsorted(t, max_until, side="left")) - i + 1)
    res, units, j, eidx = run_pos(a["h"], a["l"], a["c"], t, i, entry, long, R, a["atr"][k], 0, a["c"], a["c"], 0, False,
                                  min(max_min, 60 * 24 * 60))
    cost = 2 * COST * entry / R
    a0 = np.searchsorted(a["fts"], t[i], side="right"); a1 = np.searchsorted(a["fts"], t[j], side="right")
    fund = (a["fcum"][a1] - a["fcum"][a0]) * entry / R
    cost += fund if long else -fund
    return float(res - cost), int(t[j])


def main():
    D = {s: load_sym(s) for s in ["BTC"] + ALTS}
    btc = D["BTC"]
    start_us = int(np.datetime64(E.START, "us").astype(np.int64))
    hi = pl.Series(btc["b_h"]).shift(1).rolling_max(20).to_numpy()
    lo = pl.Series(btc["b_l"]).shift(1).rolling_min(20).to_numpy()
    rows = []
    busy = 0
    for k in range(21, len(btc["b_c"])):
        tk = int(btc["b_ct"][k])
        if tk < start_us or tk < busy:
            continue
        for long, sig in ((True, btc["b_c"][k] > hi[k]), (False, btc["b_c"][k] < lo[k])):
            if not sig:
                continue
            b = leg(btc, tk, long, None)
            if b is None:
                break
            b_net, b_exit = b
            busy = b_exit
            for lb_name, lb in (("3d", 18), ("7d", 42)):
                def ret(a):
                    j = np.searchsorted(a["b_ct"], tk, side="right") - 1
                    return a["b_c"][j] / a["b_c"][j - lb] - 1 if j - lb >= 0 else np.nan
                rb = ret(btc)
                rs = {s: ret(D[s]) - rb for s in ALTS}
                strong = max(rs, key=rs.get); weak = min(rs, key=rs.get)
                with_sym = strong if long else weak
                hedge_sym = weak if long else strong
                for ex in ("indep", "sync"):
                    until = None if ex == "indep" else b_exit
                    w_leg = leg(D[with_sym], tk, long, until)
                    h_leg = leg(D[hedge_sym], tk, not long, until)
                    for wname, (wb, ww, wh) in WEIGHTS.items():
                        rows.append(dict(t=tk, long=long, lb=lb_name, exit=ex, weights=wname,
                                         btc=b_net, btc_exit=b_exit, with_sym=with_sym, with_net=w_leg[0] if w_leg else 0.0,
                                         with_exit=w_leg[1] if w_leg else tk, hedge_sym=hedge_sym,
                                         hedge_net=h_leg[0] if h_leg else 0.0, hedge_exit=h_leg[1] if h_leg else tk,
                                         wb=wb, ww=ww, wh=wh))
            break
    df = pl.DataFrame(rows)
    split = int(np.datetime64(E.SPLIT, "us").astype(np.int64))
    df = df.with_columns(window=pl.when(pl.col("t") < split).then(pl.lit("disc")).otherwise(pl.lit("val")),
                         basket=pl.col("wb") * pl.col("btc") + pl.col("ww") * pl.col("with_net") + pl.col("wh") * pl.col("hedge_net"))
    df.write_parquet(os.path.join(E.OUT, "trend_rs.parquet"))
    pl.Config.set_tbl_rows(60); pl.Config.set_tbl_width_chars(220); pl.Config.set_float_precision(3)
    print("BTC signals:", df.filter((pl.col("lb") == "3d") & (pl.col("exit") == "indep") & (pl.col("weights") == "1:1:0")).height)
    leg_tbl = df.filter(pl.col("weights") == "1:1:1").group_by(["lb", "exit", "window"]).agg(
        n=pl.len(), btc=pl.col("btc").mean(), with_leg=pl.col("with_net").mean(), hedge_leg=pl.col("hedge_net").mean()).sort(["lb", "exit", "window"])
    print("per-leg mean net R:"); print(leg_tbl)
    cell = df.group_by(["lb", "weights", "exit", "window"]).agg(
        n=pl.len(), basket=pl.col("basket").mean(),
        t=pl.col("basket").mean() / (pl.col("basket").std() / pl.len().sqrt())).pivot(
        on="window", index=["lb", "weights", "exit"], values=["n", "basket", "t"]).sort("t_disc", descending=True)
    print(cell)


if __name__ == "__main__":
    main()
