"""Manifest for the observe-only RF4_funding_fade_scalp weapon (PASSIVE_OBSERVE, field-based spec).

``field_requirements`` is consumed for the first time in the arsenal here: the
``funding_rate`` Observed field must pass the strategy requirement gate
(``strategy/requirements.py`` — presence, VALID quality, allowed source, numeric
type, event/receive freshness) before any RF4 detector runs.

Freshness dials (cadence facts, not profit constants):
- funding_rate ``event_time`` is the premiumIndex response time — effectively
  the fetch time (observe/sources/binance_rest.py:57-60). The legacy runtime
  tolerated a 60s response cache (trade/observe/scanner/binance_live_client.py:4,226)
  on a 30s scan cadence (config/settings.py:117) = 90s worst case; the dial is
  capped at 180s, the RF1 scalp frame-age dial (max_frame_age_seconds), so a
  funding observation is never accepted older than the frame tolerance itself.
"""

from auto_trade.market_data.indicators import wilder_lookback
from auto_trade.market_data.models import TREND_FACT_VERSION, MarketRegime, Timeframe
from auto_trade.market_data.source_fields import SOURCE_NAME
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
    FieldValueKind,
    GapPolicy,
    OrganRequirement,
    StrategyFamily,
    StrategyFieldRequirement,
    StrategySpec,
    StrategyState,
)

from .blueprint import FundingFadeScalpBlueprint
from .detectors import (
    DETECTION_TTL_BARS,
    FundingContrarianFadeDetector,
    RF4_LOOKBACK_15M_DEFAULT,
    RF4_LOOKBACK_15M_SECONDS,
    RF4_LOOKBACK_1H_DEFAULT,
    RF4_LOOKBACK_1H_SECONDS,
)
from .evaluators import INVALIDATION_EVALUATORS, TRIGGER_EVALUATORS


# The 1h EMA pair is warmed over exactly ``ema_lookback(period)`` bars (strategy/primitives.py:94)
# and raises below that, so the H1 requirement is sized by the SLOW period rather than the legacy
# ADX-driven 52. Declared here (not as a literal) so a period change lifts the fetch window with it.
_EMA_SLOW_PERIOD = 50
_H1_EMA_BARS = ema_lookback(_EMA_SLOW_PERIOD)

SPEC = StrategySpec(
    strategy_id="RF4_funding_fade_scalp",
    family_id=FamilyId.CROWDING_FADE,
    variant_id="FUNDING_EXTREME",
    evidence_role=EvidenceRole.CONTEXT,
    execution_profile=ExecutionProfile.SCALP,
    location_type="NONE",
    trigger_type="NONE",
    legacy_strategy_id="RF4_funding_fade_scalp",
    label="Extreme-funding contrarian fade scalp (weak 1h trend)",
    family=StrategyFamily.POSITIONING_FUNDING_IMBALANCE,
    variant="funding_contrarian",
    mechanism=(
        "펀딩이 극단인데 1h 추세가 약하면 그 비용은 추세 대가가 아니라 과밀 포지션의 대가이므로 과밀측을 페이드한다."
    ),
    evidence_status=EvidenceStatus.OPERATIONAL,
    style="scalp",
    detector_ids=("rf4_funding_contrarian_fade",),
    blueprint_id="RF4_FUNDING_FADE_SCALP_V1",
    required_evidence=frozenset({EvidenceGroup.POSITIONING_SENTIMENT}),
    # 관측 전용 강등(2026-09-05 2렌즈 무기 감사): 활성 유지 근거 미확보 — 표본 축적 후 재판정.
    # 탐지·원장은 계속 남긴다(C8).
    state=StrategyState.PASSIVE_OBSERVE,
    # Legacy gate = 1h ADX(14) < 25 only (no primary-regime concept); mapped to
    # the non-trending V3 regimes, UNKNOWN excluded fail-closed.
    allowed_regimes=frozenset({MarketRegime.RANGE, MarketRegime.TRANSITION}),
    field_requirements=(
        StrategyFieldRequirement(
            name="funding_rate",
            allowed_sources=frozenset({SOURCE_NAME}),
            max_event_age_seconds=180.0,
            max_receive_age_seconds=180.0,
            value_kind=FieldValueKind.NUMBER,
        ),
    ),
    candle_requirements=(
        # M15 = legacy minimum bars (funding_contrarian_signal.py:44); H1 = the EMA warm-up
        # window, which strictly exceeds the legacy 52 (:45). Freshness = one closed bar of
        # the respective timeframe.
        CandleRequirement(
            Timeframe.M15,
            max(50, wilder_lookback(14) + 1),
            900.0,
            GapPolicy.REJECT,
            lookback_parameter="rf4_lookback_15m",
            lookback_seconds=RF4_LOOKBACK_15M_SECONDS,
            indicator_period_parameters=("rf4_rsi_period", "rf4_atr_period"),
            trigger_excluded_indicator_parameters=("rf4_atr_period",),
        ),
        CandleRequirement(
            Timeframe.H1,
            _H1_EMA_BARS,  # EMA(50) warm-up window; the 52-bar legacy ADX slice is a subset
            3600.0,
            GapPolicy.REJECT,
            indicator_period_parameters=("rf4_adx_period",),
            lookback_parameter="rf4_lookback_1h",
            lookback_seconds=RF4_LOOKBACK_1H_SECONDS,
        ),
    ),
    organ_requirements=(
        OrganRequirement(
            DerivedOrgan.TREND,
            Timeframe.H1,
            frozenset(),
            TREND_FACT_VERSION,
            ema_period_parameters=("rf4_ema_fast_period", "rf4_ema_slow_period"),
        ),
    ),
    parameters={
        # Legacy-inherited dials — trade/strategy/engines/funding_contrarian_signal.py
        "rf4_lookback_15m": float(RF4_LOOKBACK_15M_DEFAULT),  # :44 _MIN_BARS_15M
        "rf4_lookback_1h": float(RF4_LOOKBACK_1H_DEFAULT),  # :45 _MIN_BARS_1H
        "rf4_funding_overheated": 0.0005,  # :40 _FUNDING_OVERHEATED (static baseline)
        "rf4_adx_period": 14.0,  # :83
        "rf4_adx_max": 25.0,  # :41 _ADX_TREND_LIMIT
        "rf4_ema_fast_period": 20.0,  # :79
        "rf4_ema_slow_period": float(_EMA_SLOW_PERIOD),  # :80
        "rf4_ema_weak_mult": 1.005,  # :99 short weak-trend multiplier
        "rf4_ema_strong_mult": 0.995,  # :136 long intact-trend multiplier
        "rf4_rsi_period": 14.0,  # :89
        "rf4_rsi_short_min": 25.0,  # :43 _RSI_SHORT_MIN
        "rf4_rsi_long_max": 75.0,  # :42 _RSI_LONG_MAX
        "rf4_atr_period": 14.0,  # :90
        "rf4_stop_atr_mult": 1.2,  # :104,:140 SL = 1.2 x ATR
        "rf4_reliability": 0.55,  # RF1-inherited dial
        # strength 형상 + 검출 수명(봉) — detectors.py 하드코드 0.50/0.15·DETECTION_TTL_BARS
        # 승격(N9/N10, 2026-08-16). fingerprint 되는 config 딕트에는 넣지 않는다.
        "rf4_strength_base": 0.50,
        "rf4_strength_span": 0.15,
        "rf4_detection_ttl_bars": float(DETECTION_TTL_BARS),
        "max_frame_age_seconds": 180.0,  # RF1-inherited scalp frame dial
    },
)
WEAPON = WeaponManifest(
    strategy_id=SPEC.strategy_id,
    spec=SPEC,
    detectors=(FundingContrarianFadeDetector(),),
    blueprint=FundingFadeScalpBlueprint(),
    trigger_evaluators=TRIGGER_EVALUATORS,
    invalidation_evaluators=INVALIDATION_EVALUATORS,
)


__all__ = ["WEAPON"]
