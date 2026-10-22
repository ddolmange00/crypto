"""Portfolio search over sleeves.py (2026-10-21). Window: the A walk-forward OOS track 2023-02-01..2025-03-26
(every sleeve restricted to it), then the 2026 window with the chosen weights unchanged.
Pre-registered grid: A_TP3 risk ∈ {1, 1.5, 2} % × clip(1 + 2z, 0, 10) · pistol ∈ {none, PIS, PIS_LONG} ×
{1, 2, 3} % · daily trend ∈ {none, D1, D1_LONG} × {1, 2, 3} %. Each combination is also scaled (×k) to
its best return with drawdown ≤ 50 %. Margin check per entry: notional = risk amount / stop distance,
isolated margin = notional / cap (BTC 20×, others 10×); reports the peak total margin / equity and
the peak open positions."""
import itertools, os, sys
import numpy as np, polars as pl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E

CAP = {"BTC": 20.0, "ETH": 10.0, "SOL": 10.0, "XRP": 10.0}
US = lambda d: int(np.datetime64(d, "us").astype(np.int64))


def sim(rows, risk):
    """risk: {sleeve: risk per unit weight}. Returns eq, mdd, peak margin/equity, peak open count."""
    ev = sorted([(r["t"], 1, i) for i, r in enumerate(rows) if r["sl"] in risk] + [(r["t_exit"], 0, i) for i, r in enumerate(rows) if r["sl"] in risk])
    eq = peak = 1.0; mdd = 0.0; opn = {}; mg = 0.0; pk_m = 0.0; pk_n = 0
    for _, k, i in ev:
        r = rows[i]
        if k == 1:
            w = float(np.clip(1 + 2 * r["z"], 0, 10)) if r["sl"].startswith("A") else 1.0
            amt = eq * risk[r["sl"]] * w
            m = amt / r["stop_pct"] / CAP[r["sym"]]
            opn[i] = (amt, m); mg += m
            pk_m = max(pk_m, mg / eq); pk_n = max(pk_n, len(opn))
        elif i in opn:
            amt, m = opn.pop(i); mg -= m
            eq = max(1e-9, eq + amt * r["net"]); peak = max(peak, eq); mdd = max(mdd, 1 - eq / peak)
    return eq, mdd, pk_m, pk_n


def main():
    R = pl.read_parquet(os.path.join(E.OUT, "sleeves.parquet")).filter((pl.col("t") >= US("2023-02-01")) & (pl.col("t") < US("2025-03-26"))).to_dicts()
    Y = pl.read_parquet(os.path.join(E.OUT, "sleeves_2026.parquet")).to_dicts()
    years = (np.datetime64("2025-03-26") - np.datetime64("2023-02-01")).astype(int) / 365
    combos = []
    for ra, (pn, pr), (dn, dr) in itertools.product((0.01, 0.015, 0.02), [(None, 0)] + [(p, x) for p in ("PIS", "PIS_LONG") for x in (0.01, 0.02, 0.03)],
                                                   [(None, 0)] + [(d, x) for d in ("D1", "D1_LONG") for x in (0.01, 0.02, 0.03)]):
        risk = {"A_TP3": ra}
        if pn: risk[pn] = pr
        if dn: risk[dn] = dr
        combos.append(risk)
    out = []
    for risk in combos:
        eq, mdd, pm, pn_ = sim(R, risk)
        best = (np.nan, np.nan)
        for k in np.round(np.arange(0.2, 3.01, 0.1), 2):
            e, m, _, _ = sim(R, {s: v * k for s, v in risk.items()})
            if m <= 0.5 and (best[0] != best[0] or e > best[0]):
                best = (e, k)
        e26, m26, pm26, _ = sim(Y, risk)
        name = " + ".join(f"{s} {v:.1%}" for s, v in risk.items())
        out.append(dict(조합=name, 수익=(eq - 1) * 100, 연=(eq ** (1 / years) - 1) * 100, 낙폭=mdd * 100, 증거금최대=pm, 동시최대=pn_,
                        낙폭50배율=best[1], 낙폭50수익=(best[0] - 1) * 100 if best[0] == best[0] else np.nan,
                        y2026=(e26 - 1) * 100, 낙폭2026=m26 * 100))
    df = pl.DataFrame(out)
    pl.Config.set_tbl_rows(40); pl.Config.set_tbl_width_chars(260); pl.Config.set_fmt_str_lengths(60); pl.Config.set_float_precision(1)
    print("학습 안 쓴 2023-02~2025-03 그대로의 성적 상위 15 (연 수익 순):")
    print(df.sort("연", descending=True).head(15))
    print("낙폭 50%에 맞춘 수익 상위 15:")
    print(df.sort("낙폭50수익", descending=True, nulls_last=True).head(15))
    print("기준 A 2% 단독:", df.filter(pl.col("조합") == "A_TP3 2.0%").to_dicts())
    df.write_parquet(os.path.join(E.OUT, "portfolio_grid.parquet"))


if __name__ == "__main__":
    main()
