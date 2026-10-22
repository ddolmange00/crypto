"""Netting check (2026-10-22, 정민님 "진입이 86,500인데 손절 76,000·익절 117,000 — 이렇게 해서 16,000%가 나온다고?").
The adopted portfolio treats every signal as an independent position: 40 % of entries were made while the opposite
direction was open on the same symbol (hedge mode) and 74 % while the same direction was already open (stacking).
This replays the same trades under one-net-position-per-symbol rules a normal account would use:
  FLIP       — an opposite signal closes the open position(s) at the next 1m open (taker + slippage) and opens the new one;
  FLIP_NOSTACK — FLIP, and a same-direction signal while a position is open is skipped;
  FLIP_STACK2  — FLIP, at most two same-direction positions per symbol.
Closed-early trades get R = (exit − entry)·side / R − exit cost; entry cost and funding already in the original net are
kept (funding after the early exit is not refunded — slightly conservative). Judged with combo_lab.frontier."""
import os, sys
import numpy as np, polars as pl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import combo_lab as C
import edge_scan as E
import terdien_combo as T

SLIP = 0.0005


def prices(window):
    os.environ["EDGE_START"], os.environ["EDGE_END"] = ("2023-01-01", "2025-03-27") if not window else ("2026-05-15", "2026-10-21")
    E.START, E.END = os.environ["EDGE_START"], os.environ["EDGE_END"]
    out = {}
    for s in ("BTC", "ETH", "SOL", "XRP"):
        m = E.load_1m(s); out[s] = (m["t"].to_numpy(), m["o"].to_numpy())
    return out


def px_at(P, sym, t):
    tt, oo = P[sym]; i = min(int(np.searchsorted(tt, t, side="left")), len(tt) - 1)
    return float(oo[i])


def net_positions(rows, P, mode):
    ev = sorted(rows, key=lambda r: (r["t"], 0)); out = []; opened = {}  # sym → list of open rows (dict copies)
    for r in ev:
        s = r["sym"]; cur = [o for o in opened.get(s, []) if o["t_exit"] > r["t"]]
        opp = [o for o in cur if o["long"] != r["long"]]; same = [o for o in cur if o["long"] == r["long"]]
        if opp:
            px = px_at(P, s, r["t"])
            for o in opp:  # close early at the flip
                side = 1 if o["long"] else -1; R = o["stop_pct"] * o["entry"]
                o["net"] = o["net_entry_part"] + (px - o["entry"]) * side / R - (E.TAKER + SLIP) * px / R
                o["t_exit"] = r["t"]
            cur = same
        if mode == "FLIP_NOSTACK" and same:
            opened[s] = cur; continue
        if mode == "FLIP_STACK2" and len(same) >= 2:
            opened[s] = cur; continue
        e = px_at(P, s, r["t"]); R = r["stop_pct"] * e
        o = dict(r, entry=e, net_entry_part=-(E.TAKER + SLIP) * e / R)  # entry cost part (the gross is re-measured on early close)
        out.append(o); cur.append(o); opened[s] = cur
    return out


if __name__ == "__main__":
    za, zs = T.zmap_a(), T.zmap_sig("_cftc")
    base = [r for r in T.build("", za, zs) if r["sl"] in T.RISK]; b26 = [r for r in T.build("_2026", za, zs) if r["sl"] in T.RISK]
    P, P26 = prices(""), prices("_2026")
    for mode in ("FLIP", "FLIP_STACK2", "FLIP_NOSTACK"):
        x, y = net_positions(base, P, mode), net_positions(b26, P26, mode)
        ch = sum(1 for r in x if r["t_exit"] != next(b for b in [r]) ["t_exit"]) if False else None
        f = C.frontier(x, y, T.RISK, ks=np.round(np.arange(0.2, 8.01, 0.2), 2))[0]
        print(f"{mode:13s} 건수 {len(x)}/{len(y)} 평균R {np.mean([r['net'] for r in x]):+.3f}/{np.mean([r['net'] for r in y]):+.3f}",
              {k: round(float(v), 1) for k, v in f.items() if k in ("배율", "수익", "낙폭", "y2026", "낙폭2026")})
