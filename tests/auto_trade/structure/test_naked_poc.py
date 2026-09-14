from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.structure.config import LevelConfig
from auto_trade.structure.naked_poc import NakedPocFact, NakedPocState, build_naked_poc_facts
from auto_trade.market_data.models import CandleBar


START = datetime(2026, 7, 10, tzinfo=timezone.utc)


def _bar(index: int, *, low: float, high: float, volume: float = 100.0) -> CandleBar:
    opened = START + timedelta(hours=index)
    mid = (low + high) / 2
    return CandleBar(opened, opened + timedelta(hours=1), mid, high, low, mid, volume)


def _session(index: int, *, low: float, high: float, volume: float = 100.0):
    offset = index * 24
    return tuple(_bar(offset + hour, low=low, high=high, volume=volume) for hour in range(24))


def _facts(candles):
    return build_naked_poc_facts(
        candles,
        symbol="BTCUSDT",
        source_frame_id="frame-1",
        watermark=candles[-1].close_time,
        config=LevelConfig(profile_bins=40),
        max_age_sessions=10,
    )


def test_completed_utc_profile_identity_is_stable_until_first_touch() -> None:
    profile = list(_session(0, low=99.5, high=100.5, volume=500.0))
    untouched_future = list(_session(1, low=109.5, high=110.5))
    untouched = _facts(tuple(profile + untouched_future))[0]

    touched_bar = _bar(
        48,
        low=untouched.poc_band.low,
        high=untouched.poc_band.high,
        volume=300.0,
    )
    touched = _facts(tuple(profile + untouched_future + [touched_bar]))[0]

    assert untouched.state is NakedPocState.UNTOUCHED
    assert touched.state is NakedPocState.TOUCHED
    assert touched.first_touch_at == touched_bar.close_time
    assert untouched.profile_id == touched.profile_id
    assert untouched.poc_band == touched.poc_band
    assert untouched.session_open == START
    assert untouched.session_close == START + timedelta(days=1)


def test_partial_utc_day_never_forms_a_profile_epoch() -> None:
    partial = _session(0, low=99.5, high=100.5)[:23]
    assert _facts(partial) == ()


def test_gap_after_profile_makes_naked_state_unknown() -> None:
    profile = list(_session(0, low=99.5, high=100.5, volume=500.0))
    future = list(_session(1, low=109.5, high=110.5))
    del future[7]

    fact = _facts(tuple(profile + future))[0]

    assert fact.state is NakedPocState.UNKNOWN
    assert fact.first_touch_at is None


def test_profile_builder_rejects_candle_beyond_watermark() -> None:
    candles = _session(0, low=99.5, high=100.5)
    with pytest.raises(ValueError, match="watermark"):
        build_naked_poc_facts(
            candles,
            symbol="BTCUSDT",
            source_frame_id="frame-1",
            watermark=candles[-1].open_time,
            config=LevelConfig(profile_bins=40),
            max_age_sessions=10,
        )


def test_profile_identity_canonicalizes_equivalent_timezone_offsets() -> None:
    utc_bars = _session(0, low=99.5, high=100.5)
    kst = timezone(timedelta(hours=9))
    kst_bars = tuple(
        CandleBar(
            bar.open_time.astimezone(kst),
            bar.close_time.astimezone(kst),
            bar.open,
            bar.high,
            bar.low,
            bar.close,
            bar.volume,
        )
        for bar in utc_bars
    )

    utc_fact = _facts(utc_bars)[0]
    kst_fact = _facts(kst_bars)[0]

    assert utc_fact.profile_id == kst_fact.profile_id
    assert kst_fact.session_open.tzinfo is timezone.utc
    assert kst_fact.session_close.tzinfo is timezone.utc


def test_naked_poc_fact_rejects_non_integer_age() -> None:
    fact = _facts(_session(0, low=99.5, high=100.5))[0]
    with pytest.raises(ValueError, match="age_sessions"):
        NakedPocFact(**{**fact.__dict__, "age_sessions": 1.5})


def test_sub_hour_watermark_still_resolves_contiguous_history_as_untouched() -> None:
    # F12: coherent_watermark is dominated by the sub-hour mark event_time, so contiguity/age must be
    # measured against the last CLOSED hourly boundary (floor of the watermark), not the raw
    # sub-hour instant. Before the fix a non-integral watermark made ``start + N*1h == watermark``
    # impossible, forcing EVERY fact to UNKNOWN — a structural L2 abstain (dead strategy).
    profile = list(_session(0, low=99.5, high=100.5, volume=500.0))
    future = list(_session(1, low=109.5, high=110.5))
    candles = tuple(profile + future)
    sub_hour_watermark = candles[-1].close_time + timedelta(minutes=23, seconds=4)

    facts = build_naked_poc_facts(
        candles,
        symbol="BTCUSDT",
        source_frame_id="frame-1",
        watermark=sub_hour_watermark,
        config=LevelConfig(profile_bins=40),
        max_age_sessions=10,
    )

    assert facts[0].state is NakedPocState.UNTOUCHED
    # the observation watermark itself is still the raw (sub-hour) instant — only the contiguity/age
    # horizon is floored.
    assert facts[0].source_watermark == sub_hour_watermark


def test_untouched_through_is_the_floor_hour_not_the_sub_hour_watermark() -> None:
    # #4 honest watermark: an UNTOUCHED fact must claim untouched only through the last CLOSED hourly
    # boundary (``verified_through``), never the raw sub-hour watermark — otherwise the L2 detector
    # skips M15 bars in the (floor, sub-hour] tail (``_poc_pretouched_after_fact`` skips
    # ``<= untouched_through``) and misses a real sub-hour touch. Contiguity is only ever PROVEN to
    # the floor hour.
    profile = list(_session(0, low=99.5, high=100.5, volume=500.0))
    future = list(_session(1, low=109.5, high=110.5))
    candles = tuple(profile + future)
    floor_hour = candles[-1].close_time
    sub_hour_watermark = floor_hour + timedelta(minutes=23, seconds=4)

    fact = build_naked_poc_facts(
        candles,
        symbol="BTCUSDT",
        source_frame_id="frame-1",
        watermark=sub_hour_watermark,
        config=LevelConfig(profile_bins=40),
        max_age_sessions=10,
    )[0]

    assert fact.state is NakedPocState.UNTOUCHED
    assert fact.first_touch_at is None
    # The honest watermark is the floor hour, NOT the raw sub-hour instant (pre-fix: sub_hour_watermark).
    assert fact.untouched_through == floor_hour
    assert fact.untouched_through != sub_hour_watermark
