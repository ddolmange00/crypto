"""In-trend short-term entries (2026-10-21, 정민님 "4시간봉이 롱/숏 주면 그 안에서 눌림에 스캘핑·단타, 0.2R보다 크게, 창의적으로").
Parent = the A system's 4H DON20 trade (next 1m open, 2·ATR4H stop, 3R target, one per symbol).
Pre-registered children:
  ADD   — while the parent is open: a 15m bar whose low touched EMA20(15m) closes back on the parent
          side → enter next 1m open (taker); stop = the 4 last 15m bars' extreme − 0.25·ATR15;
          target = the parent's target price; exits with the parent at the latest; ≤ 3 per parent.
  REENT — within 3 days after a parent that hit its 3R target: a 1H bar touching EMA20(1H) closes back
          on the parent side → enter (taker), stop 2·ATR1H, target 3R, max 3 days.
  RETEST— at the parent signal: a resting limit at the broken channel level for 12h (fills when the
          1m extreme trades 0.01 % through); stop = level ∓ 1·ATR1H; target = the parent's target
          price; maker entry, maker target, taker stop.
Result per trade in its own R (net of fees, slippage on taker legs)."""
import os, sys
import numpy as np, polars as pl
from numba import njit
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E

SLIP = 0.0005


@njit(cache=True)
def run_px(h, l, c, start, long, stop, tgt, end):
    """Exit at stop (first on a tie) / target / time end; returns (exit px, index, how 0 stop 1 tgt 2 time)."""
    end = min(len(h), end)
    for i in range(start, end):
        if (l[i] <= stop) if long else (h[i] >= stop):
            return stop, i, 0
        if (h[i] >= tgt) if long else (l[i] <= tgt):
            return tgt, i, 1
    return c[end - 1], end - 1, 2


def scan(sym):
    m1 = E.load_1m(sym)
    t, o, h, l, c = (m1[x].to_numpy() for x in ("t", "o", "h", "l", "c"))
    b4 = E.resample(m1, 240); bh, bl, bc, bct = (b4[x].to_numpy() for x in ("h", "l", "c", "close_t")); a4 = E.wilder_atr(b4)
    hi = pl.Series(bh).shift(1).rolling_max(20).to_numpy(); lo = pl.Series(bl).shift(1).rolling_min(20).to_numpy()
    b15 = E.resample(m1, 15); c15, h15, l15, t15 = (b15[x].to_numpy() for x in ("c", "h", "l", "close_t")); a15 = E.wilder_atr(b15); e15 = E.ema(c15, 20)
    b1 = E.resample(m1, 60); c1, h1, l1, t1 = (b1[x].to_numpy() for x in ("c", "h", "l", "close_t")); a1 = E.wilder_atr(b1); e1 = E.ema(c1, 20)
    start_us = int(np.datetime64(E.START, "us").astype(np.int64))
    rows = []; busy = 0
    for k in range(21, len(bc)):
        tk = bct[k]
        if tk < start_us or tk < busy or not a4[k] > 0:
            continue
        s = 1 if bc[k] > hi[k] else (-1 if bc[k] < lo[k] else 0)
        if s == 0:
            continue
        L = s > 0
        i = np.searchsorted(t, tk, side="left")
        if i >= len(t) - 1:
            continue
        entry = o[i] * (1 + SLIP) if L else o[i] * (1 - SLIP); R = 2 * a4[k]
        stop = entry - R if L else entry + R; tgt = entry + 3 * R if L else entry - 3 * R
        xp, j, how = run_px(h, l, c, i, L, stop, tgt, i + 60 * 24 * 60)
        busy = int(t[j]); t_exit = int(t[j])
        pr = ((xp - entry) if L else (entry - xp)) / R - (2 * (E.TAKER + SLIP)) * entry / R
        rows.append(dict(sym=sym, kind="PARENT", t=int(tk), t_exit=t_exit, long=L, net=float(pr), rr=3.0))
        # ADD: 15m pullbacks to EMA20 while the parent is open
        q0 = np.searchsorted(t15, tk, side="right"); q1 = np.searchsorted(t15, t_exit, side="left")
        for stop_mode in ("swing15", "ema1h", "parent"):
            for need_profit in (False, True):
                adds = 0; abusy = 0
                for q in range(max(q0, 4), q1):
                    if adds >= 3 or t15[q] < abusy:
                        continue
                    touched = (l15[q] <= e15[q]) if L else (h15[q] >= e15[q])
                    back = (c15[q] > e15[q]) if L else (c15[q] < e15[q])
                    if not (touched and back and a15[q] > 0):
                        continue
                    ii = np.searchsorted(t, t15[q], side="left")
                    if ii >= j:
                        break
                    if need_profit:
                        pk = h[i:ii].max() if L else l[i:ii].min()
                        if ((pk - entry) if L else (entry - pk)) < R:
                            continue
                    en = o[ii] * (1 + SLIP) if L else o[ii] * (1 - SLIP)
                    p1h = max(0, np.searchsorted(t1, t15[q], side="right") - 1)
                    if stop_mode == "swing15":
                        st = (l15[q - 3:q + 1].min() - 0.25 * a15[q]) if L else (h15[q - 3:q + 1].max() + 0.25 * a15[q])
                    elif stop_mode == "ema1h":
                        st = (e15[q] - a1[p1h]) if L else (e15[q] + a1[p1h])
                    else:
                        st = stop
                    r_ = (en - st) if L else (st - en)
                    if r_ <= 0 or ((tgt - en) if L else (en - tgt)) <= r_:
                        continue
                    xp2, j2, how2 = run_px(h, l, c, ii, L, st, tgt, j + 1)
                    net = ((xp2 - en) if L else (en - xp2)) / r_ - ((E.TAKER + SLIP) + (E.MAKER if how2 == 1 else E.TAKER + SLIP)) * en / r_
                    rows.append(dict(sym=sym, kind=f"ADD_{stop_mode}{'_inprofit' if need_profit else ''}", t=int(t15[q]),
                                     t_exit=int(t[j2]), long=L, net=float(net), rr=float(abs(tgt - en) / r_)))
                    adds += 1; abusy = int(t[j2])
        # RETEST: resting limit at the broken channel level for 12h
        lvl = hi[k] if L else lo[k]
        p1 = np.searchsorted(t1, tk, side="right") - 1
        if p1 >= 0 and a1[p1] > 0:
            end12 = min(len(t), i + 12 * 60)
            thr = lvl * (1 - 0.0001) if L else lvl * (1 + 0.0001)
            hit = np.nonzero((l[i:end12] <= thr) if L else (h[i:end12] >= thr))[0]
            if len(hit):
                ii = i + hit[0]; st = lvl - a1[p1] if L else lvl + a1[p1]; r_ = a1[p1]
                if ((tgt - lvl) if L else (lvl - tgt)) > r_:
                    xp3, j3, how3 = run_px(h, l, c, ii, L, st, tgt, ii + 60 * 24 * 60)
                    net = ((xp3 - lvl) if L else (lvl - xp3)) / r_ - (E.MAKER + (E.MAKER if how3 == 1 else E.TAKER + SLIP)) * lvl / r_
                    rows.append(dict(sym=sym, kind="RETEST", t=int(t[ii]), t_exit=int(t[j3]), long=L, net=float(net),
                                     rr=float(abs(tgt - lvl) / r_)))
        # REENT: after a target hit, 1H pullback within 3 days
        if how == 1:
            u0 = np.searchsorted(t1, t_exit, side="right"); u1 = np.searchsorted(t1, t_exit + 3 * 24 * 3600 * 10**6, side="left")
            for u in range(u0, u1):
                touched = (l1[u] <= e1[u]) if L else (h1[u] >= e1[u])
                back = (c1[u] > e1[u]) if L else (c1[u] < e1[u])
                if touched and back and a1[u] > 0:
                    ii = np.searchsorted(t, t1[u], side="left")
                    if ii >= len(t):
                        break
                    en = o[ii] * (1 + SLIP) if L else o[ii] * (1 - SLIP); r_ = 2 * a1[u]
                    st = en - r_ if L else en + r_; tg = en + 3 * r_ if L else en - 3 * r_
                    xp4, j4, how4 = run_px(h, l, c, ii, L, st, tg, ii + 3 * 1440)
                    net = ((xp4 - en) if L else (en - xp4)) / r_ - ((E.TAKER + SLIP) + (E.MAKER if how4 == 1 else E.TAKER + SLIP)) * en / r_
                    rows.append(dict(sym=sym, kind="REENT", t=int(t1[u]), t_exit=int(t[j4]), long=L, net=float(net), rr=3.0))
                    break
    return rows


def main():
    rows = []
    for s in E.SYMBOLS:
        rows += scan(s)
    df = pl.DataFrame(rows)
    split = int(np.datetime64(E.SPLIT, "us").astype(np.int64))
    df = df.with_columns(window=pl.when(pl.col("t") < split).then(pl.lit("disc")).otherwise(pl.lit("val")))
    df.write_parquet(os.path.join(E.OUT, f"intrade_scan{E.TAG}.parquet"))
    pl.Config.set_tbl_rows(30); pl.Config.set_tbl_width_chars(200); pl.Config.set_float_precision(3)
    print(df.group_by(["kind", "window"]).agg(n=pl.len(), win=(pl.col("net") > 0).mean(), e=pl.col("net").mean(),
                                              rr=pl.col("rr").median(), t=pl.col("net").mean() / (pl.col("net").std() / pl.len().sqrt())
                                              ).sort(["kind", "window"]))


if __name__ == "__main__":
    main()
