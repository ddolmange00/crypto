"""config/strategies.py — 전략 번들 선언 레지스트리 (S1, 2026-07-02).

설계 SSOT = flow/STRATEGY_LAYER_DESIGN.md (§1 계약 · §1.5 발화 3모드 · §3 초기 로스터).
대표님 도리: 전략 = {엔진셋 + 시장상황 조건 + 진입/사이징/관리 정책} 번들, **default ON** —
OFF(DISABLED_MAINTENANCE)는 성과부진/업그레이드 정비 중 *일시* 상태만('검증 후 켜기' 게이트 금지).

S1 = 선언만(소비자 0 — 무해). 소비 배선: S2(scan resolve — E-fire 소속판정·R-fire 라우팅·태깅),
S3(regime_condition 판정), S4(gate/sizing/manage 주입), S5(귀속), S7(S-fire K-of-N 합성).
env 플래그 신설 금지 — 전략 파라미터는 전부 spec 필드(explicit env 는 trading_modes override rule 로 우선).

엔진 이름 = **논리명**(engine_roster.live_engine_logical_names / engine_lifecycle 와 동일 어휘 —
PRESETS 의 클래스명이 아님). 정합은 tests/test_strategy_registry.py 가 roster 대조로 강제.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, FrozenSet, List, Mapping, Optional, Tuple

# ── lifecycle 상태 (engine_lifecycle 어휘 미러 — 정비용 on/off) ──────────────
STRATEGY_ACTIVE = "ACTIVE"
STRATEGY_DISABLED_MAINTENANCE = "DISABLED_MAINTENANCE"  # 성과부진/업그레이드 중 일시 OFF → 재-ON
VALID_STRATEGY_STATES = frozenset({STRATEGY_ACTIVE, STRATEGY_DISABLED_MAINTENANCE})

VALID_STYLES = frozenset({"scalp", "day", "swing"})  # trade_style_policy 3-tier 어휘

# trend_phase.py 국면 어휘 (2026-06-30 반창고 수술 산출 — 8라벨)
VALID_PHASES = frozenset({
    "accumulation", "markup", "distribution", "markdown_early",
    "markdown_mid", "capitulation", "bottoming", "undetermined",
})


@dataclass(frozen=True)
class RegimeCond:
    """적용 시장상황 — 전부 기존 관측기 소비(신규 관측기 금지). None = 조건 없음(항상 참).

    trend_phase_alignment=True: phase_bias 부호와 신호 side 가 정합할 때만(순국면 강제 —
    역국면 dip 진입 차단, 냉정진단 HARD_SL −49.5R 직격). 판정 로직은 S3 소비층.
    """
    trend_phase_alignment: Optional[bool] = None
    trend_phase_stages: Optional[FrozenSet[str]] = None   # VALID_PHASES 부분집합
    macro_states: Optional[FrozenSet[str]] = None          # {"on","neutral","off"}
    vol_states: Optional[FrozenSet[str]] = None            # {"calm","normal","elevated","panic"}


@dataclass(frozen=True)
class EntryCond:
    """진입 조건 delta — 전략이 허용하는 진입 방식만 통과(그 외 SEQ/시나리오는 이 전략 소속으로 발화 불가)."""
    seq_modes: Optional[FrozenSet[str]] = None        # {"ENTER_NOW","ENTER_LIMIT","QUEUE_PULLBACK"}
    min_rr: Optional[float] = None                     # 전략 자체 RR 하한(전역 게이트보다 엄격한 쪽만 유효)
    scenario_types: Optional[FrozenSet[str]] = None    # zone_scenario ST_* 라벨


@dataclass(frozen=True)
class SizingCond:
    """사이징 정책 — 기존 grade_sizing/kelly 곡선 위의 전략 delta."""
    grade_curve: str = "default"                       # "default" | "scout_only"(탐사 강제 0.25×)
    kelly_fraction: Optional[float] = None             # None = 전역(half-Kelly)
    max_concurrent: Optional[int] = None               # 전략 내 동시 포지션 캡(None=전역 캡만)


@dataclass(frozen=True)
class ManageCond:
    """관리/청산 정책 — style 기본값 위의 전략 delta(프로파일 이름만 선언, 해석은 S4)."""
    tp_profile: Optional[str] = None
    trail_profile: Optional[str] = None


@dataclass(frozen=True)
class FireCond:
    """S-fire(전략 합성 발화, §1.5) 선언 — None 이면 이 전략은 E-fire 전용.

    k_of_n: 엔진셋 중 K개가 같은 심볼·같은 side 로 동시 신호 시 전략이 직접 발화.
    lookback_cycles: 합의 판정에 포함할 직전 스캔 사이클 수(0=동일 사이클만 — lookahead 없음).
    """
    k_of_n: Optional[int] = None
    lookback_cycles: int = 0


@dataclass(frozen=True)
class StrategySpec:
    strategy_id: str
    label: str
    engines: FrozenSet[str]                # 논리명. catchall(전략R)만 빈 셋 허용
    regime_condition: RegimeCond = field(default_factory=RegimeCond)
    trade_style: str = "day"
    entry_condition: EntryCond = field(default_factory=EntryCond)
    gate_overrides: Mapping[str, float] = field(default_factory=dict)  # threshold_resolver 키 (S4)
    sizing_policy: SizingCond = field(default_factory=SizingCond)
    manage_policy: ManageCond = field(default_factory=ManageCond)
    fire: FireCond = field(default_factory=FireCond)
    state: str = STRATEGY_ACTIVE           # ⭐ default ACTIVE(도리) — OFF 는 정비용 일시
    priority: int = 50                     # 복수 전략 동시 소속 시 소유권 tie-break(높을수록 우선)
    is_catchall: bool = False              # 전략R 전용 — 무소속 엔진 신호 흡수(R-fire)


# ── 초기 로스터 (STRATEGY_LAYER_DESIGN §3 — 냉정진단 데이터가 정한 구성) ──────
_BREAKOUT_RETEST_ENGINE_NAMES = frozenset({
    # SSOT = engine/observe/analysis/zone_scenario._BREAKOUT_RETEST_ENGINES (S1 시점 사본 —
    # drift 는 tests/test_strategy_registry.py 가 원본 대조로 차단)
    "DonchianVolumeBreakout", "SessionRangeBreakout", "RangeBreakout",
    "AscendingTriangle", "SymmetricalTriangle",
    "BullFlag", "FallingWedge", "CupAndHandle",
    "DoubleBottom", "InverseHeadAndShoulders",
})

STRATEGIES: Dict[str, StrategySpec] = {
    "A_pullback_swing": StrategySpec(
        strategy_id="A_pullback_swing",
        label="전략A — 순국면 눌림목 스윙",
        engines=frozenset({"TrendPullback", "FibonacciPullback", "SupportDipLong", "VWAPReclaim"}),
        regime_condition=RegimeCond(trend_phase_alignment=True),  # 역국면 dip 차단(−49.5R 직격)
        trade_style="swing",
        entry_condition=EntryCond(seq_modes=frozenset({"QUEUE_PULLBACK"}), min_rr=1.3),
        priority=60,
    ),
    "B_breakout_day": StrategySpec(
        strategy_id="B_breakout_day",
        label="전략B — 추세초입 breakout-retest 데이",
        engines=_BREAKOUT_RETEST_ENGINE_NAMES,
        regime_condition=RegimeCond(
            trend_phase_alignment=True,
            trend_phase_stages=frozenset({"markup", "bottoming", "markdown_early", "markdown_mid"}),
        ),
        trade_style="day",
        entry_condition=EntryCond(scenario_types=frozenset({
            "breakout-retest", "breakdown-short",
        })),
        priority=55,
    ),
    "Z_counter_extreme_fade": StrategySpec(
        strategy_id="Z_counter_extreme_fade",
        label="전략Z — counter-extreme fade (정비중: paper −12R, 국면조건 결합 업그레이드 대기)",
        engines=frozenset({"FearGreedExtreme", "LongShortRatioExtreme", "MaxPainPin"}),
        trade_style="scalp",
        state=STRATEGY_DISABLED_MAINTENANCE,  # 성과부진 일시 OFF — 개선 후 재-ON(정비용, 승격게이트 아님)
        priority=40,
    ),
    "R_research": StrategySpec(
        strategy_id="R_research",
        label="전략R — 탐사(무소속 신호 흡수, R-fire)",
        engines=frozenset(),                   # catchall — 동적 여집합
        trade_style="scalp",
        sizing_policy=SizingCond(grade_curve="scout_only", max_concurrent=1),
        priority=10,
        is_catchall=True,
    ),
}


# ── 조회/판정 헬퍼 (S2+ 소비 계약) ───────────────────────────────────────────
def get_strategy(strategy_id: str) -> Optional[StrategySpec]:
    return STRATEGIES.get(strategy_id)


def active_strategies() -> List[StrategySpec]:
    """ACTIVE 전략(우선순위 내림차순). catchall 포함."""
    return sorted(
        (s for s in STRATEGIES.values() if s.state == STRATEGY_ACTIVE),
        key=lambda s: -s.priority,
    )


def strategies_for_engine(engine_logical_name: str) -> List[StrategySpec]:
    """엔진이 소속된 ACTIVE 전략들(priority 내림차순) — E-fire 소유권 판정(§1.5 규칙 1)."""
    return [s for s in active_strategies() if engine_logical_name in s.engines]


def catchall_strategy() -> Optional[StrategySpec]:
    """R-fire 흡수 전략(ACTIVE 인 catchall). 없으면 None(무소속 신호는 drop — 비권장 구성)."""
    for s in active_strategies():
        if s.is_catchall:
            return s
    return None


def assigned_engines() -> FrozenSet[str]:
    """어느 ACTIVE 전략이든 소속된 엔진 논리명 전체(=R-fire 여집합 판정용)."""
    out: set = set()
    for s in active_strategies():
        out |= s.engines
    return frozenset(out)


def resolve_signal_owner(engine_logical_name: str) -> Tuple[Optional[str], str]:
    """E/R-fire 소속판정(§1.5 규칙 1·3) — (strategy_id|None, fire_mode "E"|"R").

    소속 ACTIVE 전략 있으면 priority 최상위가 소유(E-fire). 무소속이면 catchall(전략R)로
    R-fire. catchall 도 정비중이면 (None, "R") — 소비층은 태깅만 하고 drop 하지 않는다(S2 계약).
    """
    owners = strategies_for_engine(engine_logical_name)
    if owners:
        return owners[0].strategy_id, "E"
    r = catchall_strategy()
    return (r.strategy_id if r else None), "R"


def validate_registry() -> List[str]:
    """선언 무결성 검사 — 위반 문자열 목록 반환(빈 리스트 = 정상). 테스트가 강제."""
    errors: List[str] = []
    for sid, s in STRATEGIES.items():
        if sid != s.strategy_id:
            errors.append(f"{sid}: 키≠strategy_id({s.strategy_id})")
        if s.state not in VALID_STRATEGY_STATES:
            errors.append(f"{sid}: 무효 state {s.state}")
        if s.trade_style not in VALID_STYLES:
            errors.append(f"{sid}: 무효 style {s.trade_style}")
        if not s.engines and not s.is_catchall:
            errors.append(f"{sid}: catchall 아닌데 engines 빈 셋")
        if s.is_catchall and s.engines:
            errors.append(f"{sid}: catchall 은 engines 를 선언하지 않는다(동적 여집합)")
        rc = s.regime_condition
        if rc.trend_phase_stages is not None and not rc.trend_phase_stages <= VALID_PHASES:
            errors.append(f"{sid}: 무효 phase {sorted(rc.trend_phase_stages - VALID_PHASES)}")
        if s.fire.k_of_n is not None:
            if s.fire.k_of_n < 2 or s.fire.k_of_n > len(s.engines):
                errors.append(f"{sid}: k_of_n({s.fire.k_of_n}) 은 2..len(engines) 여야")
            if s.fire.lookback_cycles < 0:
                errors.append(f"{sid}: lookback_cycles 음수 금지(lookahead 방지 계약)")
    catchalls = [s for s in STRATEGIES.values() if s.is_catchall]
    if len(catchalls) > 1:
        errors.append(f"catchall 전략이 {len(catchalls)}개 — 1개만 허용")
    return errors
