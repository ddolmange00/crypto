from __future__ import annotations

import json
import math
from dataclasses import dataclass, replace
from datetime import timedelta
from urllib.parse import urlsplit

import pytest

from auto_trade.setup.geometry_primitives.structural_stop import StructuralStopPolicy
from auto_trade.market_data.health import DataHealth, DataHealthState
from auto_trade.market_data.indicators import build_bar_flow_facts
from auto_trade.market_data.models import (
    BAR_FLOW_FACT_VERSION,
    CandleBar,
    MarketConditionSet,
    MarketOverlay,
    MarketRegime,
    OBSERVE_ONLY_OVERLAYS,
    SymbolSnapshot,
    Timeframe,
)
from auto_trade.market_data.quality import FieldMeta, FieldQuality, Observed
from auto_trade.market_data.sources.base import TransportResponse
from auto_trade.market_data.sources.binance_rest import (
    CROWD_TOP_DIVERGENCE_FIELD,
    CROWD_TOP_DIVERGENCE_Z_FIELD,
    GLOBAL_LSR_PATH,
    SOURCE_NAME,
    TOP_LSR_PATH,
    BinancePublicRestSource,
)
from auto_trade.setup.blueprint import BlueprintCannotMaterialize
from auto_trade.setup.structure_location import (
    HELD_COUNTER_CODE,
    StructureLocationPolicy,
)
from auto_trade.setup.materializer import MaterializationAction, materialize_scenario
from auto_trade.strategies.confluence import combine_detections
from auto_trade.strategies.detector import DetectionContext
from auto_trade.strategies.evaluator import StrategyEvaluator
from auto_trade.strategies.manifest import validate_arsenal
from auto_trade.strategies.models import AnchorKind, EvidenceGroup, OpinionDisposition, Side
from auto_trade.strategies.spec import (
    DerivedOrgan,
    FieldValueKind,
    OrganCutoffPolicy,
    StrategyState,
)
from auto_trade.strategies.crowding.RF3_crowd_fade_scalp.blueprint import CrowdFadeScalpBlueprint
from auto_trade.strategies.crowding.RF3_crowd_fade_scalp.detectors import (
    CrowdTopDivergenceFadeDetector,
    _stop_band,
)
from auto_trade.strategies.crowding.RF3_crowd_fade_scalp.manifest import SPEC, WEAPON
from tests.auto_trade.strategies.warmup_support import prepend_flat_history
from tests.auto_trade.strategies.test_pilot_detectors import NOW, _book
from tests.auto_trade.weapon_fixtures import all_blueprints, assembly, manifests

#: 이 파일의 픽스처는 무기 **기하 산술**을 보는 것이라 구조 질의가 뜻을 갖지 않는다(밴드가
#: 가격의 2% 폭이거나 캔들 창이 ATR warm-up 에 못 미친다). U13 구조-스탑 관문을 **명시적으로**
#: 끈 채 읽는다 — 기본값이 조용히 꺼지는 것이 아니라 호출부가 사유와 함께 선택한다
#: (U12 ``_NO_STRUCTURE_GATE`` 와 같은 규율). 관문 계약 =
#: ``tests/auto_trade/setup/test_structural_stop_gate.py``.
_NO_STOP_GATE = StructuralStopPolicy(enforced=False)

# U12: 이 파일의 나머지 테스트 주제는 **이 무기의 스톱/목표 산술**이지 진입 위치 게이트가
# 아니다. 픽스처 레벨 밴드는 가격의 2% 폭이라(``test_pilot_detectors._level`` docstring 이
# 스스로 인정하는 미산출 기하) 진입이 지지 밴드 **안**에 들어가고, 상대 runway 항이
# 켜져 있으면(m>0) 게이트가 그것을 ``no_room`` 으로 읽는다. 현재 기본값은 m=0.0 이라
# 그 거절이 나오지 않지만, 이 상수는 그 다이얼에 **못 박도록 고정**하는 장치다 — 산술만
# 보는 테스트가 다이얼을 돌렸다는 이유로 빨간불이 되면 안 된다. 게이트 자체의 거동은
# ``test_structure_location_gate.py`` 가 실좌표로 검증한다 — 여기서는 명시적으로 끄고 기하만
# 본다(조용한 우회가 아니라 선언된 비활성).
_NO_STRUCTURE_GATE = StructureLocationPolicy(room_floor_multiple=0.0)


_DETECTOR_ID = "rf3_crowd_top_divergence_fade"
_Z_THRESHOLD = 2.0
_STOP_ATR_MULT = 1.30  # fade_sl_tp sl_mult default (setup_primitives.py:468)
_WICK_BUFFER_MULT = 0.10  # fade_sl_tp wick floor term (setup_primitives.py:482,491)

# ── BAR_FLOW fixture shares (2026-09-05: the aggressor flip moved off the 5m bucket) ──
# A CONSTANT taker share would make every bar's delta identical, the baseline MAD 0 and
# therefore ``delta_z`` absent (robust_stats: no z without dispersion) — a fixture has to
# supply a distribution, not a flat line. This three-value cycle gives baseline deltas
# {-4, 0, +4} at volume 100, whose median is 0 and whose MAD is 4 at ANY window length
# (the median index always lands in the middle third), so the trigger bar's z carries
# exactly the sign of its own delta and the fixture never silently depends on how deep the
# warm-up prefix happens to be.
_BASELINE_SHARES = (0.48, 0.50, 0.52)
_FADE_SHARES = {Side.SHORT: 0.30, Side.LONG: 0.70}  # delta -/+40 -> |delta_z| ~ 6.7
_NEUTRAL_SHARE = 0.50  # delta == the baseline median -> delta_z == 0, confirms neither


def _with_bar_flow(bars, trigger_share):
    """Stamp per-bar taker aggregates, with the trigger bar's share set explicitly."""
    stamped = tuple(
        replace(bar, taker_buy_volume=bar.volume * _BASELINE_SHARES[index % 3])
        for index, bar in enumerate(bars)
    )
    trigger = stamped[-1]
    return stamped[:-1] + (
        replace(trigger, taker_buy_volume=trigger.volume * trigger_share),
    )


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


def _snapshot(
    *, fields, m15=None, side=Side.SHORT, regime=MarketRegime.RANGE, flow_share=None
):
    series = _with_bar_flow(
        prepend_flat_history(
            m15 if m15 is not None else _m15_series(side),
            SPEC.candle_requirements[0].minimum_bars,
        ),
        _FADE_SHARES[side] if flow_share is None else flow_share,
    )
    return SymbolSnapshot(
        frame_id="frame-1",
        symbol="BTCUSDT",
        captured_at=NOW,
        coherent_watermark=NOW,
        fields=fields,
        candles={Timeframe.M15: series},
        # The organ the builder derives in production (observe/builder.py) over exactly
        # the closed window the snapshot exposes — same call, same window.
        bar_flow_facts={Timeframe.M15: build_bar_flow_facts(series, tf=Timeframe.M15)},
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
    (CROWD_TOP_DIVERGENCE_FIELD, CROWD_TOP_DIVERGENCE_Z_FIELD),
)
def test_missing_any_required_field_abstains_without_running_detector(missing) -> None:
    probe = _Probe()
    fields = _short_fields()
    del fields[missing]
    opinions = _evaluate_with(probe, _snapshot(fields=fields))

    assert probe.calls == 0
    assert all(f"required_field_missing:{missing}" in item.disqualifiers for item in opinions)


def test_missing_taker_bucket_no_longer_gates_anything() -> None:
    # 2026-09-05 게이트 감사: the 5m taker bucket is recorded, not required. It publishes one
    # full bucket late (freshest reading ages to ~896s), so requiring it starved RF3 on
    # 41.9% of live observations while "confirming" a closed 15m bar with up to ~16-minute-
    # old flow. Its absence must now be invisible to the gate and to the detector.
    fields = _short_fields()
    del fields["taker_buy_sell_ratio"]
    opinions = _evaluate_with(CrowdTopDivergenceFadeDetector(), _snapshot(fields=fields))

    assert all(
        not any(
            reason.startswith("required_field") for reason in item.disqualifiers
        )
        for item in opinions
    )
    detection = CrowdTopDivergenceFadeDetector().evaluate(_context(_snapshot(fields=fields)))
    assert detection is not None and detection.side is Side.SHORT
    # Absent is recorded as absent — never a fabricated neutral 1.0.
    assert detection.facts["taker_buy_sell_ratio"] is None


def test_missing_bar_flow_organ_abstains_without_running_detector() -> None:
    # The confirmation's new source is fail-closed in its own right: a frame whose kline
    # response carried no taker aggregates produces a BAR_FLOW fact with absent members,
    # and the organ gate must stop the detector rather than let it fade unconfirmed.
    probe = _Probe()
    snapshot = _snapshot(fields=_short_fields())
    plain = tuple(replace(bar, taker_buy_volume=None) for bar in snapshot.candles[Timeframe.M15])
    snapshot = replace(
        snapshot,
        candles={Timeframe.M15: plain},
        bar_flow_facts={Timeframe.M15: build_bar_flow_facts(plain, tf=Timeframe.M15)},
    )
    opinions = _evaluate_with(probe, snapshot)

    assert probe.calls == 0
    assert all(
        "required_organ_member_missing:bar_flow:15m:delta_z" in item.disqualifiers
        for item in opinions
    )
    # And the detector abstains even when invoked outside the gate (no fabricated flow).
    assert CrowdTopDivergenceFadeDetector().evaluate(_context(snapshot)) is None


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
        "taker_buy_sell_ratio": _observed(0.8),  # recorded only since 2026-09-05
    }
    detection = CrowdTopDivergenceFadeDetector().evaluate(
        _context(_snapshot(fields=fields, side=Side.SHORT))
    )
    assert detection is None


@pytest.mark.parametrize(
    ("side", "divergence", "z_score", "flow_share", "fires"),
    (
        # The legacy question ("has the aggressor flipped to the fade side?") asked of the
        # BAR-ALIGNED organ instead of the 16-minute-old 5m bucket. Sign test at the
        # shipped rf3_flow_flip_z = 0.0, with the neutral point excluded on both sides
        # exactly as the legacy ``taker == 1`` did not confirm.
        (Side.SHORT, 0.40, 2.5, _FADE_SHARES[Side.SHORT], True),  # sellers hit -> confirms
        (Side.SHORT, 0.40, 2.5, _FADE_SHARES[Side.LONG], False),  # buyers lift -> skip
        (Side.SHORT, 0.40, 2.5, _NEUTRAL_SHARE, False),  # delta_z == 0 does not confirm
        (Side.LONG, -0.40, -2.5, _FADE_SHARES[Side.LONG], True),
        (Side.LONG, -0.40, -2.5, _FADE_SHARES[Side.SHORT], False),
        (Side.LONG, -0.40, -2.5, _NEUTRAL_SHARE, False),
    ),
)
def test_bar_flow_aggressor_flip_gates_all_four_directions(
    side, divergence, z_score, flow_share, fires
) -> None:
    fields = _fields(divergence=divergence, z_score=z_score, taker=1.0)
    snapshot = _snapshot(fields=fields, side=side, flow_share=flow_share)
    detection = CrowdTopDivergenceFadeDetector().evaluate(_context(snapshot))
    if fires:
        assert detection is not None and detection.side is side
    else:
        assert detection is None


def test_the_stale_taker_bucket_no_longer_decides_the_fade() -> None:
    # The regression this replaces: the same closed bar, the same crowd extreme, the same
    # bar-aligned flow — only the (stale) 5m bucket differs. It used to flip the outcome;
    # it must now change nothing but the recorded fact.
    outcomes = []
    for bucket in (0.8, 1.0, 1.2):
        snapshot = _snapshot(fields=_fields(divergence=0.40, z_score=2.5, taker=bucket))
        detection = CrowdTopDivergenceFadeDetector().evaluate(_context(snapshot))
        assert detection is not None and detection.side is Side.SHORT
        assert detection.facts["taker_buy_sell_ratio"] == pytest.approx(bucket)
        outcomes.append(detection.facts["bar_flow_delta_z"])

    assert len(set(outcomes)) == 1  # the confirmation reading is bucket-independent


def test_detection_records_the_bar_aligned_flow_it_confirmed_on() -> None:
    snapshot = _snapshot(fields=_short_fields())
    detection = CrowdTopDivergenceFadeDetector().evaluate(_context(snapshot))
    observed = build_bar_flow_facts(snapshot.candles[Timeframe.M15], tf=Timeframe.M15)

    assert detection.facts["bar_flow_delta_z"] == pytest.approx(observed.delta_z)
    assert detection.facts["bar_flow_delta_ratio"] == pytest.approx(observed.delta_ratio)
    assert detection.facts["bar_flow_delta_z"] < 0.0  # the flip the short fade needed
    # The z's sample size travels with it: z values measured against baselines of
    # different sizes are differently-scaled statistics and the size is unrecoverable
    # after the frame is gone.
    assert (
        detection.facts["bar_flow_delta_z_baseline_bars"]
        == observed.delta_z_baseline_bars
        >= 20
    )
    assert detection.facts["flow_flip_z"] == pytest.approx(0.0)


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


def test_default_materialization_applies_the_structure_location_gate() -> None:
    """U12b 배선 증명 — **기본 ``structure_policy``** 로 부르면 버틴 바닥 위의 숏이 DEFER 된다.

    프로덕션 호출부(``app/scan``)는 이 정책을 넘기지 않으므로 기본값이 곧 라이브 거동이다.
    기본값이 조용히 비활성이면 이 게이트는 존재하지 않는 것과 같다(§3-O 소비자 배선).

    **다이얼 독립이 이 테스트의 설계 요건이다.** 거는 사유를 ``held_counter_structure`` 하나로
    고정한다 — 게이트 안에서 **가장 먼저** 판정되고 ``room_floor_multiple`` 을 아예 읽지 않는
    검사라, 그 다이얼(U12 상대 runway 항)이 0.0 이든 1.5 든 같은 사실을 본다. 앞서 이 테스트는
    ``no_room`` 에 기대고 있었고, 리드가 m 을 0.0 으로 내리자 픽스처 책에 걸릴 장애물이 사라져
    거짓 빨간불이 됐다(그 자리의 진짜 결함은 게이트가 아니라 **측정에 따라 움직이는 값을
    상수처럼 단언한 것**이다).

    U13 구조-스탑 관문은 U12 **앞**에 서 있어서 ``REACH_ATR_BY_STYLE`` 값에 따라 이 후보를
    먼저 가로챌 수 있다 — 그러면 이 테스트는 U12 가 배선돼 있지 않아도 초록이 된다. 그래서
    그쪽을 **명시적으로** 끈다(끄는 것은 U13, 검증하는 것은 U12 의 기본 인자). U13 의 계약은
    ``tests/auto_trade/setup/test_structural_stop_gate.py`` 가 자기 좌표로 본다.

    책은 이 무기가 실제로 만든 진입 밴드 **바로 아래**에 "위로 버틴" 근거리 수평선을 얹어
    만든다 — 좌표를 손으로 적지 않고 무기 산출에서 파생시키므로 무기 기하가 바뀌어도 이
    테스트는 같은 사실을 계속 검증한다.
    """
    from dataclasses import replace as _replace

    from auto_trade.structure.models import (
        Level as _Level,
        LevelEvidence as _LevelEvidence,
        LevelKind as _LevelKind,
        LevelProvenance as _LevelProvenance,
        LevelRole as _LevelRole,
    )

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
    # 측정 probe — 단언이 아니라 **좌표 읽기**다(두 관문 다 끈 채로 무기 기하만 받아온다).
    baseline = materialize_scenario(
        opinion,
        _book(),
        snapshot,
        all_blueprints(),
        structure_policy=_NO_STRUCTURE_GATE,
        stop_policy=_NO_STOP_GATE,
    )
    assert baseline.action is MaterializationAction.MATERIALIZED
    entry_low = baseline.candidate.legs[0].band.low
    book = _book()
    held_floor = _Level(
        id="BTCUSDT:3m:swing:held-floor",
        symbol=book.symbol,
        role=_LevelRole.SUPPORT,
        kind=_LevelKind.SWING,
        lo=entry_low - 0.01,
        mid=entry_low - 0.005,
        hi=entry_low,
        base_strength=0.667,
        uncertainty=0.005,
        evidence=_LevelEvidence(
            touch_count=2,
            age_bars=4,
            source_families=frozenset({"swing"}),
            rejection_count=2,
            held_direction="up",
            held_intact=True,
        ),
        provenance=(
            _LevelProvenance("swing_pivot_cluster", "3m", NOW, NOW, book.frame_id),
        ),
    )
    # 대조군 — **같은 호출·같은 기본 정책**, 버틴 바닥만 없는 책. 통과해야 한다: 통과하지 않으면
    # 아래 DEFER 가 이 테스트가 심은 구조 때문인지 픽스처의 다른 사정 때문인지 구분되지 않는다.
    control = materialize_scenario(
        opinion, _book(), snapshot, all_blueprints(), stop_policy=_NO_STOP_GATE
    )
    assert control.action is MaterializationAction.MATERIALIZED
    # 처치군 — ``structure_policy`` 를 **넘기지 않는다**(= 라이브 경로). 바닥 하나를 얹은 것이
    # 유일한 차이이므로, 게이트 호출을 지우면 이 단언이 빨간불이 된다(뮤테이션 증명).
    gated = materialize_scenario(
        opinion,
        _replace(book, near_levels=(held_floor,)),
        snapshot,
        all_blueprints(),
        stop_policy=_NO_STOP_GATE,
    )
    assert gated.action is MaterializationAction.DEFER
    assert gated.code == HELD_COUNTER_CODE
    assert gated.candidate is None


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
    result = materialize_scenario(opinion, _book(), snapshot, all_blueprints(), structure_policy=_NO_STRUCTURE_GATE, stop_policy=_NO_STOP_GATE)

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
    observed = tuple(
        manifest
        for manifest in manifests()
        if manifest.spec.state.runs_detectors
    )
    validate_arsenal(observed)

    registry = assembly().strategy_registry
    observed_ids = {spec.strategy_id for spec in registry.active_specs}
    assert len(observed_ids) == 19
    # RF3 는 2026-09-05 로스터에서 **진입 권한을 유지한** 7 무기 중 하나다.
    assert "RF3_crowd_fade_scalp" in {
        spec.strategy_id for spec in registry.entering_specs
    }


def test_rf3_declares_two_typed_field_requirements_and_the_bar_flow_organ() -> None:
    spec = assembly().strategy_registry.require("RF3_crowd_fade_scalp")
    by_name = {item.name: item for item in spec.field_requirements}

    # 2026-09-05 게이트 감사: the taker bucket is GONE from the requirements. Raising its
    # ceiling to 960s (04-7) admitted the frame but not the problem — the confirmation of a
    # closed 15m bar was still built on flow up to ~16 minutes old. The remaining pair is
    # the LSR-derived divergence, whose 5m-bucket cadence is intrinsic to the signal.
    assert set(by_name) == {CROWD_TOP_DIVERGENCE_FIELD, CROWD_TOP_DIVERGENCE_Z_FIELD}
    for requirement in by_name.values():
        assert requirement.allowed_sources == frozenset({SOURCE_NAME})
        assert requirement.value_kind is FieldValueKind.NUMBER
        assert requirement.max_receive_age_seconds == 180.0
        # 04-7(2026-08-04): the ceiling follows the series' REAL publication cycle — the
        # LSR-derived pair's freshest point ages to ~596s.
        assert requirement.max_event_age_seconds == 660.0

    organ = next(iter(spec.organ_requirements))
    assert len(spec.organ_requirements) == 1
    assert organ.organ is DerivedOrgan.BAR_FLOW
    assert organ.timeframe is Timeframe.M15  # the trigger's own timeframe
    # Only the two members the detector consumes: declaring cvd_slope/divergence would
    # fail frames closed for readings nobody reads.
    assert organ.members == frozenset({"delta_ratio", "delta_z"})
    assert organ.formula_version == BAR_FLOW_FACT_VERSION
    # The confirmation is ABOUT the trigger bar, so the latest closed bar is included.
    assert organ.cutoff_policy is OrganCutoffPolicy.INCLUDE_LATEST_CLOSED

    assert "rf3_flow_flip_z" in spec.parameters
    assert float(spec.parameters["rf3_flow_flip_z"]) == 0.0  # a sign test, no magnitude
    assert WEAPON.strategy_id == "RF3_crowd_fade_scalp"
    assert all_blueprints().require("RF3_CROWD_FADE_SCALP_V1") is not None


# ── near-miss census (PLAN #24): the z-extreme guard states its distance to the dial ────────────


def _guard_trace(snapshot):
    from auto_trade.strategies.detector import DetectionTrace

    trace = DetectionTrace()
    trace.begin(_DETECTOR_ID)
    context = replace(_context(snapshot), trace=trace)
    assert CrowdTopDivergenceFadeDetector().evaluate(context) is None
    return trace


def test_rf3_z_guard_states_how_far_the_frame_was_from_the_threshold() -> None:
    """PLAN #24 — the live census had ``crowd_z_below_threshold`` on 100% of RF3's stand-downs but
    no distance, so "relax ``rf3_z_threshold`` 2.0 -> 1.6, how many frames?" was unanswerable.

    margin = |z| / threshold (min-side guard): 1.6/2.0 = 0.80 says exactly that frame would be
    admitted by a 20% relaxation, and it bins into ``0.80-0.95``.
    """
    near = _guard_trace(_snapshot(fields=_fields(divergence=0.40, z_score=1.6, taker=0.8)))
    assert near.reason_for(_DETECTOR_ID) == "crowd_z_below_threshold"
    assert near.margin_for(_DETECTOR_ID) == pytest.approx(1.6 / _Z_THRESHOLD)

    far = _guard_trace(_snapshot(fields=_fields(divergence=0.10, z_score=0.5, taker=0.8)))
    assert far.margin_for(_DETECTOR_ID) == pytest.approx(0.5 / _Z_THRESHOLD)  # "<0.50" bin

    # A sign test is not a threshold: |z| cleared the dial, the div/z signs disagree -> no ratio.
    mismatch = _guard_trace(_snapshot(fields=_fields(divergence=0.40, z_score=-2.5, taker=0.8)))
    assert mismatch.reason_for(_DETECTOR_ID) == "crowd_divergence_sign_mismatch"
    assert mismatch.margin_for(_DETECTOR_ID) is None
