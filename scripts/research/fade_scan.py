"""Failed-breakout fade (2026-10-21, 정민님 "마지막 돌파를 데이터로 검증해서 안 들어가고, 거기서 돌파 실패 숏을 쳐라 —
그게 지지·저항 개념"). Candidates = the base breakout trades of feature_scan (DON20 / VOLBRK, the A
system's entries, with their point-in-time features at the breakout close). Pre-registered:
  failure  — within 3 4H bars after the breakout bar, a 4H close back inside: DON20 = beyond the prior
             channel edge it broke (long breakout: close < the prior 20-bar high), VOLBRK = beyond the
             breakout bar's open.
  fade     — enter the opposite side at the next 1m open after that close (taker + slippage); stop = the
             extreme since the breakout ± 0.5·ATR4H; exits tp2, tp3, the opposite channel edge (≥ 1R),
             runner (break-even after +1R then 1R steps); max hold 7 days.
Output: one row per fade (with the breakout's features) → fade_scan.parquet."""
import os, sys
import numpy as np, polars as pl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
from trend_scan import load_funding
from vp_pullback import exits

SLIP = 0.0005


def main():
    base = pl.read_parquet(os.path.join(E.OUT, f"feature_scan{E.TAG}.parquet")).filter(pl.col("signal").is_in(["DON20", "VOLBRK"]))
    out = []
    for sym in E.SYMBOLS:
        m1 = E.load_1m(sym); t, o, h, l, c = (m1[x].to_numpy() for x in ("t", "o", "h", "l", "c"))
        fts, frs = load_funding(sym); fcum = np.concatenate([[0.0], np.cumsum(frs)])
        b = E.resample(m1, 240); bo, bh, bl, bc, bct = (b[x].to_numpy() for x in ("o", "h", "l", "c", "close_t")); atr = E.wilder_atr(b)
        hi = pl.Series(bh).shift(1).rolling_max(20).to_numpy(); lo = pl.Series(bl).shift(1).rolling_min(20).to_numpy()
        for r in base.filter(pl.col("sym") == sym).to_dicts():
            k = int(np.searchsorted(bct, r["t"], side="right") - 1)
            if k < 0 or bct[k] != r["t"] or not atr[k] > 0:
                continue
            L = r["long"]
            lvl = (hi[k] if L else lo[k]) if r["signal"] == "DON20" else bo[k]
            fail_k = None
            for q in range(k + 1, min(k + 4, len(bc))):
                if (bc[q] < lvl) if L else (bc[q] > lvl):
                    fail_k = q; break
            if fail_k is None:
                continue
            tq = bct[fail_k]; i = np.searchsorted(t, tq, side="left")
            if i >= len(t) - 1:
                continue
            ext = bh[k:fail_k + 1].max() if L else bl[k:fail_k + 1].min()
            fl = not L  # fade side
            entry = o[i] * (1 + SLIP) if fl else o[i] * (1 - SLIP)
            stop = ext + 0.5 * atr[fail_k] if not fl else ext - 0.5 * atr[fail_k]
            R = (entry - stop) if fl else (stop - entry)
            if R <= 0:
                continue
            opp = (hi[k] if not fl else lo[k]) if r["signal"] == "DON20" else (lo[k] if fl is False else hi[k])
            opp = lo[k] if not fl else hi[k]  # the far edge of the prior channel in the fade direction
            res, how = exits(h, l, c, i, entry, fl, stop, opp, i + 7 * 1440)
            j_end = min(len(t) - 1, i + 7 * 1440)
            a0 = np.searchsorted(fts, t[i], side="right"); a1 = np.searchsorted(fts, t[j_end], side="right")
            fund = (fcum[a1] - fcum[a0]) * entry / R
            for kx, xn in enumerate(("tp2", "tp3", "channel", "runner")):
                if xn == "channel" and ((opp - entry) if fl else (entry - opp)) < R:
                    continue
                xc = E.MAKER if how[kx] == 1 else E.TAKER + SLIP
                net = float(res[kx] - (E.TAKER + SLIP + xc) * entry / R - (fund if fl else -fund) * 0.5)
                out.append(dict(r, fade_long=fl, fade_t=int(t[i]), exit=xn, fade_net=net, fade_R_pct=float(R / entry)))
    df = pl.DataFrame(out, infer_schema_length=None)
    df.write_parquet(os.path.join(E.OUT, f"fade_scan{E.TAG}.parquet"))
    pl.Config.set_tbl_rows(30); pl.Config.set_tbl_width_chars(200); pl.Config.set_float_precision(3)
    print("breakouts:", base.height, "| failed within 3 bars:", df.filter(pl.col("exit") == "tp2").height)
    print(df.group_by(["signal", "exit", "window"]).agg(n=pl.len(), win=(pl.col("fade_net") > 0).mean(), e=pl.col("fade_net").mean(),
          t=pl.col("fade_net").mean() / (pl.col("fade_net").std() / pl.len().sqrt())).sort(["signal", "exit", "window"]))
    print("all signals pooled:")
    print(df.group_by(["exit", "window"]).agg(n=pl.len(), win=(pl.col("fade_net") > 0).mean(), e=pl.col("fade_net").mean()).sort(["exit", "window"]))


if __name__ == "__main__":
    main()
