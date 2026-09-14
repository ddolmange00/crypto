"""구조 타임프레임 필터 계약 (2026-07-26).

``build_level_book`` 은 무기들이 요청한 **모든** 타임프레임으로 프로파일을 만든다
(levels/book.py:114). 그래서 3m HVN 과 4h HVN 이 같은 책에 같은 ``VPVR_HVN`` kind 로 들어앉는다.
kind 만 거르던 시절엔 3m 노드가 "가장 가까운 major 배리어"를 이겨버렸고, 실측(2026-07-26 라이브 북)
3m/5m 노드는 마크에서 0.05~0.10% — 스톱 로직이 이미 넘기를 거부하는 비용 노이즈 바닥(~0.303%,
왕복 0.10%/0.33 — 2026-07-26 실요율 반영 전엔 0.242% 로 읽혔다)
**안쪽**이었다. 이 파일은 "major = 구조"라는 뜻을 잠근다.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from auto_trade.structure.models import (
    Level,
    LevelBook,
    LevelBookQuality,
    LevelEvidence,
    LevelKind,
    LevelProvenance,
    LevelRole,
)
from auto_trade.structure.query import (
    STRUCTURAL_MIN_TIMEFRAME,
    _timeframe_ok,
    level_horizon_seconds,
    level_meets_min_timeframe,
    nearest_resistance,
    nearest_support,
)
from auto_trade.market_data.models import Timeframe

WM = datetime(2026, 7, 26, tzinfo=timezone.utc)


def _prov(timeframe: str) -> LevelProvenance:
    return LevelProvenance(
        source="vpvr",
        timeframe=timeframe,
        observed_at=WM,
        confirmed_at=WM,
        input_frame_id="frame-tf",
    )


def _level(role: LevelRole, mid: float, *timeframes: str) -> Level:
    return Level(
        id=f"lvl-{role.value}-{'+'.join(timeframes)}-{mid}",
        symbol="BTCUSDT",
        role=role,
        kind=LevelKind.VPVR_HVN,
        lo=mid - 1.0,
        mid=mid,
        hi=mid + 1.0,
        base_strength=0.8,
        uncertainty=0.1,
        evidence=LevelEvidence(),
        provenance=tuple(_prov(tf) for tf in timeframes),
    )


def _book(*, supports=(), resistances=()) -> LevelBook:
    return LevelBook(
        symbol="BTCUSDT",
        frame_id="frame-tf",
        as_of=WM,
        watermark=WM,
        config_fingerprint="fp",
        supports=tuple(supports),
        resistances=tuple(resistances),
        nodes=(),
        quality=LevelBookQuality.VALID,
    )


# ── 랭킹: 느린 provenance 가 이긴다 ───────────────────────────────────────


@pytest.mark.parametrize(
    "timeframes,expected",
    (
        (("3m",), 180),
        (("1h",), 3600),
        (("4h",), 14400),
        # 3m 과 4h 양쪽에서 확인된 노드는 3m 도 보는 4h 노드다 — 느린 쪽이 구조 무게다.
        (("3m", "4h"), 14400),
        (("4h", "3m"), 14400),
    ),
)
def test_horizon_is_the_slowest_provenance(timeframes, expected):
    assert level_horizon_seconds(_level(LevelRole.SUPPORT, 100.0, *timeframes)) == expected


def test_month_ranks_slower_than_week():
    week = level_horizon_seconds(_level(LevelRole.SUPPORT, 100.0, Timeframe.W1.value))
    month = level_horizon_seconds(_level(LevelRole.SUPPORT, 100.0, Timeframe.MO1.value))
    # MO1 은 캘린더 가변이라 timeframe_seconds 가 거부한다 — 랭킹에서 조용히 탈락하면 안 된다.
    assert month is not None and week is not None and month > week


def test_unparseable_timeframe_has_no_horizon():
    assert level_horizon_seconds(_level(LevelRole.SUPPORT, 100.0, "banana")) is None


# ── 필터: 구조 판정에서 마이크로 노드는 안 보인다 ────────────────────────


def test_micro_level_loses_to_structural_level_even_though_it_is_nearer():
    # 결함의 핵심 재현: 3m 노드(99.9)가 1h 노드(97)보다 가까워서 "가장 가까운 major"를 이겼었다.
    book = _book(
        supports=(
            _level(LevelRole.SUPPORT, 99.9, "3m"),
            _level(LevelRole.SUPPORT, 97.0, "1h"),
        )
    )
    assert nearest_support(book, 100.0).mid == pytest.approx(99.9)  # 필터 없음 = 옛 거동
    structural = nearest_support(book, 100.0, min_timeframe=STRUCTURAL_MIN_TIMEFRAME)
    assert structural.mid == pytest.approx(97.0)


def test_resistance_mirrors_the_support_rule():
    book = _book(
        resistances=(
            _level(LevelRole.RESISTANCE, 100.1, "5m"),
            _level(LevelRole.RESISTANCE, 103.0, "4h"),
        )
    )
    assert nearest_resistance(book, 100.0).mid == pytest.approx(100.1)
    structural = nearest_resistance(book, 100.0, min_timeframe=STRUCTURAL_MIN_TIMEFRAME)
    assert structural.mid == pytest.approx(103.0)


@pytest.mark.parametrize("timeframe", ("1m", "3m", "5m", "15m", "30m"))
def test_everything_below_the_floor_is_excluded(timeframe):
    book = _book(supports=(_level(LevelRole.SUPPORT, 99.0, timeframe),))
    assert nearest_support(book, 100.0, min_timeframe=STRUCTURAL_MIN_TIMEFRAME) is None


@pytest.mark.parametrize("timeframe", ("1h", "4h", "1d", "1w"))
def test_everything_at_or_above_the_floor_is_kept(timeframe):
    book = _book(supports=(_level(LevelRole.SUPPORT, 99.0, timeframe),))
    kept = nearest_support(book, 100.0, min_timeframe=STRUCTURAL_MIN_TIMEFRAME)
    assert kept is not None and kept.mid == pytest.approx(99.0)


def test_unrankable_level_is_excluded_not_admitted():
    # fail-closed: 랭크 못 하는 레벨을 구조로 인정하면 필터가 있으나 마나가 된다.
    book = _book(supports=(_level(LevelRole.SUPPORT, 99.0, "banana"),))
    assert nearest_support(book, 100.0, min_timeframe=STRUCTURAL_MIN_TIMEFRAME) is None
    assert nearest_support(book, 100.0) is not None  # 필터 없는 소비자에겐 여전히 보인다


def test_filter_is_opt_in_so_untouched_callers_keep_old_behaviour():
    # 마이크로 봉이 레벨을 **심판**하는 호출부(manage/barrier_facts) 등 min_timeframe 을 안 넘기는
    # 소비자는 거동이 바뀌면 안 된다. 어느 호출부가 어느 쪽인지는 test_architecture.py 가 잠근다.
    book = _book(supports=(_level(LevelRole.SUPPORT, 99.9, "3m"),))
    assert nearest_support(book, 100.0) is not None


# ── 술어 자체가 공개 표면 (2026-09-05) ───────────────────────────────────
#
# 04 도면(day/swing 무기)이 TP 후보를 거를 때 같은 술어를 쓴다. 무기가 "느린 provenance 면 구조"를
# 스스로 구현하면 ``nearest_support``/``nearest_resistance`` 와 뜻이 갈린다 — 이름 하나만 둔다.


def test_public_predicate_is_the_same_object_as_the_module_private_name():
    assert level_meets_min_timeframe is _timeframe_ok


@pytest.mark.parametrize(
    "timeframe,expected",
    (("3m", False), ("15m", False), ("1h", True), ("4h", True), ("banana", False)),
)
def test_public_predicate_matches_the_query_filter_verdict(timeframe, expected):
    level = _level(LevelRole.SUPPORT, 99.0, timeframe)
    assert level_meets_min_timeframe(level, STRUCTURAL_MIN_TIMEFRAME) is expected
    # 같은 판정이 쿼리 경로에서도 그대로 나온다(술어 하나, 소비자 둘).
    book = _book(supports=(level,))
    assert (
        nearest_support(book, 100.0, min_timeframe=STRUCTURAL_MIN_TIMEFRAME) is not None
    ) is expected


def test_public_predicate_without_a_floor_admits_everything():
    assert level_meets_min_timeframe(_level(LevelRole.SUPPORT, 99.0, "3m"), None) is True


def test_kind_and_timeframe_filters_compose():
    book = _book(
        supports=(
            Level(
                id="lvn-1h",
                symbol="BTCUSDT",
                role=LevelRole.SUPPORT,
                kind=LevelKind.SWING,  # major anchor kind 가 아님
                lo=98.0,
                mid=99.0,
                hi=99.5,
                base_strength=0.8,
                uncertainty=0.1,
                evidence=LevelEvidence(),
                provenance=(_prov("1h"),),
            ),
            _level(LevelRole.SUPPORT, 97.0, "1h"),
        )
    )
    hit = nearest_support(
        book,
        100.0,
        kinds=frozenset({LevelKind.VPVR_HVN}),
        min_timeframe=STRUCTURAL_MIN_TIMEFRAME,
    )
    assert hit.mid == pytest.approx(97.0)
