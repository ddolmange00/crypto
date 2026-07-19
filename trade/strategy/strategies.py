"""trade/strategy/strategies.py — 전략 번들 선언 레지스트리 (S1, 2026-07-02 · W2-S2 이주).

설계 SSOT = flow/04_strategy/structure.md (§1 계약 · §1.5 발화 3모드 · §3 초기 로스터).
대표님 도리: 전략 = {엔진셋 + 시장상황 조건 + 진입/사이징/관리 정책} 번들, **default ON** —
OFF(DISABLED_MAINTENANCE)는 성과부진/업그레이드 정비 중 *일시* 상태만('검증 후 켜기' 게이트 금지).

소비 배선: S2(scan resolve — E-fire 소속·R-fire 라우팅·태깅), S3(regime), S4(gate/sizing),
S5(귀속), A-D1(시나리오 의견). **S7 하드 S-fire K-of-N = A-D2 폐기** — 합의=mixing.consensus_size_mult.
env 플래그 신설 금지 — 전략 파라미터는 전부 spec 필드(explicit env 는 trading_modes override rule 로 우선).

엔진 이름 = **논리명**(trade.strategy.registry.live_engine_logical_names / engine_lifecycle 와 동일
어휘 — PRESETS 의 클래스명이 아님). 정합은 tests/test_strategy_registry.py 가 roster 대조로 강제.
"""
from __future__ import annotations

import math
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

# macro/vol 관측 어휘 — regime_ctx_from_snapshot 정규화 셋과 동일(SSOT). validate_registry 가
# RegimeCond.macro_states/vol_states 선언을 이 셋으로 대조(deep-review S3: 오타 셋 = 영구 R 강등).
_VALID_MACRO_STATES = frozenset({"on", "neutral", "off"})
_VALID_VOL_STATES = frozenset({"calm", "normal", "elevated", "panic"})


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
    # 허용 진입모드 셋 — SSOT = _VALID_SEQ_MODES(4모드: ENTER_NOW/ENTER_LIMIT/
    # ENTER_LIMIT_CONSERVATIVE/QUEUE_PULLBACK). ⚠️라이브 소비는 §5.6 defer(현재 항상 통과).
    seq_modes: Optional[FrozenSet[str]] = None
    min_rr: Optional[float] = None                     # 전략 자체 RR 하한(전역 게이트보다 엄격한 쪽만 유효)
    scenario_types: Optional[FrozenSet[str]] = None    # zone_scenario ST_* 라벨


@dataclass(frozen=True)
class SizingCond:
    """사이징 정책 — 단일 Kelly(trade/entry) 위의 전략 delta(scout_only=탐사 캡 0.25× 계약)."""
    grade_curve: str = "default"                       # "default" | "scout_only"(탐사 강제 0.25×)
    kelly_fraction: Optional[float] = None             # None = 전역(half-Kelly)
    # 전략 내 같은 (strategy_id, trade_style) 동시 포지션 캡 — §1.5 규칙 3 "style별 동시 1개"
    # 의미론(S4 quant 검수 F4 로 단일화: 신호 style 은 엔진 소유라 전략R cap=1 = style별 각 1).
    max_concurrent: Optional[int] = None               # None=전역 캡만


@dataclass(frozen=True)
class ManageCond:
    """관리/청산 정책 — style 기본값 위의 전략 delta(프로파일 이름만 선언, 해석은 S4)."""
    tp_profile: Optional[str] = None
    trail_profile: Optional[str] = None


@dataclass(frozen=True)
class FireCond:
    """발화 모드 힌트 필드(역사 계약 유지).

    ⭐ A-D2 (2026-07-14) **하드 S-fire K-of-N 폐기**:
      · k_of_n / lookback_cycles 로 *별도 합성 발화 경로*를 만드는 설계는 **기각**.
      · 근거: (1) 전 전략 k_of_n=None 실측(33종) (2) 하드 K 게이트는 √N_eff breadth 를 깎아
        IR 캡(Grinold · research B-1) (3) 단일 주문경로 불변 — 전략 전용 발화기 금지
      · **합의 의도 승계 SSOT** = `trade.strategy.mixing.consensus_size_mult`(연속 사이즈 배수,
        하드게이트 아님 · W2-S5 라이브).
      · 선언 무결성: `validate_registry` 가 k_of_n is not None / lookback≠0 을 **에러**.
      · 필드 자체는 롤백·문서 호환용으로 남기되 **항상 None / 0 만 허용**.
    """
    k_of_n: Optional[int] = None          # A-D2: 반드시 None
    lookback_cycles: int = 0              # A-D2: 반드시 0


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

# ── 엔진셋 SSOT re-export (tests/drift 가드 — 사본 금지, zone_scenario 동일 객체) ──
from trade.strategy.scenario.zone_scenario import (
    _BREAKOUT_RETEST_ENGINES as _BREAKOUT_RETEST_ENGINE_NAMES,
)
# 스윕 style 분할은 strategies 소유(합집합 ≡ zone_scenario._SWEEP_RECLAIM_ENGINES).
_SWEEP_SWING_ENGINE_NAMES = frozenset({
    "WyckoffSpring", "WyckoffUTAD", "HTFSwingFailure",
})
_SWEEP_SCALP_ENGINE_NAMES = frozenset({
    "LiquidationRecover", "Tier1LiquidationReentry",
})

# ── 초기 로스터 = 패밀리 폴더에서 병합 (trade/strategy/families/*) ──────────────
# 패밀리별 StrategySpec 원본: families/<Family>/roster.py
# 엔진 구현 파일은 engines/ 유지. 전략 번들 선언만 패밀리로 분리.
from trade.strategy.families import all_family_strategies

STRATEGIES: Dict[str, StrategySpec] = all_family_strategies()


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


# ── S4: entry_condition 판정 (STRATEGY_LAYER_DESIGN §5.6) ────────────────────
# 어휘 사본 — SSOT = trade/strategy/scenario/types.py ST_* (drift 는 tests/test_strategy_registry.py
# 가 원본 대조). ""(ST_MEAN_REVERSION)는 legacy MR 라벨 — 선언 가능 어휘에 포함.
_VALID_SCENARIO_TYPES = frozenset({
    "",  # ST_MEAN_REVERSION (legacy MR 기하)
    "breakout_retest_long", "support_breakdown_short",
    "sweep_reclaim_long", "sweep_reclaim_short",
})
# SSOT = trade/entry/seq_quality.py 진입 모드(SKIP 은 진입이 아니므로 allowlist 어휘에서 제외).
_VALID_SEQ_MODES = frozenset({
    "ENTER_NOW", "ENTER_LIMIT", "ENTER_LIMIT_CONSERVATIVE", "QUEUE_PULLBACK",
})

# gate_overrides 허용 키·형상 사본 — SSOT = engine/decide/grade/threshold_resolver._BASELINE_THRESHOLDS
# (drift 는 tests/test_strategy_registry.py 가 원본 대조). S4 검수(safety/quant S2): 키 실재성 미검증
# 이면 오타 키가 무음 사장되고, list-형 키(rsi_*)에 scalar 선언 시 _coerce 가 셀값을 baseline 으로
# 무음 격하시키는 footgun → 선언측에서 키+형상+범위를 강제한다. 값 의미는 resolver 가 소유.
_GATE_OVERRIDE_KEY_KINDS: Dict[str, str] = {
    "rsi_long": "list2", "rsi_short": "list2",
    "ema_pullback_pct": "num", "vol_mult": "num",
    "atr_sl_mult": "num", "atr_tp1_mult": "num", "atr_tp2_mult": "num",
    "grade_min": "num_0_100", "adx_min": "num",
    "adx_block": "bool", "confirm_candle": "bool",
    "max_open_per_tier": "num", "correlation_block_rho": "num",
    "funding_extreme": "num",
}


@dataclass(frozen=True)
class EntryCtx:
    """소유권 판정용 진입 컨텍스트 — 전부 기존 산출물(신규 계산 0). None = 관측불가(통과).

    scenario_type: ZoneScenario/rec 의 scenario_type 라벨("" = legacy MR — 유효 관측값).
    rr:            leg1 구조 RR = (tp−enter1)/(enter1−structural_sl) side-signed (fire 경로 조립).
    seq_mode:      executor SEQ 4-mode. ⚠️S4 라이브 소비 보류(§5.6 defer — fire-time 은 항상 None):
                   executor seq 게이트가 fire-time QUEUE_PULLBACK 을 차단 모드로 취급하므로
                   allowlist 소비는 전략A E-fire 전멸 → 소비 지점 재정의 필요(대표님 확인 대상).
    """
    scenario_type: Optional[str] = None
    rr: Optional[float] = None
    seq_mode: Optional[str] = None


def entry_condition_met(cond: EntryCond, ctx: EntryCtx) -> Tuple[bool, Tuple[str, ...]]:
    """전략 entry_condition × 진입 컨텍스트 → (충족 여부, 불충족 사유들). 순수·결정론.

    규칙(regime_condition_met 와 동일 규약 — 실패 사유 전부 누적, fail-open):
    - 필드 None = 조건 없음(통과). ctx 관측불가(None) = 통과(입증 못하면 억제하지 않는다).
    - scenario_types: ctx.scenario_type ∈ 셋. ""(MR)도 유효 관측값 — None 과 구분.
    - min_rr: ctx.rr < min_rr 이면 실패(전역 게이트보다 엄격한 쪽만 유효 — 소유권 필터라
      전역 RR 게이트와 별 채널, 실패=강등이지 차단 아님). NaN rr 은 관측불가로 통과.
    - seq_modes: ctx.seq_mode ∈ 셋 (라이브 입력은 §5.6 defer 로 항상 None=통과 — 계약 완결용).
    """
    reasons: list = []

    if cond.scenario_types is not None and ctx.scenario_type is not None:
        if ctx.scenario_type not in cond.scenario_types:
            reasons.append(
                f"scenario: {ctx.scenario_type or 'MR'} ∉ {sorted(cond.scenario_types) or ['MR']}"
            )

    if cond.min_rr is not None and ctx.rr is not None:
        rr = ctx.rr
        if rr == rr:  # NaN 은 관측불가 취급(통과)
            if rr < cond.min_rr:
                reasons.append(f"rr: {rr:.2f} < min_rr {cond.min_rr:.2f}")

    if cond.seq_modes is not None and ctx.seq_mode is not None:
        if ctx.seq_mode not in cond.seq_modes:
            reasons.append(f"seq: {ctx.seq_mode} ∉ {sorted(cond.seq_modes)}")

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
    """R-fire 흡수 전략(ACTIVE 인 catchall). 없으면 None.

    ⚠️ None 반환 시 무소속 신호는 **drop 이 아니라** (None,"R") 로 태깅만 되고 소비층(executor)이
    태깅만 하고 진행한다(§6 빈 레지스트리 parity — resolve_signal_owner docstring 참조).
    R-2 ③ 이후: (None,"R") 오펀이라도 executor 가 `get_strategy("R_research")`(상태 무관) 의
    scout_only spec 으로 보수 폴백해 **grade C 강제(scout 0.25× 캡 유지)** 한다 → 정비 OFF(catchall
    비-ACTIVE)여도 위험 방향 역전이 재개방되지 않는다. 폴백 **무발동**은 R_research 자체가
    STRATEGIES 에서 완전 제거된 진짜 stripped 레지스트리(get_strategy None)에서만 — 그때만 무소속
    탐사 신호가 정상 grade 풀사이즈 집행(전면 scout 화 방지 parity 유지, 비권장 구성).
    """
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
    entry_ctx: Optional[EntryCtx] = None,
) -> Tuple[Optional[str], str]:
    """E/R-fire 소속판정(§1.5 규칙 1·3) — (strategy_id|None, fire_mode "E"|"R").

    소속 ACTIVE 전략 중 **regime_condition 충족**(S3) + **entry_condition 충족**(S4) 전략이 있으면
    priority 최상위가 소유(E-fire). 전멸(무소속 또는 전 소속 전략 조건 불충족 — 예: 역국면 dip 의
    전략A, MR 기하로 발화한 전략B 엔진)이면 catchall(전략R)로 R-fire 강등(신호는 살리고 위험은
    scout 사이즈로 캡 — §1.5 규칙 3). catchall 도 정비중이면 (None, "R") — 소비층은 태깅만 하고
    drop/강등하지 않는다(S2 계약·§6 빈 레지스트리 parity).

    regime_ctx/entry_ctx=None 이면 해당 필터 없이 판정(기존 호출부 호환 — S2/S3 동작 보존).
    """
    owners = strategies_for_engine(engine_logical_name)
    if regime_ctx is not None:
        owners = [
            s for s in owners
            if regime_condition_met(s.regime_condition, regime_ctx)[0]
        ]
    if entry_ctx is not None:
        owners = [
            s for s in owners
            if entry_condition_met(s.entry_condition, entry_ctx)[0]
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
        # P3-2 H (deep-review 2026-07-07): rollup by_strategy 키 충돌 가드 — "untagged" 는 미태깅
        # sentinel 버킷, "|" 는 집계 키 구분자(strategy|signal|direction) → 선언측에서 원천 차단.
        if s.strategy_id == "untagged" or "|" in s.strategy_id:
            errors.append(
                f"{sid}: strategy_id 에 'untagged'(sentinel)·'|'(rollup 키 구분자) 금지")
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
        # deep-review S3: macro_states/vol_states 어휘 미검사(비대칭) — 오타 셋 선언 시 그 전략이
        # 관측 가능한 모든 상태에서 영구 소유 불가(무음 R 강등). phases/scenario/seq 와 동등 방어.
        if rc.macro_states is not None and not rc.macro_states <= _VALID_MACRO_STATES:
            errors.append(f"{sid}: 무효 macro_state {sorted(rc.macro_states - _VALID_MACRO_STATES)}")
        if rc.vol_states is not None and not rc.vol_states <= _VALID_VOL_STATES:
            errors.append(f"{sid}: 무효 vol_state {sorted(rc.vol_states - _VALID_VOL_STATES)}")
        # S4: entry_condition / sizing_policy / gate_overrides 선언 무결성
        ec = s.entry_condition
        if ec.scenario_types is not None and not ec.scenario_types <= _VALID_SCENARIO_TYPES:
            errors.append(
                f"{sid}: 무효 scenario_type {sorted(ec.scenario_types - _VALID_SCENARIO_TYPES)}"
            )
        if ec.seq_modes is not None and not ec.seq_modes <= _VALID_SEQ_MODES:
            errors.append(f"{sid}: 무효 seq_mode {sorted(ec.seq_modes - _VALID_SEQ_MODES)}")
        # deep-review S2: math.isfinite — inf 는 `v==v`(NaN만 배제)를 통과해 downstream OverflowError
        # 유발(int-키 coerce → grade_min baseline 무음 완화). 유한성으로 선언측에서 차단.
        if ec.min_rr is not None and not (isinstance(ec.min_rr, (int, float))
                                          and math.isfinite(ec.min_rr) and ec.min_rr > 0):
            errors.append(f"{sid}: min_rr({ec.min_rr}) 은 유한 양수여야")
        sp = s.sizing_policy
        if sp.grade_curve not in ("default", "scout_only"):
            errors.append(f"{sid}: 무효 grade_curve {sp.grade_curve}")
        # R-2 ③ (safety F-3): catchall(전략R)은 scout_only 강제. grade_curve 를 default 로 편집하면
        # scout 폴백(0.25× 캡)이 무음 no-op → 미검증 R-fire 신호가 풀사이즈 집행돼 위험 방향 역전
        # 재개방(executor R-fire 폴백이 scout_only spec 소유를 조건으로 요구). 선언측에서 차단.
        if s.is_catchall and sp.grade_curve != "scout_only":
            errors.append(f"{sid}: catchall 은 sizing_policy.grade_curve='scout_only' 강제")
        if sp.kelly_fraction is not None and not (
            isinstance(sp.kelly_fraction, (int, float)) and math.isfinite(sp.kelly_fraction)
            and 0.0 < sp.kelly_fraction <= 1.0
        ):
            errors.append(f"{sid}: kelly_fraction({sp.kelly_fraction}) 은 (0,1] 이어야")
        if sp.max_concurrent is not None and sp.max_concurrent < 1:
            errors.append(f"{sid}: max_concurrent({sp.max_concurrent}) 은 ≥1 이어야")
        for k, v in dict(s.gate_overrides).items():
            kind = _GATE_OVERRIDE_KEY_KINDS.get(k)
            if kind is None:
                errors.append(f"{sid}: gate_overrides 미지 키 {k!r}(허용 키 밖 — 오타/은퇴 키)")
                continue
            if kind == "bool":
                if not isinstance(v, bool):
                    errors.append(f"{sid}: gate_overrides[{k}]={v!r} 는 bool 이어야")
            elif kind == "list2":
                if not (isinstance(v, (list, tuple)) and len(v) == 2
                        and all(isinstance(x, (int, float)) and not isinstance(x, bool)
                                and math.isfinite(x) for x in v)):
                    errors.append(f"{sid}: gate_overrides[{k}]={v!r} 는 [low, high] 유한 2원소여야")
            else:  # num / num_0_100 — deep-review S3: 음수/비유한 차단(SL 부호·게이트 완화 방향 방어).
                if not (isinstance(v, (int, float)) and not isinstance(v, bool)
                        and math.isfinite(v)):
                    errors.append(f"{sid}: gate_overrides[{k}]={v!r} 는 유한 수치여야")
                elif kind == "num_0_100" and not (0 <= v <= 100):
                    errors.append(f"{sid}: gate_overrides[{k}]={v!r} 는 [0,100] 범위여야")
                elif kind == "num" and v < 0:
                    errors.append(f"{sid}: gate_overrides[{k}]={v!r} 는 음수 불가")
        # A-D2: 하드 S-fire K-of-N 폐기 — 비-None/비-0 선언을 원천 차단
        if s.fire.k_of_n is not None:
            errors.append(
                f"{sid}: FireCond.k_of_n={s.fire.k_of_n!r} 폐기(A-D2) — "
                "하드 S-fire 경로 금지; 합의=mixing.consensus_size_mult"
            )
        if int(getattr(s.fire, "lookback_cycles", 0) or 0) != 0:
            errors.append(
                f"{sid}: FireCond.lookback_cycles={s.fire.lookback_cycles!r} 폐기(A-D2) — 0 만 허용"
            )
    catchalls = [s for s in STRATEGIES.values() if s.is_catchall]
    if len(catchalls) > 1:
        errors.append(f"catchall 전략이 {len(catchalls)}개 — 1개만 허용")
    return errors


# A-D2 판정 스냅샷 — 문서/테스트/에이전트 1줄 SSOT
S_FIRE_DISPOSITION = {
    "status": "deprecated_hard_path",
    "decision": "A-D2_2026-07-14",
    "hard_k_of_n_fire": False,
    "superseded_by": "trade.strategy.mixing.consensus_size_mult",
    "rationale": (
        "hard K-of-N fire gate cuts effective breadth (N_eff); "
        "continuous consensus size mult preserves IR; single order path invariant"
    ),
    "e_fire": True,
    "r_fire": True,
}


def s_fire_disposition() -> dict:
    """A-D2: S-fire 하드 경로 폐기 판정 (불변 스냅샷 복사)."""
    return dict(S_FIRE_DISPOSITION)
