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
from auto_trade.structure.book import build_level_book
from auto_trade.structure.config import LevelConfig
from auto_trade.structure.models import LevelBookQuality, LevelKind
from auto_trade.structure.profile import structure_abstained, build_volume_profile
from auto_trade.market_data.health import DataHealth, DataHealthState
from auto_trade.market_data.models import (
    CandleBar,
    MarketConditionSet,
    MarketRegime,
    SymbolSnapshot,
    Timeframe,
)
from auto_trade.market_data.quality import FieldMeta, FieldQuality, Observed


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
    assert profile.structure_abstained is True  # LV-1: abstain 이 1급 사실로 노출된다


def _window_with_range(base: float, price_range: float, *, minutes: int = 3, count: int = 12):
    """정확히 ``[base, base+price_range]`` 를 덮는 균일 윈도(경계 테스트용)."""
    inner = tuple(
        _candle(index, base + price_range * 0.2, base + price_range * 0.8, 100.0, minutes)
        for index in range(1, count - 1)
    )
    return (
        _candle(0, base, base + price_range * 0.5, 100.0, minutes),
        *inner,
        _candle(count - 1, base + price_range * 0.5, base + price_range, 100.0, minutes),
    )


def _range_for(multiple: float, base: float, fraction: float) -> float:
    """``range = multiple × fraction × 중앙가`` 를 만족하는 range (중앙가가 range 에 의존하므로 역산)."""
    return multiple * fraction * base / (1 - multiple * fraction / 2)


def test_abstain_boundary_is_the_fee_distance_itself_not_a_bin_rounded_one() -> None:
    """codex S3: 경계는 **가격 사실**(수수료 거리)이지 격자 양자화가 아니다.

    초판은 ``ceil`` 로 올린 병합 bin 수(예: 239.52 -> 240)를 격자 길이와 견줘서, 수수료보다 최대
    1 bin 넓은 윈도까지 abstain 시켰다. 여기서는 2진수로 정확한 값(중앙가 65536, range 2048 =
    0.03125 × 65536)으로 경계 자체를 못박는다.
    """
    config = LevelConfig(min_structure_separation_fraction=0.03125)

    assert structure_abstained(64512.0, 66560.0, config) is True   # 정확히 수수료 거리 -> abstain
    assert structure_abstained(64512.0, 66560.5, config) is False  # 한 틱 넓으면 발행
    assert structure_abstained(64512.0, 66559.5, config) is True   # 한 틱 좁으면 abstain


@pytest.mark.parametrize(
    "multiple, abstained",
    [(1.001, False), (1.0, True), (0.999, True)],
)
def test_profile_abstains_exactly_at_and_below_the_fee_width(multiple, abstained) -> None:
    """같은 경계를 실제 봉·격자를 통과시켜 확인(1.001배=발행 / 정확히 = abstain / 0.999배=abstain)."""
    config = LevelConfig()
    base = 118_000.0
    candles = _window_with_range(
        base, _range_for(multiple, base, config.min_structure_separation_fraction)
    )

    profile = _profile(candles, config, timeframe="3m")

    assert profile is not None
    assert profile.structure_abstained is abstained
    # abstain 쪽은 노드가 0 임이 계약이다. 발행 쪽의 **개수**는 여기서 단정하지 않는다: range 가
    # 수수료를 겨우 넘긴 구간(<= 수수료×240/239)에서는 병합 반경이 격자 전체를 덮어 평활값이 모두
    # 같아지고, 그 다음 임계 비교가 부동소수 ULP 로 갈려 0개 또는 1개(POC 위치)가 된다. 어느 쪽이든
    # 가짜 노드 **쌍**은 나오지 않으므로(ⓔ 계약) 해롭지 않고, 입력이 같으면 결과도 같다(복기 안전).
    if abstained:
        assert profile.hvn == () and profile.lvn == ()
    assert len(profile.hvn) <= 1  # 수수료 폭 근처 윈도는 많아야 하나로 병합된다


def test_a_resolvable_window_is_not_marked_abstained() -> None:
    """정상 윈도는 abstain 플래그가 꺼져 있다(플래그가 상시 참이면 아무것도 발행 못 한다)."""
    profile = _profile(_hourly_snapshot().candles[Timeframe.H1], LevelConfig())

    assert profile is not None
    assert profile.structure_abstained is False
    assert profile.hvn


def test_abstained_window_publishes_no_poc_and_is_recorded_on_the_book() -> None:
    """LV-1(codex S2): POC 는 히스토그램 argmax 라 병합 술어를 우회한다 — 동반 abstain 시킨다.

    POC 가 살아남으면 "가짜 구조 미발행" 계약이 반쪽이 된다: 그 POC 가 major 배리어
    (``manage/barrier_facts``)와 구조 TP 앵커(``scenario/.../pattern_retest``)로 그대로 소비된다.
    """
    config = LevelConfig()
    snapshot = _narrow_m3_snapshot()

    book = build_level_book(snapshot, config)

    assert book.supports == () and book.resistances == ()
    assert book.nodes == ()  # POC 도 발행되지 않는다
    assert book.structure_abstained_timeframes == (Timeframe.M3.value,)
    # abstain 은 오류가 아니다 — 책 품질을 떨어뜨리면 시나리오 생성이 시스템 전역에서 멎는다.
    assert book.quality is LevelBookQuality.VALID
    assert book.errors == ()


def test_a_resolvable_window_still_publishes_its_poc() -> None:
    """과차단 금지 회귀: 판정 가능한 윈도의 POC 는 그대로 실린다."""
    book = build_level_book(_hourly_snapshot(), LevelConfig())

    assert book.structure_abstained_timeframes == ()
    assert [level for level in book.nodes if level.kind is LevelKind.VPVR_POC]


def _narrow_m3_snapshot():
    """range 0.05% (< 왕복 수수료 0.10%) 인 3분봉 윈도 하나만 담은 스냅샷."""
    base = 118_000.0
    span = base * 0.0005
    middle = tuple(
        _candle(index, base + span * 0.1, base + span * 0.9, 100.0, 3) for index in range(1, 11)
    )
    candles = (
        _candle(0, base, base + span * 0.5, 100.0, 3),
        *middle,
        _candle(11, base + span * 0.5, base + span, 100.0, 3),
    )
    watermark = candles[-1].close_time
    mark = Observed(
        value=base + span * 0.5,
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
        frame_id="frame-lv1-1",
        symbol="BTCUSDT",
        captured_at=watermark,
        coherent_watermark=watermark,
        fields={"mark": mark},
        candles={Timeframe.M3: candles},
        data_health=DataHealth(DataHealthState.HEALTHY),
        market_conditions=MarketConditionSet(
            primary_regime=MarketRegime.UNKNOWN,
            overlays=frozenset(),
            evidence=(),
            entered_at=watermark,
            revision=0,
        ),
    )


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


# ── 스냅 분리거리 property (B6 이월, 2026-07-28 실측 4/4000) ─────────────────────────────
#
# ``_nodes`` 는 병합 술어(≥ separation)를 통과한 smooth 피크를 각자 ±separation 창의 raw
# argmax 로 "스냅"한다. 이웃 피크의 스냅 창은 겹칠 수 있으므로(간격 ≤ 2·separation), 술어를
# 통과한 두 구조가 스냅 후 separation 안쪽 쌍으로 발행될 수 있었다 — C5' 가 지운 "수수료 바닥
# 안쪽의 서로 다른 두 구조" 클래스가 후처리에서 재유입되는 우회다(시드 무작위 probe 실측:
# 4000 히스토그램 중 4건, 예: 가격거리 68.75 < 요구 75.0). 이 property 가 그 우회를 클래스째
# 잠근다: 구성 케이스 1개가 아니라 시드 무작위 히스토그램 전수에서 스냅 후 간격 > separation.


@pytest.mark.parametrize(
    ("range_fraction", "label"),
    (
        (0.05, "legacy-지배(H1급 창 — separation=5% of grid)"),
        (0.0085, "경계(15m급 창)"),
        (0.0037, "fee-지배(3m/5m급 창 — separation=65/240, 수정 전 위반율 최고 레짐)"),
    ),
)
def test_snapped_peaks_never_violate_the_separation_predicate(
    range_fraction, label
) -> None:
    # 시드 고정 무작위 property. RED 증거(수정 전 위반 재현)는 CPython 3.9.6 에서 확인 —
    # random 파생 메서드의 버전 간 시퀀스 안정성은 보장 목록 밖이므로(quant 렌즈 S3), 이
    # 테스트의 권위는 특정 trial 재현이 아니라 "전 레짬 스냅 후 간격 > separation" property 다.
    import random

    from auto_trade.structure.profile import _nodes, peak_separation_bins

    config = LevelConfig()
    rng = random.Random(20260728)
    checked = 0
    for _ in range(400):
        n = rng.choice([60, 120, 240])
        price_min = rng.choice([100.0, 30000.0])
        bin_size = price_min * range_fraction / n  # 창 range (LV-1 abstain 밖)
        histogram = [rng.random() ** 3 * 10 for _ in range(n)]
        for _ in range(rng.randint(2, 8)):
            histogram[rng.randrange(n)] += rng.uniform(50, 200)
        separation = peak_separation_bins(n, price_min, bin_size, config)
        hvn, _ = _nodes(histogram, price_min, bin_size, config)
        if len(hvn) < 2:
            continue
        checked += 1
        indexes = sorted(
            round((node.price - price_min) / bin_size - 0.5) for node in hvn
        )
        gaps = [b - a for a, b in zip(indexes, indexes[1:])]
        assert min(gaps) > separation, (
            f"[{label}] 스냅이 병합 술어를 우회했습니다: gaps={gaps} "
            f"separation={separation} (n={n}, price_min={price_min})"
        )
    assert checked >= 100, f"[{label}] 다봉 표본 부족: {checked}"
