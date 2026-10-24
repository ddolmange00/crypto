"""Portfolio robustness audit (2026-10-22).

This is NOT a new alpha search. It audits the already-selected final candidate
(`exit_overlap_lab` TIDE + overlap alpha=1) on four questions that the return
backtest cannot answer:

1. heat   : cap total open initial risk (sum of per-trade R) as a % of equity.
2. conc   : how much of the result comes from the best few trades / one symbol.
3. cost   : extra round-trip cost stress (5/10/20 bp per side).
4. capacity: trade notional vs trailing 20-day quote volume (1 % participation).

Primary sizing is k=0.6 (the same-k comparison used in the reports). The 50 %
DD frontier is secondary and is labelled as such. 2026 is a stress window, not
an independent selection window.

Usage:
  py -3.12 scripts/research/portfolio_audit.py heat
  py -3.12 scripts/research/portfolio_audit.py conc
  py -3.12 scripts/research/portfolio_audit.py cost
  py -3.12 scripts/research/portfolio_audit.py cap
  py -3.12 scripts/research/portfolio_audit.py all
"""
import os
import sys
import numpy as np
import polars as pl
import duckdb

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import portfolio_eval as PE
import exit_overlap_lab as X
from combo_lab import CAP

US = 1_000_000
K = 0.6
CAPS = (None, 0.03, 0.04, 0.05, 0.06, 0.08, 0.10)
KS = np.round(np.arange(0.2, 4.01, 0.1), 2)
OOS_YEARS = (np.datetime64("2025-03-26") - np.datetime64("2023-02-01")).astype(int) / 365
Y26 = (np.datetime64("2026-10-19") - np.datetime64("2026-05-15")).astype(int) / 365


def final_rows():
    rows, rows26 = PE.base_rows()
    p0, p26 = X.panels("_dvfix")
    t1, t2 = X.tide_rows(rows, rows26, p0, p26)
    B, B26 = X.load_bars("oos"), X.load_bars("2026")
    c1 = X.apply_overlap(t1, X.clusters(t1, B, 48, 0.015), 1.0)
    c2 = X.apply_overlap(t2, X.clusters(t2, B26, 48, 0.015), 1.0)
    return c1, c2


def sim(rows, risk, heat_cap=None, margin_cap=1.0, capture=False, liq_cap=None, e0=US):
    ev = sorted([(r["t"], 1, i) for i, r in enumerate(rows) if r["sl"] in risk] +
                [(r["t_exit"], 0, i) for i, r in enumerate(rows) if r["sl"] in risk])
    eq = peak = 1.0
    mdd = 0.0
    opn = {}
    mg = 0.0
    open_risk = 0.0
    max_heat = 0.0
    cuts = 0
    n = 0
    trades = []
    for _, kind, i in ev:
        r = rows[i]
        if kind == 1:
            w = float(np.clip(1 + 2 * r["z"], 0, 10)) if r["sl"].startswith("A") else 1.0
            wm = r.get("wmul")
            if wm is not None:
                w *= float(wm)
            amt = eq * risk[r["sl"]] * w
            if amt <= 0:
                continue
            n += 1
            if heat_cap is not None:
                free_h = heat_cap * eq - open_risk
                if free_h <= 0:
                    cuts += 1
                    continue
                if amt > free_h:
                    amt = free_h
                    cuts += 1
            m = amt / r["stop_pct"] / CAP[r["sym"]]
            free = margin_cap * eq - mg
            if m > free:
                if free <= 0:
                    cuts += 1
                    continue
                amt *= free / m
                m = free
                cuts += 1
            # Capacity: notional = e0 * amt / stop_pct. Cap it at a fixed
            # fraction of trailing 20-day quote volume.
            if liq_cap is not None and r.get("adv"):
                max_amt = liq_cap * r["adv"] * r["stop_pct"] / e0
                if amt > max_amt:
                    amt = max_amt
                    m = amt / r["stop_pct"] / CAP[r["sym"]]
                    cuts += 1
            opn[i] = (amt, m)
            mg += m
            open_risk += amt
            max_heat = max(max_heat, open_risk / eq)
        elif i in opn:
            amt, m = opn.pop(i)
            mg -= m
            open_risk -= amt
            pnl = amt * r["net"]
            eq0 = eq
            eq = max(1e-9, eq + pnl)
            peak = max(peak, eq)
            mdd = max(mdd, 1 - eq / peak)
            if capture:
                trades.append(dict(idx=i, sym=r["sym"], sl=r["sl"], long=bool(r["long"]),
                                   t=int(r["t"]), t_exit=int(r["t_exit"]), net=float(r["net"]),
                                   amt=float(amt), pnl=float(pnl),
                                   log_gain=float(np.log(eq / eq0)) if eq > 0 else -50.0))
    out = dict(eq=eq, mdd=mdd, max_heat=max_heat, cut=cuts / max(n, 1), n=n)
    if capture:
        out["trades"] = trades
    return out


def pct(x):
    return f"{x * 100:,.1f}%"


def heat_table(c1, c2):
    print("\n## 1. total open-risk cap (same k=0.6, then 50 % DD frontier)\n")
    print("| heat cap | OOS return | OOS DD | max heat | cut | 2026 return | 2026 DD |")
    print("|---|---:|---:|---:|---:|---:|---:|")
    for hc in CAPS:
        a = sim(c1, {x: y * K for x, y in PE.RISK_BASE.items()}, heat_cap=hc)
        b = sim(c2, {x: y * K for x, y in PE.RISK_BASE.items()}, heat_cap=hc)
        label = "none" if hc is None else f"{hc:.0%}"
        print(f"| {label} | {(a['eq']-1)*100:,.0f}% | {a['mdd']*100:.1f}% | {a['max_heat']*100:.1f}% | "
              f"{a['cut']*100:.0f}% | {(b['eq']-1)*100:,.0f}% | {b['mdd']*100:.1f}% |")
    print("\n| heat cap | best k OOS | OOS return | OOS DD | 2026 return | 2026 DD |")
    print("|---|---:|---:|---:|---:|---:|")
    for hc in CAPS:
        best = None
        for k in KS:
            a = sim(c1, {x: y * k for x, y in PE.RISK_BASE.items()}, heat_cap=hc)
            if a["mdd"] <= 0.5 and (best is None or a["eq"] > best[0]):
                best = (a["eq"], k, a["mdd"])
        if best:
            b = sim(c2, {x: y * best[1] for x, y in PE.RISK_BASE.items()}, heat_cap=hc)
            label = "none" if hc is None else f"{hc:.0%}"
            print(f"| {label} | {best[1]:.1f} | {(best[0]-1)*100:,.0f}% | {best[2]*100:.1f}% | "
                  f"{(b['eq']-1)*100:,.0f}% | {b['mdd']*100:.1f}% |")


def conc_table(t1, t2, tr, tr26):
    print("\n## 2. concentration / drop-best\n")
    for name, eq, trades in (("OOS", 1.0, tr), ("2026", 1.0, tr26)):
        pos = sorted([t for t in trades if t["log_gain"] > 0], key=lambda t: t["log_gain"], reverse=True)
        gross = sum(t["log_gain"] for t in pos)
        netlog = sum(t["log_gain"] for t in trades)
        print(f"### {name}: {len(trades)} trades, net log {netlog:.2f}, gross positive {gross:.2f}")
        for n in (1, 5, 10):
            s = sum(t["log_gain"] for t in pos[:n])
            print(f"- top {n}: {s:.2f} log = {s/gross*100:.1f}% of gross positive, "
                  f"{s/netlog*100 if netlog else float('nan'):.1f}% of net")
        by = {}
        for t in trades:
            by.setdefault(t["sym"], []).append(t["log_gain"])
        print("- by symbol: " + ", ".join(f"{s} {sum(v):.2f}" for s, v in sorted(by.items())))
        by = {}
        for t in trades:
            by.setdefault(t["sl"], []).append(t["log_gain"])
        print("- by sleeve: " + ", ".join(f"{s} {sum(v):.2f}" for s, v in sorted(by.items())))
    print("\n| drop best N | OOS return | OOS DD | 2026 return | 2026 DD |")
    print("|---|---:|---:|---:|---:|")
    for n in (0, 1, 5, 10):
        d1 = set(t["idx"] for t in sorted(tr, key=lambda t: t["log_gain"], reverse=True)[:n])
        d2 = set(t["idx"] for t in sorted(tr26, key=lambda t: t["log_gain"], reverse=True)[:n])
        # `tr` indices refer to the already-overlapped c1 row order, which is
        # identical to t1. Recompute cluster allocation on the RAW t1 rows so
        # overlap is applied exactly once.
        a1 = [r for j, r in enumerate(t1) if j not in d1]
        a2 = [r for j, r in enumerate(t2) if j not in d2]
        B, B26 = X.load_bars("oos"), X.load_bars("2026")
        x1 = X.apply_overlap(a1, X.clusters(a1, B, 48, 0.015), 1.0)
        x2 = X.apply_overlap(a2, X.clusters(a2, B26, 48, 0.015), 1.0)
        a = sim(x1, {x: y * K for x, y in PE.RISK_BASE.items()})
        b = sim(x2, {x: y * K for x, y in PE.RISK_BASE.items()})
        print(f"| {n} | {(a['eq']-1)*100:,.0f}% | {a['mdd']*100:.1f}% | {(b['eq']-1)*100:,.0f}% | {b['mdd']*100:.1f}% |")


def cost_table(c1, c2):
    print("\n## 3. extra cost stress (per side; added in R units)\n")
    print("| extra bp/side | OOS return | OOS DD | 2026 return | 2026 DD |")
    print("|---:|---:|---:|---:|---:|")
    for bp in (0, 5, 10, 20):
        def stress(rows):
            return [dict(r, net=r["net"] - 2 * bp / 1e4 / r["stop_pct"]) for r in rows]
        a = sim(stress(c1), {x: y * K for x, y in PE.RISK_BASE.items()})
        b = sim(stress(c2), {x: y * K for x, y in PE.RISK_BASE.items()})
        print(f"| {bp} | {(a['eq']-1)*100:,.0f}% | {a['mdd']*100:.1f}% | "
              f"{(b['eq']-1)*100:,.0f}% | {b['mdd']*100:.1f}% |")


def adv_cache():
    out = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                       "data", "research_v3", "edge_scan", "adv_daily.parquet")
    if os.path.exists(out):
        return pl.read_parquet(out)
    root = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                        "data", "lake", "binance_um")
    con = duckdb.connect()
    frames = []
    for sym in ("BTC", "ETH", "SOL", "XRP"):
        q = f"""
          select '{sym}' sym, cast(date_trunc('day', open_time) as date) d,
                 sum(quote_volume_e8) qv
          from read_parquet('{root}/{sym}/bars_1m/year=202[2-6]/*/*.parquet')
          where open_time >= TIMESTAMP '2022-06-01' and open_time < TIMESTAMP '2026-10-20'
          group by 1, 2 order by 2"""
        frames.append(pl.from_arrow(con.execute(q).arrow()))
    df = pl.concat(frames)
    df.write_parquet(out)
    return df


def attach_adv(rows, adv):
    d = {s: adv.filter(pl.col("sym") == s).sort("d") for s in adv["sym"].unique().to_list()}
    out = []
    for r in rows:
        r = dict(r)
        g = d.get(r["sym"])
        if g is None:
            r["adv"] = None
        else:
            days = g["d"].to_numpy().astype("datetime64[D]")
            qv = g["qv"].to_numpy()
            day = np.datetime64(int(r["t"]), "us").astype("datetime64[D]")
            j = int(np.searchsorted(days, day, side="left")) - 1
            r["adv"] = float(qv[j - 19:j + 1].mean()) if j >= 19 else None
        out.append(r)
    return out


def cap_table(c1, c2):
    print("\n## 4. capacity vs trailing 20-day quote volume\n")
    adv = adv_cache()
    a1, a2 = attach_adv(c1, adv), attach_adv(c2, adv)
    for name, rows in (("OOS", c1), ("2026", c2)):
        tr = sim(rows, {x: y * K for x, y in PE.RISK_BASE.items()}, capture=True)["trades"]
        d = {s: adv.filter(pl.col("sym") == s).sort("d") for s in adv["sym"].unique().to_list()}
        parts = []
        caps = []
        for t in tr:
            g = d.get(t["sym"])
            if g is None:
                continue
            days = g["d"].to_numpy().astype("datetime64[D]")
            qv = g["qv"].to_numpy()
            day = np.datetime64(int(t["t"]), "us").astype("datetime64[D]")
            j = int(np.searchsorted(days, day, side="left")) - 1
            if j < 19:
                continue
            a = float(qv[j - 19:j + 1].mean())
            if a <= 0:
                continue
            notional = US * t["amt"] / rows[t["idx"]]["stop_pct"]
            parts.append(notional / a)
            caps.append(0.01 * a * rows[t["idx"]]["stop_pct"] / t["amt"])
        p = np.array(parts)
        c = np.array(caps)
        print(f"### {name}: {len(p)} priced trades")
        print(f"- participation at $1M start: p50 {np.percentile(p,50)*100:.3f}% | "
              f"p90 {np.percentile(p,90)*100:.2f}% | p99 {np.percentile(p,99)*100:.2f}% | max {p.max()*100:.1f}%")
        print(f"- trades >0.1% ADV: {(p>0.001).mean()*100:.1f}% | >1%: {(p>0.01).mean()*100:.1f}% | >5%: {(p>0.05).mean()*100:.1f}%")
        print(f"- account size at 1 % ADV (min / p10 / median): ${c.min():,.0f} / ${np.percentile(c,10):,.0f} / ${np.percentile(c,50):,.0f}")
        # First date at which a $1M-start book exceeds 1 % of ADV.
        over = [tr[i] for i, x in enumerate(p) if x > 0.01]
        if over:
            print(f"- first >1 % at $1M start: {str(np.datetime64(over[0]['t'], 'us'))[:10]}")

    print("\n### capacity-limited return (k=0.6, no heat cap; not a new signal)\n")
    print("| start equity | participation cap | OOS return | OOS DD | 2026 return | 2026 DD |")
    print("|---:|---:|---:|---:|---:|---:|")
    risk = {x: y * K for x, y in PE.RISK_BASE.items()}
    for e0 in (1_000_000, 10_000_000):
        for lc in (0.001, 0.01):
            a = sim(a1, risk, liq_cap=lc, e0=e0)
            b = sim(a2, risk, liq_cap=lc, e0=e0)
            print(f"| ${e0/1e6:.0f}M | {lc*100:.1f}% ADV | {(a['eq']-1)*100:,.0f}% | {a['mdd']*100:.1f}% | "
                  f"{(b['eq']-1)*100:,.0f}% | {b['mdd']*100:.1f}% |")


def main():
    phase = sys.argv[1] if len(sys.argv) > 1 else "all"
    c1, c2 = final_rows()
    if phase in ("conc", "all"):
        # Raw TIDE rows (before overlap) are needed to recompute the drop-best
        # overlap exactly once; c1/c2 are only used to capture trade PnL.
        rows, rows26 = PE.base_rows()
        p0, p26 = X.panels("_dvfix")
        t1, t2 = X.tide_rows(rows, rows26, p0, p26)
        tr = sim(c1, {x: y * K for x, y in PE.RISK_BASE.items()}, capture=True)["trades"]
        tr26 = sim(c2, {x: y * K for x, y in PE.RISK_BASE.items()}, capture=True)["trades"]
        conc_table(t1, t2, tr, tr26)
    if phase in ("heat", "all"):
        heat_table(c1, c2)
    if phase in ("cost", "all"):
        cost_table(c1, c2)
    if phase in ("cap", "all"):
        cap_table(c1, c2)


if __name__ == "__main__":
    main()
