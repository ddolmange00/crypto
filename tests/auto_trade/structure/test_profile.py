from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.structure.config import LevelConfig
from auto_trade.structure.profile import (
    _HISTOGRAM_CACHE_SIZE,
    _range_overlap_histogram,
    build_volume_profile,
)
from auto_trade.market_data.models import CandleBar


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


# ── S06 확정봉 히스토그램 메모 ────────────────────────────────────────────────────
def test_the_histogram_memo_returns_what_a_fresh_computation_returns():
    """메모 경로와 원함수(``__wrapped__``)가 같은 값을 준다 — 그것이 채택의 유일한 근거다.

    한 봉의 한 필드만 바꾼 창은 **다른 키**여야 한다: 키가 봉 튜플 내용이므로 "경계가 같으면
    내용도 같다"는 가정이 없다. 이 두 축이 라이브 경로의 byte-identity 를 지탱한다.
    """
    candles = _bimodal()
    bins = 120
    _range_overlap_histogram.cache_clear()

    memoized = _range_overlap_histogram(candles, bins)
    again = _range_overlap_histogram(candles, bins)
    fresh = _range_overlap_histogram.__wrapped__(candles, bins)

    assert memoized == fresh == again
    info = _range_overlap_histogram.cache_info()
    assert info.hits == 1 and info.misses == 1  # 두 번째 호출이 실제로 캐시를 탔다

    # 내용이 한 필드만 달라도 캐시는 그 창을 재사용하지 않는다.
    nudged = candles[:-1] + (
        CandleBar(
            open_time=candles[-1].open_time,
            close_time=candles[-1].close_time,
            open=candles[-1].open,
            high=candles[-1].high + 0.25,
            low=candles[-1].low,
            close=candles[-1].close,
            volume=candles[-1].volume,
        ),
    )
    assert _range_overlap_histogram(nudged, bins) == (
        _range_overlap_histogram.__wrapped__(nudged, bins)
    )
    assert _range_overlap_histogram(nudged, bins) != memoized


def test_the_histogram_memo_is_bounded():
    """라이브는 며칠을 돈다 — 창이 미끄러질 때마다 죽은 창을 영구 보관하지 않는다."""
    assert _range_overlap_histogram.cache_info().maxsize == _HISTOGRAM_CACHE_SIZE
    assert 0 < _HISTOGRAM_CACHE_SIZE <= 1024
