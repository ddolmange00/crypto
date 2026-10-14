"""Validation ladder per candidate (single pass, no re-optimisation).

standalone -> CORE combine -> regime -> cost stress -> ablation -> untouched.
Each step reports as-is; verdict follows the pre-registered rule in
candidates.py. HOLDOUT is touched exactly once per candidate, at the end.
"""
from __future__ import annotations

import dataclasses
import math
from collections import defaultdict

from ..config import LabConfig
from ..data.models import Bar, EntrySignal
from ..experiments.ablation import run_ablation
from ..experiments.baseline import run
from ..reporting.metrics import summarize
from ..state.market_state import classify_stage


def ev_of(res) -> float:
    return res.ledger.wallet + res.counts.get("mtm", 0.0) - res.ledger.w0


def trade_pnl_series(layer_stats: list[dict], n: int) -> list[float]:
    """Per-bar series attributing each layer pnl to its exit bar (0-filled).

    NOTE: partial legs are folded into layer pnl by the engine; series is sparse
    and correlation on it is noisy — reported with n, never over-read."""
    s = [0.0] * n
    for st in layer_stats:
        i = st.get("exit_idx", None)
        if i is not None and 0 <= i < n:
            s[i] += st["pnl"]
    return s


def pearson(a: list[float], b: list[float]) -> float:
    n = len(a)
    ma, mb = sum(a) / n, sum(b) / n
    da, db = [x - ma for x in a], [x - mb for x in b]
    denom = math.sqrt(sum(x * x for x in da) * sum(x * x for x in db))
    if denom == 0:
        return 0.0
    return sum(x * y for x, y in zip(da, db)) / denom


#: R6-F2 erratum: engine sizing stays fixed qty=1.0 (E0-equivalence, strategy
#: unchanged). Cross-asset comparison / pooled evidence must NOT sum raw
#: qty=1 dollar PnL (1 BTC notional >> 1 XRP). Gate-eligible pooled evidence
#: uses the equal-notional normalized basis below; raw sums are
#: screening-only display and are banned from evidence gates.
INFRA_ERRATUM = "INVALIDATED_BY_INFRA_ERRATUM"


def normalizing_scale(bars: list[Bar]) -> float:
    """Equal-notional scale for one asset segment: first close.

    Predefined, not tuned (# unverified initial as a normalization choice):
    raw qty=1 PnL divided by this scale is return-on-one-unit-notional and is
    comparable across assets. Scale uses only the segment's first close
    (known at segment start, no future peek).
    """
    if not bars or not bars[0].close:
        return 1.0
    return float(abs(bars[0].close))


def normalized_ev(raw_ev: float, scale: float) -> float:
    """Equal-notional EV contribution for pooling."""
    if not scale:
        return 0.0
    return raw_ev / scale


def pooled_evidence_normalized(per_asset_ev: dict[str, float],
                               scales: dict[str, float]) -> dict:
    """Gate-eligible pooled evidence on the equal-notional basis.

    Returns per-asset normalized contributions plus their sum. Raw-dollar
    sums must not be passed to gates — use this instead.
    """
    contrib = {a: normalized_ev(ev, scales.get(a, 1.0))
               for a, ev in per_asset_ev.items()}
    return {"contrib": contrib,
            "pooled_normalized": sum(contrib.values()),
            "basis": "equal-notional (raw qty=1 EV / segment first close)",
            "raw_pool_banned_from_gates": True}


def require_no_raw_pool_evidence(use: str) -> None:
    """Ban raw-dollar pooled PnL from evidence gates (R6-F2).

    Call at any gate that ranks or passes candidates on pooled PnL. Raw
    pooled sums remain available for screening-only display only.
    """
    raise RuntimeError(
        f"raw-dollar pooled PnL is banned from evidence gates ({use}); "
        f"use pooled_evidence_normalized instead [{INFRA_ERRATUM}]")


#: R6-F3 erratum: sparse per-bar trade-PnL series (a few non-zero bars in
#: thousands of zero-filled bars) makes |rho| ~ 0 and vacuous-PASSes the
#: independence gate. Correlation gates require minimum joint/effective
#: sample; insufficient sample is INCONCLUSIVE, never an independent PASS.
#: Thresholds are predefined infra guards, not tuned (# unverified initial).
RHO_MIN_OBS_EACH = 10
RHO_MIN_UNION = 20
#: Minimum JOINT (same-bar co-observed non-zero) bars. Reuses the existing
#: per-series minimum as its value — no new tuned number, no existing value
#: changed (thresholds frozen). Joint support below the per-series minimum is
#: vacuous: disjoint supports (joint=0) always yield rho~=0 on zero-filled
#: series, which is a fill artifact, not measured independence.
RHO_MIN_JOINT = RHO_MIN_OBS_EACH


def _nonzero_positions(series: list[float]) -> set[int]:
    return {i for i, v in enumerate(series) if v != 0.0}


def correlation_gate(a: list[float], b: list[float],
                     rho_gate: float = 0.4) -> dict:
    """Independence gate with sample sufficiency (R6-F3).

    Decision order is load-bearing and fixed:
    1. JOINT support: n_joint < RHO_MIN_JOINT -> INCONCLUSIVE regardless of
       rho (rho is not even computed on this path);
    2. marginal/union support: either side < RHO_MIN_OBS_EACH or union <
       RHO_MIN_UNION -> INCONCLUSIVE (covers denom-0 / attach-failure, which
       previously returned rho=0.0 and vacuous-PASSed);
    3. rho threshold compare -> PASS if |rho| < rho_gate else FAIL.
    rho is reported for audit on the decided path only; on insufficient
    support it is None (never consulted). INCONCLUSIVE must be treated as
    NOT-PASS by every caller.
    """
    n = max(len(a), len(b))
    pa = list(a) + [0.0] * (n - len(a))
    pb = list(b) + [0.0] * (n - len(b))
    sa, sb = _nonzero_positions(pa), _nonzero_positions(pb)
    n_a, n_b = len(sa), len(sb)
    n_joint, n_union = len(sa & sb), len(sa | sb)
    if n_joint < RHO_MIN_JOINT:
        return {"rho": None, "n_a": n_a, "n_b": n_b,
                "n_joint": n_joint, "n_union": n_union,
                "decision": "INCONCLUSIVE",
                "reason": f"insufficient JOINT support "
                          f"(joint={n_joint}<{RHO_MIN_JOINT}); rho not "
                          f"consulted, not an independent PASS"}
    if n_a < RHO_MIN_OBS_EACH or n_b < RHO_MIN_OBS_EACH \
            or n_union < RHO_MIN_UNION:
        return {"rho": None, "n_a": n_a, "n_b": n_b,
                "n_joint": n_joint, "n_union": n_union,
                "decision": "INCONCLUSIVE",
                "reason": f"insufficient sample (each>={RHO_MIN_OBS_EACH}, "
                          f"union>={RHO_MIN_UNION}); not an independent PASS"}
    rho = pearson(pa, pb)
    if abs(rho) < rho_gate:
        return {"rho": rho, "n_a": n_a, "n_b": n_b,
                "n_joint": n_joint, "n_union": n_union,
                "decision": "PASS", "reason": f"|rho|={abs(rho):.3f}<{rho_gate}"}
    return {"rho": rho, "n_a": n_a, "n_b": n_b,
            "n_joint": n_joint, "n_union": n_union,
            "decision": "FAIL",
            "reason": f"|rho|={abs(rho):.3f}>={rho_gate}"}


def _attach_exit_idx(res) -> int:
    """Attach exit bar index to layer_stats by exit-time order.
    Returns number attached (0 on mismatch — series then degrades to zeros)."""
    closed = sorted(
        (l for c in res.campaigns for l in c.layers if l.exit_time is not None),
        key=lambda l: (l.exit_time, l.layer_id))
    stats = res.layer_stats
    if len(closed) != len(stats):
        return 0
    for layer, st in zip(closed, stats):
        st["exit_idx"] = layer.exit_time
    return len(stats)


def signal_overlap(a: list[EntrySignal], b: list[EntrySignal]) -> dict:
    sa = {(s.bar_idx, s.side) for s in a}
    sb = {(s.bar_idx, s.side) for s in b}
    ba = {s.bar_idx for s in a}
    bb = {s.bar_idx for s in b}
    inter = sa & sb
    union = sa | sb
    return {"same_bar_same_side": len(inter),
            "jaccard_bar": len(ba & bb) / max(1, len(ba | bb)),
            "jaccard_signal": len(inter) / max(1, len(union))}


def standalone(bars: list[Bar], signals: list[EntrySignal], cfg: LabConfig,
               level: str = "E0") -> dict:
    r = run(bars, signals, cfg, level, "BOTH")
    attached = _attach_exit_idx(r)
    m = summarize(r.layer_stats, r.counts.get("equity", cfg.initial_cash),
                  cfg.initial_cash)
    series = trade_pnl_series(r.layer_stats, len(bars))
    return {"ev": ev_of(r), "summary": m, "counts": r.counts,
            "fees": r.ledger.fees, "result": r, "series": series,
            "exit_attached": attached}


def combine(c1: dict, cand: dict, w0: float, rho_gate: float = 0.4) -> dict:
    """Additive CORE combination (shared-capital interaction NOT modelled;
    assumption stated, S07 lesson: never assume additivity silently).

    SCREENING-ONLY reference. Raw combined EV must not enter evidence gates
    (R6-F2: use pooled_evidence_normalized for cross-asset pooling). The rho
    independence read carries a sample gate (R6-F3): ``rho_decision`` is
    PASS/FAIL/INCONCLUSIVE and INCONCLUSIVE is never an independent PASS.
    """
    n = max(len(c1["series"]), len(cand["series"]))
    rho = pearson(c1["series"] + [0.0] * (n - len(c1["series"])),
                  cand["series"] + [0.0] * (n - len(cand["series"])))
    gate = correlation_gate(c1["series"], cand["series"], rho_gate)
    ev = c1["ev"] + cand["ev"]
    return {"combined_ev": ev, "terminal_multiple": (w0 + ev) / w0, "rho": rho,
            "rho_decision": gate["decision"], "rho_gate": gate,
            "assumption": "additive EV, no shared-capital interaction modelled; "
                          "SCREENING ONLY — raw pooled EV banned from evidence gates"}


def regime_table(bars: list[Bar], signals: list[EntrySignal], horizon: int = 20,
                 ) -> dict[str, dict]:
    """Signal-level ex-post EV by causal entry regime (engine-independent).

    Signals carry GLOBAL bar_idx; they are mapped to positions in `bars`, so
    this is correct on slices too (identity map when idx is positional)."""
    pos_of = {b.idx: p for p, b in enumerate(bars)}
    agg: dict[str, list[float]] = defaultdict(list)
    n = len(bars)
    for s in signals:
        if s.bar_idx not in pos_of:
            continue
        p = pos_of[s.bar_idx]
        reg = classify_stage(bars, p).value
        x = min(p + horizon, n - 1)
        pnl = (bars[x].close - bars[p].close) if s.side == "LONG" else \
            (bars[p].close - bars[x].close)
        agg[reg].append(pnl)
    return {r: {"n": len(v), "ev_proxy": sum(v),
                "mean": sum(v) / len(v)} for r, v in sorted(agg.items())}


def cost_stress(bars: list[Bar], signals: list[EntrySignal], cfg: LabConfig,
                mult: float) -> dict:
    stressed = dataclasses.replace(
        cfg, costs=dataclasses.replace(
            cfg.costs, fee_bps=cfg.costs.fee_bps * mult,
            slippage_bps=cfg.costs.slippage_bps * mult))
    r = run(bars, signals, stressed, "E0", "BOTH")
    # EV measured against the SAME initial cash (costs are the stressor).
    return {"mult": mult,
            "ev": r.ledger.wallet + r.counts.get("mtm", 0.0) - cfg.initial_cash,
            "fees": r.ledger.fees}


def ablation_check(bars: list[Bar], signals: list[EntrySignal],
                   cfg: LabConfig) -> dict:
    out = run_ablation(bars, signals, cfg, side_filter="BOTH")
    return {lvl: out[lvl]["ev"] for lvl in
            ("E0", "E1", "E2", "E3", "E4", "E5", "E6", "E7")}


def untouched_holdout(bars_holdout: list[Bar], signals_holdout: list[EntrySignal],
                      cfg: LabConfig) -> dict:
    """SINGLE-LOOK untouched evaluation. Call exactly once per candidate."""
    return standalone(bars_holdout, signals_holdout, cfg, level="E0")
