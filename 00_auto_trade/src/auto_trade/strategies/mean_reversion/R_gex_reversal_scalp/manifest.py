"""Manifest for the observe-only R_gex_reversal_scalp weapon (PASSIVE_OBSERVE, fact-based spec).

NO ``StrategyFieldRequirement`` HERE, ON PURPOSE. The options-pin input does not arrive as an
``Observed`` field on the symbol snapshot — it arrives as a typed
:class:`~auto_trade.market_data.gamma_fact.GammaPinFact` on the :class:`DetectionContext`, graded by the
composition root (``app/gamma_pin.py``) against BOTH the store row's age and the producer's own
chain-freshness grade. Declaring a field requirement for it would name a key
``strategy/requirements.py`` can never find, which fails every cell closed. The Binance fields this
weapon does need (the closed 15m window) are declared as a candle requirement below; the freshness
of the pin itself is enforced where the fact is built, and the detector additionally refuses any
fact that is not ``usable``.

DIALS ARE MEASUREMENT SEEDS, NOT TUNED CONSTANTS. This weapon has no live sample yet, so every
number below is stated with its reason and is expected to move once the funnel has a census:

* ``gex_expiry_max_hours = 24`` — Deribit lists DAILY expiries, so a one-day window is exactly
  "the next settlement", not a horizon guess.
* ``gex_min_displacement_frac = 0.005`` / ``gex_pin_band_frac = 0.002`` — the fade needs room to
  revert and the pin is a zone, not a tick. NOTE the interaction, measured not assumed: with the
  default round-trip fee the universal cost floor is 0.303%, so a displacement near the 0.5% floor
  leaves ~0.30% to the near edge of the pin band and lands on the boundary — such setups DEFER as
  ``pin_inside_cost_floor`` rather than firing. That is the intended fail-closed direction, and the
  deferral counter is what will size how much of the population it removes.
* ``gex_min_wall_notional = 0.0`` — DISABLED until measured. A non-zero floor would be an invented
  liquidity threshold; zero means "no screen", and the wall notional is recorded on every detection
  so the threshold can be fitted to the realised distribution instead of guessed (0-A).
* ``gex_reversal_body_frac = 0.5`` — UNMEASURED PRIOR. "Half the range is a directional bar" is a
  common convention, but ``strategy/pattern_primitives`` does NOT contain that line (its reversal
  grammars use shadow-to-body ratios: hammer 2x body, pin bar 60%/20% of range), so this is not
  inherited from anything measured here.
* ``gex_non_panic_range_atr_mult = 2.0`` — UNMEASURED PRIOR, seeded at a familiar number. The
  liquidation-cascade classifier uses the same 2.0 but for a DIFFERENT predicate: a 1-minute bar's
  range against ATR(15m) (cross-horizon), whereas this compares a 15m bar against its own ATR(15m).
  The cascade calibration therefore transfers nothing; only the digit is shared.
* ``gex_stop_atr_mult = 0.25`` / ``gex_swing_lookback_bars = 5`` — the legacy ``combined:swing+atr``
  stop basis: structure names the level, ATR sizes the noise cushion.
* ``gex_atr_period`` / ``gex_lookback_15m`` / ``gex_reliability`` / ``max_frame_age_seconds`` —
  the shared fade-family dials (RF1/RF3/RF6).

NOT A DIAL: the minimum time to expiry is DERIVED from the trigger window (``constants.py``
``MIN_SECONDS_TO_EXPIRY``), which both this weapon's detector and its blueprint import. A free dial
there could drift below the trigger patience and admit setups that can only confirm after
settlement.

HOW THE REMOVED POPULATION IS MEASURED. The cost floor and the fill-time re-check are TWO counters
and both must be summed to size what the economics removes: the 04 materialization DEFER
(``pin_inside_cost_floor``) and the 05/06 abandon at fill time
(``target_reward_under_fee_floor_at_fill``). Reading either alone under-counts, because a setup that
cleared the floor at birth can fail it at the fill price.
"""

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

from .blueprint import GexReversalScalpBlueprint
from .detectors import (
    DETECTION_TTL_BARS,
    GEX_LOOKBACK_15M_DEFAULT,
    GEX_LOOKBACK_15M_SECONDS,
    GexExpiryPinFadeDetector,
)
from .evaluators import INVALIDATION_EVALUATORS, TRIGGER_EVALUATORS


SPEC = StrategySpec(
    strategy_id="R_gex_reversal_scalp",
    family_id=FamilyId.VALUE_REVERSION,
    variant_id="OPTION_PIN",
    evidence_role=EvidenceRole.TARGET,
    execution_profile=ExecutionProfile.SCALP,
    location_type="OPTION_PIN",
    trigger_type="NONE",
    legacy_strategy_id="R_gex_reversal_scalp",
    label="Expiry max-pain fade (sign-free options positioning)",
    family=StrategyFamily.POSITIONING_FUNDING_IMBALANCE,
    variant="gex_expiry_pin_fade",
    mechanism=(
        "만기 근처 옵션 포지셔닝(max-pain)은 비패닉 변위를 핀 가격으로 되돌리는 압력을 만든다."
    ),
    evidence_status=EvidenceStatus.OPERATIONAL,
    # HOLDING HORIZON, honestly labelled: the thesis runs to the option's settlement — up to
    # ``gex_expiry_max_hours`` = 24h, i.e. ~96 M15 bars — which is a DAY horizon, not a scalp.
    # The label is load-bearing: ``risk/sizing`` reads ``style_base_r_<style>`` (scalp 0.005 vs day
    # 0.01) and the materializer derives the exit STYLE from it (day => the patient SWING ratchet,
    # which is what a position held across hours needs). ⚠️ The strategy_id still says "scalp":
    # ``R_gex_reversal_scalp`` / ``R_GEX_REVERSAL_SCALP_V1`` are the LEGACY names reserved by
    # ``strategy/migration_manifest.py`` and renaming them would break that ledger's identity — the
    # id is a name, this field is the behaviour.
    style="day",
    detector_ids=("r_gex_expiry_pin_fade",),
    blueprint_id="R_GEX_REVERSAL_SCALP_V1",
    required_evidence=frozenset({EvidenceGroup.POSITIONING_SENTIMENT}),
    # 관측 전용 강등 근거(2026-09-05 2렌즈 무기 감사): 설계 RR ≈ 0.3 — 승률로 메울 수 없는
    # 기하다. 탐지·원장은 계속 남긴다(C8).
    state=StrategyState.PASSIVE_OBSERVE,
    # A pin fade is a counter-trend rotation (legacy thesis RANGE_REVERSAL); UNKNOWN excluded
    # fail-closed, TREND excluded because a trending market is running away from the pin.
    allowed_regimes=frozenset({MarketRegime.RANGE, MarketRegime.TRANSITION}),
    candle_requirements=(
        CandleRequirement(
            Timeframe.M15,
            max(30, wilder_lookback(14) + 1),
            900.0,
            GapPolicy.REJECT,
            indicator_period_parameters=("gex_atr_period",),
            trigger_excluded_indicator_parameters=("gex_atr_period",),
            lookback_parameter="gex_lookback_15m",
            lookback_seconds=GEX_LOOKBACK_15M_SECONDS,
        ),
    ),
    parameters={
        "gex_lookback_15m": float(GEX_LOOKBACK_15M_DEFAULT),
        "gex_atr_period": 14.0,
        "gex_swing_lookback_bars": 5.0,
        "gex_expiry_max_hours": 24.0,
        "gex_min_displacement_frac": 0.005,
        "gex_pin_band_frac": 0.002,
        "gex_min_wall_notional": 0.0,
        "gex_reversal_body_frac": 0.5,
        "gex_non_panic_range_atr_mult": 2.0,
        "gex_stop_atr_mult": 0.25,
        "gex_reliability": 0.55,
        # strength 형상 + 검출 수명(봉) — detectors.py 하드코드 0.50/0.15·DETECTION_TTL_BARS
        # 승격(N9/N10, 2026-08-16). fingerprint 되는 config 딕트에는 넣지 않는다.
        "gex_strength_base": 0.50,
        "gex_strength_span": 0.15,
        "gex_detection_ttl_bars": float(DETECTION_TTL_BARS),
        "max_frame_age_seconds": 180.0,
    },
)
WEAPON = WeaponManifest(
    strategy_id=SPEC.strategy_id,
    spec=SPEC,
    detectors=(GexExpiryPinFadeDetector(),),
    blueprint=GexReversalScalpBlueprint(),
    trigger_evaluators=TRIGGER_EVALUATORS,
    invalidation_evaluators=INVALIDATION_EVALUATORS,
)


__all__ = ["WEAPON"]
