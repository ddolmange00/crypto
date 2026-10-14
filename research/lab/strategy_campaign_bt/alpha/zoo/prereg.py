"""Alpha Zoo Phase 1 preregistration — FROZEN.

Five families, one minimal-hypothesis candidate each. No indicator/parameter
brute force: every number below is a single declared setting with a stated
minimal reason (round conventional horizon, symmetry, or engine compatibility),
never picked by scanning results. Results are RESEARCH/PROVISIONAL until
C-E1 production parity + multi-regime dataset land.

Common execution contract (comparability, not tuning): all Zoo signals run
through the SAME E0-equivalent engine (2ATR stop, 2R target, anchor
invalidation, 50-bar cooldown, qty 1.0). "Horizon" in the Matrix is MEASURED
mean holding bars, never a tuned exit.

Phase-1 research verdict (provisional, NOT acceptance):
  ALIVE: TEST solo-portfolio EV>0 AND |rho vs C-E1|<0.4 (TV series) AND
         pooled-TV 2x-cost EV>0 AND total trades>=MIN_TRADES AND no single
         regime owns >80% of |EV| on TEST regime proxy.
  WEAK:  meets 3 of the 5.
  DEAD + WHY: otherwise. Every verdict is permanent in the Zoo ledger.
1000% is a research direction, never a criterion or target.
"""
from __future__ import annotations

from dataclasses import dataclass, field

PREREG_VERSION = "zoo-phase1-v1"
STATUS_LABEL = "RESEARCH/PROVISIONAL"
MIN_TRADES = 20
RHO_GATE = 0.4
REGIME_CONCENTRATION_CAP = 0.8


@dataclass(frozen=True)
class ZooSpec:
    zid: str
    family: str
    name: str
    hypothesis: str
    params: tuple[tuple[str, object], ...]
    invalidation: str
    version: str = PREREG_VERSION


ZOO_REGISTRY: tuple[ZooSpec, ...] = (
    ZooSpec(
        "Z1", "Trend/Momentum", "donchian40-break",
        "A close beyond the 40-bar extreme close extends as trapped "
        "counter-trend stops fuel continuation; no pullback precondition, so "
        "the trigger set differs structurally from C-E1 resume.",
        (("lookback", 40),),
        "Opposite 20-bar extreme on the traded asset (anchor); engine-executed."),
    ZooSpec(
        "Z2", "Breakout/Vol-Expansion", "squeeze5-break20",
        "Breakouts that follow a >=5-bar volatility squeeze (20-bar range < "
        "0.5x median of prior 60) expand further than cold breaks; the squeeze "
        "duration requirement separates Z2 from plain channel breaks.",
        (("look", 20), ("med_win", 60), ("ratio", 0.5), ("min_squeeze", 5)),
        "Squeeze midpoint on the traded asset (anchor); engine-executed."),
    ZooSpec(
        "Z3", "Mean-Reversion/Exhaustion", "range60-edge-fade",
        "In a balanced 60-bar range with no fresh extreme for 20 bars, the "
        "first touch of a Donchian edge with a reclaim close fades back toward "
        "balance; a close beyond the edge invalidates balance itself.",
        (("range_win", 60), ("quiet_win", 20)),
        "Close beyond the faded edge (+eps buffer); engine-executed."),
    ZooSpec(
        "Z4", "Cross-Asset Lead-Lag/RS", "btc-lead3",
        "BTC 15m extremes lead ETH/SOL/XRP by up to 3 bars during co-movement; "
        "entering the lagging asset in the BTC direction harvests the lag. "
        "Cross-asset reads use same-ts closed bars only (frozen calendar-aligned "
        "data, verified on load).",
        (("leader", "BTCUSDT"), ("lead_look", 20), ("max_lag", 3)),
        "Lagging asset's own opposite 20-bar extreme (anchor; thesis-level BTC "
        "reversal is approximated — stated limitation)."),
    ZooSpec(
        "Z5", "Crash/Recovery", "exhaustion-reversal",
        "A SHOCK-stage bar with range > 2.5x its 20-bar median range marks "
        "forced/exhaustion flow; fading its close captures the snap-back that "
        "plain shock-fades (any SHOCK bar) dilute.",
        (("med_win", 20), ("range_mult", 2.5)),
        "Shock extreme beyond entry (+eps buffer); engine-executed."),
)


def params_hash() -> str:
    import hashlib
    import json
    canon = json.dumps(
        [{"zid": s.zid, "family": s.family, "params": list(s.params),
          "version": s.version} for s in ZOO_REGISTRY], sort_keys=True)
    return hashlib.sha256(canon.encode()).hexdigest()


def get(zid: str) -> ZooSpec:
    for s in ZOO_REGISTRY:
        if s.zid == zid:
            return s
    raise KeyError(zid)
