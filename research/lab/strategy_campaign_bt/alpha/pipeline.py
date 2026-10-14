"""End-to-end alpha pipeline (the ONLY sanctioned execution path).

Wiring: parity gate -> real inputs -> oracle -> opportunity map ->
candidates -> screening (TRAIN/VAL/TEST only) -> additive screening combine
+ shared-capital portfolio sim -> ledger (auto, pass AND fail).

The held-out tail never executes here (see run_final.py + validation/holdout_lock.py).
Synthetic inputs are refused for ledger claims (alpha/evidence.py).
"""
from __future__ import annotations

import json
from pathlib import Path

from ..config import LabConfig
from ..data.causal import detect_pivots
from ..data.models import Bar
from ..data.real_data import dataset_id, load_all
from ..experiments.portfolio import run_portfolio
from ..state.market_state import classify_stage
from . import candidates as cand
from . import validate as V
from .evidence import EvidenceGrade, require_real
from .opportunity_map import build_map
from .oracle import BARS_PER_YEAR, OracleReport, decompose
from .parity import require_parity
from ..adapters.c_e1 import c_e1_signals

LAB_ROOT = Path(__file__).resolve().parents[1]
LEDGER_FILE = LAB_ROOT / "alpha" / "ledger.json"

SCREEN_SPLITS = ("TRAIN", "VAL", "TEST")
RHO_GATE = 0.4


def split3(bars: list[Bar], cfg: LabConfig) -> dict[str, list[Bar]]:
    """TRAIN/VAL/TEST segments only. The holdout tail is NEVER materialised
    here — same fractional boundaries the final validation re-derives."""
    n = len(bars)
    i1 = int(n * cfg.splits.train)
    i2 = i1 + int(n * cfg.splits.val)
    i3 = i2 + int(n * cfg.splits.test)
    return {"TRAIN": bars[:i1], "VAL": bars[i1:i2], "TEST": bars[i2:i3]}


def holdout_segment(bars: list[Bar], cfg: LabConfig) -> list[Bar]:
    """Held-out tail. Called ONLY from run_final.py under the hard lock."""
    n = len(bars)
    i3 = int(n * cfg.splits.train) + int(n * cfg.splits.val) \
        + int(n * cfg.splits.test)
    return bars[i3:]


def build_inputs(cfg: LabConfig) -> dict:
    require_parity()
    ds = load_all()
    return {"assets": {a: d.bars for a, d in ds.items()},
            "dataset_id": dataset_id(),
            "evidence": EvidenceGrade.REAL_RESEARCH}


def _pool_reports(reps: list[OracleReport], cfg: LabConfig, n_bars: int) -> OracleReport:
    """Raw-dollar pooled oracle sums — SCREENING-ONLY display (R6-F2 erratum).

    Raw qty=1 sums are dominated by the highest-notional asset and are BANNED
    from evidence gates. Gate-eligible pooled evidence is
    ``_pool_reports_normalized`` (equal-notional basis). Preserved here only
    so pre-fix outputs stay byte-comparable for the erratum record.
    """
    pooled = OracleReport(base_ev=sum(r.base_ev for r in reps))
    by_comp: dict[str, list[float]] = {}
    for r in reps:
        for v in r.variants:
            slot = by_comp.setdefault(v.component, [0.0, 0, v.name])
            slot[0] += v.ev
            slot[1] += v.n_trades
    for comp, (ev, ntr, name) in by_comp.items():
        up = ev - pooled.base_ev
        pooled.variants.append(type(reps[0].variants[0])(
            name=name, component=comp, ev=ev,
            terminal_multiple=(cfg.initial_cash + ev) / cfg.initial_cash,
            cagr=((cfg.initial_cash + ev) / cfg.initial_cash) ** (
                BARS_PER_YEAR / n_bars) - 1.0 if ev > -cfg.initial_cash else float("-inf"),
            n_trades=ntr, uplift_vs_base=up,
            note="pooled across frozen assets — RAW qty=1 dollars, "
                 "SCREENING ONLY, banned from evidence gates [R6-F2]"))
    return pooled


def _pool_reports_normalized(per_asset_base: dict[str, float],
                             per_asset_variants: dict[str, list],
                             scales: dict[str, float],
                             cfg: LabConfig, n_bars: int) -> OracleReport:
    """Gate-eligible pooled oracle map on the equal-notional basis (R6-F2).

    Each asset's raw qty=1 EV is divided by its segment scale
    (``V.normalizing_scale`` = segment first close) before summing, so 1 BTC
    and 1 XRP contribute comparable return-per-notional weight.
    """
    pooled_base = sum(V.normalized_ev(ev, scales.get(a, 1.0))
                      for a, ev in per_asset_base.items())
    pooled = OracleReport(base_ev=pooled_base)
    by_comp: dict[str, list[float]] = {}
    for a, variants in per_asset_variants.items():
        scale = scales.get(a, 1.0)
        for v in variants:
            slot = by_comp.setdefault(v.component, [0.0, 0, v.name])
            slot[0] += V.normalized_ev(v.ev, scale)
            slot[1] += v.n_trades
    for comp, (ev, ntr, name) in by_comp.items():
        up = ev - pooled.base_ev
        pooled.variants.append(type(list(per_asset_variants.values())[0][0])(
            name=name, component=comp, ev=ev,
            terminal_multiple=(cfg.initial_cash + ev) / cfg.initial_cash,
            cagr=((cfg.initial_cash + ev) / cfg.initial_cash) ** (
                BARS_PER_YEAR / n_bars) - 1.0 if ev > -cfg.initial_cash else float("-inf"),
            n_trades=ntr, uplift_vs_base=up,
            note="pooled across frozen assets — EQUAL-NOTIONAL normalized, "
                 "gate-eligible [R6-F2]"))
    return pooled


def _curve_stats(curve: list[float], w0: float, n_bars: int) -> dict:
    term = curve[-1] / w0 if curve and w0 else 0.0
    peak, mdd = curve[0], 0.0
    for x in curve:
        peak = max(peak, x)
        mdd = max(mdd, (peak - x) / peak if peak else 0.0)
    cagr = term ** (BARS_PER_YEAR / n_bars) - 1.0 if term > 0 else float("-inf")
    return {"terminal_multiple": term, "cagr": cagr, "mdd": mdd,
            "equity_end": curve[-1] if curve else w0}


def run_screening(cfg: LabConfig | None = None) -> dict:
    cfg = cfg or LabConfig()
    require_parity()
    inputs = build_inputs(cfg)
    require_real(inputs["evidence"], "alpha screening ledger")
    assets = inputs["assets"]
    segs = {a: split3(bars, cfg) for a, bars in assets.items()}

    ledger: dict = {
        "status": "SCREENING ONLY — no alpha discovery claimed; "
                  "holdout untouched (see run_final.py)",
        "evidence": inputs["evidence"].value,
        "dataset_id": inputs["dataset_id"],
        "harness": {"bars_per_year": BARS_PER_YEAR, "rho_gate": RHO_GATE,
                    "splits": list(SCREEN_SPLITS)},
        "ceiling": {}, "candidates": {}, "portfolio": {}}

    # ---- oracle per asset, pooled map ----
    tv_idx = {a: {b.idx for b in segs[a]["TRAIN"] + segs[a]["VAL"]}
              for a in assets}
    c1_all = {a: c_e1_signals(bars, detect_pivots(bars), cfg.ce1, side="BOTH")
              for a, bars in assets.items()}
    reps = []
    for a, bars in assets.items():
        tv = [b for b in segs[a]["TRAIN"] + segs[a]["VAL"]]
        sigs = [s for s in c1_all[a] if s.bar_idx in tv_idx[a]]
        # entry regimes aligned to tv positions (causal labels only)
        full_regs = [classify_stage(tv, k).value for k in range(len(tv))]
        reps.append(decompose(tv, sigs, cfg, full_regs))
        ledger["ceiling"][a] = {
            "base_ev": reps[-1].base_ev,
            "variants": [{"name": v.name, "component": v.component,
                          "uplift": v.uplift_vs_base, "ev": v.ev}
                         for v in reps[-1].ranking()]}
    pooled = _pool_reports(reps, cfg, len(next(iter(assets.values()))))
    ledger["ceiling"]["_pooled_map"] = [
        {"rank": r.rank, "component": r.component,
         "uplift": r.oracle_uplift, "candidates": r.candidates,
         "basis": "RAW qty=1 dollars — SCREENING ONLY, "
                  "banned from evidence gates [R6-F2 "
                  f"{V.INFRA_ERRATUM}]"}
        for r in build_map(pooled)]
    # Gate-eligible pooled map on the equal-notional basis (R6-F2).
    tv_scales = {a: V.normalizing_scale(segs[a]["TRAIN"] + segs[a]["VAL"])
                 for a in assets}
    per_asset_base = {a: rep.base_ev for a, rep in zip(sorted(assets), reps)}
    per_asset_variants = {a: rep.variants for a, rep in zip(sorted(assets), reps)}
    pooled_norm = _pool_reports_normalized(
        per_asset_base, per_asset_variants, tv_scales, cfg,
        len(next(iter(assets.values()))))
    ledger["ceiling"]["_pooled_map_normalized"] = [
        {"rank": r.rank, "component": r.component,
         "uplift": r.oracle_uplift, "candidates": r.candidates,
         "basis": "EQUAL-NOTIONAL normalized — gate-eligible [R6-F2]"}
        for r in build_map(pooled_norm)]
    ledger["ceiling"]["_pooling_note"] = (
        "R6-F2 erratum: _pooled_map is raw qty=1 dollar sums (BTC-dominated) "
        "and is SCREENING ONLY; evidence gates must use _pooled_map_normalized "
        f"(equal-notional) [{V.INFRA_ERRATUM} for pre-fix pooled reads]")

    # ---- candidates per asset ----
    cand_sigs = {}
    for a, bars in assets.items():
        piv = detect_pivots(bars)
        cand_sigs[a] = {
            "A1": cand.a1_sweep_fade(bars, piv),
            "A2": cand.a2_squeeze_break(bars),
            "A3": cand.a3_shock_fade(bars),
            "A4": cand.a4_anti_c1(c1_all[a], bars)}
    c1_tv = {a: V.standalone(segs[a]["TRAIN"] + segs[a]["VAL"],
                             [s for s in c1_all[a] if s.bar_idx in tv_idx[a]], cfg)
             for a in assets}
    for spec in cand.CANDIDATE_REGISTRY:
        crow: dict = {"name": spec.name, "hypothesis": spec.hypothesis,
                      "assets": {}}
        for a in assets:
            tv = [s for s in cand_sigs[a][spec.cid] if s.bar_idx in tv_idx[a]]
            st = V.standalone(segs[a]["TRAIN"] + segs[a]["VAL"], tv, cfg)
            ov = V.signal_overlap([s for s in c1_all[a] if s.bar_idx in tv_idx[a]], tv)
            cmb = V.combine({"ev": c1_tv[a]["ev"], "series": c1_tv[a]["series"]},
                            {"ev": st["ev"], "series": st["series"]},
                            cfg.initial_cash)
            crow["assets"][a] = {
                "standalone_ev": st["ev"], "n": st["summary"]["count"],
                "wr": st["summary"]["win_rate"], "fees": st["fees"],
                "rho_vs_c1": cmb["rho"],
                "rho_decision": cmb["rho_decision"],
                "rho_gate": cmb["rho_gate"],
                "standalone_ev_normalized": V.normalized_ev(
                    st["ev"], tv_scales[a]),
                "additive_screening_only": {
                    "combined_ev": cmb["combined_ev"],
                    "note": cmb["assumption"]},
                "overlap": ov,
                "regime": V.regime_table(segs[a]["TRAIN"] + segs[a]["VAL"], tv),
                "cost2x": V.cost_stress(segs[a]["TRAIN"] + segs[a]["VAL"], tv, cfg, 2.0)["ev"],
                "cost5x": V.cost_stress(segs[a]["TRAIN"] + segs[a]["VAL"], tv, cfg, 5.0)["ev"],
                "ablation_train": V.ablation_check(
                    segs[a]["TRAIN"],
                    [s for s in tv if s.bar_idx in
                     {b.idx for b in segs[a]["TRAIN"]}], cfg)}
        ledger["candidates"][spec.cid] = crow

    # ---- shared-capital portfolio sims (final combine evaluation) ----
    for split in SCREEN_SPLITS:
        seg_idx = {a: {b.idx for b in segs[a][split]} for a in assets}
        c1_sig = {( "C1", a): [s for s in c1_all[a] if s.bar_idx in seg_idx[a]]
                  for a in assets}
        base = run_portfolio({a: segs[a][split] for a in assets}, c1_sig, cfg)
        ledger["portfolio"][split] = {
            "C1_only": {"ev": base.ev, "counts": base.counts, "fees": base.fees,
                        "curve": _curve_stats(base.equity_curve, cfg.initial_cash,
                                             len(segs["BTCUSDT"][split]))},
            "combined": {}}
        for spec in cand.CANDIDATE_REGISTRY:
            if spec.cid == "A4":
                continue  # probe is not a portfolio member
            sigs = dict(c1_sig)
            for a in assets:
                sigs[(spec.cid, a)] = [
                    s for s in cand_sigs[a][spec.cid] if s.bar_idx in seg_idx[a]]
            r = run_portfolio({a: segs[a][split] for a in assets}, sigs, cfg)
            ledger["portfolio"][split]["combined"][spec.cid] = {
                "ev": r.ev, "counts": r.counts, "fees": r.fees,
                "curve": _curve_stats(r.equity_curve, cfg.initial_cash,
                                     len(segs["BTCUSDT"][split]))}
    LEDGER_FILE.write_text(json.dumps(ledger, indent=2, default=str))
    return ledger
