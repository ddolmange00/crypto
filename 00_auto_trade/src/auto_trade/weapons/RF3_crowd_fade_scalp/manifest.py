"""Manifest for the active RF3_crowd_fade_scalp weapon (derived-field spec).

Declares three :class:`StrategyFieldRequirement` entries — the derived
``crowd_top_divergence`` and ``crowd_top_divergence_z`` scalars and the
``taker_buy_sell_ratio`` field — all of which must pass the strategy requirement
gate (``strategy/requirements.py``) before any RF3 detector runs.

Freshness dials (cadence facts, not profit constants): all three fields are
5m-bucket derivatives of the /futures/data ratio endpoints, so they inherit the
RF6 positioning cadence — a fresh fetch can carry a bucket up to ~300s old, so
the event dial is two bucket cadences = 600s and the receive dial stays at the
180s scalp frame tolerance (verdict 5; RF6 manifest pattern).
"""

from auto_trade.observe.indicators import wilder_lookback
from auto_trade.observe.models import MarketRegime, Timeframe
from auto_trade.observe.source_fields import (
    CROWD_TOP_DIVERGENCE_FIELD,
    CROWD_TOP_DIVERGENCE_Z_FIELD,
    SOURCE_NAME,
)
from auto_trade.strategy.manifest import WeaponManifest
from auto_trade.strategy.models import EvidenceGroup
from auto_trade.strategy.spec import (
    CandleRequirement,
    FieldValueKind,
    GapPolicy,
    StrategyFieldRequirement,
    StrategySpec,
    StrategyState,
)

from .blueprint import CrowdFadeScalpBlueprint
from .detectors import CrowdTopDivergenceFadeDetector
from .evaluators import INVALIDATION_EVALUATORS, TRIGGER_EVALUATORS


# Event-age ceilings sized to the SERIES' REAL publication cycle, not to wishful freshness
# (04-7, 2026-08-04 라이브 프로브 실측): the /futures/data 5m-bucket series stamp rows at the
# bucket boundary, so even a promptly-published series' freshest point ages through
# [~296s, ~596s] within each cycle (global/top LSR observed exactly that). The old 600s
# ceiling left a 4s margin on those and tripped EVERY cycle tail on the taker series, which
# publishes ONE FULL BUCKET LATER (observed freshest age 596s at the same instant the LSR
# series read 296s → taker freshest cycles [~596s, ~896s]). Result at HEAD: RF3 self-starved
# on `required_field_event_stale:taker_buy_sell_ratio` for 52,948 of 126,306 observations
# (41.9%). Ceilings below = cycle(300s) × (buckets the freshest point can lag) + 60s
# scan/transfer margin; the producer always takes the newest row, so the ceiling only ever
# REJECTS during a genuine outage — it never selects older data.
_POSITIONING_FRESHNESS = dict(
    allowed_sources=frozenset({SOURCE_NAME}),
    max_event_age_seconds=660.0,  # LSR-derived pair: freshest ≤ ~596s + margin
    max_receive_age_seconds=180.0,
    value_kind=FieldValueKind.NUMBER,
)

_TAKER_FRESHNESS = dict(
    allowed_sources=frozenset({SOURCE_NAME}),
    max_event_age_seconds=960.0,  # taker publishes one bucket late: freshest ≤ ~896s + margin
    max_receive_age_seconds=180.0,
    value_kind=FieldValueKind.NUMBER,
)


SPEC = StrategySpec(
    strategy_id="RF3_crowd_fade_scalp",
    label="Crowd<->smart-money divergence fade scalp (robust-z extreme + taker flip)",
    family="positioning_fade",
    style="scalp",
    detector_ids=("rf3_crowd_top_divergence_fade",),
    blueprint_id="RF3_CROWD_FADE_SCALP_V1",
    required_evidence=frozenset({EvidenceGroup.POSITIONING_SENTIMENT}),
    state=StrategyState.ACTIVE,
    # Legacy had no primary-regime concept (it relied on a confluence directional
    # block); mapped to the non-trending V3 regimes, UNKNOWN excluded fail-closed.
    allowed_regimes=frozenset({MarketRegime.RANGE, MarketRegime.TRANSITION}),
    field_requirements=(
        StrategyFieldRequirement(name=CROWD_TOP_DIVERGENCE_FIELD, **_POSITIONING_FRESHNESS),
        StrategyFieldRequirement(name=CROWD_TOP_DIVERGENCE_Z_FIELD, **_POSITIONING_FRESHNESS),
        StrategyFieldRequirement(name="taker_buy_sell_ratio", **_TAKER_FRESHNESS),
    ),
    candle_requirements=(
        # Legacy minimum bars (crowd_fade_signal.py:44 _MIN_CANDLES); freshness =
        # one closed 15m bar.
        CandleRequirement(
            Timeframe.M15,
            max(30, wilder_lookback(14) + 1),
            900.0,
            GapPolicy.REJECT,
            indicator_period_parameters=("rf3_atr_period",),
            trigger_excluded_indicator_parameters=("rf3_atr_period",),
            lookback_parameter="rf3_lookback_15m",
        ),
    ),
    parameters={
        # Legacy-inherited dials — trade/strategy/engines/crowd_fade_signal.py
        "rf3_lookback_15m": 30.0,  # :44 _MIN_CANDLES
        "rf3_z_threshold": 2.0,  # :48-56 _z_threshold default (CRYPTO_CROWD_FADE_Z)
        "rf3_atr_period": 14.0,  # :43 _ATR_PERIOD
        "rf3_stop_atr_mult": 1.30,  # fade_sl_tp sl_mult default (setup_primitives.py:468)
        "rf3_wick_buffer_mult": 0.10,  # fade_sl_tp wick floor term (setup_primitives.py:482,491)
        "rf3_reliability": 0.55,  # RF1-inherited dial
        # strength 형상 + 검출 수명(봉) — detectors.py 하드코드 0.50/0.15·_TIMEFRAME_TTL_BARS
        # 승격(N9/N10, 2026-08-16). fingerprint 되는 config 딕트에는 넣지 않는다.
        "rf3_strength_base": 0.50,
        "rf3_strength_span": 0.15,
        "rf3_detection_ttl_bars": 2.0,
        "max_frame_age_seconds": 180.0,  # RF1-inherited scalp frame dial
    },
)
WEAPON = WeaponManifest(
    strategy_id=SPEC.strategy_id,
    spec=SPEC,
    detectors=(CrowdTopDivergenceFadeDetector(),),
    blueprint=CrowdFadeScalpBlueprint(),
    trigger_evaluators=TRIGGER_EVALUATORS,
    invalidation_evaluators=INVALIDATION_EVALUATORS,
)


__all__ = ["WEAPON"]
