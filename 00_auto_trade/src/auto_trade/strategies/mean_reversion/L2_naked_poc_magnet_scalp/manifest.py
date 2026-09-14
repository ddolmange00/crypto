"""Manifest for the L2_naked_poc_magnet_scalp weapon."""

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

from .blueprint import NakedPocMagnetScalpBlueprint
from .detectors import NakedPocMagnetDetector
from .evaluators import INVALIDATION_EVALUATORS, TRIGGER_EVALUATORS


SPEC = StrategySpec(
    strategy_id="L2_naked_poc_magnet_scalp",
    family_id=FamilyId.VALUE_REVERSION,
    variant_id="POC_MAGNET",
    evidence_role=EvidenceRole.TARGET,
    execution_profile=ExecutionProfile.SCALP,
    location_type="POC",
    trigger_type="NONE",
    legacy_strategy_id="L2_naked_poc_magnet_scalp",
    label="Untouched UTC-session POC magnet",
    family=StrategyFamily.STRUCTURE_RECLAIM_FAILED_BREAK,
    variant="naked_poc_magnet",
    mechanism=(
        "미방문 세션 POC 는 미체결 거래가 남은 자석이라 그 쪽으로 이탈한 가격이 반전봉과 함께 회귀한다."
    ),
    evidence_status=EvidenceStatus.OPERATIONAL,
    style="scalp",
    detector_ids=("naked_poc_magnet_reversal",),
    blueprint_id="L2_NAKED_POC_MAGNET_SCALP_V1",
    required_evidence=frozenset({EvidenceGroup.STRUCTURE}),
    # 관측 전용 강등 근거(2026-09-05 2렌즈 무기 감사): 목표 거리 하한 0.30ATR 이 왕복 수수료
    # 바닥 0.303% 보다 좁다 — 구조적으로 비용을 못 넘는다. 탐지·원장은 계속 남긴다(C8).
    state=StrategyState.PASSIVE_OBSERVE,
    allowed_regimes=frozenset({MarketRegime.RANGE, MarketRegime.TRANSITION}),
    candle_requirements=(
        CandleRequirement(Timeframe.H1, 264, 3600.0, GapPolicy.REJECT),
        CandleRequirement(
            Timeframe.M15,
            wilder_lookback(14),
            900.0,
            GapPolicy.REJECT,
            indicator_period_parameters=("npoc_atr_period",),
        ),
    ),
    parameters={
        "npoc_atr_period": 14.0,
        "npoc_min_distance_atr": 0.30,
        "npoc_max_distance_atr": 1.50,
        "npoc_min_reversal_wick_ratio": 0.35,
        # 반전 봉 종가 위치 문턱 + strength 형상 + 앵커 수명 — detectors.py 하드코드
        # 0.6/0.4·0.75/0.20/0.03·15분 승격(N9/N10, 2026-08-16).
        "npoc_long_close_min_position": 0.6,
        "npoc_short_close_max_position": 0.4,
        "npoc_strength_base": 0.75,
        "npoc_strength_distance_penalty": 0.20,
        "npoc_strength_age_penalty": 0.03,
        "npoc_anchor_expiry_seconds": 900.0,
        "npoc_reliability": 0.55,
        "max_frame_age_seconds": 900.0,
    },
)
WEAPON = WeaponManifest(
    strategy_id=SPEC.strategy_id,
    spec=SPEC,
    detectors=(NakedPocMagnetDetector(),),
    blueprint=NakedPocMagnetScalpBlueprint(),
    trigger_evaluators=TRIGGER_EVALUATORS,
    invalidation_evaluators=INVALIDATION_EVALUATORS,
)


__all__ = ["WEAPON"]
