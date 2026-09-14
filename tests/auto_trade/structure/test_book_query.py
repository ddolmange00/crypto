from dataclasses import replace
from datetime import datetime, timedelta, timezone

from auto_trade.structure.book import LEVEL_BOOK_STRUCTURAL_WINDOW_BARS, build_level_book
from auto_trade.structure.config import LevelConfig
from auto_trade.structure.models import LevelBookQuality, LevelKind, LevelRole
from auto_trade.structure.query import (
    invalidation_candidates,
    levels_between,
    nearest_resistance,
    nearest_support,
)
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


def _candle(index, low, high, volume):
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


def _snapshot(health=DataHealthState.HEALTHY):
    candles = []
    candles.extend(_candle(i, 99.5, 100.5, 500.0) for i in range(20))
    candles.extend(_candle(i, 104.5, 105.5, 20.0) for i in range(20, 30))
    candles.extend(_candle(i, 109.5, 110.5, 400.0) for i in range(30, 50))
    watermark = candles[-1].close_time
    mark = Observed(
        value=105.0,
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
        frame_id="frame-book-1",
        symbol="BTCUSDT",
        captured_at=watermark,
        coherent_watermark=watermark,
        fields={"mark": mark},
        candles={Timeframe.H1: tuple(candles)},
        data_health=DataHealth(health),
        market_conditions=MarketConditionSet(
            primary_regime=MarketRegime.UNKNOWN,
            overlays=frozenset(),
            evidence=(),
            entered_at=watermark,
            revision=0,
        ),
    )


def test_build_level_book_partitions_hvn_and_lvn_without_direction_decision():
    book = build_level_book(_snapshot(), LevelConfig(profile_bins=120))

    assert book.frame_id == "frame-book-1"
    assert book.quality is LevelBookQuality.VALID
    assert len(book.supports) == 1
    assert len(book.resistances) == 1
    assert book.supports[0].kind is LevelKind.VPVR_HVN
    assert book.supports[0].role is LevelRole.SUPPORT
    assert book.resistances[0].role is LevelRole.RESISTANCE
    assert any(level.kind is LevelKind.VPVR_POC for level in book.nodes)
    assert any(level.kind is LevelKind.VPVR_LVN for level in book.nodes)
    assert book.naked_pocs
    assert all(fact.session_policy == "UTC_DAILY" for fact in book.naked_pocs)
    assert len({fact.profile_id for fact in book.naked_pocs}) == len(book.naked_pocs)


def test_queries_only_filter_existing_book_levels():
    book = build_level_book(_snapshot(), LevelConfig(profile_bins=120))

    support = nearest_support(book, 105.0)
    resistance = nearest_resistance(book, 105.0)
    assert 99.0 < support.mid < 101.0
    assert 109.0 < resistance.mid < 111.0
    between = levels_between(book, 99.0, 111.0, include_nodes=True)
    assert {level.id for level in between}.issubset(
        {level.id for level in book.supports + book.resistances + book.nodes}
    )
    assert tuple(level.mid for level in between) == tuple(
        sorted(level.mid for level in between)
    )


def test_nearest_queries_kinds_filter_selects_nearest_major():
    book = build_level_book(_snapshot(), LevelConfig(profile_bins=120))
    # Unfiltered (default None) is unchanged; the kinds filter keeps only majors.
    unfiltered = nearest_support(book, 105.0)
    majors = frozenset({LevelKind.VPVR_HVN, LevelKind.VPVR_POC})
    filtered = nearest_support(book, 105.0, kinds=majors)
    assert unfiltered is not None
    assert filtered is not None and filtered.kind in majors
    # A kinds set that matches nothing yields None (fail closed, no fallback).
    assert nearest_support(book, 105.0, kinds=frozenset({LevelKind.AVWAP})) is None
    assert nearest_resistance(book, 105.0, kinds=frozenset({LevelKind.AVWAP})) is None
    # Default remains byte-unchanged (hidden kwarg, hosts prior behaviour).
    assert nearest_resistance(book, 105.0, kinds=None) == nearest_resistance(book, 105.0)


def test_degraded_observation_cannot_produce_valid_book():
    book = build_level_book(
        _snapshot(DataHealthState.DEGRADED), LevelConfig(profile_bins=120)
    )
    assert book.quality is LevelBookQuality.DEGRADED


def test_invalidation_candidates_are_side_correct_existing_structures():
    book = build_level_book(_snapshot(), LevelConfig(profile_bins=120))
    long_candidates = invalidation_candidates(book, "long", (104.5, 105.5))
    short_candidates = invalidation_candidates(book, "short", (104.5, 105.5))

    assert long_candidates and all(level.hi < 104.5 for level in long_candidates)
    assert short_candidates and all(level.lo > 105.5 for level in short_candidates)
    assert tuple(level.mid for level in long_candidates) == tuple(
        sorted((level.mid for level in long_candidates), reverse=True)
    )
    assert tuple(level.mid for level in short_candidates) == tuple(
        sorted(level.mid for level in short_candidates)
    )


def test_missing_mark_returns_explicit_unusable_empty_book():
    snapshot = _snapshot()
    missing_mark = Observed(
        value=None,
        meta=FieldMeta(
            source="binance_futures_public",
            event_time=snapshot.coherent_watermark,
            received_time=snapshot.captured_at,
            received_monotonic=1.0,
            sequence=None,
            quality=FieldQuality.MISSING,
        ),
    )
    snapshot = SymbolSnapshot(
        frame_id=snapshot.frame_id,
        symbol=snapshot.symbol,
        captured_at=snapshot.captured_at,
        coherent_watermark=snapshot.coherent_watermark,
        fields={"mark": missing_mark},
        candles=snapshot.candles,
        data_health=DataHealth(DataHealthState.UNUSABLE, missing_fields=("mark",)),
        market_conditions=snapshot.market_conditions,
    )
    book = build_level_book(snapshot, LevelConfig(profile_bins=120))
    assert book.quality is LevelBookQuality.UNUSABLE
    assert not book.supports and not book.resistances and not book.nodes
    assert "mark" in book.errors[0]


def test_level_book_geometry_ignores_indicator_only_history_prefix() -> None:
    base = _snapshot()
    candle_start = base.coherent_watermark - timedelta(minutes=3 * 146)
    candles = tuple(
        CandleBar(
            open_time=candle_start + timedelta(minutes=3 * index),
            close_time=candle_start + timedelta(minutes=3 * (index + 1)),
            open=100.0 + index * 0.05,
            high=101.0 + index * 0.05,
            low=99.0 + index * 0.05,
            close=100.2 + index * 0.05,
            volume=10.0 + (index % 7) * 3.0,
        )
        for index in range(146)
    )
    extended = replace(
        base,
        candles={Timeframe.M3: candles},
    )
    # 구조 접미사는 이제 정책(``horizons.STRUCTURE`` M)에서 파생되므로 리터럴을 적지 않는다 —
    # 정책이 움직이면 이 테스트가 함께 움직여야 성질(접두 이력은 기하를 바꾸지 않는다)이 유지된다.
    suffix = LEVEL_BOOK_STRUCTURAL_WINDOW_BARS[Timeframe.M3]
    assert suffix < len(candles)
    suffix_only = replace(extended, candles={Timeframe.M3: candles[-suffix:]})

    wide = build_level_book(extended, LevelConfig(profile_bins=120))
    narrow = build_level_book(suffix_only, LevelConfig(profile_bins=120))

    assert wide.supports == narrow.supports
    assert wide.resistances == narrow.resistances
    assert wide.nodes == narrow.nodes
    assert wide.round_levels == narrow.round_levels


# ==================== S6 — positional-role contract (F1 lock) ====================


def test_built_book_emits_only_declared_kinds_per_role_surface():
    # TP 앵커 kind 계약의 런타임 층 (선언 SSOT = test_architecture.BOOK_SR_KINDS): kind 를 안
    # 거르는 무기 10종의 TP 후보 표면(supports/resistances)에 새 kind 가 실리면 여기가 깨진다 —
    # book.py 소스 잠금이 못 잡는 "완성 Level 통째 반환" 생산자까지 실물로 잡는 두 번째 층.
    from tests.auto_trade.structure.test_architecture import BOOK_NODE_KINDS, BOOK_SR_KINDS

    book = build_level_book(_snapshot(), LevelConfig())
    assert book.quality is not LevelBookQuality.UNUSABLE
    assert book.supports and book.resistances and book.nodes
    sr_kinds = {level.kind.name for level in book.supports + book.resistances}
    node_kinds = {level.kind.name for level in book.nodes}
    assert sr_kinds <= BOOK_SR_KINDS, f"S/R 표면에 미선언 kind: {sr_kinds - BOOK_SR_KINDS}"
    assert node_kinds <= BOOK_NODE_KINDS, f"nodes 에 미선언 kind: {node_kinds - BOOK_NODE_KINDS}"


def test_s6_builder_assigns_roles_positionally_against_the_build_mark():
    # 3렌즈 F1 lock: the PRODUCER's role is positional — every resistance sits at/above the build
    # mark and every support below it. This is the invariant that made a "broken resistance below
    # the mark" role-flip query a production no-op (the reclaimed level is ALREADY a support), and
    # it is why the S6 retest band reads nearest_support/resistance instead. If role assignment
    # ever becomes structural (non-positional), this lock fires and the S6 consumers must be
    # re-judged.
    book = build_level_book(_snapshot(), LevelConfig())
    assert book.quality is not LevelBookQuality.UNUSABLE
    mark = 105.0  # the fixture snapshot's mark field (see _snapshot)
    assert book.supports and book.resistances
    assert all(level.mid < mark for level in book.supports)
    assert all(level.mid >= mark for level in book.resistances)
