"""C5' — "서로 다른 두 구조"의 최소 거리는 왕복 수수료다 (2026-07-26).

왜: 고정 240-bin 격자에서 3m 윈도의 bin 은 0.0015%, 최소 HVN 간격은 0.019% 로 비용 노이즈 바닥
0.303%(왕복 0.10%/0.33) 의 수십분의 1 이었다 — 수수료가 이미 지워버린 요철이 서로 다른 ``VPVR_HVN`` 으로 발행돼
SL/TP 앵커가 돼 왔다(포획률 캠페인 확정 기전).

무엇을 고치지 *않는가*가 이 슬라이스의 핵심이다: **격자는 그대로 둔다.** 격자는 레벨의 좌표
정밀도(``uncertainty = bin/2``, 밴드 모서리 ``mid ∓ bin/2``, naked POC 터치 밴드)이고, 그것을
굵히면 트레일 앵커가 내려가고 터치 판정이 헐거워져 포획률 목표와 정반대로 간다. 고치는 것은
"무엇을 하나의 구조로 볼 것인가"라는 **분리 술어** 하나뿐이다.
"""

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.app.fees import DEFAULT_TAKER_FEE_RATE
from auto_trade.levels.book import build_level_book
from auto_trade.levels.config import LevelConfig
from auto_trade.levels.models import LevelBookQuality, LevelKind
from auto_trade.levels.profile import build_volume_profile
from auto_trade.observe.health import DataHealth, DataHealthState
from auto_trade.observe.models import (
    CandleBar,
    MarketConditionSet,
    MarketRegime,
    SymbolSnapshot,
    Timeframe,
)
from auto_trade.observe.quality import FieldMeta, FieldQuality, Observed


START = datetime(2026, 7, 15, tzinfo=timezone.utc)


def _candle(index, low, high, volume=100.0, minutes=60):
    open_time = START + timedelta(minutes=index * minutes)
    return CandleBar(
        open_time=open_time,
        close_time=open_time + timedelta(minutes=minutes),
        open=(low + high) / 2,
        high=high,
        low=low,
        close=(low + high) / 2,
        volume=volume,
    )


def _two_peak_window(*, base, window_fraction, gap_fraction, band_fraction, minutes):
    """``window_fraction`` 폭 윈도 안에 ``gap_fraction`` 만큼 떨어진 봉우리 두 개.

    격자(240 bin)는 윈도 range 로 정해지므로 range 를 명시적으로 고정한다. 기존 ``peak_separation_
    fraction``(= range 의 5%) 항과 수수료 항 중 **어느 쪽이 지배하는지가 range 로 결정**되기 때문에
    (수수료 항이 이기려면 range < 왕복수수료/0.05 = 1.6%), 저TF 의 좁은 윈도를 그대로 재현해야
    이 술어를 실제로 검증한다 — range 를 크게 잡으면 기존 항이 먼저 병합해 테스트가 동어반복이 된다.
    """
    span = base * window_fraction
    gap = base * gap_fraction
    band = base * band_fraction
    # 두 봉우리를 윈도 중앙 부근에 배치하고, 양 끝은 거래량 미미한 앵커 봉으로 range 를 고정한다.
    low_peak = base + span * 0.5 - gap / 2
    high_peak = low_peak + gap
    candles = [
        _candle(0, base, base + span * 0.02, 0.5, minutes),
        _candle(1, base + span * 0.98, base + span, 0.5, minutes),
    ]
    for index in range(2, 22):
        candles.append(_candle(index, low_peak - band, low_peak + band, 500.0, minutes))
    for index in range(22, 42):
        candles.append(_candle(index, high_peak - band, high_peak + band, 480.0, minutes))
    return tuple(candles)


def _profile(candles, config, *, timeframe="1h"):
    return build_volume_profile(
        candles,
        timeframe=timeframe,
        watermark=candles[-1].close_time,
        config=config,
    )


def test_config_default_separation_is_the_round_trip_fee_ssot() -> None:
    """LevelConfig 기본 분리 거리 == app/fees 왕복 수수료. 갈리면 술어가 이중 소스가 된다."""
    assert LevelConfig().min_structure_separation_fraction == pytest.approx(
        DEFAULT_TAKER_FEE_RATE * 2
    )


def test_min_structure_separation_fraction_is_validated() -> None:
    with pytest.raises(ValueError, match="min_structure_separation_fraction"):
        LevelConfig(min_structure_separation_fraction=0.0)
    with pytest.raises(ValueError, match="min_structure_separation_fraction"):
        LevelConfig(min_structure_separation_fraction=0.06)
    with pytest.raises(ValueError, match="min_structure_separation_fraction"):
        LevelConfig(min_structure_separation_fraction=float("nan"))


def test_peaks_closer_than_the_round_trip_merge_into_one_structure() -> None:
    """ⓐ 간격 0.05% (수수료 0.10% 안쪽) 두 봉우리 -> HVN 하나."""
    config = LevelConfig()
    # 실측 3m 윈도 기하: range 0.370%, 봉우리 간격 0.05%.
    #   기존 항(range 5% = 0.0185%) 만으로는 두 봉우리가 분리돼 발행된다.
    #   수수료 항(0.10%)이 지배해야 하나로 병합된다 — 그 차이만 남긴 픽스처.
    candles = _two_peak_window(
        base=118_000.0,
        window_fraction=0.00370,
        gap_fraction=0.0005,
        band_fraction=0.00004,
        minutes=3,
    )

    profile = _profile(candles, config, timeframe="3m")

    assert profile is not None
    assert len(profile.histogram) == config.profile_bins  # 격자는 손대지 않는다
    assert len(profile.hvn) == 1, (
        f"수수료(0.10%)보다 가까운 0.05% 간격 봉우리가 {len(profile.hvn)}개로 발행됐다 — "
        "그 사이 되돌림은 정보가 아니라 비용이다"
    )


def test_peaks_farther_than_the_round_trip_stay_distinct() -> None:
    """ⓑ 간격 1.0% (수수료 밖) 두 봉우리 -> HVN 둘 + 사이 LVN. 술어가 과차단이 아님을 잠근다."""
    config = LevelConfig()
    candles = _two_peak_window(
        base=118_000.0,
        window_fraction=0.06885,
        gap_fraction=0.010,
        band_fraction=0.0005,
        minutes=60,
    )

    profile = _profile(candles, config)

    assert profile is not None
    assert len(profile.hvn) == 2
    assert profile.lvn
    assert profile.hvn[0].price < profile.lvn[0].price < profile.hvn[1].price


def test_merge_distance_follows_the_fee_dial() -> None:
    """같은 봉·같은 격자에서 수수료만 올리면 두 봉우리가 하나로 병합된다(술어가 수수료를 추종)."""
    candles = _two_peak_window(
        base=118_000.0,
        window_fraction=0.06885,
        gap_fraction=0.010,
        band_fraction=0.0005,
        minutes=60,
    )

    cheap = _profile(candles, LevelConfig(min_structure_separation_fraction=0.0008))
    dear = _profile(candles, LevelConfig(min_structure_separation_fraction=0.02))

    assert cheap is not None and dear is not None
    assert len(cheap.histogram) == len(dear.histogram)  # 격자는 수수료와 무관
    assert len(cheap.hvn) == 2
    assert len(dear.hvn) == 1


def test_window_narrower_than_the_round_trip_publishes_no_node() -> None:
    """ⓒ 윈도 range 0.05% < 수수료 0.10% -> 노드 0. "윈도 전체 = 최대강도 레벨" 합성 차단."""
    config = LevelConfig()
    base = 118_000.0
    span = base * 0.0005
    candles = tuple(
        _candle(index, base + span * 0.1, base + span * 0.9, 100.0, 3) for index in range(12)
    )
    candles = (
        _candle(0, base, base + span * 0.5, 100.0, 3),
        *candles[1:-1],
        _candle(11, base + span * 0.5, base + span, 100.0, 3),
    )

    profile = _profile(candles, config, timeframe="3m")

    assert profile is not None
    price_range = profile.price_max - profile.price_min
    reference = (profile.price_min + profile.price_max) / 2
    assert price_range < config.min_structure_separation_fraction * reference
    assert profile.hvn == ()
    assert profile.lvn == ()
    assert profile.shape.peak_count == 0


def test_anchor_precision_is_unchanged_by_the_separation_predicate() -> None:
    """ⓓ 좌표 정밀도 회귀: bin 폭 = range/240 그대로, 레벨 밴드 = bin 폭, 불확실성 = bin/2.

    C5' 가 격자를 굵혔다면 여기서 깨진다 — 트레일 앵커(``mid − bin/2``)와 naked POC 터치 밴드가
    함께 굵어지는 것을 막는 회귀 잠금이다.
    """
    config = LevelConfig()
    snapshot = _hourly_snapshot()

    book = build_level_book(snapshot, config)

    assert book.quality is LevelBookQuality.VALID
    candles = snapshot.candles[Timeframe.H1]
    price_range = max(bar.high for bar in candles) - min(bar.low for bar in candles)
    expected_bin = price_range / config.profile_bins

    profile = _profile(candles, config)
    assert profile.bin_size == pytest.approx(expected_bin)

    published = book.supports + book.resistances + book.nodes
    assert published
    for level in published:
        assert level.hi - level.lo == pytest.approx(expected_bin)
        assert level.uncertainty == pytest.approx(expected_bin / 2)


def test_level_book_publishes_no_vpvr_node_pair_inside_one_round_trip() -> None:
    """ⓔ 소비자 계약: 책에 실린 같은 종류의 VPVR 노드 두 개가 수수료 안쪽에 붙어 있을 수 없다.

    (이전 판의 "밴드 폭 >= 수수료" 테스트는 격자를 굵히는 구현에서만 참인 동어반복이었다 — 이제
    계약은 밴드 폭이 아니라 **노드 사이 거리**다.)
    """
    config = LevelConfig()
    snapshot = _hourly_snapshot()

    book = build_level_book(snapshot, config)

    mark = snapshot.fields["mark"].value
    min_distance = config.min_structure_separation_fraction * mark
    hvn_prices = sorted(
        level.mid
        for level in book.supports + book.resistances
        if level.kind is LevelKind.VPVR_HVN
    )
    assert len(hvn_prices) >= 2, "이 계약을 검증하려면 노드가 둘 이상 실려야 한다"
    for lower, upper in zip(hvn_prices, hvn_prices[1:]):
        assert upper - lower >= min_distance, (
            f"HVN {lower:.2f}/{upper:.2f} 가 수수료 거리 {min_distance:.2f} 안쪽에 함께 실렸다"
        )


def _hourly_snapshot():
    candles = _two_peak_window(
        base=118_000.0,
        window_fraction=0.06885,
        gap_fraction=0.010,
        band_fraction=0.0005,
        minutes=60,
    )
    watermark = candles[-1].close_time
    mark = Observed(
        value=118_600.0,
        meta=FieldMeta(
            source="binance_futures_public",
            event_time=watermark,
            received_time=watermark,
            received_monotonic=1.0,
            sequence=None,
            quality=FieldQuality.VALID,
        ),
    )
    return SymbolSnapshot(
        frame_id="frame-c5p-1",
        symbol="BTCUSDT",
        captured_at=watermark,
        coherent_watermark=watermark,
        fields={"mark": mark},
        candles={Timeframe.H1: candles},
        data_health=DataHealth(DataHealthState.HEALTHY),
        market_conditions=MarketConditionSet(
            primary_regime=MarketRegime.UNKNOWN,
            overlays=frozenset(),
            evidence=(),
            entered_at=watermark,
            revision=0,
        ),
    )
