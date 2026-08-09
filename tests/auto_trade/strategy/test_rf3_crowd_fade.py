from __future__ import annotations

import json
import math
from dataclasses import dataclass, replace
from datetime import timedelta
from urllib.parse import urlsplit

import pytest

from auto_trade.observe.health import DataHealth, DataHealthState
from auto_trade.observe.models import (
    CandleBar,
    MarketConditionSet,
    MarketOverlay,
    MarketRegime,
    OBSERVE_ONLY_OVERLAYS,
    SymbolSnapshot,
    Timeframe,
)
from auto_trade.observe.quality import FieldMeta, FieldQuality, Observed
from auto_trade.observe.sources.base import TransportResponse
from auto_trade.observe.sources.binance_rest import (
    CROWD_TOP_DIVERGENCE_FIELD,
    CROWD_TOP_DIVERGENCE_Z_FIELD,
    GLOBAL_LSR_PATH,
    SOURCE_NAME,
    TOP_LSR_PATH,
    BinancePublicRestSource,
)
from auto_trade.scenario.blueprint import BlueprintCannotMaterialize
from auto_trade.scenario.materializer import MaterializationAction, materialize_scenario
from auto_trade.strategy.confluence import combine_detections
from auto_trade.strategy.detector import DetectionContext
from auto_trade.strategy.evaluator import StrategyEvaluator
from auto_trade.strategy.manifest import validate_arsenal
from auto_trade.strategy.models import AnchorKind, EvidenceGroup, OpinionDisposition, Side
from auto_trade.strategy.spec import FieldValueKind, StrategyState
from auto_trade.weapons.RF3_crowd_fade_scalp.blueprint import CrowdFadeScalpBlueprint
from auto_trade.weapons.RF3_crowd_fade_scalp.detectors import (
    CrowdTopDivergenceFadeDetector,
    _stop_band,
)
from auto_trade.weapons.RF3_crowd_fade_scalp.manifest import SPEC, WEAPON
from tests.auto_trade.strategy.warmup_support import prepend_flat_history
from tests.auto_trade.strategy.test_pilot_detectors import NOW, _book
from tests.auto_trade.weapon_fixtures import all_blueprints, assembly, manifests

_DETECTOR_ID = "rf3_crowd_top_divergence_fade"
_Z_THRESHOLD = 2.0
_STOP_ATR_MULT = 1.30  # fade_sl_tp sl_mult default (setup_primitives.py:468)
_WICK_BUFFER_MULT = 0.10  # fade_sl_tp wick floor term (setup_primitives.py:482,491)


# Overlays that still GATE this weapon. VOL_SHOCK was demoted to observe-only on 2026-07-21
# (observe/models.OBSERVE_ONLY_OVERLAYS) — it is recorded on the scenario instead of vetoing it,
# so it must be excluded here or this test would assert the very behaviour that was removed.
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


def _m15_series(side, *, count=30):
    """29 gently oscillating bars + a single-bar reversal trigger for ``side``."""
    rows = []
    for index in range(count - 1):
        base = 100.0 + (0.08 if index % 2 else -0.08)
        rows.append((base - 0.02, base + 0.12, base - 0.12, base + 0.02))
    if side is Side.SHORT:
        rows.append((100.0, 100.5, 99.85, 99.9))  # shooting star (upper shadow >= 2x body)
    else:
        rows.append((100.0, 100.15, 99.5, 100.1))  # hammer (lower shadow >= 2x body)
    return tuple(_candle(*row, index=index, count=count) for index, row in enumerate(rows))


def _no_reversal_series(count=30):
    """Full-body bars with symmetric small wicks — no legacy reversal pattern."""
    rows = [(100.0, 100.2, 99.8, 100.0) for _ in range(count)]
    return tuple(_candle(*row, index=index, count=count) for index, row in enumerate(rows))


def _observed(
    value,
    *,
    source=SOURCE_NAME,
    quality=FieldQuality.VALID,
    event_age=0.0,
    receive_age=0.0,
):
    return Observed(
        value,
        FieldMeta(
            source=source,
            event_time=NOW - timedelta(seconds=event_age),
            received_time=NOW - timedelta(seconds=receive_age),
            received_monotonic=1.0,
            sequence=None,
            quality=quality,
        ),
    )


def _fields(*, divergence, z_score, taker, overrides=None):
    fields = {
        CROWD_TOP_DIVERGENCE_FIELD: _observed(divergence),
        CROWD_TOP_DIVERGENCE_Z_FIELD: _observed(z_score),
        "taker_buy_sell_ratio": _observed(taker),
    }
    fields.update(overrides or {})
    return fields


def _snapshot(*, fields, m15=None, side=Side.SHORT, regime=MarketRegime.RANGE):
    return SymbolSnapshot(
        frame_id="frame-1",
        symbol="BTCUSDT",
        captured_at=NOW,
        coherent_watermark=NOW,
        fields=fields,
        candles={
            Timeframe.M15: prepend_flat_history(
                m15 if m15 is not None else _m15_series(side),
                SPEC.candle_requirements[0].minimum_bars,
            )
        },
        data_health=DataHealth(DataHealthState.HEALTHY),
        market_conditions=MarketConditionSet(regime, frozenset(), ("fixture",), NOW, 1),
    )


def _context(snapshot):
    return DetectionContext(snapshot, _book(), SPEC, NOW)


def _short_fields(**kwargs):
    return _fields(divergence=0.40, z_score=2.5, taker=0.8, **kwargs)


def _long_fields(**kwargs):
    return _fields(divergence=-0.40, z_score=-2.5, taker=1.2, **kwargs)


def _detect_short(**snapshot_kwargs):
    return CrowdTopDivergenceFadeDetector().evaluate(
        _context(_snapshot(fields=_short_fields(), side=Side.SHORT, **snapshot_kwargs))
    )


def _detect_long(**snapshot_kwargs):
    return CrowdTopDivergenceFadeDetector().evaluate(
        _context(_snapshot(fields=_long_fields(), side=Side.LONG, **snapshot_kwargs))
    )


@dataclass
class _Probe:
    detector_id: str = _DETECTOR_ID
    strategy_id: str = "RF3_crowd_fade_scalp"
    evidence_group: EvidenceGroup = EvidenceGroup.POSITIONING_SENTIMENT
    calls: int = 0

    def evaluate(self, context):
        self.calls += 1
        return None


def _evaluate_with(detector, snapshot):
    return StrategyEvaluator({_DETECTOR_ID: detector}).evaluate(
        DetectionContext(snapshot, _book(), SPEC, NOW),
        situation_hint="crowd_top_divergence_fade",
    )


# ── First-use field gate: all three fields must pass requirements.py ─────────


@pytest.mark.parametrize(
    "missing",
    (CROWD_TOP_DIVERGENCE_FIELD, CROWD_TOP_DIVERGENCE_Z_FIELD, "taker_buy_sell_ratio"),
)
def test_missing_any_required_field_abstains_without_running_detector(missing) -> None:
    probe = _Probe()
    fields = _short_fields()
    del fields[missing]
    opinions = _evaluate_with(probe, _snapshot(fields=fields))

    assert probe.calls == 0
    assert all(f"required_field_missing:{missing}" in item.disqualifiers for item in opinions)


def test_invalid_quality_divergence_abstains_without_running_detector() -> None:
    probe = _Probe()
    fields = _short_fields(
        overrides={CROWD_TOP_DIVERGENCE_FIELD: _observed(0.4, quality=FieldQuality.INVALID)}
    )
    opinions = _evaluate_with(probe, _snapshot(fields=fields))

    assert probe.calls == 0
    assert all(
        f"required_field_quality:{CROWD_TOP_DIVERGENCE_FIELD}:invalid" in item.disqualifiers
        for item in opinions
    )


def test_stale_divergence_bucket_abstains_without_running_detector() -> None:
    # The LSR-derived 5m-bucket event tolerance is 660s (04-7): a 661s-old bucket is stale.
    probe = _Probe()
    fields = _short_fields(
        overrides={
            CROWD_TOP_DIVERGENCE_Z_FIELD: _observed(2.5, event_age=661.0, receive_age=100.0)
        }
    )
    opinions = _evaluate_with(probe, _snapshot(fields=fields))

    assert probe.calls == 0
    assert all(
        f"required_field_event_stale:{CROWD_TOP_DIVERGENCE_Z_FIELD}" in item.disqualifiers
        for item in opinions
    )


def test_valid_fields_pass_the_gate_and_run_the_detector() -> None:
    probe = _Probe()
    opinions = _evaluate_with(probe, _snapshot(fields=_short_fields()))

    assert probe.calls == 1
    assert all(
        not any(reason.startswith("required_field") for reason in item.disqualifiers)
        for item in opinions
    )


def test_full_gate_plus_real_detector_yields_a_short_candidate() -> None:
    opinions = _evaluate_with(
        CrowdTopDivergenceFadeDetector(), _snapshot(fields=_short_fields())
    )
    by_side = {item.side: item for item in opinions}

    short = by_side[Side.SHORT]
    assert short.disposition is OpinionDisposition.CANDIDATE
    assert {item.detector_id for item in short.detections} == {_DETECTOR_ID}
    assert by_side[Side.LONG].disposition is OpinionDisposition.ABSTAIN


# ── Legacy firing conditions (crowd_fade_signal.py:81-152) ───────────────────


def test_crowd_over_long_divergence_fades_short() -> None:
    detection = _detect_short()

    assert detection is not None
    assert detection.side is Side.SHORT
    assert detection.facts["crowd_top_divergence"] == pytest.approx(0.40)
    assert tuple(anchor.kind for anchor in detection.micro_anchors) == (
        AnchorKind.REJECTION_BODY,
        AnchorKind.PRIOR_STOP,
    )


def test_crowd_over_short_divergence_fades_long() -> None:
    detection = _detect_long()

    assert detection is not None
    assert detection.side is Side.LONG


def test_z_threshold_is_inclusive_exactly_at_two_sigma() -> None:
    # |z| >= 2.0 fires (legacy :99); just below abstains.
    fields = _fields(divergence=0.40, z_score=_Z_THRESHOLD, taker=0.8)
    at_threshold = CrowdTopDivergenceFadeDetector().evaluate(_context(_snapshot(fields=fields)))
    assert at_threshold is not None and at_threshold.side is Side.SHORT

    fields = _fields(divergence=0.40, z_score=_Z_THRESHOLD - 1e-6, taker=0.8)
    below = CrowdTopDivergenceFadeDetector().evaluate(_context(_snapshot(fields=fields)))
    assert below is None


@pytest.mark.parametrize(
    ("divergence", "z_score", "expected_side"),
    (
        (0.40, 2.5, Side.SHORT),  # crowd over-long + z>0 -> short
        (-0.40, -2.5, Side.LONG),  # crowd over-short + z<0 -> long
    ),
)
def test_same_sign_div_and_z_set_the_fade_side(divergence, z_score, expected_side) -> None:
    taker = 0.8 if expected_side is Side.SHORT else 1.2
    fields = _fields(divergence=divergence, z_score=z_score, taker=taker)
    detection = CrowdTopDivergenceFadeDetector().evaluate(
        _context(_snapshot(fields=fields, side=expected_side))
    )
    assert detection is not None and detection.side is expected_side


@pytest.mark.parametrize(
    ("divergence", "z_score"),
    (
        (0.40, -2.5),  # div>0 but z<0 -> ambiguous
        (-0.40, 2.5),  # div<0 but z>0 -> ambiguous
    ),
)
def test_opposite_sign_div_and_z_abstains(divergence, z_score) -> None:
    fields = _fields(divergence=divergence, z_score=z_score, taker=0.8)
    assert CrowdTopDivergenceFadeDetector().evaluate(_context(_snapshot(fields=fields))) is None


class _RouteTransport:
    """Minimal injected transport: route canned responses by URL path."""

    def __init__(self, by_path):
        self._by_path = by_path

    def fetch(self, request):
        return self._by_path[urlsplit(request.url).path]


def _ratio_rows(values, *, newest, step_min=5):
    count = len(values)
    return [
        {
            "longShortRatio": str(value),
            "timestamp": int(
                (newest - timedelta(minutes=step_min * (count - 1 - index))).timestamp() * 1000
            ),
        }
        for index, value in enumerate(values)
    ]


def _producer_divergence_fields(crowd, top, *, newest, received_time):
    def response(rows):
        return TransportResponse(
            status_code=200,
            body=json.dumps(rows),
            headers=(),
            received_time=received_time,
            received_monotonic=1.0,
        )

    transport = _RouteTransport(
        {
            GLOBAL_LSR_PATH: response(_ratio_rows(crowd, newest=newest)),
            TOP_LSR_PATH: response(_ratio_rows(top, newest=newest)),
        }
    )
    source = BinancePublicRestSource(transport=transport)
    return dict(source.positioning_divergence_fields("BTCUSDT"))


def test_producer_z_sign_mismatch_makes_detector_skip_end_to_end() -> None:
    # Median-shifted history: the current divergence is positive (crowd > top) but
    # its robust z is negative (current below the shifted baseline median), so
    # div>0 while z<0 — opposite signs. The producer computes both scalars and the
    # detector must skip the fade (z sign alone would chase the crowd; legacy
    # :102-112). Runs producer -> detector, not hand-injected div/z values.
    newest = NOW - timedelta(seconds=60)
    received = NOW - timedelta(seconds=30)
    top = [1.0] * 21
    crowd = [math.exp(0.40 + (0.03 if i % 2 else -0.03)) for i in range(20)] + [math.exp(0.05)]
    produced = _producer_divergence_fields(crowd, top, newest=newest, received_time=received)

    divergence = produced[CROWD_TOP_DIVERGENCE_FIELD]
    z_score = produced[CROWD_TOP_DIVERGENCE_Z_FIELD]
    assert divergence.meta.quality is FieldQuality.VALID
    assert z_score.meta.quality is FieldQuality.VALID
    assert divergence.value > 0.0 > z_score.value  # opposite signs by construction
    # Clears the |z| >= 2.0 gate, so only the same-sign gate can force the skip.
    assert abs(z_score.value) >= _Z_THRESHOLD

    fields = {
        CROWD_TOP_DIVERGENCE_FIELD: divergence,
        CROWD_TOP_DIVERGENCE_Z_FIELD: z_score,
        "taker_buy_sell_ratio": _observed(0.8),  # seller aggressor would confirm a short
    }
    detection = CrowdTopDivergenceFadeDetector().evaluate(
        _context(_snapshot(fields=fields, side=Side.SHORT))
    )
    assert detection is None


@pytest.mark.parametrize(
    ("side", "divergence", "z_score", "taker", "fires"),
    (
        (Side.SHORT, 0.40, 2.5, 0.8, True),  # short fade: seller aggressor confirms
        (Side.SHORT, 0.40, 2.5, 1.2, False),  # short fade but buyer aggressor -> skip
        (Side.SHORT, 0.40, 2.5, 1.0, False),  # neutral taker does not confirm
        (Side.LONG, -0.40, -2.5, 1.2, True),  # long fade: buyer aggressor confirms
        (Side.LONG, -0.40, -2.5, 0.8, False),  # long fade but seller aggressor -> skip
        (Side.LONG, -0.40, -2.5, 1.0, False),  # neutral taker does not confirm
    ),
)
def test_taker_aggressor_flip_gates_all_four_directions(
    side, divergence, z_score, taker, fires
) -> None:
    fields = _fields(divergence=divergence, z_score=z_score, taker=taker)
    detection = CrowdTopDivergenceFadeDetector().evaluate(
        _context(_snapshot(fields=fields, side=side))
    )
    if fires:
        assert detection is not None and detection.side is side
    else:
        assert detection is None


def test_missing_directional_reversal_candle_abstains() -> None:
    assert _detect_short(m15=_no_reversal_series()) is None


def test_trend_and_unknown_regimes_fail_closed() -> None:
    for regime in (MarketRegime.TREND, MarketRegime.UNKNOWN):
        assert _detect_short(regime=regime) is None


@pytest.mark.parametrize("overlay", GATING_OVERLAYS)
def test_blocked_overlay_fails_closed(overlay) -> None:
    snapshot = _snapshot(fields=_short_fields())
    snapshot = replace(
        snapshot,
        market_conditions=replace(
            snapshot.market_conditions, overlays=frozenset({overlay})
        ),
    )
    assert CrowdTopDivergenceFadeDetector().evaluate(_context(snapshot)) is None


# ── Blueprint geometry (04 owns SL/TP) ───────────────────────────────────────


def test_short_blueprint_uses_the_legacy_fade_stop_distance_with_wick_floor() -> None:
    snapshot = _snapshot(fields=_short_fields())
    detection = CrowdTopDivergenceFadeDetector().evaluate(_context(snapshot))
    opinion = combine_detections(
        SPEC,
        (detection,),
        side=Side.SHORT,
        symbol="BTCUSDT",
        frame_id="frame-1",
        evaluated_at=NOW,
        situation_hint="crowd_top_divergence_fade",
    )
    result = materialize_scenario(opinion, _book(), snapshot, all_blueprints())

    assert result.action is MaterializationAction.MATERIALIZED
    candidate = result.candidate
    atr = detection.facts["atr_15m"]
    trigger_close = detection.facts["trigger_close"]
    trigger_high = detection.facts["trigger_high"]
    # Legacy fade stop = the farther of the ATR distance and the wick floor
    # (fade_sl_tp, setup_primitives.py:482). The shooting-star fixture has a long
    # upper shadow, so the wick floor binds (re-probe: high+0.10*ATR 100.528 >
    # close+1.30*ATR 100.265 at ATR 0.2805).
    atr_stop = trigger_close + _STOP_ATR_MULT * atr
    wick_stop = trigger_high + _WICK_BUFFER_MULT * atr
    assert wick_stop > atr_stop  # the defining rejection wick sets the risk distance
    assert candidate.invalidation.boundary == pytest.approx(max(atr_stop, wick_stop))
    assert candidate.invalidation.boundary == pytest.approx(wick_stop)
    assert candidate.invalidation.noise_buffer == pytest.approx(wick_stop - trigger_close)
    assert candidate.payoff.targets[0].band.high < candidate.legs[0].band.low
    assert candidate.legs[0].trigger.timeframe == Timeframe.M15.value


def test_stop_band_takes_the_farther_of_atr_and_wick_floor_both_sides() -> None:
    # SHORT boundary = max(close + buffer, high + wick_buffer); LONG boundary =
    # min(close - buffer, low - wick_buffer). Band mid always carries the entry
    # close; the far edge carries the boundary (fade_sl_tp, setup_primitives.py:
    # 481-491). Unit-level so both floor branches are exercised without needing a
    # firing reversal pattern.
    shooting_star = _candle(100.0, 101.0, 99.9, 99.95, index=0, count=1)
    wick_short = _stop_band(shooting_star, buffer=0.30, wick_buffer=0.05, side=Side.SHORT)
    assert wick_short.high == pytest.approx(101.0 + 0.05)  # long upper wick binds
    assert wick_short.low == pytest.approx(99.95) and wick_short.mid == pytest.approx(99.95)
    atr_short = _stop_band(shooting_star, buffer=2.0, wick_buffer=0.05, side=Side.SHORT)
    assert atr_short.high == pytest.approx(99.95 + 2.0)  # short wick -> ATR distance binds

    hammer = _candle(100.0, 100.1, 99.0, 100.05, index=0, count=1)
    wick_long = _stop_band(hammer, buffer=0.30, wick_buffer=0.05, side=Side.LONG)
    assert wick_long.low == pytest.approx(99.0 - 0.05)  # long lower wick binds
    assert wick_long.high == pytest.approx(100.05) and wick_long.mid == pytest.approx(100.05)
    atr_long = _stop_band(hammer, buffer=2.0, wick_buffer=0.05, side=Side.LONG)
    assert atr_long.low == pytest.approx(100.05 - 2.0)  # short wick -> ATR distance binds


def test_blueprint_fails_closed_without_a_fade_direction_level() -> None:
    snapshot = _snapshot(fields=_long_fields(), side=Side.LONG)
    detection = CrowdTopDivergenceFadeDetector().evaluate(_context(snapshot))
    opinion = combine_detections(
        SPEC,
        (detection,),
        side=Side.LONG,
        symbol="BTCUSDT",
        frame_id="frame-1",
        evaluated_at=NOW,
        situation_hint="crowd_top_divergence_fade",
    )
    book = replace(_book(), resistances=())

    with pytest.raises(BlueprintCannotMaterialize) as exc_info:
        CrowdFadeScalpBlueprint().materialize(opinion, book, snapshot)
    assert exc_info.value.code == "rf3_no_valid_target"


# ── Arsenal wiring: full ACTIVE roster including RF3 ──────────────────────────


def test_arsenal_validates_active_weapons_including_rf3() -> None:
    active = tuple(
        manifest
        for manifest in manifests()
        if manifest.spec.state is StrategyState.ACTIVE
    )
    validate_arsenal(active)

    active_ids = {spec.strategy_id for spec in assembly().strategy_registry.active_specs}
    assert len(active_ids) == 19
    assert "RF3_crowd_fade_scalp" in active_ids


def test_rf3_declares_three_typed_field_requirements() -> None:
    spec = assembly().strategy_registry.require("RF3_crowd_fade_scalp")
    by_name = {item.name: item for item in spec.field_requirements}

    assert set(by_name) == {
        CROWD_TOP_DIVERGENCE_FIELD,
        CROWD_TOP_DIVERGENCE_Z_FIELD,
        "taker_buy_sell_ratio",
    }
    for requirement in by_name.values():
        assert requirement.allowed_sources == frozenset({SOURCE_NAME})
        assert requirement.value_kind is FieldValueKind.NUMBER
        assert requirement.max_receive_age_seconds == 180.0
    # 04-7(2026-08-04): ceilings follow the series' REAL publication cycle — the LSR-derived
    # pair's freshest point ages to ~596s (ceiling 660), the taker series publishes one full
    # bucket later so its freshest ages to ~896s (ceiling 960). One shared 600 starved RF3
    # on the taker field 41.9% of observations (실측 scan_dispositions).
    assert by_name[CROWD_TOP_DIVERGENCE_FIELD].max_event_age_seconds == 660.0
    assert by_name[CROWD_TOP_DIVERGENCE_Z_FIELD].max_event_age_seconds == 660.0
    assert by_name["taker_buy_sell_ratio"].max_event_age_seconds == 960.0
    assert WEAPON.strategy_id == "RF3_crowd_fade_scalp"
    assert all_blueprints().require("RF3_CROWD_FADE_SCALP_V1") is not None
