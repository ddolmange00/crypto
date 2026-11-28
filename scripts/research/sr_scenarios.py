"""Support / resistance four-scenario study (2026-10-21, 정민님 "돌파는 저항 돌파, 돌파 실패 숏, 지지 반등, 지지 이탈 —
상황마다 조건과 신뢰 지표가 있을 것, 트레이더 관점의 손절·익절·본절 관리로 제대로 봐라").

Differences from the first edge_scan (which found the touch scenarios random): stops are structural with
wide buffers (that scan used 0.5/1·ATR1H — noise width), levels are 4H swings / prior day / prior week
only, outcomes are judged on 1H closes, features are the collected-data cues at the decision moment,
management is trader style, no time limit.

Pre-registered (fixed before reading any result):
  levels   — SW4H (pivot k=3 on 4H, usable from confirmation) · PD prior-day H/L · PW prior-week H/L;
             live 30 days. A touch = price was ≥ 1.5·ATR1H away on one side, then a 1m bar reaches it.
  outcome  — scanning 1H closes from the touch bar (≤ 48): REJECT entry = first close ≥ 0.25·ATR1H back
             on the approach side (before any break) · BREAK = first close ≥ 0.5·ATR1H through ·
             HOLD label = a close ≥ 1.5·ATR1H on the approach side before a break · FAILED = after BREAK, a
             close back on the approach side within the next 4 1H closes.
  entries  — at the next 1m open after the deciding 1H close (taker + 0.05 % slippage):
             REJECT (지지 반등 롱 / 저항 거부 숏), stop = the touch extreme ∓ b·ATR1H;
             BREAK (저항 돌파 롱 / 지지 이탈 숏), stop = level ∓ b·ATR1H on the approach side;
             FAIL_FADE (돌파 실패 반대 진입), stop = the extreme since the touch on the break side ∓ b;
             FAIL_CONT (돌파 실패 후 원래 돌파 방향 재진입), stop = the extreme since the touch on the
             approach side ∓ b.  b ∈ {0.5, 2.0}.
  manage   — M0 fixed 2R · M1 50 % at 1R, break-even, rest 3R · M2 50 % at 1R, break-even, rest trails the
             lowest low (highest high) of the last 3 closed 1H bars · M3 break-even once +1R, then trail
             peak − 2·ATR1H · M4 target = the nearest live level ≥ 1R away in the trade direction.
             Stop first on same-bar ties, trail updates take effect from the next 1m bar, no time limit
             (60-day compute cap). Maker on targets, taker + slippage on stops; funding over the hold.
  features — at the entry minute, side-signed where it has a side: kind, prior touches of the level,
             level age, 4H / 1D trend, 4H EMA50 stretch, approach speed (4h move toward the level / ATR),
             1h volume vs 24h, CVD 1h / 4h, OI change 4h / 24h, OI-with-price, funding percentile,
             top-trader L/S 24h change, accounts L/S extreme, BTC DVOL, 1H squeeze, room to the next level,
             RSI14 1H, MACD 1H, stop width / ATR, hour, long.
Windows: discovery 2022-08-01..2023-12-31, validation 2024-01-01..2025-03-26; walk-forward quarters as
score_wf. Output: data/research_v3/edge_scan/sr_scenarios.parquet (+ sr_touches.parquet for the labels)."""
import os, sys
import numpy as np, polars as pl, duckdb
from numba import njit
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
from trend_combo import rsi
from trend_scan import load_funding
from feature_scan import series, dvol_series, load_json_rows, macd, LAKE as XLAKE

H = 3600 * 10**6
SLIP = 0.0005
TF = int(os.environ.get("SR_TF", "60"))  # decision timeframe in minutes (60 = 1H study, 240 = 4H study)
SUF = ("" if TF == 60 else f"_tf{TF}") + E.TAG
KIND_RANK = {"SW4H": 0, "PD": 1, "PW": 2}
MODES = ("고정2R", "절반익절+본절+3R", "절반익절+본절+1H추적", "본절+2ATR추적", "다음레벨")


@njit(cache=True)
def manage(h, l, c, start, entry, long, stop0, R, mode, tlo, thi, a1, tgt, end, mk, tk):
    """Returns (gross R, exit index, exit-fee fraction of entry weighted by legs)."""
    s = 1.0 if long else -1.0
    stop = stop0; rem = 1.0; res = 0.0; fee = 0.0; tp1 = False; peak = entry
    end = min(len(h), end)
    for i in range(start, end):
        hi = h[i]; lo = l[i]
        if (lo <= stop) if long else (hi >= stop):
            return res + rem * (stop - entry) * s / R, i, fee + rem * tk
        if mode == 0:
            t2 = entry + 2 * R * s
            if (hi >= t2) if long else (lo <= t2):
                return res + rem * 2.0, i, fee + rem * mk
        elif mode == 1 or mode == 2:
            if not tp1:
                t1 = entry + R * s
                if (hi >= t1) if long else (lo <= t1):
                    res += 0.5; fee += 0.5 * mk; rem = 0.5; tp1 = True
            if tp1 and mode == 1:
                t3 = entry + 3 * R * s
                if (hi >= t3) if long else (lo <= t3):
                    return res + rem * 3.0, i, fee + rem * mk
        elif mode == 4:
            if (hi >= tgt) if long else (lo <= tgt):
                return res + rem * (tgt - entry) * s / R, i, fee + rem * mk
        # end-of-bar updates (effective from the next bar)
        peak = max(peak, hi) if long else min(peak, lo)
        if (mode == 1 or mode == 2) and tp1:
            stop = max(stop, entry) if long else min(stop, entry)
            if mode == 2 and tlo[i] == tlo[i]:
                stop = max(stop, tlo[i]) if long else min(stop, thi[i])
        if mode == 3 and (peak - entry) * s >= R:
            stop = max(stop, entry, peak - 2 * a1[i]) if long else min(stop, entry, peak + 2 * a1[i])
    return res + rem * (c[end - 1] - entry) * s / R, end - 1, fee + rem * tk


def oi_series(con, sym):
    a = con.execute(f"""select epoch_us(available_at)::BIGINT a, {E.real_sql("sum_open_interest_e8")} v
        from read_parquet('{E.lake(sym)}/{sym}/open_interest_hist_1m/year=202[1-6]/*/*.parquet')
        qualify row_number() over (partition by open_time order by revision desc)=1 order by 1""").fetchnumpy()
    return a["a"], a["v"]


def pos_series(con, sym):
    p = con.execute(f"""select epoch_us(available_at)::BIGINT a, top_position_long_short_ratio_e8/1e8 top, global_long_short_ratio_e8/1e8 g
        from read_parquet('{E.lake(sym)}/{sym}/positioning_1m/year=202[1-6]/*/*.parquet')
        qualify row_number() over (partition by open_time order by revision desc)=1 order by 1""").fetchnumpy()
    g_hi = pl.Series(p["g"]).rolling_quantile(0.8, window_size=90 * 288, min_samples=30 * 288).to_numpy()
    g_lo = pl.Series(p["g"]).rolling_quantile(0.2, window_size=90 * 288, min_samples=30 * 288).to_numpy()
    return p["a"], p["top"], p["g"], g_hi, g_lo


def at(ts, vs, x):
    j = np.searchsorted(ts, x, side="right") - 1
    return vs[j] if j >= 0 else np.nan


def build(sym, dvol):
    m1 = E.load_1m(sym)
    t, o, h, l, c, v, tb = (m1[x].to_numpy() for x in ("t", "o", "h", "l", "c", "v", "tb"))
    h1, h4, d1, w1 = (E.resample(m1, x) for x in (TF, 240, 1440, 10080))
    c1, h1h, h1l, ct1 = (h1[x].to_numpy() for x in ("c", "h", "l", "close_t"))
    a1h = E.wilder_atr(h1); a1 = E.asof(t, ct1, a1h)
    tlo = E.asof(t, ct1, pl.Series(h1l).rolling_min(3).to_numpy()); thi = E.asof(t, ct1, pl.Series(h1h).rolling_max(3).to_numpy())
    r1 = rsi(c1, 14); mh1 = macd(c1)
    sd = pl.Series(c1).rolling_std(20).to_numpy(); bw = sd / np.maximum(pl.Series(c1).rolling_mean(20).to_numpy(), 1e-12)
    sq = pl.Series(bw).rolling_map(lambda s: (s[:-1] < s[-1]).mean() if len(s) > 1 else np.nan, window_size=120).to_numpy()
    c4, ct4 = h4["c"].to_numpy(), h4["close_t"].to_numpy(); a4 = E.wilder_atr(h4)
    tr4 = np.sign(E.ema(c4, 20) - E.ema(c4, 50)); e50_4 = E.ema(c4, 50)
    cd, ctd = d1["c"].to_numpy(), d1["close_t"].to_numpy(); trd = np.sign(E.ema(cd, 20) - E.ema(cd, 50))
    lv = E.swing_levels(h4, 3, "SW4H") + E.period_levels(d1, "PD") + E.period_levels(w1, "PW")
    lv = pl.DataFrame(lv, schema=["from", "px", "kind"], orient="row").with_columns(pl.col("kind").str.replace(r"_[HL]$", "")).sort("from")
    lf = lv["from"].to_numpy().astype(np.int64); lp = lv["px"].to_numpy().astype(np.float64); lu = lf + 30 * 1440 * E.MIN_US
    kinds = lv["kind"].to_list()
    ev_i, ev_j, ev_side = E.find_touches(t, h, l, c, a1, lf, lp, lu, 1.5)
    fts, frs = load_funding(sym); fcum = np.concatenate([[0.0], np.cumsum(frs)])
    fpct = np.full(len(frs), np.nan)
    for q in range(270, len(frs)):
        fpct[q] = (frs[q - 270:q] < frs[q]).mean()
    con = duckdb.connect()
    oit, oiv = oi_series(con, sym); pa, ptop, pg, pghi, pglo = pos_series(con, sym)
    cv = np.concatenate([[0.0], np.cumsum(v)]); cd_ = np.concatenate([[0.0], np.cumsum(2 * tb - v)])
    start_us = int(np.datetime64(E.START, "us").astype(np.int64))
    seen = {}
    touches, rows = [], []

    def feats(e, side, j, i_touch):
        te = t[e]; a = a1[e]; k1 = np.searchsorted(ct1, te, side="right") - 1; k4 = np.searchsorted(ct4, te, side="right") - 1
        kd = np.searchsorted(ctd, te, side="right") - 1
        live = (lf <= te) & (lu > te)
        ahead = lp[live & ((lp > c[e - 1]) if side > 0 else (lp < c[e - 1]))]
        room = (np.abs(ahead - c[e - 1]).min() / a) if len(ahead) else 20.0
        fi = np.searchsorted(fts, te, side="right") - 1
        pj = np.searchsorted(pa, te, side="right") - 1; pj24 = np.searchsorted(pa, te - 24 * H, side="right") - 1
        oi_now, oi4, oi24 = at(oit, oiv, te), at(oit, oiv, te - 4 * H), at(oit, oiv, te - 24 * H)
        e60, e240, e1440 = max(0, e - 60), max(0, e - 240), max(0, e - 1440)
        pr4 = np.sign(c[e - 1] - c[e240])
        return dict(
            kind=KIND_RANK[kinds[j]], touches_prior=float(seen.get(j, 0)), lv_age_h=float((t[i_touch] - lf[j]) / H),
            tr4=float(side * tr4[k4]) if k4 >= 0 else np.nan, tr1d=float(side * trd[kd]) if kd >= 0 else np.nan,
            stretch4=float(side * (c[e - 1] - e50_4[k4]) / a4[k4]) if k4 >= 0 and a4[k4] > 0 else np.nan,
            approach=float(abs(c[i_touch - 1] - c[max(0, i_touch - 240)]) / a),
            vol1h=float((cv[e] - cv[e60]) / max((cv[e] - cv[e1440]) / 24, 1e-12)),
            cvd1=float(side * (cd_[e] - cd_[e60]) / max(cv[e] - cv[e60], 1e-12)),
            cvd4=float(side * (cd_[e] - cd_[e240]) / max(cv[e] - cv[e240], 1e-12)),
            oi4=float(oi_now / oi4 - 1) if oi4 and oi4 == oi4 else np.nan, oi24=float(oi_now / oi24 - 1) if oi24 and oi24 == oi24 else np.nan,
            oi_with=float(side * pr4 * (oi_now / oi4 - 1)) if oi4 and oi4 == oi4 else np.nan,
            fund=float(side * (fpct[fi] - 0.5)) if fi >= 0 else np.nan,
            topls=float(side * (ptop[pj] / ptop[pj24] - 1)) if pj >= 0 and pj24 >= 0 and ptop[pj24] > 0 else np.nan,
            gls=float(side * (int(pg[pj] > pghi[pj]) - int(pg[pj] < pglo[pj]))) if pj >= 0 else np.nan,
            dvol=float(at(dvol[0], dvol[1], te)), squeeze=float(sq[k1]) if k1 >= 0 else np.nan, room=float(min(room, 20.0)),
            rsi1=float(side * (r1[k1] - 50)) if k1 >= 0 else np.nan, macd1=float(side * np.sign(mh1[k1])) if k1 >= 0 else np.nan,
            hour=int((te // H) % 24), long=bool(side > 0))

    def trade(scn, e, side, struct_px, j, i_touch, b, base):
        if e >= len(t) - 2:
            return
        a = a1[e]; entry = o[e] * (1 + SLIP) if side > 0 else o[e] * (1 - SLIP)
        stop = struct_px - side * b * a
        R = (entry - stop) * side
        if not (R > 0.2 * a):
            return
        live = (lf <= t[e]) & (lu > t[e])
        cand = lp[live & (((lp - entry) * side) >= R)]
        tgt = (cand.min() if side > 0 else cand.max()) if len(cand) else np.nan
        f = feats(e, side, j, i_touch)
        for m in range(5):
            if m == 4 and tgt != tgt:
                continue
            g, x, fee = manage(h, l, c, e, entry, side > 0, stop, R, m, tlo, thi, a1, tgt if tgt == tgt else 0.0, e + 60 * 1440, E.MAKER, E.TAKER + SLIP)
            a0 = np.searchsorted(fts, t[e], side="right"); a1_ = np.searchsorted(fts, t[x], side="right")
            fund = (fcum[a1_] - fcum[a0]) * side
            net = g - ((E.TAKER + SLIP) + fee + fund) * entry / R
            rows.append(dict(base, scn=scn, b=b, mode=MODES[m], t_entry=int(t[e]), t_exit=int(t[x]), side=int(side),
                             R_atr=float(R / a), gross=float(g), net=float(net), **f))

    for i, j, sd_ in zip(ev_i, ev_j, ev_side):
        if t[i] < start_us:
            continue
        a = a1[i]
        if not a > 0:
            continue
        p = lp[j]; dA = 1 if sd_ == 1 else -1; dT = -dA
        q0 = np.searchsorted(ct1, t[i], side="right")
        rej = brk = hold = fail = None
        for q in range(q0, min(q0 + 48, len(c1))):
            if brk is None:
                if dT * (c1[q] - p) >= 0.5 * a1h[q]:
                    brk = q; continue
                if rej is None and dA * (c1[q] - p) >= 0.25 * a1h[q]:
                    rej = q
                if dA * (c1[q] - p) >= 1.5 * a1h[q]:
                    hold = q; break
            else:
                if dA * (c1[q] - p) > 0:
                    fail = q; break
                if q >= brk + 4:
                    break
        base = dict(sym=sym, t=int(t[i]), level=float(p), kind_name=kinds[j], approach_side=int(dA))
        touches.append(dict(base, outcome="BREAK" if brk is not None else ("HOLD" if hold is not None else "NONE"),
                            failed=fail is not None, **feats(i, dT, j, i)))
        for b in (0.5, 2.0):
            if rej is not None:
                e = np.searchsorted(t, ct1[rej], side="left"); ext = l[i:e].min() if dA > 0 else h[i:e].max()
                trade("REJECT", e, dA, ext, j, i, b, base)
            if brk is not None:
                e = np.searchsorted(t, ct1[brk], side="left")
                trade("BREAK", e, dT, p, j, i, b, base)
                if fail is not None:
                    e2 = np.searchsorted(t, ct1[fail], side="left")
                    ext_t = l[i:e2].min() if dT < 0 else h[i:e2].max()
                    ext_a = h[i:e2].max() if dA > 0 else l[i:e2].min()
                    trade("FAIL_FADE", e2, dA, ext_t, j, i, b, base)
                    trade("FAIL_CONT", e2, dT, ext_a, j, i, b, base)
        seen[j] = seen.get(j, 0) + 1
    print(f"{sym}: touches {len(touches)} trade rows {len(rows)}", flush=True)
    return touches, rows


def main():
    dv = load_json_rows(os.path.join(XLAKE, "options", "dvol_btc.v1.json"))
    dvol = dvol_series(dv)
    T, Rw = [], []
    for s in E.SYMBOLS:
        a, b = build(s, dvol); T += a; Rw += b
    split = int(np.datetime64(E.SPLIT, "us").astype(np.int64))
    win = lambda df, col: df.with_columns(window=pl.when(pl.col(col) < split).then(pl.lit("disc")).otherwise(pl.lit("val")))
    win(pl.DataFrame(T, infer_schema_length=None), "t").write_parquet(os.path.join(E.OUT, f"sr_touches{SUF}.parquet"))
    win(pl.DataFrame(Rw, infer_schema_length=None), "t_entry").write_parquet(os.path.join(E.OUT, f"sr_scenarios{SUF}.parquet"))


if __name__ == "__main__":
    main()
