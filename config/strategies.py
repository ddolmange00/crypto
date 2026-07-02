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


# ── S3: regime_condition 판정 (STRATEGY_LAYER_DESIGN §5.5) ────────────────────
@dataclass(frozen=True)
class RegimeCtx:
    """소유권 판정용 시장상황 스냅샷 — 전부 기존 관측기 산출물(신규 계산 0).

    trend_phase: TrendPhaseState(engine/observe/regime/trend_phase.py) 또는 None(미산출).
    macro_state: "on"/"neutral"/"off"(MarketSnapshot.regime) — 미상은 None.
    vol_state:   "calm"/"normal"/"elevated"/"panic" — "unknown"/미상은 None.
    """
    side: str = ""                      # "long" | "short" (신호 방향 — alignment 판정 입력)
    trend_phase: Optional[object] = None
    macro_state: Optional[str] = None
    vol_state: Optional[str] = None


def regime_ctx_from_snapshot(snapshot: object, side: str) -> RegimeCtx:
    """MarketSnapshot → RegimeCtx (duck-typed getattr — engine import 0, config 순수성 유지).

    관측불가 정규화: macro/vol 빈값·"unknown" → None (판정기의 fail-open 규칙과 정합).
    """
    macro = str(getattr(snapshot, "regime", "") or "").strip().lower()
    vol = str(getattr(snapshot, "vol_state", "") or "").strip().lower()
    return RegimeCtx(
        side=str(side or "").strip().lower(),
        trend_phase=getattr(snapshot, "trend_phase", None),
        macro_state=macro if macro in ("on", "neutral", "off") else None,
        vol_state=vol if vol in ("calm", "normal", "elevated", "panic") else None,
    )


# alignment 역국면 판정 = 국면 *라벨*의 base-bias 부호(trend_phase._PHASE_BASE_BIAS 의미론,
# |base|≥0.3 데드밴드 — 임계 신설 0). ⚠️ conf-스케일된 phase_bias(favored props)를 쓰지 않는 이유
# (quant 검수 S2-1, 2026-07-02): bias=base×conf 라 저신뢰(conf 0.4) markdown_early 가 −0.28 로
# ±0.3 데드밴드를 빠져나가 *정확히 목표 실패모드*(저신뢰 하락초입 dip-long)가 강등을 회피 +
# conf 비단조(S2-2)로 국면경계 flapping. 전략 소속(번들 계약)은 라벨 의미론이 옳고, conf 연속성은
# 사이징 채널(trend_phase_size)의 몫. capitulation(base −0.1)·distribution(+0.1)·accumulation(0)은
# 데드밴드 미만 = 비역국면(낙하칼 롱 보류는 support_dip 2-state + 사이징 채널 담당 — 문서화된 통과).
# drift 가드: tests/test_strategy_registry.py 가 _PHASE_BASE_BIAS 원본과 대조.
_LONG_COUNTER_PHASES = frozenset({"markdown_early", "markdown_mid"})   # base ≤ −0.3(숏우호)
_SHORT_COUNTER_PHASES = frozenset({"markup", "bottoming"})             # base ≥ +0.3(롱우호)


def regime_condition_met(cond: RegimeCond, ctx: RegimeCtx) -> Tuple[bool, Tuple[str, ...]]:
    """전략 regime_condition × 현재 시장상황 → (충족 여부, 불충족 사유들). 순수·결정론.

    규칙(§5.5 — 실패 사유는 전부 누적해 반환, 첫 실패 단락 없음 → journal 가시성):
    - 필드 None = 조건 없음(통과).
    - trend_phase_alignment=True: *역국면일 때만* 실패 — 국면 라벨 기반(long×markdown_early/mid,
      short×markup/bottoming — 위 counter 셋, conf 무관). trend_phase 미산출·side 미상·중립 국면 =
      통과(fail-open — 역국면임을 입증 못하면 억제하지 않는다).
    - trend_phase_stages: 현재 phase ∈ stages. 미산출은 "undetermined" 라벨로 흡수(스펙이 명시적으로
      undetermined 를 포함해야만 통과 — 국면 한정 전략의 allowlist 의미론 보존).
    - macro_states / vol_states: 현재값 ∈ 셋. 관측불가(None) = 통과(fail-open).
    """
    reasons: list = []
    tp = ctx.trend_phase

    if cond.trend_phase_alignment:
        side = ctx.side
        if tp is not None and side in ("long", "short"):
            phase = str(getattr(tp, "phase", "") or "")
            counter = (
                (side == "long" and phase in _LONG_COUNTER_PHASES)
                or (side == "short" and phase in _SHORT_COUNTER_PHASES)
            )
            if counter:
                reasons.append(
                    f"alignment: {side} vs phase={phase}"
                    f"(bias={getattr(tp, 'phase_bias', '?')}) 역국면"
                )

    if cond.trend_phase_stages is not None:
        phase = str(getattr(tp, "phase", "") or "") if tp is not None else ""
        phase = phase or "undetermined"
        if phase not in cond.trend_phase_stages:
            reasons.append(f"stage: {phase} ∉ {sorted(cond.trend_phase_stages)}")

    if cond.macro_states is not None and ctx.macro_state is not None:
        if ctx.macro_state not in cond.macro_states:
            reasons.append(f"macro: {ctx.macro_state} ∉ {sorted(cond.macro_states)}")

    if cond.vol_states is not None and ctx.vol_state is not None:
        if ctx.vol_state not in cond.vol_states:
            reasons.append(f"vol: {ctx.vol_state} ∉ {sorted(cond.vol_states)}")

    return (not reasons), tuple(reasons)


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


def resolve_signal_owner(
    engine_logical_name: str,
    regime_ctx: Optional[RegimeCtx] = None,
) -> Tuple[Optional[str], str]:
    """E/R-fire 소속판정(§1.5 규칙 1·3) — (strategy_id|None, fire_mode "E"|"R").

    소속 ACTIVE 전략 중 **regime_condition 충족**(S3) 전략이 있으면 priority 최상위가 소유(E-fire).
    전멸(무소속 또는 전 소속 전략 국면 불충족 — 예: 역국면 dip 의 전략A)이면 catchall(전략R)로
    R-fire 강등(신호는 살리고 위험은 scout 사이즈로 캡 — §1.5 규칙 3). catchall 도 정비중이면
    (None, "R") — 소비층은 태깅만 하고 drop/강등하지 않는다(S2 계약·§6 빈 레지스트리 parity).

    regime_ctx=None 이면 국면 필터 없이 소속만 판정(S2 동작 보존 — ctx 조립 불가 호출부 호환).
    """
    owners = strategies_for_engine(engine_logical_name)
    if regime_ctx is not None:
        owners = [
            s for s in owners
            if regime_condition_met(s.regime_condition, regime_ctx)[0]
        ]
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
