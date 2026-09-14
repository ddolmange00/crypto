"""SWING 계보 — 확정 피벗 수평선이 레벨북의 1급 시민이 된다 (DC-3, 2026-07-26).

왜: 레벨북은 VPVR 단일 계보였다 — 구조 판정 전체가 "거래량이 어디에 쌓였나" 하나에 의존했고,
"여러 번 되돌려진 수평선"은 책에 없었다(``LevelKind.SWING``·``touch_count/age_bars/prominence_atr``
슬롯과 무-룩어헤드 피벗 함수는 이미 있었고 **생산자만** 없었다).

이 파일이 잠그는 계약 5개:
  ① 같은 가격대 피벗 3회 -> ``touch_count = 3`` SWING 레벨 하나 (터치 1회는 선이 아니다)
  ② 왕복 수수료보다 촘촘한 피벗 병합 (분리 술어 = C5' SSOT 재사용, 신설 임계 0)
  ③ VPVR 과 공존 + 기존 소비자의 kind 필터가 두 계보를 자연히 분리
  ④ abstain 윈도(sub-fee)에서는 SWING 도 미발행 (계보별로 갈리지 않는다)
  ⑤ 구조 TF 하한 — H1 미만 윈도는 수평선을 발행하지 않고, 발행된 것은 major 필터를 통과한다
"""

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.structure.book import build_level_book
from auto_trade.structure.config import LevelConfig
from auto_trade.structure.models import LevelBookQuality, LevelKind, LevelRole
from auto_trade.structure.profile import structure_separation_distance
from auto_trade.structure.query import (
    STRUCTURAL_MIN_TIMEFRAME,
    nearest_resistance,
    nearest_support,
)
from auto_trade.structure.swing import build_swing_levels
from auto_trade.market_data.health import DataHealth, DataHealthState
from auto_trade.market_data.horizons import PIVOT_K
from auto_trade.market_data.models import (
    CandleBar,
    MarketConditionSet,
    MarketRegime,
    SymbolSnapshot,
    Timeframe,
)
from auto_trade.market_data.quality import FieldMeta, FieldQuality, Observed

START = datetime(2026, 7, 15, tzinfo=timezone.utc)
BASE = 118_000.0
CONFIG = LevelConfig()


def _candle(index, low, high, *, volume=100.0, minutes=60):
    open_time = START + timedelta(minutes=index * minutes)
    mid = (low + high) / 2
    return CandleBar(
        open_time=open_time,
        close_time=open_time + timedelta(minutes=minutes),
        open=mid,
        high=high,
        low=low,
        close=mid,
        volume=volume,
    )


def _tent(index, *, peak_high=None, trough_low=None, minutes=60, volume=100.0):
    """봉 하나: 고점 피벗(``peak_high``)이나 저점 피벗(``trough_low``)을 만들 좌표를 명시한다."""
    if peak_high is not None:
        return _candle(index, peak_high - 40.0, peak_high, minutes=minutes, volume=volume)
    return _candle(index, trough_low, trough_low + 40.0, minutes=minutes, volume=volume)


#: ``minimum_candles``(10) 와 ``swing_atr_period + 1``(15) 을 모두 넘겨 ATR 증거까지 살아 있게 하는
#: 최소 윈도 길이. 3-터치 픽스처가 정확히 이 길이라, 그 테스트의 ``age_bars`` 는 패딩에 흔들리지 않는다.
_MIN_WINDOW_BARS = 17


#: 이 파일의 픽스처는 전부 1h 시리즈이므로 확정 반폭도 그 TF 의 **정책** k 를 쓴다
#: (``horizons.PIVOT_K[H1]`` = 4, R3 §3). 리터럴 2·3 을 적어 두면 정책이 움직일 때 픽스처만
#: 구 규칙에 남아 "책은 피벗이 없다는데 테스트는 있다고 한다"가 된다.
_PIVOT_K = PIVOT_K[Timeframe.H1]


def _resistance_touch_series(touch_prices, *, filler_high=BASE - 400.0, minutes=60):
    """지정한 가격들을 **확정 고점 피벗**으로 만드는 시계열 (피벗 사이 filler >= 정책 k 봉).

    filler 봉은 피벗보다 확실히 낮은 고점을 갖고, 마지막에 filler 를 k 봉 이상 붙여 마지막 피벗까지
    확정시킨다(무-룩어헤드: 오른쪽 k 봉이 닫혀야 피벗이다). 짧으면 ``_MIN_WINDOW_BARS`` 까지
    filler 로 채운다(윈도 길이 하한·ATR 하한은 이 슬라이스의 검증 대상이 아니라 전제다).
    """
    candles = [_tent(0, peak_high=filler_high, minutes=minutes)]
    for price in touch_prices:
        for _ in range(_PIVOT_K):
            candles.append(_tent(len(candles), peak_high=filler_high, minutes=minutes))
        candles.append(_tent(len(candles), peak_high=price, minutes=minutes))
    for _ in range(_PIVOT_K):
        candles.append(_tent(len(candles), peak_high=filler_high, minutes=minutes))
    while len(candles) < _MIN_WINDOW_BARS:
        candles.append(_tent(len(candles), peak_high=filler_high, minutes=minutes))
    return tuple(candles)


def _snapshot(candles, *, timeframe=Timeframe.H1, mark=BASE - 1_000.0, frame_id="frame-swing"):
    watermark = candles[-1].close_time
    observed = Observed(
        value=mark,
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
        frame_id=frame_id,
        symbol="BTCUSDT",
        captured_at=watermark,
        coherent_watermark=watermark,
        fields={"mark": observed},
        candles={timeframe: candles},
        data_health=DataHealth(DataHealthState.HEALTHY),
        market_conditions=MarketConditionSet(
            primary_regime=MarketRegime.UNKNOWN,
            overlays=frozenset(),
            evidence=(),
            entered_at=watermark,
            revision=0,
        ),
    )


def _swing_levels(book):
    return tuple(
        level
        for level in book.supports + book.resistances
        if level.kind is LevelKind.SWING
    )


# ── ① 3회 터치 클러스터 -> touch_count = 3 ────────────────────────────────────────


def test_three_pivots_at_one_price_publish_one_level_with_touch_count_three() -> None:
    candles = _resistance_touch_series((BASE, BASE + 20.0, BASE + 10.0))

    facts = build_swing_levels(
        candles, timeframe="1h", watermark=candles[-1].close_time, config=CONFIG
    )

    assert len(facts) == 1, f"세 번의 터치는 하나의 수평선이다 (실제 {len(facts)}개)"
    level = facts[0]
    assert level.touch_count == 3
    assert level.price == pytest.approx((BASE + (BASE + 20.0) + (BASE + 10.0)) / 3)
    assert (level.low, level.high) == (BASE, BASE + 20.0)
    # age_bars = 최신 봉에서 마지막 터치까지. 마지막 터치 뒤 filler 4봉 -> 4.
    assert level.age_bars == 4
    # 확정 피벗은 오른쪽 k 봉을 요구하므로 age 는 절대 0 이 될 수 없다.
    assert level.age_bars >= CONFIG.swing_pivot_k
    assert level.prominence_atr is not None and level.prominence_atr > 0
    # 라플라스형 축소: 3회 -> 3/4. 표본 1건이 확신이 되지 않는다.
    assert level.base_strength == pytest.approx(0.75)


def test_identical_price_touches_survive_float_mean_drift() -> None:
    """회귀(2026-08-02): 동일가 n터치의 float 평균이 min 아래 1 ULP로 떨어질 수 있다.

    ``sum([118000.1] * 6) / 6 == 118000.09999999999 < 118000.1`` — 클램프 없이는
    ``low <= price <= high`` 검증이 raise 하고 그 심볼·그 틱의 프레임 전체가 frame_error 가 된다.
    틱 그리드에서 동일가 이중 고점은 흔한 시장 상태이지 호출자 버그가 아니다.
    """
    price = BASE + 0.1
    touch_count = next(
        count for count in range(2, 65) if sum([price] * count) / count < price
    )
    candles = _resistance_touch_series((price,) * touch_count)

    facts = build_swing_levels(
        candles, timeframe="1h", watermark=candles[-1].close_time, config=CONFIG
    )

    assert len(facts) == 1, "동일가 터치들은 raise 가 아니라 수평선 하나가 되어야 한다"
    level = facts[0]
    assert level.touch_count == touch_count
    assert (level.low, level.high) == (price, price)
    assert level.low <= level.price <= level.high


def test_identical_price_touches_survive_upward_float_mean_drift() -> None:
    """상승 팔 회귀: 드리프트는 max **위로도** 뜬다 (``sum([p] * 3) / 3 > p``).

    하강 케이스만 잠그면 클램프의 상단 팔(`min(..., high)`)을 지워도 스위트가 통과한다.
    """
    price = BASE + 0.1
    assert sum([price] * 3) / 3 > price, "픽스처 전제: 이 가격·터치 수가 상승 드리프트를 재현해야 한다"
    candles = _resistance_touch_series((price,) * 3)

    facts = build_swing_levels(
        candles, timeframe="1h", watermark=candles[-1].close_time, config=CONFIG
    )

    assert len(facts) == 1
    level = facts[0]
    assert level.touch_count == 3
    assert (level.low, level.high) == (price, price)
    assert level.low <= level.price <= level.high


def test_gross_mean_excursion_is_still_a_contract_error_not_a_silent_snap(monkeypatch) -> None:
    """클램프는 ULP 드리프트 전용이다 — 밴드 밖 큰 이탈(=로직 버그)은 여전히 raise 해야 한다.

    fault injection: 대표가 산출을 밴드에서 멀리 떨어진 값으로 바꿔치기하면 클램프가 조용히
    밴드로 snap 하지 않고 facts 계약 검증에 그대로 도달해야 한다.
    """
    from auto_trade.structure import swing as swing_module

    candles = _resistance_touch_series((BASE, BASE + 20.0, BASE + 10.0))
    # U12b: 피벗 사실은 확정봉 창 단위로 메모된다(``swing._swing_levels_cached``). 내부를
    # 바꿔치기하는 fault injection 은 그 메모를 먼저 비워야 실제 몸통에 닿는다 — 안 비우면
    # 이전 테스트가 남긴 **정상 결과**가 돌아와 이 검사가 조용히 무력해진다.
    swing_module._swing_levels_cached.cache_clear()
    monkeypatch.setattr(swing_module, "_cluster_price", lambda cluster: BASE + 5_000.0)

    with pytest.raises(ValueError, match="low <= price <= high"):
        build_swing_levels(
            candles, timeframe="1h", watermark=candles[-1].close_time, config=CONFIG
        )


def test_a_single_touch_is_a_swing_point_not_a_horizontal_line() -> None:
    """터치 1회 클러스터는 발행되지 않는다 — 두 점이 있어야 선이다(정의, 다이얼 아님).

    라이브 실측(2026-07-26 BTC/ETH H1 264봉): 단일 터치까지 발행하면 한 윈도에 30~40 레벨이 실려
    kind 를 안 거르는 무기 표면이 촘촘한 선으로 덮인다. 단일 피벗을 원하는 소비자는 이미 전용 레인
    (``manage/payoff._latest_swing_anchor``)을 갖고 있다.
    """
    lone = _resistance_touch_series((BASE,))
    paired = _resistance_touch_series((BASE, BASE + 20.0))

    assert (
        build_swing_levels(
            lone, timeframe="1h", watermark=lone[-1].close_time, config=CONFIG
        )
        == ()
    )
    published = build_swing_levels(
        paired, timeframe="1h", watermark=paired[-1].close_time, config=CONFIG
    )
    assert len(published) == 1 and published[0].touch_count == 2


def test_strength_rises_with_touches_and_never_saturates() -> None:
    def strength(touch_prices):
        candles = _resistance_touch_series(touch_prices)
        facts = build_swing_levels(
            candles, timeframe="1h", watermark=candles[-1].close_time, config=CONFIG
        )
        assert len(facts) == 1
        return facts[0].base_strength

    two = strength((BASE, BASE + 20.0))
    three = strength((BASE, BASE + 20.0, BASE + 10.0))
    assert two == pytest.approx(2 / 3)
    assert three == pytest.approx(0.75)
    assert two < three < 1.0


def test_unconfirmed_newest_pivot_is_not_published_no_lookahead() -> None:
    """오른쪽 k 봉이 아직 닫히지 않은 최신 피벗은 레벨이 아니다(무-룩어헤드 경계).

    같은 윈도에 filler 한 봉만 더 붙이면(= k 봉이 채워지면) 같은 피벗이 레벨로 발행된다 — 즉 막은
    것은 윈도 길이나 가격 좌표가 아니라 **확정 여부** 하나다.
    """
    filler = BASE - 400.0
    # 첫 피벗은 인덱스 >= k 여야 왼쪽 이웃 k 봉이 존재한다(그래서 head 가 3봉).
    head = [_tent(index, peak_high=filler) for index in range(3)]
    first = [_tent(3, peak_high=BASE)]
    middle = [_tent(4 + index, peak_high=filler) for index in range(6)]
    second = [_tent(10, peak_high=BASE + 20.0)]
    tail = [_tent(11 + index, peak_high=filler) for index in range(2)]

    unconfirmed = tuple(head + first + middle + second + tail[:1])  # 오른쪽 1봉 < k=2
    confirmed = tuple(head + first + middle + second + tail)  # 오른쪽 2봉 = k

    # 2번째 터치가 미확정이면 남는 것은 터치 1회 -> 선이 아니다.
    assert (
        build_swing_levels(
            unconfirmed,
            timeframe="1h",
            watermark=unconfirmed[-1].close_time,
            config=CONFIG,
        )
        == ()
    )
    published = build_swing_levels(
        confirmed, timeframe="1h", watermark=confirmed[-1].close_time, config=CONFIG
    )
    assert len(published) == 1 and published[0].touch_count == 2


# ── ② 수수료보다 촘촘한 피벗 병합 / 넘으면 분리 ─────────────────────────────────────


def test_pivots_closer_than_one_round_trip_merge_into_one_level() -> None:
    """분리 거리(왕복 수수료 × 중앙가) 안쪽 피벗 셋 -> 레벨 하나. 신설 임계 0개."""
    candles = _resistance_touch_series((BASE, BASE + 50.0, BASE + 25.0))
    separation = structure_separation_distance(
        min(bar.low for bar in candles), max(bar.high for bar in candles), CONFIG
    )
    assert 50.0 < separation, "픽스처 전제: 50 은 분리 거리 안쪽이어야 한다"

    facts = build_swing_levels(
        candles, timeframe="1h", watermark=candles[-1].close_time, config=CONFIG
    )

    assert len(facts) == 1 and facts[0].touch_count == 3


def test_pivots_farther_than_one_round_trip_stay_distinct_levels() -> None:
    """과차단 금지 회귀: 분리 거리 밖 피벗은 별개 수평선으로 남는다."""
    candles = _resistance_touch_series((BASE, BASE + 20.0, BASE + 600.0, BASE + 620.0))
    separation = structure_separation_distance(
        min(bar.low for bar in candles), max(bar.high for bar in candles), CONFIG
    )
    assert 600.0 > separation

    facts = build_swing_levels(
        candles, timeframe="1h", watermark=candles[-1].close_time, config=CONFIG
    )

    assert len(facts) == 2
    assert [level.touch_count for level in facts] == [2, 2]
    assert facts[1].price - facts[0].price > separation


def test_chain_of_near_threshold_touches_does_not_collapse_into_one_level() -> None:
    """사슬 저항: 각 간격이 분리 거리의 0.85 배인 피벗 사슬이 하나의 레벨로 붕괴하지 않는다.

    단일-연결이면 전부 이어붙어 "윈도 전체가 하나의 레벨"이 된다. 평균-연결 + 스팬 캡은 사슬을
    끊는다. 터치는 하나도 잃지 않는다.
    """
    probe = _resistance_touch_series((BASE, BASE + 20.0))
    separation = structure_separation_distance(
        min(bar.low for bar in probe), max(bar.high for bar in probe), CONFIG
    )
    step = separation * 0.85
    rungs = tuple(BASE + step * i for i in range(5))
    candles = _resistance_touch_series(rungs + rungs)

    facts = build_swing_levels(
        candles, timeframe="1h", watermark=candles[-1].close_time, config=CONFIG
    )

    assert len(facts) >= 2, "사슬이 하나의 레벨로 붕괴했다(단일-연결 회귀)"
    assert sum(level.touch_count for level in facts) == 10


def test_cluster_span_never_exceeds_one_round_trip() -> None:
    """grok S2 재현: 평균-연결만으로는 스팬이 분리 거리를 넘겼다(120 > 118) → 캡으로 차단.

    스팬은 곧 레벨의 밴드이고 그 절반이 ``uncertainty`` 다. 캡 없이는 수수료보다 두꺼운 지대가
    하나의 "레벨"로 발행돼 터치 판정·스톱·정밀도 점수가 함께 헐거워진다.
    """
    probe = _resistance_touch_series((BASE, BASE + 20.0))
    separation = structure_separation_distance(
        min(bar.low for bar in probe), max(bar.high for bar in probe), CONFIG
    )
    # 대표가 간격은 분리 거리 안쪽이지만 셋을 다 합치면 스팬이 분리 거리를 넘는 좌표. 각 계단을
    # 2회 터치로 두어(선의 정의) 캡의 효과가 "발행 여부"가 아니라 "밴드 폭"으로 드러나게 한다.
    half = separation * 0.51
    rungs = (BASE, BASE + half, BASE + 2 * half)
    candles = _resistance_touch_series(rungs + rungs)
    separation = structure_separation_distance(
        min(bar.low for bar in candles), max(bar.high for bar in candles), CONFIG
    )
    assert 2 * half > separation, "픽스처 전제: 셋의 합집합이 분리 거리를 넘어야 캡을 시험한다"

    facts = build_swing_levels(
        candles, timeframe="1h", watermark=candles[-1].close_time, config=CONFIG
    )

    assert len(facts) >= 2, "스팬 캡이 없으면 폭 > 수수료 짜리 단일 레벨이 된다"
    for level in facts:
        span = level.high - level.low
        assert span <= separation, f"밴드 폭 {span:.2f} > 분리 거리 {separation:.2f}"
    assert max(level.high for level in facts) - min(
        level.low for level in facts
    ) > separation, "전체를 덮는 지대가 한 레벨로 병합되지 않았음을 확인"


def test_two_thin_levels_can_never_sit_inside_one_round_trip() -> None:
    """정정된 불변식 ⓑ: 얇은 레벨 둘이 수수료 안쪽에 함께 실릴 수는 없다.

    (초판은 "인접 mid 간격 > 분리거리"를 무조건 주장했는데, 스팬 캡 도입 후 그것은 참이 아니다 —
    두꺼운 레벨과 얇은 레벨은 간격이 안쪽일 수 있다. 실제로 참인 것만 잠근다: 인접 쌍은 *간격 >
    분리거리* 이거나 *합집합 폭 > 분리거리* 이며, 따라서 둘 다 얇으면 반드시 병합됐다.)
    """
    probe = _resistance_touch_series((BASE, BASE + 20.0))
    separation = structure_separation_distance(
        min(bar.low for bar in probe), max(bar.high for bar in probe), CONFIG
    )
    step = separation * 0.51
    rungs = tuple(BASE + step * index for index in range(6))
    candles = _resistance_touch_series(rungs + rungs)
    separation = structure_separation_distance(
        min(bar.low for bar in candles), max(bar.high for bar in candles), CONFIG
    )

    facts = build_swing_levels(
        candles, timeframe="1h", watermark=candles[-1].close_time, config=CONFIG
    )

    assert len(facts) >= 2
    for lower, upper in zip(facts, facts[1:]):
        gap = upper.price - lower.price
        union = upper.high - lower.low
        assert gap > separation or union > separation, (
            f"간격 {gap:.2f} · 합집합 {union:.2f} 가 모두 분리 거리 {separation:.2f} 안쪽 — "
            "병합됐어야 한다"
        )
        if (lower.high - lower.low) == 0 and (upper.high - upper.low) == 0:
            assert gap > separation, "얇은 레벨 둘이 수수료 안쪽에 함께 실렸다"


def test_merge_distance_follows_the_fee_dial() -> None:
    """같은 봉에서 수수료만 올리면 두 수평선이 하나로 병합된다(술어가 수수료를 추종).

    ``dear`` 요율은 병합 거리(708)가 두 피벗 간격(600)은 넘지만 윈도 range(1,040)는 못 덮도록 고른
    값이다 — range 까지 덮으면 abstain 이 먼저 발동해 "병합" 대신 "판정 불가"를 시험하게 된다.
    """
    candles = _resistance_touch_series((BASE, BASE + 20.0, BASE + 600.0, BASE + 620.0))
    kwargs = dict(timeframe="1h", watermark=candles[-1].close_time)

    cheap = build_swing_levels(candles, config=LevelConfig(), **kwargs)
    dear = build_swing_levels(
        candles, config=LevelConfig(min_structure_separation_fraction=0.006), **kwargs
    )

    assert len(cheap) == 2 and [level.touch_count for level in cheap] == [2, 2]
    assert len(dear) == 1 and dear[0].touch_count == 4


# ── ③ VPVR 과 공존 + kind 필터 분리 ────────────────────────────────────────────────


def test_swing_and_vpvr_coexist_and_kind_filters_separate_them() -> None:
    candles = _resistance_touch_series((BASE, BASE + 20.0, BASE + 10.0))
    book = build_level_book(_snapshot(candles), CONFIG)

    assert book.quality is LevelBookQuality.VALID
    kinds = {level.kind for level in book.supports + book.resistances + book.nodes}
    assert LevelKind.SWING in kinds
    assert LevelKind.VPVR_HVN in kinds or LevelKind.VPVR_POC in kinds

    # 기존 위치-앵커 소비자의 major 집합(payoff/evidence/barrier_facts 와 동일)은 VPVR 전용이므로
    # SWING 을 자연히 배제한다 — 08 트레일·배리어 거동은 이 슬라이스에서 바뀌지 않는다.
    vpvr_majors = frozenset({LevelKind.VPVR_HVN, LevelKind.VPVR_POC})
    mark = book.supports[0].mid + 1.0 if book.supports else BASE
    major = nearest_support(book, mark, kinds=vpvr_majors)
    assert major is None or major.kind in vpvr_majors

    # 반대로 SWING 만 요청하면 SWING 만 나온다.
    swing_only = nearest_resistance(book, BASE - 5_000.0, kinds=frozenset({LevelKind.SWING}))
    assert swing_only is not None and swing_only.kind is LevelKind.SWING

    # 두 계보는 id/파티션이 겹치지 않는다.
    ids = [level.id for level in book.supports + book.resistances + book.nodes]
    assert len(ids) == len(set(ids))


def test_role_follows_the_mark_not_the_pivot_polarity() -> None:
    """마크 위 = RESISTANCE / 아래 = SUPPORT (VPVR 과 같은 규칙). 피벗이 고점이었는지와 무관."""
    candles = _resistance_touch_series((BASE, BASE + 20.0))

    above = _swing_levels(build_level_book(_snapshot(candles, mark=BASE - 1_000.0), CONFIG))
    below = _swing_levels(build_level_book(_snapshot(candles, mark=BASE + 1_000.0), CONFIG))

    assert above and all(level.role is LevelRole.RESISTANCE for level in above)
    assert below and all(level.role is LevelRole.SUPPORT for level in below)


def test_swing_level_carries_pivot_clock_provenance_within_the_watermark() -> None:
    candles = _resistance_touch_series((BASE, BASE + 20.0))
    snapshot = _snapshot(candles)

    levels = _swing_levels(build_level_book(snapshot, CONFIG))

    assert levels
    for level in levels:
        provenance = level.provenance[0]
        assert provenance.source == "swing_pivot_cluster"
        assert provenance.timeframe == Timeframe.H1.value
        # 피벗 자체의 시계: 터치 시점 <= 확정 시점 <= 프레임 watermark.
        assert provenance.observed_at <= provenance.confirmed_at <= snapshot.coherent_watermark
        assert provenance.observed_at < snapshot.coherent_watermark
        assert level.evidence.source_families == frozenset({"swing"})
        assert level.evidence.touch_count is not None
        assert level.uncertainty == pytest.approx((level.hi - level.lo) / 2)


# ── ④ abstain 윈도에서는 SWING 도 미발행 ────────────────────────────────────────────


def test_sub_fee_window_publishes_no_swing_level() -> None:
    """윈도 range 가 왕복 수수료 이하 -> 두 계보 모두 침묵(같은 술어)."""
    span = BASE * 0.0005  # 0.05% < 왕복 0.10%
    candles = _resistance_touch_series(
        (BASE, BASE + span * 0.2, BASE + span * 0.1), filler_high=BASE - span * 0.4
    )
    price_min = min(bar.low for bar in candles)
    price_max = max(bar.high for bar in candles)
    assert (price_max - price_min) <= structure_separation_distance(
        price_min, price_max, CONFIG
    ), "픽스처 전제: 이 윈도는 abstain 이어야 한다"

    facts = build_swing_levels(
        candles, timeframe="1h", watermark=candles[-1].close_time, config=CONFIG
    )

    assert facts == ()


def test_abstained_window_book_publishes_neither_lineage() -> None:
    base = 118_000.0
    span = base * 0.0005
    candles = tuple(
        _candle(index, base + span * 0.1, base + span * 0.9) for index in range(1, 11)
    )
    candles = (
        _candle(0, base, base + span * 0.5),
        *candles,
        _candle(11, base + span * 0.5, base + span),
    )
    book = build_level_book(_snapshot(candles, mark=base + span * 0.5), CONFIG)

    assert _swing_levels(book) == ()
    assert book.supports == () and book.resistances == () and book.nodes == ()
    assert book.structure_abstained_timeframes == (Timeframe.H1.value,)
    assert book.quality is LevelBookQuality.VALID


def test_window_shorter_than_minimum_candles_abstains() -> None:
    candles = _resistance_touch_series((BASE, BASE + 20.0))[: CONFIG.minimum_candles - 1]

    assert (
        build_swing_levels(
            candles, timeframe="1h", watermark=candles[-1].close_time, config=CONFIG
        )
        == ()
    )


def test_unclosed_candle_is_a_caller_contract_error_not_a_silent_abstain() -> None:
    candles = _resistance_touch_series((BASE, BASE + 20.0))
    with pytest.raises(ValueError, match="coherent watermark"):
        build_swing_levels(
            candles,
            timeframe="1h",
            watermark=candles[-1].close_time - timedelta(hours=1),
            config=CONFIG,
        )


# ── ⑤ 구조 TF 하한 ────────────────────────────────────────────────────────────────


def test_sub_structural_timeframe_publishes_no_swing_level() -> None:
    """H1 미만 윈도의 수평선은 발행되지 않는다 — kind 를 안 거르는 무기 표면으로 새는 것을 막는다."""
    touches = (BASE, BASE + 20.0, BASE + 600.0, BASE + 620.0)
    candles = _resistance_touch_series(touches, minutes=3)
    book = build_level_book(_snapshot(candles, timeframe=Timeframe.M3), CONFIG)

    assert _swing_levels(book) == ()
    # 같은 봉·같은 좌표를 H1 로 선언하면 발행된다 = 막은 것은 TF 지평이지 픽스처 결함이 아니다.
    hourly = _resistance_touch_series(touches, minutes=60)
    assert _swing_levels(build_level_book(_snapshot(hourly), CONFIG))


def test_published_swing_levels_pass_the_structural_timeframe_filter() -> None:
    """발행된 SWING 은 위치-앵커 소비자의 major TF 필터를 통과한다(H1 이상이므로)."""
    candles = _resistance_touch_series((BASE, BASE + 20.0))
    book = build_level_book(_snapshot(candles), CONFIG)

    filtered = nearest_resistance(
        book,
        BASE - 5_000.0,
        kinds=frozenset({LevelKind.SWING}),
        min_timeframe=STRUCTURAL_MIN_TIMEFRAME,
    )
    assert filtered is not None and filtered.kind is LevelKind.SWING


# ── 결정론 (복기 안전) ────────────────────────────────────────────────────────────


def test_same_window_yields_byte_identical_levels() -> None:
    candles = _resistance_touch_series((BASE, BASE + 20.0, BASE + 700.0, BASE + 710.0))
    kwargs = dict(timeframe="1h", watermark=candles[-1].close_time, config=CONFIG)

    assert build_swing_levels(candles, **kwargs) == build_swing_levels(candles, **kwargs)


def test_swing_pivot_k_and_atr_period_are_validated() -> None:
    for bad in (0, -1, True, 2.0):
        with pytest.raises(ValueError, match="swing_pivot_k"):
            LevelConfig(swing_pivot_k=bad)
    for bad in (1, 0, -3, True, 14.0):
        with pytest.raises(ValueError, match="swing_atr_period"):
            LevelConfig(swing_atr_period=bad)
