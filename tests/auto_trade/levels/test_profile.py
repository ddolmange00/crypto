from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.levels.config import LevelConfig
from auto_trade.levels.profile import build_volume_profile
from auto_trade.observe.models import CandleBar


START = datetime(2026, 7, 15, tzinfo=timezone.utc)


def _candle(index, low, high, volume):
    open_time = START + timedelta(hours=index)
    return CandleBar(
        open_time=open_time,
        close_time=open_time + timedelta(hours=1),
        open=(low + high) / 2,
        high=high,
        low=low,
        close=(low + high) / 2,
        volume=volume,
    )


def _bimodal():
    candles = []
    for index in range(20):
        candles.append(_candle(index, 99.5, 100.5, 500.0))
    for index in range(20, 30):
        candles.append(_candle(index, 104.5, 105.5, 20.0))
    for index in range(30, 50):
        candles.append(_candle(index, 109.5, 110.5, 400.0))
    return tuple(candles)


def test_level_config_validates_and_fingerprint_is_stable():
    first = LevelConfig(profile_bins=120, value_area_fraction=0.7)
    second = LevelConfig(profile_bins=120, value_area_fraction=0.7)
    assert first.fingerprint == second.fingerprint

    with pytest.raises(ValueError):
        LevelConfig(profile_bins=0)
    with pytest.raises(ValueError):
        LevelConfig(value_area_fraction=1.0)
    with pytest.raises(ValueError):
        LevelConfig(hvn_mean_factor=float("nan"))
    with pytest.raises(ValueError):
        LevelConfig(naked_poc_max_age_sessions=0)


def test_range_overlap_preserves_valid_candle_volume():
    candles = tuple(_candle(i, 100.0, 110.0, 1000.0) for i in range(12))
    profile = build_volume_profile(
        candles,
        timeframe="1h",
        watermark=candles[-1].close_time,
        config=LevelConfig(profile_bins=100),
    )

    assert profile is not None
    assert sum(profile.histogram) == pytest.approx(12000.0)
    assert profile.vah - profile.val > 5.0


def test_profile_rejects_candle_beyond_watermark():
    candles = tuple(_candle(i, 100.0, 101.0, 100.0) for i in range(12))
    with pytest.raises(ValueError, match="watermark"):
        build_volume_profile(
            candles,
            timeframe="1h",
            watermark=candles[-1].open_time,
            config=LevelConfig(profile_bins=80),
        )


def test_bimodal_profile_exposes_two_hvn_and_an_lvn_between():
    candles = _bimodal()
    profile = build_volume_profile(
        candles,
        timeframe="1h",
        watermark=candles[-1].close_time,
        config=LevelConfig(profile_bins=120, peak_separation_fraction=0.04),
    )

    assert profile is not None
    assert len(profile.hvn) == 2
    assert 99.0 < profile.hvn[0].price < 101.0
    assert 109.0 < profile.hvn[1].price < 111.0
    assert profile.lvn
    assert profile.hvn[0].price < profile.lvn[0].price < profile.hvn[1].price
    assert profile.poc == pytest.approx(profile.hvn[0].price)
    assert profile.shape.peak_count == 2
    assert 0.0 <= profile.shape.normalized_entropy <= 1.0
    assert 0.0 <= profile.shape.deepest_valley_share <= 1.0


def test_profile_is_deterministic_and_reports_allocation_method():
    candles = _bimodal()
    config = LevelConfig(profile_bins=120)
    first = build_volume_profile(
        candles, timeframe="1h", watermark=candles[-1].close_time, config=config
    )
    second = build_volume_profile(
        candles, timeframe="1h", watermark=candles[-1].close_time, config=config
    )

    assert first == second
    assert first.allocation_method == "range_overlap_uniform"
    assert first.config_fingerprint == config.fingerprint


def test_empty_or_zero_range_profile_is_explicitly_absent():
    config = LevelConfig(profile_bins=100)
    assert build_volume_profile((), timeframe="1h", watermark=START, config=config) is None
    flat = tuple(_candle(i, 100.0, 100.0, 100.0) for i in range(12))
    assert (
        build_volume_profile(
            flat, timeframe="1h", watermark=flat[-1].close_time, config=config
        )
        is None
    )


def test_config_rejects_float_profile_bins_and_minimum_candles() -> None:
    # F13: profile_bins and minimum_candles are integer dials — a float (e.g. 20.5) in the valid
    # numeric range must be rejected, mirroring naked_poc_max_age_sessions' bool/int guard.
    with pytest.raises(ValueError):
        LevelConfig(profile_bins=20.5)
    with pytest.raises(ValueError):
        LevelConfig(minimum_candles=10.5)
    # bool is not an acceptable integer either (True == 1 slips past a naive range check).
    with pytest.raises(ValueError):
        LevelConfig(profile_bins=True)
