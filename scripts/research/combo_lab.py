"""Portfolio combination lab (2026-10-22): every sleeve researched so far as reusable loaders + one evaluator, so each new
idea is judged the same way. Windows: walk-forward OOS 2023-02-01..2025-03-26 (A's own refits; other sleeves are
research-window rules) and the 2026 window. Evaluator = portfolio.sim (realized equity, isolated margin BTC 20× / alts
10×): raw return / drawdown / peak margin, the 2026 result, and the best return with drawdown ≤ 50 % and margin ≤ 1×
when all risks are scaled together (k ∈ 0.2..3.0). Compounded results move ±20 % with a few trades — compare at that
resolution."""
import os, sys
import numpy as np, polars as pl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
from portfolio import sim
from sig_portfolio import sig_rows, STRONG

US = lambda d: int(np.datetime64(d, "us").astype(np.int64))
LO, HI = US("2023-02-01"), US("2025-03-26")
YEARS = (np.datetime64("2025-03-26") - np.datetime64("2023-02-01")).astype(int) / 365
H1_CELLS = [("깃발", "롱", "STRUCT", "tp3"), ("골든데드크로스", "롱", "ATR2", "tp3"), ("90일신고가", "롱", "STRUCT", "추적")]


def _win(df, tag, tcol="t"):
    return df if tag else df.filter((pl.col(tcol) >= LO) & (pl.col(tcol) < HI))


def sleeves(tag=""):
    """A (tagged with its signal kind) and the other sleeves.py rows."""
    S = _win(pl.read_parquet(os.path.join(E.OUT, f"sleeves{tag}.parquet")), tag)
    A = pl.read_parquet(os.path.join(E.OUT, "final_2026_trades.parquet" if tag else "score_wf_oos.parquet")).select(["sym", "t", "signal"])
    return S.join(A, on=["sym", "t"], how="left")


def a_rows(tag="", drop=()):
    S = sleeves(tag)
    return S.filter((pl.col("sl") != "A_TP3") | ~pl.col("signal").fill_null("").is_in(list(drop))).drop("signal").to_dicts()


def strong(tag=""):
    return sig_rows("signal_mgmt.parquet", LO, HI, STRONG, True) if not tag else sig_rows(f"signal_mgmt{tag}.parquet", ids=STRONG, per_signal=True)


def h1(tag=""):
    d = pl.read_parquet(os.path.join(E.OUT, f"pattern_lab_1H{tag}.parquet")); out = []
    for pat, dr, st, ex in H1_CELLS:
        g = _win(d.filter((pl.col("pattern") == pat) & (pl.col("dir") == dr) & (pl.col("stop") == st) & (pl.col("exit") == ex)), tag)
        out += [dict(sl="H1SIG", sym=r["sym"], t=r["t"], t_exit=max(r["t_exit"], r["t"] + 1), net=r["net"], z=0.0, stop_pct=r["stop_pct"], long=True) for r in g.to_dicts()]
    return out


def rbrk(tag="", kinds=("4H_3+", "1D_3+", "1D_1.5-3")):
    d = _win(pl.read_parquet(os.path.join(E.OUT, f"sr_reaction_brk{tag}.parquet")).filter(pl.col("long") & pl.col("kind").is_in(list(kinds))), tag)
    return [dict(sl="RBRK", sym=r["sym"], t=r["t"], t_exit=r["t_exit"], net=r["net"], z=0.0, stop_pct=r["stop_pct"], long=True) for r in d.to_dicts()]


def evaluate(name, rows, rows26, risk, dd_cap=0.5):
    e, m, pm, pn = sim(rows, risk); e2, m2, pm2, _ = sim(rows26, risk); best = None
    for k in np.round(np.arange(0.2, 3.01, 0.1), 2):
        ek, mk, pmk, _ = sim(rows, {a: b * k for a, b in risk.items()})
        if mk <= dd_cap and pmk <= 1.0 and (best is None or ek > best[0]):
            best = (ek, k)
    return dict(조합=name, 수익=(e - 1) * 100, 연=(e ** (1 / YEARS) - 1) * 100, 낙폭=m * 100, 증거금=pm, y2026=(e2 - 1) * 100, 낙폭2026=m2 * 100,
                낙폭50수익=(best[0] - 1) * 100 if best else None, 배율=best[1] if best else None)


BASE_RISK = {"A_TP3": 0.01, "SIG_CLEAR": 0.02, "SIG_REST": 0.01, "H1SIG": 0.005}


def show(res):
    pl.Config.set_tbl_rows(40); pl.Config.set_tbl_width_chars(240); pl.Config.set_fmt_str_lengths(70); pl.Config.set_float_precision(1)
    print(pl.DataFrame(res).sort("낙폭50수익", descending=True, nulls_last=True))


CAP = {"BTC": 20.0, "ETH": 10.0, "SOL": 10.0, "XRP": 10.0, "BNB": 10.0}


def sim_capped(rows, risk, margin_cap=1.0, policy="fit"):
    """Like portfolio.sim, but isolated margin is enforced at entry: a new position is cut to the free margin
    (policy "fit") or skipped when it does not fit ("skip"). Returns (equity, max drawdown, peak margin, cut share)."""
    ev = sorted([(r["t"], 1, i) for i, r in enumerate(rows) if r["sl"] in risk] + [(r["t_exit"], 0, i) for i, r in enumerate(rows) if r["sl"] in risk])
    eq = peak = 1.0; mdd = 0.0; opn = {}; mg = 0.0; pk = 0.0; cut = 0; n = 0
    for _, k, i in ev:
        r = rows[i]
        if k == 1:
            w = float(np.clip(1 + 2 * r["z"], 0, 10)) if r["sl"].startswith("A") else 1.0
            amt = eq * risk[r["sl"]] * w
            if amt <= 0:
                continue
            m = amt / r["stop_pct"] / CAP[r["sym"]]; free = margin_cap * eq - mg; n += 1
            if m > free:
                cut += 1
                if policy == "skip" or free <= 0:
                    continue
                amt *= free / m; m = free
            opn[i] = (amt, m); mg += m; pk = max(pk, mg / eq)
        elif i in opn:
            amt, m = opn.pop(i); mg -= m
            eq = max(1e-9, eq + amt * r["net"]); peak = max(peak, eq); mdd = max(mdd, 1 - eq / peak)
    return eq, mdd, pk, cut / max(n, 1)


def frontier(rows, rows26, risk, caps=(0.5,), policy="fit", ks=None):
    out = []
    ks = ks if ks is not None else np.round(np.arange(0.2, 6.01, 0.2), 2)
    for cap in caps:
        best = None
        for k in ks:
            e, m, pm, cs = sim_capped(rows, {a: b * k for a, b in risk.items()}, policy=policy)
            if m <= cap and (best is None or e > best[0]):
                best = (e, k, m, pm, cs)
        if best:
            e2, m2, _, cs2 = sim_capped(rows26, {a: b * best[1] for a, b in risk.items()}, policy=policy)
            out.append(dict(낙폭상한=cap, 배율=best[1], 수익=(best[0] - 1) * 100, 낙폭=best[2] * 100, 깎인비율=best[4] * 100, y2026=(e2 - 1) * 100, 낙폭2026=m2 * 100, 깎인2026=cs2 * 100))
    return out


def shu(tag=""):
    from dd_analysis import btc_daily_trend
    ct, tr = btc_daily_trend()
    reg = lambda t: (lambda j: tr[j] if j >= 0 else 0)(np.searchsorted(ct, t, side="right") - 1)
    d = pl.read_parquet(os.path.join(E.OUT, f"signal_mgmt{tag}.parquet")).filter(pl.col("id").is_in(["쌍바닥쌍봉|4H|숏", "OI동반돌파|4H|숏", "PIS_SHORT"]) & (pl.col("stop") == "ATR2") & (pl.col("mode") == "TP3"))
    if not tag:
        d = d.filter((pl.col("t_in") >= LO) & (pl.col("t_in") < HI))
    out, busy = [], {}
    for r in d.sort("t_in").to_dicts():
        if reg(r["t_in"]) != 1 or r["t_in"] < busy.get((r["sym"], r["id"]), 0):
            continue
        busy[(r["sym"], r["id"])] = r["t_exit"]
        out.append(dict(sl="SHU", sym=r["sym"], t=r["t_in"], t_exit=max(r["t_exit"], r["t_in"] + 1), net=r["first"], z=0.0, stop_pct=r["stop_pct"], long=False))
    return out


BEST_RISK = {"A_TP3": 0.01, "SIG_CLEAR": 0.02, "SIG_REST": 0.01, "H1SIG": 0.005, "SHU": 0.01}


def best_rows(tag=""):
    return a_rows(tag) + strong(tag) + h1(tag) + shu(tag)
