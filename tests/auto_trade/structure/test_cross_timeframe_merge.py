"""교차-TF 동종 병합 — 여러 창이 같은 가격에 발행한 같은 계보는 레벨 하나다 (2026-09-05).

왜: 실측(2026-09-05, 6심볼 라이브 북) 4h/1d SWING 선과 1h SWING 선이 같은 가격에 각각 실리고,
15m/1h/4h VPVR_HVN 노드도 같은 가격에 각각 실려 데스크 존 합류가 한 가격대당 중복 멤버 2~6개로
읽혔다. ``query.level_horizon_seconds`` 는 이미 "3m 과 4h 양쪽에서 확인된 노드는 4h 노드다"라고
계약해 두었지만 그것을 실현하는 **생산자가 없었다** — 이 파일이 그 생산자를 잠근다.

잠그는 계약 6개:
  ① 1h + 4h SWING 선 하나로 융합 (provenance 느린 TF 우선 · touch_count 는 합이 아니라 max)
  ② kind 는 절대 넘지 않는다 (같은 가격의 SWING 선과 HVN 노드는 둘 다 남는다)
  ③ 15m + 1h HVN 융합 후 그 레벨은 구조 TF 필터를 통과한다 (느린 provenance 가 지평을 준다)
  ④ 분리 거리 밖 · 합집합 스팬 초과는 병합하지 않는다 (과차단 금지 · 밴드 캡)
  ⑤ 도달성: 중복이 실재하는 다-TF 책에서 S/R 수가 실제로 줄고, 원본 레벨은 하나도 소실되지 않는다
  ⑥ 같은 입력 -> 같은 책 (복기 안전)
"""

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.structure.book import (
    _merge_same_kind_across_timeframes,
    _observed_domain,
    build_level_book,
)
from auto_trade.structure.config import LevelConfig
from auto_trade.structure.models import (
    Level,
    LevelBook,
    LevelBookQuality,
    LevelEvidence,
    LevelKind,
    LevelProvenance,
    LevelRole,
)
from auto_trade.structure.profile import structure_separation_distance
from auto_trade.structure.query import (
    STRUCTURAL_MIN_TIMEFRAME,
    level_horizon_seconds,
    nearest_resistance,
    timeframe_rank_seconds,
)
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

BASE = 118_000.0
CONFIG = LevelConfig()
#: 모든 창이 같은 순간에 끝난다 — 다-TF 스냅샷은 watermark 하나를 공유한다.
END = datetime(2026, 9, 5, 12, tzinfo=timezone.utc)
MARK = BASE - 1_000.0
_MINUTES = {Timeframe.M15: 15, Timeframe.H1: 60, Timeframe.H4: 240}
_FILLER_HIGH = BASE - 400.0
#: ``minimum_candles``(10)·``swing_atr_period + 1``(15) 을 모두 넘기는 최소 창 길이
#: (tests/auto_trade/structure/test_swing_levels.py 와 같은 전제).
_MIN_WINDOW_BARS = 17


def _bar_shape(high: float):
    """봉 하나의 가격 도형 ``(low, high, volume)`` — 고점 피벗 좌표만 지정한다."""
    return (high - 40.0, high, 100.0)


#: 스윙을 발행하는 TF(1h/4h) 중 **가장 큰 정책 k** — 같은 도형을 두 TF 로 구우므로 둘 다에서
#: 확정되려면 넉넉한 쪽에 맞춘다(``horizons.PIVOT_K``, R3 §3: 1h/4h = 4).
_PIVOT_K = max(PIVOT_K[Timeframe.H1], PIVOT_K[Timeframe.H4])


def _touch_shape(touch_prices):
    """지정 가격들을 **확정 고점 피벗**으로 만드는 가격 도형 (피벗 사이 filler >= 정책 k 봉).

    cadence 가 아니라 도형만 만든다: 같은 도형을 15m/1h/4h 로 구우면 세 창이 **같은 좌표**를
    발행하므로, 실측에서 본 "같은 가격의 중복 발행"을 결정론적으로 재현할 수 있다.
    """
    shape = [_bar_shape(_FILLER_HIGH)]
    for price in touch_prices:
        shape.extend(_bar_shape(_FILLER_HIGH) for _ in range(_PIVOT_K))
        shape.append(_bar_shape(price))
    shape.extend(_bar_shape(_FILLER_HIGH) for _ in range(_PIVOT_K))
    while len(shape) < _MIN_WINDOW_BARS:
        shape.append(_bar_shape(_FILLER_HIGH))
    return tuple(shape)


def _series(shape, *, minutes: int):
    span = timedelta(minutes=minutes)
    start = END - span * len(shape)
    bars = []
    for index, (low, high, volume) in enumerate(shape):
        open_time = start + span * index
        bars.append(
            CandleBar(
                open_time=open_time,
                close_time=open_time + span,
                open=(low + high) / 2,
                high=high,
                low=low,
                close=(low + high) / 2,
                volume=volume,
            )
        )
    return tuple(bars)


def _snapshot(shapes, *, mark: float = MARK, frame_id: str = "frame-xtf"):
    mark_field = Observed(
        value=mark,
        meta=FieldMeta(
            source="binance_futures_public",
            event_time=END,
            received_time=END,
            received_monotonic=1.0,
            sequence=None,
            quality=FieldQuality.VALID,
        ),
    )
    return SymbolSnapshot(
        frame_id=frame_id,
        symbol="BTCUSDT",
        captured_at=END,
        coherent_watermark=END,
        fields={"mark": mark_field},
        candles={
            timeframe: _series(shape, minutes=_MINUTES[timeframe])
            for timeframe, shape in shapes.items()
        },
        data_health=DataHealth(DataHealthState.HEALTHY),
        market_conditions=MarketConditionSet(
            primary_regime=MarketRegime.UNKNOWN,
            overlays=frozenset(),
            evidence=(),
            entered_at=END,
            revision=0,
        ),
    )


def _of_kind(book, kind):
    return tuple(
        level for level in book.supports + book.resistances if level.kind is kind
    )


def _separation(snapshot) -> float:
    """책이 병합에 쓰는 것과 **같은 자** — 관측 도메인 하나로 잰 분리 거리.

    픽스처 창은 ``LEVEL_BOOK_STRUCTURAL_WINDOW_BARS`` 의 어떤 상한보다 짧으므로 suffix 절단이
    없고, 따라서 스냅샷 캔들 그대로가 책의 구조 도메인이다(테스트가 자를 재계산하지 않는다).
    """
    domain = _observed_domain(snapshot.candles)
    assert domain is not None
    return structure_separation_distance(domain[0], domain[1], CONFIG)


# ── ① 1h + 4h SWING -> 레벨 하나 ────────────────────────────────────────────────────


def test_one_hour_and_four_hour_swing_lines_at_one_price_become_one_level() -> None:
    hourly_shape = _touch_shape((BASE + 10.0, BASE + 30.0))
    four_hour_shape = _touch_shape((BASE, BASE + 20.0))
    hourly_book = build_level_book(_snapshot({Timeframe.H1: hourly_shape}), CONFIG)
    four_hour_book = build_level_book(_snapshot({Timeframe.H4: four_hour_shape}), CONFIG)
    hourly = _of_kind(hourly_book, LevelKind.SWING)
    four_hourly = _of_kind(four_hour_book, LevelKind.SWING)
    # 픽스처 전제: 두 창이 각각 수평선 하나씩, 분리 거리 안쪽의 같은 가격에 발행한다.
    assert len(hourly) == 1 and len(four_hourly) == 1

    snapshot = _snapshot({Timeframe.H1: hourly_shape, Timeframe.H4: four_hour_shape})
    separation = _separation(snapshot)
    assert abs(hourly[0].mid - four_hourly[0].mid) <= separation

    merged = _of_kind(build_level_book(snapshot, CONFIG), LevelKind.SWING)

    assert len(merged) == 1, "같은 가격의 1h·4h 수평선이 두 레벨로 남았다"
    level = merged[0]
    assert level.kind is LevelKind.SWING
    assert len(level.provenance) == 2
    # 표시 소비자(app/scan._level_summary · scripts/ops/desk_data._live_level_item)가 읽는 자리.
    assert level.provenance[0].timeframe == Timeframe.H4.value
    assert level_horizon_seconds(level) == timeframe_rank_seconds(Timeframe.H4)
    assert {item.timeframe for item in level.provenance} == {
        Timeframe.H1.value,
        Timeframe.H4.value,
    }
    assert level.metadata["confluence"] == 2
    assert level.metadata["merged_timeframes"] == (
        Timeframe.H4.value,
        Timeframe.H1.value,
    )
    # 좌표: 대표가는 가장 느린 멤버의 **실제** 좌표, 밴드는 합집합.
    assert level.mid == pytest.approx(four_hourly[0].mid)
    assert level.lo == pytest.approx(min(hourly[0].lo, four_hourly[0].lo))
    assert level.hi == pytest.approx(max(hourly[0].hi, four_hourly[0].hi))
    assert level.uncertainty == pytest.approx((level.hi - level.lo) / 2)
    # 밴드 캡: 병합이 수수료보다 두꺼운 지대를 만들 수 없다.
    assert level.uncertainty <= separation / 2
    # 같은 사건을 두 창이 본 것이므로 터치는 **합이 아니라 max** 다.
    assert hourly[0].evidence.touch_count == four_hourly[0].evidence.touch_count == 2
    assert level.evidence.touch_count == 2
    assert level.evidence.age_bars == min(
        hourly[0].evidence.age_bars, four_hourly[0].evidence.age_bars
    )
    assert level.evidence.source_families == frozenset({"swing"})
    assert level.base_strength == max(hourly[0].base_strength, four_hourly[0].base_strength)


# ── ② kind 를 넘지 않는다 ───────────────────────────────────────────────────────────

WM = datetime(2026, 9, 5, tzinfo=timezone.utc)


def _prov(timeframe: str, source: str = "vpvr_range_overlap") -> LevelProvenance:
    return LevelProvenance(
        source=source,
        timeframe=timeframe,
        observed_at=WM,
        confirmed_at=WM,
        input_frame_id="frame-xtf",
    )


def _level(
    kind: LevelKind,
    mid: float,
    *timeframes: str,
    lo=None,
    hi=None,
    role: LevelRole = LevelRole.RESISTANCE,
    strength: float = 0.5,
) -> Level:
    low = mid - 1.0 if lo is None else lo
    high = mid + 1.0 if hi is None else hi
    return Level(
        id=f"{kind.value}-{'+'.join(timeframes)}-{mid}",
        symbol="BTCUSDT",
        role=role,
        kind=kind,
        lo=low,
        mid=mid,
        hi=high,
        base_strength=strength,
        uncertainty=(high - low) / 2,
        evidence=LevelEvidence(),
        provenance=tuple(_prov(tf) for tf in timeframes),
    )


def _book(levels) -> LevelBook:
    return LevelBook(
        symbol="BTCUSDT",
        frame_id="frame-xtf",
        as_of=WM,
        watermark=WM,
        config_fingerprint="fp",
        supports=(),
        resistances=tuple(levels),
        nodes=(),
        quality=LevelBookQuality.VALID,
    )


def test_a_swing_line_and_an_hvn_node_at_one_price_are_not_merged() -> None:
    """kind 는 소비자가 계보를 구분하는 유일한 축이다 — 같은 가격이어도 섞지 않는다."""
    swing = _level(LevelKind.SWING, 118_000.0, "4h")
    node = _level(LevelKind.VPVR_HVN, 118_000.0, "1h")

    merged = _merge_same_kind_across_timeframes((swing, node), separation=200.0)

    assert len(merged) == 2
    # 병합이 없으면 새 객체를 만들지 않고 원본을 그대로 돌려준다(byte-identity).
    assert any(level is swing for level in merged)
    assert any(level is node for level in merged)

    book = _book(merged)
    swing_hit = nearest_resistance(book, 117_000.0, kinds=frozenset({LevelKind.SWING}))
    node_hit = nearest_resistance(book, 117_000.0, kinds=frozenset({LevelKind.VPVR_HVN}))
    assert swing_hit is swing and node_hit is node


# ── ③ 15m + 1h HVN -> 구조 필터를 통과하는 레벨 하나 ────────────────────────────────


def test_merged_hvn_inherits_the_slow_horizon_and_passes_the_structural_filter() -> None:
    shape = _touch_shape((BASE, BASE + 20.0))
    micro_only = build_level_book(_snapshot({Timeframe.M15: shape}), CONFIG)
    micro_nodes = _of_kind(micro_only, LevelKind.VPVR_HVN)
    assert micro_nodes, "픽스처 전제: 15m 창도 HVN 을 발행한다"
    # 15m 단독은 구조 판정에서 보이지 않는다(그것이 STRUCTURAL_MIN_TIMEFRAME 의 뜻이다).
    assert (
        nearest_resistance(
            micro_only,
            MARK,
            kinds=frozenset({LevelKind.VPVR_HVN}),
            min_timeframe=STRUCTURAL_MIN_TIMEFRAME,
        )
        is None
    )

    book = build_level_book(
        _snapshot({Timeframe.M15: shape, Timeframe.H1: shape}), CONFIG
    )
    structural = nearest_resistance(
        book,
        MARK,
        kinds=frozenset({LevelKind.VPVR_HVN}),
        min_timeframe=STRUCTURAL_MIN_TIMEFRAME,
    )

    assert structural is not None
    # 같은 도형을 두 cadence 로 구웠으므로 두 창의 HVN 좌표는 동일 -> 반드시 융합된다.
    assert len(structural.provenance) == 2
    assert structural.provenance[0].timeframe == Timeframe.H1.value
    assert {item.timeframe for item in structural.provenance} == {
        Timeframe.M15.value,
        Timeframe.H1.value,
    }
    assert structural.metadata["confluence"] == 2
    assert level_horizon_seconds(structural) == timeframe_rank_seconds(Timeframe.H1)
    assert len(_of_kind(book, LevelKind.VPVR_HVN)) == len(micro_nodes)


# ── ④ 과차단 금지 · 밴드 캡 ────────────────────────────────────────────────────────


def test_levels_farther_apart_than_the_separation_stay_distinct() -> None:
    separation = 100.0
    near = _level(LevelKind.VPVR_HVN, 118_000.0, "1h")
    far = _level(LevelKind.VPVR_HVN, 118_000.0 + separation + 1.0, "4h")

    merged = _merge_same_kind_across_timeframes((near, far), separation=separation)

    assert len(merged) == 2
    assert any(level is near for level in merged)
    assert any(level is far for level in merged)


def test_close_mids_whose_union_span_exceeds_the_separation_stay_distinct() -> None:
    """조건 (2) 스팬 캡: 대표가가 가까워도 합쳐서 수수료보다 두꺼워지면 하나의 구조가 아니다."""
    separation = 100.0
    wide = _level(LevelKind.SWING, 1_050.0, "4h", lo=1_000.0, hi=1_100.0)
    thin = _level(LevelKind.SWING, 1_145.0, "1h", lo=1_140.0, hi=1_150.0)
    assert thin.mid - wide.mid <= separation, "픽스처 전제: 대표가 간격은 자 안쪽"
    assert thin.hi - wide.lo > separation, "픽스처 전제: 합집합 스팬은 자 밖"

    merged = _merge_same_kind_across_timeframes((wide, thin), separation=separation)

    assert len(merged) == 2
    assert any(level is wide for level in merged)
    assert any(level is thin for level in merged)


# ── ⑤ 도달성: 실제 다-TF 책에서 밀도가 줄어든다 ─────────────────────────────────────


def test_multi_timeframe_book_publishes_strictly_fewer_levels_without_losing_any() -> None:
    """가드 도달성 실측: 중복이 실재하는 책에서 병합이 **발화**하는지 수로 확인한다.

    각 TF 의 생산은 서로 독립이므로(창별 프로파일·창별 피벗) 다-TF 책의 병합 전 레벨 집합은 곧
    단일-TF 책들의 합집합이다. 그래서 "융합 후 개수 < 합" 과 "provenance 총량 == 합"(소실 0)을
    같은 자로 잰다 — 하나라도 사라지면 밀도 감소가 아니라 정보 손실이다.
    """
    shape = _touch_shape((BASE, BASE + 20.0))
    shapes = {Timeframe.M15: shape, Timeframe.H1: shape, Timeframe.H4: shape}
    singles = [
        build_level_book(_snapshot({timeframe: shape}), CONFIG) for timeframe in shapes
    ]
    unmerged = [
        level for single in singles for level in single.supports + single.resistances
    ]

    book = build_level_book(_snapshot(shapes), CONFIG)
    published = book.supports + book.resistances

    assert book.quality is LevelBookQuality.VALID
    assert len(published) < len(unmerged), "다-TF 중복이 그대로 실렸다(병합 미발화)"
    # 소실 0: 모든 원본 레벨이 정확히 하나의 provenance 로 살아남는다.
    assert sum(len(level.provenance) for level in published) == len(unmerged)
    # 같은 도형을 세 cadence 로 구웠으므로 SWING 은 1h/4h 두 창만 발행 -> 정확히 하나로 융합된다.
    swing = _of_kind(book, LevelKind.SWING)
    assert len(swing) == 1 and len(swing[0].provenance) == 2
    # HVN 은 세 창이 같은 좌표에 발행 -> 창 하나가 발행한 개수까지 줄어든다.
    hvn = _of_kind(book, LevelKind.VPVR_HVN)
    single_hvn = _of_kind(singles[0], LevelKind.VPVR_HVN)
    assert len(hvn) == len(single_hvn) < len(
        [level for single in singles for level in _of_kind(single, LevelKind.VPVR_HVN)]
    )
    assert all(len(level.provenance) == 3 for level in hvn)
    # POC 도 노드 파티션에서 같은 규칙으로 융합된다(kind 는 그대로 유지).
    poc = [level for level in book.nodes if level.kind is LevelKind.VPVR_POC]
    assert len(poc) == 1 and len(poc[0].provenance) == 3
    assert all(level.role is LevelRole.NODE for level in book.nodes)


# ── ⑥ 결정론 ──────────────────────────────────────────────────────────────────────


def test_same_multi_timeframe_input_yields_byte_identical_books() -> None:
    shape = _touch_shape((BASE, BASE + 20.0))
    snapshot = _snapshot(
        {Timeframe.M15: shape, Timeframe.H1: shape, Timeframe.H4: shape}
    )

    first = build_level_book(snapshot, CONFIG)
    second = build_level_book(snapshot, CONFIG)

    assert first.supports == second.supports
    assert first.resistances == second.resistances
    assert first.nodes == second.nodes
