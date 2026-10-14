"""Alpha Matrix — Phase 1 submission format (no strategy ranking).

Row per (candidate x asset) from the TEST solo-portfolio economics plus TV
independence/cost diagnostics; pooled candidate rows; qualifying PnL-source
combos. Pure formatting over ledger_zoo.json — no computation that could
alter verdicts, status always RESEARCH/PROVISIONAL.
"""
from __future__ import annotations

from . import metrics as M
from .prereg import STATUS_LABEL

MATRIX_COLUMNS = ["candidate", "family", "asset", "regime_dominant",
                  "regime_share", "horizon_avg_hold", "n_test", "ev_test",
                  "pf_test", "mdd_test", "turnover_test",
                  "cost_1x_2x_5x", "breakeven_mult",
                  "corr_c1", "corr_other_max", "corr_other_who",
                  "overlap_sig_jaccard", "overlap_trades_same",
                  "overlap_trades_opp", "tail_p_given_c1", "tail_n",
                  "verdict", "status"]


def build_matrix(ledger: dict) -> dict:
    pair_rho: dict[str, float] = ledger.get("pair_rho_tv", {})
    rows: list[dict] = []
    for zid, crow in ledger["candidates"].items():
        combo_asset = ledger["portfolio"]["TEST"]["combo_asset"][zid]
        solo_asset = ledger["portfolio"]["TEST"]["solo_asset"][zid]
        for asset, a in crow["assets"].items():
            conc = M.regime_concentration(a["regime_test"])
            t = solo_asset[asset]
            best, who = 0.0, None
            for key, rho in pair_rho.items():
                x, y = key.split("|")
                if zid in (x, y):
                    other = y if x == zid else x
                    if other != "C1" and abs(rho) > abs(best):
                        best, who = rho, other
            rows.append({
                "candidate": zid, "family": crow["family"], "asset": asset,
                "regime_dominant": conc["dominant"],
                "regime_share": round(conc["share"], 3),
                "horizon_avg_hold": round(t["stats"]["avg_hold"], 1),
                "n_test": t["stats"]["n"],
                "ev_test": round(t["ev"], 2),
                "pf_test": _pf(t["stats"]["pf"]),
                "mdd_test": round(t["mdd"], 4),
                "turnover_test": round(t["turnover"], 3),
                "cost_1x_2x_5x": [round(a["cost_tv"][m], 2) for m in ("1.0", "2.0", "5.0")],
                "breakeven_mult": round(a["breakeven_mult"], 2)
                if a["breakeven_mult"] != float("inf") else "inf",
                "corr_c1": round(a["rho_vs_c1_tv"], 3),
                "corr_other_max": round(best, 3),
                "corr_other_who": who,
                "overlap_sig_jaccard": round(a["signal_overlap_c1"]["jaccard_signal"], 3),
                "overlap_trades_same": combo_asset[asset]["overlap_trades"]["same_side_overlap"],
                "overlap_trades_opp": combo_asset[asset]["overlap_trades"]["opp_side_overlap"],
                "tail_p_given_c1": round(crow["tail_test"]["p_z_tail_given_c1_tail"], 3),
                "tail_n": crow["tail_test"]["n_tail_c1"],
                "verdict": crow["verdict"]["label"],
                "status": STATUS_LABEL})
    pooled = []
    for zid, crow in ledger["candidates"].items():
        t = ledger["portfolio"]["TEST"]["solo"][zid]
        pooled.append({"candidate": zid, "family": crow["family"],
                       "ev_test": round(t["ev"], 2), "n_test": t["stats"]["n"],
                       "pf_test": _pf(t["stats"]["pf"]),
                       "mdd_test": round(t["mdd"], 4),
                       "verdict": crow["verdict"]["label"],
                       "why": crow["verdict"]["why"], "status": STATUS_LABEL})
    return {"columns": MATRIX_COLUMNS, "rows": rows, "pooled": pooled,
            "combos": ledger.get("combos", []), "status": STATUS_LABEL}


def _pf(x: float):
    if x == float("inf"):
        return "inf"
    return round(x, 3)
