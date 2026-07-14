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
ST_OWN_LEVEL = "own_level"   # ENTRY_ARCHITECTURE_REDESIGN 항목3: 엔진 자기좌표 진입(funnel 우회, 확증 fire)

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


# B5: 관측 패밀리 — 학습/funnel/리포트 집계 축 (exit archetype 과 평행, 진입 도면 성격)
OBS_FAMILY_SWEEP = "sweep"
OBS_FAMILY_LEVEL_RETEST = "level_retest"   # breakout_retest / breakdown (레벨 무효화 retest)
OBS_FAMILY_MR = "mr"
OBS_FAMILY_OWN_LEVEL = "own_level"
OBS_FAMILY_BREAKOUT_STOP = "breakout_stop"  # flag ON stop-entry builder (dormant 기본)


def is_sweep_scenario_type(scenario_type) -> bool:
    """B5: sweep_reclaim 라벨 여부 (관측·디스패치)."""
    st = str(scenario_type or "").strip()
    return st in (ST_SWEEP_RECLAIM_LONG, ST_SWEEP_RECLAIM_SHORT)


def observe_family_for_scenario_type(scenario_type) -> str:
    """scenario_type → 관측 패밀리 버킷 (cohort/funnel 분리용)."""
    st = str(scenario_type or "").strip()
    if st in (ST_SWEEP_RECLAIM_LONG, ST_SWEEP_RECLAIM_SHORT):
        return OBS_FAMILY_SWEEP
    if st in (ST_BREAKOUT_RETEST_LONG, ST_SUPPORT_BREAKDOWN_SHORT):
        return OBS_FAMILY_LEVEL_RETEST
    if st == ST_OWN_LEVEL:
        return OBS_FAMILY_OWN_LEVEL
    return OBS_FAMILY_MR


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
    trade_style: str = ""  # B1: 기본 빈값 — 조용한 scalp 금지. enqueue 전 resolve 필수.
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
    # A-D1: StrategySpec.manage_policy 이름 힌트만(해석·액션은 manage 층 A-E1). 빈값=무의견.
    manage_tp_profile: str = ""
    manage_trail_profile: str = ""
    # A-D1: 빌드 시 소비한 전략 min_rr 기록(게이트 통과분). None=의견 없음/미적용.
    strategy_min_rr: Optional[float] = None
    consensus_size_mult: float = 1.0    # W2-S5(레버 #2): ρ̂-shrinkage 합의 사이즈 배수 carry(scan→fire→executor)
    tp2: Optional[float] = None         # W2-S7(H-7): TP2 확장좌표 SSOT — enqueue 시 enter1 앵커로 산출(zone_scenario.compute_tp2),
                                        #   refresh 재앵커 반영. None(구 큐 레코드/재시작 하위호환) = fire 가 fire-mark 앵커 폴백.
    confirm_level: Optional[float] = None   # Phase C: 확증 레벨(broken/own/enter1).
                                        # retest_reclaim 모드에서 candle reclaim 기준.
                                        # None=enter1 프록시(confirm.resolve_confirm_level).
    # ── PIPELINE_SKELETON Phase A 계약 (2026-07-14) ──
    # 도면 메타: SL/TP/leg 산정 권위=시나리오 공장. 전략은 strategy_id/fire_mode 의견만.
    # entry_mode: "limit"(retest) | "stop"(breakout) | "market"(reclaim 등). 미설정=""=레거시 미표기.
    # leg_policy: "single" | "scale_in"(역방향 평단) | "pyramid"(순방향 불타기). 미설정=""=enter2 유무로 추정.
    entry_mode: str = ""
    leg_policy: str = ""
    # Phase C (A-C1): 확증 모드 — "zone_touch" | "retest_reclaim" | ""(=derive from type/family).
    # SSOT 판정 = trade.strategy.scenario.confirm.resolve_confirm_mode
    confirm_mode: str = ""
    # B5 관측 분리 (record-only · 집계 축). 빈 값이면 consumer 가 scenario_type 으로 재유도 가능.
    exit_archetype: str = ""     # ARCH_* — 출구/학습 귀속
    observe_family: str = ""     # OBS_FAMILY_* — funnel/cohort 버킷 (sweep vs mr vs level_retest)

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
    "ST_OWN_LEVEL",
    "ARCH_BREAKOUT_RETEST",
    "ARCH_MOMENTUM_BREAKDOWN",
    "ARCH_SWEEP_RECLAIM",
    "ARCH_MR_BOUNCE",
    "OBS_FAMILY_SWEEP",
    "OBS_FAMILY_LEVEL_RETEST",
    "OBS_FAMILY_MR",
    "OBS_FAMILY_OWN_LEVEL",
    "OBS_FAMILY_BREAKOUT_STOP",
    "archetype_for_scenario_type",
    "is_sweep_scenario_type",
    "observe_family_for_scenario_type",
]
