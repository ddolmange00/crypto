"""Manifest for the active B_breakout_day weapon."""

from auto_trade.market_data.indicators import wilder_lookback
from auto_trade.market_data.models import MarketRegime, Timeframe
from auto_trade.strategies.manifest import WeaponManifest
from auto_trade.strategies.models import EvidenceGroup
from auto_trade.strategies.spec import (
    CandleRequirement,
    EvidenceRole,
    EvidenceStatus,
    ExecutionProfile,
    FamilyId,
    GapPolicy,
    StrategyFamily,
    StrategySpec,
    StrategyState,
)

from .blueprint import _ATR_PERIOD, BreakoutDayBlueprint
from .detectors import (
    _MINIMUM_BARS as _DETECTOR_MINIMUM_BARS,
    BreakoutAcceptanceDetector,
    BreakoutFlowQualityDetector,
)
from .evaluators import INVALIDATION_EVALUATORS, TRIGGER_EVALUATORS


SPEC = StrategySpec(
    strategy_id="B_breakout_day",
    family_id=FamilyId.BREAKOUT_ACCEPTANCE,
    variant_id="GENERIC_ACCEPT_RETEST",
    evidence_role=EvidenceRole.EXECUTABLE,
    execution_profile=ExecutionProfile.DAY,
    location_type="STRUCTURE",
    trigger_type="ACCEPT_RETEST",
    legacy_strategy_id="B_breakout_day",
    label="Accepted breakout retest",
    family=StrategyFamily.TREND_CONTINUATION_EXPANSION,
    variant="breakout_acceptance",
    mechanism=(
        "레벨을 넘어선 뒤 그 위에서 수용(acceptance)된 돌파는 되돌림 리테스트에서 같은 방향으로 확장을 이어간다."
    ),
    evidence_status=EvidenceStatus.OPERATIONAL,
    style="day",
    detector_ids=("breakout_acceptance", "breakout_flow_quality"),
    blueprint_id="B_BREAKOUT_DAY_V1",
    required_evidence=frozenset(
        {EvidenceGroup.STRUCTURE, EvidenceGroup.VOLUME_FLOW}
    ),
    state=StrategyState.ACTIVE,
    allowed_regimes=frozenset({MarketRegime.TREND, MarketRegime.TRANSITION}),
    candle_requirements=(
        # detector 최소창 = 판정 3봉 + 20봉 볼륨 baseline + 리테스트 스캔 폭(``_MINIMUM_BARS``,
        # 2026-09-05 3봉 고정 해제). 리터럴을 복제하지 않고 detector 상수를 그대로 읽는다 —
        # 스캔 폭이 바뀌면 요구 봉수가 같이 움직여야 하고, 두 숫자가 어긋나면 돌파봉이 창 밖으로
        # 밀린 프레임에서 조용히 미발화한다. blueprint 의 수용 존은 그 위에 warmed ATR(14) 을
        # 요구하고 warm-up 창은 ``wilder_lookback(14)+1 = 141`` 이다(A6 가 같은 이유로 같은 식을
        # 쓴다 — manifest.py:77-86). 창이 모자라면 ``warmed_wilder_atr`` 가 None 을 돌려 수용
        # 경로가 조용히 영구 미성립이 되므로, 다이얼이 아니라 요구 봉수가 이 계약을 진다.
        CandleRequirement(
            Timeframe.M15,
            max(_DETECTOR_MINIMUM_BARS, wilder_lookback(_ATR_PERIOD) + 1),
            900.0,
            GapPolicy.REJECT,
        ),
    ),
    parameters={
        "minimum_acceptance_quality": 0.65,
        "breakout_retest_tolerance_fraction": 0.003,
        # 수용 품질 혼합 가중(합 1.0 의도) — detectors.py 하드코드 0.60/0.40 승격
        # (N9/N10, 2026-08-16). 아래 볼륨 다이얼과 같은 계열.
        "breakout_level_strength_weight": 0.60,
        "breakout_retest_proximity_weight": 0.40,
        "breakout_max_close_extension_fraction": 0.02,
        "breakout_volume_ratio": 1.5,
        # 볼륨 evidence 의 reliability (T3 투어 2026-08-04, codex S2): 종전엔 detector 에
        # 0.72 가 보이지 않는 하드코드로 박혀 confluence 점수에 직접 곱해졌다 — 근거 없는
        # 직관 수치 금지 계약 위반. 값은 레거시 패리티 그대로 두되 manifest 선언 다이얼로
        # 승격해 가시화한다(향후 표본·field quality 기반 산출로 교체 대상).
        "breakout_volume_reliability": 0.72,
        # 볼륨 strength 형상 — detectors.py 하드코드 0.55/0.45 승격(N9/N10, 2026-08-16).
        "breakout_volume_strength_base": 0.55,
        "breakout_volume_strength_span": 0.45,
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
