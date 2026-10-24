"""Zone touch -> read the situation -> long / short / pass (2026-10-24, pre-registered).
대표님: "매물대 터치할 때 진입이 아니라, 터치할 때 상황 보고 판단해서 진입."

zone_signal_study.py tested touch-only entries and fixed two-condition cells. This tests the actual
idea: at every zone touch a model reads ALL context features together (interactions = "상황마다 다른
조합") and picks the best of three trades — fade (bounce), break (follow the break), reclaim (sweep
then reclaim) — or passes. Offline research only; reads the events written by zone_signal_study.py.

Events: data/research_v3/zone_signal/events_<SYM>_4h.parquet (4H-ATR stops, costs ~0.1R; the 1H scale
was cost-dominated). Label per style = net R of the 2R exit (fade_r2 / break_r2 / reclaim_r2).

Features (fixed; side-symmetric — no support/resistance or long/short flag, so the model cannot
memorise "longs won last regime", the v1 meta failure):
  trend_side   side x 4H direction (+1 = approached with the trend at its back ... see below)
  er4h, d1_aligned, climax24, rvol24, vol_slope24, max_rng24, move24 (move INTO the zone, ATR1H),
  oi_chg4h, oi_chg24h, fund_side (side x funding x1e4), the 9 zone-family flags, family count.
Model: one HistGradientBoostingRegressor per style (max_iter 200, learning_rate 0.05,
  max_leaf_nodes 15, min_samples_leaf 200, random_state 0) predicting that style's net R. Fixed.
Decision (fixed): per event take the style with the highest predicted R if it is >= +0.05R, else pass.
Tests:
  T1 core walk-forward  train DISC -> test VAL
  T2 core walk-forward  train DISC+VAL -> test GAP   (GAP events were looked at in the zone study)
  T3 clean              train core all -> test ALT all (DOGE/ADA/AVAX/LINK, never looked at)
  T4 clean              train core all -> test ALT GAP
Success (fixed): T3 taken mean R > 0 with t >= 2 and n >= 100, AND T4 taken mean R > 0 with n >= 30,
AND T3 taken mean beats the best single always-on style on the same test set.

Usage (PowerShell, repo root). Alt events once:
  $env:ZS_SCALE="4h"; $env:ZS_SYMS="DOGE,ADA,AVAX,LINK"; py -3.12 scripts/research/zone_signal_study.py build
  Remove-Item Env:ZS_SYMS
  py -3.12 scripts/research/zone_meta_label.py
"""
import math
import os
import sys

os.environ.setdefault("ZS_SCALE", "4h")

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import zone_signal_study as Z

CORE = ("BTC", "ETH", "SOL", "XRP")
ALT = tuple(os.environ.get("ZM_ALTS", "DOGE,ADA,AVAX,LINK").split(","))
STYLES = ("fade", "break", "reclaim")
TAKE_MIN = 0.05
FAM = ("vp30", "vp90", "vp_shelf", "piv_d1", "piv_4h", "per_d", "per_w", "ema_4h", "ema_d1")
FEATURES = ("trend_side", "er4h", "d1_aligned", "climax24", "rvol24", "vol_slope24", "max_rng24", "move24",
            "oi_chg4h", "oi_chg24h", "fund_side", "fam_count") + FAM


def load(syms, suffix: str | None = None) -> pl.DataFrame:
    suffix = Z.SUFFIX if suffix is None else suffix
    paths = [os.path.join(Z.OUT, f"events_{s}{suffix}.parquet") for s in syms]
    missing = [p for p in paths if not os.path.exists(p)]
    if missing:
        sys.exit(f"missing {missing} — build them first (see this file's docstring)")
    df = Z.add_states(pl.concat([pl.read_parquet(p) for p in paths], how="diagonal_relaxed"))
    s = pl.col("side").cast(pl.Float64)
    return df.with_columns(
        trend_side=s * pl.col("dir4h"),  # +1 = support in an uptrend / resistance in a downtrend
        move24=pl.when(pl.col("side") == 1).then(pl.col("drop24")).otherwise(pl.col("rise24")),
        d1_aligned=pl.col("d1_aligned").cast(pl.Float64),
        fund_side=s * pl.col("funding") * 1e4,
        fam_count=pl.sum_horizontal([pl.col(f).cast(pl.Int8) for f in FAM]).cast(pl.Float64),
        *[pl.col(f).cast(pl.Float64) for f in FAM],
    ).filter((pl.col("window") != "SKIP") & ~((pl.col("t") >= Z.WINDOWS["GAP"][1] - EMBARGO) & (pl.col("t") < Z.WINDOWS["GAP"][1])))


EMBARGO = 12 * Z.DAY  # 48h trigger + 10-day hold: outcomes of events this close to a window end run past it


def embargo(df: pl.DataFrame, end_us: int) -> pl.DataFrame:
    """Drop training events whose outcome can run into the test period (review S2-1)."""
    return df.filter(pl.col("t") < end_us - EMBARGO)


def stats(r: np.ndarray) -> tuple[int, float, float]:
    r = r[np.isfinite(r)]
    n = len(r)
    if n < 2:
        return n, float(r.mean()) if n else math.nan, math.nan
    sd = r.std(ddof=1)
    return n, float(r.mean()), float(r.mean() / (sd / math.sqrt(n))) if sd > 0 else math.nan


def fit(tr: pl.DataFrame) -> dict:
    from sklearn.ensemble import HistGradientBoostingRegressor
    models = {}
    X = tr.select(FEATURES).to_numpy().astype(float)
    for st in STYLES:
        y = tr[f"{st}_r2"].to_numpy().astype(float)
        ok = np.isfinite(y)
        models[st] = HistGradientBoostingRegressor(max_iter=200, learning_rate=0.05, max_leaf_nodes=15,
                                                   min_samples_leaf=200, random_state=0).fit(X[ok], y[ok])
    return models


def score(models: dict, te: pl.DataFrame, label: str) -> dict:
    X = te.select(FEATURES).to_numpy().astype(float)
    pred = np.column_stack([models[st].predict(X) for st in STYLES])
    real = np.column_stack([te[f"{st}_r2"].to_numpy().astype(float) for st in STYLES])
    # S0 fix 2026-10-24: choose at the touch from predictions only. Whether break/reclaim later triggers
    # (or a fade fills) is future information — an untriggered plan is simply no trade.
    best = pred.argmax(axis=1)
    best_pred = pred[np.arange(len(best)), best]
    plan = best_pred >= TAKE_MIN
    chosen = real[np.arange(len(best)), best]
    take = plan & np.isfinite(chosen)
    got = chosen[take]
    n, m, t = stats(got)
    # overlapping trades (holds up to 10 days) share moves: t on 10-day block means
    blk = (te["t"].to_numpy()[take] // (10 * Z.DAY))
    t_day = math.nan
    if n > 2:
        dm = pl.DataFrame({"d": blk, "r": got}).group_by("d").agg(pl.col("r").mean())["r"].to_numpy()
        t_day = stats(dm)[2]
    always = {st: stats(real[:, k])[1] for k, st in enumerate(STYLES)}
    picks = {st: int(((best == k) & take).sum()) for k, st in enumerate(STYLES)}  # triggered trades per style
    sides = te["side"].to_numpy()
    long_mask = ((best == 0) & (sides == 1)) | ((best == 1) & (sides == -1)) | ((best == 2) & (sides == 1))
    nl, ml, _ = stats(real[np.arange(len(best)), best][take & long_mask])
    ns, ms, _ = stats(real[np.arange(len(best)), best][take & ~long_mask])
    print(f"\n{label} | events {te.height}")
    print("  always-on  " + " | ".join(f"{st} {always[st]:+.3f}" for st in STYLES))
    print(f"  model planned {int(plan.sum())}, triggered n={n} ({n / max(te.height, 1):.1%})  mean R {m:+.3f}  t {t:+.2f}  t(10d block) {t_day:+.2f}  picks {picks}")
    print(f"  taken long n={nl} R {ml:+.3f} | taken short n={ns} R {ms:+.3f}")
    return {"n": n, "mean": m, "t": t, "t_day": t_day, "best_always": max(v for v in always.values() if np.isfinite(v))}


def main_holdout() -> None:
    """One-shot final test (pre-registered 2026-10-24 BEFORE building any 2026-05-15..10-19 event):
    the model is FROZEN as specified in this file (features, parameters, take rule unchanged), trained
    on every core+alt event 2022-08..2026-05-15, scored once on all 8 symbols 2026-05-15..10-09, a
    window no zone/meta study has read. Pass = taken mean R > 0, daily-clustered t >= 2, n >= 100,
    beats the best always-on style. Whatever the result, it is reported and not re-run with changes."""
    base = Z.SUFFIX.replace("_hold", "")
    train = pl.concat([load(CORE, base), load(ALT, base)], how="diagonal_relaxed")
    test = pl.concat([load(CORE, base + "_hold"), load(ALT, base + "_hold")], how="diagonal_relaxed")
    test = test.filter(pl.col("window") == "HOLD")
    train = embargo(train, Z.WINDOWS["GAP"][1])
    print(f"HOLDOUT | train {train.height} events (2022-08..2026-05) | test {test.height} events (2026-05-15..10-09)")
    r = score(fit(train), test, "HOLD all 8 symbols (frozen model, one shot)")
    for grp, syms in (("core", CORE), ("alt", ALT)):
        score(fit(train), test.filter(pl.col("sym").is_in(list(syms))), f"HOLD {grp} only")
    ok = r["mean"] > 0 and r["t_day"] >= 2 and r["n"] >= 100 and r["mean"] > r["best_always"]
    print("\nPRE-REGISTERED HOLDOUT VERDICT:", "EDGE CONFIRMED on untouched 2026 data" if ok else "edge NOT confirmed on untouched 2026 data")


def main() -> None:
    if os.environ.get("ZM_HOLDOUT") == "1":
        main_holdout()
        return
    core, alt = load(CORE), load(ALT)
    print(f"SCALE={Z.SCALE} | core {core.height} events | alt {alt.height} events")
    w = pl.col("window")
    d_end, v_end = Z.WINDOWS["DISC"][1], Z.WINDOWS["VAL"][1]
    score(fit(embargo(core.filter(w == "DISC"), d_end)), core.filter(w == "VAL"), "T1 core DISC -> VAL")
    score(fit(embargo(core.filter(w.is_in(["DISC", "VAL"])), v_end)), core.filter(w == "GAP"), "T2 core DISC+VAL -> GAP (GAP seen before)")
    m_all = fit(core)
    t3 = score(m_all, alt, "T3 core all -> ALT all (clean)")
    t4 = score(m_all, alt.filter(w == "GAP"), "T4 core all -> ALT GAP (clean)")
    ok = (t3["mean"] > 0 and t3["t"] >= 2 and t3["n"] >= 100 and t3["mean"] > t3["best_always"]
          and t4["mean"] > 0 and t4["n"] >= 30)
    print("\nPRE-REGISTERED VERDICT (v1 rule, T3/T4):", "HAS an edge on unseen symbols" if ok else "NO edge on unseen symbols")
    # v2 rule (2026-10-24, fixed after the v1 pass and before any v2 run): T3/T4 train on core data from
    # the SAME calendar period as the alt test, and crypto moves together, so regime information can
    # leak across symbols. The decisive tests are forward in time AND on new symbols:
    t5 = score(fit(embargo(core.filter(w == "DISC"), d_end)), alt.filter(w.is_in(["VAL", "GAP"])), "T5 core DISC -> ALT VAL+GAP (forward + new symbols)")
    t6 = score(fit(embargo(core.filter(w.is_in(["DISC", "VAL"])), v_end)), alt.filter(w == "GAP"), "T6 core DISC+VAL -> ALT GAP (forward + new symbols)")
    ok2 = all(x["mean"] > 0 and x["n"] >= 100 and x["t_day"] >= 2 and x["mean"] > x["best_always"] for x in (t5, t6))
    print("\nPRE-REGISTERED VERDICT v2 (T5 & T6: mean > 0, 10-day-block t >= 2, n >= 100, beats best always-on):",
          "EDGE survives forward + new symbols" if ok2 else "edge does NOT survive forward + new symbols")


if __name__ == "__main__":
    main()
