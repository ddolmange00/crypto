"""Meta-labeling of the desk signals (2026-10-24, pre-registered): the signal says the direction, a
small model reading the context says take or skip. Offline research only.

Why: on the untouched gap (signal_gap_check.py, 2025-04..2026-05) the 6 strong LONG signals pooled
-0.055R (n 153) while the 3 SHORT signals pooled +0.21R (n 130) — the same signals' edge depends on
the market state. That is what a context layer should learn, *if* it can be learned without peeking.

Data (already on disk from 10-21/10-22): data/research_v3/edge_scan/signal_mgmt.parquet (windows 앞 /
뒤) and signal_mgmt_gap.parquet (gap). Same 9 ids as the gap file, catalog stop rule (cross = ATR2,
others = BASE), 3R exit, label = first-leg net R > 0. The 2026 file is NOT read.

Context features (fixed before running; all point-in-time at the signal bar close `t`):
  btc_trend   direction x sign(BTC D1 close - EMA50 D1)         market regime
  sym_trend   direction x sign(symbol D1 close - EMA50 D1)
  er4h        symbol 4H efficiency ratio (20)                    trend cleanliness
  vol_rank    symbol 4H ATR/close rank within its prior 180 days  volatility regime
  fund_side   direction x last funding rate (x1e4)               crowding on our side
  oi_chg24h   symbol OI change over 24h                          positioning flow
  stretch     signal_mgmt `stretch` (distance from EMA50 in ATR, direction-aware)
  room        signal_mgmt `room` (ATR to the nearest opposing pivot, capped at 10)
  is_short    1 for short signals
Model: L2 logistic regression (C=1.0) on standardized features (train-set scaler). Fixed, no tuning.
Folds (walk-forward): F1 train 앞 -> test 뒤 · F2 train 앞+뒤 -> test GAP.
Take rule (fixed): take a test trade when its predicted win probability >= the training win rate.
Success (fixed): in BOTH folds, taken mean R > all-trades mean R and taken mean R > 0, taken n >= 30.
Anything else = the context layer does not (yet) add value on these signals.

v1 result (대표님 PC 10-24): FAILED. 앞->뒤 taken +0.463 vs all +0.338 (helped); 앞+뒤->GAP taken -0.004 vs
all +0.067 (hurt). Cause: `is_short` got the largest weight (-0.82 / -0.56) — shorts lost in 앞/뒤, so
the model learned "prefer longs" and took 130 longs / 12 shorts in a GAP where longs lost (-0.097) and
shorts won (+0.998). A side-history feature memorises the last regime. Stable across folds:
fund_side -0.42/-0.63 (crowding on our side -> lose), oi_chg24h -0.22/-0.26, btc_trend -0.31/-0.30,
er4h +0.29/+0.15. GAP is now spent for these 9 signals (and 2026 was used to pick them).

v2 (META_MODE=alt, pre-registered 2026-10-24 before any alt result): clean test = OTHER SYMBOLS.
  * features: v1 minus `is_short` (no side memory) — 8 side-symmetric context features.
  * train: core BTC/ETH/SOL/XRP, all windows (앞+뒤+GAP).
  * test:  research alts (data/research_v3/alt_lake, default DOGE/ADA/AVAX/LINK) never used to pick
           the signals — files signal_mgmt_alt.parquet (2022-08..2025-03) and signal_mgmt_altgap.parquet
           (2025-04..2026-05), produced by signal_mgmt.py (commands below).
  * success: on the alt test, taken mean R > all mean R and > 0 with taken n >= 30, AND the same holds
             inside the alt GAP window alone. Baseline (all alt trades) is printed first: if the 9
             signals themselves are negative on alts, that is reported as the primary finding.

Usage: py -3.12 scripts/research/signal_meta_label.py                    (v1, reproduces the 10-24 run)
       PowerShell, v2 (once, if the alt lake is missing: py -3.12 scripts/research/fetch_alt_lake.py):
         $env:EDGE_SYMS="DOGE,ADA,AVAX,LINK"; $env:EDGE_TAG="_alt"; $env:MGMT_TP3_ONLY="1"
         py -3.12 scripts/research/signal_mgmt.py
         $env:EDGE_START="2025-04-01"; $env:EDGE_END="2026-05-15"; $env:EDGE_TAG="_altgap"
         py -3.12 scripts/research/signal_mgmt.py
         Remove-Item Env:EDGE_SYMS,Env:EDGE_TAG,Env:EDGE_START,Env:EDGE_END,Env:MGMT_TP3_ONLY
         $env:META_MODE="alt"; py -3.12 scripts/research/signal_meta_label.py
"""
import functools
import math
import os
import sys

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import zone_signal_study as Z  # sets EDGE_START/END for the 1m loader, reuses context loaders
import edge_scan as E

IDS_FILE = os.path.join(E.OUT, "signal_mgmt_gap.parquet")
MAIN_FILE = os.path.join(E.OUT, "signal_mgmt.parquet")
FEATURES = ("btc_trend", "sym_trend", "er4h", "vol_rank", "fund_side", "oi_chg24h", "stretch", "room", "is_short")
FEATURES_V2 = tuple(f for f in FEATURES if f != "is_short")
MODE = os.environ.get("META_MODE", "v1")
ALT_FILES = ("signal_mgmt_alt.parquet", "signal_mgmt_altgap.parquet")
US = lambda d: int(np.datetime64(d, "us").astype(np.int64))
DAY = Z.DAY


def load_trades() -> pl.DataFrame:
    gap = pl.read_parquet(IDS_FILE).with_columns(window=pl.lit("GAP"))
    ids = gap["id"].unique().to_list()
    main = pl.read_parquet(MAIN_FILE).filter(pl.col("id").is_in(ids) & pl.col("window").is_in(["앞", "뒤"]))
    return filter_rule(pl.concat([main, gap], how="diagonal_relaxed"))


def load_alt_trades(ids: list[str]) -> pl.DataFrame:
    """Alt-symbol trades of the same ids; windows re-labelled from `t` (the tagged runs label "2026")."""
    paths = [os.path.join(E.OUT, f) for f in ALT_FILES]
    missing = [p for p in paths if not os.path.exists(p)]
    if missing:
        sys.exit(f"missing {missing} — run the signal_mgmt.py commands in this file's docstring first")
    df = pl.concat([pl.read_parquet(p) for p in paths], how="diagonal_relaxed").filter(pl.col("id").is_in(ids))
    df = df.with_columns(window=pl.when(pl.col("t") < US("2024-01-01")).then(pl.lit("앞"))
                         .when(pl.col("t") < US("2025-03-26")).then(pl.lit("뒤"))
                         .when(pl.col("t") >= US("2025-04-01")).then(pl.lit("GAP")).otherwise(pl.lit("SKIP")))
    return filter_rule(df.filter(pl.col("window") != "SKIP").unique(["sym", "id", "t", "stop", "mode"]))


def filter_rule(df: pl.DataFrame) -> pl.DataFrame:
    stop_ok = pl.when(pl.col("id").str.contains("골든데드크로스")).then(pl.col("stop") == "ATR2").otherwise(pl.col("stop") == "BASE")
    return df.filter(stop_ok & (pl.col("mode") == "TP3")).sort("t")


@functools.lru_cache(maxsize=None)
def load_1m(sym: str) -> pl.DataFrame:
    return E.load_1m(sym)


def d1_trend(sym: str) -> tuple[np.ndarray, np.ndarray]:
    m1 = load_1m(sym)
    d1 = E.resample(m1, 1440)
    c = d1["c"].to_numpy()
    return d1["close_t"].to_numpy(), np.sign(c - E.ema(c, 50))


def sym_context(sym: str, ts: np.ndarray) -> dict[str, np.ndarray]:
    m1 = load_1m(sym)
    h4, d1 = E.resample(m1, 240), E.resample(m1, 1440)
    c4, cd = h4["c"].to_numpy(), d1["c"].to_numpy()
    ct4, ctd = h4["close_t"].to_numpy(), d1["close_t"].to_numpy()
    natr = E.wilder_atr(h4) / c4
    rank = pl.Series(natr).rolling_map(lambda s: float((s[:-1] < s[-1]).mean()), window_size=180 * 6, min_samples=60 * 6).to_numpy()
    oi_a, oi_v = Z.load_series(sym, "open_interest_hist_1m", "sum_open_interest_e8", "open_time")
    fu_a, fu_v = Z.load_series(sym, "funding_1m", "funding_rate_e8", "funding_time")
    oi_now, oi_24 = Z.asof_avail(oi_a, oi_v, ts), Z.asof_avail(oi_a, oi_v, ts - DAY)
    with np.errstate(divide="ignore", invalid="ignore"):
        oi_chg = np.where(oi_24 > 0, oi_now / oi_24 - 1.0, np.nan)
    return {"sym_d1": E.asof(ts, ctd, np.sign(cd - E.ema(cd, 50))), "er4h": E.asof(ts, ct4, Z.er(c4, 20)),
            "vol_rank": E.asof(ts, ct4, rank), "funding": Z.asof_avail(fu_a, fu_v, ts), "oi_chg24h": oi_chg}


def add_features(df: pl.DataFrame) -> pl.DataFrame:
    btc_t, btc_s = d1_trend("BTC")
    parts = []
    for (sym,), g in df.group_by(["sym"], maintain_order=True):
        ts = g["t"].to_numpy().astype(np.int64)
        ctx = sym_context(sym, ts)
        direction = np.where(g["long"].to_numpy(), 1.0, -1.0)
        parts.append(g.with_columns(
            btc_trend=pl.Series(direction * E.asof(ts, btc_t, btc_s)),
            sym_trend=pl.Series(direction * ctx["sym_d1"]),
            er4h=pl.Series(ctx["er4h"]), vol_rank=pl.Series(ctx["vol_rank"]),
            fund_side=pl.Series(direction * ctx["funding"] * 1e4), oi_chg24h=pl.Series(ctx["oi_chg24h"]),
            room=pl.col("room").clip(upper_bound=10.0), is_short=(~pl.col("long")).cast(pl.Float64)))
        print(sym, g.height, "trades", flush=True)
    return pl.concat(parts).sort("t")


def stats(r: np.ndarray) -> tuple[int, float, float]:
    r = r[np.isfinite(r)]
    n = len(r)
    if n < 2:
        return n, float(r.mean()) if n else math.nan, math.nan
    sd = r.std(ddof=1)
    return n, float(r.mean()), float(r.mean() / (sd / math.sqrt(n))) if sd > 0 else math.nan


def run_fold(df: pl.DataFrame, train_w: list[str], test_w: str) -> dict:
    out = fit_and_score(df.filter(pl.col("window").is_in(train_w)), df.filter(pl.col("window") == test_w), FEATURES)
    return {"fold": f"{'+'.join(train_w)} -> {test_w}"} | out


def fit_and_score(tr: pl.DataFrame, te: pl.DataFrame, features: tuple[str, ...]) -> dict:
    from sklearn.linear_model import LogisticRegression
    from sklearn.preprocessing import StandardScaler
    Xtr, Xte = tr.select(features).to_numpy().astype(float), te.select(features).to_numpy().astype(float)
    med = np.nanmedian(Xtr, axis=0)  # train-set imputation for missing OI / funding
    Xtr, Xte = np.where(np.isnan(Xtr), med, Xtr), np.where(np.isnan(Xte), med, Xte)
    ytr = (tr["first"].to_numpy() > 0).astype(int)
    sc = StandardScaler().fit(Xtr)
    model = LogisticRegression(C=1.0, max_iter=1000).fit(sc.transform(Xtr), ytr)
    p = model.predict_proba(sc.transform(Xte))[:, 1]
    take = p >= ytr.mean()
    r = te["first"].to_numpy().astype(float)
    out = {"train_n": len(ytr), "train_win": float(ytr.mean())}
    for name, mask in (("all", np.ones(len(r), bool)), ("taken", take), ("skipped", ~take)):
        n, m, t = stats(r[mask])
        out |= {f"{name}_n": n, f"{name}_r": m, f"{name}_t": t}
    for side, sm in (("long", te["long"].to_numpy()), ("short", ~te["long"].to_numpy())):
        n, m, _ = stats(r[take & sm])
        out |= {f"taken_{side}_n": n, f"taken_{side}_r": m}
    coef = {k: float(v) for k, v in zip(features, model.coef_[0].round(3))}
    return out | {"coef": coef, "take": take}


def print_fold(f: dict) -> None:
    coef = f.pop("coef")
    f.pop("take", None)
    print("\n" + f["fold"], "| train", f["train_n"], f"win {f['train_win']:.1%}")
    for k in ("all", "taken", "skipped"):
        print(f"  {k:8s} n={f[k + '_n']:4d}  mean R {f[k + '_r']:+.3f}  t {f[k + '_t']:+.2f}")
    print(f"  taken long n={f['taken_long_n']} R {f['taken_long_r']:+.3f} | taken short n={f['taken_short_n']} R {f['taken_short_r']:+.3f}")
    print("  coef (standardized, + = more likely win):", coef)


def main_alt() -> None:
    core = load_trades()
    ids = core["id"].unique().to_list()
    alt = load_alt_trades(ids)
    tr, te = add_features(core), add_features(alt)
    print(f"train core {tr.height} | test alt {te.height} by window", dict(te.group_by("window").len().iter_rows()))
    print("\n== baseline: the 9 signals on alts (all trades) ==")
    for w in ("앞", "뒤", "GAP"):
        for side, sm in (("long", pl.col("long")), ("short", ~pl.col("long"))):
            n, m, t = stats(te.filter((pl.col("window") == w) & sm)["first"].to_numpy().astype(float))
            print(f"  {w:3s} {side:5s} n={n:4d} mean R {m:+.3f} t {t:+.2f}")
    f_all = {"fold": "core(all) -> alt(all)"} | fit_and_score(tr, te, FEATURES_V2)
    te_gap = te.filter(pl.col("window") == "GAP")
    f_gap = {"fold": "core(all) -> alt(GAP only)"} | fit_and_score(tr, te_gap, FEATURES_V2)
    folds = [f_all, f_gap]
    for f in folds:
        print_fold(dict(f))
    ok = all(f["taken_r"] > f["all_r"] and f["taken_r"] > 0 and f["taken_n"] >= 30 for f in folds)
    print("\nPRE-REGISTERED VERDICT (v2, alt symbols):", "context layer ADDS value" if ok else "context layer does NOT add value")


def main() -> None:
    if MODE == "alt":
        main_alt()
        return
    df = add_features(load_trades())
    print(f"trades {df.height} | by window", dict(df.group_by("window").len().iter_rows()))
    print("missing OI", f"{df['oi_chg24h'].is_null().mean() + df['oi_chg24h'].is_nan().mean():.1%}")
    folds = [run_fold(df, ["앞"], "뒤"), run_fold(df, ["앞", "뒤"], "GAP")]
    for f in folds:
        print_fold(dict(f))
    ok = all(f["taken_r"] > f["all_r"] and f["taken_r"] > 0 and f["taken_n"] >= 30 for f in folds)
    print("\nPRE-REGISTERED VERDICT:", "context layer ADDS value" if ok else "context layer does NOT add value (yet)")
    out = os.path.join(E.ROOT, "data", "research_v3", "zone_signal")
    os.makedirs(out, exist_ok=True)
    df.write_parquet(os.path.join(out, "signal_meta_features.parquet"))


if __name__ == "__main__":
    main()
