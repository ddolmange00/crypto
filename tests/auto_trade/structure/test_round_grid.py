"""ROUND 계보 — 라운드 넘버 그리드가 레벨북의 **별도 파티션**이 된다 (S3, 2026-08-03).

왜: 딜러 오더북 실증(Osler 2000/2003 — 지정가는 00 에, 스톱은 00 바로 너머에 군집)과 BTC 실증
(Urquhart 2017 — 종가의 10% 이상이 00 마감)이 라운드 좌표를 좌표 후보로 다룰 근거다. 그러나 설계
확정(01_flow_V3/02_levels/CODEX_DESIGN.md §50)은 이 계보를 **query-time context only** 로 못박는다:
persistent major 승격 금지, D02-06 candidate/merge 입력 금지.

이 파일이 잠그는 계약 7개:
  ① 그리드 단위 = 마크의 십진 척도 (unit = 10^k, mark/unit ∈ [10, 100)) — 심볼별 파라미터 0
  ② tier — unit×10 배수는 tier 2 (뒷자리 0 이 많을수록 군집이 강하다는 실증의 형태)
  ③ 관측 도메인 경계 포함, 도메인 밖·척도 창 밖 미발행
  ④ 결정론 — 같은 입력은 byte-identical 좌표 (복기 안전)
  ⑤ 입력 계약 — 비유한/비양수 마크·도메인 거부 (fail-closed)
  ⑥ 책 파티션 — supports/resistances/nodes 불진입, 구조 abstain 과 독립
  ⑦ query 헬퍼 경계 (소비자는 후속 근거 뒤 opt-in)
"""

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.structure.book import build_level_book
from auto_trade.structure.config import LevelConfig
from auto_trade.structure.models import LevelBook, LevelBookQuality
from auto_trade.structure.query import round_levels_between
from auto_trade.structure.round_grid import RoundLevelFact, build_round_levels
from auto_trade.market_data.health import DataHealth, DataHealthState
from auto_trade.market_data.models import (
    CandleBar,
    MarketConditionSet,
    MarketRegime,
    SymbolSnapshot,
    Timeframe,
)
from auto_trade.market_data.quality import FieldMeta, FieldQuality, Observed

START = datetime(2026, 7, 13, tzinfo=timezone.utc)
CONFIG = LevelConfig(profile_bins=120)


def _candle(index, low, high, volume=100.0):
    open_time = START + timedelta(hours=index)
    mid = (low + high) / 2
    return CandleBar(
        open_time=open_time,
        close_time=open_time + timedelta(hours=1),
        open=mid,
        high=high,
        low=low,
        close=mid,
        volume=volume,
    )


def _snapshot(candles, *, mark, frame_id="frame-round"):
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
        candles={Timeframe.H1: tuple(candles)},
        data_health=DataHealth(DataHealthState.HEALTHY),
        market_conditions=MarketConditionSet(
            primary_regime=MarketRegime.UNKNOWN,
            overlays=frozenset(),
            evidence=(),
            entered_at=watermark,
            revision=0,
        ),
    )


def _structural_snapshot():
    """VPVR/SWING 이 실제로 발행되는 윈도 (마크 105 · 관측 도메인 99.5~110.5)."""
    candles = []
    candles.extend(_candle(i, 99.5, 100.5, 500.0) for i in range(20))
    candles.extend(_candle(i, 104.5, 105.5, 20.0) for i in range(20, 30))
    candles.extend(_candle(i, 109.5, 110.5, 400.0) for i in range(30, 50))
    return _snapshot(candles, mark=105.0)


def _abstained_snapshot():
    """윈도 폭(0.02)이 왕복 수수료 거리보다 좁은 = 구조 판정 불가(LV-1) 윈도."""
    candles = [_candle(i, 99.99, 100.01) for i in range(20)]
    return _snapshot(candles, mark=100.05, frame_id="frame-round-abstain")


# ── ① 그리드 단위 = 마크의 십진 척도 ───────────────────────────────────────────────


@pytest.mark.parametrize(
    "mark, unit",
    [
        (63_000.0, 1_000.0),  # BTC 규모
        (1_800.0, 100.0),     # ETH 규모
        (105.0, 10.0),        # decade 바닥 근처
        (100.0, 10.0),        # decade 경계 자체
        (0.36, 0.01),         # 1 미만 알트 규모
    ],
)
def test_grid_unit_is_the_marks_decimal_scale(mark, unit) -> None:
    facts = build_round_levels(mark, mark * 0.8, mark * 1.2)

    assert facts, "±20% 도메인이면 척도 창 안에 좌표가 최소 하나 있다"
    assert {fact.unit for fact in facts} == {unit}
    for fact in facts:
        multiple = fact.price / fact.unit
        assert multiple == pytest.approx(round(multiple)), "좌표는 unit 의 정수배다"


def test_btc_scale_publishes_thousand_coordinates_and_ten_thousand_is_tier_two() -> None:
    facts = build_round_levels(63_000.0, 59_500.0, 61_200.0)

    assert [fact.price for fact in facts] == [60_000.0, 61_000.0]
    assert [fact.tier for fact in facts] == [2, 1]
    assert {fact.unit for fact in facts} == {1_000.0}


# ── ② tier 판정 ────────────────────────────────────────────────────────────────────


def test_tier_two_is_exactly_the_unit_times_ten_multiples() -> None:
    facts = build_round_levels(1_800.0, 1_000.0, 2_100.0)

    tier_two = [fact.price for fact in facts if fact.tier == 2]
    tier_one = [fact.price for fact in facts if fact.tier == 1]
    assert tier_two == [1_000.0, 2_000.0]
    assert 1_800.0 in tier_one and 1_900.0 in tier_one
    assert all(fact.tier in (1, 2) for fact in facts)


# ── ③ 도메인·척도 창 경계 ──────────────────────────────────────────────────────────


def test_observed_domain_bounds_are_inclusive_and_nothing_outside_is_published() -> None:
    inclusive = build_round_levels(1_800.0, 1_700.0, 1_900.0)
    exclusive = build_round_levels(1_800.0, 1_700.01, 1_899.99)

    assert [fact.price for fact in inclusive] == [1_700.0, 1_800.0, 1_900.0]
    assert [fact.price for fact in exclusive] == [1_800.0]


def test_coordinates_below_the_marks_decade_belong_to_another_scale_class() -> None:
    # 105 의 척도 창은 [100, 1000]. 90 은 그 아래이며 그 지점의 국소 척도는 unit=1 이다 —
    # 마크의 recipe 가 주장하지 않는 좌표이므로 발행하지 않는다.
    facts = build_round_levels(105.0, 50.0, 130.0)

    assert [fact.price for fact in facts] == [100.0, 110.0, 120.0, 130.0]


def test_decade_boundary_is_published_and_the_next_scale_class_is_not() -> None:
    facts = build_round_levels(95_000.0, 99_000.0, 101_000.0)

    assert [(fact.price, fact.tier) for fact in facts] == [(99_000.0, 1), (100_000.0, 2)]


def test_domain_outside_the_marks_decade_publishes_nothing() -> None:
    assert build_round_levels(105.0, 10.0, 99.0) == ()


# ── ④ 결정론 (복기 안전) ───────────────────────────────────────────────────────────


def test_same_input_yields_byte_identical_coordinates() -> None:
    args = (63_000.0, 61_000.0, 65_500.0)

    assert build_round_levels(*args) == build_round_levels(*args)
    assert [repr(fact.price) for fact in build_round_levels(*args)] == [
        repr(fact.price) for fact in build_round_levels(*args)
    ]


def test_sub_unit_scale_coordinates_are_exact_decimals() -> None:
    """0.35 는 0.35 여야 한다 — ``35 * 0.01`` 은 0.35000000000000003 이다(부동소수 표류)."""
    facts = build_round_levels(0.36, 0.34, 0.36)

    assert [repr(fact.price) for fact in facts] == ["0.34", "0.35", "0.36"]
    assert [repr(fact.unit) for fact in facts] == ["0.01"] * 3


# ── ⑤ 입력 계약 (fail-closed) ──────────────────────────────────────────────────────


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf"), 0.0, -1.0])
def test_invalid_mark_price_is_rejected(bad) -> None:
    with pytest.raises(ValueError, match="mark_price"):
        build_round_levels(bad, 100.0, 200.0)


@pytest.mark.parametrize(
    "lo, hi",
    [
        (0.0, 100.0),
        (-1.0, 100.0),
        (200.0, 100.0),
        (float("nan"), 100.0),
        (100.0, float("inf")),
    ],
)
def test_invalid_observed_domain_is_rejected(lo, hi) -> None:
    with pytest.raises(ValueError, match="domain"):
        build_round_levels(1_800.0, lo, hi)


def test_round_level_fact_rejects_impossible_content() -> None:
    assert RoundLevelFact(price=100.0, unit=10.0, tier=2).tier == 2
    for kwargs in (
        {"price": 0.0, "unit": 10.0, "tier": 1},
        {"price": float("nan"), "unit": 10.0, "tier": 1},
        {"price": 100.0, "unit": 0.0, "tier": 1},
        {"price": 100.0, "unit": float("inf"), "tier": 1},
        {"price": 100.0, "unit": 10.0, "tier": 0},
        {"price": 100.0, "unit": 10.0, "tier": 3},
        {"price": 100.0, "unit": 10.0, "tier": True},
    ):
        with pytest.raises(ValueError):
            RoundLevelFact(**kwargs)


# ── ⑥ 책 파티션 — 구조 표면 불진입 ────────────────────────────────────────────────


def test_book_publishes_the_round_partition_without_touching_structural_surfaces() -> None:
    from tests.auto_trade.structure.test_architecture import BOOK_NODE_KINDS, BOOK_SR_KINDS

    book = build_level_book(_structural_snapshot(), CONFIG)

    assert book.quality is LevelBookQuality.VALID
    assert [fact.price for fact in book.round_levels] == [100.0, 110.0]
    assert all(isinstance(fact, RoundLevelFact) for fact in book.round_levels)
    # 무기 10종·materializer 가 무결정으로 읽는 S/R 표면은 이 계보를 모른다 (CODEX_DESIGN §50).
    assert book.supports and book.resistances and book.nodes
    sr_kinds = {level.kind.name for level in book.supports + book.resistances}
    node_kinds = {level.kind.name for level in book.nodes}
    assert sr_kinds <= BOOK_SR_KINDS and node_kinds <= BOOK_NODE_KINDS
    assert not {round(fact.price, 9) for fact in book.round_levels} & {
        round(level.mid, 9) for level in book.supports + book.resistances + book.nodes
    }


def test_round_grid_survives_a_structurally_abstained_window() -> None:
    """구조 abstain(LV-1)은 산술 좌표를 침묵시키지 않는다 — 두 판정은 다른 질문이다."""
    book = build_level_book(_abstained_snapshot(), CONFIG)

    assert book.structure_abstained_timeframes == (Timeframe.H1.value,)
    assert not book.supports and not book.resistances and not book.nodes
    assert [(fact.price, fact.tier) for fact in book.round_levels] == [(100.0, 2)]


def test_unusable_book_carries_no_round_coordinates() -> None:
    snapshot = _structural_snapshot()
    unusable = SymbolSnapshot(
        frame_id=snapshot.frame_id,
        symbol=snapshot.symbol,
        captured_at=snapshot.captured_at,
        coherent_watermark=snapshot.coherent_watermark,
        fields=snapshot.fields,
        candles=snapshot.candles,
        data_health=DataHealth(DataHealthState.UNUSABLE),
        market_conditions=snapshot.market_conditions,
    )

    book = build_level_book(unusable, CONFIG)

    assert book.quality is LevelBookQuality.UNUSABLE
    assert book.round_levels == ()


def test_level_book_rejects_unordered_duplicate_or_foreign_round_entries() -> None:
    book = build_level_book(_structural_snapshot(), CONFIG)
    base = dict(
        symbol=book.symbol,
        frame_id=book.frame_id,
        as_of=book.as_of,
        watermark=book.watermark,
        config_fingerprint=book.config_fingerprint,
        supports=(),
        resistances=(),
        nodes=(),
        quality=book.quality,
    )
    low = RoundLevelFact(price=100.0, unit=10.0, tier=2)
    high = RoundLevelFact(price=110.0, unit=10.0, tier=1)

    assert LevelBook(**base, round_levels=(low, high)).round_levels == (low, high)
    with pytest.raises(ValueError, match="ascending"):
        LevelBook(**base, round_levels=(high, low))
    with pytest.raises(ValueError, match="duplicate"):
        LevelBook(**base, round_levels=(low, low))
    with pytest.raises(ValueError, match="RoundLevelFact"):
        LevelBook(**base, round_levels=(100.0,))


# ── ⑦ query 헬퍼 ───────────────────────────────────────────────────────────────────


def test_round_levels_between_is_inclusive_order_agnostic_and_empty_safe() -> None:
    book = build_level_book(_structural_snapshot(), CONFIG)

    assert [fact.price for fact in round_levels_between(book, 100.0, 110.0)] == [100.0, 110.0]
    assert [fact.price for fact in round_levels_between(book, 110.0, 100.0)] == [100.0, 110.0]
    assert [fact.price for fact in round_levels_between(book, 100.5, 115.0)] == [110.0]
    assert round_levels_between(book, 101.0, 109.0) == ()
