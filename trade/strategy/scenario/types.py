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

# ⑤-P4: scenario_type → 출구관리 archetype 분류 (record-only observe SSOT). 신규 수학 0 — ST_* 라벨 grouping.
# 출구머신(trail/time-stop/BE) 라우팅 *관측*에 쓰는 archetype 좌표 — 실액션 무관. 미인식/빈값 → MR_BOUNCE 폴백.
ARCH_BREAKOUT_RETEST = "breakout_retest"
ARCH_MOMENTUM_BREAKDOWN = "momentum_breakdown"
ARCH_SWEEP_RECLAIM = "sweep_reclaim"
ARCH_MR_BOUNCE = "mr_bounce"
_ARCH_BY_SCENARIO_TYPE = {
    ST_BREAKOUT_RETEST_LONG: ARCH_BREAKOUT_RETEST,
    ST_SUPPORT_BREAKDOWN_SHORT: ARCH_MOMENTUM_BREAKDOWN,
    ST_SWEEP_RECLAIM_LONG: ARCH_SWEEP_RECLAIM,
    ST_SWEEP_RECLAIM_SHORT: ARCH_SWEEP_RECLAIM,
    ST_MEAN_REVERSION: ARCH_MR_BOUNCE,   # "" sentinel = zone부재/legacy 폴백
}


def archetype_for_scenario_type(scenario_type) -> str:
    """scenario_type → 출구 archetype. None/빈값/미인식 → MR_BOUNCE 보수 폴백(빈값=합법 MR sentinel)."""
    st = str(scenario_type or "").strip()
    return _ARCH_BY_SCENARIO_TYPE.get(st, ARCH_MR_BOUNCE)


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
    strategy_id: Optional[str] = None   # S2 전략층(2026-07-02): 소유 전략 귀속 키(§1.5)
    fire_mode: str = ""                 # "E"(엔진트리거·전략소유) | "R"(탐사) | "S"(합성, S7)
    consensus_size_mult: float = 1.0    # W2-S5(레버 #2): ρ̂-shrinkage 합의 사이즈 배수 carry(scan→fire→executor)
    tp2: Optional[float] = None         # W2-S7(H-7): TP2 확장좌표 SSOT — enqueue 시 enter1 앵커로 산출(zone_scenario.compute_tp2),
                                        #   refresh 재앵커 반영. None(구 큐 레코드/재시작 하위호환) = fire 가 fire-mark 앵커 폴백.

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
    "ARCH_BREAKOUT_RETEST",
    "ARCH_MOMENTUM_BREAKDOWN",
    "ARCH_SWEEP_RECLAIM",
    "ARCH_MR_BOUNCE",
    "archetype_for_scenario_type",
]
