"""Stop-width check of the failed-breakout fade (2026-10-21, 정민님 "손절이 노이즈 수준 아니냐").
Same events and entry as fade_scan; stop = breakout extreme ± b·ATR4H for b in {0.5, 1, 1.5, 2, 3}, and a
fixed 2·ATR / 3·ATR from entry. Reports the stop distance in ATR, the share stopped and later reaching
the 2R target of the 0.5 stop (noise stop-outs), and net R for tp2 / tp3 / runner."""
import os, sys
import numpy as np, polars as pl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
from vp_pullback import exits
SLIP = 0.0005

def main():
    base = pl.read_parquet(os.path.join(E.OUT, "feature_scan.parquet")).filter(pl.col("signal").is_in(["DON20", "VOLBRK"]))
    out = []
    for sym in E.SYMBOLS:
        m1 = E.load_1m(sym); t, o, h, l, c = (m1[x].to_numpy() for x in ("t", "o", "h", "l", "c"))
        b = E.resample(m1, 240); bo, bh, bl, bc, bct = (b[x].to_numpy() for x in ("o", "h", "l", "c", "close_t")); atr = E.wilder_atr(b)
        hi = pl.Series(bh).shift(1).rolling_max(20).to_numpy(); lo = pl.Series(bl).shift(1).rolling_min(20).to_numpy()
        for r in base.filter(pl.col("sym") == sym).to_dicts():
            k = int(np.searchsorted(bct, r["t"], side="right") - 1)
            if k < 0 or bct[k] != r["t"] or not atr[k] > 0: continue
            L = r["long"]; lvl = (hi[k] if L else lo[k]) if r["signal"] == "DON20" else bo[k]
            fk = next((q for q in range(k + 1, min(k + 4, len(bc))) if ((bc[q] < lvl) if L else (bc[q] > lvl))), None)
            if fk is None: continue
            i = np.searchsorted(t, bct[fk], side="left")
            if i >= len(t) - 1: continue
            fl = not L; a = atr[fk]
            entry = o[i] * (1 + SLIP) if fl else o[i] * (1 - SLIP)
            ext = bh[k:fk + 1].max() if L else bl[k:fk + 1].min()
            stops = {f"극단+{bb}ATR": (ext + bb * a if not fl else ext - bb * a) for bb in (0.5, 1.0, 1.5, 2.0, 3.0)}
            stops["진입-2ATR"] = entry - 2 * a if fl else entry + 2 * a
            stops["진입-3ATR"] = entry - 3 * a if fl else entry + 3 * a
            for sn, st in stops.items():
                R = (entry - st) if fl else (st - entry)
                if R <= 0: continue
                res, how = exits(h, l, c, i, entry, fl, st, entry, i + 7 * 1440)
                for kx, xn in ((0, "tp2"), (1, "tp3"), (3, "runner")):
                    xc = E.MAKER if how[kx] == 1 else E.TAKER + SLIP
                    out.append(dict(sym=sym, t=r["t"], window=r["window"], stop=sn, exit=xn, R_atr=R / a,
                                    net=float(res[kx] - (E.TAKER + SLIP + xc) * entry / R), stopped=bool(how[kx] == 0 and res[kx] < 0)))
    df = pl.DataFrame(out)
    pl.Config.set_tbl_rows(60); pl.Config.set_float_precision(3); pl.Config.set_tbl_width_chars(200)
    g = df.group_by(["stop", "exit", "window"]).agg(n=pl.len(), R_atr=pl.col("R_atr").median(), stopped=pl.col("stopped").mean(),
        win=(pl.col("net") > 0).mean(), e=pl.col("net").mean())
    print(g.filter(pl.col("exit") == "tp2").group_by("stop").agg(R_atr=pl.col("R_atr").mean(), stopped=pl.col("stopped").mean()).sort("R_atr"))
    print(g.pivot(on="window", index=["stop", "exit"], values=["n", "R_atr", "stopped", "win", "e"]).sort(["exit", "stop"]))
    # noise stop-outs: 0.5 stop hit, but price later reached the 2R target (in 0.5-stop R) within 7 days
    a = df.filter((pl.col("stop") == "극단+0.5ATR") & (pl.col("exit") == "tp2")).select(["sym", "t", "stopped"])
    w = df.filter((pl.col("stop") == "극단+3.0ATR") & (pl.col("exit") == "tp2")).select(["sym", "t", pl.col("net").alias("net_wide")])
    j = a.join(w, on=["sym", "t"])
    print("0.5ATR 손절당한 건 중 3ATR 손절이었으면 이긴 비율:", j.filter(pl.col("stopped"))["net_wide"].gt(0).mean(), "n=", j.filter(pl.col("stopped")).height)

import builtins
if __name__ == "__main__": main()
