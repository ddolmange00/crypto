"""Exhaustion rules on the walk-forward A track (2026-10-21, after exhaust_scan: the EX composite ranks base
trades monotonically in both windows, while adding the raw features to the ridge diluted it).
Pre-registered, all point-in-time per quarter (EX z-stats and tercile cuts from the trades closed before
the quarter start, as score_wf):
  sizing  — base weight w0 = clip(1 + 2z, 0, 10) (the confirmed aggressive A) and D clip(1 + z, 0, 3);
            EX rules: none · SKIP (top EX tercile → 0) · HALF (top → ×0.5) · TILT (top ×0.5, bottom ×1.5).
  early   — failed-breakout exit for DON20/VOLBRK: a 4H close back inside within 3 bars (fade_scan's
            definition) exits at the next 1m open (taker + slippage) if the 2·ATR stop / 3R target did not
            come first; variants: always · only when the breakout was in the top EX tercile.
Compounded at 1 % / 2 % / 3 % risk per unit weight over the OOS track 2023-02-01..2025-03-26."""
import os, sys
import numpy as np, polars as pl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
from score_model import one_per_symbol, compound
from score_wf import QUARTERS, us

SLIP = 0.0005
COST = E.TAKER + SLIP
COMP = (("trend_age", 1), ("n_brk60", 1), ("stretch", 1), ("d1_stretch", 1), ("move30", 1), ("fund7", 1), ("room90", -1))


def ex_value(r, stats):
    z = 0.0
    for f, sg in COMP:
        mu, sd = stats[f]; x = r.get(f)
        x = mu if x is None or x != x else x
        z += sg * (x - mu) / sd
    return z / len(COMP) + float(bool(r.get("rsi_div"))) + 2 * (r.get("wick") or 0.0)


def early_exits(rows):
    """{(sym, t, signal): early-exit net R} for DON20 / VOLBRK breakouts that failed within 3 bars."""
    out = {}
    for sym in E.SYMBOLS:
        sel = [r for r in rows if r["sym"] == sym and r["signal"] in ("DON20", "VOLBRK")]
        if not sel:
            continue
        m1 = E.load_1m(sym); t, o, h, l = (m1[x].to_numpy() for x in ("t", "o", "h", "l"))
        b = E.resample(m1, 240); bo, bh, bl, bc, bct = (b[x].to_numpy() for x in ("o", "h", "l", "c", "close_t")); atr = E.wilder_atr(b)
        hi = pl.Series(bh).shift(1).rolling_max(20).to_numpy(); lo = pl.Series(bl).shift(1).rolling_min(20).to_numpy()
        for r in sel:
            k = int(np.searchsorted(bct, r["t"], side="right") - 1)
            if bct[k] != r["t"] or not atr[k] > 0:
                continue
            L = r["long"]; lvl = (hi[k] if L else lo[k]) if r["signal"] == "DON20" else bo[k]
            fk = next((q for q in range(k + 1, min(k + 4, len(bc))) if ((bc[q] < lvl) if L else (bc[q] > lvl))), None)
            if fk is None:
                continue
            i = np.searchsorted(t, r["t"], side="left"); x = np.searchsorted(t, bct[fk], side="left")
            if x >= len(t):
                continue
            entry = o[i] * (1 + SLIP) if L else o[i] * (1 - SLIP); R = 2 * atr[k]
            stop = entry - R if L else entry + R; tgt = entry + 3 * R if L else entry - 3 * R
            seg_l, seg_h = l[i:x], h[i:x]
            if ((seg_l <= stop).any() or (seg_h >= tgt).any()) if L else ((seg_h >= stop).any() or (seg_l <= tgt).any()):
                continue  # the original trade ended first
            px = o[x] * (1 - SLIP) if L else o[x] * (1 + SLIP)
            out[(sym, r["t"], r["signal"])] = float(((px - entry) if L else (entry - px)) / R - 2 * COST * entry / R)
    return out


def main():
    allr = one_per_symbol(pl.read_parquet(os.path.join(E.OUT, "feature_scan.parquet")).to_dicts())
    oos = pl.read_parquet(os.path.join(E.OUT, "score_wf_oos.parquet")).to_dicts()
    te = np.array([r["t_exit"] for r in allr])
    for q0 in QUARTERS[:-1]:
        tr = [allr[i] for i in np.nonzero(te < us(q0))[0]]
        stats = {}
        for f, _ in COMP:
            x = np.array([r[f] for r in tr if r.get(f) is not None and r[f] == r[f]], float)
            stats[f] = (x.mean(), x.std() or 1.0)
        ex_tr = np.array([ex_value(r, stats) for r in tr]); c1, c2 = np.quantile(ex_tr, [1 / 3, 2 / 3])
        for r in oos:
            if r["q"] == q0:
                r["EX"] = ex_value(r, stats); r["ex_tier"] = 0 if r["EX"] <= c1 else (1 if r["EX"] <= c2 else 2)
    ee = early_exits(oos)
    d = pl.DataFrame(oos)
    pl.Config.set_tbl_rows(40); pl.Config.set_float_precision(3)
    print("OOS 끝물 3분위별 (분기별 과거 기준):")
    print(d.with_columns(half=pl.col("t") < us("2024-03-01")).group_by(["ex_tier", "half"]).agg(
        n=pl.len(), win=(pl.col("net") > 0).mean(), e=pl.col("net").mean()).sort(["ex_tier", "half"]))
    fails = [(r, ee[(r["sym"], r["t"], r["signal"])]) for r in oos if (r["sym"], r["t"], r["signal"]) in ee]
    print(f"실패 돌파 {len(fails)}건: 원래 결과 평균 {np.mean([r['net'] for r, _ in fails]):+.3f}R → 조기 청산 평균 {np.mean([v for _, v in fails]):+.3f}R")
    for tier in (0, 1, 2):
        s = [(r["net"], v) for r, v in fails if r["ex_tier"] == tier]
        if s:
            print(f"  끝물 {tier}: n={len(s)} 원래 {np.mean([a for a, _ in s]):+.3f}R → 조기 {np.mean([b for _, b in s]):+.3f}R")
    years = (np.datetime64("2025-03-26") - np.datetime64("2023-02-01")).astype(int) / 365
    bases = {"공격 1+2z(0~10)": lambda r: float(np.clip(1 + 2 * r["z"], 0, 10)), "D 1+z(0~3)": lambda r: float(np.clip(1 + r["z"], 0, 3))}
    exr = {"없음": lambda r: 1.0, "끝물 건너뜀": lambda r: 0.0 if r["ex_tier"] == 2 else 1.0,
           "끝물 절반": lambda r: 0.5 if r["ex_tier"] == 2 else 1.0, "끝물 절반·초입 1.5배": lambda r: (1.5, 1.0, 0.5)[r["ex_tier"]]}
    early = {"조기청산 없음": lambda r: r["net"],
             "실패 시 조기청산": lambda r: ee.get((r["sym"], r["t"], r["signal"]), r["net"]),
             "끝물 실패만 조기청산": lambda r: ee.get((r["sym"], r["t"], r["signal"]), r["net"]) if r["ex_tier"] == 2 else r["net"]}
    for bn, bf in bases.items():
        for en, ef in exr.items():
            for xn, xf in early.items():
                rr = [dict(r, w=bf(r) * ef(r), net=xf(r)) for r in oos]
                line = []
                for risk in (0.01, 0.02, 0.03):
                    eq, mdd = compound(rr, risk)
                    line.append(f"{risk:.0%} {(eq - 1) * 100:7.0f}% (연 {eq ** (1 / years) - 1:+.0%}, 낙폭 {mdd:.0%})")
                print(f"{bn:14s} | {en:16s} | {xn:14s} | " + " | ".join(line))


if __name__ == "__main__":
    main()
