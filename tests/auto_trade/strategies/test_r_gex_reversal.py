"""R_gex_reversal_scalp: the sign-free expiry max-pain fade (detector gates + 04 geometry).

The pin arrives as a typed ``GammaPinFact`` on the DetectionContext, so these tests inject the fact
directly — no store, no network, no gamma-lane import from the weapon side (the record-only lock
``tests/auto_trade/market_data/test_macro_collector.py::test_the_gamma_lane_reaches_no_judgment_module``
proves the weapon never reaches the plane; here we prove it reaches the FACT).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from auto_trade.setup.geometry_primitives.structural_stop import StructuralStopPolicy
from auto_trade.market_data.gamma_fact import GammaPinFact, abstain
from auto_trade.market_data.health import DataHealth, DataHealthState
from auto_trade.market_data.models import (
    CandleBar,
    MarketConditionSet,
    MarketOverlay,
    MarketRegime,
    OBSERVE_ONLY_OVERLAYS,
    SymbolSnapshot,
    Timeframe,
)
from auto_trade.market_data.quality import FieldMeta, FieldQuality, Observed
from auto_trade.setup.blueprint import BlueprintCannotMaterialize
from auto_trade.setup.geometry_primitives.structural_target import (
    DEFAULT_STRUCTURAL_TARGET_POLICY,
    StructuralTargetPolicy,
)
from auto_trade.setup.materializer import MaterializationAction, materialize_scenario
from auto_trade.setup.models import ExitStyle, ThesisKind
from auto_trade.strategies.confluence import combine_detections
from auto_trade.strategies.detector import DetectionContext, DetectorConfigurationError
from auto_trade.strategies.manifest import validate_arsenal
from auto_trade.strategies.models import AnchorKind, Side
from auto_trade.strategies.spec import StrategyFamily, StrategyState
from auto_trade.strategies.mean_reversion.R_gex_reversal_scalp.blueprint import GexReversalScalpBlueprint
from auto_trade.strategies.mean_reversion.R_gex_reversal_scalp import (
    MIN_SECONDS_TO_EXPIRY,
    RETEST_BARS,
    TIMEFRAME_SECONDS,
)
from auto_trade.strategies.mean_reversion.R_gex_reversal_scalp.detectors import (
    GexExpiryPinFadeDetector,
    GexPinGeometry,
)
from auto_trade.strategies.mean_reversion.R_gex_reversal_scalp.manifest import SPEC, WEAPON
from tests.auto_trade.strategies.warmup_support import prepend_flat_history
from tests.auto_trade.strategies.test_pilot_detectors import NOW, _book
from tests.auto_trade.weapon_fixtures import all_blueprints, all_detectors, assembly, manifests

#: 이 파일의 픽스처는 무기 **기하 산술**을 보는 것이라 구조 질의가 뜻을 갖지 않는다(밴드가
#: 가격의 2% 폭이거나 캔들 창이 ATR warm-up 에 못 미친다). U13 구조-스탑 관문을 **명시적으로**
#: 끈 채 읽는다 — 기본값이 조용히 꺼지는 것이 아니라 호출부가 사유와 함께 선택한다
#: (U12 ``_NO_STRUCTURE_GATE`` 와 같은 규율). 관문 계약 =
#: ``tests/auto_trade/setup/test_structural_stop_gate.py``.
_NO_STOP_GATE = StructuralStopPolicy(enforced=False)


_DETECTOR_ID = "r_gex_expiry_pin_fade"
_PIN = 100.0
# Fixture geometry (all values chosen so each gate can be crossed one at a time):
#   prior bars  high 101.1 / low 100.7 / close 100.9  -> TR 0.40 every bar -> ATR(14) = 0.40
#   SHORT trigger 100.9 open / 101.00 high / 100.65 low / 100.70 close
#     displacement (100.70 - 100)/100 = 0.70%  (>= 0.50% floor)
#     body 0.20 / range 0.35 = 57%             (>= 50% floor)
#     range 0.35 <= 2 x ATR = 0.80             (non-panic)
_ATR = 0.35336583837451113

GATING_OVERLAYS = tuple(
    overlay for overlay in MarketOverlay if overlay not in OBSERVE_ONLY_OVERLAYS
)


def _candle(open_, high, low, close, *, index, count, minutes=15, volume=100.0):
    start = NOW - timedelta(minutes=minutes * count)
    open_time = start + timedelta(minutes=minutes * index)
    return CandleBar(
        open_time=open_time,
        close_time=open_time + timedelta(minutes=minutes),
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=volume,
    )


def _series(rows):
    count = len(rows)
    return tuple(_candle(*row, index=index, count=count) for index, row in enumerate(rows))


def _short_series(*, trigger=None, count=30):
    rows = [(100.9, 101.1, 100.7, 100.9) for _ in range(count - 1)]
    rows.append(trigger or (100.9, 101.0, 100.65, 100.70))
    return _series(rows)


def _long_series(*, trigger=None, count=30):
    """Mirror of the short fixture below the pin (prior close 99.1, trigger closes back up)."""
    rows = [(99.1, 99.3, 98.9, 99.1) for _ in range(count - 1)]
    rows.append(trigger or (99.1, 99.35, 99.0, 99.30))
    return _series(rows)


def _short_series_at(displacement, *, count=30):
    """A firing SHORT fixture whose trigger closes EXACTLY ``displacement`` above the pin."""
    close = _PIN * (1.0 + displacement)
    open_ = close + 0.20  # bearish body 0.20 of a 0.35 range = 57% (clears the body gate)
    rows = [(open_, open_ + 0.20, open_ - 0.20, open_) for _ in range(count - 1)]
    rows.append((open_, open_ + 0.10, close - 0.05, close))
    return _series(rows)


def _long_series_at(displacement, *, count=30):
    """A firing LONG fixture whose trigger closes EXACTLY ``displacement`` below the pin."""
    close = _PIN * (1.0 - displacement)
    open_ = close - 0.20
    rows = [(open_, open_ + 0.20, open_ - 0.20, open_) for _ in range(count - 1)]
    rows.append((open_, close + 0.05, open_ - 0.10, close))
    return _series(rows)


def _fact(**overrides) -> GammaPinFact:
    payload = dict(
        currency="BTC",
        usable=True,
        reason="pin_observed",
        observed_at=NOW,
        snapshot_age_seconds=45.0,
        max_pain=_PIN,
        max_pain_expiry=NOW + timedelta(hours=6),
        dominant_wall_strike=104.0,
        dominant_wall_notional=1.2e8,
        gamma_notional_total=4.0e8,
        gamma_flip_level=98.5,
    )
    payload.update(overrides)
    return GammaPinFact(**payload)


def _snapshot(*, m15, regime=MarketRegime.RANGE, overlays=frozenset()):
    mark = Observed(
        m15[-1].close,
        FieldMeta(
            source="binance_public",
            event_time=NOW,
            received_time=NOW,
            received_monotonic=1.0,
            sequence=None,
            quality=FieldQuality.VALID,
        ),
    )
    return SymbolSnapshot(
        frame_id="frame-1",
        symbol="BTCUSDT",
        captured_at=NOW,
        coherent_watermark=NOW,
        fields={"mark": mark},
        candles={
            Timeframe.M15: prepend_flat_history(
                m15, SPEC.candle_requirements[0].minimum_bars
            )
        },
        data_health=DataHealth(DataHealthState.HEALTHY),
        market_conditions=MarketConditionSet(regime, overlays, ("fixture",), NOW, 1),
    )


def _context(snapshot, fact, *, spec=SPEC):
    return DetectionContext(snapshot, _book(), spec, NOW, gamma_pin=fact)


def _detect(*, series=None, fact=None, spec=SPEC, **snapshot_kwargs):
    snapshot = _snapshot(m15=series if series is not None else _short_series(), **snapshot_kwargs)
    return GexExpiryPinFadeDetector().evaluate(
        _context(snapshot, _fact() if fact is None else fact, spec=spec)
    )


def _opinion(detection, side):
    return combine_detections(
        SPEC,
        (detection,),
        side=side,
        symbol="BTCUSDT",
        frame_id="frame-1",
        evaluated_at=NOW,
        situation_hint="options_positioning",
    )


# ── The fade fires on displacement + turn + calm ─────────────────────────────


def test_price_above_the_pin_fades_short_toward_it() -> None:
    detection = _detect()

    assert detection is not None
    assert detection.side is Side.SHORT
    assert detection.facts["gex_pin"] == pytest.approx(_PIN)
    assert detection.facts["gex_pin_source"] == "max_pain"
    assert detection.facts["gex_displacement_frac"] == pytest.approx(0.007)
    assert detection.facts["gex_hours_to_expiry"] == pytest.approx(6.0)
    assert detection.facts["atr_15m"] == pytest.approx(_ATR)
    assert tuple(anchor.kind for anchor in detection.micro_anchors) == (
        AnchorKind.GEX,
        AnchorKind.REJECTION_BODY,
        AnchorKind.PRIOR_STOP,
    )


def test_price_below_the_pin_fades_long_toward_it() -> None:
    detection = _detect(series=_long_series())

    assert detection is not None
    assert detection.side is Side.LONG
    assert detection.facts["gex_displacement_frac"] == pytest.approx(-0.007)


def test_the_pin_anchor_is_the_declared_band_and_carries_replayable_geometry() -> None:
    detection = _detect()
    pin_anchor = detection.micro_anchors[0]

    assert pin_anchor.kind is AnchorKind.GEX
    assert pin_anchor.band.mid == pytest.approx(_PIN)
    assert pin_anchor.band.low == pytest.approx(_PIN * (1 - 0.002))
    assert pin_anchor.band.high == pytest.approx(_PIN * (1 + 0.002))
    assert isinstance(pin_anchor.geometry_payload, GexPinGeometry)
    assert pin_anchor.geometry_payload.pin_source == "max_pain"
    assert pin_anchor.source.endswith(":max_pain")


def test_the_invalidation_anchor_is_the_swing_extreme_plus_an_atr_cushion() -> None:
    detection = _detect()
    stop = detection.micro_anchors[2]

    # SHORT: swing high over the last 5 bars (101.1) + 0.25 x ATR.
    assert stop.band.high == pytest.approx(101.1 + 0.25 * _ATR)
    assert stop.band.mid == pytest.approx(100.70)  # entry reference = trigger close


# ── The fact is a boundary, not an optional hint ─────────────────────────────


def test_a_symbol_with_no_option_chain_abstains() -> None:
    snapshot = _snapshot(m15=_short_series())
    assert (
        GexExpiryPinFadeDetector().evaluate(
            DetectionContext(snapshot, _book(), SPEC, NOW, gamma_pin=None)
        )
        is None
    )


@pytest.mark.parametrize(
    "reason", ("no_feed(collector_unwired)", "read_failed", "stale:1200s", "chain_dead")
)
def test_an_unusable_fact_never_fires_whatever_its_reason(reason) -> None:
    assert _detect(fact=abstain("BTC", reason)) is None


def test_a_wall_only_reading_cannot_carry_the_expiry_thesis() -> None:
    """All-expiry wall != expiry-local pin (option_gamma's horizon warning) — abstain."""
    wall_only = _fact(max_pain=None, max_pain_expiry=None, dominant_wall_strike=_PIN)
    assert wall_only.usable and wall_only.pin_source == "dominant_wall"
    assert _detect(fact=wall_only) is None


# ── Gate table (one crossing per row) ────────────────────────────────────────


def test_an_expiry_beyond_the_window_abstains() -> None:
    assert _detect(fact=_fact(max_pain_expiry=NOW + timedelta(hours=24.5))) is None


def test_an_expiry_exactly_at_the_window_still_fires() -> None:
    assert _detect(fact=_fact(max_pain_expiry=NOW + timedelta(hours=24))) is not None


def test_an_already_passed_expiry_abstains() -> None:
    assert _detect(fact=_fact(max_pain_expiry=NOW - timedelta(minutes=1))) is None


# ── Time-to-expiry FLOOR: no entry that can only confirm after settlement ────


def test_the_expiry_floor_is_derived_from_the_trigger_window_not_dialled() -> None:
    assert MIN_SECONDS_TO_EXPIRY == TIMEFRAME_SECONDS * (RETEST_BARS + 1) == 3600
    assert "gex_min_seconds_to_expiry" not in SPEC.parameters  # not a free dial


def test_a_setup_that_cannot_confirm_before_settlement_abstains() -> None:
    """6 minutes to expiry: the trigger needs a whole new closed bar — entry would land post-pin."""
    assert _detect(fact=_fact(max_pain_expiry=NOW + timedelta(minutes=6))) is None


def test_exactly_at_the_derived_floor_still_fires() -> None:
    at_floor = _fact(max_pain_expiry=NOW + timedelta(seconds=MIN_SECONDS_TO_EXPIRY))
    below = _fact(max_pain_expiry=NOW + timedelta(seconds=MIN_SECONDS_TO_EXPIRY - 1))
    assert _detect(fact=at_floor) is not None
    assert _detect(fact=below) is None


# ── currency <-> symbol binding (a pin from another asset is not a pin) ──────


def test_a_fact_for_another_currency_is_refused() -> None:
    assert _detect(fact=_fact(currency="ETH")) is None


# ── price-frame basis is RECORDED, never applied ────────────────────────────


def test_the_venue_price_frame_basis_is_recorded_but_not_corrected() -> None:
    detection = _detect(fact=_fact(deribit_spot=100.5))
    # basis = pin / venue spot - 1 = 100/100.5 - 1
    assert detection.facts["gex_pin_spot_basis"] == pytest.approx(100.0 / 100.5 - 1.0)
    assert detection.facts["gex_venue_spot"] == pytest.approx(100.5)
    assert detection.micro_anchors[0].geometry_payload.pin_spot_basis == pytest.approx(
        100.0 / 100.5 - 1.0
    )
    # The pin COORDINATE itself is unchanged — the basis is measured, never applied.
    assert detection.facts["gex_pin"] == pytest.approx(_PIN)
    assert detection.micro_anchors[0].band.mid == pytest.approx(_PIN)


def test_an_absent_venue_spot_leaves_the_basis_unknown_not_zero() -> None:
    detection = _detect(fact=_fact(deribit_spot=None))
    assert detection.facts["gex_pin_spot_basis"] is None


def test_displacement_below_the_floor_abstains() -> None:
    # close 100.40 -> 0.40% displacement, under the 0.50% floor.
    series = _short_series(trigger=(100.60, 100.70, 100.35, 100.40))
    assert _detect(series=series) is None


def test_a_bar_that_closed_away_from_the_pin_is_not_a_turn() -> None:
    # A bullish bar while price sits ABOVE the pin: no rotation back, no fade.
    series = _short_series(trigger=(100.70, 101.05, 100.65, 100.95))
    assert _detect(series=series) is None


def test_a_thin_body_is_not_a_turn() -> None:
    # Bearish but the body is 20% of the range — indecision, not a rejection.
    series = _short_series(trigger=(100.77, 101.00, 100.65, 100.70))
    detection = _detect(series=series)
    assert detection is None


def test_a_panic_bar_abstains() -> None:
    # Range 1.30 > 2 x ATR (0.80): an impulse, not a drift the pin can pull back.
    series = _short_series(trigger=(101.90, 101.95, 100.65, 100.70))
    assert _detect(series=series) is None


def test_a_trend_or_unknown_regime_fails_closed() -> None:
    for regime in (MarketRegime.TREND, MarketRegime.UNKNOWN):
        assert _detect(regime=regime) is None


@pytest.mark.parametrize("overlay", GATING_OVERLAYS)
def test_a_blocked_overlay_fails_closed(overlay) -> None:
    assert _detect(overlays=frozenset({overlay})) is None


def test_an_observe_only_overlay_does_not_gate() -> None:
    assert _detect(overlays=OBSERVE_ONLY_OVERLAYS) is not None


def test_the_wall_notional_screen_is_off_by_default_and_binds_when_dialled() -> None:
    thin = _fact(dominant_wall_notional=10.0)
    assert _detect(fact=thin) is not None  # default floor 0.0 = no screen

    screened = replace(SPEC, parameters={**SPEC.parameters, "gex_min_wall_notional": 1_000.0})
    assert _detect(fact=thin, spec=screened) is None


def test_an_incoherent_pin_band_dial_fails_loudly() -> None:
    """A band as wide as the firing displacement can only emit impossible geometry."""
    broken = replace(SPEC, parameters={**SPEC.parameters, "gex_pin_band_frac": 0.005})
    with pytest.raises(DetectorConfigurationError):
        _detect(spec=broken)


# ── 04 geometry: the target IS the pin ───────────────────────────────────────


def test_the_short_scenario_targets_the_pin_band_and_stops_past_the_swing() -> None:
    snapshot = _snapshot(m15=_short_series())
    detection = _detect()
    result = materialize_scenario(
        _opinion(detection, Side.SHORT), _book(), snapshot, all_blueprints(),
        stop_policy=_NO_STOP_GATE)

    assert result.action is MaterializationAction.MATERIALIZED
    candidate = result.candidate
    target = candidate.payoff.targets[0]
    assert target.band.reference == pytest.approx(_PIN)
    assert target.anchor_id == detection.micro_anchors[0].anchor_id
    assert target.exit_frac == pytest.approx(1.0)
    assert candidate.invalidation.boundary == pytest.approx(101.1 + 0.25 * _ATR)
    assert candidate.invalidation.noise_buffer == pytest.approx(101.1 + 0.25 * _ATR - 100.70)
    # Entry band = the reversal body; the pin sits below it and the stop above it.
    assert candidate.legs[0].band.low == pytest.approx(100.70)
    assert candidate.legs[0].band.high == pytest.approx(100.90)
    assert target.band.high < candidate.legs[0].band.low < candidate.invalidation.boundary
    assert candidate.legs[0].trigger.timeframe == Timeframe.M15.value
    assert candidate.legs[0].trigger.not_before == detection.micro_anchors[1].confirmed_at
    assert candidate.expires_at is None  # 셋업은 시계가 아니라 가격이 죽인다


def test_the_long_scenario_mirrors_it() -> None:
    snapshot = _snapshot(m15=_long_series())
    detection = _detect(series=_long_series())
    result = materialize_scenario(
        _opinion(detection, Side.LONG), _book(), snapshot, all_blueprints(),
        stop_policy=_NO_STOP_GATE)

    assert result.action is MaterializationAction.MATERIALIZED
    candidate = result.candidate
    assert (
        candidate.invalidation.boundary
        < candidate.legs[0].band.high
        < candidate.payoff.targets[0].band.low
    )


def test_the_option_clock_is_ENFORCED_as_an_external_deadline() -> None:
    """The settlement instant lands on the ExitPolicy, which is what the manage lane reads.

    Without this the churn fix suppresses every clock exit for a signal-driven scenario and the
    "holding budget = option clock" claim is decoration (3채널 검수 수렴 급소).
    """
    snapshot = _snapshot(m15=_short_series())
    result = materialize_scenario(
        _opinion(_detect(), Side.SHORT), _book(), snapshot, all_blueprints(),
        stop_policy=_NO_STOP_GATE)
    policy = result.candidate.payoff.exit_policy

    assert policy is not None
    assert policy.external_deadline_at == NOW + timedelta(hours=6)
    # SECOND defence on the SAME clock — zero tail, so the two can never disagree.
    assert result.candidate.payoff.max_holding_seconds == 6 * 3600


def test_the_exit_policy_declares_a_mean_reversion_thesis_on_a_patient_style() -> None:
    snapshot = _snapshot(m15=_short_series())
    result = materialize_scenario(
        _opinion(_detect(), Side.SHORT), _book(), snapshot, all_blueprints(),
        stop_policy=_NO_STOP_GATE)
    policy = result.candidate.payoff.exit_policy
    assert policy is not None
    assert policy.thesis_kind is ThesisKind.MEAN_REVERSION
    assert policy.runner_fraction == pytest.approx(0.3)
    # style="day" (the honest holding horizon) derives the patient SWING ratchet — a position held
    # for hours must not be banked on the first weakening.
    assert policy.style is ExitStyle.SWING


def test_a_scenario_round_trips_its_external_deadline_through_the_store(tmp_path) -> None:
    """A deadline dropped by persistence would be a paper tiger: manage reads the REHYDRATED row."""
    from auto_trade.storage.scenario_store import SqliteScenarioStore

    snapshot = _snapshot(m15=_short_series())
    candidate = materialize_scenario(
        _opinion(_detect(), Side.SHORT), _book(), snapshot, all_blueprints(),
    stop_policy=_NO_STOP_GATE).candidate
    store = SqliteScenarioStore(tmp_path / "scenarios.sqlite3")
    from auto_trade.storage.scenario_store import WRITE_INSERTED

    assert store.write_candidate(candidate) == WRITE_INSERTED
    stored = store.active_scenarios(NOW)

    assert len(stored) == 1
    restored = stored[0].candidate
    assert restored.payoff.exit_policy.external_deadline_at == NOW + timedelta(hours=6)


def test_a_pin_inside_the_cost_floor_defers_rather_than_rejecting() -> None:
    """No "next pin" exists, so an unaffordable pin is a DEFERRED market condition."""
    snapshot = _snapshot(m15=_short_series())
    expensive = StructuralTargetPolicy(round_trip_fee_fraction=0.01, max_cost_to_reward=0.33)
    result = materialize_scenario(
        _opinion(_detect(), Side.SHORT),
        _book(),
        snapshot,
        all_blueprints(),
        target_policy=expensive,
        stop_policy=_NO_STOP_GATE)

    assert result.action is MaterializationAction.DEFER
    assert result.code == "pin_inside_cost_floor"


# ── Cost-floor BOUNDARY on the SHIPPED dials (fee 0.0005 x2, d 0.005, band 0.002) ──
#
# Worst-fill reward with displacement ``d`` and pin half-band ``b``:
#   SHORT  (d - b) / (1 + d) >= F   <=>   d >= (F + b) / (1 - F)
#   LONG   (d - b) / (1 - d) >= F   <=>   d >= (F + b) / (1 + F)
# with F = the BREAK-EVEN reward floor, which is direction-specific since S03 교정 2차 (the entry
# price is the denominator, so LONG and SHORT do not share one floor). The old F = fee / 0.33 was an
# arbitrary multiple and is gone from the target path entirely.
_F_LONG = DEFAULT_STRUCTURAL_TARGET_POLICY.min_target_reward_fraction_for(Side.LONG)
_F_SHORT = DEFAULT_STRUCTURAL_TARGET_POLICY.min_target_reward_fraction_for(Side.SHORT)
_BAND = 0.002
_SHORT_BREAKEVEN_D = (_F_SHORT + _BAND) / (1.0 - _F_SHORT)
_LONG_BREAKEVEN_D = (_F_LONG + _BAND) / (1.0 + _F_LONG)


def test_the_cost_floor_breakevens_are_where_the_algebra_says() -> None:
    assert _F_LONG == pytest.approx(0.00120072, abs=1e-8)
    assert _F_SHORT == pytest.approx(0.00119928, abs=1e-8)
    assert _SHORT_BREAKEVEN_D == pytest.approx(0.0032031, abs=1e-7)
    assert _LONG_BREAKEVEN_D == pytest.approx(0.0031969, abs=1e-7)
    # S03 교정 2차로 방향이 **뒤집혔다**: 하한이 임의 배수(수수료 x 3)에서 손익분기로 내려가면서
    # 최소 발화 변위(0.500%)가 이제 두 손익분기(약 0.320%)보다 위에 있다 — 발화한 셋업을 04 가
    # 비용으로 죽이는 일이 shipped dials 에서는 없어졌다. 옛 배수에서는 그 반대였고, 그것이
    # "04 가 06 보다 빡빡하다"는 결함의 R_gex 판이었다.
    assert SPEC.parameters["gex_min_displacement_frac"] > _SHORT_BREAKEVEN_D
    assert SPEC.parameters["gex_min_displacement_frac"] > _LONG_BREAKEVEN_D


@pytest.mark.parametrize(
    ("side", "displacement"),
    (
        (Side.SHORT, 0.00502),  # 발화 하한 바로 위 — 옛 배수에서는 DEFER 였다
        (Side.SHORT, 0.00510),
        (Side.LONG, 0.00501),
        (Side.LONG, 0.00505),
    ),
)
def test_every_firing_displacement_clears_the_break_even_floor(side, displacement) -> None:
    """shipped dials 에서는 발화 = 비용 통과다(하한이 발화 문턱 아래로 내려갔다)."""
    series = (
        _short_series_at(displacement) if side is Side.SHORT else _long_series_at(displacement)
    )
    snapshot = _snapshot(m15=series)
    detection = _detect(series=series)
    assert detection is not None and detection.side is side

    result = materialize_scenario(
        _opinion(detection, side), _book(), snapshot, all_blueprints(),
        stop_policy=_NO_STOP_GATE)
    assert result.action is MaterializationAction.MATERIALIZED


@pytest.mark.parametrize("side", (Side.SHORT, Side.LONG))
def test_the_cost_floor_still_fires_when_the_round_trip_is_expensive(side) -> None:
    """가드 도달가능성: 하한 자체는 살아 있고, 요율이 오르면 같은 셋업을 실제로 DEFER 한다.

    발화 문턱 위에서 하한이 더는 안 물린다는 사실을 "게이트가 죽었다"로 오해하지 않도록, 요율을
    올려 같은 변위가 ``pin_inside_cost_floor`` 로 걸리는 것을 실증한다.
    """
    displacement = 0.00510 if side is Side.SHORT else 0.00505
    series = (
        _short_series_at(displacement) if side is Side.SHORT else _long_series_at(displacement)
    )
    snapshot = _snapshot(m15=series)
    detection = _detect(series=series)
    assert detection is not None and detection.side is side

    result = materialize_scenario(
        _opinion(detection, side),
        _book(),
        snapshot,
        all_blueprints(),
        # 왕복 수수료 0.40% -> 손익분기 약 0.42% > (변위 - 핀 반폭) 수익률.
        target_policy=StructuralTargetPolicy(round_trip_fee_fraction=0.0040),
        stop_policy=_NO_STOP_GATE)
    assert result.action is MaterializationAction.DEFER
    assert result.code == "pin_inside_cost_floor"


def test_an_unsupported_regime_defers_at_the_blueprint_too() -> None:
    """Belt AND braces: the detector abstains first, but 04 must not depend on that."""
    detection = _detect()
    snapshot = _snapshot(m15=_short_series(), regime=MarketRegime.TREND)
    with pytest.raises(BlueprintCannotMaterialize) as exc_info:
        GexReversalScalpBlueprint().materialize(_opinion(detection, Side.SHORT), _book(), snapshot)
    assert exc_info.value.code == "r_gex_regime_unsupported"
    assert exc_info.value.defer is True


# ── Arsenal wiring ───────────────────────────────────────────────────────────


def test_the_weapon_is_a_discovered_active_member_of_the_arsenal() -> None:
    active = tuple(
        manifest for manifest in manifests() if manifest.spec.state.runs_detectors
    )
    validate_arsenal(active)

    registry = assembly().strategy_registry
    # 2026-09-05 로스터: 관측 전용(PASSIVE_OBSERVE) — 탐지·원장은 남고 진입 후보만 안 만든다.
    assert "R_gex_reversal_scalp" in {spec.strategy_id for spec in registry.active_specs}
    assert "R_gex_reversal_scalp" in {spec.strategy_id for spec in registry.passive_specs}
    assert WEAPON.strategy_id == "R_gex_reversal_scalp"
    assert all_blueprints().require("R_GEX_REVERSAL_SCALP_V1") is not None
    assert _DETECTOR_ID in all_detectors()


def test_the_spec_declares_no_field_requirement_for_the_pin() -> None:
    """The pin is a typed FACT, not an Observed field — declaring one would fail every cell."""
    spec = assembly().strategy_registry.require("R_gex_reversal_scalp")
    assert spec.field_requirements == ()
    # S08 재분류: 구 "options_positioning" 은 ④ 포지셔닝·펀딩 불균형에 흡수됐다(같은 메커니즘 —
    # 만기 옵션 포지셔닝이 만드는 조건부 되돌림). strategy_id/style 은 동결이라 계보는 그대로다.
    assert spec.family == StrategyFamily.POSITIONING_FUNDING_IMBALANCE.value
    assert spec.variant == "gex_expiry_pin_fade"
    # style = the HOLDING HORIZON (up to a 24h option clock), not the legacy id's "scalp".
    assert spec.style == "day"
    assert spec.allowed_regimes == frozenset({MarketRegime.RANGE, MarketRegime.TRANSITION})


def test_the_detector_anchor_declaration_is_factual() -> None:
    declared = GexExpiryPinFadeDetector.produced_anchor_kinds
    assert declared == frozenset({"gex", "rejection_body", "prior_stop"})
    emitted = frozenset(anchor.kind.value for anchor in _detect().micro_anchors)
    assert emitted == declared


# -- near-miss census (2026-09-06): the stand-down names its guard --------------------------------


_DEFAULT_FACT = object()


def _guard_trace(*, series=None, fact=_DEFAULT_FACT, spec=SPEC, **snapshot_kwargs):
    from auto_trade.strategies.detector import DetectionTrace

    trace = DetectionTrace()
    trace.begin(_DETECTOR_ID)
    snapshot = _snapshot(
        m15=series if series is not None else _short_series(), **snapshot_kwargs
    )
    context = replace(
        _context(snapshot, _fact() if fact is _DEFAULT_FACT else fact, spec=spec),
        trace=trace,
    )
    assert GexExpiryPinFadeDetector().evaluate(context) is None
    return trace


def _guard(*, series=None, fact=_DEFAULT_FACT, **snapshot_kwargs) -> str | None:
    return _guard_trace(series=series, fact=fact, **snapshot_kwargs).reason_for(
        _DETECTOR_ID
    )


def test_r_gex_names_the_guard_that_stopped_it() -> None:
    """A fact-gated weapon is silent for two very different reasons - this symbol has no option
    chain at all, or the plane could not be read - and the census must tell them apart before
    anyone touches a dial."""
    assert _guard(fact=None) == "gamma_pin_fact_missing"
    assert (
        _guard(fact=abstain("BTC", "no_feed(collector_unwired)"))
        == "gamma_pin_fact_unusable"
    )
    assert _guard(fact=_fact(currency="ETH")) == "gamma_pin_currency_mismatch"
    assert (
        _guard(fact=_fact(max_pain=None, max_pain_expiry=None))
        == "max_pain_unavailable"
    )
    assert (
        _guard(fact=_fact(max_pain_expiry=NOW + timedelta(hours=24.5)))
        == "time_to_expiry_above_max"
    )
    assert (
        _guard(fact=_fact(max_pain_expiry=NOW + timedelta(minutes=6)))
        == "time_to_expiry_below_min"
    )
    # displacement floor: the trigger closed 0.40% from the pin, under the 0.50% dial
    assert (
        _guard(series=_short_series(trigger=(100.60, 100.70, 100.35, 100.40)))
        == "displacement_below_min"
    )
    # FIRST reason wins: the overlay veto precedes the fact read
    assert (
        _guard(fact=None, overlays=frozenset({MarketOverlay.CONTAGION}))
        == "blocked_overlay"
    )


# -- near-miss margin (PLAN #24): a threshold guard also records its distance to the dial --------


def test_r_gex_reports_how_far_the_read_was_from_each_dial() -> None:
    """R is fact-gated, so its census is dominated by absences — but its three THRESHOLD guards
    (displacement floor, expiry window, wall notional) are dials, and a dial is only arguable with
    the distance attached.

    Hand-computed from the fixtures: the pin is 100.0, so a 100.40 close is 0.40% displaced against
    the 0.50% floor (=0.80); an expiry 24.5h out is read against the 24h window (=24/24.5); a wall
    notional of 1.2e8 against a 2.4e8 floor is exactly 0.50.
    """
    displaced = _guard_trace(
        series=_short_series(trigger=(100.60, 100.70, 100.35, 100.40))
    )
    assert displaced.reason_for(_DETECTOR_ID) == "displacement_below_min"
    assert displaced.margin_for(_DETECTOR_ID) == pytest.approx(0.004 / 0.005)

    late = _guard_trace(fact=_fact(max_pain_expiry=NOW + timedelta(hours=24.5)))
    assert late.reason_for(_DETECTOR_ID) == "time_to_expiry_above_max"
    assert late.margin_for(_DETECTOR_ID) == pytest.approx(24.0 / 24.5)

    thin = _guard_trace(
        fact=_fact(dominant_wall_notional=1.2e8),
        spec=replace(SPEC, parameters={**SPEC.parameters, "gex_min_wall_notional": 2.4e8}),
    )
    assert thin.reason_for(_DETECTOR_ID) == "wall_notional_below_min"
    assert thin.margin_for(_DETECTOR_ID) == pytest.approx(0.50)

    # an absent fact is an absence, not a distance
    missing = _guard_trace(fact=None)
    assert missing.reason_for(_DETECTOR_ID) == "gamma_pin_fact_missing"
    assert missing.margin_for(_DETECTOR_ID) is None
