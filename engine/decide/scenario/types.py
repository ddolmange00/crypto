"""Shared scenario contracts.

This module owns data shapes and state labels that are consumed across
analysis, execution, learning, and UI layers. Behaviorful queueing/firing stays
in ``engine.execute.execution``.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Optional


# Queue states.
WATCH = "WATCH"
APPROACH_CONFIRM = "APPROACH_CONFIRM"
ENTER_1 = "ENTER_1"
ENTER_2 = "ENTER_2"
MANAGE = "MANAGE"
ABORT = "ABORT"

# Named-scenario intermediate states.
BROKEN = "BROKEN"
RETESTING = "RETESTING"
RECLAIMED = "RECLAIMED"

# Abort reasons.
INVALIDATED = "invalidated"
RUNAWAY = "runaway"
EXPIRED = "expired"

# Scenario type labels.
ST_MEAN_REVERSION = ""
ST_BREAKOUT_RETEST_LONG = "breakout_retest_long"
ST_SUPPORT_BREAKDOWN_SHORT = "support_breakdown_short"
ST_SWEEP_RECLAIM_LONG = "sweep_reclaim_long"
ST_SWEEP_RECLAIM_SHORT = "sweep_reclaim_short"


@dataclass
class ZoneScenario:
    """Absolute zone-entry scenario coordinates produced by the Scenario layer."""

    symbol: str
    side: str
    engine: str
    enqueue_ts: str
    target_lo: float
    target_hi: float
    atr: float
    enter1: float
    structural_sl: float
    tp: float
    state: str = WATCH
    scenario_type: str = ST_MEAN_REVERSION
    enter2: Optional[float] = None
    density: int = 0
    room_sufficient: bool = False
    room_fav_r: Optional[float] = None
    trade_style: str = "scalp"
    ttl_min: float = 0.0
    decision_id: str = ""
    scenario_id: str = ""
    last_transition_ts: str = ""
    conviction: float = 0.0
    entry_evidence: float = 0.0   # ④-B: 통합 진입증거 headline(record-only, conviction 평행 — 미소비)
    n_bases: int = 0
    analysis_score: int = 55
    analysis_score_raw: int = 55   # ④-D′: A' tilt 前 엔진 raw score(학습 귀속 분리용)
    regime_verdict: str = ""
    regime_block_reasons: list = field(default_factory=list)
    btc_thesis_aligned: Optional[bool] = None
    elig_verdict: str = ""
    elig_engine_net_r: Optional[float] = None
    elig_strength: float = 0.0

    def as_dict(self) -> dict:
        return asdict(self)


__all__ = [
    "ZoneScenario",
    "WATCH",
    "APPROACH_CONFIRM",
    "ENTER_1",
    "ENTER_2",
    "MANAGE",
    "ABORT",
    "BROKEN",
    "RETESTING",
    "RECLAIMED",
    "INVALIDATED",
    "RUNAWAY",
    "EXPIRED",
    "ST_MEAN_REVERSION",
    "ST_BREAKOUT_RETEST_LONG",
    "ST_SUPPORT_BREAKDOWN_SHORT",
    "ST_SWEEP_RECLAIM_LONG",
    "ST_SWEEP_RECLAIM_SHORT",
]
