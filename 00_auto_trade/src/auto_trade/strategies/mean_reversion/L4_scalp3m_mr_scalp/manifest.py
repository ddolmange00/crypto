"""Manifest for the observe-only L4_scalp3m_mr_scalp weapon (PASSIVE_OBSERVE)."""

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

from .blueprint import Scalp3mMeanReversionBlueprint
from .detectors import (
    SCALP3M_LOOKBACK_BARS_DEFAULT,
    SCALP3M_LOOKBACK_BARS_SECONDS,
    Scalp3mMeanReversionDetector,
)
from .evaluators import INVALIDATION_EVALUATORS, TRIGGER_EVALUATORS


SPEC = StrategySpec(
    strategy_id="L4_scalp3m_mr_scalp",
    family_id=FamilyId.VALUE_REVERSION,
    variant_id="BOLLINGER_3M",
    evidence_role=EvidenceRole.EXECUTABLE,
    execution_profile=ExecutionProfile.SCALP,
    location_type="BAND",
    trigger_type="BAND_REENTRY",
    legacy_strategy_id="L4_scalp3m_mr_scalp",
    label="Native 3m closed-rejection mean reversion",
    family=StrategyFamily.STRUCTURE_RECLAIM_FAILED_BREAK,
    variant="scalp3m_band_rejection",
    mechanism=(
        "3m 볼린저 외곽 밴드 이탈이 종가로 거부되면 확장 실패이고 가격은 밴드 중심으로 회귀한다."
    ),
    evidence_status=EvidenceStatus.OPERATIONAL,
    style="scalp",
    detector_ids=("scalp3m_closed_band_rejection",),
    blueprint_id="L4_SCALP3M_MR_SCALP_V1",
    required_evidence=frozenset({EvidenceGroup.STRUCTURE}),
    # 관측 전용 강등(2026-09-05 2렌즈 무기 감사): 활성 유지 근거 미확보 — 표본 축적 후 재판정.
    # 탐지·원장은 계속 남긴다(C8).
    state=StrategyState.PASSIVE_OBSERVE,
    allowed_regimes=frozenset({MarketRegime.RANGE}),
    candle_requirements=(
        CandleRequirement(
            Timeframe.M3,
            max(26, wilder_lookback(14) + 1),
            180.0,
            GapPolicy.REJECT,
            indicator_period_parameters=("scalp3m_rsi_period", "scalp3m_atr_period"),
            trigger_excluded_indicator_parameters=("scalp3m_atr_period",),
            lookback_parameter="scalp3m_lookback_bars",
            lookback_seconds=SCALP3M_LOOKBACK_BARS_SECONDS,
        ),
    ),
    parameters={
        "scalp3m_lookback_bars": float(SCALP3M_LOOKBACK_BARS_DEFAULT),
        "scalp3m_bb_period": 20.0,
        "scalp3m_bb_std": 2.0,
        "scalp3m_rsi_period": 14.0,
        "scalp3m_rsi_low": 30.0,
        "scalp3m_rsi_high": 70.0,
        "scalp3m_atr_period": 14.0,
        "scalp3m_min_wick_ratio": 0.30,
        "scalp3m_max_trigger_range_atr": 2.5,
        "scalp3m_max_directional_run": 5.0,
        "scalp3m_stop_buffer_atr": 0.15,
        "scalp3m_reliability": 0.55,
        # 검출 strength 형상 + 검출 수명 — detectors.py 하드코드 0.50/0.15/0.10·6분(=360s)
        # 승격(N9/N10, 2026-08-16). config fingerprint 입력에는 넣지 않는다.
        "scalp3m_strength_base": 0.50,
        "scalp3m_strength_excursion_weight": 0.15,
        "scalp3m_strength_range_weight": 0.10,
        "scalp3m_detection_ttl_seconds": 360.0,
        "max_frame_age_seconds": 180.0,
    },
)
WEAPON = WeaponManifest(
    strategy_id=SPEC.strategy_id,
    spec=SPEC,
    detectors=(Scalp3mMeanReversionDetector(),),
    blueprint=Scalp3mMeanReversionBlueprint(),
    trigger_evaluators=TRIGGER_EVALUATORS,
    invalidation_evaluators=INVALIDATION_EVALUATORS,
)


__all__ = ["WEAPON"]
