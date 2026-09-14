"""Manifest for the A_pullback_swing weapon.

2026-09-14 (owner): promoted back to ``StrategyState.ACTIVE`` on the U12b near-level path —
the demotion reasons and what repaired them are spelled out beside the ``state`` declaration
below, which is the single place this weapon's roster membership is decided.
"""

from auto_trade.market_data.models import TREND_FACT_VERSION, MarketRegime, Timeframe
from auto_trade.strategies.manifest import WeaponManifest
from auto_trade.strategies.models import EvidenceGroup
from auto_trade.strategies.primitives import ema_lookback
from auto_trade.strategies.spec import (
    CandleRequirement,
    DerivedOrgan,
    EvidenceRole,
    EvidenceStatus,
    ExecutionProfile,
    FamilyId,
    GapPolicy,
    OrganRequirement,
    StrategyFamily,
    StrategySpec,
    StrategyState,
)

from .blueprint import PullbackSwingBlueprint
from .detectors import PullbackStructureDetector, TrendContinuationQualityDetector
from .evaluators import INVALIDATION_EVALUATORS, TRIGGER_EVALUATORS


# The trend detector's slow EMA is warmed over exactly ``ema_lookback(period)`` bars
# (strategy/primitives.py:94) and the organ raises below that, so the declared H1 window is
# derived from the same helper rather than from the bare period (50 bars would have made the
# "EMA50" an SMA and left its value dependent on the fetched depth).
_TREND_SLOW_EMA = 50
_TREND_SLOW_EMA_BARS = ema_lookback(_TREND_SLOW_EMA)

SPEC = StrategySpec(
    strategy_id="A_pullback_swing",
    family_id=FamilyId.TREND_RESUME,
    variant_id="STRUCTURE_RECLAIM",
    evidence_role=EvidenceRole.EXECUTABLE,
    execution_profile=ExecutionProfile.SWING,
    location_type="STRUCTURE",
    trigger_type="CLOSE_RECLAIM",
    legacy_strategy_id="A_pullback_swing",
    label="Trend pullback swing",
    family=StrategyFamily.TREND_CONTINUATION_EXPANSION,
    variant="pullback_structure",
    mechanism=(
        "추세 안의 눌림이 구조 품질을 유지한 채 끝나면 추세는 같은 방향으로 지속된다."
    ),
    evidence_status=EvidenceStatus.OPERATIONAL,
    style="swing",
    detector_ids=("pullback_structure", "trend_continuation_quality"),
    blueprint_id="A_PULLBACK_SWING_V1",
    required_evidence=frozenset(
        {EvidenceGroup.STRUCTURE, EvidenceGroup.TREND_MOMENTUM}
    ),
    # 관측 전용 강등 근거(2026-09-05 2렌즈 무기 감사): 풀백 정의 부재 · 강도식 역방향 ·
    # 밴드 두께를 스톱으로 씀 — 09-04 실거래 표본 6/6 손실. 탐지·원장은 계속 남긴다(C8).
    # 2026-09-14 06:1x (owner 09-13 23:3x setup: retested support + bounce -> long): ACTIVE with the
    # U12b near-level path (rejection_count>=2, reclaim on the level's own TF, stop under the last low).
    # Demotion reasons 1/3 (2026-09-05) repaired by U12b; reason 2 (strength formula) still open.
    state=StrategyState.ACTIVE,
    # U12b: 근거리(다중-리테스트 수평선) 경로는 추세를 요구하지 않는다 — 대표님이 지목한
    # 셋업(*"지지구간 여러번 리테스트하고 반등 나올때 롱"*)의 관측 레짐이 transition 이었고
    # 그래서 이 무기가 `regime_not_allowed` 로 기권했다. TREND 경로의 후보 순회·술어·좌표는
    # 한 줄도 바뀌지 않는다(detectors.py 의 ``in_trend`` 분기).
    allowed_regimes=frozenset(
        {MarketRegime.TREND, MarketRegime.TRANSITION, MarketRegime.RANGE}
    ),
    candle_requirements=(
        CandleRequirement(Timeframe.M15, 3, 900.0, GapPolicy.REJECT),
        CandleRequirement(Timeframe.H1, _TREND_SLOW_EMA_BARS, 3600.0, GapPolicy.REJECT),
    ),
    organ_requirements=(
        OrganRequirement(
            DerivedOrgan.TREND,
            Timeframe.H1,
            frozenset(),
            TREND_FACT_VERSION,
            ema_period_parameters=("trend_fast_ema", "trend_slow_ema"),
        ),
    ),
    parameters={
        "minimum_structure_quality": 0.60,
        # ── U12b 근거리 경로 다이얼 ──────────────────────────────────────────────────────
        # "여러 번 리테스트"의 최소 해석 = 되돌림 2회. 선의 정의(서로 다른 봉 2회 터치)보다
        # 한 단계 강한 요구다. # unverified initial
        "pullback_near_min_rejections": 2.0,
        # 직전 저점 아래 버퍼(그 TF ATR 배수). A6 의 ``structure_stop_buffer_atr`` 0.25 와 같은
        # 자리·같은 값을 쓴다(레포 안 선례를 따르고 새 숫자를 만들지 않는다). # unverified initial
        "pullback_near_stop_buffer_atr": 0.25,
        # 반등 확인 증거의 신뢰도 — RF1/RF3 가 쓰는 같은 자리의 값. # unverified initial
        "pullback_near_reliability": 0.55,
        # 반등 봉의 최소 몸통 비율 — R_gex 의 반전 판정과 같은 자리·같은 값.
        # unverified initial
        "pullback_near_min_body_fraction": 0.50,
        "pullback_level_tolerance_fraction": 0.003,
        # 구조 품질 혼합 가중(합 1.0 의도) — detectors.py 의 하드코드 0.55/0.45 승격
        # (quant S3-2, 2026-08-16): 레거시 값 그대로 두되 변주축에 노출한다.
        "pullback_level_strength_weight": 0.55,
        "pullback_reclaim_strength_weight": 0.45,
        "trend_fast_ema": 20.0,
        "trend_slow_ema": float(_TREND_SLOW_EMA),
        # 추세 검출기 strength 형상 + reliability — 같은 승격(0.55/0.04/0.45/0.78).
        "trend_strength_base": 0.55,
        "trend_separation_full_scale": 0.04,
        "trend_strength_span": 0.45,
        "trend_reliability": 0.78,
        "max_frame_age_seconds": 900.0,
    },
)
WEAPON = WeaponManifest(
    strategy_id=SPEC.strategy_id,
    spec=SPEC,
    detectors=(PullbackStructureDetector(), TrendContinuationQualityDetector()),
    blueprint=PullbackSwingBlueprint(),
    trigger_evaluators=TRIGGER_EVALUATORS,
    invalidation_evaluators=INVALIDATION_EVALUATORS,
)


__all__ = ["WEAPON"]
