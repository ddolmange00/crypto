"""Shared scenario contracts.

This module owns data shapes and state labels that are consumed across
analysis, execution, learning, and UI layers. Behaviorful queueing/firing stays
in ``engine.execute.execution``.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Optional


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
# SCENARIO_ARCHETYPE_REDESIGN §9 (2026-07-15): 강추세 continuation(동적 EMA 앵커) — MR 정적 S/R zone
# 부재(no_target_zone 67%) 원천 우회. side-symmetric(상승추세 눌림 long / 하락추세 반등 short).
ST_TREND_CONTINUATION_LONG = "trend_continuation_long"
ST_TREND_CONTINUATION_SHORT = "trend_continuation_short"
# TRADING_STRATEGY_SYSTEM_DESIGN §10 (2026-07-15): IMPULSE(구조없는 모멘텀/변동성 확장) — 돌파(구조레벨
# retest)와 구별(§2 "임펄스 ≠ 돌파"). 모멘텀-임펄스 엔진(MomentumBurst·VolatilityContraction·Scalp1m·
# LiquidityGap·FundingFlow·CrowdedSqueeze·Day5m·TrendInitiation)이 MR 폴백→no_target_zone 되는 마지막
# 누수 봉합. tight-stop(확장leg base) + measured-move TP. side-symmetric(모멘텀은 양방향).
ST_IMPULSE_LONG = "impulse_long"
ST_IMPULSE_SHORT = "impulse_short"
# TRADING_STRATEGY_SYSTEM_DESIGN §5·§7 (2026-07-15): 매물대 순수 — VPVR v2 볼륨노드(HVN 지지/저항) 반등.
# SL 참조=지지 HVN 너머/LVN 뒤, TP 참조=POC/반대 HVN(대표님 "매물대로 지지·손절 구간"). D자형(균형) 게이트.
ST_VPVR_BOUNCE_LONG = "vpvr_bounce_long"
ST_VPVR_BOUNCE_SHORT = "vpvr_bounce_short"

# ⑤-P4: scenario_type → 출구관리 archetype 분류 (record-only observe SSOT). 신규 수학 0 — ST_* 라벨 grouping.
# 출구머신(trail/time-stop/BE) 라우팅 *관측*에 쓰는 archetype 좌표 — 실액션 무관. 미인식/빈값 → MR_BOUNCE 폴백.
ARCH_BREAKOUT_RETEST = "breakout_retest"
ARCH_MOMENTUM_BREAKDOWN = "momentum_breakdown"
ARCH_SWEEP_RECLAIM = "sweep_reclaim"
ARCH_MR_BOUNCE = "mr_bounce"
ARCH_TREND_CONTINUATION = "trend_continuation"   # §9: 추세지속 진입(양방향) 출구 archetype
ARCH_IMPULSE = "impulse"   # §10: 모멘텀-임펄스 진입(양방향) 출구 archetype (tight-stop/measured-move/trail)
ARCH_VPVR_BOUNCE = "vpvr_bounce"   # §7: 매물대 노드 반등(양방향) 출구 archetype (mean-revert 계열)
_ARCH_BY_SCENARIO_TYPE = {
    ST_BREAKOUT_RETEST_LONG: ARCH_BREAKOUT_RETEST,
    ST_SUPPORT_BREAKDOWN_SHORT: ARCH_MOMENTUM_BREAKDOWN,
    ST_SWEEP_RECLAIM_LONG: ARCH_SWEEP_RECLAIM,
    ST_SWEEP_RECLAIM_SHORT: ARCH_SWEEP_RECLAIM,
    ST_TREND_CONTINUATION_LONG: ARCH_TREND_CONTINUATION,
    ST_TREND_CONTINUATION_SHORT: ARCH_TREND_CONTINUATION,
    ST_IMPULSE_LONG: ARCH_IMPULSE,
    ST_IMPULSE_SHORT: ARCH_IMPULSE,
    ST_VPVR_BOUNCE_LONG: ARCH_VPVR_BOUNCE,
    ST_VPVR_BOUNCE_SHORT: ARCH_VPVR_BOUNCE,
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
OBS_FAMILY_TREND_CONTINUATION = "trend_continuation"  # §9: 동적앵커 추세지속 진입(funnel 분리 집계)
OBS_FAMILY_IMPULSE = "impulse"  # §10: 모멘텀-임펄스 진입(funnel 분리 집계 — 돌파-retest 와 별도 버킷)
OBS_FAMILY_VPVR = "vpvr_bounce"  # §7: 매물대 노드 반등(funnel 분리). ⚠️비추세 family — p_win=revert prior(고WR 반등)

# ── sl_basis 라벨 SSOT (scenario/own-level 진입이 방출하는 SL 근거 라벨) ─────────────────────
# scenario fire(fire.py build_scenario_signal)는 구조(zone/own-level 자기좌표)가 SL/TP 좌표를 이미
# 확정하므로 아래 두 라벨 중 하나를 방출한다. 소비자(stops 의 stop_floor/structural carve-out ·
# SR/regime 게이트 면제 · executor structural skip)는 이 집합으로 "구조 SL 을 이미 소유한 진입"을
# 판정해 carve-out/면제를 적용한다(구조 SL 을 노이즈 floor/widen 이 덮거나 게이트가 재판정하면 안 됨).
# 2026-07-16 zone-funnel 폐기 후 구 단일 라벨 "zone_scenario" 를 own_level/scenario_structural 로 분화 —
# 소비자 리터럴 하드코딩 대신 이 SSOT 로 이원화 제거(§6). fire.py 방출부도 아래 두 상수를 참조.
SL_BASIS_OWN_LEVEL = "own_level"
SL_BASIS_SCENARIO_STRUCTURAL = "scenario_structural"
# legacy: 2026-07-16 이전(zone-funnel 시절) scenario 진입은 단일 라벨 "zone_scenario" 를 방출했다.
# 신규 방출은 위 두 라벨만 쓰지만(fire.py), carve-out 소비자(stops.stop_floor/structural_stop·
# regime_side_gate·support_resistance_gate·executor)는 SCENARIO_SL_BASIS 멤버십으로 "구조 SL 을
# 이미 소유한 진입"을 판정한다. 재시작 복원 큐/구 레코드에 남은 "zone_scenario" 도 동일 보호(floor/
# override skip)를 받도록 하위호환 유지 — carve-out 은 **보호 방향**(구조 SL 보존)이라 과대적용 위험 없음.
SL_BASIS_ZONE_SCENARIO_LEGACY = "zone_scenario"
SCENARIO_SL_BASIS = frozenset({
    SL_BASIS_SCENARIO_STRUCTURAL,
    SL_BASIS_OWN_LEVEL,
    SL_BASIS_ZONE_SCENARIO_LEGACY,
})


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
    if st in (ST_TREND_CONTINUATION_LONG, ST_TREND_CONTINUATION_SHORT):
        return OBS_FAMILY_TREND_CONTINUATION
    if st in (ST_IMPULSE_LONG, ST_IMPULSE_SHORT):
        return OBS_FAMILY_IMPULSE
    if st in (ST_VPVR_BOUNCE_LONG, ST_VPVR_BOUNCE_SHORT):
        return OBS_FAMILY_VPVR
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
    # ── OWNER_TRADING_LIFECYCLE Phase B/C (2026-07-15) ──
    # entry_band1/2: {best, worst, weight} — 점 enter1/enter2 는 band 대표값(하위 호환).
    entry_band1: Optional[Dict[str, Any]] = None
    entry_band2: Optional[Dict[str, Any]] = None
    force_at_edge: bool = True          # band_worst 도달 시 강제 진입
    wait_better_policy: str = "soft"    # soft | off
    # InvalidationSpec 직렬화(price_stop=structural_sl 권위 유지)
    invalidation: Optional[Dict[str, Any]] = None
    # B3: 2차 포함 band_worst 보수 plan RR (사이징·대시보드)
    plan_rr_at_full_fill_worst: Optional[float] = None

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
    "ST_TREND_CONTINUATION_LONG",
    "ST_TREND_CONTINUATION_SHORT",
    "ST_IMPULSE_LONG",
    "ST_IMPULSE_SHORT",
    "ST_VPVR_BOUNCE_LONG",
    "ST_VPVR_BOUNCE_SHORT",
    "ARCH_BREAKOUT_RETEST",
    "ARCH_MOMENTUM_BREAKDOWN",
    "ARCH_SWEEP_RECLAIM",
    "ARCH_MR_BOUNCE",
    "ARCH_TREND_CONTINUATION",
    "ARCH_IMPULSE",
    "ARCH_VPVR_BOUNCE",
    "OBS_FAMILY_SWEEP",
    "OBS_FAMILY_LEVEL_RETEST",
    "OBS_FAMILY_MR",
    "OBS_FAMILY_OWN_LEVEL",
    "OBS_FAMILY_BREAKOUT_STOP",
    "OBS_FAMILY_TREND_CONTINUATION",
    "OBS_FAMILY_IMPULSE",
    "OBS_FAMILY_VPVR",
    "SL_BASIS_OWN_LEVEL",
    "SL_BASIS_SCENARIO_STRUCTURAL",
    "SL_BASIS_ZONE_SCENARIO_LEGACY",
    "SCENARIO_SL_BASIS",
    "archetype_for_scenario_type",
    "is_sweep_scenario_type",
    "observe_family_for_scenario_type",
]
