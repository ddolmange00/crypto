"""Manifest for the active RF3_crowd_fade_scalp weapon (derived-field spec).

Declares two :class:`StrategyFieldRequirement` entries — the derived
``crowd_top_divergence`` and ``crowd_top_divergence_z`` scalars — plus one
:class:`OrganRequirement` on the bar-aligned BAR_FLOW organ, all of which must pass
the strategy requirement gate (``strategy/requirements.py``) before any RF3 detector
runs.

Freshness dials (cadence facts, not profit constants): both fields are 5m-bucket
derivatives of the /futures/data ratio endpoints, so they inherit the RF6 positioning
cadence — a fresh fetch can carry a bucket up to ~300s old, so the event dial is two
bucket cadences = 600s and the receive dial stays at the 180s scalp frame tolerance
(verdict 5; RF6 manifest pattern).

2026-09-05 (게이트 감사, S1) moved the aggressor-flip confirmation off the
``taker_buy_sell_ratio`` FIELD and onto the BAR_FLOW organ. The field is a 5m bucket
that publishes one full bucket late: its freshest reading ages through [~596s, ~896s],
so a "confirmation" of a 15m closed bar was routinely built on flow up to ~16 minutes
old — for a scalp fade that is not confirmation of the trigger at all, and the 960s
ceiling the last slice had to grant it is the measure of the problem, not its fix. The
BAR_FLOW organ answers the same question (net aggressor imbalance) from the taker
aggregates carried in the SAME kline response the trigger bar comes from: bar-aligned,
zero extra requests, no publication lag. The field is retained as a recorded fact only
(no requirement, no gate) so the two reads stay comparable in the ledger.
"""

from auto_trade.market_data.indicators import wilder_lookback
from auto_trade.market_data.models import BAR_FLOW_FACT_VERSION, MarketRegime, Timeframe
from auto_trade.market_data.source_fields import (
    CROWD_TOP_DIVERGENCE_FIELD,
    CROWD_TOP_DIVERGENCE_Z_FIELD,
    SOURCE_NAME,
)
from auto_trade.strategies.manifest import WeaponManifest
from auto_trade.strategies.models import EvidenceGroup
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

from .blueprint import CrowdFadeScalpBlueprint
from .detectors import (
    CrowdTopDivergenceFadeDetector,
    DETECTION_TTL_BARS,
    RF3_LOOKBACK_15M_DEFAULT,
    RF3_LOOKBACK_15M_SECONDS,
)
from .evaluators import INVALIDATION_EVALUATORS, TRIGGER_EVALUATORS


# Event-age ceilings sized to the SERIES' REAL publication cycle, not to wishful freshness
# (04-7, 2026-08-04 라이브 프로브 실측): the /futures/data 5m-bucket series stamp rows at the
# bucket boundary, so even a promptly-published series' freshest point ages through
# [~296s, ~596s] within each cycle (global/top LSR observed exactly that). The old 600s
# ceiling left a 4s margin on those and tripped EVERY cycle tail on the taker series, which
# publishes ONE FULL BUCKET LATER (observed freshest age 596s at the same instant the LSR
# series read 296s → taker freshest cycles [~596s, ~896s]). Result at HEAD: RF3 self-starved
# on `required_field_event_stale:taker_buy_sell_ratio` for 52,948 of 126,306 observations
# (41.9%). The ceiling below = cycle(300s) × (buckets the freshest point can lag) + 60s
# scan/transfer margin; the producer always takes the newest row, so the ceiling only ever
# REJECTS during a genuine outage — it never selects older data.
# The taker series is no longer declared at all (2026-09-05): raising a ceiling to admit
# ~16-minute-old flow was treating the symptom. The confirmation now reads the bar-aligned
# BAR_FLOW organ instead (see the module docstring), and this dial pair covers only the
# LSR-derived divergence scalars, whose 5m-bucket cadence is intrinsic to the signal itself.
_POSITIONING_FRESHNESS = dict(
    allowed_sources=frozenset({SOURCE_NAME}),
    max_event_age_seconds=660.0,  # LSR-derived pair: freshest ≤ ~596s + margin
    max_receive_age_seconds=180.0,
    value_kind=FieldValueKind.NUMBER,
)


SPEC = StrategySpec(
    strategy_id="RF3_crowd_fade_scalp",
    family_id=FamilyId.CROWDING_FADE,
    variant_id="CROWD_SMART_DIVERGENCE",
    evidence_role=EvidenceRole.EXECUTABLE,
    execution_profile=ExecutionProfile.SCALP,
    location_type="NONE",
    trigger_type="DIVERGENCE_REVERSAL",
    legacy_strategy_id="RF3_crowd_fade_scalp",
    label="Crowd<->smart-money divergence fade scalp (robust-z extreme + taker flip)",
    family=StrategyFamily.POSITIONING_FUNDING_IMBALANCE,
    variant="crowd_top_divergence_fade",
    mechanism=(
        "군중과 스마트머니의 포지셔닝 괴리가 robust-z 극단에 닿고 테이커 흐름이 뒤집히면 과밀한 군중 쪽이 밀린다."
    ),
    evidence_status=EvidenceStatus.OPERATIONAL,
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
            lookback_seconds=RF3_LOOKBACK_15M_SECONDS,
        ),
    ),
    # Bar-aligned aggressor flow of the SAME 15m window the trigger bar closes in — the
    # replacement for the 5m-bucket taker field (2026-09-05, module docstring). Only the
    # two members the detector reads are declared, so the gate fails closed on exactly the
    # readings it consumes: ``delta_ratio`` (this bar's taker imbalance, the like-for-like
    # re-expression of "taker ratio ≷ 1") and ``delta_z`` (that imbalance standardised
    # against the window's earlier bars). ``cvd_slope``/``divergence`` are deliberately NOT
    # declared — they are window-drift reads this detector does not consume, and declaring
    # them would fail the frame closed for facts nobody uses. INCLUDE_LATEST_CLOSED is the
    # right cutoff here (and the organ's own default): the confirmation is ABOUT the trigger
    # bar, so excluding it would answer a different question. It is not lookahead — the bar
    # is closed, and the z's baseline is the strictly-earlier bars by construction
    # (``bar_delta_robust_z``: the newest bar is never part of its own baseline).
    organ_requirements=(
        OrganRequirement(
            DerivedOrgan.BAR_FLOW,
            Timeframe.M15,
            frozenset({"delta_ratio", "delta_z"}),
            BAR_FLOW_FACT_VERSION,
        ),
    ),
    parameters={
        # Legacy-inherited dials — trade/strategy/engines/crowd_fade_signal.py
        "rf3_lookback_15m": float(RF3_LOOKBACK_15M_DEFAULT),  # :44 _MIN_CANDLES
        "rf3_z_threshold": 2.0,  # :48-56 _z_threshold default (CRYPTO_CROWD_FADE_Z)
        # Aggressor-flip boundary on the BAR_FLOW delta z (2026-09-05). 0.0 = a pure SIGN
        # test, which is the honest port of what the legacy field gate asked ("taker ratio
        # ≷ 1", also a sign test) onto the standardised reading — the flip must be present,
        # and no magnitude is claimed. A magnitude here would be an invented dial (0-A): the
        # live distribution of this z per symbol/timeframe is unmeasured, and
        # ``delta_z_baseline_bars`` is being recorded for exactly that measurement. Raise it
        # only against that distribution.
        "rf3_flow_flip_z": 0.0,
        "rf3_atr_period": 14.0,  # :43 _ATR_PERIOD
        "rf3_stop_atr_mult": 1.30,  # fade_sl_tp sl_mult default (setup_primitives.py:468)
        "rf3_wick_buffer_mult": 0.10,  # fade_sl_tp wick floor term (setup_primitives.py:482,491)
        "rf3_reliability": 0.55,  # RF1-inherited dial
        # strength 형상 + 검출 수명(봉) — detectors.py 하드코드 0.50/0.15·DETECTION_TTL_BARS
        # 승격(N9/N10, 2026-08-16). fingerprint 되는 config 딕트에는 넣지 않는다.
        "rf3_strength_base": 0.50,
        "rf3_strength_span": 0.15,
        "rf3_detection_ttl_bars": float(DETECTION_TTL_BARS),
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
