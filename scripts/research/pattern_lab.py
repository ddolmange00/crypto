"""Chart-pattern library (2026-10-21, 정민님 "권총 하나만 파지 말고 차트 보고 이름 붙여 여러 가지 찾아라, 수익 올릴 만한 것").
22 detectors on closed 4H and 1D bars, long and short judged separately. Pre-registered execution: signal
bar close → next 1m open (taker + 0.05 % slippage); stop STRUCT = the pattern's invalidation price ∓ 0.25·ATR
(at least 1·ATR from entry) or ATR2 = 2·ATR; exits tp2 · tp3 · runner (break-even after +1R, then 1R steps);
maker targets, taker + slippage stops, funding over the hold, 60-day cap. One position per symbol per cell.
Pass rule: n ≥ 30 (discovery) and ≥ 20 (validation), mean net R > 0 in both windows, Benjamini-Hochberg
q = 0.10 over the discovery one-sided p-values of all cells. Output: pattern_lab{TAG}.parquet (all trades)."""
import os, sys
import numpy as np, polars as pl, duckdb
from scipy import stats
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
from trend_combo import rsi
from trend_scan import load_funding
from vp_pullback import exits

SLIP = 0.0005


def pivots(h, l, k=3):
    """Confirmed pivot flags usable from bar i + k."""
    n = len(h); ph = np.zeros(n, bool); pl_ = np.zeros(n, bool)
    for i in range(k, n - k):
        ph[i] = h[i] == h[i - k:i + k + 1].max(); pl_[i] = l[i] == l[i - k:i + k + 1].min()
    return ph, pl_


def detect(b, atr, oi_chg, tf):
    """Returns {pattern: (signal array ±1/0, structural stop array)}."""
    o, h, l, c, v = (b[x].to_numpy() for x in ("o", "h", "l", "c", "v"))
    n = len(c); e20, e50, e200 = E.ema(c, 20), E.ema(c, 50), E.ema(c, 200)
    up = (e20 > e50); dn = (e20 < e50)
    hi20 = pl.Series(h).shift(1).rolling_max(20).to_numpy(); lo20 = pl.Series(l).shift(1).rolling_min(20).to_numpy()
    sma = pl.Series(c).rolling_mean(20).to_numpy(); sd = pl.Series(c).rolling_std(20).to_numpy(); bw = 4 * sd / np.maximum(sma, 1e-12)
    bwp = pl.Series(bw).rolling_map(lambda s: (s[:-1] < s[-1]).mean() if len(s) > 1 else np.nan, window_size=120).to_numpy()
    vm = pl.Series(v).shift(1).rolling_mean(20).to_numpy(); r14 = rsi(c, 14)
    rng = h - l; body = np.abs(c - o)
    ph, plw = pivots(h, l, 3)
    P = {}

    def new():
        return np.zeros(n, np.int8), np.full(n, np.nan)

    # 1 FLAG: impulse ≥ 3 ATR within ≤ 6 bars, then 3..10 bars holding ≤ 50 % retrace within 1.5 ATR range, break
    s, st = new()
    for k in range(20, n):
        a = atr[k - 1]
        if not a > 0:
            continue
        for m in range(3, 11):
            seg_h, seg_l = h[k - m:k], l[k - m:k]
            if seg_h.max() - seg_l.min() > 1.5 * a:
                continue
            i0 = k - m
            imp = c[i0 - 1] - c[max(0, i0 - 7)]
            if imp >= 3 * a and seg_l.min() >= c[i0 - 1] - 0.5 * imp and c[k] > seg_h.max():
                s[k] = 1; st[k] = seg_l.min(); break
            if imp <= -3 * a and seg_h.max() <= c[i0 - 1] - 0.5 * imp and c[k] < seg_l.min():
                s[k] = -1; st[k] = seg_h.max(); break
    P["깃발"] = (s, st)
    # 2 TRIANGLE (contracting 12 bars) break in the EMA50-slope direction
    s, st = new(); x = np.arange(12)
    for k in range(60, n):
        hh, ll = h[k - 12:k], l[k - 12:k]
        sh, sl = np.polyfit(x, hh, 1)[0], np.polyfit(x, ll, 1)[0]
        if sh < 0 and sl > 0:
            tr = e50[k] - e50[k - 10]
            if tr > 0 and c[k] > hh.max(): s[k] = 1; st[k] = ll[-6:].min()
            elif tr < 0 and c[k] < ll.min(): s[k] = -1; st[k] = hh[-6:].max()
    P["삼각수렴"] = (s, st)
    # 3 ASC/DESC triangle: flat top (≥3 highs within 0.3 ATR of the max) + rising lows, break
    s, st = new()
    for k in range(60, n):
        a = atr[k - 1]; hh, ll = h[k - 15:k], l[k - 15:k]
        if not a > 0:
            continue
        if (hh >= hh.max() - 0.3 * a).sum() >= 3 and np.polyfit(x[:15] if len(x) >= 15 else np.arange(15), ll, 1)[0] > 0 and c[k] > hh.max():
            s[k] = 1; st[k] = ll[-5:].min()
        elif (ll <= ll.min() + 0.3 * a).sum() >= 3 and np.polyfit(np.arange(15), hh, 1)[0] < 0 and c[k] < ll.min():
            s[k] = -1; st[k] = hh[-5:].max()
    P["상승하락삼각형"] = (s, st)
    # 4 INSIDE bar break with trend
    s, st = new()
    for k in range(3, n):
        if h[k - 1] < h[k - 2] and l[k - 1] > l[k - 2]:
            if up[k] and c[k] > h[k - 2]: s[k] = 1; st[k] = l[k - 1]
            elif dn[k] and c[k] < l[k - 2]: s[k] = -1; st[k] = h[k - 1]
    P["인사이드바"] = (s, st)
    # 5 NR7 break with trend
    s, st = new()
    for k in range(8, n):
        if rng[k - 1] == rng[k - 7:k].min():
            if up[k] and c[k] > h[k - 1]: s[k] = 1; st[k] = l[k - 1]
            elif dn[k] and c[k] < l[k - 1]: s[k] = -1; st[k] = h[k - 1]
    P["NR7"] = (s, st)
    # 6 Bollinger squeeze break
    s, st = new()
    for k in range(121, n):
        if bwp[k - 1] <= 0.1:
            if c[k] > sma[k] + 2 * sd[k]: s[k] = 1; st[k] = sma[k]
            elif c[k] < sma[k] - 2 * sd[k]: s[k] = -1; st[k] = sma[k]
    P["볼린저압축"] = (s, st)
    # 7 Darvas box: 20-bar range ≤ 3 ATR, close beyond
    s, st = new()
    for k in range(21, n):
        a = atr[k - 1]
        if a > 0 and hi20[k] - lo20[k] <= 3 * a:
            if c[k] > hi20[k]: s[k] = 1; st[k] = lo20[k]
            elif c[k] < lo20[k]: s[k] = -1; st[k] = hi20[k]
    P["박스돌파"] = (s, st)
    # 8 90-day high / low break (momentum)
    w = 90 if tf == "1D" else (540 if tf == "4H" else 2160)  # 90일 = 1D 90 · 4H 540 · 1H 2160봉
    s, st = new()
    hw = pl.Series(h).shift(1).rolling_max(w).to_numpy(); lw = pl.Series(l).shift(1).rolling_min(w).to_numpy()
    for k in range(w + 1, n):
        if c[k] > hw[k] and c[k - 1] <= hw[k - 1]: s[k] = 1; st[k] = l[k - 3:k + 1].min()
        elif c[k] < lw[k] and c[k - 1] >= lw[k - 1]: s[k] = -1; st[k] = h[k - 3:k + 1].max()
    P["90일신고가"] = (s, st)
    # 9 three soldiers / crows with trend
    s, st = new()
    for k in range(3, n):
        a = atr[k - 1]
        b3 = [(c[j] > o[j]) and (h[j] - c[j]) <= 0.3 * rng[j] for j in (k - 2, k - 1, k)]
        r3 = [(c[j] < o[j]) and (c[j] - l[j]) <= 0.3 * rng[j] for j in (k - 2, k - 1, k)]
        if all(b3) and c[k] - o[k - 2] >= 2 * a and up[k]: s[k] = 1; st[k] = l[k - 2]
        elif all(r3) and o[k - 2] - c[k] >= 2 * a and dn[k]: s[k] = -1; st[k] = h[k - 2]
    P["적삼병흑삼병"] = (s, st)
    # 10 MA pullback: aligned EMAs, touch EMA20, close back with a bull bar
    s, st = new()
    for k in range(201, n):
        if e20[k] > e50[k] > e200[k] and l[k] <= e20[k] < c[k] and c[k] > o[k]: s[k] = 1; st[k] = min(l[k], e50[k])
        elif e20[k] < e50[k] < e200[k] and h[k] >= e20[k] > c[k] and c[k] < o[k]: s[k] = -1; st[k] = max(h[k], e50[k])
    P["이평선눌림"] = (s, st)
    # 11 FVG retest with trend: a gap formed in the last 10 bars, price dips into it and closes beyond its far edge
    s, st = new()
    for k in range(12, n):
        for j in range(k - 10, k - 1):
            if up[k] and l[j] > h[j - 2] and l[k] <= l[j] and l[j + 1:k].min() > h[j - 2] and c[k] > l[j] and c[k] > o[k]:
                s[k] = 1; st[k] = h[j - 2]; break
            if dn[k] and h[j] < l[j - 2] and h[k] >= h[j] and h[j + 1:k].max() < l[j - 2] and c[k] < h[j] and c[k] < o[k]:
                s[k] = -1; st[k] = l[j - 2]; break
    P["FVG되돌림"] = (s, st)
    # 12 golden / death cross (EMA50 × EMA200)
    s, st = new()
    for k in range(201, n):
        if e50[k] > e200[k] and e50[k - 1] <= e200[k - 1]: s[k] = 1
        elif e50[k] < e200[k] and e50[k - 1] >= e200[k - 1]: s[k] = -1
    P["골든데드크로스"] = (s, st)
    # 13 double bottom / top: two confirmed pivots within 0.5 ATR, 5..40 bars apart, neckline break
    s, st = new()
    lows = [i for i in range(n) if plw[i]]; highs = [i for i in range(n) if ph[i]]
    for k in range(50, n):
        a = atr[k - 1]
        if not a > 0:
            continue
        cand = [i for i in lows if k - 45 <= i <= k - 4]
        done = False
        for x2 in reversed(cand):
            for x1 in cand:
                if 5 <= x2 - x1 <= 40 and abs(l[x1] - l[x2]) <= 0.5 * a:
                    neck = h[x1:x2 + 1].max()
                    if c[k] > neck and c[k - 1] <= neck:
                        s[k] = 1; st[k] = min(l[x1], l[x2]); done = True; break
            if done:
                break
        if done:
            continue
        cand = [i for i in highs if k - 45 <= i <= k - 4]
        for x2 in reversed(cand):
            for x1 in cand:
                if 5 <= x2 - x1 <= 40 and abs(h[x1] - h[x2]) <= 0.5 * a:
                    neck = l[x1:x2 + 1].min()
                    if c[k] < neck and c[k - 1] >= neck:
                        s[k] = -1; st[k] = max(h[x1], h[x2]); done = True; break
            if done:
                break
    P["쌍바닥쌍봉"] = (s, st)
    # 14 engulfing at a 20-bar extreme
    s, st = new()
    for k in range(21, n):
        if l[k] <= lo20[k] and c[k] > o[k] and c[k - 1] < o[k - 1] and c[k] >= o[k - 1] and o[k] <= c[k - 1]: s[k] = 1; st[k] = l[k]
        elif h[k] >= hi20[k] and c[k] < o[k] and c[k - 1] > o[k - 1] and c[k] <= o[k - 1] and o[k] >= c[k - 1]: s[k] = -1; st[k] = h[k]
    P["장악형"] = (s, st)
    # 15 hammer / shooting star at a 20-bar extreme
    s, st = new()
    for k in range(21, n):
        if rng[k] <= 0:
            continue
        lw_ = min(o[k], c[k]) - l[k]; uw = h[k] - max(o[k], c[k])
        if l[k] <= lo20[k] and lw_ >= 2 * body[k] and lw_ >= 0.6 * rng[k]: s[k] = 1; st[k] = l[k]
        elif h[k] >= hi20[k] and uw >= 2 * body[k] and uw >= 0.6 * rng[k]: s[k] = -1; st[k] = h[k]
    P["망치역망치"] = (s, st)
    # 16 morning / evening star at a 20-bar extreme
    s, st = new()
    for k in range(22, n):
        a = atr[k - 1]
        if not a > 0:
            continue
        if c[k - 2] < o[k - 2] and body[k - 2] >= a and body[k - 1] <= 0.3 * a and c[k] > o[k] and c[k] > (o[k - 2] + c[k - 2]) / 2 and l[k - 1] <= lo20[k - 1]:
            s[k] = 1; st[k] = l[k - 2:k + 1].min()
        elif c[k - 2] > o[k - 2] and body[k - 2] >= a and body[k - 1] <= 0.3 * a and c[k] < o[k] and c[k] < (o[k - 2] + c[k - 2]) / 2 and h[k - 1] >= hi20[k - 1]:
            s[k] = -1; st[k] = h[k - 2:k + 1].max()
    P["샛별석별"] = (s, st)
    # 17 RSI divergence at a 20-bar extreme, confirmed by a close in the reversal direction
    s, st = new()
    for k in range(41, n):
        if l[k] <= lo20[k] and c[k] > o[k]:
            j = k - 20 + int(np.argmin(l[k - 20:k]))
            if r14[k] > r14[j] + 3: s[k] = 1; st[k] = l[k]
        elif h[k] >= hi20[k] and c[k] < o[k]:
            j = k - 20 + int(np.argmax(h[k - 20:k]))
            if r14[k] < r14[j] - 3: s[k] = -1; st[k] = h[k]
    P["RSI다이버전스"] = (s, st)
    # 18 spring / upthrust: 30-bar box ≤ 6 ATR, wick through the edge and close back inside
    s, st = new()
    bh30 = pl.Series(h).shift(1).rolling_max(30).to_numpy(); bl30 = pl.Series(l).shift(1).rolling_min(30).to_numpy()
    for k in range(31, n):
        a = atr[k - 1]
        if a > 0 and bh30[k] - bl30[k] <= 6 * a:
            if l[k] < bl30[k] and c[k] > bl30[k]: s[k] = 1; st[k] = l[k]
            elif h[k] > bh30[k] and c[k] < bh30[k]: s[k] = -1; st[k] = h[k]
    P["스프링업스러스트"] = (s, st)
    # 19 liquidation flush reversal: bar move ≥ 3 ATR, volume ≥ 3× mean, OI change over the bar ≤ −2 %
    s, st = new()
    for k in range(21, n):
        a = atr[k - 1]
        if not (a > 0 and vm[k] > 0 and oi_chg[k] == oi_chg[k]):
            continue
        if c[k] - o[k] <= -3 * a and v[k] >= 3 * vm[k] and oi_chg[k] <= -0.02: s[k] = 1; st[k] = l[k]
        elif c[k] - o[k] >= 3 * a and v[k] >= 3 * vm[k] and oi_chg[k] <= -0.02: s[k] = -1; st[k] = h[k]
    P["청산투매반전"] = (s, st)
    # 20 OI divergence: close at a 20-bar extreme while OI fell ≥ 3 % over the last 6 bars → fade
    s, st = new()
    for k in range(21, n):
        if not oi_chg[k] == oi_chg[k]:
            continue
        o6 = np.nansum(oi_chg[k - 5:k + 1])
        if c[k] > hi20[k] and o6 <= -0.03: s[k] = -1; st[k] = h[k]
        elif c[k] < lo20[k] and o6 <= -0.03: s[k] = 1; st[k] = l[k]
    P["OI다이버전스"] = (s, st)
    # 21 volume climax reversal: volume ≥ 4× mean at a 20-bar extreme with a ≥ 50 % rejection wick
    s, st = new()
    for k in range(21, n):
        if not (vm[k] > 0 and rng[k] > 0 and v[k] >= 4 * vm[k]):
            continue
        if h[k] >= hi20[k] and (h[k] - max(o[k], c[k])) >= 0.5 * rng[k]: s[k] = -1; st[k] = h[k]
        elif l[k] <= lo20[k] and (min(o[k], c[k]) - l[k]) >= 0.5 * rng[k]: s[k] = 1; st[k] = l[k]
    P["거래량절정반전"] = (s, st)
    # 22 OI-confirmed breakout: 20-bar breakout with OI up ≥ 2 % over 6 bars and volume ≥ 1.5× mean
    s, st = new()
    for k in range(21, n):
        if not (oi_chg[k] == oi_chg[k] and vm[k] > 0):
            continue
        o6 = np.nansum(oi_chg[k - 5:k + 1])
        if c[k] > hi20[k] and o6 >= 0.02 and v[k] >= 1.5 * vm[k]: s[k] = 1; st[k] = l[k - 2:k + 1].min()
        elif c[k] < lo20[k] and o6 >= 0.02 and v[k] >= 1.5 * vm[k]: s[k] = -1; st[k] = h[k - 2:k + 1].max()
    P["OI동반돌파"] = (s, st)
    return P


def run(sym, con):
    m1 = E.load_1m(sym); t, o, h, l, c = (m1[x].to_numpy() for x in ("t", "o", "h", "l", "c"))
    fts, frs = load_funding(sym); fcum = np.concatenate([[0.0], np.cumsum(frs)])
    oi = con.execute(f"""select epoch_us(available_at)::BIGINT a, {E.real_sql("sum_open_interest_e8")} v
        from read_parquet('{E.lake(sym)}/{sym}/open_interest_hist_1m/year=202[1-6]/*/*.parquet')
        qualify row_number() over (partition by open_time order by revision desc)=1 order by 1""").fetchnumpy()
    start = int(np.datetime64(E.START, "us").astype(np.int64)); rows = []
    for tf, mins in (tuple((x, {"1H": 60, "4H": 240, "1D": 1440}[x]) for x in os.environ.get("PL_TFS", "4H,1D").split(","))):
        b = E.resample(m1, mins); atr = E.wilder_atr(b); bt, bct = b["t"].to_numpy(), b["close_t"].to_numpy()
        def oi_at(x):
            j = np.searchsorted(oi["a"], x, side="right") - 1
            return np.where(j >= 0, oi["v"][np.clip(j, 0, None)], np.nan)
        o0, o1 = oi_at(bt), oi_at(bct); oi_chg = o1 / o0 - 1
        for name, (sig, st) in detect(b, atr, oi_chg, tf).items():
            for stop_kind in ("STRUCT", "ATR2"):
                busy = np.zeros(3, np.int64)
                for k in np.nonzero(sig)[0]:
                    if bct[k] < start or not atr[k] > 0:
                        continue
                    L = sig[k] > 0; i = np.searchsorted(t, bct[k], side="left")
                    if i >= len(t) - 2:
                        continue
                    entry = o[i] * (1 + SLIP) if L else o[i] * (1 - SLIP)
                    if stop_kind == "ATR2" or not st[k] == st[k]:
                        if stop_kind == "STRUCT":
                            continue
                        R = 2 * atr[k]
                    else:
                        sp = st[k] - 0.25 * atr[k] if L else st[k] + 0.25 * atr[k]
                        R = max((entry - sp) if L else (sp - entry), atr[k])
                    stop = entry - R if L else entry + R
                    res, how = exits(h, l, c, i, entry, L, stop, entry, i + 60 * 1440)
                    # exit index per rule is not returned; holding for funding/busy is approximated by re-running a cheap scan
                    for kx, xn in ((0, "tp2"), (1, "tp3"), (3, "추적")):
                        if t[i] < busy[min(kx, 2)]:
                            continue
                        tgt = (2 if kx == 0 else 3)
                        j = exit_index(h, l, i, L, stop, entry + tgt * R if L else entry - tgt * R, kx == 3, R, i + 60 * 1440)
                        busy[min(kx, 2)] = t[j]
                        a0 = np.searchsorted(fts, t[i], side="right"); a1 = np.searchsorted(fts, t[j], side="right")
                        fund = (fcum[a1] - fcum[a0]) * (1 if L else -1)
                        xc = E.MAKER if how[kx] == 1 else E.TAKER + SLIP
                        net = res[kx] - ((E.TAKER + SLIP) + xc + fund) * entry / R
                        rows.append((sym, tf, name, "롱" if L else "숏", stop_kind, xn, int(t[i]), int(t[j]), float(net), float(R / entry)))
    return rows


from numba import njit


@njit(cache=True)
def exit_index(h, l, start, long, stop, tgt, runner, R, end):
    end = min(len(h), end); entry = stop + R if long else stop - R; rs = stop; peak = entry
    for i in range(start, end):
        if runner:
            if (l[i] <= rs) if long else (h[i] >= rs):
                return i
            peak = max(peak, h[i]) if long else min(peak, l[i])
            fav = ((peak - entry) if long else (entry - peak)) / R
            if fav >= 1:
                s = entry + np.floor(fav - 1.0) * R if long else entry - np.floor(fav - 1.0) * R
                rs = max(rs, s) if long else min(rs, s)
        else:
            if (l[i] <= stop) if long else (h[i] >= stop):
                return i
            if (h[i] >= tgt) if long else (l[i] <= tgt):
                return i
    return end - 1


def main():
    con = duckdb.connect(); rows = []
    for s in E.SYMBOLS:
        rows += run(s, con); print(s, len(rows), flush=True)
    df = pl.DataFrame(rows, schema=["sym", "tf", "pattern", "dir", "stop", "exit", "t", "t_exit", "net", "stop_pct"], orient="row")
    split = int(np.datetime64(E.SPLIT, "us").astype(np.int64))
    df = df.with_columns(window=pl.when(pl.col("t") < split).then(pl.lit("disc")).otherwise(pl.lit("val")))
    SUFX = "" if os.environ.get("PL_TFS", "4H,1D") == "4H,1D" else "_" + os.environ["PL_TFS"].replace(",", "")
    df.write_parquet(os.path.join(E.OUT, f"pattern_lab{SUFX}{E.TAG}.parquet"))
    if SUFX:
        return
    if E.TAG:
        return
    keys = ["tf", "pattern", "dir", "stop", "exit"]
    g = df.group_by(keys + ["window"]).agg(n=pl.len(), e=pl.col("net").mean(), sd=pl.col("net").std(), win=(pl.col("net") > 0).mean())
    w = g.pivot(on="window", index=keys, values=["n", "e", "sd", "win"])
    w = w.with_columns(p=pl.struct(["e_disc", "sd_disc", "n_disc"]).map_elements(
        lambda r: float(stats.t.sf(r["e_disc"] / (r["sd_disc"] / np.sqrt(r["n_disc"])), r["n_disc"] - 1)) if r["n_disc"] and r["n_disc"] > 2 and r["sd_disc"] else 1.0, return_dtype=pl.Float64))
    w = w.sort("p"); m = w.height
    w = w.with_columns(bh=(pl.col("p") <= pl.int_range(1, m + 1) / m * 0.10))
    ok = w.filter((pl.col("n_disc") >= 30) & (pl.col("n_val") >= 20) & (pl.col("e_disc") > 0) & (pl.col("e_val") > 0))
    pl.Config.set_tbl_rows(80); pl.Config.set_tbl_width_chars(220); pl.Config.set_float_precision(3)
    print("칸 수:", m, "| 두 구간 양수(표본 충족):", ok.height, "| 그중 다중검정 통과:", ok.filter(pl.col("bh")).height)
    print(ok.select(keys + ["n_disc", "n_val", "win_disc", "win_val", "e_disc", "e_val", "p", "bh"]).sort(["e_val"], descending=True))
    w.write_parquet(os.path.join(E.OUT, "pattern_lab_cells.parquet"))


if __name__ == "__main__":
    main()
