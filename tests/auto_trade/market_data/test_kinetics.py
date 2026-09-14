"""U4 관측 kinetics — 불규칙 표본·버킷 중복·정규화·시간 지평선 정책 계약.

The tests that matter here are the ones a FIXED-CADENCE implementation would fail: a series that
ramps linearly in TIME but arrives at 45/90/45/135 s must read a constant velocity and exactly zero
acceleration, and a republished bucket must not become a second observation.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.market_data.kinetics import (
    KINETICS_HORIZON_SECONDS,
    KINETICS_MIN_SAMPLES,
    KINETICS_Z_WINDOW_SECONDS,
    build_kinetics_facts,
    series_kinetics,
)
from auto_trade.market_data.models import (
    KINETICS_BAR_SERIES,
    KINETICS_SERIES,
    KINETICS_TICK_SERIES,
    CandleBar,
    KineticsFacts,
    KineticsReading,
    Timeframe,
    kinetics_member_error,
    timeframe_seconds,
)

BASE = datetime(2026, 9, 13, 0, 0, tzinfo=timezone.utc)
_IRREGULAR_GAPS = (45, 90, 45, 135)


def _linear_ramp(rate: float = 0.5, cycles: int = 12):
    """``(t, value)`` points whose value is EXACTLY ``rate`` per second, sampled irregularly."""
    stamp, value = 0.0, 100.0
    points = [(stamp, value)]
    for index in range(cycles * len(_IRREGULAR_GAPS)):
        gap = _IRREGULAR_GAPS[index % len(_IRREGULAR_GAPS)]
        stamp += gap
        value += rate * gap
        points.append((stamp, value))
    return points


def _reading(points, horizons=(300, 900), **kwargs):
    defaults = dict(
        series="open_interest",
        basis="event_time",
        bar_seconds=300,
        z_window_seconds=1800,
        min_samples=3,
    )
    defaults.update(kwargs)
    return series_kinetics(points, horizons, **defaults)


def _bars(count: int, *, seconds: int = 900, close=lambda i: 100.0 + i, volume: float = 10.0,
          taker: float = 6.0):
    step = timedelta(seconds=seconds)
    bars = []
    for index in range(count):
        open_time = BASE + index * step
        price = close(index)
        bars.append(
            CandleBar(
                open_time=open_time,
                close_time=open_time + step,
                open=price * 0.999,
                high=price * 1.002,
                low=price * 0.998,
                close=price,
                volume=volume,
                taker_buy_volume=taker,
            )
        )
    return tuple(bars)


# ── 불규칙 표본에서의 미분 ────────────────────────────────────────────────────────────────────


def test_irregular_arrivals_read_constant_velocity_and_zero_acceleration() -> None:
    reading = _reading(_linear_ramp(rate=0.5))
    for horizon in (300, 900):
        assert reading.velocity[horizon] == pytest.approx(0.5)
        assert reading.acceleration[horizon] == pytest.approx(0.0, abs=1e-12)
    assert reading.max_gap_seconds == 135.0
    assert reading.unit == "per_second"


def test_a_fixed_cadence_divisor_would_misreport_the_same_series() -> None:
    """The control: dividing by an ASSUMED cadence instead of the elapsed time is simply wrong."""
    points = _linear_ramp(rate=0.5)
    horizon = 300
    reading = _reading(points, horizons=(horizon,))
    # What a "45s per sample" implementation would compute for the same window.
    newest_t, newest_value = points[-1]
    older = max(point for point in points if point[0] <= newest_t - horizon)
    assumed_samples = sum(1 for point in points if older[0] < point[0] <= newest_t)
    naive = (newest_value - older[1]) / (assumed_samples * 45.0)
    assert naive != pytest.approx(0.5)
    assert reading.velocity[horizon] == pytest.approx(0.5)


def test_acceleration_is_positive_when_the_rate_itself_increases() -> None:
    stamp, value, rate = 0.0, 100.0, 0.1
    points = [(stamp, value)]
    for index in range(200):
        gap = _IRREGULAR_GAPS[index % len(_IRREGULAR_GAPS)]
        stamp += gap
        rate += 0.001
        value += rate * gap
        points.append((stamp, value))
    reading = _reading(points, horizons=(300,))
    assert reading.velocity[300] > 0
    assert reading.acceleration[300] > 0


# ── 중복/재배달 버킷 ──────────────────────────────────────────────────────────────────────────


def test_a_republished_bucket_is_not_a_new_observation() -> None:
    points = _linear_ramp()
    baseline = _reading(points)
    repeated = _reading(points + [points[-1], points[-1], points[-1]])
    assert repeated.independent_samples == baseline.independent_samples
    assert repeated.velocity[300] == pytest.approx(baseline.velocity[300])


def test_a_new_observation_carrying_the_same_value_is_still_an_observation() -> None:
    points = _linear_ramp()
    last_t, last_value = points[-1]
    extended = _reading(points + [(last_t + 45.0, last_value)])
    assert extended.independent_samples == _reading(points).independent_samples + 1
    # A genuinely flat 45s is a REAL zero change, not a dropped sample.
    assert extended.velocity[300] < _reading(points).velocity[300]


def test_a_later_delivery_of_one_bucket_supersedes_the_earlier_value() -> None:
    points = [(0.0, 1.0), (300.0, 2.0), (300.0, 5.0)]
    reading = _reading(points, horizons=(300,), min_samples=1)
    assert reading.independent_samples == 2
    assert reading.level == 5.0


# ── 정규화 (robust z) ─────────────────────────────────────────────────────────────────────────


def test_a_zero_dispersion_window_yields_no_z() -> None:
    flat = [(float(index * 60), 5.0) for index in range(40)]
    reading = _reading(flat, horizons=(300,), z_window_seconds=3600, min_samples=3)
    assert reading.level == 5.0
    assert reading.level_z is None
    assert reading.velocity[300] == 0.0
    assert reading.velocity_z[300] is None


def test_a_baseline_below_the_min_sample_floor_yields_no_z() -> None:
    points = _linear_ramp()
    reading = _reading(points, horizons=(300,), min_samples=KINETICS_MIN_SAMPLES * 100)
    assert reading.velocity[300] is not None
    assert reading.level_z is None
    assert reading.velocity_z[300] is None


def test_the_z_baseline_excludes_the_current_anchor() -> None:
    # A single extreme newest value must not standardize against itself: if the anchor were part of
    # its own baseline the median/MAD would absorb it and the z would collapse toward 0.
    points = [(float(index * 60), 1.0 + 0.01 * index) for index in range(40)]
    points.append((points[-1][0] + 60.0, 100.0))
    # The window must be one the history actually spans, or the z is withheld entirely (A3 #2).
    reading = _reading(points, horizons=(300,), z_window_seconds=2400, min_samples=5)
    assert reading.level_z is not None and reading.level_z > 10.0


def test_every_emitted_number_is_finite() -> None:
    reading = _reading(_linear_ramp())
    values = [reading.level, reading.level_z]
    for mapping in (reading.velocity, reading.velocity_z, reading.acceleration):
        values.extend(mapping.values())
    assert all(value is None or math.isfinite(value) for value in values)


# ── 시간 지평선 정책 (봉 수 하드코딩 금지) ────────────────────────────────────────────────────


def test_horizons_and_z_windows_are_declared_in_seconds_for_every_covered_timeframe() -> None:
    assert set(KINETICS_HORIZON_SECONDS) == set(KINETICS_Z_WINDOW_SECONDS)
    for timeframe, horizons in KINETICS_HORIZON_SECONDS.items():
        assert horizons == tuple(sorted(horizons)) and len(set(horizons)) == len(horizons)
        assert all(isinstance(value, int) and value > 0 for value in horizons)
        # The policy is a DURATION, so each horizon must resolve to a whole number of this
        # timeframe's bars — a horizon that does not is a policy/timeframe mismatch.
        assert all(value % timeframe_seconds(timeframe) == 0 for value in horizons)
        assert KINETICS_Z_WINDOW_SECONDS[timeframe] > max(horizons)


def test_one_declaration_means_the_same_duration_on_two_timeframes() -> None:
    """3600 s of a 15m window and 3600 s of a 1h window are the same ELAPSED TIME, not the same bars."""
    m15 = build_kinetics_facts({Timeframe.M15: _bars(40, seconds=900)})[Timeframe.M15]
    h1 = build_kinetics_facts({Timeframe.H1: _bars(40, seconds=3600)})[Timeframe.H1]
    assert 3600 in m15.horizon_seconds and 3600 in h1.horizon_seconds
    m15_reading = m15.readings["price_log_return"]
    h1_reading = h1.readings["price_log_return"]
    # 15m: 4 bars back; 1h: 1 bar back — different bar counts, one declared duration.
    assert m15_reading.velocity[3600] is not None
    assert h1_reading.velocity[3600] is not None


def test_a_horizon_the_window_cannot_reach_abstains_and_records_what_was_short() -> None:
    facts = build_kinetics_facts({Timeframe.M15: _bars(3, seconds=900)})[Timeframe.M15]
    reading = facts.readings["price_log_return"]
    assert reading.velocity[7200] is None
    assert "horizon:7200" in reading.insufficient_history
    assert "z_window" in reading.insufficient_history
    assert reading.bars_available == 3
    assert reading.bars_required is not None and reading.bars_required > 3


def test_a_horizon_shorter_than_one_bar_is_named_rather_than_rounded_up() -> None:
    reading = series_kinetics(
        [(float(index), 1.0 + index) for index in range(10)],
        (60,),
        series="price_log_return",
        basis="bar",
        bar_seconds=900,
        z_window_seconds=86400,
        min_samples=3,
    )
    assert reading.velocity[60] is None
    assert "horizon_below_one_bar:60" in reading.insufficient_history


# ── 시리즈 조립 ───────────────────────────────────────────────────────────────────────────────


def test_build_covers_every_declared_series_on_every_policy_timeframe() -> None:
    candles = {
        timeframe: _bars(40, seconds=timeframe_seconds(timeframe))
        for timeframe in KINETICS_HORIZON_SECONDS
    }
    facts = build_kinetics_facts(candles)
    assert set(facts) == set(KINETICS_HORIZON_SECONDS)
    for timeframe, block in facts.items():
        assert set(block.readings) == set(KINETICS_SERIES)
        assert block.horizon_seconds == KINETICS_HORIZON_SECONDS[timeframe]
        assert block.z_window_seconds == KINETICS_Z_WINDOW_SECONDS[timeframe]
        for name in KINETICS_BAR_SERIES:
            assert block.readings[name].basis == "bar"
        for name in KINETICS_TICK_SERIES:
            assert block.readings[name].basis == "event_time"


def test_a_timeframe_outside_the_horizon_policy_produces_no_fact() -> None:
    facts = build_kinetics_facts({Timeframe.M3: _bars(40, seconds=180)})
    assert Timeframe.M3 not in facts


def test_cumulative_series_expose_derivatives_but_not_a_slice_relative_level() -> None:
    facts = build_kinetics_facts({Timeframe.M15: _bars(40, seconds=900)})[Timeframe.M15]
    for name in ("price_log_return", "cvd"):
        assert facts.readings[name].level is None
        assert facts.readings[name].level_z is None
    assert facts.readings["atr_close"].level is not None


def test_cvd_velocity_is_normalized_by_traded_volume_not_by_bars() -> None:
    facts = build_kinetics_facts({Timeframe.M15: _bars(40, seconds=900, volume=10.0, taker=6.0)})
    reading = facts[Timeframe.M15].readings["cvd"]
    assert reading.unit == "per_traded_base_volume"
    # delta per bar = 2*6 - 10 = 2 on a 10-volume bar -> 0.2 of traded volume, whatever the horizon.
    for horizon in facts[Timeframe.M15].horizon_seconds:
        if reading.velocity[horizon] is not None:
            assert reading.velocity[horizon] == pytest.approx(0.2)


def test_a_taker_hole_breaks_the_cvd_series_without_touching_the_others() -> None:
    bars = list(_bars(40, seconds=900))
    bars[20] = CandleBar(
        open_time=bars[20].open_time,
        close_time=bars[20].close_time,
        open=bars[20].open,
        high=bars[20].high,
        low=bars[20].low,
        close=bars[20].close,
        volume=bars[20].volume,
    )
    facts = build_kinetics_facts({Timeframe.M15: tuple(bars)})[Timeframe.M15]
    assert facts.readings["cvd"].independent_samples == 20
    assert facts.readings["price_log_return"].independent_samples == 40


def test_ratio_series_are_differentiated_in_log_space() -> None:
    stamps = [float(index * 300) for index in range(40)]
    ratios = [(stamp, 1.0 * (1.01 ** index)) for index, stamp in enumerate(stamps)]
    facts = build_kinetics_facts(
        {Timeframe.M15: _bars(40, seconds=900)}, tick_series={"global_lsr": ratios}
    )[Timeframe.M15]
    reading = facts.readings["global_lsr"]
    assert reading.level == pytest.approx(math.log(ratios[-1][1]))
    # A constant MULTIPLICATIVE growth is a constant log velocity.
    assert reading.velocity[900] == pytest.approx(math.log(1.01) / 300.0, rel=1e-6)


def test_a_nonpositive_ratio_is_skipped_rather_than_logged() -> None:
    points = [(float(index * 300), 1.2) for index in range(10)]
    points.append((3000.0, 0.0))
    facts = build_kinetics_facts(
        {Timeframe.M15: _bars(40, seconds=900)}, tick_series={"taker_ratio": points}
    )[Timeframe.M15]
    assert facts.readings["taker_ratio"].independent_samples == 10


def test_an_absent_tick_series_is_an_abstaining_reading_not_a_missing_key() -> None:
    facts = build_kinetics_facts({Timeframe.M15: _bars(40, seconds=900)})[Timeframe.M15]
    reading = facts.readings["basis"]
    assert reading.independent_samples == 0
    assert reading.level is None
    assert reading.insufficient_history == ("no_samples",)
    assert set(reading.velocity) == set(facts.horizon_seconds)


# ── 직렬화 / organ 멤버 문법 ──────────────────────────────────────────────────────────────────


def test_facts_round_trip_through_their_payload() -> None:
    facts = build_kinetics_facts(
        {Timeframe.M15: _bars(40, seconds=900)},
        tick_series={"open_interest": _linear_ramp()},
    )[Timeframe.M15]
    assert KineticsFacts.from_payload(facts.payload()) == facts


def test_reading_round_trips_and_rejects_a_nonfinite_value() -> None:
    reading = _reading(_linear_ramp())
    assert KineticsReading.from_payload(reading.payload()) == reading
    with pytest.raises(ValueError):
        KineticsReading(
            series="open_interest", basis="event_time", unit="per_second",
            level=float("inf"), level_z=None, velocity={300: None}, velocity_z={300: None},
            acceleration={300: None}, independent_samples=1, max_gap_seconds=None,
            span_seconds=None, required_seconds=300,
        )


@pytest.mark.parametrize(
    "member",
    ["open_interest.level", "cvd.velocity@3600", "basis.acceleration@900",
     "gk_vol.velocity_z@1800"],
)
def test_well_formed_organ_members_are_accepted(member: str) -> None:
    assert kinetics_member_error(member) is None


@pytest.mark.parametrize(
    "member",
    ["open_interest", "unknown_series.level", "cvd.slope", "cvd.velocity@0",
     "cvd.velocity@abc", "cvd.velocity@-60", "a.b.c"],
)
def test_malformed_organ_members_are_rejected_with_a_reason(member: str) -> None:
    assert kinetics_member_error(member) is not None


def test_member_lookup_resolves_a_declared_reading_and_rejects_an_undeclared_horizon() -> None:
    facts = build_kinetics_facts(
        {Timeframe.M15: _bars(40, seconds=900)},
        tick_series={"open_interest": _linear_ramp()},
    )[Timeframe.M15]
    assert facts.member("open_interest.level") == facts.readings["open_interest"].level
    assert facts.member("open_interest.velocity@900") == (
        facts.readings["open_interest"].velocity[900]
    )
    with pytest.raises(ValueError):
        facts.member("open_interest.velocity@12345")
    with pytest.raises(ValueError):
        facts.member("open_interest.slope")


# ── 정규화 baseline 상한 (창을 줄이지 않고 표본만 성기게) ────────────────────────────────────────


def test_a_large_window_caps_the_baseline_without_shortening_the_span() -> None:
    from auto_trade.market_data.kinetics import KINETICS_Z_MAX_BASELINE

    # 30 days + a margin of a per-tick series: ~87k samples, the live worst case for funding/OI.
    count = 87_000
    points = [(float(index * 30), 1.0 + 0.0001 * index) for index in range(count)]
    reading = _reading(points, horizons=(3600,), z_window_seconds=2_592_000, min_samples=20)
    assert reading.independent_samples == count
    assert reading.z_baseline_samples == KINETICS_Z_MAX_BASELINE
    # The baseline still SPANS the declared window — it is strided, not truncated to the tail.
    assert reading.span_seconds == pytest.approx(30.0 * (count - 1))
    assert "z_window" not in reading.insufficient_history
    assert reading.velocity[3600] == pytest.approx(0.0001 / 30.0)


def test_a_small_window_uses_every_sample_it_has() -> None:
    points = [(float(index * 60), 1.0 + index) for index in range(40)]
    reading = _reading(points, horizons=(300,), z_window_seconds=2340, min_samples=3)
    # 39 earlier samples inside the covered window, all of them below the cap -> all used.
    assert reading.z_baseline_samples == 39


def test_the_baseline_cap_keeps_the_computation_bounded() -> None:
    """The control: a 30-day per-tick series must not cost a walk per horizon per timeframe."""
    import time

    from auto_trade.market_data.kinetics import KINETICS_HORIZON_SECONDS

    points = [(float(index * 30), 1.0 + 0.0001 * index) for index in range(86_400)]
    started = time.perf_counter()
    series_kinetics(
        points, KINETICS_HORIZON_SECONDS[Timeframe.H4], series="funding_estimated",
        basis="event_time", bar_seconds=14400, z_window_seconds=2_592_000,
    )
    elapsed = time.perf_counter() - started
    # Generous bound: the point is that it is O(cap x horizons), not O(samples x horizons).
    assert elapsed < 2.0, f"kinetics over 86k samples took {elapsed:.2f}s"


# ══════════════════════════════════════════════════════════════════════════════════════════════
# A3 독립검수(astra xhigh) findings — 각 항목은 리뷰의 실행 재현을 그대로 옮긴 실패 테스트다.
# ══════════════════════════════════════════════════════════════════════════════════════════════


# ── A3 #2 (S1): 선언한 정규화 창이 안 덮이면 z 를 발행하지 않는다 ──────────────────────────────


def test_an_uncovered_z_window_invalidates_every_z_member() -> None:
    """Repro: 41 points 60 s apart (span 2400 s) against a 30-day z_window.

    Recording ``z_window`` in ``insufficient_history`` while still emitting ``level_z=2.427`` and
    ``velocity_z[300]=1.349`` publishes a standardized number against a distribution 1/1000th the
    declared width. With the 7-day read cap this is the STANDING state of the 4h lens, not a corner.
    """
    points = [(float(index * 60), 1.0 + 0.01 * index) for index in range(41)]
    points[-1] = (points[-1][0], 5.0)  # an outlier, so a leaked z would be large and obvious
    reading = _reading(
        points, horizons=(300,), z_window_seconds=2_592_000, min_samples=3,
    )
    assert reading.span_seconds == pytest.approx(2400.0)
    assert "z_window" in reading.insufficient_history
    assert reading.level_z is None
    assert reading.velocity_z[300] is None
    # The level and the velocity themselves are still real measurements — only the standardization
    # is withheld (the window is short, the reading is not wrong).
    assert reading.level == 5.0
    assert reading.velocity[300] is not None


def test_member_lookup_does_not_leak_an_uncovered_z() -> None:
    facts = build_kinetics_facts(
        {Timeframe.M15: _bars(40, seconds=900)},
        tick_series={"open_interest": [(float(i * 60), 1.0 + i) for i in range(41)]},
    )[Timeframe.M15]
    reading = facts.readings["open_interest"]
    assert "z_window" in reading.insufficient_history
    assert facts.member("open_interest.level_z") is None
    for horizon in facts.horizon_seconds:
        assert facts.member(f"open_interest.velocity_z@{horizon}") is None


def test_a_covered_z_window_still_publishes_z() -> None:
    """The control: the guard must not silence a z whose window IS covered."""
    points = [(float(index * 60), 1.0 + 0.01 * index) for index in range(200)]
    points[-1] = (points[-1][0], 50.0)
    reading = _reading(points, horizons=(300,), z_window_seconds=3600, min_samples=3)
    assert "z_window" not in reading.insufficient_history
    assert reading.level_z is not None and reading.level_z > 1.0


# ── A3 #3 (S1): 결측 뒤 anchor 가 과거로 밀려 오래된 변화율이 최신값으로 위장 ────────────────


def test_a_missing_newest_value_abstains_instead_of_returning_an_old_rate() -> None:
    """Repro: 200 M15 bars with the taker aggregate removed from bar 101 onward.

    CVD is unrecoverable after a hole, so every later entry is ``None``. Dropping those Nones moved
    the anchor 100 bars into the past and returned that stale velocity as the NEWEST reading with an
    EMPTY ``insufficient_history`` — a consumer reading "CVD velocity 0.2 now" would be reading a
    25-hour-old number with no signal that anything was missing.
    """
    bars = list(_bars(200, seconds=900))
    hole = bars[100]
    bars[100] = CandleBar(
        open_time=hole.open_time, close_time=hole.close_time, open=hole.open, high=hole.high,
        low=hole.low, close=hole.close, volume=hole.volume,
    )
    facts = build_kinetics_facts({Timeframe.M15: tuple(bars)})[Timeframe.M15]
    reading = facts.readings["cvd"]
    assert "anchor_absent" in reading.insufficient_history
    assert all(value is None for value in reading.velocity.values())
    assert all(value is None for value in reading.acceleration.values())
    assert reading.level is None and reading.level_z is None
    # The other bar series are unaffected — one series' hole is not the window's hole.
    assert facts.readings["price_log_return"].velocity[900] is not None


def test_a_hole_that_is_not_the_newest_bar_still_measures() -> None:
    """The control: an OLD hole only shortens the usable history; it does not blind the anchor."""
    bars = list(_bars(40, seconds=900))
    hole = bars[5]
    bars[5] = CandleBar(
        open_time=hole.open_time, close_time=hole.close_time, open=hole.open, high=hole.high,
        low=hole.low, close=hole.close, volume=hole.volume,
    )
    facts = build_kinetics_facts({Timeframe.M15: tuple(bars)})[Timeframe.M15]
    # gk_vol has no taker dependency, so its newest bar is present and it still reads.
    assert facts.readings["gk_vol"].velocity[900] is not None


# ── A3 #6 (S2): 봉의 실제 시간 공백이 사라진다 ────────────────────────────────────────────────


def _sparse_m1_bars():
    """M1 bars at ordinals 0, 1, 50, 51 — a real 48-minute hole inside four bars."""
    step = timedelta(seconds=60)
    out = []
    for index in (0, 1, 50, 51):
        open_time = BASE + index * step
        price = 100.0 + index
        out.append(
            CandleBar(
                open_time=open_time, close_time=open_time + step,
                open=price * 0.999, high=price * 1.002, low=price * 0.998, close=price,
                volume=10.0, taker_buy_volume=6.0,
            )
        )
    return tuple(out)


def test_a_real_bar_gap_is_measured_in_time_not_in_ordinals() -> None:
    """Repro: bars 0,1,50,51 on M1 read as span=180 s / max_gap=60 s — the 48-minute hole vanished."""
    facts = build_kinetics_facts({Timeframe.M1: _sparse_m1_bars()})[Timeframe.M1]
    reading = facts.readings["price_log_return"]
    assert reading.span_seconds == pytest.approx(3060.0)
    assert reading.max_gap_seconds == pytest.approx(2940.0)


def test_a_horizon_straddling_a_bar_gap_is_refused_and_named() -> None:
    """A 180 s horizon whose only partner is 49 bars back is not a 180 s velocity."""
    facts = build_kinetics_facts({Timeframe.M1: _sparse_m1_bars()})[Timeframe.M1]
    reading = facts.readings["price_log_return"]
    assert reading.velocity[180] is None
    assert reading.acceleration[180] is None
    assert "cadence_gap:180" in reading.insufficient_history


def test_a_regular_window_is_byte_identical_under_the_time_coordinate() -> None:
    """The control: on a gapless window, differentiating on time equals the old ordinal result."""
    facts = build_kinetics_facts({Timeframe.M15: _bars(40, seconds=900)})[Timeframe.M15]
    reading = facts.readings["price_log_return"]
    closes = [100.0 + index for index in range(40)]
    expected = (math.log(closes[-1] / closes[0]) - math.log(closes[-5] / closes[0])) / 4.0
    assert reading.velocity[3600] == pytest.approx(expected)
    assert reading.span_seconds == pytest.approx(900.0 * 39)
    assert reading.max_gap_seconds == pytest.approx(900.0)
    assert not any(
        reason.startswith("cadence_gap") for reason in reading.insufficient_history
    )


# ── A3 #7 (S2): stride 위상 고정 + 지평선별 유효 기준선 수 ────────────────────────────────────


def test_the_baseline_sample_is_not_phase_locked_to_a_periodic_input() -> None:
    """Repro: 1152 points on a 4-sample cycle — a stride of 4 samples ONE phase.

    A single-phase baseline has (almost) no dispersion, so the MAD collapses and the z explodes
    (2.363 measured against the full baseline vs 3371.779 against the strided one). The sample must
    span the window WITHOUT locking onto its period.
    """
    cycle = (0.0, 3.0, 1.0, 4.0)
    points = [
        (float(index * 60), 100.0 + cycle[index % 4]) for index in range(1152)
    ]
    points.append((points[-1][0] + 60.0, 112.0))
    window = 1152 * 60
    strided = _reading(points, horizons=(300,), z_window_seconds=window, min_samples=20)
    full = _reading(
        points, horizons=(300,), z_window_seconds=window, min_samples=20,
        max_baseline=10_000,
    )
    assert full.level_z is not None and strided.level_z is not None
    # The capped baseline must estimate the SAME distribution, not a degenerate slice of it.
    assert strided.level_z == pytest.approx(full.level_z, rel=0.5)


def test_per_horizon_baseline_counts_are_reported_and_gate_their_own_z() -> None:
    """``z_baseline_samples`` is the LEVEL baseline; each horizon's velocity baseline is its own."""
    # A ramp with dispersion: a perfectly linear one has MAD 0 and every z abstains for that
    # reason instead, which would hide the count gate this test is about.
    points = [
        (float(index * 60), 1.0 + index + math.sin(index * 0.7)) for index in range(80)
    ]
    reading = _reading(
        points, horizons=(300, 3600), z_window_seconds=79 * 60, min_samples=20,
    )
    assert reading.z_baseline_samples == 79
    # A 300 s horizon has a partner for nearly every baseline anchor; a 3600 s one has far fewer,
    # and where the count falls under the floor that horizon's z must be absent.
    assert reading.velocity_baseline_samples[300] > reading.velocity_baseline_samples[3600]
    for horizon in (300, 3600):
        if reading.velocity_baseline_samples[horizon] < 20:
            assert reading.velocity_z[horizon] is None
        else:
            assert reading.velocity_z[horizon] is not None


def test_the_baseline_counts_survive_the_payload_round_trip() -> None:
    reading = _reading(_linear_ramp(), horizons=(300, 900))
    restored = KineticsReading.from_payload(reading.payload())
    assert restored == reading
    assert dict(restored.velocity_baseline_samples) == dict(reading.velocity_baseline_samples)
