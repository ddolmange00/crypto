"""Reaction-defined support / resistance (2026-10-22, 정민님 "진짜 가격이 밀리는 곳, 진짜 반등이 나오는 곳을 지지·저항으로,
돌파 논리와 맞게"). Pre-registered:
  levels  — on 4H and 1D bars: RES = a swing high (k=3) after which price fell ≥ 1.5·ATR within 10 bars; SUP = a swing low
            after which price rose ≥ 1.5·ATR within 10 bars. Usable from the bar where the reaction completed (no lookahead).
            A level lives until the first TF close beyond it (= broken; that close is the breakout).
            FLIP = a broken RES that price later retests from above and leaves ≥ 1·ATR upward (and mirror), usable from then.
  test A  — hold rate at touches (sr_quality rules: approach ≥ 1.5·ATR1H, HOLD = 2·ATR1H away before 1·ATR1H through, 48 h)
            for RES/SUP (live levels only) and FLIP vs the same levels shifted ±(1.5..3)·ATR1H.
  test B  — breakout of a live RES (4H close above a live 4H or 1D RES; short mirror on SUP): entry next 1m open, stop BASE
            (10-bar extreme ∓ 0.25·ATR4H, 1..4·ATR), 3R target; vs plain 20-bar channel breakouts (A DON20) on the same rules.
            Split by the level's reaction size (1.5–3 / ≥3·ATR) and TF.
Output: sr_reaction_touch{TAG}.parquet · sr_reaction_brk{TAG}.parquet."""
import os, sys
import numpy as np, polars as pl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
from sr_quality import outcomes
from trend_scan import load_funding
from signal_mgmt import manage, SLIP

US = lambda d: int(np.datetime64(d, "us").astype(np.int64))


def reaction_levels(b, k=3, need=1.5, w=10):
    """[(from_us, until_us, px, kind, react_atr, tf_index_from)] with kind RES / SUP / FLIP_SUP / FLIP_RES."""
    h, l, c, ct = (b[x].to_numpy() for x in ("h", "l", "c", "close_t")); a = E.wilder_atr(b); n = len(h); out = []
    for i in range(k, n - 1):
        if not a[i] > 0:
            continue
        top = i >= k and i + k < n and h[i] == h[i - k:i + k + 1].max()
        bot = i >= k and i + k < n and l[i] == l[i - k:i + k + 1].min()
        for is_res in ((True,) if top else ()) + ((False,) if bot else ()):
            p = h[i] if is_res else l[i]; seg = l[i + 1:min(n, i + 1 + w)] if is_res else h[i + 1:min(n, i + 1 + w)]
            if not len(seg):
                continue
            move = ((p - seg) if is_res else (seg - p)) / a[i]; hit = np.nonzero(move >= need)[0]
            if not len(hit):
                continue
            j_from = max(i + k, i + 1 + hit[0]); react = float(move.max())
            after = c[j_from + 1:]; br = np.nonzero((after > p) if is_res else (after < p))[0]
            j_br = j_from + 1 + br[0] if len(br) else None
            until = int(ct[j_br]) if j_br is not None else int(ct[-1]) + 10**12
            out.append((int(ct[j_from]), until, float(p), "RES" if is_res else "SUP", react, j_from, j_br))
            if j_br is not None:  # role flip: retest from the other side and leave ≥ 1 ATR
                for q in range(j_br + 1, min(n, j_br + 60)):
                    if (l[q] <= p and c[q] > p) if is_res else (h[q] >= p and c[q] < p):
                        seg2 = h[q + 1:min(n, q + 11)] if is_res else l[q + 1:min(n, q + 11)]
                        if len(seg2) and (((seg2 - p) if is_res else (p - seg2)) / a[q]).max() >= 1.0:
                            j2 = q + 1 + int(np.argmax(((seg2 - p) if is_res else (p - seg2)) / a[q] >= 1.0))
                            after2 = c[j2 + 1:]; br2 = np.nonzero((after2 < p) if is_res else (after2 > p))[0]
                            u2 = int(ct[j2 + 1 + br2[0]]) if len(br2) else int(ct[-1]) + 10**12
                            out.append((int(ct[min(n - 1, j2)]), u2, float(p), "FLIP_SUP" if is_res else "FLIP_RES", react, j2, None))
                        break
    return out


def main():
    rng = np.random.default_rng(13); start = US(E.START); touches = []; brk = []
    for sym in E.SYMBOLS:
        m1 = E.load_1m(sym); t, o, h, l, c = (m1[x].to_numpy() for x in ("t", "o", "h", "l", "c"))
        b1 = E.resample(m1, 60); a1 = E.asof(t, b1["close_t"].to_numpy(), E.wilder_atr(b1))
        fts, frs = load_funding(sym); fcum = np.concatenate([[0.0], np.cumsum(frs)])
        B = {"4H": E.resample(m1, 240), "1D": E.resample(m1, 1440)}
        LV = {tf: reaction_levels(b) for tf, b in B.items()}
        # ---- test A: touches
        for tf, lvs in LV.items():
            if not lvs:
                continue
            frm = np.array([x[0] for x in lvs], np.int64); unt = np.array([x[1] for x in lvs], np.int64); px0 = np.array([x[2] for x in lvs]); kinds = np.array([x[3] for x in lvs])
            for shifted in (False, True):
                px = px0.copy()
                if shifted:
                    j = np.clip(np.searchsorted(t, frm), 0, len(t) - 1); a = np.nan_to_num(a1[j], nan=np.nanmedian(a1))
                    px = px + rng.choice([-1.0, 1.0], len(px)) * rng.uniform(1.5, 3.0, len(px)) * a
                ev_i, ev_lv, ev_side = E.find_touches(t, h, l, c, a1, frm, px, unt, 1.5)
                oc = outcomes(h, l, ev_i, ev_lv, ev_side, px, a1, 48 * 60)
                touches.append(pl.DataFrame({"sym": sym, "tf": tf, "t": t[ev_i], "kind": kinds[ev_lv], "outcome": oc, "shifted": shifted}))
        # ---- test B: breakouts of live RES / SUP on 4H closes
        b4 = B["4H"]; bh, bl, bc, bct = (b4[x].to_numpy() for x in ("h", "l", "c", "close_t")); a4 = E.wilder_atr(b4); e20 = E.ema(bc, 20)
        jj = np.searchsorted(bct, t, side="right") - 1; okk = jj >= 0
        ctf = np.where(okk, bc[np.clip(jj, 0, None)], np.nan); etf = np.where(okk, e20[np.clip(jj, 0, None)], np.nan); atf = np.where(okk, a4[np.clip(jj, 0, None)], np.nan)
        bnd = np.zeros(len(t), np.bool_); bnd[np.clip(np.searchsorted(t, bct, side="left"), 0, len(t) - 1)] = True
        hi20 = pl.Series(bh).shift(1).rolling_max(20).to_numpy(); lo20 = pl.Series(bl).shift(1).rolling_min(20).to_numpy()
        events = []
        for tf, lvs in LV.items():
            for frm, unt, p, kind, react, jf, jb in lvs:
                if kind not in ("RES", "SUP") or jb is None:
                    continue
                tb = unt  # the breaking TF close
                k = int(np.searchsorted(bct, tb, side="right") - 1)
                if k < 30 or bct[k] < start:
                    continue
                events.append((k, kind == "RES", f"{tf}_{'1.5-3' if react < 3 else '3+'}"))
        for k in range(30, len(bc)):
            if bct[k] >= start and (bc[k] > hi20[k] or bc[k] < lo20[k]):
                events.append((k, bool(bc[k] > hi20[k]), "DON20"))
        busy = {}
        for k, L, kind in sorted(events):
            key = (kind, L)
            if bct[k] < busy.get(key, 0) or not a4[k] > 0:
                continue
            i = np.searchsorted(t, bct[k], side="left")
            if i >= len(t) - 2:
                continue
            a = a4[k]; s = 1 if L else -1; entry = o[i] * (1 + SLIP) if L else o[i] * (1 - SLIP)
            ext = bl[k - 10:k + 1].min() - 0.25 * a if L else bh[k - 10:k + 1].max() + 0.25 * a
            R = min(max((entry - ext) * s, a), 4 * a); stop = entry - s * R
            g, x, fee, _ = manage(h, l, c, o, i, entry, L, stop, R, 0, bnd, ctf, etf, atf, i + 60 * 1440, E.MAKER, E.TAKER + SLIP, entry + s * 3 * R)
            a0 = np.searchsorted(fts, t[i], side="right"); a1_ = np.searchsorted(fts, t[x], side="right")
            net = g - ((E.TAKER + SLIP) + fee + (fcum[a1_] - fcum[a0]) * s) * entry / R
            busy[key] = int(t[x])
            brk.append(dict(sym=sym, kind=kind, long=L, t=int(t[i]), t_exit=int(max(t[x], t[i] + 1)), net=float(net), stop_pct=float(R / entry)))
        print(sym, "levels", {tf: len(v) for tf, v in LV.items()}, flush=True)
    split = US(E.SPLIT); win = lambda df: df.with_columns(window=pl.lit("2026") if E.TAG else pl.when(pl.col("t") < split).then(pl.lit("앞")).otherwise(pl.lit("뒤")))
    T = win(pl.concat(touches).filter((pl.col("t") >= start) & (pl.col("outcome") > 0)))
    T.with_columns(hold=pl.col("outcome") == 1).write_parquet(os.path.join(E.OUT, f"sr_reaction_touch{E.TAG}.parquet"))
    win(pl.DataFrame(brk)).write_parquet(os.path.join(E.OUT, f"sr_reaction_brk{E.TAG}.parquet"))


if __name__ == "__main__":
    main()
