"""Strategy sleeves for the portfolio search (2026-10-21, 정민님 "추세롱·권총차트롱 같은 여러 전략 넣어 다양한 조합으로
수익 극대화"). Every sleeve holds at most one position per symbol; entries at the next 1m open (taker +
0.05 % slippage), targets maker, stops taker + slippage, funding over the hold, 60-day compute cap.
Pre-registered sleeves:
  A_TP3     — the A trades (score_wf_oos / 2026 frozen score), 2·ATR4H stop, 3R target (as researched).
  A_HALF    — same entries, 50 % at 1R then break-even, rest 3R (34 % of A losers had reached +1R).
  A_BE15    — same entries, stop to break-even once +1.5R, target 3R.
  D1        — daily 20-day channel breakout long/short, 2·ATR1D stop, 3R target.
  D1_HALF   — D1 entries, 50 % at 1R, break-even, rest 3R.
  D1_LONG   — D1 longs only.
  PIS       — 4H pistol continuation (final_2026's 8 variants, deduplicated), 2·ATR4H stop, 3R target.
  PIS_LONG  — pistol longs only.
Each row keeps z (A: walk-forward / frozen ridge score; others 0) and stop_pct (stop distance / entry)
for the margin check. Output: sleeves{TAG}.parquet."""
import itertools, os, sys
import numpy as np, polars as pl
from sklearn.linear_model import RidgeCV
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
import trend_combo as TC
from trend_scan import load_funding
from sr_scenarios import manage

SLIP = 0.0005
US = lambda d: int(np.datetime64(d, "us").astype(np.int64))


def a_entries():
    if E.TAG == "":
        return [dict(sym=r["sym"], long=bool(r["long"]), t=r["t"], z=r["z"]) for r in pl.read_parquet(os.path.join(E.OUT, "score_wf_oos.parquet")).to_dicts()]
    from final_2026 import rows_with_sig, matrix
    train = rows_with_sig(pl.read_parquet(os.path.join(E.OUT, "feature_scan.parquet"))); train = [r for r in train if r["t_exit"] < US("2025-03-27")]
    test = rows_with_sig(pl.read_parquet(os.path.join(E.OUT, f"feature_scan{E.TAG}.parquet")))
    Xtr, Xte = matrix(train), matrix(test); mu = np.nanmean(Xtr, 0); sd = np.nanstd(Xtr, 0); sd[sd == 0] = 1
    m = RidgeCV(alphas=np.logspace(-1, 3, 30)).fit(np.nan_to_num((Xtr - mu) / sd), np.clip([r["net"] for r in train], -1.5, 3.5))
    s_tr = m.predict(np.nan_to_num((Xtr - mu) / sd)); s = m.predict(np.nan_to_num((Xte - mu) / sd))
    return [dict(sym=r["sym"], long=bool(r["long"]), t=r["t"], z=float((x - s_tr.mean()) / s_tr.std())) for r, x in zip(test, s)]


class Sym:
    def __init__(self, sym):
        m1 = E.load_1m(sym); self.t, self.o, self.h, self.l, self.c = (m1[x].to_numpy() for x in ("t", "o", "h", "l", "c"))
        self.b4 = E.resample(m1, 240); self.d1 = E.resample(m1, 1440)
        self.a4 = E.wilder_atr(self.b4); self.ad = E.wilder_atr(self.d1)
        fts, frs = load_funding(sym); self.fts = fts; self.fcum = np.concatenate([[0.0], np.cumsum(frs)])
        self.dummy = np.full(len(self.t), np.nan)

    def trade(self, t_sig, L, R_abs, mode):
        """mode: 0 fixed 3R (via manage mode 1 without the half? no — custom), 1 half+BE+3R, 'be15'."""
        i = np.searchsorted(self.t, t_sig, side="left")
        if i >= len(self.t) - 2 or not R_abs > 0:
            return None
        entry = self.o[i] * (1 + SLIP) if L else self.o[i] * (1 - SLIP)
        stop = entry - R_abs if L else entry + R_abs
        end = i + 60 * 1440
        if mode == "tp3":
            g, x, fee = tp_be(self.h, self.l, self.c, i, entry, L, stop, R_abs, 3.0, 99.0, end, E.MAKER, E.TAKER + SLIP)
        elif mode == "be15":
            g, x, fee = tp_be(self.h, self.l, self.c, i, entry, L, stop, R_abs, 3.0, 1.5, end, E.MAKER, E.TAKER + SLIP)
        else:
            g, x, fee = manage(self.h, self.l, self.c, i, entry, L, stop, R_abs, 1, self.dummy, self.dummy, self.dummy, 0.0, end, E.MAKER, E.TAKER + SLIP)
        a0 = np.searchsorted(self.fts, self.t[i], side="right"); a1 = np.searchsorted(self.fts, self.t[x], side="right")
        fund = (self.fcum[a1] - self.fcum[a0]) * (1 if L else -1)
        net = g - ((E.TAKER + SLIP) + fee + fund) * entry / R_abs
        return dict(t=int(self.t[i]), t_exit=int(max(self.t[x], self.t[i] + 1)), net=float(net), stop_pct=float(R_abs / entry))


from numba import njit


@njit(cache=True)
def tp_be(h, l, c, start, entry, long, stop0, R, tp, be_at, end, mk, tk):
    s = 1.0 if long else -1.0; stop = stop0; peak = entry
    end = min(len(h), end)
    for i in range(start, end):
        if (l[i] <= stop) if long else (h[i] >= stop):
            return (stop - entry) * s / R, i, tk
        tg = entry + tp * R * s
        if (h[i] >= tg) if long else (l[i] <= tg):
            return tp, i, mk
        peak = max(peak, h[i]) if long else min(peak, l[i])
        if (peak - entry) * s >= be_at * R:
            stop = max(stop, entry) if long else min(stop, entry)
    return (c[end - 1] - entry) * s / R, end - 1, tk


def one_per_symbol(rows):
    keep, busy = [], {}
    for r in sorted(rows, key=lambda r: r["t"]):
        if r["t"] < busy.get(r["sym"], 0):
            continue
        busy[r["sym"]] = r["t_exit"]; keep.append(r)
    return keep


def main():
    start = US(E.START); out = []
    A = a_entries()
    for sym in E.SYMBOLS:
        S = Sym(sym)
        bct = S.b4["close_t"].to_numpy()
        for r in [x for x in A if x["sym"] == sym]:
            k = np.searchsorted(bct, r["t"], side="right") - 1
            for name, mode in (("A_TP3", "tp3"), ("A_HALF", "half"), ("A_BE15", "be15")):
                x = S.trade(r["t"], r["long"], 2 * S.a4[k], mode)
                if x:
                    out.append(dict(x, sl=name, sym=sym, long=r["long"], z=r["z"]))
        # daily channel breakout
        dh, dl, dc, dct = (S.d1[x].to_numpy() for x in ("h", "l", "c", "close_t"))
        hi = pl.Series(dh).shift(1).rolling_max(20).to_numpy(); lo = pl.Series(dl).shift(1).rolling_min(20).to_numpy()
        for name, mode, longs_only in (("D1", "tp3", False), ("D1_HALF", "half", False), ("D1_LONG", "tp3", True)):
            rows = []; busy = 0
            for k in range(25, len(dc)):
                if dct[k] < start or dct[k] < busy or not S.ad[k] > 0:
                    continue
                sgn = 1 if dc[k] > hi[k] else (-1 if dc[k] < lo[k] else 0)
                if sgn == 0 or (longs_only and sgn < 0):
                    continue
                x = S.trade(dct[k], sgn > 0, 2 * S.ad[k], mode)
                if x:
                    rows.append(dict(x, sl=name, sym=sym, long=sgn > 0, z=0.0)); busy = x["t_exit"]
            out += rows
        # pistol continuation
        bh, bl, bc = (S.b4[x].to_numpy() for x in ("h", "l", "c"))
        cand = {}
        for imp, base_k, base_n in itertools.product((2.0, 3.0), (1.5, 2.5), (4, 8)):
            sig = TC.pistol(bh, bl, bc, S.a4, 6, imp, base_n, base_k, 0.25)
            for k in np.nonzero(sig)[0]:
                b0 = k - base_n
                if bct[k] < start or (np.sign(bc[b0 - 1] - bc[b0 - 7]) > 0) != (sig[k] > 0):
                    continue
                cand.setdefault(int(k), int(sig[k]))
        for name, longs_only in (("PIS", False), ("PIS_LONG", True)):
            busy = 0
            for k in sorted(cand):
                if bct[k] < busy or not S.a4[k] > 0 or (longs_only and cand[k] < 0):
                    continue
                x = S.trade(bct[k], cand[k] > 0, 2 * S.a4[k], "tp3")
                if x:
                    out.append(dict(x, sl=name, sym=sym, long=cand[k] > 0, z=0.0)); busy = x["t_exit"]
        print(sym, "done", flush=True)
    df = pl.DataFrame(out)
    # A rows come from one-per-symbol A trades already; enforce per sleeve anyway
    df = pl.concat([pl.DataFrame(one_per_symbol(df.filter(pl.col("sl") == s).to_dicts())) for s in df["sl"].unique()])
    df.write_parquet(os.path.join(E.OUT, f"sleeves{E.TAG}.parquet"))
    pl.Config.set_tbl_rows(30); pl.Config.set_float_precision(3)
    print(df.group_by("sl").agg(n=pl.len(), win=(pl.col("net") > 0).mean(), e=pl.col("net").mean(), 롱=pl.col("long").mean(),
                                stop=pl.col("stop_pct").median(), 보유일=((pl.col("t_exit") - pl.col("t")) / 8.64e10).median()).sort("sl"))


if __name__ == "__main__":
    main()
