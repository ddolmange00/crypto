"""Manifest for the active B_breakout_day weapon."""

from auto_trade.observe.models import MarketRegime, Timeframe
from auto_trade.strategy.manifest import WeaponManifest
from auto_trade.strategy.models import EvidenceGroup
from auto_trade.strategy.spec import CandleRequirement, GapPolicy, StrategySpec, StrategyState

from .blueprint import BreakoutDayBlueprint
from .detectors import BreakoutAcceptanceDetector, BreakoutFlowQualityDetector
from .evaluators import INVALIDATION_EVALUATORS, TRIGGER_EVALUATORS


SPEC = StrategySpec(
    strategy_id="B_breakout_day",
    label="Accepted breakout retest",
    family="breakout",
    style="day",
    detector_ids=("breakout_acceptance", "breakout_flow_quality"),
    blueprint_id="B_BREAKOUT_DAY_V1",
    required_evidence=frozenset(
        {EvidenceGroup.STRUCTURE, EvidenceGroup.VOLUME_FLOW}
    ),
    state=StrategyState.ACTIVE,
    allowed_regimes=frozenset({MarketRegime.TREND, MarketRegime.TRANSITION}),
    candle_requirements=(
        CandleRequirement(Timeframe.M15, 23, 900.0, GapPolicy.REJECT),
    ),
    parameters={
        "minimum_acceptance_quality": 0.65,
        "breakout_retest_tolerance_fraction": 0.003,
        "breakout_max_close_extension_fraction": 0.02,
        "breakout_volume_ratio": 1.5,
        # 볼륨 evidence 의 reliability (T3 투어 2026-08-04, codex S2): 종전엔 detector 에
        # 0.72 가 보이지 않는 하드코드로 박혀 confluence 점수에 직접 곱해졌다 — 근거 없는
        # 직관 수치 금지 계약 위반. 값은 레거시 패리티 그대로 두되 manifest 선언 다이얼로
        # 승격해 가시화한다(향후 표본·field quality 기반 산출로 교체 대상).
        "breakout_volume_reliability": 0.72,
        "breakout_detection_ttl_seconds": 4500.0,
        "max_frame_age_seconds": 900.0,
    },
)
WEAPON = WeaponManifest(
    strategy_id=SPEC.strategy_id,
    spec=SPEC,
    detectors=(BreakoutAcceptanceDetector(), BreakoutFlowQualityDetector()),
    blueprint=BreakoutDayBlueprint(),
    trigger_evaluators=TRIGGER_EVALUATORS,
    invalidation_evaluators=INVALIDATION_EVALUATORS,
)


__all__ = ["WEAPON"]
