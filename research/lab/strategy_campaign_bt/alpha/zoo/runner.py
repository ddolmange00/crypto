"""Zoo Phase 1 runner — single pass, no re-optimisation, no tuning.

Per asset, per candidate (TRAIN / VAL / TEST separately for OOS read):
  standalone E0 expectancy -> pairwise overlap/corr -> regime tables ->
  1x/2x/5x cost stress -> solo + C1-combined shared-capital portfolio sims ->
  tail dependence -> verdicts -> ledger + Matrix rows.

Verdicts use the preregistered Phase-1 rule (ALIVE / WEAK / DEAD+WHY) and are
RESEARCH/PROVISIONAL. The held-out tail is never materialised here.
"""
from __future__ import annotations

import json
from pathlib import Path

from ...adapters.c_e1 import c_e1_signals
from ...data.causal import detect_pivots
from ...data.models import Bar, EntrySignal
from ...config import LabConfig
from ...experiments.portfolio import ClosedTrade, run_portfolio
from ...state.market_state import classify_stage
from . import families as F
from . import metrics as M
from .. import validate as V
from ..evidence import require_real
from ..parity import require_parity
from ..pipeline import LAB_ROOT, build_inputs, split3
from .prereg import (MIN_TRADES, REGIME_CONCENTRATION_CAP, RHO_GATE,
                     STATUS_LABEL, ZOO_REGISTRY, get, params_hash)

ZOO_LEDGER_FILE = LAB_ROOT / "alpha" / "zoo" / "ledger_zoo.json"
COST_MULTS = (1.0, 2.0, 5.0)


def zoo_signals(bars_by_asset: dict[str, list[Bar]]) -> dict[str, dict[str, list[EntrySignal]]]:
    """Per-asset Zoo signal sets (Z4 reads leader+target same-ts closed bars)."""
    out: dict[str, dict[str, list[EntrySignal]]] = {}
    btc = bars_by_asset["BTCUSDT"]
    for asset, bars in bars_by_asset.items():
        out[asset] = {
            "Z1": F.z1_donchian_break(bars),
            "Z2": F.z2_squeeze_break(bars),
            "Z3": F.z3_range_fade(bars),
            "Z5": F.z5_exhaustion(bars),
        }
        if asset != "BTCUSDT":
            out[asset]["Z4"] = F.z4_btc_lead(btc, bars, asset)
        else:
            out[asset]["Z4"] = []  # leader has no lag to itself; stated, not tuned
    return out


def _nets_holds(trades: list[ClosedTrade]) -> tuple[list[float], list[float],
                                                    list[int], list[tuple[float, float]]]:
    nets = [t.pnl_gross - t.fees for t in trades]
    holds = [t.exit_idx - t.entry_idx for t in trades]
    exits = [t.exit_idx for t in trades]
    px = [(t.entry_price, t.exit_price) for t in trades]
    return nets, holds, exits, px


def trade_overlap(a: list[ClosedTrade], b: list[ClosedTrade]) -> dict:
    """Same-asset overlapping holding periods, split by side agreement."""
    same = opp = 0
    for x in a:
        for y in b:
            if x.asset != y.asset:
                continue
            if x.entry_idx <= y.exit_idx and y.entry_idx <= x.exit_idx:
                if x.side == y.side:
                    same += 1
                else:
                    opp += 1
    return {"same_side_overlap": same, "opp_side_overlap": opp}


def run_zoo(cfg: LabConfig | None = None) -> dict:
    cfg = cfg or LabConfig()
    require_parity()
    inputs = build_inputs(cfg)
    require_real(inputs["evidence"], "zoo ledger")
    assets = inputs["assets"]
    segs = {a: split3(bars, cfg) for a, bars in assets.items()}
    seg_idx = {a: {s: {b.idx for b in segs[a][s]} for s in ("TRAIN", "VAL", "TEST")}
               for a in assets}

    c1_all = {a: c_e1_signals(bars, detect_pivots(bars), cfg.ce1, side="BOTH")
              for a, bars in assets.items()}
    z_all = zoo_signals(assets)

    ledger: dict = {
        "status": f"{STATUS_LABEL} — screening only, no discovery; "
                  "untouched OOS stays closed until Phase-1 freeze",
        "evidence": inputs["evidence"].value,
        "dataset_id": inputs["dataset_id"],
        "prereg_version": "zoo-phase1-v1",
        "prereg_hash": params_hash(),
        "candidates": {}, "combos": []}

    # ---- standalone per asset per split (expectancy + series) ----
    stand: dict = {}
    for zid in [s.zid for s in ZOO_REGISTRY]:
        stand[zid] = {}
        for a in assets:
            stand[zid][a] = {}
            for split in ("TRAIN", "VAL", "TEST"):
                sigs = [s for s in z_all[a][zid] if s.bar_idx in seg_idx[a][split]]
                st = V.standalone(segs[a][split], sigs, cfg)
                stand[zid][a][split] = {
                    "ev": st["ev"], "summary": st["summary"], "fees": st["fees"],
                    "series": st["series"],
                    "regime": V.regime_table(segs[a][split], sigs)}
    c1_stand, c1_tv_series, tv_len = {}, {}, {}
    for a in assets:
        c1_stand[a] = {}
        for split in ("TRAIN", "VAL", "TEST"):
            sigs = [s for s in c1_all[a] if s.bar_idx in seg_idx[a][split]]
            st = V.standalone(segs[a][split], sigs, cfg)
            c1_stand[a][split] = {"ev": st["ev"], "summary": st["summary"],
                                  "fees": st["fees"], "series": st["series"]}
        tv = segs[a]["TRAIN"] + segs[a]["VAL"]
        tvi = seg_idx[a]["TRAIN"] | seg_idx[a]["VAL"]
        c1_tv_series[a] = V.standalone(
            tv, [s for s in c1_all[a] if s.bar_idx in tvi], cfg)["series"]
        tv_len[a] = len(tv)

    # ---- pooled-TV series per candidate (rho), cost stress, overlap ----
    # R6-F2: raw qty=1 sums are screening-only; gates use equal-notional
    # normalized values. R6-F3: rho reads carry a sample gate (INCONCLUSIVE,
    # never PASS, on insufficient overlap). Pre-fix raw reads are preserved
    # under their old keys for the erratum record; new keys carry the fix.
    for spec in ZOO_REGISTRY:
        crow: dict = {"family": spec.family, "name": spec.name,
                      "hypothesis": spec.hypothesis,
                      "invalidation": spec.invalidation,
                      "assets": {}, "pooled": {}}
        pool_series: list[float] = []
        pool_series_norm: list[float] = []
        pool_c1_norm: list[float] = []
        pool_ev = {m: 0.0 for m in COST_MULTS}
        pool_ev_norm = {m: 0.0 for m in COST_MULTS}
        pool_fees1 = 0.0
        pool_n = 0
        tv_scales = {a: V.normalizing_scale(segs[a]["TRAIN"] + segs[a]["VAL"])
                     for a in assets}
        for a in assets:
            tv = segs[a]["TRAIN"] + segs[a]["VAL"]
            tvi = seg_idx[a]["TRAIN"] | seg_idx[a]["VAL"]
            sigs = [s for s in z_all[a][spec.zid] if s.bar_idx in tvi]
            st = V.standalone(tv, sigs, cfg)
            pool_series += st["series"]
            scale = tv_scales[a] or 1.0
            pool_series_norm += [x / scale for x in st["series"]]
            pool_c1_norm += [x / scale for x in c1_tv_series[a]]
            ov = V.signal_overlap(
                [s for s in c1_all[a] if s.bar_idx in tvi], sigs)
            costs = {}
            for m in COST_MULTS:
                c = V.cost_stress(tv, sigs, cfg, m)
                costs[str(m)] = c["ev"]
                if m != 1.0:
                    pool_ev[m] += c["ev"]
                    pool_ev_norm[m] += V.normalized_ev(c["ev"], scale)
            pool_ev[1.0] += costs["1.0"]
            pool_ev_norm[1.0] += V.normalized_ev(costs["1.0"], scale)
            pool_fees1 += st["fees"]
            pool_n += st["summary"]["count"]
            gate = V.correlation_gate(c1_tv_series[a], st["series"], RHO_GATE)
            crow["assets"][a] = {
                "standalone": {s: {"ev": stand[spec.zid][a][s]["ev"],
                                     "n": stand[spec.zid][a][s]["summary"]["count"],
                                     "expectancy": stand[spec.zid][a][s]["summary"]["expectancy"],
                                     "win_rate": stand[spec.zid][a][s]["summary"]["win_rate"]}
                               for s in ("TRAIN", "VAL", "TEST")},
                "rho_vs_c1_tv": V.pearson(
                    c1_tv_series[a] + [0.0] * max(0, len(st["series"]) - len(c1_tv_series[a])),
                    st["series"] + [0.0] * max(0, len(c1_tv_series[a]) - len(st["series"]))),
                "rho_decision": gate["decision"],
                "rho_gate": gate,
                "signal_overlap_c1": ov,
                "regime_tv": V.regime_table(tv, sigs),
                "regime_test": V.regime_table(
                    segs[a]["TEST"],
                    [s for s in z_all[a][spec.zid] if s.bar_idx in seg_idx[a]["TEST"]]),
                "cost_tv": costs,
                "cost_tv_normalized": {m: V.normalized_ev(ev, scale)
                                       for m, ev in costs.items()},
                "breakeven_mult": M.breakeven_mult(costs["1.0"], st["fees"])}
        pooled_gate = V.correlation_gate(
            [x for a in sorted(assets) for x in c1_tv_series[a]], pool_series,
            RHO_GATE)
        pooled_gate_norm = V.correlation_gate(pool_c1_norm, pool_series_norm,
                                              RHO_GATE)
        crow["pooled"] = {
            "rho_vs_c1": V.pearson(
                [x for a in sorted(assets) for x in c1_tv_series[a]], pool_series),
            "rho_decision": pooled_gate["decision"],
            "rho_gate": pooled_gate,
            "rho_vs_c1_normalized": V.pearson(pool_c1_norm, pool_series_norm),
            "rho_decision_normalized": pooled_gate_norm["decision"],
            "rho_gate_normalized": pooled_gate_norm,
            "cost_tv": pool_ev, "n_tv": pool_n,
            "cost_tv_normalized": pool_ev_norm,
            "pooling_note": "cost_tv is RAW qty=1 dollar sums — SCREENING ONLY, "
                            "banned from evidence gates [R6-F2]; gates must use "
                            "cost_tv_normalized (equal-notional)",
            "breakeven_mult": M.breakeven_mult(pool_ev[1.0], pool_fees1)}
        ledger["candidates"][spec.zid] = crow

    # ---- shared-capital portfolio sims per split ----
    pf: dict = {}
    for split in ("TRAIN", "VAL", "TEST"):
        seg = {a: segs[a][split] for a in assets}
        c1_sig = {("C1", a): [s for s in c1_all[a] if s.bar_idx in seg_idx[a][split]]
                  for a in assets}
        n = len(segs["BTCUSDT"][split])
        blk: dict = {"C1_only": _pf_row(run_portfolio(seg, c1_sig, cfg), cfg, n),
                     "solo": {}, "combo_c1": {},
                     "solo_asset": {}, "combo_asset": {}}
        for spec in ZOO_REGISTRY:
            zsig = {(spec.zid, a): [s for s in z_all[a][spec.zid]
                                    if s.bar_idx in seg_idx[a][split]]
                    for a in assets}
            solo = run_portfolio(seg, zsig, cfg)
            combo = run_portfolio(seg, {**c1_sig, **zsig}, cfg)
            blk["solo"][spec.zid] = _pf_row(solo, cfg, n)
            blk["combo_c1"][spec.zid] = {**_pf_row(combo, cfg, n),
                                         "overlap_trades": trade_overlap(
                                             [t for t in combo.trades if t.strategy == "C1"],
                                             [t for t in combo.trades if t.strategy == spec.zid])}
            blk["solo_asset"][spec.zid] = {}
            blk["combo_asset"][spec.zid] = {}
            for a in assets:
                sa = run_portfolio(
                    {a: segs[a][split]},
                    {(spec.zid, a): [s for s in z_all[a][spec.zid]
                                     if s.bar_idx in seg_idx[a][split]]}, cfg)
                ca = run_portfolio(
                    {a: segs[a][split]},
                    {("C1", a): [s for s in c1_all[a] if s.bar_idx in seg_idx[a][split]],
                     (spec.zid, a): [s for s in z_all[a][spec.zid]
                                     if s.bar_idx in seg_idx[a][split]]}, cfg)
                na = len(segs[a][split])
                blk["solo_asset"][spec.zid][a] = _pf_row(sa, cfg, na)
                blk["combo_asset"][spec.zid][a] = {
                    **_pf_row(ca, cfg, na),
                    "overlap_trades": trade_overlap(
                        [t for t in ca.trades if t.strategy == "C1"],
                        [t for t in ca.trades if t.strategy == spec.zid])}
        pf[split] = blk
    ledger["portfolio"] = pf

    # ---- tail dependence (TEST solo vs C1-only, same bars) ----
    for spec in ZOO_REGISTRY:
        n = len(segs["BTCUSDT"]["TEST"])
        zb: list[float] = []
        cb: list[float] = []
        for a in sorted(assets):
            pos_of = {b.idx: p for p, b in enumerate(segs[a]["TEST"])}
            zt = [t for t in pf["TEST"]["solo"][spec.zid]["_trades"]
                  if t.asset == a and t.exit_idx in pos_of]
            ct = [t for t in pf["TEST"]["C1_only"]["_trades"]
                  if t.asset == a and t.exit_idx in pos_of]
            zn, _, _, _ = _nets_holds(zt)
            cn, _, _, _ = _nets_holds(ct)
            ze = [pos_of[t.exit_idx] for t in zt]
            ce = [pos_of[t.exit_idx] for t in ct]
            zb += M.bucket_series(ze, zn, n)
            cb += M.bucket_series(ce, cn, n)
        ledger["candidates"][spec.zid]["tail_test"] = M.tail_dependence(zb, cb)

    # ---- verdicts (pooled, preregistered rule + R6-F2/F3 erratum gates) ----
    # Thresholds/params unchanged. Evidence inputs fixed: cost gate uses the
    # equal-notional normalized pooled 2x EV (raw pooled banned, R6-F2); rho
    # gate requires every asset's sample-gated decision to be PASS —
    # INCONCLUSIVE (R6-F3) is never a pass. Pre-fix ledger verdicts are NOT
    # rewritten here; they are preserved as INVALIDATED_BY_INFRA_ERRATUM in
    # the erratum record (this run writes post-fix verdicts only).
    for spec in ZOO_REGISTRY:
        crow = ledger["candidates"][spec.zid]
        test_ev = pf["TEST"]["solo"][spec.zid]["ev"]
        rho_decisions = [crow["assets"][a].get("rho_decision", "INCONCLUSIVE")
                         for a in assets]
        max_rho = max(abs(crow["assets"][a]["rho_vs_c1_tv"]) for a in assets)
        rho_gate_ok = (max_rho < RHO_GATE
                       and all(d == "PASS" for d in rho_decisions))
        cost_ok = crow["pooled"]["cost_tv_normalized"][2.0] > 0
        n_tot = sum(pf[s]["solo"][spec.zid]["counts"]["trades"]
                    for s in ("TRAIN", "VAL", "TEST"))
        conc = [M.regime_concentration(crow["assets"][a]["regime_test"])
                for a in assets]
        regime_ok = all(c["robust"] for c in conc)
        checks = {"test_ev_pos": test_ev > 0,
                  "rho_gate": rho_gate_ok,
                  "cost2x_pos": cost_ok,
                  "min_sample": n_tot >= MIN_TRADES,
                  "regime_robust": regime_ok}
        met = sum(checks.values())
        why = "; ".join(k for k, v in checks.items() if not v) or "all gates met"
        if "INCONCLUSIVE" in rho_decisions:
            why += " [rho INCONCLUSIVE: insufficient sample, not independent PASS]"
        verdict = "ALIVE" if met == 5 else ("WEAK" if met >= 3 else "DEAD")
        crow["verdict"] = {"label": verdict, "checks": checks, "why": why,
                           "status": STATUS_LABEL,
                           "rho_decisions": dict(zip(sorted(assets), rho_decisions)),
                           "gates": "cost=equal-notional normalized pooled 2x "
                                    "(raw banned R6-F2); rho=sample-gated "
                                    "(INCONCLUSIVE≠PASS R6-F3)"}

    # ---- combos: pairs with |rho|<0.3 and both TEST solo EV>0 ----
    # R6-F3: pairs with INCONCLUSIVE sample gate are ineligible (never paired
    # on a vacuous rho≈0).
    rhos: dict[tuple[str, str], float] = {}
    rho_decisions: dict[tuple[str, str], str] = {}
    ids = ["C1"] + [s.zid for s in ZOO_REGISTRY]
    series_tv: dict[str, list[float]] = {"C1": []}
    for a in sorted(assets):
        series_tv["C1"] += c1_tv_series[a]
    for spec in ZOO_REGISTRY:
        s: list[float] = []
        for a in sorted(assets):
            tv = segs[a]["TRAIN"] + segs[a]["VAL"]
            tvi = seg_idx[a]["TRAIN"] | seg_idx[a]["VAL"]
            sigs = [x for x in z_all[a][spec.zid] if x.bar_idx in tvi]
            s += V.standalone(tv, sigs, cfg)["series"]
        series_tv[spec.zid] = s
    test_ev = {"C1": pf["TEST"]["C1_only"]["ev"]}
    test_ev.update({spec.zid: pf["TEST"]["solo"][spec.zid]["ev"]
                    for spec in ZOO_REGISTRY})
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            a, b = ids[i], ids[j]
            n = max(len(series_tv[a]), len(series_tv[b]))
            pa = series_tv[a] + [0.0] * (n - len(series_tv[a]))
            pb = series_tv[b] + [0.0] * (n - len(series_tv[b]))
            rhos[(a, b)] = V.pearson(pa, pb)
            rho_decisions[(a, b)] = V.correlation_gate(
                series_tv[a], series_tv[b], 0.3)["decision"]
    ledger["pair_rho_tv"] = {f"{a}|{b}": rho for (a, b), rho in rhos.items()}
    ledger["pair_rho_decision_tv"] = {f"{a}|{b}": d
                                      for (a, b), d in rho_decisions.items()}
    for (a, b), rho in sorted(rhos.items(), key=lambda kv: abs(kv[1])):
        if rho_decisions[(a, b)] != "PASS":
            continue  # INCONCLUSIVE/FAIL pairs are ineligible (R6-F3)
        if abs(rho) >= 0.3 or test_ev[a] <= 0 or test_ev[b] <= 0:
            continue
        seg = {x: segs[x]["TEST"] for x in assets}
        sigs: dict = {}
        for x in assets:
            se = seg_idx[x]["TEST"]
            for pid in (a, b):
                pool = c1_all[x] if pid == "C1" else z_all[x][pid]
                sigs[(pid, x)] = [s for s in pool if s.bar_idx in se]
        r = run_portfolio(seg, sigs, cfg)
        ledger["combos"].append(
            {"pair": [a, b], "rho_tv": rho, "test_ev": r.ev,
             "trades": r.counts["trades"], "fees": r.fees,
             "rule": "|rho|<0.3 with sample-gated PASS (INCONCLUSIVE ineligible) "
                     "and both TEST solo EV>0; ranked by combined TEST EV"})

    _serialise_trades(ledger)
    ZOO_LEDGER_FILE.write_text(json.dumps(ledger, indent=2, default=str))
    return ledger


def _serialise_trades(ledger: dict) -> None:
    import dataclasses
    for blk in ledger["portfolio"].values():
        rows = [blk["C1_only"], *blk["solo"].values(), *blk["combo_c1"].values()]
        for zid in blk.get("solo_asset", {}):
            rows += list(blk["solo_asset"][zid].values())
            rows += list(blk["combo_asset"][zid].values())
        for row in rows:
            row["_trades"] = [dataclasses.asdict(t) for t in row["_trades"]]


def _pf_row(res, cfg: LabConfig, n: int) -> dict:
    nets, holds, exits, px = _nets_holds(res.trades)
    curve = res.equity_curve or [cfg.initial_cash]
    return {"ev": res.ev, "fees": res.fees, "counts": res.counts,
            "stats": M.trade_stats(nets, holds),
            "turnover": M.turnover(px, cfg.initial_cash),
            "mdd": M.mdd(curve),
            "terminal_multiple": curve[-1] / cfg.initial_cash,
            "_trades": res.trades}
