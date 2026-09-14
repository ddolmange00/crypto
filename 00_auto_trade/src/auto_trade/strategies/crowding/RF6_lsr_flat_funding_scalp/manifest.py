"""Manifest for the observe-only RF6_lsr_flat_funding_scalp weapon (PASSIVE_OBSERVE, field-based spec).

Declares two :class:`StrategyFieldRequirement` entries — ``long_short_ratio``
and ``funding_rate`` — both must pass the strategy requirement gate
(``strategy/requirements.py``) before any RF6 detector runs.

Freshness dials (cadence facts, not profit constants):
- long_short_ratio ``event_time`` is the 5m-bucket timestamp of
  ``/futures/data/globalLongShortAccountRatio`` (legacy period=5m —
  trade/observe/scanner/binance_live_client.py:504; V3 producer default —
  observe/sources/binance_rest.py:63). A fresh fetch can legitimately carry a
  bucket up to ~300s old, so the event dial is two bucket cadences = 600s
  (the RF1 two-cadence tolerance pattern, DETECTION_TTL_BARS=2). The receive
  dial stays at the 180s scalp frame tolerance.
- funding_rate dials mirror RF4 (premiumIndex response time; legacy 60s cache
  + 30s scan worst case, capped at the 180s scalp frame dial).
"""

from auto_trade.market_data.indicators import wilder_adx_lookback, wilder_lookback
from auto_trade.market_data.models import MarketRegime, Timeframe
from auto_trade.market_data.source_fields import SOURCE_NAME
from auto_trade.strategies.manifest import WeaponManifest
from auto_trade.strategies.models import EvidenceGroup
from auto_trade.strategies.spec import (
    CandleRequirement,
    EvidenceRole,
    EvidenceStatus,
    ExecutionProfile,
    FamilyId,
    FieldValueKind,
    GapPolicy,
    StrategyFamily,
    StrategyFieldRequirement,
    StrategySpec,
    StrategyState,
)

from .blueprint import LsrFlatFundingScalpBlueprint
from .detectors import (
    DETECTION_TTL_BARS,
    LsrFlatFundingFadeDetector,
    RF6_LOOKBACK_15M_DEFAULT,
    RF6_LOOKBACK_15M_SECONDS,
    RF6_LOOKBACK_1H_DEFAULT,
    RF6_LOOKBACK_1H_SECONDS,
)
from .evaluators import INVALIDATION_EVALUATORS, TRIGGER_EVALUATORS


SPEC = StrategySpec(
    strategy_id="RF6_lsr_flat_funding_scalp",
    family_id=FamilyId.CROWDING_FADE,
    variant_id="LSR_EXTREME",
    evidence_role=EvidenceRole.CONTEXT,
    execution_profile=ExecutionProfile.SCALP,
    location_type="NONE",
    trigger_type="NONE",
    legacy_strategy_id="RF6_lsr_flat_funding_scalp",
    label="LSR crowd-extreme fade scalp (extracted funding-flat +EV pocket)",
    family=StrategyFamily.POSITIONING_FUNDING_IMBALANCE,
    variant="lsr_flat_funding",
    mechanism=(
        "롱숏비가 극단인데 펀딩이 평탄하면 그 편중은 비용으로 정산되지 않은 군중 편향이라 되돌림 대상이 된다."
    ),
    evidence_status=EvidenceStatus.OPERATIONAL,
    style="scalp",
    detector_ids=("rf6_lsr_flat_funding_fade",),
    blueprint_id="RF6_LSR_FLAT_FUNDING_SCALP_V1",
    required_evidence=frozenset({EvidenceGroup.POSITIONING_SENTIMENT}),
    # 관측 전용 강등 근거(2026-09-05 2렌즈 무기 감사): 자인된 채굴 부분집합(독립 알파 미확보).
    # 탐지·원장은 계속 남긴다(C8).
    state=StrategyState.PASSIVE_OBSERVE,
    # Legacy gate = 1h ADX(14) < 28 only (no primary-regime concept); mapped to
    # the non-trending V3 regimes, UNKNOWN excluded fail-closed.
    allowed_regimes=frozenset({MarketRegime.RANGE, MarketRegime.TRANSITION}),
    field_requirements=(
        StrategyFieldRequirement(
            name="long_short_ratio",
            allowed_sources=frozenset({SOURCE_NAME}),
            # 04-7(2026-08-04 실측): the 5m-bucket LSR series' freshest point ages through
            # [~296s, ~596s] every publication cycle (rows stamp the bucket boundary), so the
            # old 600s ceiling left a 4s margin and tripped on any jitter. 660 = cycle(300)
            # × 2 + 60s scan margin; the producer always takes the newest row, so this only
            # rejects during a genuine outage. Full rationale: RF3 manifest 동주석.
            max_event_age_seconds=660.0,
            max_receive_age_seconds=180.0,
            value_kind=FieldValueKind.NUMBER,
        ),
        StrategyFieldRequirement(
            name="funding_rate",
            allowed_sources=frozenset({SOURCE_NAME}),
            max_event_age_seconds=180.0,
            max_receive_age_seconds=180.0,
            value_kind=FieldValueKind.NUMBER,
        ),
    ),
    candle_requirements=(
        # Legacy minimum bars (long_short_ratio_signal.py:41-42); freshness =
        # one closed bar of the respective timeframe.
        CandleRequirement(
            Timeframe.M15,
            max(50, wilder_lookback(14) + 1),
            900.0,
            GapPolicy.REJECT,
            lookback_parameter="rf6_lookback_15m",
            lookback_seconds=RF6_LOOKBACK_15M_SECONDS,
            indicator_period_parameters=("rf6_rsi_period", "rf6_atr_period"),
            trigger_excluded_indicator_parameters=("rf6_atr_period",),
        ),
        CandleRequirement(
            Timeframe.H1,
            max(52, wilder_adx_lookback(14)),
            3600.0,
            GapPolicy.REJECT,
            indicator_period_parameters=("rf6_adx_period",),
            lookback_parameter="rf6_lookback_1h",
            lookback_seconds=RF6_LOOKBACK_1H_SECONDS,
        ),
    ),
    parameters={
        # Legacy-inherited dials — trade/strategy/engines/long_short_ratio_signal.py
        "rf6_lookback_15m": float(RF6_LOOKBACK_15M_DEFAULT),  # :41 _MIN_BARS_15M
        "rf6_lookback_1h": float(RF6_LOOKBACK_1H_DEFAULT),  # :42 _MIN_BARS_1H
        "rf6_lsr_long_extreme": 2.5,  # :36 _LSR_LONG_EXTREME
        "rf6_lsr_short_extreme": 0.4,  # :37 _LSR_SHORT_EXTREME
        # funding_sign flat boundary (regime_classifier.py:47-48) — pocket identity.
        "rf6_funding_flat_bound": 0.00005,
        "rf6_adx_period": 14.0,  # :72
        "rf6_adx_max": 28.0,  # :38 _ADX_TREND_LIMIT
        "rf6_rsi_period": 14.0,  # :78
        "rf6_rsi_short_min": 28.0,  # :40 _RSI_SHORT_MIN
        "rf6_rsi_long_max": 72.0,  # :39 _RSI_LONG_MAX
        "rf6_atr_period": 14.0,  # :79
        "rf6_stop_atr_mult": 1.0,  # :89,:123 SL = 1.0 x ATR
        "rf6_reliability": 0.55,  # RF1-inherited dial
        # strength 형상 + 검출 수명(봉) — detectors.py 하드코드 0.50/0.15·DETECTION_TTL_BARS
        # 승격(N9/N10, 2026-08-16). fingerprint 되는 config 딕트에는 넣지 않는다.
        "rf6_strength_base": 0.50,
        "rf6_strength_span": 0.15,
        "rf6_detection_ttl_bars": float(DETECTION_TTL_BARS),
        "max_frame_age_seconds": 180.0,  # RF1-inherited scalp frame dial
    },
)
WEAPON = WeaponManifest(
    strategy_id=SPEC.strategy_id,
    spec=SPEC,
    detectors=(LsrFlatFundingFadeDetector(),),
    blueprint=LsrFlatFundingScalpBlueprint(),
    trigger_evaluators=TRIGGER_EVALUATORS,
    invalidation_evaluators=INVALIDATION_EVALUATORS,
)


__all__ = ["WEAPON"]
